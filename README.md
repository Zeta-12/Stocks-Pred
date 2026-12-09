# Stocks Pred — marchés en direct

Outil local qui récupère les cours des indices et des actions (Yahoo Finance via `yfinance`),
conserve leur historique dans une base SQLite et les affiche en direct dans une interface web.

## Démarrage rapide

```powershell
# une seule fois : environnement + dépendances
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# lancer l'interface (ouvre le navigateur)
.\start.ps1
# ou : .\.venv\Scripts\python.exe -m stockpred serve --open
```

L'interface est servie sur <http://127.0.0.1:8000>.

## Ce que fait l'interface

- **Liste de suivi** : une carte par symbole avec le cours, la variation du jour et la courbe de la séance.
  Les cours clignotent à chaque mise à jour. `+ Ajouter un symbole` ouvre une recherche par nom ou par symbole.
  Le `✕` d'une carte la retire de la liste.
- **Cours** : graphique du symbole sélectionné sur 1 J, 5 J, 1 M, 6 M, YTD, 1 A, 5 A ou Max. En 1 J, la séance
  s'affiche jusqu'à la clôture et la ligne pointillée marque la clôture de la veille. Le survol affiche la valeur et la variation.
- **Comparaison** : jusqu'à 8 séries sur un même axe, en % de variation depuis le début de la période
  (base 100). Chaque série garde sa couleur tant qu'elle reste dans la comparaison.
- **Tableau** : les bougies OHLCV de la période (la plus récente en premier). `Exporter CSV` télécharge le même contenu.
- **Panneau Séance** : ouverture, plus haut et plus bas, clôture de la veille, extrêmes sur 52 semaines, volume, place, devise.
- Thème clair / sombre (bouton en haut à droite, sinon le réglage du système).

## Le temps réel

| Source | Rôle |
|---|---|
| Flux WebSocket Yahoo (`streamer.finance.yahoo.com`) | ticks en direct, poussés au navigateur dès réception |
| Polling toutes les 30 s (1 requête 1j/1min par symbole) | cotation complète, séance du jour stockée en base, mini-courbes |

Le navigateur reçoit les mises à jour sur `/ws`. L'indicateur en haut à droite affiche
« Temps réel » (flux actif), « Actualisation toutes les 30 s » (polling seul) ou « Hors ligne ».

> Certaines places (Euronext Paris, Xetra…) sont **différées d'environ 15 minutes** chez Yahoo :
> l'en-tête l'indique (« Marché ouvert · différé ~15 min »).

## Historique local

Toutes les bougies téléchargées sont conservées dans `data/stocks.db` (SQLite). Une période déjà
téléchargée est relue depuis la base tant qu'elle est récente : 1 min pour 1 J, 5 min pour 5 J,
15 min pour 1 M, 1 h pour les périodes en données quotidiennes, plusieurs heures au-delà. Si Yahoo ne répond pas, la dernière version
stockée est servie (indiquée « cache local (Yahoo injoignable) »).

| Période | Granularité |
|---|---|
| 1 J | 1 min |
| 5 J | 15 min |
| 1 M | 1 h |
| 6 M, YTD, 1 A | quotidienne |
| 5 A | hebdomadaire |
| Max | mensuelle |

## Version en ligne (GitHub Pages)

Le workflow [.github/workflows/pages.yml](.github/workflows/pages.yml) publie une version statique de
l'interface, accessible en permanence sans serveur : <https://zeta-12.github.io/Stocks-Pred/>.

- **Mise à jour** : toutes les 15 min de 08:00 à 22:59 (heure de Paris) en semaine, toutes les heures la nuit
  (séance asiatique), et une fois le samedi. Les horaires se règlent dans le bloc `schedule` du workflow (en UTC).
  GitHub peut retarder les exécutions planifiées de plusieurs minutes.
- **Contenu** : mêmes écrans que la version locale. La page relit les données publiées chaque minute et se met à
  jour seule quand une nouvelle génération est en ligne. Pas de flux temps réel.
- **Liste de suivi** : fichier [watchlist.json](watchlist.json). Modifiez-le et poussez sur `main` : la page est
  régénérée aussitôt.
- **Historique** : la base SQLite est conservée entre deux exécutions par le cache d'Actions.
  Seules les données expirées sont retéléchargées.

Mise en route (une fois) :

