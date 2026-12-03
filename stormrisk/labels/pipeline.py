"""Step `labels`.

Waterlogging (spot x storm):
  positive  = a report matched to the spot (<= labels.match_radius_m) and to the storm's time window
  negative  = no report while a label source with negative_weight > 0 was recording (weight = that weight)
  unknown   = no source recording -> left out
Tree falls (road segment x storm): positives the same way; negatives are sampled at training time.
Ward complaints: flood / tree-fall complaint counts per ward per storm (for validation across seasons).
"""
from __future__ import annotations

import difflib
import re

import geopandas as gpd
import numpy as np
import pandas as pd

from stormrisk import geo, log
from stormrisk.io.layers import read_layer
from stormrisk.io.readers import norm


def _load_storms(cfg) -> pd.DataFrame:
    p = cfg.out("storms", "storms.parquet", mkdir=False)
    if not p.exists():
        raise FileNotFoundError("no storms yet: run  python -m stormrisk storms")
    return pd.read_parquet(p)


def match_to_storms(times: pd.Series, date_only: pd.Series, storms: pd.DataFrame, before_h: float,
                    after_h: float) -> pd.Series:
    """storm_id for each event time (None if no storm fits)."""
    st = storms.sort_values("start").reset_index(drop=True)
    a = (st.start - pd.Timedelta(hours=before_h)).to_numpy()
    b = (st.end + pd.Timedelta(hours=after_h)).to_numpy()
    out = []
    for t, d_only in zip(times, date_only):
        if pd.isna(t):
            out.append(None)
            continue
        if d_only:  # news: the biggest storm on that date; if none, the biggest one the evening before
            day0 = pd.Timestamp(t).normalize()
            cand = st[(st.start < day0 + pd.Timedelta(days=1)) & (st.end > day0)]
            if not len(cand):
                cand = st[(st.start < day0) & (st.end >= day0 - pd.Timedelta(hours=12))]
            out.append(cand.sort_values("max_total_mm").storm_id.iloc[-1] if len(cand) else None)
            continue
        t64 = np.datetime64(pd.Timestamp(t))
        hit = np.flatnonzero((a <= t64) & (t64 <= b))
        if not len(hit):
            out.append(None)
        elif len(hit) == 1:
            out.append(st.storm_id.iloc[hit[0]])
        else:  # several overlapping windows: the storm that started last before the report
            starts = st.start.to_numpy()[hit]
            before = hit[starts <= t64]
            out.append(st.storm_id.iloc[before[-1] if len(before) else hit[0]])
    return pd.Series(out, index=times.index, dtype=object)


def coverage_weight(storms: pd.DataFrame, sources: pd.DataFrame | None, applies: str) -> pd.Series:
    """Largest negative_weight among sources recording during each storm (0 = nobody watching)."""
    w = pd.Series(0.0, index=storms.storm_id)
    if sources is None or not len(sources):
        return w
    src = sources[sources.applies_to.isin([applies, "both", "all"])]
    for s in storms.itertuples():
        act = src[(src.start_date <= s.start) & (src.end_date >= s.start)]
        if len(act):
            w[s.storm_id] = float(act.negative_weight.max())
    return w


def waterlogging_labels(cfg, storms, sources) -> pd.DataFrame | None:
    spots = read_layer(cfg, "spots")
    ev = read_layer(cfg, "events_waterlogging")
    if ev is None or not len(ev):
        log.warn("no waterlogging reports: put them in waterlogging_events/ (see DATA_GUIDE 3a)")
        return None
    ev = ev.copy()
    r = float(cfg.get("labels.match_radius_m", 300))
    ev["spot_id_m"] = None
    if "spot_id" in ev:
        known = ev.spot_id.astype(str).str.strip().isin(set(spots.spot_id))
        ev.loc[known, "spot_id_m"] = ev.loc[known, "spot_id"].astype(str).str.strip()
    has_geom = ev.geometry.notna() & ~ev.geometry.is_empty & ev.spot_id_m.isna()
    if has_geom.any():
        d, i = geo.nearest(geo.xy(ev[has_geom]), geo.xy(spots))
        ok = d <= r
        ev.loc[has_geom[has_geom].index[ok], "spot_id_m"] = spots.spot_id.to_numpy()[i[ok]]
        ev.loc[has_geom[has_geom].index, "dist_m"] = d
    ev["storm_id"] = match_to_storms(ev.time, ev.date_only, storms, float(cfg.get("labels.window_before_h", 1)),
                                     float(cfg.get("labels.window_after_h", 8)))
    d = cfg.out("labels", "x").parent
    un_spot = ev[ev.spot_id_m.isna()]
    un_storm = ev[ev.spot_id_m.notna() & ev.storm_id.isna()]
    if len(un_spot):
        u = un_spot.to_crs(4326)
        pd.DataFrame({"time": u.time, "source": u.source, "lat": u.geometry.y, "lon": u.geometry.x,
                      "nearest_spot_m": u.get("dist_m")}).to_csv(d / "unmatched_waterlogging.csv", index=False)
    m = ev[ev.spot_id_m.notna() & ev.storm_id.notna()]
    pos = m.groupby(["spot_id_m", "storm_id"]).agg(
        first_report=("time", lambda t: t[~m.loc[t.index, "date_only"]].min()),
        sources=("source", lambda s: ",".join(sorted(set(s)))), n_reports=("event_id", "count")).reset_index()
    pos = pos.rename(columns={"spot_id_m": "spot_id"})
    cov = coverage_weight(storms, sources, "waterlogging")
    grid = pd.MultiIndex.from_product([spots.spot_id, storms.storm_id], names=["spot_id", "storm_id"]).to_frame(index=False)
    lab = grid.merge(pos, on=["spot_id", "storm_id"], how="left")
    lab["y"] = lab.n_reports.notna().astype(int)
    lab["weight"] = np.where(lab.y == 1, 1.0, lab.storm_id.map(cov).to_numpy())
    lab = lab[lab.weight > 0].reset_index(drop=True)
    lab["n_reports"] = lab.n_reports.fillna(0).astype(int)
    lab.to_parquet(d / "waterlogging_labels.parquet", index=False)
    strong = lab[lab.weight >= 0.99]
    log.info(f"waterlogging labels: {int(lab.y.sum())} positives, {int((lab.y == 0).sum()):,} negatives "
             f"({int((strong.y == 0).sum()):,} strong) over {lab.storm_id.nunique()} storms; "
             f"{len(un_spot)} reports far from any listed spot (-> labels/unmatched_waterlogging.csv), "
             f"{len(un_storm)} outside any storm")
    return lab


