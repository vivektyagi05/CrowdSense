"""Map raw passenger events to REAL GTFS trips. Never guesses: ambiguity is a status, not a coin flip.

Order of evidence (strongest first):
  1. explicit GTFS ``trip_id`` (validated: trip exists, service runs that day, stop belongs to the trip, time fits the trip)
  2. a recorded vehicle->trip assignment for the service date
  3. GTFS ``route_id`` + stop + time within a tolerance of the scheduled call (weaker; status keeps the method)
A route name alone is never used. Stops are GTFS stop_ids; nothing is matched by stop name.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from app.gtfs.calendar import get_active_service_ids
from app.routing.timeutil import to_seconds

TRIP_WINDOW_TOLERANCE_S = 2 * 3600     # an event may precede/follow the scheduled trip span by this much (late buses)
ROUTE_TIME_TOLERANCE_S = 10 * 60       # route+time matching: event must be this close to the scheduled call
VEHICLE_MULTI_TRIP_TOLERANCE_S = 15 * 60   # a vehicle with several trips that day: the event must be this close to the trip's schedule


REASON_PRECEDENCE = ("stop_sequence_mismatch", "stop_not_in_trip", "repeated_stop_ambiguous", "service_not_running_on_date",
                     "trip_has_no_stop_times", "trip_not_in_gtfs", "time_outside_trip_window")


@dataclass
class MapResult:
    status: str
    method: str | None = None
    trip_id: str | None = None
    route_id: str | None = None
    service_date: str | None = None
    stop_sequence: int | None = None
    reason: str | None = None
    candidates: int = 0


class GtfsLookup:
    """Cached, read-only access to the GTFS facts mapping needs."""

    def __init__(self, gtfs: sqlite3.Connection) -> None:
        self.gtfs = gtfs
        self._trips: dict[str, tuple | None] = {}
        self._calls: dict[str, list[tuple[int, str, int | None, int | None]]] = {}
        self._active: dict[str, set[str]] = {}
        self._route_exists: dict[str, bool] = {}

    def fingerprint(self) -> str | None:
        r = self.gtfs.execute("SELECT value FROM import_meta WHERE key='source_sha256'").fetchone()
        return r[0] if r else None

    def trip(self, trip_id: str):
        if trip_id not in self._trips:
            r = self.gtfs.execute("SELECT route_id, service_id, direction_id FROM trips WHERE trip_id=?", (trip_id,)).fetchone()
            self._trips[trip_id] = tuple(r) if r else None
        return self._trips[trip_id]

    def calls(self, trip_id: str) -> list[tuple[int, str, int | None, int | None]]:
        """[(stop_sequence, stop_id, arrival_s, departure_s)] in order."""
        if trip_id not in self._calls:
            rows = self.gtfs.execute("SELECT stop_sequence, stop_id, arrival_time, departure_time FROM stop_times WHERE trip_id=? ORDER BY stop_sequence", (trip_id,)).fetchall()
            self._calls[trip_id] = [(r[0], r[1], to_seconds(r[2] or r[3]), to_seconds(r[3] or r[2])) for r in rows]
        return self._calls[trip_id]

    def active(self, d: date) -> set[str]:
        k = d.isoformat()
        if k not in self._active:
            self._active[k] = get_active_service_ids(self.gtfs, d)
        return self._active[k]

    def route_exists(self, route_id: str) -> bool:
        if route_id not in self._route_exists:
            self._route_exists[route_id] = self.gtfs.execute("SELECT 1 FROM routes WHERE route_id=?", (route_id,)).fetchone() is not None
        return self._route_exists[route_id]

    def route_trips_at_stop(self, route_id: str, stop_id: str) -> list[str]:
        return [r[0] for r in self.gtfs.execute(
            "SELECT DISTINCT t.trip_id FROM trips t JOIN stop_times st ON st.trip_id=t.trip_id WHERE t.route_id=? AND st.stop_id=?", (route_id, stop_id))]


def _event_seconds_on(event_dt: datetime, service_date: date) -> float:
    """Seconds from the service date's local midnight to the event (can exceed 86400)."""
    midnight = datetime(service_date.year, service_date.month, service_date.day, tzinfo=event_dt.tzinfo)
    return (event_dt - midnight).total_seconds()


