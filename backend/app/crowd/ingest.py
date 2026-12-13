"""Passenger-event ingestion: validate, normalise, de-duplicate, audit. Idempotent: re-running a file adds nothing.

Nothing is silently discarded: every rejected row is stored in ``rejected_records`` with a reason code, and every run
stores exact counts. Personally identifying columns are never read into the store.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator
from zoneinfo import ZoneInfo

from app.crowd.config import ORIGIN_REAL, ORIGIN_SYNTHETIC, SOURCE_TYPES

FEED_TZ = "Asia/Kolkata"
MAX_COUNT = 500          # a single stop event above this is implausible for one bus; rejected, not clamped
CANONICAL = ("source_record_id", "vehicle_id", "trip_id", "route_id", "stop_id", "stop_sequence", "event_ts",
             "boarding", "alighting", "onboard", "initial_load", "service_date")
# Columns that identify a person or a payment instrument. They are dropped on read and never stored or echoed.
PII_PATTERN = re.compile(r"(passenger_?name|^name$|phone|mobile|msisdn|e-?mail|aadhaar|aadhar|\bpan\b|card|upi|ticket_?holder|"
                         r"customer|address|imei|device_?id|user_?id)", re.I)
ID_COLUMNS = ("vehicle_id", "trip_id", "route_id", "stop_id", "source_record_id")
INT_COLUMNS = ("stop_sequence", "boarding", "alighting", "onboard", "initial_load")


@dataclass
class IngestSummary:
    run_id: int = 0
    received: int = 0
    accepted: int = 0
    rejected: int = 0
    duplicates: int = 0
    conflicting_duplicates: int = 0
    invalid_timestamps: int = 0
    out_of_order_in_file: int = 0
    dropped_pii_columns: list[str] = field(default_factory=list)
    unmapped_columns: list[str] = field(default_factory=list)
    reject_reasons: dict[str, int] = field(default_factory=dict)
    missing_field_counts: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class RowRejected(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


def parse_timestamp(raw: str, tz_name: str = FEED_TZ) -> datetime:
    """ISO-8601 or common 'YYYY-MM-DD HH:MM:SS' / 'DD-MM-YYYY HH:MM:SS'. Naive values are interpreted in the feed
    timezone (a stated, documented assumption); offsets are honoured. Raises ValueError otherwise."""
    value = (raw or "").strip()
    if not value:
        raise ValueError("empty timestamp")
    tz = ZoneInfo(tz_name)
    dt = None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M"):
            try:
                dt = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        raise ValueError(f"unparseable timestamp {value!r}")
    dt = dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)
    if not (2000 <= dt.year <= 2100):
        raise ValueError(f"implausible year {dt.year}")
    return dt


def normalise_id(raw) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in ("nan", "null", "none", "na", "n/a"):
        return None
    return re.sub(r"\.0$", "", s) if re.fullmatch(r"\d+\.0", s) else s


def _to_int(raw, name: str) -> int | None:
    if raw is None or str(raw).strip() == "" or str(raw).strip().lower() in ("nan", "null", "none"):
        return None
    try:
        f = float(str(raw).strip())
    except ValueError:
        raise RowRejected("invalid_number", f"{name}={raw!r}") from None
    if f != int(f):
        raise RowRejected("non_integer_count", f"{name}={raw!r}")
    v = int(f)
    if v < 0:
        raise RowRejected("negative_count", f"{name}={v}")
    if name != "stop_sequence" and v > MAX_COUNT:
        raise RowRejected("implausible_count", f"{name}={v} (> {MAX_COUNT})")
    return v


def normalise_row(raw: dict, source_type: str, tz_name: str = FEED_TZ) -> dict:
    """Validate one source row already keyed by canonical names. Returns the normalised dict or raises RowRejected."""
    row: dict = {k: raw.get(k) for k in CANONICAL}
    for k in ID_COLUMNS:
        row[k] = normalise_id(row[k])
    for k in INT_COLUMNS:
        row[k] = _to_int(row[k], k)
    if not row["stop_id"]:
        raise RowRejected("missing_stop_id")
    if not (row["trip_id"] or row["vehicle_id"] or row["route_id"]):
        raise RowRejected("missing_trip_vehicle_route", "need at least one of trip_id, vehicle_id, route_id")
    try:
        ts = parse_timestamp(str(row["event_ts"] or ""), tz_name)
    except ValueError as exc:
        raise RowRejected("invalid_timestamp", str(exc)) from None
    row["event_ts"] = ts.isoformat()
    row["event_date"] = ts.date().isoformat()
    sd = normalise_id(row.pop("service_date"))
    if sd:
        try:
            row["source_service_date"] = datetime.fromisoformat(sd).date().isoformat()
        except ValueError:
            raise RowRejected("invalid_service_date", sd) from None
    else:
        row["source_service_date"] = None
    if source_type == "apc_onboard_count" and row["onboard"] is None:
        raise RowRejected("missing_onboard", "apc_onboard_count rows must carry an on-board count")
    if source_type in ("etm_boarding_alighting", "synthetic_test") and row["boarding"] is None and row["alighting"] is None and row["onboard"] is None:
        raise RowRejected("missing_counts", "no boarding, alighting or on-board count")
    if source_type == "etm_boarding_only" and row["boarding"] is None:
        raise RowRejected("missing_boarding")
    if source_type == "ticket_transactions" and row["boarding"] is None:
        raise RowRejected("missing_boarding", "a ticket row must state how many passengers it covers; one ticket is never assumed to be one passenger")
    return row


def dedupe_key(source_name: str, row: dict) -> tuple[str, str]:
    content = json.dumps([row["vehicle_id"], row["trip_id"], row["route_id"], row["stop_id"], row["stop_sequence"], row["event_ts"],
                          row["boarding"], row["alighting"], row["onboard"], row["initial_load"]], separators=(",", ":"))
    content_hash = hashlib.sha256(content.encode()).hexdigest()
    ident = row["source_record_id"] or content_hash
    return hashlib.sha256(f"{source_name}|{ident}".encode()).hexdigest(), content_hash


def read_rows(path: Path, column_map: dict[str, str] | None = None) -> Iterator[tuple[int, dict, list[str], list[str]]]:
    """Yield (line_no, canonical-keyed dict, dropped_pii_cols, unmapped_cols). CSV (.csv) or JSON Lines (.jsonl/.ndjson).
    ``column_map`` maps canonical name -> source column name; unmapped canonical names are read by their own name."""
    column_map = column_map or {}
    suffix = path.suffix.lower()
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        if suffix == ".csv":
            reader = csv.DictReader(fh)
            records: Iterable[tuple[int, dict]] = ((i + 2, r) for i, r in enumerate(reader))
        elif suffix in (".jsonl", ".ndjson"):
            def gen():
                for i, line in enumerate(fh, 1):
                    if line.strip():
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            yield i, {"__bad_json__": line[:200]}
                            continue
                        yield i, obj if isinstance(obj, dict) else {"__bad_json__": line[:200]}
            records = gen()
        else:
            raise ValueError(f"unsupported file type {suffix!r}: use .csv or .jsonl")
        seen_cols: set[str] | None = None
        for line_no, rec in records:
            if seen_cols is None:
                seen_cols = set(rec.keys())
            pii = sorted(c for c in rec if c and PII_PATTERN.search(str(c)))
            mapped_sources = set(column_map.values()) | set(CANONICAL)
            unmapped = sorted(c for c in rec if c not in mapped_sources and c not in pii and c != "__bad_json__")
            out = {canon: rec.get(column_map.get(canon, canon)) for canon in CANONICAL}
            if "__bad_json__" in rec:
                out["__bad_json__"] = True
            yield line_no, out, pii, unmapped


def _excerpt(row: dict) -> str:
    safe = {k: row.get(k) for k in CANONICAL if k != "source_record_id" and row.get(k) not in (None, "")}
    return json.dumps(safe, default=str)[:300]


def ingest_events(conn: sqlite3.Connection, path: Path, *, source_name: str, source_type: str, data_origin: str,
                  column_map: dict[str, str] | None = None, tz_name: str = FEED_TZ, batch_size: int = 5000) -> IngestSummary:
    """Ingest one file. ``conn`` must be a read-write crowd-store connection (autocommit)."""
    if source_type not in SOURCE_TYPES:
        raise ValueError(f"unknown source_type {source_type!r}; choose from {SOURCE_TYPES}")
    if data_origin not in (ORIGIN_REAL, ORIGIN_SYNTHETIC):
        raise ValueError("data_origin must be 'real' or 'synthetic_test'")
    if (source_type == "synthetic_test") != (data_origin == ORIGIN_SYNTHETIC):
        raise ValueError("synthetic_test data must use data_origin='synthetic_test', and real data must not be typed synthetic_test")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute("INSERT INTO ingest_runs(source_name, source_type, data_origin, file_name, file_sha256, started_at) VALUES (?,?,?,?,?,?)",
                       (source_name, source_type, data_origin, path.name, sha, now))
    run_id = cur.lastrowid
    s = IngestSummary(run_id=run_id)
    pii_cols: set[str] = set()
    unmapped_cols: set[str] = set()
    last_ts: dict[tuple, str] = {}
    pending: list[tuple[int, dict, str, str]] = []

    def reject(line_no: int, code: str, detail: str, row: dict) -> None:
        s.rejected += 1
        s.reject_reasons[code] = s.reject_reasons.get(code, 0) + 1
        if code == "invalid_timestamp":
            s.invalid_timestamps += 1
        conn.execute("INSERT INTO rejected_records(run_id, line_no, reason_code, reason_detail, raw_excerpt) VALUES (?,?,?,?,?)",
                     (run_id, line_no, code, detail[:300], _excerpt(row)))

    def flush() -> None:
        if not pending:
            return
        keys = [p[2] for p in pending]
        existing: dict[str, str] = {}
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            for k, h in conn.execute(f"SELECT dedupe_key, content_hash FROM raw_events WHERE dedupe_key IN ({','.join('?' * len(part))})", part):
                existing[k] = h
        in_batch: dict[str, str] = {}
        conn.execute("BEGIN IMMEDIATE")
        try:
            for line_no, row, key, chash in pending:
                prior = existing.get(key) or in_batch.get(key)
                if prior is not None:
                    if prior == chash:
                        s.duplicates += 1
                    else:
                        s.conflicting_duplicates += 1
                        reject(line_no, "conflicting_duplicate", "same source_record_id already ingested with different content", row)
                    continue
                notes = []
                if row["onboard"] is None and row["boarding"] is None and row["alighting"] is None:
                    notes.append("no counts")
                conn.execute(
                    "INSERT INTO raw_events(dedupe_key, run_id, source_name, source_type, data_origin, source_record_id, vehicle_id, trip_id, route_id,"
                    " stop_id, stop_sequence, event_ts, event_date, source_service_date, content_hash, boarding, alighting, onboard, initial_load,"
                    " ingested_at, quality_status, quality_notes, provenance_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (key, run_id, source_name, source_type, data_origin, row["source_record_id"], row["vehicle_id"], row["trip_id"], row["route_id"],
                     row["stop_id"], row["stop_sequence"], row["event_ts"], row["event_date"], row["source_service_date"], chash, row["boarding"],
                     row["alighting"], row["onboard"], row["initial_load"], now, "accepted", "; ".join(notes) or None,
                     json.dumps({"file": path.name, "line": line_no, "sha256": sha})))
                in_batch[key] = chash
                s.accepted += 1
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        pending.clear()

    for line_no, raw, pii, unmapped in read_rows(path, column_map):
        s.received += 1
        pii_cols.update(pii)
        unmapped_cols.update(unmapped)
        if raw.get("__bad_json__"):
            reject(line_no, "malformed_json", "", {})
            continue
        try:
            row = normalise_row(raw, source_type, tz_name)
        except RowRejected as exc:
            for k in ("stop_id", "trip_id", "vehicle_id", "event_ts"):
                if exc.code.startswith("missing") and k in exc.code:
                    s.missing_field_counts[k] = s.missing_field_counts.get(k, 0) + 1
            reject(line_no, exc.code, exc.detail, raw)
            continue
        group = (row["trip_id"] or row["vehicle_id"], row["event_date"])
        if group in last_ts and row["event_ts"] < last_ts[group]:
            s.out_of_order_in_file += 1
        last_ts[group] = max(last_ts.get(group, ""), row["event_ts"])
        key, chash = dedupe_key(source_name, row)
        pending.append((line_no, row, key, chash))
        if len(pending) >= batch_size:
            flush()
    flush()
    s.dropped_pii_columns = sorted(pii_cols)
    s.unmapped_columns = sorted(unmapped_cols)
    conn.execute("UPDATE ingest_runs SET finished_at=?, received=?, accepted=?, rejected=?, duplicates=?, summary_json=? WHERE run_id=?",
                 (datetime.now(timezone.utc).isoformat(), s.received, s.accepted, s.rejected, s.duplicates, json.dumps(s.as_dict()), run_id))
    return s


def ingest_vehicles(conn: sqlite3.Connection, path: Path, *, data_origin: str = ORIGIN_REAL, capacity_source: str = "") -> dict:
    """CSV with columns vehicle_id, capacity[, capacity_source]. Upserts; a blank/invalid capacity is rejected, never defaulted."""
    ok = bad = 0
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        for rec in csv.DictReader(fh):
            vid = normalise_id(rec.get("vehicle_id"))
            try:
                cap = _to_int(rec.get("capacity"), "capacity")
            except RowRejected:
                cap = None
            if not vid or not cap or cap <= 0:
                bad += 1
                continue
            conn.execute("INSERT INTO vehicles(vehicle_id, capacity, capacity_source, data_origin) VALUES (?,?,?,?) "
                         "ON CONFLICT(vehicle_id) DO UPDATE SET capacity=excluded.capacity, capacity_source=excluded.capacity_source, data_origin=excluded.data_origin",
                         (vid, cap, rec.get("capacity_source") or capacity_source or None, data_origin))
            ok += 1
    return {"accepted": ok, "rejected": bad}


def ingest_assignments(conn: sqlite3.Connection, path: Path) -> dict:
    """CSV with vehicle_id, service_date, trip_id[, source]: a documented vehicle->trip assignment (e.g. a duty roster)."""
    ok = bad = 0
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        for rec in csv.DictReader(fh):
            vid, trip = normalise_id(rec.get("vehicle_id")), normalise_id(rec.get("trip_id"))
            try:
                sd = datetime.fromisoformat((rec.get("service_date") or "").strip()).date().isoformat()
            except ValueError:
                sd = None
            if not (vid and trip and sd):
                bad += 1
                continue
            conn.execute("INSERT OR IGNORE INTO vehicle_trip_assignments(vehicle_id, service_date, trip_id, source) VALUES (?,?,?,?)",
                         (vid, sd, trip, rec.get("source") or None))
            ok += 1
    return {"accepted": ok, "rejected": bad}
