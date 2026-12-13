"""The crowd store: a SEPARATE SQLite file from the GTFS database.

Why separate: ``scripts.import_gtfs`` atomically replaces the GTFS database file. Passenger observations are not
re-creatable from the feed, so they must never live in a file that an import swaps out. GTFS identifiers are therefore
stored as plain text (no cross-file foreign keys) together with the GTFS feed fingerprint they were mapped against.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS ingest_runs(
    run_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name       TEXT NOT NULL,
    source_type       TEXT NOT NULL,
    data_origin       TEXT NOT NULL CHECK (data_origin IN ('real','synthetic_test')),
    file_name         TEXT,
    file_sha256       TEXT,
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    received          INTEGER NOT NULL DEFAULT 0,
    accepted          INTEGER NOT NULL DEFAULT 0,
    rejected          INTEGER NOT NULL DEFAULT 0,
    duplicates        INTEGER NOT NULL DEFAULT 0,
    summary_json      TEXT
);
CREATE TABLE IF NOT EXISTS raw_events(
    event_pk          INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key        TEXT NOT NULL UNIQUE,
    run_id            INTEGER NOT NULL REFERENCES ingest_runs(run_id),
    source_name       TEXT NOT NULL,
    source_type       TEXT NOT NULL,
    data_origin       TEXT NOT NULL CHECK (data_origin IN ('real','synthetic_test')),
    source_record_id  TEXT,
    vehicle_id        TEXT,
    trip_id           TEXT,
    route_id          TEXT,
    stop_id           TEXT,
    stop_sequence     INTEGER,
    event_ts          TEXT NOT NULL,            -- ISO-8601 with offset, normalised to the feed timezone
    event_date        TEXT NOT NULL,            -- calendar date of event_ts (NOT assumed to be the GTFS service day)
    source_service_date TEXT,                   -- service day exactly as the source stated it, if it did
    content_hash      TEXT NOT NULL,
    boarding          INTEGER,
    alighting         INTEGER,
    onboard           INTEGER,                  -- directly observed on-board count (APC) when the source has one
    initial_load      INTEGER,                  -- directly observed load at the first stop, when the source states it
    ingested_at       TEXT NOT NULL,
    quality_status    TEXT NOT NULL,
    quality_notes     TEXT,
    provenance_json   TEXT
);
CREATE INDEX IF NOT EXISTS idx_raw_trip ON raw_events(trip_id, event_date);
CREATE INDEX IF NOT EXISTS idx_raw_vehicle ON raw_events(vehicle_id, event_date);
CREATE TABLE IF NOT EXISTS rejected_records(
    rejected_pk       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id            INTEGER NOT NULL REFERENCES ingest_runs(run_id),
    line_no           INTEGER,
    reason_code       TEXT NOT NULL,
    reason_detail     TEXT,
    raw_excerpt       TEXT                      -- truncated, PII-bearing columns removed
);
CREATE TABLE IF NOT EXISTS vehicles(
    vehicle_id        TEXT PRIMARY KEY,
    capacity          INTEGER CHECK (capacity IS NULL OR capacity > 0),
    capacity_source   TEXT,
    data_origin       TEXT NOT NULL DEFAULT 'real'
);
CREATE TABLE IF NOT EXISTS vehicle_trip_assignments(
    vehicle_id        TEXT NOT NULL,
    service_date      TEXT NOT NULL,
    trip_id           TEXT NOT NULL,
    source            TEXT,
    PRIMARY KEY (vehicle_id, service_date, trip_id)
);
CREATE TABLE IF NOT EXISTS event_trip_map(
    event_pk          INTEGER PRIMARY KEY REFERENCES raw_events(event_pk),
    status            TEXT NOT NULL CHECK (status IN ('matched','unmatched','ambiguous','invalid')),
    method            TEXT,
    trip_id           TEXT,
    route_id          TEXT,
    service_date      TEXT,                     -- the GTFS service day the event was mapped to
    stop_sequence     INTEGER,
    reason            TEXT,
    candidate_count   INTEGER,
    gtfs_fingerprint  TEXT,
    mapped_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_map_trip ON event_trip_map(trip_id, service_date);
CREATE TABLE IF NOT EXISTS trip_reconstructions(
    trip_id           TEXT NOT NULL,
    service_date      TEXT NOT NULL,
    data_origin       TEXT NOT NULL,
    route_id          TEXT,
    vehicle_id        TEXT,
    status            TEXT NOT NULL CHECK (status IN ('complete','partial','invalid','unknown')),
    method            TEXT NOT NULL,
    stops_in_trip     INTEGER NOT NULL,
    stops_with_events INTEGER NOT NULL,
    issues_json       TEXT,
    built_at          TEXT NOT NULL,
    PRIMARY KEY (trip_id, service_date, data_origin)
);
CREATE TABLE IF NOT EXISTS segment_loads(
    trip_id           TEXT NOT NULL,
    service_date      TEXT NOT NULL,
    data_origin       TEXT NOT NULL,
    route_id          TEXT NOT NULL,
    direction_id      INTEGER,
    from_stop_id      TEXT NOT NULL,
    to_stop_id        TEXT NOT NULL,
    from_sequence     INTEGER NOT NULL,
    to_sequence       INTEGER NOT NULL,
    scheduled_dep_s   INTEGER,                  -- scheduled departure from from_stop, service-day seconds
    load              INTEGER,                  -- NULL unless the load is known
    capacity          INTEGER,
    capacity_source   TEXT,
    occupancy_pct     REAL,                     -- NULL unless load AND capacity are valid
    category          TEXT,
    kind              TEXT NOT NULL CHECK (kind IN ('observed','reconstructed','unknown')),
    status            TEXT NOT NULL CHECK (status IN ('complete','partial','invalid','unknown')),
    issue             TEXT,
    PRIMARY KEY (trip_id, service_date, data_origin, from_sequence)
);
CREATE INDEX IF NOT EXISTS idx_seg_route ON segment_loads(route_id, from_stop_id, to_stop_id);
CREATE TABLE IF NOT EXISTS profiles(
    data_origin       TEXT NOT NULL,
    route_id          TEXT NOT NULL,
    from_stop_id      TEXT NOT NULL,
    to_stop_id        TEXT NOT NULL,
    day_of_week       INTEGER NOT NULL,         -- 0=Monday .. 6=Sunday of the GTFS service date
    bucket            INTEGER NOT NULL,
    bucket_minutes    INTEGER NOT NULL,
    n_obs             INTEGER NOT NULL,
    n_dates           INTEGER NOT NULL,
    mean_load         REAL,
    median_load       REAL,
    min_load          INTEGER,
    max_load          INTEGER,
    p10_load          REAL,
    p90_load          REAL,
    n_capacity_obs    INTEGER NOT NULL,
    mean_occupancy    REAL,
    median_occupancy  REAL,
    category          TEXT,                     -- from median occupancy, only when n_capacity_obs supports it
    newest_service_date TEXT NOT NULL,
    oldest_service_date TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('valid','insufficient','stale')),
    built_at          TEXT NOT NULL,
    PRIMARY KEY (data_origin, route_id, from_stop_id, to_stop_id, day_of_week, bucket, bucket_minutes)
);
CREATE TABLE IF NOT EXISTS evaluations(
    evaluation_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    data_origin       TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('evaluated','unavailable')),
    model_version     TEXT NOT NULL,
    result_json       TEXT NOT NULL
);
"""


class CrowdStoreUnavailable(Exception):
    pass


def create_store(path: Path) -> None:
    """Create (or upgrade-in-place, additively) the crowd store. Safe to call repeatedly."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(DDL)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    finally:
        conn.close()


def open_store(path: Path, *, read_only: bool = True) -> sqlite3.Connection:
    """Open an EXISTING crowd store. Raises ``CrowdStoreUnavailable`` if missing; never creates one implicitly."""
    if not path.is_file():
        raise CrowdStoreUnavailable(f"crowd store not found: {path}")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None, timeout=5, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    if read_only:
        conn.execute("PRAGMA query_only = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        conn.close()
        raise CrowdStoreUnavailable(f"crowd store schema version {version}, expected {SCHEMA_VERSION}")
    return conn
