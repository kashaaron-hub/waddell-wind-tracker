"""End-to-end backtest on synthetic data (no network): one good day, one eddy day."""
import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import backtest as B

PT, UTC = ZoneInfo("America/Los_Angeles"), timezone.utc


def synth(day, good):
    nws, syn, rows = {}, {}, []
    t = datetime(day.year, day.month, day.day, 0, tzinfo=PT).astimezone(UTC)
    for i in range(24 * 6):                                   # every 10 min
        ts = t + timedelta(minutes=10 * i)
        h = ts.astimezone(PT).hour
        if i % 6 == 0:
            for sid, mb, tf in [("KSFO", 1016.5 if good else 1014.0, 62), ("KSAC", 1013.0, 90),
                                ("KHAF", None, 58), ("KACV", 1018.0, 55), ("KMRY", 1016.0, 60)]:
                nws.setdefault(sid, []).append((ts, {"pressure_mb": mb, "temp_f": tf, "dewpoint_f": 50.0}))
            for sid, v in [("458PG", {"temp_f": 58.0, "dewpoint_f": 50.0}), ("BNDC1", {"temp_f": 72.0}),
                           ("SCXC1", {"speed_kt": 9.0, "direction_deg": 300 if good or h >= 12 else 180})]:
                syn.setdefault(sid, []).append((ts, v))
        spd = (17.0 if 10 <= h < 18 else 12.0 if 8 <= h < 10 else 8.0) if good else 8.0
        rows.append({"observed_at": B.S.iso(ts), "direction_deg": 300, "speed_kt": spd, "gust_kt": spd + 3})
    return nws, syn, rows


def test_score_days():
    d1, d2 = date(2025, 7, 1), date(2025, 7, 2)
    n1, s1, r1 = synth(d1, True)
    n2, s2, r2 = synth(d2, False)
    nws = {k: n1[k] + n2[k] for k in n1}
    syn = {k: s1[k] + s2[k] for k in s1}
    by_day = {d1: r1, d2: r2}
    good = B.score_day(d1, nws, by_day, syn)
    bad = B.score_day(d2, nws, by_day, syn)
    assert good["auto_truth"] == "good" and good["stage2_at"] == "11:00" and good["morning_call"] == "orange" and good["stage1_at"] == "8:00"
    assert bad["auto_truth"] == "no" and bad["stage2_at"] == "" and bad["eddy_9am"] is True
    assert bad["eddy_clear_hour"] == 12
    summary = B.summarize([good, bad])
    assert "1 correct, 0 false alarms, 0 good days missed" in summary
