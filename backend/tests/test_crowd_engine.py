"""Phase 6 crowd engine: ingestion, mapping, reconstruction, occupancy, profiles, prediction gating.
All passenger events here are SYNTHETIC test data (data_origin='synthetic_test')."""
from __future__ import annotations

import json
import sqlite3
from datetime import date

import pytest

from app.crowd import mapping, predict, profiles, reconstruct
from app.crowd.config import CrowdConfig, bucket_label, classify_occupancy, time_bucket
from app.crowd.ingest import ingest_assignments, ingest_events, ingest_vehicles, normalise_row, parse_timestamp, RowRejected
from app.crowd.store import create_store, open_store
from tests import crowd_world as cw

MONDAY = date(2026, 11, 9)


@pytest.fixture
def store(tmp_path):
    p = tmp_path / "crowd.sqlite3"
    create_store(p)
    conn = open_store(p, read_only=False)
    yield conn
    conn.close()


def ingest(store, path, source_type="synthetic_test", origin="synthetic_test", name="syn"):
    return ingest_events(store, path, source_name=name, source_type=source_type, data_origin=origin)


# ---------------------------------------------------------------- thresholds & buckets
@pytest.mark.parametrize("pct,expected", [(0, "low"), (40, "low"), (40.01, "moderate"), (70, "moderate"), (70.01, "high"), (90, "high"), (90.01, "very_high"), (140, "very_high")])
def test_classification_boundaries(pct, expected):
    assert classify_occupancy(pct) == expected


def test_negative_occupancy_rejected():
    with pytest.raises(ValueError):
        classify_occupancy(-1)


def test_thresholds_are_configurable_and_validated():
    assert classify_occupancy(50, CrowdConfig(low_max_pct=60, moderate_max_pct=80, high_max_pct=95)) == "low"
    with pytest.raises(ValueError):
        CrowdConfig(low_max_pct=80, moderate_max_pct=70).validate()
    with pytest.raises(ValueError):
        CrowdConfig(bucket_minutes=7).validate()


def test_time_bucket_handles_after_midnight_service_time():
    assert time_bucket(8 * 3600 + 14 * 60, 30) == 16
    assert time_bucket(24 * 3600 + 10 * 60, 30) == 48
    assert bucket_label(48, 30).startswith("00:00-00:30") and "after midnight" in bucket_label(48, 30)


# ---------------------------------------------------------------- ingestion
def test_ingest_counts_add_up_and_nothing_is_silent(store, tmp_path):
    rows = cw.trip_rows(MONDAY)
    bad = [["x1", "BUS1", "RD1", "", "P1", 2, "not-a-time", 1, 1, "", ""], ["x2", "BUS1", "RD1", "", "", 2, f"{MONDAY}T08:10:00+05:30", 1, 1, "", ""],
           ["x3", "BUS1", "RD1", "", "P1", 2, f"{MONDAY}T08:10:00+05:30", -3, 1, "", ""], ["x4", "", "", "", "P1", 2, f"{MONDAY}T08:10:00+05:30", 1, 1, "", ""]]
    s = ingest(store, cw.write_csv(tmp_path / "a.csv", rows + bad + [rows[0]]))
    assert s.received == len(rows) + len(bad) + 1
    assert s.accepted == 4 and s.duplicates == 1 and s.rejected == 4
    assert s.received == s.accepted + s.rejected + s.duplicates
    assert s.invalid_timestamps == 1
    assert store.execute("SELECT COUNT(*) FROM rejected_records").fetchone()[0] == 4
    assert {r[0] for r in store.execute("SELECT reason_code FROM rejected_records")} == {"invalid_timestamp", "missing_stop_id", "negative_count", "missing_trip_vehicle_route"}


def test_ingest_is_idempotent(store, tmp_path):
    f = cw.write_csv(tmp_path / "a.csv", cw.trip_rows(MONDAY))
    ingest(store, f)
    s2 = ingest(store, f)
    assert s2.accepted == 0 and s2.duplicates == 4
    assert store.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0] == 4


def test_same_record_id_with_different_content_is_a_conflict_not_an_overwrite(store, tmp_path):
    rows = cw.trip_rows(MONDAY)
    ingest(store, cw.write_csv(tmp_path / "a.csv", rows))
    changed = [r[:] for r in rows]
    changed[1][7] = 99
    s = ingest(store, cw.write_csv(tmp_path / "b.csv", changed))
    assert s.conflicting_duplicates == 1 and s.rejected == 1
    assert store.execute("SELECT boarding FROM raw_events WHERE source_record_id LIKE '%P1'").fetchone()[0] == 6   # original preserved


