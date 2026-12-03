"""Correct storm rain amounts with IMD's gauge-based daily gridded rainfall.

IMD publishes daily rainfall on a 0.25-degree grid built from 6,995 rain gauges (Pai et al. 2014, MAUSAM 65:1-18;
files ind<year>_rfp25.nc from https://imdpune.gov.in/cmpg/Griddata/Rainfall_25_NetCDF.html). The value for date D is the
rain of the 24 hours ending 08:30 IST on D.

Hourly reanalysis rain (Open-Meteo / ERA5) has a usable timing but smooths heavy days. So for every rain series and
every IMD day we keep the series' own 15-minute pattern inside the 24 hours ending 08:30 IST and scale it so the
day's total equals IMD's value at that point:

    factor = IMD_day / series_day   (only when series_day >= rain.imd_min_series_mm; capped at rain.imd_max_factor)

Days the series shows dry but IMD shows rain are left alone, because nothing says when that rain fell; they are counted
in the log. Days after the last IMD file stay as they are.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from stormrisk import log

DAY_END = pd.Timedelta(hours=8, minutes=30)  # IMD's rain day ends at 08:30 IST


def imd_files(folder: Path) -> list[Path]:
    return sorted(Path(folder).glob("ind*_rfp25.nc")) if Path(folder).exists() else []


def read_imd_points(files: list[Path], ids, lat, lon) -> pd.DataFrame:
    """IMD daily rainfall at each point (bilinear between the 0.25-degree cells): gauge_id, date, imd_mm."""
    from scipy.interpolate import RegularGridInterpolator
    from scipy.io import netcdf_file

    ids, lat, lon = list(ids), np.asarray(lat, float), np.asarray(lon, float)
    out = []
    for f in files:
        nc = netcdf_file(f, "r", mmap=False)
        try:
            la = nc.variables["LATITUDE"][:].copy().astype(float)
            lo = nc.variables["LONGITUDE"][:].copy().astype(float)
            days = pd.Timestamp("1900-12-31") + pd.to_timedelta(nc.variables["TIME"][:].copy().astype(float), unit="D")
            ia = np.where((la >= lat.min() - 0.5) & (la <= lat.max() + 0.5))[0]
            io = np.where((lo >= lon.min() - 0.5) & (lo <= lon.max() + 0.5))[0]
            r = nc.variables["RAINFALL"][:, ia, :][:, :, io].astype(float)
        finally:
            nc.close()
        r[r < -900] = np.nan  # IMD missing value -999
        pts = np.c_[lat, lon]
        for k, day in enumerate(days):
            field = r[k]
            v = RegularGridInterpolator((la[ia], lo[io]), field, method="linear", bounds_error=False)(pts)
            if np.isnan(v).any():  # a missing cell next to the point: fall back to the nearest cell
                v = np.where(np.isnan(v), RegularGridInterpolator((la[ia], lo[io]), field, method="nearest",
                                                                  bounds_error=False)(pts), v)
            out.append(pd.DataFrame({"gauge_id": ids, "date": day.normalize(), "imd_mm": v}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["gauge_id", "date", "imd_mm"])


def imd_day(ts: pd.Series) -> pd.Series:
    """IMD date of a 15-minute slot (a slot stamped s holds the rain of (s - 15 min, s])."""
    return (ts - DAY_END - pd.Timedelta(microseconds=1)).dt.normalize() + pd.Timedelta(days=1)


def rescale_to_imd(rain: pd.DataFrame, imd: pd.DataFrame, min_series_mm: float = 1.0,
                   max_factor: float = 10.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Scale each series' rain inside each IMD day to IMD's total. Returns (rain, per-day log)."""
    r = rain.copy()
    r["date"] = imd_day(r.timestamp)
    day = r.groupby(["gauge_id", "date"], as_index=False).rain_mm.sum().rename(columns={"rain_mm": "series_mm"})
    first, last = imd.date.min(), imd.date.max()
    covered = pd.MultiIndex.from_product([sorted(r.gauge_id.unique()), pd.date_range(first, last)], names=["gauge_id", "date"])
    lg = imd.merge(day, on=["gauge_id", "date"], how="outer")
    lg = lg[lg.set_index(["gauge_id", "date"]).index.isin(covered)]
    lg["series_mm"] = lg.series_mm.fillna(0.0)
    ok = lg.imd_mm.notna() & (lg.series_mm >= min_series_mm)
    lg["factor"] = np.where(ok, np.minimum(lg.imd_mm / lg.series_mm.where(ok, 1.0), max_factor), 1.0)
    lg["applied"] = ok
    lg["unplaced_mm"] = np.where(lg.imd_mm.notna() & ~ok, np.maximum(lg.imd_mm.fillna(0) - lg.series_mm, 0.0), 0.0)
    r = r.merge(lg[["gauge_id", "date", "factor"]], on=["gauge_id", "date"], how="left")
    r["rain_mm"] = r.rain_mm * r.factor.fillna(1.0)
    r = r[r.rain_mm > 0][["gauge_id", "timestamp", "rain_mm"]].reset_index(drop=True)
    return r, lg.sort_values(["gauge_id", "date"]).reset_index(drop=True)


def correct_rain(cfg, rain: pd.DataFrame, gauges) -> tuple[pd.DataFrame, dict | None]:
    """Apply the IMD correction if IMD files are present and rain.imd_correction is on."""
    if not bool(cfg.get("rain.imd_correction", True)):
        return rain, None
    files = imd_files(cfg.raw("imd_rainfall"))
    if not files:
        return rain, None
    g = gauges.to_crs("EPSG:4326")
    g = g[g.gauge_id.isin(rain.gauge_id.unique())]
    imd = read_imd_points(files, g.gauge_id, g.geometry.y, g.geometry.x)
    before = rain.copy()
    rain, lg = rescale_to_imd(rain, imd, float(cfg.get("rain.imd_min_series_mm", 1.0)),
                              float(cfg.get("rain.imd_max_factor", 10.0)))
    lg.to_parquet(cfg.out("layers", "rain_imd_scaling.parquet"), index=False)
    first, last = imd.date.min(), imd.date.max()
    span = lambda d: d[(imd_day(d.timestamp) >= first) & (imd_day(d.timestamp) <= last)]  # noqa: E731
    n_g = max(rain.gauge_id.nunique(), 1)
    info = {"source": "IMD 0.25-degree daily gridded rainfall", "files": [f.name for f in files],
            "first_day": f"{first:%Y-%m-%d}", "last_day": f"{last:%Y-%m-%d}",
            "days_scaled": int(lg.applied.sum()), "median_factor": float(lg.loc[lg.applied, "factor"].median()),
            "series_mm_per_point": float(span(before).rain_mm.sum() / n_g),
            "corrected_mm_per_point": float(span(rain).rain_mm.sum() / n_g),
            "imd_mm_per_point": float(imd.imd_mm.sum() / n_g),
            "unplaced_imd_mm_per_point": float(lg.unplaced_mm.sum() / n_g)}
    log.info(f"rainfall corrected to IMD daily totals ({info['first_day']} to {info['last_day']}, {len(files)} files): "
             f"{info['days_scaled']:,} gauge-days scaled (median factor {info['median_factor']:.2f}); "
             f"{info['series_mm_per_point']:.0f} -> {info['corrected_mm_per_point']:.0f} mm per point "
             f"(IMD {info['imd_mm_per_point']:.0f}); {info['unplaced_imd_mm_per_point']:.0f} mm per point of IMD rain "
             f"fell on days the series shows dry and is not added; later days unchanged")
    return rain, info
