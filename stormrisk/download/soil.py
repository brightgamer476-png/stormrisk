"""SoilGrids 2.0 sand and clay (g/kg, 250 m) through ISRIC's WCS. The runoff step turns them into
hydrologic soil groups (USDA texture -> A/B/C/D)."""
from __future__ import annotations

from stormrisk import log
from stormrisk.download.common import bbox_buffered, fetch, raw_dir

WCS = "https://maps.isric.org/mapserv"


def download_soil(cfg, force: bool = False, depth: str = "0-5cm") -> None:
    b = bbox_buffered(cfg, 0.05)
    d = raw_dir(cfg, "soil")
    for prop in ("sand", "clay"):
        params = [("map", f"/map/{prop}.map"), ("SERVICE", "WCS"), ("VERSION", "2.0.1"), ("REQUEST", "GetCoverage"),
                  ("COVERAGEID", f"{prop}_{depth}_mean"), ("FORMAT", "image/tiff"),
                  ("SUBSET", f"long({b[0]},{b[2]})"), ("SUBSET", f"lat({b[1]},{b[3]})"),
                  ("SUBSETTINGCRS", "http://www.opengis.net/def/crs/EPSG/0/4326"),
                  ("OUTPUTCRS", "http://www.opengis.net/def/crs/EPSG/0/4326")]
        fetch(WCS, d / f"soilgrids_{prop}_{depth}.tif", force=force, params=params)
    log.info("soil texture ready (values are g/kg); the runoff step converts it to soil groups")
