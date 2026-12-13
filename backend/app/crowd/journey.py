"""Phase 6.7: attach crowd information to Phase 5 journeys WITHOUT touching the routing engine.

For each bus leg the directed segments between boarding and alighting are read from that trip's own stop_times (so the
direction and sequence are exactly the journey's), and each segment is looked up independently by
(route, from-stop, to-stop, weekday of the service date, time bucket of the scheduled departure from the from-stop).
No route-wide value is ever copied onto segments, and nothing is borrowed from other routes or the opposite direction."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from app.crowd import predict as predict_mod
from app.crowd.config import CATEGORY_LABELS, DEFAULT_CROWD_CONFIG, KIND_HISTORICAL, KIND_PREDICTED, KIND_UNAVAILABLE, CrowdConfig, bucket_label, time_bucket
from app.crowd.profiles import explain_profile
from app.routing.timeutil import to_seconds
from app.schemas_planner import Geometry, JourneyCrowd, LegCrowd, SegmentCrowd

CATEGORY_ORDER = ("low", "moderate", "high", "very_high")
NOT_CONNECTED = "ETM passenger data not connected."
NO_OBSERVATIONS = "No validated passenger observations exist for this route segment, weekday and time."


@dataclass
class CrowdContext:
    """What the planner endpoints know about the crowd store for this request. ``conn`` is None when no store exists."""
    conn: sqlite3.Connection | None = None
    allow_synthetic: bool = False
    cfg: CrowdConfig = DEFAULT_CROWD_CONFIG
    _state: dict | None = None

    def origins(self) -> tuple[str, ...]:
        return ("real", "synthetic_test") if self.allow_synthetic else ("real",)

    def state(self) -> dict:
        """Cheap, cached facts: do ANY usable profiles exist, and was prediction evaluated?"""
        if self._state is None:
            st = {"has_profiles": False, "evaluation": None}
            if self.conn is not None:
                q = ",".join("?" * len(self.origins()))
                st["has_profiles"] = self.conn.execute(f"SELECT 1 FROM profiles WHERE data_origin IN ({q}) AND bucket_minutes=? LIMIT 1", (*self.origins(), self.cfg.bucket_minutes)).fetchone() is not None
                st["evaluation"] = predict_mod.latest_evaluation(self.conn, "real")
            self._state = st
        return self._state

    def unavailable_reason(self) -> str:
        if self.conn is None:
            return NOT_CONNECTED
        return NO_OBSERVATIONS


def _unavailable_leg(reason: str) -> LegCrowd:
    return LegCrowd(status="unavailable", reason=reason, kinds=[])


def _segments_for_leg(gtfs: sqlite3.Connection, trip_id: str, b_seq: int, a_seq: int) -> list[tuple]:
    rows = gtfs.execute("SELECT stop_sequence, stop_id, departure_time, arrival_time FROM stop_times WHERE trip_id=? AND stop_sequence>=? AND stop_sequence<=? ORDER BY stop_sequence",
                        (trip_id, b_seq, a_seq)).fetchall()
    return [(r[0], r[1], to_seconds(r[2] or r[3])) for r in rows]


def _fetch_profiles(ctx: CrowdContext, route_id: str, dow: int, keys: list[tuple[str, str, int]]) -> dict[tuple, sqlite3.Row]:
    out: dict[tuple, sqlite3.Row] = {}
    origins = ctx.origins()
    oq = ",".join("?" * len(origins))
    for i in range(0, len(keys), 200):
        part = keys[i:i + 200]
        vals = ",".join("(?,?,?)" for _ in part)
        params = [route_id, dow, ctx.cfg.bucket_minutes, *origins] + [v for k in part for v in k]
        sql = (f"SELECT * FROM profiles WHERE route_id=? AND day_of_week=? AND bucket_minutes=? AND data_origin IN ({oq}) "
               f"AND (from_stop_id, to_stop_id, bucket) IN (VALUES {vals})")
        for r in ctx.conn.execute(sql, params):
            k = (r["from_stop_id"], r["to_stop_id"], r["bucket"])
            if k not in out or r["data_origin"] == "real":      # prefer real over synthetic if both exist (synthetic only when allowed)
                out[k] = r
    return out


def _segment(ctx: CrowdContext, a: tuple, b: tuple, dow: int, profile: sqlite3.Row | None, evaluation: dict | None) -> SegmentCrowd:
    base = dict(from_stop_id=a[1], to_stop_id=b[1], from_sequence=a[0], to_sequence=b[0], day_of_week=dow)
    bucket = time_bucket(a[2], ctx.cfg.bucket_minutes) if a[2] is not None else None
    if bucket is not None:
        base["time_bucket"] = bucket_label(bucket, ctx.cfg.bucket_minutes)
    if profile is None:
        return SegmentCrowd(**base, kind=KIND_UNAVAILABLE, profile_status="none", sample_count=0, reason=NO_OBSERVATIONS)
    p = dict(profile)
    common = dict(base, profile_status=p["status"], sample_count=p["n_obs"], service_days=p["n_dates"], newest_service_date=p["newest_service_date"], data_origin=p["data_origin"])
    if p["status"] == "insufficient":
        return SegmentCrowd(**common, kind=KIND_UNAVAILABLE, reason=explain_profile(p))
    occ = p["median_occupancy"] if p["n_capacity_obs"] >= ctx.cfg.min_samples_valid else None
    cat = p["category"]
    pred = predict_mod.predict_from_profile(p, evaluation, ctx.cfg) if p["data_origin"] == "real" else {"status": "unavailable"}
    kind = KIND_PREDICTED if pred["status"] == "available" else KIND_HISTORICAL
    expl = explain_profile(p)
    if cat is None:
        expl += " Vehicle capacity was not known for these observations, so only passenger counts are shown, not occupancy."
    if p["data_origin"] == "synthetic_test":
        expl = "SYNTHETIC TEST DATA, not real passenger observations. " + expl
    return SegmentCrowd(**common, kind=kind, category=cat, category_label=CATEGORY_LABELS.get(cat) if cat else None,
                        median_load=p["median_load"], occupancy_pct=round(occ, 1) if occ is not None else None, explanation=expl)


def leg_crowd(ctx: CrowdContext, gtfs: sqlite3.Connection, route_id: str, trip_id: str, b_seq: int, a_seq: int, service_date, *, detail: bool,
              with_geometry: bool = False, tolerance_m: float | None = None) -> LegCrowd:
    if ctx.conn is None or not ctx.state()["has_profiles"]:
        return _unavailable_leg(ctx.unavailable_reason())
    calls = _segments_for_leg(gtfs, trip_id, b_seq, a_seq)
    if len(calls) < 2:
        return _unavailable_leg("The leg has no stop pairs to evaluate.")
    pairs = list(zip(calls, calls[1:]))
    keys = [(a[1], b[1], time_bucket(a[2], ctx.cfg.bucket_minutes)) for a, b in pairs if a[2] is not None]
    profs = _fetch_profiles(ctx, route_id, service_date.weekday(), keys)
    evaluation = ctx.state()["evaluation"]
    segs = []
    for a, b in pairs:
        prof = profs.get((a[1], b[1], time_bucket(a[2], ctx.cfg.bucket_minutes))) if a[2] is not None else None
        segs.append(_segment(ctx, a, b, service_date.weekday(), prof, evaluation))
    shown = [s for s in segs if s.kind != KIND_UNAVAILABLE]
    if detail and with_geometry:
        for seg, (a, _b) in zip(segs, pairs):
            if seg.kind != KIND_UNAVAILABLE:
                seg.geometry = _segment_geometry(gtfs, trip_id, seg, a[2], tolerance_m)
    cats = [s.category for s in shown if s.category]
    top = max(cats, key=CATEGORY_ORDER.index) if cats else None
    status = "unavailable" if not shown else "available" if len(shown) == len(segs) else "partial"
    return LegCrowd(status=status, segments_total=len(segs), segments_available=len(shown), highest_category=top,
                    highest_category_label=CATEGORY_LABELS.get(top) if top else None, kinds=sorted({s.kind for s in shown}),
                    synthetic=any(s.data_origin == "synthetic_test" for s in shown),
                    reason=None if shown else NO_OBSERVATIONS, segments=segs if detail else None)


def _segment_geometry(gtfs: sqlite3.Connection, trip_id: str, seg: SegmentCrowd, dep_s: int | None, tolerance_m: float | None) -> Geometry:
    """The real shape between exactly these two stops, from the same validated projection that draws the whole leg.
    Anything unreliable is reported as such and nothing is drawn (never a straight line between stops)."""
    from app.errors import AppError
    from app.routing.timeutil import to_gtfs
    from app.services.leg_service import get_leg_shape
    try:
        shape = get_leg_shape(gtfs, trip_id, seg.from_stop_id, seg.to_stop_id, board=to_gtfs(dep_s) if dep_s is not None else None, tolerance_m=tolerance_m)
    except AppError as exc:
        return Geometry(status="unreliable_projection", reason=exc.code)
    if shape["status"] != "ok":
        return Geometry(status=shape["status"], reason=shape.get("reason"))
    return Geometry(status="ok", coordinates=shape["coordinates"], data_basis=shape["data_basis"], point_count_returned=shape["point_count_returned"],
                    tolerance_m=shape["tolerance_m"], length_m=shape["length_m"])


def journey_crowd(legs: list[LegCrowd], ctx: CrowdContext) -> JourneyCrowd:
    bus = [l for l in legs if l is not None]
    if not bus:
        return JourneyCrowd()
    total = sum(l.segments_total or 0 for l in bus)
    avail = sum(l.segments_available or 0 for l in bus)
    if avail == 0:
        return JourneyCrowd(status="NOT_AVAILABLE", label="Historical crowd data unavailable.", reason=bus[0].reason or NOT_CONNECTED,
                            segments_total=total or None, segments_available=0 if total else None)
    cats = [l.highest_category for l in bus if l.highest_category]
    top = max(cats, key=CATEGORY_ORDER.index) if cats else None
    kinds = sorted({k for l in bus for k in l.kinds})
    synthetic = any(l.synthetic for l in bus)
    status = "AVAILABLE" if avail == total else "PARTIAL"
    label = (f"Highest segment crowd: {CATEGORY_LABELS[top]}" if top else "Passenger counts available; occupancy unavailable") + ("" if status == "AVAILABLE" else f" ({avail} of {total} segments have data)")
    return JourneyCrowd(status=status, label=label, segments_total=total, segments_available=avail, highest_category=top,
                        highest_category_label=CATEGORY_LABELS.get(top) if top else None, kinds=kinds, synthetic=synthetic)


def attach(ctx: CrowdContext, gtfs: sqlite3.Connection, journeys, service_dates: dict | None = None, *, detail: bool,
           with_geometry: bool = False, tolerance_m: float | None = None) -> None:
    """Fill ``leg.crowd`` for every bus leg and ``journey.crowd`` in place. ``journeys`` are API models (JourneyOut/JourneyDetail)."""
    from datetime import date as _date
    for j in journeys:
        sd = _date.fromisoformat(j.service_date)
        crowd_legs: list[LegCrowd] = []
        for leg in j.legs:
            if leg.type != "bus":
                continue
            leg.crowd = leg_crowd(ctx, gtfs, leg.route.route_id, leg.trip_id, leg.board_sequence, leg.alight_sequence, sd, detail=detail,
                                  with_geometry=with_geometry, tolerance_m=tolerance_m)
            crowd_legs.append(leg.crowd)
        j.crowd = journey_crowd(crowd_legs, ctx)
