"""Compétition en direct entre modèles, exécutée par étapes (une à chaque passage du workflow).

Chaque modèle gère son propre portefeuille, avec la même mise, les mêmes actifs, les
mêmes règles et les mêmes frais. Seule la prédiction change. À chaque étape :
  1. valorisation des portefeuilles et de la référence aux cours du moment ;
  2. si une décision est due (toutes les heures) et qu'au moins un marché est ouvert :
     mise à jour de l'historique horaire, ré-entraînement de chaque modèle, prédictions,
     ordres sur les marchés ouverts ;
  3. une fois par jour : backtest et évaluation hors échantillon de chaque modèle ;
  4. écriture de l'état (state.json) et du résumé affiché par la page (summary.json).
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import BASE_DIR, WATCHLIST_FILE, load_watchlist
from ..provider import DataError, normalize_symbol
from ..service import MarketService
from .backtest import run_backtest
from .features import FEATURES, HORIZON, build_dataset
from .model import DEFAULT_MODEL, MODELS, labeled, latest_rows, predict, train
from .portfolio import Portfolio, StrategyConfig, fx_symbol, plan_orders, to_eur_factor

log = logging.getLogger(__name__)

SIM_CONFIG_FILE = BASE_DIR / "simulation.json"
DEFAULT_STATE_DIR = BASE_DIR / "data" / "sim"
HISTORY_DAYS = 730
MIN_HISTORY_BARS = 1000
QUOTE_MAX_AGE = 600       # secondes : au-delà, la cotation est rafraîchie
DECISION_TOLERANCE = 600  # les exécutions planifiées de GitHub peuvent arriver en retard
MAX_PRED_LOG = 5000
MAX_TRADES_SHOWN = 200
STATE_VERSION = 2


@dataclass
class SimConfig:
    id: str = "simulation-1"
    capital: float = 1000.0
    duration_days: float = 7.0
    decision_minutes: int = 60
    universe: list | str = "watchlist"
    models: list[str] = field(default_factory=lambda: [DEFAULT_MODEL])
    strategy: StrategyConfig = field(default_factory=StrategyConfig)

    def __post_init__(self) -> None:
        unknown = [m for m in self.models if m not in MODELS]
        if unknown or not self.models or len(set(self.models)) != len(self.models):
            raise ValueError(f"Liste de modèles invalide : {self.models} (disponibles : {', '.join(MODELS)})")

    @classmethod
    def load(cls, path: Path | str = SIM_CONFIG_FILE) -> "SimConfig":
        path = Path(path)
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        fields = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__ and k != "strategy"}
        return cls(**fields, strategy=StrategyConfig.from_dict(raw.get("strategy")))

    def universe_list(self, watchlist_file: Path | str = WATCHLIST_FILE) -> list[tuple[str, str]]:
        items = load_watchlist(watchlist_file) if self.universe == "watchlist" else [
            (u, u) if isinstance(u, str) else (u["symbol"], u.get("name") or u["symbol"]) for u in self.universe
        ]
        return [(normalize_symbol(s), n) for s, n in items]


# -- données ---------------------------------------------------------------------------
def is_open(q: dict | None, now: float) -> bool:
    return bool(q and q.get("market_open") and q.get("market_close") and q["market_open"] <= now < q["market_close"])


def fresh_quotes(service: MarketService, symbols: list[str], now: float) -> dict[str, dict]:
    cached = service.storage.load_quotes()
    out = {}
    for sym in symbols:
        q = cached.get(sym)
        if q is None or now - (q.get("updated_at") or 0) > QUOTE_MAX_AGE:
            try:
                q = service.refresh_quote(sym)
            except DataError as exc:
                log.warning("Cotation indisponible pour %s : %s", sym, exc)
        if q and q.get("price"):
            out[sym] = {k: v for k, v in q.items() if k != "bars"}
    return out


def market_context(service: MarketService, symbols: list[str], now: float):
    """Cotations, multiplicateurs de conversion en euros et cours en euros."""
    quotes = fresh_quotes(service, symbols, now)
    fx_needed = sorted({fx_symbol(q.get("currency")) for q in quotes.values()} - {None})
    fx_rates = {s: q["price"] for s, q in fresh_quotes(service, fx_needed, now).items()}
    factors = {s: to_eur_factor(q.get("currency"), fx_rates) for s, q in quotes.items()}
    prices_eur = {s: q["price"] * factors[s] for s, q in quotes.items() if factors.get(s)}
    return quotes, factors, prices_eur


def hourly_history(service: MarketService, sym: str, now: float) -> list[dict]:
    start = int(now - HISTORY_DAYS * 86400)
    bars = service.storage.load_bars(sym, "60m", start_ts=start)
    try:
        if len(bars) < MIN_HISTORY_BARS:
            data = service.provider.history(sym, "730d", "60m")
        elif bars[-1]["t"] < now - 5400:
            data = service.provider.history(sym, "5d", "60m")
        else:
            data = None
        if data:
            service.storage.save_bars(sym, "60m", data["bars"])
            bars = service.storage.load_bars(sym, "60m", start_ts=start)
    except DataError as exc:
        log.warning("Historique horaire indisponible pour %s : %s", sym, exc)
    return bars


# -- état -----------------------------------------------------------------------------------
def load_state(state_dir: Path) -> dict | None:
    path = Path(state_dir) / "state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _current(state: dict | None, cfg: SimConfig) -> bool:
    return state is not None and state.get("id") == cfg.id and state.get("version") == STATE_VERSION


def new_agent() -> dict:
    return {"trades": [], "predictions": None, "pred_log": [], "model": None, "backtest": None}


def new_state(cfg: SimConfig, prices_eur: dict[str, float], universe: list[str], now: float) -> dict:
    bench = Portfolio(cash=cfg.capital)
    priced = [s for s in universe if prices_eur.get(s)]
    for sym in priced:  # référence : répartition égale au départ, puis on ne touche plus à rien
        bench.buy(sym, cfg.capital / len(universe), prices_eur[sym], cfg.strategy.fee_rate, t=now)
    # Les concurrents sont fixés au départ : pour en changer, il faut une nouvelle compétition (autre id).
    return {
        "id": cfg.id, "version": STATE_VERSION, "created_at": now, "start": now,
        "end": now + cfg.duration_days * 86400, "capital": cfg.capital, "status": "running",
        "benchmark": bench.to_dict(), "agent_ids": list(cfg.models),
        "agents": {m: {"portfolio": Portfolio(cash=cfg.capital).to_dict(), **new_agent()} for m in cfg.models},
        "last_decision": None, "decisions": 0, "backtest_date": None, "data": None,
        "equity": [],  # [t, référence, modèle 1, modèle 2, …] dans l'ordre de agent_ids
        "errors": [],
    }


def resolve_predictions(book: dict, histories: dict[str, list[dict]], now: float) -> None:
    """Vérifie les prédictions passées dont l'horizon est atteint (bougie terminée)."""
    index = {s: {b["t"]: i for i, b in enumerate(bars)} for s, bars in histories.items()}
    for entry in book["pred_log"]:
        if entry.get("resolved"):
            continue
        bars = histories.get(entry["symbol"]) or []
        i = index.get(entry["symbol"], {}).get(entry["bar_t"])
        if i is None or i + HORIZON >= len(bars) or bars[i + HORIZON]["t"] + 3600 > now:
            continue
        up = bars[i + HORIZON]["c"] > entry["c0"]
        entry.update(resolved=True, up=up, correct=(entry["p"] >= 0.5) == up)
    del book["pred_log"][:-MAX_PRED_LOG]


