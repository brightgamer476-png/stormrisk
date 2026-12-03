"""Read time-series data: rainfall, wind gusts, waterlogging / tree-fall reports, label coverage, complaints.

Writes data/processed/<mode>/layers/{rain_15min, wind, events_waterlogging, events_treefall,
label_sources, complaints}.parquet. Called by `prepare` (after the static layers).
"""
from __future__ import annotations

import difflib
import json

import geopandas as gpd
import numpy as np
import pandas as pd

from stormrisk import log
from stormrisk.io.layers import _write, read_layer
from stormrisk.io.readers import (list_files, match_columns, norm, parse_datetime, read_table, standardise,
                                  table_to_gdf, to_number)

TABLE_EXT = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".parquet"}


def _tables(folder):
    out = []
    for f in list_files(folder, TABLE_EXT):
        try:
            df = pd.read_parquet(f) if f.suffix.lower() == ".parquet" else read_table(f)
        except Exception as e:
            log.warn(f"could not read {f.name}: {e}")
            continue
        df["source_file"] = f.name
        out.append(df)
    return out


def _combine_date_time(df: pd.DataFrame, ts_col: str) -> pd.Series:
    """Some files split date and time into two columns."""
    s = df[ts_col].astype(str)
    tcols = [c for c in df.columns if norm(c) in ("time", "hhmm", "timehrs", "hour") and c != ts_col]
    if tcols and s.str.len().median() <= 10:
        s = s + " " + df[tcols[0]].astype(str)
    return s


