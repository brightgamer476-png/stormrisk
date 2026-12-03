# Handover: Bengaluru Storm Risk

State of the project as of **12 November 2026**, for whoever picks it up next (a person or a new AI chat).
Read this first, then `README.md` (how to run), `docs/FEATURES.md` (every screen), `docs/DATA_GUIDE.md`
(data formats), `docs/METHODS.md` (methods for the paper).

---

## 1. Where things stand

* **The app runs on the real Bengaluru map**, not the demo ward. Default mode is `real`
  (`config/config.yaml -> project.mode`).
* **Real data:** OpenStreetMap roads, Copernicus 30 m elevation, ESA WorldCover land cover, SoilGrids soil,
  KSRSAC flood spots, BBMP drains / wards / tree census, BBMP grievances 2020–2025, Meta canopy height, Google
  building footprints, Open-Meteo / ERA5 hourly weather 2020–2025.
* **Simulated:** only the incident history (which spots flooded, which trees fell in each past storm),
  because no open dated record exists. The app says so everywhere (blue "Prototype" note, Data & method page).
* **Everything is built** (`data/processed/real/`), all models trained, 32 tests pass (rain corrected to IMD since 24 Nov).
* **Information pack for the report / PPT:** `docs/Bengaluru_Storm_Risk_Information_Pack.docx` (numbers,
  sources with trust notes, formulas, results, limitations, references). No screenshots: the user takes those.

## 2. Setting up on this PC (already done) or a new one

* Python **3.12.10**, installed per-user with winget; virtual environment in `.venv`.
  `pip install -r requirements.txt` (includes `httpx2`, needed by the API tests).
* Node.js 24 + npm for the front end: `npm install` and `npm run build` in `web/`.
* PowerShell: activate with `.venv\Scripts\Activate.ps1`; if scripts are blocked, run
  `Set-ExecutionPolicy -Scope Process Bypass` in that window first.
* The project is **not a git repository** (no version history). Consider `git init` before big changes.

### Windows Smart App Control (important on this PC)

Smart App Control is **On (enforcing)**. It blocks two unsigned DLLs: `rasterio` and `numba`.

* `serve` (the app) **works anyway**: rasterio is now imported only inside the functions that read / write
  rasters, which the server never calls.
