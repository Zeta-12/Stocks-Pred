"""Logique métier : cotations et historique avec cache SQLite.

L'historique déjà téléchargé est servi depuis la base tant qu'il est récent
(TTL par période, voir config.RANGES). Si Yahoo est injoignable, la dernière
version stockée est renvoyée avec le drapeau ``stale``.
"""

from __future__ import annotations

import csv
import io
import time

from .config import RANGES
from .provider import EXCLUDED_TYPES, DataError, Provider, normalize_symbol
from .storage import Storage


class MarketService:
    def __init__(self, provider: Provider, storage: Storage) -> None:
        self.provider = provider
        self.storage = storage

    # -- cotations ------------------------------------------------------------
    def refresh_quote(self, symbol: str) -> dict:
        """Télécharge la cotation + la séance du jour (1 min) et la stocke."""
        q = self.provider.quote(symbol)
        bars = q.pop("bars", [])
        if bars:
            self.storage.save_bars(symbol, "1m", bars)
            self.storage.save_fetch(symbol, "1d", "1m", bars[0]["t"], bars[-1]["t"], {
                "symbol": symbol, "name": q.get("name"), "currency": q.get("currency"),
                "type": q.get("type"), "timezone": q.get("timezone"),
                "price_hint": q.get("price_hint"), "prev_close": q.get("prev_close"),
                "chart_prev_close": q.get("prev_close"),
            })
        self.storage.save_quote(q)
        return q

    # -- liste de suivi -------------------------------------------------------
    def add_to_watchlist(self, raw_symbol: str) -> dict:
        symbol = normalize_symbol(raw_symbol)
        if symbol in self.storage.symbols():
            raise FileExistsError(symbol)
        q = self.refresh_quote(symbol)  # valide que le symbole existe
        if (q.get("type") or "").upper() in EXCLUDED_TYPES:
            raise PermissionError("Ce type d'actif n'est pas pris en charge.")
        self.storage.add_symbol(symbol, q.get("short_name") or q.get("name"))
        return q

    # -- historique -----------------------------------------------------------
    def history(self, raw_symbol: str, range_key: str, force: bool = False) -> dict:
        symbol = normalize_symbol(raw_symbol)
        if range_key not in RANGES:
            raise ValueError(f"Période inconnue : {range_key}")
        spec = RANGES[range_key]
        cached = self.storage.get_fetch(symbol, range_key)
        now = time.time()

        def from_cache(stale: bool, error: str | None = None) -> dict:
            bars = self.storage.load_bars(symbol, spec.interval, cached["start_ts"], cached["end_ts"])
            return {
                "symbol": symbol, "range": range_key, "interval": spec.interval,
                "meta": cached["meta"], "bars": bars, "source": "cache", "stale": stale,
                "fetched_at": cached["fetched_at"], "error": error,
            }

        if cached and not force and now - cached["fetched_at"] < spec.ttl:
            return from_cache(stale=False)
        try:
            if range_key == "1d":
                self.refresh_quote(symbol)
                cached = self.storage.get_fetch(symbol, range_key)
                if not cached:
                    raise DataError(f"Aucune donnée intrajournalière pour {symbol}")
                result = from_cache(stale=False)
                result["source"] = "network"
                return result
            data = self.provider.history(symbol, spec.period, spec.interval)
            bars = data["bars"]
            if not bars:
                raise DataError(f"Historique vide pour {symbol} ({range_key})")
        except DataError as exc:
            if cached:
                return from_cache(stale=True, error=str(exc))
            raise
        self.storage.save_bars(symbol, spec.interval, bars)
        self.storage.save_fetch(symbol, range_key, spec.interval, bars[0]["t"], bars[-1]["t"], data["meta"])
        return {
            "symbol": symbol, "range": range_key, "interval": spec.interval,
            "meta": data["meta"], "bars": bars, "source": "network", "stale": False,
            "fetched_at": now, "error": None,
        }

    def history_csv(self, raw_symbol: str, range_key: str) -> str:
        data = self.history(raw_symbol, range_key)
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(["timestamp_utc", "date", "open", "high", "low", "close", "volume"])
        for b in data["bars"]:
            date = b.get("d") or time.strftime("%Y-%m-%d %H:%M", time.gmtime(b["t"]))
            writer.writerow([b["t"], date, b.get("o"), b.get("h"), b.get("l"), b["c"], b.get("v")])
        return buf.getvalue()

    def search(self, query: str) -> list[dict]:
        query = (query or "").strip()
        if len(query) < 1:
            return []
        return self.provider.search(query)
