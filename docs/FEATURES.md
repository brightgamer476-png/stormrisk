# What the app does and how to use it

The project answers four questions, for four kinds of people:

| Question | Who asks it | Where in the app |
|---|---|---|
| Which roads will be blocked in this storm, by water or by a fallen tree? | commuters, traffic police, the BBMP control room | **Storm risk**, **Route alerts** |
| Why does this spot flood, and where does its water come from? | BBMP engineers, planners, the paper | **Flood spots**, **Water flow** |
| Where should the city capture rain, and where should crews wait? | BWSSB / KSCST rain-harvesting cell, BBMP forest cell | **Rain capture**, **Crews** |
| Was the model right last time, and how do we make it better? | you (the team), reviewers | **Past storms**, **Report a problem**, **Data & method** |

Everything runs on your laptop. `python -m stormrisk all` builds the data and the models,
`python -m stormrisk serve` starts the app at http://127.0.0.1:8000.

---

## The layout

* **Menu** on the left (a drawer behind the menu button on a phone). It opens on **Overview**: what the map
  does, where to start and how well the models work. The nine screens below follow, grouped as Predict,
  Understand, Plan, Take part and More, each with a one-line description. The browser's back button moves
  between them, and every screen has its own link (`.../#spots`, `.../#capture` ...).
* **Panel** next to the menu (a sheet you drag up and down on a phone). Each screen starts with what it is
  for and a "How to use this screen" tip, then numbered steps: controls first, then numbers and lists.
  Tapping things on the map fills the panel, and tapping rows in the panel moves the map.
* **Map** on the right. **Streets / Terrain** switch at its top left. Terrain is the shaded relief built
  from the elevation model; Streets is OpenFreeMap. Without internet the app falls back to Terrain by itself.
  The **Map key** at its bottom left explains every colour and symbol of the current screen (fold it away with
  its arrow). The (i) button shows the data credits.
* In demo mode an amber note under the app name says the city is synthetic. In real mode without police or
  RTI reports, a blue **Prototype** note says the map, terrain, trees and weather are real and the flood and
  tree-fall history is simulated; it links to **Data & method**, which lists exactly what is which.
* Each screen opens on the whole city; the **Storm risk** ready-made storms are the typical, heaviest-tenth,
  heaviest-3% and worst storms of the real record.

Colours mean the same thing everywhere: **blue = water, green = trees**, darker and thicker = more likely.
Amber marks the official KSNDMC alert line (50 mm in an hour).

---

## 1. Storm risk: which roads will block

**Make a storm.** Set a storm and see every road react.

* **Ready-made storms** (Light 25 mm, Heavy 70 mm, Severe 120 mm, Extreme 180 mm) set every slider at once;
  the sliders then fine-tune it.
* **Total rain** is the whole storm. **Rain in the wettest hour**: how much of it falls in the worst
  60 minutes. This matters more than the total.
* **Strongest wind gust** drives tree falls. **Rain in the 5 days before** stands in for wet ground, which
  sends more water to the roads.

The map colours every ~100 m road stretch by its chance of being blocked,
`P_blocked = 1 - (1 - P_water)(1 - P_tree)`, in blue where water is the bigger danger and green where trees
are. Dots are the known flood spots, coloured by their chance of flooding.

* Tap a **road** for its chance of being blocked by water and by a tree, the number of trees within 15 m,
  the biggest girth, concrete around roots, and the trees themselves (species, girth, health, fall-prone).
* Tap a **spot** for its chance, the rain at which it usually floods, the main reasons this time, and a
  link to its spot page.
* The numbers on top: expected number of spots flooding, expected tree falls on roads, and road stretches
  more than 50% likely to be blocked. **Riskiest roads** lists one row per road (the worst stretch of
  each); unnamed roads are described by the nearest flood spot.

**Live forecast.** The Open-Meteo forecast at every rain gauge and wind station, run through the same models
for **now, +1 h, +3 h and +6 h**. It refreshes when someone opens it and the last result is more than
30 minutes old. If the forecast service cannot be reached, the screen says so and shows the last saved
forecast with its time. Forecast rain is coarse (about 10 km cells), so treat it as a heads-up and use the
what-if storm to explore.

