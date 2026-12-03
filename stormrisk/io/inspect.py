"""`python -m stormrisk inspect <file> --layer trees` : look inside a raw file before using it."""
from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd

from stormrisk.io.readers import match_columns, read_any


def inspect_file(cfg, path: str, layer: str | None = None, rows: int = 5) -> None:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    al = cfg.aliases()
    df = read_any(p, al["common"])
    print(f"\nFile: {p}  ({p.stat().st_size / 1e6:.1f} MB)")
    print(f"Rows: {len(df):,}   Columns: {len(df.columns)}")
    if isinstance(df, gpd.GeoDataFrame):
        g = df.geometry
        print(f"Geometry: {g.geom_type.value_counts().to_dict()}   CRS: {df.crs}")
        if len(df):
            print(f"Extent (lon/lat): {[round(float(v), 5) for v in df.to_crs(4326).total_bounds]}")
    print("\nColumns:")
    for c in df.columns:
        if c == "geometry":
            continue
        s = df[c]
        ex = s.dropna().astype(str).head(3).tolist()
        print(f"  {c!r:40s} filled {s.notna().mean() * 100:5.1f}%   e.g. {ex}")
    if layer:
        key = layer if layer in al else {"events": "events", "waterlogging": "events", "treefall": "events"}.get(layer)
        if key not in al:
            print(f"\n(no alias table called '{layer}'; choose from: {', '.join(k for k in al if k != 'common')})")
        else:
            m = match_columns(df.columns, al[key])
            print(f"\nColumn matching for layer '{key}':")
            for canon in al[key]:
                print(f"  {canon:15s} <- {m.get(canon, '(not found)')}")
            print("\nAdd unmatched names to config/column_aliases.yaml if a needed field shows '(not found)'.")
    with pd.option_context("display.max_columns", 20, "display.width", 160):
        print("\nFirst rows:")
        print(pd.DataFrame(df.drop(columns="geometry", errors="ignore")).head(rows).to_string())
