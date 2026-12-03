"""Steps `predict` (what-if storm) and `crews` (staging + pruning list)."""
from __future__ import annotations

import json

from stormrisk import log
from stormrisk.risk.crews import plan_crews, pruning_list
from stormrisk.risk.scenario import RiskEngine


def cli_predict(cfg, args) -> dict:
    eng = RiskEngine(cfg)
    if eng.wl is None and eng.tf is None:
        raise FileNotFoundError("no trained models: run  python -m stormrisk train")
    total = float(getattr(args, "rain_mm", 60) or 60)
    peak = getattr(args, "peak60_mm", None)
    gust = float(getattr(args, "gust_kmh", 50) or 50)
    ante5 = float(getattr(args, "ante5_mm", 20) or 20)
    r = eng.scenario(total, peak, gust, ante5)
    d = cfg.out("risk", "x").parent
    tag = f"scenario_{int(total)}mm_{int(gust)}kmh"
    r["spots"].to_parquet(d / f"{tag}_spots.parquet", index=False)
    r["segments"].to_parquet(d / f"{tag}_segments.parquet", index=False)
    s = r["segments"]
    top = r["spots"].sort_values("p_water", ascending=False).head(5)
    log.info(f"what-if storm {total:.0f} mm (gust {gust:.0f} km/h): expected flooded spots "
             f"{r['spots'].p_water.sum():.1f}; expected tree falls on roads {s.p_tree.sum():.1f}; "
             f"segments with P(blocked) >= 0.5: {(s.p_blocked >= 0.5).sum()}")
    log.info("  most likely to flood: " + ", ".join(f"{a} ({b:.0%})" for a, b in zip(top.spot_id, top.p_water)))
    return r


def cli_crews(cfg, args) -> None:
    eng = RiskEngine(cfg)
    if eng.wl is None and eng.tf is None:
        log.warn("no trained models: crews need risk predictions (run train)")
        return
    gust = float(cfg.get("crews.pruning_design_gust_kmh", 70))
    rain = float(cfg.get("crews.pruning_design_rain_mm", 50))
    r = eng.scenario(rain, None, gust, 30.0)
    pumps = int(getattr(args, "pumps", None) or cfg.get("crews.default_pumps", 6))
    teams = int(getattr(args, "tree_teams", None) or cfg.get("crews.default_tree_teams", 6))
    plan = plan_crews(cfg, r["spots"], r["segments"], pumps, teams)
    d = cfg.out("crews", "x").parent
    summary = {"design_rain_mm": rain, "design_gust_kmh": gust}
    for k, v in plan.items():
        # plain-Python GeoJSON: to_file needs GDAL (pyogrio), which some PCs block (e.g. Windows Smart App Control)
        (d / f"{k}.geojson").write_text(v["sites"].to_crs(4326).to_json(), encoding="utf-8")
        summary[k] = {"n": int(len(v["sites"])), "covered_share": v["covered_share"], "expected_total": v["expected_total"]}
    pl = pruning_list(cfg, r["segments"], int(cfg.get("crews.pruning_list_size", 200)))
    pl.to_csv(d / "pruning_list.csv", index=False)
    (d / "crews.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    log.info(f"crews for a {rain:.0f} mm / {gust:.0f} km/h storm: {pumps} pump sites cover "
             f"{plan['pumps']['covered_share']:.0%} of expected flooding; {teams} tree teams cover "
             f"{plan['tree_teams']['covered_share']:.0%} of expected tree falls; pruning list of {len(pl)} trees")
