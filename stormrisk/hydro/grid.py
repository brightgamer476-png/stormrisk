"""The analysis grid: one regular metric raster that every layer is resampled onto."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from affine import Affine

from stormrisk import log

# rasterio is imported inside the functions that read or write rasters, so the web app (which only reads the
# files those functions wrote) still starts where rasterio cannot load, e.g. when Windows Smart App Control
# blocks its DLLs


@dataclass
class Grid:
    transform: Affine
    width: int
    height: int
    crs: str
    res: float

    @property
    def shape(self) -> tuple[int, int]:
        return (self.height, self.width)

    @property
    def size(self) -> int:
        return self.height * self.width

    @property
    def cell_area(self) -> float:
        return self.res * self.res

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        x0, y1 = self.transform.c, self.transform.f
        return (x0, y1 - self.height * self.res, x0 + self.width * self.res, y1)

    def rc(self, x, y):
        """Row/col of points (arrays). Points outside the grid get -1."""
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        col = np.floor((x - self.transform.c) / self.res).astype(np.int64)
        row = np.floor((self.transform.f - y) / self.res).astype(np.int64)
        bad = (row < 0) | (row >= self.height) | (col < 0) | (col >= self.width)
        row[bad] = -1
        col[bad] = -1
        return row, col

    def flat(self, x, y):
        r, c = self.rc(x, y)
        f = r * self.width + c
        f[r < 0] = -1
        return f

    def centers(self, flat_idx):
        flat_idx = np.asarray(flat_idx)
        r = flat_idx // self.width
        c = flat_idx % self.width
        x = self.transform.c + (c + 0.5) * self.res
        y = self.transform.f - (r + 0.5) * self.res
        return x, y

    def to_json(self) -> dict:
        return {"transform": list(self.transform)[:6], "width": self.width, "height": self.height,
                "crs": self.crs, "res": self.res}

    @staticmethod
    def from_json(d: dict) -> "Grid":
        return Grid(Affine(*d["transform"]), int(d["width"]), int(d["height"]), d["crs"], float(d["res"]))

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_json(), indent=1), encoding="utf-8")

    @staticmethod
    def load(path: Path) -> "Grid":
        return Grid.from_json(json.loads(path.read_text(encoding="utf-8")))


def make_grid(bounds: tuple[float, float, float, float], res: float, crs: str) -> Grid:
    xmin, ymin, xmax, ymax = bounds
    xmin = math.floor(xmin / res) * res
    ymin = math.floor(ymin / res) * res
    xmax = math.ceil(xmax / res) * res
    ymax = math.ceil(ymax / res) * res
    width = int(round((xmax - xmin) / res))
    height = int(round((ymax - ymin) / res))
    return Grid(Affine(res, 0, xmin, 0, -res, ymax), width, height, crs, res)


def write_tif(path: Path, arr: np.ndarray, grid: Grid, nodata=None) -> None:
    import rasterio
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(arr)
    if arr.dtype == np.bool_:
        arr = arr.astype(np.uint8)
    if arr.dtype == np.float64:
        arr = arr.astype(np.float32)
    profile = dict(driver="GTiff", height=grid.height, width=grid.width, count=1, dtype=arr.dtype.name,
                   crs=grid.crs, transform=grid.transform, compress="deflate", tiled=True,
                   blockxsize=256, blockysize=256)
    if nodata is not None:
        profile["nodata"] = nodata
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(arr.reshape(grid.shape), 1)


def read_tif(path: Path) -> tuple[np.ndarray, Grid]:
    import rasterio
    with rasterio.open(path) as src:
        a = src.read(1)
        g = Grid(src.transform, src.width, src.height, src.crs.to_string(), abs(src.transform.a))
        if src.nodata is not None and a.dtype.kind == "f":
            a = np.where(a == src.nodata, np.nan, a)
    return a, g


def resample_to_grid(paths: list[Path], grid: Grid, resampling: str = "bilinear", dtype="float32",
                     nodata_out=np.nan) -> np.ndarray:
    """Mosaic + reproject one or more rasters onto the grid. Earlier files win where they overlap."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.warp import reproject
    res_enum = getattr(Resampling, resampling)
    out = np.full(grid.shape, nodata_out, dtype=dtype)
    filled = np.zeros(grid.shape, dtype=bool)
    for p in paths:
        with rasterio.open(p) as src:
            tmp = np.full(grid.shape, nodata_out, dtype=dtype)
            src_nodata = src.nodata
            reproject(source=rasterio.band(src, 1), destination=tmp, src_transform=src.transform, src_crs=src.crs,
                      src_nodata=src_nodata, dst_transform=grid.transform, dst_crs=grid.crs,
                      dst_nodata=nodata_out, resampling=res_enum)
            if isinstance(nodata_out, float) and np.isnan(nodata_out):
                ok = ~np.isnan(tmp)
            else:
                ok = tmp != nodata_out
            take = ok & ~filled
            out[take] = tmp[take]
            filled |= ok
            log.info(f"  resampled {p.name}: covers {ok.mean() * 100:.0f}% of the grid")
    return out


def rasterize(geoms, grid: Grid, values=None, fill=0, dtype="int32", all_touched=False) -> np.ndarray:
    from rasterio import features
    geoms = list(geoms)
    if not geoms:
        return np.full(grid.shape, fill, dtype=dtype)
    shapes = zip(geoms, values) if values is not None else ((g, 1) for g in geoms)
    return features.rasterize(shapes, out_shape=grid.shape, transform=grid.transform, fill=fill,
                              dtype=dtype, all_touched=all_touched)


def disk_offsets(radius_m: float, res: float) -> tuple[np.ndarray, np.ndarray]:
    """Row/col offsets of every cell whose centre is within radius of the centre cell."""
    k = int(math.ceil(radius_m / res))
    dr, dc = np.mgrid[-k:k + 1, -k:k + 1]
    m = (dr * res) ** 2 + (dc * res) ** 2 <= radius_m ** 2 + 1e-9
    return dr[m].ravel(), dc[m].ravel()
