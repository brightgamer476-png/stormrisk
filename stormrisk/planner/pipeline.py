"""Step `plan`: rank rain-capture sites by how much water they keep away from the worst flood spots.

Candidates
  * roofs: building footprints >= planner.min_roof_m2, plus any roof inside a public site (school, office...)
  * open spaces: parks, playgrounds, open public land >= planner.min_open_space_m2 -> recharge wells
  Buildings already harvesting (rwh_existing) are skipped. Only sites whose water flows through at least
  one flood spot are kept.
Water a site removes in a storm of P mm
  * roof: min(storage, roof_area * P * roof_runoff_coef)
  * open space: min(well capacity, water flowing past the site from upstream)
"""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from stormrisk import geo, log
from stormrisk.hydro import runoff as ro
from stormrisk.hydro import terrain as tr
from stormrisk.hydro.grid import read_tif
from stormrisk.hydro.network import RoutingModel, downstream_spots
from stormrisk.hydro.pipeline import load_terrain
from stormrisk.io.layers import read_layer
from stormrisk.planner.optimize import lazy_greedy

P_GRID = np.array([10, 20, 30, 40, 50, 60, 75, 90, 100, 125, 150, 200], dtype=float)


def _runoff_dir(cfg):
    return cfg.out("runoff", "x", mkdir=False).parent


def build_candidates(cfg) -> gpd.GeoDataFrame | None:
    t = load_terrain(cfg)
    grid = t["grid"]
    rdir = _runoff_dir(cfg)
    rm = RoutingModel(rdir)
    first = np.load(rdir / "drain_first_pp.npy")
    next_pp = np.load(rdir / "drain_next_pp.npy")
    pp_of_spot = np.load(rdir / "drain_pp_of_spot.npy")
    n_pp = int(next_pp.size)
    spots_of_pp: list[list[int]] = [[] for _ in range(n_pp)]
    for s, p in enumerate(pp_of_spot):
        if p >= 0:
            spots_of_pp[int(p)].append(s)
    opts = cfg.table("rwh_options.csv").set_index("type")  # column "type" in the CSV
    min_roof = float(cfg.get("planner.min_roof_m2", 300))
    min_open = float(cfg.get("planner.min_open_space_m2", 1000))
    coef = float(cfg.get("runoff.roof_runoff_coef", 0.85))

    frames = []
    b = read_layer(cfg, "buildings")
    pub = read_layer(cfg, "public_sites")
    if b is not None and len(b):
        roofs = b[b.area_m2 >= min_roof].copy()
        if pub is not None and len(pub):
            pub_poly = pub[pub.geometry.geom_type.isin(["Polygon", "MultiPolygon"]) &
                           pub.kind.isin(["school", "college", "hospital", "government"])]
            if len(pub_poly):
                pj = pub_poly[["kind", "geometry"]].rename(columns={"kind": "pub_kind"})
                inside = gpd.sjoin(b[b.area_m2 >= 100], pj, predicate="intersects")
                extra = b.loc[inside.index.unique()].copy()
                extra["kind"] = inside.groupby(level=0)["pub_kind"].first()
                roofs = pd.concat([roofs, extra[~extra.index.isin(roofs.index)]])
        rwh = read_layer(cfg, "rwh_existing")
        if rwh is not None and len(rwh):
            hit = gpd.sjoin_nearest(roofs[["geometry"]], rwh[["geometry"]], max_distance=10, how="inner")
            n0 = len(roofs)
            roofs = roofs[~roofs.index.isin(hit.index)]
            log.info(f"skipped {n0 - len(roofs)} roofs that already harvest rain")
        o = opts.loc["roof_storage"]
        roofs = gpd.GeoDataFrame({
            "site_type": "roof_storage",
            "name": roofs["name"].to_numpy() if "name" in roofs else None,
            "kind": roofs["kind"].fillna("building").to_numpy() if "kind" in roofs else "building",
            "area_m2": roofs.area_m2.to_numpy(),
            "capacity_m3": roofs.area_m2.to_numpy() * float(o.storage_l_per_m2) / 1000.0,
            "geometry": roofs.geometry.to_numpy()}, crs=cfg.crs)
        roofs["cost_inr"] = float(o.cost_fixed_inr) + float(o.cost_per_m3_inr) * roofs["capacity_m3"]
        roofs["recharge"] = int(o.recharge)
        frames.append(roofs)
    if pub is not None and len(pub):
        op = pub[pub.kind.isin(["park", "playground", "open_space"]) & (pub.area_m2 >= min_open)].copy()
        if len(op):
            o = opts.loc["recharge_well"]
            n_units = np.clip(np.floor(op.area_m2 / float(o.m2_per_unit)), 1, float(o.max_units))
            frames.append(gpd.GeoDataFrame({
                "site_type": "recharge_well", "name": op["name"].to_numpy(), "kind": op["kind"].to_numpy(),
                "area_m2": op.area_m2.to_numpy(), "n_units": n_units.to_numpy(),
                "capacity_m3": n_units.to_numpy() * float(o.capacity_m3_per_unit),
                "cost_inr": n_units.to_numpy() * float(o.cost_per_unit_inr),
                "recharge": int(o.recharge), "geometry": op.geometry.to_numpy()}, crs=cfg.crs))
    if not frames:
        log.warn("no candidate sites: add buildings/ and/or public_sites/ (run download buildings / osm)")
        return None
    cand = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs=cfg.crs)
    pts = cand.geometry.representative_point()
    cells = grid.flat(pts.x.to_numpy(), pts.y.to_numpy())
    cand["cell"] = cells
    fp = np.where(cells >= 0, first[np.maximum(cells, 0)], -1)
    downs = [downstream_spots(int(p), next_pp, spots_of_pp) if p >= 0 else [] for p in fp]
    cand["down_spots"] = [" ".join(map(str, d)) for d in downs]
    cand["n_down_spots"] = [len(d) for d in downs]
    n0 = len(cand)
    cand = cand[cand.n_down_spots > 0].copy()
    log.info(f"candidates: {n0:,} sites, {len(cand):,} drain through at least one flood spot")
    if not len(cand):
        return None
    if len(cand) > int(cfg.get("planner.max_candidates", 20000)):
        cand = cand.sort_values("capacity_m3", ascending=False).head(int(cfg.get("planner.max_candidates")))

    # water flowing past each site, for a ladder of storm sizes (open spaces intercept street runoff)
    cn = read_tif(rdir / "cn.tif")[0].ravel()
    valid = t["valid"]
    flows = np.zeros((len(cand), len(P_GRID)))
    cc = cand["cell"].to_numpy()
    for k, P in enumerate(P_GRID):
        q = np.where(valid, ro.scs_runoff(P, np.nan_to_num(cn, nan=85.0), rm.ia_ratio), 0.0) * grid.cell_area / 1000.0
        acc = tr.accumulate(t["down"], t["order"], q)
        flows[:, k] = acc[cc]
    for k, P in enumerate(P_GRID):
        cand[f"flow_{int(P)}"] = flows[:, k]
    cand["roof_coef"] = coef

    # groundwater score (recharge sites only)
    gw = read_layer(cfg, "groundwater")
    cand["gw_score"] = 0.0
    if gw is not None and len(gw) and gw.decline_m_per_yr.notna().any():
        g = gw.dropna(subset=["decline_m_per_yr"])
        _, gi = geo.nearest(np.c_[cand.geometry.representative_point().x, cand.geometry.representative_point().y],
                            geo.xy(g))
        decl = g.decline_m_per_yr.to_numpy()[gi]
        scale = max(np.percentile(g.decline_m_per_yr.clip(lower=0), 90), 0.1)
        cand["gw_score"] = np.where(cand.recharge.to_numpy() > 0, np.clip(decl / scale, 0, 1), 0.0)
    cand = cand.reset_index(drop=True)
    cand.insert(0, "cand_id", [f"C{i:06d}" for i in range(len(cand))])
    return cand


