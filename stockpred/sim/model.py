"""Modèles de prédiction : probabilité que le cours monte sur l'horizon (≈ 1 séance).

Chaque modèle est entraîné sur tous les symboles à la fois, avec les mêmes indicateurs.
L'évaluation sépare le passé (entraînement) des dernières semaines (test) et
retire une marge entre les deux pour qu'aucune étiquette d'entraînement ne
regarde dans la période de test.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .features import FEATURES

EMBARGO = 3 * 86400  # marge entre entraînement et test (secondes)


# -- les concurrents -------------------------------------------------------------------
@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    description: str
    build: Callable[[], object]


def _prepared(*steps):
    """Valeurs manquantes remplacées par la médiane, puis indicateurs centrés-réduits."""
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), *steps)


MODELS: dict[str, ModelSpec] = {spec.id: spec for spec in (
    ModelSpec("gbm", "Gradient boosting",
              "150 petits arbres de décision ; chacun corrige les erreurs des précédents.",
              lambda: HistGradientBoostingClassifier(
                  max_depth=3, learning_rate=0.05, max_iter=150, min_samples_leaf=200,
                  l2_regularization=1.0, early_stopping=False, random_state=0)),
    ModelSpec("logit", "Régression logistique",
              "Le plus simple : une somme pondérée des indicateurs, transformée en probabilité.",
              lambda: _prepared(LogisticRegression(C=0.05, max_iter=1000))),
    ModelSpec("forest", "Forêt aléatoire",
              "150 arbres entraînés chacun sur un tirage des données ; ils votent.",
              lambda: make_pipeline(SimpleImputer(strategy="median"), RandomForestClassifier(
                  n_estimators=150, max_depth=8, min_samples_leaf=100, max_features="sqrt",
                  n_jobs=-1, random_state=0))),
    ModelSpec("mlp", "Réseau de neurones",
              "Perceptron à deux couches cachées (32 et 16 neurones).",
              lambda: _prepared(MLPClassifier(
                  hidden_layer_sizes=(32, 16), alpha=1e-2, early_stopping=True, validation_fraction=0.15,
                  n_iter_no_change=10, max_iter=200, random_state=0))),
    ModelSpec("knn", "Plus proches voisins",
              "Cherche les 250 situations passées les plus ressemblantes et regarde ce qui a suivi.",
              lambda: _prepared(KNeighborsClassifier(n_neighbors=250))),
)}
DEFAULT_MODEL = "gbm"


def make_model(kind: str = DEFAULT_MODEL):
    try:
        return MODELS[kind].build()
    except KeyError:
        raise ValueError(f"Modèle inconnu : {kind} (disponibles : {', '.join(MODELS)})") from None


def labeled(data: pd.DataFrame) -> pd.DataFrame:
    return data.dropna(subset=["y"])


def train(data: pd.DataFrame, kind: str = DEFAULT_MODEL):
    rows = labeled(data)
    if len(rows) < 500 or rows["y"].nunique() < 2:
        raise ValueError(f"Pas assez d'historique pour entraîner le modèle ({len(rows)} exemples)")
    model = make_model(kind)
    model.fit(rows[FEATURES], rows["y"].astype(int))
    return model


def predict(model, rows: pd.DataFrame) -> np.ndarray:
    return model.predict_proba(rows[FEATURES])[:, 1]


def split(data: pd.DataFrame, test_fraction: float = 0.2) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    rows = labeled(data)
    cutoff = int(np.quantile(rows["t"], 1 - test_fraction))
    train_rows = rows[rows["t"] < cutoff - EMBARGO]
    test_rows = rows[rows["t"] >= cutoff]
    return train_rows, test_rows, cutoff


def evaluate(y: np.ndarray, p: np.ndarray, threshold: float = 0.55) -> dict:
    y = np.asarray(y).astype(int)
    p = np.asarray(p)
    confident = (p >= threshold) | (p <= 1 - threshold)
    metrics = {
        "rows": int(len(y)),
        "accuracy": float(((p >= 0.5) == (y == 1)).mean()) if len(y) else None,
        "up_rate": float(y.mean()) if len(y) else None,  # précision de « toujours hausse »
        "auc": float(roc_auc_score(y, p)) if len(set(y)) > 1 else None,
        "confident_share": float(confident.mean()) if len(y) else None,
        "confident_accuracy": float(((p[confident] >= 0.5) == (y[confident] == 1)).mean()) if confident.any() else None,
        "p_mean": float(p.mean()) if len(p) else None,
        "p_q10": float(np.quantile(p, 0.1)) if len(p) else None,
        "p_q90": float(np.quantile(p, 0.9)) if len(p) else None,
    }
    return metrics


def latest_rows(data: pd.DataFrame, now: float | None = None, bar_seconds: int = 3600) -> pd.DataFrame:
    """Dernière bougie *terminée* de chaque symbole (la bougie en cours est ignorée)."""
    now = time.time() if now is None else now
    done = data[data["t"] + bar_seconds <= now]
    return done.sort_values("t").groupby("symbol", as_index=False).tail(1).set_index("symbol")
