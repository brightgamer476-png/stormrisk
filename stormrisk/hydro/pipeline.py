"""Steps `terrain` and `runoff` (Module 2: where the water comes from)."""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import scipy.sparse as sp
from shapely.geometry import LineString, box

from stormrisk import geo, log
from stormrisk.hydro import runoff as ro
from stormrisk.hydro import terrain as tr
from stormrisk.hydro.grid import Grid, make_grid, rasterize, read_tif, resample_to_grid, write_tif
from stormrisk.hydro.network import RoutingModel, build_contributions, snap_cells
from stormrisk.io.layers import read_layer
from stormrisk.io.readers import list_files

RASTERS = {".tif", ".tiff", ".vrt"}


def check_runoff_fresh(cfg) -> None:
    """Stop with a clear message if the spot list changed after the runoff step was built."""
    hp = cfg.out("runoff", "spots_hydro.parquet", mkdir=False)
    sp = cfg.out("layers", "spots.parquet", mkdir=False)
    if not hp.exists():
        raise FileNotFoundError("runoff not built yet: run  python -m stormrisk runoff")
    if sp.exists():
        a = set(pd.read_parquet(hp, columns=["spot_id"]).spot_id)
        b = set(pd.read_parquet(sp, columns=["spot_id"]).spot_id)
        if a != b:
            raise FileNotFoundError("the flood-spot list changed since the runoff step: run  python -m stormrisk runoff "
                                    "(then storms, labels, train)")


def _terrain_dir(cfg):
    return cfg.out("terrain", "x").parent


def load_terrain(cfg) -> dict:
    d = _terrain_dir(cfg)
    if not (d / "grid.json").exists():
        raise FileNotFoundError("terrain not built yet: run  python -m stormrisk terrain")
    grid = Grid.load(d / "grid.json")
    t = {"grid": grid,
         "down": np.load(d / "down.npy"), "order": np.load(d / "order.npy"), "valid": np.load(d / "valid.npy")}
    for name in ("dem", "filled", "acc_cells", "hand", "depression_depth", "depression_label", "slope", "tpi"):
        p = d / f"{name}.tif"
        if p.exists():
            t[name] = read_tif(p)[0]
    if (d / "depressions.json").exists():
        dj = json.loads((d / "depressions.json").read_text(encoding="utf-8"))
        t["dep_volume"] = np.array(dj["volume_m3"])
        t["dep_maxdepth"] = np.array(dj["max_depth_m"])
    return t


