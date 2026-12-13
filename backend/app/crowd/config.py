"""Provisional, configurable product parameters. None of these are official transport standards."""
from __future__ import annotations

from dataclasses import dataclass

# Load convention (one, everywhere): a segment's load is the number of passengers ON BOARD while the bus travels from
# stop i to stop i+1, i.e. the load AFTER boardings and alightings at stop i were applied:
#     load(segment i -> i+1) = load(segment i-1 -> i) + boardings(i) - alightings(i)
LOAD_CONVENTION = "on_board_after_stop_events"

SOURCE_TYPES = ("apc_onboard_count", "etm_boarding_alighting", "etm_boarding_only", "ticket_transactions", "synthetic_test")
ORIGIN_REAL, ORIGIN_SYNTHETIC = "real", "synthetic_test"

# data kinds shown to the passenger
KIND_OBSERVED, KIND_RECONSTRUCTED, KIND_HISTORICAL, KIND_PREDICTED, KIND_UNAVAILABLE = (
    "observed", "reconstructed", "historical", "predicted", "unavailable")

CATEGORY_LABELS = {"low": "Low", "moderate": "Moderate", "high": "High", "very_high": "Very high"}


@dataclass(frozen=True)
class CrowdConfig:
    # occupancy thresholds (upper bounds, inclusive): <=low_max Low; <=moderate_max Moderate; <=high_max High; else Very high
    low_max_pct: float = 40.0
    moderate_max_pct: float = 70.0
    high_max_pct: float = 90.0
    # historical profile
    bucket_minutes: int = 30
    min_samples_valid: int = 5            # fewer valid observations than this -> "insufficient", never presented as a profile
    min_samples_percentiles: int = 20     # percentiles are only computed from at least this many observations
    stale_after_days: int = 90            # newest contributing observation older than this -> "stale"
    # reconstruction
    max_over_capacity_ratio: float = 1.0  # load above capacity*ratio is flagged invalid (never clamped)
    # prediction evaluation gate
    min_distinct_dates: int = 14
    min_test_observations: int = 30
    train_fraction: float = 0.6
    validation_fraction: float = 0.2
    peak_windows_s: tuple[tuple[int, int], ...] = ((7 * 3600, 10 * 3600), (17 * 3600, 20 * 3600))  # provisional, not an official definition

    def validate(self) -> None:
        if not 0 < self.low_max_pct < self.moderate_max_pct < self.high_max_pct:
            raise ValueError("crowd thresholds must satisfy 0 < low < moderate < high")
        if self.bucket_minutes not in (5, 10, 15, 20, 30, 60):
            raise ValueError("bucket_minutes must divide an hour: 5, 10, 15, 20, 30 or 60")
        if self.min_samples_valid < 1 or self.min_samples_percentiles < self.min_samples_valid:
            raise ValueError("min_samples_percentiles must be >= min_samples_valid >= 1")
        if not 0 < self.train_fraction < 1 or not 0 <= self.validation_fraction < 1 - self.train_fraction:
            raise ValueError("train/validation fractions must leave a non-empty test share")


DEFAULT_CROWD_CONFIG = CrowdConfig()


def time_bucket(service_seconds: int, bucket_minutes: int) -> int:
    """Index of the bucket containing a service-day time (seconds may exceed 86400: GTFS after-midnight trips)."""
    return int(service_seconds // (bucket_minutes * 60))


def bucket_label(bucket: int, bucket_minutes: int) -> str:
    start = bucket * bucket_minutes
    end = start + bucket_minutes
    f = lambda m: f"{(m // 60) % 24:02d}:{m % 60:02d}"  # noqa: E731
    return f"{f(start)}-{f(end)}" + (" (after midnight, same service day)" if start >= 24 * 60 else "")


def classify_occupancy(pct: float, cfg: CrowdConfig = DEFAULT_CROWD_CONFIG) -> str:
    if pct < 0:
        raise ValueError("occupancy percentage cannot be negative")
    if pct <= cfg.low_max_pct:
        return "low"
    if pct <= cfg.moderate_max_pct:
        return "moderate"
    if pct <= cfg.high_max_pct:
        return "high"
    return "very_high"
