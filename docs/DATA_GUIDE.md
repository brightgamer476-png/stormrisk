# Data guide: what goes where, in what format, and how to add training data

Everything you collect goes into **`data/raw/<dataset>/`**, one folder per dataset. Any file name works,
several files per folder are merged, and the readers cope with messy government files (KML/KMZ/ZIP/CSV/
Excel/GeoJSON/Shapefile/GeoPackage/GeoParquet/GeoTIFF). Each folder has a `README.txt` saying what it
wants. `data/templates/` has a CSV template, with example rows, for every table you write yourself.

Two commands help at every stage:

```powershell
python -m stormrisk status                                  # which datasets are in place, what to run next
python -m stormrisk inspect data\raw\trees\census.kmz --layer trees   # look inside a file, see column matching
```

If `inspect` shows a needed column as `(not found)`, add the file's column name to
`config/column_aliases.yaml` under that layer (matching ignores case, spaces and punctuation).

The demo city (`python -m stormrisk demo`) writes every dataset in exactly these formats into
`data/demo/raw/`. When in doubt, open the demo file of the same folder and copy its layout.

---

## 1. Base layers (download now)

| Folder | What | Command / source | Notes |
|---|---|---|---|
| `dem` | Elevation GeoTIFF(s) | `download dem` (Copernicus GLO-30) | GLO-30 is a *surface* model (rooftops, tree tops). If KSRSAC shares K-GIS DEM tiles, or you get FABDEM, put them here and remove the Copernicus tiles. Tiles are mosaicked automatically. |
| `landcover` | Land-cover GeoTIFF | `download landcover` (ESA WorldCover 2021, 10 m) | Codes map to curve numbers in `config/landcover_classes.csv`. For ISRO Bhuvan LULC, add its codes to that table. |
| `soil` | `hsg*.tif` (1-4 = A-D) **or** `*sand*.tif` + `*clay*.tif` | `download soil` (SoilGrids 2.0) | Texture is converted to soil groups. Without soil data, `runoff.default_hsg` (C) is used everywhere. |
| `roads` | Road lines | `download osm` | OSM `highway`, `lanes`, `width`, `tunnel`, `layer` tags are used (tunnel = underpass). |
| `drains` | Drain lines | `download opencity --only drains` + `download osm` | BBMP 2022 primary/secondary/tertiary maps. Burned 4 m into the DEM. |
| `lakes` | Lake polygons | `download osm` | Treated as storage (not counted as road depressions). |
| `flood_spots` | Known flood spots | `download opencity --only flood_spots` | KSRSAC vulnerable points, flood-prone locations, low-lying areas. **Add the traffic-police list of 137 spots here too** (CSV: name, lat, lon, source, underpass). All lists are merged; points within 75 m become one spot. |
| `gauges` | Rain gauge locations | `download opencity --only gauges` | KSNDMC telemetric gauges. The ids/names must match the rainfall files (matching ignores case and punctuation). |
| `trees` | Tree census | `download opencity --only trees` | July 2026 census ZIP. Species are matched to `config/species_traits.csv`; add unmatched names there (the `prepare` log tells you what share is unmatched). |
| `complaints` | City grievance CSVs | `download opencity --only complaints` | 2020 to June 2025, BBMP format. Ward-level only. |
| `wards` | Ward polygons | `download opencity --only wards` | BBMP 2023 (225 wards). Add GBA corporation wards when published. |
| `buildings` | Building footprints | `download buildings` (Google Open Buildings v3) | Large download; keeps footprints >= 50 m2. |
| `public_sites` | Parks, playgrounds, schools, offices | `download osm` | Needs a `kind` column (park, playground, school, government ...). |
| `canopy` | Canopy height GeoTIFF | `download canopy` (Meta/WRI, 1 m -> 5 m) | Optional. Fills gaps where the census missed trees. |
| `groundwater` | Well levels | India-WRIS / CGWB | CSV: `well_id, lat, lon, date, depth_to_water_m`. Gives the recharge bonus. |
| `boundary` | City boundary polygon | optional | Without it, the bbox in `config.yaml` is used. |
| `imd_rainfall` | IMD daily gridded rainfall, `ind<year>_rfp25.nc` | `download imd-rainfall` (IMD Pune, 0.25 degree, free) | Gauge-based daily totals (24 h ending 08:30 IST). The rain step scales each day of the `rainfall/` series to them (see below). About 25 MB per year; IMD publishes each year some months after it ends. |

`download all` runs opencity, dem, landcover, soil, osm, weather-history and imd-rainfall in one go.

## 2. Data that comes by letter or RTI

