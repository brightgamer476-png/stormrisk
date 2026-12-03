"""`python -m stormrisk push-db`: upload layers and results to Supabase (PostgreSQL + PostGIS).

1. Create a Supabase project; in SQL editor run db/schema.sql (enables PostGIS, creates tables + read policies).
2. Project settings -> Database -> connection string (URI). Then in PowerShell:
     $env:SUPABASE_DB_URL = "postgresql://postgres:<password>@<host>:5432/postgres"
3. pip install sqlalchemy geoalchemy2 "psycopg[binary]"
4. python -m stormrisk push-db
Tables are replaced on every push. The web app keeps working from local files; Supabase is for sharing
results with other apps, a hosted dashboard or the city's GIS team.
"""
from __future__ import annotations

import os

import pandas as pd

from stormrisk import log
from stormrisk.io.layers import read_layer


def cli_push(cfg, args=None) -> None:
    url = os.environ.get("SUPABASE_DB_URL")
    if not url:
        log.warn("set SUPABASE_DB_URL (see stormrisk/export/supabase.py for the steps)")
        return
    try:
        from sqlalchemy import create_engine
    except ImportError:
        log.warn('pip install sqlalchemy geoalchemy2 "psycopg[binary]"')
        return
    url = url.replace("postgresql://", "postgresql+psycopg://", 1) if url.startswith("postgresql://") else url
    eng = create_engine(url)
    rdir = cfg.out("runoff", "x", mkdir=False).parent
    mdir = cfg.out("models", "waterlogging", "x", mkdir=False).parent
    jobs = []
    spots = read_layer(cfg, "spots")
    if spots is not None:
        s = spots.copy()
        if (rdir / "spots_hydro.parquet").exists():
            s = s.merge(pd.read_parquet(rdir / "spots_hydro.parquet").drop(columns=["local_cell", "drain_cell"]),
                        on="spot_id", how="left")
        if (mdir / "spot_thresholds.parquet").exists():
            s = s.merge(pd.read_parquet(mdir / "spot_thresholds.parquet"), on="spot_id", how="left")
        jobs.append(("spots", s.to_crs(4326)))
    seg = read_layer(cfg, "segments")
    if seg is not None:
        jobs.append(("road_segments", seg.to_crs(4326)))
    for name, table in (("drains", "drains"), ("lakes", "lakes"), ("wards", "wards")):
        g = read_layer(cfg, name)
        if g is not None:
            jobs.append((table, g.to_crs(4326)))
    for name, path in (("storms", cfg.out("storms", "storms.parquet", mkdir=False)),
                       ("waterlogging_labels", cfg.out("labels", "waterlogging_labels.parquet", mkdir=False))):
        if path.exists():
            jobs.append((name, pd.read_parquet(path)))
    live = cfg.out("live", "spots_h0.parquet", mkdir=False)
    if live.exists():
        jobs.append(("live_spot_risk", pd.read_parquet(live)))
    from sqlalchemy import inspect, text
    insp = inspect(eng)
    for table, df in jobs:
        if insp.has_table(table):
            # keep the table (its keys and access policies); replace the rows, keep only known columns
            cols = {c["name"] for c in insp.get_columns(table)}
            df = df[[c for c in df.columns if c in cols]]
            with eng.begin() as con:
                con.execute(text(f'truncate table "{table}" cascade'))
            mode = "append"
        else:
            mode = "replace"
        if hasattr(df, "to_postgis"):
            df.to_postgis(table, eng, if_exists=mode, index=False)
        else:
            df.to_sql(table, eng, if_exists=mode, index=False)
        log.info(f"pushed {table}: {len(df):,} rows")
