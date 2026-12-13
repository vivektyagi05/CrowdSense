"""Journey search + journey detail: the public face of the engine (no HTTP concepts except ``AppError``)."""
from __future__ import annotations

import sqlite3
import time
from datetime import date, datetime, timedelta

from app.errors import AppError
from app.gtfs.calendar import get_active_service_ids
from app.routing import candidates as cand
from app.routing.config import DEFAULT_CONFIG, RoutingConfig, SCHEDULE_BASIS, STRATEGIES
from app.routing.journey_id import decode_journey_id, encode_journey_id
from app.routing.model import BusLeg, Journey
from app.routing.present import RouteLookup, present_journeys, stop_ref
from app.routing.ranking import dedupe, rank_all, remove_dominated, select
from app.routing.stop_index import StopIndex, get_stop_index
from app.routing.timeutil import DAY_S, to_datetime, to_seconds
from app.routing.transfer import evaluate_transfer
from app.schemas_planner import PlanResponse, PlannerConfigResponse, SearchMeta, SearchQuery

NOTICES = [
    "Times are from the static GTFS timetable. They are scheduled times, not live arrivals or predictions.",
    "Walking between transfer stops is estimated from stop coordinates (no footpath network is published).",
    "Crowd levels are not available: no passenger-load data is connected.",
]
CROWD_NOTICE_OK = "Crowd information is HISTORICAL (aggregated past passenger observations for the same directed segment, weekday and time), not a live count."


def _notices(crowd_ctx, journeys) -> list[str]:
    """Phase 6: the 'no crowd data' notice is only truthful while no journey carries crowd information."""
    base = [n for n in NOTICES if not n.startswith("Crowd levels are not available")]
    if any(j.crowd.status != "NOT_AVAILABLE" for j in journeys):
        return base + [CROWD_NOTICE_OK]
    return base + [NOTICES[-1]]


def parse_departure(value: str) -> datetime:
    try:
        requested = datetime.fromisoformat(value.strip())
    except ValueError:
        raise AppError(400, "invalid_departure", "Use ISO local datetime, e.g. 2026-11-09T08:00:00") from None
    if requested.tzinfo is not None:
        raise AppError(400, "invalid_departure", "Use ISO local datetime without a UTC offset, e.g. 2026-11-09T08:00:00")
    return requested.replace(microsecond=0)


def _active(conn: sqlite3.Connection, d: date) -> list[str]:
    return sorted(get_active_service_ids(conn, d))


