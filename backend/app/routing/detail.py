"""Journey detail: the same journey the search returned, enriched with every ordered stop and real route geometry."""
from __future__ import annotations

import sqlite3

from app.routing.config import RoutingConfig, SCHEDULE_BASIS
from app.routing.model import Journey
from app.routing.present import RouteLookup, assemble_legs, intermediate_counts, metrics_for, stop_ref, warnings_for
from app.routing.stop_index import StopIndex
from app.routing.timeutil import to_datetime, to_seconds
from app.schemas_planner import CallStop, Geometry, JourneyDetail


def _geometry(conn: sqlite3.Connection, leg, tolerance_m: float | None) -> Geometry:
    from app.errors import AppError
    from app.services.leg_service import get_leg_shape
    from app.routing.timeutil import to_gtfs
    try:
        shape = get_leg_shape(conn, leg.trip_id, leg.board_stop_id, leg.alight_stop_id, board=to_gtfs(leg.dep_s), tolerance_m=tolerance_m)
    except AppError as exc:     # never turn a shape problem into a failed journey: report it honestly
        return Geometry(status="unreliable_projection", reason=exc.code)
    status = shape["status"]
    if status != "ok":
        return Geometry(status=status, reason=shape.get("reason"))
    return Geometry(status="ok", coordinates=shape["coordinates"], data_basis=shape["data_basis"],
                    point_count_returned=shape["point_count_returned"], tolerance_m=shape["tolerance_m"], length_m=shape["length_m"])


def _stops(conn: sqlite3.Connection, j: Journey, leg, stops: StopIndex) -> list[CallStop]:
    rows = conn.execute("SELECT stop_sequence, stop_id, arrival_time, departure_time FROM stop_times "
                        "WHERE trip_id = ? AND stop_sequence >= ? AND stop_sequence <= ? ORDER BY stop_sequence",
                        (leg.trip_id, leg.board_seq, leg.alight_seq)).fetchall()
    out = []
    for i, r in enumerate(rows):
        arr = to_seconds(r["arrival_time"] or r["departure_time"])
        dep = to_seconds(r["departure_time"] or r["arrival_time"])
        name, lat, lon = stops.coords[r["stop_id"]] if r["stop_id"] in stops.coords else (r["stop_id"], 0.0, 0.0)
        role = "board" if i == 0 else "alight" if i == len(rows) - 1 else "intermediate"
        out.append(CallStop(stop_id=r["stop_id"], stop_name=name, stop_lat=lat, stop_lon=lon, stop_sequence=r["stop_sequence"],
                            arrival=to_datetime(j.service_date, arr).isoformat(), departure=to_datetime(j.service_date, dep).isoformat(), role=role))
    return out


def build_detail(conn: sqlite3.Connection, j: Journey, journey_id: str, stops: StopIndex, cfg: RoutingConfig, *,
                 include_geometry: bool, tolerance_m: float | None) -> JourneyDetail:
    routes = RouteLookup(conn, {l.route_id for l in j.legs})
    legs = assemble_legs(j, stops, routes, intermediate_counts(conn, list(j.legs)))
    statuses = []
    for out in legs:
        if out.type != "bus":
            continue
        bus = next(b for b in j.legs if b.trip_id == out.trip_id and b.board_seq == out.board_sequence)
        out.stops = _stops(conn, j, bus, stops)
        out.intermediate_stop_count = max(0, len(out.stops) - 2)
        if include_geometry:
            out.geometry = _geometry(conn, bus, tolerance_m)
            statuses.append(out.geometry.status)
        else:
            out.geometry = Geometry(status="not_requested")
    for out in legs:
        if out.type == "transfer":
            out.geometry = Geometry(status="not_applicable", reason="No pedestrian network is published; no walking path is drawn.")
    geo = "not_requested" if not include_geometry else "ok" if all(s == "ok" for s in statuses) else "unavailable" if not any(s == "ok" for s in statuses) else "partial"
    first, last = j.legs[0], j.legs[-1]
    checks = ["each leg is ONE trip; boarding precedes alighting in that trip's own stop sequence",
              "the trip's service runs on the service date",
              "boarding/alighting allowed at both stops (pickup_type/drop_off_type)",
              "no leg passes through its own boarding or alighting stop"]
    if j.transfers:
        checks.append("transfer: different trips and routes, stops identical or within the walking limit by coordinates, "
                      "connection time >= estimated walking + buffer, waiting within the cap")
    return JourneyDetail(
        id=journey_id, service_date=j.service_date.isoformat(), departure=to_datetime(j.service_date, j.dep_s).isoformat(),
        arrival=to_datetime(j.service_date, j.arr_s).isoformat(), origin=stop_ref(stops, first.board_stop_id),
        destination=stop_ref(stops, last.alight_stop_id),
        metrics=metrics_for(j, j.dep_s, j.service_date), legs=legs, warnings=warnings_for(j, cfg), schedule_basis=SCHEDULE_BASIS,
        geometry_status=geo, checks=checks)