def treefall_labels(cfg, storms, sources) -> pd.DataFrame | None:
    seg = read_layer(cfg, "segments")
    ev = read_layer(cfg, "events_treefall")
    if ev is None or not len(ev) or seg is None:
        log.warn("no tree-fall reports or no road segments: tree-fall labels skipped")
        return None
    ev = ev[ev.geometry.notna() & ~ev.geometry.is_empty].copy()
    r = float(cfg.get("labels.treefall_match_radius_m", 40))
    j = gpd.sjoin_nearest(ev[["event_id", "geometry"]], seg[["seg_id", "geometry"]], max_distance=r,
                          how="left", distance_col="dist_m")
    j = j.drop_duplicates("event_id").set_index("event_id")
    ev["seg_id"] = ev.event_id.map(j.seg_id)
    ev["storm_id"] = match_to_storms(ev.time, ev.date_only, storms, float(cfg.get("labels.window_before_h", 1)),
                                     float(cfg.get("labels.window_after_h", 8)) + 16)
    m = ev[ev.seg_id.notna() & ev.storm_id.notna()]
    pos = m.groupby(["seg_id", "storm_id"]).agg(n_falls=("event_id", "count"),
                                                sources=("source", lambda s: ",".join(sorted(set(s))))).reset_index()
    cov = coverage_weight(storms, sources, "treefall")
    pos["covered_weight"] = pos.storm_id.map(cov).to_numpy()
    d = cfg.out("labels", "x").parent
    pos.to_parquet(d / "treefall_positives.parquet", index=False)
    cov.rename("neg_weight").reset_index().to_parquet(d / "treefall_coverage.parquet", index=False)
    log.info(f"tree-fall labels: {len(pos):,} segment-storms with a fall ({int(pos.n_falls.sum()):,} reports matched; "
             f"{int(ev.seg_id.isna().sum())} not on a road segment, {int(ev.storm_id.isna().sum())} outside storms); "
             f"{int((cov > 0).sum())} storms with tree-fall coverage")
    return pos


def ward_complaints(cfg, storms) -> pd.DataFrame | None:
    comp = read_layer(cfg, "complaints")
    wards = read_layer(cfg, "wards")
    if comp is None or wards is None:
        return None
    keys = dict(zip(wards.ward_key, wards.ward_id))
    # ward maps often prefix the number ("107-Bellanduru"); grievances name the ward alone ("Bellandur")
    for k, w in zip(wards.ward_key, wards.ward_id):
        keys.setdefault(re.sub(r"^\d+", "", k), w)
    names = list(keys)
    cache = {}

    def wid(k):
        if k in cache:
            return cache[k]
        hit = keys.get(k)
        if hit is None:
            c = difflib.get_close_matches(k, names, n=1, cutoff=0.85)
            hit = keys.get(c[0]) if c else None
        cache[k] = hit
        return hit

    comp = comp.copy()
    comp["ward_id"] = comp.ward_key.map(wid)
    unmatched = comp[comp.ward_id.isna()].ward.value_counts()
    if len(unmatched):
        log.warn(f"{len(unmatched)} complaint ward names not found in the ward map (e.g. {list(unmatched.index[:5])}); "
                 "old ward names need a mapping: see DATA_GUIDE 3d")
    comp = comp[comp.ward_id.notna()]
    lo, hi = comp.date.min(), comp.date.max()
    days_after = int(cfg.get("complaints.storm_days_after", 2))
    rows = []
    for s in storms.itertuples():
        a = s.start.normalize()
        b = s.end.normalize() + pd.Timedelta(days=days_after + 1)
        covered = (s.start >= lo) and (s.start <= hi)
        sel = comp[(comp.date >= a) & (comp.date < b)]
        g = sel.groupby("ward_id")[["is_flood", "is_treefall"]].sum()
        g = g.reindex(wards.ward_id).fillna(0)
        rows.append(pd.DataFrame({"ward_id": g.index, "storm_id": s.storm_id, "season": s.season,
                                  "n_flood": g.is_flood.to_numpy(int), "n_treefall": g.is_treefall.to_numpy(int),
                                  "covered": covered}))
    out = pd.concat(rows, ignore_index=True)
    out.to_parquet(cfg.out("labels", "ward_storm_counts.parquet"), index=False)
    cv = out[out.covered]
    log.info(f"ward complaints: {cv.storm_id.nunique()} storms inside the complaint period; "
             f"{int(cv.n_flood.sum()):,} flood and {int(cv.n_treefall.sum()):,} tree-fall complaints attributed")
    return out


def cli_labels(cfg, args=None) -> None:
    storms = _load_storms(cfg)
    sources = read_layer(cfg, "label_sources")
    waterlogging_labels(cfg, storms, sources)
    treefall_labels(cfg, storms, sources)
    ward_complaints(cfg, storms)