def accuracy(book: dict, cfg: StrategyConfig) -> dict:
    done = [e for e in book["pred_log"] if e.get("resolved")]
    strong = [e for e in done if e["p"] >= cfg.enter or e["p"] < cfg.exit]
    rate = lambda rows: (sum(e["correct"] for e in rows) / len(rows)) if rows else None  # noqa: E731
    return {"resolved": len(done), "correct": sum(e["correct"] for e in done), "rate": rate(done),
            "up_rate": (sum(e["up"] for e in done) / len(done)) if done else None,
            "strong_resolved": len(strong), "strong_rate": rate(strong),
            "pending": sum(1 for e in book["pred_log"] if not e.get("resolved"))}


def _error(state: dict, now: float, exc: Exception, agent: str | None = None) -> None:
    state["errors"] = (state["errors"] + [{"t": now, "agent": agent, "error": str(exc)}])[-20:]


# -- une étape ------------------------------------------------------------------------------------
def run_step(service: MarketService, cfg: SimConfig, state_dir: Path | str, site_dir: Path | str | None = None,
             now: float | None = None, force_decision: bool = False,
             watchlist_file: Path | str = WATCHLIST_FILE) -> dict:
    now = time.time() if now is None else now
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    state = load_state(state_dir)
    frozen = state_dir / "summary.json"
    if _current(state, cfg) and state["status"] == "finished" and frozen.exists():
        # Compétition terminée : le résumé final est figé, rien n'est recalculé.
        text = frozen.read_text(encoding="utf-8")
        _publish(text, site_dir)
        return json.loads(text)

    universe = cfg.universe_list(watchlist_file)
    names = dict(universe)
    symbols = [s for s, _ in universe]

    quotes, factors, prices_eur = market_context(service, symbols, now)

    if not _current(state, cfg):
        state = new_state(cfg, prices_eur, symbols, now)
    bench = Portfolio.from_dict(state["benchmark"])

    if state["status"] == "running":
        due = force_decision or state["last_decision"] is None or \
            now - state["last_decision"] >= cfg.decision_minutes * 60 - DECISION_TOLERANCE
        open_symbols = [s for s in symbols if is_open(quotes.get(s), now) and s in prices_eur]
        if now >= state["end"]:
            state["status"] = "finished"
        elif due and open_symbols:
            try:
                decide(service, cfg, state, names, symbols, open_symbols, quotes, prices_eur, factors, now)
            except Exception as exc:  # une décision ratée ne doit pas arrêter la compétition
                log.exception("Décision impossible")
                _error(state, now, exc)
        state["equity"].append([int(now), round(bench.equity(prices_eur), 2), *(
            round(Portfolio.from_dict(state["agents"][a]["portfolio"]).equity(prices_eur), 2)
            for a in state["agent_ids"])])

    summary = build_summary(state, cfg, quotes, prices_eur, names, now)
    (state_dir / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    text = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    (state_dir / "summary.json").write_text(text, encoding="utf-8")
    _publish(text, site_dir)
    return summary


def _publish(text: str, site_dir: Path | str | None) -> None:
    if site_dir:
        target = Path(site_dir) / "data" / "sim" / "summary.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def decide(service, cfg: SimConfig, state: dict, names: dict, symbols: list[str], open_symbols: list[str],
           quotes: dict, prices_eur: dict, factors: dict, now: float) -> None:
    """Mêmes données pour tous ; chaque modèle s'entraîne, prédit et passe ses ordres."""
    histories = {s: hourly_history(service, s, now) for s in symbols}
    data = build_dataset(histories)
    latest = latest_rows(data, now)
    today = time.strftime("%Y-%m-%d", time.gmtime(now))
    backtest_due = state.get("backtest_date") != today
    for agent_id in state["agent_ids"]:
        agent = state["agents"][agent_id]
        try:
            decide_agent(agent_id, agent, cfg, data, latest, histories, names, symbols, open_symbols,
                         quotes, prices_eur, now)
        except Exception as exc:  # un modèle en panne ne bloque pas les autres
            log.exception("Décision impossible pour %s", agent_id)
            _error(state, now, exc, agent_id)
        if backtest_due:
            try:
                bt = run_backtest(data, factors, cfg.strategy, cfg.capital, kind=agent_id)
                bt["date"] = today
                agent["backtest"] = bt
            except Exception as exc:
                log.exception("Backtest impossible pour %s", agent_id)
                _error(state, now, exc, agent_id)
    if backtest_due:
        state["backtest_date"] = today
    state["last_decision"] = now
    state["decisions"] += 1
    state["data"] = {
        "trained_at": now, "rows": int(len(labeled(data))), "symbols": int(data["symbol"].nunique()),
        "features": FEATURES, "horizon_bars": HORIZON,
        "first_bar": int(data["t"].min()), "last_bar": int(data["t"].max()),
    }


