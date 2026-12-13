"""Phase 5 SYNTHETIC transit world: every edge case the journey engine must get right, with known answers.
Test-only data (labelled SYNTHETIC in docs/phase5/TESTING.md). Real-feed behaviour is covered separately by
tests/test_planner_real_feed.py against the imported Delhi GTFS."""
from __future__ import annotations

LAT0, LON0 = 28.60, 77.20


def at(dlat_m: float = 0.0, dlon_m: float = 0.0) -> tuple[float, float]:
    """Point offset from the world origin by metres north/east (local flat-earth approximation)."""
    return LAT0 + dlat_m / 111_195.0, LON0 + dlon_m / (111_195.0 * 0.8776)


# stop_id -> (name, (lat, lon))
STOPS: dict[str, tuple[str, tuple[float, float]]] = {
    # straight corridor, 600 m apart going east, along y = 0
    **{f"P{i}": (f"Pine {i}", at(0, 600 * i)) for i in range(4)},
    # loop corner stops (rectangle 600 x 600 m)
    "Q0": ("Quad 0", at(3000, 0)), "Q1": ("Quad 1", at(3000, 600)), "Q2": ("Quad 2", at(3600, 600)),
    # repeated-stop route
    "S0": ("Sal 0", at(6000, 0)), "S1": ("Sal 1", at(6000, 600)), "S2": ("Sal 2", at(6600, 600)), "S3": ("Sal 3", at(6600, 0)),
    # transfer world: T0 -> X -> TD (same stop), T0 -> W1 ~ W2 -> TD (walk 150 m), far W3
    "T0": ("Terminal Origin", at(9000, 0)), "X": ("Exchange", at(9000, 3000)), "TD": ("Terminal Dest", at(9000, 6000)),
    "W1": ("Walk One", at(10000, 3000)), "W2": ("Walk Two", at(10000, 3150)), "W3": ("Walk Far", at(10000, 3700)),
    # same NAME, different places: must never be treated as one stop
    "N1": ("Central", at(12000, 3000)), "N2": ("Central", at(12000, 5000)),
    # restricted calls
    "R0": ("Restrict 0", at(15000, 0)), "R1": ("Restrict 1", at(15000, 600)), "R2": ("Restrict 2", at(15000, 1200)),
    # midnight corridor
    "M0": ("Midnight 0", at(18000, 0)), "M1": ("Midnight 1", at(18000, 3000)),
    # service-calendar corridor
    "C0": ("Cal 0", at(21000, 0)), "C1": ("Cal 1", at(21000, 3000)),
    # walking-only connection: U0 -> W1 (UA1), then walk to W2
    "U0": ("Unique Origin", at(13000, 3000)),
    # a stop that no trip serves
    "LONELY": ("Lonely", at(24000, 0)),
}

