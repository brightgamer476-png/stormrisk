"""Road-segment features for the tree-fall model.

Static (per ~100 m segment): trees within treefall.tree_buffer_m from the census (count, big trees,
girth, height, trunk area, fall-prone species, poor health), satellite canopy height (fills census gaps),
concrete around roots (field sample where available, otherwise built-up share around the segment as an
imagery proxy), road width and class, ward.
Per storm: strongest gust at the nearest reporting wind station, rain at the nearest reporting gauge.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from stormrisk import geo, log
from stormrisk.hydro.grid import make_grid, read_tif, resample_to_grid
from stormrisk.io.layers import read_layer
from stormrisk.io.readers import list_files

WEATHER = ["gust_max_kmh", "rain_total_mm", "rain_max60_mm", "rain_ante24_mm", "rain_ante5d_mm"]


def _canopy_max(cfg, seg: gpd.GeoDataFrame) -> np.ndarray:
    files = list_files(cfg.raw("canopy"), {".tif", ".tiff"})
    if not files:
        return np.full(len(seg), np.nan)
    b = seg.total_bounds
    grid = make_grid((b[0] - 50, b[1] - 50, b[2] + 50, b[3] + 50), 10.0, cfg.crs)
    ch = resample_to_grid(files, grid, "max", "float32", np.nan)
    off = float(cfg.get("treefall.tree_buffer_m", 15)) * 0.6
    # every ~10 m along every segment (at least 3 points), all segments at once: a whole city has ~300k
    geoms = np.asarray(seg.geometry.values)
    n = np.maximum(3, (shapely.length(geoms) // 10).astype(int) + 1)
    starts = np.r_[0, np.cumsum(n)[:-1]]
    rep = np.repeat(np.arange(len(seg)), n)
    frac = (np.arange(n.sum()) - np.repeat(starts, n)) / np.repeat(n - 1, n)
    pts = shapely.line_interpolate_point(geoms[rep], frac, normalized=True)
    xs, ys = shapely.get_x(pts), shapely.get_y(pts)
    best = np.full(len(xs), -np.inf)
    for dx, dy in ((0, 0), (off, 0), (-off, 0), (0, off), (0, -off)):
        r, c = grid.rc(xs + dx, ys + dy)
        ok = r >= 0
        v = np.full(len(xs), -np.inf)
        v[ok] = ch[r[ok], c[ok]]
        best = np.fmax(best, np.where(np.isfinite(v), v, -np.inf))
    out = np.maximum.reduceat(best, starts)
    return np.where(np.isfinite(out), out, np.nan)


def _concrete(cfg, seg: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray]:
    mid = seg.geometry.interpolate(0.5, normalized=True)
    mxy = np.c_[mid.x, mid.y]
    proxy = np.full(len(seg), np.nan)
    lc_path = cfg.out("runoff", "landcover.tif", mkdir=False)
    if lc_path.exists():
        lc, g = read_tif(lc_path)
        built = (lc == 50).astype(float)
        from scipy.ndimage import uniform_filter
        share = uniform_filter(built, size=3, mode="nearest")
        r, c = g.rc(mxy[:, 0], mxy[:, 1])
        ok = r >= 0
        proxy[ok] = share[r[ok], c[ok]] * 100
    out = proxy.copy()
    src = np.where(np.isfinite(proxy), "imagery", "none").astype(object)
    rc = read_layer(cfg, "root_concrete")
    if rc is not None and len(rc):
        d, i = geo.nearest(mxy, geo.xy(rc))
        near = d <= 150
        out[near] = rc.concrete_pct.to_numpy()[i[near]]
        src[near] = "field"
    return out, src


def segment_static(cfg, force: bool = False) -> pd.DataFrame:
    p = cfg.out("features", "segments_static.parquet")
    if p.exists() and not force:
        return pd.read_parquet(p)
    seg = read_layer(cfg, "segments")
    trees = read_layer(cfg, "trees")
    if seg is None or not len(seg):
        raise FileNotFoundError("no road segments: put roads in roads/ and run prepare")
    big = float(cfg.get("treefall.big_girth_cm", 150))
    f = pd.DataFrame({"seg_id": seg.seg_id.to_numpy(), "road_width_m": seg.road_width_m.to_numpy(),
                      "road_rank": seg.road_rank.to_numpy(), "length_m": seg.length_m.to_numpy()})
    if trees is not None and len(trees):
        j = gpd.sjoin_nearest(trees[["tree_id", "girth_cm", "height_m", "prone", "poor_health", "geometry"]],
                              seg[["seg_id", "geometry"]], max_distance=float(cfg.get("treefall.tree_buffer_m", 15)),
                              how="inner").drop_duplicates("tree_id")
        j["is_big"] = (j.girth_cm >= big).astype(int)
        j["basal"] = np.pi * (j.girth_cm / (2 * np.pi) / 100) ** 2
        j["prone_big"] = j.prone * j.is_big
        a = j.groupby("seg_id").agg(n_trees=("tree_id", "count"), n_big=("is_big", "sum"),
                                    max_girth_cm=("girth_cm", "max"), mean_girth_cm=("girth_cm", "mean"),
                                    max_height_m=("height_m", "max"), basal_area_m2=("basal", "sum"),
                                    share_prone=("prone", "mean"), n_prone_big=("prone_big", "sum"),
                                    share_poor=("poor_health", "mean"))
        f = f.merge(a, left_on="seg_id", right_index=True, how="left")
        log.info(f"trees on segments: {len(j):,} of {len(trees):,} census trees are within "
                 f"{cfg.get('treefall.tree_buffer_m', 15)} m of a road")
    for c in ("n_trees", "n_big", "basal_area_m2", "n_prone_big"):
        f[c] = f[c].fillna(0) if c in f else 0.0
    for c in ("max_girth_cm", "mean_girth_cm", "max_height_m", "share_prone", "share_poor"):
        if c not in f:
            f[c] = np.nan
    with log.Timer("canopy height along segments"):
        f["canopy_max_m"] = _canopy_max(cfg, seg)
    f["concrete_pct"], f["concrete_src"] = _concrete(cfg, seg)
    wards = read_layer(cfg, "wards")
    if wards is not None:
        mid = gpd.GeoDataFrame({"seg_id": seg.seg_id}, geometry=seg.geometry.interpolate(0.5, normalized=True),
                               crs=seg.crs)
        jw = gpd.sjoin(mid, wards[["ward_id", "geometry"]], predicate="within", how="left").drop_duplicates("seg_id")
        f["ward_id"] = jw.set_index("seg_id").reindex(f.seg_id).ward_id.to_numpy()
    f["population"] = (f.n_trees > 0) | (f.canopy_max_m.fillna(0) >= 5)
    f.to_parquet(p, index=False)
    log.info(f"segments: {int(f.population.sum()):,} of {len(f):,} have trees (census or canopy) and are modelled")
    return f


class SegmentWeather:
    """Per-storm weather for any (segment, storm) pairs: nearest reporting gauge and wind station."""

    def __init__(self, cfg):
        seg = read_layer(cfg, "segments")
        self.seg_ids = seg.seg_id.to_numpy()
        self.pos = {s: i for i, s in enumerate(self.seg_ids)}
        mid = seg.geometry.interpolate(0.5, normalized=True)
        mxy = np.c_[mid.x, mid.y]
        gauges = read_layer(cfg, "gauges")
        gf = pd.read_parquet(cfg.out("storms", "rain_by_gauge.parquet", mkdir=False))
        gauges = gauges[gauges.gauge_id.isin(gf.gauge_id.unique())].reset_index(drop=True)
        self.gauge_ids = gauges.gauge_id.to_numpy()
        k = min(6, len(gauges))
        self.gd, self.gi = geo.nearest(mxy, geo.xy(gauges), k=k)
        if k == 1:
            self.gd, self.gi = self.gd[:, None], self.gi[:, None]
        self.gf = gf.set_index(["storm_id", "gauge_id"])[["rain_total_mm", "rain_max60_mm", "rain_ante24_mm",
                                                          "rain_ante5d_mm"]]
        wp = cfg.out("storms", "wind_by_station.parquet", mkdir=False)
        st = read_layer(cfg, "wind_stations")
        self.wind = None
        if wp.exists() and st is not None and len(st):
            w = pd.read_parquet(wp)
            st = st[st.station_id.isin(w.station_id.unique())].reset_index(drop=True)
            if len(st):
                self.st_ids = st.station_id.to_numpy()
                ks = min(3, len(st))
                self.sd, self.si = geo.nearest(mxy, geo.xy(st), k=ks)
                if ks == 1:
                    self.sd, self.si = self.sd[:, None], self.si[:, None]
                self.wind = w.set_index(["storm_id", "station_id"]).gust_max_kmh

    def features(self, seg_idx: np.ndarray, storm_id: str) -> pd.DataFrame:
        F = self.gf.loc[storm_id].reindex(self.gauge_ids).to_numpy(float) if storm_id in self.gf.index.get_level_values(0) \
            else np.full((len(self.gauge_ids), 4), np.nan)
        ok = ~np.isnan(F[:, 0])
        gi = self.gi[seg_idx]
        first = np.argmax(ok[gi], axis=1)
        pick = gi[np.arange(len(gi)), first]
        vals = F[pick]
        vals[~ok[gi].any(axis=1)] = np.nan
        out = pd.DataFrame(vals, columns=["rain_total_mm", "rain_max60_mm", "rain_ante24_mm", "rain_ante5d_mm"])
        if self.wind is not None and storm_id in self.wind.index.get_level_values(0):
            g = self.wind.loc[storm_id].reindex(self.st_ids).to_numpy(float)
            okw = ~np.isnan(g)
            si = self.si[seg_idx]
            fw = np.argmax(okw[si], axis=1)
            gust = g[si[np.arange(len(si)), fw]]
            gust[~okw[si].any(axis=1)] = np.nan
            out["gust_max_kmh"] = gust
        else:
            out["gust_max_kmh"] = np.nan
        return out