| Folder | Format | From |
|---|---|---|
| `rainfall` | **Long**: `gauge_id, timestamp, rain_mm` **or wide**: `timestamp` + one column per gauge. 15-minute ideal; hourly works. | KSNDMC (letter; student-internship route as a fallback) |
| `wind_stations` + `wind` | Stations: `station_id, name, lat, lon`. Series: `station_id, timestamp, gust_kmh` (or `gust_ms`). | KSNDMC (12 city weather stations) |
| `waterlogging_events` | see section 3 | Traffic police ASTraM logs (letter/RTI), news, field checks |
| `treefall_events` | see section 3 | Corporation forest cells (RTI), ASTraM tree-fall incidents, news |
| `rwh_existing` | `lat, lon, address, source` | BWSSB |
| `root_concrete` | `lat, lon, concrete_pct, date, notes` | Your field survey |
| `depots` | `name, kind, lat, lon` | Ward offices / fire stations (for the crew planner) |

Rainfall details the reader handles for you:
* **Cumulative series.** KSNDMC gauges often report rain accumulated since 08:30 IST. With
  `rain.cumulative: auto` the reader detects series that only rise within a met day and converts them to
  amounts per interval.
* **Dates.** ISO (`2024-05-12 18:30`) and day-first (`12-05-2024 18:30`) both work (`rain.dayfirst`).
* **Coarse stop-gap.** `download weather-history` writes Open-Meteo ERA5 hourly rain and gusts on a 0.1
  degree lattice as pseudo-gauges (`OM_...`). Use it to get the pipeline running; ERA5 cannot see
  spot-scale cloudbursts, so final results need KSNDMC data. Delete the `OM_*` files when KSNDMC arrives.
* **IMD daily correction.** With files in `imd_rainfall/` and `rain.imd_correction: true`, every rain series
  keeps its own 15-minute pattern but each IMD day (24 h ending 08:30 IST) is scaled to IMD's total at the
  gauge's location: factor = IMD / series, only when the series has at least `rain.imd_min_series_mm` (1 mm)
  that day, capped at `rain.imd_max_factor` (10). Days the series shows dry are left alone (nothing says when
  that rain fell). Every day's factor is logged in `layers/rain_imd_scaling.parquet`, the summary in
  `layers/rain_imd.json`. With real KSNDMC 15-minute gauges, set `imd_correction: false` (gauges beat a 27 km grid).
