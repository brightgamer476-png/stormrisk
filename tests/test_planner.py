import numpy as np

from stormrisk.planner.optimize import lazy_greedy, objective


def test_greedy_respects_budget_and_prefers_cheap_effective_sites():
    costs = np.array([10.0, 10.0, 50.0, 5.0])
    vols = np.array([10.0, 2.0, 40.0, 6.0])
    down = [np.array([0]), np.array([0]), np.array([1]), np.array([0, 1])]
    excess = np.array([12.0, 30.0])
    w = np.array([1.0, 1.0])
    sel, gains, val = lazy_greedy(costs, vols, down, excess, w, budget=20.0)
    assert costs[sel].sum() <= 20.0
    assert 3 in sel                      # the cheap site that helps both spots is picked first
    assert val == objective(sel, vols, down, excess, w, np.zeros(4), 0.0)


def test_gains_never_exceed_excess():
    costs = np.ones(5)
    vols = np.full(5, 10.0)
    down = [np.array([0])] * 5
    excess = np.array([25.0])
    sel, gains, val = lazy_greedy(costs, vols, down, excess, np.ones(1), budget=5.0)
    assert val <= 25.0 + 1e-9
    assert len(sel) == 3                 # the third site still adds 5 m3, more add nothing
