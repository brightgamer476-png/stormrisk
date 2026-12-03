"""Citizen reports (from the app's Report screen) -> training-label files.

The app saves every report to data/processed/<mode>/citizen/reports.csv. Nothing goes into training by itself:
`python -m stormrisk citizen` writes the reports in the label format to

    data/raw/waterlogging_events/citizen_reports.csv   (kind = water)
    data/raw/treefall_events/citizen_reports.csv       (kind = tree)

Open those files, delete the rows you could not confirm (a photo helps), save, then run
`python -m stormrisk labels` and `python -m stormrisk train`. Re-running `citizen` keeps your deletions:
reports already decided on (exported before) are not added back unless you pass --all.

Citizen reports are positives only. Do not add a 'citizen' row to label_sources.csv with a negative weight:
nobody is watching every spot, so a missing citizen report says nothing.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from stormrisk import log

FIELDS = {
    "water": ["timestamp", "date", "lat", "lon", "spot_id", "source", "depth_cm", "notes"],
    "tree": ["timestamp", "date", "lat", "lon", "source", "species", "girth_cm", "notes"],
}
TARGET = {"water": "waterlogging_events", "tree": "treefall_events"}


def _read_reports(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def cli_citizen(cfg, args=None) -> None:
    src = cfg.out("citizen", "x", mkdir=False).parent
    reports = _read_reports(src / "reports.csv")
    if not reports:
        log.warn(f"no citizen reports yet ({src / 'reports.csv'}). They are created by the app's Report screen.")
        return
    seen_file = src / "exported_ids.json"
    seen = set(json.loads(seen_file.read_text(encoding="utf-8"))) if seen_file.exists() else set()
    take_all = bool(getattr(args, "all", False))
    for kind, layer in TARGET.items():
        rows = [r for r in reports if r.get("kind") == kind and (take_all or r["id"] not in seen)]
        out = cfg.raw(layer) / "citizen_reports.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        existing = _read_reports(out) if not take_all else []
        new = []
        for r in rows:
            photo = f" photo: {r['photo']}" if r.get("photo") else ""
            row = {k: "" for k in FIELDS[kind]}
            row.update({"timestamp": r["time"].replace("T", " "), "lat": r["lat"], "lon": r["lon"], "source": "citizen",
                        "notes": (r.get("note", "") + photo).strip() + f" [report {r['id']}]"})
            new.append(row)
        if not new and not existing:
            continue
        with open(out, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS[kind])
            w.writeheader()
            w.writerows(existing + new)
        log.info(f"{layer}: {len(new)} new citizen reports added to {out} ({len(existing)} kept from before)")
    seen |= {r["id"] for r in reports}
    seen_file.write_text(json.dumps(sorted(seen)), encoding="utf-8")
    log.info("Check the rows (delete anything you could not confirm), then run: python -m stormrisk labels; "
             "python -m stormrisk train")