*Meant for:* the control room before and during a storm (which underpasses to watch, which roads to
close), and commuters deciding on a route.

## 2. Flood spots: why a spot floods

The list shows every known flood spot with its chance of flooding if the wettest hour brings 50 mm. Search
by name, sort by risk, by number of past reports, or A to Z. Open a spot to see:

* **When it floods.** The spot's own threshold: the rain in the wettest hour at which its chance passes 50%,
  with the curve and the city alert line for comparison. Spots that flood well below 50 mm are the ones the
  city-wide alert misses.
* **Why it floods.** The features that push its prediction up the most (SHAP explanations averaged over the
  storms in which it flooded, or over all its storms if it never did), for example "Wettest hour",
  "Depth of the local dip", "Paved share upstream".
* **Where its water comes from.** Pick a storm size (25 to 100 mm). The panel gives the cubic metres that
  pass the nearby drain and that drain to the spot itself; the map shades the 500 m squares that send that
  water and outlines everything upstream of the spot (dashed). Catchment area, paved share upstream, depth of
  the local dip and height above the drain are listed below.
* **Storm history.** Every storm with rain at the spot: the wettest hour at its gauge, the model's chance
  **from cross-validation** (the model had not seen that storm), and what was reported. "No report*" means
  only the news was watching then, so silence is weak evidence.

*Meant for:* engineers choosing which spots to fix and how (a deep dip needs a pump or a culvert, a huge
paved catchment needs upstream capture), for the paper's spot-level results, and for anyone checking
their own junction.

## 3. Past storms: was the model right?

Every storm the pipeline detected in the rainfall record, newest first. Filter by season and to storms with
reports. Each row shows the date, a bar for the storm's rain, the rain at the wettest gauge, and reported
floods / reported tree falls.

Open a storm to see its duration, peak hour and gusts, the rain in 15-minute steps at the wettest gauge, and
on the map:

* spot dots coloured by the model's chance **from cross-validation** (the model had not seen this storm),
* black rings around the spots where a flood was reported,
* road stretches coloured by tree-fall chance, dark green dots where trees were reported down.

The numbers: reported floods the model caught (at the 50% threshold), alerts where the traffic police logs
saw no flood (only counted where the police were recording), and tree falls expected against reported.

*Meant for:* showing that the model works on storms it never saw (viva, paper, BBMP meetings) and finding
where it misses. A spot that floods often but is never predicted usually means its gauge is far away or
its terrain is mapped badly.

## 4. Water flow: where the water comes from

Pick a storm size. The map shows, for every 500 m square, the share of the rain that runs off instead of
soaking in (SCS Curve Number from land cover and soil, adjusted for wet ground), blue flow lines where that
water travels over the elevation model (thicker = bigger catchment), the drains (dotted), and the flood
spots as circles sized by the water reaching them. The panel gives the total runoff across the map.

Tap a spot: the squares that feed it light up, with the share sent by the five biggest, and its catchment is
outlined.

*Meant for:* explaining to non-specialists why low points flood ("this whole paved area drains here"),
and choosing where upstream capture would help.

## 5. Rain capture: where to capture rain

Set a **budget** (lakh ₹) and a **design storm** (the storm the plan is tuned for). The planner picks sites
from every large roof (300 m² and up) and open space (playgrounds, parks, schools) whose water flows through
a flood spot:

* **roof storage** (blue) for roofs: tanks sized at 60 litres per m² of roof,
* **recharge wells** (green) in open spaces, with a recharge bonus where groundwater is falling.

It ranks sites by **water removed from overloaded spots per rupee**: a spot's capacity is the inflow at
its own flood threshold, and only water above that capacity counts, as a share of that spot's overload (so
the few spots on big drains do not swamp every choice). The selection is a lazy greedy search checked
against the best single affordable site, which has a proven constant-factor guarantee for this kind of
budgeted problem (see `METHODS.md`, M5).