1. **Settings → Pages → Build and deployment → Source : GitHub Actions.**
2. GitHub Pages gratuit exige un dépôt **public** (ou un compte GitHub Pro pour un dépôt privé). Dans les deux cas,
   la page publiée est publique.
3. Lancer une première publication : **Actions → Publier la page → Run workflow** (ou pousser sur `main`).

Consommation : environ 1 500 exécutions par mois, de 1 à 2 minutes chacune, soit 1 500 à 3 000 minutes d'Actions.
C'est gratuit et illimité sur un dépôt public. Un dépôt privé dispose de 2 000 min/mois (3 000 avec Pro) : passez
alors le premier cron à `*/30`. Sur un dépôt public, GitHub suspend les workflows planifiés après 60 jours sans
activité : un commit ou un lancement manuel les réactive.

Génération locale : `python -m stockpred build-static --out _site`, puis servir le dossier `_site`.

## Ligne de commande

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m stockpred quote ^FCHI ^GSPC MC.PA        # cours actuels
& $py -m stockpred history ^FCHI -r 5y            # télécharge et stocke 5 ans d'historique
& $py -m stockpred history MC.PA -r 1y --csv lvmh.csv
& $py -m stockpred watchlist list                 # liste de suivi (add / remove SYMBOLE…)
& $py -m stockpred db                             # ce qui est stocké en base
& $py -m stockpred serve --port 8000 --poll 15    # polling toutes les 15 s
& $py -m stockpred serve --no-stream              # sans flux temps réel
```

Variables d'environnement : `STOCKPRED_DB` (chemin de la base), `STOCKPRED_POLL` (secondes),
`STOCKPRED_STREAM=0` (désactive le flux).

## API

| Méthode | Route | Description |
|---|---|---|
| GET | `/api/watchlist` | liste de suivi + dernières cotations + état du temps réel |
| POST | `/api/watchlist` `{"symbol": "AIR.PA"}` | ajoute un symbole (vérifié auprès de Yahoo) |
| DELETE | `/api/watchlist/{symbole}` | retire un symbole |
| GET | `/api/quote/{symbole}?refresh=true` | cotation |
| GET | `/api/history/{symbole}?range=1y` | historique (`1d 5d 1mo 6mo ytd 1y 5y max`) |
| GET | `/api/export/{symbole}?range=1y` | historique en CSV (séparateur `;`) |
| GET | `/api/search?q=airbus` | recherche de symboles |
| WS | `/ws` | messages `snapshot`, `quote`, `tick`, `watchlist`, `status` |

Documentation interactive : <http://127.0.0.1:8000/docs>.

## Symboles utiles

Les indices commencent par `^` : `^FCHI` CAC 40, `^SBF120` SBF 120, `^STOXX50E` Euro Stoxx 50,
`^GDAXI` DAX, `^FTSE` FTSE 100, `^IBEX` IBEX 35, `^GSPC` S&P 500, `^IXIC` Nasdaq, `^DJI` Dow Jones,
`^N225` Nikkei, `^HSI` Hang Seng. Les actions de Paris se terminent par `.PA` (`MC.PA`, `TTE.PA`, `AIR.PA`),
celles de Francfort par `.DE`. Les devises se notent `EURUSD=X`.
Les crypto-actifs sont exclus de la recherche et refusés à l'ajout.

## Structure

```
stockpred/
  config.py     paramètres, liste de suivi par défaut, périodes
  provider.py   accès Yahoo Finance (yfinance) -> dict JSON
  storage.py    SQLite : liste de suivi, bougies, cache, cotations
  service.py    cotations et historique avec cache / repli hors ligne
  live.py       polling + flux temps réel Yahoo -> diffusion WebSocket
  server.py     FastAPI : API REST, /ws, fichiers statiques
  __main__.py   ligne de commande
  static_site.py  génération de la version statique (GitHub Pages)
  static/       interface (HTML/CSS/JS, Lightweight Charts embarqué)
.github/workflows/
  pages.yml     récupération planifiée des cours + publication sur GitHub Pages
  tests.yml     tests à chaque push / pull request
watchlist.json  liste de suivi de la version publiée
tests/          tests hors ligne (fournisseur factice)
```

Tests : `.\.venv\Scripts\python.exe -m pytest`

## Limites

- Les données Yahoo Finance sont non officielles et destinées à un usage personnel. Elles peuvent être différées ou ponctuellement indisponibles.
- Les cours historiques des actions sont ajustés (dividendes, divisions).
