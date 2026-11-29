"""Raw data fetchers. Each returns plain dicts, or None/[] on failure (never raises)."""
from datetime import datetime, timezone
import requests

from . import config as C


def iso(dt):
    """Normalize to 'YYYY-MM-DDTHH:MM:SSZ' so Swift's .iso8601 decoder always parses it."""
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- NWS
def c_to_f(c):
    return None if c is None else round(c * 9 / 5 + 32, 1)


def parse_nws_obs(payload):
    """Newest non-null pressure (sea-level preferred), temp and dewpoint from recent observations."""
    out = {"pressure_mb": None, "temp_f": None, "dewpoint_f": None, "observed_at": None}
    for feat in payload.get("features", []):
        p = feat.get("properties", {})
        if out["observed_at"] is None:
            out["observed_at"] = iso(p.get("timestamp"))
        pa = (p.get("seaLevelPressure") or {}).get("value") or (p.get("barometricPressure") or {}).get("value")
        if out["pressure_mb"] is None and pa:
            out["pressure_mb"] = round(pa / 100, 2)
        if out["temp_f"] is None:
            out["temp_f"] = c_to_f((p.get("temperature") or {}).get("value"))
        if out["dewpoint_f"] is None:
            out["dewpoint_f"] = c_to_f((p.get("dewpoint") or {}).get("value"))
    return out if any(v is not None for k, v in out.items() if k != "observed_at") else None


def nws_obs(station):
    url = f"https://api.weather.gov/stations/{station}/observations?limit=6"
    try:
        r = requests.get(url, headers={"User-Agent": C.USER_AGENT, "Accept": "application/geo+json"}, timeout=15)
        r.raise_for_status()
        return parse_nws_obs(r.json())
    except Exception as e:
        print(f"NWS {station} failed: {e}")
        return None


# ---------------------------------------------------------------- NDBC
MS_TO_KT = 1.94384


def parse_ndbc(text, max_rows=18):
    """NDBC realtime2 rows, newest first: YY MM DD hh mm WDIR WSPD GST ..."""
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        t = line.split()
        if len(t) < 8 or t[5] == "MM" or t[6] == "MM":
            continue
        try:
            ts = datetime(int(t[0]), int(t[1]), int(t[2]), int(t[3]), int(t[4]), tzinfo=timezone.utc)
            rows.append({
                "observed_at": iso(ts),
                "direction_deg": int(t[5]),
                "speed_kt": round(float(t[6]) * MS_TO_KT, 1),
                "gust_kt": round(float(t[7]) * MS_TO_KT, 1) if t[7] != "MM" else None,
            })
        except ValueError:
            continue
        if len(rows) >= max_rows:
            break
    return rows


def ndbc_history(buoy):
    url = f"https://www.ndbc.noaa.gov/data/realtime2/{buoy}.txt"
    try:
        r = requests.get(url, headers={"User-Agent": C.USER_AGENT}, timeout=15)
        r.raise_for_status()
        return parse_ndbc(r.text)
    except Exception as e:
        print(f"NDBC {buoy} failed: {e}")
        return []


# ---------------------------------------------------------------- Synoptic
def parse_synoptic(payload):
    """-> {STID: {"temp_f", "speed_kt", "direction_deg", "observed_at"}}

    The /latest endpoint returns each variable as a dict {"value", "date_time"},
    not a list (the old monitor.py indexed v[0], which always failed silently).
    """
    out = {}
    for st in payload.get("STATION", []) or []:
        obs = st.get("OBSERVATIONS", {}) or {}

        def val(key):
            v = obs.get(key)
            if isinstance(v, dict):
                return v.get("value"), v.get("date_time")
            if isinstance(v, list) and v:            # timeseries shape, just in case
                return v[0], None
            return None, None

        temp, t_time = val("air_temp_value_1")
        spd, s_time = val("wind_speed_value_1")
        wdir, _ = val("wind_direction_value_1")
        dew, _ = val("dew_point_temperature_value_1")
        out[st.get("STID")] = {
            "temp_f": round(temp, 1) if temp is not None else None,
            "speed_kt": round(spd, 1) if spd is not None else None,
            "direction_deg": round(wdir) if wdir is not None else None,
            "dewpoint_f": round(dew, 1) if dew is not None else None,
            "elevation_ft": st.get("ELEVATION"),
            "observed_at": iso(t_time or s_time),
        }
    return out


def _synoptic(params):
    params = {"vars": "air_temp,wind_speed,wind_direction,dew_point_temperature",
              "units": "temp|F,speed|kts,height|ft", "within": 120, "token": C.SYNOPTIC_TOKEN, **params}
    r = requests.get("https://api.synopticdata.com/v2/stations/latest", params=params, timeout=15)
    r.raise_for_status()
    return parse_synoptic(r.json())


def ridge_fallback():
    """Highest Synoptic station >1800 ft within 15 mi of Waddell that reports temperature (original fallback)."""
    if not C.SYNOPTIC_TOKEN:
        return None
    try:
        lat, lon = C.WADDELL_LATLON
        stations = _synoptic({"radius": f"{lat},{lon},15", "vars": "air_temp"})
        high = [(v.get("elevation_ft") or 0, k, v) for k, v in stations.items()
                if v.get("temp_f") is not None and (v.get("elevation_ft") or 0) > C.RIDGE_FALLBACK_MIN_FT]
        if high:
            elev, stid, v = max(high, key=lambda x: x[0])
            return {"stid": stid, "elevation_ft": elev, "temp_f": v["temp_f"]}
    except Exception as e:
        print(f"Ridge fallback failed: {type(e).__name__}")
    return None


def synoptic_latest(stations):
    """One request for every Synoptic station — keeps us well inside free-tier limits."""
    if not C.SYNOPTIC_TOKEN:
        print("SYNOPTIC_TOKEN not set")
        return {}
    try:
        return _synoptic({"stid": ",".join(stations)})
    except Exception as e:
        print(f"Synoptic failed: {type(e).__name__}")   # don't print e: URL contains the token
        return {}
