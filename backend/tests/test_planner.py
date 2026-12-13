"""Phase 5: journey engine on the SYNTHETIC transit world (tests/transit_world.py), where every answer is known."""
from __future__ import annotations

import base64
import json
from datetime import date

import pytest

from app.routing import service
from app.routing.config import DEFAULT_CONFIG, RoutingConfig, STRATEGIES
from app.routing.journey_id import decode_journey_id, encode_journey_id
from app.routing.model import BusLeg, Journey
from app.routing.ranking import balanced_score, dedupe, rank_all, remove_dominated, select
from app.routing.stop_index import get_stop_index
from app.routing.timeutil import to_datetime, to_gtfs, to_seconds
from app.routing.transfer import evaluate_transfer, walking_estimate
from tests.planner_validator import validate_journey
from tests.transit_world import ADDED_DATE, MONDAY

URL = "/api/v1/journeys/plan"


def search(conn, o, d, time="07:00:00", day=MONDAY, **kw):
    return service.search_journeys(conn, o, d, f"{day}T{time}", **kw)


def trips_of(resp):
    return [[l.trip_id for l in j.legs if l.type == "bus"] for j in resp.journeys]


# --- direct journeys ----------------------------------------------------------------------------------------------

class TestDirect:
    def test_valid_direct_journeys_come_from_real_trips_in_departure_order(self, tw_conn):
        r = search(tw_conn, "P0", "P3")
        assert r.status == "ok"
        assert trips_of(r) == [["RD1"], ["RD_SKIP"], ["RD2"]]
        first = r.journeys[0]
        assert (first.departure, first.arrival) == ("2026-11-09T08:00:00", "2026-11-09T08:30:00")
        assert first.metrics.transfers == 0 and first.metrics.duration_s == 1800
        assert first.legs[0].intermediate_stop_count == 2 and r.journeys[1].legs[0].intermediate_stop_count == 1

    def test_trip_pattern_is_authoritative_not_the_route_id(self, tw_conn):
        # RD_SKIP (same route RD) does not call at P1: it must not be offered for P0 -> P1
        r = search(tw_conn, "P0", "P1")
        assert trips_of(r) == [["RD1"], ["RD2"]]

    def test_reverse_direction_is_not_invented(self, tw_conn):
        assert [t for t in trips_of(search(tw_conn, "P3", "P0")) if "RD1" in t or "RD2" in t] == []
        assert trips_of(search(tw_conn, "P3", "P0")) == [["RREV"]]

    def test_destination_before_origin_on_every_trip_gives_empty_result(self, tw_conn):
        r = search(tw_conn, "P1", "P0", time="07:00:00", max_transfers=0)
        assert [t for t in trips_of(r) if t != ["RREV"]] == []

    def test_circular_route_goes_forward_only(self, tw_conn):
        assert trips_of(search(tw_conn, "Q0", "Q1")) == [["L1"]]          # Q0 -> Q1
        assert trips_of(search(tw_conn, "Q1", "Q0")) == [["L1"]]          # Q1 -> Q2 -> Q0 (the end of the loop)
        r = search(tw_conn, "Q2", "Q1")                                   # Q1 is BEFORE Q2 on the only trip
        assert r.status == "no_journeys" and r.journeys == []

    def test_repeated_stop_gives_one_journey_per_ride_and_the_ride_not_through_the_origin(self, tw_conn):
        r = search(tw_conn, "S0", "S3", max_transfers=0)
        assert len(r.journeys) == 1 and r.journeys[0].legs[0].intermediate_stop_count == 3
        r = search(tw_conn, "S2", "S1", max_transfers=0)                  # S2 then the SECOND call at S1
        assert len(r.journeys) == 1 and r.journeys[0].legs[0].board_sequence == 3 and r.journeys[0].legs[0].alight_sequence == 4
        # S0 -> S1 alights at the FIRST S1 (a loop is never ridden past its destination)
        j = search(tw_conn, "S0", "S1", max_transfers=0).journeys[0]
        assert j.legs[0].alight_sequence == 2

    def test_no_duplicate_journeys(self, tw_conn):
        for o, d in [("P0", "P3"), ("T0", "TD"), ("S0", "S3"), ("Q0", "Q1")]:
            ids = [j.id for j in search(tw_conn, o, d).journeys]
            assert len(ids) == len(set(ids))

    def test_boarding_and_alighting_restrictions_are_respected(self, tw_conn):
        assert search(tw_conn, "R0", "R2", max_transfers=0).journeys == []   # no boarding at R0, no alighting at R2
        assert trips_of(search(tw_conn, "R1", "R2", max_transfers=0)) == [["RQ1"]]

    def test_stop_with_no_service_has_an_honest_empty_result(self, tw_conn):
        r = search(tw_conn, "LONELY", "P3")
        assert r.status == "no_journeys" and r.journeys == [] and r.rankings["fastest"] == [] and r.best == {}


