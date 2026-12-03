"""Command line:  python -m stormrisk <command> [options]

Run `python -m stormrisk -h` for the list, `python -m stormrisk <command> -h` for details.
Every command works in the mode set in config/config.yaml (demo or real); add --mode real to override.
"""
from __future__ import annotations

import argparse
import sys
import time

from stormrisk import log
from stormrisk.config import ROOT, load_config

PIPELINE_ORDER = ["prepare", "terrain", "runoff", "storms", "labels", "train", "plan", "crews", "evaluate", "export"]


def cmd_init(cfg, args):
    from stormrisk.io.schemas import write_layout
    write_layout(cfg._p(cfg["paths"]["raw"]), ROOT / "data" / "templates")
    log.info(f"created {cfg._p(cfg['paths']['raw'])} (one folder per dataset, each with a README) and data/templates")


def cmd_demo(cfg, args):
    from stormrisk.demo.synth import generate
    if not cfg.is_demo:
        log.warn("generating the demo city does not touch your real data; switching this run to demo mode")
        cfg = load_config(args.config, "demo")
    generate(cfg, seed=args.seed)


def cmd_inspect(cfg, args):
    from stormrisk.io.inspect import inspect_file
    inspect_file(cfg, args.path, args.layer, args.rows)


def cmd_download(cfg, args):
    from stormrisk.download import run_download
    run_download(cfg, args)


def cmd_prepare(cfg, args):
    from stormrisk.io.layers import prepare_static_layers
    prepare_static_layers(cfg)
    try:
        from stormrisk.rain.io import prepare_timeseries
    except ImportError:
        return
    prepare_timeseries(cfg)


def cmd_timeseries(cfg, args):
    """The non-map half of prepare: rain, wind, reports, label coverage, complaints (no rasterio needed)."""
    from stormrisk.rain.io import prepare_timeseries
    prepare_timeseries(cfg)


def cmd_terrain(cfg, args):
    from stormrisk.hydro.pipeline import run_terrain
    run_terrain(cfg)


def cmd_runoff(cfg, args):
    from stormrisk.hydro.pipeline import run_runoff
    run_runoff(cfg)


def cmd_plan(cfg, args):
    from stormrisk.planner.pipeline import run_plan
    run_plan(cfg, budget=args.budget, design_mm=args.storm_mm)


def cmd_status(cfg, args):
    from stormrisk.status import print_status
    print_status(cfg)


def _import_problem(e: ImportError) -> str:
    """Plain-language reason a package would not load."""
    msg = str(e)
    if "Application Control policy" in msg or "blocked this file" in msg:
        return (f"Windows blocked a file this step needs ({msg}). Smart App Control or another app-control policy "
                "stops unsigned program files. See 'If Windows blocks a file' in README.md.")
    if isinstance(e, ModuleNotFoundError):
        return f"a package is missing ({msg}). Run: pip install -r requirements.txt"
    return f"a package could not be loaded ({msg})"


def _optional(module: str, func: str):
    """Commands added by later parts of the project."""
    def run(cfg, args):
        try:
            mod = __import__(module, fromlist=[func])
        except ImportError as e:
            if isinstance(e, ModuleNotFoundError) and e.name and module.startswith(e.name):
                log.warn(f"this command is not available in this build ({e}).")
            else:
                log.warn(f"cannot run this step: {_import_problem(e)}")
            sys.exit(3)
        getattr(mod, func)(cfg, args)
    return run


COMMANDS = {
    "init": cmd_init, "demo": cmd_demo, "inspect": cmd_inspect, "download": cmd_download, "prepare": cmd_prepare,
    "terrain": cmd_terrain, "runoff": cmd_runoff, "plan": cmd_plan, "status": cmd_status,
    "storms": _optional("stormrisk.rain.pipeline", "cli_storms"),
    "simulate": _optional("stormrisk.labels.simulate", "cli_simulate"),
    "labels": _optional("stormrisk.labels.pipeline", "cli_labels"),
    "train": _optional("stormrisk.models.pipeline", "cli_train"),
    "evaluate": _optional("stormrisk.models.pipeline", "cli_evaluate"),
    "predict": _optional("stormrisk.risk.pipeline", "cli_predict"),
    "crews": _optional("stormrisk.risk.pipeline", "cli_crews"),
    "live": _optional("stormrisk.risk.live", "cli_live"),
    "export": _optional("stormrisk.export.web", "cli_export"),
    "serve": _optional("stormrisk.export.serve", "cli_serve"),
    "alerts": _optional("stormrisk.risk.alerts", "cli_alerts"),
    "push-db": _optional("stormrisk.export.supabase", "cli_push"),
    "citizen": _optional("stormrisk.export.citizen", "cli_citizen"),
    "timeseries": cmd_timeseries,
}