# (route_id, trip_id, service_id, [(stop_id, "HH:MM", extra)], shape?)   extra = (pickup_type, drop_off_type) or None
TRIPS: list[tuple] = [
    # direct corridor + reverse + pattern variation
    ("RD", "RD1", "S1", [("P0", "08:00"), ("P1", "08:10"), ("P2", "08:20"), ("P3", "08:30")], True),
    ("RD", "RD2", "S1", [("P0", "09:00"), ("P1", "09:10"), ("P2", "09:20"), ("P3", "09:30")], True),
    ("RD", "RD_SKIP", "S1", [("P0", "08:40"), ("P2", "08:55"), ("P3", "09:05")], True),          # same route, other stop pattern
    ("RR", "RREV", "S1", [("P3", "08:05"), ("P2", "08:15"), ("P1", "08:25"), ("P0", "08:35")], True),
    # circular route: Q0 Q1 Q2 Q0
    ("RL", "L1", "S1", [("Q0", "08:00"), ("Q1", "08:05"), ("Q2", "08:10"), ("Q0", "08:20")], False),
    # repeated stop inside a trip: S0 S1 S2 S1 S3
    ("RS", "RS1", "S1", [("S0", "08:00"), ("S1", "08:05"), ("S2", "08:10"), ("S1", "08:15"), ("S3", "08:25")], False),
    # same-stop transfer: T0 -> X (08:20), X -> TD at 08:30 (ok), 08:21 (1 min: impossible), 08:23 (3 min: exactly the minimum)
    ("TA", "TA1", "S1", [("T0", "08:00"), ("X", "08:20")], True),
    ("TB", "TB_OK", "S1", [("X", "08:30"), ("TD", "08:50")], True),
    ("TC", "TC_TOO_SOON", "S1", [("X", "08:21"), ("TD", "08:41")], True),
    ("TE", "TE_EDGE", "S1", [("X", "08:23"), ("TD", "08:43")], True),
    # walking transfer: T0 -> W1 (08:20); W2 -> TD 08:30 (ok); W3 -> TD 08:30 (too far); W2 -> TD 08:23 (too tight)
    ("WA", "WA1", "S1", [("T0", "08:00"), ("W1", "08:20")], True),
    ("WB", "WB_OK", "S1", [("W2", "08:30"), ("TD", "08:50")], True),
    ("WC", "WC_FAR", "S1", [("W3", "08:30"), ("TD", "08:50")], True),
    ("WD", "WD_TIGHT", "S1", [("W2", "08:23"), ("TD", "08:43")], True),
    ("UA", "UA1", "S1", [("U0", "08:00"), ("W1", "08:20")], True),
    # same name, different places
    ("NA", "NA1", "S1", [("T0", "08:00"), ("N1", "08:20")], True),
    ("NB", "NB1", "S1", [("N2", "08:40"), ("TD", "09:00")], True),
    # pickup / drop-off restrictions: R0 (no boarding) -> R1 -> R2 (no alighting)
    ("RP", "RP1", "S1", [("R0", "08:00", (1, 0)), ("R1", "08:05", (0, 0)), ("R2", "08:10", (0, 1))], False),
    ("RQ", "RQ1", "S1", [("R1", "08:20", (0, 0)), ("R2", "08:25", (0, 0))], False),
    # past midnight: service day D, times >= 24:00
    ("RM", "M_LATE", "S1", [("M0", "23:50"), ("M1", "24:20")], False),
    ("RM", "M_EARLY", "S1", [("M0", "24:05"), ("M1", "24:35")], False),
    # a corridor that only runs on Mondays (service SMON), and one only on an added date (S2 via calendar_dates)
    ("RC", "CMON", "SMON", [("C0", "10:00"), ("C1", "10:30")], False),
    ("RC", "CADD", "S2", [("C0", "11:00"), ("C1", "11:30")], False),
]

MONDAY = "2026-11-09"       # a Monday
ADDED_DATE = "2026-11-10"   # Tuesday: SMON does not run, S2 is added by calendar_dates


def _hhmm_to_gtfs(t: str) -> str:
    return t + ":00"


def _shape_rows(shape_id: str, pts: list[tuple[float, float]]) -> str:
    out, n = [], 0
    for (la0, lo0), (la1, lo1) in zip(pts, pts[1:]):
        for k in range(4):                         # 3 interpolated points per hop, all ON the straight stop-to-stop line
            f = k / 4
            out.append(f"{shape_id},{la0 + (la1 - la0) * f:.6f},{lo0 + (lo1 - lo0) * f:.6f},{n}")
            n += 1
    la, lo = pts[-1]
    out.append(f"{shape_id},{la:.6f},{lo:.6f},{n}")
    return "\n".join(out) + "\n"


def feed() -> dict[str, str]:
    stops = "stop_id,stop_name,stop_lat,stop_lon\n" + "".join(f"{k},{n},{la:.6f},{lo:.6f}\n" for k, (n, (la, lo)) in STOPS.items())
    routes = sorted({t[0] for t in TRIPS})
    trips_txt, st_txt, shapes_txt = [], [], []
    for route, trip, service, calls, with_shape in TRIPS:
        shape_id = f"SH_{trip}" if with_shape else ""
        trips_txt.append(f"{route},{service},{trip},{shape_id}")
        if with_shape:
            shapes_txt.append(_shape_rows(shape_id, [STOPS[c[0]][1] for c in calls]))
        for i, c in enumerate(calls):
            pick, drop = (c[2] if len(c) > 2 else ("", ""))
            st_txt.append(f"{trip},{_hhmm_to_gtfs(c[1])},{_hhmm_to_gtfs(c[1])},{c[0]},{i + 1},{pick},{drop}")
    return {
        "stops.txt": stops,
        "routes.txt": "route_id,route_short_name,route_long_name,route_type\n" + "".join(f"{r},{r},{r} line,3\n" for r in routes),
        "trips.txt": "route_id,service_id,trip_id,shape_id\n" + "\n".join(trips_txt) + "\n",
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type\n" + "\n".join(st_txt) + "\n",
        "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n" + "".join(shapes_txt),
        "calendar.txt": ("service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                         "S1,1,1,1,1,1,1,1,20250101,20401231\n"
                         "SMON,1,0,0,0,0,0,0,20250101,20401231\n"
                         "S2,0,0,0,0,0,0,0,20250101,20401231\n"),
        "calendar_dates.txt": "service_id,date,exception_type\nS2,20261110,1\n",
    }