def decide_agent(agent_id: str, agent: dict, cfg: SimConfig, data, latest, histories: dict, names: dict,
                 symbols: list[str], open_symbols: list[str], quotes: dict, prices_eur: dict, now: float) -> None:
    s_cfg = cfg.strategy
    model = train(data, agent_id)
    probs_all = dict(zip(latest.index, predict(model, latest))) if len(latest) else {}
    resolve_predictions(agent, histories, now)

    items = []
    for sym in symbols:
        p = probs_all.get(sym)
        signal = None if p is None else "achat" if p >= s_cfg.enter else "vente" if p < s_cfg.exit else "neutre"
        items.append({"symbol": sym, "name": names.get(sym, sym), "p_up": None if p is None else float(p),
                      "signal": signal, "market_open": sym in open_symbols,
                      "bar_t": int(latest.loc[sym, "t"]) if sym in latest.index else None})
        if p is not None and sym in open_symbols:
            agent["pred_log"].append({"t": now, "symbol": sym, "p": float(p), "bar_t": int(latest.loc[sym, "t"]),
                                      "c0": float(latest.loc[sym, "c"])})
    agent["predictions"] = {"t": now, "horizon_bars": HORIZON, "items": items}

    pf = Portfolio.from_dict(agent["portfolio"])
    probs = {s: float(probs_all[s]) for s in open_symbols if s in probs_all}
    for order in plan_orders(pf, probs, prices_eur, s_cfg, now=now):
        sym = order["symbol"]
        done = (pf.sell(sym, order["amount_eur"], prices_eur[sym], s_cfg.fee_rate) if order["side"] == "sell"
                else pf.buy(sym, order["amount_eur"], prices_eur[sym], s_cfg.fee_rate, t=now))
        if done:
            q = quotes[sym]
            agent["trades"].append({**done, "t": now, "name": names.get(sym, sym), "price": q["price"],
                                    "currency": q.get("currency"), "p_up": order["p_up"], "reason": order["reason"]})
    agent["portfolio"] = pf.to_dict()
    agent["model"] = {"trained_at": now}


