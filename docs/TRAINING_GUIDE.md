# Training guide: from labels to a paper table

## The loop

```powershell
# after adding / changing reports, coverage, rain or wind data:
python -m stormrisk prepare        # re-reads every raw folder (fast)
python -m stormrisk storms         # storms, rain at every spot, water reaching every spot, gusts
python -m stormrisk labels         # positives, weighted negatives, ward complaint counts
python -m stormrisk train          # both models (or: train waterlogging / train treefall)
python -m stormrisk plan           # re-plan rain capture with the model's spot thresholds
python -m stormrisk crews          # staging + pruning list
python -m stormrisk evaluate       # reports/<mode>/REPORT.md + figures
```

`terrain` and `runoff` only need re-running when the DEM, drains, lakes, land cover, soil, spot lists or
gauge locations change. `python -m stormrisk all --mode real` runs everything.

Read **`reports/<mode>/REPORT.md`** first: it has the model tables, the research-question answers with
95% confidence intervals and the paper's concluding sentence filled in.

## What `train` does

### Module 1: waterlogging (one row = one spot in one storm)

| | |
|---|---|
| Rows | every labelled (spot, storm) pair: reported floods (weight 1) and silent pairs during covered periods (weight = the source's `negative_weight`) |
| Features | rain at the nearest reporting gauge (total, wettest 15/30/60 min, 24 h and 5 days before, duration); **inflow** from the water-to-spot matrix (local and drain, total and peak hour); terrain/static (local dip depth and volume, slope, TPI, HAND, catchment areas, paved share upstream, mean curve number, distance to drain and lake, underpass) |
| Model | LightGBM, monotone increasing in every rain and inflow feature (physically: more water can never lower the risk); logistic regression for comparison |
| Testing | 5-fold **storm-grouped** CV (a storm is never in both train and test); **leave-one-season-out** 2020-2025; storm-level bootstrap (1000x) for confidence intervals |
| Baselines | KSNDMC 50 mm/h rule at the nearest gauge (as a binary alert and as a continuous score), and LightGBM **without** the inflow features (research question 2) |
| Extras | per-spot rain thresholds, SHAP reasons per spot, nowcast lead time, ward-level check against complaints |

### Module 3: tree falls (one row = one ~100 m road segment in one storm)

| | |
|---|---|
| Rows | segment-storms with a reported fall + a random sample of segment-storms without one (`negatives_per_positive`, default 30), only in storms where a tree-fall source was recording. Sample weights undo the sampling, so probabilities stay calibrated (case-control correction, King & Zeng 2001). |
| Features | strongest gust at the nearest reporting station; storm rain, wettest hour, 24 h / 5-day antecedent rain; trees within 15 m (count, big trees >= 150 cm girth, max/mean girth, max height, trunk area, share of fall-prone species, big fall-prone trees, share in poor health); satellite canopy height; concrete around roots; road width and class |
| Model / testing | LightGBM (monotone in gust, rain, tree count/size), storm-grouped CV, leave-one-season-out |
| Evaluation | on **every** modelled segment of each held-out storm (not the sample): PR-AUC and the share of falls caught in the riskiest 5% of segments, vs "biggest trees fall first" |

## Output files

`data/processed/<mode>/models/waterlogging/`
* `model.txt`, `meta.json` — the final model (trained on all labels) the app uses
* `spot_thresholds.parquet` — wettest-hour rain (and equivalent storm total) at which each spot crosses 50%
* `spot_threshold_curves.parquet` — flood probability vs wettest-hour rain, per spot (chart on the spot page)
* `spot_reasons.parquet` — top SHAP reasons per spot (averaged over its flood storms)

`reports/<mode>/waterlogging/`
* `metrics.json` — every number in REPORT.md (CV metrics per model, strong-label subset, recall at the
  rule's alert rate, bootstrap CIs, lead time, ward correlation)
* `oof_predictions.parquet` — out-of-fold probability of every labelled row from every model
* `season_table.csv` — each season held out in turn
* `lead_times.csv` — for each flood with a report time: when the model would have alerted
* `feature_importance.csv` — mean |SHAP| per feature

`reports/<mode>/treefall/`: `metrics.json`, `per_storm.csv`, `season_table.csv`, `feature_importance.csv`.

## Reading the numbers honestly

* **PR-AUC** is the headline metric (floods and tree falls are rare; PR curves are more informative than ROC
  for rare events, Saito & Rehmsmeier 2015). Compare it with the base rate printed next to it.
* **Strong labels** = rows where the silence came from a source with `negative_weight` 1 (e.g. police logs).
  If the model only wins on weak (news-only) negatives, say so.
* **Recall at the rule's alert rate** compares the model and the 50 mm/h rule at the same number of alerts:
  the fairest single comparison.
* A **confidence interval that crosses zero** means "no clear difference". That is a valid finding for
  research question 2; report it as such.
* **Lead time** is a nowcast: only rain observed up to that moment. Do not call it a forecast lead time.
* **Ward correlations** check the model against an independent source (complaints) across six seasons.

## Tuning (in `config/config.yaml`)

| Knob | Effect |
|---|---|
| `waterlogging.lightgbm` / `treefall.lightgbm` | model size; keep `num_leaves` small (7-31) with few hundred labels |
| `waterlogging.features.*` / `treefall.features.*` | add or drop features (names must exist in the tables) |
| `waterlogging.monotone_increasing` | physics constraints; remove a feature from the list to let it go either way |
| `waterlogging.use_spot_id` | lets the model learn each spot's own base rate; improves fit but explanations shift to "spot history" |
| `waterlogging.probability_threshold` | alert threshold for recall/precision and spot thresholds |
| `labels.match_radius_m`, `window_*_h` | how reports are matched to spots and storms |
| `rain.inter_event_hours`, `rain.min_event_mm`, `rain.wet_mm_per_15min` | what counts as a storm |
| `treefall.negatives_per_positive` | more = slower but steadier tree-fall training |

Rules: tune only with the CV numbers, never with a season you will report as held out; if you tune a lot,
hold one season back entirely and touch it once at the end. Calendar features (`month`) are off by
default because they tend to learn *when reports were collected* rather than when floods happen.

## Adding a feature

* A new **spot** property (e.g. drain desilting date): add a column in `spot_static_features()`
  (`stormrisk/hydro/pipeline.py`) and its name under `waterlogging.features.static`.
* A new **segment** property (e.g. a survey of leaning trees): add it in `segment_static()`
  (`stormrisk/features/segments.py`) and under `treefall.features.trees`.
* Give it a readable name in `stormrisk/models/names.py` so explanations stay plain.

## Minimum data before trusting results

Roughly >= 150 flooded spot-storms over >= 25 storms for Module 1, >= 300 tree falls over >= 20 storms for
Module 3. With less, run everything, report the comparisons with their (wide) intervals, and say the
sample is small. Six seasons of ward complaints give the validation even when spot-level labels are few.

## References
King G, Zeng L (2001). Logistic regression in rare events data. *Political Analysis* 9(2): 137-163.
Saito T, Rehmsmeier M (2015). The precision-recall plot is more informative than the ROC plot when
evaluating binary classifiers on imbalanced datasets. *PLoS ONE* 10(3): e0118432.