# ---------------------------------------------------------------------------
# terrain
# ---------------------------------------------------------------------------
def run_terrain(cfg) -> None:
    res = float(cfg.get("terrain.resolution_m", 30))
    area = geo.study_area(cfg)
    buf = float(cfg.get("terrain.buffer_m", 2000))
    bounds = area.buffer(buf).total_bounds
    grid = make_grid(tuple(bounds), res, cfg.crs)
    log.info(f"grid: {grid.width} x {grid.height} cells of {res:.0f} m ({grid.size / 1e6:.2f} M cells)")

    dem_files = [p for p in list_files(cfg.raw("dem"), RASTERS)]
    if not dem_files:
        raise FileNotFoundError(f"no DEM in {cfg.raw('dem')}. Run: python -m stormrisk download dem")
    dem = resample_to_grid(dem_files, grid, "bilinear", "float32", np.nan).astype(np.float64)
    valid = np.isfinite(dem) & (dem > -500)
    dem[~valid] = np.nan
    log.info(f"DEM: {valid.mean() * 100:.1f}% of grid covered, elevation {np.nanmin(dem):.0f}-{np.nanmax(dem):.0f} m")

    # hydrological conditioning: burn mapped drains
    cond = dem.copy()
    drains = read_layer(cfg, "drains")
    if cfg.get("terrain.burn_drains", True) and drains is not None and len(drains):
        burn = rasterize(drains.geometry, grid, fill=0, dtype="uint8", all_touched=True).astype(bool) & valid
        cond[burn] -= float(cfg.get("terrain.burn_depth_m", 4.0))
        log.info(f"burned {burn.sum():,} drain cells ({cfg.get('terrain.burn_depth_m')} m)")

    with log.Timer("priority-flood fill + D8 flow"):
        filled, parent, order = tr.priority_flood(cond, valid)
        down = tr.d8_downstream(filled, parent, valid)
    with log.Timer("flow accumulation"):
        acc = tr.accumulate(down, order, valid.astype(np.float64)).reshape(grid.shape)
    with log.Timer("depressions on the unburned DEM"):
        # lakes are storage, not road ponding: treat them as outlets so they are not counted as depressions
        lakes = read_layer(cfg, "lakes")
        lake_mask = np.zeros(grid.shape, bool)
        if lakes is not None and len(lakes):
            lake_mask = rasterize(lakes.geometry, grid, fill=0, dtype="uint8").astype(bool)
        vdep = valid & ~lake_mask
        filled_o, _, _ = tr.priority_flood(dem, vdep)
        depth, dlabels, dvol, dmax = tr.depressions(np.where(vdep, dem, np.nan), np.where(vdep, filled_o, np.nan),
                                                    grid.cell_area,
                                                    float(cfg.get("terrain.depression_min_depth_m", 0.1)))
    thr_cells = float(cfg.get("terrain.stream_threshold_km2", 0.25)) * 1e6 / grid.cell_area
    stream = (acc >= thr_cells) & valid
    hand = tr.hand(filled, down, order, stream)
    so = tr.strahler(down, order, stream).reshape(grid.shape)
    slope = tr.slope_deg(dem, res)
    tpi = tr.tpi(dem, res, float(cfg.get("terrain.tpi_radius_m", 300)))
    hs = tr.hillshade(dem, res)

    d = _terrain_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    grid.save(d / "grid.json")
    np.save(d / "down.npy", down)
    np.save(d / "order.npy", order)
    np.save(d / "valid.npy", valid.ravel())
    write_tif(d / "dem.tif", dem, grid, nodata=np.nan)
    write_tif(d / "filled.tif", filled, grid, nodata=np.nan)
    write_tif(d / "acc_cells.tif", np.where(valid, acc, np.nan), grid, nodata=np.nan)
    write_tif(d / "hand.tif", hand, grid, nodata=np.nan)
    write_tif(d / "depression_depth.tif", depth, grid)
    write_tif(d / "depression_label.tif", dlabels.astype(np.int32), grid)
    write_tif(d / "slope.tif", slope, grid, nodata=np.nan)
    write_tif(d / "tpi.tif", tpi, grid, nodata=np.nan)
    write_tif(d / "hillshade.tif", np.nan_to_num(hs * 255, nan=0).astype(np.uint8), grid, nodata=0)
    (d / "depressions.json").write_text(json.dumps({"volume_m3": dvol.tolist(), "max_depth_m": dmax.tolist()}),
                                        encoding="utf-8")

    # flowlines for the map
    chains = tr.flowline_chains(down, stream)
    xs, ys = grid.centers(np.arange(grid.size))
    accf = acc.ravel()
    sof = so.ravel()
    lines = [LineString(np.c_[xs[c], ys[c]]) for c in chains]
    fl = gpd.GeoDataFrame({"up_area_km2": [accf[c[-1]] * grid.cell_area / 1e6 for c in chains],
                           "strahler": [int(sof[c[0]]) for c in chains]}, geometry=lines, crs=grid.crs)
    fl.to_parquet(cfg.out("terrain", "flowlines.parquet"), index=False)
    log.info(f"terrain saved: {len(fl):,} flowline pieces, {int(stream.sum()):,} channel cells, "
             f"{len(dvol) - 1:,} depressions")


# ---------------------------------------------------------------------------
# runoff
# ---------------------------------------------------------------------------
def _landcover(cfg, grid: Grid) -> np.ndarray:
    files = list_files(cfg.raw("landcover"), RASTERS)
    if not files:
        log.warn("no land cover in landcover/: treating everything as built-up (run: download landcover)")
        return np.full(grid.shape, 50, dtype=np.int32)
    lc = resample_to_grid(files, grid, "mode", "int32", -1)
    known = set(cfg.table("landcover_classes.csv")["code"].astype(int))
    unknown = np.setdiff1d(np.unique(lc[lc >= 0]), list(known))
    if len(unknown):
        log.warn(f"land-cover codes {unknown.tolist()} are not in config/landcover_classes.csv (treated as built-up)")
        lc[np.isin(lc, unknown)] = 50
    lc[lc < 0] = 50
    return lc


