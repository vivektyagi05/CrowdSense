# Phase 6 Crowd Intelligence Engine

Five concepts, kept apart in tables, code and API: **observation** (`raw_events`) -> **reconstruction** (`segment_loads.kind`) -> **occupancy** (`occupancy_pct`, `category`) -> **historical profile** (`profiles`) -> **prediction** (`evaluations`, `kind=predicted`).

## Commands (PowerShell, from `backend/`)
```powershell
python -m scripts.crowd init
python -m scripts.crowd ingest data\etm.csv --source-name etm-2026-11 --source-type etm_boarding_alighting --column-map map.json
python -m scripts.crowd vehicles data\vehicles.csv        # vehicle_id,capacity,capacity_source
python -m scripts.crowd assignments data\duty_roster.csv  # vehicle_id,service_date,trip_id
python -m scripts.crowd build                             # map -> reconstruct -> profiles -> evaluate (idempotent; --remap to redo mapping)
python -m scripts.crowd status
python -m scripts.crowd audit --out ..\docs\phase6\data_audit.json
python -m pytest -q tests\test_crowd_engine.py tests\test_crowd_api.py
```
Synthetic demos need `--synthetic`; they are stored as `data_origin='synthetic_test'`, hidden from passengers unless `CROWD_ALLOW_SYNTHETIC=true` (refused when `APP_ENV=production`), and flagged `synthetic: true` in every response.

## Ingestion (6.1)
CSV or JSON Lines; `--column-map` maps your column names to the canonical ones (`source_record_id, vehicle_id, trip_id, route_id, stop_id, stop_sequence, event_ts, boarding, alighting, onboard, initial_load, service_date`). Naive timestamps are read as Asia/Kolkata (a stated assumption). Validation: required fields, integer and range checks (counts above 500 per event are rejected, not clamped), timestamps, id normalisation. Dedup key = source name + source_record_id (or a content hash); same id with different content is a **conflicting duplicate** (rejected, original kept). Every rejected row is stored with a reason code. Each run stores received / accepted / rejected / duplicates / invalid timestamps / out-of-order rows / dropped columns. Columns that look personal (name, phone, card, Aadhaar, e-mail, user id, device id...) are dropped on read and never stored or echoed. Re-running a file adds nothing.

## Mapping (6.2)
Order: explicit `trip_id` -> vehicle duty roster -> `route_id` + stop + time within 10 min. Never route name alone, never stop name. Checks: trip exists, service runs that date (calendar + exceptions), event time within the trip's span (+/- 2 h; 15 min when a vehicle has several trips), stop belongs to the trip, stop_sequence agrees, route agrees with the trip. After-midnight events are tried against both the event date and the day before. A repeated stop without a sequence is **ambiguous** unless one call is clearly closer in time. Statuses: matched / unmatched / ambiguous / invalid, with a reason and the method; `python -m scripts.crowd build` prints mapping quality.

## Reconstruction (6.3) and occupancy (6.4)
Convention: the load of segment i->i+1 is the number on board **after** stop i's boardings and alightings: `L(i->i+1) = L(i-1->i) + B(i) - A(i)`. Rules:
- Unknown start load is never replaced by zero (`initial_load` must be stated in the data; a stated 0 is accepted). Without it the whole trip is `unknown`.
- A stop with no event is a gap; nothing after it is propagated. Trip status `partial`.
- Negative load, load above capacity, unbalanced terminus, conflicting on-board readings, inconsistent start loads, several vehicle ids, or events at unknown sequences make the **trip** `invalid`: its segments are excluded from profiles; nothing is clamped; raw events are untouched.
- Sources without alightings (`etm_boarding_only`, `ticket_transactions`) never yield load.
- Direct on-board counts (`apc_onboard_count`) give `kind=observed`; they are assumed to mean "on board when leaving this stop" and that must be confirmed per source.
- Occupancy % = load / that vehicle's capacity x 100, only when both are known; no default capacity.
Thresholds (provisional, `CrowdConfig`): Low <= 40, Moderate <= 70, High <= 90, Very high > 90. Boundaries are tested. Occupancy is load relative to capacity; it does not measure personal space or seats.

## Profiles (6.5) and prediction (6.6)
Grouping: data origin x route x from-stop x to-stop (directed) x weekday of the service date x time bucket (30 min, configurable) of the scheduled departure from the from-stop. Stored: n observations, n service days, mean/median/min/max, p10/p90 only when n >= 20, occupancy statistics from per-observation occupancy (capacities never pooled), newest/oldest date, status `valid` (n >= 5), `insufficient`, or `stale` (> 90 days). Other routes and the opposite direction are never substituted.
Prediction baseline `historical_median_same_weekday_bucket_v1` vs reference `segment_median_all_times_v1`, evaluated with a **chronological** split by service date (60/20/20). It reports MAE and RMSE, coverage, and error by peak/off-peak, bucket and segment. With fewer than 14 service dates or 30 held-out observations the evaluation is `unavailable` and **no accuracy is reported**. A journey segment is shown as `predicted` only if an evaluation exists, the baseline beat the reference on held-out data, and the profile is valid; otherwise it is shown as `historical`. The "baseline" is a median, not an AI model.

## Journey integration (6.7)
`GET /journeys/plan` and `/journeys/plan/{id}` gain `journey.crowd` and `leg.crowd` (additive; Phase 5 fields unchanged; with no crowd store the answer is `NOT_AVAILABLE` exactly as before). Each directed stop pair of each bus leg is looked up on its own; unavailable segments are labelled, never filled. Detail adds `segments[]` with kind, category, median load, occupancy (only if capacity known), sample count, service days, explanation, and the real per-segment shape. Kinds: observed / reconstructed / historical / predicted / unavailable. There is no "live" state.

## Known limits
- No real passenger data exists in the repository, so no real crowd value, profile or accuracy exists. All measured numbers in tests come from synthetic fixtures.
- Several rows at the same trip and stop are summed (they may be separate ETM machines); a source that duplicates rows with different timestamps would overcount. Confirm with the real source.
- Profile lookup uses the scheduled time bucket; buses running late are matched to the scheduled bucket.
- Real-browser QA of the new UI was not performed; the UI is covered by component tests and a production build.
