"""The raw-data layout: one folder per dataset, what goes in it, and CSV templates.

`python -m stormrisk init` writes a README.txt into every folder of data/raw and the CSV
templates into data/templates. docs/DATA_GUIDE.md explains each layer in more depth.
"""
from __future__ import annotations

from pathlib import Path

# folder -> (what it is, accepted formats, where to get it, how it is used)
LAYERS: dict[str, dict[str, str]] = {
    "boundary": dict(
        what="Optional city boundary polygon. Everything is clipped to it (otherwise the bbox in config is used).",
        formats="KML / KMZ / GeoJSON / Shapefile / GeoPackage",
        get="Union of the ward map works; or the Greater Bengaluru Authority boundary when published.",
        used="Clipping all layers."),
    "dem": dict(
        what="Elevation model GeoTIFF(s). Several tiles are mosaicked automatically.",
        formats="GeoTIFF",
        get="python -m stormrisk download dem   (Copernicus GLO-30, free). Better: KSRSAC K-GIS DEM tiles by letter.",
        used="Low points, slopes, flow directions, upstream catchments, HAND."),
    "landcover": dict(
        what="Land-cover GeoTIFF. Codes are mapped to curve numbers through config/landcover_classes.csv.",
        formats="GeoTIFF",
        get="python -m stormrisk download landcover   (ESA WorldCover 2021, 10 m). Or ISRO Bhuvan LULC (add its codes to the table).",
        used="How much rain soaks in or runs off (curve number), paved share upstream."),
    "soil": dict(
        what="Hydrologic soil group raster named hsg*.tif (values 1-4 = A-D), OR SoilGrids sand*.tif + clay*.tif.",
        formats="GeoTIFF",
        get="python -m stormrisk download soil   (SoilGrids sand/clay -> soil group). If empty, runoff.default_hsg is used.",
        used="Soil group for the curve number."),
    "canopy": dict(
        what="Optional canopy height GeoTIFF (metres).",
        formats="GeoTIFF",
        get="python -m stormrisk download canopy   (Meta/WRI global canopy height, 1 m).",
        used="Fills gaps where the tree census is missing trees."),
    "wards": dict(
        what="Ward polygons with a name column.",
        formats="KML / GeoJSON / Shapefile",
        get="python -m stormrisk download opencity --only wards  (BBMP 2023, 225 wards). Add GBA corporation wards when published.",
        used="Ward-level validation against complaint counts; optional runoff 'areas'."),
    "roads": dict(
        what="Road centre lines. OSM 'highway' tags are understood (primary, residential, ...).",
        formats="GeoJSON / KML / Shapefile / GeoPackage",
        get="python -m stormrisk download osm",
        used="~100 m road segments for tree-fall and combined risk; underpasses (tunnel=yes)."),
    "drains": dict(
        what="Storm-water drain lines (primary/secondary/tertiary) and streams.",
        formats="KML / GeoJSON / Shapefile",
        get="python -m stormrisk download opencity --only drains  (BBMP 2022 drain maps) and download osm (waterways).",
        used="Burned into the DEM so flow follows drains; distance-to-drain feature."),
    "lakes": dict(
        what="Lake / tank polygons.",
        formats="KML / GeoJSON / Shapefile",
        get="python -m stormrisk download osm  (natural=water).",
        used="Distance-to-lake feature, map display."),
    "flood_spots": dict(
        what="Known flooding spots. Put EVERY list here (KSRSAC vulnerable points, flood-prone locations, low-lying areas, "
             "traffic-police 137 spots, your own). They are merged; points closer than spots.merge_radius_m become one spot.",
        formats="KML / CSV (name, lat, lon, source) / GeoJSON. Polygons become their centre point.",
        get="python -m stormrisk download opencity --only flood_spots ; traffic police list by letter.",
        used="The units of the waterlogging model."),
    "gauges": dict(
        what="Rain gauge locations with an id that matches the rainfall files.",
        formats="CSV (gauge_id, name, lat, lon) / KML",
        get="python -m stormrisk download opencity --only gauges (KSNDMC telemetric gauge locations).",
        used="Nearest gauge for every spot and area."),
    "rainfall": dict(
        what="Rain time series. Long format (gauge_id, timestamp, rain_mm) or wide (timestamp + one column per gauge). "
             "15-minute ideal; hourly works. Cumulative-since-08:30 series are detected and converted.",
        formats="CSV / Excel",
        get="KSNDMC by letter (15-min history). Coarse stop-gap: python -m stormrisk download weather-history",
        used="Storm detection, rain features, runoff per storm."),
    "imd_rainfall": dict(
        what="IMD 0.25-degree daily gridded rainfall, one file per year (ind<year>_rfp25.nc). Gauge-based daily totals; "
             "the rain step scales each day of the rainfall/ series to them (config rain.imd_correction).",
        formats="NetCDF from IMD Pune (as downloaded)",
        get="python -m stormrisk download imd-rainfall  (or imdpune.gov.in/cmpg/Griddata/Rainfall_25_NetCDF.html)",
        used="Corrects daily rain totals before storm detection; log in layers/rain_imd_scaling.parquet."),
    "wind_stations": dict(
        what="Weather station locations for wind.",
        formats="CSV (station_id, name, lat, lon) / KML",
        get="KSNDMC by letter (12 city weather stations).",
        used="Nearest wind station for every road segment."),
    "wind": dict(
        what="Wind gust series: station_id, timestamp, gust_kmh (or gust_ms).",
        formats="CSV",
        get="KSNDMC by letter. Coarse stop-gap: download weather-history (ERA5 gusts).",
        used="Tree-fall model."),
    "waterlogging_events": dict(
        what="TRAINING LABELS for module 1: one row per report of a flooded spot. timestamp or date, lat/lon (or spot_id), source.",
        formats="CSV (see data/templates/waterlogging_events.csv)",
        get="Traffic police ASTraM logs (letter/RTI), news archives, your rainy-day field checks.",
        used="Positive labels; negatives come from label_sources coverage."),
    "treefall_events": dict(
        what="TRAINING LABELS for module 3: one row per fallen tree with a location.",
        formats="CSV (see data/templates/treefall_events.csv)",
        get="Forest-cell / corporation logs by RTI, ASTraM tree-fall incidents, news.",
        used="Segment-level tree-fall labels."),
    "label_sources": dict(
        what="When each label source was actively recording, and how much its silence means 'no event'.",
        formats="CSV: source, start_date, end_date, negative_weight",
        get="You write this. Example: traffic_police logs for May-June 2024 -> negative_weight 1.0; news -> 0.3.",
        used="Turns 'no report' into a weighted negative only when someone was watching."),
    "trees": dict(
        what="Tree census: species, girth, height, canopy, health, location.",
        formats="KMZ / KML / ZIP / CSV",
        get="python -m stormrisk download opencity --only trees  (KSRSAC census on OpenCity, July 2026).",
        used="Tree features per road segment, pruning list."),
    "complaints": dict(
        what="City grievance records (BBMP format: Complaint ID, Category, Sub Category, Grievance Date, Ward Name, ...).",
        formats="CSV (one per year is fine)",
        get="python -m stormrisk download opencity --only complaints  (Feb 2020 - Jun 2025).",
        used="Ward-level validation across six seasons; ward-level tree-fall counts."),
    "buildings": dict(
        what="Building footprints with area.",
        formats="GeoParquet / GeoJSON / CSV with WKT",
        get="python -m stormrisk download buildings  (Google Open Buildings v3).",
        used="Roof areas for rain-capture candidates."),
    "public_sites": dict(
        what="Public buildings and open spaces (parks, playgrounds, schools, offices) with a 'kind' column.",
        formats="GeoJSON / KML / CSV",
        get="python -m stormrisk download osm  (amenity / leisure / landuse tags).",
        used="Rain-capture candidates (recharge wells in open spaces, public roofs)."),
    "rwh_existing": dict(
        what="Buildings that already have rainwater harvesting (points or addresses with lat/lon).",
        formats="CSV / GeoJSON",
        get="BWSSB by letter or RTI.",
        used="These buildings are skipped by the planner."),
    "groundwater": dict(
        what="Groundwater well levels over time: well_id, lat, lon, date, depth_to_water_m.",
        formats="CSV",
        get="CGWB / India-WRIS (free) or CGWB SWR office by letter.",
        used="Bonus for recharge sites where groundwater is falling."),
    "root_concrete": dict(
        what="Field sample of how much soil around tree roots is concreted (percent), with location.",
        formats="CSV (lat, lon, concrete_pct, date)",
        get="Your field survey (a phone + a form is enough).",
        used="Tree-fall feature (missing segments are filled from imagery)."),
    "depots": dict(
        what="Possible crew staging points (ward offices, fire stations, BBMP depots).",
        formats="CSV (name, kind, lat, lon) / KML",
        get="Ward office list or OSM.",
        used="Crew planner. If empty, points along main roads are used."),
}

