"""Step `simulate`: a simulated incident history for the real city, so the prototype runs end to end before the
police logs and RTI replies arrive.

The models learn from dated reports of flooded spots and fallen trees, and no such open record exists for
Bengaluru (ASTraM logs and corporation forest-cell logs are only quoted as totals in the news). This step
invents the incidents, and only the incidents. Everything that decides them is real:
  * the storms, their rain and gusts (Open-Meteo / ERA5 history, or KSNDMC gauges when they arrive),
  * the water reaching every flood spot (Copernicus DEM, WorldCover, SoilGrids, BBMP drains, routed by `runoff`),
  * the flood spots (KSRSAC) and the trees on every road (BBMP tree census),
  * the BBMP grievances: a ward that filed more flood or tree-fall complaints after a storm gets more simulated
    incidents in that storm, and wards that complain more over the years are more flood-prone.

Outputs, all with source = simulated_reports so they are easy to find and remove:
  <raw>/waterlogging_events/simulated_reports.csv
  <raw>/treefall_events/simulated_reports.csv
  <raw>/label_sources/simulated_label_sources.csv
  <processed>/simulated/  the hidden process (true incidents, coefficients) for checking what the models recover
`python -m stormrisk simulate --remove` deletes the three raw files. Never report numbers trained on them.
"""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.special import expit

from stormrisk import geo, log
from stormrisk.io.layers import read_layer

SOURCE = "simulated_reports"
FILE = "simulated_reports.csv"


def sim_files(cfg) -> list:
    return [cfg.raw("waterlogging_events") / FILE, cfg.raw("treefall_events") / FILE,
            cfg.raw("label_sources") / "simulated_label_sources.csv"]


def has_real_reports(cfg) -> bool:
    """Any report file in the event folders that this step did not write."""
    for layer in ("waterlogging_events", "treefall_events"):
        d = cfg.raw(layer)
        if d.exists() and any(p.is_file() and p.name != FILE and p.suffix.lower() in {".csv", ".xlsx", ".xls", ".kml",
                                                                                        ".kmz", ".geojson", ".gpkg"}
                              for p in d.iterdir()):
            return True
    return False


def _z(x) -> np.ndarray:
    x = np.asarray(x, float)
    m, s = np.nanmean(x), np.nanstd(x)
    return np.nan_to_num((x - m) / (s if s > 0 else 1.0))


def _intercept(score: np.ndarray, target: float) -> float:
    """a such that sum(sigmoid(score + a)) == target (bisection; the sum rises with a)."""
    lo, hi = -60.0, 60.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if expit(score + np.float32(mid)).sum(dtype=np.float64) > target:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def _ward_counts(cfg, storms: pd.DataFrame) -> pd.DataFrame | None:
    """Real flood / tree-fall complaints per ward and storm (None without complaints and wards)."""
    from stormrisk.labels.pipeline import ward_complaints
    try:
        wc = ward_complaints(cfg, storms)
    except Exception as e:  # complaints are an anchor, not a requirement
        log.warn(f"complaints could not be used ({e}); incidents follow the weather and terrain only")
        return None
    if wc is None or not wc.covered.any():
        log.warn("no BBMP complaints overlap the storms; incidents follow the weather and terrain only")
        return None
    return wc


def _ward_of_points(points: gpd.GeoDataFrame, wards: gpd.GeoDataFrame | None) -> np.ndarray:
    if wards is None or not len(wards):
        return np.full(len(points), None, dtype=object)
    j = gpd.sjoin(points[["geometry"]], wards[["ward_id", "geometry"]], predicate="within", how="left")
    j = j[~j.index.duplicated()]
    return j.reindex(points.index).ward_id.to_numpy()


