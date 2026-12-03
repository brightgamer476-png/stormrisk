import numpy as np
import pandas as pd

from stormrisk.labels.pipeline import coverage_weight, match_to_storms
from stormrisk.models import common as cm
from stormrisk.rain.io import _decumulate, _to_15min
from stormrisk.rain.storms import RainMatrix, detect_storms, gauge_features


def test_cumulative_series_is_detected_and_converted():
    t = pd.date_range("2024-05-12 08:30", periods=96 * 2, freq="15min")
    inc = np.zeros(len(t))
    inc[40:44] = [5, 10, 7, 3]          # a storm on day 1
    inc[96 + 30:96 + 33] = [2, 8, 4]    # another on day 2
    metday = (t - pd.Timedelta(hours=8.5)).normalize()
    cum = pd.Series(inc).groupby(metday).cumsum().to_numpy()
    g, is_cum = _decumulate(pd.DataFrame({"timestamp": t, "value": cum}), 8.5, "auto")
    assert is_cum
    assert np.allclose(g.value.to_numpy(), inc)
    g2, is_cum2 = _decumulate(pd.DataFrame({"timestamp": t, "value": inc}), 8.5, "auto")
    assert not is_cum2


def test_hourly_spread_to_15min():
    t = pd.date_range("2024-05-12 10:00", periods=6, freq="h")
    g, step = _to_15min(pd.DataFrame({"timestamp": t, "value": [0, 8, 0, 4, 0, 0]}))
    assert step == 60
    assert np.isclose(g.value.sum(), 12)
    assert np.isclose(g.value.max(), 2)


def _matrix():
    t0 = pd.Timestamp("2024-05-12 00:00")
    rows = []
    for k, v in enumerate([0, 2, 10, 20, 15, 5, 0]):        # storm A starts 14:00
        rows.append(("G1", t0 + pd.Timedelta(hours=14, minutes=15 * k), v))
    for k, v in enumerate([3, 9, 4]):                       # storm B next day, 10 h later
        rows.append(("G1", t0 + pd.Timedelta(days=1, hours=2, minutes=15 * k), v))
    rain = pd.DataFrame(rows, columns=["gauge_id", "timestamp", "rain_mm"])
    return RainMatrix(rain[rain.rain_mm > 0], None, ["G1"])


def test_storm_detection_and_features():
    rm = _matrix()
    st = detect_storms(rm, inter_event_h=3, min_event_mm=10, wet_mm=1.0)
    assert len(st) == 2
    gf = gauge_features(rm, st)
    a = gf.iloc[0]
    assert np.isclose(a.rain_total_mm, 52)
    assert np.isclose(a.rain_max60_mm, 50)       # 10 + 20 + 15 + 5
    assert np.isclose(a.rain_max15_mm, 20)
    b = gf.iloc[1]
    assert np.isclose(b.rain_ante24_mm, 52)       # storm A falls in the 24 h before storm B


def test_matching_events_to_storms_and_coverage():
    rm = _matrix()
    st = detect_storms(rm, 3, 10, 1.0)
    times = pd.Series([pd.Timestamp("2024-05-12 15:30"), pd.Timestamp("2024-05-13"), pd.Timestamp("2024-06-01 10:00")])
    got = match_to_storms(times, pd.Series([False, True, False]), st, 1, 8)
    assert got.iloc[0] == st.storm_id.iloc[0]
    assert got.iloc[1] == st.storm_id.iloc[1]     # date only -> biggest storm that day (B)
    assert got.iloc[2] is None
    src = pd.DataFrame({"source": ["police", "news"], "applies_to": ["waterlogging", "both"],
                        "start_date": pd.to_datetime(["2024-05-01", "2020-01-01"]),
                        "end_date": pd.to_datetime(["2024-05-12 23:59", "2025-12-31 23:59"]), "negative_weight": [1.0, 0.3]})
    w = coverage_weight(st, src, "waterlogging")
    assert w.iloc[0] == 1.0 and w.iloc[1] == 0.3


def test_metrics_and_bootstrap():
    y = np.array([0, 0, 1, 1, 0, 1, 0, 0])
    p = np.array([.1, .2, .9, .7, .3, .6, .2, .8])
    m = cm.metrics(y, p, None, 0.5)
    assert np.isclose(m["recall"], 1.0)
    assert np.isclose(m["precision"], 0.75)
    assert np.isclose(cm.recall_at_rate(y, p, np.ones(8), 0.25), 1 / 3)  # top 2 = 0.9 (flood), 0.8 (no flood)
    stat, lo, hi = cm.cluster_bootstrap(np.array([1, 1, 2, 2, 3, 3, 4, 4]), lambda i: float(p[i].mean()), B=200)
    assert lo <= stat <= hi
