"""Génération de la version statique de l'interface (publiée sur GitHub Pages).

Le site produit contient l'interface habituelle et des fichiers JSON à la place
de l'API :

    index.html                       (marqué data-mode="static")
    static/...                       CSS, JS, Lightweight Charts
    data/watchlist.json              liste de suivi + cotations + date de génération
    data/history/<SYM>/<range>.json  historique, même format que /api/history

Un workflow GitHub Actions planifié relance la génération toutes les ~15 min.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import RANGES, STATIC_DIR
from .provider import EXCLUDED_TYPES, DataError, normalize_symbol
from .service import MarketService

# Bougies 1 min conservées dans le cache entre deux générations.
KEEP_1M_SECONDS = 10 * 86400


def safe_name(symbol: str) -> str:
    """Nom de dossier sans caractère spécial (^FCHI -> _FCHI). Même règle côté JS."""
    return re.sub(r"[^A-Za-z0-9.\-]", "_", symbol)


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


PAGES = ("index.html", "simulation.html")
ASSET_REF = re.compile(r'((?:src|href)=")(static/[^"?#]+)(")')


def _fingerprint(html: str, out: Path) -> str:
    """Ajoute ?v=<empreinte du contenu> aux CSS/JS : GitHub Pages les met en cache 10 min,
    une nouvelle version ne doit pas être confondue avec l'ancienne."""
    def repl(m: re.Match) -> str:
        path = out / m.group(2)
        if not path.is_file():
            return m.group(0)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
        return f"{m.group(1)}{m.group(2)}?v={digest}{m.group(3)}"
    return ASSET_REF.sub(repl, html)


def _copy_frontend(out: Path) -> None:
    shutil.copytree(STATIC_DIR, out / "static", ignore=shutil.ignore_patterns(*PAGES))
    marker = '<html lang="fr">'
    for page in PAGES:
        html = (STATIC_DIR / page).read_text(encoding="utf-8")
        if marker not in html:
            raise RuntimeError(f"{page} : balise <html lang=\"fr\"> introuvable")
        html = _fingerprint(html.replace(marker, '<html lang="fr" data-mode="static">', 1), out)
        (out / page).write_text(html, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")  # GitHub Pages : servir les fichiers tels quels


def build_site(out_dir: Path | str, service: MarketService, watchlist: list[tuple[str, str]],
               refresh_minutes: int = 15, workers: int = 4) -> dict:
    """Télécharge cotations + historiques et écrit le site dans ``out_dir``.

    Renvoie un résumé {symbols, ok, errors}. Un symbole en échec garde sa
    dernière version en cache (base SQLite restaurée par le workflow).
    """
    out = Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    _copy_frontend(out)

    entries: list[dict] = []
    for raw, name in watchlist:
        try:
            entries.append({"symbol": normalize_symbol(raw), "name": name})
        except ValueError:
            continue

    cached_quotes = service.storage.load_quotes()
    quotes: dict[str, dict] = {}
    errors: dict[str, str] = {}
    excluded: set[str] = set()

    def one(entry: dict) -> None:
        sym = entry["symbol"]
        try:
            q = service.refresh_quote(sym)
        except DataError as exc:
            errors[sym] = str(exc)
            q = cached_quotes.get(sym)
        if q and (q.get("type") or "").upper() in EXCLUDED_TYPES:
            excluded.add(sym)
            return
        if q:
            quotes[sym] = {k: v for k, v in q.items() if k != "bars"}
        for range_key in RANGES:
            try:
                data = service.history(sym, range_key)
            except DataError as exc:
                errors.setdefault(sym, str(exc))
                continue
            _write_json(out / "data" / "history" / safe_name(sym) / f"{range_key}.json", data)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, entries))

    now = time.time()
    watch = [{"symbol": e["symbol"], "name": e["name"], "position": i}
             for i, e in enumerate(entries) if e["symbol"] not in excluded]
    _write_json(out / "data" / "watchlist.json", {
        "generated_at": now,
        "watchlist": watch,
        "quotes": quotes,
        "status": {
            "mode": "static", "stream": "disabled", "poll_interval": refresh_minutes * 60,
            "last_poll": now, "errors": errors,
        },
    })
    service.storage.prune_bars("1m", int(now) - KEEP_1M_SECONDS)
    return {"symbols": len(watch), "ok": len(quotes), "errors": errors, "excluded": sorted(excluded)}
