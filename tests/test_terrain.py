import numpy as np

from stormrisk.hydro import terrain as tr
from stormrisk.hydro.network import build_contributions


def bowl_with_pit():
    y, x = np.mgrid[0:20, 0:20]
    dem = 100.0 + 0.5 * x + 0.2 * y      # slopes up to the east and south; outlet on the west edge
    dem[8:12, 8:12] -= 3.0               # a closed pit in the middle
    return dem


def test_priority_flood_fills_pit_and_keeps_order():
    dem = bowl_with_pit()
    valid = np.ones_like(dem, bool)
    filled, parent, order = tr.priority_flood(dem, valid)
    assert np.all(filled >= dem - 1e-9)
    assert (filled - dem)[8:12, 8:12].max() > 0.5          # the pit was filled
    assert order.size == dem.size                           # every valid cell popped once
    down = tr.d8_downstream(filled, parent, valid)
    pos = np.empty(dem.size, int)
    pos[order] = np.arange(order.size)
    has = down >= 0
    assert np.all(pos[down[has]] < pos[has])                # downstream always earlier: acyclic, valid order


def test_accumulation_conserves_cells():
    dem = bowl_with_pit()
    valid = np.ones_like(dem, bool)
    filled, parent, order = tr.priority_flood(dem, valid)
    down = tr.d8_downstream(filled, parent, valid)
    acc = tr.accumulate(down, order, np.ones(dem.size))
    outlets = np.flatnonzero(down < 0)
    assert np.isclose(acc[outlets].sum(), dem.size)         # all water leaves through outlets exactly once


def test_hand_non_negative_and_zero_on_streams():
    dem = bowl_with_pit()
    valid = np.ones_like(dem, bool)
    filled, parent, order = tr.priority_flood(dem, valid)
    down = tr.d8_downstream(filled, parent, valid)
    acc = tr.accumulate(down, order, np.ones(dem.size)).reshape(dem.shape)
    stream = acc >= 15
    h = tr.hand(filled, down, order, stream)
    assert np.nanmin(h) >= 0
    assert np.allclose(h[stream], 0)


def test_nested_contributions():
    # a single valley row draining west: cells 0..9, spot A at col 6, spot B at col 2 (downstream of A)
    dem = np.tile(np.arange(10, dtype=float), (3, 1)) + np.array([[1.0], [0.0], [1.0]])
    valid = np.ones_like(dem, bool)
    filled, parent, order = tr.priority_flood(dem, valid)
    down = tr.d8_downstream(filled, parent, valid)
    unit = np.zeros(dem.size, dtype=np.int64)                # one unit everywhere
    a = 1 * 10 + 6
    b = 1 * 10 + 2
    res = build_contributions(down, order, np.array([a, b]), unit, 1)
    C = res["C"].toarray().ravel()
    assert C[1] > C[0] > 0                                   # B sees A's area plus its own
    assert res["next_pp"][res["pp_of_spot"][0]] == res["pp_of_spot"][1]
