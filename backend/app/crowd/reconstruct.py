"""Passenger-load reconstruction (Phase 6.3) and occupancy (6.4).

Convention (see config.LOAD_CONVENTION): the load stored for segment i->i+1 is the number of passengers on board AFTER the
boardings and alightings at stop i:   L(i->i+1) = L(i-1->i) + B(i) - A(i).

Rules that keep the result honest:
  * an unknown initial load is NEVER replaced by zero; the whole trip stays unknown unless the data states the initial load;
  * a stop with no event is a coverage gap: nothing after it is propagated (a missing event could hide boardings);
  * negative loads, loads above capacity and trips whose counts do not balance at the terminus are flagged invalid and
    are never clamped; their raw events are untouched;
  * a source that does not record both boardings and alightings cannot yield an on-board load.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from itertools import groupby

from app.crowd.config import DEFAULT_CROWD_CONFIG, CrowdConfig, classify_occupancy
from app.crowd.mapping import GtfsLookup

BOTH_COUNTS_SOURCES = ("etm_boarding_alighting", "synthetic_test")


def occupancy(load: int | None, capacity: int | None, cfg: CrowdConfig = DEFAULT_CROWD_CONFIG) -> tuple[float | None, str | None]:
    """(percentage, category) only when BOTH load and a valid capacity are known."""
    if load is None or capacity is None or capacity <= 0:
        return None, None
    pct = round(load / capacity * 100, 2)
    return pct, classify_occupancy(pct, cfg)


def _seg(trip_calls, i, route_id, direction, load, kind, status, issue, cap, cap_src, cfg):
    pct, cat = occupancy(load, cap, cfg) if status == "complete" else (None, None)
    a, b = trip_calls[i], trip_calls[i + 1]
    return dict(from_stop_id=a[1], to_stop_id=b[1], from_sequence=a[0], to_sequence=b[0], scheduled_dep_s=a[3] if a[3] is not None else a[2],
                load=load, capacity=cap, capacity_source=cap_src if cap else None, occupancy_pct=pct, category=cat, kind=kind,
                status=status, issue=issue, route_id=route_id, direction_id=direction)


def reconstruct_trip(calls: list[tuple], events: list[sqlite3.Row], route_id: str, direction: int | None, capacity: int | None,
                     capacity_source: str | None, cfg: CrowdConfig = DEFAULT_CROWD_CONFIG) -> tuple[str, str, list[dict], list[str]]:
    """Pure function. ``calls`` = [(seq, stop_id, arr_s, dep_s)] ordered; ``events`` = matched raw events carrying ``m_seq``.
    Returns (trip_status, method, segments, issues)."""
    n = len(calls)
    issues: list[str] = []
    if n < 2:
        return "unknown", "none", [], ["trip_has_fewer_than_two_stops"]
    idx = {c[0]: i for i, c in enumerate(calls)}
    by_stop: dict[int, list] = {}
    for e in events:
        by_stop.setdefault(e["m_seq"], []).append(e)
    stray = [s for s in by_stop if s not in idx]
    if stray:
        issues.append(f"events_at_unknown_sequences:{sorted(stray)}")
    types = {e["source_type"] for e in events}
    vehicles = {e["vehicle_id"] for e in events if e["vehicle_id"]}
    if len(vehicles) > 1:
        issues.append(f"multiple_vehicle_ids_on_trip:{sorted(vehicles)}")
        capacity = capacity_source = None
    segs: list[dict] = []
    over = capacity * cfg.max_over_capacity_ratio if capacity else None

    # ---- observed on-board counts (APC) ----
    if any(e["onboard"] is not None for e in events):
        method = "observed_onboard_count"
        for i in range(n - 1):
            rows = [e for e in by_stop.get(calls[i][0], []) if e["onboard"] is not None]
            vals = {e["onboard"] for e in rows}
            if not rows:
                segs.append(_seg(calls, i, route_id, direction, None, "unknown", "unknown", "no_onboard_reading_at_stop", capacity, capacity_source, cfg))
            elif len(vals) > 1:
                segs.append(_seg(calls, i, route_id, direction, None, "unknown", "invalid", "conflicting_onboard_readings", capacity, capacity_source, cfg))
                issues.append(f"conflicting_onboard_readings@{calls[i][0]}")
            else:
                load = vals.pop()
                if over is not None and load > over:
                    segs.append(_seg(calls, i, route_id, direction, load, "observed", "invalid", "exceeds_capacity", capacity, capacity_source, cfg))
                    issues.append(f"exceeds_capacity@{calls[i][0]}")
                else:
                    segs.append(_seg(calls, i, route_id, direction, load, "observed", "complete", None, capacity, capacity_source, cfg))
    else:
        method = "boarding_alighting_reconstruction"
        if not events:
            return "unknown", method, [_seg(calls, i, route_id, direction, None, "unknown", "unknown", "no_events", capacity, capacity_source, cfg) for i in range(n - 1)], ["no_events"]
        if not types <= set(BOTH_COUNTS_SOURCES):
            issues.append(f"source_does_not_record_alightings:{sorted(types - set(BOTH_COUNTS_SOURCES))}")
            return "unknown", method, [_seg(calls, i, route_id, direction, None, "unknown", "unknown", "alightings_not_recorded", capacity, capacity_source, cfg) for i in range(n - 1)], issues
        first_events = by_stop.get(calls[0][0], [])
        inits = {e["initial_load"] for e in first_events if e["initial_load"] is not None}
        if len(inits) > 1:
            issues.append("inconsistent_initial_load")
        initial = inits.pop() if len(inits) == 1 else None
        if initial is None and "inconsistent_initial_load" not in issues:
            issues.append("initial_load_unknown")
        load = initial
        broken = initial is None    # True once the chain cannot be continued (unknown start, gap, violation)
        cause = "initial_load_unknown" if initial is None else None
        if "inconsistent_initial_load" in issues:
            broken, cause = True, "inconsistent_initial_load"
        for i in range(n):
            stop_rows = by_stop.get(calls[i][0], [])
            complete_rows = [e for e in stop_rows if e["boarding"] is not None and e["alighting"] is not None]
            if i == n - 1:      # terminus: counts must balance exactly
                if complete_rows and not broken and load is not None:
                    b = sum(e["boarding"] for e in complete_rows)
                    a = sum(e["alighting"] for e in complete_rows)
                    if load + b - a != 0:
                        issues.append(f"terminus_residual_load:{load + b - a}")
                elif not stop_rows and not broken:
                    issues.append(f"missing_events@{calls[i][0]}")
                break
            if not broken:
                if not stop_rows:
                    broken, cause = True, f"no_event_at_stop_sequence_{calls[i][0]}"
                    issues.append(f"missing_events@{calls[i][0]}")
                elif len(complete_rows) != len(stop_rows):
                    broken, cause = True, f"event_without_both_counts_at_{calls[i][0]}"
                    issues.append(f"incomplete_counts@{calls[i][0]}")
                else:
                    if len(stop_rows) > 1:
                        issues.append(f"multiple_rows_summed@{calls[i][0]}:{len(stop_rows)}")
                    b = sum(e["boarding"] for e in complete_rows)
                    a = sum(e["alighting"] for e in complete_rows)
                    new = load + b - a
                    if new < 0:
                        segs.append(_seg(calls, i, route_id, direction, None, "reconstructed", "invalid", f"negative_load({new})", capacity, capacity_source, cfg))
                        issues.append(f"negative_load@{calls[i][0]}:{new}")
                        broken, cause = True, "after_negative_load"
                        continue
                    load = new
                    if over is not None and load > over:
                        segs.append(_seg(calls, i, route_id, direction, load, "reconstructed", "invalid", "exceeds_capacity", capacity, capacity_source, cfg))
                        issues.append(f"exceeds_capacity@{calls[i][0]}")
                        continue
                    segs.append(_seg(calls, i, route_id, direction, load, "reconstructed", "complete", None, capacity, capacity_source, cfg))
                    continue
            if not any(s["from_sequence"] == calls[i][0] for s in segs):
                segs.append(_seg(calls, i, route_id, direction, None, "unknown", "unknown", cause, capacity, capacity_source, cfg))

    known = [s for s in segs if s["load"] is not None and s["status"] == "complete"]
    hard = [x for x in issues if x.split("@")[0].split(":")[0] in ("negative_load", "exceeds_capacity", "terminus_residual_load", "conflicting_onboard_readings",
                                                                  "inconsistent_initial_load", "events_at_unknown_sequences", "multiple_vehicle_ids_on_trip")]
    if hard:
        status = "invalid"
        for s in segs:       # a trip that fails a consistency check is excluded as a whole; raw loads are kept only for audit
            if s["status"] == "complete":
                s["status"], s["issue"] = "invalid", "trip_failed_validation"
                s["occupancy_pct"] = s["category"] = None
    elif len(known) == len(segs) and segs:
        status = "complete"
    elif known:
        status = "partial"
    else:
        status = "unknown"
    return status, method, segs, issues


def rebuild_reconstructions(crowd: sqlite3.Connection, gtfs: sqlite3.Connection, cfg: CrowdConfig = DEFAULT_CROWD_CONFIG) -> dict:
    """Recompute every trip's reconstruction from the raw events + mapping. Idempotent (rebuilds from scratch)."""
    look = GtfsLookup(gtfs)
    caps = {r["vehicle_id"]: (r["capacity"], r["capacity_source"]) for r in crowd.execute("SELECT vehicle_id, capacity, capacity_source FROM vehicles")}
    now = datetime.now(timezone.utc).isoformat()
    counts = {"trips": 0, "complete": 0, "partial": 0, "invalid": 0, "unknown": 0, "segments": 0, "segments_complete": 0}
    crowd.execute("BEGIN IMMEDIATE")
    try:
        crowd.execute("DELETE FROM segment_loads")
        crowd.execute("DELETE FROM trip_reconstructions")
        cur = crowd.execute("SELECT e.*, m.trip_id AS m_trip, m.service_date AS m_sd, m.stop_sequence AS m_seq FROM raw_events e JOIN event_trip_map m ON m.event_pk=e.event_pk "
                            "WHERE m.status='matched' ORDER BY e.data_origin, m.trip_id, m.service_date, m.stop_sequence, e.event_ts")
        for (origin, trip_id, sd), grp in groupby(cur, key=lambda r: (r["data_origin"], r["m_trip"], r["m_sd"])):
            events = list(grp)
            trip = look.trip(trip_id)
            if trip is None:
                continue
            vids = sorted({e["vehicle_id"] for e in events if e["vehicle_id"]})
            cap, cap_src = caps.get(vids[0], (None, None)) if len(vids) == 1 else (None, None)
            status, method, segs, issues = reconstruct_trip(look.calls(trip_id), events, trip[0], trip[2], cap, cap_src, cfg)
            stops_with = len({e["m_seq"] for e in events})
            crowd.execute("INSERT INTO trip_reconstructions(trip_id, service_date, data_origin, route_id, vehicle_id, status, method, stops_in_trip, stops_with_events, issues_json, built_at)"
                          " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (trip_id, sd, origin, trip[0], vids[0] if len(vids) == 1 else None, status, method,
                                                              len(look.calls(trip_id)), stops_with, json.dumps(issues), now))
            for s in segs:
                crowd.execute("INSERT INTO segment_loads(trip_id, service_date, data_origin, route_id, direction_id, from_stop_id, to_stop_id, from_sequence, to_sequence, scheduled_dep_s,"
                              " load, capacity, capacity_source, occupancy_pct, category, kind, status, issue) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (trip_id, sd, origin, s["route_id"], s["direction_id"], s["from_stop_id"], s["to_stop_id"], s["from_sequence"], s["to_sequence"], s["scheduled_dep_s"],
                               s["load"], s["capacity"], s["capacity_source"], s["occupancy_pct"], s["category"], s["kind"], s["status"], s["issue"]))
                counts["segments"] += 1
                counts["segments_complete"] += s["status"] == "complete"
            counts["trips"] += 1
            counts[status] += 1
        crowd.execute("COMMIT")
    except BaseException:
        if crowd.in_transaction:
            crowd.execute("ROLLBACK")
        raise
    return counts
