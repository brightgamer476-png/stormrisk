"""Small geometry helpers shared by every module."""
from __future__ import annotations

from functools import lru_cache

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from shapely.geometry import box

from stormrisk import log


def bbox_gdf(bbox: list[float], crs_out: str) -> gpd.GeoDataFrame:
    """bbox [lon_min, lat_min, lon_max, lat_max] -> polygon in crs_out (densified so edges stay straight)."""
    g = gpd.GeoDataFrame(geometry=[box(*bbox)], crs="EPSG:4326")
    g["geometry"] = g.geometry.segmentize(0.002)
    return g.to_crs(crs_out)


def study_area(cfg) -> gpd.GeoDataFrame:
    """The polygon all layers are clipped to: config bbox, intersected with data/raw/boundary if present."""
    area = bbox_gdf(cfg.bbox, cfg.crs)
    bdir = cfg.raw("boundary")
    if bdir.exists():
        from stormrisk.io.readers import read_folder
        b = read_folder(bdir)
        if isinstance(b, gpd.GeoDataFrame) and len(b):
            b = b.to_crs(cfg.crs)
            poly = b[b.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].union_all()
            if poly is not None and not poly.is_empty:
                inter = area.geometry.iloc[0].intersection(poly)
                if not inter.is_empty:
                    area = gpd.GeoDataFrame(geometry=[inter], crs=cfg.crs)
                    log.info("study area clipped to the boundary layer")
    return area


def clip(gdf: gpd.GeoDataFrame, area: gpd.GeoDataFrame, exact: bool = False) -> gpd.GeoDataFrame:
    if gdf is None or len(gdf) == 0:
        return gdf
    gdf = gdf.to_crs(area.crs)
    if exact:
        out = gpd.clip(gdf, area)
    else:
        poly = area.geometry.iloc[0]
        out = gdf[gdf.intersects(poly)]
    return out[~out.geometry.is_empty & out.geometry.notna()].copy()


def xy(gdf: gpd.GeoDataFrame) -> np.ndarray:
    """N x 2 array of point coordinates (representative points for non-points)."""
    geoms = gdf.geometry
    if not (geoms.geom_type == "Point").all():
        geoms = geoms.representative_point()
    return np.c_[geoms.x.to_numpy(), geoms.y.to_numpy()]


def nearest(src_xy: np.ndarray, dst_xy: np.ndarray, k: int = 1):
    """Distances and indices of the k nearest dst points for every src point."""
    tree = cKDTree(dst_xy)
    d, i = tree.query(src_xy, k=k)
    return d, i


def distance_to_lines(points_xy: np.ndarray, lines: gpd.GeoDataFrame, max_dist: float = 5000.0) -> np.ndarray:
    """Distance from each point to the nearest line/polygon boundary (metres). NaN-safe."""
    if lines is None or len(lines) == 0:
        return np.full(len(points_xy), max_dist)
    pts = gpd.GeoSeries(gpd.points_from_xy(points_xy[:, 0], points_xy[:, 1]), crs=lines.crs)
    joined = gpd.sjoin_nearest(gpd.GeoDataFrame(geometry=pts), lines[["geometry"]], how="left",
                               max_distance=max_dist, distance_col="dist")
    d = joined.groupby(level=0)["dist"].min().reindex(range(len(points_xy)))
    return d.fillna(max_dist).to_numpy()


def cluster_points(xy_arr: np.ndarray, radius: float) -> np.ndarray:
    """Union-find clustering: points closer than radius share a label."""
    n = len(xy_arr)
    parent = np.arange(n)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    if n:
        for a, b in cKDTree(xy_arr).query_pairs(radius):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra
    roots = np.array([find(i) for i in range(n)])
    _, labels = np.unique(roots, return_inverse=True)
    return labels


@lru_cache(maxsize=8)
def _transformer(src: str, dst: str):
    from pyproj import Transformer
    return Transformer.from_crs(src, dst, always_xy=True)


def transform_xy(x, y, src: str, dst: str):
    return _transformer(src, dst).transform(x, y)


def to_wgs84(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    return gdf.to_crs("EPSG:4326")


def ensure_series(x) -> pd.Series:
    return x if isinstance(x, pd.Series) else pd.Series(x)
