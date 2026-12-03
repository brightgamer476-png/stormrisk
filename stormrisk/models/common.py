"""Shared model utilities: LightGBM with monotone constraints, logistic baseline, storm-grouped folds,
weighted metrics and storm-level (cluster) bootstrap."""
from __future__ import annotations

import numpy as np
import pandas as pd

import lightgbm as lgb
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler


def make_lgbm(params: dict, features: list[str], monotone: list[str], seed: int = 0) -> lgb.LGBMClassifier:
    p = dict(params)
    p.setdefault("verbose", -1)
    mc = [1 if f in monotone else 0 for f in features]
    return lgb.LGBMClassifier(objective="binary", monotone_constraints=mc, monotone_constraints_method="advanced",
                              random_state=seed, **p)


def _signed_log1p(x):
    return np.sign(x) * np.log1p(np.abs(x))


def make_logistic():
    return make_pipeline(SimpleImputer(strategy="median"), FunctionTransformer(_signed_log1p),
                         StandardScaler(), LogisticRegression(max_iter=5000, C=1.0))


def fit_predict(model, Xtr, ytr, wtr, Xte):
    if hasattr(model, "steps"):
        model.fit(Xtr, ytr, logisticregression__sample_weight=wtr)
    else:
        model.fit(Xtr, ytr, sample_weight=wtr)
    return model.predict_proba(Xte)[:, 1], model


def storm_folds(y: np.ndarray, groups: np.ndarray, n_splits: int, seed: int = 0):
    """Folds that never split a storm; positives spread across folds."""
    n_groups = len(np.unique(groups))
    pos_groups = len(np.unique(groups[y == 1]))
    k = int(max(2, min(n_splits, n_groups, max(2, pos_groups))))
    sgk = StratifiedGroupKFold(n_splits=k, shuffle=True, random_state=seed)
    return list(sgk.split(np.zeros(len(y)), y, groups))


def season_folds(seasons: np.ndarray):
    for s in sorted(np.unique(seasons)):
        te = np.flatnonzero(seasons == s)
        tr = np.flatnonzero(seasons != s)
        yield s, tr, te


def metrics(y, p, w=None, thr: float = 0.5) -> dict:
    y = np.asarray(y).astype(int)
    p = np.asarray(p, float)
    w = np.ones(len(y)) if w is None else np.asarray(w, float)
    out = {"n": int(len(y)), "n_pos": int(y.sum())}
    if len(np.unique(y)) == 2:
        out["pr_auc"] = float(average_precision_score(y, p, sample_weight=w))
        out["roc_auc"] = float(roc_auc_score(y, p, sample_weight=w))
    else:
        out["pr_auc"] = out["roc_auc"] = float("nan")
    pp = np.clip(p, 0, 1)
    out["brier"] = float(brier_score_loss(y, pp, sample_weight=w)) if len(y) else float("nan")
    pred = p >= thr
    tp = float(w[(y == 1) & pred].sum())
    fn = float(w[(y == 1) & ~pred].sum())
    fp = float(w[(y == 0) & pred].sum())
    out["recall"] = tp / (tp + fn) if tp + fn > 0 else float("nan")
    out["precision"] = tp / (tp + fp) if tp + fp > 0 else float("nan")
    r, pr = out["recall"], out["precision"]
    out["f1"] = 2 * r * pr / (r + pr) if (r == r and pr == pr and r + pr > 0) else float("nan")
    out["alert_rate"] = float(w[pred].sum() / w.sum()) if w.sum() > 0 else float("nan")
    out["base_rate"] = float(w[y == 1].sum() / w.sum()) if w.sum() > 0 else float("nan")
    return out


def recall_at_rate(y, p, w, rate: float) -> float:
    """Recall if we raise alerts for the highest-scoring `rate` share (by weight) of cases."""
    y = np.asarray(y).astype(int)
    w = np.asarray(w, float)
    o = np.argsort(-np.asarray(p, float), kind="stable")
    cw = np.cumsum(w[o]) / w.sum()
    k = int(np.searchsorted(cw, rate, side="right"))
    sel = o[:max(k, 0)]
    tot = w[y == 1].sum()
    return float(w[sel][y[sel] == 1].sum() / tot) if tot > 0 else float("nan")


def cluster_bootstrap(groups, fn, B: int = 1000, seed: int = 0):
    """Bootstrap over storms. fn(idx) -> statistic on the resampled rows. Returns (stat, lo95, hi95)."""
    rng = np.random.default_rng(seed)
    groups = np.asarray(groups)
    uniq, inv = np.unique(groups, return_inverse=True)
    members = [np.flatnonzero(inv == k) for k in range(len(uniq))]
    full = fn(np.arange(len(groups)))
    vals = []
    for _ in range(B):
        pick = rng.integers(0, len(uniq), len(uniq))
        idx = np.concatenate([members[k] for k in pick])
        v = fn(idx)
        if v == v:
            vals.append(v)
    if not vals:
        return full, float("nan"), float("nan")
    return full, float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def pr_auc_safe(y, p, w=None) -> float:
    y = np.asarray(y)
    if len(np.unique(y)) < 2:
        return float("nan")
    return float(average_precision_score(y, p, sample_weight=w))


def contributions(booster: lgb.Booster, X: pd.DataFrame) -> np.ndarray:
    """TreeSHAP contributions (log-odds) from LightGBM itself: (n, n_features + 1), last column = bias."""
    return booster.predict(X, pred_contrib=True)