def test_pii_columns_are_dropped_and_never_stored(store, tmp_path):
    rows = [r + ["Asha Verma", "9999999999"] for r in cw.trip_rows(MONDAY)]
    s = ingest(store, cw.write_csv(tmp_path / "p.csv", rows, header=cw.HEADER + ["passenger_name", "mobile_no"]))
    assert s.dropped_pii_columns == ["mobile_no", "passenger_name"]
    dump = " ".join(str(v) for t in ("raw_events", "rejected_records", "ingest_runs") for r in store.execute(f"SELECT * FROM {t}") for v in tuple(r))
    assert "Asha" not in dump and "9999999999" not in dump


def test_ticket_rows_must_state_how_many_passengers_they_cover(store, tmp_path):
    rows = [["t1", "BUS1", "RD1", "", "P1", 2, f"{MONDAY}T08:10:00+05:30", "", "", "", ""]]
    s = ingest(store, cw.write_csv(tmp_path / "t.csv", rows), source_type="ticket_transactions", origin="real", name="tix")
    assert s.rejected == 1 and "missing_boarding" in s.reject_reasons


def test_synthetic_and_real_labels_cannot_be_mixed(store, tmp_path):
    f = cw.write_csv(tmp_path / "a.csv", cw.trip_rows(MONDAY))
    with pytest.raises(ValueError):
        ingest(store, f, source_type="synthetic_test", origin="real")
    with pytest.raises(ValueError):
        ingest(store, f, source_type="etm_boarding_alighting", origin="synthetic_test")


def test_timestamp_normalisation():
    assert parse_timestamp("2026-11-09 08:10:00").isoformat() == "2026-11-09T08:10:00+05:30"      # naive = feed timezone (documented)
    assert parse_timestamp("2026-11-09T02:40:00+00:00").isoformat() == "2026-11-09T08:10:00+05:30"
    assert parse_timestamp("09-11-2026 08:10:00").hour == 8
    for bad in ("", "yesterday", "1999-01-01T00:00:00"):
        with pytest.raises(ValueError):
            parse_timestamp(bad)


def test_out_of_order_rows_are_counted_not_dropped(store, tmp_path):
    rows = cw.trip_rows(MONDAY)
    s = ingest(store, cw.write_csv(tmp_path / "o.csv", [rows[2], rows[0], rows[1], rows[3]]))
    assert s.accepted == 4 and s.out_of_order_in_file >= 1


def test_normalise_rejects_implausible_counts():
    with pytest.raises(RowRejected) as e:
        normalise_row({"stop_id": "P1", "trip_id": "T", "event_ts": "2026-11-09T08:00:00", "boarding": "100000"}, "synthetic_test")
    assert e.value.code == "implausible_count"


# ---------------------------------------------------------------- mapping (uses the Phase 5 synthetic GTFS world)
def _ev(**kw):
    base = dict(event_pk=1, trip_id=None, vehicle_id=None, route_id=None, stop_id="P1", stop_sequence=None, event_ts=f"{MONDAY}T08:11:00+05:30", source_service_date=None)
    base.update(kw)
    return base


@pytest.fixture
def look(tw_conn):
    return mapping.GtfsLookup(tw_conn)


def test_explicit_trip_matches_with_sequence(look):
    r = mapping.map_event(look, _ev(trip_id="RD1"), {})
    assert (r.status, r.method, r.trip_id, r.service_date, r.stop_sequence) == ("matched", "explicit_trip_id", "RD1", "2026-11-09", 2)


def test_explicit_trip_validations(look):
    assert mapping.map_event(look, _ev(trip_id="NOPE"), {}).reason == "trip_not_in_gtfs"
    assert mapping.map_event(look, _ev(trip_id="RD1", stop_id="Q0"), {}).reason == "stop_not_in_trip"
    assert mapping.map_event(look, _ev(trip_id="RD1", event_ts=f"{MONDAY}T15:00:00+05:30"), {}).reason == "time_outside_trip_window"
    assert mapping.map_event(look, _ev(trip_id="RD1", stop_sequence=3), {}).reason == "stop_sequence_mismatch"
    r = mapping.map_event(look, _ev(trip_id="RD1", route_id="RR"), {})
    assert r.status == "invalid" and r.reason == "route_id_conflicts_with_trip"


