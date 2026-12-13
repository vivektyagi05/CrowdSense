<p align="center">
  <img src="docs/assets/banner.svg" alt="CrowdSense: Know the crowd before you board" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-schema-003B57?logo=sqlite&logoColor=white">
  <img alt="React 19" src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black">
  <img alt="Vite 8" src="https://img.shields.io/badge/Vite-8-646CFF?logo=vite&logoColor=white">
  <img alt="MapLibre GL JS 6.16.0" src="https://img.shields.io/badge/MapLibre_GL_JS-6.16.0-396CB2?logo=maplibre&logoColor=white">
  <br>
  <img alt="Backend tests at Phase 5: 570" src="https://img.shields.io/badge/backend_tests-570_(Phase_5)-2ea44f">
  <img alt="Frontend tests at Phase 5: 249" src="https://img.shields.io/badge/frontend_tests-249_(Phase_5)-2ea44f">
  <img alt="Crowd data not available" src="https://img.shields.io/badge/real_crowd_data-not_available-orange">
</p>

<p align="center"><b>A crowdedness-aware bus journey planner for Delhi.</b><br>
Built for Transport Stack Hackathon 2026 (Problem 2).</p>

<p align="center">
  <a href="#-quick-start">Quick start</a> •
  <a href="#-features">Features</a> •
  <a href="#️-architecture">Architecture</a> •
  <a href="#-api-reference">API</a> •
  <a href="#-testing">Testing</a> •
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

> [!IMPORTANT]
> **Data honesty.** Journeys come from **static GTFS**, the *planned* timetable. It does not say where buses are, how late they run or how full they are. The crowd intelligence engine is built, but **no real passenger (ETM) data is connected**, so all real-data crowd outputs are unavailable. **Live vehicle tracking is not implemented.** Nothing is mocked or fabricated.

## ✨ Features

| | Feature | What it does |
|---|---|---|
| 🧭 | **Journey planner** | Direct and one-transfer scheduled journeys, service-day and midnight aware |
| 🔁 | **Safe transfers** | Feasibility is computed from coordinates, never from stop names |
| 🏆 | **Ranking** | Five ranking strategies, with stateless, re-validated journey ids |
| 🗺️ | **Real route geometry** | Maps draw only real GTFS shapes, and say so when a shape is missing or unreliable |
| 📍 | **Nearby stops and places** | Location on explicit click, pick-on-map, place clusters, smart search |
| ⭐ | **Saved and recent places** | Stored on the device only, as stop ids |
| 👥 | **Crowd intelligence engine** | Ingestion, trip mapping, load reconstruction, occupancy, profiles and prediction evaluation (awaiting real data) |
| 🛡️ | **Safe GTFS import** | Staged, validated, atomic promotion with automatic restore |
| 🔒 | **Location privacy** | `lat` / `lon` values are redacted from server access logs |

## 📊 The real data behind it

Figures from the imported Delhi static GTFS feed:

| 🚏 Stops | 🚌 Routes | 🔄 Trips | ⏱️ Stop times | 📐 Shape points |
|:---:|:---:|:---:|:---:|:---:|
| **6,812** | **2,554** | **65,322** | **2,385,381** | **765,633** |

Validation result at Phase 1: **0 errors, 2 warnings, 15 info findings**.

## 🏗️ Architecture

```mermaid
flowchart LR
    Z[("Delhi GTFS ZIP")] --> I["Safe importer<br/>validate, stage, promote"]
    I --> DB[("SQLite<br/>static GTFS")]
    DB --> D["build_derived<br/>spatial index, clusters"]
    D --> DB
    DB --> API["FastAPI<br/>/api/v1"]
    C[("Separate crowd store")] --> API
    API --> UI["React 19 + Vite 8"]
    UI --> M["MapLibre GL JS"]
```

```text
backend/
  app/
    main.py          app factory, CORS, routers, lifespan
    config.py        environment-driven, validated settings
    db.py            the only place SQLite connections are created
    api/             routes, dependencies, error handlers
    services/        stops, network, shapes, summary, journeys, health
    gtfs/            spec, archive validation, loader, validation engine, calendar, importer
    routing/         direct and one-transfer journey engine
    schemas.py       Pydantic response models (API contract)
  scripts/           import_gtfs, build_derived, crowd, benchmark_queries
  tests/             pytest suite (synthetic GTFS fixtures, temp databases)
frontend/            React 19 + Vite 8 + Vitest
docs/                architecture, data model, ingestion, validation, API, performance, phase4-6
```

## 🚀 Quick start

### Prerequisites

- **Python 3.11+** (developed on 3.12)
- **Node.js** `^20.19` or `>=22.12` (required by Vite 8)
- **Delhi static GTFS ZIP** at `backend/data/delhi_buses_static_gtfs_v1.zip` (a data asset, not committed)

### 1️⃣ Backend (PowerShell)

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt     # requirements.txt for runtime only
Copy-Item .env.example .env             # optional

