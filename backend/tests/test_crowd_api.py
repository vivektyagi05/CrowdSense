"""Phase 6.7: crowd information on Phase 5 journeys. Passenger data here is SYNTHETIC test data over the synthetic transit world."""
from __future__ import annotations

import dataclasses
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.crowd import mapping, profiles, reconstruct
from app.crowd.ingest import ingest_events, ingest_vehicles
from app.crowd.store import create_store, open_store
from app.main import create_app
from tests import crowd_world as cw

PLAN = "/api/v1/journeys/plan"
Q = {"origin_stop_id": "P0", "destination_stop_id": "P3", "departure": "2026-11-09T07:00:00", "window_minutes": 180}


@pytest.fixture(scope="module")
def synthetic_store(transit_settings, tmp_path_factory):
    from app.db import connect
    path = tmp_path_factory.mktemp("crowdstore") / "crowd.sqlite3"
    create_store(path)
    conn = open_store(path, read_only=False)
    base = tmp_path_factory.mktemp("crowdcsv")
    ingest_events(conn, cw.many_days(base / "h.csv", date(2026, 6, 1), 70), source_name="syn", source_type="synthetic_test", data_origin="synthetic_test")
    (base / "v.csv").write_text("vehicle_id,capacity\nBUS1,50\n", encoding="utf-8")
    ingest_vehicles(conn, base / "v.csv", data_origin="synthetic_test")
    gtfs = connect(transit_settings.database_path, read_only=True)
    mapping.map_events(conn, gtfs)
    reconstruct.rebuild_reconstructions(conn, gtfs)
    gtfs.close()
    profiles.build_profiles(conn, today=date(2026, 8, 20))
    conn.close()
    return path


def client(transit_settings, crowd_path, allow=False) -> TestClient:
    s = dataclasses.replace(transit_settings, crowd_database_path=crowd_path, crowd_allow_synthetic=allow)
    return TestClient(create_app(s), raise_server_exceptions=False)


def by_trip(resp):
    return {j["legs"][0]["trip_id"]: j for j in resp.json()["journeys"] if len(j["legs"]) == 1}


def test_without_a_crowd_store_phase5_behaviour_is_unchanged(transit_settings, tmp_path):
    c = client(transit_settings, tmp_path / "does-not-exist.sqlite3")
    body = c.get(PLAN, params=Q).json()
    assert body["journeys"] and all(j["crowd"]["status"] == "NOT_AVAILABLE" for j in body["journeys"])
    assert body["meta"]["crowd"] == "NOT_AVAILABLE"
    assert any("Crowd levels are not available" in n for n in body["notices"])
    assert all(leg["crowd"]["status"] == "unavailable" for j in body["journeys"] for leg in j["legs"] if leg["type"] == "bus")
    assert body["journeys"][0]["crowd"]["reason"] == "ETM passenger data not connected."


def test_a_corrupt_crowd_store_never_breaks_journey_planning(transit_settings, tmp_path):
    bad = tmp_path / "crowd.sqlite3"
    bad.write_bytes(b"this is not a database")
    r = client(transit_settings, bad).get(PLAN, params=Q)
    assert r.status_code == 200 and r.json()["meta"]["crowd"] == "NOT_AVAILABLE"


def test_synthetic_data_is_invisible_to_passengers_by_default(transit_settings, synthetic_store):
    body = client(transit_settings, synthetic_store, allow=False).get(PLAN, params=Q).json()
    assert all(j["crowd"]["status"] == "NOT_AVAILABLE" for j in body["journeys"])


def test_crowd_is_per_directed_segment_never_route_wide(transit_settings, synthetic_store):
    c = client(transit_settings, synthetic_store, allow=True)
    resp = c.get(PLAN, params=Q)
    j = by_trip(resp)
    assert j["RD1"]["crowd"]["status"] == "AVAILABLE" and j["RD1"]["crowd"]["synthetic"] is True
    assert j["RD1"]["crowd"]["kinds"] == ["historical"]            # nothing is 'observed', 'live' or 'predicted' here
    assert j["RD2"]["crowd"]["status"] == "NOT_AVAILABLE"            # 09:00 bucket has no observations: nothing is borrowed from RD1
    assert j["RD_SKIP"]["crowd"]["status"] == "NOT_AVAILABLE"        # P0->P2 is a different directed segment pair
    assert "HISTORICAL" in " ".join(resp.json()["notices"]) and not any("Crowd levels are not available" in n for n in resp.json()["notices"])
    assert resp.json()["meta"]["crowd"] == "PARTIAL"


