# Phase 6.0: data availability and source audit

Everything below was checked in the delivered repository on 2026-11-25, not assumed.

## 1. Phase 5 claims verified
| Claim | Evidence (executed) |
|---|---|
| Backend tests pass | `python -m pytest -q` with the real Delhi DB imported: **579 passed, 0 skipped** (before Phase 6). Without the real DB: 413 passed, 166 skipped (real-feed tests need the import). |
| Frontend tests pass | Phase 5 doc states 249 passed; after adding 12 Phase 6 tests: **261 passed, 4 skipped** (the skipped ones are live-API tests that need a running backend). |
| Real Delhi feed imported | `python -m scripts.import_gtfs` + `build_derived`: 6,812 stops, 2,554 routes, 65,322 trips, 2,385,381 stop_times, 765,633 shape points, 1 calendar row, 0 calendar_dates. |
| Journey engine, detail, geometry | Exercised through the API on the real feed during Phase 6 integration (plan in 22 to 84 ms with a crowd store attached, 25 ms without). Browser QA from Phase 5 was **not re-run** here. |

## 2. Passenger-data inventory
| Candidate | Result |
|---|---|
| ETM / e-ticket transaction files | **None in the repository.** A file-name and extension scan (`python -m scripts.crowd audit`, saved in `data_audit.json`) found 0 candidates (names containing etm, ticket, boarding, alighting, passenger, apc, avl, occupancy, ridership). |
| Boarding / alighting / on-board counts | None. |
| GPS / AVL records | None. |
| Vehicle capacity, vehicle ids | None. GTFS `trips.block_id` is empty for all 65,322 trips; there is no vehicle assignment. |
| Existing occupancy tables | None. The database has no passenger tables. |
| GTFS itself | Files: agency, stops, routes, trips, stop_times, calendar, shapes, feed_info. `stop_times.stop_dist` and `shape_dist_traveled` are geometry, not passengers. No GTFS-realtime occupancy. |
| Phase 3 memory of the project | The team plans to use 4-5 weeks of ETM/e-ticket records; they have **not been obtained** (stated by the team earlier). |

## 3. Decision gate: **Case D, no genuine passenger data available**
Nothing was fabricated. The following was built and tested instead, all of it reusable the moment real data arrives:
ingestion, GTFS mapping, load reconstruction, occupancy, profiles, prediction evaluation, journey integration and UI.
All real-data outputs are **unavailable** today, and the product says so ("Historical crowd data unavailable. ETM passenger data not connected.").

## 4. What can and cannot be calculated
| Calculable now | Blocked by missing data |
|---|---|
| Everything on synthetic, labelled test data (tests only) | Real on-board load, occupancy, crowd categories |
| Mapping quality of any events supplied | Real historical profiles |
| | Any prediction accuracy (requires >= 14 service dates and held-out later data) |

## 5. What the real data must contain to unlock each feature
See `GET /api/v1/crowd/status` (`needs`). In short: boardings **and** alightings (or on-board counts) per stop event, a GTFS trip id or a vehicle id plus duty roster or a route id with stop id and time, a stated start load, vehicle capacity, and enough history. Ticket sales alone cannot give on-board load: one ticket may cover several passengers, tickets can be missing, and nothing says where a passenger leaves. The ingester therefore rejects ticket rows that do not state how many passengers they cover, and the reconstructor refuses to compute load from sources without alightings.

## 6. Architecture decision
Passenger data lives in a **separate SQLite file** (`CROWD_DATABASE_PATH`, default `backend/data/crowd.sqlite3`). The GTFS importer atomically replaces the GTFS database, which would destroy passenger data stored inside it. The crowd store records the GTFS fingerprint (`source_sha256`) each mapping was made against.
