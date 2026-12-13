"""In-memory stop coordinates + spatial hash (6.8k stops: a few hundred KB), loaded once per database file.

Used for walking-transfer candidates. Stop identity is the ``stop_id``; two stops are only ever considered "close"
because of their coordinates, never because their names match."""
from __future__ import annotations

import math
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

from app.geo.planar import haversine_m
from app.routing.config import DEFAULT_CONFIG


@dataclass
class StopIndex:
    coords: dict[str, tuple[str, float, float]]                       # stop_id -> (name, lat, lon)
    cell_deg: float
    grid: dict[tuple[int, int], list[str]] = field(default_factory=dict)
    _near: dict[tuple[str, float], list[tuple[str, float]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for sid, (_, lat, lon) in sorted(self.coords.items()):
            self.grid.setdefault(self._cell(lat, lon), []).append(sid)

    def _cell(self, lat: float, lon: float) -> tuple[int, int]:
        return math.floor(lat / self.cell_deg), math.floor(lon / self.cell_deg)

    def get(self, stop_id: str) -> tuple[str, float, float] | None:
        return self.coords.get(stop_id)

    def distance_m(self, a: str, b: str) -> float:
        _, la, oa = self.coords[a]
        _, lb, ob = self.coords[b]
        return haversine_m(la, oa, lb, ob)

    def within(self, stop_id: str, radius_m: float) -> list[tuple[str, float]]:
        """``[(other_stop_id, straight_line_m)]`` for every OTHER stop within ``radius_m``, nearest first (ties by id)."""
        key = (stop_id, radius_m)
        hit = self._near.get(key)
        if hit is not None:
            return hit
        _, lat, lon = self.coords[stop_id]
        reach = max(1, math.ceil(math.degrees(radius_m / 6_371_000.0) * 1.01 / self.cell_deg))
        cy, cx = self._cell(lat, lon)
        out: list[tuple[str, float]] = []
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                for other in self.grid.get((cy + dy, cx + dx), ()):
                    if other == stop_id:
                        continue
                    d = haversine_m(lat, lon, self.coords[other][1], self.coords[other][2])
                    if d <= radius_m:
                        out.append((other, d))
        out.sort(key=lambda p: (p[1], p[0]))
        self._near[key] = out
        return out


_LOCK = threading.Lock()
_CACHE: dict[tuple[str, int, int], StopIndex] = {}


def _db_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main" and row[2]:
            return Path(row[2])
    return None


def get_stop_index(conn: sqlite3.Connection, cell_deg: float = DEFAULT_CONFIG.neighbour_cell_deg) -> StopIndex:
    """Cached per (file, mtime, size) so a re-imported database is picked up; in-memory databases are never cached."""
    path = _db_file(conn)
    key = None
    if path is not None and path.exists():
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size, cell_deg)  # type: ignore[assignment]
    with _LOCK:
        if key is not None and key in _CACHE:
            return _CACHE[key]
    rows = conn.execute("SELECT stop_id, stop_name, stop_lat, stop_lon FROM stops "
                        "WHERE stop_lat IS NOT NULL AND stop_lon IS NOT NULL").fetchall()
    index = StopIndex({r[0]: (r[1], r[2], r[3]) for r in rows}, cell_deg)
    if key is not None:
        with _LOCK:
            for old in [k for k in _CACHE if k[0] == key[0]]:
                del _CACHE[old]
            _CACHE[key] = index  # type: ignore[index]
    return index
