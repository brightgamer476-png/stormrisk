"""Step `storms`: detect storms; rain at every spot's gauge; water reaching every spot; wind per station."""
from __future__ import annotations

import numpy as np
import pandas as pd

from stormrisk import geo, log
from stormrisk.hydro.network import RoutingModel
from stormrisk.io.layers import read_layer
from stormrisk.rain.storms import RainMatrix, detect_storms, gauge_features, rain_block

RAIN_FEATS = ["rain_total_mm", "rain_max15_mm", "rain_max30_mm", "rain_max60_mm", "rain_ante24_mm",
              "rain_ante5d_mm", "storm_hours"]


def load_rain(cfg):
    rain = read_layer(cfg, "rain_15min")
    if rain is None or not len(rain):
        raise FileNotFoundError("no prepared rainfall: put files in rainfall/ and gauges/, then run prepare")
    avail = read_layer(cfg, "rain_availability")
    gauges = read_layer(cfg, "gauges")
    with_data = gauges[gauges.gauge_id.isin(rain.gauge_id.unique())].reset_index(drop=True)
    rm = RainMatrix(rain, avail, with_data.gauge_id.tolist())
    return rm, with_data, gauges


def nearest_order(points_xy: np.ndarray, gauges_xy: np.ndarray, k: int):
    """Distances and indices of the k nearest gauges, always as (n, k) arrays."""
    k = min(k, len(gauges_xy))
    d, i = geo.nearest(points_xy, gauges_xy, k=k)
    if k == 1:
        d, i = d[:, None], i[:, None]
    return d, i


def point_rain_features(gf: pd.DataFrame, storms: pd.DataFrame, points_xy: np.ndarray, gauges: pd.DataFrame,
                        method: str = "nearest", k: int = 3) -> pd.DataFrame:
    """Rain features at points (spots or segments) for every storm, from the nearest reporting gauge(s)."""
    gxy = geo.xy(gauges)
    kk = min(len(gauges), max(k, 6))
    d, idx = nearest_order(points_xy, gxy, kk)
    gid = gauges.gauge_id.to_numpy()
    out = []
    feats = gf.set_index(["storm_id", "gauge_id"])[RAIN_FEATS]
    for s in storms.storm_id:
        F = feats.loc[s].reindex(gid).to_numpy(float)  # gauges x feats
        ok = ~np.isnan(F[:, 0])
        vals = np.full((len(points_xy), len(RAIN_FEATS)), np.nan)
        used = np.full(len(points_xy), -1)
        dist = np.full(len(points_xy), np.nan)
        if method == "idw":
            w = np.where(ok[idx], 1.0 / np.maximum(d, 50.0) ** 2, 0.0)
            w = w[:, :k]
            sw = w.sum(axis=1, keepdims=True)
            sw[sw == 0] = np.nan
            vals = np.einsum("pk,pkf->pf", w / sw, np.nan_to_num(F[idx[:, :k]]))
            used = idx[:, 0]
            dist = d[:, 0]
        else:
            first = np.argmax(ok[idx], axis=1)
            has = ok[idx].any(axis=1)
            pick = idx[np.arange(len(idx)), first]
            vals[has] = F[pick[has]]
            used[has] = pick[has]
            dist[has] = d[np.arange(len(idx)), first][has]
        df = pd.DataFrame(vals, columns=RAIN_FEATS)
        df["gauge_used"] = np.where(used >= 0, gid[np.maximum(used, 0)], None)
        df["gauge_dist_m"] = dist
        df.insert(0, "storm_id", s)
        out.append(df)
    return pd.concat(out, ignore_index=True)


