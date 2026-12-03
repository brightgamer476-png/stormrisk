"""OpenStreetMap layers, from a Geofabrik extract (osm.source: geofabrik, the default) or through the Overpass API
(osm.source: overpass; no account, please keep requests modest; the public servers are often overloaded).

Writes GeoJSON into the raw folders:
  roads/osm_roads.geojson            highway lines (incl. tunnel/layer tags -> underpasses)
  drains/osm_waterways.geojson       drains, canals, streams
  lakes/osm_water.geojson            lakes, tanks, ponds
  public_sites/osm_public_sites.geojson   parks, playgrounds, schools, hospitals, government offices
"""
from __future__ import annotations

import time

import geopandas as gpd
import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import linemerge, polygonize, unary_union

from stormrisk import log
from stormrisk.download.common import get_json, raw_dir

ENDPOINTS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
             "https://overpass.private.coffee/api/interpreter"]

ROAD_RE = "^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|service|road|" \
          "motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"
TAGS_KEEP = ["name", "highway", "lanes", "width", "tunnel", "layer", "covered", "waterway", "natural", "water",
             "leisure", "landuse", "amenity", "office", "building", "access"]

QUERIES = {
    "roads": ('way["highway"~"{re}"]({bb});', True, "line"),
    "waterways": ('way["waterway"~"^(drain|canal|stream|river|ditch)$"]({bb});', False, "line"),
    "water": ('(way["natural"="water"]({bb});relation["natural"="water"]({bb});way["landuse"="reservoir"]({bb});'
              'way["water"~"^(lake|reservoir|pond|basin)$"]({bb}););', False, "area"),
    "public": ('(way["leisure"~"^(park|playground|garden|pitch|recreation_ground|sports_centre|stadium)$"]({bb});'
               'relation["leisure"="park"]({bb});way["landuse"~"^(grass|recreation_ground|village_green)$"]({bb});'
               'way["amenity"~"^(school|college|university|hospital|townhall|police|fire_station|library|'
               'community_centre|courthouse)$"]({bb});relation["amenity"~"^(school|college|university|hospital)$"]({bb});'
               'way["office"="government"]({bb}););', False, "area"),
}


def _overpass(q: str) -> dict:
    last = None
    for ep in ENDPOINTS:
        try:
            return get_json(ep, method="post", data={"data": q}, tries=2, timeout=900)
        except Exception as e:
            last = e
            log.warn(f"  {ep} failed, trying the next mirror")
    raise RuntimeError(f"all Overpass endpoints failed: {last}")


def _tiles(b, step):
    xs = np.arange(b[0], b[2], step)
    ys = np.arange(b[1], b[3], step)
    for x in xs:
        for y in ys:
            yield (y, x, min(y + step, b[3]), min(x + step, b[2]))  # south, west, north, east


def _to_features(elements, kind: str):
    feats = []
    for el in elements:
        tags = el.get("tags", {})
        props = {k: tags.get(k) for k in TAGS_KEEP if k in tags}
        props["osm_id"] = f"{el['type'][0]}{el['id']}"
        if el["type"] == "way" and "geometry" in el:
            coords = [(p["lon"], p["lat"]) for p in el["geometry"]]
            if len(coords) < 2:
                continue
            closed = coords[0] == coords[-1] and len(coords) >= 4
            geom = Polygon(coords) if (kind == "area" and closed) else LineString(coords)
            if kind == "area" and not closed:
                continue
        elif el["type"] == "relation" and "members" in el:
            outers = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]]) for m in el["members"]
                      if m.get("role") in ("outer", "") and m.get("geometry") and len(m["geometry"]) >= 2]
            inners = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]]) for m in el["members"]
                      if m.get("role") == "inner" and m.get("geometry") and len(m["geometry"]) >= 2]
            polys = list(polygonize(linemerge(outers))) if outers else []
            if not polys:
                continue
            geom = unary_union(polys)
            holes = list(polygonize(linemerge(inners))) if inners else []
            if holes:
                geom = geom.difference(unary_union(holes))
        else:
            continue
        if not geom.is_valid:
            geom = geom.buffer(0)
        feats.append({**props, "geometry": geom})
    return feats


GEOFABRIK = "https://download.geofabrik.de/asia/india/southern-zone-latest.osm.pbf"
WATERWAYS = ("drain", "canal", "stream", "river", "ditch")
PUBLIC = {"leisure": ("park", "playground", "garden", "pitch", "recreation_ground", "sports_centre", "stadium"),
          "landuse": ("grass", "recreation_ground", "village_green"),
          "amenity": ("school", "college", "university", "hospital", "townhall", "police", "fire_station", "library",
                      "community_centre", "courthouse"),
          "office": ("government",)}


def _hstore(s) -> dict:
    """GDAL's other_tags ('"lanes"=>"2","tunnel"=>"yes"') as a dict."""
    if not isinstance(s, str) or not s:
        return {}
    out = {}
    for part in s.split('","'):
        k, _, v = part.strip('"').partition('"=>"')
        out[k] = v
    return out


