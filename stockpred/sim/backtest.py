"""Backtest : rejoue la stratégie sur la fin de l'historique, avec un modèle qui ne l'a jamais vue.

Le modèle est entraîné sur les 80 % les plus anciens de l'historique horaire, puis la
stratégie (mêmes règles, mêmes frais que la simulation en direct) décide à chaque
bougie des 20 % restants. Simplification : les taux de change sont figés au cours actuel.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .features import FEATURES
from .model import DEFAULT_MODEL, evaluate, make_model, predict, split
from .portfolio import Portfolio, StrategyConfig


def _max_drawdown(values: list[float]) -> float:
    peak, worst = -np.inf, 0.0
    for v in values:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return worst


def run_backtest(data: pd.DataFrame, fx_factors: dict[str, float], cfg: StrategyConfig,
                 capital: float = 1000.0, test_fraction: float = 0.2, kind: str = DEFAULT_MODEL) -> dict:
    train_rows, test_rows, cutoff = split(data, test_fraction)
    if len(train_rows) < 500 or train_rows["y"].nunique() < 2:
        raise ValueError("Historique insuffisant pour le backtest")
    model = make_model(kind)
    model.fit(train_rows[FEATURES], train_rows["y"].astype(int))
    metrics = evaluate(test_rows["y"].to_numpy(), predict(model, test_rows), cfg.enter)

    period = data[data["t"] >= cutoff].copy()
    period["p"] = predict(model, period)
    symbols = sorted(period["symbol"].unique())
    pf, bench = Portfolio(cash=capital), Portfolio(cash=capital)
    prices: dict[str, float] = {}
    started = False
    curve: list[list[float]] = []
    trades = 0
    for t, group in period.groupby("t", sort=True):
        for sym, c in zip(group["symbol"], group["c"]):
            factor = fx_factors.get(sym)
            if factor:
                prices[sym] = c * factor
        if not started:
            if len(prices) < len(symbols):
                continue  # on démarre quand chaque actif a un cours
            started = True
            for sym in symbols:  # référence : répartition égale, puis on ne touche plus à rien
                bench.buy(sym, capital / len(symbols), prices[sym], cfg.fee_rate)
        probs = {s: p for s, p in zip(group["symbol"], group["p"]) if s in prices}
        for order in _orders(pf, probs, prices, cfg, float(t)):
            trades += 1
        curve.append([int(t), pf.equity(prices), bench.equity(prices)])
    if not curve:
        raise ValueError("Période de test vide")

    # Un point par jour pour l'affichage.
    daily: dict[str, list] = {}
    for point in curve:
        daily[pd.Timestamp(point[0], unit="s").strftime("%Y-%m-%d")] = point
    equity_final, bench_final = curve[-1][1], curve[-1][2]
    return {
        "period_start": curve[0][0], "period_end": curve[-1][0], "capital": capital,
        "equity_final": equity_final, "bench_final": bench_final,
        "return_pct": (equity_final / capital - 1) * 100, "bench_return_pct": (bench_final / capital - 1) * 100,
        "max_drawdown_pct": _max_drawdown([p[1] for p in curve]) * 100,
        "bench_max_drawdown_pct": _max_drawdown([p[2] for p in curve]) * 100,
        "trades": trades, "fees_eur": pf.fees_paid, "train_rows": int(len(train_rows)),
        "test_rows": int(len(test_rows)), "metrics": metrics,
        "curve": [[p[0], round(p[1], 2), round(p[2], 2)] for p in daily.values()],
    }


def _orders(pf: Portfolio, probs: dict[str, float], prices: dict[str, float], cfg: StrategyConfig, t: float):
    from .portfolio import plan_orders

    for order in plan_orders(pf, probs, prices, cfg, now=t):
        price = prices[order["symbol"]]
        done = (pf.sell(order["symbol"], order["amount_eur"], price, cfg.fee_rate) if order["side"] == "sell"
                else pf.buy(order["symbol"], order["amount_eur"], price, cfg.fee_rate, t=t))
        if done:
            yield done
