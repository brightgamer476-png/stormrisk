"""Module 3: will a tree fall on this ~100 m road segment in this storm?

Rows  : all segment-storms with a reported fall (positives) + a case-control sample of segment-storms without
        one (negatives, weighted by 1 / sampling rate x label-coverage weight), only for storms with coverage.
Model : LightGBM with monotone constraints (stronger gusts, more rain, more / bigger trees never lower risk).
Tests : storm-grouped CV; leave-one-season-out with a ward-level check against tree-fall complaints.
Baseline: "segments with the biggest trees fall first" (rank by the largest girth, ignoring the weather).
Metric : PR-AUC and recall in the riskiest top-5% of segments, per storm (evaluated on ALL segments).
"""
from __future__ import annotations

import json
from datetime import datetime

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from stormrisk import log
from stormrisk.features.segments import SegmentWeather, segment_static
from stormrisk.models import common as cm
from stormrisk.models.names import label


def feature_list(cfg) -> list[str]:
    f = cfg["treefall"]["features"]
    return f["weather"] + f["trees"] + f["road"] + f.get("calendar", [])


def _storms(cfg) -> pd.DataFrame:
    return pd.read_parquet(cfg.out("storms", "storms.parquet", mkdir=False))


def build_rows(cfg, static: pd.DataFrame, sw: SegmentWeather, seed: int = 0) -> pd.DataFrame:
    pos = pd.read_parquet(cfg.out("labels", "treefall_positives.parquet", mkdir=False))
    cov = pd.read_parquet(cfg.out("labels", "treefall_coverage.parquet", mkdir=False)).set_index("storm_id").neg_weight
    storms = _storms(cfg).set_index("storm_id")
    rng = np.random.default_rng(seed)
    pop = static[static.population].seg_id.to_numpy()
    k_per = int(cfg.get("treefall.negatives_per_positive", 30))
    st_static = static.set_index("seg_id")
    rows = []
    for sid, cw in cov.items():
        if cw <= 0 or sid not in storms.index:
            continue
        p = pos[pos.storm_id == sid]
        pos_ids = p.seg_id.to_numpy()
        pool = np.setdiff1d(pop, pos_ids)
        k = min(len(pool), max(200, k_per * max(1, len(pos_ids))))
        neg_ids = rng.choice(pool, k, replace=False) if k else np.array([], dtype=object)
        ids = np.r_[pos_ids, neg_ids]
        y = np.r_[np.ones(len(pos_ids)), np.zeros(len(neg_ids))]
        w = np.r_[np.ones(len(pos_ids)), np.full(len(neg_ids), cw * len(pool) / max(k, 1))]
        idx = np.array([sw.pos[s] for s in ids], dtype=int)
        wf = sw.features(idx, sid)
        d = st_static.loc[ids].reset_index()
        d = pd.concat([d, wf.reset_index(drop=True)], axis=1)
        d["storm_id"] = sid
        d["season"] = int(storms.loc[sid, "season"])
        d["month"] = int(storms.loc[sid, "month"])
        d["y"] = y
        d["weight"] = w
        rows.append(d)
    if not rows:
        raise FileNotFoundError("no storms with tree-fall coverage: check label_sources (applies_to treefall/both)")
    return pd.concat(rows, ignore_index=True)


def _all_segments_storm(static_pop: pd.DataFrame, sw: SegmentWeather, sid: str, month: int) -> pd.DataFrame:
    idx = np.array([sw.pos[s] for s in static_pop.seg_id], dtype=int)
    wf = sw.features(idx, sid)
    d = pd.concat([static_pop.reset_index(drop=True), wf], axis=1)
    d["month"] = month
    return d


def _size_score(d: pd.DataFrame) -> np.ndarray:
    """The 'biggest trees fall first' baseline: largest trunk girth from the census, or the tallest canopy (satellite)
    when the census has no sizes (the 2026 BBMP census lists species and place only)."""
    if d.max_girth_cm.notna().mean() >= 0.1:
        return d.max_girth_cm.fillna(0).to_numpy()
    return d.canopy_max_m.fillna(0).to_numpy()


def _topk_recall(score: np.ndarray, fell: np.ndarray, share: float) -> float:
    if fell.sum() == 0:
        return float("nan")
    k = max(1, int(round(share * len(score))))
    top = np.argsort(-score, kind="stable")[:k]
    return float(fell[top].sum() / fell.sum())


