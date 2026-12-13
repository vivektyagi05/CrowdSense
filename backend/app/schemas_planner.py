"""Pydantic response models of the journey planner (Phase 5). Strict: every field is documented and comes from the
timetable or from a documented calculation (see docs/phase5/JOURNEY_ENGINE.md)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class StopRef(BaseModel):
    stop_id: str
    stop_name: str
    stop_lat: float
    stop_lon: float


class RouteRef(BaseModel):
    route_id: str
    route_short_name: str | None = None
    route_long_name: str | None = None
    display_name: str = Field(description="short name, else long name, else route_id")


class Geometry(BaseModel):
    status: Literal["ok", "no_shape", "unreliable_projection", "not_requested", "not_applicable"]
    reason: str | None = None
    coordinates: list[list[float]] = Field(default_factory=list, description="[lon, lat] pairs of the real GTFS shape; empty unless status=ok")
    data_basis: str | None = None
    point_count_returned: int | None = None
    tolerance_m: float | None = None
    length_m: float | None = None


class CallStop(BaseModel):
    stop_id: str
    stop_name: str
    stop_lat: float
    stop_lon: float
    stop_sequence: int
    arrival: str = Field(description="local ISO datetime, scheduled")
    departure: str
    role: Literal["board", "intermediate", "alight"]


CrowdKind = Literal["observed", "reconstructed", "historical", "predicted", "unavailable"]


class SegmentCrowd(BaseModel):
    """Crowd information for ONE directed segment (stop A -> stop B) of ONE bus leg. Never a route-wide value."""
    from_stop_id: str
    to_stop_id: str
    from_sequence: int
    to_sequence: int
    kind: CrowdKind
    profile_status: Literal["valid", "stale", "insufficient", "none"] | None = None
    category: Literal["low", "moderate", "high", "very_high"] | None = None
    category_label: str | None = None
    median_load: float | None = None
    occupancy_pct: float | None = Field(default=None, description="median occupancy; only when vehicle capacity was known for the observations")
    sample_count: int | None = None
    service_days: int | None = None
    newest_service_date: str | None = None
    day_of_week: int | None = None
    time_bucket: str | None = None
    explanation: str | None = None
    reason: str | None = Field(default=None, description="why crowd information is unavailable, when it is")
    data_origin: Literal["real", "synthetic_test"] | None = None
    geometry: Geometry | None = Field(default=None, description="Journey detail only: the real GTFS shape between THIS pair of stops (same projection as the leg geometry); only for segments with crowd information")


class LegCrowd(BaseModel):
    status: Literal["available", "partial", "unavailable"]
    segments_total: int | None = None
    segments_available: int | None = None
    highest_category: Literal["low", "moderate", "high", "very_high"] | None = None
    highest_category_label: str | None = None
    kinds: list[CrowdKind] = Field(default_factory=list)
    synthetic: bool = Field(default=False, description="true when ANY contributing profile is SYNTHETIC test data (only possible when CROWD_ALLOW_SYNTHETIC=true)")
    reason: str | None = None
    segments: list[SegmentCrowd] | None = Field(default=None, description="Journey detail only: one entry per consecutive stop pair, in travel order")


class JourneyCrowd(BaseModel):
    """``status`` keeps the Phase 5 vocabulary: NOT_AVAILABLE | PARTIAL | AVAILABLE."""
    status: Literal["NOT_AVAILABLE", "PARTIAL", "AVAILABLE"] = "NOT_AVAILABLE"
    label: str = "Historical crowd data unavailable."
    segments_total: int | None = None
    segments_available: int | None = None
    highest_category: Literal["low", "moderate", "high", "very_high"] | None = None
    highest_category_label: str | None = None
    kinds: list[CrowdKind] = Field(default_factory=list)
    synthetic: bool = False
    reason: str | None = None


class Leg(BaseModel):
    type: Literal["bus", "transfer"]
    # bus
    route: RouteRef | None = None
    trip_id: str | None = None
    board: StopRef | None = None
    alight: StopRef | None = None
    board_sequence: int | None = None
    alight_sequence: int | None = None
    intermediate_stop_count: int | None = None
    in_vehicle_s: int | None = None
    stops: list[CallStop] | None = Field(default=None, description="Journey detail only: ordered calls from boarding to alighting")
    geometry: Geometry | None = None
    crowd: LegCrowd | None = None
    # shared timing
    departure: str | None = None
    arrival: str | None = None
    duration_s: int | None = None
    # transfer
    kind: Literal["same_stop", "walk"] | None = None
    from_stop: StopRef | None = None
    to_stop: StopRef | None = None
    straight_line_m: float | None = None
    walking_distance_m: int | None = None
    walking_duration_s: int | None = None
    wait_duration_s: int | None = None
    slack_s: int | None = None
    distance_basis: str | None = None


class Metrics(BaseModel):
    duration_s: int = Field(description="first departure to final arrival")
    in_vehicle_s: int
    waiting_s: int = Field(description="time standing at transfer stops (connection minus walking)")
    walking_m: int = Field(description="estimated walking distance between transfer stops (not including walking to the first stop)")
    walking_s: int
    transfers: int
    route_count: int
    leg_count: int
    wait_before_departure_s: int = Field(description="requested time to first departure")


class Journey(BaseModel):
    id: str
    service_date: str
    departure: str
    arrival: str
    origin: StopRef
    destination: StopRef
    metrics: Metrics
    legs: list[Leg]
    labels: list[str] = Field(default_factory=list, description="strategies for which this is the best journey of the compared set")
    ranks: dict[str, int] = Field(default_factory=dict, description="1-based position in each strategy's ordering of the compared set")
    warnings: list[str] = Field(default_factory=list)
    valid: bool = True
    schedule_basis: str
    realtime: bool = False
    geometry_status: Literal["ok", "partial", "unavailable", "not_requested"] | None = None
    crowd: JourneyCrowd = Field(default_factory=JourneyCrowd)


class JourneyDetail(Journey):
    checks: list[str] = Field(default_factory=list, description="the validations this journey passed when it was re-read from the timetable")


class SearchQuery(BaseModel):
    origin_stop_id: str
    destination_stop_id: str
    departure: str
    mode: Literal["depart_at"] = "depart_at"
    max_transfers: int
    max_results: int
    window_minutes: int
    service_dates_checked: list[str]


class SearchMeta(BaseModel):
    compared_count: int = Field(description="non-dominated journeys found in the window; the strategies rank these")
    returned_count: int
    direct_count: int
    transfer_count: int
    truncated: bool = Field(description="a safety cap was hit: the compared set may be incomplete")
    schedule_basis: str
    realtime: bool = False
    crowd: Literal["NOT_AVAILABLE", "PARTIAL", "AVAILABLE"] = "NOT_AVAILABLE"
    elapsed_ms: int | None = None


class PlanResponse(BaseModel):
    status: Literal["ok", "no_journeys", "no_service"]
    message: str | None = None
    query: SearchQuery
    origin: StopRef
    destination: StopRef
    journeys: list[Journey]
    rankings: dict[str, list[str]]
    best: dict[str, str]
    meta: SearchMeta
    notices: list[str]


class PlannerConfigResponse(BaseModel):
    supported_modes: list[str]
    unsupported_modes: dict[str, str]
    max_transfers: int
    defaults: dict[str, int]
    limits: dict[str, int]
    transfer_model: dict[str, float | int]
    ranking_strategies: dict[str, str]
    schedule: dict[str, object]
