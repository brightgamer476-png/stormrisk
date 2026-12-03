# Bengaluru Storm Risk

Predicts, before a storm, which Bengaluru roads will be blocked by **waterlogging** or **fallen trees**,
shows **where the flood water comes from**, and ranks **where capturing rain cuts flooding the most**.
Runs on open and government data only, so any Indian city can repeat it.

Three connected modules:

1. **Waterlogging prediction** — probability that each known flooding spot goes under water in a storm,
   from rain at the nearest gauge, physics-based inflow and the spot's terrain.
2. **Runoff and rain-capture planner** — how much water each area sends to each spot (SCS Curve Number +
   D8 flow routing), and which roofs / open spaces to use for harvesting or recharge within a budget.
3. **Tree-fall prediction** — probability that each ~100 m road segment loses a tree, from wind, rain,
   tree size, species, health and concrete around roots.

The two hazards merge into one road-blockage risk: `P_blocked = 1 - (1 - P_water)(1 - P_tree)`.

> **Build status.** Complete first version. Part 1 = data layer, downloaders, demo city, terrain, runoff and
> rain-capture planner. Part 2 = the two ML models, evaluation, combined risk, crews, live forecast risk.
> Part 3 = the web app (map, spot pages, storm replay, runoff map, rain-capture planner, crews, citizen
> reports, Telegram alerts), the API behind it and the Supabase export. What every screen does and who it is
> for: **[docs/FEATURES.md](docs/FEATURES.md)**.

---

## Quick start (Windows, PowerShell)

```powershell
# 1. Python 3.11 or 3.12 from python.org (tick "Add python.exe to PATH")
cd C:\Users\<you>\stormrisk
python -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt

# 2. Build real Bengaluru: download the open data (about 1 GB, ten minutes), then every step (about 20 minutes;
#    most of it is training the tree-fall model on 250,000 tree-lined road stretches)
python -m stormrisk download all          # includes IMD daily gridded rainfall (corrects the rain amounts)
python -m stormrisk download canopy
python -m stormrisk all

# 3. See what was built and what to run next
python -m stormrisk status
python -m pytest -q                 # unit tests

# 4. Open the app
python -m stormrisk serve           # then open http://127.0.0.1:8000 in a browser
```

`project.mode` in `config/config.yaml` is `real`. The synthetic demo city (about two minutes, no downloads)
still works with `--mode demo` on any command: `python -m stormrisk all --mode demo`, then
`python -m stormrisk serve --mode demo`.

macOS / Linux: same commands with `source .venv/bin/activate`.

The zip already contains the built web app (`web/dist`), so step 4 needs no Node.js. To change the app
itself, install Node.js 18+ and:

```powershell
cd web
npm install
npm run dev        # live-reloading app on http://localhost:5173 (keep `python -m stormrisk serve` running too)
npm run build      # rebuild web/dist when you are done; `serve` then shows your version
```

To open the app from your phone on the same Wi-Fi: `python -m stormrisk serve --host 0.0.0.0`, then browse
to `http://<your laptop's IP>:8000`.

### If Windows blocks a file

`DLL load failed ... An Application Control policy has blocked this file` means Windows 11 **Smart App
Control** (or a company app-control policy) refused to load an unsigned program file inside a Python
package. On this project it hits `rasterio` (reads and writes the maps) and `numba` (speeds up terrain).