# --- transfers ----------------------------------------------------------------------------------------------------

def _leg(trip, route, board, alight, dep, arr, bseq=1, aseq=2):
    return BusLeg(trip, route, board, alight, bseq, aseq, to_seconds(dep), to_seconds(arr))


class TestTransferFeasibility:
    @pytest.fixture
    def stops(self, tw_conn):
        return get_stop_index(tw_conn)

    def test_same_stop_with_enough_time(self, stops):
        t, why = evaluate_transfer(_leg("a", "A", "T0", "X", "08:00:00", "08:20:00"), _leg("b", "B", "X", "TD", "08:30:00", "08:50:00"), stops, DEFAULT_CONFIG)
        assert why is None and t.kind == "same_stop" and t.walking_m == 0 and t.wait_s == 600 and t.slack_s == 600 - 180

    def test_minimum_transfer_time_is_inclusive(self, stops):
        ok, _ = evaluate_transfer(_leg("a", "A", "T0", "X", "08:00:00", "08:20:00"), _leg("b", "B", "X", "TD", "08:23:00", "08:43:00"), stops, DEFAULT_CONFIG)
        assert ok is not None and ok.slack_s == 0
        bad, why = evaluate_transfer(_leg("a", "A", "T0", "X", "08:00:00", "08:20:00"), _leg("b", "B", "X", "TD", "08:22:59", "08:43:00"), stops, DEFAULT_CONFIG)
        assert bad is None and why == "insufficient_transfer_time"

    def test_walking_transfer_between_two_close_stops(self, stops):
        t, why = evaluate_transfer(_leg("a", "A", "T0", "W1", "08:00:00", "08:20:00"), _leg("b", "B", "W2", "TD", "08:30:00", "08:50:00"), stops, DEFAULT_CONFIG)
        assert why is None and t.kind == "walk" and 140 <= t.straight_line_m <= 160
        assert t.walking_m == round(t.straight_line_m * 1.3) and t.walking_s == round(t.walking_m / 1.2)

    def test_walk_that_leaves_too_little_time_is_rejected(self, stops):
        _, why = evaluate_transfer(_leg("a", "A", "T0", "W1", "08:00:00", "08:20:00"), _leg("b", "B", "W2", "TD", "08:23:00", "08:43:00"), stops, DEFAULT_CONFIG)
        assert why == "insufficient_transfer_time"

    def test_stops_too_far_apart_are_not_a_transfer(self, stops):
        _, why = evaluate_transfer(_leg("a", "A", "T0", "W1", "08:00:00", "08:20:00"), _leg("b", "B", "W3", "TD", "08:30:00", "08:50:00"), stops, DEFAULT_CONFIG)
        assert why == "walk_too_far"

    def test_identical_names_do_not_make_a_transfer(self, stops):
        assert stops.get("N1")[0] == stops.get("N2")[0]
        _, why = evaluate_transfer(_leg("a", "A", "T0", "N1", "08:00:00", "08:20:00"), _leg("b", "B", "N2", "TD", "08:40:00", "09:00:00"), stops, DEFAULT_CONFIG)
        assert why == "walk_too_far"

    def test_waiting_cap_same_trip_and_same_route(self, stops):
        a = _leg("a", "A", "T0", "X", "08:00:00", "08:20:00")
        assert evaluate_transfer(a, _leg("b", "B", "X", "TD", "09:30:00", "09:50:00"), stops, DEFAULT_CONFIG)[1] == "wait_too_long"
        assert evaluate_transfer(a, _leg("a", "B", "X", "TD", "08:30:00", "08:50:00"), stops, DEFAULT_CONFIG)[1] == "same_trip"
        assert evaluate_transfer(a, _leg("b", "A", "X", "TD", "08:30:00", "08:50:00"), stops, DEFAULT_CONFIG)[1] == "same_route"

    def test_every_value_comes_from_the_central_config(self, stops):
        strict = RoutingConfig(min_transfer_time_s=900)
        _, why = evaluate_transfer(_leg("a", "A", "T0", "X", "08:00:00", "08:20:00"), _leg("b", "B", "X", "TD", "08:30:00", "08:50:00"), stops, strict)
        assert why == "insufficient_transfer_time"
        assert walking_estimate(100.0, RoutingConfig(walk_circuity_factor=2.0, walking_speed_mps=1.0)) == (200, 200)