def _with_simulate(cfg, order: list[str]) -> list[str]:
    """Real city without any real flood / tree-fall reports yet: simulate the incident history (labelled as such)."""
    if cfg.is_demo:
        return order
    from stormrisk.labels.simulate import has_real_reports
    if has_real_reports(cfg):
        return order
    log.warn("no real flood / tree-fall reports in data/raw: the incident history will be SIMULATED "
             "(see `python -m stormrisk simulate -h`)")
    return order[:order.index("labels")] + ["simulate"] + order[order.index("labels"):]


def _run_steps(cfg, args, order: list[str]) -> None:
    for name in order:
        log.step(name)
        ns = argparse.Namespace(**vars(args))
        for k, v in dict(budget=None, storm_mm=None, model="all", pumps=None, tree_teams=None, remove=False,
                         flood_rate=None, falls_per_storm=None, seed=11).items():
            if not hasattr(ns, k):
                setattr(ns, k, v)
        t = time.time()
        COMMANDS[name](cfg, ns)
        log.info(f"{name} finished in {time.time() - t:.1f}s")


def cmd_all(cfg, args):
    if cfg.is_demo and (args.regenerate or not (cfg.raw_dir / "dem").exists()):
        log.step("demo: generating the synthetic city")
        cmd_demo(cfg, argparse.Namespace(seed=args.seed, config=args.config))
    _run_steps(cfg, args, _with_simulate(cfg, list(PIPELINE_ORDER)))


# After new rain, wind or report files: everything that depends on them, and nothing that needs rasterio
# (terrain, runoff and the map rasters stay as built), so it also runs where Windows blocks rasterio.
REBUILD_RAIN_ORDER = ["storms", "labels", "train", "plan", "crews", "evaluate", "export"]


def rebuild_rain_steps(cfg) -> list[str]:
    return ["timeseries"] + _with_simulate(cfg, list(REBUILD_RAIN_ORDER))


