"""Internal journey model (what the engine reasons about). The API schemas in ``app.schemas_planner`` are built from
these; nothing here knows about HTTP."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class BusLeg:
    """One ride on ONE trip between two of its calls. Times are service-day seconds of ``Journey.service_date``."""
    trip_id: str
    route_id: str
    board_stop_id: str
    alight_stop_id: str
    board_seq: int
    alight_seq: int
    dep_s: int
    arr_s: int

    @property
    def ride_s(self) -> int:
        return self.arr_s - self.dep_s


@dataclass(frozen=True)
class Transfer:
    """The connection between two bus legs. ``kind`` is ``same_stop`` (identical stop_id) or ``walk`` (two different
    stops, joined only because their COORDINATES are close: names are never used)."""
    kind: str
    from_stop_id: str
    to_stop_id: str
    straight_line_m: float
    walking_m: int
    walking_s: int
    connection_s: int      # next departure - previous arrival
    wait_s: int            # connection_s - walking_s (time spent standing at the stop)
    slack_s: int           # wait_s - required buffer: how much margin the connection has


@dataclass(frozen=True)
class Journey:
    service_date: date
    legs: tuple[BusLeg, ...]
    transfers: tuple[Transfer, ...] = ()

    @property
    def dep_s(self) -> int:
        return self.legs[0].dep_s

    @property
    def arr_s(self) -> int:
        return self.legs[-1].arr_s

    @property
    def duration_s(self) -> int:
        return self.arr_s - self.dep_s

    @property
    def in_vehicle_s(self) -> int:
        return sum(leg.ride_s for leg in self.legs)

    @property
    def walking_m(self) -> int:
        return sum(t.walking_m for t in self.transfers)

    @property
    def walking_s(self) -> int:
        return sum(t.walking_s for t in self.transfers)

    @property
    def waiting_s(self) -> int:
        return sum(t.wait_s for t in self.transfers)

    @property
    def transfer_count(self) -> int:
        return len(self.legs) - 1

    @property
    def key(self) -> tuple:
        return (self.service_date.isoformat(), *((l.trip_id, l.board_seq, l.alight_seq) for l in self.legs))