class TestTransferSearch:
    def test_one_transfer_journey_is_found_and_infeasible_ones_are_not(self, tw_conn):
        r = search(tw_conn, "T0", "TD")
        assert r.status == "ok"
        used = {t for trips in trips_of(r) for t in trips}
        assert "TA1" in used or "WA1" in used
        assert not used & {"TC_TOO_SOON", "WC_FAR", "WD_TIGHT", "NA1", "NB1"}
        for j in r.journeys:
            assert j.metrics.transfers == 1 and [l.type for l in j.legs] == ["bus", "transfer", "bus"]

    def test_walking_connection_is_found_by_search_when_it_is_the_only_option(self, tw_conn):
        r = search(tw_conn, "U0", "TD")
        assert trips_of(r) == [["UA1", "WB_OK"]]                    # WC_FAR (600 m away) and WD_TIGHT (3 min) are rejected
        j = r.journeys[0]
        walk = j.legs[1]
        assert walk.kind == "walk" and walk.from_stop.stop_id == "W1" and walk.to_stop.stop_id == "W2"
        assert walk.walking_distance_m == j.metrics.walking_m and 150 < walk.walking_distance_m < 250
        assert walk.distance_basis == "straight_line_estimate"
        assert j.metrics.waiting_s == walk.wait_duration_s == 600 - walk.walking_duration_s
        assert any("walking" in w for w in j.warnings)

    def test_tight_transfer_is_flagged_but_still_feasible(self, tw_conn):
        j = next(j for j in search(tw_conn, "T0", "TD").journeys if j.legs[2].trip_id == "TE_EDGE")
        assert j.legs[1].slack_s == 0 and any("Tight transfer" in w for w in j.warnings)

    def test_walking_transfer_appears_with_estimate_and_warning(self, tw_conn):
        # a world position where only the walk connection exists: ask for the first-leg-only trip WA1 explicitly via detail id
        from app.routing.service import load_journey
        stops = get_stop_index(tw_conn)
        legs = (BusLeg("WA1", "WA", "T0", "W1", 1, 2, to_seconds("08:00:00"), to_seconds("08:20:00")),
                BusLeg("WB_OK", "WB", "W2", "TD", 1, 2, to_seconds("08:30:00"), to_seconds("08:50:00")))
        j = load_journey(tw_conn, encode_journey_id(Journey(date.fromisoformat(MONDAY), legs)), stops, DEFAULT_CONFIG)
        assert j.transfers[0].kind == "walk" and j.walking_m > 0 and j.waiting_s == 600 - j.transfers[0].walking_s

    def test_no_transfer_search_when_max_transfers_is_zero(self, tw_conn):
        assert search(tw_conn, "T0", "TD", max_transfers=0).status == "no_journeys"

    def test_same_name_stops_do_not_connect(self, tw_conn):
        r = search(tw_conn, "N1", "TD")
        assert r.status == "no_journeys"          # N1 has no onward trip; "Central" at N2 is another place
        r = search(tw_conn, "T0", "N2")
        assert r.status == "no_journeys"          # NA1 ends at N1; NB1 starts at N2, 2 km away

    def test_every_returned_journey_is_valid_by_independent_check(self, tw_conn):
        stops = ["U0", "P0", "P1", "P2", "P3", "Q0", "Q1", "Q2", "S0", "S1", "S2", "S3", "T0", "X", "TD", "W1", "W2", "W3", "N1", "N2",
                 "R0", "R1", "R2", "M0", "M1", "C0", "C1"]
        checked = 0
        for o in stops:
            for d in stops:
                if o == d:
                    continue
                for t in ("00:10:00", "07:30:00", "08:12:00", "08:30:00", "09:05:00", "23:30:00"):
                    r = search(tw_conn, o, d, time=t)
                    for j in r.journeys:
                        probs = validate_journey(tw_conn, json.loads(j.model_dump_json(exclude_none=True)))
                        assert probs == [], (o, d, t, j.id, probs)
                        checked += 1
        assert checked > 80


