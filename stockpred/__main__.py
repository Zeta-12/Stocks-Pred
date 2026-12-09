"""Ligne de commande.

    python -m stockpred serve                 # interface web sur http://127.0.0.1:8000
    python -m stockpred quote ^FCHI AAPL      # cours actuels
    python -m stockpred history ^FCHI -r 5y   # télécharge et stocke l'historique
    python -m stockpred history MC.PA -r 1y --csv lvmh.csv
    python -m stockpred watchlist add AIR.PA  # gère la liste de suivi
    python -m stockpred db                    # contenu de la base locale
    python -m stockpred build-static          # version statique pour GitHub Pages (dossier _site)
    python -m stockpred simulate              # une étape de la compétition de trading (data/sim)
    python -m stockpred backtest              # rejoue la stratégie de chaque modèle sur l'historique
"""

from __future__ import annotations

import argparse
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from .config import RANGES, WATCHLIST_FILE, Settings


def _fmt(value, digits=2) -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}".replace(",", " ")


def _service(settings: Settings):
    from .provider import YahooProvider
    from .service import MarketService
    from .storage import Storage

    return MarketService(YahooProvider(), Storage(settings.db_path))


def cmd_serve(args, settings: Settings) -> None:
    import uvicorn

    from .server import create_app

    settings.poll_interval = args.poll
    settings.stream = not args.no_stream
    url = f"http://{args.host}:{args.port}"
    print(f"Interface : {url}   (Ctrl+C pour arrêter)")
    if args.open:
        import threading

        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="warning")


def cmd_quote(args, settings: Settings) -> None:
    svc = _service(settings)
    for raw in args.symbols:
        try:
            q = svc.refresh_quote(raw.upper())
        except Exception as exc:
            print(f"{raw:<10} erreur : {exc}")
            continue
        pct = q.get("change_pct")
        when = datetime.fromtimestamp(q["market_time"]).strftime("%d/%m %H:%M") if q.get("market_time") else "—"
        state = "ouvert" if q.get("market_state") == "open" else "fermé"
        print(f"{q['symbol']:<10} {q['short_name'][:28]:<28} {_fmt(q['price'], q.get('price_hint', 2)):>14} "
              f"{q.get('currency') or '':<4} {(f'{pct:+.2f} %' if pct is not None else '—'):>9}  {when}  {state}")


def cmd_history(args, settings: Settings) -> None:
    svc = _service(settings)
    data = svc.history(args.symbol, args.range, force=True)
    bars = data["bars"]
    first, last = bars[0], bars[-1]
    perf = (last["c"] / first["c"] - 1) * 100 if first["c"] else 0
    fmt = "%d/%m/%Y" if data["interval"] in ("1d", "1wk", "1mo") else "%d/%m/%Y %H:%M"
    print(f"{data['symbol']} — {data['meta'].get('name')} — {len(bars)} bougies {data['interval']} "
          f"stockées dans {settings.db_path}")
    print(f"  du {datetime.fromtimestamp(first['t']).strftime(fmt)} ({_fmt(first['c'])}) "
          f"au {datetime.fromtimestamp(last['t']).strftime(fmt)} ({_fmt(last['c'])}) : {perf:+.2f} %")
    if args.csv:
        Path(args.csv).write_text(svc.history_csv(args.symbol, args.range), encoding="utf-8")
        print(f"  CSV écrit : {args.csv}")


def cmd_watchlist(args, settings: Settings) -> None:
    from .storage import Storage

    if args.action == "list":
        for w in Storage(settings.db_path).watchlist():
            print(f"{w['symbol']:<12} {w['name'] or ''}")
    elif args.action == "add":
        svc = _service(settings)
        for raw in args.symbols:
            try:
                q = svc.add_to_watchlist(raw)
                print(f"Ajouté : {q['symbol']} ({q['short_name']})")
            except FileExistsError:
                print(f"Déjà suivi : {raw}")
            except Exception as exc:
                print(f"Impossible d'ajouter {raw} : {exc}")
    elif args.action == "remove":
        store = Storage(settings.db_path)
        for raw in args.symbols:
            print(("Retiré : " if store.remove_symbol(raw.upper()) else "Absent : ") + raw.upper())


