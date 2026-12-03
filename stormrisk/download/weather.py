"""Open-Meteo historical weather (ERA5 reanalysis, hourly) as a COARSE stop-gap for rain and gusts.

Use it to get the pipeline going while the KSNDMC 15-minute data request is pending. ERA5 cells are
~10-25 km, so it cannot see spot-level cloudbursts: never report final results trained on it alone.
Points: a ~0.1 degree lattice over the city, written as 'gauges' with ids OM_<lat>_<lon>.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from stormrisk import log
from stormrisk.download.common import get_json, raw_dir


def _points(b, step=0.1):
    lats = np.arange(b[1] + step / 2, b[3], step)
    lons = np.arange(b[0] + step / 2, b[2], step)
    return [(round(la, 3), round(lo, 3)) for la in lats for lo in lons]


def download_weather_history(cfg, start: str, end: str, force: bool = False) -> None:
    url = cfg.get("live.archive_url", "https://archive-api.open-meteo.com/v1/archive")
    pts = _points(cfg.bbox)
    ids = [f"OM_{la:.2f}_{lo:.2f}" for la, lo in pts]
    gdir, rdir = raw_dir(cfg, "gauges"), raw_dir(cfg, "rainfall")
    sdir, wdir = raw_dir(cfg, "wind_stations"), raw_dir(cfg, "wind")
    rain_out, wind_out = rdir / "openmeteo_era5_hourly.csv", wdir / "openmeteo_era5_gusts.csv"
    if rain_out.exists() and wind_out.exists() and not force:
        log.info("  have Open-Meteo history")
        return
    pd.DataFrame({"gauge_id": ids, "name": ids, "lat": [p[0] for p in pts], "lon": [p[1] for p in pts]}) \
        .to_csv(gdir / "openmeteo_points.csv", index=False)
    pd.DataFrame({"station_id": ids, "name": ids, "lat": [p[0] for p in pts], "lon": [p[1] for p in pts]}) \
        .to_csv(sdir / "openmeteo_points.csv", index=False)
    rain_rows, wind_rows = [], []
    years = range(pd.Timestamp(start).year, pd.Timestamp(end).year + 1)
    for y in years:
        s = max(pd.Timestamp(start), pd.Timestamp(y, 1, 1)).strftime("%Y-%m-%d")
        e = min(pd.Timestamp(end), pd.Timestamp(y, 12, 31)).strftime("%Y-%m-%d")
        for i in range(0, len(pts), 20):
            chunk = pts[i:i + 20]
            data = get_json(url, params={
                "latitude": ",".join(str(p[0]) for p in chunk), "longitude": ",".join(str(p[1]) for p in chunk),
                "start_date": s, "end_date": e, "hourly": "precipitation,wind_gusts_10m",
                "timezone": "Asia/Kolkata"})
            data = data if isinstance(data, list) else [data]
            for k, loc in enumerate(data):
                h = loc["hourly"]
                gid = ids[i + k]
                t = pd.to_datetime(h["time"])
                rain_rows.append(pd.DataFrame({"gauge_id": gid, "timestamp": t, "rain_mm": h["precipitation"]}))
                wind_rows.append(pd.DataFrame({"station_id": gid, "timestamp": t, "gust_kmh": h["wind_gusts_10m"]}))
        log.info(f"  Open-Meteo {y}: {len(pts)} points")
    r = pd.concat(rain_rows)
    r = r[r.rain_mm.fillna(0) > 0]
    r.to_csv(rain_out, index=False, date_format="%Y-%m-%d %H:%M")
    pd.concat(wind_rows).dropna().to_csv(wind_out, index=False, date_format="%Y-%m-%d %H:%M")
    log.info(f"saved {rain_out} and {wind_out}. Coarse data: replace with KSNDMC gauges when they arrive.")
