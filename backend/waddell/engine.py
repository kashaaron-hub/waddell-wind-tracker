"""Waddell decision engine: the original 3-stage algorithm (monitor.py), as a pure function.

evaluate(raw, now) is used by the live monitor AND the backtest, so both run identical rules.

    Stage 1  Standby  (spring/summer, checked 8–11am)  → orange
    Stage 2  Go time  (checked 11am–7pm, any season)   → green
    Blocked / not met                                  → red
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import config as C
from . import forecast as F
from . import sources as S

PT = ZoneInfo("America/Los_Angeles")


def in_sector(deg, rng):
    return deg is not None and rng[0] <= deg <= rng[1]


def check(cid, stage, label, ok, detail, required=True):
    """ok: True / False / None (no data). Non-required checks pass when data is missing,
    matching the original script, which skipped a blocker it couldn't evaluate."""
    passes = bool(ok) if ok is not None else not required
    return {"id": cid, "stage": stage, "label": label, "ok": ok, "passes": passes, "detail": detail}


def f1(v, unit=""):
    return "—" if v is None else f"{v:.1f}{unit}"


def evaluate(raw, now):
    now_pt = now.astimezone(PT)
    season = C.season(now_pt.month, now_pt.day)
    nws = raw.get("nws") or {}
    syn = raw.get("synoptic") or {}
    p = lambda sid: (nws.get(sid) or {}).get("pressure_mb")

    # ---------------- inputs
    sfo, sac = p("KSFO"), p("KSAC")
    grad = round(sfo - sac, 2) if sfo is not None and sac is not None else None
    acv, mry = p("KACV"), p("KMRY")
    grad_acv_mry = round(acv - mry, 2) if acv is not None and mry is not None else None
    sac_temp = (nws.get("KSAC") or {}).get("temp_f")

    pg, haf = syn.get(C.COAST_STATION) or {}, nws.get("KHAF") or {}
    if pg.get("temp_f") is not None:
        coast_id, coast_t = C.COAST_STATION, pg["temp_f"]
        coast_dew = pg.get("dewpoint_f") if pg.get("dewpoint_f") is not None else haf.get("dewpoint_f")
    else:
        coast_id, coast_t, coast_dew = ("KHAF" if haf.get("temp_f") is not None else None), haf.get("temp_f"), haf.get("dewpoint_f")

    ridge = syn.get(C.RIDGE_STATION) or {}
    ridge_id, ridge_t = C.RIDGE_STATION, ridge.get("temp_f")
    if ridge_t is None and raw.get("ridge_fallback"):
        ridge_id, ridge_t = raw["ridge_fallback"]["stid"], raw["ridge_fallback"]["temp_f"]
    inv = round(ridge_t - coast_t, 1) if ridge_t is not None and coast_t is not None else None
    spread = round(coast_t - coast_dew, 1) if coast_t is not None and coast_dew is not None else None

    hist = raw.get("buoy") or []
    b = hist[0] if hist else {}
    spd, wdir, gust = b.get("speed_kt"), b.get("direction_deg"), b.get("gust_kt")
    gust_spread = round(gust - spd, 1) if gust is not None and spd is not None else None

    eddy_src = next((s for s in C.EDDY_STATIONS if (syn.get(s) or {}).get("direction_deg") is not None), None)
    e = syn.get(eddy_src) or {}
    eddy_on = bool(eddy_src) and in_sector(e.get("direction_deg"), C.EDDY_DIR) and (e.get("speed_kt") or 0) >= C.EDDY_MIN_KT

    # ---------------- Stage 1: standby (spring/summer)
    standby_applies = season in ("spring", "summer")
    s1 = []
    if standby_applies:
        pre_ok = None if grad is None and grad_acv_mry is None else (
            (grad or -99) >= C.PRELOAD_SFO_SAC_MB or (grad_acv_mry or -99) >= C.PRELOAD_ACV_MRY_MB)
        s1.append(check("preload", "standby", "Pressure preload", pre_ok,
                        f"SFO−SAC {f1(grad)} (≥{C.PRELOAD_SFO_SAC_MB}) or ACV−MRY {f1(grad_acv_mry)} (≥{C.PRELOAD_ACV_MRY_MB}) mb"))
        if season == "summer":
            need = C.SUMMER_SAC_MIN_F_8AM if now_pt.hour <= 8 else C.SUMMER_SAC_MIN_F_9AM
            s1.append(check("heating", "standby", "Inland heating", None if sac_temp is None else sac_temp >= need,
                            f"SAC {f1(sac_temp, '°F')} (≥{need:.0f}°F)", required=False))
        s1.append(check("buoy_aligned", "standby", "Buoy clocked NW",
                        None if spd is None else (in_sector(wdir, C.STANDBY_DIR) and spd >= C.STANDBY_MIN_KT),
                        f"{f1(spd)} kt @ {wdir if wdir is not None else '—'}° (≥{C.STANDBY_MIN_KT:.0f} kt, {C.STANDBY_DIR[0]}–{C.STANDBY_DIR[1]}°)"))
        s1.append(check("storm", "standby", "No storm gusts", None if gust_spread is None else gust_spread <= C.STORM_GUST_SPREAD_KT,
                        f"gust spread {f1(gust_spread)} kt (≤{C.STORM_GUST_SPREAD_KT:.0f})", required=False))
        s1.append(check("inversion", "standby", "Inversion present", None if inv is None else inv > 0,
                        f"{ridge_id} {f1(ridge_t, '°')} − {coast_id or 'coast'} {f1(coast_t, '°')} = {f1(inv, '°F')}", required=False))
        fog = None if spread is None or inv is None else (spread <= C.FOG_SPREAD_F and inv < C.FOG_INVERSION_F)
        s1.append(check("fog", "standby", "No fog lock", None if fog is None else not fog,
                        f"temp−dew spread {f1(spread, '°F')}, inversion {f1(inv, '°F')}", required=False))
        s1.append(check("eddy", "standby", "No eddy", not eddy_on if eddy_src else None,
                        f"{eddy_src or 'no station'}: {f1(e.get('speed_kt'))} kt @ {e.get('direction_deg', '—')}°", required=False))

    # ---------------- Stage 2: go
    thr = C.GRADIENT_MIN_MB[season]
    rng = C.wind_dir(season)
    s2 = [
        check("gradient", "go", "SFO−SAC gradient", None if grad is None else grad >= thr, f"{f1(grad)} mb (≥{thr})"),
        check("wind", "go", "Beach wind", None if spd is None else spd >= C.WIND_MIN_KT, f"{f1(spd)} kt (≥{C.WIND_MIN_KT})"),
        check("direction", "go", "Wind direction", None if wdir is None else in_sector(wdir, rng),
              f"{wdir if wdir is not None else '—'}° ({rng[0]}–{rng[1]}°)"),
    ]
    if season == "winter":
        s2.append(check("gusts", "go", "Gust spread (winter)", None if gust_spread is None else gust_spread <= C.WINTER_GUST_SPREAD_KT,
                        f"{f1(gust_spread)} kt (≤{C.WINTER_GUST_SPREAD_KT})", required=False))
    if season == "summer":
        heat = None if sac_temp is None or coast_t is None else (
            sac_temp >= C.SUMMER_SAC_MIN_F and sac_temp - coast_t >= C.SUMMER_HEAT_SPREAD_F)
        s2.append(check("inland_heat", "go", "Inland heat engine", heat,
                        f"SAC {f1(sac_temp, '°F')} (≥{C.SUMMER_SAC_MIN_F:.0f}), SAC−coast {f1(None if heat is None else sac_temp - coast_t, '°F')} (≥{C.SUMMER_HEAT_SPREAD_F:.0f})",
                        required=False))
    s2.append(check("eddy", "go", "No eddy", not eddy_on if eddy_src else None,
                    f"{eddy_src or 'no station'}: {f1(e.get('speed_kt'))} kt @ {e.get('direction_deg', '—')}°", required=False))

    standby_met = all(c["passes"] for c in s1) if standby_applies else None
    go_met = all(c["passes"] for c in s2)

    # ---------------- overall flag
    first_fail = next((c for c in s2 if not c["passes"]), None)
    if go_met:
        status, headline = "green", "Go time"
    elif standby_met:
        status, headline = "orange", "Standby: likely on later"
    elif eddy_on:
        status, headline = "red", "Eddy active"
    else:
        blocker = next((c for c in s1 if not c["passes"] and c["id"] in ("fog", "inversion", "storm")), None)
        status, headline = "red", (blocker or first_fail)["label"] + (" failed" if blocker else " not met")

    reasons = [f"{'✓' if c['passes'] else '✗'} {c['label']}: {c['detail']}" for c in s2 if c["ok"] is not None]

    return {
        "status": status,
        "headline": headline,
        "season": season,
        "phase": ("standby" if now_pt.hour in C.STAGE1_HOURS else
                  "go" if now_pt.hour in C.STAGE2_HOURS else "off-hours"),
        "standby_met": standby_met,
        "go_met": go_met,
        "checks": s1 + s2,
        "reasons": reasons,
        "gradient": {"sfo_mb": sfo, "sac_mb": sac, "delta_mb": grad, "threshold_mb": thr, "met": bool(grad is not None and grad >= thr),
                     "acv_mry_mb": grad_acv_mry, "observed_at": (nws.get("KSFO") or {}).get("observed_at")},
        "buoy": {"speed_kt": spd, "gust_kt": gust, "direction_deg": wdir, "trend_kt": buoy_trend(hist),
                 "threshold_kt": C.WIND_MIN_KT, "dir_range": list(rng),
                 "met": bool(spd is not None and spd >= C.WIND_MIN_KT and in_sector(wdir, rng)),
                 "observed_at": b.get("observed_at")},
        "inversion": {"coast_station": coast_id, "coast_temp_f": coast_t, "coast_dewpoint_f": coast_dew,
                      "mountain_station": ridge_id, "mountain_temp_f": ridge_t, "delta_f": inv,
                      "present": bool(inv is not None and inv > 0), "fog_spread_f": spread},
        "eddy": {"detected": eddy_on, "source": eddy_src,
                 "stations": [{"id": s, "direction_deg": (syn.get(s) or {}).get("direction_deg"),
                               "speed_kt": (syn.get(s) or {}).get("speed_kt"),
                               "southerly": in_sector((syn.get(s) or {}).get("direction_deg"), C.EDDY_DIR)
                                            and ((syn.get(s) or {}).get("speed_kt") or 0) >= C.EDDY_MIN_KT}
                              for s in C.EDDY_STATIONS]},
    }


