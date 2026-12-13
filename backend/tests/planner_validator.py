"""An INDEPENDENT checker for planned journeys: it re-derives every fact from raw SQL on the database and never calls
the engine's own search or feasibility code. Used by the property-style tests to prove that nothing impossible is
ever returned."""
from __future__ import annotations

import math
import sqlite3
from datetime import date, datetime, timedelta

from app.routing.config import DEFAULT_CONFIG


def _hav(a, b, c, d):
    p1, p2 = math.radians(a), math.radians(c)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2
    return 2 * 6_371_008.8 * math.asin(math.sqrt(h))


def _secs(t: str) -> int:
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def _at(service_date: str, secs: int) -> str:
    d = datetime.fromisoformat(service_date) + timedelta(seconds=secs)
    return d.isoformat()


def validate_journey(conn: sqlite3.Connection, j: dict, cfg=DEFAULT_CONFIG) -> list[str]:
    """Return a list of problems (empty = valid). ``j`` is a journey dict from the API (search or detail)."""
    problems: list[str] = []
    sd = j["service_date"]
    buses = [l for l in j["legs"] if l["type"] == "bus"]
    transfers = [l for l in j["legs"] if l["type"] == "transfer"]
    if len(buses) not in (1, 2) or len(transfers) != len(buses) - 1:
        return [f"unexpected leg structure {[l['type'] for l in j['legs']]}"]
    for l in buses:
        trip = conn.execute("SELECT route_id, service_id FROM trips WHERE trip_id=?", (l["trip_id"],)).fetchone()
        if trip is None:
            problems.append(f"unknown trip {l['trip_id']}")
            continue
        if trip[0] != l["route"]["route_id"]:
            problems.append("route does not match trip")
        if conn.execute("SELECT 1 FROM routes WHERE route_id=?", (trip[0],)).fetchone() is None:
            problems.append("unknown route")
        rows = {r[0]: r for r in conn.execute("SELECT stop_sequence, stop_id, arrival_time, departure_time, pickup_type, drop_off_type "
                                              "FROM stop_times WHERE trip_id=?", (l["trip_id"],))}
        b, a = rows.get(l["board_sequence"]), rows.get(l["alight_sequence"])
        if b is None or a is None:
            problems.append("board/alight call missing")
            continue
        if not l["board_sequence"] < l["alight_sequence"]:
            problems.append("alight not after board in trip sequence")
        if b[1] != l["board"]["stop_id"] or a[1] != l["alight"]["stop_id"]:
            problems.append("stop ids do not match the trip's calls")
        if b[4] == 1 or a[5] == 1:
            problems.append("boarding/alighting not allowed")
        if l["departure"] != _at(sd, _secs(b[3] or b[2])) or l["arrival"] != _at(sd, _secs(a[2] or a[3])):
            problems.append("leg times do not match stop_times")
        if _secs(a[2] or a[3]) < _secs(b[3] or b[2]):
            problems.append("negative ride time")
        between = [r[1] for s, r in rows.items() if l["board_sequence"] < s < l["alight_sequence"]]
        if b[1] in between or a[1] in between:
            problems.append("leg passes through its own boarding/alighting stop")
        if l.get("intermediate_stop_count") is not None and l["intermediate_stop_count"] != len(between):
            problems.append("intermediate stop count wrong")
        if trip[1] not in _active(conn, sd):
            problems.append("trip not operating on the service date")
    for k, t in enumerate(transfers):
        prev, nxt = buses[k], buses[k + 1]
        if prev["trip_id"] == nxt["trip_id"] or prev["route"]["route_id"] == nxt["route"]["route_id"]:
            problems.append("transfer between the same trip/route")
        if t["from_stop"]["stop_id"] != prev["alight"]["stop_id"] or t["to_stop"]["stop_id"] != nxt["board"]["stop_id"]:
            problems.append("transfer endpoints do not match the legs")
        sa = conn.execute("SELECT stop_lat, stop_lon FROM stops WHERE stop_id=?", (t["from_stop"]["stop_id"],)).fetchone()
        sb = conn.execute("SELECT stop_lat, stop_lon FROM stops WHERE stop_id=?", (t["to_stop"]["stop_id"],)).fetchone()
        gap = _hav(sa[0], sa[1], sb[0], sb[1])
        same = t["from_stop"]["stop_id"] == t["to_stop"]["stop_id"]
        if same != (t["kind"] == "same_stop"):
            problems.append("transfer kind wrong")
        walk_m = gap * cfg.walk_circuity_factor
        if walk_m > cfg.max_transfer_walk_m + 1:
            problems.append(f"walking transfer too far ({walk_m:.0f} m)")
        conn_s = (datetime.fromisoformat(nxt["departure"]) - datetime.fromisoformat(prev["arrival"])).total_seconds()
        need = (cfg.min_transfer_time_s if same else walk_m / cfg.walking_speed_mps + cfg.walk_boarding_buffer_s)
        if conn_s + 1 < need:
            problems.append(f"insufficient transfer time {conn_s}s < {need:.0f}s")
        if abs(conn_s - t["duration_s"]) > 1:
            problems.append("transfer duration does not match leg times")
    m = j["metrics"]
    dur = (datetime.fromisoformat(j["arrival"]) - datetime.fromisoformat(j["departure"])).total_seconds()
    if m["duration_s"] != dur:
        problems.append("metrics.duration_s != arrival - departure")
    if m["transfers"] != len(buses) - 1:
        problems.append("transfer count wrong")
    if m["in_vehicle_s"] != sum(l["in_vehicle_s"] for l in buses):
        problems.append("in-vehicle time wrong")
    return problems


def _active(conn: sqlite3.Connection, d: str) -> set[str]:
    from app.gtfs.calendar import get_active_service_ids
    return get_active_service_ids(conn, date.fromisoformat(d))
