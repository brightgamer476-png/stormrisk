"""Generate a synthetic 12 x 12 km city with the same file formats as the real raw data.

What it is for
  * Run and debug every step today, before KSNDMC / traffic-police / RTI data arrives.
  * Show the exact file formats each drop-folder expects (open data/demo/raw).
  * Check the pipeline recovers known truth: the hidden processes that decide floods and tree falls are
    written to data/demo/truth (the pipeline never reads that folder).
What it is NOT: evidence. Numbers from the demo city must never appear in the paper.

The city: gently sloping terrain with three valleys (like Bengaluru's), lakes (tanks), underpasses,
arterial and local roads, buildings, parks, 10 rain gauges, 3 wind stations, six monsoon seasons
(2020-2025) of moving convective storms, a tree census, and imperfect, partly-observed labels.
"""
from __future__ import annotations

import io
import json
import shutil
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from rasterio import features
from scipy.ndimage import gaussian_filter, maximum_filter
from shapely.geometry import LineString, Point, Polygon, box, shape

from stormrisk import geo, log
from stormrisk.hydro import terrain as tr
from stormrisk.hydro.grid import make_grid, write_tif
from stormrisk.io.kml import write_kml

L = 12000.0          # city size (m)
RES = 30.0
SEASONS = range(2020, 2026)
T0 = pd.Timestamp("2020-01-01 00:00")
SLOT = 15            # minutes
MONTH_W = {4: .06, 5: .14, 6: .10, 7: .09, 8: .15, 9: .20, 10: .18, 11: .08}

# census label, size class, share, canopy, truly prone (hidden), extra hidden weakness
SPECIES = [
    ("Pongamia pinnata (Honge)", "medium", .20, "Spreading", 0, 0.0),
    ("Swietenia mahagoni", "large", .07, "Oval", 0, 0.0),
    ("Tabebuia rosea", "medium", .04, "Oval", 0, 0.0),
    ("Saraca asoca", "small", .03, "Conical", 0, 0.0),
    ("Polyalthia longifolia", "medium", .03, "Conical", 0, 0.0),
    ("Gulmohar", "large", .06, "Umbrella", 1, 0.0),
    ("Rain Tree", "large", .05, "Umbrella", 1, 0.0),
    ("Spathodea campanulata", "large", .04, "Oval", 1, 0.0),
    ("Peltophorum pterocarpum", "large", .06, "Spreading", 0, 0.4),
    ("Ficus benghalensis", "large", .03, "Spreading", 0, 0.0),
    ("Ficus religiosa", "large", .02, "Spreading", 0, 0.0),
    ("Neem", "medium", .05, "Spreading", 0, 0.0),
    ("Tamarindus indica", "large", .02, "Spreading", 0, 0.0),
    ("Mango", "large", .03, "Spreading", 0, 0.0),
    ("Eucalyptus", "large", .03, "Columnar", 0, 0.3),
    ("Silver Oak", "large", .03, "Conical", 0, 0.3),
    ("Millingtonia hortensis", "large", .03, "Columnar", 0, 0.0),
    ("Terminalia catappa", "medium", .02, "Layered", 0, 0.0),
    ("Jacaranda mimosifolia", "medium", .02, "Oval", 0, 0.0),
    ("Acacia auriculiformis", "medium", .03, "Oval", 0, 0.2),
    ("Cassia fistula", "medium", .02, "Oval", 0, 0.0),
    ("Jamun", "large", .02, "Oval", 0, 0.0),
    ("Coconut", "medium", .02, "Palm", 0, 0.0),
    ("Unidentified local species", "medium", .04, "Unknown", 0, 0.0),
]
GIRTH_MEDIAN = {"large": 150.0, "medium": 95.0, "small": 55.0}


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _dist_to_polyline(X, Y, pts, along: bool = False):
    """Distance to a polyline; with along=True also the position along it (0 = start, 1 = end)."""
    d = np.full(X.shape, np.inf)
    s = np.zeros(X.shape)
    seg_len = [float(np.hypot(x2 - x1, y2 - y1)) for (x1, y1), (x2, y2) in zip(pts[:-1], pts[1:])]
    total = sum(seg_len)
    start = 0.0
    for ((x1, y1), (x2, y2)), ln in zip(zip(pts[:-1], pts[1:]), seg_len):
        dx, dy = x2 - x1, y2 - y1
        t = np.clip(((X - x1) * dx + (Y - y1) * dy) / (dx * dx + dy * dy), 0, 1)
        di = np.hypot(X - (x1 + t * dx), Y - (y1 + t * dy))
        closer = di < d
        d = np.where(closer, di, d)
        s = np.where(closer, (start + t * ln) / total, s)
        start += ln
    return (d, s) if along else d


def _smooth_noise(rng, n, sigma):
    z = gaussian_filter(rng.standard_normal((n, n)), sigma)
    return z / z.std()


def _slot(ts: pd.Timestamp) -> int:
    return int((ts - T0) / pd.Timedelta(minutes=SLOT))


def _ts(slot) -> pd.Timestamp:
    return T0 + pd.Timedelta(minutes=SLOT * int(slot))


