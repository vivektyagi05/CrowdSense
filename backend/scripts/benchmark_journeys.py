"""Journey-engine benchmark on the real imported database (read-only).

    python -m scripts.benchmark_journeys [--runs 7] [--json out.json]

Categories: nearby pair, long journey, many-route pair, transfer-only pair, busiest stops, circular route, late night.
Reports cold (first call) and warm median / p95 / max, plus SQL rows read. Deterministic pair selection."""
from __future__ import annotations

import argparse
import json
import statistics
import time

from app.config import Settings
from app.db import connect
from app.routing import service
from app.routing.candidates import SearchStats  # noqa: F401  (imported for the type of meta only)


def pick_pairs(conn) -> list[tuple[str, str, str, str]]:
    q = lambda sql, *a: conn.execute(sql, a).fetchall()  # noqa: E731
    busiest = [r[0] for r in q("SELECT stop_id FROM stop_times GROUP BY stop_id ORDER BY COUNT(*) DESC, stop_id LIMIT 4")]
    pairs = [("106", "216", "nearby / direct", "08:00:00"), ("271", "1046", "multiple routes", "08:00:00"),
             ("106", "1046", "transfer", "08:00:00"), ("4470", "1", "short", "08:00:00")]
    # a long journey: first and last stop of the trip with the most stops
    a = b = None
    for (trip,) in q("SELECT trip_id FROM stop_times GROUP BY trip_id ORDER BY COUNT(*) DESC, trip_id LIMIT 3000"):
        a = q("SELECT stop_id FROM stop_times WHERE trip_id=? ORDER BY stop_sequence LIMIT 1", trip)[0][0]
        b = q("SELECT stop_id FROM stop_times WHERE trip_id=? ORDER BY stop_sequence DESC LIMIT 1", trip)[0][0]
        if a != b:
            break
    pairs.append((a, b, "long journey (longest trip)", "08:00:00"))
    # a circular trip: first stop == last stop
    loop = q("SELECT f.trip_id, f.stop_id FROM stop_times f JOIN stop_times l ON l.trip_id = f.trip_id WHERE f.stop_sequence = 0 AND l.stop_sequence = "
             "(SELECT MAX(stop_sequence) FROM stop_times WHERE trip_id = f.trip_id) AND l.stop_id = f.stop_id AND (SELECT COUNT(*) FROM stop_times WHERE trip_id=f.trip_id) > 8 "
             "ORDER BY f.trip_id LIMIT 1")
    if loop:
        mid = q("SELECT stop_id FROM stop_times WHERE trip_id=? AND stop_sequence=4", loop[0][0])[0][0]
        pairs.append((loop[0][1], mid, "circular route", "08:00:00"))
    pairs.append((busiest[0], busiest[1], "two busiest stops", "08:00:00"))
    pairs.append((busiest[2], busiest[3], "busiest stops (peak 09:00)", "09:00:00"))
    pairs.append(("106", "216", "late night 23:30", "23:30:00"))
    return pairs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=7)
    ap.add_argument("--json")
    args = ap.parse_args()
    conn = connect(Settings.from_env().database_path, read_only=True)
    rows = []
    for o, d, label, t in pick_pairs(conn):
        times, last = [], None
        for _ in range(args.runs):
            t0 = time.perf_counter()
            last = service.search_journeys(conn, o, d, f"2026-11-11T{t}", window_minutes=120, max_results=10)
            times.append((time.perf_counter() - t0) * 1000)
        warm = sorted(times[1:])
        rows.append({"label": label, "origin": o, "destination": d, "time": t, "status": last.status, "compared": last.meta.compared_count,
                     "direct": last.meta.direct_count, "transfer": last.meta.transfer_count, "cold_ms": round(times[0], 1),
                     "warm_median_ms": round(statistics.median(warm), 1), "warm_max_ms": round(warm[-1], 1)})
    print(f"{'case':34}{'o->d':>14}{'status':>12}{'cmp':>5}{'dir':>5}{'xfer':>6}{'cold':>9}{'median':>9}{'max':>9}")
    for r in rows:
        print(f"{r['label']:34}{r['origin'] + '->' + r['destination']:>14}{r['status']:>12}{r['compared']:>5}{r['direct']:>5}{r['transfer']:>6}{r['cold_ms']:>9}{r['warm_median_ms']:>9}{r['warm_max_ms']:>9}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, indent=2)


if __name__ == "__main__":
    main()