def search_journeys(conn: sqlite3.Connection, origin_id: str, destination_id: str, departure: str, *, max_transfers: int = 1,
                    max_results: int | None = None, window_minutes: int | None = None,
                    cfg: RoutingConfig = DEFAULT_CONFIG, crowd=None) -> PlanResponse:
    started = time.perf_counter()
    requested = parse_departure(departure)
    origin_id, destination_id = origin_id.strip(), destination_id.strip()
    max_results = cfg.default_max_results if max_results is None else max_results
    window_minutes = cfg.default_window_minutes if window_minutes is None else window_minutes
    if not 0 <= max_transfers <= cfg.max_transfers:
        raise AppError(422, "unsupported_max_transfers", f"max_transfers must be 0..{cfg.max_transfers}: only direct and one-transfer journeys are searched.")
    if not 1 <= max_results <= cfg.max_results_cap:
        raise AppError(422, "validation_error", f"max_results must be 1..{cfg.max_results_cap}.")
    if not 5 <= window_minutes <= cfg.max_window_minutes:
        raise AppError(422, "validation_error", f"window_minutes must be 5..{cfg.max_window_minutes}.")
    if origin_id == destination_id:
        raise AppError(400, "same_stop", "origin_stop_id and destination_stop_id must be different stops.")
    stops = get_stop_index(conn, cfg.neighbour_cell_deg)
    for param, sid in (("origin_stop_id", origin_id), ("destination_stop_id", destination_id)):
        if stops.get(sid) is None:
            known = conn.execute("SELECT 1 FROM stops WHERE stop_id = ?", (sid,)).fetchone()
            if not known:
                raise AppError(404, "stop_not_found", f"Unknown {param}: {sid!r}. Select a stop from /api/v1/stops.")
            raise AppError(422, "stop_without_location", f"Stop {sid!r} has no coordinates, so it cannot be routed.")

    stats = cand.SearchStats()
    today = requested.date()
    t_req = requested.hour * 3600 + requested.minute * 60 + requested.second
    found: list[Journey] = []
    dates_checked: list[str] = []
    any_service = False
    # GTFS service-day semantics: a trip of service day D-1 may still be running after midnight (times >= 24:00:00).
    for service_date in (today - timedelta(days=1), today):
        services = _active(conn, service_date)
        dates_checked.append(service_date.isoformat())
        if not services:
            continue
        any_service = True
        base = t_req + DAY_S * (today - service_date).days     # requested moment in this service day's seconds
        segs = cand.first_leg_segments(conn, origin_id, services, base, base + window_minutes * 60, cfg, stats)
        found += cand.direct_journeys(segs, destination_id, service_date, base, cfg, stats)
        if max_transfers >= 1 and segs:
            xs = {c[1] for s in segs if s["a_dep"] >= base for c in _until(s["calls"], destination_id)}
            near = set(xs)
            for x in xs:
                near.update(o for o, _ in stops.within(x, cfg.max_straight_line_m))
            near.discard(destination_id)
            entries = cand.last_leg_entries(conn, destination_id, services, near, base,
                                            base + window_minutes * 60 + cfg.max_journey_duration_s, cfg, stats)
            found += cand.transfer_journeys(segs, destination_id, entries, service_date, base, stops, cfg, stats)

    origin_ref, dest_ref = stop_ref(stops, origin_id), stop_ref(stops, destination_id)
    query = SearchQuery(origin_stop_id=origin_id, destination_stop_id=destination_id, departure=requested.isoformat(),
                        max_transfers=max_transfers, max_results=max_results, window_minutes=window_minutes,
                        service_dates_checked=dates_checked)

    def empty(status: str, message: str) -> PlanResponse:
        return PlanResponse(status=status, message=message, query=query, origin=origin_ref, destination=dest_ref, journeys=[],
                            rankings={s: [] for s in STRATEGIES}, best={}, notices=NOTICES,
                            meta=SearchMeta(compared_count=0, returned_count=0, direct_count=0, transfer_count=0, truncated=stats.truncated,
                                            schedule_basis=SCHEDULE_BASIS, elapsed_ms=_ms(started)))

    if not any_service:
        return empty("no_service", "The timetable has no active service on this date.")
    compared = remove_dominated(dedupe(found))
    if not compared:
        where = "direct bus" if max_transfers == 0 else "direct bus or one-transfer connection"
        return empty("no_journeys", f"No scheduled journey was found: there is no {where} between these stops leaving within {window_minutes} minutes of the requested time.")
    rankings = rank_all(compared, cfg)
    chosen = select(compared, rankings, max_results, cfg)
    ids = {j.key: encode_journey_id(j) for j in chosen}
    ranks = {s: {j.key: i + 1 for i, j in enumerate(rankings[s])} for s in STRATEGIES}
    best = {s: ids[rankings[s][0].key] for s in STRATEGIES if rankings[s][0].key in ids}
    out = present_journeys(conn, chosen, ids, stops, cfg, requested_s=t_req, requested_date=today,
                           labels={j.key: [s for s in STRATEGIES if rankings[s][0].key == j.key] for j in chosen},
                           ranks={j.key: {s: ranks[s][j.key] for s in STRATEGIES} for j in chosen})
    if crowd is not None:
        from app.crowd.journey import attach
        attach(crowd, conn, out, detail=False)
    crowd_summary = "NOT_AVAILABLE" if not any(j.crowd.status != "NOT_AVAILABLE" for j in out) else \
        "AVAILABLE" if all(j.crowd.status == "AVAILABLE" for j in out) else "PARTIAL"
    return PlanResponse(
        status="ok", query=query, origin=origin_ref, destination=dest_ref, journeys=out,
        rankings={s: [ids[j.key] for j in rankings[s] if j.key in ids] for s in STRATEGIES}, best=best, notices=_notices(crowd, out),
        meta=SearchMeta(compared_count=len(compared), returned_count=len(out), direct_count=sum(1 for j in compared if j.transfer_count == 0),
                        transfer_count=sum(1 for j in compared if j.transfer_count > 0), truncated=stats.truncated,
                        schedule_basis=SCHEDULE_BASIS, crowd=crowd_summary, elapsed_ms=_ms(started)))


def _until(calls: list[tuple], destination: str):
    for c in calls:
        if c[1] == destination:
            return
        yield c


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


# --- journey detail -----------------------------------------------------------------------------------------------