def train(cfg) -> dict:
    static = segment_static(cfg)
    sw = SegmentWeather(cfg)
    feats = feature_list(cfg)
    df = build_rows(cfg, static, sw)
    y = df.y.to_numpy(int)
    w = df.weight.to_numpy(float)
    groups = df.storm_id.to_numpy()
    if y.sum() < 20:
        raise FileNotFoundError(f"only {y.sum()} tree-fall segment-storms: add tree-fall reports before training")
    p_cfg = cfg["treefall"]["lightgbm"]
    mono = cfg.get("treefall.monotone_increasing", [])
    folds = cm.storm_folds(y, groups, int(cfg.get("treefall.cv_folds", 5)))
    log.info(f"tree-fall: {len(df):,} training rows ({y.sum():,} falls) over {len(np.unique(groups))} storms; "
             f"{len(folds)}-fold storm-grouped CV")
    oof = np.full(len(df), np.nan)
    share = float(cfg.get("treefall.top_share", 0.05))
    storms = _storms(cfg).set_index("storm_id")
    pos = pd.read_parquet(cfg.out("labels", "treefall_positives.parquet", mkdir=False))
    pop = static[static.population].reset_index(drop=True)
    per_storm = []
    for tr, te in folds:
        m = cm.make_lgbm(p_cfg, feats, mono)
        m.fit(df.loc[tr, feats], y[tr], sample_weight=w[tr])
        oof[te] = m.predict_proba(df.loc[te, feats])[:, 1]
        for sid in np.unique(groups[te]):  # exact evaluation on every modelled segment of held-out storms
            d = _all_segments_storm(pop, sw, sid, int(storms.loc[sid, "month"]))
            fell = d.seg_id.isin(pos[pos.storm_id == sid].seg_id).to_numpy().astype(int)
            if fell.sum() == 0:
                continue
            s_model = m.predict_proba(d[feats])[:, 1]
            s_base = _size_score(d)
            per_storm.append({"storm_id": sid, "season": int(storms.loc[sid, "season"]), "n_falls": int(fell.sum()),
                              "gust_max_kmh": float(np.nanmax(d.gust_max_kmh)) if d.gust_max_kmh.notna().any() else np.nan,
                              "pr_auc_model": cm.pr_auc_safe(fell, s_model), "pr_auc_biggest_trees": cm.pr_auc_safe(fell, s_base),
                              "topk_recall_model": _topk_recall(s_model, fell, share),
                              "topk_recall_biggest_trees": _topk_recall(s_base, fell, share),
                              "expected_falls": float(s_model.sum())})
    ps = pd.DataFrame(per_storm)
    base_score = _size_score(df)
    res = {"n_rows": int(len(df)), "n_pos": int(y.sum()), "n_storms": int(len(np.unique(groups))),
           "top_share": share,
           "sampled_rows": {"model": cm.metrics(y, oof, w, 0.5), "biggest_trees_pr_auc": cm.pr_auc_safe(y, base_score, w)}}
    res["sampled_rows"]["model"]["pr_auc"] = cm.pr_auc_safe(y, oof, w)
    if len(ps):
        wts = ps.n_falls.to_numpy(float)
        res["all_segments"] = {
            "storms_evaluated": int(len(ps)),
            "pr_auc_model": float(np.average(ps.pr_auc_model.fillna(0), weights=wts)),
            "pr_auc_biggest_trees": float(np.average(ps.pr_auc_biggest_trees.fillna(0), weights=wts)),
            "topk_recall_model": float(np.average(ps.topk_recall_model.fillna(0), weights=wts)),
            "topk_recall_biggest_trees": float(np.average(ps.topk_recall_biggest_trees.fillna(0), weights=wts)),
            "falls_vs_expected_spearman": float(spearmanr(ps.n_falls, ps.expected_falls).statistic) if len(ps) > 2 else np.nan,
        }
        sid_arr = ps.storm_id.to_numpy()
        tm, tb = ps.topk_recall_model.to_numpy(), ps.topk_recall_biggest_trees.to_numpy()
        res["delta_topk_recall"] = cm.cluster_bootstrap(sid_arr, lambda i: float(np.average(tm[i], weights=wts[i]) -
                                                                                   np.average(tb[i], weights=wts[i])),
                                                        int(cfg.get("waterlogging.bootstrap", 1000)))

    # leave-one-season-out with a ward-level check
    wcp = cfg.out("labels", "ward_storm_counts.parquet", mkdir=False)
    wc = pd.read_parquet(wcp) if wcp.exists() else None
    season_rows = []
    for s, tr, te in cm.season_folds(df.season.to_numpy()):
        if y[tr].sum() < 10:
            continue
        m = cm.make_lgbm(p_cfg, feats, mono)
        m.fit(df.loc[tr, feats], y[tr], sample_weight=w[tr])
        row = {"season": int(s), "n_falls": int(y[te].sum()),
               "pr_auc_model": cm.pr_auc_safe(y[te], m.predict_proba(df.loc[te, feats])[:, 1], w[te]),
               "pr_auc_biggest_trees": cm.pr_auc_safe(y[te], base_score[te], w[te])}
        if wc is not None and "ward_id" in static:
            cov = wc[(wc.season == s) & wc.covered]
            if cov.storm_id.nunique() >= 3:
                exp = []
                for sid in cov.storm_id.unique():
                    d = _all_segments_storm(pop, sw, sid, int(storms.loc[sid, "month"]))
                    exp.append(pd.DataFrame({"ward_id": d.ward_id, "p": m.predict_proba(d[feats])[:, 1]}))
                e = pd.concat(exp).groupby("ward_id").p.sum()
                o = cov.groupby("ward_id").n_treefall.sum()
                both = pd.concat([e, o], axis=1).fillna(0)
                if both.p.nunique() > 1 and both.n_treefall.nunique() > 1:
                    row["ward_spearman"] = float(spearmanr(both.p, both.n_treefall).statistic)
        season_rows.append(row)
    season_tab = pd.DataFrame(season_rows)
    if len(season_tab) and "ward_spearman" in season_tab:
        res["ward_spearman_mean"] = float(season_tab.ward_spearman.mean())

    # final model + explanations + design-storm risk per segment
    final = cm.make_lgbm(p_cfg, feats, mono)
    final.fit(df[feats], y, sample_weight=w)
    mdir = cfg.out("models", "treefall", "x").parent
    rdir = cfg.report("treefall", "x").parent
    final.booster_.save_model(str(mdir / "model.txt"))
    contrib = cm.contributions(final.booster_, df[feats])
    imp = pd.DataFrame({"feature": feats, "label": [label(f) for f in feats],
                        "mean_abs_shap": np.abs(contrib[:, :-1]).mean(axis=0)}).sort_values("mean_abs_shap", ascending=False)
    meta = {"features": feats, "trained_at": datetime.now().isoformat(timespec="seconds"), "mode": cfg.mode,
            "n_rows": int(len(df)), "n_pos": int(y.sum()),
            "cv": {k: v for k, v in res.items() if k not in ("sampled_rows",)}}
    (mdir / "meta.json").write_text(json.dumps(meta, indent=1, default=float), encoding="utf-8")
    imp.to_csv(rdir / "feature_importance.csv", index=False)
    ps.to_csv(rdir / "per_storm.csv", index=False)
    season_tab.to_csv(rdir / "season_table.csv", index=False)
    (rdir / "metrics.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    a = res.get("all_segments", {})
    log.info(f"  all segments of held-out storms: PR-AUC model {a.get('pr_auc_model', np.nan):.3f} vs biggest-trees "
             f"{a.get('pr_auc_biggest_trees', np.nan):.3f}; recall in the top {share:.0%}: model "
             f"{a.get('topk_recall_model', np.nan):.2f} vs biggest-trees {a.get('topk_recall_biggest_trees', np.nan):.2f}")
    if "delta_topk_recall" in res:
        d = res["delta_topk_recall"]
        log.info(f"  top-{share:.0%} recall gain {d[0]:+.2f} [95% CI {d[1]:+.2f}, {d[2]:+.2f}]")
    return res


def load(cfg):
    mdir = cfg.out("models", "treefall", "x", mkdir=False).parent
    if not (mdir / "model.txt").exists():
        return None, None
    return lgb.Booster(model_file=str(mdir / "model.txt")), json.loads((mdir / "meta.json").read_text(encoding="utf-8"))