The panel shows sites switched on, cubic metres kept off the roads, money spent, how much of each overloaded
spot's excess is removed, how many spots come under capacity, and bars of the water reaching the most
flood-prone spots without and with the plan. **Tap a site on the map to switch it off or on**: the bars and
totals update, so you can test "what if this school says no".

**The costs and recharge capacities are placeholders** (in `config/rwh_options.csv`) until the KSCST
Rainwater Harvesting Cell and BWSSB share real figures. On the demo city, rooftop capture alone removes only
about 1% of the excess at overloaded spots in a 75 mm storm. That honest result is worth reporting: capture
helps small and medium storms and groundwater, but big storms need drains and detention too.

*Meant for:* the SDG-9 part of the project, proposals to BWSSB / ward offices, and the paper's planning
section (`python -m stormrisk plan` also writes a budget curve and a storm-size curve for figures).

## 6. Crews: where to send them

Choose the number of **pumps** and **tree-cutting teams** and the storm (rain and strongest gust). The
planner places each crew at a depot (ward offices, fire stations and the like from `data/raw/depots/`, or
points along main roads if there are none) so that together they cover the most expected trouble within
3 km by road (drawn as circles of about 2.3 km straight-line reach). The panel gives the share of expected
flooding and expected tree falls within reach.

**Prune or inspect first** lists the 30 trees to look at before the monsoon: each road stretch's tree-fall
risk in a 50 mm / 70 km/h storm, shared among its trees by size, fall-prone species and poor health. Tap a
row to fly to the tree. (`python -m stormrisk crews` writes the full list of 200 to `crews/pruning_list.csv`.)

*Meant for:* the BBMP control room on a storm afternoon and the forest cell's pre-monsoon pruning round.

## 7. Report a problem: add a flooded road or fallen tree

Choose **Road flooded** or **Tree down**, press **Use my location** (or tap the map), add a note and a photo
if you like, and **Send report**. Reports appear on the map at once and are saved on the computer running
the app (`data/processed/<mode>/citizen/`).

They become training data only after a person checks them:

```powershell
python -m stormrisk citizen     # writes the reports into data\raw\waterlogging_events\ and data\raw\treefall_events\
# open the two citizen_reports.csv files, delete rows you could not confirm, then:
python -m stormrisk labels
python -m stormrisk train
```

*Meant for:* your own field checks during the 2026 rains (fastest way to clean labels) and, later, citizens.

## 8. Route alerts: a text message (SMS) for your route

**In the app (placeholder).** The screen asks for a 10-digit Indian mobile number, the flood spots on the
person's route and how sure the forecast must be, then shows "SMS alerts are coming soon". Sending SMS and
saving numbers are **not built yet**: nothing entered there is stored or sent to the server.

**Telegram (still in the code, run by the team, not shown in the app).** The older Telegram sender works from
the command line; subscriptions go through `POST /api/alerts/subscribe` (see the API table below):

1. Make a bot once: in Telegram talk to **@BotFather**, send `/newbot`, copy the token, and set it on the
   computer that runs the project: `$env:TELEGRAM_BOT_TOKEN = "123456:ABC..."` (PowerShell).
2. Each person sends `/start` to the bot. `python -m stormrisk alerts --who` lists their chat ids.
3. Add each subscription (chat id, spot ids, minimum chance) with `POST /api/alerts/subscribe`.
4. Schedule `python -m stormrisk alerts` every 30 minutes during the season (Windows Task Scheduler:
   Create Basic Task, Daily, repeat every 30 min, program `C:\...\stormrisk\.venv\Scripts\python.exe`,
   arguments `-m stormrisk alerts`, start in the project folder).

Each run pulls the forecast and messages anyone whose spots cross their threshold now or within 6 hours,
for example "Vulnerable point 25: 84% chance of waterlogging within 1 h". Nobody is warned twice about the
same spot within 6 hours unless the chance rises by 15 points, and no alert is sent from a forecast older
than 90 minutes (both in `config.yaml -> alerts`). `--dry-run` prints the messages instead of sending them.