# ---------------------------------------------------------------------------
# rainfall
# ---------------------------------------------------------------------------
def _to_long(df: pd.DataFrame, al: dict, dayfirst: bool) -> pd.DataFrame:
    m = match_columns(df.columns, al["rainfall"])
    if {"gauge_id", "timestamp", "rain_mm"} <= set(m):
        out = pd.DataFrame({"gauge_raw": df[m["gauge_id"]].astype(str).str.strip(),
                            "timestamp": parse_datetime(_combine_date_time(df, m["timestamp"]), dayfirst),
                            "value": to_number(df[m["rain_mm"]])})
        return out
    # wide: one time column + one numeric column per gauge
    tcol = m.get("timestamp", df.columns[0])
    ts = parse_datetime(_combine_date_time(df, tcol), dayfirst)
    skip = {tcol, "source_file"} | {c for c in df.columns if norm(c) in ("time", "date", "hhmm", "day", "month", "year")}
    frames = []
    for c in df.columns:
        if c in skip:
            continue
        v = to_number(df[c])
        if v.notna().mean() < 0.2:
            continue
        frames.append(pd.DataFrame({"gauge_raw": str(c).strip(), "timestamp": ts, "value": v}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["gauge_raw", "timestamp", "value"])


def _decumulate(g: pd.DataFrame, day_start_h: float, mode: str) -> tuple[pd.DataFrame, bool]:
    """Convert 'rain since 08:30' series to rain per interval if needed."""
    g = g.sort_values("timestamp")
    metday = (g.timestamp - pd.Timedelta(hours=day_start_h)).dt.normalize()
    d = g.groupby(metday)["value"].diff()
    nz = d[(d.abs() > 1e-6)]
    frac_dec = float((nz < 0).mean()) if len(nz) else 1.0
    is_cum = (mode == "true") or (mode == "auto" and len(nz) >= 5 and frac_dec < 0.02)
    if is_cum:
        first = g.groupby(metday)["value"].transform("first")
        inc = d.fillna(first).clip(lower=0)
        g = g.assign(value=inc.to_numpy())
    return g, is_cum


def _to_15min(g: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    step = g.timestamp.sort_values().diff().dt.total_seconds().div(60).median()
    step = int(round(step)) if pd.notna(step) and step > 0 else 15
    g = g[g.value > 0]
    if step >= 30:  # coarser than 15 min: spread evenly over the 15-minute slots it covers
        k = max(1, step // 15)
        parts = [g.assign(timestamp=g.timestamp - pd.Timedelta(minutes=15 * i), value=g.value / k) for i in range(k)]
        g = pd.concat(parts)
    g = g.assign(timestamp=g.timestamp.dt.floor("15min"))
    return g.groupby("timestamp", as_index=False)["value"].sum(), step


def _match_gauges(raw_ids: list[str], gauges: gpd.GeoDataFrame) -> dict[str, str]:
    by_key = dict(zip(gauges["key"], gauges["gauge_id"]))
    by_name = dict(zip(gauges["name_key"], gauges["gauge_id"]))
    out = {}
    for r in raw_ids:
        k = norm(r)
        hit = by_key.get(k) or by_name.get(k)
        if hit is None:
            close = difflib.get_close_matches(k, list(by_key) + list(by_name), n=1, cutoff=0.88)
            if close:
                hit = by_key.get(close[0]) or by_name.get(close[0])
        if hit:
            out[r] = hit
    return out


def prepare_rainfall(cfg):
    al = cfg.aliases()
    gauges = read_layer(cfg, "gauges")
    frames = _tables(cfg.raw("rainfall"))
    if not frames:
        log.warn("no rainfall files in rainfall/ (needed for storms)")
        return None
    dayfirst = bool(cfg.get("rain.dayfirst", True))
    long = pd.concat([_to_long(f, al, dayfirst) for f in frames], ignore_index=True)
    long = long.dropna(subset=["timestamp", "value"])
    if gauges is None or not len(gauges):
        log.warn("rainfall found but no gauge locations (gauges/): cannot place the series on the map")
        return None
    mapping = _match_gauges(sorted(long.gauge_raw.unique()), gauges)
    unmatched = sorted(set(long.gauge_raw) - set(mapping))
    if unmatched:
        log.warn(f"{len(unmatched)} rainfall series have no gauge location: {unmatched[:8]}"
                 f"{' ...' if len(unmatched) > 8 else ''} (add them to gauges/)")
    long = long[long.gauge_raw.isin(mapping)]
    long["gauge_id"] = long.gauge_raw.map(mapping)
    mode = str(cfg.get("rain.cumulative", "auto")).lower()
    out, avail = [], []
    n_cum = 0
    for gid, g in long.groupby("gauge_id"):
        g, cum = _decumulate(g[["timestamp", "value"]], float(cfg.get("rain.day_start_hour", 8.5)), mode)
        n_cum += int(cum)
        first, last = g.timestamp.min(), g.timestamp.max()
        g15, step = _to_15min(g)
        g15["gauge_id"] = gid
        out.append(g15)
        avail.append({"gauge_id": gid, "first": first, "last": last, "native_step_min": step, "cumulative_input": cum,
                      "total_mm": float(g15.value.sum())})
    rain = pd.concat(out, ignore_index=True).rename(columns={"value": "rain_mm"})
    rain = rain.groupby(["gauge_id", "timestamp"], as_index=False)["rain_mm"].sum()
    # daily totals corrected to IMD's gauge-based gridded rainfall where data/raw/imd_rainfall/ has it
    from stormrisk.rain.imd import correct_rain
    rain, imd_info = correct_rain(cfg, rain, gauges)
    imd_json = cfg.out("layers", "rain_imd.json")
    if imd_info:
        imd_json.write_text(json.dumps(imd_info, indent=1), encoding="utf-8")
    elif imd_json.exists():
        imd_json.unlink()  # rebuilt without IMD: do not leave a stale note behind
    av = pd.DataFrame(avail)
    _write(rain[["gauge_id", "timestamp", "rain_mm"]], cfg.out("layers", "rain_15min.parquet"))
    _write(av, cfg.out("layers", "rain_availability.parquet"))
    coarse = av.native_step_min.ge(60).sum()
    log.info(f"rainfall: {len(av)} gauges with data, {rain.timestamp.min():%Y-%m-%d} to {rain.timestamp.max():%Y-%m-%d}, "
             f"{n_cum} cumulative series converted, {coarse} hourly-or-coarser series spread to 15 min")
    return rain


# ---------------------------------------------------------------------------
# wind
# ---------------------------------------------------------------------------
def prepare_wind(cfg):
    al = cfg.aliases()
    stations = read_layer(cfg, "wind_stations")
    frames = _tables(cfg.raw("wind"))
    if not frames:
        return None
    dayfirst = bool(cfg.get("rain.dayfirst", True))
    rows = []
    for df in frames:
        m = match_columns(df.columns, al["wind"])
        if "timestamp" not in m or ("gust_kmh" not in m and "gust_ms" not in m):
            log.warn(f"{df.source_file.iloc[0]}: need station_id, timestamp and gust_kmh (or gust_ms) columns")
            continue
        g = to_number(df[m["gust_kmh"]]) if "gust_kmh" in m else to_number(df[m["gust_ms"]]) * 3.6
        sid = df[m["station_id"]].astype(str).str.strip() if "station_id" in m else "station"
        rows.append(pd.DataFrame({"station_raw": sid, "timestamp": parse_datetime(_combine_date_time(df, m["timestamp"]), dayfirst),
                                  "gust_kmh": g}))
    if not rows:
        return None
    w = pd.concat(rows, ignore_index=True).dropna()
    if stations is None or not len(stations):
        log.warn("wind series found but no wind_stations/ locations")
        return None
    st = stations.rename(columns={"station_id": "gauge_id"})
    mapping = _match_gauges(sorted(w.station_raw.unique()), st)
    w = w[w.station_raw.isin(mapping)]
    w["station_id"] = w.station_raw.map(mapping)
    w = w[(w.gust_kmh >= 0) & (w.gust_kmh < 250)]
    _write(w[["station_id", "timestamp", "gust_kmh"]], cfg.out("layers", "wind.parquet"))
    log.info(f"wind: {w.station_id.nunique()} stations, {len(w):,} readings")
    return w


# ---------------------------------------------------------------------------
# events and label coverage
# ---------------------------------------------------------------------------
def prepare_events(cfg, layer: str):
    al = cfg.aliases()
    frames = _tables(cfg.raw(layer))
    if not frames:
        return None
    dayfirst = bool(cfg.get("rain.dayfirst", True))
    out = []
    for df in frames:
        df = standardise(df, al["events"])
        ts = parse_datetime(df["timestamp"], dayfirst) if "timestamp" in df else pd.Series(pd.NaT, index=df.index)
        dt = parse_datetime(df["date"], dayfirst) if "date" in df else pd.Series(pd.NaT, index=df.index)
        df["date_only"] = ts.isna() & dt.notna()
        df["time"] = ts.fillna(dt.dt.normalize())
        df["source"] = df["source"].astype(str).str.strip().str.lower() if "source" in df else \
            df["source_file"].str.replace(r"\.[a-z]+$", "", regex=True).str.lower()
        g = table_to_gdf(df, al["common"])
        if not isinstance(g, gpd.GeoDataFrame):
            g = gpd.GeoDataFrame(df, geometry=[None] * len(df), crs="EPSG:4326")
        out.append(g)
    ev = gpd.GeoDataFrame(pd.concat(out, ignore_index=True), geometry="geometry", crs="EPSG:4326").to_crs(cfg.crs)
    ev = ev[ev.time.notna()].copy()
    keep = [c for c in ("time", "date_only", "source", "spot_id", "depth_cm", "species", "girth_cm", "notes",
                        "source_file", "geometry") if c in ev.columns]
    ev = ev[keep].reset_index(drop=True)
    ev.insert(0, "event_id", [f"{layer[:2].upper()}{i:06d}" for i in range(len(ev))])
    _write(ev, cfg.out("layers", f"events_{layer.split('_')[0]}.parquet"))
    log.info(f"{layer}: {len(ev):,} reports from {ev.source.nunique()} sources "
             f"({int(ev.date_only.sum())} with date only)")
    return ev


def prepare_label_sources(cfg):
    al = cfg.aliases()
    frames = _tables(cfg.raw("label_sources"))
    if not frames:
        log.warn("no label_sources/label_sources.csv: without it there are no negative labels (see DATA_GUIDE 3c)")
        return None
    df = standardise(pd.concat(frames, ignore_index=True), al["label_sources"])
    dayfirst = bool(cfg.get("rain.dayfirst", True))
    df["source"] = df["source"].astype(str).str.strip().str.lower()
    df["applies_to"] = df["applies_to"].astype(str).str.lower().str.strip() if "applies_to" in df else "both"
    df["start_date"] = parse_datetime(df["start_date"], dayfirst)
    df["end_date"] = parse_datetime(df["end_date"], dayfirst) + pd.Timedelta(hours=23, minutes=59)
    df["negative_weight"] = to_number(df["negative_weight"].astype(str)).fillna(1.0) if "negative_weight" in df else 1.0
    df = df[["source", "applies_to", "start_date", "end_date", "negative_weight"]].dropna(subset=["start_date", "end_date"])
    _write(df, cfg.out("layers", "label_sources.parquet"))
    log.info(f"label coverage: {len(df)} periods from {df.source.nunique()} sources")
    return df


# ---------------------------------------------------------------------------
# complaints
# ---------------------------------------------------------------------------
def prepare_complaints(cfg):
    al = cfg.aliases()
    frames = _tables(cfg.raw("complaints"))
    if not frames:
        return None
    df = standardise(pd.concat(frames, ignore_index=True), al["complaints"])
    need = {"category", "date", "ward"}
    if not need <= set(df.columns):
        log.warn(f"complaints: need columns {need}, found {list(df.columns)[:10]}")
        return None
    df["date"] = parse_datetime(df["date"], bool(cfg.get("rain.dayfirst", True)))
    cat = df["category"].astype(str).str.lower()
    sub = df["sub_category"].astype(str).str.lower() if "sub_category" in df else pd.Series("", index=df.index)
    text = cat + " | " + sub
    c = cfg["complaints"]
    has = lambda kws: text.apply(lambda t: any(k in t for k in kws))  # noqa: E731
    excl = has(c["exclude_keywords"])
    df["is_flood"] = has(c["flood_keywords"]) & ~excl
    forest = cat.apply(lambda t: any(k in t for k in c["forest_category_keywords"]))
    df["is_treefall"] = forest & has(c["treefall_keywords"]) & ~excl
    df["ward_key"] = df["ward"].astype(str).map(norm)
    df = df.dropna(subset=["date"])
    out = df[["date", "ward", "ward_key", "category", "is_flood", "is_treefall"] +
             (["sub_category"] if "sub_category" in df else [])]
    _write(out, cfg.out("layers", "complaints.parquet"))
    log.info(f"complaints: {len(out):,} records {out.date.min():%Y-%m-%d} to {out.date.max():%Y-%m-%d}; "
             f"flood-related {int(out.is_flood.sum()):,}, tree-fall {int(out.is_treefall.sum()):,}")
    top = out.groupby(["category"] + (["sub_category"] if "sub_category" in out else [])).size().sort_values(ascending=False)
    log.info("  top categories: " + "; ".join(f"{' / '.join(map(str, k)) if isinstance(k, tuple) else k} ({v})"
                                              for k, v in top.head(6).items()))
    return out


def prepare_timeseries(cfg) -> None:
    prepare_rainfall(cfg)
    prepare_wind(cfg)
    prepare_events(cfg, "waterlogging_events")
    prepare_events(cfg, "treefall_events")
    prepare_label_sources(cfg)
    prepare_complaints(cfg)