def cmd_build_static(args, settings: Settings) -> None:
    from .config import load_watchlist
    from .static_site import build_site

    svc = _service(settings)
    watchlist = load_watchlist(args.watchlist)
    started = time.time()
    try:
        summary = build_site(args.out, svc, watchlist, refresh_minutes=args.refresh)
    finally:
        svc.storage.close()
    print(f"Site généré dans {args.out} : {summary['ok']}/{summary['symbols']} cotations "
          f"en {time.time() - started:.0f} s")
    for sym, err in summary["errors"].items():
        print(f"  ! {sym} : {err}")
    for sym in summary["excluded"]:
        print(f"  - {sym} ignoré (type d'actif non pris en charge)")
    if summary["symbols"] and summary["ok"] == 0:
        # Aucune donnée : on échoue pour ne pas publier une page vide (la précédente reste en ligne).
        sys.exit("Aucune cotation récupérée.")


def _eur(v: float) -> str:
    return f"{v:,.2f} €".replace(",", " ").replace(".", ",")


def cmd_simulate(args, settings: Settings) -> None:
    from .sim.engine import SimConfig, run_step

    svc = _service(settings)
    cfg = SimConfig.load(args.config)
    try:
        s = run_step(svc, cfg, args.state, site_dir=args.site, force_decision=args.force,
                     watchlist_file=args.watchlist)
    finally:
        svc.storage.close()
    status = "en cours" if s["status"] == "running" else "terminée"
    b = s["benchmark"]
    print(f"Compétition « {s['id']} » {status}, {s['decisions']} décisions — "
          f"référence {_eur(b['equity'])} ({b['return_pct']:+.2f} %)")
    for a in sorted(s["agents"], key=lambda a: a["rank"]):
        print(f"  {a['rank']}. {a['name']:<24} {_eur(a['equity']):>12} ({a['return_pct']:+.2f} %)  "
              f"{len(a['positions'])} positions, {a['trades_count']} ordres, frais {_eur(a['fees_paid'])}")
        for t in a["trades"]:
            if t["t"] == s["generated_at"]:
                side = "ACHAT" if t["side"] == "buy" else "VENTE"
                print(f"       {side:<5} {t['symbol']:<10} {_eur(t['value_eur']):>12}  {t['reason']}")
    for e in s["errors"]:
        if e["t"] == s["generated_at"]:
            print(f"  ! {e.get('agent') or 'général'} : {e['error']}")


def cmd_backtest(args, settings: Settings) -> None:
    from .sim.backtest import run_backtest
    from .sim.engine import SimConfig, hourly_history, market_context
    from .sim.features import build_dataset
    from .sim.model import MODELS

    cfg = SimConfig.load(args.config)
    kinds = args.model or cfg.models
    unknown = [k for k in kinds if k not in MODELS]
    if unknown:
        raise SystemExit(f"Modèle inconnu : {', '.join(unknown)} (disponibles : {', '.join(MODELS)})")
    svc = _service(settings)
    now = time.time()
    symbols = [s for s, _ in cfg.universe_list(args.watchlist)]
    _, factors, _ = market_context(svc, symbols, now)
    data = build_dataset({s: hourly_history(svc, s, now) for s in symbols})
    svc.storage.close()
    day = lambda t: time.strftime("%d/%m/%Y", time.gmtime(t))  # noqa: E731
    for i, kind in enumerate(kinds):
        bt = run_backtest(data, factors, cfg.strategy, cfg.capital, kind=kind)
        m = bt["metrics"]
        if i == 0:
            print(f"Backtest du {day(bt['period_start'])} au {day(bt['period_end'])} "
                  f"(modèles entraînés sur {bt['train_rows']} exemples antérieurs)")
            print(f"  {'Référence':<24} {_eur(bt['bench_final']):>12} ({bt['bench_return_pct']:+.2f} %), "
                  f"creux max {bt['bench_max_drawdown_pct']:.1f} %")
        print(f"  {MODELS[kind].name:<24} {_eur(bt['equity_final']):>12} ({bt['return_pct']:+.2f} %), "
              f"creux max {bt['max_drawdown_pct']:.1f} %, {bt['trades']} ordres, frais {_eur(bt['fees_eur'])} | "
              f"{m['accuracy'] * 100:.1f} % justes, AUC {m['auc']:.3f}")