## 9. Data & method

The model's measured quality in plain words (PR-AUC against the rain-only rule with its 95% interval, the
share of reported floods caught, what the inflow physics adds, the tree-fall top-5% recall against the
biggest-trees baseline), the current rain-capture plan, how to read the map, the data credits and when the
data was built.

---

## How it is meant to be used over a season

| When | Do this |
|---|---|
| Before the monsoon (April to May) | Add last season's reports, run `labels`, `train`, `evaluate`. Hand out the pruning list (Crews). Draft the rain-capture proposal (Rain capture, `plan`). |
| Storm afternoon | Live forecast on the Storm risk screen; alerts run every 30 minutes; place pumps and tree teams with Crews. |
| After each storm | Check Past storms. Collect police logs, news and app reports; `citizen`, `labels`, `train`. |
| Writing the paper | `python -m stormrisk evaluate --mode real` writes `reports/real/REPORT.md` with the tables, figures and the concluding sentence filled in. Use real-mode numbers only. |

## Sharing the app

* **Same Wi-Fi** (a demo, a classroom): `python -m stormrisk serve --host 0.0.0.0`, then open
  `http://<laptop IP>:8000` on any phone.
* **On the internet**: run the same command on a small cloud machine behind HTTPS. The Report and Alerts
  screens accept whatever anyone sends and there is no login, so put a password in front (any reverse proxy
  can do it) before sharing the link widely.
* **Supabase / PostGIS**: `python -m stormrisk push-db` with `SUPABASE_DB_URL` set uploads spots, road
  segments, storms, labels, live risk and reports into the tables in `db/schema.sql`, for dashboards or a
  hosted copy.

## The API behind the app

`python -m stormrisk serve` also documents every endpoint at http://127.0.0.1:8000/docs.

| Endpoint | Returns |
|---|---|
| `GET /api/meta` | title, mode, map extent, model metrics, plan summary, credits |
| `GET /api/data/{file}` | map layers (spots, segments, flowlines, areas, catchments, drains, lakes, wards, storms, plan sites, crews, hillshade) |
| `GET /api/risk/scenario?rain_mm&peak60_mm&gust_kmh&ante5_mm` | every spot's and road stretch's risk for a what-if storm, summary, riskiest stretches |
| `GET /api/live?h=0` | the same for the live forecast at +h hours, with forecast time and a stale flag |
| `GET /api/spots/{id}?storm_mm` | threshold, curve, reasons, storm history, inflow by area |
| `GET /api/segments/{i}` | road details and its trees |
| `GET /api/storms/{id}` | replay: per-spot predictions and reports, tree falls, rain series |
| `GET /api/runoff?storm_mm` | runoff per area and water reaching each spot |
| `GET /api/plan?budget_lakh&storm_mm`, `POST /api/plan/whatif` | rain-capture plan; recompute with chosen sites |
| `GET /api/crews?pumps&teams&rain_mm&gust_kmh` | crew staging and the pruning list |
| `GET/POST /api/reports`, `GET /api/reports/photo/{name}` | citizen reports |
| `POST /api/alerts/subscribe` | add or update a Telegram subscription |

## What it cannot do (yet)

* **It is only as good as its labels.** The demo city's numbers test the code; real numbers need the
  rainfall series, the report logs and the coverage file described in `DATA_GUIDE.md`.
* **Only known spots are predicted.** New flooding places show up first as unmatched reports
  (`labels/unmatched_waterlogging.csv`); add them to the spot list when they repeat.
* **Tree risk is per 100 m stretch, not per tree.** The pruning list shares a stretch's risk among its trees
  by a simple, stated rule.
* **Forecast rain is coarse**, and the 15-minute peaks inside an hour are spread evenly.
* **Planner costs are placeholders**, and capture is assumed to start each storm empty.
* **No login.** Anyone who can open the app can send reports and subscribe to alerts.
