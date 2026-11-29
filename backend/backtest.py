"""Season backtest: replay a past season through the morning-call logic.

    python backtest.py --year 2025 --start 03-01 --end 09-30

For each day it makes the *morning call* (9:00 PT) with the same engine the live app uses,
then scores it against what buoy 46012 actually did 11am–6pm PT. Writes:
    backtest/<year>_days.csv   one row per day; fill in `your_label` (good / meh / no) and re-run
    backtest/<year>_summary.txt  hit rates

Data (all free): IEM ASOS archive (KSFO/KSAC sea-level pressure), NDBC historical buoy files,
Synoptic timeseries (inversion + eddy stations; needs SYNOPTIC_TOKEN). Raw downloads are cached
in backtest/cache/ so re-runs are fast.
"""
import argparse
import bisect
import csv
import gzip
import io
import json
import os
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from waddell import config as C
from waddell import sources as S
from waddell.engine import evaluate

PT = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc
OUT = "backtest"
CACHE = os.path.join(OUT, "cache")
MORNING_HOUR = 9
AFTERNOON = range(11, 18)          # 11:00–17:59 PT
GOOD_MINUTES = 120                 # ≥2 h of rideable buoy wind = good day (auto truth)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
UA = {"User-Agent": C.USER_AGENT}


# ------------------------------------------------------------------ cached download
def cached(name, url, params=None, binary=False):
    path = os.path.join(CACHE, name)
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read() if binary else f.read().decode()
    r = requests.get(url, params=params, headers=UA, timeout=120)
    r.raise_for_status()
    os.makedirs(CACHE, exist_ok=True)
    with open(path, "wb") as f:
        f.write(r.content)
    return r.content if binary else r.text


# ------------------------------------------------------------------ pressure (IEM)
def parse_iem(text):
    """station,valid(UTC),mslp,tmpf,dwpf -> {"KSFO": [(datetime_utc, obs_dict), ...]} sorted."""
    num = lambda v: float(v) if v not in (None, "", "M") else None
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        try:
            t = datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        except (ValueError, KeyError):
            continue
        obs = {"pressure_mb": num(row.get("mslp")), "temp_f": num(row.get("tmpf")),
               "dewpoint_f": num(row.get("dwpf")), "observed_at": S.iso(t)}
        out.setdefault("K" + row["station"], []).append((t, obs))
    for v in out.values():
        v.sort()
    return out


def fetch_pressure(d0, d1):
    params = [*[("station", sid[1:]) for sid in C.NWS_STATIONS],
              ("data", "mslp"), ("data", "tmpf"), ("data", "dwpf"), ("tz", "Etc/UTC"),
              ("format", "onlycomma"), ("latlon", "no"), ("missing", "empty"),
              ("report_type", "3"), ("report_type", "4"),
              ("year1", d0.year), ("month1", d0.month), ("day1", d0.day),
              ("year2", d1.year), ("month2", d1.month), ("day2", d1.day)]
    return parse_iem(cached(f"iem_{d0}_{d1}.csv", "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", params))


# ------------------------------------------------------------------ buoy (NDBC)
def fetch_buoy(year, months):
    """Annual file if published, else monthly files. Returns rows oldest→newest."""
    rows = []
    try:
        raw = cached(f"ndbc_{year}.txt.gz",
                     f"https://www.ndbc.noaa.gov/data/historical/stdmet/{C.BUOY_ID}h{year}.txt.gz", binary=True)
        rows = S.parse_ndbc(gzip.decompress(raw).decode(), max_rows=10**7)
    except Exception:
        for m in months:
            try:
                raw = cached(f"ndbc_{year}_{m:02d}.txt.gz",
                             f"https://www.ndbc.noaa.gov/data/stdmet/{MONTHS[m-1]}/{C.BUOY_ID}{m:x}{year}.txt.gz",
                             binary=True)
                rows += S.parse_ndbc(gzip.decompress(raw).decode(), max_rows=10**7)
            except Exception as e:
                print(f"NDBC {year}-{m:02d} unavailable: {e}")
    rows.sort(key=lambda r: r["observed_at"])
    return rows