* **The app still runs.** `serve` needs neither package, so it works on data that is already built.
* **Rebuilding the data** (`download`, `terrain`, `runoff`, `plan`, `export`, `all`) needs `rasterio`.
  Either build on a PC without the block and copy `data\processed\` across, or turn Smart App Control off
  in Windows Security > App & browser control > Smart App Control settings. Read Microsoft's note there
  first: on many Windows 11 versions it cannot be turned back on without resetting Windows.
* Without `numba` the terrain step falls back to plain Python and is much slower, but works.

## Going from demo to real Bengaluru

```powershell
python -m stormrisk init                      # creates data\raw\<dataset>\ folders with READMEs
python -m stormrisk download all --mode real  # OpenCity, Copernicus DEM, WorldCover, SoilGrids, OSM, Open-Meteo
python -m stormrisk download buildings --mode real   # large
python -m stormrisk status --mode real        # what is still missing
```

With only the public downloads, `python -m stormrisk all --mode real` already builds a working prototype of
the real city: the map, terrain, drains, flood spots, census trees, ward complaints and Open-Meteo / ERA5
weather are real, and because no open record of past floods and tree falls exists, the `simulate` step
invents that incident history from the real weather, terrain, trees and ward complaints (files named
`simulated_reports.csv`, labelled as simulated in the app). Never report numbers trained on it.

Then drop the data that comes by letter/RTI into its folder (rainfall, wind, waterlogging and tree-fall
reports, label coverage), run `python -m stormrisk simulate --remove` — exact formats in **[docs/DATA_GUIDE.md](docs/DATA_GUIDE.md)**, training and
reading the results in **[docs/TRAINING_GUIDE.md](docs/TRAINING_GUIDE.md)** — and run
`python -m stormrisk all --mode real`, or set `project.mode: real` in `config/config.yaml` once and drop
the flag.

## Commands

| Command | What it does | Output (in `data/processed/<mode>/`) |
|---|---|---|
| `init` | Folder per dataset + CSV templates | `data/raw/*/README.txt`, `data/templates/*.csv` |
| `demo` | Generate the synthetic test city | `data/demo/raw`, `data/demo/truth` |
| `inspect <file> --layer L` | Look inside any raw file, show column matching | console |
| `download <what>` | Public data into `data/raw` (`imd-rainfall` = IMD 0.25° daily gridded rainfall, free) | raw files |
| `prepare` | Raw files -> clean standard layers (spots merged, 100 m road segments, trees matched to species) | `layers/*.parquet` |
| `terrain` | Fill, D8 flow, accumulation, HAND, depressions, flowlines, hillshade | `terrain/` |
| `runoff` | Curve numbers, water-to-spot matrix, spot hydro features, design-storm runoff by area | `runoff/` |
| `plan --budget 5e7` | Rain-capture sites within a budget, before/after inflow per spot, budget curve | `planner/` |
| `status` | What data is present, what is built, what to run next | console |
| `storms` | Detect storms; rain at every spot, water reaching every spot, gusts per station | `storms/` |
| `labels` | Positives + coverage-weighted negatives; unmatched reports (new spot candidates); ward complaint counts | `labels/` |
| `train [waterlogging\|treefall]` | LightGBM + logistic + baselines, storm-grouped and season CV, bootstrap CIs, SHAP, spot thresholds, nowcast lead time | `models/`, `reports/<mode>/` |
| `evaluate` | `reports/<mode>/REPORT.md` with tables, figures and the paper's concluding sentence filled in | `reports/<mode>/` |
| `predict --rain-mm 60 --gust-kmh 60` | Risk for a what-if storm: every spot, every road segment, combined | `risk/` |
| `crews --pumps 6 --tree-teams 6` | Pump and tree-team staging, pre-monsoon pruning list | `crews/` |
| `live` | Open-Meteo forecast -> risk now, +1, +3, +6 h | `live/` |
| `export` | Map layers and summaries the web app reads (GeoJSON in WGS84, hillshade image) | `web/` |
| `serve [--host 0.0.0.0] [--port 8000]` | The web app and its API (`/docs` lists every endpoint) | console |
| `alerts [--who] [--dry-run]` | Telegram messages to people whose route spots cross their threshold | `alerts/` |
| `citizen` | Copy reports from the app's Report screen into the training-label folders | `data/raw/*_events/` |
| `push-db` | Upload spots, segments, storms, labels, live risk and reports to Supabase/PostGIS | database |
| `all` | Every step in order (ends with `export`) | everything |
| `rebuild-rain` | After new rain, wind or report files: rain, storms, (simulate,) labels, train, plan, crews, evaluate, export. Keeps terrain and runoff, so it runs where Windows blocks rasterio (~20 min) | everything except terrain / runoff |
| `timeseries` | Only the rain / wind / reports / complaints half of `prepare` | `layers/rain_15min` etc. |

Add `--mode real` or `--mode demo` to any command to override the config.

## Folder map

```
config/            config.yaml + lookup tables (curve numbers, land cover, species, rain-capture costs, column aliases, OpenCity links)
data/raw/          YOUR data, one folder per dataset (see docs/DATA_GUIDE.md)
data/templates/    CSV templates for tables you write yourself (labels, coverage, gauges ...)
data/demo/         synthetic city (raw/ = example files, truth/ = hidden processes)
data/processed/    everything the pipeline builds, per mode
stormrisk/         the Python package (io, download, demo, hydro, planner, rain, labels, features, models, risk, export)
web/               the React + MapLibre app (src/) and its built copy (dist/)
db/                schema.sql for Supabase/PostGIS
docs/              DATA_GUIDE, METHODS (paper-ready), TRAINING_GUIDE, FEATURES
tests/             pytest unit tests
```

## Important

* **Demo numbers are not results.** The demo city exists to run and debug the pipeline. Never put a demo
  number in the paper.
* **Planner costs are placeholders** (`config/rwh_options.csv`) until the KSCST Rainwater Harvesting Cell /
  BWSSB give real unit costs and recharge capacities.
* **Speed.** Real Bengaluru (~2.3 M cells at 30 m) takes a few minutes per step with `numba` installed;
  without numba the terrain step falls back to plain Python and is much slower.
* **Credits / licences** for every dataset are listed at the end of `docs/DATA_GUIDE.md`. The street map
  is OpenFreeMap (OpenStreetMap data); with no internet the app falls back to the terrain view by itself.
* **Renaming.** The working name lives in one place: `project.title` in `config/config.yaml` (the app, the
  report and the alerts all read it).
