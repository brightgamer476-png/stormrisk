"""Risk for any storm: a what-if storm (same rain everywhere) or a forecast (rain per gauge, gust per station).

P_water per spot (Module 1) is passed to road segments within risk.water_radius_m; P_tree per segment comes
from Module 3; the two combine as P_blocked = 1 - (1 - P_water)(1 - P_tree)  (independence assumed, as stated
in the paper).
"""
from __future__ import annotations

from functools import lru_cache

import geopandas as gpd
import numpy as np
import pandas as pd

from stormrisk import geo
from stormrisk.features.segments import segment_static
from stormrisk.hydro.network import RoutingModel
from stormrisk.io.layers import read_layer
from stormrisk.models import treefall as tf_mod
from stormrisk.models import waterlogging as wl_mod
from stormrisk.models.scenario_inputs import hyetograph, inflow_features, window_stats


class RiskEngine:
    """Loads models and layers once; answers risk questions fast (used by the CLI and the web API)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.rmod = RoutingModel(cfg.out("runoff", "x", mkdir=False).parent)
        self.hyd = pd.read_parquet(cfg.out("runoff", "spots_hydro.parquet", mkdir=False))
        self.hyd["spot_code"] = self.hyd.spot_id.map({s: i for i, s in enumerate(sorted(self.hyd.spot_id))})
        self.wl, self.wl_meta = wl_mod.load(cfg)
        self.tf, self.tf_meta = tf_mod.load(cfg)
        self.spots = read_layer(cfg, "spots")
        self.segments = read_layer(cfg, "segments")
        self.static = segment_static(cfg) if self.tf is not None else None
        self.use_amc = bool(cfg.get("runoff.use_amc", True))
        # spot -> nearby segments
        self.spot_seg = None
        if self.segments is not None and self.spots is not None:
            r = float(cfg.get("risk.water_radius_m", 150))
            j = gpd.sjoin_nearest(self.segments[["seg_id", "geometry"]], self.spots[["spot_id", "geometry"]],
                                  max_distance=r, how="inner", distance_col="d")
            self.spot_seg = j[["seg_id", "spot_id", "d"]]

    # ---- spots -------------------------------------------------------------------------
    def spot_risk_uniform(self, total_mm: float, peak60_mm: float | None, ante5_mm: float, ante24_mm: float = 0.0,
                          month: int = 9) -> pd.DataFrame:
        series = hyetograph(total_mm, peak60_mm)
        st = window_stats(series)
        f = inflow_features(self.rmod, np.atleast_2d(series), np.array([ante5_mm]), self.use_amc)
        f = f.merge(self.hyd, on="spot_id", how="left")
        for k, v in st.items():
            f[k] = v
        f["rain_ante24_mm"], f["rain_ante5d_mm"], f["month"] = ante24_mm, ante5_mm, month
        return self._predict_spots(f)

    def spot_risk_gauges(self, block: np.ndarray, gauge_stats: pd.DataFrame, ante5: np.ndarray, month: int) -> pd.DataFrame:
        """block: (G, T) rain in routing-gauge order; gauge_stats: rain features per gauge (index = gauge_id)."""
        f = inflow_features(self.rmod, block, ante5, self.use_amc).merge(self.hyd, on="spot_id", how="left")
        gs = gauge_stats.dropna(subset=["rain_total_mm"])
        gl = read_layer(self.cfg, "gauges")
        gl = gl[gl.gauge_id.isin(gs.index)]
        if len(gl):
            _, gi = geo.nearest(geo.xy(self.spots), geo.xy(gl))
            near = gl.gauge_id.to_numpy()[gi]
            rf = gs.loc[near].reset_index(drop=True)
            rf["spot_id"] = self.spots.spot_id.to_numpy()
            f = f.merge(rf, on="spot_id", how="left")
        f["month"] = month
        return self._predict_spots(f)

    def _predict_spots(self, f: pd.DataFrame) -> pd.DataFrame:
        out = f[["spot_id"]].copy()
        if self.wl is None:
            out["p_water"] = np.nan
            return out
        feats = self.wl_meta["features"]
        X = f.reindex(columns=feats)
        out["p_water"] = self.wl.predict(X)
        contrib = self.wl.predict(X, pred_contrib=True)[:, :-1]
        top = np.argsort(-contrib, axis=1)[:, :3]
        out["top_reasons"] = [",".join(feats[j] for j in row) for row in top]
        for k in ("rain_max60_mm", "rain_total_mm", "inflow_drain_m3", "inflow_local_m3"):
            if k in f:
                out[k] = f[k].to_numpy()
        return out

    # ---- segments ------------------------------------------------------------------------
    def segment_risk(self, gust_kmh, rain_total, peak60, ante24, ante5, month) -> pd.DataFrame:
        """Scalars or arrays aligned with self.static rows."""
        if self.tf is None or self.static is None:
            return pd.DataFrame({"seg_id": self.segments.seg_id if self.segments is not None else [], "p_tree": np.nan})
        d = self.static.copy()
        d["gust_max_kmh"] = gust_kmh
        d["rain_total_mm"] = rain_total
        d["rain_max60_mm"] = peak60
        d["rain_ante24_mm"] = ante24
        d["rain_ante5d_mm"] = ante5
        d["month"] = month
        feats = self.tf_meta["features"]
        p = np.where(d.population.to_numpy(), self.tf.predict(d.reindex(columns=feats)), 0.0)
        return pd.DataFrame({"seg_id": d.seg_id, "p_tree": p})

    # ---- combine ---------------------------------------------------------------------------
    def combine(self, spots_p: pd.DataFrame, seg_p: pd.DataFrame) -> pd.DataFrame:
        segs = self.segments[["seg_id", "road_name", "highway", "road_rank"]].copy()
        segs = segs.merge(seg_p, on="seg_id", how="left")
        segs["p_tree"] = segs.p_tree.fillna(0)
        segs["p_water"] = 0.0
        if self.spot_seg is not None and len(self.spot_seg) and spots_p.p_water.notna().any():
            pw = self.spot_seg.merge(spots_p[["spot_id", "p_water"]], on="spot_id")
            mx = pw.groupby("seg_id").p_water.max()
            segs["p_water"] = segs.seg_id.map(mx).fillna(0).to_numpy()
        segs["p_blocked"] = 1 - (1 - segs.p_water) * (1 - segs.p_tree)
        segs["dominant"] = np.where(segs.p_water >= segs.p_tree, "water", "tree")
        return segs

    def scenario(self, total_mm: float, peak60_mm: float | None, gust_kmh: float, ante5_mm: float = 20.0,
                 ante24_mm: float = 0.0, month: int = 9) -> dict:
        sp = self.spot_risk_uniform(total_mm, peak60_mm, ante5_mm, ante24_mm, month)
        pk = window_stats(hyetograph(total_mm, peak60_mm))["rain_max60_mm"]
        sg = self.segment_risk(gust_kmh, total_mm, pk, ante24_mm, ante5_mm, month)
        return {"spots": sp, "segments": self.combine(sp, sg)}


@lru_cache(maxsize=2)
def engine(cfg_id: int, cfg) -> RiskEngine:  # cached per config object
    return RiskEngine(cfg)
