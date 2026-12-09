"""Tests de la simulation : portefeuille, règles, indicateurs, moteur (données synthétiques)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from stockpred.service import MarketService
from stockpred.sim import engine
from stockpred.sim.backtest import run_backtest
from stockpred.sim.engine import SimConfig, run_step
from stockpred.sim.features import FEATURES, HORIZON, add_label, build_dataset, compute_features, frame_from_bars
from stockpred.sim.model import MODELS, latest_rows, predict, train
from stockpred.sim.portfolio import Portfolio, StrategyConfig, plan_orders, to_eur_factor
from stockpred.storage import Storage

HOUR = 3600
DAY = 86400
# Mercredi 9 décembre 2026, 09:30 UTC : marché (synthétique) ouvert de 08:00 à 15:00 UTC.
T0 = int(datetime(2026, 12, 9, 9, 30, tzinfo=timezone.utc).timestamp())


# -- portefeuille ---------------------------------------------------------------------
def test_portfolio_buy_sell_with_fees():
    pf = Portfolio(cash=1000)
    trade = pf.buy("A", 500, 50, 0.001, t=T0)
    assert trade["qty"] == pytest.approx(10)
    assert pf.cash == pytest.approx(1000 - 500.5)
    assert pf.positions["A"]["cost_eur"] == pytest.approx(500.5)
    assert pf.positions["A"]["last_buy"] == T0
    assert pf.equity({"A": 50}) == pytest.approx(999.5)

    pf.sell("A", 250, 50, 0.001)  # moitié
    assert pf.positions["A"]["qty"] == pytest.approx(5)
    assert pf.positions["A"]["cost_eur"] == pytest.approx(250.25)
    pf.sell("A", None, 60, 0.001)  # le reste, en gain
    assert "A" not in pf.positions
    assert pf.cash == pytest.approx(1000 - 500.5 + 250 * 0.999 + 300 * 0.999)
    assert pf.fees_paid == pytest.approx(0.5 + 0.25 + 0.3)


def test_portfolio_never_spends_more_than_cash():
    pf = Portfolio(cash=100)
    trade = pf.buy("A", 1000, 10, 0.001)
    assert pf.cash == pytest.approx(0, abs=1e-9)
    assert trade["value_eur"] + trade["fee_eur"] == pytest.approx(100)
    assert pf.sell("B", None, 10, 0.001) is None


def test_currency_conversion():
    rates = {"EURUSD=X": 1.25, "EURGBP=X": 0.8}
    assert to_eur_factor("EUR", rates) == 1.0
    assert to_eur_factor("USD", rates) == pytest.approx(0.8)
    assert to_eur_factor("GBp", rates) == pytest.approx(1 / 0.8 / 100)  # cours en pence
    assert to_eur_factor("JPY", rates) is None


# -- règles de décision ---------------------------------------------------------------
CFG = StrategyConfig()


def test_buy_signal_is_capped():
    orders = plan_orders(Portfolio(cash=1000), {"A": 0.70, "B": 0.56, "C": 0.52}, {"A": 10, "B": 10, "C": 10}, CFG)
    assert [(o["symbol"], o["side"]) for o in orders] == [("A", "buy"), ("B", "buy")]
    assert orders[0]["amount_eur"] == pytest.approx(250)   # (0,70 − 0,5) × 2 = 40 % → plafond 25 %
    assert orders[1]["amount_eur"] == pytest.approx(120)   # (0,56 − 0,5) × 2 = 12 %


def test_budget_is_shared_when_signals_exceed_capital():
    probs = {s: 0.8 for s in "ABCDE"}  # 5 × 25 % = 125 % demandés
    orders = plan_orders(Portfolio(cash=1000), probs, {s: 10 for s in probs}, CFG)
    assert sum(o["amount_eur"] for o in orders) == pytest.approx(1000)


def test_neutral_zone_and_small_rebalance_do_nothing():
    pf = Portfolio(cash=1000)
    pf.buy("A", 200, 10, 0)
    assert plan_orders(pf, {"A": 0.50}, {"A": 10}, CFG) == []           # zone neutre : on garde
    assert plan_orders(pf, {"A": 0.61}, {"A": 10}, CFG) == []           # cible 22 % vs 20 % : écart < 5 %


def test_exit_respects_min_hold_then_sells_everything():
    pf = Portfolio(cash=1000)
    pf.buy("A", 30, 10, 0, t=T0)  # petite ligne : la sortie se fait quand même
    assert plan_orders(pf, {"A": 0.40}, {"A": 10}, CFG, now=T0 + 2 * HOUR) == []
    orders = plan_orders(pf, {"A": 0.40}, {"A": 10}, CFG, now=T0 + 8 * HOUR)
    assert orders == [{"symbol": "A", "p_up": 0.40, "reason": orders[0]["reason"], "side": "sell", "amount_eur": None}]


def test_sells_come_before_buys():
    pf = Portfolio(cash=0)
    pf.positions["A"] = {"qty": 100.0, "cost_eur": 1000.0}
    orders = plan_orders(pf, {"A": 0.40, "B": 0.70}, {"A": 10, "B": 10}, CFG)
    assert [o["side"] for o in orders] == ["sell", "buy"]


# -- données synthétiques ---------------------------------------------------------------
def synthetic_bars(seed: int, end: int, days: int = 320, drift: float = 0.0) -> list[dict]:
    """Bougies horaires 08:00-14:00 UTC, jours ouvrés, marche aléatoire."""
    rng = np.random.default_rng(seed)
    first = datetime.fromtimestamp(end - days * DAY, tz=timezone.utc).replace(hour=0, minute=0, second=0)
    ts = [int(d.timestamp()) + h * HOUR for d in pd.date_range(first, periods=days + 1, freq="D")
          if d.day_of_week < 5 for h in range(8, 15)]
    ts = [t for t in ts if t <= end]
    closes = 100 * np.exp(np.cumsum(rng.normal(drift, 0.004, len(ts))))
    return [{"t": t, "o": c, "h": c, "l": c, "c": float(c), "v": 0} for t, c in zip(ts, closes)]


def test_features_use_only_the_past():
    df = frame_from_bars(synthetic_bars(1, T0))
    full = compute_features(df)
    cut = compute_features(df.iloc[:500].copy())
    pd.testing.assert_frame_equal(full.loc[:499, FEATURES], cut[FEATURES])


def test_label_looks_ahead_exactly_horizon_bars():
    df = frame_from_bars(synthetic_bars(2, T0))
    f = add_label(compute_features(df))
    assert f["y"].iloc[-HORIZON:].isna().all()
    i = 300
    assert f["y"].iloc[i] == float(df["c"].iloc[i + HORIZON] > df["c"].iloc[i])


def test_latest_rows_ignore_the_bar_in_progress():
    data = build_dataset({"A": synthetic_bars(3, T0)})
    row = latest_rows(data, now=T0)
    assert row.loc["A", "t"] == T0 - 90 * 60  # la bougie de 09:00 n'est pas terminée à 09:30 : celle de 08:00


def test_backtest_runs_and_compares_to_benchmark():
    histories = {s: synthetic_bars(i, T0) for i, s in enumerate("ABC")}
    bt = run_backtest(build_dataset(histories), {s: 1.0 for s in "ABC"}, CFG, capital=1000)
    assert bt["period_start"] < bt["period_end"] <= T0
    assert bt["train_rows"] > 500 and bt["test_rows"] > 100
    assert bt["equity_final"] > 0 and bt["bench_final"] > 0
    assert bt["curve"][0][2] == pytest.approx(1000, rel=0.01)  # référence : tout investi au départ
    assert 0.0 <= bt["metrics"]["accuracy"] <= 1.0


# -- moteur ---------------------------------------------------------------------------------
class HourlyProvider:
    """Cours horaires synthétiques ; l'horloge ``now`` est pilotée par le test."""

    CURRENCIES = {"AAA": "EUR", "BBB": "USD", "CCC": "EUR"}

    def __init__(self) -> None:
        self.now = T0
        self.calls: list[tuple] = []
        horizon_end = T0 + 10 * DAY
        self.series = {s: synthetic_bars(i + 10, horizon_end, days=330) for i, s in enumerate(self.CURRENCIES)}

    def _bars(self, symbol, days):
        return [b for b in self.series[symbol] if self.now - days * DAY <= b["t"] <= self.now]

    def quote(self, symbol):
        self.calls.append(("quote", symbol))
        day = datetime.fromtimestamp(self.now, tz=timezone.utc).replace(hour=0, minute=0, second=0)
        start = int(day.timestamp()) + 8 * HOUR
        is_weekday = day.weekday() < 5
        if symbol == "EURUSD=X":
            price, currency = 1.25, "USD"
        else:
            price, currency = self._bars(symbol, 5)[-1]["c"], self.CURRENCIES[symbol]
        return {
            "symbol": symbol, "name": f"Actif {symbol}", "currency": currency, "price": price,
            "market_open": start if is_weekday else start - DAY, "market_close": (start if is_weekday else start - DAY) + 7 * HOUR,
            "updated_at": self.now, "bars": [],
        }

    def history(self, symbol, period, interval):
        self.calls.append(("history", symbol, period, interval))
        assert interval == "60m"
        days = int(period.rstrip("d"))
        return {"meta": {"symbol": symbol, "currency": self.CURRENCIES[symbol]}, "bars": self._bars(symbol, days)}

    def search(self, query, limit=10):
        return []