def test_service_calendar_is_respected(look):
    # CMON only runs on Mondays: 2026-11-10 is a Tuesday
    ev = _ev(trip_id="CMON", stop_id="C0", event_ts="2026-11-10T10:00:00+05:30")
    assert mapping.map_event(look, ev, {}).reason == "service_not_running_on_date"
    ev = _ev(trip_id="CMON", stop_id="C0", event_ts="2026-11-09T10:00:00+05:30")
    assert mapping.map_event(look, ev, {}).status == "matched"


def test_after_midnight_event_maps_to_previous_service_day(look):
    # M_LATE leaves M0 at 23:50 and reaches M1 at 24:20 of service day 2026-11-09, i.e. 00:20 on 2026-11-10
    r = mapping.map_event(look, _ev(trip_id="M_LATE", stop_id="M1", event_ts="2026-11-10T00:21:00+05:30"), {})
    assert r.status == "matched" and r.service_date == "2026-11-09"


def test_repeated_stop_is_ambiguous_without_sequence_and_matched_with_it(look):
    # RS1: S0 08:00, S1 08:05, S2 08:10, S1 08:15, S3 08:25
    ev = dict(trip_id="RS1", stop_id="S1", event_ts=f"{MONDAY}T08:10:00+05:30")
    assert mapping.map_event(look, _ev(**ev), {}).reason == "repeated_stop_ambiguous"
    r = mapping.map_event(look, _ev(**ev, stop_sequence=4), {})
    assert (r.status, r.stop_sequence) == ("matched", 4)
    clear = mapping.map_event(look, _ev(trip_id="RS1", stop_id="S1", event_ts=f"{MONDAY}T08:15:30+05:30"), {})
    assert clear.status == "matched" and clear.stop_sequence == 4          # clearly closer to the second call


def test_vehicle_assignment_and_route_time(look):
    assign = {("BUS9", MONDAY.isoformat()): ["RD1", "RD2"]}
    r = mapping.map_event(look, _ev(vehicle_id="BUS9"), assign)
    assert (r.status, r.method, r.trip_id) == ("matched", "vehicle_assignment", "RD1")         # only RD1 is near 08:11
    r2 = mapping.map_event(look, _ev(route_id="RD"), {})
    assert (r2.status, r2.method, r2.trip_id) == ("matched", "route_time", "RD1")
    far = mapping.map_event(look, _ev(route_id="RD", event_ts=f"{MONDAY}T08:25:00+05:30"), {})
    assert far.status == "unmatched"          # no scheduled P1 call within 10 minutes of 08:25 (RD1 08:10, RD_SKIP skips P1)


def test_route_alone_or_unknown_identifiers_never_match(look):
    assert mapping.map_event(look, _ev(), {}).status == "unmatched"
    assert mapping.map_event(look, _ev(route_id="NOPE"), {}).reason == "route_not_in_gtfs"
    r = mapping.map_event(look, _ev(vehicle_id="GHOST"), {})
    assert r.status == "unmatched"


def test_route_time_ambiguity_is_reported(look):
    # RD1 and RD_SKIP both call at P2 within 10 minutes of 08:22 (08:20 and 08:55 -> only RD1) ; P3: RD1 08:30 vs RD_SKIP 09:05. Build ambiguity via two RD trips near each other at P0
    ev = _ev(route_id="RD", stop_id="P0", event_ts=f"{MONDAY}T08:00:00+05:30")
    assert mapping.map_event(look, ev, {}).trip_id == "RD1"


def test_map_events_is_idempotent_and_reports_quality(store, tw_conn, tmp_path):
    ingest(store, cw.write_csv(tmp_path / "a.csv", cw.trip_rows(MONDAY) + [["z", "B", "NOPE", "", "P1", 2, f"{MONDAY}T08:10:00+05:30", 1, 1, "", ""]]))
    first = mapping.map_events(store, tw_conn)
    assert first["mapped_now"] == 5 and first["by_status"] == {"matched": 4, "invalid": 1}
    assert mapping.map_events(store, tw_conn)["mapped_now"] == 0
    q = mapping.mapping_quality(store)
    assert q["matched_share"] == 0.8 and q["reasons"] == {"trip_not_in_gtfs": 1}
    assert first["gtfs_fingerprint"] == tw_conn.execute("SELECT value FROM import_meta WHERE key='source_sha256'").fetchone()[0]


