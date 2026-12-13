"""Transfer feasibility: the ONE place that decides whether leg A -> leg B is a connection a passenger can make.

Used by the search (to accept candidates) and by journey-detail validation (to re-check a journey from its id), so
the two can never disagree."""
from __future__ import annotations

from app.routing.config import RoutingConfig
from app.routing.model import BusLeg, Transfer
from app.routing.stop_index import StopIndex


def walking_estimate(straight_line_m: float, cfg: RoutingConfig) -> tuple[int, int]:
    """(walking metres, walking seconds) estimated from the straight-line gap. 0 for the same stop."""
    metres = round(straight_line_m * cfg.walk_circuity_factor)
    return metres, round(metres / cfg.walking_speed_mps)


def required_buffer_s(kind: str, cfg: RoutingConfig) -> int:
    return cfg.min_transfer_time_s if kind == "same_stop" else cfg.walk_boarding_buffer_s


def evaluate_transfer(a: BusLeg, b: BusLeg, stops: StopIndex, cfg: RoutingConfig) -> tuple[Transfer | None, str | None]:
    """Return ``(transfer, None)`` when feasible, else ``(None, reason_code)``.

    Rules, in order: the two legs are different trips on different routes (staying on the same line is not a
    transfer); the stops are the same stop_id or lie within the walking limit; the passenger has time to alight,
    walk and board (``connection >= walking + buffer``) without waiting longer than the cap."""
    if a.trip_id == b.trip_id:
        return None, "same_trip"
    if a.route_id == b.route_id:
        return None, "same_route"
    if a.alight_stop_id not in stops.coords or b.board_stop_id not in stops.coords:
        return None, "unknown_stop"
    if a.alight_stop_id == b.board_stop_id:
        kind, straight = "same_stop", 0.0
    else:
        kind, straight = "walk", stops.distance_m(a.alight_stop_id, b.board_stop_id)
        if straight > cfg.max_straight_line_m:
            return None, "walk_too_far"
    walk_m, walk_s = walking_estimate(straight, cfg)
    if kind == "walk" and walk_m > cfg.max_transfer_walk_m:
        return None, "walk_too_far"
    connection = b.dep_s - a.arr_s
    buffer = required_buffer_s(kind, cfg)
    if connection < walk_s + buffer:
        return None, "insufficient_transfer_time"
    wait = connection - walk_s
    if wait > cfg.max_transfer_wait_s:
        return None, "wait_too_long"
    return Transfer(kind=kind, from_stop_id=a.alight_stop_id, to_stop_id=b.board_stop_id, straight_line_m=round(straight, 1),
                    walking_m=walk_m, walking_s=walk_s, connection_s=connection, wait_s=wait, slack_s=wait - buffer), None