# --- time and service days ----------------------------------------------------------------------------------------

class TestTime:
    def test_gtfs_hours_above_24_are_service_day_seconds(self):
        assert to_seconds("25:10:00") == 90_600 and to_gtfs(90_600) == "25:10:00"
        assert to_datetime(date(2026, 11, 9), 90_600).isoformat() == "2026-11-10T01:10:00"

    def test_journey_crossing_midnight_arrives_on_the_next_calendar_day(self, tw_conn):
        r = search(tw_conn, "M0", "M1", time="23:30:00")
        late = r.journeys[0]
        assert (late.departure, late.arrival) == ("2026-11-09T23:50:00", "2026-11-10T00:20:00") and late.service_date == MONDAY

    def test_after_midnight_trip_of_the_previous_service_day_is_found(self, tw_conn):
        # Tuesday 00:00: M_EARLY is 24:05 of service day MONDAY, i.e. it departs 00:05 on Tuesday. M_LATE of Tuesday (23:50)
        # is outside the default 2 h window.
        r = search(tw_conn, "M0", "M1", time="00:00:00", day=ADDED_DATE)
        assert [(j.departure, j.arrival, j.service_date) for j in r.journeys] == [("2026-11-10T00:05:00", "2026-11-10T00:35:00", MONDAY)]
        wide = search(tw_conn, "M0", "M1", time="00:00:00", day=ADDED_DATE, window_minutes=240)
        assert len(wide.journeys) == 1
        late_start = search(tw_conn, "M0", "M1", time="00:10:00", day=ADDED_DATE, window_minutes=60)
        assert late_start.status == "no_journeys"

    def test_calendar_and_calendar_date_exceptions(self, tw_conn):
        monday = search(tw_conn, "C0", "C1", time="09:00:00", day=MONDAY, window_minutes=240)
        assert trips_of(monday) == [["CMON"]]                           # S2 is not added on Monday
        tuesday = search(tw_conn, "C0", "C1", time="09:00:00", day=ADDED_DATE, window_minutes=240)
        assert trips_of(tuesday) == [["CADD"]]                          # SMON is Monday-only; S2 added by calendar_dates

    def test_no_service_on_a_date_is_reported_as_such(self, tw_conn):
        r = search(tw_conn, "P0", "P3", day="2041-03-01")
        assert r.status == "no_service" and "no active service" in r.message and r.journeys == []

    def test_search_window_bounds_which_departures_are_considered(self, tw_conn):
        short = search(tw_conn, "P0", "P3", time="07:00:00", window_minutes=60)
        assert [j.departure[11:16] for j in short.journeys] == ["08:00"]
        assert search(tw_conn, "P0", "P3", time="08:01:00", window_minutes=5).status == "no_journeys"