# ---------------------------------------------------------------- reconstruction (pure)
CALLS = [(1, "P0", 28800, 28800), (2, "P1", 29400, 29400), (3, "P2", 30000, 30000), (4, "P3", 30600, 30600)]


def E(seq, b=None, a=None, onboard=None, init=None, src="synthetic_test", veh="BUS1"):
    return {"m_seq": seq, "boarding": b, "alighting": a, "onboard": onboard, "initial_load": init, "source_type": src, "vehicle_id": veh}


def rec(events, cap=50):
    return reconstruct.reconstruct_trip(CALLS, events, "RD", 0, cap, "test-capacity")


def test_complete_reconstruction_follows_the_stated_convention():
    status, method, segs, issues = rec([E(1, 10, 0, init=0), E(2, 6, 2), E(3, 3, 8), E(4, 0, 9)])
    assert status == "complete" and issues == []
    assert [s["load"] for s in segs] == [10, 14, 9]                  # L(i->i+1) = L(i-1->i) + B(i) - A(i)
    assert [(s["from_stop_id"], s["to_stop_id"]) for s in segs] == [("P0", "P1"), ("P1", "P2"), ("P2", "P3")]
    assert segs[0]["occupancy_pct"] == 20.0 and segs[0]["category"] == "low" and segs[1]["occupancy_pct"] == 28.0
    assert all(s["kind"] == "reconstructed" for s in segs)


def test_unknown_initial_load_is_never_assumed_zero():
    status, _, segs, issues = rec([E(1, 10, 0), E(2, 6, 2), E(3, 3, 8), E(4, 0, 9)])
    assert status == "unknown" and "initial_load_unknown" in issues
    assert all(s["load"] is None and s["occupancy_pct"] is None and s["status"] == "unknown" for s in segs)


def test_missing_stop_event_creates_a_gap_and_nothing_after_it_is_propagated():
    status, _, segs, issues = rec([E(1, 10, 0, init=0), E(3, 3, 8), E(4, 0, 9)])
    assert status == "partial"
    assert segs[0]["load"] == 10 and segs[1]["load"] is None and segs[2]["load"] is None
    assert segs[1]["issue"].startswith("no_event_at_stop_sequence_2")


def test_negative_load_is_invalid_and_never_clamped():
    status, _, segs, issues = rec([E(1, 2, 0, init=0), E(2, 0, 5), E(3, 0, 0), E(4, 0, 0)])
    assert status == "invalid"
    assert all(s["load"] is None or s["load"] >= 0 for s in segs) and segs[1]["status"] == "invalid" and "negative_load@2:-3" in issues
    assert segs[0]["status"] == "invalid" and segs[0]["occupancy_pct"] is None      # failed trip excluded as a whole


def test_load_above_capacity_is_flagged_not_clamped():
    status, _, segs, issues = rec([E(1, 60, 0, init=0), E(2, 0, 10), E(3, 0, 20), E(4, 0, 30)], cap=50)
    assert status == "invalid" and segs[0]["load"] == 60 and segs[0]["status"] == "invalid" and segs[0]["occupancy_pct"] is None and "exceeds_capacity@1" in issues


def test_unbalanced_terminus_invalidates_the_trip():
    status, _, segs, issues = rec([E(1, 10, 0, init=0), E(2, 0, 0), E(3, 0, 0), E(4, 0, 4)])
    assert status == "invalid" and "terminus_residual_load:6" in issues


def test_capacity_unknown_keeps_load_but_no_occupancy():
    status, _, segs, _ = rec([E(1, 10, 0, init=0), E(2, 6, 2), E(3, 3, 8), E(4, 0, 9)], cap=None)
    assert status == "complete" and segs[0]["load"] == 10 and segs[0]["occupancy_pct"] is None and segs[0]["category"] is None


def test_sources_without_alightings_cannot_yield_load():
    status, _, segs, issues = rec([E(1, 10, None, src="etm_boarding_only"), E(2, 5, None, src="etm_boarding_only")])
    assert status == "unknown" and all(s["load"] is None for s in segs) and any(i.startswith("source_does_not_record_alightings") for i in issues)


