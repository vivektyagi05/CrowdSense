"""Crowd prediction baseline and its chronological evaluation (Phase 6.6).

Baseline ``historical_median_same_weekday_bucket_v1``: the median historical load of the same directed segment on the
same weekday in the same time bucket. Reference ``segment_median_all_times_v1`` ignores weekday and time. Both are
measured on held-out LATER dates. If the data is too thin, no accuracy number is produced and prediction is unavailable."""
from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from datetime import date, datetime, timezone

from app.crowd.config import DEFAULT_CROWD_CONFIG, CrowdConfig, classify_occupancy, time_bucket

MODEL_VERSION = "historical_median_same_weekday_bucket_v1"
REFERENCE_VERSION = "segment_median_all_times_v1"


def _metrics(pairs: list[tuple[float, float]]) -> dict | None:
    if not pairs:
        return None
    errs = [p - a for p, a in pairs]
    return {"n": len(errs), "mae": round(sum(abs(e) for e in errs) / len(errs), 3), "rmse": round(math.sqrt(sum(e * e for e in errs) / len(errs)), 3)}


def _is_peak(dep_s: int, cfg: CrowdConfig) -> bool:
    return any(a <= dep_s % 86400 < b for a, b in cfg.peak_windows_s)


def evaluate(crowd, cfg: CrowdConfig = DEFAULT_CROWD_CONFIG, *, origin: str = "real") -> dict:
    cfg.validate()
    rows = crowd.execute("SELECT route_id, from_stop_id, to_stop_id, service_date, scheduled_dep_s, load FROM segment_loads "
                         "WHERE status='complete' AND load IS NOT NULL AND scheduled_dep_s IS NOT NULL AND data_origin=?", (origin,)).fetchall()
    dates = sorted({r["service_date"] for r in rows})
    result: dict = {"model": MODEL_VERSION, "reference": REFERENCE_VERSION, "data_origin": origin, "observations": len(rows), "distinct_dates": len(dates),
                    "requirements": {"min_distinct_dates": cfg.min_distinct_dates, "min_test_observations": cfg.min_test_observations}}
    n_train = int(len(dates) * cfg.train_fraction)
    n_val = int(len(dates) * cfg.validation_fraction)
    train_d, val_d, test_d = set(dates[:n_train]), set(dates[n_train:n_train + n_val]), set(dates[n_train + n_val:])
    test_n = sum(1 for r in rows if r["service_date"] in test_d)
    if len(dates) < cfg.min_distinct_dates or test_n < cfg.min_test_observations:
        result.update(status="unavailable", test_observations=test_n,
                      reason=f"Not enough history to measure a prediction: {len(dates)} distinct service dates (need >= {cfg.min_distinct_dates}) and "
                             f"{test_n} held-out observations (need >= {cfg.min_test_observations}). No accuracy is reported.")
        return _store(crowd, origin, result)
    seg_all, seg_wb = defaultdict(list), defaultdict(list)
    for r in rows:
        if r["service_date"] in train_d:
            k = (r["route_id"], r["from_stop_id"], r["to_stop_id"])
            seg_all[k].append(r["load"])
            seg_wb[k + (date.fromisoformat(r["service_date"]).weekday(), time_bucket(r["scheduled_dep_s"], cfg.bucket_minutes))].append(r["load"])

    def run(split: set[str]) -> dict:
        base, ref, common_b, common_r = [], [], [], []
        by_bucket, by_seg, by_peak = defaultdict(list), defaultdict(list), defaultdict(list)
        total = 0
        for r in rows:
            if r["service_date"] not in split:
                continue
            total += 1
            k = (r["route_id"], r["from_stop_id"], r["to_stop_id"])
            kb = k + (date.fromisoformat(r["service_date"]).weekday(), time_bucket(r["scheduled_dep_s"], cfg.bucket_minutes))
            b = statistics.median(seg_wb[kb]) if len(seg_wb.get(kb, [])) >= cfg.min_samples_valid else None
            f = statistics.median(seg_all[k]) if len(seg_all.get(k, [])) >= cfg.min_samples_valid else None
            if b is not None:
                base.append((b, r["load"]))
                by_bucket[time_bucket(r["scheduled_dep_s"], cfg.bucket_minutes)].append((b, r["load"]))
                by_seg[k].append((b, r["load"]))
                by_peak["peak" if _is_peak(r["scheduled_dep_s"], cfg) else "off_peak"].append((b, r["load"]))
            if f is not None:
                ref.append((f, r["load"]))
            if b is not None and f is not None:
                common_b.append((b, r["load"]))
                common_r.append((f, r["load"]))
        return {"observations": total, "baseline": _metrics(base), "baseline_coverage": round(len(base) / total, 4) if total else None,
                "reference": _metrics(ref), "reference_coverage": round(len(ref) / total, 4) if total else None,
                "on_common_subset": {"baseline": _metrics(common_b), "reference": _metrics(common_r)},
                "by_peak": {k: _metrics(v) for k, v in sorted(by_peak.items())},
                "by_bucket": {str(k): _metrics(v) for k, v in sorted(by_bucket.items())},
                "by_segment_top_worst": sorted(({"segment": list(k), **_metrics(v)} for k, v in by_seg.items() if len(v) >= 5), key=lambda x: -x["mae"])[:10]}

    result.update(status="evaluated", split={"train_dates": [min(train_d), max(train_d)], "validation_dates": [min(val_d), max(val_d)] if val_d else None,
                                              "test_dates": [min(test_d), max(test_d)], "method": "chronological by service date; no random mixing"},
                  validation=run(val_d) if val_d else None, test=run(test_d))
    cmp = result["test"]["on_common_subset"]
    result["baseline_beats_reference_on_test"] = (bool(cmp["baseline"] and cmp["reference"]) and cmp["baseline"]["mae"] < cmp["reference"]["mae"])
    return _store(crowd, origin, result)