python -m scripts.import_gtfs           # import the feed
python -m scripts.build_derived         # run after EVERY import
python -m app                           # http://127.0.0.1:8000  (docs at /docs)
```

For reload during development: `uvicorn app.main:app --reload`

### 2️⃣ Frontend (second terminal)

```powershell
cd frontend
npm ci
npm run dev                             # http://localhost:5173
```

The dev server binds to localhost only. Use `npm run dev -- --host` to expose it on your LAN.

## ⚙️ Configuration

All variables are optional in local development. Invalid configuration stops startup with a list of every problem. Real environment variables override `.env`.

| Variable | Default | Meaning |
|---|---|---|
| `APP_ENV` | `development` | `development`, `test` or `production` |
| `BACKEND_HOST` / `BACKEND_PORT` | `127.0.0.1` / `8000` | Bind address for `python -m app` |
| `DATABASE_PATH` | `data/crowdsense.sqlite3` | Relative paths resolve against `backend/` |
| `GTFS_ZIP` | `data/delhi_buses_static_gtfs_v1.zip` | ZIP read by the importer |
| `CORS_ALLOWED_ORIGINS` | the two Vite dev origins | Comma-separated; **required** (no `*`) in production |
| `LOG_LEVEL` | `INFO` | `DEBUG` to `CRITICAL` |
| `VITE_API_BASE_URL` | `http://127.0.0.1:8000/api/v1` | Frontend API base |
| `VITE_MAP_STYLE_URL` | *(none)* | Street basemap style. Without it, routes draw on a plain background |

## 📥 GTFS import safety

```powershell
python -m scripts.import_gtfs --validate-only   # never touches the database
```

1. The ZIP is checked first: CRCs, required files, headers and at least one calendar file.
2. A new staging database (`<db>.staging`) is built in one transaction with strict row validation. Bad rows are reported with file and line, and abort the import.
3. Keys, referential integrity, schedules, calendar, shapes and SQLite integrity are verified.
4. Only then is the live database replaced by atomic rename. If it is held open, the import fails safely.
5. The old database is kept as `<db>.previous` and restored automatically if post-swap verification fails.
6. Every attempt is recorded in `<db>.import-status.json` and surfaced by `/api/v1/health`.

Exit codes: `0` success, `1` import failed, `2` bad configuration. A leftover `<db>.import.lock` after a hard crash can be deleted manually.

## 🔌 API reference

Base path: `/api/v1`

| Group | Endpoints (`GET`) |
|---|---|
| 🧭 Planner | `/journeys/plan`, `/journeys/plan/{id}`, `/journeys/plan/config` |
| 🚌 Legacy journeys | `/journeys?origin_stop_id=&destination_stop_id=&departure=&limit=` |
| 🚏 Stops | `/stops`, `/stops?q=&mode=smart`, `/stops/{id}`, `/stops/{id}/departures`, `/stops/nearby?lat=&lon=`, `/clusters/{id}` |
| 🛣️ Routes | `/agencies`, `/routes`, `/routes/{id}`, `/routes/{id}/trips`, `/routes/{id}/shapes?geometry=true` |
| 🔄 Trips | `/trips/{id}`, `/trips/{id}/stop-times`, `/trips/{id}/shape?from_stop_id=&to_stop_id=`, `/shapes/{id}` |
| 📈 Data | `/services/active`, `/gtfs/summary`, `/gtfs/validation-report` |
| ❤️ Health | `/health`, `/health/live` |

Errors use one shape: `{"error": {"code", "message", "details?"}, "detail": "<message>"}`

`/health` returns **200** only when the database is reachable and GTFS data is loaded, otherwise **503** (`needs_setup` or `error`). Responses never contain file paths or raw exception text.

## 🧪 Testing

```powershell
cd backend;  python -m pytest -q
cd backend;  $env:CROWDSENSE_REAL_FEED_ZIP="data\delhi_buses_static_gtfs_v1.zip"; python -m pytest -q -m real_feed
cd backend;  python -m scripts.benchmark_queries --markdown
cd frontend; npm test; npm run build
```

Or run everything: `powershell -ExecutionPolicy Bypass -File scripts\verify.ps1`

| Suite (as of Phase 5) | Result |
|---|---|
| Backend | 570 tests (+9 real-feed) |
| Frontend | 249 tests (253 live) |
| Real-browser QA | 76 / 76 checks |

## ⚠️ Known limitations

- No real crowd data, live tracking or delay information. Scheduled departures are not predictions.
- The planner supports at most **one transfer**.
- The legacy `/journeys` endpoint is direct-only and skips previous-service-day trips running past midnight.
- Empty times at non-timepoint stops are stored as `NULL`, not interpolated (the Delhi feed has none).
- Not imported: `translations.txt`, Fares v2, areas, networks, location groups, booking rules, `locations.geojson`.
- Frequencies, transfers, pathways, levels, attributions and fares are tested with synthetic fixtures only.
- No authentication or rate limiting. Run the read-only API behind a trusted network or reverse proxy.
- Validation is not a GTFS compliance certification.

<details>
<summary><b>🔎 Delhi feed quirks</b></summary>

- `feed_info.txt` has 2 rows (the spec expects 1).
- 1,846 stop_times repeat the previous stop.
- `trip_headsign`, `direction_id` and `block_id` are empty for every trip.
- `stop_times.stop_dist` is empty and `fare_stage` is a non-GTFS extension.
- `calendar_dates.txt` is absent; there is one weekly service (2025-01-01 to 2040-01-01).

</details>

## 📚 Documentation

[Architecture](docs/ARCHITECTURE.md) • [Data model](docs/GTFS_DATA_MODEL.md) • [Ingestion](docs/GTFS_INGESTION.md) • [Validation rules](docs/VALIDATION_RULES.md) • [API](docs/API.md) • [Performance](docs/PERFORMANCE.md) • [Phase 4](docs/phase4/) • [Phase 5](docs/phase5/) • [Phase 6](docs/phase6/)

## 👨‍💻 Team

Built by a team of 3. Maintainer: **Vivek Kumar** ([@vivektyagi05](https://github.com/vivektyagi05))

<p align="center">🚌 <i>Know the crowd before you board.</i></p>