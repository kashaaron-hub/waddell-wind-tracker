"""Optional: FastAPI host (Render / Fly.io) if you outgrow the GitHub-published JSON.

    uvicorn api:app --host 0.0.0.0 --port $PORT

Caches for 5 minutes so app refreshes don't hammer NWS/NDBC/Synoptic.
"""
import time

from fastapi import FastAPI

from waddell.engine import build_status

app = FastAPI(title="Waddell Wind")
_cache = {"at": 0.0, "data": None}
TTL = 300


@app.get("/status")
def status():
    if _cache["data"] is None or time.time() - _cache["at"] > TTL:
        _cache.update(at=time.time(), data=build_status())
    return _cache["data"]


@app.get("/health")
def health():
    return {"ok": True}
