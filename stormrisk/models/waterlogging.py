"""Module 1: will each known spot flood in this storm?

Rows  : (spot, storm) pairs that have a label (see labels/pipeline.py).
Model : LightGBM with monotone constraints (more rain / more inflow can never lower the risk),
        logistic regression as the simpler comparison.
Tests : storm-grouped cross-validation (a storm is never split between train and test),
        leave-one-season-out (2020 ... 2025), storm-level bootstrap for confidence intervals.
Baselines: KSNDMC's 50 mm/hour rule at the nearest gauge, and the same LightGBM without inflow
        features (answers research question 2).
Outputs: data/processed/<mode>/models/waterlogging/ (model, thresholds, reasons) and
         reports/<mode>/waterlogging/ (metrics, tables, figures).
"""
from __future__ import annotations

import json
from datetime import datetime

import geopandas as gpd
import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from stormrisk import log
from stormrisk.hydro.network import RoutingModel
from stormrisk.io.layers import read_layer
from stormrisk.models import common as cm
from stormrisk.models.names import label
from stormrisk.models.scenario_inputs import DESIGN_TOTAL_PER_PEAK, design_hyetograph, uniform_spot_features
from stormrisk.rain.storms import RainMatrix


def feature_sets(cfg) -> tuple[list[str], list[str]]:
    f = cfg["waterlogging"]["features"]
    full = f["rain"] + f["inflow"] + f["static"] + f.get("calendar", [])
    if cfg.get("waterlogging.use_spot_id", False):
        full = full + ["spot_code"]
    no_inflow = [x for x in full if x not in f["inflow"]]
    return full, no_inflow


def _runoff_dir(cfg):
    return cfg.out("runoff", "x", mkdir=False).parent


def build_table(cfg) -> pd.DataFrame:
    from stormrisk.hydro.pipeline import check_runoff_fresh
    check_runoff_fresh(cfg)
    lp = cfg.out("labels", "waterlogging_labels.parquet", mkdir=False)
    if not lp.exists():
        raise FileNotFoundError("no waterlogging labels: run  python -m stormrisk labels")
    lab = pd.read_parquet(lp)
    ss = pd.read_parquet(cfg.out("storms", "spot_storm.parquet", mkdir=False))
    hyd = pd.read_parquet(_runoff_dir(cfg) / "spots_hydro.parquet")
    df = lab.merge(ss, on=["spot_id", "storm_id"], how="inner").merge(hyd, on="spot_id", how="left")
    df = df[df.rain_total_mm.notna()].reset_index(drop=True)
    codes = {s: i for i, s in enumerate(sorted(hyd.spot_id))}
    df["spot_code"] = df.spot_id.map(codes)
    return df


def _models(cfg, full, no_inflow):
    p = cfg["waterlogging"]["lightgbm"]
    mono = cfg.get("waterlogging.monotone_increasing", [])
    return {
        "lgbm": (lambda: cm.make_lgbm(p, full, mono), full),
        "lgbm_no_inflow": (lambda: cm.make_lgbm(p, no_inflow, mono), no_inflow),
        "logistic": (lambda: cm.make_logistic(), full),
    }