@pytest.fixture
def sim(tmp_path, monkeypatch):
    provider = HourlyProvider()
    service = MarketService(provider, Storage(tmp_path / "t.db"))
    cfg = SimConfig(id="test", capital=1000, duration_days=7, models=["gbm", "logit"],
                    universe=[{"symbol": "AAA", "name": "Alpha"}, "BBB", "CCC"])
    proba = {"gbm": 0.7, "logit": 0.5}
    # Probabilité imposée par modèle : le pipeline de la régression logistique a des « steps ».
    monkeypatch.setattr(engine, "predict",
                        lambda model, rows: np.full(len(rows), proba["logit" if hasattr(model, "steps") else "gbm"]))

    def step(at, **p):
        proba.update(p)
        provider.now = at
        return run_step(service, cfg, tmp_path / "state", site_dir=tmp_path / "site", now=at)

    yield step, provider, tmp_path
    service.storage.close()


def agent(summary, agent_id):
    return next(a for a in summary["agents"] if a["id"] == agent_id)


def test_engine_full_week(sim):
    step, provider, tmp = sim

    # 1. Démarrage : référence investie à parts égales ; le gradient boosting achète, la logistique attend.
    s = step(T0, gbm=0.7, logit=0.5)
    assert s["status"] == "running" and s["decisions"] == 1 and s["errors"] == []
    assert s["start"] == T0 and s["end"] == T0 + 7 * DAY
    assert [a["id"] for a in s["agents"]] == ["gbm", "logit"] and [a["slot"] for a in s["agents"]] == [0, 1]
    assert s["curve_columns"] == ["t", "benchmark", "gbm", "logit"] and len(s["equity_curve"][0]) == 4
    gbm, logit = agent(s, "gbm"), agent(s, "logit")
    assert gbm["trades_count"] == 3 and {t["side"] for t in gbm["trades"]} == {"buy"}
    assert gbm["cash"] == pytest.approx(1000 - 3 * 250 * 1.001, rel=1e-6)
    assert {p["symbol"] for p in gbm["positions"]} == {"AAA", "BBB", "CCC"}
    assert sum(p["weight"] for p in gbm["positions"]) == pytest.approx(0.75, abs=0.01)
    assert [i["signal"] for i in gbm["predictions"]["items"]] == ["achat"] * 3
    assert logit["trades_count"] == 0 and logit["cash"] == 1000
    assert [i["signal"] for i in logit["predictions"]["items"]] == ["neutre"] * 3
    assert (logit["rank"], gbm["rank"]) == (1, 2)  # sans frais payés, la logistique est devant
    assert s["benchmark"]["equity"] == pytest.approx(1000 / 1.001, rel=1e-3)
    assert gbm["backtest"] is not None and logit["backtest"] is not None and gbm["test"]["rows"] > 0
    assert s["data"]["rows"] > 500 and s["data"]["symbols"] == 3
    bbb = next(t for t in gbm["trades"] if t["symbol"] == "BBB")
    assert bbb["currency"] == "USD" and bbb["value_eur"] == pytest.approx(250)
    site = json.loads((tmp / "site" / "data" / "sim" / "summary.json").read_text(encoding="utf-8"))
    assert site["generated_at"] == T0 and agent(site, "gbm")["equity"] == pytest.approx(gbm["equity"])

    # 2. Dix minutes plus tard : pas de nouvelle décision, seulement un point de valorisation.
    s = step(T0 + 600)
    assert s["decisions"] == 1 and len(s["equity_curve"]) == 2

    # 3. Une heure plus tard, signal de vente, mais positions trop récentes : on garde.
    s = step(T0 + 61 * 60, gbm=0.3)
    assert s["decisions"] == 2 and agent(s, "gbm")["trades_count"] == 3

    # 4. Le soir, marché fermé : pas de décision.
    s = step(T0 + 8 * HOUR)
    assert s["decisions"] == 2

    # 5. Le lendemain matin : le gradient boosting sort de tout, la logistique achète.
    s = step(T0 + DAY, gbm=0.3, logit=0.7)
    gbm, logit = agent(s, "gbm"), agent(s, "logit")
    assert s["decisions"] == 3 and gbm["trades_count"] == 6 and gbm["positions"] == []
    assert gbm["cash"] == pytest.approx(gbm["equity"], abs=0.01)
    assert logit["trades_count"] == 3 and len(logit["positions"]) == 3
    # Seules les prédictions de mercredi 08:00 ont leur bougie d'arrivée (jeudi 08:00) terminée.
    assert gbm["accuracy"]["resolved"] == 3 and gbm["accuracy"]["pending"] == 6

    # 6. Après la fin prévue : compétition terminée, plus aucun ordre.
    s = step(T0 + 7 * DAY + HOUR, gbm=0.9, logit=0.9)
    assert s["status"] == "finished" and agent(s, "gbm")["trades_count"] == 6

    # 7. Ensuite le résumé est figé : aucune donnée n'est retéléchargée.
    calls = len(provider.calls)
    again = step(T0 + 8 * DAY)
    assert again == s and len(provider.calls) == calls