* **Rebuilding data** (`download`, `prepare`'s raster parts, `terrain`, `runoff`, `plan` candidates,
  `export`, `all`) **needs rasterio** and fails with a clear "Windows blocked a file" message. Options: turn
  Smart App Control off (Windows Security > App & browser control; on many Windows 11 versions it can't be
  turned back on without resetting Windows; the user's decision), or build on another PC and copy
  `data/processed/` across. numba is optional (terrain falls back to slower Python).

## 3. Everyday commands

```powershell
python -m stormrisk serve            # app on http://127.0.0.1:8000 (takes ~20 s to start, first storm ~15 s)
python -m stormrisk status           # what data is present and built
python -m pytest -q                  # 32 tests
python -m stormrisk all              # full real rebuild (~20 min; most of it is tree-fall training)
python -m stormrisk all --mode demo  # the synthetic demo city (2 min, no downloads)
python -m stormrisk rebuild-rain     # after new rain / wind / report files: everything except terrain + runoff
                                     # (~20 min; works on this PC despite Smart App Control)
```

`--mode` now works before or after the command name. Front-end changes: edit `web/src`, then
`npm --prefix web run build` (the server serves `web/dist`).

Deep links work for presentations: `#risk`, `#spots/S0172` (one spot page), `#replay/20200723_1415` (one
storm), `#about`, etc.

## 4. What was done (in order)

1. **Environment:** installed Python 3.12, created `.venv`, installed requirements, added `httpx2`.
2. **Front-end redesign** (`web/src`), judge-friendly and plain:
   * New **Overview** home page; sidebar grouped Predict / Understand / Plan / Take part / More, each item
     with a one-line description; phone layout with a menu drawer and bottom sheet; slim icon rail on tablets.
   * Every screen: intro line, "How to use this screen" tips, numbered steps; **map key on the map**.
   * Ready-made storm presets (from the real storm record in real mode); old rain-gauge widget deleted.
   * Fonts: **Inter** (text) + **Manrope** (headings/numbers), bundled via @fontsource (works offline).
   * Fixes: form buttons no longer submit the Report form; selected card scrolls into view; long names wrap;
     each screen re-fits the map to the city.
3. **Real city build:**
   * Downloaded all public data (~1 GB). OSM now comes from the **Geofabrik Southern India extract**
     (`osm.source: geofabrik`) because the Overpass servers were overloaded; service lanes excluded.
   * New step **`simulate`** (`stormrisk/labels/simulate.py`): invents flood / tree-fall reports from real
     rain, routed inflow, terrain, census trees and canopy, steered by real ward complaints. Writes
     `simulated_reports.csv` into `waterlogging_events/` and `treefall_events/` and
     `simulated_label_sources.csv`; hidden truth in `data/processed/real/simulated/`. `all` runs it
     automatically when no real report files exist; `simulate --remove` deletes them.
   * Export sends **100,000 of 295,608** road stretches to the browser (main roads + side streets near spots
     or with most trees); risk is still computed for all. API returns midpoints so the app can fly to any.
   * Meta now carries `provenance` (real vs simulated, storm quantiles, counts) used by the app.
   * Rain-capture planner now includes **1,396,128 building footprints** (rooftops).
4. **Bugs fixed on real data:** pandas 3 missing-value handling (tree health), read-only arrays, coordinate-less
   files in a folder (KSNDMC station list), ward names with number prefixes (complaint matching 74 → 31
   unmatched), spot names from the KSRSAC "LocationName" column (186 spots were generic), canopy index
   key names, slow per-segment canopy loop (now vectorised), tree-size baseline uses canopy when girth missing.
5. **Smart App Control workaround** (section 2) and clearer import-error messages in `stormrisk/cli.py`.
6. **Docs:** README, DATA_GUIDE (simulate section, Smart App Control), FEATURES updated; information pack docx.
7. **13 Nov 2026:** the Route alerts screen now asks for a mobile number ("Connect SMS"). It is a placeholder:
   nothing is saved or sent yet. The Telegram sender is still in the code and in the docs. No screen shows
   `python -m stormrisk ...` commands any more (they live in README / docs only); API error messages now
   point to README.md.
8. **14 Nov 2026:** `Proof of sources/` holds every formula's source paper or manual (PDF, named after the
   source) with a captioned PNG snapshot of the exact formula, every received data file copied from `data/raw`
   under its source's name, and `Sources index.xlsx` (links, licences, record counts, SHA-256 fingerprints, and
   the sources that could not be downloaded). Simulated incident files are left out on purpose.
   Found while doing it: TR-55 Appendix A puts **sandy loam in soil group A**, but `TEXTURE_HSG` in
   `stormrisk/hydro/runoff.py` put it in B.
9. **15 Nov 2026:** `TEXTURE_HSG` fixed to TR-55 (sandy loam -> A; test added). In the SoilGrids box this moves
   11% of soil cells from B to A (Bengaluru has no other B soils), which lowers their curve numbers.
   **The built data in `data/processed/real/` still uses the old mapping**: rebuild with `python -m stormrisk all`
   (needs rasterio, so not on this PC while Smart App Control is on), then update the numbers in the docs and the
   information pack (e.g. "Soil groups for Bengaluru: B 19%, C 81%" becomes about A 19%, C 81%).
10. **23 Nov 2026:** the papers folder is now `Proof of sources/1 Formulas by feature/`: every PDF and snapshot is
    named `<Feature> - <formula> - (<Source>)`, with features = app screens (Storm risk, Flood spots, Water flow,
    Past storms, Rain capture, Crews). Sources were added for formulas that had none: combined blockage chance,
    drain burning (AGREE), TPI, KSNDMC 50 mm/h alert (it is the HIRA alert), roof rainwater volume, BWSSB 60 L/m2,
    fall-prone species and concrete (Deccan Herald), crew coverage and the 1.3 detour factor, storm dry gap,
    storm-grouped CV (Roberts 2017), cluster bootstrap, Spearman. 31 PDFs, 38 snapshots; `Sources index.xlsx`
    lists them by feature.
11. **24 Nov 2026: IMD rainfall.** IMD's free 0.25° daily gridded rainfall 2020-2024 is in `data/raw/imd_rainfall/`
    (`python -m stormrisk download imd-rainfall`). `stormrisk/rain/imd.py` keeps each ERA5 day's hourly pattern
    but scales it to IMD's daily total (24 h ending 08:30 IST; factor capped at 10; dry ERA5 days untouched; log in
    `layers/rain_imd_scaling.parquet`, switch `rain.imd_correction`). 2025 is not published by IMD yet, so 2025 storms
    are uncorrected. Rebuilt on this PC: rain, storms, simulate, labels, train, plan, crews, evaluate, export (the
    planner reuses `planner/candidates.parquet` and the export keeps hillshade / catchments when rasterio is blocked;
    crews now writes GeoJSON without GDAL). Old build backed up in `data/_backup/before_imd_2026-11-24`. IMD hourly
    station data (Data Service Portal) and the IMD API key need the team's own request. The information pack docx
    still has the pre-IMD numbers.
