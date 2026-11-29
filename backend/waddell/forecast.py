"""Model forecast from Open-Meteo (free, no key): HRRR hourly wind at the beach,
plus forecast SFO−SAC pressure gradient. Display-only: it does not change the status colour."""
from datetime import datetime

import requests

from . import config as C

POINTS = {  # lat, lon
    "waddell": (37.0965, -122.2766),
    "sfo": (37.6190, -122.3749),
    "sac": (38.5125, -121.4935),
}
# Open-Meteo has renamed the HRRR id over time; try in order.
MODELS = ["ncep_hrrr_conus", "gfs_hrrr", "best_match"]
DAY_HOURS = range(8, 20)   # 8am–7pm PT


def parse_forecast(payload, model, today):
    """payload = Open-Meteo list response for [waddell, sfo, sac], timezone America/Los_Angeles."""
    w, sfo, sac = (p["hourly"] for p in payload)
    hours = []
    for i, t in enumerate(w["time"]):
        dt = datetime.fromisoformat(t)
        if dt.strftime("%Y-%m-%d") != today or dt.hour not in DAY_HOURS:
            continue
        spd, d, g = w["wind_speed_10m"][i], w["wind_direction_10m"][i], w["wind_gusts_10m"][i]
        ps, pc = sfo["pressure_msl"][i], sac["pressure_msl"][i]
        grad = round(ps - pc, 1) if ps is not None and pc is not None else None
        ride = (spd is not None and d is not None and spd >= C.WIND_MIN_KT
                and C.WIND_DIR_MIN <= d <= C.WIND_DIR_MAX)
        hours.append({"hour": dt.hour, "wind_kt": None if spd is None else round(spd, 1),
                      "gust_kt": None if g is None else round(g, 1),
                      "direction_deg": None if d is None else round(d),
                      "gradient_mb": grad, "rideable": ride})
    ride_hours = [h["hour"] for h in hours if h["rideable"]]
    winds = [h["wind_kt"] for h in hours if h["wind_kt"] is not None]
    grads = [h["gradient_mb"] for h in hours if h["gradient_mb"] is not None]
    return {
        "model": model,
        "hours": hours,
        "window": {"start_hour": ride_hours[0], "end_hour": ride_hours[-1] + 1} if ride_hours else None,
        "peak_wind_kt": max(winds) if winds else None,
        "peak_gradient_mb": max(grads) if grads else None,
    }


def fetch_forecast(today):
    params = {
        "latitude": ",".join(str(p[0]) for p in POINTS.values()),
        "longitude": ",".join(str(p[1]) for p in POINTS.values()),
        "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m,pressure_msl",
        "wind_speed_unit": "kn",
        "timezone": "America/Los_Angeles",
        "forecast_days": 2,
    }
    for model in MODELS:
        try:
            r = requests.get("https://api.open-meteo.com/v1/forecast",
                             params={**params, "models": model}, timeout=20)
            if r.status_code == 400:          # unknown model id → try next
                continue
            r.raise_for_status()
            return parse_forecast(r.json(), model, today)
        except Exception as e:
            print(f"Open-Meteo {model} failed: {e}")
    return None
