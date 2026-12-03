"""Generic readers: any supported file -> (Geo)DataFrame, plus fuzzy column matching."""
from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from stormrisk import log
from stormrisk.io.kml import read_kml

VECTOR_EXT = {".kml", ".kmz", ".geojson", ".json", ".gpkg", ".shp", ".parquet", ".csv", ".tsv", ".txt", ".xlsx", ".xls", ".zip"}
RASTER_EXT = {".tif", ".tiff", ".vrt"}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


# ---------------------------------------------------------------------------
# column matching
# ---------------------------------------------------------------------------
def match_columns(columns, aliases: dict[str, list[str]], overrides: dict[str, str] | None = None) -> dict[str, str]:
    """Return {canonical: actual_column} for every canonical name found.

    Pass 1: exact match after normalising. Pass 2: an alias (>= 4 chars) contained in a column name.
    A column is used at most once.
    """
    cols = [c for c in columns if c != "geometry"]
    ncols = {c: norm(c) for c in cols}
    used: set[str] = set()
    out: dict[str, str] = {}
    for canon, actual in (overrides or {}).items():
        if actual in cols:
            out[canon] = actual
            used.add(actual)
    for canon, alist in aliases.items():
        if canon in out:
            continue
        for a in alist:
            na = norm(a)
            hit = next((c for c in cols if c not in used and ncols[c] == na), None)
            if hit:
                out[canon] = hit
                used.add(hit)
                break
    for canon, alist in aliases.items():
        if canon in out:
            continue
        for a in alist:
            na = norm(a)
            if len(na) < 4:
                continue
            hit = next((c for c in cols if c not in used and na in ncols[c]), None)
            if hit:
                out[canon] = hit
                used.add(hit)
                break
    return out


def standardise(df: pd.DataFrame, aliases: dict[str, list[str]], keep_other: bool = True,
                overrides: dict[str, str] | None = None) -> pd.DataFrame:
    """Rename matched columns to canonical names (unmatched columns are kept as they are)."""
    m = match_columns(df.columns, aliases, overrides)
    df = df.rename(columns={v: k for k, v in m.items()})
    if not keep_other:
        keep = list(m.keys()) + (["geometry"] if "geometry" in df.columns else [])
        df = df[keep]
    return df


# ---------------------------------------------------------------------------
# tabular helpers
# ---------------------------------------------------------------------------
def read_table(path: Path) -> pd.DataFrame:
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(path)
    sep = "\t" if ext == ".tsv" else ","
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            df = pd.read_csv(path, sep=sep, encoding=enc, low_memory=False, on_bad_lines="warn")
            if df.shape[1] == 1 and any(ch in str(df.columns[0]) for ch in (";", "\t", "|")):
                df = pd.read_csv(path, sep=None, engine="python", encoding=enc, on_bad_lines="warn")
            df.columns = [str(c).strip() for c in df.columns]
            return df
        except UnicodeDecodeError:
            continue
    raise ValueError(f"could not decode {path}")


def parse_datetime(s: pd.Series, dayfirst: bool = True) -> pd.Series:
    """Parse mixed date strings: ISO (2024-05-12 18:30) first, then day-first (12-05-2024 18:30) for the rest."""
    s = pd.Series(s)
    if pd.api.types.is_datetime64_any_dtype(s):
        return s
    txt = s.astype(str).str.strip().replace({"": None, "nan": None, "NaT": None, "None": None})
    out = pd.to_datetime(txt, errors="coerce", format="ISO8601")
    rest = out.isna() & txt.notna()
    if rest.any():
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            out.loc[rest] = pd.to_datetime(txt[rest], errors="coerce", dayfirst=dayfirst)
    return out


def to_number(s: pd.Series) -> pd.Series:
    """'1,234.5 cm' -> 1234.5 ; blanks -> NaN."""
    if s.dtype.kind in "fiu":
        return s.astype(float)
    cleaned = s.astype(str).str.replace(",", "", regex=False).str.extract(r"(-?\d+(?:\.\d+)?)")[0]
    return pd.to_numeric(cleaned, errors="coerce")


def table_to_gdf(df: pd.DataFrame, aliases_common: dict[str, list[str]]) -> gpd.GeoDataFrame | pd.DataFrame:
    """Turn a table into points (lat/lon columns) or shapes (WKT column) when possible."""
    m = match_columns(df.columns, {k: aliases_common[k] for k in ("lat", "lon", "wkt") if k in aliases_common})
    if "lat" in m and "lon" in m:
        lat = to_number(df[m["lat"]])
        lon = to_number(df[m["lon"]])
        # swapped columns are common in hand-made sheets: Bengaluru lat ~13, lon ~77
        if lat.median(skipna=True) > 60 and lon.median(skipna=True) < 40:
            lat, lon = lon, lat
        ok = lat.notna() & lon.notna()
        if (~ok).any():
            log.warn(f"{(~ok).sum()} rows without coordinates dropped")
        df = df.loc[ok].copy()
        return gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(lon[ok], lat[ok]), crs="EPSG:4326")
    if "wkt" in m:
        geom = shapely.from_wkt(df[m["wkt"]].astype(str), on_invalid="ignore")
        out = df.drop(columns=[m["wkt"]])
        return gpd.GeoDataFrame(out, geometry=geom, crs="EPSG:4326")
    return df


