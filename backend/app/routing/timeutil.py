"""GTFS time helpers. GTFS times are *service-day* seconds: ``25:10:00`` is 01:10 on the day AFTER the service date,
yet it belongs to the service date it started on. All engine arithmetic is in service-day seconds; conversion to a
calendar datetime happens only at the edge, from the service date's midnight."""
from __future__ import annotations

from datetime import date, datetime, timedelta

DAY_S = 86_400


def to_seconds(value: str | None) -> int | None:
    if not value:
        return None
    h, m, s = value.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def to_gtfs(seconds: int) -> str:
    """Zero-padded ``HH:MM:SS`` (hours may exceed 23); string order equals time order, as in the database."""
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def to_datetime(service_date: date, seconds: int) -> datetime:
    return datetime(service_date.year, service_date.month, service_date.day) + timedelta(seconds=seconds)
