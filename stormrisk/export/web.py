"""Step `export`: write the files the web app reads (data/processed/<mode>/web/), all in WGS84.

meta.json, spots.geojson, segments.geojson, flowlines.geojson, areas.geojson, catchments.geojson,
drains.geojson, lakes.geojson, wards.geojson, storms.json, plan_sites.geojson, pumps.geojson,
tree_teams.geojson, pruning.json, hillshade.png + hillshade.json
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import shape

from stormrisk import geo, log
from stormrisk.hydro.grid import Grid, read_tif
from stormrisk.io.layers import read_layer


def _web_dir(cfg):
    d = cfg.out("web", "x").parent
    d.mkdir(parents=True, exist_ok=True)
    return d


def _round(gdf: gpd.GeoDataFrame, nd: int = 5) -> gpd.GeoDataFrame:
    g = gdf.to_crs(4326).copy()
    g["geometry"] = shapely.transform(g.geometry.values, lambda c: np.round(c, nd))
    return g


def _clean(v):
    if isinstance(v, (np.floating, float)):
        return None if not np.isfinite(v) else round(float(v), 4)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    return v


def sanitize(o):
    """Make any nested structure valid JSON (NaN/inf -> null, numpy -> python)."""
    if isinstance(o, dict):
        return {str(k): sanitize(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [sanitize(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else float(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.isoformat()
    return o


def write_geojson(gdf: gpd.GeoDataFrame, path, nd: int = 5) -> None:
    g = _round(gdf, nd)
    feats = []
    for row, geom in zip(g.drop(columns="geometry").to_dict("records"), g.geometry):
        if geom is None or geom.is_empty:
            continue
        feats.append({"type": "Feature", "properties": {k: _clean(v) for k, v in row.items()},
                      "geometry": shapely.geometry.mapping(geom)})
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")),
                    encoding="utf-8")


def _hillshade(cfg, d) -> dict | None:
    src = cfg.out("terrain", "hillshade.tif", mkdir=False)
    if not src.exists():
        return None
    import rasterio  # here, not at the top: the web server imports this module and must start without rasterio
    from PIL import Image
    from rasterio.warp import Resampling, calculate_default_transform, reproject
    with rasterio.open(src) as s:
        tr, w, h = calculate_default_transform(s.crs, "EPSG:3857", s.width, s.height, *s.bounds)
        dst = np.zeros((h, w), dtype=np.uint8)
        reproject(rasterio.band(s, 1), dst, src_transform=s.transform, src_crs=s.crs, dst_transform=tr,
                  dst_crs="EPSG:3857", resampling=Resampling.bilinear, src_nodata=0, dst_nodata=0)
    alpha = np.where(dst > 0, 150, 0).astype(np.uint8)
    shade = (40 + dst.astype(float) * 0.75).clip(0, 255).astype(np.uint8)
    Image.fromarray(np.dstack([shade, shade, shade, alpha]), "RGBA").save(d / "hillshade.png", optimize=True)
    x0, y1 = tr.c, tr.f
    x1, y0 = x0 + tr.a * w, y1 + tr.e * h
    from pyproj import Transformer
    t = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)
    (w_, s_), (e_, n_) = t.transform(x0, y0), t.transform(x1, y1)
    info = {"coordinates": [[w_, n_], [e_, n_], [e_, s_], [w_, s_]]}
    (d / "hillshade.json").write_text(json.dumps(info), encoding="utf-8")
    return info


def _catchments(cfg) -> gpd.GeoDataFrame | None:
    from rasterio import features
    rdir = cfg.out("runoff", "x", mkdir=False).parent
    if not (rdir / "drain_first_pp.npy").exists():
        return None
    grid = Grid.load(cfg.out("terrain", "grid.json", mkdir=False))
    first = np.load(rdir / "drain_first_pp.npy")
    nxt = np.load(rdir / "drain_next_pp.npy")
    pp_of_spot = np.load(rdir / "drain_pp_of_spot.npy")
    spots = read_layer(cfg, "spots")
    children = defaultdict(list)
    for p, q in enumerate(nxt):
        if q >= 0:
            children[int(q)].append(p)
    rows = []
    shape2 = grid.shape
    for s_idx, p in enumerate(pp_of_spot):
        if p < 0:
            continue
        ups, stack = {int(p)}, [int(p)]
        while stack:
            for c in children.get(stack.pop(), []):
                if c not in ups:
                    ups.add(c)
                    stack.append(c)
        mask = np.isin(first, list(ups)).reshape(shape2)
        if not mask.any():
            continue
        rr, cc = np.nonzero(mask)
        r0, r1, c0, c1 = rr.min(), rr.max() + 1, cc.min(), cc.max() + 1
        sub = mask[r0:r1, c0:c1].astype(np.uint8)
        tr = grid.transform * grid.transform.translation(c0, r0)
        polys = [shape(g) for g, v in features.shapes(sub, mask=sub.astype(bool), transform=tr) if v == 1]
        if not polys:
            continue
        geom = shapely.union_all(polys).simplify(grid.res * 0.75)
        rows.append({"spot_id": spots.spot_id.iloc[s_idx], "area_km2": float(mask.sum() * grid.cell_area / 1e6),
                     "geometry": geom})
    if not rows:
        return None
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=grid.crs)


def _web_segments(cfg, seg: gpd.GeoDataFrame) -> np.ndarray:
    """Which road segments go into the app's map file. The models score every segment, but a whole city has
    ~300k and a browser is happy with ~100k: every main road, the side streets near a flood spot, then the side
    streets with the most trees (census count, or canopy height where the census has gaps)."""
    cap = int(cfg.get("web.max_segments", 100_000))
    if len(seg) <= cap:
        return np.ones(len(seg), dtype=bool)
    keep = np.array(seg.road_rank <= 6, dtype=bool)  # a writable copy (pandas 3 hands out read-only arrays)
    spots = read_layer(cfg, "spots")
    if spots is not None and len(spots):
        mid = seg.geometry.interpolate(0.5, normalized=True)
        d, _ = geo.nearest(np.c_[mid.x, mid.y], geo.xy(spots))
        keep |= d <= 2 * float(cfg.get("risk.water_radius_m", 150))
    left = cap - int(keep.sum())
    stp = cfg.out("features", "segments_static.parquet", mkdir=False)
    if left > 0 and stp.exists():
        s = pd.read_parquet(stp, columns=["seg_id", "n_trees", "canopy_max_m"]).set_index("seg_id").reindex(seg.seg_id)
        score = s.n_trees.fillna(0).to_numpy() + s.canopy_max_m.fillna(0).to_numpy() / 5
        score[keep] = -1
        top = np.argsort(-score)[:left]
        keep[top[score[top] > 0]] = True
    log.info(f"map file: {int(keep.sum()):,} of {len(seg):,} road segments (main roads, side streets near flood spots "
             f"or with the most trees); risk is still computed for all of them")
    return keep


def provenance(cfg) -> dict:
    """What the app is built on, so it can say plainly which parts are real and which are simulated."""
    from stormrisk.io.readers import list_files
    from stormrisk.labels.simulate import FILE, has_real_reports

    def names(layer):
        return [f.name for f in list_files(cfg.raw(layer), {".csv", ".xlsx", ".xls", ".tsv", ".txt", ".parquet"})
                if f.name.lower() != "readme.txt"]

    rain = names("rainfall")
    era5 = [n for n in rain if n.lower().startswith("openmeteo")]
    weather = "none" if not rain else "era5" if len(era5) == len(rain) else "mixed" if era5 else "gauges"
    sim = not cfg.is_demo and any((cfg.raw(layer) / FILE).exists() for layer in ("waterlogging_events", "treefall_events"))
    out = {"weather": weather, "simulated_incidents": sim, "real_reports": (not cfg.is_demo) and has_real_reports(cfg)}
    imd = cfg.out("layers", "rain_imd.json", mkdir=False)
    if imd.exists():  # daily rain totals corrected to IMD's gridded rainfall (stormrisk/rain/imd.py)
        out["imd_rain"] = json.loads(imd.read_text(encoding="utf-8"))
    sj = cfg.out("simulated", "simulation.json", mkdir=False)
    if sim and sj.exists():
        out["simulation"] = json.loads(sj.read_text(encoding="utf-8"))
    counts = {}
    for name in ("spots", "segments", "trees", "wards", "drains", "lakes", "gauges"):
        g = read_layer(cfg, name)
        if g is not None:
            counts[name] = int(len(g))
    sp = cfg.out("storms", "storms.parquet", mkdir=False)
    if sp.exists():
        st = pd.read_parquet(sp)
        counts["storms"] = int(len(st))
        out["storm_period"] = [st.start.min().strftime("%Y-%m-%d"), st.end.max().strftime("%Y-%m-%d")]
        # typical and extreme storms on record, so the app's ready-made storms match the data the models saw
        q = st[["max_total_mm", "max_60min_mm"]].quantile([0.5, 0.9, 0.97, 1.0])
        out["storm_quantiles"] = {str(k): {"total_mm": float(r.max_total_mm), "peak60_mm": float(r.max_60min_mm)}
                                  for k, r in q.iterrows()}
        g = cfg.out("storms", "wind_by_station.parquet", mkdir=False)
        if g.exists():
            gq = pd.read_parquet(g).groupby("storm_id").gust_max_kmh.max().quantile([0.5, 0.9, 0.97, 1.0])
            for k, v in gq.items():
                out["storm_quantiles"].setdefault(str(k), {})["gust_kmh"] = float(v)
    out["counts"] = counts
    return out


def cli_export(cfg, args=None) -> None:
    d = _web_dir(cfg)
    rdir = cfg.out("runoff", "x", mkdir=False).parent
    mdir = cfg.out("models", "waterlogging", "x", mkdir=False).parent
    made = []

    # ---- spots ---------------------------------------------------------------------------
    spots = read_layer(cfg, "spots")
    if spots is not None:
        s = spots.copy()
        hyd = pd.read_parquet(rdir / "spots_hydro.parquet") if (rdir / "spots_hydro.parquet").exists() else None
        if hyd is not None:
            s = s.merge(hyd[["spot_id", "local_area_km2", "drain_area_km2", "depression_depth_m", "hand_m",
                             "built_share_up", "dist_drain_m"]], on="spot_id", how="left")
        if (mdir / "spot_thresholds.parquet").exists():
            s = s.merge(pd.read_parquet(mdir / "spot_thresholds.parquet"), on="spot_id", how="left")
        lab = cfg.out("labels", "waterlogging_labels.parquet", mkdir=False)
        if lab.exists():
            lb = pd.read_parquet(lab)
            agg = lb.groupby("spot_id").agg(n_floods_observed=("y", "sum"), n_storms_labelled=("y", "size"))
            s = s.merge(agg, on="spot_id", how="left")
        wards = read_layer(cfg, "wards")
        if wards is not None:
            j = gpd.sjoin(s[["spot_id", "geometry"]], wards[["ward_name", "geometry"]], predicate="within", how="left")
            s["ward"] = j.drop_duplicates("spot_id").set_index("spot_id").reindex(s.spot_id).ward_name.to_numpy()
        write_geojson(s, d / "spots.geojson", 6)
        made.append("spots")

    # ---- segments: slim properties (details come from /api/segments/<id>); i = row order of risk arrays
    seg = read_layer(cfg, "segments")
    if seg is not None:
        keep = _web_segments(cfg, seg)
        g = gpd.GeoDataFrame({"i": np.flatnonzero(keep), "r": seg.road_name.fillna("").to_numpy()[keep],
                              "k": seg.road_rank.to_numpy()[keep]}, geometry=seg.geometry.values[keep], crs=seg.crs)
        write_geojson(g, d / "segments.geojson")
        made.append("segments")

    # ---- hydrology layers ------------------------------------------------------------------
    fl = cfg.out("terrain", "flowlines.parquet", mkdir=False)
    if fl.exists():
        f = gpd.read_parquet(fl)
        f = f[f.up_area_km2 >= max(0.25, float(cfg.get("terrain.stream_threshold_km2", 0.25)))]
        write_geojson(f, d / "flowlines.geojson")
        made.append("flowlines")
    if (rdir / "areas.parquet").exists():
        a = gpd.read_parquet(rdir / "areas.parquet")
        ar = pd.read_parquet(rdir / "design_area_runoff.parquet")
        for P, grp in ar.groupby("P_mm"):
            m = grp.set_index("area_id")
            a[f"mm{int(P)}"] = a.area_id.map(m.runoff_mm)
            a[f"m3_{int(P)}"] = a.area_id.map(m.runoff_m3)
        write_geojson(a[[c for c in a.columns if c not in ("area_key",)]], d / "areas.geojson")
        made.append("areas")
    try:
        c = _catchments(cfg)
    except ImportError as e:  # terrain-only layer: keep the last one where rasterio cannot load
        if not (d / "catchments.geojson").exists():
            raise
        log.warn(f"rasterio cannot load ({e}); keeping the existing catchments.geojson")
        c = None
    if c is not None:
        write_geojson(c, d / "catchments.geojson")
        made.append("catchments")
    for name in ("drains", "lakes"):
        g = read_layer(cfg, name)
        if g is not None and len(g):
            g = g.copy()
            g["geometry"] = g.geometry.simplify(5)
            write_geojson(g, d / f"{name}.geojson")
            made.append(name)
    w = read_layer(cfg, "wards")
    if w is not None:
        w = w.copy()
        w["geometry"] = w.geometry.simplify(20)
        write_geojson(w[["ward_id", "ward_name", "geometry"]], d / "wards.geojson")
        made.append("wards")
    try:
        hs = _hillshade(cfg, d)
    except ImportError as e:  # terrain-only layer: keep the last one where rasterio cannot load
        if not (d / "hillshade.png").exists():
            raise
        log.warn(f"rasterio cannot load ({e}); keeping the existing hillshade.png")
        hs = json.loads((d / "hillshade.json").read_text(encoding="utf-8")) if (d / "hillshade.json").exists() else None
    if hs:
        made.append("hillshade")

    # ---- storms ------------------------------------------------------------------------------
    sp = cfg.out("storms", "storms.parquet", mkdir=False)
    if sp.exists():
        st = pd.read_parquet(sp)
        lab = cfg.out("labels", "waterlogging_labels.parquet", mkdir=False)
        tfp = cfg.out("labels", "treefall_positives.parquet", mkdir=False)
        if lab.exists():
            lb = pd.read_parquet(lab)
            st["obs_floods"] = st.storm_id.map(lb[lb.y == 1].groupby("storm_id").size()).fillna(0).astype(int)
        if tfp.exists():
            tp = pd.read_parquet(tfp)
            st["obs_tree_falls"] = st.storm_id.map(tp.groupby("storm_id").n_falls.sum()).fillna(0).astype(int)
        recs = [{k: _clean(v) for k, v in r.items()} for r in
                st.drop(columns=["s0", "s1"], errors="ignore").to_dict("records")]
        (d / "storms.json").write_text(json.dumps(sanitize(recs)), encoding="utf-8")
        made.append("storms")

    # ---- plan + crews --------------------------------------------------------------------------
    pp = cfg.out("planner", "plan.parquet", mkdir=False)
    if pp.exists():
        p = gpd.read_parquet(pp)
        p["geometry"] = p.geometry.representative_point()
        keep = ["cand_id", "rank", "site_type", "name", "kind", "area_m2", "capacity_m3", "cost_inr", "captured_m3",
                "n_down_spots", "gw_score", "geometry"]
        write_geojson(p[[k for k in keep if k in p.columns]], d / "plan_sites.geojson")
        made.append("plan")
    cdir = cfg.out("crews", "x", mkdir=False).parent
    for name in ("pumps", "tree_teams"):
        f = cdir / f"{name}.geojson"
        if f.exists():
            (d / f"{name}.geojson").write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
            made.append(name)
    if (cdir / "pruning_list.csv").exists():
        pr = pd.read_csv(cdir / "pruning_list.csv").head(200)
        (d / "pruning.json").write_text(pr.to_json(orient="records"), encoding="utf-8")

    # ---- meta ------------------------------------------------------------------------------------
    area = read_layer(cfg, "study_area")
    b = area.to_crs(4326).total_bounds.tolist() if area is not None else cfg.bbox
    meta = {"title": cfg.title, "mode": cfg.mode, "demo": cfg.is_demo, "bbox": b,
            "center": [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], "generated_at": datetime.now().isoformat(timespec="seconds"),
            "layers": made, "has_waterlogging_model": (mdir / "model.txt").exists(),
            "has_treefall_model": cfg.out("models", "treefall", "model.txt", mkdir=False).exists(),
            "design_storms_mm": cfg.get("runoff.design_storms_mm", [25, 50, 75, 100]),
            "rule_mm_per_hour": cfg.get("waterlogging.rule_mm_per_hour", 50),
            "planner": {"budget_inr": cfg.get("planner.budget_inr"), "design_storm_mm": cfg.get("planner.design_storm_mm")},
            "credits": ["OpenCity (CC BY-NC-SA 4.0 / ODbL)", "KSRSAC / BBMP / KSNDMC via OpenCity",
                        "Copernicus DEM GLO-30 (ESA)", "ESA WorldCover 2021 (CC BY 4.0)", "SoilGrids 2.0 (ISRIC)",
                        "OpenStreetMap contributors (ODbL)", "Google Open Buildings v3", "Meta/WRI canopy height",
                        "Open-Meteo / ERA5", "Basemap: OpenFreeMap, OpenMapTiles"]}
    if cfg.out("layers", "rain_imd.json", mkdir=False).exists():
        meta["credits"].insert(-1, "IMD 0.25° daily gridded rainfall (India Meteorological Department, Pune; Pai et al. 2014)")
    for mod in ("waterlogging", "treefall"):
        mp = cfg.report(mod, "metrics.json")
        if mp.exists():
            meta[f"{mod}_metrics"] = json.loads(mp.read_text(encoding="utf-8"))
    plp = cfg.out("planner", "plan_summary.json", mkdir=False)
    if plp.exists():
        meta["plan_summary"] = json.loads(plp.read_text(encoding="utf-8"))
    meta["provenance"] = provenance(cfg)
    (d / "meta.json").write_text(json.dumps(sanitize(meta)), encoding="utf-8")
    log.info(f"web data written to {d}: {', '.join(made)}")
