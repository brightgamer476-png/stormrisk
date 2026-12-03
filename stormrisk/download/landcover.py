"""ESA WorldCover 2021 v200 (10 m) from the public AWS bucket, read only for the city window.

Tiles are 3 x 3 degrees named by their south-west corner (Bengaluru sits in N12E075).
The file is a Cloud-Optimised GeoTIFF, so rasterio reads just the city window over HTTPS.
"""
from __future__ import annotations

import math

import rasterio
from rasterio.windows import from_bounds

from stormrisk import log
from stormrisk.download.common import bbox_buffered, fetch, raw_dir

BASE = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"


def tiles_for(b) -> list[str]:
    out = []
    for lat in range(math.floor(b[1] / 3) * 3, math.floor(b[3] / 3) * 3 + 1, 3):
        for lon in range(math.floor(b[0] / 3) * 3, math.floor(b[2] / 3) * 3 + 1, 3):
            ns = "N" if lat >= 0 else "S"
            ew = "E" if lon >= 0 else "W"
            out.append(f"{ns}{abs(lat):02d}{ew}{abs(lon):03d}")
    return out


def download_landcover(cfg, force: bool = False) -> None:
    b = bbox_buffered(cfg, 0.03)
    d = raw_dir(cfg, "landcover")
    for t in tiles_for(b):
        url = f"{BASE}/ESA_WorldCover_10m_2021_v200_{t}_Map.tif"
        out = d / f"worldcover_2021_{t}_clip.tif"
        if out.exists() and not force:
            log.info(f"  have {out.name}")
            continue
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif"):
                with rasterio.open(f"/vsicurl/{url}") as src:
                    win = from_bounds(*b, transform=src.transform).round_offsets().round_lengths()
                    data = src.read(1, window=win)
                    prof = src.profile.copy()
                    prof.update(height=data.shape[0], width=data.shape[1],
                                transform=src.window_transform(win), compress="deflate", tiled=True,
                                blockxsize=256, blockysize=256)
            with rasterio.open(out, "w", **prof) as dst:
                dst.write(data, 1)
            log.info(f"  saved {out.name} ({data.shape[1]} x {data.shape[0]} px)")
        except Exception as e:
            log.warn(f"  windowed read failed ({e}); downloading the whole tile (a few hundred MB)")
            full = fetch(url, d / f"ESA_WorldCover_10m_2021_v200_{t}_Map.tif", force=force)
            log.info(f"  saved {full.name}; the pipeline clips it automatically")
