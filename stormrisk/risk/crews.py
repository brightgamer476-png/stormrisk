"""Crew planner: where to station pumps and tree-cutting teams before a storm, and the pre-monsoon
pruning list.

Staging: greedy maximum coverage. Each candidate depot covers the risk within crews.radius_km (straight
line x crews.detour_factor ~ road distance); we pick k depots that cover the most expected flooding
(pumps) or expected tree falls (tree teams). Candidates are data/raw/depots, or points every ~1 km along
major roads if none were given.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from stormrisk import geo
from stormrisk.io.layers import read_layer


def candidate_depots(cfg) -> gpd.GeoDataFrame:
    dep = read_layer(cfg, "depots")
    if dep is not None and len(dep):
        return dep[["name", "kind", "geometry"]].reset_index(drop=True)
    roads = read_layer(cfg, "roads")
    major = roads[roads.road_rank <= 4]
    pts = []
    for line in major.geometry:
        for d in np.arange(0, line.length, 1000):
            pts.append(line.interpolate(d))
    g = gpd.GeoDataFrame({"name": [f"Road point {i + 1}" for i in range(len(pts))], "kind": "road_point"},
                         geometry=pts, crs=roads.crs)
    keep = geo.cluster_points(geo.xy(g), 500)
    return g.loc[pd.Series(range(len(g))).groupby(keep).first().to_numpy()].reset_index(drop=True)


def greedy_cover(cand_xy: np.ndarray, demand_xy: np.ndarray, demand_w: np.ndarray, k: int, radius: float):
    if len(cand_xy) == 0 or len(demand_xy) == 0 or k <= 0:
        return [], []
    tree = cKDTree(demand_xy)
    covers = tree.query_ball_point(cand_xy, r=radius)
    covered = np.zeros(len(demand_xy), bool)
    chosen, gains = [], []
    for _ in range(min(k, len(cand_xy))):
        best, best_gain = -1, 0.0
        for i, idx in enumerate(covers):
            if i in chosen or not idx:
                continue
            idx = np.asarray(idx)
            g = float(demand_w[idx[~covered[idx]]].sum())
            if g > best_gain:
                best, best_gain = i, g
        if best < 0:
            break
        chosen.append(best)
        gains.append(best_gain)
        covered[np.asarray(covers[best], dtype=int)] = True
    return chosen, gains


def plan_crews(cfg, spots_p: pd.DataFrame, segs: pd.DataFrame, pumps: int, teams: int) -> dict:
    dep = candidate_depots(cfg)
    radius = float(cfg.get("crews.radius_km", 3.0)) * 1000 / float(cfg.get("crews.detour_factor", 1.3))
    cxy = geo.xy(dep)
    spots = read_layer(cfg, "spots").merge(spots_p[["spot_id", "p_water"]], on="spot_id")
    seg_geo = read_layer(cfg, "segments")[["seg_id", "geometry"]].merge(segs[["seg_id", "p_tree"]], on="seg_id")
    mid = seg_geo.geometry.interpolate(0.5, normalized=True)
    out = {}
    for name, k, dxy, w in (("pumps", pumps, geo.xy(spots), spots.p_water.fillna(0).to_numpy()),
                            ("tree_teams", teams, np.c_[mid.x, mid.y], seg_geo.p_tree.fillna(0).to_numpy())):
        ch, gains = greedy_cover(cxy, dxy, w, k, radius)
        total = float(w.sum())
        sel = dep.iloc[ch].copy()
        sel["covered_risk"] = gains
        sel["rank"] = np.arange(1, len(ch) + 1)
        out[name] = {"sites": sel, "covered_share": float(sum(gains) / total) if total > 0 else 0.0,
                     "expected_total": total}
    return out


def pruning_list(cfg, segs: pd.DataFrame, n: int) -> pd.DataFrame:
    """Trees to inspect / prune first: segment fall risk in a design storm, shared among its trees by size,
    fall-prone species and poor health (a transparent heuristic, not a per-tree model)."""
    trees = read_layer(cfg, "trees")
    seg = read_layer(cfg, "segments")
    if trees is None or seg is None:
        return pd.DataFrame()
    j = gpd.sjoin_nearest(trees, seg[["seg_id", "road_name", "geometry"]],
                          max_distance=float(cfg.get("treefall.tree_buffer_m", 15)), how="inner").drop_duplicates("tree_id")
    j = j.merge(segs[["seg_id", "p_tree"]], on="seg_id", how="left")
    w = (j.girth_cm.fillna(j.girth_cm.median()) / 100) ** 0.85 * (1 + 0.8 * j.prone) * (1 + 1.5 * j.poor_health)
    j["w"] = w
    j["priority"] = j.p_tree.fillna(0) * j.w / j.groupby("seg_id").w.transform("sum")
    top = j.sort_values("priority", ascending=False).head(n).to_crs(4326)
    return pd.DataFrame({"tree_id": top.tree_id, "species": top.species, "girth_cm": top.girth_cm,
                         "height_m": top.height_m, "health": top.health, "road": top.road_name, "seg_id": top.seg_id,
                         "priority": top.priority, "lat": top.geometry.y, "lon": top.geometry.x})
