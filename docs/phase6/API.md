# Phase 6 API additions (all GET, read-only)
- `GET /api/v1/crowd/status`: data availability, decision-gate case (A-D), counts, what is needed.
- `GET /api/v1/crowd/config`: load convention, provisional thresholds, bucket size, sample minimums.
- `GET /api/v1/crowd/profile?route_id&from_stop_id&to_stop_id&service_date&time`: one directed-segment profile (`kind`, `profile_status`, sample counts, explanation, `prediction`).
- `GET /api/v1/crowd/evaluation`: latest chronological evaluation (or `unavailable` with the reason).
- `GET /api/v1/journeys/plan` / `/journeys/plan/{id}`: new `journey.crowd` (`NOT_AVAILABLE|PARTIAL|AVAILABLE`), `leg.crowd` (`unavailable|partial|available`), detail `leg.crowd.segments[]` incl. `geometry`.
- `meta.crowd` now `NOT_AVAILABLE|PARTIAL|AVAILABLE` (default unchanged).
Settings: `CROWD_DATABASE_PATH` (default next to the GTFS DB, must differ from it), `CROWD_ALLOW_SYNTHETIC` (default false; refused in production).
A missing or corrupt crowd store never breaks journey planning.