def spot_inflow_features(cfg, rm: RainMatrix, storms: pd.DataFrame, gf: pd.DataFrame) -> pd.DataFrame:
    rmod = RoutingModel(cfg.out("runoff", "x", mkdir=False).parent)
    gauges_all = read_layer(cfg, "gauges")
    order = rmod.gauge_ids
    if order == ["uniform"]:
        gxy = None
    else:
        gpos = gauges_all.set_index("gauge_id").reindex(order)
        gxy = np.c_[gpos.geometry.x.to_numpy(), gpos.geometry.y.to_numpy()]
    rows = []
    ante = gf.pivot(index="storm_id", columns="gauge_id", values="rain_ante5d_mm")
    use_amc = bool(cfg.get("runoff.use_amc", True))
    for s in storms.itertuples():
        if order == ["uniform"]:
            block = np.nanmean(rain_block(rm, s.s0, s.s1, rm.gauge_ids), axis=0, keepdims=True)
            a5 = np.array([np.nanmean(ante.loc[s.storm_id].to_numpy(float))])
        else:
            block = rain_block(rm, s.s0, s.s1, order, gxy)
            a5 = ante.loc[s.storm_id].reindex(order).to_numpy(float)
            if np.isnan(a5).any():
                a5 = np.where(np.isnan(a5), np.nanmean(a5) if np.isfinite(a5).any() else 0.0, a5)
        out = {"storm_id": s.storm_id, "spot_id": rmod.spots.spot_id.to_numpy()}
        for system in ("local", "drain"):
            q = rmod.storm_inflow(block, a5, system, use_amc)  # spots x T (m3 per 15 min)
            out[f"inflow_{system}_m3"] = q.sum(axis=1)
            if q.shape[1] >= 4:
                c = np.cumsum(np.c_[np.zeros(len(q)), q], axis=1)
                out[f"inflow_{system}_peak60_m3"] = (c[:, 4:] - c[:, :-4]).max(axis=1)
            else:
                out[f"inflow_{system}_peak60_m3"] = q.sum(axis=1)
        rows.append(pd.DataFrame(out))
    return pd.concat(rows, ignore_index=True)


def wind_features(cfg, storms: pd.DataFrame) -> pd.DataFrame | None:
    w = read_layer(cfg, "wind")
    if w is None or not len(w):
        return None
    rows = []
    for s in storms.itertuples():
        a, b = s.start - pd.Timedelta(hours=1), s.end + pd.Timedelta(hours=1)
        sel = w[(w.timestamp >= a) & (w.timestamp <= b)]
        if not len(sel):
            continue
        g = sel.groupby("station_id")["gust_kmh"].max().reset_index()
        g["storm_id"] = s.storm_id
        rows.append(g.rename(columns={"gust_kmh": "gust_max_kmh"}))
    return pd.concat(rows, ignore_index=True) if rows else None


def cli_storms(cfg, args=None) -> None:
    from stormrisk.hydro.pipeline import check_runoff_fresh
    check_runoff_fresh(cfg)
    rm, gauges, _ = load_rain(cfg)
    storms = detect_storms(rm, float(cfg.get("rain.inter_event_hours", 3)), float(cfg.get("rain.min_event_mm", 10)),
                           float(cfg.get("rain.wet_mm_per_15min", 1.0)))
    if not len(storms):
        log.warn("no storms detected (check rain.min_event_mm and the rainfall files)")
        return
    d = cfg.out("storms", "x").parent
    gf = gauge_features(rm, storms)
    storms.to_parquet(d / "storms.parquet", index=False)
    gf.to_parquet(d / "rain_by_gauge.parquet", index=False)
    log.info(f"storms: {len(storms)} over {storms.season.nunique()} seasons "
             f"({storms.groupby('season').size().to_dict()}); {int((storms.max_60min_mm >= 50).sum())} reached "
             f"50 mm in an hour at some gauge")

    spots = read_layer(cfg, "spots")
    method = str(cfg.get("rain.gauge_method", "nearest"))
    sr = point_rain_features(gf, storms, geo.xy(spots), gauges, method, int(cfg.get("rain.idw_k", 3)))
    sr["spot_id"] = np.tile(spots.spot_id.to_numpy(), len(storms))
    with log.Timer("water reaching every spot in every storm"):
        inflow = spot_inflow_features(cfg, rm, storms, gf)
    ss = sr.merge(inflow, on=["storm_id", "spot_id"], how="left")
    ss = ss.merge(storms[["storm_id", "season", "month", "start"]], on="storm_id")
    ss.to_parquet(d / "spot_storm.parquet", index=False)
    wf = wind_features(cfg, storms)
    if wf is not None:
        wf.to_parquet(d / "wind_by_station.parquet", index=False)
        log.info(f"wind: gusts for {wf.storm_id.nunique()} storms, max {wf.gust_max_kmh.max():.0f} km/h")
    log.info(f"spot x storm table: {len(ss):,} rows")
