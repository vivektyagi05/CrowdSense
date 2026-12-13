# Phase 5 testing and real-browser QA (executed results)

## Commands (PowerShell, from the repo root)
```powershell
cd backend
python -m pip install -r requirements-dev.txt
python -m scripts.import_gtfs            # real Delhi GTFS -> data/crowdsense.sqlite3 (needed for the real-feed tests)
python -m scripts.build_derived
python -m pytest -q                      # backend: unit + synthetic world + real-feed integration
$env:CROWDSENSE_REAL_FEED_ZIP = (Resolve-Path data\delhi_buses_static_gtfs_v1.zip)
python -m pytest tests/test_real_feed.py -q     # the 9 tests that are skipped without the zip
python -m scripts.benchmark_journeys --runs 7
cd ..\frontend
npm ci
npm test                                 # 249 pass, 4 live tests skipped
# live tests against a running backend (python -m app in another window):
$env:CROWDSENSE_LIVE_API = "http://127.0.0.1:8000/api/v1"; npm test     # 253 pass
npm run build
```

## Results (this sandbox, executed)
| Suite | Result |
|---|---|
| Backend baseline before Phase 5 (Phase 4 zip) | 481 passed, 9 skipped |
| Backend after Phase 5 | **570 passed**, 9 skipped (+89 new: 63 synthetic-world, 26 real-feed) |
| Backend `test_real_feed.py` with `CROWDSENSE_REAL_FEED_ZIP` set | 9 passed |
| Frontend after Phase 5 | **249 passed**, 4 skipped (live) |
| Frontend with `CROWDSENSE_LIVE_API` set (real backend) | **253 passed**, 0 skipped |
| `npm run build` | succeeds |

Test data: `tests/transit_world.py` is a **synthetic** feed (clearly test-only) built to hit every edge case with known answers (direct, reverse, pattern variation, loop, repeated stop, same-stop/walk/too-far/too-tight/same-name transfers, pickup/drop-off limits, midnight and `24:xx` times, calendar and calendar_dates). `tests/test_planner_real_feed.py` uses the **real** imported feed. `tests/planner_validator.py` is an *independent* SQL re-check used by both: it never calls the engine's own feasibility code. Frontend fixtures (`src/test/fixtures/plan-*.json`) are recorded real backend responses.

Existing tests were changed only where the contract intentionally changed (results page now uses the planner; map adapter has a new `lines` source/layers). Intent preserved: filters, sorting, compare, URL state, error/empty states, honesty rules (no crowd values). None were deleted or loosened; legacy single-trip detail pages and tests remain.

## Real browser QA (executed)
Headless Chromium (Playwright, `/opt/pw-browsers`, software WebGL), production build served by `vite preview` + real backend + real Delhi data, origin `http://localhost:5173` (the backend CORS allow-list). Script: `qa/browser_qa.py`; machine-readable result: `qa/browser_qa_report.json`; screenshots: `qa/screenshots/`.

**76 checks, 76 passed**, at 320, 375, 768, 1024 and 1440 px: no horizontal overflow (home/results/detail), journeys render, transfer chain with walk shown, one "Fastest" label, journey detail with two bus legs + a walk block, map canvas fills its frame, **map pixel check** (leg 1 blue, leg 2 orange and transfer marker present in the canvas), leg selection → highlighted map leg, phone Itinerary/Map switch and leg-selection jumps to map, keyboard autocomplete, same-stop rejection, empty state (backend message), no-service state, invalid stop, **API failure (request aborted) → error + Retry → recovers**, slow network (2.5 s delay) → loading state then results, forged journey id → "Journey not found", direct detail, timeline hover highlight, sort by fewest transfers, compare table, large result set, no unnamed controls.

Defects the real browser found and that were **fixed** (both pre-existing since Phase 4, which was never browser-verified):
1. The production build did not ship MapLibre's worker file ⇒ every map stayed on "Loading map…" (`setWorkerUrl` with a bundled `?url`; regression test added).
2. MapLibre's stylesheet overrode `.map__canvas { position:absolute }`, collapsing the container so the canvas was 300 px inside a taller frame (more specific selector; QA asserts canvas = frame size).
Also found and fixed in new UI: a walking transfer between two same-named stops read "INS Hostel to INS Hostel" (now shows stop ids and a same-name note).

Console/network noise during QA: only (a) Google Fonts requests failing because the sandbox is offline (pre-existing external stylesheet link), and (b) errors *deliberately provoked* by the tests (404 unknown stop, 400 bad journey id, aborted request). No page errors.

**Not verified / limits of this QA:** a real GPU or other browsers (Firefox, Safari, real phones) were not used; viewport emulation ≠ real device touch behaviour (bottom-sheet drag is no longer used on the detail page); headless screenshots cannot show the WebGL layer, so map evidence screenshots overlay a canvas read-back (QA-only) and the pixel check is the authoritative proof; no external basemap tiles (none configured; the map is intentionally tile-less); no screen-reader testing; no load testing.