# ---------------------------------------------------------------------------
# one file
# ---------------------------------------------------------------------------
def read_any(path: str | Path, aliases_common: dict | None = None, extract_root: Path | None = None):
    """Read any supported vector/table file. ZIPs are unpacked and every file inside is read."""
    path = Path(path)
    ext = path.suffix.lower()
    aliases_common = aliases_common or {"lat": ["lat", "latitude"], "lon": ["lon", "lng", "longitude"],
                                        "wkt": ["wkt", "geometry"]}
    if ext in (".kml", ".kmz"):
        return read_kml(path)
    if ext == ".zip":
        with zipfile.ZipFile(path) as zf:
            inner = [n for n in zf.namelist() if Path(n).suffix.lower() in VECTOR_EXT - {".zip"}]
            kml_only = all(Path(n).suffix.lower() == ".kml" for n in inner) and inner
        if kml_only:
            return read_kml(path)
        tmp = Path(tempfile.mkdtemp(prefix="stormrisk_zip_", dir=extract_root))
        try:
            with zipfile.ZipFile(path) as zf:
                zf.extractall(tmp)
            frames = []
            for f in sorted(tmp.rglob("*")):
                if f.suffix.lower() in VECTOR_EXT - {".zip"} and f.suffix.lower() != ".txt":
                    if f.suffix.lower() in (".dbf", ".shx", ".prj"):
                        continue
                    d = read_any(f, aliases_common)
                    d["source_file"] = f"{path.name}/{f.name}"
                    frames.append(d)
            if not frames:
                raise ValueError(f"no readable files inside {path}")
            return concat(frames)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if ext in (".geojson", ".json", ".gpkg", ".shp"):
        g = gpd.read_file(path)
        if g.crs is None:
            g = g.set_crs("EPSG:4326")
        return g
    if ext == ".parquet":
        try:
            return gpd.read_parquet(path)
        except Exception:
            return pd.read_parquet(path)
    if ext in (".csv", ".tsv", ".txt", ".xlsx", ".xls"):
        return table_to_gdf(read_table(path), aliases_common)
    raise ValueError(f"unsupported file type: {path}")


def concat(frames: list) -> gpd.GeoDataFrame | pd.DataFrame:
    frames = [f for f in frames if f is not None and len(f)]
    if not frames:
        return pd.DataFrame()
    if all(isinstance(f, gpd.GeoDataFrame) for f in frames):
        crs = frames[0].crs
        frames = [f.to_crs(crs) if f.crs != crs else f for f in frames]
        return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs=crs)
    return pd.concat([pd.DataFrame(f) for f in frames], ignore_index=True)


def list_files(folder: Path, exts: set[str] = VECTOR_EXT) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in exts
                  and not p.name.startswith(".") and p.name.lower() != "readme.txt")


def read_folder(folder: Path, aliases_common: dict | None = None, exts: set[str] = VECTOR_EXT):
    """Read and stack every file in a folder; adds a source_file column."""
    frames = []
    for f in list_files(folder, exts):
        try:
            d = read_any(f, aliases_common)
        except Exception as e:  # keep going, but say why
            log.warn(f"could not read {f.name}: {e}")
            continue
        if "source_file" not in d.columns:
            d["source_file"] = f.name
        frames.append(d)
    # a plain list without coordinates (e.g. a station register) next to mapped files: use the mapped ones
    geo_frames = [d for d in frames if isinstance(d, gpd.GeoDataFrame)]
    if geo_frames and len(geo_frames) < len(frames):
        skipped = [d["source_file"].iat[0] for d in frames if not isinstance(d, gpd.GeoDataFrame) and len(d)]
        if skipped:
            log.warn(f"{folder.name}: skipped {', '.join(map(str, skipped))} (no coordinates)")
        frames = geo_frames
    return concat(frames)


def explode_to_points(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Polygons -> representative points, lines -> midpoints; points unchanged."""
    g = gdf.copy()
    geoms = []
    for geom in g.geometry:
        if geom is None or geom.is_empty:
            geoms.append(None)
        elif geom.geom_type in ("Point",):
            geoms.append(geom)
        elif geom.geom_type == "MultiPoint":
            geoms.append(geom.centroid)
        elif "LineString" in geom.geom_type:
            geoms.append(geom.interpolate(0.5, normalized=True))
        else:
            geoms.append(geom.representative_point())
    g["geometry"] = geoms
    return g[g.geometry.notna()].copy()


def numeric_or_nan(df: pd.DataFrame, col: str) -> np.ndarray:
    if col not in df.columns:
        return np.full(len(df), np.nan)
    return to_number(df[col]).to_numpy(dtype=float)
