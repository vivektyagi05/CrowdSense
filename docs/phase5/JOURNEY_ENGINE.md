# Phase 5 — Transit Journey Engine

What is implemented (not planned). Code: `backend/app/routing/`, API: `backend/app/api/planner.py`, schemas: `backend/app/schemas_planner.py`.

## 1. Audit summary (done before coding)

| Area | Finding |
|---|---|
| Data | Delhi GTFS: 6,812 stops, 2,554 routes, 65,322 trips, 2,385,381 stop_times. `calendar` has **one** daily service, **no** `calendar_dates`. Times reach `28:53:54`. `pickup_type`/`drop_off_type` columns exist. All trips have a `shape_id`. No `transfers.txt`, no `direction_id`, no usable headsigns. |
| Existing router | `GET /journeys` (Phase 3): *direct only*, SQL self-join on `stop_times`, one row per trip. Unchanged and still tested. |
| Reusable | `get_active_service_ids` (calendar engine), `get_leg_shape` (real shape slicing, RDP), `haversine_m`, stop search, `AppError` envelope, `/api/v1` conventions. |
| Indexes | `idx_stoptimes_stop_dep (stop_id, departure_time)` and the `(trip_id, stop_sequence)` key are sufficient: **no new index and no new derived table was needed.** |
| Schedule feasibility | The calendar is complete enough for scheduled (not real-time) planning. Because there is only one daily service, every date inside its range is served; the engine still evaluates the calendar and exceptions generically, and reports `no_service` outside the range. |

## 2. Architecture decision

* **Search:** depart-at, direct + one transfer, pure SQL candidate generation + Python assembly. No graph is held in memory except the stop coordinate index (6.8k stops).
* **Per service date** (the requested date and the previous one, see §4) at most **two** SQL queries run:
  1. *first-leg query*: calls at the origin inside the window + the calls that follow on the same trip. Direct journeys are read from it; its downstream stops are transfer candidates.
  2. *last-leg query*: trips that reach the destination + the calls that precede it, limited (via `json_each`) to stops within walking distance of a transfer candidate.
* Journeys are paired in Python, validated by `transfer.evaluate_transfer`, de-duplicated, Pareto-filtered, ranked.
* **Stateless ids:** a journey id (`j1.` + base64url JSON of `[service_date, [trip, board_seq, alight_seq], …]`) *is* the journey. `GET /journeys/plan/{id}` decodes it and **re-validates every call and the transfer against the database** with the same rules as the search. A forged or stale id is rejected (400/404/422), never rendered.
* **Geometry:** only on the detail endpoint, per bus leg, via the Phase 4 `get_leg_shape`. Search never loads geometry.

## 3. Trip-level correctness rules

* The trip's own stop sequence is authoritative; route ids are never matched.
* A trip calling at the origin several times yields one segment per call, each ending at the **next** call at the origin ⇒ circular routes never produce reverse journeys and a bus is never ridden back through the origin.
* The destination is the **first** call at it after boarding; a leg never alights at a stop it has already passed (first call only) and never passes through its own boarding/alighting stop.
* `pickup_type = 1` / `drop_off_type = 1` calls are never used.
* Repeated stops inside a trip (e.g. `S0 S1 S2 S1 S3`) are handled by the same rules (tested).

## 4. Time model

* All arithmetic is in **service-day seconds** (`timeutil.py`). `25:10:00` stays `90 600`; conversion to a calendar datetime happens only at the edge: `service_date midnight + seconds`.
* A request at `2026-11-11T00:10` searches service date **11-10** (its `24:xx`–`28:xx` trips that run after midnight) *and* 11-11. Journeys keep their `service_date`; `departure`/`arrival` are real local datetimes (so a journey can arrive on the next calendar day).
* Times are Asia/Kolkata local, no DST, no UTC offsets in the API (an offset in `departure` is rejected).
* **Static schedule only.** Every response carries `schedule_basis: "static_gtfs_schedule"`, `realtime: false`. Nothing is presented as a live arrival, a prediction or a crowd value (`meta.crowd = "NOT_AVAILABLE"`).
* `arrive_by` is **not implemented** (it needs a reverse search); `mode=arrive_by` → 422 `unsupported_mode`.

## 5. Transfer feasibility (`routing/transfer.py`, constants in `routing/config.py`)

| Setting | Default | Rationale |
|---|---|---|
| `walk_circuity_factor` | 1.3 | street distance ≈ 25–40 % above straight line |
| `walking_speed_mps` | 1.2 | ~4.3 km/h, conservative for crowded pavements |
| `max_transfer_walk_m` | 400 | estimated walking distance (≈ 308 m straight line); ~5.5 min |
| `min_transfer_time_s` | 180 | same-stop change |
| `walk_boarding_buffer_s` | 120 | margin after a walk |
| `max_transfer_wait_s` | 2700 | longer waits are not offered |
| `tight_transfer_slack_s` | 300 | below this a "tight transfer" warning is shown |

A transfer is feasible iff: different trips **and** different routes; same `stop_id` **or** two stops whose *coordinates* are within the walking limit (**names are never compared** — tested with two different stops both named "Central" and on the real feed); `connection ≥ walking time + buffer`; waiting ≤ cap. Walking distance is an *estimate* (no footpath network in the feed) and is labelled `distance_basis: "straight_line_estimate"`. Walking to the first stop and from the last stop is not modelled: the passenger picks real stops.

## 6. Ranking

All strategies rank the same compared set (every non-dominated journey found in the window). A journey is only labelled for a strategy if it is the best of that set.

| Strategy | Order |
|---|---|
| `fastest` | duration (first departure → arrival), transfers, walking |
| `earliest_arrival` | arrival, transfers, walking |
| `fewest_transfers` | transfers, duration, walking |
| `least_walking` | estimated walking m, duration, transfers |
| `balanced` | duration + 600 s per transfer + 0.5 × walking seconds |

Every key ends in `(departure, journey key)` ⇒ deterministic. Dominance filter: a journey is dropped if another leaves no earlier, arrives no later, has no more transfers and no more walking (strictly better on one). Result selection = best 3 of every strategy + earliest remaining departures up to `max_results`, returned in departure order, with per-strategy `ranks`.

## 7. Limits and safeguards

`max_results` ≤ 30, `window_minutes` 5–240 (default 120), `max_transfers` 0–1 (higher → 422), journeys longer than 4 h discarded, SQL row caps (120 000 / 200 000) and a candidate cap (4 000). If any cap is hit `meta.truncated = true` (the UI warns). Errors use the existing envelope and never include traces.

## 8. Known limitations (honest list)

* Only direct and **one-transfer** journeys; two-transfer journeys are not searched (an empty result does not prove none exists).
* Depart-at only; no arrive-by.
* The window is a first-boarding window (default 2 h): later departures need a later search ("Look 2 hours later" in the UI).
* Walking is estimated from coordinates; no pedestrian network, no accessibility data; no walking line is drawn.
* Origin and destination are single `stop_id`s (no "walk to a nearby stop at the start/end", no cluster search).
* Scheduled times only: delays, cancellations, headway irregularity are not known; the transfer buffers are the only protection.
* Crowd data: none (Phase 6).
* `journey` ids encode trips and sequences: after a GTFS re-import that changes trip ids an old id returns 404 (by design).
* Two consecutive identical calls at the same stop are counted as separate calls in `intermediate_stop_count` (rare: ~1.8 k rows).
* Busiest-stop searches are the slowest case (~1 s); see PERFORMANCE.md.
