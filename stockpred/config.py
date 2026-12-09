"""Paramètres de l'application (surchargeables par variables d'environnement ou options CLI)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_DB = BASE_DIR / "data" / "stocks.db"
WATCHLIST_FILE = BASE_DIR / "watchlist.json"  # liste de la version publiée (GitHub Pages)

# Liste de suivi créée au premier lancement : indices majeurs + quelques actions.
DEFAULT_WATCHLIST: list[tuple[str, str]] = [
    ("^FCHI", "CAC 40"),
    ("^STOXX50E", "Euro Stoxx 50"),
    ("^GDAXI", "DAX"),
    ("^FTSE", "FTSE 100"),
    ("^GSPC", "S&P 500"),
    ("^IXIC", "Nasdaq Composite"),
    ("^DJI", "Dow Jones"),
    ("^N225", "Nikkei 225"),
    ("MC.PA", "LVMH"),
    ("AIR.PA", "Airbus"),
    ("AAPL", "Apple"),
    ("MSFT", "Microsoft"),
]


def load_watchlist(path: Path | str = WATCHLIST_FILE) -> list[tuple[str, str]]:
    """Lit watchlist.json : [{"symbol": "^FCHI", "name": "CAC 40"}, ...] ; liste par défaut si absent."""
    import json

    path = Path(path)
    if not path.exists():
        return list(DEFAULT_WATCHLIST)
    items = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for item in items:
        if isinstance(item, str):
            out.append((item, item))
        else:
            out.append((item["symbol"], item.get("name") or item["symbol"]))
    return out


@dataclass(frozen=True)
class RangeSpec:
    period: str        # période Yahoo (1d, 5d, 1mo, ...)
    interval: str      # granularité des bougies
    ttl: int           # durée de validité du cache local, en secondes


RANGES: dict[str, RangeSpec] = {
    "1d": RangeSpec("1d", "1m", 60),
    "5d": RangeSpec("5d", "15m", 300),
    "1mo": RangeSpec("1mo", "60m", 900),
    "6mo": RangeSpec("6mo", "1d", 3600),
    "ytd": RangeSpec("ytd", "1d", 3600),
    "1y": RangeSpec("1y", "1d", 3600),
    "5y": RangeSpec("5y", "1wk", 6 * 3600),
    "max": RangeSpec("max", "1mo", 12 * 3600),
}

DAILY_OR_MORE = {"1d", "5d", "1wk", "1mo", "3mo"}


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off", ""}


@dataclass
class Settings:
    db_path: Path = field(default_factory=lambda: Path(os.environ.get("STOCKPRED_DB", DEFAULT_DB)))
    poll_interval: float = field(default_factory=lambda: float(os.environ.get("STOCKPRED_POLL", 30)))
    stream: bool = field(default_factory=lambda: _env_bool("STOCKPRED_STREAM", True))
    live: bool = True  # démarre le polling / streaming au lancement du serveur