def test_detail_has_ordered_segments_with_status_and_sample_counts(transit_settings, synthetic_store):
    c = client(transit_settings, synthetic_store, allow=True)
    jid = by_trip(c.get(PLAN, params=Q))["RD1"]["id"]
    d = c.get(f"{PLAN}/{jid}", params={"geometry": "false"}).json()
    segs = d["legs"][0]["crowd"]["segments"]
    assert [(s["from_stop_id"], s["to_stop_id"]) for s in segs] == [("P0", "P1"), ("P1", "P2"), ("P2", "P3")]
    assert [s["median_load"] for s in segs] == [10, 14, 9]
    assert [s["occupancy_pct"] for s in segs] == [20.0, 28.0, 18.0] and {s["category"] for s in segs} == {"low"}
    assert all(s["kind"] == "historical" and s["sample_count"] == 10 and s["service_days"] == 10 and s["profile_status"] == "valid" for s in segs)
    assert all(s["explanation"].startswith("SYNTHETIC TEST DATA") and "Based on 10 observed trip(s)" in s["explanation"] for s in segs)
    assert d["crowd"]["highest_category"] == "low" and d["crowd"]["segments_available"] == 3 == d["crowd"]["segments_total"]


def test_direction_is_preserved(transit_settings, synthetic_store):
    c = client(transit_settings, synthetic_store, allow=True)
    body = c.get(PLAN, params={**Q, "origin_stop_id": "P3", "destination_stop_id": "P0"}).json()
    assert body["journeys"] and all(j["crowd"]["status"] == "NOT_AVAILABLE" for j in body["journeys"])     # RREV (P3->P0) has no history


def test_transfer_legs_are_evaluated_independently(transit_settings, synthetic_store):
    c = client(transit_settings, synthetic_store, allow=True)
    body = c.get(PLAN, params={"origin_stop_id": "T0", "destination_stop_id": "TD", "departure": "2026-11-09T07:30:00", "window_minutes": 60}).json()
    two_leg = [j for j in body["journeys"] if len([l for l in j["legs"] if l["type"] == "bus"]) == 2]
    assert two_leg
    for j in two_leg:
        assert j["crowd"]["status"] == "NOT_AVAILABLE"
        assert all(l["crowd"]["status"] == "unavailable" for l in j["legs"] if l["type"] == "bus")
        assert all("crowd" not in l for l in j["legs"] if l["type"] == "transfer")


def test_crowd_status_endpoint_reports_case_d_for_synthetic_only_store(transit_settings, synthetic_store, tmp_path):
    s = client(transit_settings, synthetic_store).get("/api/v1/crowd/status").json()
    assert s["case"] == "D" and s["real_events"] == 0 and s["synthetic_test_events"] == 280 and s["needs"]
    absent = client(transit_settings, tmp_path / "nope.sqlite3").get("/api/v1/crowd/status").json()
    assert absent["case"] == "D" and absent["store"] == "absent"


def test_profile_endpoint_and_config(transit_settings, synthetic_store):
    c = client(transit_settings, synthetic_store, allow=True)
    p = c.get("/api/v1/crowd/profile", params={"route_id": "RD", "from_stop_id": "P1", "to_stop_id": "P2", "service_date": "2026-11-09", "time": "08:10"}).json()
    assert p["kind"] == "historical" and p["n_obs"] == 10 and p["median_load"] == 14 and p["prediction"]["status"] == "unavailable"
    none = c.get("/api/v1/crowd/profile", params={"route_id": "RD", "from_stop_id": "P2", "to_stop_id": "P1", "service_date": "2026-11-09", "time": "08:10"}).json()
    assert none["kind"] == "unavailable" and none["profile_status"] == "none"
    hidden = client(transit_settings, synthetic_store, allow=False).get("/api/v1/crowd/profile", params={"route_id": "RD", "from_stop_id": "P1", "to_stop_id": "P2", "service_date": "2026-11-09", "time": "08:10"}).json()
    assert hidden["kind"] == "unavailable"
    cfg = c.get("/api/v1/crowd/config").json()
    assert cfg["thresholds_pct"]["moderate"] == [40.0, 70.0] and "provisional" in cfg["notes"]
    assert c.get("/api/v1/crowd/profile", params={"route_id": "RD"}).status_code == 422


def test_crowd_api_is_read_only(transit_settings, synthetic_store):
    c = client(transit_settings, synthetic_store)
    assert c.post("/api/v1/crowd/status").status_code in (405, 404)


def test_detail_segments_carry_their_own_real_geometry(transit_settings, synthetic_store):
    c = client(transit_settings, synthetic_store, allow=True)
    jid = by_trip(c.get(PLAN, params=Q))["RD1"]["id"]
    d = c.get(f"{PLAN}/{jid}").json()                       # geometry defaults to true
    leg = d["legs"][0]
    segs = leg["crowd"]["segments"]
    assert all(s["geometry"]["status"] == "ok" and len(s["geometry"]["coordinates"]) >= 2 for s in segs)
    # each segment line starts and ends at its own two stops (within the shape sampling), in travel order
    stop = {s["stop_id"]: (s["stop_lon"], s["stop_lat"]) for s in leg["stops"]}
    for s in segs:
        first, last = s["geometry"]["coordinates"][0], s["geometry"]["coordinates"][-1]
        assert abs(first[0] - stop[s["from_stop_id"]][0]) < 2e-3 and abs(last[0] - stop[s["to_stop_id"]][0]) < 2e-3
    # without geometry no segment geometry is computed
    d2 = c.get(f"{PLAN}/{jid}", params={"geometry": "false"}).json()
    assert all("geometry" not in s for s in d2["legs"][0]["crowd"]["segments"])
