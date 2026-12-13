"""Every tunable value of the journey engine, in one place, with the reason for its default.

Nothing in :mod:`app.routing` hard-codes a transfer, walking or limit constant: everything reads a
:class:`RoutingConfig` (``DEFAULT_CONFIG`` unless a test or caller passes another). Defaults are deliberately
*conservative*: static GTFS has no delays, no pedestrian network and no real-time data, so the engine would
rather drop a borderline connection than present one that is likely to be missed.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RoutingConfig:
    # --- walking model -------------------------------------------------------------------------------------------
    # GTFS has no footpath network, so a walking transfer is ESTIMATED from the two stops' coordinates:
    #   walking_distance = straight_line_distance * walk_circuity_factor
    #   walking_time     = walking_distance / walking_speed_mps
    walk_circuity_factor: float = 1.3      # urban street grids are ~25-40% longer than the crow flies
    walking_speed_mps: float = 1.2         # ~4.3 km/h: slower than the 1.4 m/s textbook figure (crowded Delhi pavements)
    max_transfer_walk_m: float = 400.0     # estimated walking distance; ~5.5 min. Longer "transfers" are not offered
    # --- transfer timing -----------------------------------------------------------------------------------------
    min_transfer_time_s: int = 180         # same-stop change: get off, find the next bus, board. Buses are not "in sync"
    walk_boarding_buffer_s: int = 120      # extra margin after a walk (cross a road, reach the right bay)
    tight_transfer_slack_s: int = 300      # slack below this is reported as a warning (still feasible, but fragile)
    max_transfer_wait_s: int = 45 * 60     # waiting longer than this at a transfer is not a sensible journey
    # --- search bounds -------------------------------------------------------------------------------------------
    default_window_minutes: int = 120      # first-bus departures considered after the requested time
    max_window_minutes: int = 240
    max_journey_duration_s: int = 4 * 3600  # a candidate longer than this (boarding to arrival) is discarded
    max_transfers: int = 1                 # the engine implements direct and one-transfer journeys only
    default_max_results: int = 10
    max_results_cap: int = 30
    top_per_strategy: int = 3              # each ranking strategy's best N are always included in the result
    max_first_leg_rows: int = 120_000      # hard cap on SQL rows read for first-leg candidates
    max_second_leg_rows: int = 200_000     # hard cap on SQL rows read for last-leg candidates
    max_candidates: int = 4_000            # cap on transfer candidates entering dominance filtering
    neighbour_cell_deg: float = 0.004      # spatial hash cell (~440 m) for nearby-stop lookup
    # --- ranking -------------------------------------------------------------------------------------------------
    balanced_transfer_penalty_s: int = 600  # "balanced": each transfer counts as 10 extra minutes of travel
    balanced_walk_weight: float = 1.5      # ...and walking time counts 1.5x (walking is more tiring than riding)

    @property
    def max_straight_line_m(self) -> float:
        """Largest straight-line gap between two stops that can still satisfy ``max_transfer_walk_m``."""
        return self.max_transfer_walk_m / self.walk_circuity_factor


DEFAULT_CONFIG = RoutingConfig()
STRATEGIES = ("fastest", "earliest_arrival", "fewest_transfers", "least_walking", "balanced")
SCHEDULE_BASIS = "static_gtfs_schedule"