def cmd_rebuild_rain(cfg, args):
    steps = rebuild_rain_steps(cfg)
    log.info("rebuild-rain: " + " -> ".join(steps) + " (terrain and runoff are kept as built)")
    t0 = time.time()
    _run_steps(cfg, args, steps)
    log.info(f"rebuild-rain finished in {(time.time() - t0) / 60:.1f} min")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m stormrisk",
                                description="Storm road-blockage risk + rain-capture planning (see README.md)")
    p.add_argument("--config", default=None, help="path to config.yaml (default: config/config.yaml)")
    p.add_argument("--mode", choices=["demo", "real"], default=None, help="override project.mode")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")

    sub.add_parser("init", help="create data/raw/<dataset> folders with READMEs + CSV templates")
    d = sub.add_parser("demo", help="generate the synthetic demo city (data/demo)")
    d.add_argument("--seed", type=int, default=7)
    i = sub.add_parser("inspect", help="look inside any raw file and see how its columns are matched")
    i.add_argument("path")
    i.add_argument("--layer", default=None, help="e.g. trees, rainfall, events, complaints, flood_spots")
    i.add_argument("--rows", type=int, default=5)
    dl = sub.add_parser("download", help="download public data into data/raw")
    dl.add_argument("what", choices=["opencity", "dem", "landcover", "soil", "osm", "buildings", "canopy",
                                     "weather-history", "imd-rainfall", "all"])
    dl.add_argument("--only", default=None, help="opencity: one group (flood_spots, drains, gauges, trees, wards, complaints)")
    dl.add_argument("--list", default=None, help="opencity: list the files of a dataset slug")
    dl.add_argument("--force", action="store_true", help="download again even if the file exists")
    dl.add_argument("--start", default="2020-01-01", help="weather-history / imd-rainfall start date")
    dl.add_argument("--end", default="2025-12-31", help="weather-history / imd-rainfall end date")
    sub.add_parser("prepare", help="raw files -> clean standard layers")
    sub.add_parser("terrain", help="DEM -> flow directions, accumulation, HAND, depressions, flowlines")
    sub.add_parser("runoff", help="curve numbers + water-to-spot matrix + design-storm runoff by area")
    pl = sub.add_parser("plan", help="rain-capture site plan within a budget")
    pl.add_argument("--budget", type=float, default=None, help="rupees, e.g. 5e7 for Rs 5 crore")
    pl.add_argument("--storm-mm", type=float, default=None, help="design storm depth (mm)")
    sub.add_parser("status", help="what data is in place and what to run next")

    sub.add_parser("storms", help="detect storms; rain, wind and inflow per storm")
    sm = sub.add_parser("simulate", help="real mode without reports: simulate flood / tree-fall reports on the real "
                                         "city (labelled simulated_reports)")
    sm.add_argument("--seed", type=int, default=11)
    sm.add_argument("--flood-rate", type=float, default=None, help="share of spot-storms that flood (default 0.06)")
    sm.add_argument("--falls-per-storm", type=float, default=None, help="average tree falls per storm (default 15)")
    sm.add_argument("--remove", action="store_true", help="delete the simulated report files")
    sub.add_parser("labels", help="build training labels from reports, coverage and complaints")
    t = sub.add_parser("train", help="train models (with cross-validation and baselines)")
    t.add_argument("model", nargs="?", default="all", choices=["all", "waterlogging", "treefall"])
    sub.add_parser("evaluate", help="season-by-season checks, lead time, figures for the paper")
    pr = sub.add_parser("predict", help="risk for a what-if storm")
    pr.add_argument("--rain-mm", type=float, default=60, help="storm total (mm)")
    pr.add_argument("--peak60-mm", type=float, default=None, help="wettest hour (mm)")
    pr.add_argument("--gust-kmh", type=float, default=50)
    pr.add_argument("--ante5-mm", type=float, default=20, help="rain in the 5 days before")
    c = sub.add_parser("crews", help="where to station pumps and tree teams; pruning list")
    c.add_argument("--pumps", type=int, default=None)
    c.add_argument("--tree-teams", type=int, default=None)
    sub.add_parser("live", help="pull the Open-Meteo forecast and compute risk now / +1 / +3 / +6 h")
    sub.add_parser("export", help="write the files the web app reads")
    sv = sub.add_parser("serve", help="run the web app (API + map) on http://127.0.0.1:8000")
    sv.add_argument("--host", default=None)
    sv.add_argument("--port", type=int, default=None)
    al = sub.add_parser("alerts", help="send Telegram alerts for subscribed routes")
    al.add_argument("--dry-run", action="store_true", help="print the messages instead of sending")
    al.add_argument("--who", action="store_true", help="list chat ids of people who messaged the bot")
    sub.add_parser("push-db", help="upload outputs to Supabase/PostGIS (needs SUPABASE_DB_URL)")
    ci = sub.add_parser("citizen", help="copy reports from the app's Report screen into the training-label folders")
    ci.add_argument("--all", action="store_true", help="re-export every report, including ones exported before")
    a = sub.add_parser("all", help="run every step in order (demo mode: generates the city first)")
    a.add_argument("--seed", type=int, default=7)
    a.add_argument("--regenerate", action="store_true", help="demo mode: rebuild the demo city")
    sub.add_parser("timeseries", help="read rain, wind, reports, label coverage and complaints (the non-map half of prepare)")
    sub.add_parser("rebuild-rain", help="after new rain, wind or report files: redo rain, storms, (simulate,) labels, "
                                        "models, plan, crews, report and app data; keeps terrain and runoff, so it runs "
                                        "where Windows blocks rasterio (about 20 minutes)")
    return p


def _hoist_mode(argv: list[str]) -> list[str]:
    """Accept --mode after the command too (`all --mode demo`), as the docs write it."""
    for i, a in enumerate(argv):
        if a == "--mode" and i + 1 < len(argv):
            return ["--mode", argv[i + 1]] + argv[:i] + argv[i + 2:]
        if a.startswith("--mode="):
            return [a] + argv[:i] + argv[i + 1:]
    return argv


def main(argv=None):
    args = build_parser().parse_args(_hoist_mode(list(sys.argv[1:] if argv is None else argv)))
    cfg = load_config(args.config, args.mode)
    log.info(f"{cfg.title} | mode: {cfg.mode} | data: {cfg.raw_dir}")
    fn = {"all": cmd_all, "rebuild-rain": cmd_rebuild_rain}.get(args.cmd) or COMMANDS[args.cmd]
    try:
        fn(cfg, args)
    except FileNotFoundError as e:
        log.warn(str(e))
        sys.exit(2)
    except ImportError as e:  # e.g. a package's DLL blocked by Windows while building rasters
        log.warn(f"cannot run this step: {_import_problem(e)}")
        sys.exit(3)


if __name__ == "__main__":
    main()
