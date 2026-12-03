"""HTTP helpers with retries, progress and polite headers."""
from __future__ import annotations

import time
from pathlib import Path

import requests

from stormrisk import log

UA = "stormrisk-research/0.1 (student flood + tree-fall research project; python-requests)"


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    return s


def fetch(url: str, dest: Path, force: bool = False, tries: int = 4, timeout: int = 120, params=None) -> Path:
    """Download url -> dest (skips if present unless force). Writes to .part first, so partial files never count."""
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > 0 and not force:
        log.info(f"  have {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last = None
    for attempt in range(1, tries + 1):
        try:
            with session().get(url, stream=True, timeout=timeout, params=params) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0))
                got, t0, shown = 0, time.time(), 0.0
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1 << 20):
                        f.write(chunk)
                        got += len(chunk)
                        if time.time() - shown > 5:
                            pct = f" {got / total * 100:.0f}%" if total else ""
                            log.info(f"  {dest.name}: {got / 1e6:.1f} MB{pct}")
                            shown = time.time()
            tmp.replace(dest)
            log.info(f"  saved {dest} ({got / 1e6:.1f} MB in {time.time() - t0:.0f}s)")
            return dest
        except Exception as e:  # network hiccup: retry with backoff
            last = e
            log.warn(f"  attempt {attempt}/{tries} for {dest.name} failed: {e}")
            time.sleep(min(30, 2 ** attempt))
    if tmp.exists():
        tmp.unlink()
    raise RuntimeError(f"could not download {url}: {last}")


def get_json(url: str, params=None, tries: int = 4, timeout: int = 180, method: str = "get", data=None):
    last = None
    for attempt in range(1, tries + 1):
        try:
            s = session()
            r = s.post(url, data=data, timeout=timeout) if method == "post" else s.get(url, params=params, timeout=timeout)
            if r.status_code == 429:
                raise RuntimeError("rate limited (429)")
            r.raise_for_status()
            return r.json()
        except Exception as e:
            last = e
            log.warn(f"  attempt {attempt}/{tries} failed: {e}")
            time.sleep(min(60, 3 * 2 ** attempt))
    raise RuntimeError(f"request failed: {url}: {last}")


def raw_dir(cfg, layer: str) -> Path:
    d = cfg.raw(layer)
    d.mkdir(parents=True, exist_ok=True)
    return d


def bbox_buffered(cfg, deg: float = 0.03) -> list[float]:
    b = cfg.bbox
    return [b[0] - deg, b[1] - deg, b[2] + deg, b[3] + deg]
