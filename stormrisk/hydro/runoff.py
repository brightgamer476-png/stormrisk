"""SCS Curve Number runoff (USDA NRCS TR-55 / NEH-630) and soil-group helpers.

    S = 25400 / CN - 254            (mm)
    Ia = ia_ratio * S               (classic 0.2)
    Q = (P - Ia)^2 / (P - Ia + S)   for P > Ia, else 0      (mm)
With Ia = 0.2 S this is Q = (P - 0.2 S)^2 / (P + 0.8 S).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HSG_CODES = {"A": 1, "B": 2, "C": 3, "D": 4}
HSG_NAMES = {v: k for k, v in HSG_CODES.items()}


def scs_runoff(P, CN, ia_ratio: float = 0.2):
    """Runoff depth Q (mm) for rainfall P (mm). Broadcasts over arrays."""
    P = np.asarray(P, dtype=float)
    CN = np.clip(np.asarray(CN, dtype=float), 1.0, 100.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        S = 25400.0 / CN - 254.0
        Ia = ia_ratio * S
        Q = np.where(P > Ia, (P - Ia) ** 2 / (P - Ia + S), 0.0)
    Q = np.where(CN >= 100.0, P, Q)
    return np.nan_to_num(Q, nan=0.0)


def amc_class(ante5_mm, dormant: bool = False):
    """Antecedent moisture class from 5-day antecedent rain (NEH-4 growing-season limits 35.6 / 53.3 mm)."""
    a = np.asarray(ante5_mm, dtype=float)
    lo, hi = (12.7, 27.9) if dormant else (35.6, 53.3)
    return np.where(a < lo, 1, np.where(a > hi, 3, 2))


def adjust_cn(CN, amc):
    """CN for AMC I / III from CN II (Chow, Maidment & Mays 1988, eqs. 5.5.4-5.5.5)."""
    CN = np.asarray(CN, dtype=float)
    amc = np.asarray(amc)
    cn1 = 4.2 * CN / (10 - 0.058 * CN)
    cn3 = 23 * CN / (10 + 0.13 * CN)
    out = np.where(amc == 1, cn1, np.where(amc == 3, cn3, CN))
    return np.clip(np.where(CN >= 100, 100, out), 1, 100)


def incremental_excess(p_increments: np.ndarray, CN: np.ndarray, ia_ratio: float = 0.2) -> np.ndarray:
    """Runoff per time step from a hyetograph (cumulative SCS method, as in HEC-HMS).

    p_increments: (T,) or (G, T) rain per step; CN: (K,) or (G, K).
    Returns (K, T) or (G, K, T) runoff per step in mm.
    """
    p = np.asarray(p_increments, dtype=float)
    cum = np.cumsum(p, axis=-1)
    Qc = scs_runoff(cum[..., None, :], np.asarray(CN, dtype=float)[..., :, None], ia_ratio)
    first = Qc[..., :1]
    return np.concatenate([first, np.diff(Qc, axis=-1)], axis=-1)


def cn_lookup(cfg) -> tuple[dict[tuple[int, int], float], pd.DataFrame]:
    """(landcover code, hsg code 1-4) -> CN, using config/landcover_classes.csv and curve_numbers.csv."""
    lc = cfg.table("landcover_classes.csv")
    cn = cfg.table("curve_numbers.csv").set_index("cn_class")
    lut: dict[tuple[int, int], float] = {}
    for _, r in lc.iterrows():
        cls = r["cn_class"]
        if cls not in cn.index:
            raise ValueError(f"cn_class '{cls}' (landcover code {r['code']}) is not in curve_numbers.csv")
        for h, hc in HSG_CODES.items():
            lut[(int(r["code"]), hc)] = float(cn.loc[cls, h])
    return lut, lc


def cn_grid(lc_codes: np.ndarray, hsg: np.ndarray, lut: dict, default_cn: float = 85.0) -> np.ndarray:
    out = np.full(lc_codes.shape, default_cn, dtype=np.float32)
    keys = lc_codes.astype(np.int64) * 10 + hsg.astype(np.int64)
    uniq = np.unique(keys)
    for k in uniq:
        code, h = divmod(int(k), 10)
        v = lut.get((code, h))
        if v is not None:
            out[keys == k] = v
    return out


def usda_texture(sand_pct, clay_pct):
    """USDA texture class names from sand and clay percentages (silt = remainder)."""
    sand = np.asarray(sand_pct, dtype=float)
    clay = np.asarray(clay_pct, dtype=float)
    silt = 100.0 - sand - clay
    out = np.full(sand.shape, "loam", dtype=object)
    conds = [
        ("sand", silt + 1.5 * clay < 15),
        ("loamy sand", (silt + 1.5 * clay >= 15) & (silt + 2 * clay < 30)),
        ("sandy loam", ((clay >= 7) & (clay < 20) & (sand > 52) & (silt + 2 * clay >= 30))
         | ((clay < 7) & (silt < 50) & (silt + 2 * clay >= 30))),
        ("loam", (clay >= 7) & (clay < 27) & (silt >= 28) & (silt < 50) & (sand <= 52)),
        ("silt loam", ((silt >= 50) & (clay >= 12) & (clay < 27)) | ((silt >= 50) & (silt < 80) & (clay < 12))),
        ("silt", (silt >= 80) & (clay < 12)),
        ("sandy clay loam", (clay >= 20) & (clay < 35) & (silt < 28) & (sand > 45)),
        ("clay loam", (clay >= 27) & (clay < 40) & (sand > 20) & (sand <= 45)),
        ("silty clay loam", (clay >= 27) & (clay < 40) & (sand <= 20)),
        ("sandy clay", (clay >= 35) & (sand > 45)),
        ("silty clay", (clay >= 40) & (silt >= 40)),
        ("clay", (clay >= 40) & (sand <= 45) & (silt < 40)),
    ]
    assigned = np.zeros(sand.shape, dtype=bool)
    for name, c in conds:
        take = c & ~assigned
        out[take] = name
        assigned |= take
    return out


# Texture -> hydrologic soil group, USDA NRCS TR-55 (1986) Appendix A: A = sand, loamy sand, sandy loam;
# B = silt loam, loam; C = sandy clay loam; D = clay loam, silty clay loam, sandy clay, silty clay, clay.
# TR-55 does not list silt; it goes with silt loam (B).
TEXTURE_HSG = {"sand": 1, "loamy sand": 1, "sandy loam": 1, "loam": 2, "silt loam": 2, "silt": 2,
               "sandy clay loam": 3, "clay loam": 4, "silty clay loam": 4, "sandy clay": 4, "silty clay": 4,
               "clay": 4}


def hsg_from_sand_clay(sand_gkg: np.ndarray, clay_gkg: np.ndarray, default: int = 3) -> np.ndarray:
    """SoilGrids sand/clay (g/kg) -> HSG codes 1-4."""
    sand = np.asarray(sand_gkg, dtype=float) / 10.0
    clay = np.asarray(clay_gkg, dtype=float) / 10.0
    bad = ~np.isfinite(sand) | ~np.isfinite(clay) | (sand + clay <= 0) | (sand + clay > 100.5)
    tex = usda_texture(np.where(bad, 40, sand), np.where(bad, 20, clay))
    out = np.vectorize(lambda t: TEXTURE_HSG.get(t, default))(tex).astype(np.uint8)
    out[bad] = default
    return out
