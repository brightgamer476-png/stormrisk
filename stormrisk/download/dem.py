"""Copernicus DEM GLO-30 tiles (free, public AWS bucket copernicus-dem-30m, no account needed).

Note: GLO-30 is a surface model (it includes buildings and tree tops). Drain burning in the terrain step
reduces the problem; KSRSAC's K-GIS DEM or FABDEM (buildings/forests removed) are better if you can get them:
drop any GeoTIFF DEM into data/raw/dem and remove the Copernicus tiles.
"""
from __future__ import annotations

import math
import re

import requests

from stormrisk import log
from stormrisk.download.common import bbox_buffered, fetch, raw_dir, session

BUCKET = "https://copernicus-dem-30m.s3.amazonaws.com"


def tile_name(lat: int, lon: int) -> str:
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"Copernicus_DSM_COG_10_{ns}{abs(lat):02d}_00_{ew}{abs(lon):03d}_00_DEM"


def _listed_key(prefix: str) -> str | None:
    r = session().get(BUCKET, params={"list-type": "2", "prefix": prefix}, timeout=60)
    keys = re.findall(r"<Key>([^<]+\.tif)</Key>", r.text)
    return keys[0] if keys else None


def download_dem(cfg, force: bool = False) -> None:
    b = bbox_buffered(cfg, 0.03)
    d = raw_dir(cfg, "dem")
    for lat in range(math.floor(b[1]), math.floor(b[3]) + 1):
        for lon in range(math.floor(b[0]), math.floor(b[2]) + 1):
            name = tile_name(lat, lon)
            url = f"{BUCKET}/{name}/{name}.tif"
            try:
                fetch(url, d / f"{name}.tif", force=force)
            except Exception:
                key = _listed_key(name)
                if not key:
                    log.warn(f"no Copernicus tile {name} (ocean or not published)")
                    continue
                fetch(f"{BUCKET}/{key}", d / key.split("/")[-1], force=force)
    log.info("DEM tiles ready in data/raw/dem")
