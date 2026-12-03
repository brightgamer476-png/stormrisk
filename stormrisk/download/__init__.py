"""Downloaders for public data. Everything lands in data/raw/<dataset>/ (the real-data folders).

python -m stormrisk download opencity      flood spots, drains, gauges, tree census, wards, complaints
python -m stormrisk download dem           Copernicus GLO-30 elevation tiles
python -m stormrisk download landcover     ESA WorldCover 2021 (10 m), clipped to the city
python -m stormrisk download soil          SoilGrids sand + clay -> soil groups
python -m stormrisk download osm           roads, waterways, lakes, parks and public sites (Overpass API)
python -m stormrisk download buildings     Google Open Buildings v3 footprints
python -m stormrisk download canopy        Meta/WRI canopy height (1 m) resampled to 5 m
python -m stormrisk download weather-history   Open-Meteo ERA5 hourly rain + gusts (coarse stop-gap)
python -m stormrisk download imd-rainfall  IMD 0.25-degree daily gridded rainfall (corrects the daily rain totals)
python -m stormrisk download all           all of the above except buildings/canopy (large)
"""
from __future__ import annotations

from stormrisk import log


def run_download(cfg, args) -> None:
    # downloads always go to the REAL raw folder, whatever the mode
    real = cfg.copy_with(project={"mode": "real"})
    what = args.what
    jobs = []
    if what in ("opencity", "all"):
        from stormrisk.download.opencity import download_opencity
        jobs.append(lambda: download_opencity(real, only=args.only, force=args.force, list_slug=args.list))
    if what in ("dem", "all"):
        from stormrisk.download.dem import download_dem
        jobs.append(lambda: download_dem(real, force=args.force))
    if what in ("landcover", "all"):
        from stormrisk.download.landcover import download_landcover
        jobs.append(lambda: download_landcover(real, force=args.force))
    if what in ("soil", "all"):
        from stormrisk.download.soil import download_soil
        jobs.append(lambda: download_soil(real, force=args.force))
    if what in ("osm", "all"):
        from stormrisk.download.osm import download_osm
        jobs.append(lambda: download_osm(real, force=args.force))
    if what == "buildings":
        from stormrisk.download.buildings import download_buildings
        jobs.append(lambda: download_buildings(real, force=args.force))
    if what == "canopy":
        from stormrisk.download.canopy import download_canopy
        jobs.append(lambda: download_canopy(real, force=args.force))
    if what in ("weather-history", "all"):
        from stormrisk.download.weather import download_weather_history
        jobs.append(lambda: download_weather_history(real, args.start, args.end, force=args.force))
    if what in ("imd-rainfall", "all"):
        from stormrisk.download.imd import download_imd_rainfall
        jobs.append(lambda: download_imd_rainfall(real, args.start, args.end, force=args.force))
    for job in jobs:
        try:
            job()
        except Exception as e:  # one failing source should not stop the others
            log.warn(f"download failed: {e}")
