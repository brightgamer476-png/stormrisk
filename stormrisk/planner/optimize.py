"""Budget-constrained site selection.

Objective (monotone submodular):
    F(S) = sum_s w_s * min( sum_{i in S, i upstream of s} v_i , e_s )  +  beta * wbar * sum_{i in S} g_i v_i
  v_i  water captured by site i in the design storm (m3)
  e_s  water above spot s's capacity in that storm (m3)  ("total" objective: e_s = inflow_s)
  w_s  importance of spot s (flood history or predicted probability)
  g_i  groundwater-decline score of site i (0..1), recharge sites only
Selection: lazy greedy on marginal gain per rupee (CELF, Leskovec et al. 2007), compared with the best
single affordable site (Khuller, Moss & Naor 1999), which keeps a constant-factor guarantee.
"""
from __future__ import annotations

import heapq

import numpy as np


def objective(selected, vols, down, excess, w, gw, beta) -> float:
    red = np.zeros(len(excess))
    for i in selected:
        red[down[i]] += vols[i]
    wbar = float(np.mean(w)) if len(w) else 1.0
    return float(np.sum(w * np.minimum(red, excess)) + beta * wbar * sum(gw[i] * vols[i] for i in selected))


def lazy_greedy(costs: np.ndarray, vols: np.ndarray, down: list[np.ndarray], excess: np.ndarray, w: np.ndarray,
                budget: float, gw: np.ndarray | None = None, beta: float = 0.0, max_sites: int | None = None):
    """Return (selected indices in pick order, marginal gains, objective value)."""
    n = len(costs)
    gw = np.zeros(n) if gw is None else np.asarray(gw, float)
    wbar = float(np.mean(w)) if len(w) else 1.0
    red = np.zeros(len(excess))

    def gain(i: int) -> float:
        ds = down[i]
        g = 0.0
        if len(ds):
            cur = np.minimum(red[ds], excess[ds])
            new = np.minimum(red[ds] + vols[i], excess[ds])
            g = float(np.sum(w[ds] * (new - cur)))
        return g + beta * wbar * gw[i] * vols[i]

    heap = []
    for i in range(n):
        if costs[i] <= budget and vols[i] > 0:
            g = gain(i)
            if g > 0:
                heap.append((-g / costs[i], i, 0))
    heapq.heapify(heap)
    selected, gains = [], []
    spent = 0.0
    it = 0
    while heap:
        neg_ratio, i, stamp = heapq.heappop(heap)
        if spent + costs[i] > budget:
            continue
        if stamp != it:  # stale: recompute and push back
            g = gain(i)
            if g > 1e-9:
                heapq.heappush(heap, (-g / costs[i], i, it))
            continue
        g = -neg_ratio * costs[i]
        selected.append(i)
        gains.append(g)
        spent += costs[i]
        red[down[i]] += vols[i]
        it += 1
        if max_sites and len(selected) >= max_sites:
            break
    best_greedy = objective(selected, vols, down, excess, w, gw, beta)
    # best single affordable site
    single, single_val = -1, -1.0
    for i in range(n):
        if costs[i] <= budget and vols[i] > 0:
            v = objective([i], vols, down, excess, w, gw, beta)
            if v > single_val:
                single, single_val = i, v
    if single >= 0 and single_val > best_greedy:
        return [single], [single_val], single_val
    return selected, gains, best_greedy
