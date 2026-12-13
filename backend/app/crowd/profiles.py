"""Historical crowd profiles (Phase 6.5): aggregates of VALIDATED segment loads per directed segment, weekday and time bucket.

A profile is history, never a live count. Sample counts are stored with every row. Opposite directions, other routes and
other weekdays are never substituted for a missing profile, and capacities are never pooled: occupancy statistics are
computed from per-observation occupancy (each observation divided by ITS vehicle's capacity)."""
from __future__ import annotations

import statistics
from datetime import date, datetime, timezone
from itertools import groupby

from app.crowd.config import DEFAULT_CROWD_CONFIG, CrowdConfig, classify_occupancy, time_bucket


def percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        raise ValueError("empty")
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def profile_status(n_obs: int, newest: str, today: date, cfg: CrowdConfig) -> str:
    if n_obs < cfg.min_samples_valid:
        return "insufficient"
    if (today - date.fromisoformat(newest)).days > cfg.stale_after_days:
        return "stale"
    return "valid"


def build_profiles(crowd, cfg: CrowdConfig = DEFAULT_CROWD_CONFIG, *, today: date | None = None) -> dict:
    cfg.validate()
    today = today or date.today()
    now = datetime.now(timezone.utc).isoformat()
    rows = crowd.execute("SELECT data_origin, route_id, from_stop_id, to_stop_id, service_date, scheduled_dep_s, load, occupancy_pct FROM segment_loads "
                         "WHERE status='complete' AND load IS NOT NULL AND scheduled_dep_s IS NOT NULL").fetchall()
    keyed = []
    for r in rows:
        d = date.fromisoformat(r["service_date"])
        keyed.append((r["data_origin"], r["route_id"], r["from_stop_id"], r["to_stop_id"], d.weekday(), time_bucket(r["scheduled_dep_s"], cfg.bucket_minutes),
                      r["service_date"], r["load"], r["occupancy_pct"]))
    keyed.sort(key=lambda k: k[:6])
    out = {"profiles": 0, "valid": 0, "insufficient": 0, "stale": 0, "observations": len(keyed)}
    crowd.execute("BEGIN IMMEDIATE")
    try:
        crowd.execute("DELETE FROM profiles")
        for key, grp in groupby(keyed, key=lambda k: k[:6]):
            g = list(grp)
            loads = sorted(x[7] for x in g)
            occs = sorted(x[8] for x in g if x[8] is not None)
            dates = sorted({x[6] for x in g})
            n = len(loads)
            p10 = percentile(loads, .1) if n >= cfg.min_samples_percentiles else None
            p90 = percentile(loads, .9) if n >= cfg.min_samples_percentiles else None
            med_occ = statistics.median(occs) if occs else None
            category = classify_occupancy(med_occ, cfg) if med_occ is not None and len(occs) >= cfg.min_samples_valid else None
            status = profile_status(n, dates[-1], today, cfg)
            crowd.execute("INSERT INTO profiles(data_origin, route_id, from_stop_id, to_stop_id, day_of_week, bucket, bucket_minutes, n_obs, n_dates, mean_load, median_load,"
                          " min_load, max_load, p10_load, p90_load, n_capacity_obs, mean_occupancy, median_occupancy, category, newest_service_date, oldest_service_date, status, built_at)"
                          " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (*key, cfg.bucket_minutes, n, len(dates), statistics.fmean(loads), statistics.median(loads), loads[0], loads[-1], p10, p90, len(occs),
                           statistics.fmean(occs) if occs else None, med_occ, category, dates[-1], dates[0], status, now))
            out["profiles"] += 1
            out[status] += 1
        crowd.execute("COMMIT")
    except BaseException:
        if crowd.in_transaction:
            crowd.execute("ROLLBACK")
        raise
    return out


def explain_profile(p: dict) -> str:
    """Passenger-facing sentence; only states what the stored counts support."""
    if p["status"] == "insufficient":
        return f"Only {p['n_obs']} observed trip(s) on this segment in similar weekday time periods; too few to show a reliable crowd level."
    base = f"Based on {p['n_obs']} observed trip(s) on this segment across {p['n_dates']} service day(s) at similar weekday times."
    if p["status"] == "stale":
        base += f" The newest observation is from {p['newest_service_date']}, so this may be out of date."
    return base
