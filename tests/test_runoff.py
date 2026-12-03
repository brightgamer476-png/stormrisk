import numpy as np

from stormrisk.hydro import runoff as ro


def test_scs_matches_tr55_example():
    # TR-55: P = 5.0 in, CN = 80 -> Q = 2.89 in.  In mm: P = 127 -> Q ~ 73.4
    q = float(ro.scs_runoff(127.0, 80.0))
    assert abs(q / 25.4 - 2.89) < 0.01


def test_no_runoff_below_initial_abstraction_and_full_runoff_on_water():
    assert float(ro.scs_runoff(5.0, 60.0)) == 0.0
    assert float(ro.scs_runoff(40.0, 100.0)) == 40.0


def test_incremental_excess_adds_up():
    p = np.array([0, 5, 20, 30, 10, 2, 0], dtype=float)
    inc = ro.incremental_excess(p, np.array([75.0, 92.0]))
    total = ro.scs_runoff(p.sum(), np.array([75.0, 92.0]))
    assert np.allclose(inc.sum(axis=-1), total)
    assert np.all(inc >= -1e-9)


def test_amc_ordering():
    cn = np.array([60.0, 75.0, 90.0])
    assert np.all(ro.adjust_cn(cn, 1) < cn)
    assert np.all(ro.adjust_cn(cn, 3) > cn)


def test_texture_and_soil_groups():
    tex = ro.usda_texture(np.array([92, 40, 15, 60]), np.array([3, 20, 55, 25]))
    assert list(tex) == ["sand", "loam", "clay", "sandy clay loam"]
    hsg = ro.hsg_from_sand_clay(np.array([920.0, 400.0, 150.0, 650.0]), np.array([30.0, 200.0, 550.0, 100.0]))
    assert list(hsg) == [1, 2, 4, 1]  # sand A, loam B, clay D, sandy loam A (TR-55 Appendix A)
