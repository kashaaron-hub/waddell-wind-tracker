from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from waddell import sources as S
from waddell.engine import build_status
from waddell.forecast import parse_forecast
from monitor import alerts_due

PT = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc


def at(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=PT).astimezone(UTC)


NDBC = """#YY  MM DD hh mm WDIR WSPD GST  WVHT   DPD   APD MWD   PRES  ATMP  WTMP  DEWP  VIS PTDY  TIDE
#yr  mo dy hr mn degT m/s  m/s     m   sec   sec degT   hPa  degC  degC  degC  nmi  hPa    ft
2026 06 20 20 50 300  8.0 10.0   1.8    11   7.5 300 1015.2  14.1  13.9   9.0   MM   MM    MM
2026 06 20 20 40 300  7.8  9.5   1.8    11   7.5 300 1015.2  14.1  13.9   9.0   MM   MM    MM
2026 06 20 20 30  MM   MM   MM   1.8    11   7.5 300 1015.2  14.1  13.9   9.0   MM   MM    MM
2026 06 20 20 20 295  7.0  9.0   1.8    11   7.5 300 1015.2  14.1  13.9   9.0   MM   MM    MM
2026 06 20 20 10 295  6.5  8.0   1.8    11   7.5 300 1015.2  14.1  13.9   9.0   MM   MM    MM
2026 06 20 20 00 290  6.0  8.0   1.8    11   7.5 300 1015.2  14.1  13.9   9.0   MM   MM    MM
2026 06 20 19 50 290  5.5  7.0   1.8    11   7.5 300 1015.2  14.1  13.9   9.0   MM   MM    MM
"""


def nws_payload(pa=None, t=None, dew=None):
    return {"features": [
        {"properties": {"timestamp": "2026-06-20T20:56:00+00:00", "seaLevelPressure": {"value": None},
                        "temperature": {"value": None}}},
        {"properties": {"timestamp": "2026-06-20T19:56:00+00:00", "seaLevelPressure": {"value": pa},
                        "temperature": {"value": t}, "dewpoint": {"value": dew}}},
    ]}


def syn_payload(eddy_dir=300, eddy_kt=9.0, ridge_f=72.0, coast_f=58.0, coast_dew=52.0):
    names = {"t": "air_temp_value_1", "s": "wind_speed_value_1", "d": "wind_direction_value_1",
             "dew": "dew_point_temperature_value_1"}

    def st(stid, **kw):
        return {"STID": stid, "OBSERVATIONS": {names[k]: {"value": v, "date_time": "2026-06-20T20:50:00Z"}
                                               for k, v in kw.items() if v is not None}}
    return {"STATION": [st("458PG", t=coast_f, dew=coast_dew), st("BNDC1", t=ridge_f),
                        st("SCXC1", s=eddy_kt, d=eddy_dir), st("KWVI", s=4.0, d=300)]}


def raw(sfo=1016.5, sac=1013.0, sac_c=30.0, eddy_dir=300, **syn_kw):
    pa = lambda mb: mb * 100
    return {
        "nws": {"KSFO": S.parse_nws_obs(nws_payload(pa(sfo))),
                "KSAC": S.parse_nws_obs(nws_payload(pa(sac), t=sac_c)),
                "KHAF": S.parse_nws_obs(nws_payload(t=15.0, dew=12.0)),
                "KACV": S.parse_nws_obs(nws_payload(pa(1018.0))),
                "KMRY": S.parse_nws_obs(nws_payload(pa(1016.0)))},
        "buoy": S.parse_ndbc(NDBC),
        "synoptic": S.parse_synoptic(syn_payload(eddy_dir=eddy_dir, **syn_kw)),
        "ridge_fallback": None,
    }


def failing(s):
    return {c["id"] for c in s["checks"] if not c["passes"]}


# ------------------------------------------------------------------ parsers
def test_parsers():
    rows = S.parse_ndbc(NDBC)
    assert len(rows) == 6 and rows[0]["speed_kt"] == 15.6 and rows[0]["gust_kt"] == 19.4
    o = S.parse_nws_obs(nws_payload(101600, t=20.0, dew=10.0))
    assert o["pressure_mb"] == 1016.0 and o["temp_f"] == 68.0 and o["dewpoint_f"] == 50.0
    assert S.parse_synoptic(syn_payload())["458PG"]["dewpoint_f"] == 52.0