def _store(crowd, origin: str, result: dict) -> dict:
    crowd.execute("INSERT INTO evaluations(data_origin, created_at, status, model_version, result_json) VALUES (?,?,?,?,?)",
                  (origin, datetime.now(timezone.utc).isoformat(), result["status"], MODEL_VERSION, json.dumps(result)))
    return result


def latest_evaluation(crowd, origin: str = "real") -> dict | None:
    r = crowd.execute("SELECT result_json FROM evaluations WHERE data_origin=? ORDER BY evaluation_id DESC LIMIT 1", (origin,)).fetchone()
    return json.loads(r[0]) if r else None


def predict_from_profile(profile: dict, evaluation: dict | None, cfg: CrowdConfig = DEFAULT_CROWD_CONFIG) -> dict:
    """A prediction exists only if (a) the baseline was evaluated on held-out later dates AND beat the reference there,
    and (b) this segment/time has a valid (non-stale, sufficiently sampled) profile. Otherwise: unavailable, with the reason."""
    if evaluation is None or evaluation.get("status") != "evaluated":
        return {"status": "unavailable", "reason": "prediction accuracy has not been measured: not enough historical data (see evaluation)"}
    if not evaluation.get("baseline_beats_reference_on_test"):
        return {"status": "unavailable", "reason": "the baseline did not beat the simple reference on held-out data"}
    if profile is None or profile["status"] != "valid":
        return {"status": "unavailable", "reason": "no valid historical profile for this directed segment, weekday and time"}
    occ = profile["median_occupancy"] if profile["n_capacity_obs"] >= cfg.min_samples_valid else None
    return {"status": "available", "model_version": MODEL_VERSION, "predicted_load": profile["median_load"],
            "predicted_occupancy_pct": occ, "predicted_category": classify_occupancy(occ, cfg) if occ is not None else None,
            "training_data_period": [profile["oldest_service_date"], profile["newest_service_date"]], "sample_count": profile["n_obs"],
            "evaluation": {"test_mae": evaluation["test"]["on_common_subset"]["baseline"]["mae"], "reference_mae": evaluation["test"]["on_common_subset"]["reference"]["mae"],
                           "test_dates": evaluation["split"]["test_dates"]},
            "limitations": "Median of past loads for the same directed segment, weekday and time bucket. Not live; no real-time vehicle data is used."}
