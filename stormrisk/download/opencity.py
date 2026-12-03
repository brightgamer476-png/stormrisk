"""OpenCity (data.opencity.in, a CKAN portal) downloads. Links live in config/opencity_sources.yaml."""
from __future__ import annotations

from stormrisk import log
from stormrisk.download.common import fetch, get_json, raw_dir

API = "https://data.opencity.in/api/3/action"


def resource_url(resource_id: str) -> str:
    r = get_json(f"{API}/resource_show", params={"id": resource_id})
    return r["result"]["url"]


def list_dataset(slug: str) -> None:
    r = get_json(f"{API}/package_show", params={"id": slug})["result"]
    print(f"\n{r.get('title')}  (updated {r.get('metadata_modified', '')[:10]})")
    for res in r.get("resources", []):
        print(f"  [{res.get('format', ''):6s}] {res.get('name')}\n           id={res.get('id')}\n           {res.get('url')}")


def download_opencity(cfg, only: str | None = None, force: bool = False, list_slug: str | None = None) -> None:
    if list_slug:
        list_dataset(list_slug)
        return
    sources = cfg.opencity_sources()
    for group, spec in sources.items():
        if only and group != only:
            continue
        log.info(f"OpenCity: {group} ({spec.get('dataset')})")
        d = raw_dir(cfg, group)
        for f in spec["files"]:
            try:
                url = f.get("url") or resource_url(f["resource_id"])
                fetch(url, d / f["name"], force=force)
            except Exception as e:
                log.warn(f"  {f['name']}: {e}  -> check `download opencity --list {spec.get('dataset')}`")
    log.info("OpenCity asks research users to email opencity@oorvani.in, credit OpenCity and share the paper link.")
