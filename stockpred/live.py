"""Diffusion des cours en direct.

Deux sources alimentent les cotations :
  * un polling périodique (une requête 1j/1min par symbole) : cotation complète,
    séance du jour stockée en base, mini-graphique ;
  * le flux temps réel de Yahoo (WebSocket, messages protobuf) : chaque tick met
    à jour le cours entre deux pollings.

Les navigateurs connectés reçoivent les mises à jour sur ``/ws``.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from .provider import num
from .service import MarketService

log = logging.getLogger(__name__)

STREAM_URL = "wss://streamer.finance.yahoo.com/?version=2"
HEARTBEAT = 15  # Yahoo attend un renouvellement régulier de l'abonnement


def decode_tick(payload: str) -> dict:
    from google.protobuf.json_format import MessageToDict
    from yfinance.pricing_pb2 import PricingData

    msg = PricingData()
    msg.ParseFromString(base64.b64decode(payload))
    return MessageToDict(msg, preserving_proto_field_name=True)


class LiveHub:
    def __init__(self, service: MarketService, poll_interval: float = 30.0, stream: bool = True) -> None:
        self.service = service
        self.poll_interval = max(5.0, poll_interval)
        self.stream_enabled = stream
        self.quotes: dict[str, dict] = service.storage.load_quotes()
        self.clients: set = set()
        self.status = {
            "stream": "connecting" if stream else "disabled",
            "poll_interval": self.poll_interval,
            "last_poll": None,
            "errors": {},
        }
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="yahoo")
        self._tasks: list[asyncio.Task] = []
        self._ws = None
        self._subscribed: set[str] = set()

    # -- cycle de vie -----------------------------------------------------------
    async def start(self) -> None:
        self._tasks.append(asyncio.create_task(self._poll_loop(), name="poll"))
        if self.stream_enabled:
            self._tasks.append(asyncio.create_task(self._stream_loop(), name="stream"))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)

    # -- clients navigateur ---------------------------------------------------
    def snapshot(self) -> dict:
        return {
            "type": "snapshot",
            "watchlist": self.service.storage.watchlist(),
            "quotes": self.quotes,
            "status": self.status,
        }

    async def connect(self, ws) -> None:
        await ws.accept()
        self.clients.add(ws)
        await ws.send_text(json.dumps(self.snapshot()))

    def disconnect(self, ws) -> None:
        self.clients.discard(ws)

    async def broadcast(self, message: dict) -> None:
        if not self.clients:
            return
        text = json.dumps(message)

        async def send(ws):
            try:
                await asyncio.wait_for(ws.send_text(text), timeout=5)
            except Exception:
                self.clients.discard(ws)

        await asyncio.gather(*(send(ws) for ws in list(self.clients)))

    async def _broadcast_status(self) -> None:
        await self.broadcast({"type": "status", "data": self.status})

    # -- liste de suivi -------------------------------------------------------
    async def watchlist_changed(self, added: dict | None = None) -> None:
        symbols = set(self.service.storage.symbols())
        for sym in list(self.quotes):
            if sym not in symbols:
                self.quotes.pop(sym, None)
        if added:
            self._merge_quote(added)
        await self.broadcast({"type": "watchlist", "watchlist": self.service.storage.watchlist(),
                              "quotes": self.quotes})
        await self._sync_subscriptions()

    # -- polling --------------------------------------------------------------
    async def _poll_loop(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Erreur pendant le polling")
            await asyncio.sleep(self.poll_interval)

    async def poll_once(self) -> None:
        loop = asyncio.get_running_loop()
        symbols = self.service.storage.symbols()

        async def one(sym: str):
            try:
                q = await loop.run_in_executor(self._executor, self.service.refresh_quote, sym)
            except Exception as exc:
                self.status["errors"][sym] = str(exc)
                log.warning("Cotation indisponible pour %s : %s", sym, exc)
                return
            self.status["errors"].pop(sym, None)
            if sym in self.service.storage.symbols():
                merged = self._merge_quote(q)
                await self.broadcast({"type": "quote", "data": merged})

        await asyncio.gather(*(one(s) for s in symbols))
        self.status["last_poll"] = time.time()
        await self._broadcast_status()

    def _merge_quote(self, q: dict) -> dict:
        """Fusionne une cotation pollée ; un tick temps réel plus récent garde la priorité."""
        q = {k: v for k, v in q.items() if k != "bars"}
        old = self.quotes.get(q["symbol"])
        if old and old.get("source") == "stream" and (old.get("market_time") or 0) > (q.get("market_time") or 0):
            for key in ("price", "change", "change_pct", "market_time", "source"):
                q[key] = old.get(key)
        self.quotes[q["symbol"]] = q
        return q

    # -- flux temps réel ------------------------------------------------------
    async def _stream_loop(self) -> None:
        from websockets.asyncio.client import connect

        backoff = 2.0
        while True:
            self.status["stream"] = "connecting"
            await self._broadcast_status()
            try:
                async with connect(STREAM_URL, open_timeout=15, ping_interval=20) as ws:
                    self._ws = ws
                    self._subscribed = set()
                    await self._sync_subscriptions()
                    self.status["stream"] = "connected"
                    await self._broadcast_status()
                    backoff = 2.0
                    heartbeat = asyncio.create_task(self._heartbeat(ws))
                    try:
                        async for raw in ws:
                            await self._on_stream_message(raw)
                    finally:
                        heartbeat.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Flux temps réel interrompu : %s", exc)
            finally:
                self._ws = None
            self.status["stream"] = "error"
            await self._broadcast_status()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    async def _heartbeat(self, ws) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT)
            if self._subscribed:
                await ws.send(json.dumps({"subscribe": sorted(self._subscribed)}))

    async def _sync_subscriptions(self) -> None:
        ws = self._ws
        if ws is None:
            return
        wanted = set(self.service.storage.symbols())
        gone = self._subscribed - wanted
        try:
            if gone:
                await ws.send(json.dumps({"unsubscribe": sorted(gone)}))
            if wanted:
                await ws.send(json.dumps({"subscribe": sorted(wanted)}))
            self._subscribed = wanted
        except Exception as exc:
            log.warning("Abonnement au flux impossible : %s", exc)

    async def _on_stream_message(self, raw) -> None:
        try:
            tick = decode_tick(json.loads(raw).get("message", ""))
        except Exception:
            return
        update = self.apply_tick(tick)
        if update:
            await self.broadcast({"type": "tick", "data": update})

    def apply_tick(self, tick: dict) -> dict | None:
        sym = tick.get("id")
        price = num(tick.get("price"))
        q = self.quotes.get(sym)
        if q is None or price is None:
            return None
        t = int(num(tick.get("time")) or time.time() * 1000) // 1000
        if q.get("market_time") and t < q["market_time"]:
            return None
        prev = q.get("prev_close")
        change = num(tick.get("change"))
        pct = num(tick.get("change_percent"))
        if prev and (change is None or pct is None):
            change, pct = price - prev, (price - prev) / prev * 100
        q.update(price=price, market_time=t, source="stream",
                 change=change if change is not None else q.get("change"),
                 change_pct=pct if pct is not None else q.get("change_pct"))
        if q.get("day_high") is None or price > q["day_high"]:
            q["day_high"] = price
        if q.get("day_low") is None or price < q["day_low"]:
            q["day_low"] = price
        vol = num(tick.get("day_volume"))
        if vol:
            q["volume"] = vol
        return {k: q.get(k) for k in ("symbol", "price", "change", "change_pct", "market_time",
                                      "day_high", "day_low", "volume", "source")}