def test_a_failing_model_does_not_stop_the_others(sim, monkeypatch):
    step, provider, tmp = sim
    real_train = engine.train

    def train(data, kind):
        if kind == "logit":
            raise RuntimeError("panne simulée")
        return real_train(data, kind)

    monkeypatch.setattr(engine, "train", train)
    s = step(T0, gbm=0.7)
    assert agent(s, "gbm")["trades_count"] == 3 and agent(s, "logit")["trades_count"] == 0
    assert [(e["agent"], e["error"]) for e in s["errors"]] == [("logit", "panne simulée")]


def test_engine_restarts_when_id_or_version_changes(sim):
    step, provider, tmp = sim
    path = tmp / "state" / "state.json"
    step(T0)
    for change in ({"id": "ancienne"}, {"version": 1}):
        state = json.loads(path.read_text(encoding="utf-8"))
        state.update(change)
        path.write_text(json.dumps(state), encoding="utf-8")
        s = step(T0 + 600)
        assert s["id"] == "test" and s["start"] == T0 + 600 and s["decisions"] == 1


def test_config_rejects_unknown_models():
    with pytest.raises(ValueError):
        SimConfig(models=["gbm", "astrologie"])
    with pytest.raises(ValueError):
        SimConfig(models=["gbm", "gbm"])


@pytest.mark.parametrize("kind", list(MODELS))
def test_every_model_trains_and_handles_missing_values(kind):
    data = build_dataset({s: synthetic_bars(i, T0) for i, s in enumerate("ABC")})
    data.loc[data.index[::50], "rsi14"] = np.nan  # valeurs manquantes : imputées (ou gérées nativement)
    p = predict(train(data, kind), latest_rows(data, T0))
    assert len(p) == 3 and np.all((p >= 0) & (p <= 1))