def _greedy_pick(cands_xy, score, k, min_sep, taken_xy=None):
    order = np.argsort(-score)
    chosen = []
    taken = [] if taken_xy is None else list(map(tuple, taken_xy))
    for i in order:
        p = cands_xy[i]
        if all(np.hypot(p[0] - q[0], p[1] - q[1]) >= min_sep for q in taken):
            chosen.append(i)
            taken.append(tuple(p))
            if len(chosen) >= k:
                break
    return np.array(chosen, dtype=int)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def generate(cfg, seed: int = 7) -> None:
    rng = np.random.default_rng(seed)
    raw = cfg.raw_dir
    truth = cfg.truth_dir
    for d in (raw, truth):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    crs = cfg.crs
    lon0, lat0 = cfg.get("area.demo.bbox")[:2]
    ox, oy = geo.transform_xy(lon0, lat0, "EPSG:4326", crs)
    ox, oy = float(np.floor(ox / RES) * RES), float(np.floor(oy / RES) * RES)
    grid = make_grid((ox, oy, ox + L, oy + L), RES, crs)
    n = grid.width
    xs = (np.arange(n) + 0.5) * RES
    X, Y = np.meshgrid(xs, L - xs)  # relative metres, row 0 = north

    def to_abs(geom):
        from shapely import affinity
        return affinity.translate(geom, ox, oy)

    log.info("demo city: terrain")
    # ---- terrain ------------------------------------------------------------
    base = 920 - 0.0018 * X + 0.0018 * Y
    rolling = 2.5 * _smooth_noise(rng, n, 15) + 0.8 * _smooth_noise(rng, n, 4)
    valleys = {
        "main": ([(1500, 11000), (4000, 8000), (6500, 6000), (9000, 3500), (12000, 1200)], 18, 700),
        "east": ([(11500, 10800), (9000, 8000), (6500, 6000)], 12, 450),
        "south": ([(300, 4500), (3000, 4000), (5500, 3000), (9000, 3500)], 12, 450),
    }
    carve = np.zeros_like(X)
    channel_d = np.full(X.shape, np.inf)
    for pts, depth, width in valleys.values():
        d, along = _dist_to_polyline(X, Y, pts, along=True)
        deepen = 0.35 + 0.65 * along  # valleys get deeper downstream, so they drain
        carve += depth * deepen * np.exp(-(d / width) ** 2) + 3.0 * np.exp(-(d / 60) ** 2)
        channel_d = np.minimum(channel_d, d)
    dem = base + rolling - carve
    lakes = [("Demo Kere 1", 6500, 6000, 380), ("Demo Kere 2", 3200, 8800, 260), ("Demo Kere 3", 9500, 3300, 300),
             ("Demo Kere 4", 2200, 4200, 220)]
    lake_mask = np.zeros(X.shape, bool)
    for _, lx, ly, lr in lakes:
        m = np.hypot(X - lx, Y - ly) < lr
        dem[m] = dem[m].min() - 1.0
        lake_mask |= m

    # ---- land cover probabilities ------------------------------------------
    cx, cy = 6000, 6500
    r = np.hypot(X - cx, Y - cy)
    built_p = 1 / (1 + np.exp((r - 4300) / 900)) + 0.25 * _smooth_noise(rng, n, 6)
    park_n = _smooth_noise(rng, n, 5)

    log.info("demo city: roads")
    # ---- roads ----------------------------------------------------------------
    roads = []
    art_x = np.arange(1000, L, 1600)
    for i, x in enumerate(art_x):
        yy = np.linspace(0, L, 81)
        hw = ["primary", "secondary", "tertiary"][i % 3]
        roads.append(dict(geometry=LineString(np.c_[x + 60 * np.sin(yy / 1300 + i), yy]), highway=hw,
                          name=f"Demo Main Road {i + 1}", lanes=4 if hw == "primary" else 2, tunnel="no"))
    for j, y in enumerate(art_x):
        xx = np.linspace(0, L, 81)
        hw = ["secondary", "primary", "tertiary"][j % 3]
        roads.append(dict(geometry=LineString(np.c_[xx, y + 60 * np.sin(xx / 1500 + j)]), highway=hw,
                          name=f"Demo Cross Road {j + 1}", lanes=4 if hw == "primary" else 2, tunnel="no"))

    def bp_at(x, y):
        c = int(np.clip(x // RES, 0, n - 1))
        rr = int(np.clip((L - y) // RES, 0, n - 1))
        return built_p[rr, c]

    for x in np.arange(200, L, 400):
        if np.min(np.abs(art_x - x)) < 150:
            continue
        for y in np.arange(0, L, 400):
            if bp_at(x, y + 200) > 0.5 and not lake_mask[int((L - y - 200) // RES) % n, int(x // RES)]:
                roads.append(dict(geometry=LineString([(x, y), (x, y + 400)]), highway="residential",
                                  name=None, lanes=None, tunnel="no"))
    for y in np.arange(200, L, 400):
        if np.min(np.abs(art_x - y)) < 150:
            continue
        for x in np.arange(0, L, 400):
            if bp_at(x + 200, y) > 0.5 and not lake_mask[int((L - y) // RES) % n, int((x + 200) // RES) % n]:
                roads.append(dict(geometry=LineString([(x, y), (x + 400, y)]), highway="residential",
                                  name=None, lanes=None, tunnel="no"))
    # underpasses at six arterial crossings (pits in the terrain)
    cross = [(art_x[i], art_x[j]) for i in range(len(art_x)) for j in range(len(art_x))]
    cross = np.array(cross, dtype=float)
    up_idx = rng.choice(len(cross), 6, replace=False)
    underpasses = cross[up_idx]
    for k, (ux, uy) in enumerate(underpasses):
        ux = ux + 60 * np.sin(uy / 1300 + list(art_x).index(ux))
        underpasses[k, 0] = ux
        pit = 3.5 * np.exp(-(np.hypot(X - ux, Y - uy) / 45) ** 2)
        dem -= pit
        roads.append(dict(geometry=LineString([(ux, uy - 90), (ux, uy + 90)]), highway="primary",
                          name=f"Demo Underpass {k + 1}", lanes=2, tunnel="yes"))
    roads_g = gpd.GeoDataFrame(roads, geometry="geometry", crs=crs)
    road_mask = features.rasterize(((g, 1) for g in roads_g.geometry), out_shape=(n, n),
                                   transform=_rel_transform(), all_touched=True, dtype="uint8").astype(bool)

    # ---- land cover map --------------------------------------------------------
    lc = np.full((n, n), 30, dtype=np.uint8)
    lc[(r > 5600) & (park_n < 0.3)] = 40
    lc[built_p > 0.5] = 50
    lc[(park_n > 1.25) & ~road_mask] = 10
    lc[(channel_d < 120) & (built_p < 0.8) & ~road_mask] = 30
    lc[(rng.random((n, n)) < 0.01) & (lc == 30)] = 60
    lc[lake_mask] = 80
    hsg = np.where(Y > 6000, 2, 3).astype(np.uint8)
    hsg[_dist_to_polyline(X, Y, valleys["main"][0]) < 400] = 4

    # ---- true routing (the pipeline only sees a noisy surface model) ------------
    log.info("demo city: true drainage")
    valid = np.ones((n, n), bool)
    filled, parent, order = tr.priority_flood(dem, valid)
    down = tr.d8_downstream(filled, parent, valid)
    acc = tr.accumulate(down, order, np.ones(n * n)).reshape(n, n)
    coef_tab = {10: .20, 20: .30, 30: .35, 40: .40, 50: .85, 60: .55, 80: 1.0, 90: .6}
    coef = np.vectorize(lambda c: coef_tab.get(int(c), .5))(lc).astype(float)
    coef_acc = tr.accumulate(down, order, coef.ravel()).reshape(n, n)
    dep_true = filled - dem
    channel_true = acc * RES * RES >= 1e6

    # noisy surface model given to the pipeline (like Copernicus: includes buildings / trees, has errors)
    dsm = dem + 1.2 * _smooth_noise(rng, n, 3) + np.where(lc == 50, rng.uniform(0, 3, (n, n)), 0) \
        + np.where(lc == 10, rng.uniform(1, 5, (n, n)), 0)
    dsm[lake_mask] = dem[lake_mask]
    (raw / "dem").mkdir(parents=True, exist_ok=True)
    write_tif(raw / "dem" / "demo_surface_model_30m.tif", dsm.astype(np.float32), grid, nodata=-9999)
    (raw / "landcover").mkdir(parents=True, exist_ok=True)
    write_tif(raw / "landcover" / "demo_landcover_worldcover_codes.tif", lc, grid, nodata=0)
    (raw / "soil").mkdir(parents=True, exist_ok=True)
    write_tif(raw / "soil" / "hsg_demo.tif", hsg, grid, nodata=0)

    # ---- drains, lakes, wards --------------------------------------------------
    log.info("demo city: drains, lakes, wards, buildings")
    stream_cells = (acc * RES * RES >= 0.3e6)
    so = tr.strahler(down, order, stream_cells).reshape(n, n).ravel()
    chains = tr.flowline_chains(down, stream_cells)
    cxs, cys = grid.centers(np.arange(n * n))
    prim, sec = [], []
    for c in chains:
        line = LineString(np.c_[cxs[c], cys[c]])
        upa = acc.ravel()[c[-1]] * RES * RES / 1e6
        if upa >= 2.0:
            prim.append(dict(name="Demo primary drain", geometry=line))
        elif rng.random() < 0.7:  # drain maps are incomplete
            sec.append(dict(name="Demo secondary drain", geometry=line))
    (raw / "drains").mkdir(parents=True, exist_ok=True)
    write_kml(gpd.GeoDataFrame(prim, crs=crs), raw / "drains" / "swd_primary_demo.kml", "name", "Primary drains")
    write_kml(gpd.GeoDataFrame(sec, crs=crs), raw / "drains" / "swd_secondary_demo.kml", "name", "Secondary drains")
    lake_g = gpd.GeoDataFrame([dict(name=nm, geometry=to_abs(Point(x, y).buffer(rr)))
                               for nm, x, y, rr in lakes], crs=crs)
    (raw / "lakes").mkdir(parents=True, exist_ok=True)
    lake_g.to_crs(4326).to_file(raw / "lakes" / "demo_lakes.geojson", driver="GeoJSON")
    wards = []
    for i in range(4):
        for j in range(4):
            k = i * 4 + j + 1
            wards.append(dict(ward_name=f"Demo Ward {k:02d}", ward_no=k,
                              geometry=to_abs(box(j * 3000, (3 - i) * 3000, (j + 1) * 3000, (4 - i) * 3000))))
    wards_g = gpd.GeoDataFrame(wards, crs=crs)
    (raw / "wards").mkdir(parents=True, exist_ok=True)
    write_kml(wards_g, raw / "wards" / "demo_wards.kml", "ward_name", "Wards")

    def ward_of(xr, yr):
        j = np.clip((np.asarray(xr) // 3000).astype(int), 0, 3)
        i = np.clip(3 - (np.asarray(yr) // 3000).astype(int), 0, 3)
        return np.array([f"Demo Ward {k:02d}" for k in (i * 4 + j + 1)])

    roads_abs = roads_g.copy()
    roads_abs["geometry"] = roads_abs.geometry.map(to_abs)
    (raw / "roads").mkdir(parents=True, exist_ok=True)
    roads_abs["osm_id"] = np.arange(len(roads_abs)) + 1000
    roads_abs.to_crs(4326).to_file(raw / "roads" / "demo_roads_osm_like.geojson", driver="GeoJSON")

    # ---- buildings, public sites, existing RWH -------------------------------------
    bcells = np.argwhere((lc == 50) & ~road_mask)
    take = bcells[rng.random(len(bcells)) < 0.22]
    blds = []
    for (rr, cc) in take:
        a = float(np.clip(rng.lognormal(np.log(150), 0.8), 40, 6000))
        w = np.sqrt(a * rng.uniform(0.6, 1.6))
        h = a / w
        x = (cc + 0.5) * RES + rng.uniform(-5, 5)
        y = L - (rr + 0.5) * RES + rng.uniform(-5, 5)
        blds.append(dict(geometry=box(x - w / 2, y - h / 2, x + w / 2, y + h / 2), kind="building", name=None))
    kinds = ["school", "college", "hospital", "government"]
    pub_bld = []
    for k in range(80):
        rr, cc = take[rng.integers(len(take))]
        a = rng.uniform(1000, 6000)
        w = np.sqrt(a)
        x, y = (cc + 0.5) * RES, L - (rr + 0.5) * RES
        kind = kinds[k % 4]
        g = box(x - w / 2, y - w / 2, x + w / 2, y + w / 2)
        blds.append(dict(geometry=g, kind=kind, name=f"Demo {kind.title()} {k + 1}"))
        pub_bld.append(dict(geometry=g.buffer(25), kind=kind, name=f"Demo {kind.title()} {k + 1} campus"))
    bld_g = gpd.GeoDataFrame(blds, crs=crs)
    bld_g["geometry"] = bld_g.geometry.map(to_abs)
    bld_g["area_in_meters"] = bld_g.area.round(1)
    bld_g["confidence"] = np.round(rng.uniform(0.7, 0.98, len(bld_g)), 3)
    (raw / "buildings").mkdir(parents=True, exist_ok=True)
    bld_g.to_crs(4326).to_parquet(raw / "buildings" / "demo_buildings.parquet", index=False)
    park_mask = (lc == 10)
    parks = []
    for geom, val in features.shapes(park_mask.astype(np.uint8), mask=park_mask, transform=_rel_transform()):
        p = shape(geom)
        if p.area >= 5000:
            parks.append(dict(geometry=p, kind="park", name=f"Demo Park {len(parks) + 1}"))
    for k in range(20):
        rr, cc = take[rng.integers(len(take))]
        x, y = (cc + 0.5) * RES, L - (rr + 0.5) * RES
        parks.append(dict(geometry=box(x - 40, y - 30, x + 40, y + 30), kind="playground",
                          name=f"Demo Playground {k + 1}"))
    sites = gpd.GeoDataFrame(parks + pub_bld, crs=crs)
    sites["geometry"] = sites.geometry.map(to_abs)
    (raw / "public_sites").mkdir(parents=True, exist_ok=True)
    sites.to_crs(4326).to_file(raw / "public_sites" / "demo_public_sites.geojson", driver="GeoJSON")
    big = bld_g[bld_g.area_in_meters >= 300]
    has_rwh = big.sample(frac=0.15, random_state=seed)
    pts = has_rwh.geometry.representative_point().to_crs(4326)
    (raw / "rwh_existing").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"lat": pts.y.round(6), "lon": pts.x.round(6), "address": "demo building", "source": "BWSSB demo"}) \
        .to_csv(raw / "rwh_existing" / "demo_rwh_existing.csv", index=False)

    # ---- flood spots (truth) ---------------------------------------------------------
    log.info("demo city: flood spots")
    ry, rx = np.nonzero(road_mask)
    rxy = np.c_[(rx + 0.5) * RES, L - (ry + 0.5) * RES]
    racc = acc[ry, rx]
    is_chan = racc * RES * RES >= 0.15e6
    pick_c = _greedy_pick(rxy[is_chan], racc[is_chan], 18, 600)
    spots = [dict(x=rxy[is_chan][i][0], y=rxy[is_chan][i][1], kind="drain_crossing") for i in pick_c]
    for ux, uy in underpasses:
        spots.append(dict(x=ux, y=uy, kind="underpass"))
    taken = np.array([[s["x"], s["y"]] for s in spots])
    rdep = dep_true[ry, rx]
    pick_l = _greedy_pick(rxy, rdep + rng.uniform(0, 0.05, len(rdep)), 10, 500, taken)
    spots += [dict(x=rxy[i][0], y=rxy[i][1], kind="low_point") for i in pick_l]
    taken = np.array([[s["x"], s["y"]] for s in spots])
    pick_r = _greedy_pick(rxy, rng.random(len(rxy)), 8, 500, taken)
    spots += [dict(x=rxy[i][0], y=rxy[i][1], kind="road") for i in pick_r]
    S = pd.DataFrame(spots)
    nS = len(S)
    S["true_id"] = [f"T{i + 1:02d}" for i in range(nS)]
    sr = np.clip(((L - S.y) // RES).astype(int), 0, n - 1)
    sc = np.clip((S.x // RES).astype(int), 0, n - 1)
    loc_acc = maximum_filter(acc, size=3)[sr, sc]
    dr_acc = maximum_filter(acc, size=7)[sr, sc]
    # mean runoff coefficient upstream (at the max-acc cell nearby)
    def up_coef(size):
        best = np.zeros(nS)
        for k in range(nS):
            h = size // 2
            win_a = acc[max(0, sr[k] - h):sr[k] + h + 1, max(0, sc[k] - h):sc[k] + h + 1]
            win_c = coef_acc[max(0, sr[k] - h):sr[k] + h + 1, max(0, sc[k] - h):sc[k] + h + 1]
            i = np.unravel_index(np.argmax(win_a), win_a.shape)
            best[k] = win_c[i] / win_a[i]
        return best
    S["A_loc_km2"] = loc_acc * RES * RES / 1e6
    S["A_dr_km2"] = dr_acc * RES * RES / 1e6
    S["coef_loc"] = up_coef(3)
    S["coef_dr"] = up_coef(7)
    S["depression_m"] = maximum_filter(dep_true, size=3)[sr, sc]
    ch_y, ch_x = np.nonzero(channel_true)
    chxy = np.c_[(ch_x + 0.5) * RES, L - (ch_y + 0.5) * RES]
    S["dist_drain_m"] = geo.nearest(S[["x", "y"]].to_numpy(), chxy)[0]
    S["cap_mm_h"] = rng.lognormal(np.log(34), 0.4, nS)
    S["silted"] = rng.random(nS) < 0.25
    S.loc[S.silted, "cap_mm_h"] *= 0.45
    S["drain_cap_mm_h"] = rng.lognormal(np.log(27), 0.35, nS)
    S["underpass"] = (S.kind == "underpass").astype(int)
    S["ward"] = ward_of(S.x, S.y)
    S["listed"] = True
    unlisted = rng.choice(np.flatnonzero(S.kind == "drain_crossing"), 3, replace=False)
    S.loc[unlisted, "listed"] = False

    # ---- gauges and wind stations -----------------------------------------------------
    gxy = []
    for i in range(3):
        for j in range(3):
            gxy.append((800 + (j + rng.uniform(0.15, 0.85)) * 3470, 800 + (i + rng.uniform(0.15, 0.85)) * 3470))
    gxy.append((rng.uniform(4000, 8000), rng.uniform(4000, 8000)))
    gxy = np.array(gxy)
    wxy = np.array([[3000, 9000], [9200, 7800], [6000, 2500]], dtype=float) + rng.uniform(-300, 300, (3, 2))
    gauge_ids = [f"TRG_D{i + 1:02d}" for i in range(len(gxy))]
    st_ids = [f"AWS_D{i + 1}" for i in range(len(wxy))]

    def lonlat(xy):
        lon, lat = geo.transform_xy(xy[:, 0] + ox, xy[:, 1] + oy, crs, "EPSG:4326")
        return np.round(lat, 6), np.round(lon, 6)

    (raw / "gauges").mkdir(parents=True, exist_ok=True)
    la, lo = lonlat(gxy)
    pd.DataFrame({"gauge_id": gauge_ids, "name": [f"Demo hobli gauge {i + 1}" for i in range(len(gxy))],
                  "lat": la, "lon": lo}).to_csv(raw / "gauges" / "demo_gauges.csv", index=False)
    (raw / "wind_stations").mkdir(parents=True, exist_ok=True)
    la, lo = lonlat(wxy)
    pd.DataFrame({"station_id": st_ids, "name": [f"Demo weather station {i + 1}" for i in range(3)],
                  "lat": la, "lon": lo}).to_csv(raw / "wind_stations" / "demo_wind_stations.csv", index=False)

    # ---- storms ------------------------------------------------------------------------
    log.info("demo city: six seasons of storms")
    pts = np.vstack([gxy, wxy, S[["x", "y"]].to_numpy()])
    n_pts = len(pts)
    n_slots = _slot(pd.Timestamp("2026-01-01")) + 200
    rain = np.zeros((n_pts, n_slots), dtype=np.float32)
    storms = []
    for season in SEASONS:
        months = np.array(list(MONTH_W))
        probs = np.array(list(MONTH_W.values()))
        probs /= probs.sum()
        for _ in range(rng.poisson(42)):
            m = int(rng.choice(months, p=probs))
            day = int(rng.integers(1, pd.Timestamp(season, m, 1).days_in_month + 1))
            hour = rng.uniform(14, 22) if rng.random() < 0.7 else rng.uniform(0, 24)
            start = pd.Timestamp(season, m, day) + pd.Timedelta(minutes=15 * int(hour * 4))
            dur = float(np.clip(rng.lognormal(np.log(2.5), 0.5), 0.75, 8))
            peak = float(rng.gamma(2.2, 15))
            R = float(rng.uniform(4000, 10000))
            c0 = rng.uniform(-1000, 13000, 2)
            ang = rng.uniform(0, 2 * np.pi)
            spd = rng.uniform(3, 8) * 900  # metres per 15 min
            gust_pot = float(min(105, 25 + 0.8 * peak * (1.35 if m in (4, 5) else 1.0) * rng.uniform(0.7, 1.3)))
            storms.append(dict(start=start, dur_h=dur, peak=peak, R=R, cx=c0[0], cy=c0[1], ang=ang, spd=spd,
                               gust_pot=gust_pot, light=False))
        for _ in range(rng.poisson(50)):  # light rain days: wet soils, no floods
            m = int(rng.choice(months, p=probs))
            day = int(rng.integers(1, pd.Timestamp(season, m, 1).days_in_month + 1))
            start = pd.Timestamp(season, m, day) + pd.Timedelta(hours=float(rng.integers(0, 24)))
            storms.append(dict(start=start, dur_h=float(rng.uniform(2, 6)), peak=float(rng.uniform(1, 5)),
                               R=20000.0, cx=6000.0, cy=6000.0, ang=0.0, spd=0.0, gust_pot=0.0, light=True))
    storms.sort(key=lambda s: s["start"])
    for k, s in enumerate(storms):
        s["storm_true_id"] = f"ST{k:04d}"
        steps = int(np.ceil(s["dur_h"] * 4))
        s["s0"] = _slot(s["start"])
        s["steps"] = steps
        tau = (np.arange(steps) + 0.5) / steps
        prof = np.where(tau < 0.3, tau / 0.3, (1 - tau) / 0.7)
        core = np.c_[s["cx"] + np.cos(s["ang"]) * s["spd"] * np.arange(steps),
                     s["cy"] + np.sin(s["ang"]) * s["spd"] * np.arange(steps)]
        dist = np.hypot(pts[:, None, 0] - core[None, :, 0], pts[:, None, 1] - core[None, :, 1])
        inten = s["peak"] * prof[None, :] * np.exp(-dist ** 2 / (2 * s["R"] ** 2))
        rain[:, s["s0"]:s["s0"] + steps] += (inten * 0.25).astype(np.float32)
        s["core"] = core

    # observed gauge rain: noise, 0.5 mm tipping bucket
    G = len(gxy)
    obs = rain[:G] * rng.lognormal(0, 0.15, rain[:G].shape).astype(np.float32)
    obs = np.floor(obs / 0.5) * 0.5
    (raw / "rainfall").mkdir(parents=True, exist_ok=True)
    rows = []
    for gi in range(7):
        nz = np.flatnonzero(obs[gi] > 0)
        rows.append(pd.DataFrame({"gauge_id": gauge_ids[gi], "slot": nz, "rain_mm": obs[gi, nz]}))
    long = pd.concat(rows)
    long["timestamp"] = (T0 + pd.to_timedelta(long.slot * SLOT, unit="min")).dt.strftime("%d-%m-%Y %H:%M")
    long[["gauge_id", "timestamp", "rain_mm"]].to_csv(raw / "rainfall" / "demo_rain_15min_long.csv", index=False)
    # three gauges in a KSNDMC-like wide file, cumulative since 08:30 each day, seasons only
    sl = []
    for season in SEASONS:
        sl.append(np.arange(_slot(pd.Timestamp(season, 4, 1)), _slot(pd.Timestamp(season, 12, 1))))
    sl = np.concatenate(sl)
    ts = T0 + pd.to_timedelta(sl * SLOT, unit="min")
    metday = (ts - pd.Timedelta(hours=8, minutes=30)).normalize()
    wide = pd.DataFrame({"Date Time": ts.strftime("%d-%m-%Y %H:%M")})
    for gi in range(7, G):
        inc = pd.Series(obs[gi, sl], index=sl)
        wide[gauge_ids[gi]] = inc.groupby(metday.values).cumsum().round(1).to_numpy()
    wide.to_csv(raw / "rainfall" / "demo_rain_ksndmc_style_cumulative.csv", index=False)

    # wind: hourly gusts per station
    log.info("demo city: wind")
    n_hours = n_slots // 4
    gust = np.clip(rng.normal(16, 4, (len(wxy), n_hours)), 3, None)
    for s in storms:
        if s["light"]:
            continue
        h0 = s["s0"] // 4
        for hh in range(s["steps"] // 4 + 2):
            ci = min(hh * 4, s["steps"] - 1)
            d = np.hypot(wxy[:, 0] - s["core"][ci, 0], wxy[:, 1] - s["core"][ci, 1])
            gs = s["gust_pot"] * np.exp(-d ** 2 / (2 * (1.5 * s["R"]) ** 2)) + rng.normal(0, 3, len(wxy))
            idx = h0 + hh
            if idx < n_hours:
                gust[:, idx] = np.maximum(gust[:, idx], gs)
    season_hours = np.concatenate([np.arange(_slot(pd.Timestamp(y, 4, 1)) // 4, _slot(pd.Timestamp(y, 12, 1)) // 4)
                                   for y in SEASONS])
    wind_rows = pd.DataFrame({
        "station_id": np.repeat(st_ids, len(season_hours)),
        "timestamp": np.tile((T0 + pd.to_timedelta(season_hours, unit="h")).strftime("%Y-%m-%d %H:%M"), len(st_ids)),
        "gust_kmh": np.round(gust[:, season_hours].ravel(), 1)})
    (raw / "wind").mkdir(parents=True, exist_ok=True)
    wind_rows.to_csv(raw / "wind" / "demo_gusts_hourly.csv", index=False)

    # ---- hidden truth: floods -----------------------------------------------------------
    log.info("demo city: hidden flood process")
    spot_rain = rain[G + len(wxy):]
    cums = np.cumsum(spot_rain, axis=1, dtype=np.float64)
    flood_rows = []
    for s in storms:
        if s["light"]:
            continue
        a, b = s["s0"], s["s0"] + s["steps"] + 4
        seg = spot_rain[:, a:b].astype(float)
        p60 = np.array([np.convolve(r_, np.ones(4), "valid").max() if r_.size >= 4 else r_.sum() for r_ in seg])
        tot = seg.sum(axis=1)
        ante5 = cums[:, a - 1] - cums[:, max(0, a - 1 - 480)]
        wet = np.minimum(1.0, ante5 / 60.0)
        cl = np.minimum(1.0, S.coef_loc.to_numpy() * (1 + 0.35 * wet))
        cd = np.minimum(1.0, S.coef_dr.to_numpy() * (1 + 0.35 * wet))
        ratio_l = cl * p60 / S.cap_mm_h.to_numpy()
        ratio_d = cd * p60 / S.drain_cap_mm_h.to_numpy()
        alpha = np.exp(-S.dist_drain_m.to_numpy() / 50.0)
        z = (3.2 * (ratio_l - 1) + alpha * 2.5 * np.clip(ratio_d - 1, 0, None)
             + 0.6 * np.minimum(S.depression_m.to_numpy(), 2.0) + 0.9 * S.underpass.to_numpy()
             + rng.normal(0, 0.5, nS) + 0.1)
        fl = z > 0
        for k in np.flatnonzero(fl):
            frac = np.cumsum(seg[k]) / max(tot[k], 1e-6)
            t_idx = int(np.argmax(frac >= 0.45))
            t = _ts(a + t_idx) + pd.Timedelta(minutes=float(rng.uniform(0, 45)))
            flood_rows.append(dict(storm_true_id=s["storm_true_id"], true_id=S.true_id[k], time=t, p60=p60[k],
                                   ante5=ante5[k], z=z[k]))
    floods = pd.DataFrame(flood_rows, columns=["storm_true_id", "true_id", "time", "p60", "ante5", "z"])
    n_big = sum(1 for s in storms if not s["light"])
    log.info(f"  {len(floods)} true spot floods in {n_big} storms "
             f"({len(floods) / (n_big * nS) * 100:.1f}% of spot-storms)")

    # ---- observed waterlogging reports ------------------------------------------------
    srec = S.set_index("true_id")
    cover_tp = [(pd.Timestamp("2024-05-01"), pd.Timestamp("2024-06-30 23:59")),
                (pd.Timestamp("2025-04-01"), pd.Timestamp("2025-06-19 23:59"))]
    cover_field = (pd.Timestamp("2025-09-01"), pd.Timestamp("2025-11-30 23:59"))
    per_storm = floods.groupby("storm_true_id").size() if len(floods) else pd.Series(dtype=int)
    ev = []

    def jitter(x, y, sd):
        return x + rng.normal(0, sd), y + rng.normal(0, sd)

    for f in floods.itertuples():
        sp_ = srec.loc[f.true_id]
        in_tp = any(a <= f.time <= b for a, b in cover_tp)
        if in_tp and rng.random() < 0.85:
            x, y = jitter(sp_.x, sp_.y, 40)
            ev.append(dict(t=f.time + pd.Timedelta(minutes=float(rng.uniform(0, 40))), date_only=False, x=x, y=y,
                           source="traffic_police", depth_cm=int(rng.integers(15, 60))))
        if cover_field[0] <= f.time <= cover_field[1] and rng.random() < 0.95:
            x, y = jitter(sp_.x, sp_.y, 10)
            ev.append(dict(t=f.time, date_only=False, x=x, y=y, source="field_check",
                           depth_cm=int(rng.integers(10, 50))))
        if per_storm.get(f.storm_true_id, 0) >= 4 and rng.random() < 0.45:
            x, y = jitter(sp_.x, sp_.y, 120)
            ev.append(dict(t=f.time, date_only=True, x=x, y=y, source="news", depth_cm=None))
    # a few false alarms in the traffic-police logs (flooding somewhere nearby)
    for s in storms:
        if s["light"] or not any(a <= s["start"] <= b for a, b in cover_tp):
            continue
        for k in np.flatnonzero(rng.random(nS) < 0.004):
            x, y = jitter(S.x[k], S.y[k], 60)
            ev.append(dict(t=s["start"] + pd.Timedelta(hours=1), date_only=False, x=x, y=y, source="traffic_police",
                           depth_cm=10))
    evd = pd.DataFrame(ev)
    exy = np.c_[evd.x + ox, evd.y + oy]
    elon, elat = geo.transform_xy(exy[:, 0], exy[:, 1], crs, "EPSG:4326")
    evd["timestamp"] = np.where(evd.date_only, "", evd.t.dt.strftime("%Y-%m-%d %H:%M"))
    evd["date"] = np.where(evd.date_only, evd.t.dt.strftime("%Y-%m-%d"), "")
    evd["lat"], evd["lon"] = np.round(elat, 6), np.round(elon, 6)
    evd["spot_id"] = ""
    evd["notes"] = np.where(evd.source == "news", "reported in a news story", "")
    (raw / "waterlogging_events").mkdir(parents=True, exist_ok=True)
    evd.sort_values("t")[["timestamp", "date", "lat", "lon", "spot_id", "source", "depth_cm", "notes"]] \
        .to_csv(raw / "waterlogging_events" / "demo_waterlogging_reports.csv", index=False)

    # ---- spot lists given to the pipeline -------------------------------------------------
    listed = S[S.listed]
    a_idx = rng.choice(len(listed), int(len(listed) * 0.7), replace=False)
    b_idx = rng.choice(len(listed), int(len(listed) * 0.6), replace=False)
    c_idx = rng.choice(len(listed), 8, replace=False)
    va = listed.iloc[a_idx]
    ga = gpd.GeoDataFrame({"name": [f"Vulnerable point {i + 1}" for i in range(len(va))], "Zone": "Demo zone"},
                          geometry=[to_abs(Point(x + rng.normal(0, 15), y + rng.normal(0, 15)))
                                    for x, y in zip(va.x, va.y)], crs=crs)
    (raw / "flood_spots").mkdir(parents=True, exist_ok=True)
    write_kml(ga, raw / "flood_spots" / "ksrsac_vulnerable_points_demo.kml", "name", "Vulnerable points")
    vb = listed.iloc[b_idx]
    bxy = np.c_[vb.x + rng.normal(0, 20, len(vb)) + ox, vb.y + rng.normal(0, 20, len(vb)) + oy]
    blon, blat = geo.transform_xy(bxy[:, 0], bxy[:, 1], crs, "EPSG:4326")
    pd.DataFrame({"name": [("Underpass " if k == "underpass" else "Junction ") + f"near {w}"
                           for k, w in zip(vb.kind, vb.ward)],
                  "lat": np.round(blat, 6), "lon": np.round(blon, 6), "source": "traffic_police",
                  "underpass": vb.underpass.to_numpy()}).to_csv(
        raw / "flood_spots" / "traffic_police_spots_demo.csv", index=False)
    vc = listed.iloc[c_idx]
    gc = gpd.GeoDataFrame({"name": [f"Low lying area {i + 1}" for i in range(len(vc))]},
                          geometry=[to_abs(Point(x, y).buffer(80)) for x, y in zip(vc.x, vc.y)], crs=crs)
    write_kml(gc, raw / "flood_spots" / "ksrsac_low_lying_areas_demo.kml", "name", "Low lying areas")

    # ---- trees -----------------------------------------------------------------------------
    log.info("demo city: tree census")
    sp_names = [s[0] for s in SPECIES]
    sp_p = np.array([s[2] for s in SPECIES])
    sp_p /= sp_p.sum()
    trees = []
    for rd in roads_g.itertuples():
        line = rd.geometry
        p_side = 0.8 if rd.highway in ("primary", "secondary", "tertiary") else 0.55
        d = rng.uniform(5, 15)
        while d < line.length - 2:
            p = line.interpolate(d)
            q = line.interpolate(min(d + 1, line.length))
            vx, vy = q.x - p.x, q.y - p.y
            nrm = np.hypot(vx, vy) or 1
            nx, ny = -vy / nrm, vx / nrm
            for side in (-1, 1):
                if rng.random() < p_side:
                    off = rng.uniform(4, 9)
                    tx, ty = p.x + side * off * nx, p.y + side * off * ny
                    if 0 < tx < L and 0 < ty < L:
                        trees.append((tx, ty))
            d += rng.uniform(9, 22)
    T = pd.DataFrame(trees, columns=["x", "y"])
    tr_r = np.clip(((L - T.y) // RES).astype(int), 0, n - 1)
    tr_c = np.clip((T.x // RES).astype(int), 0, n - 1)
    T = T[lc[tr_r, tr_c] != 80].reset_index(drop=True)
    tr_r = np.clip(((L - T.y) // RES).astype(int), 0, n - 1)
    tr_c = np.clip((T.x // RES).astype(int), 0, n - 1)
    nT = len(T)
    spi = rng.choice(len(SPECIES), nT, p=sp_p)
    T["species_true"] = [sp_names[i] for i in spi]
    size = np.array([SPECIES[i][1] for i in spi])
    old = 1 + 0.25 * np.clip(built_p[tr_r, tr_c], 0, 1)
    T["girth_cm"] = np.clip(np.array([GIRTH_MEDIAN[s] for s in size]) * old * rng.lognormal(0, 0.45, nT), 15, 650)
    T["height_m"] = np.clip(1.6 * np.sqrt(T.girth_cm) + rng.normal(0, 2, nT), 2, 35)
    T["health"] = rng.choice(["Healthy", "Average", "Poor", "Dead"], nT, p=[.68, .20, .09, .03])
    T["canopy"] = [SPECIES[i][3] for i in spi]
    T["prone_true"] = [SPECIES[i][4] for i in spi]
    T["weak_true"] = [SPECIES[i][5] for i in spi]
    T["concrete"] = rng.random(nT) < (0.15 + 0.55 * np.clip(built_p[tr_r, tr_c], 0, 1))
    T["ward"] = ward_of(T.x, T.y)
    T["in_census"] = rng.random(nT) < 0.88
    T["tree_true_id"] = [f"TT{i:06d}" for i in range(nT)]
    census = T[T.in_census].copy()
    lab = census.species_true.copy()
    mis = rng.random(len(census)) < 0.10
    lab[mis] = "Others"
    lab[lab == "Unidentified local species"] = "Others"
    g_miss = rng.random(len(census)) < 0.03
    h_miss = rng.random(len(census)) < 0.05
    cg = gpd.GeoDataFrame({
        "TreeID": [f"BBMP-D-{i:06d}" for i in range(len(census))],
        "Species": lab.to_numpy(),
        "Girth (cm)": np.where(g_miss, None, census.girth_cm.round(0).astype(int).astype(str)),
        "Height (m)": np.where(h_miss, None, census.height_m.round(1).astype(str)),
        "Canopy Type": census.canopy.to_numpy(),
        "Health Condition": census.health.to_numpy(),
        "Ward Name": census.ward.to_numpy(),
    }, geometry=[to_abs(Point(x, y)) for x, y in zip(census.x, census.y)], crs=crs)
    (raw / "trees").mkdir(parents=True, exist_ok=True)
    kml_path = raw / "trees" / "_census.kml"
    write_kml(cg, kml_path, None, "Demo tree census", folder="Demo zone")
    with zipfile.ZipFile(raw / "trees" / "demo_tree_census.kmz", "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(kml_path, "doc.kml")
    kml_path.unlink()
    census_ids = dict(zip(census.tree_true_id, cg.TreeID))

    # canopy height raster at 10 m from every tree (including those the census missed)
    (raw / "canopy").mkdir(parents=True, exist_ok=True)
    cgrid = make_grid((ox, oy, ox + L, oy + L), 10.0, crs)
    ch = np.zeros(cgrid.shape, dtype=np.float32)
    rr_ = np.clip(((L - T.y) // 10).astype(int), 0, cgrid.height - 1)
    cc_ = np.clip((T.x // 10).astype(int), 0, cgrid.width - 1)
    np.maximum.at(ch, (rr_, cc_), T.height_m.to_numpy(np.float32))
    ch = np.maximum(ch, maximum_filter(ch, size=3) * 0.8)
    park10 = np.repeat(np.repeat(lc == 10, 3, axis=0), 3, axis=1)[:cgrid.height, :cgrid.width]
    ch[park10] = np.maximum(ch[park10], rng.uniform(8, 16, park10.sum()))
    write_tif(raw / "canopy" / "demo_canopy_height_10m.tif", ch, cgrid, nodata=None)

    # ---- hidden truth: tree falls ---------------------------------------------------------
    log.info("demo city: hidden tree-fall process")
    t_g = geo.nearest(T[["x", "y"]].to_numpy(), gxy)[1]
    t_w = geo.nearest(T[["x", "y"]].to_numpy(), wxy)[1]
    g_cum = np.cumsum(rain[:G], axis=1, dtype=np.float64)
    alive = np.ones(nT, bool)
    fall_rows = []
    lg = np.log(T.girth_cm.to_numpy() / 100)
    base_logit = (-16.3 + 0.85 * lg + 0.035 * T.height_m.to_numpy() + 1.1 * T.prone_true.to_numpy()
                  + T.weak_true.to_numpy() + 0.9 * T.concrete.to_numpy() + 1.3 * (T.health == "Poor").to_numpy()
                  + 2.2 * (T.health == "Dead").to_numpy())
    for s in storms:
        if s["light"]:
            continue
        a, b = s["s0"], s["s0"] + s["steps"] + 4
        h0, h1 = a // 4, b // 4 + 1
        st_gust = gust[:, h0:h1].max(axis=1)
        rtot = rain[:G, a:b].sum(axis=1)
        ante5 = g_cum[:, a - 1] - g_cum[:, max(0, a - 1 - 480)]
        gst = st_gust[t_w] * rng.uniform(0.85, 1.15, nT)
        logit = base_logit + 0.085 * gst + 0.010 * rtot[t_g] + 0.6 * (ante5[t_g] > 40)
        p = 1 / (1 + np.exp(-logit))
        fell = alive & (rng.random(nT) < p)
        for k in np.flatnonzero(fell):
            fall_rows.append(dict(storm_true_id=s["storm_true_id"], tree_true_id=T.tree_true_id[k],
                                  time=_ts(a + int(rng.integers(0, max(1, b - a)))), x=T.x[k], y=T.y[k],
                                  gust=gst[k], girth=T.girth_cm[k], species=T.species_true[k]))
        alive &= ~fell
    falls = pd.DataFrame(fall_rows)
    log.info(f"  {len(falls)} true tree falls over six seasons; worst storm "
             f"{falls.groupby('storm_true_id').size().max() if len(falls) else 0}")

    # ---- observed tree-fall reports ---------------------------------------------------------
    tev = []
    big_storms = set(falls.groupby("storm_true_id").size().loc[lambda s: s >= 20].index) if len(falls) else set()
    for f in falls.itertuples():
        if f.time <= pd.Timestamp("2025-06-19 23:59") and rng.random() < 0.7:
            src, sd, p = "forest_cell_logs", 8, True
        elif f.time > pd.Timestamp("2025-06-19 23:59") and rng.random() < 0.85:
            src, sd, p = "rti_forest_cell", 8, True
        else:
            src = None
        if src:
            x, y = jitter(f.x, f.y, sd)
            tev.append(dict(t=f.time + pd.Timedelta(hours=float(rng.uniform(0, 6))), date_only=False, x=x, y=y,
                            source=src, species=f.species, girth_cm=round(f.girth)))
        if f.storm_true_id in big_storms and rng.random() < 0.25:
            x, y = jitter(f.x, f.y, 100)
            tev.append(dict(t=f.time, date_only=True, x=x, y=y, source="news", species=None, girth_cm=None))
    tvd = pd.DataFrame(tev)
    (raw / "treefall_events").mkdir(parents=True, exist_ok=True)
    if len(tvd):
        txy = np.c_[tvd.x + ox, tvd.y + oy]
        tlon, tlat = geo.transform_xy(txy[:, 0], txy[:, 1], crs, "EPSG:4326")
        tvd["timestamp"] = np.where(tvd.date_only, "", tvd.t.dt.strftime("%Y-%m-%d %H:%M"))
        tvd["date"] = np.where(tvd.date_only, tvd.t.dt.strftime("%Y-%m-%d"), "")
        tvd["lat"], tvd["lon"] = np.round(tlat, 6), np.round(tlon, 6)
        tvd["notes"] = ""
        tvd.sort_values("t")[["timestamp", "date", "lat", "lon", "source", "species", "girth_cm", "notes"]] \
            .to_csv(raw / "treefall_events" / "demo_treefall_reports.csv", index=False)

    (raw / "label_sources").mkdir(parents=True, exist_ok=True)
    pd.DataFrame([
        ["traffic_police", "waterlogging", "2024-05-01", "2024-06-30", 1.0, "ASTraM-style logs (demo)"],
        ["traffic_police", "waterlogging", "2025-04-01", "2025-06-19", 1.0, "ASTraM-style logs (demo)"],
        ["field_check", "waterlogging", "2025-09-01", "2025-11-30", 1.0, "team rainy-day checks (demo)"],
        ["news", "both", "2020-01-01", "2025-12-31", 0.3, "news only covers big events (demo)"],
        ["forest_cell_logs", "treefall", "2020-01-01", "2025-06-19", 1.0, "corporation forest-cell logs (demo)"],
        ["rti_forest_cell", "treefall", "2025-06-20", "2025-12-31", 1.0, "RTI tree-fall logs (demo)"],
    ], columns=["source", "applies_to", "start_date", "end_date", "negative_weight", "description"]) \
        .to_csv(raw / "label_sources" / "label_sources.csv", index=False)

    # ---- complaints (BBMP grievance format) ------------------------------------------------
    log.info("demo city: grievance records")
    ward_names = [f"Demo Ward {k:02d}" for k in range(1, 17)]
    comp = []
    days = pd.date_range("2020-02-01", "2025-06-19", freq="D")
    nd = len(days)
    for cat, sub, lam in (("Electrical", "Street Light Not Working", 1.5),
                          ("Solid Waste Management", "Garbage Dump", 1.2),
                          ("Road Maintenance", "Potholes", 0.5),
                          ("Forest", "Tree Pruning Request", 0.35),
                          ("Forest", "Dead Tree Removal", 0.05),
                          ("Storm Water Drain", "Desilting of Drain", 0.08)):
        cnt = rng.poisson(lam, (nd, 16))
        di, wi = np.nonzero(cnt)
        reps = cnt[di, wi]
        comp.append(pd.DataFrame({"day": np.repeat(days[di], reps), "ward": np.repeat(np.array(ward_names)[wi], reps),
                                  "cat": cat, "sub": sub}))
    if len(floods):
        fl = floods.merge(S[["true_id", "ward"]], on="true_id")
        k = rng.poisson(1.2, len(fl))
        comp.append(pd.DataFrame({"day": np.repeat(fl.time.dt.normalize().values, k), "ward": np.repeat(fl.ward.values, k),
                                  "cat": "Storm Water Drain", "sub": "Water Logging"}))
    if len(falls):
        keep = rng.random(len(falls)) < 0.55
        ff = falls[keep]
        comp.append(pd.DataFrame({"day": (ff.time + pd.to_timedelta(rng.integers(0, 2, len(ff)), unit="D")).dt.normalize().values,
                                  "ward": ward_of(ff.x, ff.y), "cat": "Forest", "sub": "Fallen Tree Removal"}))
        # storms also trigger extra pruning requests: a source of label noise
        k = rng.poisson(0.3, len(ff))
        comp.append(pd.DataFrame({"day": np.repeat((ff.time + pd.Timedelta(days=1)).dt.normalize().values, k),
                                  "ward": np.repeat(ward_of(ff.x, ff.y), k), "cat": "Forest",
                                  "sub": "Tree Pruning Request"}))
    C = pd.concat(comp, ignore_index=True)
    C = C[(C.day >= days[0]) & (C.day <= days[-1])]
    C["when"] = C.day + pd.to_timedelta(rng.integers(6 * 60, 22 * 60, len(C)), unit="min")
    C = C.sort_values("when").reset_index(drop=True)
    C["Complaint ID"] = [f"{10_000_000 + i}" for i in range(len(C))]
    C["Grievance Date"] = C.when.dt.strftime("%d-%m-%Y %H:%M")
    C["Grievance Status"] = rng.choice(["Closed", "Registered", "In Progress", "Non-Relevant"], len(C),
                                       p=[.8, .08, .07, .05])
    C["Staff Remarks"] = ""
    C["Staff Name"] = ""
    C = C.rename(columns={"cat": "Category", "sub": "Sub Category", "ward": "Ward Name"})
    (raw / "complaints").mkdir(parents=True, exist_ok=True)
    cols = ["Complaint ID", "Category", "Sub Category", "Grievance Date", "Ward Name", "Grievance Status",
            "Staff Remarks", "Staff Name"]
    for y in SEASONS:
        part = C[C.when.dt.year == y]
        if len(part):
            part[cols].to_csv(raw / "complaints" / f"demo_grievances_{y}.csv", index=False)

    # ---- groundwater, root concrete, depots ----------------------------------------------------
    wells = []
    for k in range(12):
        x, y = rng.uniform(500, 11500, 2)
        rate = rng.uniform(-0.2, 0.4) + 0.9 * (1 / (1 + np.exp((np.hypot(x - cx, y - cy) - 4000) / 1000)))
        d0 = rng.uniform(8, 25)
        for yr in range(2015, 2026):
            wells.append(dict(well_id=f"CGWB_D{k + 1:02d}", x=x, y=y, date=f"{yr}-05-15",
                              depth_to_water_m=round(d0 + rate * (yr - 2015) + rng.normal(0, 0.6), 2)))
    W = pd.DataFrame(wells)
    wlon, wlat = geo.transform_xy(W.x + ox, W.y + oy, crs, "EPSG:4326")
    W["lat"], W["lon"] = np.round(wlat, 6), np.round(wlon, 6)
    (raw / "groundwater").mkdir(parents=True, exist_ok=True)
    W[["well_id", "lat", "lon", "date", "depth_to_water_m"]].to_csv(raw / "groundwater" / "demo_wells.csv", index=False)
    rc = []
    for rd in roads_g.sample(frac=0.12, random_state=seed).itertuples():
        p = rd.geometry.interpolate(rng.uniform(0, rd.geometry.length))
        near = np.hypot(T.x - p.x, T.y - p.y) < 50
        share = T.concrete[near].mean() if near.any() else rng.uniform(0, 1)
        rc.append(dict(x=p.x, y=p.y, concrete_pct=int(np.clip(share * 100 + rng.normal(0, 10), 0, 100))))
    R_ = pd.DataFrame(rc)
    rlon, rlat = geo.transform_xy(R_.x + ox, R_.y + oy, crs, "EPSG:4326")
    (raw / "root_concrete").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"lat": np.round(rlat, 6), "lon": np.round(rlon, 6), "concrete_pct": R_.concrete_pct,
                  "date": "2026-10-20", "notes": "demo field sample"}).to_csv(
        raw / "root_concrete" / "demo_root_concrete_sample.csv", index=False)
    dep = wards_g.copy()
    dep["geometry"] = dep.geometry.centroid
    dep = dep.to_crs(4326)
    (raw / "depots").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"name": [f"{w} office" for w in dep.ward_name], "kind": "ward_office",
                  "lat": dep.geometry.y.round(6), "lon": dep.geometry.x.round(6)}).to_csv(
        raw / "depots" / "demo_ward_offices.csv", index=False)

    # ---- truth tables ------------------------------------------------------------------------
    Sabs = S.copy()
    slon, slat = geo.transform_xy(S.x + ox, S.y + oy, crs, "EPSG:4326")
    Sabs["lat"], Sabs["lon"] = slat, slon
    Sabs.drop(columns=["x", "y"]).to_csv(truth / "spots_truth.csv", index=False)
    floods.to_csv(truth / "floods_truth.csv", index=False)
    if len(falls):
        falls.assign(census_tree_id=falls.tree_true_id.map(census_ids)).to_csv(truth / "treefalls_truth.csv",
                                                                                 index=False)
    pd.DataFrame([{k: v for k, v in s.items() if k not in ("core",)} for s in storms]).to_csv(
        truth / "storms_truth.csv", index=False)
    (truth / "README.txt").write_text(
        "Hidden processes of the demo city. The pipeline never reads this folder.\n"
        "Flood rule per spot and storm: z = 3.2*(coef_loc*p60/cap_mm_h - 1) + exp(-dist_drain/50)*2.5*max(coef_dr*p60/drain_cap - 1, 0)\n"
        "  + 0.6*min(depression_m, 2) + 0.9*underpass + N(0, 0.5) - 0.3 ; flood if z > 0 (coef grows 35% with wet soil).\n"
        "Tree-fall logit per tree and storm: -12.6 + 0.078*gust + 0.85*ln(girth/100) + 0.035*height + 1.1*prone + weakness\n"
        "  + 0.9*concrete + 1.3*poor + 2.2*dead + 0.010*rain_total + 0.6*(ante5 > 40 mm).\n",
        encoding="utf-8")
    (raw.parent / "README.txt").write_text(
        "SYNTHETIC DEMO CITY - not real data. Generated by `python -m stormrisk demo`.\n"
        "raw/   = the same formats the real data/raw folders expect (use them as examples)\n"
        "truth/ = the hidden processes, for checking that the pipeline recovers them\n"
        "Never report numbers from this city in a paper.\n", encoding="utf-8")
    log.info(f"demo city written to {raw.parent}: {nS} true spots, {len(gxy)} gauges, {nT:,} trees, "
             f"{n_big} storms, {len(evd)} waterlogging reports, {len(tvd)} tree-fall reports, "
             f"{len(C):,} grievances")


def _rel_transform():
    from affine import Affine
    n = int(L / RES)
    return Affine(RES, 0, 0, 0, -RES, n * RES)
