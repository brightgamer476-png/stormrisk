"""Meta / WRI global canopy height v2 (1 m, CC BY 4.0) via the cloud-native copy on Source Cooperative.

tiles.parquet lists every zoom-10 quadkey tile with its bbox (EPSG:3857) and a COG url. We read only the
city window, at a coarser resolution (default 5 m) from the COG overviews, so the download stays small.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds

from stormrisk import log
from stormrisk.download.common import fetch, raw_dir

INDEX = "https://data.source.coop/tge-labs/meta-chm-v2/tiles.parquet"


def _bbox_cols(df: pd.DataFrame):
    if "bbox_3857" in df.columns:
        v = df["bbox_3857"]
        first = v.iloc[0]
        if isinstance(first, dict):
            # the index has used both xmin/ymin/... and minx/miny/... as key names
            keys = ("xmin", "ymin", "xmax", "ymax") if "xmin" in first else ("minx", "miny", "maxx", "maxy")
            return tuple(pd.to_numeric(v.map(lambda d, k=k: d.get(k))).to_numpy(float) for k in keys)
        arr = np.vstack(v.to_numpy())
        return arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
    cols = [c for c in df.columns if c.lower() in ("xmin", "ymin", "xmax", "ymax")]
    if len(cols) == 4:
        return df["xmin"], df["ymin"], df["xmax"], df["ymax"]
    raise RuntimeError(f"unexpected tiles.parquet columns: {list(df.columns)}")


def download_canopy(cfg, force: bool = False, res_m: float = 5.0) -> None:
    d = raw_dir(cfg, "canopy")
    out = d / f"meta_chm_v2_{int(res_m)}m.tif"
    if out.exists() and not force:
        log.info(f"  have {out.name}")
        return
    idx = fetch(INDEX, cfg.cache_dir / "meta_chm_tiles.parquet", force=force)
    tiles = pd.read_parquet(idx)
    b = cfg.bbox
    bx = transform_bounds("EPSG:4326", "EPSG:3857", *b)
    x0, y0, x1, y1 = _bbox_cols(tiles)
    hit = tiles[(np.asarray(x1) > bx[0]) & (np.asarray(x0) < bx[2]) & (np.asarray(y1) > bx[1]) & (np.asarray(y0) < bx[3])]
    url_col = "cog_url" if "cog_url" in hit.columns else [c for c in hit.columns if "url" in c.lower()][0]
    log.info(f"canopy: {len(hit)} tiles overlap the city")
    width = int((bx[2] - bx[0]) / res_m)
    height = int((bx[3] - bx[1]) / res_m)
    mosaic = np.zeros((height, width), dtype=np.uint8)
    transform = rasterio.transform.from_bounds(*bx, width, height)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        for url in hit[url_col]:
            with rasterio.open(f"/vsicurl/{url}") as src:
                win = from_bounds(*bx, transform=src.transform)
                data = src.read(1, window=win, out_shape=(height, width), boundless=True, fill_value=0,
                                resampling=Resampling.average)
                mosaic = np.maximum(mosaic, data.astype(np.uint8))
            log.info(f"  read {url.split('/')[-1]}")
    prof = dict(driver="GTiff", height=height, width=width, count=1, dtype="uint8", crs="EPSG:3857",
                transform=transform, compress="deflate", tiled=True)
    with rasterio.open(out, "w", **prof) as dst:
        dst.write(mosaic, 1)
    log.info(f"saved {out}")
