"""Smoke tests for the web API. They need the demo outputs, so run `python -m stormrisk all` first;
without them the API tests are skipped."""
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from stormrisk.risk.alerts import _recently_sent

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "data" / "processed" / "demo" / "web" / "meta.json"


def test_alert_not_repeated_within_window():
    now = datetime.now()
    log = {"42|S1": {"time": (now - timedelta(hours=2)).isoformat(timespec="minutes"), "p": 0.6}}
    assert _recently_sent(log, "42", "S1", 0.65, hours=6)          # same warning, 2 h later: skip
    assert not _recently_sent(log, "42", "S1", 0.80, hours=6)      # chance jumped 20 points: send
    assert not _recently_sent(log, "42", "S1", 0.65, hours=1)      # window passed: send
    assert not _recently_sent(log, "7", "S1", 0.65, hours=6)       # someone else: send


@pytest.fixture(scope="module")
def client():
    if not WEB.exists():
        pytest.skip("demo outputs missing: run `python -m stormrisk all` first")
    from fastapi.testclient import TestClient

    from stormrisk.config import load_config
    from stormrisk.export.serve import create_app
    return TestClient(create_app(load_config(None, "demo")))


def test_meta_and_layers(client):
    m = client.get("/api/meta").json()
    assert m["demo"] is True and len(m["bbox"]) == 4
    spots = client.get("/api/data/spots.geojson").json()
    assert spots["features"] and -180 <= spots["features"][0]["geometry"]["coordinates"][0] <= 180
    assert client.get("/api/data/not-a-file.json").status_code == 404


def test_scenario_more_rain_more_flooding(client):
    lo = client.get("/api/risk/scenario", params={"rain_mm": 20, "peak60_mm": 10, "gust_kmh": 30}).json()
    hi = client.get("/api/risk/scenario", params={"rain_mm": 120, "peak60_mm": 80, "gust_kmh": 30}).json()
    assert hi["summary"]["expected_flooded_spots"] > lo["summary"]["expected_flooded_spots"]
    assert len(hi["seg"]["pw"]) == len(hi["seg"]["pt"]) > 0


def test_spot_storm_plan_crews(client):
    sid = client.get("/api/data/spots.geojson").json()["features"][0]["properties"]["spot_id"]
    s = client.get(f"/api/spots/{sid}", params={"storm_mm": 50}).json()
    assert "inflow" in s and "curve" in s
    storm = client.get("/api/data/storms.json").json()[0]["storm_id"]
    assert client.get(f"/api/storms/{storm}").status_code == 200
    plan = client.get("/api/plan", params={"budget_lakh": 100, "storm_mm": 75}).json()
    assert plan["spent_inr"] <= 100e5 + 1
    ids = [x["cand_id"] for x in plan["sites"]]
    full = client.post("/api/plan/whatif", json={"site_ids": ids, "storm_mm": 75}).json()
    half = client.post("/api/plan/whatif", json={"site_ids": ids[: len(ids) // 2], "storm_mm": 75}).json()
    assert full["captured_m3"] >= half["captured_m3"]
    crews = client.get("/api/crews", params={"pumps": 3, "teams": 3}).json()
    assert 0 <= crews["pumps"]["covered_share"] <= 1 and len(crews["pumps"]["sites"]) <= 3