# ------------------------------------------------------------------ Synoptic timeseries
def parse_synoptic_ts(payload):
    """-> {STID: [(datetime_utc, {"temp_f","speed_kt","direction_deg"}), ...]}"""
    out = {}
    for st in payload.get("STATION", []) or []:
        o = st.get("OBSERVATIONS", {}) or {}
        times = o.get("date_time", [])
        temps = o.get("air_temp_set_1", [None] * len(times))
        spds = o.get("wind_speed_set_1", [None] * len(times))
        dirs = o.get("wind_direction_set_1", [None] * len(times))
        dews = o.get("dew_point_temperature_set_1d", o.get("dew_point_temperature_set_1", [None] * len(times)))
        series = []
        for i, t in enumerate(times):
            series.append((datetime.fromisoformat(t.replace("Z", "+00:00")),
                           {"temp_f": temps[i], "speed_kt": spds[i], "dewpoint_f": dews[i],
                            "direction_deg": None if dirs[i] is None else round(dirs[i])}))
        out[st["STID"]] = series
    return out


def fetch_synoptic(d0, d1):
    if not C.SYNOPTIC_TOKEN:
        print("SYNOPTIC_TOKEN not set: inversion and eddy columns will be empty")
        return {}
    stations = [C.COAST_STATION, C.RIDGE_STATION] + C.EDDY_STATIONS
    merged = {}
    m = date(d0.year, d0.month, 1)
    while m <= d1:                                       # one request per month
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        params = {"stid": ",".join(stations), "vars": "air_temp,wind_speed,wind_direction,dew_point_temperature",
                  "units": "temp|F,speed|kts", "obtimezone": "utc",
                  "start": m.strftime("%Y%m%d0000"), "end": nxt.strftime("%Y%m%d0000"),
                  "token": C.SYNOPTIC_TOKEN}
        try:
            text = cached(f"synoptic_{m:%Y_%m}.json", "https://api.synopticdata.com/v2/stations/timeseries", params)
            for k, v in parse_synoptic_ts(json.loads(text)).items():
                merged.setdefault(k, []).extend(v)
        except Exception as e:
            print(f"Synoptic {m:%Y-%m} failed: {type(e).__name__}")
        m = nxt
    for v in merged.values():
        v.sort(key=lambda x: x[0])
    return merged


# ------------------------------------------------------------------ helpers
_TIMES = {}


def snapshot(series_by_id, t):
    """Latest value per station at time t (≤2 h old), filling None fields from slightly older obs."""
    snap = {}
    for sid, series in series_by_id.items():
        times = _TIMES.get(id(series))
        if times is None:
            times = _TIMES[id(series)] = [x[0] for x in series]
        i = bisect.bisect_right(times, t)
        merged = {}
        j = i - 1
        while j >= 0 and t - times[j] <= timedelta(hours=2):
            for k, val in series[j][1].items():
                if merged.get(k) is None and val is not None:
                    merged[k] = val
            if all(v is not None for v in merged.values()) and len(merged) >= 3:
                break
            j -= 1
        if merged:
            snap[sid] = merged
    return snap


def raw_at(t, nws, buoy_rows, syn):
    """Rebuild the live `raw` dict as it would have looked at time t."""
    hist = [r for r in buoy_rows if datetime.fromisoformat(r["observed_at"].replace("Z", "+00:00")) <= t]
    return {"nws": snapshot(nws, t), "buoy": list(reversed(hist))[:18],
            "synoptic": snapshot(syn, t), "ridge_fallback": None}


def pt_time(day, h, m=0):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=PT).astimezone(UTC)


def score_day(day, nws, buoy_by_day, syn):
    rows = buoy_by_day.get(day, []) + buoy_by_day.get(day - timedelta(days=1), [])
    rows.sort(key=lambda r: r["observed_at"])
    m = evaluate(raw_at(pt_time(day, MORNING_HOUR), nws, rows, syn), pt_time(day, MORNING_HOUR))

    # first time each stage would have fired (15-min steps, like the cron)
    first_standby = first_go = None
    for h in range(8, 19):
        for mi in (0, 15, 30, 45):
            t = pt_time(day, h, mi)
            e = evaluate(raw_at(t, nws, rows, syn), t)
            if first_standby is None and h in C.STAGE1_HOURS and e["standby_met"]:
                first_standby = f"{h}:{mi:02d}"
            if first_go is None and h in C.STAGE2_HOURS and e["go_met"]:
                first_go = f"{h}:{mi:02d}"

    eddy_clear = None
    seen = False
    for h in range(6, 15):
        on = evaluate(raw_at(pt_time(day, h), nws, rows, syn), pt_time(day, h))["eddy"]["detected"]
        seen |= on
        if seen and not on:
            eddy_clear = h
            break

    aft = [r for r in buoy_by_day.get(day, [])
           if datetime.fromisoformat(r["observed_at"].replace("Z", "+00:00")).astimezone(PT).hour in AFTERNOON]
    rng = C.wind_dir(m["season"])
    ride = [r for r in aft if r["speed_kt"] >= C.WIND_MIN_KT and rng[0] <= r["direction_deg"] <= rng[1]]
    fails = [c["id"] for c in m["checks"] if not c["passes"]]

    return {
        "date": day.isoformat(),
        "season": m["season"],
        "morning_call": m["status"],
        "morning_fails": " ".join(fails),
        "stage1_at": first_standby or "",
        "stage2_at": first_go or "",
        "gradient_9am_mb": m["gradient"]["delta_mb"],
        "buoy_9am_kt": m["buoy"]["speed_kt"],
        "buoy_9am_dir": m["buoy"]["direction_deg"],
        "inversion_9am_f": m["inversion"]["delta_f"],
        "eddy_9am": m["eddy"]["detected"] if m["eddy"]["source"] else "",
        "eddy_clear_hour": eddy_clear if eddy_clear is not None else "",
        "afternoon_peak_kt": max((r["speed_kt"] for r in aft), default=""),
        "afternoon_rideable_min": len(ride) * 10,
        "auto_truth": ("good" if len(ride) * 10 >= GOOD_MINUTES else "no") if aft else "",
        "your_label": "",
    }


