"""Cron entry point (GitHub Actions, every 15 min).

1. Builds status JSON → public/status.json (read by the web app / iOS app).
2. Sends the original 3-stage Telegram alerts, once each per day:
     Stage 1  Standby    8–11am, spring/summer, when standby rules pass
     Stage 2  Go time    11am–7pm, when go rules pass
     Stage 2b Downgrade  from 11:30am, if Stage 1 fired but Stage 2 hasn't
   State persists in public/state.json on the `status` branch (the old local file was wiped every run).
   Hours are real Pacific time incl. daylight saving (the old `utc - 8` was an hour off all season).
"""
import json
import os
from datetime import datetime, timezone

import requests

from waddell import config as C
from waddell.engine import PT, build_status

OUT_DIR = os.environ.get("OUT_DIR", "public")
STATUS_FILE = os.path.join(OUT_DIR, "status.json")
STATE_FILE = os.path.join(OUT_DIR, "state.json")


def load_state(today):
    try:
        with open(STATE_FILE) as f:
            s = json.load(f)
        if s.get("date") == today:
            return s
    except (OSError, ValueError):
        pass
    return {"date": today, "stage1_fired": False, "stage2_fired": False, "stage2b_fired": False}


def telegram(text):
    if not (C.TELEGRAM_BOT_TOKEN and C.TELEGRAM_CHAT_ID):
        print("Telegram not configured; would send:\n" + text)
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}/sendMessage",
                          json={"chat_id": C.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "Markdown"}, timeout=10)
        return r.status_code == 200
    except Exception as e:
        print(f"Telegram failed: {type(e).__name__}")
        return False


def alerts_due(s, state, now_pt):
    """Pure: which alert (if any) to send now. Returns (state_key, message) or None."""
    h, m = now_pt.hour, now_pt.minute
    g, b = s["gradient"], s["buoy"]
    if h in C.STAGE1_HOURS and s["standby_met"] and not state["stage1_fired"]:
        return "stage1_fired", (
            "🏎️ *Waddell Standby Alert (Stage 1)*\n"
            f"Pressure preload is locked (+{g['delta_mb']} mb) and buoy flow has clocked NW ({b['speed_kt']} kts).\n"
            "Inversion profile is solid. Pack your gear, likely Go Time later!")
    if h in C.STAGE2_HOURS and s["go_met"] and not state["stage2_fired"]:
        return "stage2_fired", (
            "🚨 *Waddell GO TIME! (Stage 2 Confirmed)*\n"
            f"*Wind*: {b['speed_kt']} kts @ {b['direction_deg']}° (gust {b['gust_kt']})\n"
            f"*SFO-SAC Gradient*: +{g['delta_mb']} mb\nLoad up and head out!")
    if ((h, m) >= C.STAGE2B_AT and h in C.STAGE2_HOURS and state["stage1_fired"]
            and not state["stage2_fired"] and not state["stage2b_fired"]):
        return "stage2b_fired", (
            "🟡 *Waddell Update (Stage 2b)*\n"
            f"Morning setup has stalled out ({s['headline']}). Hold off for now!")
    return None


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    now = datetime.now(timezone.utc)
    now_pt = now.astimezone(PT)
    s = build_status(now)
    with open(STATUS_FILE, "w") as f:
        json.dump(s, f, indent=2)
    print(f"[{s['season']} · {s['phase']}] {s['status'].upper()}: {s['headline']}")
    for c in s["checks"]:
        print(f"  {'✓' if c['passes'] else '✗'} {c['stage']:<7} {c['label']}: {c['detail']}")

    state = load_state(now_pt.strftime("%Y-%m-%d"))
    due = alerts_due(s, state, now_pt)
    if due and telegram(due[1]):
        state[due[0]] = True
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


if __name__ == "__main__":
    main()
