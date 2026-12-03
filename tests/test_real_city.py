"""Helpers added for the real-city build: incident simulation, the OSM extract reader, the CLI and the readers."""
import numpy as np
import pandas as pd
from scipy.special import expit

from stormrisk.cli import _hoist_mode
from stormrisk.download.osm import _hstore
from stormrisk.io.readers import read_folder
from stormrisk.labels.simulate import _intercept


def test_intercept_hits_the_target_count():
    score = np.random.default_rng(0).normal(0, 2, 50_000).astype(np.float32)
    a = _intercept(score, 3_000)
    assert abs(expit(score + a).sum() - 3_000) < 5


def test_hstore_tags():
    assert _hstore('"lanes"=>"2","tunnel"=>"yes"') == {"lanes": "2", "tunnel": "yes"}
    assert _hstore(None) == {} and _hstore("") == {}


def test_mode_after_the_command():
    assert _hoist_mode(["all", "--mode", "demo"]) == ["--mode", "demo", "all"]
    assert _hoist_mode(["serve", "--mode=real", "--port", "9000"]) == ["--mode=real", "serve", "--port", "9000"]
    assert _hoist_mode(["status"]) == ["status"]


def test_folder_skips_lists_without_coordinates(tmp_path):
    pd.DataFrame({"name": ["a"], "lat": [12.97], "lon": [77.59]}).to_csv(tmp_path / "points.csv", index=False)
    pd.DataFrame({"SL NO": [1], "Location": ["Kadugodi"]}).to_csv(tmp_path / "register.csv", index=False)
    g = read_folder(tmp_path)
    assert len(g) == 1 and g.geometry.iloc[0].x == 77.59
