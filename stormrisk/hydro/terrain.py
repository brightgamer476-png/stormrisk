"""DEM processing: depression filling, D8 flow, accumulation, HAND, Strahler order, flowlines.

Algorithm (one pass gives everything):
  * Priority-Flood with a pit queue (Barnes, Lehman & Mulla 2014, Computers & Geosciences 62:117-127)
    fills depressions. While flooding, every cell remembers the neighbour it was reached from ("parent"),
    and the order in which cells leave the queue.
  * Flow direction = steepest strictly-downhill neighbour on the filled DEM (D8, O'Callaghan & Mark 1984).
    Cells on flats / in filled depressions have no downhill neighbour; they drain to their parent,
    which always leads towards the spill point. The resulting drainage graph is acyclic.
  * Cells leave the queue in non-decreasing filled elevation, so the reversed pop order is a valid
    upstream-to-downstream order: accumulation is a single loop.
numba makes the loops ~50x faster; without it the same code runs in plain Python (slow but correct).
"""
from __future__ import annotations

import heapq

import numpy as np

from stormrisk import log

try:  # optional accelerator
    from numba import njit

    HAVE_NUMBA = True
except Exception:  # pragma: no cover
    HAVE_NUMBA = False

    def njit(*args, **kwargs):
        if args and callable(args[0]):
            return args[0]

        def deco(f):
            return f

        return deco

# D8 neighbours: E, SE, S, SW, W, NW, N, NE   (rows grow downwards)
DR = np.array([0, 1, 1, 1, 0, -1, -1, -1], dtype=np.int64)
DC = np.array([1, 1, 0, -1, -1, -1, 0, 1], dtype=np.int64)
DIST = np.array([1.0, np.sqrt(2), 1.0, np.sqrt(2), 1.0, np.sqrt(2), 1.0, np.sqrt(2)])


@njit(cache=True)
def _priority_flood(z, valid, nr, nc):
    n_cells = nr * nc
    filled = z.copy()
    closed = np.zeros(n_cells, dtype=np.bool_)
    parent = np.full(n_cells, -1, dtype=np.int64)
    order = np.empty(n_cells, dtype=np.int64)
    pit = np.empty(n_cells, dtype=np.int64)
    ph = 0
    pt = 0
    heap = [(np.float64(0.0), np.int64(0))]
    heap.pop()
    for i in range(n_cells):
        if not valid[i]:
            closed[i] = True
    for r in range(nr):
        for c in range(nc):
            i = r * nc + c
            if not valid[i]:
                continue
            edge = (r == 0) or (c == 0) or (r == nr - 1) or (c == nc - 1)
            if not edge:
                for k in range(8):
                    j = (r + DR[k]) * nc + (c + DC[k])
                    if not valid[j]:
                        edge = True
                        break
            if edge:
                closed[i] = True
                heapq.heappush(heap, (np.float64(filled[i]), np.int64(i)))
    n = 0
    while len(heap) > 0 or ph < pt:
        if ph < pt:
            i = pit[ph]
            ph += 1
        else:
            item = heapq.heappop(heap)
            i = item[1]
        order[n] = i
        n += 1
        r = i // nc
        c = i - r * nc
        fi = filled[i]
        for k in range(8):
            rr = r + DR[k]
            cc = c + DC[k]
            if rr < 0 or rr >= nr or cc < 0 or cc >= nc:
                continue
            j = rr * nc + cc
            if closed[j]:
                continue
            closed[j] = True
            parent[j] = i
            if filled[j] <= fi:
                filled[j] = fi
                pit[pt] = j
                pt += 1
            else:
                heapq.heappush(heap, (np.float64(filled[j]), np.int64(j)))
    return filled, parent, order[:n]


def priority_flood(dem: np.ndarray, valid: np.ndarray):
    """Fill depressions. Returns filled DEM (2-D), parent (flat), pop order (flat indices)."""
    if not HAVE_NUMBA and dem.size > 300_000:
        log.warn("numba not installed: terrain processing will be slow (pip install numba)")
    nr, nc = dem.shape
    z = np.where(valid, dem, np.inf).astype(np.float64).ravel()
    filled, parent, order = _priority_flood(z, valid.ravel().astype(np.bool_), nr, nc)
    filled = filled.reshape(nr, nc)
    filled[~valid] = np.nan
    return filled, parent, order


