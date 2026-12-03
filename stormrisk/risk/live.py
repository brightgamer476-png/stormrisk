"""Live mode: Open-Meteo forecast (free, no key) at every gauge and wind station -> risk now, +1, +3, +6 h.

Forecast rain is coarse (model grid ~10-25 km, hourly). It is used exactly like gauge rain: the features of
the window [now - 3 h, now + horizon]. If you receive live KSNDMC gauge data, put it in
data/raw/rainfall_live/ (same format as rainfall/) and it replaces the forecast for the hours it covers.
"""
from __future__ import annotations

import json
from datetime import datetime

import numpy as np
import pandas as pd

from stormrisk import geo, log
from stormrisk.download.common import get_json
from stormrisk.io.layers import read_layer
from stormrisk.models.scenario_inputs import window_stats
from stormrisk.risk.scenario import RiskEngine

SLOT = pd.Timedelta(minutes=15)


def fetch_forecast(cfg, lats, lons, tries: int = 3, timeout: int = 60) -> list[dict]:
    url = cfg.get("live.forecast_url", "https://api.open-meteo.com/v1/forecast")
    out = []
    for i in range(0, len(lats), 50):
        data = get_json(url, params={
            "latitude": ",".join(f"{v:.4f}" for v in lats[i:i + 50]),
            "longitude": ",".join(f"{v:.4f}" for v in lons[i:i + 50]),
            "hourly": "precipitation,wind_gusts_10m", "past_days": int(cfg.get("live.past_days", 6)),
            "forecast_days": int(cfg.get("live.forecast_days", 2)), "timezone": "Asia/Kolkata"}, tries=tries, timeout=timeout)
        out.extend(data if isinstance(data, list) else [data])
    return out


def hourly_to_15min(times: pd.DatetimeIndex, values: np.ndarray) -> pd.Series:
    """Hourly sums ending at each time -> four equal 15-minute slots before it."""
    v = np.nan_to_num(np.asarray(values, float)) / 4.0
    idx = np.concatenate([times - SLOT * k for k in (4, 3, 2, 1)])
    s = pd.Series(np.tile(v, 4), index=idx).sort_index()
    return s.groupby(level=0).sum()


def risk_from_series(eng: RiskEngine, rain15: pd.DataFrame, gust_h: pd.DataFrame, now: pd.Timestamp,
                     horizons=(0, 1, 3, 6)) -> dict:
    """rain15: 15-min rain, index = time, columns = gauge ids. gust_h: hourly gusts, columns = station ids."""
    cfg = eng.cfg
    order = eng.rmod.gauge_ids
    month = int(now.month)
    seg = eng.segments
    mid = seg.geometry.interpolate(0.5, normalized=True)
    mxy = np.c_[mid.x, mid.y]
    gl = read_layer(cfg, "gauges")
    gl = gl[gl.gauge_id.isin(rain15.columns)].reset_index(drop=True)
    _, seg_g = geo.nearest(mxy, geo.xy(gl))
    st = read_layer(cfg, "wind_stations")
    if st is not None and len(st) and set(st.station_id) & set(gust_h.columns):
        st = st[st.station_id.isin(gust_h.columns)].reset_index(drop=True)
        st_ids = st.station_id.to_numpy()
        _, seg_s = geo.nearest(mxy, geo.xy(st))
    else:
        st_ids, seg_s = np.array(list(gust_h.columns)), np.zeros(len(seg), int)
    # static rows of the engine are in segment order
    pos = pd.Series(np.arange(len(seg)), index=seg.seg_id)
    srow = pos.loc[eng.static.seg_id].to_numpy() if eng.static is not None else np.arange(len(seg))
    out = {}
    for h in horizons:
        a, b = now - pd.Timedelta(hours=3), now + pd.Timedelta(hours=h)
        win = rain15[(rain15.index >= a) & (rain15.index < b)]
        stats = pd.DataFrame({g: window_stats(win[g].to_numpy()) for g in rain15.columns}).T
        stats["rain_ante24_mm"] = rain15[(rain15.index >= a - pd.Timedelta(hours=24)) & (rain15.index < a)].sum()
        stats["rain_ante5d_mm"] = rain15[(rain15.index >= a - pd.Timedelta(days=5)) & (rain15.index < a)].sum()
        if order == ["uniform"]:
            block = win.mean(axis=1).to_numpy()[None, :]
            ante5 = np.array([stats.rain_ante5d_mm.mean()])
        else:
            block = np.vstack([win[g].to_numpy() if g in win else win.mean(axis=1).to_numpy() for g in order])
            ante5 = np.array([stats.rain_ante5d_mm.get(g, stats.rain_ante5d_mm.mean()) for g in order])
        if block.shape[1] == 0:
            continue
        sp = eng.spot_risk_gauges(block, stats, ante5, month)
        gw = gust_h[(gust_h.index >= a) & (gust_h.index <= b)].max()
        g_seg = gw.reindex(st_ids).to_numpy(float)[seg_s][srow]
        gid = gl.gauge_id.to_numpy()[seg_g][srow]
        sg = eng.segment_risk(g_seg, stats.loc[gid, "rain_total_mm"].to_numpy(), stats.loc[gid, "rain_max60_mm"].to_numpy(),
                              stats.loc[gid, "rain_ante24_mm"].to_numpy(), stats.loc[gid, "rain_ante5d_mm"].to_numpy(), month)
        out[h] = {"spots": sp, "segments": eng.combine(sp, sg),
                  "rain_window_mm_max": float(stats.rain_total_mm.max()), "gust_max_kmh": float(np.nanmax(gw)) if len(gw) else 0.0}
    return out


