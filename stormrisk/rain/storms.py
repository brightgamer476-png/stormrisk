"""Storm detection and per-storm rain / wind features.

A storm = a run of wet 15-minute slots (any gauge) separated from the next by >= rain.inter_event_hours of
dry weather, reaching rain.min_event_mm at one gauge at least. Features per (storm, gauge):
total, wettest 15 / 30 / 60 minutes, rain in the 24 h and 5 days before the storm, wet duration.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

SLOT = pd.Timedelta(minutes=15)


class RainMatrix:
    """Dense (gauges x 15-min slots) rain array with fast window sums. Missing = gauge not reporting."""

    def __init__(self, rain: pd.DataFrame, avail: pd.DataFrame | None, gauge_ids: list[str]):
        self.gauge_ids = list(gauge_ids)
        self.t0 = rain.timestamp.min().floor("D")
        t1 = rain.timestamp.max().ceil("D") + pd.Timedelta(days=1)
        self.n = int((t1 - self.t0) / SLOT)
        G = len(self.gauge_ids)
        self.R = np.zeros((G, self.n), dtype=np.float32)
        gi = {g: i for i, g in enumerate(self.gauge_ids)}
        ok = rain.gauge_id.isin(gi)
        r = rain[ok]
        idx = ((r.timestamp - self.t0) / SLOT).astype(int).to_numpy()
        np.add.at(self.R, (r.gauge_id.map(gi).to_numpy(), idx), r.rain_mm.to_numpy(np.float32))
        self.avail = np.zeros((G, self.n), dtype=bool)
        if avail is not None and len(avail):
            for _, a in avail.iterrows():
                if a.gauge_id in gi:
                    s = max(0, self.slot(a["first"]))
                    e = min(self.n, self.slot(a["last"]) + 1)
                    self.avail[gi[a.gauge_id], s:e] = True
        else:
            self.avail[:] = True
        self.C = np.concatenate([np.zeros((G, 1)), np.cumsum(self.R, axis=1, dtype=np.float64)], axis=1)

    def slot(self, ts) -> int:
        return int((pd.Timestamp(ts) - self.t0) / SLOT)

    def time(self, slot: int) -> pd.Timestamp:
        return self.t0 + SLOT * int(slot)

    def wsum(self, a: int, b: int) -> np.ndarray:
        """Rain per gauge over slots [a, b)."""
        a = int(np.clip(a, 0, self.n))
        b = int(np.clip(b, 0, self.n))
        return self.C[:, b] - self.C[:, a]

    def max_window(self, a: int, b: int, k: int) -> np.ndarray:
        """Largest k-slot rain sum per gauge inside [a, b)."""
        a = int(np.clip(a, 0, self.n))
        b = int(np.clip(b, 0, self.n))
        if b - a <= k:
            return self.C[:, b] - self.C[:, a]
        s = self.C[:, a + k:b + 1] - self.C[:, a:b + 1 - k]
        return s.max(axis=1)

    def covered(self, a: int, b: int) -> np.ndarray:
        a = int(np.clip(a, 0, self.n))
        b = int(np.clip(b, 0, self.n))
        return self.avail[:, a:max(a + 1, b)].mean(axis=1) > 0.5


def detect_storms(rm: RainMatrix, inter_event_h: float, min_event_mm: float, wet_mm: float = 1.0) -> pd.DataFrame:
    """wet_mm: a 15-min slot is 'wet' when some gauge gets at least this much (drizzle does not chain storms)."""
    wet = (rm.R >= wet_mm).any(axis=0)
    idx = np.flatnonzero(wet)
    if not len(idx):
        return pd.DataFrame()
    gap = int(round(inter_event_h * 4))
    breaks = np.flatnonzero(np.diff(idx) > gap)
    starts = np.r_[idx[0], idx[breaks + 1]]
    ends = np.r_[idx[breaks], idx[-1]] + 1
    rows = []
    for a, b in zip(starts, ends):
        tot = rm.wsum(a, b)
        if tot.max() < min_event_mm:
            continue
        m60 = rm.max_window(a, b, 4)
        t_start = rm.time(a)
        rows.append({"storm_id": t_start.strftime("%Y%m%d_%H%M"), "start": t_start, "end": rm.time(b),
                     "s0": int(a), "s1": int(b), "duration_h": (b - a) / 4.0,
                     "season": t_start.year, "month": t_start.month,
                     "max_total_mm": float(tot.max()), "mean_total_mm": float(tot.mean()),
                     "max_60min_mm": float(m60.max()), "n_gauges_wet": int((tot > 0).sum())})
    return pd.DataFrame(rows)


def gauge_features(rm: RainMatrix, storms: pd.DataFrame) -> pd.DataFrame:
    """Rain features per (storm, gauge); NaN where the gauge was not reporting."""
    rows = []
    G = len(rm.gauge_ids)
    for s in storms.itertuples():
        a, b = s.s0, s.s1
        cov = rm.covered(a, b)
        tot = rm.wsum(a, b)
        f = {
            "rain_total_mm": tot,
            "rain_max15_mm": rm.max_window(a, b, 1),
            "rain_max30_mm": rm.max_window(a, b, 2),
            "rain_max60_mm": rm.max_window(a, b, 4),
            "rain_ante24_mm": rm.wsum(a - 96, a),
            "rain_ante5d_mm": rm.wsum(a - 480, a),
        }
        wet_slots = (rm.R[:, a:b] > 0).sum(axis=1)
        df = pd.DataFrame(f)
        df["storm_hours"] = wet_slots / 4.0
        df.loc[~cov, list(f) + ["storm_hours"]] = np.nan
        df.insert(0, "gauge_id", rm.gauge_ids)
        df.insert(0, "storm_id", s.storm_id)
        rows.append(df)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def rain_block(rm: RainMatrix, a: int, b: int, gauge_order: list[str], gauge_xy: np.ndarray | None = None) -> np.ndarray:
    """Rain (G x T) for slots [a, b) in a given gauge order; gauges not reporting borrow the nearest gauge that is."""
    gi = {g: i for i, g in enumerate(rm.gauge_ids)}
    T = b - a
    out = np.full((len(gauge_order), T), np.nan)
    cov = rm.covered(a, b)
    for k, g in enumerate(gauge_order):
        i = gi.get(g)
        if i is not None and cov[i]:
            out[k] = rm.R[i, a:b]
    bad = np.isnan(out[:, 0]) if T else np.zeros(len(gauge_order), bool)
    good = np.flatnonzero(~bad)
    if bad.any():
        if len(good) == 0:
            # no listed gauge reported: use the mean of whatever did report
            ok = cov
            fill = rm.R[ok, a:b].mean(axis=0) if ok.any() else np.zeros(T)
            out[bad] = fill
        elif gauge_xy is not None:
            for k in np.flatnonzero(bad):
                d = np.hypot(*(gauge_xy[good] - gauge_xy[k]).T)
                out[k] = out[good[np.argmin(d)]]
        else:
            out[bad] = out[good].mean(axis=0)
    return out