def _date_candidates(event_dt: datetime, stated: str | None) -> list[date]:
    if stated:
        return [date.fromisoformat(stated)]
    d = event_dt.date()
    return [d, d - timedelta(days=1)]       # an after-midnight call belongs to the service day that started yesterday


def _fit_trip(look: GtfsLookup, trip_id: str, d: date, event_dt: datetime, stop_id: str, stop_seq: int | None, tol_s: int):
    """Evaluate one (trip, service date). Returns (ok, reason, stop_sequence)."""
    t = look.trip(trip_id)
    if t is None:
        return False, "trip_not_in_gtfs", None
    if t[1] not in look.active(d):
        return False, "service_not_running_on_date", None
    calls = look.calls(trip_id)
    if not calls:
        return False, "trip_has_no_stop_times", None
    first = next((c[3] for c in calls if c[3] is not None), None)
    last = next((c[2] for c in reversed(calls) if c[2] is not None), None)
    sec = _event_seconds_on(event_dt, d)
    if first is None or last is None or not (first - tol_s <= sec <= last + tol_s):
        return False, "time_outside_trip_window", None
    at_stop = [c for c in calls if c[1] == stop_id]
    if not at_stop:
        return False, "stop_not_in_trip", None
    if stop_seq is not None:
        hit = [c for c in at_stop if c[0] == stop_seq]
        if not hit:
            return False, "stop_sequence_mismatch", None
        return True, None, stop_seq
    if len(at_stop) == 1:
        return True, None, at_stop[0][0]
    # repeated stop: pick by closest scheduled time only if it is clearly closer than the others (otherwise ambiguous)
    scored = sorted((abs(sec - (c[3] if c[3] is not None else c[2] or 0)), c[0]) for c in at_stop)
    if scored[1][0] - scored[0][0] >= 300:
        return True, None, scored[0][1]
    return False, "repeated_stop_ambiguous", None


def map_event(look: GtfsLookup, ev: sqlite3.Row, assignments: dict[tuple[str, str], list[str]], *, allow_route_time: bool = True) -> MapResult:
    event_dt = datetime.fromisoformat(ev["event_ts"])
    dates = _date_candidates(event_dt, ev["source_service_date"])
    stop_id, stop_seq = ev["stop_id"], ev["stop_sequence"]

    def resolve(trip_ids: list[str], method: str, tol: int) -> MapResult:
        hits, reasons = [], []
        for tid in trip_ids:
            for d in dates:
                ok, why, seq = _fit_trip(look, tid, d, event_dt, stop_id, stop_seq, tol)
                (hits if ok else reasons).append((tid, d, seq) if ok else why)
        if len(hits) == 1:
            tid, d, seq = hits[0]
            return MapResult("matched", method, tid, look.trip(tid)[0], d.isoformat(), seq, None, 1)
        if len(hits) > 1:
            return MapResult("ambiguous", method, reason="multiple_candidates", candidates=len(hits))
        # the two service-day candidates usually both fail the time window; report the most specific cause instead
        top = min(set(reasons), key=lambda r: REASON_PRECEDENCE.index(r) if r in REASON_PRECEDENCE else 99) if reasons else "no_candidate"
        return MapResult("invalid" if method == "explicit_trip_id" else "unmatched", method, reason=top)

    if ev["trip_id"]:
        res = resolve([ev["trip_id"]], "explicit_trip_id", TRIP_WINDOW_TOLERANCE_S)
        if res.status == "matched" and ev["route_id"] and ev["route_id"] != res.route_id:
            return MapResult("invalid", "explicit_trip_id", reason="route_id_conflicts_with_trip", candidates=1)
        return res
    if ev["vehicle_id"]:
        assigned: list[str] = []
        for d in dates:
            assigned += assignments.get((ev["vehicle_id"], d.isoformat()), [])
        if assigned:
            trips = sorted(set(assigned))
            # one assigned trip: the wide lateness window applies; several: only a tight window may single one out
            return resolve(trips, "vehicle_assignment", TRIP_WINDOW_TOLERANCE_S if len(trips) == 1 else VEHICLE_MULTI_TRIP_TOLERANCE_S)
    if ev["route_id"] and allow_route_time:
        if not look.route_exists(ev["route_id"]):
            return MapResult("invalid", "route_time", reason="route_not_in_gtfs")
        res = resolve(look.route_trips_at_stop(ev["route_id"], stop_id), "route_time", ROUTE_TIME_TOLERANCE_S)
        if res.status == "matched":
            # route+time is weaker evidence: also require the event to be close to the SCHEDULED call
            calls = look.calls(res.trip_id)
            sched = [c for c in calls if c[0] == res.stop_sequence][0]
            d = date.fromisoformat(res.service_date)
            if abs(_event_seconds_on(event_dt, d) - (sched[3] if sched[3] is not None else sched[2] or 0)) > ROUTE_TIME_TOLERANCE_S:
                return MapResult("unmatched", "route_time", reason="no_scheduled_call_near_event_time")
        elif res.status == "invalid":
            res.status = "unmatched"
        return res
    return MapResult("unmatched", None, reason="no_usable_identifier")


