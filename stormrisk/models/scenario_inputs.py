"""Turn a storm description (or a forecast) into the same features the models were trained on."""
from __future__ import annotations

import numpy as np
import pandas as pd

from stormrisk.hydro.network import RoutingModel

# 3-hour design hyetograph (15-min slots), scaled so its wettest hour = 1
_SHAPE = np.array([0.5, 1.5, 3.0, 4.5, 4.0, 3.0, 2.2, 1.6, 1.1, 0.7, 0.4, 0.2])
_SHAPE = _SHAPE / np.convolve(_SHAPE, np.ones(4), "valid").max()
DESIGN_TOTAL_PER_PEAK = float(_SHAPE.sum())   # storm total = this x wettest hour


def design_hyetograph(peak60: float) -> np.ndarray:
    return _SHAPE * peak60


def hyetograph(total: float, peak60: float | None = None) -> np.ndarray:
    """A plausible 15-min series with a given storm total and wettest hour."""
    if peak60 is None:
        peak60 = total / DESIGN_TOTAL_PER_PEAK
    peak60 = min(peak60, total)
    peak = np.array([0.15, 0.30, 0.35, 0.20]) * peak60
    rest = total - peak60
    if rest <= 1e-9:
        return peak
    cap = 0.8 * peak60 / 4
    n = max(8, int(np.ceil(rest / max(cap, 1e-6))))
    before = int(round(n * 0.25))
    after = n - before
    return np.r_[np.full(before, rest / n), peak, np.full(after, rest / n)]


def window_stats(series: np.ndarray) -> dict:
    s = np.asarray(series, float)
    c = np.r_[0, np.cumsum(s)]

    def mw(k):
        return float((c[k:] - c[:-k]).max()) if len(s) >= k else float(s.sum())

    return {"rain_total_mm": float(s.sum()), "rain_max15_mm": float(s.max()) if len(s) else 0.0,
            "rain_max30_mm": mw(2), "rain_max60_mm": mw(4), "storm_hours": float((s > 0).sum() / 4.0)}


def inflow_features(rmod: RoutingModel, block: np.ndarray, ante5: np.ndarray, use_amc: bool = True) -> pd.DataFrame:
    """block: (G, T) rain in routing-gauge order (or (1, T) uniform). -> inflow features per spot."""
    out = {"spot_id": rmod.spots.spot_id.to_numpy()}
    for system in ("local", "drain"):
        q = rmod.storm_inflow(block, ante5, system, use_amc)
        out[f"inflow_{system}_m3"] = q.sum(axis=1)
        c = np.cumsum(np.c_[np.zeros(len(q)), q], axis=1)
        out[f"inflow_{system}_peak60_m3"] = (c[:, 4:] - c[:, :-4]).max(axis=1) if q.shape[1] >= 4 else q.sum(axis=1)
    return pd.DataFrame(out)


def uniform_spot_features(rmod: RoutingModel, hyd: pd.DataFrame, series: np.ndarray, ante5: float, ante24: float,
                          month: int, use_amc: bool = True) -> pd.DataFrame:
    """Features for every spot when the same hyetograph falls on the whole city."""
    st = window_stats(series)
    inf = inflow_features(rmod, np.atleast_2d(series), np.array([ante5]), use_amc)
    df = inf.merge(hyd, on="spot_id", how="left")
    for k, v in st.items():
        df[k] = v
    df["rain_ante24_mm"] = ante24
    df["rain_ante5d_mm"] = ante5
    df["month"] = month
    return df