def live_risk(cfg, tries: int = 3, timeout: int = 60, eng: RiskEngine | None = None) -> dict:
    eng = eng or RiskEngine(cfg)
    gl = read_layer(cfg, "gauges").to_crs(4326)
    st = read_layer(cfg, "wind_stations")
    st = st.to_crs(4326) if st is not None and len(st) else gl.rename(columns={"gauge_id": "station_id"})
    pts = list(zip(gl.geometry.y, gl.geometry.x)) + list(zip(st.geometry.y, st.geometry.x))
    data = fetch_forecast(cfg, [p[0] for p in pts], [p[1] for p in pts], tries=tries, timeout=timeout)
    rain, gust = {}, {}
    for k, loc in enumerate(data):
        h = loc["hourly"]
        t = pd.to_datetime(h["time"])
        if k < len(gl):
            rain[gl.gauge_id.iloc[k]] = hourly_to_15min(t, h["precipitation"])
        else:
            gust[st.station_id.iloc[k - len(gl)]] = pd.Series(h["wind_gusts_10m"], index=t, dtype=float)
    rain15 = pd.DataFrame(rain).fillna(0.0)
    gust_h = pd.DataFrame(gust)
    now = pd.Timestamp(datetime.now()).floor("15min")
    res = risk_from_series(eng, rain15, gust_h, now, tuple(cfg.get("risk.horizons_h", [0, 1, 3, 6])))
    save_live(cfg, res, now, "Open-Meteo forecast")
    return res


def save_live(cfg, res: dict, now, source: str) -> None:
    d = cfg.out("live", "x").parent
    summ = {"generated_at": datetime.now().isoformat(timespec="seconds"), "now": str(now), "source": source,
            "horizons": {}}
    for h, r in res.items():
        r["spots"].to_parquet(d / f"spots_h{h}.parquet", index=False)
        r["segments"].to_parquet(d / f"segments_h{h}.parquet", index=False)
        s = r["segments"]
        summ["horizons"][str(h)] = {"expected_flooded_spots": float(r["spots"].p_water.fillna(0).sum()),
                                    "expected_tree_falls": float(s.p_tree.sum()),
                                    "segments_blocked_50": int((s.p_blocked >= 0.5).sum()),
                                    "max_rain_mm": r["rain_window_mm_max"], "max_gust_kmh": r["gust_max_kmh"]}
    (d / "latest.json").write_text(json.dumps(summ, indent=1), encoding="utf-8")


def cli_live(cfg, args=None) -> None:
    try:
        res = live_risk(cfg)
    except Exception as e:
        log.warn(f"live forecast failed ({e}). Check the internet connection; the rest of the app still works.")
        return
    for h, r in res.items():
        log.info(f"+{h} h: expected flooded spots {r['spots'].p_water.fillna(0).sum():.1f}, expected tree falls "
                 f"{r['segments'].p_tree.sum():.1f}, max window rain {r['rain_window_mm_max']:.0f} mm, "
                 f"max gust {r['gust_max_kmh']:.0f} km/h")
