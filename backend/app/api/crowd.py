"""Read-only crowd-intelligence endpoints (Phase 6). Ingestion and builds are CLI operations (scripts/crowd.py): the API is GET-only."""
from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_crowd_ctx
from app.crowd import predict
from app.crowd.config import CATEGORY_LABELS, DEFAULT_CROWD_CONFIG, LOAD_CONVENTION, bucket_label, time_bucket
from app.crowd.journey import CrowdContext
from app.crowd.profiles import explain_profile
from app.crowd.status import availability
from app.errors import AppError

router = APIRouter(tags=["crowd"])


@router.get("/crowd/status", summary="What passenger data exists and what can honestly be computed from it")
def crowd_status(ctx: Annotated[CrowdContext, Depends(get_crowd_ctx)]) -> dict:
    return availability(ctx.conn)


@router.get("/crowd/config", summary="Provisional crowd classification thresholds and definitions")
def crowd_config() -> dict:
    c = DEFAULT_CROWD_CONFIG
    return {"load_convention": LOAD_CONVENTION, "thresholds_pct": {"low": [0, c.low_max_pct], "moderate": [c.low_max_pct, c.moderate_max_pct],
                                                                   "high": [c.moderate_max_pct, c.high_max_pct], "very_high": [c.high_max_pct, None]},
            "labels": CATEGORY_LABELS, "bucket_minutes": c.bucket_minutes, "min_samples_valid": c.min_samples_valid,
            "stale_after_days": c.stale_after_days,
            "notes": "Thresholds are provisional product settings, not official transport standards. Occupancy is load relative to vehicle capacity; it does not measure personal space or seat availability."}


@router.get("/crowd/profile", summary="Historical profile of one directed segment for a weekday and time")
def crowd_profile(ctx: Annotated[CrowdContext, Depends(get_crowd_ctx)], route_id: str, from_stop_id: str, to_stop_id: str,
                  service_date: Annotated[date, Query(description="YYYY-MM-DD: only its weekday is used")],
                  time: Annotated[str, Query(pattern=r"^\d{1,2}:\d{2}(:\d{2})?$", description="scheduled departure from from_stop, HH:MM[:SS] (may exceed 24:00)")]) -> dict:
    if ctx.conn is None or not ctx.state()["has_profiles"]:
        return {"kind": "unavailable", "reason": "ETM passenger data not connected." if ctx.conn is None else "No validated passenger observations exist."}
    parts = [int(x) for x in time.split(":")]
    secs = parts[0] * 3600 + parts[1] * 60 + (parts[2] if len(parts) > 2 else 0)
    cfg = ctx.cfg
    b = time_bucket(secs, cfg.bucket_minutes)
    q = ",".join("?" * len(ctx.origins()))
    row = ctx.conn.execute(f"SELECT * FROM profiles WHERE route_id=? AND from_stop_id=? AND to_stop_id=? AND day_of_week=? AND bucket=? AND bucket_minutes=? AND data_origin IN ({q}) "
                           "ORDER BY data_origin='real' DESC LIMIT 1", (route_id, from_stop_id, to_stop_id, service_date.weekday(), b, cfg.bucket_minutes, *ctx.origins())).fetchone()
    if row is None:
        return {"kind": "unavailable", "profile_status": "none", "reason": "No validated passenger observations for this directed segment, weekday and time.",
                "time_bucket": bucket_label(b, cfg.bucket_minutes)}
    p = dict(row)
    p["explanation"] = explain_profile(p)
    p["time_bucket"] = bucket_label(b, cfg.bucket_minutes)
    p["kind"] = "historical" if p["status"] != "insufficient" else "unavailable"
    p["prediction"] = predict.predict_from_profile(p, ctx.state()["evaluation"], cfg)
    return p


@router.get("/crowd/evaluation", summary="Latest chronological evaluation of the prediction baseline")
def crowd_evaluation(ctx: Annotated[CrowdContext, Depends(get_crowd_ctx)]) -> dict:
    if ctx.conn is None:
        raise AppError(404, "crowd_store_absent", "No crowd store exists, so there is no evaluation.")
    ev = predict.latest_evaluation(ctx.conn, "real")
    if ev is None:
        return {"status": "unavailable", "reason": "No evaluation has been run: no real passenger observations."}
    return ev