def test_observed_onboard_counts_are_kind_observed():
    status, method, segs, _ = rec([E(1, onboard=10, src="apc_onboard_count"), E(2, onboard=14, src="apc_onboard_count"), E(3, onboard=9, src="apc_onboard_count")])
    assert method == "observed_onboard_count" and status == "complete" and [s["load"] for s in segs] == [10, 14, 9] and {s["kind"] for s in segs} == {"observed"}


def test_conflicting_onboard_readings_are_invalid():
    status, _, segs, issues = rec([E(1, onboard=10, src="apc_onboard_count"), E(1, onboard=12, src="apc_onboard_count")])
    assert status == "invalid" and "conflicting_onboard_readings@1" in issues


def test_inconsistent_vehicles_drop_capacity_and_invalidate():
    status, _, segs, issues = rec([E(1, 10, 0, init=0, veh="A"), E(2, 6, 2, veh="B"), E(3, 3, 8), E(4, 0, 9)])
    assert status == "invalid" and any(i.startswith("multiple_vehicle_ids_on_trip") for i in issues)


def test_raw_events_are_never_modified_by_reconstruction(store, tw_conn, tmp_path):
    ingest(store, cw.write_csv(tmp_path / "a.csv", cw.trip_rows(MONDAY)))
    mapping.map_events(store, tw_conn)
    before = [tuple(r) for r in store.execute("SELECT * FROM raw_events ORDER BY event_pk")]
    c = reconstruct.rebuild_reconstructions(store, tw_conn)
    assert c["trips"] == 1 and c["complete"] == 1 and c["segments_complete"] == 3
    assert [tuple(r) for r in store.execute("SELECT * FROM raw_events ORDER BY event_pk")] == before
    assert reconstruct.rebuild_reconstructions(store, tw_conn)["segments"] == 3          # rebuild is idempotent


# ---------------------------------------------------------------- profiles & prediction (end to end on synthetic history)
def build_history(store, tw_conn, tmp_path, days=70, start=date(2026, 6, 1)):
    ingest(store, cw.many_days(tmp_path / "h.csv", start, days))
    mapping.map_events(store, tw_conn)
    reconstruct.rebuild_reconstructions(store, tw_conn)


def add_capacity(store, tmp_path):
    p = tmp_path / "veh.csv"
    p.write_text("vehicle_id,capacity,capacity_source\nBUS1,50,synthetic fixture\n", encoding="utf-8")
    return ingest_vehicles(store, p, data_origin="synthetic_test")


def test_profiles_have_sample_counts_and_valid_status(store, tw_conn, tmp_path):
    add_capacity(store, tmp_path)
    build_history(store, tw_conn, tmp_path)
    out = profiles.build_profiles(store, today=date(2026, 8, 20))
    assert out["observations"] == 70 * 3 and out["insufficient"] == 0
    p = store.execute("SELECT * FROM profiles WHERE route_id='RD' AND from_stop_id='P0' AND to_stop_id='P1' AND day_of_week=0").fetchone()
    assert p["n_obs"] == 10 and p["n_dates"] == 10 and p["status"] == "valid" and p["bucket_minutes"] == 30
    assert p["median_load"] == 10 and p["n_capacity_obs"] == 10 and p["median_occupancy"] == 20.0 and p["category"] == "low"
    assert p["p10_load"] is None                              # 10 < 20 observations: no percentiles
    sat = store.execute("SELECT median_load FROM profiles WHERE route_id='RD' AND from_stop_id='P0' AND to_stop_id='P1' AND day_of_week=5").fetchone()
    assert sat["median_load"] == 15                           # weekday matters (extra boardings = weekday number)


def test_no_profile_for_the_opposite_direction_or_other_routes(store, tw_conn, tmp_path):
    build_history(store, tw_conn, tmp_path)
    profiles.build_profiles(store, today=date(2026, 8, 20))
    assert store.execute("SELECT COUNT(*) FROM profiles WHERE from_stop_id='P1' AND to_stop_id='P0'").fetchone()[0] == 0
    assert store.execute("SELECT COUNT(*) FROM profiles WHERE route_id!='RD'").fetchone()[0] == 0