# ------------------------------------------------------------------ summary
def summarize(days):
    lines = []

    def block(title, key):
        pairs = [(d["morning_call"], d[key]) for d in days if d.get(key)]
        if not pairs:
            return
        lines.append(f"\n{title}  (n={len(pairs)})")
        c = Counter(pairs)
        truths = sorted({t for _, t in pairs})
        lines.append("call     " + "".join(f"{t:>8}" for t in truths))
        for call in ("green", "orange", "red"):
            lines.append(f"{call:<9}" + "".join(f"{c[(call, t)]:>8}" for t in truths))
        good = [p for p in pairs if p[1] == "good"]
        greens = [p for p in pairs if p[0] == "green"]
        if good:
            caught = sum(1 for p in good if p[0] in ("green", "orange"))
            lines.append(f"good days caught (green/orange): {caught}/{len(good)} = {caught/len(good):.0%}")
        if greens:
            right = sum(1 for p in greens if p[1] == "good")
            lines.append(f"green calls that were good:       {right}/{len(greens)} = {right/len(greens):.0%}")

    block("Morning call (9am) vs buoy afternoon (auto truth)", "auto_truth")
    fired = [d for d in days if d.get("auto_truth")]
    if fired:
        tp = sum(1 for d in fired if d["stage2_at"] and d["auto_truth"] == "good")
        fp = sum(1 for d in fired if d["stage2_at"] and d["auto_truth"] != "good")
        fn = sum(1 for d in fired if not d["stage2_at"] and d["auto_truth"] == "good")
        lines.append(f"\nGo-time alert (Stage 2): {tp} correct, {fp} false alarms, {fn} good days missed")
    block("Morning call vs YOUR labels", "your_label")
    return "\n".join(lines)


def load_labels(path):
    try:
        with open(path) as f:
            return {r["date"]: r["your_label"].strip().lower() for r in csv.DictReader(f) if r.get("your_label")}
    except OSError:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2025)
    ap.add_argument("--start", default="03-01")
    ap.add_argument("--end", default="09-30")
    a = ap.parse_args()
    d0 = date.fromisoformat(f"{a.year}-{a.start}")
    d1 = date.fromisoformat(f"{a.year}-{a.end}")
    os.makedirs(OUT, exist_ok=True)
    days_csv = os.path.join(OUT, f"{a.year}_days.csv")
    labels = load_labels(days_csv)                      # keep labels across re-runs

    nws = fetch_pressure(d0 - timedelta(days=1), d1 + timedelta(days=1))
    buoy = fetch_buoy(a.year, range(d0.month, d1.month + 1))
    syn = fetch_synoptic(d0, d1)
    buoy_by_day = {}
    for r in buoy:
        d = datetime.fromisoformat(r["observed_at"].replace("Z", "+00:00")).astimezone(PT).date()
        buoy_by_day.setdefault(d, []).append(r)

    days, d = [], d0
    while d <= d1:
        row = score_day(d, nws, buoy_by_day, syn)
        row["your_label"] = labels.get(row["date"], "")
        days.append(row)
        d += timedelta(days=1)

    with open(days_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(days[0]))
        w.writeheader()
        w.writerows(days)
    summary = summarize(days)
    with open(os.path.join(OUT, f"{a.year}_summary.txt"), "w") as f:
        f.write(summary)
    print(summary)


if __name__ == "__main__":
    main()