# ---------------------------------------------------------------------------
# nowcast lead time
# ---------------------------------------------------------------------------
def _nowcast_lead(cfg, model, feats, rows: pd.DataFrame, storms: pd.DataFrame, rmat: RainMatrix,
                  rmod: RoutingModel, hyd: pd.DataFrame, thr: float) -> pd.DataFrame:
    """For flooded spot-storms with a report time: when would the model (fed only rain observed so far)
    first have crossed the alert threshold? lead = report time - alert time."""
    out = []
    gidx = {g: i for i, g in enumerate(rmat.gauge_ids)}
    order = rmod.gauge_ids
    spot_pos = {s: i for i, s in enumerate(rmod.spots.spot_id)}
    for sid, grp in rows.groupby("storm_id"):
        st = storms.set_index("storm_id").loc[sid]
        a, b = int(st.s0), int(st.s1)
        T = b - a
        if T < 2:
            continue
        if order == ["uniform"]:
            block = rmat.R[:, a:b].mean(axis=0, keepdims=True)
            a5 = np.array([np.nanmean(grp.rain_ante5d_mm)])
        else:
            block = np.vstack([rmat.R[gidx[g], a:b] if g in gidx else rmat.R[:, a:b].mean(axis=0) for g in order])
            a5 = np.full(len(order), float(np.nanmean(grp.rain_ante5d_mm)))
        q = {s: rmod.storm_inflow(block, a5, s, bool(cfg.get("runoff.use_amc", True))) for s in ("local", "drain")}
        for r in grp.itertuples():
            g = gidx.get(r.gauge_used)
            if g is None:
                continue
            series = rmat.R[g, a:b].astype(float)
            c = np.r_[0, np.cumsum(series)]
            steps = np.arange(1, T + 1)
            feats_t = {
                "rain_total_mm": c[steps],
                "rain_max15_mm": np.maximum.accumulate(series),
                "rain_max30_mm": np.maximum.accumulate(np.r_[c[1:2], c[2:] - c[:-2]] if T >= 2 else c[1:]),
                "rain_max60_mm": np.maximum.accumulate(np.r_[c[1:min(4, T + 1)], c[4:] - c[:-4]][:T]),
                "storm_hours": np.cumsum(series > 0) / 4.0,
            }
            si = spot_pos[r.spot_id]
            for s in ("local", "drain"):
                qq = q[s][si]
                cq = np.r_[0, np.cumsum(qq)]
                feats_t[f"inflow_{s}_m3"] = cq[steps]
                feats_t[f"inflow_{s}_peak60_m3"] = np.maximum.accumulate(np.r_[cq[1:min(4, T + 1)], cq[4:] - cq[:-4]][:T])
            X = pd.DataFrame(feats_t)
            base = pd.DataFrame([r._asdict()])
            for f in feats:
                if f not in X:
                    X[f] = base[f].iloc[0]
            p = model.predict_proba(X[feats])[:, 1]
            hit = np.flatnonzero(p >= thr)
            alert = rmat.time(a + int(hit[0]) + 1) if len(hit) else pd.NaT
            lead = (r.first_report - alert).total_seconds() / 60 if len(hit) else np.nan
            out.append({"spot_id": r.spot_id, "storm_id": sid, "first_report": r.first_report, "alert_time": alert,
                        "lead_min": lead, "warned": bool(len(hit))})
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------
# training
# ---------------------------------------------------------------------------
def train(cfg) -> dict:
    df = build_table(cfg)
    full, no_inflow = feature_sets(cfg)
    y = df.y.to_numpy(int)
    w = df.weight.to_numpy(float)
    groups = df.storm_id.to_numpy()
    if y.sum() < 10:
        raise FileNotFoundError(f"only {y.sum()} positive spot-storms: add waterlogging reports before training")
    thr = float(cfg.get("waterlogging.probability_threshold", 0.5))
    rule_mm = float(cfg.get("waterlogging.rule_mm_per_hour", 50))
    models = _models(cfg, full, no_inflow)
    folds = cm.storm_folds(y, groups, int(cfg.get("waterlogging.cv_folds", 5)))
    log.info(f"waterlogging: {len(df):,} labelled spot-storms ({y.sum()} floods) over {len(np.unique(groups))} storms; "
             f"{len(folds)}-fold storm-grouped CV")

    # ---- storm-grouped CV with nowcast lead times ----------------------------
    oof = {k: np.full(len(df), np.nan) for k in models}
    storms = pd.read_parquet(cfg.out("storms", "storms.parquet", mkdir=False))
    rain = read_layer(cfg, "rain_15min")
    rmat = RainMatrix(rain, read_layer(cfg, "rain_availability"), sorted(rain.gauge_id.unique()))
    rmod = RoutingModel(_runoff_dir(cfg))
    hyd = pd.read_parquet(_runoff_dir(cfg) / "spots_hydro.parquet")
    leads = []
    for k, (tr, te) in enumerate(folds):
        for name, (make, feats) in models.items():
            p, m = cm.fit_predict(make(), df.loc[tr, feats], y[tr], w[tr], df.loc[te, feats])
            oof[name][te] = p
            if name == "lgbm":
                pos = df.loc[te][(df.loc[te].y == 1) & df.loc[te].first_report.notna()]
                if len(pos):
                    leads.append(_nowcast_lead(cfg, m, feats, pos, storms, rmat, rmod, hyd, thr))
    df_oof = df[["spot_id", "storm_id", "season", "y", "weight"]].copy()
    for k, v in oof.items():
        df_oof[f"p_{k}"] = v
    df_oof["rule_score"] = df.rain_max60_mm.to_numpy()
    df_oof["rule_alert"] = (df.rain_max60_mm >= rule_mm).astype(int)

    # ---- metrics ----------------------------------------------------------------
    strong = w >= 0.99
    res = {"n_rows": int(len(df)), "n_pos": int(y.sum()), "n_storms": int(len(np.unique(groups))),
           "n_seasons": int(df.season.nunique()), "threshold": thr, "rule_mm_per_hour": rule_mm, "models": {}}
    rule_rate = float(w[df_oof.rule_alert == 1].sum() / w.sum())
    for name in list(models) + ["rule"]:
        p = df_oof.rule_alert.to_numpy(float) if name == "rule" else df_oof[f"p_{name}"].to_numpy()
        score = df_oof.rule_score.to_numpy() if name == "rule" else p
        m_all = cm.metrics(y, p, w, 0.5)
        m_all["pr_auc"] = cm.pr_auc_safe(y, score, w)
        m_all["roc_auc"] = cm.metrics(y, score, w)["roc_auc"]
        m_strong = cm.metrics(y[strong], p[strong], None, 0.5) if strong.any() else {}
        if strong.any():
            m_strong["pr_auc"] = cm.pr_auc_safe(y[strong], score[strong])
        entry = {"all_weighted": m_all, "strong_labels": m_strong}
        if name != "rule":
            entry["recall_at_rule_alert_rate"] = cm.recall_at_rate(y, p, w, rule_rate) if rule_rate > 0 else float("nan")
            entry["all_weighted_at_threshold"] = cm.metrics(y, p, w, thr)
        res["models"][name] = entry
    res["rule_alert_rate"] = rule_rate

    B = int(cfg.get("waterlogging.bootstrap", 1000))
    pa = df_oof.p_lgbm.to_numpy()
    pn = df_oof.p_lgbm_no_inflow.to_numpy()
    pr = df_oof.rule_score.to_numpy()
    res["delta_pr_auc_vs_rule"] = cm.cluster_bootstrap(groups, lambda i: cm.pr_auc_safe(y[i], pa[i], w[i]) -
                                                       cm.pr_auc_safe(y[i], pr[i], w[i]), B)
    res["delta_pr_auc_inflow"] = cm.cluster_bootstrap(groups, lambda i: cm.pr_auc_safe(y[i], pa[i], w[i]) -
                                                      cm.pr_auc_safe(y[i], pn[i], w[i]), B)
    lead = pd.concat(leads, ignore_index=True) if leads else pd.DataFrame()
    if len(lead):
        warned = lead[lead.warned]
        res["lead_time"] = {"n_floods_with_report_time": int(len(lead)), "share_warned": float(lead.warned.mean()),
                            "median_lead_min": float(warned.lead_min.median()) if len(warned) else float("nan"),
                            "share_warned_30min_ahead": float((lead.lead_min >= 30).mean())}

    # ---- leave-one-season-out, incl. ward-level check -----------------------
    seasons = df.season.to_numpy()
    season_rows = []
    ss_all = pd.read_parquet(cfg.out("storms", "spot_storm.parquet", mkdir=False)).merge(hyd, on="spot_id", how="left")
    ss_all["spot_code"] = ss_all.spot_id.map({s: i for i, s in enumerate(sorted(hyd.spot_id))})
    ss_all = ss_all[ss_all.rain_total_mm.notna()]
    ward_counts = cfg.out("labels", "ward_storm_counts.parquet", mkdir=False)
    wc = pd.read_parquet(ward_counts) if ward_counts.exists() else None
    spot_ward = _spot_wards(cfg)
    make_full, _ = models["lgbm"]
    for s, tr, te in cm.season_folds(seasons):
        if y[tr].sum() < 5:
            continue
        m = make_full()
        m.fit(df.loc[tr, full], y[tr], sample_weight=w[tr])
        p = m.predict_proba(df.loc[te, full])[:, 1]
        row = {"season": int(s), "n_storms": int(df.loc[te].storm_id.nunique()), "n_pos": int(y[te].sum()),
               "pr_auc_lgbm": cm.pr_auc_safe(y[te], p, w[te]),
               "pr_auc_rule": cm.pr_auc_safe(y[te], df.loc[te, "rain_max60_mm"].to_numpy(), w[te]),
               "recall_lgbm": cm.metrics(y[te], p, w[te], thr)["recall"],
               "recall_rule": cm.metrics(y[te], (df.loc[te, "rain_max60_mm"] >= rule_mm).astype(float), w[te])["recall"]}
        if wc is not None and spot_ward is not None:
            allp = ss_all[ss_all.season == s].copy()
            allp["p"] = m.predict_proba(allp[full])[:, 1]
            allp = allp.merge(spot_ward, on="spot_id")
            cov = wc[(wc.season == s) & wc.covered]
            if cov.storm_id.nunique() >= 3:
                exp = allp[allp.storm_id.isin(cov.storm_id)].groupby("ward_id").p.sum()
                obs = cov.groupby("ward_id").n_flood.sum()
                both = pd.concat([exp, obs], axis=1).fillna(0)
                if both.p.nunique() > 1 and both.n_flood.nunique() > 1:
                    row["ward_spearman"] = float(spearmanr(both.p, both.n_flood).statistic)
        season_rows.append(row)
    season_tab = pd.DataFrame(season_rows)
    if len(season_tab) and "ward_spearman" in season_tab:
        res["ward_spearman_mean"] = float(season_tab.ward_spearman.mean())

    # ---- final model -------------------------------------------------------------
    final = models["lgbm"][0]()
    final.fit(df[full], y, sample_weight=w)
    booster = final.booster_
    mdir = cfg.out("models", "waterlogging", "x").parent
    rdir = cfg.report("waterlogging", "x").parent
    booster.save_model(str(mdir / "model.txt"))
    contrib = cm.contributions(booster, df[full])
    imp = pd.DataFrame({"feature": full, "label": [label(f) for f in full],
                        "mean_abs_shap": np.abs(contrib[:, :-1]).mean(axis=0)}).sort_values("mean_abs_shap", ascending=False)
    reasons = _spot_reasons(df, full, contrib)
    thresholds, curves = spot_thresholds(cfg, final, full, df)
    meta = {"features": full, "no_inflow_features": no_inflow, "threshold": thr, "trained_at": datetime.now().isoformat(timespec="seconds"),
            "mode": cfg.mode, "n_rows": int(len(df)), "n_pos": int(y.sum()),
            "typical_ante5_mm": float(np.nanmedian(df.rain_ante5d_mm)),
            "typical_month": int(df[df.y == 1].month.mode().iloc[0]) if y.sum() else 9,
            "cv": {k: v for k, v in res.items() if k != "models"}}
    (mdir / "meta.json").write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")
    thresholds.to_parquet(mdir / "spot_thresholds.parquet", index=False)
    curves.to_parquet(mdir / "spot_threshold_curves.parquet", index=False)
    reasons.to_parquet(mdir / "spot_reasons.parquet", index=False)
    imp.to_csv(rdir / "feature_importance.csv", index=False)
    df_oof.to_parquet(rdir / "oof_predictions.parquet", index=False)
    season_tab.to_csv(rdir / "season_table.csv", index=False)
    if len(lead):
        lead.to_csv(rdir / "lead_times.csv", index=False)
    (rdir / "metrics.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    _log_summary(res)
    return res


def _spot_wards(cfg) -> pd.DataFrame | None:
    spots, wards = read_layer(cfg, "spots"), read_layer(cfg, "wards")
    if spots is None or wards is None:
        return None
    j = gpd.sjoin(spots[["spot_id", "geometry"]], wards[["ward_id", "geometry"]], predicate="within", how="inner")
    return j[["spot_id", "ward_id"]].drop_duplicates("spot_id")


def _spot_reasons(df: pd.DataFrame, feats: list[str], contrib: np.ndarray, top: int = 4) -> pd.DataFrame:
    rows = []
    C = pd.DataFrame(contrib[:, :-1], columns=feats)
    for sid, idx in df.groupby("spot_id").groups.items():
        sel = np.array([i for i in idx if df.y.iloc[i] == 1]) if (df.loc[idx, "y"] == 1).any() else np.array(list(idx))
        mean_c = C.iloc[sel].mean()
        mean_x = df.iloc[sel][feats].mean()
        best = mean_c.sort_values(ascending=False).head(top)
        rows.append({"spot_id": sid, "based_on": "flood storms" if (df.loc[idx, "y"] == 1).any() else "all storms",
                     "reasons": json.dumps([{"feature": f, "label": label(f), "contribution": round(float(v), 3),
                                             "value": round(float(mean_x[f]), 3)} for f, v in best.items()])})
    return pd.DataFrame(rows)


def spot_thresholds(cfg, model, feats, df) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Wettest-hour rain at which each spot's flood probability crosses the threshold, for a design storm."""
    a, b, step = cfg.get("waterlogging.threshold_scan_mm", [5, 150, 5])
    xs = np.arange(a, b + step / 2, step, dtype=float)
    thr = float(cfg.get("waterlogging.probability_threshold", 0.5))
    rmod = RoutingModel(_runoff_dir(cfg))
    hyd = pd.read_parquet(_runoff_dir(cfg) / "spots_hydro.parquet")
    hyd["spot_code"] = hyd.spot_id.map({s: i for i, s in enumerate(sorted(hyd.spot_id))})
    ante5 = float(np.nanmedian(df.rain_ante5d_mm))
    month = int(df[df.y == 1].month.mode().iloc[0]) if (df.y == 1).any() else 9
    curves = []
    for x in xs:
        f = uniform_spot_features(rmod, hyd, design_hyetograph(x), ante5, 0.0, month,
                                  bool(cfg.get("runoff.use_amc", True)))
        curves.append(pd.DataFrame({"spot_id": f.spot_id, "peak60_mm": x, "p": model.predict_proba(f[feats])[:, 1]}))
    cur = pd.concat(curves, ignore_index=True)
    rows = []
    for sid, g in cur.groupby("spot_id"):
        g = g.sort_values("peak60_mm")
        hit = g[g.p >= thr]
        t60 = float(hit.peak60_mm.iloc[0]) if len(hit) else np.nan
        rows.append({"spot_id": sid, "threshold_60min_mm": t60,
                     "threshold_storm_mm": t60 * DESIGN_TOTAL_PER_PEAK if t60 == t60 else np.nan,
                     "p_at_50mm": float(np.interp(50, g.peak60_mm, g.p)),
                     "p_at_25mm": float(np.interp(25, g.peak60_mm, g.p))})
    out = pd.DataFrame(rows)
    log.info(f"spot thresholds: median wettest-hour threshold {np.nanmedian(out.threshold_60min_mm):.0f} mm "
             f"(range {np.nanmin(out.threshold_60min_mm):.0f}-{np.nanmax(out.threshold_60min_mm):.0f}); "
             f"{int(out.threshold_60min_mm.isna().sum())} spots stay below {thr:.0%} even at {xs[-1]:.0f} mm")
    return out, cur


def _log_summary(res: dict) -> None:
    m = res["models"]

    def g(name, key, sub="all_weighted"):
        return m[name][sub].get(key, float("nan"))

    log.info(f"  PR-AUC (storm-grouped CV): LightGBM {g('lgbm', 'pr_auc'):.3f} | without inflow "
             f"{g('lgbm_no_inflow', 'pr_auc'):.3f} | logistic {g('logistic', 'pr_auc'):.3f} | "
             f"rain-intensity only {g('rule', 'pr_auc'):.3f}  (base rate {g('lgbm', 'base_rate'):.3f})")
    d1, d2 = res["delta_pr_auc_vs_rule"], res["delta_pr_auc_inflow"]
    log.info(f"  PR-AUC gain over rain-only: {d1[0]:+.3f} [95% CI {d1[1]:+.3f}, {d1[2]:+.3f}]; "
             f"from inflow features: {d2[0]:+.3f} [{d2[1]:+.3f}, {d2[2]:+.3f}]")
    log.info(f"  recall: 50 mm/h rule {g('rule', 'recall'):.2f} at alert rate {res['rule_alert_rate']:.3f}; "
             f"LightGBM at the same alert rate {m['lgbm'].get('recall_at_rule_alert_rate', float('nan')):.2f}; "
             f"LightGBM at p>=0.5 {m['lgbm']['all_weighted_at_threshold']['recall']:.2f} "
             f"(precision {m['lgbm']['all_weighted_at_threshold']['precision']:.2f})")
    if "lead_time" in res:
        lt = res["lead_time"]
        log.info(f"  nowcast: {lt['share_warned']:.0%} of reported floods warned; median lead "
                 f"{lt['median_lead_min']:.0f} min before the first report")


def load(cfg):
    mdir = cfg.out("models", "waterlogging", "x", mkdir=False).parent
    if not (mdir / "model.txt").exists():
        return None, None
    return lgb.Booster(model_file=str(mdir / "model.txt")), json.loads((mdir / "meta.json").read_text(encoding="utf-8"))