# -- résumé pour la page ------------------------------------------------------------------------
def _positions(pf: Portfolio, equity: float, quotes: dict, prices_eur: dict, names: dict, now: float) -> list[dict]:
    out = []
    for sym, pos in pf.positions.items():
        price_eur = prices_eur.get(sym)
        value = pos["qty"] * price_eur if price_eur else pos["cost_eur"]
        q = quotes.get(sym, {})
        out.append({
            "symbol": sym, "name": names.get(sym, sym), "qty": pos["qty"], "price": q.get("price"),
            "currency": q.get("currency"), "value_eur": value, "cost_eur": pos["cost_eur"],
            "pnl_eur": value - pos["cost_eur"], "pnl_pct": (value / pos["cost_eur"] - 1) * 100 if pos["cost_eur"] else None,
            "weight": value / equity if equity else None, "market_open": is_open(q, now),
            "last_buy": pos.get("last_buy"),
        })
    return sorted(out, key=lambda p: -p["value_eur"])


def build_summary(state: dict, cfg: SimConfig, quotes: dict, prices_eur: dict, names: dict, now: float) -> dict:
    capital = state["capital"]
    ids = state["agent_ids"]
    bench = Portfolio.from_dict(state["benchmark"])
    last_point = state["equity"][-1] if state["equity"] else None
    bench_equity = last_point[1] if last_point else bench.equity(prices_eur)
    agents = []
    for i, agent_id in enumerate(ids):
        agent = state["agents"][agent_id]
        spec = MODELS[agent_id]
        pf = Portfolio.from_dict(agent["portfolio"])
        equity = last_point[2 + i] if last_point else pf.equity(prices_eur)
        bt = agent.get("backtest")
        agents.append({
            "id": agent_id, "name": spec.name, "description": spec.description, "slot": i,
            "equity": equity, "return_pct": (equity / capital - 1) * 100,
            "vs_bench_pts": (equity - bench_equity) / capital * 100,
            "cash": pf.cash, "fees_paid": pf.fees_paid,
            "positions": _positions(pf, equity, quotes, prices_eur, names, now),
            "trades": list(reversed(agent["trades"][-MAX_TRADES_SHOWN:])), "trades_count": len(agent["trades"]),
            "predictions": agent["predictions"], "accuracy": accuracy(agent, cfg.strategy),
            "trained_at": (agent.get("model") or {}).get("trained_at"),
            "test": bt["metrics"] if bt else None, "backtest": bt,
        })
    for rank, a in enumerate(sorted(agents, key=lambda a: (-a["equity"], a["slot"])), start=1):
        a["rank"] = rank
    last = state["last_decision"]
    return {
        "version": STATE_VERSION, "generated_at": now, "id": state["id"], "status": state["status"],
        "start": state["start"], "end": state["end"], "capital": capital, "currency": "EUR",
        "benchmark": {"equity": bench_equity, "return_pct": (bench_equity / capital - 1) * 100, "fees_paid": bench.fees_paid,
                      "positions": _positions(bench, bench_equity, quotes, prices_eur, names, now)},
        "agents": agents,
        "equity_curve": state["equity"], "curve_columns": ["t", "benchmark", *ids],
        "data": state.get("data"),
        "strategy": asdict(cfg.strategy), "decision_minutes": cfg.decision_minutes,
        "duration_days": cfg.duration_days, "decisions": state["decisions"],
        "last_decision": last, "next_decision": (last + cfg.decision_minutes * 60) if last else None,
        "universe": [{"symbol": s, "name": n} for s, n in names.items()],
        "errors": state["errors"][-5:],
    }