12. **24 Nov 2026:** new command `python -m stormrisk rebuild-rain` runs that rasterio-free chain in one go
    (timeseries -> storms -> simulate while no real reports exist -> labels -> train -> plan -> crews -> evaluate ->
    export); `python -m stormrisk timeseries` is the non-map half of `prepare`. Tests in `tests/test_cli_rebuild.py`.

## 5. Key numbers (real run, rain corrected to IMD, 24 Nov 2026)

| | |
|---|---|
| Flood spots | 380 (KSRSAC) |
| Roads | 25,054 km → 295,608 stretches; 250,553 with trees |
| Trees | 702,109 census (no girth / height / health in the 2026 release) |
| Storms | 235, Apr 2020 – Dec 2025; worst 163 mm, 47 mm wettest hour; heaviest tenth 44 mm (was 263 storms, 26 mm, before IMD) |
| Simulated | 5,319 floods (4,547 reports); 3,581 tree falls (2,850 reports) |
| Flood model | PR-AUC 0.438 vs 0.213 rain-only (+0.224, CI +0.209 to +0.242); inflow adds +0.007; nowcast median lead 80 min |
| Tree-fall model | top-5% recall 13.1% vs 8.1% tallest-trees (+5.0 pts, CI +3.5 to +6.5) |
| Rain capture (₹5 cr, 75 mm) | 82 sites (69 roofs, 13 wells), 6,287 m³, about 2% of overflow removed; 2 of 308 overloaded spots fixed |
| Crews (50 mm / 70 km/h) | 6 pumps cover 35% of expected flooding, 6 tree teams 22% |

## 6. Known issues and loose ends

* **Slow screens on the full city:** Crews ~36 s per change; each new Storm risk storm ~7 s; first request
  after start ~15–20 s. Offered as a follow-up (vectorise / cache segment features, precompute crews).
* **ERA5 rain is smooth:** no storm reaches 50 mm/h, so thresholds (median 25 mm) read low vs street gauges.
* **31 old complaint ward names** don't match the 2023 ward map (e.g. Someshwara, Hoodi, Banaswadi).
* **Tree-fall training is slow** (~8–18 min): it scores all 250k stretches for every held-out storm.
* **Rain-capture costs are placeholders** (`config/rwh_options.csv`).
* **Disk:** `data/_cache/` holds ~1.4 GB (building tiles, OSM extract) and can be deleted.
* The Claude Browser preview pane renders maps slowly when hidden; headless screenshots of the Storm risk
  map needed the GPU (`--use-angle=d3d11`). The user is taking screenshots manually.

## 7. Next steps (suggested)

1. Request real data: traffic-police **ASTraM** waterlogging logs, corporation **forest-cell** tree-fall logs
   (RTI), **KSNDMC** 15-min gauge rainfall, KSCST / BWSSB rain-harvesting costs. Then
   `python -m stormrisk simulate --remove` and `python -m stormrisk all`.
2. Speed up Storm risk and Crews (section 6).
3. Map the 31 old ward names (DATA_GUIDE 3d).
4. Consider `git init` so changes are tracked.

## 8. Where things are

| Path | What |
|---|---|
| `config/config.yaml` | mode, area, OSM source, web segment cap, model settings |
| `stormrisk/labels/simulate.py` | the incident simulator |
| `stormrisk/export/web.py` | web export, `provenance`, segment subset |
| `stormrisk/export/serve.py` | API (segment cache, midpoints) |
| `stormrisk/download/osm.py` | Geofabrik extract reader |
| `web/src/` | front end (App.jsx, views/, components/, styles.css) |
| `data/raw/` | downloaded real data |
| `data/processed/real/` | everything built for the real city (`web/` = what the app reads) |
| `reports/real/` | metrics and figures |
| `docs/` | guides + information pack docx |
| `tests/test_real_city.py` | tests for the new real-city helpers |
| `.claude/launch.json` | preview-server config (`stormrisk-api`, `stormrisk-web`) |
