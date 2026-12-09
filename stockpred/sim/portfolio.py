"""Portefeuille fictif et règles de décision.

* Capital en euros ; les actifs cotés en USD, GBP ou JPY sont convertis au taux du moment.
* Frais de courtage proportionnels à chaque ordre ; quantités fractionnaires.
* Ni vente à découvert, ni effet de levier : l'exposition totale reste ≤ 100 %.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


# -- devises ------------------------------------------------------------------------
def fx_symbol(currency: str) -> str | None:
    cur = (currency or "EUR").upper()
    if cur in ("EUR",):
        return None
    if cur in ("GBP", "GBX"):  # GBp (pence) -> taux GBP
        return "EURGBP=X"
    return f"EUR{cur}=X"


def to_eur_factor(currency: str | None, fx_rates: dict[str, float]) -> float | None:
    """Multiplicateur prix local -> euros. ``fx_rates`` : symbole EURxxx=X -> unités par euro."""
    cur = currency or "EUR"
    if cur.upper() == "EUR":
        return 1.0
    rate = fx_rates.get(fx_symbol(cur))
    if not rate:
        return None
    factor = 1.0 / rate
    if cur in ("GBp", "GBX"):  # cours en pence
        factor /= 100
    return factor


# -- portefeuille ---------------------------------------------------------------------
@dataclass
class Portfolio:
    cash: float
    positions: dict[str, dict] = field(default_factory=dict)  # symbole -> {qty, cost_eur}
    fees_paid: float = 0.0

    @classmethod
    def from_dict(cls, d: dict) -> "Portfolio":
        return cls(cash=d["cash"], positions={k: dict(v) for k, v in d.get("positions", {}).items()},
                   fees_paid=d.get("fees_paid", 0.0))

    def to_dict(self) -> dict:
        return asdict(self)

    def market_value(self, prices_eur: dict[str, float]) -> float:
        return sum(p["qty"] * prices_eur.get(s, p["cost_eur"] / p["qty"] if p["qty"] else 0)
                   for s, p in self.positions.items())

    def equity(self, prices_eur: dict[str, float]) -> float:
        return self.cash + self.market_value(prices_eur)

    def weights(self, prices_eur: dict[str, float]) -> dict[str, float]:
        eq = self.equity(prices_eur)
        if eq <= 0:
            return {}
        return {s: p["qty"] * prices_eur.get(s, 0) / eq for s, p in self.positions.items()}

    def buy(self, symbol: str, amount_eur: float, price_eur: float, fee_rate: float,
            t: float | None = None) -> dict | None:
        amount = min(amount_eur, self.cash / (1 + fee_rate))
        if amount <= 0 or price_eur <= 0:
            return None
        fee = amount * fee_rate
        qty = amount / price_eur
        self.cash -= amount + fee
        pos = self.positions.setdefault(symbol, {"qty": 0.0, "cost_eur": 0.0})
        pos["qty"] += qty
        pos["cost_eur"] += amount + fee
        if t is not None:
            pos["last_buy"] = t
        self.fees_paid += fee
        return {"side": "buy", "symbol": symbol, "qty": qty, "value_eur": amount, "fee_eur": fee}

    def sell(self, symbol: str, amount_eur: float | None, price_eur: float, fee_rate: float) -> dict | None:
        """Vend pour ``amount_eur`` (None = toute la position)."""
        pos = self.positions.get(symbol)
        if not pos or pos["qty"] <= 0 or price_eur <= 0:
            return None
        qty = pos["qty"] if amount_eur is None else min(pos["qty"], amount_eur / price_eur)
        if qty <= 0:
            return None
        proceeds = qty * price_eur
        fee = proceeds * fee_rate
        share = qty / pos["qty"]
        pos["cost_eur"] -= pos["cost_eur"] * share
        pos["qty"] -= qty
        if pos["qty"] <= 1e-9:
            del self.positions[symbol]
        self.cash += proceeds - fee
        self.fees_paid += fee
        return {"side": "sell", "symbol": symbol, "qty": qty, "value_eur": proceeds, "fee_eur": fee}


# -- règles de décision -------------------------------------------------------------------
@dataclass
class StrategyConfig:
    enter: float = 0.55        # achat / renforcement si probabilité de hausse ≥ enter
    exit: float = 0.48         # sortie complète si probabilité < exit
    scale: float = 2.0         # poids cible = (p - 0.5) × scale ...
    max_weight: float = 0.25   # ... plafonné à 25 % du portefeuille par ligne
    min_trade_pct: float = 0.05  # pas d'ordre pour un écart < 5 % du portefeuille
    min_hold_hours: float = 7.0  # pas de vente avant l'horizon de la prédiction
    min_order_eur: float = 10.0
    fee_rate: float = 0.001    # 0,1 % par ordre

    @classmethod
    def from_dict(cls, d: dict | None) -> "StrategyConfig":
        d = d or {}
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def pct(x: float) -> str:
    return f"{x * 100:.0f} %".replace(".", ",")


def plan_orders(portfolio: Portfolio, probs: dict[str, float], prices_eur: dict[str, float],
                cfg: StrategyConfig, now: float | None = None) -> list[dict]:
    """Ordres à passer pour les symboles ``probs`` (ceux dont le marché est ouvert).

    Renvoie [{symbol, side, amount_eur (None = tout), reason, p_up}] : ventes d'abord,
    pour libérer des liquidités, puis achats.
    """
    equity = portfolio.equity(prices_eur)
    if equity <= 0:
        return []
    weights = portfolio.weights(prices_eur)
    targets: dict[str, tuple[float, str]] = {}
    for sym, p in probs.items():
        current = weights.get(sym, 0.0)
        last_buy = portfolio.positions.get(sym, {}).get("last_buy")
        if now is not None and last_buy is not None and now - last_buy < cfg.min_hold_hours * 3600 and p < cfg.enter:
            continue  # position trop récente : on attend l'horizon de la prédiction
        if p >= cfg.enter:
            w = min(cfg.max_weight, (p - 0.5) * cfg.scale)
            targets[sym] = (w, f"Probabilité de hausse {pct(p)} ≥ {pct(cfg.enter)} : cible {pct(w)} du portefeuille")
        elif p < cfg.exit and current > 0:
            targets[sym] = (0.0, f"Probabilité de hausse {pct(p)} < {pct(cfg.exit)} : sortie de la position")
    # Budget : les lignes non concernées (marché fermé, zone neutre) gardent leur poids.
    locked = sum(w for s, w in weights.items() if s not in targets)
    budget = max(0.0, 1.0 - locked)
    wanted = sum(w for w, _ in targets.values())
    scale = min(1.0, budget / wanted) if wanted > 0 else 1.0

    sells, buys = [], []
    for sym, (w, reason) in targets.items():
        target_w = w * scale
        diff_eur = (target_w - weights.get(sym, 0.0)) * equity
        full_exit = target_w == 0 and diff_eur < -0.5  # une sortie se fait même pour une petite ligne
        if not full_exit and abs(diff_eur) < max(cfg.min_order_eur, cfg.min_trade_pct * equity):
            continue
        order = {"symbol": sym, "p_up": probs[sym], "reason": reason}
        if diff_eur < 0:
            order.update(side="sell", amount_eur=None if target_w == 0 else -diff_eur)
            sells.append(order)
        else:
            order.update(side="buy", amount_eur=diff_eur)
            buys.append(order)
    buys.sort(key=lambda o: -o["p_up"])  # les plus convaincants d'abord si la trésorerie manque
    return sells + buys
