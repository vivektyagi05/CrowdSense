"""Phase 5 integration tests against the REAL imported Delhi GTFS (backend/data/crowdsense.sqlite3, read-only).
Skipped when the database has not been imported. Every journey is checked by the independent validator."""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import connect
from app.main import create_app
from tests.conftest import REAL_DB
from tests.planner_validator import validate_journey

pytestmark = pytest.mark.skipif(not REAL_DB.exists(), reason="real Delhi database not imported (python -m scripts.import_gtfs)")

DATE = "2026-11-11"           # the feed has one daily service: every date inside its calendar behaves alike
# (origin, destination) pairs used throughout: nearby, long, many-route, transfer-needing, circular-ish. Ids are real stop ids.
PAIRS = [("106", "216"), ("271", "1046"), ("106", "1046"), ("216", "106"), ("4470", "1"), ("1", "4470")]


@pytest.fixture(scope="module")
def client():
    s = Settings.from_env({"APP_ENV": "test", "DATABASE_PATH": str(REAL_DB)})
    return TestClient(create_app(s), raise_server_exceptions=False)


@pytest.fixture(scope="module")
def conn():
    c = connect(REAL_DB, read_only=True)
    yield c
    c.close()


def plan(client, o, d, t="08:00:00", **kw):
    r = client.get("/api/v1/journeys/plan", params={"origin_stop_id": o, "destination_stop_id": d, "departure": f"{DATE}T{t}", **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_known_direct_pair_matches_the_legacy_direct_search(client):
    """106 -> 216: the legacy endpoint lists real direct departures; the planner must contain the same trips."""
    legacy = client.get("/api/v1/journeys", params={"origin_stop_id": "106", "destination_stop_id": "216", "departure": f"{DATE}T08:00:00", "limit": 30}).json()["items"]
    body = plan(client, "106", "216", window_minutes=240, max_results=30)
    direct_in_plan = {j["legs"][0]["trip_id"] for j in body["journeys"] if j["metrics"]["transfers"] == 0}
    assert direct_in_plan, "the pair has direct buses"
    legacy_trips = {i["trip_id"] for i in legacy}
    assert direct_in_plan <= legacy_trips          # nothing invented: every direct journey is a real direct trip


@pytest.mark.parametrize("o,d", PAIRS)
@pytest.mark.parametrize("t", ["06:30:00", "12:00:00", "23:20:00"])
def test_every_journey_is_valid_by_independent_check(client, conn, o, d, t):
    body = plan(client, o, d, t, window_minutes=240, max_results=30)
    for j in body["journeys"]:
        assert validate_journey(conn, j) == [], (o, d, t, j["id"])
        assert j["departure"] >= f"{DATE}T{t}"
    assert body["status"] in ("ok", "no_journeys")


def test_detail_geometry_and_stops_are_real_for_direct_and_transfer_journeys(client, conn):
    seen_direct = seen_transfer = False
    for o, d in PAIRS:
        for j in plan(client, o, d, "08:00:00", max_results=12)["journeys"]:
            if j["metrics"]["transfers"] == 0 and seen_direct or j["metrics"]["transfers"] == 1 and seen_transfer:
                continue
            det = client.get(f"/api/v1/journeys/plan/{j['id']}")
            assert det.status_code == 200, det.text
            dj = det.json()
            assert validate_journey(conn, dj) == []
            for leg in (l for l in dj["legs"] if l["type"] == "bus"):
                known = {r[0] for r in conn.execute("SELECT stop_id FROM stop_times WHERE trip_id=? AND stop_sequence BETWEEN ? AND ?",
                                                    (leg["trip_id"], leg["board_sequence"], leg["alight_sequence"]))}
                assert {s["stop_id"] for s in leg["stops"]} == known
                assert leg["geometry"]["status"] in ("ok", "unreliable_projection", "no_shape")
                if leg["geometry"]["status"] == "ok":
                    c = leg["geometry"]["coordinates"]
                    assert len(c) >= 2 and all(24 < p[1] < 31 and 75 < p[0] < 79 for p in c)
            seen_direct |= j["metrics"]["transfers"] == 0
            seen_transfer |= j["metrics"]["transfers"] == 1
    assert seen_direct and seen_transfer


def test_a_transfer_is_offered_for_a_pair_with_no_direct_bus(client, conn):
    found = None
    for o, d in [("271", "1046"), ("106", "1046"), ("4470", "1"), ("1", "4470"), ("216", "106")]:
        body = plan(client, o, d, "08:00:00", window_minutes=240, max_results=30)
        if body["status"] == "ok" and all(j["metrics"]["transfers"] == 1 for j in body["journeys"]):
            found = body
            break
    if found is None:
        pytest.skip("no transfer-only pair among the sampled pairs in this feed")
    j = found["journeys"][0]
    assert [l["type"] for l in j["legs"]] == ["bus", "transfer", "bus"] and validate_journey(conn, j) == []


def test_same_name_stops_are_never_merged(conn):
    """Real feed: stops sharing a name but not a location. A transfer between them must be rejected by distance."""
    row = conn.execute("SELECT a.stop_id, b.stop_id, a.stop_name FROM stops a JOIN stops b ON a.stop_name = b.stop_name AND a.stop_id < b.stop_id "
                       "WHERE abs(a.stop_lat - b.stop_lat) > 0.01 LIMIT 1").fetchone()
    assert row is not None, "the feed has far-apart stops with the same name"
    from app.routing.stop_index import get_stop_index
    near = {o for o, _ in get_stop_index(conn).within(row[0], 400)}
    assert row[1] not in near


def test_results_are_deterministic_across_requests(client):
    def snap(b):
        b["meta"].pop("elapsed_ms")
        return json.dumps(b, sort_keys=True)
    assert snap(plan(client, "106", "1046", "09:00:00")) == snap(plan(client, "106", "1046", "09:00:00"))


def test_ranking_labels_are_consistent_with_the_compared_set(client):
    body = plan(client, "106", "216", "08:00:00", window_minutes=240, max_results=30)
    by_id = {j["id"]: j for j in body["journeys"]}
    fastest = by_id[body["best"]["fastest"]]
    assert fastest["metrics"]["duration_s"] == min(j["metrics"]["duration_s"] for j in body["journeys"])
    fewest = by_id[body["best"]["fewest_transfers"]]
    assert fewest["metrics"]["transfers"] == min(j["metrics"]["transfers"] for j in body["journeys"])


def test_service_day_overflow_after_midnight_is_found(client, conn):
    """GTFS times reach 28:53:54 in this feed: a 00:10 search must include trips of the PREVIOUS service day."""
    late = conn.execute("SELECT a.stop_id, b.stop_id FROM stop_times a JOIN stop_times b ON a.trip_id = b.trip_id AND b.stop_sequence = a.stop_sequence + 1 "
                        "WHERE a.departure_time >= '24:10:00' AND a.departure_time < '24:40:00' AND a.stop_id != b.stop_id LIMIT 1").fetchone()
    assert late is not None
    body = plan(client, late[0], late[1], "00:05:00", window_minutes=60, max_transfers=0)
    assert body["status"] == "ok"
    prev = [j for j in body["journeys"] if j["service_date"] == "2026-11-10"]
    assert prev and all(j["departure"].startswith(f"{DATE}T00:") for j in prev)


def test_latency_budget(client):
    plan(client, "106", "216")                      # warm the stop index and the page cache
    worst = 0.0
    for o, d in PAIRS:
        t0 = time.perf_counter()
        plan(client, o, d, "08:00:00", window_minutes=240, max_results=30)
        worst = max(worst, time.perf_counter() - t0)
    assert worst < 3.0, f"slowest warm search took {worst:.2f}s"
