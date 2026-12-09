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

- **Mise à jour** : toutes les 15 min de 08:00 à 22:45 (heure de Paris) en semaine, lancée à l'heure pile par
  [cron-job.org](https://cron-job.org) (voir la mise en route). Les crons du workflow, en UTC, ajoutent une
  exécution par heure la nuit (séance asiatique) et une le samedi matin. Ils servent aussi de secours en journée,
  une fois par heure, si cron-job.org n'a rien lancé depuis 45 min. GitHub retarde souvent ses exécutions
  planifiées, et peut en sauter certaines.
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
4. Déclenchement à l'heure par cron-job.org :
   1. Créer un jeton GitHub : **Settings → Developer settings → Personal access tokens → Fine-grained tokens →
      Generate new token**. Dans *Repository access*, choisir *Only select repositories* → `Stocks-Pred`. Dans les
      permissions du dépôt, donner seulement **Actions : Read and write**. Ce jeton peut lancer ou annuler des
      workflows, mais pas toucher au code.
   2. Sur [cron-job.org](https://cron-job.org), créer une tâche (*Create cronjob*) :

      | Réglage | Valeur |
      |---|---|
      | URL | `https://api.github.com/repos/Zeta-12/Stocks-Pred/actions/workflows/pages.yml/dispatches` |
      | Planification | personnalisée : lundi à vendredi, heures 8 à 22, minutes 0, 15, 30, 45 (`*/15 8-22 * * 1-5`) |
      | Fuseau horaire | `Europe/Paris` |
      | Méthode | `POST`, corps `{"ref":"main"}` |
      | En-têtes | `Authorization: Bearer <jeton>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`, `User-Agent: stockpred-cron` |
      | Notifications | en cas d'échec et de désactivation automatique |

   3. Un test (*Test run*) doit répondre **204**. Une exécution « workflow_dispatch » apparaît alors dans l'onglet
      Actions.

   Le jeton expire à la date choisie à sa création. Il faut alors en générer un nouveau et le recopier dans la
   tâche. En attendant, les crons de secours gardent la page à jour une fois par heure.

Consommation : environ 1 500 exécutions par mois, de 1 à 2 minutes chacune, soit 1 500 à 3 000 minutes d'Actions.
C'est gratuit et illimité sur un dépôt public. Un dépôt privé dispose de 2 000 min/mois (3 000 avec Pro) : passez
alors la tâche cron-job.org à toutes les 30 min. Sur un dépôt public, GitHub suspend les workflows planifiés après 60 jours sans
activité : un commit ou un lancement manuel les réactive.

Génération locale : `python -m stockpred build-static --out _site`, puis servir le dossier `_site`.

## Compétition de modèles d'IA

Une expérience : **cinq modèles d'apprentissage** reçoivent chacun **1 000 € fictifs** et gèrent seuls leur
portefeuille pendant **7 jours**, sur les actifs de [watchlist.json](watchlist.json). Classement en ligne :
<https://zeta-12.github.io/Stocks-Pred/simulation.html>.

**Les concurrents** (scikit-learn), tous ré-entraînés à chaque décision sur les mêmes deux ans de bougies horaires :

| Clé | Modèle | Principe |
|---|---|---|
| `gbm` | Gradient boosting | 150 petits arbres de décision ; chacun corrige les erreurs des précédents |
| `logit` | Régression logistique | une somme pondérée des indicateurs, transformée en probabilité |
| `forest` | Forêt aléatoire | 150 arbres entraînés chacun sur un tirage des données, qui votent |
| `mlp` | Réseau de neurones | perceptron à deux couches cachées (32 et 16 neurones) |
| `knn` | Plus proches voisins | les 250 situations passées les plus ressemblantes, et ce qui a suivi |

Chacun reçoit les mêmes 17 indicateurs techniques : rendements passés sur 1 h à 2 semaines, volatilité, RSI, écart
aux moyennes mobiles, heure, jour de la semaine. Chacun estime la probabilité que chaque cours soit plus haut
7 heures de cotation plus tard (environ une séance).

**Les règles**, identiques pour tous ([simulation.json](simulation.json)) ; seule la prédiction change :

- une décision par heure au plus, seulement pour les actifs dont le marché est ouvert ;
- achat si la probabilité de hausse atteint 55 % ; poids visé = (probabilité − 50 %) × 2, au plus 25 % par actif ;
- vente de toute la ligne sous 48 %, après au moins 7 h de détention ;
- pas d'ordre pour un écart inférieur à 5 % du portefeuille ; 0,1 % de frais par ordre ;
- ni vente à découvert ni levier ; les actifs hors euro sont convertis au taux du moment.

**La référence.** Un portefeuille supplémentaire achète tous les actifs à parts égales au départ et ne bouge plus
(« acheter et conserver »). Un modèle n'a de mérite que s'il fait mieux que cette référence.

**Le backtest.** La page compare aussi ce qu'auraient donné les mêmes règles avec chaque modèle sur les derniers
mois d'historique. Chaque modèle n'y est entraîné que sur les données antérieures à la période testée. Il est
recalculé chaque jour.

**À quoi s'attendre.** Prédire les cours à quelques heures est très difficile. Sur l'historique, aucun des cinq
modèles ne fait mieux que le hasard : de 49 à 51 % de prédictions justes, pour une AUC de 0,48 à 0,49 (0,5 =
hasard). Tous finissent leur backtest sous la référence. Les écarts entre eux viennent surtout des frais : un modèle
très sûr de lui, comme le réseau de neurones, passe beaucoup plus d'ordres. La compétition montre ce que des IA
livrées à elles-mêmes font réellement, frais compris. Ce n'est pas une stratégie à suivre.

**Fonctionnement.** Le workflow de publication fait avancer la compétition d'une étape à chaque passage. L'état
(portefeuilles, ordres, prédictions) est enregistré dans la branche `simulation` du dépôt. La compétition démarre
au premier passage du workflow et s'arrête d'elle-même au bout de 7 jours ; son résultat final reste ensuite
affiché. Les concurrents sont fixés au départ. Pour une nouvelle compétition, changez `id` dans
[simulation.json](simulation.json), et si besoin `models`, `capital`, `duration_days` ou `strategy`, puis poussez
sur `main`.

En local :

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m stockpred backtest                       # backtest de chaque modèle sur l'historique
& $py -m stockpred backtest --model mlp           # un seul modèle
& $py -m stockpred simulate                       # une étape de la compétition (état dans data/sim)
& $py -m stockpred simulate --force               # forcer une décision maintenant
```

Avec `serve`, la page est disponible sur <http://127.0.0.1:8000/simulation.html>.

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
  sim/          compétition : indicateurs, modèles, portefeuille, backtest, moteur
  static/       interface (HTML/CSS/JS, Lightweight Charts embarqué)
.github/workflows/
  pages.yml     récupération planifiée des cours, simulation + publication sur GitHub Pages
  tests.yml     tests à chaque push / pull request
watchlist.json  liste de suivi de la version publiée
simulation.json paramètres de la compétition de modèles
tests/          tests hors ligne (fournisseur factice)
```

Tests : `.\.venv\Scripts\python.exe -m pytest`

## Limites

- Les données Yahoo Finance sont non officielles et destinées à un usage personnel. Elles peuvent être différées ou ponctuellement indisponibles.
- Les cours historiques des actions sont ajustés (dividendes, divisions).
