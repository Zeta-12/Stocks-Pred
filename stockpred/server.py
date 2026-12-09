"""Serveur web : API REST, WebSocket temps réel et interface statique."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .config import RANGES, STATIC_DIR, Settings
from .live import LiveHub
from .provider import DataError, Provider, normalize_symbol
from .service import MarketService
from .storage import Storage


class AddSymbol(BaseModel):
    symbol: str


def _quiet_connection_resets() -> None:
    """Sous Windows, la boucle Proactor journalise une trace complète à chaque
    navigateur qui ferme brutalement sa connexion : sans gravité, on l'ignore."""
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()

    def handler(loop, context):
        if isinstance(context.get("exception"), ConnectionResetError):
            return
        if previous:
            previous(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(handler)


def create_app(settings: Settings | None = None, provider: Provider | None = None) -> FastAPI:
    settings = settings or Settings()
    if provider is None:
        from .provider import YahooProvider

        provider = YahooProvider()
    storage = Storage(settings.db_path)
    service = MarketService(provider, storage)
    hub = LiveHub(service, settings.poll_interval, settings.stream)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _quiet_connection_resets()
        if settings.live:
            await hub.start()
        yield
        await hub.stop()
        storage.close()

    app = FastAPI(title="Stocks Pred — marchés en direct", lifespan=lifespan)
    app.state.service = service
    app.state.hub = hub

    def symbol_or_400(raw: str) -> str:
        try:
            return normalize_symbol(raw)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    # -- liste de suivi -------------------------------------------------------
    @app.get("/api/watchlist")
    def get_watchlist():
        return {"watchlist": storage.watchlist(), "quotes": hub.quotes, "status": hub.status}

    @app.post("/api/watchlist", status_code=201)
    async def add_watchlist(body: AddSymbol):
        symbol = symbol_or_400(body.symbol)
        try:
            quote = await run_in_threadpool(service.add_to_watchlist, symbol)
        except FileExistsError:
            raise HTTPException(409, f"{symbol} est déjà suivi.")
        except PermissionError as exc:
            raise HTTPException(400, str(exc))
        except DataError as exc:
            raise HTTPException(404, f"Symbole introuvable ou sans cotation : {symbol}") from exc
        await hub.watchlist_changed(added=quote)
        return {"symbol": symbol, "quote": hub.quotes.get(symbol)}

    @app.delete("/api/watchlist/{symbol}")
    async def remove_watchlist(symbol: str):
        symbol = symbol_or_400(symbol)
        if not storage.remove_symbol(symbol):
            raise HTTPException(404, f"{symbol} n'est pas dans la liste.")
        await hub.watchlist_changed()
        return {"removed": symbol}

    # -- données --------------------------------------------------------------
    @app.get("/api/quote/{symbol}")
    def get_quote(symbol: str, refresh: bool = False):
        symbol = symbol_or_400(symbol)
        if not refresh and symbol in hub.quotes:
            return hub.quotes[symbol]
        try:
            return service.refresh_quote(symbol)
        except DataError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/history/{symbol}")
    def get_history(symbol: str, range: str = Query("1d"), refresh: bool = False):
        symbol = symbol_or_400(symbol)
        if range not in RANGES:
            raise HTTPException(400, f"Période inconnue. Valeurs possibles : {', '.join(RANGES)}")
        try:
            return service.history(symbol, range, force=refresh)
        except DataError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/export/{symbol}")
    def export_csv(symbol: str, range: str = Query("1y")):
        symbol = symbol_or_400(symbol)
        if range not in RANGES:
            raise HTTPException(400, "Période inconnue.")
        try:
            text = service.history_csv(symbol, range)
        except DataError as exc:
            raise HTTPException(404, str(exc)) from exc
        filename = f"{symbol.replace('^', '').replace('=', '')}_{range}.csv"
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/api/search")
    def search(q: str = Query("", max_length=50)):
        try:
            return {"results": service.search(q)}
        except DataError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.get("/api/status")
    def status():
        return {"status": hub.status, "clients": len(hub.clients), "ranges": list(RANGES)}

    # -- temps réel -----------------------------------------------------------
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await hub.connect(ws)
        try:
            while True:
                await ws.receive_text()  # le client n'envoie que des pings
        except WebSocketDisconnect:
            pass
        finally:
            hub.disconnect(ws)

    # -- interface ------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    # -- simulation de trading (résumé écrit par « python -m stockpred simulate ») -------
    @app.get("/simulation.html", include_in_schema=False)
    def simulation_page():
        return FileResponse(STATIC_DIR / "simulation.html", headers={"Cache-Control": "no-cache"})

    @app.get("/data/sim/summary.json", include_in_schema=False)
    def simulation_summary():
        from .sim.engine import DEFAULT_STATE_DIR

        path = DEFAULT_STATE_DIR / "summary.json"
        if not path.exists():
            raise HTTPException(404, "Aucune simulation locale : lancez « python -m stockpred simulate ».")
        return FileResponse(path, headers={"Cache-Control": "no-cache"})

    return app
