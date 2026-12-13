"""SYNTHETIC passenger events for tests of the Phase 6 crowd engine, laid over the synthetic Phase 5 transit world.
Test-only. Everything produced here is marked data_origin='synthetic_test' when ingested and is never real Delhi data."""
from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

CAPACITY = 50
# RD1 (route RD): P0 08:00, P1 08:10, P2 08:20, P3 08:30. Events per stop: (boarding, alighting)
BASE = {"P0": (10, 0), "P1": (6, 2), "P2": (3, 8)}     # terminus P3 alights everyone left
STOPS = ["P0", "P1", "P2", "P3"]
TIMES = {"P0": "08:00:00", "P1": "08:10:00", "P2": "08:20:00", "P3": "08:30:00"}
HEADER = ["source_record_id", "vehicle_id", "trip_id", "route_id", "stop_id", "stop_sequence", "event_ts", "boarding", "alighting", "onboard", "initial_load"]


def trip_rows(day: date, trip="RD1", vehicle="BUS1", extra_board=0, tag="") -> list[list]:
    rows, load = [], 0
    for i, s in enumerate(STOPS):
        b, a = BASE.get(s, (0, 0))
        if s == "P0":
            b += extra_board
        if s == "P3":
            a = load
        load += b - a
        rows.append([f"{tag}{trip}-{day}-{s}", vehicle, trip, "", s, i + 1, f"{day}T{TIMES[s]}+05:30", b, a, "", 0 if i == 0 else ""])
    return rows


def write_csv(path: Path, rows: list[list], header=HEADER) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return path


def many_days(path: Path, start: date, days: int, trip="RD1") -> Path:
    """One RD1 run per day; the first-stop boardings vary by weekday so the weekday profile is meaningful."""
    rows = []
    for k in range(days):
        d = start + timedelta(days=k)
        rows += trip_rows(d, trip, extra_board=d.weekday())
    return write_csv(path, rows)