def load_journey(conn: sqlite3.Connection, journey_id: str, stops: StopIndex, cfg: RoutingConfig) -> Journey:
    """Rebuild a journey from its id AND re-validate it against the timetable. Raises ``AppError`` when it cannot be
    reproduced (unknown trip, calls not in order, trip not running that day, infeasible transfer)."""
    service_date, parts = decode_journey_id(journey_id)
    legs: list[BusLeg] = []
    for trip_id, b_seq, a_seq in parts:
        trip = conn.execute("SELECT route_id, service_id FROM trips WHERE trip_id = ?", (trip_id,)).fetchone()
        if trip is None:
            raise AppError(404, "journey_not_found", "A trip in this journey no longer exists in the timetable.")
        if trip["service_id"] not in get_active_service_ids(conn, service_date):
            raise AppError(422, "journey_not_operating", "This trip does not run on the journey's service date.")
        rows = conn.execute("SELECT stop_sequence, stop_id, arrival_time, departure_time, pickup_type, drop_off_type FROM stop_times "
                            "WHERE trip_id = ? AND stop_sequence IN (?, ?)", (trip_id, b_seq, a_seq)).fetchall()
        by_seq = {r["stop_sequence"]: r for r in rows}
        if b_seq not in by_seq or a_seq not in by_seq:
            raise AppError(404, "journey_not_found", "The boarding or alighting call of this journey is not in the timetable.")
        b, a = by_seq[b_seq], by_seq[a_seq]
        dep = to_seconds(b["departure_time"] or b["arrival_time"])
        arr = to_seconds(a["arrival_time"] or a["departure_time"])
        if b["pickup_type"] == 1 or a["drop_off_type"] == 1:
            raise AppError(422, "journey_invalid", "Boarding or alighting is not allowed at one of the stops of this journey.")
        if dep is None or arr is None or arr < dep or b["stop_id"] == a["stop_id"] or b_seq >= a_seq:
            raise AppError(422, "journey_invalid", "The stops of this journey are not in a valid order on the trip.")
        if conn.execute("SELECT 1 FROM stop_times WHERE trip_id = ? AND stop_sequence > ? AND stop_sequence < ? AND stop_id IN (?, ?) LIMIT 1",
                        (trip_id, b_seq, a_seq, b["stop_id"], a["stop_id"])).fetchone():
            raise AppError(422, "journey_invalid", "This leg would pass through its own boarding or alighting stop; it is not a valid ride.")
        legs.append(BusLeg(trip_id, trip["route_id"], b["stop_id"], a["stop_id"], b_seq, a_seq, dep, arr))
    transfers = []
    for first, second in zip(legs, legs[1:]):
        transfer, reason = evaluate_transfer(first, second, stops, cfg)
        if transfer is None:
            raise AppError(422, "journey_invalid", f"The transfer in this journey is not feasible ({reason}).")
        transfers.append(transfer)
    return Journey(service_date, tuple(legs), tuple(transfers))


def journey_detail(conn: sqlite3.Connection, journey_id: str, *, include_geometry: bool = True, tolerance_m: float | None = None,
                   cfg: RoutingConfig = DEFAULT_CONFIG, crowd=None):
    from app.routing.detail import build_detail
    stops = get_stop_index(conn, cfg.neighbour_cell_deg)
    journey = load_journey(conn, journey_id, stops, cfg)
    out = build_detail(conn, journey, journey_id, stops, cfg, include_geometry=include_geometry, tolerance_m=tolerance_m)
    if crowd is not None:
        from app.crowd.journey import attach
        attach(crowd, conn, [out], detail=True, with_geometry=include_geometry, tolerance_m=tolerance_m)
    return out


def planner_config(cfg: RoutingConfig = DEFAULT_CONFIG) -> PlannerConfigResponse:
    return PlannerConfigResponse(
        supported_modes=["depart_at"],
        unsupported_modes={"arrive_by": "Not implemented: it needs a reverse search that is not part of Phase 5."},
        max_transfers=cfg.max_transfers,
        defaults={"max_transfers": cfg.max_transfers, "max_results": cfg.default_max_results, "window_minutes": cfg.default_window_minutes},
        limits={"max_results": cfg.max_results_cap, "max_window_minutes": cfg.max_window_minutes,
                "max_journey_duration_s": cfg.max_journey_duration_s},
        transfer_model={"walk_circuity_factor": cfg.walk_circuity_factor, "walking_speed_mps": cfg.walking_speed_mps,
                        "max_transfer_walk_m": cfg.max_transfer_walk_m, "min_transfer_time_s": cfg.min_transfer_time_s,
                        "walk_boarding_buffer_s": cfg.walk_boarding_buffer_s, "max_transfer_wait_s": cfg.max_transfer_wait_s,
                        "tight_transfer_slack_s": cfg.tight_transfer_slack_s},
        ranking_strategies={
            "fastest": "Shortest time from first departure to final arrival.",
            "earliest_arrival": "Earliest scheduled arrival at the destination.",
            "fewest_transfers": "Fewest transfers, then shortest.",
            "least_walking": "Least estimated walking between transfer stops, then shortest.",
            "balanced": f"Duration + {cfg.balanced_transfer_penalty_s // 60} min per transfer + extra weight on walking time.",
        },
        schedule={"basis": SCHEDULE_BASIS, "realtime": False, "service_day_semantics": "GTFS service days; times past 24:00:00 belong to the day the trip started"},
    )