def cmd_db(args, settings: Settings) -> None:
    from .storage import Storage

    rows = Storage(settings.db_path).bar_stats()
    if not rows:
        print("Base vide.")
    for r in rows:
        first = time.strftime("%d/%m/%Y", time.localtime(r["first"]))
        last = time.strftime("%d/%m/%Y %H:%M", time.localtime(r["last"]))
        print(f"{r['symbol']:<12} {r['interval']:<4} {r['n']:>7} bougies   {first} → {last}")


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="stockpred", description="Cours de bourse : récupération, historique, interface web en direct.")
    parser.add_argument("--db", type=Path, help="chemin de la base SQLite (défaut : data/stocks.db)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("serve", help="lance l'interface web en direct")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--poll", type=float, default=Settings().poll_interval, help="intervalle de polling en secondes (défaut 30)")
    p.add_argument("--no-stream", action="store_true", help="désactive le flux temps réel Yahoo (polling seul)")
    p.add_argument("--open", action="store_true", help="ouvre le navigateur")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("quote", help="affiche les cours actuels")
    p.add_argument("symbols", nargs="+")
    p.set_defaults(func=cmd_quote)

    p = sub.add_parser("history", help="télécharge et stocke l'historique")
    p.add_argument("symbol")
    p.add_argument("-r", "--range", default="1y", choices=list(RANGES))
    p.add_argument("--csv", help="exporte aussi en CSV")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("watchlist", help="gère la liste de suivi")
    p.add_argument("action", choices=["list", "add", "remove"])
    p.add_argument("symbols", nargs="*")
    p.set_defaults(func=cmd_watchlist)

    p = sub.add_parser("build-static", help="génère la version statique (GitHub Pages)")
    p.add_argument("--out", type=Path, default=Path("_site"), help="dossier de sortie (défaut : _site)")
    p.add_argument("--watchlist", type=Path, default=WATCHLIST_FILE, help="fichier de liste de suivi (défaut : watchlist.json)")
    p.add_argument("--refresh", type=int, default=15, help="fréquence de mise à jour annoncée, en minutes")
    p.set_defaults(func=cmd_build_static)

    p = sub.add_parser("simulate", help="exécute une étape de la compétition de trading")
    p.add_argument("--state", type=Path, default=Path("data/sim"), help="dossier de l'état (défaut : data/sim)")
    p.add_argument("--config", type=Path, default=Path("simulation.json"))
    p.add_argument("--watchlist", type=Path, default=WATCHLIST_FILE)
    p.add_argument("--site", type=Path, help="copie aussi le résumé dans ce site statique")
    p.add_argument("--force", action="store_true", help="force une décision même si la dernière est récente")
    p.set_defaults(func=cmd_simulate)

    p = sub.add_parser("backtest", help="rejoue la stratégie sur la fin de l'historique")
    p.add_argument("--config", type=Path, default=Path("simulation.json"))
    p.add_argument("--watchlist", type=Path, default=WATCHLIST_FILE)
    p.add_argument("--model", action="append",
                   help="modèle à tester : gbm, logit, forest, mlp, knn (répétable ; défaut : ceux de la configuration)")
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("db", help="résume l'historique stocké localement")
    p.set_defaults(func=cmd_db)

    args = parser.parse_args(argv)
    settings = Settings()
    if args.db:
        settings.db_path = args.db
    try:
        args.func(args, settings)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