def buoy_trend(hist):
    """Change in wind speed over ~1 h (NDBC skips rows, so match by timestamp, not index)."""
    if len(hist) < 2 or hist[0].get("speed_kt") is None:
        return None
    ts = lambda h: datetime.fromisoformat(h["observed_at"].replace("Z", "+00:00"))
    t0 = ts(hist[0])
    ago = min(hist[1:], key=lambda h: abs((t0 - ts(h)).total_seconds() - 3600))
    return round(hist[0]["speed_kt"] - ago["speed_kt"], 1)


def fetch_raw(now_pt):
    syn = S.synoptic_latest([C.COAST_STATION, C.RIDGE_STATION] + C.EDDY_STATIONS)
    return {
        "nws": {sid: S.nws_obs(sid) for sid in C.NWS_STATIONS},
        "buoy": S.ndbc_history(C.BUOY_ID),
        "synoptic": syn,
        "ridge_fallback": None if (syn.get(C.RIDGE_STATION) or {}).get("temp_f") is not None else S.ridge_fallback(),
        "forecast": F.fetch_forecast(now_pt.strftime("%Y-%m-%d")),
    }


def build_status(now=None, raw=None):
    """raw lets tests inject data instead of fetching."""
    now = now or datetime.now(timezone.utc)
    raw = raw if raw is not None else fetch_raw(now.astimezone(PT))
    out = evaluate(raw, now)
    nws = raw.get("nws") or {}
    missing = [s for s in ("KSFO", "KSAC") if not (nws.get(s) or {}).get("pressure_mb")]
    if not raw.get("buoy"):
        missing.append(f"Buoy {C.BUOY_ID}")
    if not raw.get("synoptic"):
        missing.append("Synoptic")
    return {"generated_at": S.iso(now), **out, "forecast": raw.get("forecast"), "missing_sources": missing}
