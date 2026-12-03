"""The water-to-spot matrix: which land (by area, land cover and soil) drains through which flood spot.

Every grid cell is grouped into a "unit" = (source area, land-cover code, soil group). For each spot we
count how many cells of each unit lie upstream of it (nested spots included). Then, for any rainfall,
inflow at a spot is a cheap matrix product:

    inflow_s = sum_u  C[s, u] * Q(P_gauge(u), CN_u) * cell_area / 1000        (m3)

This is what makes per-storm runoff for six seasons, the "how much water each area sends to each spot"
map, and the rain-capture what-if instant.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp

from stormrisk.hydro import runoff as ro
from stormrisk.hydro.grid import Grid, disk_offsets
from stormrisk.hydro.terrain import label_first_downstream


def snap_cells(grid: Grid, acc: np.ndarray, valid: np.ndarray, x, y, radius_m: float) -> np.ndarray:
    """Flat index of the highest-accumulation valid cell within radius of each point (-1 if none)."""
    dr, dc = disk_offsets(radius_m, grid.res)
    r0, c0 = grid.rc(x, y)
    acc2 = acc.reshape(grid.shape)
    val2 = valid.reshape(grid.shape)
    out = np.full(len(r0), -1, dtype=np.int64)
    for i, (r, c) in enumerate(zip(r0, c0)):
        if r < 0:
            continue
        rr = r + dr
        cc = c + dc
        ok = (rr >= 0) & (rr < grid.height) & (cc >= 0) & (cc < grid.width)
        rr, cc = rr[ok], cc[ok]
        ok = val2[rr, cc]
        if not ok.any():
            continue
        rr, cc = rr[ok], cc[ok]
        a = acc2[rr, cc]
        k = int(np.argmax(a))
        out[i] = rr[k] * grid.width + cc[k]
    return out


def build_contributions(down: np.ndarray, order: np.ndarray, pour_cells: np.ndarray, unit: np.ndarray,
                        n_units: int) -> dict:
    """Upstream unit counts for each spot.

    pour_cells: (n_spots,) flat cell index of each spot (-1 = spot outside the grid).
    unit: (N,) unit index of every cell (-1 = not counted).
    Returns a dict with
      C           (n_spots x n_units) cell counts upstream of each spot, nested upstream spots included
      pp_of_spot  (n_spots,) pour-point index of each spot (spots in the same cell share one)
      pp_cells    (n_pp,) flat cell of each pour point
      next_pp     (n_pp,) next pour point downstream (-1 = none)
      first       (N,) first pour point each cell's water reaches (-1 = none)
    """
    n_spots = len(pour_cells)
    uniq_cells, inv = np.unique(np.where(pour_cells >= 0, pour_cells, -1), return_inverse=True)
    has = uniq_cells >= 0
    pp_cells = uniq_cells[has]
    pp_of_spot = np.full(n_spots, -1, dtype=np.int64)
    pos = np.cumsum(has) - 1
    for s in range(n_spots):
        if pour_cells[s] >= 0:
            pp_of_spot[s] = pos[inv[s]]
    n_pp = len(pp_cells)
    pour_index = np.full(down.size, -1, dtype=np.int64)
    pour_index[pp_cells] = np.arange(n_pp)
    first = label_first_downstream(down, order, pour_index)
    m = (first >= 0) & (unit >= 0)
    own = sp.coo_matrix((np.ones(int(m.sum()), dtype=np.float64), (first[m], unit[m])),
                        shape=(n_pp, n_units)).tocsr()
    # next pour point downstream of each pour point
    nxt = np.full(n_pp, -1, dtype=np.int64)
    d = down[pp_cells]
    ok = d >= 0
    nxt[ok] = first[d[ok]]
    # process upstream-first: position in pop order, descending
    pos_in_order = np.empty(down.size, dtype=np.int64)
    pos_in_order[order] = np.arange(order.size)
    seq = np.argsort(-pos_in_order[pp_cells])
    rows = [own.getrow(i) for i in range(n_pp)]
    for i in seq:
        j = nxt[i]
        if j >= 0:
            rows[j] = rows[j] + rows[i]
    total = sp.vstack(rows).tocsr() if rows else sp.csr_matrix((0, n_units))
    C = sp.csr_matrix((n_spots, n_units))
    if n_pp:
        sel = np.where(pp_of_spot >= 0, pp_of_spot, 0)
        C = total[sel]
        C = sp.diags((pp_of_spot >= 0).astype(float)) @ C
    return {"C": C.tocsr(), "pp_of_spot": pp_of_spot, "pp_cells": pp_cells, "next_pp": nxt, "first": first}


def downstream_spots(first_pp: int, next_pp: np.ndarray, spots_of_pp: list[list[int]]) -> list[int]:
    """All spots reached from a pour point by following the chain downstream."""
    out: list[int] = []
    p = first_pp
    seen = set()
    while p >= 0 and p not in seen:
        seen.add(p)
        out.extend(spots_of_pp[p])
        p = int(next_pp[p])
    return out


class RoutingModel:
    """Loads the saved matrices and answers 'how much water reaches each spot' questions."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        meta = json.loads((self.folder / "meta.json").read_text(encoding="utf-8"))
        self.meta = meta
        self.cell_area = float(meta["cell_area"])
        self.ia_ratio = float(meta["ia_ratio"])
        self.gauge_ids: list[str] = meta["gauge_ids"]
        self.units = pd.read_parquet(self.folder / "units.parquet")
        self.spots = pd.read_parquet(self.folder / "spots_hydro.parquet")
        self.C = {s: sp.load_npz(self.folder / f"C_{s}.npz").tocsr() for s in ("local", "drain")}
        self.cn = self.units["cn"].to_numpy(float)
        self.ug = self.units["gauge_idx"].to_numpy(int)
        self.n_cells = self.units["n_cells"].to_numpy(float)

    # ---- design storms (uniform rain) ------------------------------------
    def unit_runoff_mm(self, P_mm: float, amc: int = 2) -> np.ndarray:
        cn = ro.adjust_cn(self.cn, amc) if amc != 2 else self.cn
        return ro.scs_runoff(P_mm, cn, self.ia_ratio)

    def inflow_design(self, P_mm: float, system: str = "drain", amc: int = 2) -> np.ndarray:
        q = self.unit_runoff_mm(P_mm, amc)
        return self.C[system] @ (q * self.cell_area / 1000.0)

    def area_runoff(self, P_mm: float) -> pd.DataFrame:
        q = self.unit_runoff_mm(P_mm)
        u = self.units.assign(runoff_m3=q * self.n_cells * self.cell_area / 1000.0,
                              area_m2=self.n_cells * self.cell_area)
        a = u.groupby("area_id")[["runoff_m3", "area_m2"]].sum()
        a["runoff_mm"] = a["runoff_m3"] / a["area_m2"] * 1000.0
        return a.reset_index()

    def area_to_spot(self, P_mm: float, system: str = "drain", min_m3: float = 1.0) -> pd.DataFrame:
        q = self.unit_runoff_mm(P_mm) * self.cell_area / 1000.0
        C = self.C[system].tocoo()
        vol = C.data * q[C.col]
        df = pd.DataFrame({"spot_idx": C.row, "area_id": self.units["area_id"].to_numpy()[C.col], "volume_m3": vol})
        df = df.groupby(["spot_idx", "area_id"], as_index=False)["volume_m3"].sum()
        df = df[df.volume_m3 >= min_m3]
        df["spot_id"] = self.spots["spot_id"].to_numpy()[df.spot_idx]
        return df.drop(columns="spot_idx")

    # ---- real storms (rain per gauge per time step) ----------------------
    def storm_inflow(self, rain: np.ndarray, ante5_mm: np.ndarray | None = None, system: str = "drain",
                     use_amc: bool = True) -> np.ndarray:
        """rain: (G, T) mm per step for every gauge in self.gauge_ids order (or (1, T) when no gauges).
        Returns (n_spots, T) m3 per step reaching each spot."""
        rain = np.atleast_2d(np.asarray(rain, dtype=float))
        G, T = rain.shape
        ug = np.where(self.ug >= 0, self.ug, 0)
        if G == 1:
            ug = np.zeros_like(ug)
        cn = self.cn.copy()
        if use_amc and ante5_mm is not None:
            amc = ro.amc_class(np.atleast_1d(ante5_mm))
            amc = amc[ug] if len(amc) > 1 else np.full(len(cn), int(amc[0]))
            cn = ro.adjust_cn(cn, amc)
        # group units by (gauge, cn) so each distinct runoff curve is computed once
        key = pd.DataFrame({"g": ug, "cn": np.round(cn, 2)})
        combos, inv = np.unique(key.to_numpy(), axis=0, return_inverse=True)
        inv = inv.ravel()
        q = np.empty((len(combos), T))
        for gi in np.unique(combos[:, 0]).astype(int):
            sel = np.flatnonzero(combos[:, 0] == gi)
            q[sel] = ro.incremental_excess(rain[gi], combos[sel, 1], self.ia_ratio)
        M = sp.coo_matrix((np.ones(len(inv)), (np.arange(len(inv)), inv)), shape=(len(inv), len(combos))).tocsr()
        Cg = self.C[system] @ M  # spots x combos
        return np.asarray(Cg @ (q * self.cell_area / 1000.0))
