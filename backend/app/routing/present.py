"""Turn internal journeys into API models. One batched route query and one batched intermediate-stop count per
response: never a query per journey, leg or stop."""
from __future__ import annotations

import sqlite3
from datetime import date

from app.routing.config import RoutingConfig, SCHEDULE_BASIS
from app.routing.model import BusLeg, Journey, Transfer
from app.routing.stop_index import StopIndex
from app.routing.timeutil import to_datetime
from app.schemas_planner import Journey as JourneyOut, Leg, Metrics, RouteRef, StopRef

WALK_BASIS = "straight_line_estimate"


def stop_ref(stops: StopIndex, stop_id: str) -> StopRef:
    name, lat, lon = stops.coords[stop_id]
    return StopRef(stop_id=stop_id, stop_name=name, stop_lat=lat, stop_lon=lon)


class RouteLookup:
    def __init__(self, conn: sqlite3.Connection, route_ids: set[str]) -> None:
        self.routes: dict[str, RouteRef] = {}
        ids = sorted(route_ids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in conn.execute(f"SELECT route_id, route_short_name, route_long_name FROM routes WHERE route_id IN ({','.join('?' for _ in chunk)})", chunk):
                self.routes[r[0]] = RouteRef(route_id=r[0], route_short_name=r[1] or None, route_long_name=r[2] or None,
                                             display_name=r[1] or r[2] or r[0])

    def __getitem__(self, route_id: str) -> RouteRef:
        return self.routes.get(route_id) or RouteRef(route_id=route_id, display_name=route_id)


def intermediate_counts(conn: sqlite3.Connection, legs: list[BusLeg]) -> dict[tuple[str, int, int], int]:
    """Calls strictly between boarding and alighting, for many legs in ONE query."""
    uniq = sorted({(l.trip_id, l.board_seq, l.alight_seq) for l in legs})
    out: dict[tuple[str, int, int], int] = {}
    for i in range(0, len(uniq), 150):
        chunk = uniq[i:i + 150]
        values = ",".join("(?,?,?)" for _ in chunk)
        params = [v for t in chunk for v in t]
        sql = (f"WITH l(trip, b, a) AS (VALUES {values}) SELECT l.trip, l.b, l.a, COUNT(st.stop_sequence) FROM l "
               "LEFT JOIN stop_times st ON st.trip_id = l.trip AND st.stop_sequence > l.b AND st.stop_sequence < l.a GROUP BY l.trip, l.b, l.a")
        for trip, b, a, n in conn.execute(sql, params):
            out[(trip, b, a)] = n
    return out


def bus_leg_out(leg: BusLeg, service_date: date, stops: StopIndex, routes: RouteLookup, between: int) -> Leg:
    return Leg(type="bus", route=routes[leg.route_id], trip_id=leg.trip_id, board=stop_ref(stops, leg.board_stop_id),
               alight=stop_ref(stops, leg.alight_stop_id), board_sequence=leg.board_seq, alight_sequence=leg.alight_seq,
               intermediate_stop_count=between, in_vehicle_s=leg.ride_s, duration_s=leg.ride_s,
               departure=to_datetime(service_date, leg.dep_s).isoformat(), arrival=to_datetime(service_date, leg.arr_s).isoformat())


def transfer_leg_out(t: Transfer, prev: BusLeg, nxt: BusLeg, service_date: date, stops: StopIndex) -> Leg:
    return Leg(type="transfer", kind=t.kind, from_stop=stop_ref(stops, t.from_stop_id), to_stop=stop_ref(stops, t.to_stop_id),
               straight_line_m=t.straight_line_m, walking_distance_m=t.walking_m, walking_duration_s=t.walking_s,
               wait_duration_s=t.wait_s, slack_s=t.slack_s, duration_s=t.connection_s, distance_basis=WALK_BASIS,
               departure=to_datetime(service_date, prev.arr_s).isoformat(), arrival=to_datetime(service_date, nxt.dep_s).isoformat())


def warnings_for(j: Journey, cfg: RoutingConfig) -> list[str]:
    out = []
    for t in j.transfers:
        if t.kind == "walk":
            out.append(f"Transfer involves walking about {t.walking_m} m between two different stops (estimated from coordinates, not a surveyed route).")
        if t.slack_s < cfg.tight_transfer_slack_s:
            out.append(f"Tight transfer: only {max(t.slack_s, 0) // 60} min of margin beyond the minimum change time. A late bus would break it.")
    return out


def metrics_for(j: Journey, requested_s: int, requested_date: date) -> Metrics:
    shift = (j.service_date - requested_date).days * 86_400
    return Metrics(duration_s=j.duration_s, in_vehicle_s=j.in_vehicle_s, waiting_s=j.waiting_s, walking_m=j.walking_m, walking_s=j.walking_s,
                   transfers=j.transfer_count, route_count=len({l.route_id for l in j.legs}), leg_count=len(j.legs) + len(j.transfers),
                   wait_before_departure_s=max(0, j.dep_s + shift - requested_s))


def assemble_legs(j: Journey, stops: StopIndex, routes: RouteLookup, counts: dict) -> list[Leg]:
    legs: list[Leg] = []
    for i, bus in enumerate(j.legs):
        legs.append(bus_leg_out(bus, j.service_date, stops, routes, counts.get((bus.trip_id, bus.board_seq, bus.alight_seq), 0)))
        if i < len(j.transfers):
            legs.append(transfer_leg_out(j.transfers[i], bus, j.legs[i + 1], j.service_date, stops))
    return legs


def present_journeys(conn: sqlite3.Connection, journeys: list[Journey], ids: dict, stops: StopIndex, cfg: RoutingConfig, *,
                     requested_s: int, requested_date: date, labels: dict, ranks: dict) -> list[JourneyOut]:
    all_legs = [l for j in journeys for l in j.legs]
    routes = RouteLookup(conn, {l.route_id for l in all_legs})
    counts = intermediate_counts(conn, all_legs)
    out = []
    for j in journeys:
        first, last = j.legs[0], j.legs[-1]
        out.append(JourneyOut(
            id=ids[j.key], service_date=j.service_date.isoformat(),
            departure=to_datetime(j.service_date, j.dep_s).isoformat(), arrival=to_datetime(j.service_date, j.arr_s).isoformat(),
            origin=stop_ref(stops, first.board_stop_id), destination=stop_ref(stops, last.alight_stop_id),
            metrics=metrics_for(j, requested_s, requested_date), legs=assemble_legs(j, stops, routes, counts),
            labels=labels[j.key], ranks=ranks[j.key], warnings=warnings_for(j, cfg), schedule_basis=SCHEDULE_BASIS,
            geometry_status="not_requested"))
    return out