def captured(cand: pd.DataFrame, P: float) -> np.ndarray:
    """Water each site removes in a storm of P mm (m3)."""
    flow = np.array([np.interp(P, P_GRID, row) for row in cand[[f"flow_{int(p)}" for p in P_GRID]].to_numpy()])
    roof = np.minimum(cand.capacity_m3.to_numpy(), cand.area_m2.to_numpy() * P / 1000.0 * cand.roof_coef.to_numpy())
    well = np.minimum(cand.capacity_m3.to_numpy(), flow)
    return np.where(cand["site_type"].to_numpy() == "roof_storage", roof, well)


def spot_capacity(cfg, rm: RoutingModel) -> tuple[np.ndarray, str]:
    """Water each spot copes with: model thresholds if trained (Part 2), else the capacity storm."""
    src = str(cfg.get("planner.capacity_source", "auto"))
    thr_path = cfg.out("models", "waterlogging", "spot_thresholds.parquet", mkdir=False)
    if src in ("auto", "model") and thr_path.exists():
        th = pd.read_parquet(thr_path).set_index("spot_id").reindex(rm.spots.spot_id)
        P = th["threshold_storm_mm"].fillna(float(cfg.get("planner.capacity_storm_mm", 30))).to_numpy()
        cap = np.array([rm.inflow_design(p, "drain")[i] for i, p in enumerate(P)])
        return cap, "model thresholds"
    P = float(cfg.get("planner.capacity_storm_mm", 30))
    return rm.inflow_design(P, "drain"), f"{P:.0f} mm capacity storm"


