"""Figures and a markdown report (reports/<mode>/REPORT.md) with the paper's concluding statement filled in."""
from __future__ import annotations

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import precision_recall_curve  # noqa: E402

from stormrisk import log  # noqa: E402

COLORS = {"lgbm": "#1f5fbf", "lgbm_no_inflow": "#7aa6e8", "logistic": "#d08a1e", "rule": "#9a9a9a"}
NAMES = {"lgbm": "LightGBM (rain + inflow + terrain)", "lgbm_no_inflow": "LightGBM without inflow",
         "logistic": "Logistic regression", "rule": "Rain intensity only (50 mm/h rule score)"}


def _read_json(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _fmt(v, nd=3):
    try:
        return "n/a" if v is None or v != v else f"{v:.{nd}f}"
    except TypeError:
        return str(v)


def figures(cfg) -> list[str]:
    fdir = cfg.report("figures", "x").parent
    made = []
    oofp = cfg.report("waterlogging", "oof_predictions.parquet")
    if oofp.exists():
        o = pd.read_parquet(oofp)
        fig, ax = plt.subplots(figsize=(5.5, 4.5))
        for k in ("lgbm", "lgbm_no_inflow", "logistic", "rule"):
            score = o.rule_score if k == "rule" else o[f"p_{k}"]
            if o.y.nunique() < 2:
                continue
            p, r, _ = precision_recall_curve(o.y, score, sample_weight=o.weight)
            ax.plot(r, p, label=NAMES[k], color=COLORS[k], lw=2 if k == "lgbm" else 1.3)
        ax.axhline(np.average(o.y, weights=o.weight), color="#cccccc", ls=":", lw=1, label="base rate")
        ax.set_xlabel("Recall (share of floods caught)")
        ax.set_ylabel("Precision (share of alerts that were right)")
        ax.set_title("Waterlogging: storm-grouped cross-validation")
        ax.legend(fontsize=7, loc="upper right")
        fig.tight_layout()
        fig.savefig(fdir / "waterlogging_pr_curves.png", dpi=160)
        plt.close(fig)
        made.append("waterlogging_pr_curves.png")
        # reliability
        fig, ax = plt.subplots(figsize=(4.5, 4.5))
        bins = np.linspace(0, 1, 11)
        idx = np.clip(np.digitize(o.p_lgbm, bins) - 1, 0, 9)
        obs = [np.average(o.y[idx == b], weights=o.weight[idx == b]) if (idx == b).any() else np.nan for b in range(10)]
        mid = (bins[:-1] + bins[1:]) / 2
        ax.plot([0, 1], [0, 1], color="#bbbbbb", ls="--", lw=1)
        ax.plot(mid, obs, "o-", color=COLORS["lgbm"])
        ax.set_xlabel("Predicted flood probability")
        ax.set_ylabel("Observed flood share")
        ax.set_title("Calibration (LightGBM)")
        fig.tight_layout()
        fig.savefig(fdir / "waterlogging_calibration.png", dpi=160)
        plt.close(fig)
        made.append("waterlogging_calibration.png")
    for mod in ("waterlogging", "treefall"):
        ip = cfg.report(mod, "feature_importance.csv")
        if ip.exists():
            imp = pd.read_csv(ip).head(12).iloc[::-1]
            fig, ax = plt.subplots(figsize=(6, 4.2))
            ax.barh(imp.label, imp.mean_abs_shap, color=COLORS["lgbm"] if mod == "waterlogging" else "#2e8b57")
            ax.set_xlabel("Mean |SHAP| (log-odds)")
            ax.set_title(f"What drives the {mod.replace('treefall', 'tree-fall')} model")
            fig.tight_layout()
            fig.savefig(fdir / f"{mod}_shap_importance.png", dpi=160)
            plt.close(fig)
            made.append(f"{mod}_shap_importance.png")
    sp = cfg.report("waterlogging", "season_table.csv")
    if sp.exists():
        s = pd.read_csv(sp)
        if len(s):
            fig, ax = plt.subplots(figsize=(6, 3.6))
            x = np.arange(len(s))
            ax.bar(x - 0.2, s.pr_auc_lgbm, 0.4, label="LightGBM", color=COLORS["lgbm"])
            ax.bar(x + 0.2, s.pr_auc_rule, 0.4, label="Rain intensity only", color=COLORS["rule"])
            ax.set_xticks(x, s.season.astype(str))
            ax.set_ylabel("PR-AUC on the held-out season")
            ax.set_title("Each season tested on a model trained on the others")
            ax.legend(fontsize=8)
            fig.tight_layout()
            fig.savefig(fdir / "waterlogging_by_season.png", dpi=160)
            plt.close(fig)
            made.append("waterlogging_by_season.png")
    tp = cfg.out("models", "waterlogging", "spot_thresholds.parquet", mkdir=False)
    if tp.exists():
        t = pd.read_parquet(tp)
        fig, ax = plt.subplots(figsize=(5.5, 3.6))
        v = t.threshold_60min_mm.dropna()
        ax.hist(v, bins=np.arange(0, 155, 5), color=COLORS["lgbm"])
        ax.axvline(float(cfg.get("waterlogging.rule_mm_per_hour", 50)), color="#c0392b", ls="--", label="KSNDMC 50 mm/h alert")
        ax.set_xlabel("Wettest-hour rain at which the spot floods (mm)")
        ax.set_ylabel("Number of spots")
        ax.set_title("Each spot has its own threshold")
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(fdir / "spot_thresholds.png", dpi=160)
        plt.close(fig)
        made.append("spot_thresholds.png")
    pp = cfg.report("treefall", "per_storm.csv")
    if pp.exists():
        p = pd.read_csv(pp)
        if len(p):
            fig, ax = plt.subplots(figsize=(5.5, 4))
            ax.scatter(p.gust_max_kmh, p.topk_recall_model, s=10 + p.n_falls, color="#2e8b57", alpha=.7, label="Tree-fall model")
            ax.scatter(p.gust_max_kmh, p.topk_recall_biggest_trees, s=10 + p.n_falls, color=COLORS["rule"], alpha=.6,
                       label="Biggest trees first")
            ax.set_xlabel("Strongest gust in the storm (km/h)")
            ax.set_ylabel(f"Falls caught in the top {float(cfg.get('treefall.top_share', .05)):.0%} of segments")
            ax.set_title("Tree falls, storm by storm (held out)")
            ax.legend(fontsize=8)
            fig.tight_layout()
            fig.savefig(fdir / "treefall_per_storm.png", dpi=160)
            plt.close(fig)
            made.append("treefall_per_storm.png")
    return made


def write_report(cfg) -> str:
    wl = _read_json(cfg.report("waterlogging", "metrics.json"))
    tf = _read_json(cfg.report("treefall", "metrics.json"))
    pl = _read_json(cfg.out("planner", "plan_summary.json", mkdir=False))
    figs = figures(cfg)
    L = []
    L.append(f"# {cfg.title}: results ({cfg.mode} mode)\n")
    if cfg.is_demo:
        L.append("> **SYNTHETIC DEMO CITY. These numbers only show the pipeline works. Do not report them.**\n")
    if wl:
        m = wl["models"]
        L.append("## Module 1: waterlogging\n")
        L.append(f"{wl['n_rows']:,} labelled spot-storms, {wl['n_pos']} floods, {wl['n_storms']} storms, "
                 f"{wl['n_seasons']} seasons. Storm-grouped cross-validation (no storm in both train and test).\n")
        L.append("| Model | PR-AUC | ROC-AUC | Brier | Recall @0.5 | Precision @0.5 | PR-AUC (strong labels) |")
        L.append("|---|---|---|---|---|---|---|")
        for k in ("lgbm", "lgbm_no_inflow", "logistic", "rule"):
            a = m[k]["all_weighted"]
            s = m[k].get("strong_labels", {})
            L.append(f"| {NAMES[k]} | {_fmt(a.get('pr_auc'))} | {_fmt(a.get('roc_auc'))} | {_fmt(a.get('brier'))} | "
                     f"{_fmt(a.get('recall'), 2)} | {_fmt(a.get('precision'), 2)} | {_fmt(s.get('pr_auc'))} |")
        d1, d2 = wl["delta_pr_auc_vs_rule"], wl["delta_pr_auc_inflow"]
        L.append(f"\n* **RQ1** PR-AUC gain over rain intensity alone: **{d1[0]:+.3f}** (95% storm-bootstrap CI "
                 f"{d1[1]:+.3f} to {d1[2]:+.3f}). The 50 mm/h rule alerted on {wl['rule_alert_rate']:.1%} of "
                 f"spot-storms with recall {_fmt(m['rule']['all_weighted']['recall'], 2)}; at the same alert rate "
                 f"the model's recall is {_fmt(m['lgbm'].get('recall_at_rule_alert_rate'), 2)}.")
        L.append(f"* **RQ2** PR-AUC gain from physics-based inflow: **{d2[0]:+.3f}** (95% CI {d2[1]:+.3f} to {d2[2]:+.3f}).")
        if "lead_time" in wl:
            lt = wl["lead_time"]
            L.append(f"* Nowcast (rain observed so far, no forecast): {lt['share_warned']:.0%} of floods with a report time "
                     f"were warned; median lead {_fmt(lt['median_lead_min'], 0)} min; "
                     f"{lt['share_warned_30min_ahead']:.0%} warned 30+ min ahead.")
        if "ward_spearman_mean" in wl:
            L.append(f"* Ward check (each season held out): mean Spearman correlation between predicted flooding and "
                     f"flood complaints per ward = {wl['ward_spearman_mean']:.2f}.")
        L.append("")
    if tf:
        a = tf.get("all_segments", {})
        L.append("## Module 3: tree falls\n")
        L.append(f"{tf['n_pos']:,} segment-storms with a fall, {tf['n_storms']} storms. Evaluated on every modelled "
                 "segment of held-out storms.\n")
        L.append("| | PR-AUC | Falls caught in the riskiest top {:.0%} |".format(tf["top_share"]))
        L.append("|---|---|---|")
        L.append(f"| Tree-fall model | {_fmt(a.get('pr_auc_model'))} | {_fmt(a.get('topk_recall_model'), 2)} |")
        L.append(f"| Biggest trees first | {_fmt(a.get('pr_auc_biggest_trees'))} | {_fmt(a.get('topk_recall_biggest_trees'), 2)} |")
        if "delta_topk_recall" in tf:
            d = tf["delta_topk_recall"]
            L.append(f"\n* **RQ4** top-share recall gain over the biggest-trees rule: **{d[0]:+.2f}** (95% CI {d[1]:+.2f} to {d[2]:+.2f}).")
        if "ward_spearman_mean" in tf:
            L.append(f"* Ward check vs tree-fall complaints (seasons held out): mean Spearman {tf['ward_spearman_mean']:.2f}.")
        L.append("")
    if pl:
        L.append("## Module 2: rain capture\n")
        L.append(f"Design storm {pl['design_storm_mm']:.0f} mm, budget Rs {pl['budget_inr'] / 1e5:,.0f} lakh: "
                 f"{pl['n_sites']} sites ({pl['n_roofs']} roofs, {pl['n_recharge_sites']} recharge sites) capture "
                 f"{pl['captured_m3']:,.0f} m3; inflow at the 10 worst spots cut by {pl['worst10_inflow_cut_pct']:.1f}%; "
                 f"{pl['spots_fixed']} of {pl['spots_with_excess']} overloaded spots brought under capacity. "
                 "Budget and storm curves: `data/processed/<mode>/planner/plan_budget_curve.csv`, `plan_storm_curve.csv`. "
                 "Costs are placeholders until KSCST/BWSSB figures arrive.\n")
    # concluding statement
    if wl:
        lt = wl.get("lead_time", {})
        hrs = lt.get("median_lead_min", float("nan")) / 60
        rec = wl["models"]["lgbm"]["all_weighted_at_threshold"]["recall"] * 100
        d2 = wl["delta_pr_auc_inflow"][0]
        cut = pl["worst10_inflow_cut_pct"] if pl else float("nan")
        nsites = pl["n_sites"] if pl else "__"
        beats = "beating" if wl["delta_pr_auc_vs_rule"][1] > 0 else "compared with"
        L.append("## The paper's concluding statement (auto-filled)\n")
        L.append(f"> \"Using only open and government data, we predicted storm road blockages {hrs:.1f} hours ahead "
                 f"with {rec:.0f}% recall, {beats} the city's 50 mm/hour rule. Adding physics-based inflow improved "
                 f"prediction by {d2:+.3f} PR-AUC. Capturing rain at {nsites} targeted sites would cut water reaching the "
                 f"worst spots by {cut:.1f}%.\"\n")
        L.append("Lead time here is a nowcast (rain observed so far). With forecast rain it can be longer; "
                 "report it the way it was measured.\n")
    if figs:
        L.append("## Figures\n")
        for f in figs:
            L.append(f"![{f}](figures/{f})")
    text = "\n".join(L) + "\n"
    out = cfg.report("REPORT.md")
    out.write_text(text, encoding="utf-8")
    log.info(f"report written: {out}  ({len(figs)} figures)")
    return text
