# 📝 Changelog

All notable changes to **CrowdSense** are documented here, newest first.

**Legend:** ✨ Added · 🔄 Changed · 🐛 Fixed · 🔒 Security and privacy · 🧪 Tests · ⚠️ Known gaps

| Release | Focus |
|---|---|
| [Phase 6](#phase-6) | 👥 Crowd intelligence engine |
| [Phase 5](#phase-5) | 🧭 Transit journey engine |
| [Phase 4](#phase-4) | 🗺️ Geospatial platform |
| [0.3.0 (Phase 1)](#v030) | 🗄️ GTFS data engineering |
| [0.2.0 (Phase 0)](#v020) | 🏗️ Engineering foundation |

---

<a id="phase-6"></a>
## 👥 Phase 6: Crowd Intelligence Engine

### ✨ Added
- Separate crowd store, with ingestion, GTFS trip mapping, load reconstruction, occupancy, profiles and prediction evaluation (`python -m scripts.crowd`).
- Journey, leg and segment crowd in the planner API.
- UI badges, per-segment timeline and map overlay.

### ⚠️ Known gaps
- **Decision gate: Case D.** There is no real passenger data, so all real-data outputs are unavailable. See `docs/phase6/`.

---

<a id="phase-5"></a>
## 🧭 Phase 5: Transit Journey Engine

### ✨ Added
- New `app/routing/` engine: direct and one-transfer scheduled journeys from real GTFS.
  - Service-day and midnight aware.
  - Transfer feasibility from coordinates, never names.
  - Five ranking strategies.
  - Stateless, re-validated journey ids.
- Endpoints `GET /api/v1/journeys/plan`, `/journeys/plan/{id}` and `/journeys/plan/config`. The Phase 3 `/journeys` is unchanged.
- Results page and multi-leg journey detail on the planner: timeline and map, leg selection, and an Itinerary/Map switch on phones. Legacy single-trip detail links still work.

### 🐛 Fixed
- MapLibre worker missing from the production build (pre-existing).
- Collapsed map container (pre-existing).

### 🧪 Tests
- Backend: 570 (+9 real-feed). Frontend: 249 (253 live). Real-browser QA: 76/76 checks.
- Docs: `docs/phase5/`.

---

<a id="phase-4"></a>
## 🗺️ Phase 4: Geospatial Platform, Route Geometry and Place Discovery

All API changes are additive (see `docs/phase4/API_CHANGES.md`). No Phase 3 test was removed or weakened.

### ✨ Added: backend
- `GET /trips/{id}/shape?from_stop_id&to_stop_id[&board][&tolerance_m]`: leg geometry from the real GTFS shape (monotone Viterbi stop matching, loop-safe, RDP simplification in metres). Returns structured `no_shape` or `unreliable_projection`, never a guess.
- `GET /routes/{id}/shapes?geometry=true` (capped, simplified).
- `GET /stops/nearby` (R-tree, grid or scan fallback; validated Delhi-NCR box).
- `GET /clusters/{id}`, `GET /stops?mode=smart`, and an additive `cluster_id` on stop responses.
- `python -m scripts.build_derived`: idempotent, deterministic derived data (spatial index, stop-routes, place clusters, content hash). Run it after every GTFS import.
- Dev dependency `hypothesis==6.170.13` for property tests. No new runtime Python dependency.

### ✨ Added: frontend
- MapLibre GL JS 6.16.0 behind a thin adapter, lazy-loaded (entry chunk 2.31 kB gzip smaller than Phase 3).
- Maps on journey details, route, stop and the new `/nearby` page.
- Fallbacks for missing geometry, no WebGL, no style URL, tile failure and slow networks.
- Cluster-aware autocomplete, saved and recent places (device-local, stop ids only), explicit-click geolocation and pick-on-map.
- `VITE_MAP_STYLE_URL` (no default tile provider).

### 🔒 Privacy
- Uvicorn access logs recorded full query strings. `lat` / `lon` values are now redacted (tested against a real server process).

### ⚠️ Known gaps
- No real browser was available in this phase, so visual and WebGL behaviour was unverified at the time. See `docs/phase4/GAPS.md`.

---

<a id="v030"></a>
## 🗄️ [0.3.0] Phase 1: GTFS Data Engineering Layer

### ✨ Added: ingestion
- Imports every supported file in the Delhi archive: `agency`, `stops`, `routes`, `trips`, `stop_times`, `calendar`, `shapes` (765,633 points) and `feed_info`, plus `calendar_dates`, `frequencies`, `transfers`, `levels`, `pathways`, `attributions`, `fare_attributes` and `fare_rules` when present. Absent optional files are reported, never invented.
- Table-driven loader generated from `app/gtfs/spec.py`; all standard optional columns are stored. Non-standard `stop_times.fare_stage` and `stop_dist` are stored and reported. Other unknown columns are reported, not stored. Unimported GTFS files are reported.

### ✨ Added: validation, calendar and geometry
- Findings engine (error, warning, info) with a pass/fail/skip record for every integrity check.
- Referential integrity across all files; schedule, calendar and shape checks.
- Import report split into *import status* and *data quality*, with the quality report stored inside the database.
- `get_active_service_ids` / `evaluate_services` in `app/gtfs/calendar.py` (weekly calendar, added and removed exceptions, calendar-dates-only feeds, reasons). The journey service delegates to it.
- Real route geometry as points or GeoJSON, with an explicit missing-shape report and opt-in labelled fallback.

**Real Delhi feed:** 0 errors, 2 warnings (`feed_info` has 2 rows; 1,846 repeated consecutive stops), 15 info findings.

### ✨ Added: API and UI
- Under `/api/v1`: `/agencies`, `/stops/{id}`, `/stops/{id}/departures`, `/routes`, `/routes/{id}`, `/routes/{id}/trips`, `/routes/{id}/shapes`, `/trips/{id}`, `/trips/{id}/stop-times`, `/trips/{id}/shape`, `/shapes/{id}`, `/services/active`, `/gtfs/summary`, `/gtfs/validation-report`. Paginated, bounded and response-validated.
- Network summary / data-readiness panel and selected-stop details. Both degrade quietly if endpoints are unavailable.

### 🔄 Changed
- Schema version 2 (`PRAGMA user_version = 2`). Phase 0 table and column names are unchanged. New tables: `agency`, `shapes`, `shape_points`, `feed_info`, `levels`, `frequencies`, `transfers`, `pathways`, `attributions`, `fare_attributes`, `fare_rules`. GTFS enumerations are `INTEGER` (were TEXT digits).
- Index `idx_stoptimes_stop(stop_id)` replaced by `idx_stoptimes_stop_dep(stop_id, departure_time)` (measured, see `docs/PERFORMANCE.md`). Unique `idx_shape_points_seq` added.

| Area | Before | Now |
|---|---|---|
| `GET /stops` without `q` | `422` | Paginated list. `q`, if given, needs 2+ non-blank characters; 4-field items; `limit` max 50; adds `total`, `limit`, `offset` |
| Archive inspection | `agency.txt` / `shapes.txt` not imported | Imported. `ignored_known_files` lists only files still not imported |
| `routes.txt` | `route_type` optional | Required (GTFS) |
| Database | Schema v1 | Schema v2. v1 still serves Phase 0 endpoints; Phase 1 endpoints return `503 schema_outdated` until re-import |
| Import report | 6 table counts | `counts` unchanged, plus `table_counts` (17 tables), `file_details`, `data_quality` and more |

### 🧪 Tests
- Backend: 86 → 206 collected (197 by default, 9 opt-in real-feed; previously 85 + 1 skipped). Frontend: 24 → 33.
- Two Phase 0 tests were edited for the intentional contract changes above (`test_known_unimported_files_reported`, `test_stop_search_limit_and_validation`). All other Phase 0 tests are unchanged and pass.

---

<a id="v020"></a>
## 🏗️ [0.2.0] Phase 0: Engineering Foundation

### 🔒 Safety and data integrity
- **The importer no longer deletes the database.** Staged import, validate, atomic promote. Failures leave the live database untouched; the previous one is kept as `*.previous`. WAL/SHM aware, with import lock, status file and post-promotion verification with automatic restore.
- Strict row validation: every malformed record is reported with file and line.
- Unique `(trip_id, stop_sequence)` enforced (`idx_stoptimes_trip_seq`).

### 🐛 Fixed (reproduced against real Delhi data)
- Late-day searches on busy stop pairs returned no results (e.g. 115→7571 at 20:00) because `LIMIT 1000` applied before the time filter. Filtering is now in SQL.
- A departure with a UTC offset (`+05:30`) caused HTTP 500; it now returns a clear 400.
- `%` and `_` typed in search were treated as wildcards; now literal.
- `npm run build` started the dev server; fixed.
- Stale out-of-order stop suggestions; fixed with request cancellation.

### 🔄 Changed

| Area | Before | Now |
|---|---|---|
| Error body | `{"detail": ...}` | `{"error": {code, message}, "detail": ...}` |
| `/health` | Always 200; raw exception text | 200 only when DB and GTFS are ready, else 503; adds `checks`, `version`, `timestamp`; new `/health/live` |
| `/journeys` unknown stop id | `200` empty list | `404 stop_not_found` |
| `/journeys` origin = destination | Empty or loops | `400 same_stop` |
| `/journeys` ordering | Arbitrary for equal times | `departure, trip_id` |
| `/stops` ordering | Name | Name, then `stop_id` |
| Blank search `q` | Accepted | `422` |
| CORS | Credentials, all methods | No credentials, `GET` / `OPTIONS` only |
| Importer | Both calendar files optional | At least one required |
| Coordinates | SQLite text to REAL | Python `float()`; 2 of 6,812 stops differ by 1 ULP, all else identical |

Legacy health fields `status`, `gtfs_loaded`, `counts` and `crowd_engine` are retained.

### 🧰 Configuration and repository
- Validated env-driven config (`.env.example`), `python -m app` entry point, structured logging.
- Pinned backend and frontend dependencies, regenerated lockfile, unused `lucide-react` removed, localhost-only dev server with `strictPort`.
- Added `.gitignore`, README, `docs/ARCHITECTURE.md`, `scripts/verify.ps1`.

### 🧪 Tests
- Backend pytest suite (config, DB lifecycle, archive validation, importer safety, API). Frontend Vitest and Testing Library.