TEMPLATES: dict[str, list[list[str]]] = {
    "gauges.csv": [
        ["gauge_id", "name", "lat", "lon"],
        ["TRG_EXAMPLE_1", "Example hobli gauge (delete this row)", "12.9700", "77.5900"],
    ],
    "rainfall_long.csv": [
        ["gauge_id", "timestamp", "rain_mm"],
        ["TRG_EXAMPLE_1", "2024-05-12 18:00", "0.0"],
        ["TRG_EXAMPLE_1", "2024-05-12 18:15", "6.5"],
        ["TRG_EXAMPLE_1", "2024-05-12 18:30", "14.0"],
    ],
    "rainfall_wide.csv": [
        ["timestamp", "TRG_EXAMPLE_1", "TRG_EXAMPLE_2"],
        ["2024-05-12 18:00", "0.0", "0.5"],
        ["2024-05-12 18:15", "6.5", "3.0"],
    ],
    "wind_stations.csv": [
        ["station_id", "name", "lat", "lon"],
        ["AWS_EXAMPLE_1", "Example weather station (delete this row)", "12.9700", "77.5900"],
    ],
    "wind_gusts.csv": [
        ["station_id", "timestamp", "gust_kmh"],
        ["AWS_EXAMPLE_1", "2024-05-12 18:00", "54"],
    ],
    "flood_spots.csv": [
        ["name", "lat", "lon", "source", "underpass"],
        ["Example junction (delete this row)", "12.9700", "77.5900", "traffic_police", "0"],
    ],
    "waterlogging_events.csv": [
        ["timestamp", "date", "lat", "lon", "spot_id", "source", "depth_cm", "notes"],
        ["2024-05-12 19:40", "", "12.9700", "77.5900", "", "traffic_police", "30", "example row, delete"],
        ["", "2024-05-13", "12.9710", "77.5905", "", "news", "", "date only is fine for news reports"],
    ],
    "treefall_events.csv": [
        ["timestamp", "date", "lat", "lon", "source", "species", "girth_cm", "notes"],
        ["2024-05-12 20:10", "", "12.9700", "77.5900", "rti_forest_cell", "Gulmohar", "180", "example row, delete"],
    ],
    "label_sources.csv": [
        ["source", "applies_to", "start_date", "end_date", "negative_weight", "description"],
        ["traffic_police", "waterlogging", "2024-05-01", "2024-06-30", "1.0", "ASTraM logs: if they logged nothing at a spot, it most likely did not flood"],
        ["news", "both", "2020-01-01", "2025-12-31", "0.3", "news covers only big events: silence is weak evidence"],
        ["field_check", "waterlogging", "2026-10-01", "2026-12-31", "1.0", "our own rainy-day checks"],
        ["rti_forest_cell", "treefall", "2025-06-20", "2026-06-30", "1.0", "corporation forest-cell tree-fall logs received by RTI"],
    ],
    "rwh_existing.csv": [
        ["lat", "lon", "address", "source"],
        ["12.9700", "77.5900", "Example building (delete this row)", "BWSSB"],
    ],
    "groundwater_levels.csv": [
        ["well_id", "lat", "lon", "date", "depth_to_water_m"],
        ["CGWB_EXAMPLE", "12.9700", "77.5900", "2024-05-01", "18.4"],
    ],
    "root_concrete_sample.csv": [
        ["lat", "lon", "concrete_pct", "date", "notes"],
        ["12.9700", "77.5900", "80", "2026-11-02", "trunk ringed by concrete, example row"],
    ],
    "depots.csv": [
        ["name", "kind", "lat", "lon"],
        ["Example ward office (delete this row)", "ward_office", "12.9700", "77.5900"],
    ],
    "public_sites.csv": [
        ["name", "kind", "lat", "lon"],
        ["Example park (polygons are better: use GeoJSON/KML)", "park", "12.9700", "77.5900"],
    ],
}


def write_layout(raw_dir: Path, templates_dir: Path) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    for layer, info in LAYERS.items():
        d = raw_dir / layer
        d.mkdir(parents=True, exist_ok=True)
        text = (f"{layer}\n{'=' * len(layer)}\n\nWhat:    {info['what']}\nFormats: {info['formats']}\n"
                f"Get it:  {info['get']}\nUsed for: {info['used']}\n\n"
                "Drop the files in this folder. Any file name works. See docs/DATA_GUIDE.md.\n")
        (d / "README.txt").write_text(text, encoding="utf-8")
    templates_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in TEMPLATES.items():
        with open(templates_dir / name, "w", encoding="utf-8", newline="") as f:
            import csv
            csv.writer(f).writerows(rows)
