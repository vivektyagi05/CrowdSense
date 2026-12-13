# CrowdSense

Crowdedness-aware bus journey planner for Delhi ("Know the crowd before you board").

> **Current scope (Phase 1 – GTFS data engineering layer, on the Phase 0 foundation).** Only **static GTFS** is
> connected: the *planned* timetable. It says nothing about where buses actually are, how late they are, who rides them
> or how crowded they are. **Crowd / ETM data is not available** (official e-ticketing records have not been obtained),
> and every journey reports `crowd.status = "NOT_AVAILABLE"`. **Live vehicle tracking is not implemented.** Journey
> routing is still limited to **direct, scheduled, single-bus trips**; a schedule-aware multi-transfer engine is the next
> phase and builds on this data layer. Nothing in the app is mocked or fabricated.
>
> Static schedule ≠ actual operations ≠ ticket data ≠ historical load ≠ live crowd: see
> [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#five-different-kinds-of-data-do-not-conflate-them).

## Architecture and layout

```
backend/   FastAPI + SQLite (static GTFS)
  app/
    main.py            app factory, CORS, routers, lifespan (startup/shutdown logging)
    config.py          environment-driven, validated settings
    db.py              the only place SQLite connections are created
    api/               HTTP layer: routes, dependencies, error handlers
    services/          application logic: stops, network, shapes, summary, journeys, health
    gtfs/              spec (file/column definitions), archive validation, table-driven loader,
                       validation engine, service calendar, staged importer, schema
    schemas.py         Pydantic response models (API contract)
  scripts/import_gtfs.py       CLI for the safe importer
  scripts/benchmark_queries.py read-only query timing + query plans
  tests/                   pytest suite (synthetic GTFS fixtures, temp databases)
frontend/  React 19 + Vite 8 (src/config.js, src/api/, src/hooks/, src/components/) + Vitest
docs/                      ARCHITECTURE · GTFS_DATA_MODEL · GTFS_INGESTION · VALIDATION_RULES · API · PERFORMANCE
```

## Prerequisites
* Python 3.11+ (developed on 3.12)
* Node.js `^20.19` or `>=22.12` (required by Vite 8)
* The Delhi static GTFS ZIP (see below). It is a data asset and is **not** committed.

## Backend setup
```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt      # use requirements.txt for runtime only
Copy-Item .env.example .env              # optional; defaults work for local development
```

## Environment configuration (`backend/.env`, all optional)
| Variable | Default | Meaning |
|---|---|---|
| `APP_ENV` | `development` | `development`, `test` or `production` |
| `BACKEND_HOST` / `BACKEND_PORT` | `127.0.0.1` / `8000` | bind address for `python -m app` |
| `DATABASE_PATH` | `data/crowdsense.sqlite3` | SQLite file. Relative paths resolve against `backend/`, never the working directory |
| `GTFS_ZIP` | `data/delhi_buses_static_gtfs_v1.zip` | ZIP read by the importer |
| `CORS_ALLOWED_ORIGINS` | the two Vite dev origins | comma-separated origins; **required** (no `*`) in production |
| `LOG_LEVEL` | `INFO` | `DEBUG`…`CRITICAL` |

Invalid configuration stops the application at startup with a message listing every problem. Real environment
variables override `.env`. Frontend: `frontend/.env.example` documents `VITE_API_BASE_URL`
(default `http://127.0.0.1:8000/api/v1`).

## Getting the GTFS data
Place the Delhi static GTFS ZIP at `backend/data/delhi_buses_static_gtfs_v1.zip` (or point `GTFS_ZIP` elsewhere).
Files may sit at the ZIP root or inside a single nested folder; both are detected. The importer reads every GTFS
Schedule file it supports (`agency, stops, routes, trips, stop_times, calendar, calendar_dates, shapes, feed_info`, plus
`frequencies, transfers, levels, pathways, attributions, fare_attributes, fare_rules` when present). Optional files that
are absent are simply reported; nothing is invented.

## Importing GTFS (safe and repeatable)
```powershell
cd backend
python -m scripts.import_gtfs                  # import GTFS_ZIP into DATABASE_PATH
python -m scripts.import_gtfs --validate-only  # full validation; the database is never touched
```
How it protects your data:
1. The ZIP is validated first (CRCs, required files, the header of every supported file, both calendar files absent = reject).
2. A **new staging database** (`<db>.staging`) is built in one transaction with strict validation of every row.
   Malformed rows are *reported with file and line number, never silently dropped*; any problem aborts the import.
3. Duplicate keys, referential integrity, schedule consistency (times, sequences, shape distances), calendar and shape
   checks and SQLite integrity are verified before commit. Findings are **errors** (abort), **warnings** and **info**;
   see `docs/VALIDATION_RULES.md`.
4. Only then is the live database replaced (atomic rename). The WAL/SHM sidecars of the old database are
   checkpointed away first so stale frames can never be applied to the new file. If the database is held open
   (Windows refuses to replace open files) the import waits briefly, then fails safely leaving the old database untouched.
5. The replaced database is kept as `<db>.previous` (one generation). After the swap the new file is re-verified; if
   that fails the previous database is restored automatically.
6. A **failed import never modifies the live database.** Re-importing never creates duplicates (each import is a fresh build).
7. The outcome of every attempt is written to `<db>.import-status.json` and surfaced by `/api/v1/health`.
   The **data-quality report** of the database being served is stored *inside* that database and exposed at
   `GET /api/v1/gtfs/validation-report` – import status and data quality are separate things.

**Upgrading from Phase 0:** an existing database (schema v1) keeps serving the Phase 0 endpoints, but the new
endpoints answer `503 schema_outdated` until you run the import once. The old file is kept as `<db>.previous`.

Exit codes: `0` success · `1` import failed · `2` bad configuration. A leftover `<db>.import.lock` after a hard
crash can be deleted manually. For a guaranteed-quiet swap, stop the API during import; it is not required.

## Database location
`backend/data/crowdsense.sqlite3` by default (git-ignored), plus `*.previous`, `*.import-status.json`.
SQLite is kept for this phase. Future PostgreSQL migration notes are in `docs/ARCHITECTURE.md`.

## Running
```powershell
# terminal 1 – backend (http://127.0.0.1:8000, docs at /docs)
cd backend; .\.venv\Scripts\Activate.ps1; python -m app
#   development with reload:  uvicorn app.main:app --reload

# terminal 2 – frontend (http://localhost:5173)
cd frontend; npm ci; npm run dev
```
The dev server binds to localhost only (`npm run dev -- --host` to expose it on your LAN).

## Phase 4: maps, nearby stops, place clusters, smart search
```powershell
cd backend; .\.venv\Scripts\Activate.ps1
python -m scripts.import_gtfs
python -m scripts.build_derived        # spatial index + place clusters + stop->routes. Run after EVERY import.
```
* Maps (journey details, route, stop, `/nearby`) draw **only real GTFS shapes**; if a trip has no shape, or a stop cannot be
  matched to it reliably, the page says so and shows the stops without a line.
* Set `VITE_MAP_STYLE_URL` to get a street basemap (no default provider by design); without it the map shows the route and
  stops on a plain background. Details, key restriction and privacy: `docs/phase4/OPERATIONS.md`.
* Your location is requested only after you press "Use my location", is never stored, and is redacted from server logs.
* Full evidence, decisions, API changes and known gaps: `docs/phase4/`.

## Health checks
* `GET /api/v1/health/live` – liveness; 200 whenever the process is up.
* `GET /api/v1/health` – readiness; reports `application`, `database`, `gtfs` and `crowd_engine` separately.
  **200 only if the database is reachable and GTFS data is loaded**, otherwise **503** with `status`
  `needs_setup` (missing/empty data: run the import) or `error`. `crowd_engine` is always `not_connected` for now.
  Responses never contain file paths or raw exception text.

## Automated tests
```powershell
cd backend;  python -m pytest -q                       # temp databases + synthetic GTFS only
cd backend;  $env:CROWDSENSE_REAL_FEED_ZIP="data\delhi_buses_static_gtfs_v1.zip"; python -m pytest -q -m real_feed   # optional, ~25 s, temp DB
cd backend;  python -m scripts.benchmark_queries --markdown   # timings + query plans on YOUR database (read-only)
cd frontend; npm test; npm run build
```
Or everything at once: `powershell -ExecutionPolicy Bypass -File scripts\verify.ps1`.
The test suite fails if the real `backend/data/crowdsense.sqlite3` is modified.

## API summary (`/api/v1`)
Phase 0: `GET /stops?q=&limit=` · `GET /journeys?origin_stop_id=&destination_stop_id=&departure=&limit=` · `GET /health` ·
`GET /health/live`. Phase 1 (full reference in `docs/API.md`): `GET /agencies` · `/stops` (+`bbox`, `route_id`, `offset`) ·
`/stops/{id}` · `/stops/{id}/departures` · `/routes` · `/routes/{id}` · `/routes/{id}/trips` · `/routes/{id}/shapes` ·
`/trips/{id}` · `/trips/{id}/stop-times` · `/trips/{id}/shape` · `/shapes/{id}` · `/services/active` · `/gtfs/summary` ·
`/gtfs/validation-report`. Phase 4 (additive, `docs/phase4/API_CHANGES.md`): `GET /trips/{id}/shape?from_stop_id=&to_stop_id=` (leg geometry) · `/routes/{id}/shapes?geometry=true` · `GET /stops/nearby?lat=&lon=` · `GET /clusters/{id}` · `GET /stops?q=&mode=smart`. Errors: `{"error": {"code","message","details?"}, "detail": "<message>"}`.
See `CHANGELOG.md` for behaviour changes.

## Known limitations
* **Static GTFS only**: no crowd/ETM data, no live tracking, no delays. Scheduled departures are not predictions.
* **Routing is still direct trips only** (no transfers). The Phase 0 journey search does not include trips that started
  on the *previous* service day and run past midnight (`/stops/{id}/departures` does handle this).
* **Empty `arrival_time`/`departure_time` of non-timepoint stops are stored as NULL, not interpolated.** Delhi has none.
* The importer is all-or-nothing: a feed with any malformed row or any validation *error* cannot be imported until fixed.
* **Not imported**: `translations.txt`, Fares v2 files, areas/networks/location groups/booking rules,
  `locations.geojson` (reported when present). Unknown columns are reported, not stored. Fields not covered by tests
  against a real feed (frequencies, transfers, pathways, levels, attributions, fares) are exercised by synthetic fixtures
  only; the Delhi feed contains none of them.
* **Delhi feed facts worth knowing**: `feed_info.txt` has 2 rows (spec: 1); 1,846 stop_times repeat the previous stop;
  `trip_headsign`, `direction_id`, `block_id` are empty for every trip; `stop_times.stop_dist` is empty and `fare_stage`
  is a non-GTFS extension; `calendar_dates.txt` is absent and there is a single weekly service (`1`, 2025-01-01 to 2040-01-01).
* Validation is not a GTFS-compliance certification (see `docs/VALIDATION_RULES.md`, "Not validated").
* The Phase 1 database is ~286 MB (Phase 0: ~193 MB) and the import takes ~30 s on the development machine.
* Promotion on a database that other processes hold open cannot be made atomic on every platform; it fails safely.
* No authentication/rate limiting; the API is read-only and intended behind a trusted network or reverse proxy.
* Frontend: only a feed summary/readiness panel and stop details were added. There is no map: the shape API is ready for it.