def _soil(cfg, grid: Grid) -> np.ndarray:
    default = ro.HSG_CODES[str(cfg.get("runoff.default_hsg", "C")).upper()]
    files = list_files(cfg.raw("soil"), RASTERS)
    hsg_files = [f for f in files if "hsg" in f.name.lower()]
    sand = [f for f in files if "sand" in f.name.lower()]
    clay = [f for f in files if "clay" in f.name.lower()]
    if hsg_files:
        h = resample_to_grid(hsg_files, grid, "nearest", "int32", 0)
        h[(h < 1) | (h > 4)] = default
        log.info("soil groups from hsg raster")
        return h.astype(np.uint8)
    if sand and clay:
        s = resample_to_grid(sand[:1], grid, "bilinear", "float32", np.nan)
        c = resample_to_grid(clay[:1], grid, "bilinear", "float32", np.nan)
        h = ro.hsg_from_sand_clay(s, c, default)
        share = {k: float((h == v).mean()) for k, v in ro.HSG_CODES.items()}
        log.info("soil groups from SoilGrids texture: " + ", ".join(f"{k} {v * 100:.0f}%" for k, v in share.items()))
        return h
    log.warn(f"no soil data: using soil group {cfg.get('runoff.default_hsg', 'C')} everywhere")
    return np.full(grid.shape, default, dtype=np.uint8)


