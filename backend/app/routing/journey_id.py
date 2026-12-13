"""Stateless journey identifiers.

A journey id is the journey itself, compactly encoded: ``j1.`` + base64url(JSON ``[service_date, [trip, board_seq,
alight_seq], ...]``). It contains only public timetable identifiers. Opening an id never trusts it: the detail
service re-reads every call from the database and re-runs the same feasibility checks as the search, so a forged or
stale id is rejected rather than rendered."""
from __future__ import annotations

import base64
import json
from datetime import date

from app.errors import AppError
from app.routing.model import BusLeg, Journey

PREFIX = "j1."
MAX_ID_LENGTH = 600


def encode_journey_id(journey: Journey) -> str:
    payload = [journey.service_date.isoformat(), *[[l.trip_id, l.board_seq, l.alight_seq] for l in journey.legs]]
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_journey_id(value: str) -> tuple[date, list[tuple[str, int, int]]]:
    """Return ``(service_date, [(trip_id, board_seq, alight_seq), ...])`` or raise a 400 ``invalid_journey_id``."""
    def bad() -> AppError:
        return AppError(400, "invalid_journey_id", "This journey id is not valid. Search again to get a current one.")
    if not value.startswith(PREFIX) or len(value) > MAX_ID_LENGTH:
        raise bad()
    body = value[len(PREFIX):]
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode("utf-8"))
        service_date = date.fromisoformat(payload[0])
        legs = [(str(t), int(b), int(a)) for t, b, a in payload[1:]]
    except Exception:  # noqa: BLE001 - any malformed id is a client error
        raise bad() from None
    if not 1 <= len(legs) <= 2 or any(b < 0 or a <= b or not t for t, b, a in legs):
        raise bad()
    return service_date, legs


def legs_to_journey_input(legs: list[BusLeg]) -> list[tuple[str, int, int]]:
    return [(l.trip_id, l.board_seq, l.alight_seq) for l in legs]
