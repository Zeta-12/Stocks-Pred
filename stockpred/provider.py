"""Accès aux données de marché Yahoo Finance via yfinance.

Toutes les fonctions renvoient des structures Python simples (dict / list),
sans objet pandas, pour être stockées en SQLite et sérialisées en JSON.
"""

from __future__ import annotations

import logging
import math
import re
import time
from typing import Any, Protocol

from .config import DAILY_OR_MORE

log = logging.getLogger(__name__)

SYMBOL_RE = re.compile(r"^[A-Z0-9^.=\-]{1,20}$")
EXCLUDED_TYPES = {"CRYPTOCURRENCY"}
SPARK_POINTS = 80


class DataError(Exception):
    """Données introuvables ou source injoignable."""


def normalize_symbol(symbol: str) -> str:
    sym = (symbol or "").strip().upper()
    if not SYMBOL_RE.match(sym):
        raise ValueError(f"Symbole invalide : {symbol!r}")
    return sym


def num(value: Any) -> float | None:
    """Convertit en float JSON-compatible (None pour NaN / inf / invalide)."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def epoch(value: Any) -> int | None:
    """Timestamp pandas / datetime / nombre -> secondes epoch."""
    if value is None:
        return None
    if hasattr(value, "timestamp"):
        try:
            return int(value.timestamp())
        except (TypeError, ValueError, OverflowError):
            return None
    f = num(value)
    if f is None:
        return None
    return int(f / 1000) if f > 1e11 else int(f)  # tolère les millisecondes


def downsample(points: list[list[float]], target: int = SPARK_POINTS) -> list[list[float]]:
    if len(points) <= target:
        return points
    step = len(points) / (target - 1)
    out = [points[int(i * step)] for i in range(target - 1)]
    out.append(points[-1])
    return out


def market_state(start: int | None, end: int | None, now: float | None = None) -> str:
    if start is None or end is None:
        return "unknown"
    now = time.time() if now is None else now
    return "open" if start <= now < end else "closed"


class Provider(Protocol):
    def quote(self, symbol: str) -> dict: ...
    def history(self, symbol: str, period: str, interval: str) -> dict: ...
    def search(self, query: str, limit: int = 10) -> list[dict]: ...


def bars_from_frame(df, interval: str) -> list[dict]:
    """DataFrame yfinance -> liste de bougies {t, d?, o, h, l, c, v}."""
    daily = interval in DAILY_OR_MORE
    bars: list[dict] = []
    for ts, o, h, l, c, v in zip(df.index, df["Open"], df["High"], df["Low"], df["Close"], df["Volume"]):
        close = num(c)
        if close is None:
            continue
        bar = {"t": epoch(ts), "o": num(o), "h": num(h), "l": num(l), "c": close, "v": num(v) or 0.0}
        if daily:
            bar["d"] = ts.strftime("%Y-%m-%d")  # date locale de la place de cotation
        bars.append(bar)
    return bars


def quote_from_meta(symbol: str, md: dict, bars: list[dict]) -> dict:
    """Construit une cotation à partir des métadonnées d'une requête 1d/1m."""
    price = num(md.get("regularMarketPrice"))
    if price is None and bars:
        price = bars[-1]["c"]
    if price is None:
        raise DataError(f"Aucun cours pour {symbol}")
    prev = num(md.get("previousClose")) or num(md.get("chartPreviousClose"))
    change = price - prev if prev else None
    change_pct = change / prev * 100 if prev else None
    regular = (md.get("currentTradingPeriod") or {}).get("regular") or {}
    start, end = epoch(regular.get("start")), epoch(regular.get("end"))
    hint = md.get("priceHint")
    return {
        "symbol": symbol,
        "name": md.get("longName") or md.get("shortName") or symbol,
        "short_name": md.get("shortName") or md.get("longName") or symbol,
        "type": md.get("instrumentType"),
        "currency": md.get("currency"),
        "exchange": md.get("fullExchangeName") or md.get("exchangeName"),
        "timezone": md.get("exchangeTimezoneName"),
        "price_hint": int(hint) if num(hint) is not None else 2,
        "price": price,
        "prev_close": prev,
        "change": change,
        "change_pct": change_pct,
        "open": bars[0]["o"] if bars else None,
        "day_high": num(md.get("regularMarketDayHigh")),
        "day_low": num(md.get("regularMarketDayLow")),
        "volume": num(md.get("regularMarketVolume")),
        "year_high": num(md.get("fiftyTwoWeekHigh")),
        "year_low": num(md.get("fiftyTwoWeekLow")),
        "market_time": epoch(md.get("regularMarketTime")),
        "market_open": start,
        "market_close": end,
        "market_state": market_state(start, end),
        "spark": downsample([[b["t"], b["c"]] for b in bars]),
        "source": "poll",
        "updated_at": time.time(),
    }


class YahooProvider:
    """Implémentation réelle, basée sur yfinance."""

    def __init__(self) -> None:
        import yfinance  # import différé : les tests n'en ont pas besoin

        self._yf = yfinance
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)

    def _fetch(self, symbol: str, period: str, interval: str):
        try:
            ticker = self._yf.Ticker(symbol)  # peut lever (ex. chaîne prise pour un ISIN)
            df = ticker.history(period=period, interval=interval, actions=False)
        except Exception as exc:  # yfinance lève des types variés selon l'erreur
            raise DataError(f"{symbol} : {exc}") from exc
        if df is None or df.empty:
            raise DataError(f"Aucune donnée pour {symbol} ({period}/{interval})")
        return df, (ticker.history_metadata or {})

    def quote(self, symbol: str) -> dict:
        df, md = self._fetch(symbol, "1d", "1m")
        bars = bars_from_frame(df, "1m")
        q = quote_from_meta(symbol, md, bars)
        q["bars"] = bars  # bougies 1 min de la séance, stockées par le service
        return q

    def history(self, symbol: str, period: str, interval: str) -> dict:
        df, md = self._fetch(symbol, period, interval)
        bars = bars_from_frame(df, interval)
        meta = {
            "symbol": symbol,
            "name": md.get("longName") or md.get("shortName") or symbol,
            "currency": md.get("currency"),
            "type": md.get("instrumentType"),
            "timezone": md.get("exchangeTimezoneName"),
            "price_hint": int(md["priceHint"]) if num(md.get("priceHint")) is not None else 2,
            "chart_prev_close": num(md.get("chartPreviousClose")),
            "prev_close": num(md.get("previousClose")),
        }
        return {"meta": meta, "bars": bars}

    def search(self, query: str, limit: int = 10) -> list[dict]:
        try:
            res = self._yf.Search(query, max_results=limit, news_count=0, lists_count=0,
                                  include_cb=False, recommended=0)
        except Exception as exc:
            raise DataError(f"Recherche impossible : {exc}") from exc
        out = []
        for q in res.quotes or []:
            sym, qtype = q.get("symbol"), (q.get("quoteType") or "").upper()
            if not sym or qtype in EXCLUDED_TYPES:
                continue
            out.append({
                "symbol": sym,
                "name": q.get("longname") or q.get("shortname") or sym,
                "exchange": q.get("exchDisp") or q.get("exchange"),
                "type": q.get("typeDisp") or qtype.title(),
            })
        return out
