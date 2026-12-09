"""Indicateurs techniques calculés sur les bougies horaires.

Chaque ligne n'utilise que des cours connus à son instant ``t`` : aucune
donnée future n'entre dans les indicateurs (seule l'étiquette ``y`` regarde
``HORIZON`` bougies plus loin, pour l'entraînement).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

HORIZON = 7  # bougies horaires, soit environ une séance

FEATURES = [
    "r1", "r2", "r4", "r7", "r14", "r35", "r70",   # rendements passés (log)
    "vol7", "vol35",                               # volatilité horaire
    "z7", "z35",                                   # rendements rapportés à la volatilité
    "rsi14",                                       # RSI 14 bougies
    "sma35", "sma140",                             # écart aux moyennes mobiles (~1 et ~4 semaines)
    "range35",                                     # position dans le canal haut/bas
    "bar_of_day", "dow",                           # moment de la séance, jour de la semaine
]
WARMUP = 140  # bougies nécessaires avant que tous les indicateurs soient définis


def frame_from_bars(bars: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(bars, columns=["t", "c"]) if bars else pd.DataFrame(columns=["t", "c"])
    df = df.dropna().drop_duplicates("t").sort_values("t").reset_index(drop=True)
    df["t"] = df["t"].astype("int64")
    df["c"] = df["c"].astype(float)
    return df


def compute_features(df: pd.DataFrame) -> pd.DataFrame:
    c = df["c"]
    lr = np.log(c).diff()
    out = pd.DataFrame({"t": df["t"].to_numpy(), "c": c.to_numpy()})
    for n in (1, 2, 4, 7, 14, 35, 70):
        out[f"r{n}"] = np.log(c / c.shift(n)).to_numpy()
    out["vol7"] = lr.rolling(7).std().to_numpy()
    out["vol35"] = lr.rolling(35).std().to_numpy()
    vol = out["vol35"].replace(0, np.nan)
    out["z7"] = out["r7"] / (vol * np.sqrt(7))
    out["z35"] = out["r35"] / (vol * np.sqrt(35))
    delta = c.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    out["rsi14"] = (100 * gain / (gain + loss).replace(0, np.nan)).to_numpy()
    out["sma35"] = (c / c.rolling(35).mean() - 1).to_numpy()
    out["sma140"] = (c / c.rolling(140).mean() - 1).to_numpy()
    lo, hi = c.rolling(35).min(), c.rolling(35).max()
    out["range35"] = ((c - lo) / (hi - lo).replace(0, np.nan)).to_numpy()
    ts = pd.to_datetime(out["t"], unit="s", utc=True)
    out["bar_of_day"] = ts.groupby(ts.dt.date).cumcount().to_numpy()
    out["dow"] = ts.dt.day_of_week.to_numpy()
    return out.replace([np.inf, -np.inf], np.nan)  # cours nul ou figé : valeur manquante plutôt qu'infinie


def add_label(feat: pd.DataFrame, horizon: int = HORIZON) -> pd.DataFrame:
    """y = 1 si le cours est plus haut ``horizon`` bougies plus tard."""
    fwd = np.log(feat["c"].shift(-horizon) / feat["c"])
    feat["fwd"] = fwd
    feat["y"] = (fwd > 0).astype(float).where(fwd.notna())
    return feat


def build_dataset(histories: dict[str, list[dict]], horizon: int = HORIZON) -> pd.DataFrame:
    """Indicateurs + étiquettes de tous les symboles, empilés (un seul modèle commun)."""
    frames = []
    for sym, bars in histories.items():
        df = frame_from_bars(bars)
        if len(df) < WARMUP + horizon + 10:
            continue
        f = add_label(compute_features(df), horizon)
        f["symbol"] = sym
        frames.append(f.iloc[WARMUP:])
    if not frames:
        return pd.DataFrame(columns=["t", "c", *FEATURES, "fwd", "y", "symbol"])
    return pd.concat(frames, ignore_index=True)
