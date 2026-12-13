"""Data-availability report (Phase 6.0 decision gate) computed from what is actually in the crowd store."""
from __future__ import annotations

import sqlite3


def _scalar(conn, sql, *a):
    return conn.execute(sql, a).fetchone()[0]


def availability(conn: sqlite3.Connection | None) -> dict:
    if conn is None:
        return {"store": "absent", "case": "D", "case_description": "No genuine passenger data available: no crowd store exists.",
                "real_events": 0, "can_compute": [], "blocked": ["onboard load", "occupancy", "historical profiles", "predictions"],
                "needs": NEEDS}
    by_src = {f"{r[0]}/{r[1]}": r[2] for r in conn.execute("SELECT data_origin, source_type, COUNT(*) FROM raw_events GROUP BY 1,2")}
    real = _scalar(conn, "SELECT COUNT(*) FROM raw_events WHERE data_origin='real'")
    synth = _scalar(conn, "SELECT COUNT(*) FROM raw_events WHERE data_origin='synthetic_test'")
    real_types = {r[0] for r in conn.execute("SELECT DISTINCT source_type FROM raw_events WHERE data_origin='real'")}
    trips = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM trip_reconstructions WHERE data_origin='real' GROUP BY 1")}
    mapped = {r[0]: r[1] for r in conn.execute("SELECT m.status, COUNT(*) FROM event_trip_map m JOIN raw_events e ON e.event_pk=m.event_pk WHERE e.data_origin='real' GROUP BY 1")}
    seg_ok = _scalar(conn, "SELECT COUNT(*) FROM segment_loads WHERE data_origin='real' AND status='complete'")
    prof = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM profiles WHERE data_origin='real' GROUP BY 1")}
    cap = _scalar(conn, "SELECT COUNT(*) FROM vehicles WHERE data_origin='real'")
    ev = conn.execute("SELECT status, created_at, result_json FROM evaluations WHERE data_origin='real' ORDER BY evaluation_id DESC LIMIT 1").fetchone()
    matched = mapped.get("matched", 0)
    n_trips = sum(trips.values())
    if real == 0:
        case, desc = "D", "No genuine passenger data available (the store holds no real events)."
    elif not real_types & {"etm_boarding_alighting", "apc_onboard_count"}:
        case, desc = "C", "Only boarding/ticket-style records: on-board load cannot be inferred without alightings or on-board counts."
    elif n_trips and trips.get("complete", 0) / n_trips >= 0.9 and matched / max(real, 1) >= 0.9:
        case, desc = "A", "Complete passenger movement data (>=90% of matched trips fully reconstructable, >=90% of events mapped)."
    else:
        case, desc = "B", "Partial passenger movement data: reconstruction is uncertain for part of the trips."
    return {"store": "present", "case": case, "case_description": desc, "real_events": real, "synthetic_test_events": synth, "events_by_origin_and_source": by_src,
            "mapping_status_real": mapped, "trip_reconstructions_real": trips, "complete_segments_real": seg_ok, "profiles_real": prof,
            "vehicles_with_capacity_real": cap,
            "prediction_evaluation": {"status": ev["status"], "evaluated_at": ev["created_at"]} if ev else None,
            "needs": NEEDS if case == "D" else None,
            "synthetic_notice": "Synthetic test data exists in this store; it is excluded from passenger-facing output unless CROWD_ALLOW_SYNTHETIC=true." if synth else None}


NEEDS = ["Boarding and alighting counts per stop event (or on-board counts) with a GTFS trip_id, or a vehicle id plus a vehicle->trip duty roster, "
         "or a GTFS route_id with stop_id and timestamps.",
         "A stated starting load (or a documented empty departure) for every trip, otherwise on-board load stays unknown.",
         "Vehicle capacity by vehicle id (otherwise only passenger counts, never occupancy percentages).",
         "Enough history for profiles (>=5 observations per segment/weekday/time bucket) and >=14 service dates to measure any prediction."]
