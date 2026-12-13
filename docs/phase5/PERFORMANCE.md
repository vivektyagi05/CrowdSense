# Phase 5 performance

Method: `python -m scripts.benchmark_journeys --runs 7` on the real Delhi database (285 MB SQLite, derived data built), single process, Linux sandbox, `window_minutes=120`, `max_results=10`, date 2026-11-11, search function called directly (no HTTP). "cold" = first call (stop index load + cold page cache), median/max over the 6 warm calls. Raw output: `benchmark_results.json`.

| Case | origin→dest | result | compared (direct/transfer) | cold ms | median ms | max ms |
|---|---|---|---|---|---|---|
| nearby / direct | 106→216 | ok | 29 (6/23) | 154.8 | 122.9 | 155.9 |
| multiple routes | 271→1046 | no journey in window | 0 | 34.7 | 26.0 | 26.6 |
| transfer | 106→1046 | ok | 2 (0/2) | 5.8 | 5.1 | 5.4 |
| short | 4470→1 | ok | 1 (0/1) | 4.2 | 3.3 | 3.4 |
| long journey (longest non-circular trip) | 4947→917 | ok | 28 (8/20) | 85.0 | 94.9 | 118.6 |
| circular route | 1574→1566 | ok | 36 (15/21) | 180.9 | 188.1 | 255.6 |
| two busiest stops | 115→7587 | ok | 68 (64/4) | 1121.3 | 987.2 | 1050.8 |
| busiest stops, 09:00 | 117→7571 | ok | 2 (0/2) | 45.7 | 42.9 | 56.0 |
| late night 23:30 | 106→216 | ok | 1 (1/0) | 1.6 | 1.0 | 1.1 |

* Bottleneck: pairing in Python for the busiest stop (115, hundreds of departures × ~40 downstream stops): ~1 s. Everything else ≤ 0.26 s. Both SQL queries are index-driven (`idx_stoptimes_stop_dep`, `(trip_id, stop_sequence)`); row counts are capped (see JOURNEY_ENGINE.md §7).
* No N+1: one batched route query and one batched intermediate-stop count per response; no query per stop or journey. Geometry is only loaded by the detail endpoint.
* The first request after the very first process start also pays the OS page-cache cost of a 285 MB database (a 1.0–1.2 s cold call was observed once).
* Not measured: concurrent load, HTTP overhead, other machines. Treat numbers as indicative, not a guarantee.