def _source_areas(cfg, grid: Grid, valid: np.ndarray, area_poly) -> tuple[np.ndarray, gpd.GeoDataFrame]:
    mode = str(cfg.get("runoff.source_areas", "grid")).lower()
    wards = read_layer(cfg, "wards")
    if mode == "wards" and wards is not None and len(wards):
        ids = rasterize(wards.geometry, grid, values=np.arange(len(wards)), fill=-1, dtype="int32")
        polys = wards[["ward_id", "ward_name", "geometry"]].rename(columns={"ward_id": "area_key", "ward_name": "name"})
        polys = polys.reset_index(drop=True)
        outside = len(polys)
        ids[(ids < 0) & valid.reshape(grid.shape)] = outside
        polys.loc[outside] = ["OUT", "Outside wards", area_poly.buffer(2000).difference(wards.union_all())]
        polys["area_id"] = np.arange(len(polys))
        return ids, gpd.GeoDataFrame(polys, geometry="geometry", crs=grid.crs)
    size = float(cfg.get("runoff.grid_size_m", 500))
    k = max(1, int(round(size / grid.res)))
    rows, cols = np.indices(grid.shape)
    nbx = int(np.ceil(grid.width / k))
    ids = (rows // k) * nbx + (cols // k)
    ids = ids.astype(np.int32)
    uniq = np.unique(ids[valid.reshape(grid.shape)])
    remap = -np.ones(ids.max() + 1, dtype=np.int32)
    remap[uniq] = np.arange(len(uniq))
    ids = np.where(valid.reshape(grid.shape), remap[ids], -1)
    x0, y1 = grid.transform.c, grid.transform.f
    cell = k * grid.res
    geoms, keys = [], []
    for u in uniq:
        br, bc = divmod(int(u), nbx)
        geoms.append(box(x0 + bc * cell, y1 - (br + 1) * cell, x0 + (bc + 1) * cell, y1 - br * cell))
        keys.append(f"A{br:03d}_{bc:03d}")
    polys = gpd.GeoDataFrame({"area_key": keys, "name": keys}, geometry=geoms, crs=grid.crs)
    polys["area_id"] = np.arange(len(polys))
    return ids, polys


def run_runoff(cfg) -> None:
    t = load_terrain(cfg)
    grid: Grid = t["grid"]
    valid = t["valid"]
    down, order = t["down"], t["order"]
    acc = t["acc_cells"].ravel()
    area_poly = geo.study_area(cfg).geometry.iloc[0]

    lc = _landcover(cfg, grid)
    hsg = _soil(cfg, grid)
    lut, lc_table = ro.cn_lookup(cfg)
    cn = ro.cn_grid(lc, hsg, lut)
    area_ids, area_polys = _source_areas(cfg, grid, valid, area_poly)
    d = cfg.out("runoff", "x").parent
    d.mkdir(parents=True, exist_ok=True)
    write_tif(d / "landcover.tif", lc.astype(np.int16), grid)
    write_tif(d / "hsg.tif", hsg.astype(np.uint8), grid)
    write_tif(d / "cn.tif", np.where(valid.reshape(grid.shape), cn, np.nan), grid, nodata=np.nan)
    write_tif(d / "area_id.tif", area_ids.astype(np.int32), grid, nodata=-1)

    # gauge for each source area (nearest to its centre)
    gauges = read_layer(cfg, "gauges")
    if gauges is not None and len(gauges):
        cxy = np.c_[area_polys.geometry.centroid.x, area_polys.geometry.centroid.y]
        _, gi = geo.nearest(cxy, geo.xy(gauges))
        area_polys["gauge_idx"] = gi.astype(int)
        gauge_ids = gauges["gauge_id"].astype(str).tolist()
    else:
        area_polys["gauge_idx"] = 0
        gauge_ids = ["uniform"]
        log.warn("no gauges: storms will use one rain series for the whole city")
    area_polys["gauge_id"] = [gauge_ids[i] for i in area_polys["gauge_idx"]]

    # units = (area, landcover, soil)
    v = valid & (area_ids.ravel() >= 0)
    key = (area_ids.ravel().astype(np.int64) + 1) * 4096 + lc.ravel().astype(np.int64) * 8 + hsg.ravel().astype(np.int64)
    uk, uinv = np.unique(key[v], return_inverse=True)
    unit = np.full(grid.size, -1, dtype=np.int64)
    unit[v] = uinv
    u_area = (uk // 4096 - 1).astype(int)
    u_lc = ((uk % 4096) // 8).astype(int)
    u_hsg = (uk % 8).astype(int)
    built = dict(zip(lc_table["code"].astype(int), lc_table["is_built"].astype(int)))
    units = pd.DataFrame({"unit_id": np.arange(len(uk)), "area_id": u_area, "lc": u_lc, "hsg": u_hsg,
                          "cn": [lut.get((a, b), 85.0) for a, b in zip(u_lc, u_hsg)],
                          "is_built": [built.get(a, 0) for a in u_lc],
                          "n_cells": np.bincount(uinv, minlength=len(uk))})
    units["gauge_idx"] = area_polys.set_index("area_id").loc[units.area_id, "gauge_idx"].to_numpy()
    log.info(f"{len(units):,} runoff units (area x land cover x soil), {len(area_polys):,} source areas")

    # spots: snap and build the matrices
    spots = read_layer(cfg, "spots")
    if spots is None or not len(spots):
        raise FileNotFoundError("no prepared flood spots: put spot lists in flood_spots/ and run prepare")
    sx, sy = spots.geometry.x.to_numpy(), spots.geometry.y.to_numpy()
    local = snap_cells(grid, acc, valid, sx, sy, float(cfg.get("terrain.local_snap_m", 45)))
    drain = snap_cells(grid, acc, valid, sx, sy, float(cfg.get("terrain.drain_snap_m", 150)))
    nets = {}
    for name, cells in (("local", local), ("drain", drain)):
        with log.Timer(f"{name} contribution matrix"):
            nets[name] = build_contributions(down, order, cells, unit, len(units))
        sp.save_npz(d / f"C_{name}.npz", nets[name]["C"])
    np.save(d / "drain_first_pp.npy", nets["drain"]["first"])
    np.save(d / "drain_next_pp.npy", nets["drain"]["next_pp"])
    np.save(d / "drain_pp_of_spot.npy", nets["drain"]["pp_of_spot"])

    # static hydro features per spot
    feats = spot_static_features(cfg, t, spots, local, drain, nets, units, grid)
    feats.to_parquet(d / "spots_hydro.parquet", index=False)
    units.to_parquet(d / "units.parquet", index=False)
    area_polys.to_parquet(d / "areas.parquet", index=False)
    (d / "meta.json").write_text(json.dumps({
        "cell_area": grid.cell_area, "ia_ratio": float(cfg.get("runoff.ia_ratio", 0.2)), "gauge_ids": gauge_ids,
        "n_units": int(len(units)), "n_spots": int(len(spots)), "n_areas": int(len(area_polys))}, indent=1),
        encoding="utf-8")

    # design storms: runoff per area, area -> spot, spot inflow
    rm = RoutingModel(d)
    ar, a2s, si = [], [], []
    for P in cfg.get("runoff.design_storms_mm", [25, 50, 75, 100]):
        a = rm.area_runoff(P)
        a["P_mm"] = P
        ar.append(a)
        b = rm.area_to_spot(P)
        b["P_mm"] = P
        a2s.append(b)
        si.append(pd.DataFrame({"spot_id": rm.spots.spot_id, "P_mm": P,
                                "inflow_local_m3": rm.inflow_design(P, "local"),
                                "inflow_drain_m3": rm.inflow_design(P, "drain")}))
    pd.concat(ar).to_parquet(d / "design_area_runoff.parquet", index=False)
    pd.concat(a2s).to_parquet(d / "design_area_to_spot.parquet", index=False)
    pd.concat(si).to_parquet(d / "design_spot_inflow.parquet", index=False)
    top = si[min(1, len(si) - 1)].sort_values("inflow_drain_m3", ascending=False).head(5)
    log.info("spots receiving most water in the 50 mm design storm: " +
             ", ".join(f"{s} {v:,.0f} m3" for s, v in zip(top.spot_id, top.inflow_drain_m3)))


def spot_static_features(cfg, t, spots, local, drain, nets, units, grid) -> pd.DataFrame:
    shape = grid.shape
    res = grid.res
    acc = t["acc_cells"].ravel()
    r, c = grid.rc(spots.geometry.x.to_numpy(), spots.geometry.y.to_numpy())

    def window_stat(arr, fn, k=1):
        out = np.full(len(r), np.nan)
        for i, (rr, cc) in enumerate(zip(r, c)):
            if rr < 0:
                continue
            w = arr[max(0, rr - k):rr + k + 1, max(0, cc - k):cc + k + 1]
            w = w[np.isfinite(w)]
            if w.size:
                out[i] = fn(w)
        return out

    depth = t["depression_depth"]
    labels = t["depression_label"]
    dvol = t.get("dep_volume", np.array([0.0]))
    vol = np.zeros(len(r))
    for i, (rr, cc) in enumerate(zip(r, c)):
        if rr < 0:
            continue
        w = labels[max(0, rr - 1):rr + 2, max(0, cc - 1):cc + 2]
        labs = np.unique(w[w > 0])
        vol[i] = float(dvol[labs].max()) if len(labs) else 0.0
    cdr = nets["drain"]["C"]
    n_up = np.asarray(cdr.sum(axis=1)).ravel()
    built = np.asarray(cdr @ units["is_built"].to_numpy(float)).ravel()
    cnsum = np.asarray(cdr @ units["cn"].to_numpy(float)).ravel()
    with np.errstate(invalid="ignore", divide="ignore"):
        built_share = np.where(n_up > 0, built / n_up, np.nan)
        cn_mean = np.where(n_up > 0, cnsum / n_up, np.nan)
    sxy = geo.xy(spots)
    drains = read_layer(cfg, "drains")
    lakes = read_layer(cfg, "lakes")
    if drains is None or not len(drains):
        drains = gpd.read_parquet(cfg.out("terrain", "flowlines.parquet", mkdir=False))
    feats = pd.DataFrame({
        "spot_id": spots["spot_id"].to_numpy(),
        "local_cell": local, "drain_cell": drain,
        "elevation_m": window_stat(t["dem"], np.mean, 0),
        "depression_depth_m": window_stat(depth, np.max, 1),
        "depression_volume_m3": vol,
        "slope_deg": window_stat(t["slope"], np.mean, 1),
        "tpi_m": window_stat(t["tpi"], np.mean, 0),
        "hand_m": window_stat(t["hand"], np.min, 1),
        "local_area_km2": np.where(local >= 0, acc[np.maximum(local, 0)], np.nan) * grid.cell_area / 1e6,
        "drain_area_km2": np.where(drain >= 0, acc[np.maximum(drain, 0)], np.nan) * grid.cell_area / 1e6,
        "built_share_up": built_share,
        "cn_mean_up": cn_mean,
        "dist_drain_m": geo.distance_to_lines(sxy, drains),
        "dist_lake_m": geo.distance_to_lines(sxy, lakes) if lakes is not None else 5000.0,
        "underpass": spots["underpass"].to_numpy().astype(int),
    })
    return feats
