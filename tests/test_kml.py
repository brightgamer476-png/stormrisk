import geopandas as gpd
from shapely.geometry import LineString, Point

from stormrisk.io.kml import read_kml, write_kml
from stormrisk.io.readers import match_columns


def test_kml_roundtrip(tmp_path):
    g = gpd.GeoDataFrame({"name": ["a", "b"], "Girth (cm)": [120, 80]},
                         geometry=[Point(77.59, 12.97), LineString([(77.5, 12.9), (77.6, 13.0)])], crs="EPSG:4326")
    p = tmp_path / "x.kml"
    write_kml(g, p, "name", "doc", folder="Zone A")
    r = read_kml(p)
    assert len(r) == 2
    assert set(r.geometry.geom_type) == {"Point", "LineString"}
    assert r.loc[0, "Girth (cm)"] == "120"
    assert r.loc[0, "folder"] == "Zone A"


def test_description_html_table(tmp_path):
    kml = """<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark>
    <name>T1</name><description><![CDATA[<table><tr><td>Species</td><td>Gulmohar</td></tr>
    <tr><td>GBH_cm</td><td>210</td></tr></table>]]></description>
    <Point><coordinates>77.6,12.95,0</coordinates></Point></Placemark></Document></kml>"""
    p = tmp_path / "d.kml"
    p.write_text(kml, encoding="utf-8")
    r = read_kml(p)
    assert r.loc[0, "Species"] == "Gulmohar"
    m = match_columns(r.columns, {"girth_cm": ["girth_cm", "gbh_cm", "gbh"], "species": ["species"]})
    assert m == {"girth_cm": "GBH_cm", "species": "Species"}