# ------------------------------------------------------------------ summer (SAC 30°C = 86°F)
def test_summer_go():
    s = build_status(at(2026, 6, 20, 13), raw())
    assert s["season"] == "summer" and s["phase"] == "go"
    assert s["status"] == "green", failing(s)
    assert s["buoy"]["trend_kt"] == 4.9


def test_summer_inland_heat_blocks_go():
    s = build_status(at(2026, 6, 20, 13), raw(sac_c=22.0))           # 71.6°F < 78
    assert not s["go_met"] and "inland_heat" in failing(s)


def test_standby_orange_when_gradient_only_preloaded():
    s = build_status(at(2026, 6, 20, 9), raw(sfo=1015.0))            # 2.0 mb: preload yes, go no
    assert s["standby_met"] and not s["go_met"] and s["status"] == "orange"


def test_fog_lock_and_mixed_layer():
    s = build_status(at(2026, 6, 20, 9), raw(sfo=1015.0, ridge_f=60.0, coast_f=58.0, coast_dew=57.0))
    assert "fog" in failing(s) and s["status"] == "red" and s["headline"] == "No fog lock failed"
    s = build_status(at(2026, 6, 20, 9), raw(sfo=1015.0, ridge_f=55.0, coast_f=58.0))
    assert "inversion" in failing(s)


def test_eddy_original_thresholds():
    assert build_status(at(2026, 6, 20, 13), raw(eddy_dir=180))["headline"] == "Eddy active"
    s = build_status(at(2026, 6, 20, 13), raw(eddy_dir=180, eddy_kt=5.0))   # 5 kt < 8 mph
    assert not s["eddy"]["detected"]


def test_missing_optional_data_passes_required_fails():
    r = raw()
    r["synoptic"] = {}
    s = build_status(at(2026, 6, 20, 13), r)
    assert s["status"] == "green" and "Synoptic" in s["missing_sources"]
    r["buoy"] = []
    assert build_status(at(2026, 6, 20, 13), r)["status"] == "red"


# ------------------------------------------------------------------ winter / spring
def test_winter_rules():
    s = build_status(at(2026, 12, 10, 13), raw())
    assert s["season"] == "winter" and s["buoy"]["dir_range"] == [280, 345]
    assert s["standby_met"] is None and s["gradient"]["threshold_mb"] == 3.0
    assert any(c["id"] == "gusts" for c in s["checks"]) and s["status"] == "green"


def test_spring_starts_feb_22():
    assert build_status(at(2026, 2, 22, 13), raw())["season"] == "spring"
    assert build_status(at(2026, 2, 21, 13), raw())["season"] == "winter"


# ------------------------------------------------------------------ alerts (DST-correct hours)
def fresh():
    return {"date": "x", "stage1_fired": False, "stage2_fired": False, "stage2b_fired": False}


def test_alert_stages():
    r = raw(sfo=1015.0)
    t = at(2026, 6, 20, 8, 15)
    assert alerts_due(build_status(t, r), fresh(), t.astimezone(PT))[0] == "stage1_fired"
    st = {**fresh(), "stage1_fired": True}
    t = at(2026, 6, 20, 11, 10)
    assert alerts_due(build_status(t, r), st, t.astimezone(PT)) is None
    t = at(2026, 6, 20, 11, 35)
    assert alerts_due(build_status(t, r), st, t.astimezone(PT))[0] == "stage2b_fired"
    t = at(2026, 6, 20, 14)
    assert alerts_due(build_status(t, raw()), st, t.astimezone(PT))[0] == "stage2_fired"


# ------------------------------------------------------------------ forecast
def om_payload():
    times = [f"2026-06-20T{h:02d}:00" for h in range(24)]
    wind = [6 + max(0, 12 - abs(h - 15) * 2.5) for h in range(24)]
    return [
        {"hourly": {"time": times, "wind_speed_10m": wind, "wind_direction_10m": [300] * 24,
                    "wind_gusts_10m": [w + 4 for w in wind], "pressure_msl": [None] * 24}},
        {"hourly": {"time": times, "pressure_msl": [1016.0 + h * 0.1 for h in range(24)]}},
        {"hourly": {"time": times, "pressure_msl": [1013.5] * 24}},
    ]


def test_forecast_window():
    fc = parse_forecast(om_payload(), "ncep_hrrr_conus", "2026-06-20")
    assert fc["window"] == {"start_hour": 14, "end_hour": 17} and fc["peak_wind_kt"] == 18.0
    assert fc["peak_gradient_mb"] == 4.4
