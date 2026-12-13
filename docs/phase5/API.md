# Phase 5 API (additive; `GET /api/v1/journeys` is unchanged)

## `GET /api/v1/journeys/plan`
| Param | Required | Notes |
|---|---|---|
| `origin_stop_id`, `destination_stop_id` | yes | real `stop_id`s, must differ (400 `same_stop`), unknown → 404 `stop_not_found` |
| `departure` | yes | local ISO datetime, no offset (400 `invalid_departure`) |
| `mode` | no | `depart_at` only; `arrive_by` → 422 `unsupported_mode` |
| `max_transfers` | no | 0 or 1 (default 1); >1 → 422 |
| `max_results` | no | 1–30, default 10 |
| `window_minutes` | no | 5–240, default 120 |

Response (`PlanResponse`): `status` (`ok` / `no_journeys` / `no_service`), `message`, `query` (echo + `service_dates_checked`), `origin`, `destination`, `journeys[]`, `rankings{strategy:[id…]}` (whole compared set, in strategy order), `best{strategy:id}`, `meta` (`compared_count`, `returned_count`, `direct_count`, `transfer_count`, `truncated`, `schedule_basis`, `realtime:false`, `crowd:"NOT_AVAILABLE"`, `elapsed_ms`), `notices[]`.

`Journey`: `id`, `service_date`, `departure`, `arrival`, `origin`, `destination`, `metrics{duration_s, in_vehicle_s, waiting_s, walking_m, walking_s, transfers, route_count, leg_count, wait_before_departure_s}`, `legs[]`, `labels[]` (strategies it wins), `ranks{strategy:n}`, `warnings[]`, `valid:true`, `schedule_basis`, `realtime:false`, `geometry_status`.

Legs alternate `bus` → `transfer` → `bus`:
* `bus`: `route{route_id, route_short_name, route_long_name, display_name}`, `trip_id`, `board`, `alight` (stop refs with id/name/lat/lon), `board_sequence`, `alight_sequence`, `intermediate_stop_count`, `in_vehicle_s`, `departure`, `arrival`.
* `transfer`: `kind` (`same_stop` | `walk`), `from_stop`, `to_stop`, `straight_line_m`, `walking_distance_m`, `walking_duration_s`, `wait_duration_s`, `slack_s`, `duration_s` (connection), `distance_basis:"straight_line_estimate"`, `departure` (= previous arrival), `arrival` (= next departure).

Real example (106 → 216, 2026-11-11T08:00, `max_results=2`): see `backend/tests` fixtures or run the request; the first journey is the direct 114UP trip `72_08_12`, 08:28:26 → 08:38:42 (616 s), `labels: [fastest, fewest_transfers, least_walking, balanced]`, `meta.compared_count: 29` (6 direct, 23 with a transfer).

## `GET /api/v1/journeys/plan/{journey_id}`
`geometry` (bool, default true), `tolerance_m` (1–50). Returns the same `Journey` plus `checks[]` and, per bus leg, `stops[]` (every call: id, name, lat/lon, sequence, arrival, departure, `role` board/intermediate/alight) and `geometry{status, coordinates[lon,lat], data_basis, point_count_returned, tolerance_m, length_m}`.
Geometry status: `ok` (real GTFS shape slice) · `no_shape` · `unreliable_projection` (no line is returned; never a straight line) · `not_requested`. Transfer legs: `not_applicable`. `geometry_status` on the journey: `ok` / `partial` / `unavailable` / `not_requested`.
Errors: 400 `invalid_journey_id`; 404 `journey_not_found`; 422 `journey_not_operating`, `journey_invalid` (re-validation failed).

## `GET /api/v1/journeys/plan/config`
Supported/unsupported modes, defaults, limits, the transfer model constants and the strategy descriptions (read from the central config).