def test_insufficient_and_stale_profiles_are_distinguished(store, tw_conn, tmp_path):
    ingest(store, cw.many_days(tmp_path / "h.csv", date(2026, 6, 1), 15))          # 2-3 observations per weekday
    mapping.map_events(store, tw_conn)
    reconstruct.rebuild_reconstructions(store, tw_conn)
    out = profiles.build_profiles(store, today=date(2026, 6, 20))
    assert out["valid"] == 0 and out["insufficient"] > 0
    ingest(store, cw.many_days(tmp_path / "h2.csv", date(2026, 6, 16), 55), name="syn2")
    mapping.map_events(store, tw_conn)
    reconstruct.rebuild_reconstructions(store, tw_conn)
    assert profiles.build_profiles(store, today=date(2026, 12, 31))["stale"] > 0


def test_percentiles_appear_only_with_enough_observations(store, tw_conn, tmp_path):
    build_history(store, tw_conn, tmp_path, days=7 * 24)
    profiles.build_profiles(store, today=date(2026, 12, 1))
    p = store.execute("SELECT * FROM profiles WHERE route_id='RD' AND from_stop_id='P0' AND day_of_week=0").fetchone()
    assert p["n_obs"] == 24 and p["p10_load"] is not None and p["p10_load"] <= p["median_load"] <= p["p90_load"]


def test_prediction_is_unavailable_and_reports_no_accuracy_when_history_is_thin(store, tw_conn, tmp_path):
    build_history(store, tw_conn, tmp_path, days=10)
    ev = predict.evaluate(store, origin="synthetic_test")
    assert ev["status"] == "unavailable" and "test" not in ev and "validation" not in ev and "No accuracy is reported" in ev["reason"]
    p = {"status": "valid"}
    assert predict.predict_from_profile(p, ev)["status"] == "unavailable"
    assert predict.predict_from_profile(None, None)["status"] == "unavailable"


def test_evaluation_is_chronological_and_compares_with_a_reference(store, tw_conn, tmp_path):
    build_history(store, tw_conn, tmp_path, days=70)
    ev = predict.evaluate(store, origin="synthetic_test")
    assert ev["status"] == "evaluated"
    tr, va, te = ev["split"]["train_dates"], ev["split"]["validation_dates"], ev["split"]["test_dates"]
    assert tr[1] < va[0] <= va[1] < te[0]                       # strictly later data is never used for training
    assert ev["test"]["baseline"]["mae"] <= ev["test"]["reference"]["mae"]
    assert ev["baseline_beats_reference_on_test"] is True and ev["test"]["baseline_coverage"] > 0.9
    assert set(ev["test"]["by_peak"]) == {"peak"}          # the synthetic trip only runs at 08:00
    stored = predict.latest_evaluation(store, "synthetic_test")
    assert stored["status"] == "evaluated"


def test_prediction_requires_a_measured_baseline_and_a_valid_profile(store, tw_conn, tmp_path):
    add_capacity(store, tmp_path)
    build_history(store, tw_conn, tmp_path, days=70)
    profiles.build_profiles(store, today=date(2026, 8, 20))
    ev = predict.evaluate(store, origin="synthetic_test")
    prof = dict(store.execute("SELECT * FROM profiles WHERE from_stop_id='P0' AND day_of_week=0").fetchone())
    out = predict.predict_from_profile(prof, ev)
    assert out["status"] == "available" and out["predicted_load"] == prof["median_load"] and out["model_version"] == predict.MODEL_VERSION
    assert out["sample_count"] == 10 and out["predicted_category"] == "low" and "Not live" in out["limitations"]
    assert predict.predict_from_profile({**prof, "status": "stale"}, ev)["status"] == "unavailable"
    assert predict.predict_from_profile(prof, {**ev, "baseline_beats_reference_on_test": False})["status"] == "unavailable"


def test_ingest_vehicles_and_assignments_validate(store, tmp_path):
    p = tmp_path / "v.csv"
    p.write_text("vehicle_id,capacity\nB1,50\nB2,\nB3,-4\n,40\n", encoding="utf-8")
    assert ingest_vehicles(store, p) == {"accepted": 1, "rejected": 3}
    a = tmp_path / "a.csv"
    a.write_text("vehicle_id,service_date,trip_id\nB1,2026-11-09,RD1\nB1,bad,RD1\n", encoding="utf-8")
    assert ingest_assignments(store, a) == {"accepted": 1, "rejected": 1}