# --- validation / errors -------------------------------------------------------------------------------------------

class TestApiValidation:
    def test_search_response_schema(self, tw_client):
        r = tw_client.get(URL, params={"origin_stop_id": "T0", "destination_stop_id": "TD", "departure": f"{MONDAY}T07:00:00"})
        assert r.status_code == 200
        body = r.json()
        assert set(body) >= {"status", "query", "origin", "destination", "journeys", "rankings", "best", "meta", "notices"}
        assert set(body["rankings"]) == set(STRATEGIES) and set(body["best"]) == set(STRATEGIES)
        assert body["meta"]["crowd"] == "NOT_AVAILABLE" and body["meta"]["realtime"] is False
        j = body["journeys"][0]
        assert j["id"].startswith("j1.") and j["valid"] is True and j["schedule_basis"] == "static_gtfs_schedule"
        assert set(j["metrics"]) == {"duration_s", "in_vehicle_s", "waiting_s", "walking_m", "walking_s", "transfers", "route_count",
                                     "leg_count", "wait_before_departure_s"}
        bus = next(l for l in j["legs"] if l["type"] == "bus")
        assert {"route", "trip_id", "board", "alight", "departure", "arrival", "intermediate_stop_count"} <= set(bus)
        assert "occupancy" not in json.dumps(body).lower()      # no crowd/occupancy value of any kind

    @pytest.mark.parametrize("params,status,code", [
        ({"origin_stop_id": "NOPE", "destination_stop_id": "P3"}, 404, "stop_not_found"),
        ({"origin_stop_id": "P0", "destination_stop_id": "NOPE"}, 404, "stop_not_found"),
        ({"origin_stop_id": "P0", "destination_stop_id": "P0"}, 400, "same_stop"),
        ({"origin_stop_id": "P0", "destination_stop_id": "P3", "departure": "tomorrow"}, 400, "invalid_departure"),
        ({"origin_stop_id": "P0", "destination_stop_id": "P3", "departure": "2026-11-09T08:00:00+05:30"}, 400, "invalid_departure"),
        ({"origin_stop_id": "P0", "destination_stop_id": "P3", "mode": "arrive_by"}, 422, "unsupported_mode"),
        ({"origin_stop_id": "P0", "destination_stop_id": "P3", "max_transfers": 2}, 422, None),
        ({"origin_stop_id": "P0", "destination_stop_id": "P3", "max_results": 31}, 422, None),
        ({"origin_stop_id": "P0", "destination_stop_id": "P3", "window_minutes": 1}, 422, None),
        ({"origin_stop_id": "P0"}, 422, None),
    ])
    def test_invalid_requests(self, tw_client, params, status, code):
        params = {"departure": f"{MONDAY}T08:00:00", **params}
        r = tw_client.get(URL, params=params)
        assert r.status_code == status, r.text
        if code:
            assert r.json()["error"]["code"] == code
        assert "Traceback" not in r.text and "sqlite" not in r.text.lower()

    def test_max_results_caps_the_list_but_keeps_every_strategy_best(self, tw_conn):
        r = search(tw_conn, "P0", "P3", max_results=1)
        assert len(r.journeys) == 1 and r.meta.compared_count == 3
        assert r.best["fastest"] == r.journeys[0].id

    def test_safety_cap_is_reported_not_hidden(self, tw_conn):
        r = search(tw_conn, "P0", "P3", cfg=RoutingConfig(max_first_leg_rows=2))
        assert r.meta.truncated is True

    def test_config_endpoint_documents_limits_and_the_transfer_model(self, tw_client):
        body = tw_client.get(f"{URL}/config").json()
        assert body["supported_modes"] == ["depart_at"] and "arrive_by" in body["unsupported_modes"]
        assert body["max_transfers"] == 1 and body["transfer_model"]["min_transfer_time_s"] == 180


