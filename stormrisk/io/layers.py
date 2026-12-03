"""Turn the raw drop-folders into clean, standardised layers (metric CRS, canonical column names).

Outputs go to data/processed/<mode>/layers/*.parquet (GeoParquet). Every later step reads those,
never the raw files, so a messy source only has to be handled here once.
"""
from __future__ import annotations

import re
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.ops import substring

from stormrisk import geo, log
from stormrisk.io.readers import (explode_to_points, list_files, match_columns, norm, parse_datetime,
                                  read_folder, standardise, to_number)

# OSM highway classes kept as roads, with a rank (1 = biggest) and a default width in metres
ROAD_CLASSES = {
    "motorway": (1, 20.0), "trunk": (2, 16.0), "primary": (3, 14.0), "secondary": (4, 11.0),
    "tertiary": (5, 9.0), "unclassified": (6, 7.0), "residential": (7, 6.0), "living_street": (8, 5.0),
    "service": (9, 4.0), "road": (7, 6.0),
}


def _write(gdf, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(gdf, gpd.GeoDataFrame):
        gdf.to_parquet(path, index=False)
    else:
        pd.DataFrame(gdf).to_parquet(path, index=False)


def read_layer(cfg, name: str) -> gpd.GeoDataFrame | pd.DataFrame | None:
    """Read a prepared layer (None if it was not prepared / had no data)."""
    p = cfg.out("layers", f"{name}.parquet", mkdir=False)
    if not p.exists():
        return None
    try:
        return gpd.read_parquet(p)
    except Exception:
        return pd.read_parquet(p)


def _raw_vector(cfg, layer: str, alias_key: str | None = None, area=None, exact_clip=False):
    al = cfg.aliases()
    g = read_folder(cfg.raw(layer), al["common"])
    if g is None or len(g) == 0:
        return None
    if not isinstance(g, gpd.GeoDataFrame):
        log.warn(f"{layer}: no coordinates found (need lat/lon columns, WKT, or a spatial format)")
        return None
    if alias_key:
        g = standardise(g, al[alias_key])
    g = g[g.geometry.notna() & ~g.geometry.is_empty].copy()
    g = g.to_crs(cfg.crs)
    if area is not None:
        g = geo.clip(g, area, exact=exact_clip)
    return g


# ---------------------------------------------------------------------------
# flood spots
# ---------------------------------------------------------------------------
def _clean_name(v) -> str | None:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    s = re.sub(r"\s+", " ", str(v)).strip()
    if not s or s.lower() in ("nan", "none", "untitled", "point", "placemark"):
        return None
    return s


def prepare_spots(cfg, area) -> gpd.GeoDataFrame | None:
    g = _raw_vector(cfg, "flood_spots", "flood_spots", area)
    if g is None or not len(g):
        log.warn("no flood spots found in flood_spots/ - the waterlogging model needs them")
        return None
    g = explode_to_points(g)
    g["source"] = g.get("source", pd.Series(index=g.index, dtype=object))
    g["source"] = g["source"].fillna(g["source_file"].astype(str).str.replace(r"\.[a-z]+$", "", regex=True))
    name = g["name"] if "name" in g else pd.Series(index=g.index, dtype=object)
    # several lists in one folder name their column differently (KSRSAC: "Name" in one, "LocationName" in
    # another); only one became `name`, so fill its gaps from the others before falling back to the folder
    by_norm = {norm(c): c for c in g.columns if c not in ("name", "geometry")}
    for a in cfg.aliases()["flood_spots"]["name"]:
        c = by_norm.get(norm(a))
        if c is not None:
            name = name.fillna(g[c])
    for alt in ("folder", "description"):
        if alt in g:
            name = name.fillna(g[alt])
    g["name"] = [_clean_name(v) for v in name]
    kw = [k.lower() for k in cfg.get("spots.underpass_keywords", [])]
    flag = g["underpass"] if "underpass" in g else pd.Series(0, index=g.index)
    flag = to_number(flag.astype(str)).fillna(0) > 0
    by_name = g["name"].fillna("").str.lower().apply(lambda s: any(k in s for k in kw))
    g["underpass"] = (flag | by_name).astype(int)

    xy = geo.xy(g)
    labels = geo.cluster_points(xy, float(cfg.get("spots.merge_radius_m", 75)))
    g["cluster"] = labels
    rows = []
    for lab, grp in g.groupby("cluster"):
        names = [n for n in grp["name"].tolist() if n]
        named = [n for n in names if not re.fullmatch(r"[\d\s.\-/]+", n)]
        rows.append({
            "x": grp.geometry.x.mean(), "y": grp.geometry.y.mean(),
            "name": (sorted(named, key=len, reverse=True)[0] if named else (names[0] if names else None)),
            "names": " | ".join(dict.fromkeys(names)),
            "sources": ",".join(sorted(set(map(str, grp["source"])))),
            "n_lists": grp["source"].nunique(),
            "underpass": int(grp["underpass"].max()),
        })
    s = pd.DataFrame(rows)
    s = s.sort_values(["y", "x"], ascending=[False, True]).reset_index(drop=True)
    s["spot_id"] = [f"S{i + 1:04d}" for i in range(len(s))]
    s["name"] = s["name"].fillna(s["spot_id"])
    out = gpd.GeoDataFrame(s.drop(columns=["x", "y"]), geometry=gpd.points_from_xy(s.x, s.y), crs=cfg.crs)
    out = out[["spot_id", "name", "names", "sources", "n_lists", "underpass", "geometry"]]
    log.info(f"flood spots: {len(g)} points from {g['source_file'].nunique()} files -> {len(out)} merged spots "
             f"({int(out.underpass.sum())} underpasses)")
    return out


# ---------------------------------------------------------------------------
# gauges and wind stations
# ---------------------------------------------------------------------------
def _stations(cfg, layer: str, alias_key: str, id_col: str, area_buffer_m: float = 15000):
    g = _raw_vector(cfg, layer, alias_key)
    if g is None or not len(g):
        return None
    g = explode_to_points(g)
    # stations just outside the city still inform it: keep within a buffer
    big = geo.study_area(cfg).buffer(area_buffer_m)
    g = g[g.intersects(big.iloc[0])].copy()
    if id_col not in g:
        g[id_col] = g["name"] if "name" in g else None
    if "name" not in g:
        g["name"] = g[id_col]
    g[id_col] = g[id_col].fillna(g["name"])
    g[id_col] = [str(v).strip() if v is not None and str(v) != "nan" else f"{layer[:1].upper()}{i:03d}"
                 for i, v in enumerate(g[id_col])]
    # same station listed twice (e.g. KML + CSV) -> keep one
    labels = geo.cluster_points(geo.xy(g), 30.0)
    g["_c"] = labels
    g = g.drop_duplicates("_c").drop(columns="_c")
    g = g.drop_duplicates(id_col)
    g["key"] = g[id_col].map(norm)
    g["name_key"] = g["name"].astype(str).map(norm)
    return g[[id_col, "name", "key", "name_key", "geometry"]].reset_index(drop=True)


def prepare_gauges(cfg, area):
    g = _stations(cfg, "gauges", "gauges", "gauge_id")
    if g is None:
        log.warn("no rain gauges found in gauges/")
    else:
        log.info(f"rain gauges: {len(g)}")
    return g


def prepare_wind_stations(cfg, area):
    g = _stations(cfg, "wind_stations", "wind_stations", "station_id")
    if g is not None:
        log.info(f"wind stations: {len(g)}")
    return g


# ---------------------------------------------------------------------------
# roads and segments
# ---------------------------------------------------------------------------
def _explode_lines(g: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    g = g[g.geometry.geom_type.isin(["LineString", "MultiLineString"])].copy()
    return g.explode(index_parts=False).reset_index(drop=True)


def prepare_roads(cfg, area):
    g = _raw_vector(cfg, "roads", "roads", area, exact_clip=True)
    if g is None or not len(g):
        log.warn("no roads found in roads/ - tree-fall and combined risk need them")
        return None, None
    g = _explode_lines(g)
    hw = g["highway"].astype(str).str.lower().str.replace("_link", "", regex=False) if "highway" in g else pd.Series("road", index=g.index)
    keep_types = cfg.get("roads.keep_types", list(ROAD_CLASSES.keys()))
    g["highway"] = hw
    g = g[g["highway"].isin(keep_types)].copy()
    g["road_rank"] = g["highway"].map(lambda h: ROAD_CLASSES.get(h, (9, 4.0))[0]).astype(int)
    default_w = g["highway"].map(lambda h: ROAD_CLASSES.get(h, (9, 4.0))[1])
    width = to_number(g["width"].astype(str)) if "width" in g else pd.Series(np.nan, index=g.index)
    lanes = to_number(g["lanes"].astype(str)) if "lanes" in g else pd.Series(np.nan, index=g.index)
    width = width.where(width.between(2, 60))
    g["road_width_m"] = width.fillna(lanes * 3.5).fillna(default_w).astype(float)
    tunnel = g["tunnel"].astype(str).str.lower() if "tunnel" in g else pd.Series("", index=g.index)
    layer = to_number(g["layer"].astype(str)) if "layer" in g else pd.Series(np.nan, index=g.index)
    g["tunnel"] = (tunnel.isin(["yes", "true", "1", "building_passage", "culvert"]) | (layer < 0)).astype(int)
    g["name"] = g["name"] if "name" in g else None
    g["road_id"] = [f"R{i:06d}" for i in range(len(g))]
    roads = g[["road_id", "name", "highway", "road_rank", "road_width_m", "tunnel", "geometry"]].reset_index(drop=True)

    seg_len = float(cfg.get("treefall.segment_length_m", 100))
    rows = []
    for r in roads.itertuples(index=False):
        line = r.geometry
        L = line.length
        if L < 1:
            continue
        n = max(1, int(round(L / seg_len)))
        step = L / n
        for i in range(n):
            piece = substring(line, i * step, (i + 1) * step) if n > 1 else line
            if piece.is_empty or piece.length < 0.5:
                continue
            rows.append((r.road_id, r.name, r.highway, r.road_rank, r.road_width_m, r.tunnel, piece.length, piece))
    seg = gpd.GeoDataFrame(rows, columns=["road_id", "road_name", "highway", "road_rank", "road_width_m", "tunnel",
                                          "length_m", "geometry"], crs=cfg.crs)
    seg.insert(0, "seg_id", [f"G{i:07d}" for i in range(len(seg))])
    log.info(f"roads: {len(roads)} lines, {roads.length.sum() / 1000:.0f} km -> {len(seg)} segments of ~{seg_len:.0f} m")
    return roads, seg


# ---------------------------------------------------------------------------
# drains, lakes, wards, boundary
# ---------------------------------------------------------------------------
def prepare_drains(cfg, area):
    g = _raw_vector(cfg, "drains", "drains", area, exact_clip=True)
    if g is None or not len(g):
        log.warn("no drains found in drains/ (optional, but recommended)")
        return None
    polys = g[g.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]
    if len(polys):  # drains mapped as polygons -> use their outline
        g.loc[polys.index, "geometry"] = polys.geometry.boundary
    g = _explode_lines(g)
    cls = g["drain_class"].astype(str).str.lower() if "drain_class" in g else pd.Series("", index=g.index)
    src = g["source_file"].astype(str).str.lower()
    out = []
    for c, s in zip(cls, src):
        txt = f"{c} {s}"
        out.append("primary" if "primary" in txt else "secondary" if "secondary" in txt
                   else "tertiary" if "tertiary" in txt else "stream" if any(k in txt for k in ("stream", "river", "canal")) else "drain")
    g["drain_class"] = out
    g["name"] = g["name"] if "name" in g else None
    g = g[["name", "drain_class", "geometry"]].reset_index(drop=True)
    log.info(f"drains: {len(g)} lines, {g.length.sum() / 1000:.0f} km")
    return g


def prepare_lakes(cfg, area):
    g = _raw_vector(cfg, "lakes", "lakes", area)
    if g is None or not len(g):
        return None
    g = g[g.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    g["name"] = g["name"] if "name" in g else None
    g["area_m2"] = g.area
    g = g[["name", "area_m2", "geometry"]].reset_index(drop=True)
    log.info(f"lakes: {len(g)}")
    return g


def prepare_wards(cfg, area):
    g = _raw_vector(cfg, "wards", "wards", area)
    if g is None or not len(g):
        return None
    g = g[g.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    if "ward_name" not in g:
        g["ward_name"] = g.get("name")
    g["ward_name"] = g["ward_name"].astype(str).str.strip()
    g["ward_no"] = g["ward_no"].astype(str).str.strip() if "ward_no" in g else ""
    g["ward_key"] = g["ward_name"].map(norm)
    g = g.dissolve(by=["ward_key"], as_index=False, aggfunc="first")
    g["ward_id"] = [f"W{i + 1:03d}" for i in range(len(g))]
    g = g[["ward_id", "ward_name", "ward_no", "ward_key", "geometry"]]
    log.info(f"wards: {len(g)}")
    return g


# ---------------------------------------------------------------------------
# buildings, public sites, existing RWH, groundwater, depots
# ---------------------------------------------------------------------------
def prepare_buildings(cfg, area):
    al = cfg.aliases()
    files = list_files(cfg.raw("buildings"))
    if not files:
        return None
    g = read_folder(cfg.raw("buildings"), al["common"])
    if not isinstance(g, gpd.GeoDataFrame) or not len(g):
        return None
    g = standardise(g, al["buildings"]).to_crs(cfg.crs)
    g = geo.clip(g, area)
    g = g[g.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    g["area_m2"] = g.area
    if "confidence" in g:
        conf = to_number(g["confidence"].astype(str))
        g = g[(conf.isna()) | (conf >= float(cfg.get("planner.min_building_confidence", 0.7)))]
    g["kind"] = g["kind"].astype(str).str.lower() if "kind" in g else ""
    g["name"] = g["name"] if "name" in g else None
    g = g[["name", "kind", "area_m2", "geometry"]].reset_index(drop=True)
    g.insert(0, "building_id", [f"B{i:07d}" for i in range(len(g))])
    log.info(f"buildings: {len(g)} footprints, {int((g.area_m2 >= cfg.get('planner.min_roof_m2', 300)).sum())} "
             f"with roof >= {cfg.get('planner.min_roof_m2', 300)} m2")
    return g


PUBLIC_KIND = [
    ("park", ("park", "garden", "recreation", "green")),
    ("playground", ("playground", "pitch", "stadium", "sports", "ground")),
    ("school", ("school", "kindergarten")),
    ("college", ("college", "university")),
    ("hospital", ("hospital", "clinic")),
    ("government", ("government", "townhall", "police", "fire", "public", "office", "court", "post")),
    ("open_space", ("grass", "open", "meadow", "vacant")),
]


def _kind(txt: str) -> str:
    t = str(txt).lower()
    for k, keys in PUBLIC_KIND:
        if any(x in t for x in keys):
            return k
    return "other"


def prepare_public_sites(cfg, area):
    g = _raw_vector(cfg, "public_sites", "public_sites", area)
    if g is None or not len(g):
        return None
    kind_src = g["kind"].astype(str) if "kind" in g else pd.Series("", index=g.index)
    g["kind"] = [_kind(k) for k in kind_src]
    g["name"] = g["name"] if "name" in g else None
    g["area_m2"] = np.where(g.geometry.geom_type.isin(["Polygon", "MultiPolygon"]), g.area, 0.0)
    g = g[["name", "kind", "area_m2", "geometry"]].reset_index(drop=True)
    g.insert(0, "site_id", [f"P{i:06d}" for i in range(len(g))])
    log.info(f"public sites: {len(g)} ({(g.kind.isin(['park', 'playground', 'open_space'])).sum()} open spaces)")
    return g


def prepare_points(cfg, layer: str, alias_key: str | None, area, buffer_m: float = 0):
    g = _raw_vector(cfg, layer, alias_key)
    if g is None or not len(g):
        return None
    g = explode_to_points(g)
    a = area if not buffer_m else gpd.GeoDataFrame(geometry=area.buffer(buffer_m), crs=area.crs)
    return geo.clip(g, a).reset_index(drop=True)


def prepare_groundwater(cfg, area):
    g = prepare_points(cfg, "groundwater", "groundwater", area, buffer_m=10000)
    if g is None or not len(g):
        return None
    if "well_id" not in g:
        g["well_id"] = [f"W{i}" for i in range(len(g))]
    g["depth_m"] = to_number(g["depth_m"].astype(str)) if "depth_m" in g else np.nan
    d = parse_datetime(g["date"], bool(cfg.get("rain.dayfirst", True))) if "date" in g \
        else pd.Series(pd.NaT, index=g.index)
    g["t_years"] = d.dt.year + d.dt.dayofyear / 365.25
    rows = []
    for wid, grp in g.dropna(subset=["depth_m", "t_years"]).groupby("well_id"):
        if grp["t_years"].nunique() >= 3:
            slope = np.polyfit(grp["t_years"], grp["depth_m"], 1)[0]  # m per year; + means water table falling
        else:
            slope = np.nan
        rows.append((wid, grp.geometry.iloc[0], slope, grp["depth_m"].iloc[-1]))
    w = gpd.GeoDataFrame(rows, columns=["well_id", "geometry", "decline_m_per_yr", "last_depth_m"], crs=cfg.crs)
    log.info(f"groundwater wells: {len(w)} ({w.decline_m_per_yr.notna().sum()} with a trend)")
    return w


# ---------------------------------------------------------------------------
# trees
# ---------------------------------------------------------------------------
def species_lookup(cfg) -> tuple[dict[str, str], pd.DataFrame]:
    t = cfg.table("species_traits.csv")
    t["prone"] = pd.to_numeric(t["prone"], errors="coerce").fillna(0).astype(int)
    lut: dict[str, str] = {}
    for _, r in t.iterrows():
        lut[norm(r["species"])] = r["species"]
        for a in str(r["aliases"]).split(";"):
            if a.strip():
                lut[norm(a)] = r["species"]
    return lut, t


def match_species(raw: pd.Series, lut: dict[str, str]) -> pd.Series:
    cache: dict[str, str] = {}

    def one(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "Others"
        s = str(v)
        if s in cache:
            return cache[s]
        k = norm(s)
        hit = lut.get(k)
        if hit is None:  # "Pongamia pinnata (Honge)" -> try each part
            for part in re.split(r"[()/,;\-]", s):
                hit = lut.get(norm(part))
                if hit:
                    break
        if hit is None:  # genus-level match, e.g. "Ficus sp."
            for key, sp in lut.items():
                if len(key) >= 6 and (k.startswith(key) or key.startswith(k[:8])):
                    hit = sp
                    break
        cache[s] = hit or "Others"
        return cache[s]

    return raw.map(one)


def prepare_trees(cfg, area):
    al = cfg.aliases()
    if not list_files(cfg.raw("trees")):
        log.warn("no tree census in trees/ - the tree-fall model needs it")
        return None
    log.info("reading tree census (large files take a few minutes)...")
    g = read_folder(cfg.raw("trees"), al["common"])
    if not isinstance(g, gpd.GeoDataFrame) or not len(g):
        return None
    m = match_columns(g.columns, al["trees"])
    g = g.rename(columns={v: k for k, v in m.items()})
    g = explode_to_points(g).to_crs(cfg.crs)
    g = geo.clip(g, area)
    lut, table = species_lookup(cfg)
    raw_species = g["species"] if "species" in g else pd.Series("Others", index=g.index)
    g["species"] = match_species(raw_species, lut).values
    g["species_raw"] = raw_species.astype(str).values

    girth = to_number(g["girth_cm"].astype(str)) if "girth_cm" in g else pd.Series(np.nan, index=g.index)
    col = m.get("girth_cm", "")
    if any(k in norm(col) for k in ("dbh", "diameter")):
        girth = girth * np.pi
    if girth.median(skipna=True) < 10:  # metres
        girth = girth * 100
    g["girth_cm"] = girth.where(girth.between(5, 2000))
    height = to_number(g["height_m"].astype(str)) if "height_m" in g else pd.Series(np.nan, index=g.index)
    med = height.median(skipna=True)
    if med > 200:
        height = height / 100.0  # centimetres
    elif med > 60:
        height = height * 0.3048  # feet
    g["height_m"] = height.where(height.between(0.5, 60))
    # blanks stay missing under pandas 3 (no longer the text "nan"): call them Unknown
    g["health"] = g["health"].fillna("Unknown").astype(str).str.strip().str.title() if "health" in g else "Unknown"
    if g["health"].str.fullmatch(r"[\d.]+|Unknown").all():  # a status code (e.g. the 2026 census "Status" = 1), not health
        g["health"] = "Unknown"
    g["canopy"] = g["canopy"].fillna("Unknown").astype(str).str.strip().str.title() if "canopy" in g else "Unknown"
    poor_kw = [k.lower() for k in cfg.get("treefall.poor_health_keywords", [])]
    g["poor_health"] = g["health"].str.lower().apply(lambda s: int(isinstance(s, str) and any(k in s for k in poor_kw)))
    prone = dict(zip(table["species"], table["prone"]))
    g["prone"] = g["species"].map(prone).fillna(0).astype(int)
    if "tree_id" not in g:
        g["tree_id"] = None
    g["tree_id"] = [str(t) if t is not None and str(t) != "nan" else f"T{i:07d}" for i, t in enumerate(g["tree_id"])]
    keep = ["tree_id", "species", "species_raw", "girth_cm", "height_m", "canopy", "health", "poor_health", "prone",
            "geometry"]
    for extra in ("ward", "zone"):
        if extra in g:
            keep.insert(-1, extra)
    g = g[keep].reset_index(drop=True)
    others = (g.species == "Others").mean() * 100
    log.info(f"trees: {len(g):,} | girth known {g.girth_cm.notna().mean() * 100:.0f}% | height known "
             f"{g.height_m.notna().mean() * 100:.0f}% | species not matched {others:.0f}% "
             f"(add names to config/species_traits.csv)")
    return g


def prepare_root_concrete(cfg, area):
    g = prepare_points(cfg, "root_concrete", "root_concrete", area)
    if g is None or not len(g):
        return None
    g["concrete_pct"] = to_number(g["concrete_pct"].astype(str)).clip(0, 100) if "concrete_pct" in g else np.nan
    return g[["concrete_pct", "geometry"]].dropna(subset=["concrete_pct"])


# ---------------------------------------------------------------------------
# run all
# ---------------------------------------------------------------------------
def prepare_static_layers(cfg) -> dict:
    area = geo.study_area(cfg)
    _write(area, cfg.out("layers", "study_area.parquet"))
    out: dict = {}
    out["spots"] = prepare_spots(cfg, area)
    out["gauges"] = prepare_gauges(cfg, area)
    out["wind_stations"] = prepare_wind_stations(cfg, area)
    roads, seg = prepare_roads(cfg, area)
    out["roads"], out["segments"] = roads, seg
    out["drains"] = prepare_drains(cfg, area)
    out["lakes"] = prepare_lakes(cfg, area)
    out["wards"] = prepare_wards(cfg, area)
    out["buildings"] = prepare_buildings(cfg, area)
    out["public_sites"] = prepare_public_sites(cfg, area)
    rwh = prepare_points(cfg, "rwh_existing", "rwh_existing", area)
    out["rwh_existing"] = rwh[["geometry"]] if rwh is not None else None
    out["groundwater"] = prepare_groundwater(cfg, area)
    dep = prepare_points(cfg, "depots", "depots", area)
    if dep is not None:
        dep["name"] = dep["name"] if "name" in dep else [f"Depot {i + 1}" for i in range(len(dep))]
        dep["kind"] = dep["kind"] if "kind" in dep else "depot"
        out["depots"] = dep[["name", "kind", "geometry"]]
    out["trees"] = prepare_trees(cfg, area)
    out["root_concrete"] = prepare_root_concrete(cfg, area)
    for name, g in out.items():
        p = cfg.out("layers", f"{name}.parquet")
        if g is not None and len(g):
            _write(g, p)
        elif p.exists():
            p.unlink()
    return out