def d8_downstream(filled: np.ndarray, parent: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Flat index of the downstream cell of every cell (-1 = outlet / nodata)."""
    nr, nc = filled.shape
    z = np.where(valid, filled, np.inf)
    zp = np.pad(z, 1, mode="constant", constant_values=np.inf)
    best = np.zeros((nr, nc))
    bestk = np.full((nr, nc), -1, dtype=np.int64)
    with np.errstate(invalid="ignore"):
        for k in range(8):
            nb = zp[1 + DR[k]:1 + DR[k] + nr, 1 + DC[k]:1 + DC[k] + nc]
            drop = (z - nb) / DIST[k]
            m = drop > best
            best[m] = drop[m]
            bestk[m] = k
    rows, cols = np.indices((nr, nc))
    has = bestk >= 0
    k = np.where(has, bestk, 0)
    down = ((rows + DR[k]) * nc + (cols + DC[k])).ravel()
    down = np.where(has.ravel(), down, parent)
    down[~valid.ravel()] = -1
    return down.astype(np.int64)


@njit(cache=True)
def _accumulate(down, order, w):
    acc = w.copy()
    for t in range(order.size - 1, -1, -1):
        i = order[t]
        d = down[i]
        if d >= 0:
            acc[d] += acc[i]
    return acc


def accumulate(down: np.ndarray, order: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Sum of weights over each cell's upstream area (including itself)."""
    return _accumulate(down, order, weights.ravel().astype(np.float64))


@njit(cache=True)
def _label_downstream(down, order, pp):
    lab = np.full(down.size, -1, dtype=np.int64)
    for t in range(order.size):
        i = order[t]
        if pp[i] >= 0:
            lab[i] = pp[i]
        else:
            d = down[i]
            if d >= 0:
                lab[i] = lab[d]
    return lab


def label_first_downstream(down: np.ndarray, order: np.ndarray, pour_index: np.ndarray) -> np.ndarray:
    """For every cell, the id of the first pour point its water reaches (-1 = none)."""
    return _label_downstream(down, order, pour_index.astype(np.int64))


@njit(cache=True)
def _hand_ref(down, order, stream):
    ref = np.full(down.size, -1, dtype=np.int64)
    for t in range(order.size):
        i = order[t]
        if stream[i]:
            ref[i] = i
        else:
            d = down[i]
            ref[i] = ref[d] if d >= 0 else i
    return ref


def hand(filled: np.ndarray, down: np.ndarray, order: np.ndarray, stream: np.ndarray) -> np.ndarray:
    """Height Above Nearest Drainage (Renno et al. 2008): elevation above the channel cell a cell drains to."""
    ref = _hand_ref(down, order, stream.ravel().astype(np.bool_))
    z = filled.ravel()
    out = np.full(z.shape, np.nan)
    ok = ref >= 0
    out[ok] = z[ok] - z[ref[ok]]
    return np.clip(out, 0, None).reshape(filled.shape)


@njit(cache=True)
def _strahler(down, order, stream):
    n = down.size
    so = np.zeros(n, dtype=np.int32)
    mx = np.zeros(n, dtype=np.int32)
    cnt = np.zeros(n, dtype=np.int32)
    for t in range(order.size - 1, -1, -1):
        i = order[t]
        if not stream[i]:
            continue
        if mx[i] == 0:
            so[i] = 1
        elif cnt[i] >= 2:
            so[i] = mx[i] + 1
        else:
            so[i] = mx[i]
        d = down[i]
        if d >= 0 and stream[d]:
            if so[i] > mx[d]:
                mx[d] = so[i]
                cnt[d] = 1
            elif so[i] == mx[d]:
                cnt[d] += 1
    return so


def strahler(down, order, stream) -> np.ndarray:
    return _strahler(down, order, stream.ravel().astype(np.bool_))


def slope_deg(dem: np.ndarray, res: float) -> np.ndarray:
    z = np.where(np.isnan(dem), np.nanmean(dem), dem)
    gy, gx = np.gradient(z, res)
    s = np.degrees(np.arctan(np.hypot(gx, gy)))
    s[np.isnan(dem)] = np.nan
    return s


def tpi(dem: np.ndarray, res: float, radius_m: float) -> np.ndarray:
    """Topographic position index: elevation minus the mean elevation within radius (negative = hollow)."""
    from scipy.ndimage import uniform_filter
    size = max(3, int(2 * round(radius_m / res) + 1))
    ok = ~np.isnan(dem)
    z = np.where(ok, dem, 0.0)
    num = uniform_filter(z, size=size, mode="nearest")
    den = uniform_filter(ok.astype(float), size=size, mode="nearest")
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = num / den
    out = dem - mean
    out[~ok] = np.nan
    return out


def depressions(dem: np.ndarray, filled: np.ndarray, cell_area: float, min_depth: float):
    """Depth grid and per-depression volume/max-depth tables."""
    from scipy import ndimage
    depth = np.where(np.isnan(dem), 0.0, filled - dem)
    depth[depth < 0] = 0
    mask = depth > min_depth
    labels, n = ndimage.label(mask, structure=np.ones((3, 3)))
    idx = np.arange(1, n + 1)
    vol = ndimage.sum(depth, labels, idx) * cell_area if n else np.array([])
    mxd = ndimage.maximum(depth, labels, idx) if n else np.array([])
    return depth, labels, np.r_[0.0, vol], np.r_[0.0, mxd]


def hillshade(dem: np.ndarray, res: float, azimuth: float = 315, altitude: float = 45, z_factor: float = 2.0):
    z = np.where(np.isnan(dem), np.nanmean(dem), dem) * z_factor
    gy, gx = np.gradient(z, res)
    slope = np.pi / 2 - np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az = np.radians(360 - azimuth + 90)
    alt = np.radians(altitude)
    hs = np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)
    hs = np.clip(hs, 0, 1)
    hs[np.isnan(dem)] = np.nan
    return hs


def flowline_chains(down: np.ndarray, stream: np.ndarray) -> list[list[int]]:
    """Split the channel network into chains of flat cell indices (head/junction -> next junction)."""
    st = stream.ravel().astype(bool)
    idx = np.flatnonzero(st)
    dn = down[idx]
    ok = (dn >= 0)
    ok[ok] = st[dn[ok]]
    n_up = np.bincount(dn[ok], minlength=st.size)
    starts = idx[n_up[idx] != 1]
    chains = []
    for s in starts:
        seq = [int(s)]
        j = down[s]
        while j >= 0 and st[j] and n_up[j] == 1:
            seq.append(int(j))
            j = down[j]
        if j >= 0 and st[j]:
            seq.append(int(j))
        if len(seq) >= 2:
            chains.append(seq)
    return chains
