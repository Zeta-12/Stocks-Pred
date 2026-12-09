"""Stockage local SQLite : liste de suivi, historique des bougies, dernières cotations."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .config import DEFAULT_WATCHLIST

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS watchlist (
    symbol   TEXT PRIMARY KEY,
    name     TEXT,
    position INTEGER NOT NULL,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bars (
    symbol   TEXT NOT NULL,
    interval TEXT NOT NULL,
    ts       INTEGER NOT NULL,
    day      TEXT,
    open     REAL,
    high     REAL,
    low      REAL,
    close    REAL NOT NULL,
    volume   REAL,
    PRIMARY KEY (symbol, interval, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS fetches (
    symbol     TEXT NOT NULL,
    range      TEXT NOT NULL,
    interval   TEXT NOT NULL,
    fetched_at REAL NOT NULL,
    start_ts   INTEGER NOT NULL,
    end_ts     INTEGER NOT NULL,
    meta       TEXT,
    PRIMARY KEY (symbol, range)
);
CREATE TABLE IF NOT EXISTS quotes (
    symbol     TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


class Storage:
    def __init__(self, path: Path | str, seed: bool = True) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
        if seed:
            self._seed_watchlist()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- liste de suivi -------------------------------------------------
    def _seed_watchlist(self) -> None:
        with self._lock, self._db:
            if self._db.execute("SELECT 1 FROM kv WHERE key='seeded'").fetchone():
                return
            now = time.time()
            self._db.executemany(
                "INSERT OR IGNORE INTO watchlist(symbol, name, position, added_at) VALUES (?,?,?,?)",
                [(s, n, i, now) for i, (s, n) in enumerate(DEFAULT_WATCHLIST)],
            )
            self._db.execute("INSERT INTO kv(key, value) VALUES ('seeded', '1')")

    def watchlist(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT symbol, name, position FROM watchlist ORDER BY position").fetchall()
        return [dict(r) for r in rows]

    def symbols(self) -> list[str]:
        return [w["symbol"] for w in self.watchlist()]

    def add_symbol(self, symbol: str, name: str | None = None) -> bool:
        with self._lock, self._db:
            if self._db.execute("SELECT 1 FROM watchlist WHERE symbol=?", (symbol,)).fetchone():
                return False
            pos = self._db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM watchlist").fetchone()[0]
            self._db.execute(
                "INSERT INTO watchlist(symbol, name, position, added_at) VALUES (?,?,?,?)",
                (symbol, name, pos, time.time()),
            )
        return True

    def remove_symbol(self, symbol: str) -> bool:
        with self._lock, self._db:
            cur = self._db.execute("DELETE FROM watchlist WHERE symbol=?", (symbol,))
        return cur.rowcount > 0

    def rename_symbol(self, symbol: str, name: str) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE watchlist SET name=? WHERE symbol=? AND (name IS NULL OR name='')", (name, symbol))

    # -- bougies ------------------------------------------------------------
    def save_bars(self, symbol: str, interval: str, bars: list[dict]) -> int:
        rows = [
            (symbol, interval, b["t"], b.get("d"), b.get("o"), b.get("h"), b.get("l"), b["c"], b.get("v"))
            for b in bars if b.get("t") is not None and b.get("c") is not None
        ]
        with self._lock, self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO bars(symbol, interval, ts, day, open, high, low, close, volume)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                rows,
            )
        return len(rows)

    def load_bars(self, symbol: str, interval: str, start_ts: int | None = None, end_ts: int | None = None) -> list[dict]:
        sql = "SELECT ts, day, open, high, low, close, volume FROM bars WHERE symbol=? AND interval=?"
        args: list = [symbol, interval]
        if start_ts is not None:
            sql += " AND ts>=?"
            args.append(start_ts)
        if end_ts is not None:
            sql += " AND ts<=?"
            args.append(end_ts)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY ts", args).fetchall()
        out = []
        for r in rows:
            bar = {"t": r["ts"], "o": r["open"], "h": r["high"], "l": r["low"], "c": r["close"], "v": r["volume"]}
            if r["day"]:
                bar["d"] = r["day"]
            out.append(bar)
        return out

    def prune_bars(self, interval: str, before_ts: int) -> int:
        """Supprime les bougies plus anciennes qu'une date (garde la base compacte)."""
        with self._lock, self._db:
            cur = self._db.execute("DELETE FROM bars WHERE interval=? AND ts<?", (interval, before_ts))
        return cur.rowcount

    def bar_stats(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT symbol, interval, COUNT(*) AS n, MIN(ts) AS first, MAX(ts) AS last"
                " FROM bars GROUP BY symbol, interval ORDER BY symbol, interval"
            ).fetchall()
        return [dict(r) for r in rows]

    # -- journal des téléchargements (cache) --------------------------------
    def save_fetch(self, symbol: str, range_key: str, interval: str, start_ts: int, end_ts: int, meta: dict) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO fetches(symbol, range, interval, fetched_at, start_ts, end_ts, meta)"
                " VALUES (?,?,?,?,?,?,?)",
                (symbol, range_key, interval, time.time(), start_ts, end_ts, json.dumps(meta)),
            )

    def get_fetch(self, symbol: str, range_key: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM fetches WHERE symbol=? AND range=?", (symbol, range_key)).fetchone()
        if not row:
            return None
        out = dict(row)
        out["meta"] = json.loads(out["meta"] or "{}")
        return out

    # -- dernières cotations -------------------------------------------------
    def save_quote(self, quote: dict) -> None:
        data = {k: v for k, v in quote.items() if k != "bars"}
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO quotes(symbol, data, updated_at) VALUES (?,?,?)",
                (quote["symbol"], json.dumps(data), time.time()),
            )

    def load_quotes(self) -> dict[str, dict]:
        with self._lock:
            rows = self._db.execute("SELECT symbol, data FROM quotes").fetchall()
        return {r["symbol"]: json.loads(r["data"]) for r in rows}
