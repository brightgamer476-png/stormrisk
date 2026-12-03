"""Google Open Buildings v3 polygons for the city (CC BY 4.0 / ODbL).

Files are split by S2 level-6 cells: open-buildings-data/v3/polygons_s2_level_6_gzip_no_header/<token>_buildings.csv.gz
(columns: latitude, longitude, area_in_meters, confidence, geometry, full_plus_code). They are large: the
download streams them and keeps only footprints inside the city above a minimum area and confidence.
"""
from __future__ import annotations

import geopandas as gpd
import pandas as pd
import shapely

from stormrisk import log
from stormrisk.download.common import fetch, raw_dir

BASE = "https://storage.googleapis.com/open-buildings-data/v3/polygons_s2_level_6_gzip_no_header"
COLS = ["latitude", "longitude", "area_in_meters", "confidence", "geometry", "full_plus_code"]


def s2_tokens(b) -> list[str]:
    try:
        import s2sphere
    except ImportError as e:
        raise RuntimeError("pip install s2sphere  (needed to find the Open Buildings tiles)") from e
    rect = s2sphere.LatLngRect.from_point_pair(s2sphere.LatLng.from_degrees(b[1], b[0]),
                                               s2sphere.LatLng.from_degrees(b[3], b[2]))
    cov = s2sphere.RegionCoverer()
    cov.min_level = 6
    cov.max_level = 6
    cov.max_cells = 1000
    return [c.to_token() for c in cov.get_covering(rect)]


def download_buildings(cfg, force: bool = False, min_area: float = 50.0, min_conf: float = 0.70) -> None:
    b = cfg.bbox
    d = raw_dir(cfg, "buildings")
    out = d / "google_open_buildings_v3.parquet"
    if out.exists() and not force:
        log.info(f"  have {out.name}")
        return
    cache = cfg.cache_dir / "open_buildings"
    keep = []
    for tok in s2_tokens(b):
        gz = fetch(f"{BASE}/{tok}_buildings.csv.gz", cache / f"{tok}_buildings.csv.gz", force=force, timeout=600)
        n_in = 0
        for chunk in pd.read_csv(gz, header=None, names=COLS, chunksize=500_000):
            m = (chunk.latitude.between(b[1], b[3]) & chunk.longitude.between(b[0], b[2])
                 & (chunk.area_in_meters >= min_area) & (chunk.confidence >= min_conf))
            if m.any():
                keep.append(chunk.loc[m, ["area_in_meters", "confidence", "geometry"]])
                n_in += int(m.sum())
        log.info(f"  tile {tok}: kept {n_in:,} footprints")
    if not keep:
        log.warn("no buildings found for the bbox")
        return
    df = pd.concat(keep, ignore_index=True)
    g = gpd.GeoDataFrame(df.drop(columns="geometry"), geometry=shapely.from_wkt(df.geometry), crs="EPSG:4326")
    g.to_parquet(out, index=False)
    log.info(f"saved {out} ({len(g):,} buildings >= {min_area:.0f} m2). The cache in {cache} can be deleted.")