# --- ranking ------------------------------------------------------------------------------------------------------

def J(trip, dep, arr, transfers=0, walk_m=0, d="2026-11-09"):
    legs = [BusLeg(f"{trip}{i}", f"R{trip}{i}", "A", "B", 1, 2, to_seconds(dep), to_seconds(arr)) for i in range(transfers + 1)]
    from app.routing.model import Transfer
    ts = tuple(Transfer("walk" if walk_m else "same_stop", "B", "C", walk_m / 1.3, walk_m, round(walk_m / 1.2), 600, 600 - round(walk_m / 1.2), 400)
               for _ in range(transfers))
    return Journey(date.fromisoformat(d), (legs[0],) if not transfers else (BusLeg(f"{trip}a", "Ra", "A", "B", 1, 2, to_seconds(dep), to_seconds(arr) - 1200),
                                                                         BusLeg(f"{trip}b", "Rb", "C", "D", 1, 2, to_seconds(arr) - 600, to_seconds(arr))), ts)


class TestRanking:
    def test_strategies_and_determinism(self):
        direct_slow = J("s", "08:00:00", "09:30:00")                       # 90 min, direct
        transfer_fast = J("f", "08:00:00", "08:50:00", transfers=1)        # 50 min, 1 transfer
        walking = J("w", "08:00:00", "08:55:00", transfers=1, walk_m=300)  # 55 min, 1 transfer + walking
        cands = [direct_slow, transfer_fast, walking]
        ranks = rank_all(cands, DEFAULT_CONFIG)
        assert ranks["fastest"][0] is transfer_fast
        assert ranks["fewest_transfers"][0] is direct_slow
        assert ranks["least_walking"][0] in (direct_slow, transfer_fast) and ranks["least_walking"][-1] is walking
        assert ranks["earliest_arrival"][0] is transfer_fast
        assert ranks["balanced"][0] is transfer_fast                       # 50 + 10 = 60 < 90
        assert balanced_score(transfer_fast, DEFAULT_CONFIG) == 3000 + 600
        for order in (cands, cands[::-1], [cands[1], cands[2], cands[0]]):
            assert [j.key for j in rank_all(order, DEFAULT_CONFIG)["fastest"]] == [j.key for j in ranks["fastest"]]

    def test_dominated_journeys_are_removed_and_the_pareto_set_kept(self):
        good = J("g", "08:10:00", "09:00:00")
        worse = J("x", "08:00:00", "09:10:00", transfers=1)               # leaves earlier, arrives later, more transfers
        tradeoff = J("t", "07:50:00", "08:55:00", transfers=1)            # leaves earlier but arrives earlier: kept
        kept = remove_dominated([good, worse, tradeoff])
        assert worse not in kept and good in kept and tradeoff in kept

    def test_identical_journeys_are_deduplicated(self):
        a = J("a", "08:00:00", "09:00:00")
        assert len(dedupe([a, a, J("a", "08:00:00", "09:00:00")])) == 1

    def test_selection_always_contains_each_strategys_best_and_is_in_departure_order(self):
        cands = [J(str(i), f"08:{i:02d}:00", f"09:{i + 5:02d}:00") for i in range(0, 40, 4)] + [J("fast", "08:03:00", "08:30:00", transfers=1)]
        ranks = rank_all(cands, DEFAULT_CONFIG)
        chosen = select(cands, ranks, 4, DEFAULT_CONFIG)
        assert len(chosen) == 4 and {r[0].key for r in ranks.values()} <= {c.key for c in chosen}
        assert [c.dep_s for c in chosen] == sorted(c.dep_s for c in chosen)

    def test_labels_name_the_best_of_the_compared_set(self, tw_conn):
        r = search(tw_conn, "P0", "P3")
        fastest = min(r.journeys, key=lambda j: j.metrics.duration_s)
        assert "fastest" in next(j for j in r.journeys if j.id == r.best["fastest"]).labels
        assert next(j for j in r.journeys if j.id == r.best["fastest"]).metrics.duration_s == fastest.metrics.duration_s
        assert all(j.ranks["fastest"] >= 1 for j in r.journeys)

    def test_search_is_deterministic(self, tw_conn):
        def snap(r):
            d = json.loads(r.model_dump_json()); d["meta"].pop("elapsed_ms"); return d
        assert snap(search(tw_conn, "T0", "TD")) == snap(search(tw_conn, "T0", "TD"))
        assert snap(search(tw_conn, "P0", "P3")) == snap(search(tw_conn, "P0", "P3"))


