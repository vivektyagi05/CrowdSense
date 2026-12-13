"""Journey candidate generation over ``stop_times`` (SQL does the heavy lifting, Python only assembles).

For ONE service date and a window of first-bus departures it runs at most two queries:

* **first-leg query** - every call at the origin inside the window and the calls that follow it on the same trip.
  Direct journeys are read straight from it; its downstream stops are the transfer candidates.
* **last-leg query** - (only when a transfer is allowed) every trip that reaches the destination and the calls that
  precede it, restricted to stops near a transfer candidate.

Trip-level semantics (the *actual* stop sequence of each trip is authoritative, route ids are never matched):

* a trip that calls at the origin more than once yields one segment per call, each ending at the NEXT call at the
  origin - so a loop route is never ridden back through the origin and no reverse-direction journey is invented;
* the destination is the FIRST call at it after boarding (a loop is not ridden past its destination);
* ``pickup_type=1`` (no boarding) and ``drop_off_type=1`` (no alighting) calls are never used.
"""
from __future__ import annotations

import bisect
import sqlite3
from dataclasses import dataclass
from datetime import date

from app.routing.config import RoutingConfig
from app.routing.model import BusLeg, Journey
from app.routing.stop_index import StopIndex
from app.routing.timeutil import to_gtfs, to_seconds
from app.routing.transfer import evaluate_transfer


@dataclass
class SearchStats:
    first_leg_rows: int = 0
    last_leg_rows: int = 0
    direct: int = 0
    transfer_candidates: int = 0
    truncated: bool = False


def _marks(n: int) -> str:
    return ",".join("?" for _ in range(n))


def first_leg_segments(conn: sqlite3.Connection, origin: str, services: list[str], lo_s: int, hi_s: int,
                       cfg: RoutingConfig, stats: SearchStats) -> list[dict]:
    """Segments: ``{trip_id, route_id, a_seq, a_dep, calls: [(seq, stop_id, arr_s, dep_s, drop_off_type)]}`` ordered by
    departure then trip id. ``calls`` are the calls AFTER the boarding call up to (excluding) the next call at the origin."""
    sql = (
        "SELECT a.trip_id, t.route_id, a.stop_sequence, a.departure_time, a.pickup_type, "
        "b.stop_sequence, b.stop_id, b.arrival_time, b.departure_time, b.drop_off_type "
        "FROM stop_times a JOIN trips t ON t.trip_id = a.trip_id "
        "JOIN stop_times b ON b.trip_id = a.trip_id AND b.stop_sequence > a.stop_sequence "
        f"WHERE a.stop_id = ? AND a.departure_time >= ? AND a.departure_time <= ? AND t.service_id IN ({_marks(len(services))}) "
        "ORDER BY a.departure_time, a.trip_id, a.stop_sequence, b.stop_sequence LIMIT ?"
    )
    rows = conn.execute(sql, (origin, to_gtfs(lo_s), to_gtfs(hi_s), *services, cfg.max_first_leg_rows)).fetchall()
    stats.first_leg_rows += len(rows)
    if len(rows) >= cfg.max_first_leg_rows:
        stats.truncated = True
    segments: dict[tuple[str, int], dict] = {}
    closed: set[tuple[str, int]] = set()
    order: list[tuple[str, int]] = []
    for r in rows:
        key = (r[0], r[2])
        seg = segments.get(key)
        if seg is None:
            dep = to_seconds(r[3])
            if dep is None or r[4] == 1:          # no usable departure / boarding not allowed
                segments[key] = seg = {"skip": True}
            else:
                segments[key] = seg = {"trip_id": r[0], "route_id": r[1], "origin": origin, "a_seq": r[2], "a_dep": dep, "calls": []}
            order.append(key)
        if seg.get("skip") or key in closed:
            continue
        if r[6] == origin:                        # next visit to the origin ends this segment
            closed.add(key)
            continue
        arr, dep_b = to_seconds(r[7]), to_seconds(r[8])
        arr = arr if arr is not None else dep_b
        if arr is None:
            continue
        seg["calls"].append((r[5], r[6], arr, dep_b if dep_b is not None else arr, r[9]))
    return [segments[k] for k in order if not segments[k].get("skip")]


def direct_journeys(segments: list[dict], destination: str, service_date: date, requested_s: int,
                    cfg: RoutingConfig, stats: SearchStats) -> list[Journey]:
    out = []
    for seg in segments:
        if seg["a_dep"] < requested_s:
            continue
        for seq, stop_id, arr, _dep, drop in seg["calls"]:
            if stop_id != destination:
                continue
            if drop != 1 and arr >= seg["a_dep"] and arr - seg["a_dep"] <= cfg.max_journey_duration_s:
                out.append(Journey(service_date, (BusLeg(seg["trip_id"], seg["route_id"], seg["origin"], destination,
                                                         seg["a_seq"], seq, seg["a_dep"], arr),)))
            break                                  # first call at the destination only
    stats.direct += len(out)
    return out


