"""`python -m stormrisk status`: which datasets are in place, what is built, what to run next."""
from __future__ import annotations

from stormrisk.io.readers import list_files
from stormrisk.io.schemas import LAYERS

ESSENTIAL = {
    "dem": "terrain", "landcover": "runoff", "flood_spots": "waterlogging model", "gauges": "storms",
    "rainfall": "storms", "waterlogging_events": "waterlogging labels", "label_sources": "negative labels",
    "roads": "tree-fall + road risk", "trees": "tree-fall model", "wind": "tree-fall model",
}

OUTPUTS = [
    ("layers/spots.parquet", "prepare"), ("terrain/grid.json", "terrain"), ("runoff/meta.json", "runoff"),
    ("storms/storms.parquet", "storms"), ("labels/waterlogging_labels.parquet", "labels"),
    ("models/waterlogging/model.txt", "train"), ("models/treefall/model.txt", "train"),
    ("planner/plan_summary.json", "plan"), ("crews/crews.json", "crews"), ("web/meta.json", "export"),
]


def print_status(cfg) -> None:
    print(f"\nMode: {cfg.mode}   raw data: {cfg.raw_dir}\n")
    print("Datasets")
    for layer in LAYERS:
        files = list_files(cfg.raw(layer), exts={".tif", ".tiff", ".kml", ".kmz", ".zip", ".csv", ".geojson", ".json",
                                                 ".gpkg", ".shp", ".parquet", ".xlsx", ".xls", ".tsv", ".txt"})
        mark = "OK " if files else ("-- " if layer not in ESSENTIAL else "!! ")
        need = f"(needed for {ESSENTIAL[layer]})" if layer in ESSENTIAL and not files else ""
        names = ", ".join(f.name for f in files[:3]) + (" ..." if len(files) > 3 else "")
        print(f"  {mark}{layer:20s} {len(files):3d} file(s)  {names} {need}")
    print("\nBuilt outputs")
    nxt = None
    for rel, step in OUTPUTS:
        ok = cfg.out(*rel.split("/"), mkdir=False).exists()
        print(f"  {'OK ' if ok else '-- '}{rel:42s} ({step})")
        if not ok and nxt is None:
            nxt = step
    if nxt:
        print(f"\nNext: python -m stormrisk {nxt}" + (" (or `all`)" if cfg.is_demo else ""))
    else:
        print("\nEverything is built. Start the app: python -m stormrisk serve")
