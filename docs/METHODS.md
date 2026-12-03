# Methods (paper-ready draft)

Written so sections can be lifted into the paper. Every number in angle brackets `<...>` is filled from
`reports/real/` after training on real data. Verify every reference in the week-1 literature check.

## M1. Study area and grid

All layers are reprojected to UTM zone 43N (EPSG:32643) and resampled onto one 30 m grid covering the
study area plus a 2 km buffer, so that catchments crossing the boundary are not truncated.

## M2. Terrain processing

**Conditioning.** Mapped storm-water drains (BBMP 2022 primary, secondary and tertiary drain maps) are
rasterised and the DEM is lowered by 4 m along them ("stream burning", in the spirit of AGREE;
Hellweger 1997), so that routed water follows the engineered network.

**Depression filling and flow directions.** Depressions are filled with the Priority-Flood algorithm
with a pit queue (Barnes, Lehman & Mulla 2014). During flooding each cell records the neighbour from
which it was reached. Flow direction is the steepest strictly-downhill neighbour on the filled surface
(D8; O'Callaghan & Mark 1984); cells on flats and inside filled depressions, which have no downhill
neighbour, drain to the neighbour they were flooded from, which always leads to the spill point. Because
cells leave the priority queue in non-decreasing filled elevation, reversing the pop order gives a
topological order of the drainage graph, so flow accumulation is one linear pass.

**Derived terrain variables.** Upstream area (flow accumulation x cell area); depression depth and
volume, computed on the *unconditioned* DEM with lakes treated as outlets (lakes are storage, not road
ponding); slope; topographic position index (elevation minus the mean within 300 m); Height Above
Nearest Drainage (HAND; Rennó et al. 2008) relative to channels with upstream area >= 0.25 km2; Strahler
order of the channel network.

## M3. Runoff (SCS Curve Number)

Direct runoff depth Q (mm) from rainfall P (mm) follows the SCS Curve Number method (USDA NRCS 1986, TR-55):

    S = 25400 / CN - 254,   Ia = 0.2 S,   Q = (P - Ia)^2 / (P - Ia + S)  for P > Ia, else 0.

CN (antecedent moisture condition II) comes from land cover (ESA WorldCover 2021, 10 m) crossed with the
hydrologic soil group (from SoilGrids 2.0 sand and clay via the USDA texture triangle), using TR-55
Tables 2-2a/b/c (`config/curve_numbers.csv`). For real storms CN is adjusted to AMC I or III from the
5-day antecedent rainfall at the gauge (limits 35.6 and 53.3 mm; Chow, Maidment & Mays 1988). Within a
storm, runoff per 15-minute step is the increment of cumulative SCS runoff (as in HEC-HMS).

These are estimates, not measurements; they are checked against how often each spot actually floods and,
where KSNDMC shares them, against drain water-level sensors.

## M4. The water-to-spot matrix

Each cell belongs to a *unit* u = (source area, land-cover class, soil group); source areas are 500 m
squares (or wards). For every flood spot s we count the cells of each unit that drain through s,
including the catchments of spots nested upstream of it. With these counts C[s,u], the water reaching a
spot in any storm is

    V_s(t) = sum_u C[s,u] * q(P_g(u)(t), CN_u) * A_cell,

where q is the incremental runoff depth and g(u) is the rain gauge nearest to the unit's source area.
This makes per-storm inflow for six seasons, the "which area sends water to which spot" map and the
rain-capture what-if a sparse matrix product rather than a re-routing. Inflow is computed twice per
spot: *local* (largest flow within 45 m of the spot) and *drain* (largest flow within 150 m, i.e. the
nearby drain), because a road low point can flood from its own catchment or from an overflowing drain.
Routing is instantaneous (no travel time); this simplification is stated.

## M5. Rain-capture planner

**Candidates.** Roofs >= 300 m2 (Google Open Buildings v3) and roofs inside public sites (schools,
colleges, hospitals, offices) get storage of 60 L per m2 of roof; parks, playgrounds and open public land
>= 1000 m2 (OpenStreetMap) get recharge wells (one per 250 m2, up to 40). Buildings that already harvest
rain (BWSSB list) are excluded. Only sites whose water flows through at least one flood spot are kept.

**Water removed in a design storm of P mm.** Roof: min(storage, roof area x P x 0.85).
Recharge site: min(well capacity, runoff flowing past the site from upstream).

**Objective.** With v_i the water site i removes, e_s the water above spot s's capacity in the design
storm (capacity = inflow in a 30 mm storm, or the model's per-spot threshold storm once Module 1 is
trained), w_s the spot's importance (1 + number of observed floods) and g_i a groundwater-decline score
for recharge sites:

    F(S) = sum_s (w_s / e_s) * min( sum_{i in S upstream of s} v_i , e_s ) + beta * mean(w) * sum_{i in S} g_i v_i

i.e. every spot counts by the *share* of its overload removed (otherwise the few spots on major drains,
whose overloads are orders of magnitude larger, swamp every choice). F is monotone submodular. Sites are
chosen by lazy greedy on marginal gain per rupee (CELF; Leskovec et al. 2007) under the budget, and the
result is compared with the best single affordable site, which keeps a constant-factor approximation
guarantee for budgeted submodular maximisation (Khuller, Moss & Naor 1999). The planner reports, for
budgets from 0.25x to 4x, the sites, rupees spent, water captured, spots brought under capacity and the
mean share of overload removed (`planner/plan_budget_curve.csv`).

Cost and capacity values in `config/rwh_options.csv` are placeholders until the KSCST Rainwater
Harvesting Cell and BWSSB provide local figures.

## M6. Storms and rain features

KSNDMC 15-minute gauge series (cumulative-since-08:30 series are converted to interval totals; hourly
series are spread evenly over 15-minute slots) are stacked into a gauge x time matrix. A slot is wet when
any gauge records >= 1 mm; storms are runs of wet slots separated by at least 3 h of dry weather and
reaching >= 10 mm at one gauge at least. For every storm and gauge: total rain, wettest 15, 30 and 60
minutes, rain in the 24 h and 5 days before, and wet duration; gauges not reporting are skipped and the
next-nearest reporting gauge is used. Gusts are the maximum at each weather station from 1 h before to
1 h after the storm.

**Correction to IMD daily totals.** Where the record is reanalysis rain (Open-Meteo / ERA5), its timing is kept
but its amounts are corrected with IMD's gauge-based 0.25° daily gridded rainfall (Pai et al. 2014; the value for
day D is the rain of the 24 h ending 08:30 IST on D, which matched the reanalysis with correlation 0.59 against
0.29 for the next day's window). For every series and every IMD day, the 15-minute values in that window are
multiplied by IMD's total at the series' location (bilinear between grid cells) divided by the series' own total,
when that total is at least 1 mm; the factor is capped at 10. Days the series shows dry are left unchanged, because
their timing is unknown (452 mm per point over 2020-2024, about 8% of IMD's rain). Days after the last IMD file
(here 2025) stay uncorrected. Over 2020-2024 the correction makes heavy days heavier and drizzle lighter: the
heaviest tenth of storms rose from 25.9 to 43.9 mm and their wettest hour from 14.4 to 25.0 mm.

## M7. Labels

*Waterlogging.* Reports (traffic-police ASTraM logs, news, field checks) are matched to the nearest listed
spot within 300 m and to the storm whose window [start - 1 h, end + 8 h] contains the report time;
date-only reports go to the largest storm that day. A matched (spot, storm) is positive. Absence of a
report is treated as a negative **only** while a source was recording, weighted by how complete that
source is (`negative_weight`: police logs 1.0, news 0.3); otherwise the pair is unlabelled. Reports far from
every listed spot are kept as candidate new spots.
*Tree falls.* Reports are snapped to the nearest ~100 m road segment within 40 m. For each covered storm,
all segments with a fall are positives and a random sample of the rest are negatives, weighted by the
inverse sampling rate times the source weight (case-control correction; King & Zeng 2001).
*Ward complaints.* City grievances (Feb 2020 - Jun 2025) are filtered by keyword into flooding and
tree-fall complaints (pruning requests excluded) and counted per ward from the storm's first day to two
days after it. They are used only for validation.

## M8. Waterlogging model (Module 1)

A gradient-boosted tree classifier (LightGBM; Ke et al. 2017) predicts P(spot floods | storm) from the rain
features at the nearest gauge, the physics-based inflow (M4; local and drain, storm total and peak hour)
and static terrain features (M2). The model is constrained to be monotone increasing in every rain and
inflow feature, so predictions respect physics and per-spot thresholds are well defined. A regularised
logistic regression on log-transformed features is the simpler comparison. Explanations use TreeSHAP
(Lundberg et al. 2020): global importance is the mean |SHAP| per feature; each spot's "reasons it floods"
are its features with the largest mean SHAP over its flood storms.

*Per-spot rain threshold.* For a 3-hour design hyetograph scaled from 5 to 150 mm in the wettest hour,
falling uniformly on the city with median antecedent moisture, inflow is recomputed through the matrix and
the threshold is the smallest wettest-hour depth at which P >= 0.5.

## M9. Tree-fall model (Module 3)

The same learner (monotone in gust, rain, tree count and size) predicts P(at least one tree falls on the
segment | storm) from weather, census-derived tree structure, satellite canopy height (filling census gaps),
concrete around roots (field sample, else built-up share as an imagery proxy) and road width/class.
Baseline: rank segments by the girth of their biggest tree ("biggest trees fall first").

## M10. Evaluation

All model comparisons use storm-grouped cross-validation (a storm never contributes to both training and
testing; Roberts et al. 2017) and, separately, leave-one-season-out over 2020-2025. Metrics: PR-AUC
(headline, because events are rare; Saito & Rehmsmeier 2015), ROC-AUC, Brier score, and recall/precision
at P >= 0.5. The KSNDMC 50 mm/h rule is compared both as a ranking (wettest-hour rain as the score) and at
equal alert rate. Differences carry 95% intervals from a storm-level (cluster) bootstrap with 1000
resamples (Efron & Tibshirani 1993). Research question 2 is the PR-AUC difference between the model with
and without inflow features. Nowcast lead time: for each flood with a report time, features are recomputed
from rain observed up to each 15-minute step, and the lead is the report time minus the first alert. Ward
validation: with one season held out, predicted expected floods (or tree falls) are summed per ward and
correlated (Spearman) with that season's complaint counts. Tree-fall models are evaluated on every
modelled segment of each held-out storm, reporting the share of falls in the riskiest 5% of segments.

## M11. Combined road risk and crews

Each road segment inherits the highest flood probability of spots within 150 m; with the tree-fall
probability, P_blocked = 1 - (1 - P_water)(1 - P_tree), assuming independence (stated as a
simplification). Pumps and tree teams are staged by greedy maximum coverage of expected events within
3 km of road travel (straight line x 1.3). The pre-monsoon pruning list ranks trees by their segment's
fall probability in a design storm (70 km/h gusts, 50 mm), shared among the segment's trees by girth,
fall-prone species and poor health.

## References (verify in week 1)

- Efron B, Tibshirani RJ (1993). *An Introduction to the Bootstrap*. Chapman & Hall.
- Ke G et al. (2017). LightGBM: A highly efficient gradient boosting decision tree. *Advances in Neural
  Information Processing Systems* 30.
- King G, Zeng L (2001). Logistic regression in rare events data. *Political Analysis* 9(2): 137-163.
- Lundberg SM et al. (2020). From local explanations to global understanding with explainable AI for trees.
  *Nature Machine Intelligence* 2: 56-67.
- Roberts DR et al. (2017). Cross-validation strategies for data with temporal, spatial, hierarchical, or
  phylogenetic structure. *Ecography* 40: 913-929.
- Saito T, Rehmsmeier M (2015). The precision-recall plot is more informative than the ROC plot when
  evaluating binary classifiers on imbalanced datasets. *PLoS ONE* 10(3): e0118432.

- Barnes R, Lehman C, Mulla D (2014). Priority-flood: An optimal depression-filling and watershed-labeling
  algorithm for digital elevation models. *Computers & Geosciences* 62: 117-127.
- Chow VT, Maidment DR, Mays LW (1988). *Applied Hydrology*. McGraw-Hill.
- Hellweger F (1997). AGREE - DEM surface reconditioning system. University of Texas at Austin.
- Khuller S, Moss A, Naor J (1999). The budgeted maximum coverage problem. *Information Processing Letters* 70(1): 39-45.
- Leskovec J, Krause A, Guestrin C, Faloutsos C, VanBriesen J, Glance N (2007). Cost-effective outbreak
  detection in networks. *Proc. KDD*.
- Pai DS, Sridhar L, Rajeevan M, Sreejith OP, Satbhai NS, Mukhopadhyay B (2014). Development of a new high spatial
  resolution (0.25° × 0.25°) long period (1901-2010) daily gridded rainfall data set over India. *MAUSAM* 65(1): 1-18.
- O'Callaghan JF, Mark DM (1984). The extraction of drainage networks from digital elevation data.
  *Computer Vision, Graphics, and Image Processing* 28: 323-344.
- Poggio L et al. (2021). SoilGrids 2.0: producing soil information for the globe with quantified spatial
  uncertainty. *SOIL* 7: 217-240.
- Rennó CD et al. (2008). HAND, a new terrain descriptor using SRTM-DEM. *Remote Sensing of Environment* 112: 3469-3481.
- USDA NRCS (1986). *Urban Hydrology for Small Watersheds*, Technical Release 55 (TR-55).
- Zanaga D et al. (2022). ESA WorldCover 10 m 2021 v200. Zenodo.