def last_leg_entries(conn: sqlite3.Connection, destination: str, services: list[str], transfer_stops: set[str],
                     lo_s: int, hi_s: int, cfg: RoutingConfig, stats: SearchStats) -> dict[str, list[tuple]]:
    """``{transfer_stop_id: [(y_dep, d_arr, trip_id, route_id, y_seq, d_seq)] sorted by y_dep}``: a trip boards at
    ``transfer_stop`` and reaches the destination at ``d_arr``, with no other call at the destination in between."""
    if not transfer_stops:
        return {}
    import json
    sql = (
        "SELECT d.trip_id, t.route_id, d.stop_sequence, d.arrival_time, d.departure_time, d.drop_off_type, "
        "y.stop_sequence, y.stop_id, y.departure_time, y.pickup_type "
        "FROM stop_times d JOIN trips t ON t.trip_id = d.trip_id "
        "JOIN stop_times y ON y.trip_id = d.trip_id AND y.stop_sequence < d.stop_sequence "
        f"WHERE d.stop_id = ? AND d.departure_time >= ? AND d.departure_time <= ? AND t.service_id IN ({_marks(len(services))}) "
        "AND y.departure_time >= ? AND y.stop_id IN (SELECT value FROM json_each(?)) "
        "ORDER BY d.trip_id, d.stop_sequence, y.stop_sequence DESC LIMIT ?"
    )
    rows = conn.execute(sql, (destination, to_gtfs(lo_s), to_gtfs(hi_s), *services, to_gtfs(lo_s),
                              json.dumps(sorted(transfer_stops)), cfg.max_second_leg_rows)).fetchall()
    stats.last_leg_rows += len(rows)
    if len(rows) >= cfg.max_second_leg_rows:
        stats.truncated = True
    # earlier calls of the destination on the same trip bound how far back a boarding may be (no riding through it)
    d_calls: dict[str, list[int]] = {}
    for trip, d_seq in conn.execute(
            "SELECT d.trip_id, d.stop_sequence FROM stop_times d JOIN trips t ON t.trip_id = d.trip_id "
            f"WHERE d.stop_id = ? AND d.departure_time >= ? AND d.departure_time <= ? AND t.service_id IN ({_marks(len(services))})",
            (destination, to_gtfs(lo_s), to_gtfs(hi_s), *services)):
        d_calls.setdefault(trip, []).append(d_seq)
    entries: dict[str, list[tuple]] = {}
    seen: set[tuple] = set()
    seen_stop: set[tuple] = set()
    for r in rows:
        trip, route, d_seq, d_arr_raw, d_dep_raw, drop, y_seq, y_stop, y_dep_raw, pick = r
        if drop == 1 or pick == 1:
            continue
        prev = max((s for s in d_calls.get(trip, ()) if s < d_seq), default=-10**9)
        if y_seq <= prev:
            continue
        y_dep, d_arr = to_seconds(y_dep_raw), to_seconds(d_arr_raw) or to_seconds(d_dep_raw)
        if y_dep is None or d_arr is None or d_arr < y_dep:
            continue
        key = (trip, d_seq, y_seq)
        if key in seen:
            continue
        seen.add(key)
        if (trip, d_seq, y_stop) in seen_stop:
            continue                                # rows run nearest-first: board at the LAST call at a stop before d
        seen_stop.add((trip, d_seq, y_stop))
        entries.setdefault(y_stop, []).append((y_dep, d_arr, trip, route, y_seq, d_seq))
    for lst in entries.values():
        lst.sort()
    return entries


def transfer_journeys(segments: list[dict], destination: str, entries: dict[str, list[tuple]], service_date: date,
                      requested_s: int, stops: StopIndex, cfg: RoutingConfig, stats: SearchStats) -> list[Journey]:
    """Pair every first-leg segment with the best feasible last leg at each nearby transfer stop.

    For one (first trip, last trip) pair only the least-walking transfer point is kept, so a pair never appears
    twice; the last leg chosen at a transfer stop is the one that arrives soonest (ties: earliest departure, trip id)."""
    best: dict[tuple, tuple] = {}
    y_deps = {y: [e[0] for e in lst] for y, lst in entries.items()}
    for seg in segments:
        if seg["a_dep"] < requested_s:
            continue
        calls = seg["calls"]
        seen_x: set[str] = set()
        for (x_seq, x_stop, x_arr, _x_dep, x_drop) in calls:
            if x_stop == destination:
                break                               # the first bus already reaches the destination: direct journey
            if x_stop in seen_x:
                continue                            # alight at the FIRST call at a stop (a leg never repeats a stop)
            seen_x.add(x_stop)
            if x_drop == 1 or x_stop not in stops.coords:
                continue
            leg1 = BusLeg(seg["trip_id"], seg["route_id"], seg["origin"], x_stop, seg["a_seq"], x_seq, seg["a_dep"], x_arr)
            near = [(x_stop, 0.0)] + stops.within(x_stop, cfg.max_straight_line_m)
            for y_stop, _gap in near:
                lst = entries.get(y_stop)
                if not lst:
                    continue
                kind_buffer = cfg.min_transfer_time_s if y_stop == x_stop else cfg.walk_boarding_buffer_s
                earliest = x_arr + kind_buffer
                i = bisect.bisect_left(y_deps[y_stop], earliest)
                chosen = None
                for e in lst[i:]:
                    if e[1] - seg["a_dep"] > cfg.max_journey_duration_s:
                        continue
                    leg2 = BusLeg(e[2], e[3], y_stop, destination, e[4], e[5], e[0], e[1])
                    transfer, reason = evaluate_transfer(leg1, leg2, stops, cfg)
                    if transfer is None:
                        if reason == "wait_too_long":
                            break
                        continue
                    cand = (e[1], e[0], e[2])
                    if chosen is None or cand < chosen[0]:
                        chosen = (cand, leg2, transfer)
                if chosen is None:
                    continue
                _, leg2, transfer = chosen
                pair = (seg["trip_id"], seg["a_seq"], leg2.trip_id, leg2.alight_seq)
                rank = (transfer.walking_m, transfer.wait_s, x_seq, y_stop)
                if pair not in best or rank < best[pair][0]:
                    best[pair] = (rank, Journey(service_date, (leg1, leg2), (transfer,)))
    out = [v[1] for v in best.values()]
    out.sort(key=lambda j: (j.arr_s, j.dep_s, j.key))
    if len(out) > cfg.max_candidates:
        out = out[: cfg.max_candidates]
        stats.truncated = True
    stats.transfer_candidates += len(out)
    return out
