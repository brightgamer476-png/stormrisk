"""IMD 0.25-degree daily gridded rainfall (gauge-based, free), one NetCDF file per year.

Source: India Meteorological Department, Pune, https://imdpune.gov.in/cmpg/Griddata/Rainfall_25_NetCDF.html
(Pai et al. 2014, MAUSAM 65(1):1-18). Each file is about 25 MB and covers all of India; the rain step reads only
the cells around the city. Used by stormrisk/rain/imd.py to correct the daily totals of the hourly rain series.
"""
from __future__ import annotations

import time

from stormrisk import log
from stormrisk.download.common import raw_dir, session

URL = "https://imdpune.gov.in/cmpg/Griddata/RF25.php"


def download_imd_rainfall(cfg, start: str, end: str, force: bool = False) -> None:
    d = raw_dir(cfg, "imd_rainfall")
    y0, y1 = int(str(start)[:4]), int(str(end)[:4])
    for y in range(y0, y1 + 1):
        out = d / f"ind{y}_rfp25.nc"
        if out.exists() and out.stat().st_size > 1_000_000 and not force:
            log.info(f"  have IMD rainfall {y}")
            continue
        for attempt in range(3):
            try:
                with session().post(URL, data={"RF25": str(y)}, stream=True, timeout=300) as r:
                    r.raise_for_status()
                    tmp = out.with_suffix(".part")
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                head = tmp.read_bytes()[:3]
                if head != b"CDF":  # IMD answers with a page, not a file, for years it has not published yet
                    tmp.unlink()
                    log.warn(f"  IMD has no gridded rainfall file for {y} yet")
                    break
                tmp.replace(out)
                log.info(f"  IMD rainfall {y}: {out.stat().st_size / 1e6:.1f} MB")
                break
            except Exception as e:
                if attempt == 2:
                    log.warn(f"  IMD rainfall {y} failed: {e}")
                time.sleep(3 * (attempt + 1))
