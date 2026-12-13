"""Journey planner endpoints (Phase 5). The legacy ``GET /journeys`` (direct departures) is unchanged."""
from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_crowd_ctx, get_db_v2
from app.errors import AppError
from app.routing import service
from app.routing.config import DEFAULT_CONFIG
from app.schemas_planner import JourneyDetail, PlanResponse, PlannerConfigResponse

router = APIRouter(tags=["journey-planner"])


@router.get("/journeys/plan/config", response_model=PlannerConfigResponse, summary="Journey planner limits, defaults and transfer model")
def planner_config() -> PlannerConfigResponse:
    return service.planner_config()


@router.get("/journeys/plan", response_model=PlanResponse, response_model_exclude_none=True,
            summary="Scheduled direct and one-transfer bus journeys between two stops, with ranked alternatives")
def plan(
    conn: Annotated[sqlite3.Connection, Depends(get_db_v2)],
    crowd: Annotated[object, Depends(get_crowd_ctx)],
    origin_stop_id: Annotated[str, Query(min_length=1, max_length=255)],
    destination_stop_id: Annotated[str, Query(min_length=1, max_length=255)],
    departure: Annotated[str, Query(min_length=1, max_length=64, description="Local ISO datetime, e.g. 2026-11-09T08:00:00")],
    mode: Annotated[Literal["depart_at", "arrive_by"], Query()] = "depart_at",
    max_transfers: Annotated[int, Query(ge=0, le=5)] = DEFAULT_CONFIG.max_transfers,
    max_results: Annotated[int, Query(ge=1, le=DEFAULT_CONFIG.max_results_cap)] = DEFAULT_CONFIG.default_max_results,
    window_minutes: Annotated[int, Query(ge=5, le=DEFAULT_CONFIG.max_window_minutes)] = DEFAULT_CONFIG.default_window_minutes,
) -> PlanResponse:
    if mode == "arrive_by":
        raise AppError(422, "unsupported_mode", "arrive_by is not supported; use mode=depart_at.")
    return service.search_journeys(conn, origin_stop_id, destination_stop_id, departure, max_transfers=max_transfers,
                                   max_results=max_results, window_minutes=window_minutes, crowd=crowd)


@router.get("/journeys/plan/{journey_id}", response_model=JourneyDetail, response_model_exclude_none=True,
            summary="One planned journey, re-validated against the timetable, with ordered stops and route geometry")
def plan_detail(
    conn: Annotated[sqlite3.Connection, Depends(get_db_v2)],
    crowd: Annotated[object, Depends(get_crowd_ctx)],
    journey_id: str,
    geometry: Annotated[bool, Query(description="Include real GTFS route geometry for every bus leg")] = True,
    tolerance_m: Annotated[float | None, Query(ge=1, le=50, description="Geometry simplification tolerance in metres")] = None,
) -> JourneyDetail:
    return service.journey_detail(conn, journey_id, include_geometry=geometry, tolerance_m=tolerance_m, crowd=crowd)