# --- journey detail / ids -----------------------------------------------------------------------------------------

class TestDetail:
    def _search_ids(self, client, o, d, t="07:00:00"):
        body = client.get(URL, params={"origin_stop_id": o, "destination_stop_id": d, "departure": f"{MONDAY}T{t}"}).json()
        return body

    def test_detail_matches_the_search_result_exactly(self, tw_client, tw_conn):
        for o, d in [("P0", "P3"), ("T0", "TD"), ("S0", "S3"), ("Q1", "Q0")]:
            body = self._search_ids(tw_client, o, d)
            for j in body["journeys"]:
                det = tw_client.get(f"{URL}/{j['id']}")
                assert det.status_code == 200, det.text
                dj = det.json()
                for key in ("id", "service_date", "departure", "arrival", "origin", "destination"):
                    assert dj[key] == j[key]
                assert dj["metrics"]["duration_s"] == j["metrics"]["duration_s"] and dj["metrics"]["walking_m"] == j["metrics"]["walking_m"]
                assert [l["type"] for l in dj["legs"]] == [l["type"] for l in j["legs"]]
                for a, b in zip(dj["legs"], j["legs"]):
                    if a["type"] == "bus":
                        assert (a["trip_id"], a["departure"], a["arrival"], a["intermediate_stop_count"]) == (b["trip_id"], b["departure"], b["arrival"], b["intermediate_stop_count"])
                        assert [s["role"] for s in a["stops"]][0] == "board" and a["stops"][-1]["role"] == "alight"
                        assert a["stops"][0]["stop_id"] == a["board"]["stop_id"] and a["stops"][-1]["stop_id"] == a["alight"]["stop_id"]
                        assert [s["stop_sequence"] for s in a["stops"]] == sorted(s["stop_sequence"] for s in a["stops"])
                assert validate_journey(tw_conn, dj) == []
                assert dj["checks"]

    def test_geometry_comes_from_the_real_shape_of_each_leg(self, tw_client):
        j = self._search_ids(tw_client, "P0", "P3")["journeys"][0]
        leg = tw_client.get(f"{URL}/{j['id']}").json()["legs"][0]
        assert leg["geometry"]["status"] == "ok" and leg["geometry"]["data_basis"] == "gtfs_shape"
        coords = leg["geometry"]["coordinates"]
        assert coords[0][0] == pytest.approx(leg["board"]["stop_lon"], abs=2e-4) and coords[-1][0] == pytest.approx(leg["alight"]["stop_lon"], abs=2e-4)
        assert len(coords) >= 2

    def test_transfer_journey_geometry_belongs_to_each_leg_and_walking_has_none(self, tw_client):
        j = self._search_ids(tw_client, "T0", "TD")["journeys"][0]
        d = tw_client.get(f"{URL}/{j['id']}").json()
        bus = [l for l in d["legs"] if l["type"] == "bus"]
        assert d["geometry_status"] == "ok" and len(bus) == 2
        assert bus[0]["geometry"]["coordinates"][-1][0] == pytest.approx(bus[0]["alight"]["stop_lon"], abs=2e-4)
        assert bus[1]["geometry"]["coordinates"][0][0] == pytest.approx(bus[1]["board"]["stop_lon"], abs=2e-4)
        transfer = next(l for l in d["legs"] if l["type"] == "transfer")
        assert transfer["geometry"]["status"] == "not_applicable" and transfer["geometry"]["coordinates"] == []

    def test_missing_geometry_is_reported_and_never_replaced_by_a_straight_line(self, tw_client):
        j = self._search_ids(tw_client, "S0", "S3")["journeys"][0]          # RS1 has no shape in the world
        d = tw_client.get(f"{URL}/{j['id']}").json()
        assert d["legs"][0]["geometry"]["status"] == "no_shape" and d["legs"][0]["geometry"].get("coordinates", []) == []
        assert d["geometry_status"] == "unavailable"

    def test_geometry_can_be_skipped(self, tw_client):
        j = self._search_ids(tw_client, "P0", "P3")["journeys"][0]
        d = tw_client.get(f"{URL}/{j['id']}", params={"geometry": "false"}).json()
        assert d["legs"][0]["geometry"]["status"] == "not_requested" and d["geometry_status"] == "not_requested"

    def _id(self, payload):
        return "j1." + base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")

    @pytest.mark.parametrize("bad", ["", "abc", "j1.", "j1.!!!", "j1." + "A" * 700])
    def test_malformed_ids_are_client_errors(self, tw_client, bad):
        r = tw_client.get(f"{URL}/{bad}" if bad else URL + "/x")
        assert r.status_code in (400, 404, 422)

    def test_forged_ids_are_rejected_by_revalidation(self, tw_client):
        cases = [
            ([MONDAY, ["NOPE_TRIP", 1, 2]], 404, "journey_not_found"),
            ([MONDAY, ["RD1", 3, 2]], 400, "invalid_journey_id"),                      # alight before board
            ([MONDAY, ["RD1", 1, 99]], 404, "journey_not_found"),                      # call does not exist
            ([ADDED_DATE, ["CMON", 1, 2]], 422, "journey_not_operating"),              # Monday-only trip on a Tuesday
            ([MONDAY, ["TA1", 1, 2], ["TC_TOO_SOON", 1, 2]], 422, "journey_invalid"),   # transfer with 1 minute
            ([MONDAY, ["TA1", 1, 2], ["NB1", 1, 2]], 422, "journey_invalid"),           # 2 km apart
            ([MONDAY, ["RS1", 1, 4]], 422, "journey_invalid"),                          # S0 ... S1 ... S1: passes through alighting stop
            ([MONDAY, ["RP1", 1, 2]], 422, "journey_invalid"),                          # no boarding at R0
        ]
        for payload, status, code in cases:
            r = tw_client.get(f"{URL}/{self._id(payload)}")
            assert (r.status_code, r.json()["error"]["code"]) == (status, code), (payload, r.text)

    def test_id_round_trip(self, tw_conn):
        j = search(tw_conn, "T0", "TD").journeys[0]
        sd, parts = decode_journey_id(j.id)
        assert sd.isoformat() == MONDAY and [p[0] for p in parts] == [l.trip_id for l in j.legs if l.type == "bus"]


class TestLegacyEndpointUntouched:
    def test_phase4_direct_endpoint_still_answers(self, tw_client):
        r = tw_client.get("/api/v1/journeys", params={"origin_stop_id": "P0", "destination_stop_id": "P3", "departure": f"{MONDAY}T07:00:00"})
        assert r.status_code == 200 and r.json()["mode"] == "direct_only" and len(r.json()["items"]) == 3