def _from_pbf(cfg, force: bool) -> None:
    """The same four files as the Overpass route, cut from a Geofabrik extract (one download, no busy servers)."""
    import pyogrio

    from stormrisk.download.common import fetch
    pbf = fetch(str(cfg.get("osm.geofabrik_url", GEOFABRIK)), cfg.cache_dir / "geofabrik" / "southern-zone-latest.osm.pbf",
                force=force, timeout=600)
    b = tuple(cfg.bbox)
    road_types = set(road_regex(cfg).strip("^$()").split("|"))
    extra = ["lanes", "width", "tunnel", "layer", "covered", "water", "access", "office"]

    def tags(df, keys):
        h = df.other_tags.map(_hstore) if "other_tags" in df else None
        for k in keys:
            if k not in df:
                df[k] = h.map(lambda d: d.get(k)) if h is not None else None
        return df

    outs = {"roads": raw_dir(cfg, "roads") / "osm_roads.geojson", "waterways": raw_dir(cfg, "drains") / "osm_waterways.geojson",
            "water": raw_dir(cfg, "lakes") / "osm_water.geojson", "public": raw_dir(cfg, "public_sites") / "osm_public_sites.geojson"}
    if all(p.exists() for p in outs.values()) and not force:
        log.info("  have the OSM layers")
        return
    log.info("reading roads and waterways from the extract (a few minutes)")
    lines = pyogrio.read_dataframe(pbf, layer="lines", bbox=b, where="highway IS NOT NULL OR waterway IS NOT NULL")
    lines = tags(lines, extra)
    lines["osm_id"] = "w" + lines.osm_id.astype(str)
    roads = lines[lines.highway.isin(road_types)]
    roads[["osm_id", "name", "highway", "lanes", "width", "tunnel", "layer", "covered", "access", "geometry"]] \
        .to_file(outs["roads"], driver="GeoJSON")
    log.info(f"  saved {outs['roads']} ({len(roads):,} roads)")
    ww = lines[lines.waterway.isin(WATERWAYS)]
    ww[["osm_id", "name", "waterway", "tunnel", "covered", "geometry"]].to_file(outs["waterways"], driver="GeoJSON")
    log.info(f"  saved {outs['waterways']} ({len(ww):,} waterways)")

    log.info("reading lakes, parks and public sites from the extract")
    cond = " OR ".join([f"{k} IN ({','.join(repr(v) for v in vals)})" for k, vals in PUBLIC.items()]
                       + ["natural = 'water'", "landuse = 'reservoir'", "other_tags LIKE '%\"water\"=>%'"])
    poly = pyogrio.read_dataframe(pbf, layer="multipolygons", bbox=b, where=cond)
    poly = tags(poly, extra)
    poly["osm_id"] = poly.osm_way_id.fillna(poly.osm_id).map(lambda v: f"w{v}" if v is not None else None)
    is_water = (poly.natural == "water") | (poly.landuse == "reservoir") | poly.water.isin(["lake", "reservoir", "pond", "basin"])
    water = poly[is_water]
    water[["osm_id", "name", "natural", "water", "landuse", "geometry"]].to_file(outs["water"], driver="GeoJSON")
    log.info(f"  saved {outs['water']} ({len(water):,} water bodies)")
    pub = poly[~is_water].copy()
    keep = pd_any(pub, PUBLIC)
    pub = pub[keep]
    pub["kind"] = pub[["leisure", "amenity", "landuse", "office"]].bfill(axis=1).iloc[:, 0]
    pub[["osm_id", "name", "leisure", "amenity", "landuse", "office", "kind", "geometry"]].to_file(outs["public"], driver="GeoJSON")
    log.info(f"  saved {outs['public']} ({len(pub):,} parks, schools and public sites)")


def pd_any(df, spec: dict):
    m = np.zeros(len(df), dtype=bool)
    for k, vals in spec.items():
        if k in df:
            m |= df[k].isin(vals).to_numpy()
    return m


def road_regex(cfg) -> str:
    """ROAD_RE without the highway types listed in osm.exclude_highway (e.g. service lanes in a big city)."""
    skip = set(cfg.get("osm.exclude_highway", []) or [])
    keep = [t for t in ROAD_RE.strip("^$()").split("|") if t not in skip]
    return "^(" + "|".join(keep) + ")$"


def download_osm(cfg, force: bool = False) -> None:
    if str(cfg.get("osm.source", "overpass")).lower() == "geofabrik":
        _from_pbf(cfg, force)
        return
    b = cfg.bbox
    # dense city centres time out on the public Overpass servers with big tiles: osm.tile_deg sets the road tile size
    targets = {"roads": ("roads", "osm_roads.geojson", float(cfg.get("osm.tile_deg", 0.12))),
               "waterways": ("drains", "osm_waterways.geojson", 0.25),
               "water": ("lakes", "osm_water.geojson", 0.5), "public": ("public_sites", "osm_public_sites.geojson", 0.25)}
    for key, (layer, fname, step) in targets.items():
        out = raw_dir(cfg, layer) / fname
        if out.exists() and not force:
            log.info(f"  have {out.name}")
            continue
        template, _, kind = QUERIES[key]
        feats, seen = [], set()
        tiles = list(_tiles(b, step))
        log.info(f"OSM {key}: {len(tiles)} request(s)")
        for t in tiles:
            bb = ",".join(f"{v:.5f}" for v in t)
            q = f"[out:json][timeout:600];{template.format(re=road_regex(cfg), bb=bb)}out geom tags;"
            data = _overpass(q)
            for f in _to_features(data.get("elements", []), kind):
                if f["osm_id"] not in seen:
                    seen.add(f["osm_id"])
                    feats.append(f)
            time.sleep(2)
        if not feats:
            log.warn(f"  no OSM {key} found")
            continue
        g = gpd.GeoDataFrame(feats, geometry="geometry", crs="EPSG:4326")
        if key == "public":
            g["kind"] = g[["leisure", "amenity", "landuse", "office"]].bfill(axis=1).iloc[:, 0] \
                if {"leisure", "amenity", "landuse", "office"} <= set(g.columns) else None
        g.to_file(out, driver="GeoJSON")
        log.info(f"  saved {out} ({len(g):,} features)")
