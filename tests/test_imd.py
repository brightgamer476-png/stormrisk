"""IMD daily-total correction of the rain series (stormrisk/rain/imd.py)."""
import numpy as np
import pandas as pd
from scipy.io import netcdf_file

from stormrisk.rain.imd import imd_day, read_imd_points, rescale_to_imd

T = pd.Timestamp


def test_imd_day_ends_at_0830():
    s = pd.Series([T("2024-06-01 08:30"), T("2024-06-01 08:45"), T("2024-06-02 08:30")])
    assert list(imd_day(s)) == [T("2024-06-01"), T("2024-06-02"), T("2024-06-02")]


def test_rescale_scales_caps_and_leaves_dry_or_uncovered_days():
    rain = pd.DataFrame({
        "gauge_id": "A",
        "timestamp": [T("2024-06-01 15:00"), T("2024-06-01 15:15"), T("2024-06-01 15:30"), T("2024-06-01 15:45"),  # IMD day 06-02
                      T("2024-06-02 20:00"),                                                                    # 06-03, 0.5 mm
                      T("2024-06-04 01:00"),                                                                    # 06-04, 2 mm
                      T("2024-06-10 12:00")],                                                                   # after IMD
        "rain_mm": [2.0, 2.0, 2.0, 2.0, 0.5, 2.0, 3.0]})
    imd = pd.DataFrame({"gauge_id": "A", "date": pd.to_datetime(["2024-06-02", "2024-06-03", "2024-06-04"]),
                        "imd_mm": [16.0, 20.0, 100.0]})
    out, lg = rescale_to_imd(rain, imd, min_series_mm=1.0, max_factor=10.0)
    got = dict(zip(out.timestamp, out.rain_mm))
    assert got[T("2024-06-01 15:00")] == 4.0            # 8 mm day scaled to IMD's 16 mm: factor 2
    assert got[T("2024-06-02 20:00")] == 0.5            # below 1 mm: timing unknown, left as it is
    assert got[T("2024-06-04 01:00")] == 20.0           # factor 50 capped at 10
    assert got[T("2024-06-10 12:00")] == 3.0            # no IMD file covers it: unchanged
    row = lg.set_index("date").loc[T("2024-06-03")]
    assert not row.applied and row.unplaced_mm == 19.5


def test_rescale_drops_rain_on_days_imd_says_dry():
    rain = pd.DataFrame({"gauge_id": "A", "timestamp": [T("2024-06-01 15:00")], "rain_mm": [5.0]})
    imd = pd.DataFrame({"gauge_id": "A", "date": [T("2024-06-02")], "imd_mm": [0.0]})
    out, _ = rescale_to_imd(rain, imd)
    assert out.empty


def test_read_imd_points_bilinear(tmp_path):
    f = tmp_path / "ind2024_rfp25.nc"
    nc = netcdf_file(f, "w")
    nc.createDimension("LONGITUDE", 2)
    nc.createDimension("LATITUDE", 2)
    nc.createDimension("TIME", 1)
    nc.createVariable("LONGITUDE", "f8", ("LONGITUDE",))[:] = [77.5, 77.75]
    nc.createVariable("LATITUDE", "f8", ("LATITUDE",))[:] = [12.75, 13.0]
    nc.createVariable("TIME", "f8", ("TIME",))[:] = [45443.0]  # days since 1900-12-31 -> 2025-06-01
    nc.createVariable("RAINFALL", "f4", ("TIME", "LATITUDE", "LONGITUDE"))[:] = np.array([[[0.0, 10.0], [20.0, 30.0]]])
    nc.close()
    d = read_imd_points([f], ["P"], [12.875], [77.625])
    assert d.date.iloc[0] == T("2025-06-01")
    assert abs(d.imd_mm.iloc[0] - 15.0) < 1e-6
