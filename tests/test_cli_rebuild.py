"""`python -m stormrisk rebuild-rain`: the rasterio-free steps after new rain, wind or report files."""
import stormrisk.labels.simulate as sim
from stormrisk.cli import REBUILD_RAIN_ORDER, _hoist_mode, build_parser, rebuild_rain_steps
from stormrisk.config import load_config


def test_rebuild_rain_parses_with_mode_after_the_command():
    args = build_parser().parse_args(_hoist_mode(["rebuild-rain", "--mode", "demo"]))
    assert args.cmd == "rebuild-rain" and args.mode == "demo"


def test_rebuild_rain_steps_skip_terrain_and_simulate_only_without_real_reports(monkeypatch):
    demo = rebuild_rain_steps(load_config(None, "demo"))
    assert demo == ["timeseries"] + REBUILD_RAIN_ORDER  # demo city: no simulation step
    assert not {"prepare", "terrain", "runoff"} & set(demo)

    real = load_config(None, "real")
    monkeypatch.setattr(sim, "has_real_reports", lambda cfg: False)
    steps = rebuild_rain_steps(real)
    assert steps.index("storms") < steps.index("simulate") < steps.index("labels")
    monkeypatch.setattr(sim, "has_real_reports", lambda cfg: True)
    assert "simulate" not in rebuild_rain_steps(real)