def spot_weights(cfg, rm: RoutingModel) -> np.ndarray:
    lab = cfg.out("labels", "waterlogging_labels.parquet", mkdir=False)
    w = np.ones(len(rm.spots))
    if lab.exists():
        l = pd.read_parquet(lab)
        n = l[l.y == 1].groupby("spot_id").size().reindex(rm.spots.spot_id).fillna(0).to_numpy()
        w = 1.0 + n
    return w


def _select(cand, vols, down, inflow, cap, w, budget, objective, gw_bonus):
    """Run the optimiser for one budget. Returns selected indices, gains, per-spot reduction."""
    excess = np.maximum(inflow - cap, 0)
    if objective == "total":
        target, weight = inflow.copy(), w.copy()
    elif objective == "excess":
        target, weight = excess, w.copy()
    else:  # excess_share: every spot counts by the SHARE of its excess removed (big drains do not swamp small spots)
        target = excess
        with np.errstate(divide="ignore", invalid="ignore"):
            weight = np.where(excess > 0, w / excess, 0.0)
    sel, gains, _ = lazy_greedy(cand.cost_inr.to_numpy(float), vols, down, target, weight, budget,
                                cand.gw_score.to_numpy(float), gw_bonus)
    red = np.zeros(len(inflow))
    for i in sel:
        red[down[i]] += vols[i]
    return sel, gains, red


