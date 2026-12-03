"""Streaming KML / KMZ reader with no GDAL dependency.

Government KML files (KSRSAC, BBMP, OpenCity) store attributes in three different ways:
  * <ExtendedData><Data name="..."><value>..</value></Data>
  * <ExtendedData><SchemaData><SimpleData name="..">..</SimpleData>
  * an HTML table inside <description>  (typical of ArcGIS / QGIS exports)
This reader collects all three, plus the Placemark <name> and the enclosing <Folder> name.
It streams with iterparse, so a 700,000-tree census does not need gigabytes of RAM.
"""
from __future__ import annotations

import html
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import IO, Iterator

import geopandas as gpd
import pandas as pd
from shapely.geometry import (GeometryCollection, LineString, MultiLineString, MultiPoint,
                              MultiPolygon, Point, Polygon)

_TR = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
GEOM_TAGS = {"Point", "LineString", "LinearRing", "Polygon", "MultiGeometry", "Track"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag.split(":")[-1]


def _coords(text: str | None) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    if not text:
        return pts
    for tok in text.split():
        parts = tok.split(",")
        if len(parts) >= 2:
            try:
                pts.append((float(parts[0]), float(parts[1])))
            except ValueError:
                continue
    return pts


def _child(el: ET.Element, name: str) -> ET.Element | None:
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _find_desc(el: ET.Element, name: str) -> ET.Element | None:
    for c in el.iter():
        if _local(c.tag) == name:
            return c
    return None


def _ring(el: ET.Element | None) -> list[tuple[float, float]]:
    if el is None:
        return []
    c = _find_desc(el, "coordinates")
    return _coords(c.text if c is not None else None)


def _geometry(el: ET.Element):
    tag = _local(el.tag)
    if tag == "Point":
        pts = _coords(getattr(_find_desc(el, "coordinates"), "text", None))
        return Point(pts[0]) if pts else None
    if tag in ("LineString", "LinearRing"):
        pts = _coords(getattr(_find_desc(el, "coordinates"), "text", None))
        return LineString(pts) if len(pts) >= 2 else None
    if tag == "Polygon":
        outer = _ring(_child(el, "outerBoundaryIs"))
        if len(outer) < 3:
            return None
        holes = [_ring(c) for c in el if _local(c.tag) == "innerBoundaryIs"]
        poly = Polygon(outer, [h for h in holes if len(h) >= 3])
        return poly if poly.is_valid else poly.buffer(0)
    if tag == "Track":  # gx:Track -> line through its coords
        pts = []
        for c in el:
            if _local(c.tag) == "coord" and c.text:
                v = c.text.split()
                if len(v) >= 2:
                    pts.append((float(v[0]), float(v[1])))
        return LineString(pts) if len(pts) >= 2 else None
    if tag == "MultiGeometry":
        parts = [g for g in (_geometry(c) for c in el if _local(c.tag) in GEOM_TAGS) if g is not None]
        flat = []
        for g in parts:
            flat.extend(getattr(g, "geoms", [g]))
        if not flat:
            return None
        kinds = {g.geom_type for g in flat}
        if kinds == {"Point"}:
            return MultiPoint(flat)
        if kinds == {"LineString"}:
            return MultiLineString(flat)
        if kinds <= {"Polygon"}:
            return MultiPolygon(flat)
        return GeometryCollection(flat)
    return None


def _description_fields(desc: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in _TR.findall(desc):
        cells = [html.unescape(_TAG.sub("", c)).strip() for c in _TD.findall(row)]
        if len(cells) == 2 and cells[0] and len(cells[0]) < 60:
            out[cells[0]] = cells[1]
    if out:
        return out
    text = html.unescape(_TAG.sub("\n", desc))
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            if 0 < len(k) < 40 and not k.lower().startswith("http"):
                out[k] = v.strip()
    return out


def iter_placemarks(stream: IO[bytes]) -> Iterator[dict]:
    """Yield one dict per Placemark: name, folder, attributes..., geometry (shapely, lon/lat)."""
    elem_stack: list[ET.Element] = []
    folder_names: list[str | None] = []
    for event, el in ET.iterparse(stream, events=("start", "end")):
        tag = _local(el.tag)
        if event == "start":
            elem_stack.append(el)
            if tag in ("Folder", "Document"):
                folder_names.append(None)
            continue
        # event == "end"
        elem_stack.pop()
        parent = elem_stack[-1] if elem_stack else None
        if tag == "name" and parent is not None and _local(parent.tag) in ("Folder", "Document") and folder_names:
            if folder_names[-1] is None:
                folder_names[-1] = (el.text or "").strip()
        elif tag in ("Folder", "Document"):
            if folder_names:
                folder_names.pop()
        elif tag == "Placemark":
            rec: dict = {}
            nm = _child(el, "name")
            rec["name"] = (nm.text or "").strip() if nm is not None and nm.text else None
            folder = next((f for f in reversed(folder_names) if f), None)
            rec["folder"] = folder
            ext = _child(el, "ExtendedData")
            if ext is not None:
                for d in ext.iter():
                    lt = _local(d.tag)
                    if lt == "Data" and d.get("name"):
                        v = _child(d, "value")
                        rec[d.get("name")] = (v.text or "").strip() if v is not None and v.text else None
                    elif lt == "SimpleData" and d.get("name"):
                        rec[d.get("name")] = (d.text or "").strip() if d.text else None
            desc = _child(el, "description")
            if desc is not None and desc.text:
                fields = _description_fields(desc.text)
                for k, v in fields.items():
                    rec.setdefault(k, v)
                if not fields:
                    rec["description"] = _TAG.sub(" ", html.unescape(desc.text)).strip()[:500]
            geom = None
            for c in el:
                if _local(c.tag) in GEOM_TAGS:
                    geom = _geometry(c)
                    break
            rec["geometry"] = geom
            yield rec
            el.clear()
            if parent is not None:
                try:
                    parent.remove(el)
                except ValueError:
                    pass


def _open_kml_stream(path: Path) -> list[tuple[str, IO[bytes]]]:
    """Return (name, binary stream) for a .kml, or for every .kml inside a .kmz/.zip."""
    if path.suffix.lower() == ".kml":
        return [(path.name, open(path, "rb"))]
    zf = zipfile.ZipFile(path)
    names = [n for n in zf.namelist() if n.lower().endswith(".kml")]
    out = []
    for n in names:
        out.append((n, io.BufferedReader(zf.open(n))))  # type: ignore[arg-type]
    return out


def read_kml(path: str | Path, limit: int | None = None) -> gpd.GeoDataFrame:
    """Read a .kml or .kmz (or a zip of KMLs) into a GeoDataFrame in EPSG:4326."""
    path = Path(path)
    records: list[dict] = []
    for name, stream in _open_kml_stream(path):
        with stream:
            for rec in iter_placemarks(stream):
                rec["kml_part"] = name
                records.append(rec)
                if limit and len(records) >= limit:
                    break
        if limit and len(records) >= limit:
            break
    if not records:
        return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs="EPSG:4326")
    df = pd.DataFrame.from_records(records)
    geom = df.pop("geometry")
    gdf = gpd.GeoDataFrame(df, geometry=list(geom), crs="EPSG:4326")
    # drop all-empty attribute columns
    empty = [c for c in gdf.columns if c != "geometry" and gdf[c].isna().all()]
    return gdf.drop(columns=empty)


def write_kml(gdf: gpd.GeoDataFrame, path: str | Path, name_col: str | None = None,
              doc_name: str = "layer", folder: str | None = None) -> None:
    """Minimal KML writer (points, lines, polygons) with ExtendedData. Used by the demo city."""
    gdf = gdf.to_crs("EPSG:4326")
    esc = html.escape

    def coords(seq):
        return " ".join(f"{x:.7f},{y:.7f},0" for x, y in seq)

    def geom_xml(g) -> str:
        if g is None or g.is_empty:
            return ""
        t = g.geom_type
        if t == "Point":
            return f"<Point><coordinates>{g.x:.7f},{g.y:.7f},0</coordinates></Point>"
        if t == "LineString":
            return f"<LineString><coordinates>{coords(g.coords)}</coordinates></LineString>"
        if t == "Polygon":
            s = f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{coords(g.exterior.coords)}</coordinates></LinearRing></outerBoundaryIs>"
            for r in g.interiors:
                s += f"<innerBoundaryIs><LinearRing><coordinates>{coords(r.coords)}</coordinates></LinearRing></innerBoundaryIs>"
            return s + "</Polygon>"
        return "<MultiGeometry>" + "".join(geom_xml(p) for p in g.geoms) + "</MultiGeometry>"

    cols = [c for c in gdf.columns if c != "geometry"]
    with open(path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>')
        f.write(f"<name>{esc(doc_name)}</name>")
        if folder:
            f.write(f"<Folder><name>{esc(folder)}</name>")
        for _, row in gdf.iterrows():
            f.write("<Placemark>")
            if name_col:
                f.write(f"<name>{esc(str(row[name_col]))}</name>")
            f.write("<ExtendedData>")
            for c in cols:
                v = row[c]
                if pd.isna(v):
                    continue
                f.write(f'<Data name="{esc(str(c))}"><value>{esc(str(v))}</value></Data>')
            f.write("</ExtendedData>")
            f.write(geom_xml(row.geometry))
            f.write("</Placemark>\n")
        if folder:
            f.write("</Folder>")
        f.write("</Document></kml>\n")