* **Other IMD data.** Hourly station rainfall (Bengaluru City, HAL, KIA and IMD automatic stations) comes from the
  IMD Data Service Portal (dsp.imdpune.gov.in; registration, guide's letter, usually chargeable): put it in
  `rainfall/` with the stations in `gauges/`. Live station readings and nowcasts need an IMD API key
  (city.imd.gov.in/citywx/api_request.php). IMD does not publish terrain, slope, land cover or soil.

## 3. Training labels: how to insert them

### 3a. Waterlogging reports -> `data/raw/waterlogging_events/*.csv`

One row per report that a place was flooded. Template: `data/templates/waterlogging_events.csv`.

| Column | Required | Meaning |
|---|---|---|
| `timestamp` | one of timestamp/date | When it was reported, e.g. `2024-05-12 19:40` |
| `date` | " | Date only (news stories) e.g. `2024-05-13`. Matched to the biggest storm that day. |
| `lat`, `lon` | yes, unless spot_id | Where. Matched to the nearest spot within `labels.match_radius_m` (300 m). |
| `spot_id` | optional | If you know the spot (ids are in `data/processed/<mode>/layers/spots.parquet`). |
| `source` | yes | `traffic_police`, `news`, `field_check`, ... must match a row in `label_sources`. |
| `depth_cm`, `notes` | optional | Kept for the record. |

Reports that match no spot are written to `data/processed/<mode>/labels/unmatched_waterlogging.csv`:
these are **candidate new flood spots**. If a place keeps appearing there, add it to `flood_spots/`.

### 3b. Tree-fall reports -> `data/raw/treefall_events/*.csv`

`timestamp` or `date`, `lat`, `lon`, `source`, optional `species`, `girth_cm`, `notes`.
Template: `data/templates/treefall_events.csv`. Each is matched to the nearest ~100 m road segment within
`labels.treefall_match_radius_m` (40 m).

### 3c. Label coverage -> `data/raw/label_sources/label_sources.csv`  (important)

"Nobody reported a flood" only means "no flood" if someone was watching. This file says **who was
watching when**, and how much their silence counts:

| source | applies_to | start_date | end_date | negative_weight |
|---|---|---|---|---|
| traffic_police | waterlogging | 2024-05-01 | 2024-06-30 | 1.0 |
| news | both | 2020-01-01 | 2025-12-31 | 0.3 |
| field_check | waterlogging | 2026-10-01 | 2026-12-31 | 1.0 |
| rti_forest_cell | treefall | 2025-06-20 | 2026-06-30 | 1.0 |

For every storm and every spot:
* a matched report -> **positive** (weight 1);
* no report, but a source with `negative_weight > 0` was active -> **negative**, weighted by the largest
  active `negative_weight` (silence from the police logs counts fully, silence from the news counts 0.3);
* no source active -> **left out** (unknown, not negative).

Several rows per source are fine (e.g. two separate log periods). `applies_to` is `waterlogging`,
`treefall` or `both`.

### 3c'. No reports yet? A simulated incident history

Until the police logs and RTI replies arrive, `python -m stormrisk simulate` (run automatically by
`all --mode real` when `waterlogging_events/` and `treefall_events/` hold no real files) writes
`simulated_reports.csv` into both folders and `simulated_label_sources.csv` into `label_sources/`. Only the
incidents are invented. Whether a spot floods in a storm follows its real rain and the water routed to it,
its dip depth, height above the drain, underpass flag and paved share upstream; whether a tree falls on a
road follows the real gust, rain and census trees on it. Both are steered by the real BBMP grievances: a
ward that filed more flood or tree-fall complaints after a storm gets more incidents in that storm. The
hidden process is saved in `data/processed/real/simulated/`. Options: `--flood-rate` (share of spot-storms
that flood, default 0.06), `--falls-per-storm` (default 15), `--seed`. Remove the files with
`python -m stormrisk simulate --remove` before adding real reports; `simulate` refuses to mix the two.

### 3d. Ward-level complaints (validation, not training)

Grievance CSVs go in `complaints/` unchanged. Flood and tree-fall complaints are picked by keywords in
`config.yaml -> complaints` (look at the categories first:
`python -m stormrisk inspect data\raw\complaints\grievances_2024.csv --layer complaints`). Pruning
requests are excluded by `exclude_keywords`, because "forest" complaints mix pruning with falls.

### 3e. How many labels are enough?

Rough guide for a usable first model: **>= 150 positive spot-storms over >= 25 storms** for
waterlogging, and **>= 300 tree falls over >= 20 storms** for tree falls. Below that, report the
baseline comparison with wide bootstrap intervals and say so. Field checks during the 2026 rains are the
fastest way to add clean labels: one person, a phone, the spot list, and the `field_check` source.

### 3f. Reports sent from the app

The app's **Report** screen saves each flooded road / fallen tree (location, time, note, optional photo) to
`data/processed/<mode>/citizen/`. They never go into training on their own:

```powershell
python -m stormrisk citizen      # writes data\raw\waterlogging_events\citizen_reports.csv and data\raw\treefall_events\citizen_reports.csv
```

Open those two files, delete every row you could not confirm (the photo name is in `notes`), and save.
Running `citizen` again only adds reports that arrived since; the rows you deleted stay deleted. Citizen
reports are **positives only**: do not give `citizen` a negative weight in `label_sources.csv`, because
nobody watches every spot. If your own team files reports from the app during field checks, change their
`source` to `field_check` in the file so they count with that source's coverage.

## 4. After adding or changing data

```powershell
python -m stormrisk prepare      # re-read raw files
python -m stormrisk terrain      # only if DEM / drains / lakes changed
python -m stormrisk runoff       # only if terrain, land cover, soil, spots or gauges changed
python -m stormrisk storms       # rain / wind / events changed
python -m stormrisk labels
python -m stormrisk train
python -m stormrisk evaluate
```

or simply `python -m stormrisk all --mode real`.

**Only rain, wind or report files changed** (new gauge or IMD files, police logs, checked citizen reports):
`python -m stormrisk rebuild-rain` redoes rain, storms, labels, training, the rain-capture plan, crews, the report and
the app data in one go (about 20 minutes), and simulates the incident history first only while no real reports exist.
It leaves terrain and runoff as built, so it also runs on a PC where Windows Smart App Control blocks rasterio. When
the DEM, drains, land cover, soil, spots or gauge locations change, use `all` instead (on a PC where rasterio loads).

## 5. Licences and credits (put these in the paper and the app footer)

OpenCity data (CC BY-NC-SA 4.0 / ODbL; email opencity@oorvani.in, credit OpenCity, share the paper),
KSRSAC/BBMP/KSNDMC layers via OpenCity, Copernicus DEM GLO-30 (ESA, Copernicus programme),
ESA WorldCover 2021 (CC BY 4.0), SoilGrids 2.0 (ISRIC, CC BY 4.0), OpenStreetMap (ODbL),
Google Open Buildings v3 (CC BY 4.0 / ODbL), Meta/WRI canopy height (CC BY 4.0),
Open-Meteo / ERA5 (CC BY 4.0, Copernicus Climate Change Service), IMD 0.25° daily gridded rainfall (India
Meteorological Department, Pune; cite Pai et al. 2014, MAUSAM 65(1): 1-18).