def _anchor(wc: pd.DataFrame | None, col: str, ward_ids: np.ndarray, storm_ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """log1p(complaints in the ward during the storm) and the ward's long-run log1p rate, per row."""
    n = len(ward_ids)
    if wc is None:
        return np.zeros(n), np.zeros(n)
    cv = wc[wc.covered]
    per = cv.set_index(["ward_id", "storm_id"])[col]
    rate = cv.groupby("ward_id")[col].mean()
    key = pd.MultiIndex.from_arrays([pd.Series(ward_ids, dtype=object), pd.Series(storm_ids, dtype=object)])
    now = per.reindex(key).to_numpy(float)
    return np.log1p(np.nan_to_num(now)), np.log1p(rate.reindex(ward_ids).to_numpy(float))


def simulate_floods(cfg, storms: pd.DataFrame, wc, rng, rate: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    ss = pd.read_parquet(cfg.out("storms", "spot_storm.parquet", mkdir=False))
    hyd = pd.read_parquet(cfg.out("runoff", "spots_hydro.parquet", mkdir=False))
    spots = read_layer(cfg, "spots")
    spots["ward_id"] = _ward_of_points(spots, read_layer(cfg, "wards"))
    st = storms.set_index("storm_id")

    # how prone each spot is, from its terrain and its ward's complaint record (fixed across storms)
    h = hyd.set_index("spot_id").reindex(spots.spot_id)
    _, ward_rate = _anchor(wc, "n_flood", spots.ward_id.to_numpy(), np.full(len(spots), "", dtype=object))
    prone = (0.55 * _z(np.minimum(h.depression_depth_m.fillna(0), 3)) - 0.45 * _z(np.log1p(h.hand_m.fillna(5).clip(lower=0)))
             + 0.9 * h.underpass.fillna(0).astype(float).to_numpy() + 0.3 * _z(h.built_share_up.fillna(0))
             + 0.35 * _z(ward_rate) + rng.normal(0, 0.5, len(spots)))
    prone = pd.Series(prone, index=spots.spot_id.to_numpy())

    d = ss[ss.storm_id.isin(st.index)].reset_index(drop=True)
    ward = d.spot_id.map(spots.set_index("spot_id").ward_id).to_numpy(object)
    now, _ = _anchor(wc, "n_flood", ward, d.storm_id.to_numpy(object))
    score = (1.6 * _z(np.log1p(d.rain_max60_mm.fillna(0))) + 0.9 * _z(np.log1p(d.inflow_drain_peak60_m3.fillna(0)))
             + 0.5 * _z(np.log1p(d.inflow_local_peak60_m3.fillna(0))) + 0.3 * _z(np.log1p(d.rain_ante5d_mm.fillna(0)))
             + d.spot_id.map(prone).to_numpy() + 0.5 * now + rng.normal(0, 0.4, len(d)))
    a = _intercept(score, rate * len(d))
    p = expit(score + a)
    fl = rng.random(len(d)) < p
    truth = d.loc[fl, ["storm_id", "spot_id", "rain_max60_mm", "inflow_drain_peak60_m3"]].assign(p=p[fl])

    # what the simulated observers wrote down: most floods, a few false alarms near other spots
    sxy = spots.set_index("spot_id").geometry
    rows = []
    for r in truth.itertuples():
        if rng.random() > 0.85:
            continue
        s = st.loc[r.storm_id]
        t = s.start + (s.end - s.start) * rng.uniform(0.3, 0.9) + pd.Timedelta(minutes=float(rng.uniform(0, 40)))
        g = sxy[r.spot_id]
        rows.append((t, g.x + rng.normal(0, 30), g.y + rng.normal(0, 30), int(rng.integers(15, 60)), ""))
    wet = d[(d.rain_max60_mm > d.rain_max60_mm.quantile(0.75)) & ~fl]
    for r in wet.sample(frac=0.003, random_state=int(rng.integers(1 << 31))).itertuples():
        g = sxy[r.spot_id]
        rows.append((st.loc[r.storm_id].start + pd.Timedelta(hours=1), g.x + rng.normal(0, 60), g.y + rng.normal(0, 60),
                     10, "false alarm"))
    ev = pd.DataFrame(rows, columns=["t", "x", "y", "depth_cm", "kind"])
    lon, lat = geo.transform_xy(ev.x.to_numpy(), ev.y.to_numpy(), cfg.crs, "EPSG:4326")
    out = pd.DataFrame({"timestamp": ev.t.dt.strftime("%Y-%m-%d %H:%M"), "date": "", "lat": np.round(lat, 6),
                        "lon": np.round(lon, 6), "spot_id": "", "source": SOURCE, "depth_cm": ev.depth_cm,
                        "notes": "simulated"}).sort_values("timestamp")
    log.info(f"simulated floods: {len(truth):,} of {len(d):,} spot-storms ({len(truth) / max(len(d), 1):.1%}); "
             f"{len(out):,} reports written")
    return out, truth


def simulate_treefalls(cfg, storms: pd.DataFrame, wc, rng, per_storm: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    from stormrisk.features.segments import SegmentWeather, segment_static
    static = segment_static(cfg)
    pop = static[static.population].reset_index(drop=True)
    if not len(pop):
        log.warn("no road segments with trees: tree falls not simulated")
        return pd.DataFrame(), pd.DataFrame()
    sw = SegmentWeather(cfg)
    idx = np.array([sw.pos[s] for s in pop.seg_id], dtype=int)
    ward = pop.ward_id.to_numpy(object) if "ward_id" in pop else np.full(len(pop), None, dtype=object)
    _, ward_rate = _anchor(wc, "n_treefall", ward, np.full(len(pop), "", dtype=object))
    base = (0.7 * np.log1p(pop.n_big.fillna(0)) + 0.5 * np.log1p(pop.n_prone_big.fillna(0))
            + 0.25 * np.log1p(pop.n_trees.fillna(0)) + 1.0 * pop.share_poor.fillna(0)
            + 0.008 * pop.concrete_pct.fillna(0) + 0.03 * pop.canopy_max_m.fillna(0).clip(upper=30)
            + 0.3 * _z(ward_rate) + rng.normal(0, 0.4, len(pop))).to_numpy()
    sids, scores = [], []
    for s in storms.storm_id:
        wf = sw.features(idx, s)
        gust = wf.gust_max_kmh.to_numpy(float)
        gust = np.where(np.isnan(gust), np.nanmedian(gust) if np.isfinite(gust).any() else 30.0, gust)
        now, _ = _anchor(wc, "n_treefall", ward, np.full(len(pop), s, dtype=object))
        sc = (base + 0.09 * gust + 0.008 * wf.rain_total_mm.fillna(0).to_numpy()
              + 0.4 * (wf.rain_ante5d_mm.fillna(0).to_numpy() > 40) + 0.4 * now + rng.normal(0, 0.3, len(pop)))
        sids.append(s)
        scores.append(sc.astype(np.float32))
    S = np.stack(scores)  # storms x segments (float32 keeps a whole city in memory)
    a = _intercept(S, per_storm * len(sids))
    P = expit(S + np.float32(a))
    fell = rng.random(P.shape) < P
    seg = read_layer(cfg, "segments").set_index("seg_id").geometry
    st = storms.set_index("storm_id")
    rows, truth = [], []
    for k, j in zip(*np.nonzero(fell)):
        sid, seg_id = sids[k], pop.seg_id.iat[j]
        truth.append((sid, seg_id, float(P[k, j])))
        if rng.random() > 0.8:
            continue
        s = st.loc[sid]
        pt = seg[seg_id].interpolate(rng.uniform(0.1, 0.9), normalized=True)
        t = s.start + (s.end - s.start) * rng.uniform(0, 1) + pd.Timedelta(hours=float(rng.uniform(0, 3)))
        rows.append((t, pt.x + rng.normal(0, 5), pt.y + rng.normal(0, 5)))
    ev = pd.DataFrame(rows, columns=["t", "x", "y"])
    lon, lat = geo.transform_xy(ev.x.to_numpy(), ev.y.to_numpy(), cfg.crs, "EPSG:4326")
    out = pd.DataFrame({"timestamp": ev.t.dt.strftime("%Y-%m-%d %H:%M"), "date": "", "lat": np.round(lat, 6),
                        "lon": np.round(lon, 6), "source": SOURCE, "species": "", "girth_cm": "",
                        "notes": "simulated"}).sort_values("timestamp")
    truth = pd.DataFrame(truth, columns=["storm_id", "seg_id", "p"])
    per = truth.groupby("storm_id").size()
    log.info(f"simulated tree falls: {len(truth):,} over {len(sids)} storms (median {per.median():.0f} per storm, "
             f"worst {per.max():.0f}); {len(out):,} reports written")
    return out, truth


def _reprepare(cfg) -> None:
    """Re-read the report folders into the prepared layers (`prepare` ran before this step wrote or removed them)."""
    from stormrisk.rain.io import prepare_events, prepare_label_sources
    layers = {"waterlogging_events": "events_waterlogging", "treefall_events": "events_treefall"}
    for raw, layer in layers.items():
        if prepare_events(cfg, raw) is None:
            cfg.out("layers", f"{layer}.parquet", mkdir=False).unlink(missing_ok=True)
    if prepare_label_sources(cfg) is None:
        cfg.out("layers", "label_sources.parquet", mkdir=False).unlink(missing_ok=True)


def cli_simulate(cfg, args=None) -> None:
    files = sim_files(cfg)
    if getattr(args, "remove", False):
        for f in files:
            if f.exists():
                f.unlink()
                log.info(f"removed {f}")
        _reprepare(cfg)
        return
    if cfg.is_demo:
        log.warn("the demo city already has its own simulated reports; `simulate` is for real mode")
        return
    sp = cfg.out("storms", "storms.parquet", mkdir=False)
    if not sp.exists():
        raise FileNotFoundError("no storms yet: run  python -m stormrisk storms  first")
    if has_real_reports(cfg):
        log.warn("real report files are present in waterlogging_events/ or treefall_events/; adding simulated ones "
                 "on top would mix them. Remove the real files or skip this step.")
        return
    storms = pd.read_parquet(sp)
    rng = np.random.default_rng(int(getattr(args, "seed", 11) or 11))
    rate = float(getattr(args, "flood_rate", None) or cfg.get("simulate.flood_rate", 0.06))
    per_storm = float(getattr(args, "falls_per_storm", None) or cfg.get("simulate.falls_per_storm", 15))
    wc = _ward_counts(cfg, storms)

    wl, wl_truth = simulate_floods(cfg, storms, wc, rng, rate)
    tf, tf_truth = simulate_treefalls(cfg, storms, wc, rng, per_storm)
    for f in files:
        f.parent.mkdir(parents=True, exist_ok=True)
    wl.to_csv(files[0], index=False)
    if len(tf):
        tf.to_csv(files[1], index=False)
    lo, hi = storms.start.min().strftime("%Y-%m-%d"), storms.end.max().strftime("%Y-%m-%d")
    pd.DataFrame([[SOURCE, "both", lo, hi, 1.0, "SIMULATED incidents on the real city (stormrisk simulate)"]],
                 columns=["source", "applies_to", "start_date", "end_date", "negative_weight", "description"]) \
        .to_csv(files[2], index=False)

    d = cfg.out("simulated", "x").parent
    wl_truth.to_parquet(d / "floods_truth.parquet", index=False)
    if len(tf_truth):
        tf_truth.to_parquet(d / "treefalls_truth.parquet", index=False)
    (d / "simulation.json").write_text(json.dumps({
        "what": "simulated incident history on real geography and real weather",
        "flood_rate": rate, "falls_per_storm": per_storm, "seed": int(getattr(args, "seed", 11) or 11),
        "complaints_anchor": wc is not None, "storms": int(len(storms)), "period": [lo, hi],
        "n_floods": int(len(wl_truth)), "n_treefalls": int(len(tf_truth)),
        "n_flood_reports": int(len(wl)), "n_treefall_reports": int(len(tf)),
    }, indent=2))
    _reprepare(cfg)
    log.info(f"wrote {files[0].name} and {files[1].name} (source = {SOURCE}); next: python -m stormrisk labels")