def map_events(crowd: sqlite3.Connection, gtfs: sqlite3.Connection, *, remap: bool = False, batch: int = 5000) -> dict:
    """Map every (not yet mapped) event. Idempotent. Returns statistics by status, method, reason and by stop/vehicle/trip."""
    look = GtfsLookup(gtfs)
    fp = look.fingerprint()
    if remap:
        crowd.execute("DELETE FROM event_trip_map")
    assignments: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in crowd.execute("SELECT vehicle_id, service_date, trip_id FROM vehicle_trip_assignments"):
        assignments[(r[0], r[1])].append(r[2])
    stats = {"mapped_now": 0, "by_status": defaultdict(int), "by_method": defaultdict(int), "by_reason": defaultdict(int)}
    now = datetime.now(timezone.utc).isoformat()
    while True:
        rows = crowd.execute("SELECT * FROM raw_events e WHERE NOT EXISTS (SELECT 1 FROM event_trip_map m WHERE m.event_pk=e.event_pk) LIMIT ?", (batch,)).fetchall()
        if not rows:
            break
        crowd.execute("BEGIN IMMEDIATE")
        try:
            for ev in rows:
                r = map_event(look, ev, assignments)
                crowd.execute("INSERT INTO event_trip_map(event_pk, status, method, trip_id, route_id, service_date, stop_sequence, reason, candidate_count, gtfs_fingerprint, mapped_at)"
                              " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (ev["event_pk"], r.status, r.method, r.trip_id, r.route_id, r.service_date, r.stop_sequence, r.reason, r.candidates, fp, now))
                stats["mapped_now"] += 1
                stats["by_status"][r.status] += 1
                stats["by_method"][r.method or "none"] += 1
                if r.reason:
                    stats["by_reason"][r.reason] += 1
            crowd.execute("COMMIT")
        except BaseException:
            if crowd.in_transaction:
                crowd.execute("ROLLBACK")
            raise
    return {k: (dict(v) if isinstance(v, defaultdict) else v) for k, v in stats.items()} | {"gtfs_fingerprint": fp}


def mapping_quality(crowd: sqlite3.Connection) -> dict:
    total = crowd.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0]
    by = {r[0]: r[1] for r in crowd.execute("SELECT status, COUNT(*) FROM event_trip_map GROUP BY status")}
    meth = {f"{r[0]}/{r[1]}": r[2] for r in crowd.execute("SELECT status, COALESCE(method,'none'), COUNT(*) FROM event_trip_map GROUP BY 1,2")}
    reasons = {r[0]: r[1] for r in crowd.execute("SELECT reason, COUNT(*) FROM event_trip_map WHERE reason IS NOT NULL GROUP BY reason")}
    matched = by.get("matched", 0)
    return {"events": total, "mapped_rows": sum(by.values()), "by_status": by, "by_status_and_method": meth, "reasons": reasons,
            "matched_share": round(matched / total, 4) if total else None}
