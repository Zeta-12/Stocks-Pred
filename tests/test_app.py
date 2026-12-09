"""Tests hors-ligne : un fournisseur factice remplace Yahoo Finance."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from stockpred.config import DEFAULT_WATCHLIST, Settings
from stockpred.live import LiveHub
from stockpred.provider import DataError, downsample, market_state, normalize_symbol
from stockpred.server import create_app
from stockpred.service import MarketService
from stockpred.storage import Storage

NOW = int(time.time())


class FakeProvider:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail = False

    def _check(self, symbol):
        if self.fail:
            raise DataError("réseau coupé")
        if symbol.startswith("BAD"):
            raise DataError(f"Aucune donnée pour {symbol}")

    def quote(self, symbol):
        self.calls.append(("quote", symbol))
        self._check(symbol)
        bars = [{"t": NOW - 120 + 60 * i, "o": 100 + i, "h": 101 + i, "l": 99 + i, "c": 100.5 + i, "v": 10} for i in range(3)]
        return {
            "symbol": symbol, "name": f"Société {symbol}", "short_name": symbol,
            "type": "CRYPTOCURRENCY" if symbol.startswith("COIN") else "EQUITY",
            "currency": "EUR", "exchange": "Paris", "timezone": "Europe/Paris", "price_hint": 2,
            "price": 102.5, "prev_close": 100.0, "change": 2.5, "change_pct": 2.5,
            "open": 100, "day_high": 103, "day_low": 99, "volume": 30, "year_high": 120, "year_low": 80,
            "market_time": NOW, "market_open": NOW - 3600, "market_close": NOW + 3600, "market_state": "open",
            "spark": [[b["t"], b["c"]] for b in bars], "source": "poll", "updated_at": time.time(),
            "bars": bars,
        }

    def history(self, symbol, period, interval):
        self.calls.append(("history", symbol, period, interval))
        self._check(symbol)
        bars = [{"t": NOW - 86400 * (5 - i), "d": f"2026-01-0{i + 1}", "o": 10, "h": 11, "l": 9, "c": 10 + i, "v": 5} for i in range(5)]
        return {"meta": {"symbol": symbol, "name": symbol, "currency": "EUR", "price_hint": 2}, "bars": bars}

    def search(self, query, limit=10):
        return [{"symbol": "MC.PA", "name": "LVMH", "exchange": "Paris", "type": "Equity"}]


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def client(tmp_path, provider):
    app = create_app(Settings(db_path=tmp_path / "t.db", live=False), provider=provider)
    with TestClient(app) as c:
        yield c


# -- fonctions utilitaires ------------------------------------------------------
def test_normalize_symbol():
    assert normalize_symbol(" ^fchi ") == "^FCHI"
    assert normalize_symbol("mc.pa") == "MC.PA"
    assert normalize_symbol("eurusd=x") == "EURUSD=X"
    with pytest.raises(ValueError):
        normalize_symbol("DROP TABLE;")


def test_downsample_keeps_last_point():
    pts = [[i, float(i)] for i in range(500)]
    out = downsample(pts, 80)
    assert len(out) == 80 and out[0] == pts[0] and out[-1] == pts[-1]


def test_market_state():
    assert market_state(100, 200, now=150) == "open"
    assert market_state(100, 200, now=250) == "closed"
    assert market_state(None, 200) == "unknown"


# -- stockage ------------------------------------------------------------------------
def test_storage_seed_and_watchlist(tmp_path):
    s = Storage(tmp_path / "a.db")
    assert [w["symbol"] for w in s.watchlist()] == [sym for sym, _ in DEFAULT_WATCHLIST]
    assert s.add_symbol("TTE.PA", "TotalEnergies")
    assert not s.add_symbol("TTE.PA")
    assert s.remove_symbol("^FCHI")
    s.close()
    # pas de ré-initialisation de la liste au redémarrage
    s2 = Storage(tmp_path / "a.db")
    symbols = s2.symbols()
    assert "^FCHI" not in symbols and symbols[-1] == "TTE.PA"


def test_storage_bars_upsert(tmp_path):
    s = Storage(tmp_path / "b.db", seed=False)
    s.save_bars("X", "1d", [{"t": 1, "c": 1.0}, {"t": 2, "c": 2.0}])
    s.save_bars("X", "1d", [{"t": 2, "c": 2.5}, {"t": 3, "c": 3.0}])
    bars = s.load_bars("X", "1d")
    assert [(b["t"], b["c"]) for b in bars] == [(1, 1.0), (2, 2.5), (3, 3.0)]
    assert [b["t"] for b in s.load_bars("X", "1d", 2, 2)] == [2]


# -- service (cache) ---------------------------------------------------------------------
def test_history_cache_and_stale_fallback(tmp_path, provider):
    svc = MarketService(provider, Storage(tmp_path / "c.db", seed=False))
    first = svc.history("AAPL", "1y")
    assert first["source"] == "network" and len(first["bars"]) == 5
    second = svc.history("AAPL", "1y")
    assert second["source"] == "cache" and second["bars"] == first["bars"]
    assert sum(1 for c in provider.calls if c[0] == "history") == 1
    provider.fail = True
    stale = svc.history("AAPL", "1y", force=True)
    assert stale["stale"] is True and len(stale["bars"]) == 5
    with pytest.raises(DataError):
        svc.history("MSFT", "1y")


def test_intraday_history_comes_from_quote(tmp_path, provider):
    svc = MarketService(provider, Storage(tmp_path / "d.db", seed=False))
    h = svc.history("AIR.PA", "1d")
    assert h["interval"] == "1m" and len(h["bars"]) == 3
    assert h["meta"]["prev_close"] == 100.0


# -- API -------------------------------------------------------------------------------------
def test_api_watchlist_add_remove(client):
    r = client.get("/api/watchlist")
    assert r.status_code == 200 and len(r.json()["watchlist"]) == len(DEFAULT_WATCHLIST)
    r = client.post("/api/watchlist", json={"symbol": "tte.pa"})
    assert r.status_code == 201 and r.json()["symbol"] == "TTE.PA"
    assert client.post("/api/watchlist", json={"symbol": "TTE.PA"}).status_code == 409
    assert client.post("/api/watchlist", json={"symbol": "BADSYM"}).status_code == 404
    assert client.post("/api/watchlist", json={"symbol": "COIN-USD"}).status_code == 400
    assert client.post("/api/watchlist", json={"symbol": "a b"}).status_code == 400
    assert client.delete("/api/watchlist/TTE.PA").status_code == 200
    assert client.delete("/api/watchlist/TTE.PA").status_code == 404


def test_api_history_and_export(client):
    r = client.get("/api/history/%5EFCHI", params={"range": "1y"})
    assert r.status_code == 200
    body = r.json()
    assert body["symbol"] == "^FCHI" and body["interval"] == "1d" and len(body["bars"]) == 5
    assert client.get("/api/history/AAPL", params={"range": "2w"}).status_code == 400
    r = client.get("/api/export/AAPL", params={"range": "1y"})
    assert r.status_code == 200 and r.text.splitlines()[0].startswith("timestamp_utc;date")
    assert len(r.text.splitlines()) == 6


def test_api_search_and_index(client):
    assert client.get("/api/search", params={"q": "lvmh"}).json()["results"][0]["symbol"] == "MC.PA"
    r = client.get("/")
    assert r.status_code == 200 and "Marchés en direct" in r.text
    assert client.get("/static/vendor/lightweight-charts.standalone.production.js").status_code == 200


def test_websocket_snapshot(client):
    with client.websocket_connect("/ws") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "snapshot" and len(msg["watchlist"]) == len(DEFAULT_WATCHLIST)


# -- hub temps réel -----------------------------------------------------------------------------
def test_hub_tick_and_poll_merge(tmp_path, provider):
    svc = MarketService(provider, Storage(tmp_path / "e.db"))
    hub = LiveHub(svc, poll_interval=30, stream=False)
    q = svc.refresh_quote("^FCHI")
    hub._merge_quote(q)
    update = hub.apply_tick({"id": "^FCHI", "price": 110.0, "time": str((NOW + 30) * 1000)})
    assert update["price"] == 110.0 and update["change_pct"] == pytest.approx(10.0)
    assert hub.quotes["^FCHI"]["day_high"] == 110.0
    # un tick plus ancien est ignoré
    assert hub.apply_tick({"id": "^FCHI", "price": 90.0, "time": str((NOW - 600) * 1000)}) is None
    # un polling plus ancien que le dernier tick conserve le cours temps réel
    merged = hub._merge_quote(svc.refresh_quote("^FCHI"))
    assert merged["price"] == 110.0 and merged["source"] == "stream"
    # symbole inconnu
    assert hub.apply_tick({"id": "ZZZ", "price": 1.0, "time": "0"}) is None


# -- version statique (GitHub Pages) ------------------------------------------------------------
def test_build_static_site(tmp_path, provider):
    import json
    import re

    from stockpred.config import RANGES
    from stockpred.static_site import build_site, safe_name

    svc = MarketService(provider, Storage(tmp_path / "s.db", seed=False))
    out = tmp_path / "_site"
    summary = build_site(out, svc, [("^FCHI", "CAC 40"), ("BADSYM", "Erreur"), ("COIN-USD", "Crypto")])
    assert summary["ok"] == 1 and "BADSYM" in summary["errors"] and summary["excluded"] == ["COIN-USD"]

    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'data-mode="static"' in html and re.search(r'src="static/app\.js\?v=[0-9a-f]{10}"', html)
    assert re.search(r'href="static/app\.css\?v=[0-9a-f]{10}"', html)
    sim_html = (out / "simulation.html").read_text(encoding="utf-8")
    assert re.search(r'src="static/sim\.js\?v=[0-9a-f]{10}"', sim_html) and 'data-mode="static"' in sim_html
    assert (out / "static" / "app.js").exists() and (out / ".nojekyll").exists()
    assert not (out / "static" / "index.html").exists()

    data = json.loads((out / "data" / "watchlist.json").read_text(encoding="utf-8"))
    assert [w["symbol"] for w in data["watchlist"]] == ["^FCHI", "BADSYM"]
    assert data["quotes"]["^FCHI"]["price"] == 102.5 and "bars" not in data["quotes"]["^FCHI"]
    assert data["status"]["mode"] == "static"

    assert safe_name("^FCHI") == "_FCHI" and safe_name("EURUSD=X") == "EURUSD_X" and safe_name("MC.PA") == "MC.PA"
    for r in RANGES:
        h = json.loads((out / "data" / "history" / "_FCHI" / f"{r}.json").read_text(encoding="utf-8"))
        assert h["symbol"] == "^FCHI" and h["range"] == r and h["bars"]
    assert not (out / "data" / "history" / "BADSYM").exists()


def test_load_watchlist_file(tmp_path):
    from stockpred.config import load_watchlist

    f = tmp_path / "w.json"
    f.write_text('[{"symbol": "^FCHI", "name": "CAC 40"}, "AAPL"]', encoding="utf-8")
    assert load_watchlist(f) == [("^FCHI", "CAC 40"), ("AAPL", "AAPL")]
    assert load_watchlist(tmp_path / "absent.json") == list(DEFAULT_WATCHLIST)


def test_prune_bars(tmp_path):
    s = Storage(tmp_path / "p.db", seed=False)
    s.save_bars("X", "1m", [{"t": 10, "c": 1.0}, {"t": 20, "c": 2.0}])
    assert s.prune_bars("1m", 15) == 1
    assert [b["t"] for b in s.load_bars("X", "1m")] == [20]


def test_simulation_page_is_served(client):
    r = client.get("/simulation.html")
    assert r.status_code == 200 and "static/sim.js" in r.text
    assert client.get("/data/sim/summary.json").status_code in (200, 404)
    assert client.get("/data/sim/state.json").status_code == 404
