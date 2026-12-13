"""Deterministic ranking, dominance filtering and result selection.

Strategies are all computed over the SAME candidate set (every non-dominated journey found inside the search window),
so a journey is only ever labelled "fastest" etc. relative to what this exact search compared. Every sort key ends in
``(departure, journey key)`` so identical inputs always give identical order."""
from __future__ import annotations

from app.routing.config import RoutingConfig, STRATEGIES
from app.routing.model import Journey


def _tail(j: Journey) -> tuple:
    return (j.service_date.isoformat(), j.dep_s, j.key)


def sort_key(strategy: str, j: Journey, cfg: RoutingConfig) -> tuple:
    if strategy == "fastest":
        return (j.duration_s, j.transfer_count, j.walking_m, *_abs(j))
    if strategy == "earliest_arrival":
        return (_abs_arr(j), j.transfer_count, j.walking_m, *_abs(j))
    if strategy == "fewest_transfers":
        return (j.transfer_count, j.duration_s, j.walking_m, *_abs(j))
    if strategy == "least_walking":
        return (j.walking_m, j.duration_s, j.transfer_count, *_abs(j))
    if strategy == "balanced":
        return (balanced_score(j, cfg), j.duration_s, *_abs(j))
    raise ValueError(f"unknown strategy {strategy!r}")


def _abs(j: Journey) -> tuple:
    return (j.service_date.toordinal() * 86_400 + j.dep_s, j.key)


def _abs_arr(j: Journey) -> int:
    return j.service_date.toordinal() * 86_400 + j.arr_s


def balanced_score(j: Journey, cfg: RoutingConfig) -> float:
    """Door-to-door minutes-equivalent in seconds: duration + a penalty per transfer + extra weight on walking time."""
    return j.duration_s + j.transfer_count * cfg.balanced_transfer_penalty_s + (cfg.balanced_walk_weight - 1.0) * j.walking_s


def dedupe(journeys: list[Journey]) -> list[Journey]:
    seen: dict[tuple, Journey] = {}
    for j in journeys:
        seen.setdefault(j.key, j)
    return list(seen.values())


def remove_dominated(journeys: list[Journey]) -> list[Journey]:
    """Drop journeys that another journey beats on every axis: leaves no earlier, arrives no later, no more transfers,
    no more walking - and is strictly better on at least one. The remainder is the Pareto set."""
    ordered = sorted(journeys, key=lambda j: (_abs_arr(j), j.transfer_count, j.walking_m, -(_abs(j)[0]), j.key))
    kept: list[Journey] = []
    for j in ordered:
        a_dep, a_arr = _abs(j)[0], _abs_arr(j)
        dominated = False
        for k in kept:
            k_dep, k_arr = _abs(k)[0], _abs_arr(k)
            if (k_dep >= a_dep and k_arr <= a_arr and k.transfer_count <= j.transfer_count and k.walking_m <= j.walking_m
                    and (k_dep, k_arr, k.transfer_count, k.walking_m) != (a_dep, a_arr, j.transfer_count, j.walking_m)):
                dominated = True
                break
        if not dominated:
            kept.append(j)
    return kept


def rank_all(journeys: list[Journey], cfg: RoutingConfig) -> dict[str, list[Journey]]:
    return {s: sorted(journeys, key=lambda j, s=s: sort_key(s, j, cfg)) for s in STRATEGIES}


def select(journeys: list[Journey], rankings: dict[str, list[Journey]], max_results: int, cfg: RoutingConfig) -> list[Journey]:
    """The best ``top_per_strategy`` of every strategy first (so the labelled bests are always present), then the
    earliest remaining departures, capped at ``max_results``; returned in departure order."""
    chosen: dict[tuple, Journey] = {}
    for strategy in STRATEGIES:
        for j in rankings[strategy][: cfg.top_per_strategy]:
            if len(chosen) < max_results or j.key in chosen:
                chosen.setdefault(j.key, j)
    for j in sorted(journeys, key=lambda j: (_abs(j)[0], _abs_arr(j), j.key)):
        if len(chosen) >= max_results:
            break
        chosen.setdefault(j.key, j)
    return sorted(chosen.values(), key=lambda j: (_abs(j)[0], _abs_arr(j), j.key))