def run_plan(cfg, budget: float | None = None, design_mm: float | None = None) -> dict:
    rdir = _runoff_dir(cfg)
    rm = RoutingModel(rdir)
    pdir = cfg.out("planner", "x").parent
    try:
        cand = build_candidates(cfg)
    except ImportError as e:
        # candidates depend only on terrain, buildings and open spaces, not on rain or the models: where rasterio
        # cannot load (e.g. Windows Smart App Control) the last built list is reused so the plan can still be redone
        if not (pdir / "candidates.parquet").exists():
            raise
        log.warn(f"rasterio cannot load ({e}); reusing the existing planner/candidates.parquet")
        cand = gpd.read_parquet(pdir / "candidates.parquet")
    else:
        if cand is not None:
            cand.to_parquet(pdir / "candidates.parquet", index=False)
    if cand is None:
        return {}
    budget = float(budget or cfg.get("planner.budget_inr", 5e7))
    P = float(design_mm or cfg.get("planner.design_storm_mm", 75))
    inflow = rm.inflow_design(P, "drain")
    cap, cap_src = spot_capacity(cfg, rm)
    objective = str(cfg.get("planner.objective", "excess_share"))
    if objective != "total" and np.maximum(inflow - cap, 0).sum() <= 0:
        log.warn("no spot exceeds its capacity in the design storm: switching to the 'total' objective")
        objective = "total"
    w = spot_weights(cfg, rm)
    vols = captured(cand, P)
    down = [np.array(list(map(int, s.split())), dtype=int) for s in cand.down_spots]
    gw_bonus = float(cfg.get("planner.groundwater_bonus", 0.3))
    with log.Timer("lazy greedy selection"):
        sel, gains, red = _select(cand, vols, down, inflow, cap, w, budget, objective, gw_bonus)
    plan = cand.iloc[sel].copy()
    plan["rank"] = np.arange(1, len(sel) + 1)
    plan["captured_m3"] = vols[sel]
    plan["marginal_gain"] = gains
    plan["cum_cost_inr"] = plan.cost_inr.cumsum()
    plan.to_parquet(pdir / "plan.parquet", index=False)

    after = np.maximum(inflow - red, 0)
    eb_s, ea_s = np.maximum(inflow - cap, 0), np.maximum(after - cap, 0)
    spots_tab = pd.DataFrame({"spot_id": rm.spots.spot_id, "inflow_before_m3": inflow, "inflow_after_m3": after,
                              "capacity_m3": cap, "excess_before_m3": eb_s, "excess_after_m3": ea_s, "weight": w})
    spots_tab.to_parquet(pdir / "plan_spots.parquet", index=False)
    has = eb_s > 0
    share = np.where(has, 1 - ea_s / np.where(has, eb_s, 1), 0)
    worst = spots_tab.assign(_e=eb_s).sort_values(["weight", "_e"], ascending=False).head(10)

    # budget curve for the paper: benefit of 1/4x ... 4x the budget
    curve = []
    for f in (0.25, 0.5, 1.0, 2.0, 4.0):
        s_, _, r_ = _select(cand, vols, down, inflow, cap, w, budget * f, objective, gw_bonus)
        a_ = np.maximum(inflow - r_, 0)
        e_ = np.maximum(a_ - cap, 0)
        curve.append({"budget_inr": budget * f, "n_sites": len(s_),
                      "spent_inr": float(cand.cost_inr.to_numpy()[s_].sum()) if len(s_) else 0.0,
                      "captured_m3": float(vols[s_].sum()) if len(s_) else 0.0,
                      "spots_fixed": int(((eb_s > 0) & (e_ <= 1e-6)).sum()),
                      "mean_excess_share_removed_pct": float(100 * np.mean(np.where(has, 1 - e_ / np.where(has, eb_s, 1), 0)[has])) if has.any() else 0.0})
    pd.DataFrame(curve).to_csv(pdir / "plan_budget_curve.csv", index=False)

    # storm curve: how much the chosen plan cuts inflow at the worst spots for smaller / bigger storms
    widx = rm.spots.spot_id.isin(worst.spot_id).to_numpy()
    rows = []
    for Ps in sorted(set(cfg.get("runoff.design_storms_mm", [25, 50, 75, 100])) | {P}):
        inf_p = rm.inflow_design(Ps, "drain")
        v_p = captured(cand.iloc[sel], Ps) if len(sel) else np.array([])
        red_p = np.zeros(len(inf_p))
        for v, i in zip(v_p, sel):
            red_p[down[i]] += v
        aft = np.maximum(inf_p - red_p, 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            per = np.where(inf_p > 0, 1 - aft / inf_p, 0)
        rows.append({"storm_mm": Ps, "captured_m3": float(v_p.sum()) if len(v_p) else 0.0,
                     "worst10_inflow_cut_pct": float(100 * (1 - aft[widx].sum() / max(inf_p[widx].sum(), 1e-9))),
                     "median_spot_inflow_cut_pct": float(100 * np.median(per)),
                     "max_spot_inflow_cut_pct": float(100 * per.max()) if len(per) else 0.0})
    pd.DataFrame(rows).to_csv(pdir / "plan_storm_curve.csv", index=False)

    summary = {
        "design_storm_mm": P, "budget_inr": budget, "spent_inr": float(plan.cost_inr.sum()),
        "n_sites": int(len(plan)), "n_roofs": int((plan["site_type"] == "roof_storage").sum()),
        "n_recharge_sites": int((plan["site_type"] == "recharge_well").sum()),
        "captured_m3": float(plan.captured_m3.sum()), "objective": objective, "capacity_from": cap_src,
        "spots_with_excess": int(has.sum()), "spots_fixed": int((has & (ea_s <= 1e-6)).sum()),
        "mean_excess_share_removed_pct": float(100 * share[has].mean()) if has.any() else 0.0,
        "excess_before_m3": float(eb_s.sum()), "excess_after_m3": float(ea_s.sum()),
        "worst10_spots": worst.spot_id.tolist(),
        "worst10_inflow_cut_pct": float(100 * (1 - worst.inflow_after_m3.sum() / max(worst.inflow_before_m3.sum(), 1e-9))),
        "n_candidates": int(len(cand)),
    }
    (pdir / "plan_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    log.info(f"plan: {summary['n_sites']} sites ({summary['n_roofs']} roofs, {summary['n_recharge_sites']} recharge "
             f"sites) for Rs {summary['spent_inr'] / 1e5:,.1f} lakh of Rs {budget / 1e5:,.1f} lakh; capture "
             f"{summary['captured_m3']:,.0f} m3 in a {P:.0f} mm storm")
    log.info(f"      {summary['spots_fixed']} of {summary['spots_with_excess']} overloaded spots brought under "
             f"capacity; on average {summary['mean_excess_share_removed_pct']:.0f}% of the water above capacity removed")
    return summary


def what_if(cfg, site_ids: list[str], P: float) -> pd.DataFrame:
    """Inflow at every spot for a storm of P mm, before and after switching on the given sites."""
    rm = RoutingModel(_runoff_dir(cfg))
    cand = pd.read_parquet(cfg.out("planner", "candidates.parquet", mkdir=False))
    sel = cand[cand.cand_id.isin(site_ids)]
    vols = captured(sel, P)
    inflow = rm.inflow_design(P, "drain")
    red = np.zeros(len(inflow))
    for v, ds in zip(vols, sel.down_spots):
        idx = np.array(list(map(int, ds.split())), dtype=int)
        red[idx] += v
    return pd.DataFrame({"spot_id": rm.spots.spot_id, "inflow_before_m3": inflow,
                         "inflow_after_m3": np.maximum(inflow - red, 0)})
