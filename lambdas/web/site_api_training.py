"""lambdas/web/site_api_training.py — training + strength endpoints (training_overview, strength_benchmarks, strength_deep_dive, benchmark_trends, workouts).

Split out of site_api_observatory.py (#1654 slice 3 — god-module breakup). The
routed handler entrypoints stay in the site_api_observatory facade as thin
delegators; this module holds the logic. Handlers receive the facade's globals()
as `_g` and read the monkeypatched/injectable state (table / _query_source /
_experiment_date / EXPERIMENT_START) via `_g["<name>"]`. This module does NOT
import the facade — no import cycle. All other shared helpers come straight from
site_api_common (identical binding semantics to the pre-split facade).
"""

import json
import os
from datetime import datetime, timedelta, timezone
from typing import cast

from boto3.dynamodb.conditions import Key
from common.digest_utils import filter_day_rows
from common.metric_truth import steps_by_date as resolved_steps_by_date  # #4630 — the ONE steps resolver
from experiment.phase_filter import with_phase_filter  # ADR-058
from training import (
    session_count,  # #5387: THE session count — one gym visit is one visit, its minutes once
    zone2_minutes,  # #4627: THE Zone 2 computation (shared with /api/zone2 and the MCP tool)
)
from training.muscle_volume import normalize_hevy_items, working_sets_by_muscle  # #4071/#4095 — THE per-muscle computation

from web.site_api_common import (
    CORS_HEADERS,
    PT,
    USER_PREFIX,
    _decimal_to_float,
    _error,
    _ok,
    _window_span,
    logger,
)

_TRAIN_BLUEPRINT_PUBLIC = os.environ.get("TRAINING_BLUEPRINT_PUBLIC", "").strip().lower() in ("1", "true", "yes")

_MIN_DAILY_AVG_N = 3

_MIN_WEEKLY_WINDOW_DAYS = 7

_LANDMARKS = {
    "Chest": {"MEV": 8, "MAV_lo": 12, "MAV_hi": 16, "MRV": 20},
    "Back": {"MEV": 10, "MAV_lo": 14, "MAV_hi": 20, "MRV": 25},
    "Shoulders": {"MEV": 8, "MAV_lo": 12, "MAV_hi": 20, "MRV": 25},
    "Quads": {"MEV": 8, "MAV_lo": 12, "MAV_hi": 16, "MRV": 20},
    "Hamstrings": {"MEV": 6, "MAV_lo": 10, "MAV_hi": 14, "MRV": 18},
    "Glutes": {"MEV": 6, "MAV_lo": 10, "MAV_hi": 14, "MRV": 18},
    "Biceps": {"MEV": 6, "MAV_lo": 10, "MAV_hi": 14, "MRV": 20},
    "Triceps": {"MEV": 6, "MAV_lo": 10, "MAV_hi": 14, "MRV": 20},
    "Calves": {"MEV": 8, "MAV_lo": 12, "MAV_hi": 16, "MRV": 20},
    "Core": {"MEV": 4, "MAV_lo": 6, "MAV_hi": 16, "MRV": 25},
}


def _compute_muscle_volume(hevy_items, num_weeks, start_date=None, end_date=None):
    """Per-muscle working-set volume vs MEV/MAV/MRV landmarks (sets/week).

    #4095: delegates the actual per-set attribution and counting to the ONE
    computation, `training.muscle_volume.working_sets_by_muscle` (#4071) — one
    primary muscle per set, a secondary only where the taxonomy names it (at
    `SECONDARY_FRACTION`), warm-ups excluded by the set `type` field, whole-day
    windows. This function's own job is only mapping that count onto the site's
    MEV/MAV/MRV landmark bands and status labels — it no longer classifies a
    single set itself (the old `_MUSCLE_MAP`/`_classify_muscles` credited every
    muscle named in a keyword row, so Quads and Hamstrings read identical).
    """
    workouts = normalize_hevy_items(hevy_items)
    counted = working_sets_by_muscle(workouts, start_date, end_date)
    muscles = counted["muscles"]
    out = []
    for m in sorted(muscles, key=lambda x: muscles[x]["total_sets"], reverse=True):
        total = muscles[m]["total_sets"]
        spw = round(total / num_weeks, 1) if num_weeks else total
        lm = _LANDMARKS.get(m, {"MEV": 0, "MAV_lo": 0, "MAV_hi": 0, "MRV": 99})
        if spw < lm["MEV"]:
            status = "under"
        elif spw <= lm["MAV_hi"]:
            status = "optimal"
        elif spw <= lm["MRV"]:
            status = "high"
        else:
            status = "over"
        out.append(
            {
                "muscle": m,
                "sets_per_week": spw,
                "total_sets": total,
                "MEV": lm["MEV"],
                "MAV_lo": lm["MAV_lo"],
                "MAV_hi": lm["MAV_hi"],
                "MRV": lm["MRV"],
                "status": status,
            }
        )
    return out


def _act_minutes(a):
    return float(a.get("duration_minutes") or a.get("moving_time_minutes") or (a.get("moving_time_seconds") or 0) / 60 or 0)


def _dated_activities(visits) -> list:
    """The Strava activities the counted visits hold (seam-folded, Hevy's own push dropped as its
    session's echo — #5387 retired `_dedup_whoop`, the pre-seam same-day same-sport WHOOP drop),
    each stamped with its part's Pacific day (`_day_date`) on a copy."""
    return [{**a, "_day_date": p["date"]} for v in visits for p in v["parts"] for a in p["activities"]]


_MODALITY_MAP = {
    "WeightTraining": "strength",
    "Workout": "strength",
    "Walk": "walking",
    "Hike": "hiking",
    "Ride": "cycling",
    "VirtualRide": "cycling",
    "Stretch": "stretching",
    "Yoga": "stretching",
    "Soccer": "soccer",
    "Breathwork": "breathwork",
    "Mobility": "stretching",  # #5387: a Hevy mobility block (the pliability session folds into it)
}
_MOD_KEYS = ["strength", "walking", "cycling", "stretching", "soccer", "hiking", "breathwork", "other"]


def _daily_modality_minutes(visits_30d, ah_30d, experiment_start: str) -> list:
    """`daily_modality_minutes_30d`: one row per Pacific day (genesis-clamped, at most 30), minutes
    per modality from the counted visits' parts (#5387: a gym visit's lift, ride and mobility block
    each once, never Hevy's whole-session push on top) plus Apple Health breathwork."""
    from collections import defaultdict as _dd2

    _daily_mod: dict[str, dict[str, float]] = _dd2(lambda: _dd2(float))
    for p in (p for v in visits_30d for p in v["parts"]):
        _daily_mod[p["date"] or ""][_MODALITY_MAP.get(p["sport"], "other")] += p["seconds"] / 60.0
    # Add Apple Health breathwork minutes
    for h in ah_30d:
        _bw_d = h.get("date") or h.get("sk", "").replace("DATE#", "")
        _bw_min = float(h.get("breathwork_minutes") or 0)
        if _bw_min > 0:
            _daily_mod[_bw_d]["breathwork"] += _bw_min
    daily_modality_minutes_30d = []
    _exp_start_date = datetime.strptime(experiment_start, "%Y-%m-%d")
    _days_since_exp = (datetime.now(timezone.utc) - _exp_start_date.replace(tzinfo=timezone.utc)).days + 1
    _mod_range = min(30, _days_since_exp)
    for i in range(_mod_range):
        dt = datetime.now(PT) - timedelta(days=_mod_range - 1 - i)
        _dm_d = dt.strftime("%Y-%m-%d")
        _dm_entry = {"date": _dm_d}
        _dm_total = 0
        for _mk in _MOD_KEYS:
            _mv = round(_daily_mod.get(_dm_d, {}).get(_mk, 0.0))
            _dm_entry[_mk + "_min"] = _mv
            _dm_total += _mv
        _dm_entry["total_min"] = _dm_total
        daily_modality_minutes_30d.append(_dm_entry)
    return daily_modality_minutes_30d


def _whoop_strain_and_workouts(table, whoop_30d: list, d30: str, today: str) -> tuple:
    """(avg_strain, whoop_workouts) for /api/training_overview — #4629, the #3442 class at this site.

    The whoop partition interleaves DATE#<d> day rows with DATE#<d>#WORKOUT#<id> sub-rows, and a
    workout running across 00:00 UTC is stored under two date keys. So:
      * avg_strain is the mean over DAY rows only (a workout's own strain is not a day's strain),
        complete days only (#1084: today's day strain still accrues);
      * whoop_workouts holds WORKOUT sub-rows only (the range query below also returns the day
        rows that sort between its bounds), one per workout id — the earliest date key wins.
    Zone 2 is not computed here: since #4627 it is `training.zone2_minutes`, which reads these
    workout sub-rows' own zone minutes (one per workout id) alongside Strava's.
    """
    strain_vals = [float(w["strain"]) for w in filter_day_rows(whoop_30d) if w.get("strain") and _row_day(w) < today]
    avg_strain = round(sum(strain_vals) / len(strain_vals), 1) if len(strain_vals) >= _MIN_DAILY_AVG_N else None
    by_id: dict = {}
    try:
        resp = table.query(
            **with_phase_filter(
                {  # ADR-058: hide pilot workouts
                    "KeyConditionExpression": Key("pk").eq(f"{USER_PREFIX}whoop")
                    & Key("sk").between(f"DATE#{d30}#WORKOUT#", f"DATE#{today}#WORKOUT#~"),
                }
            )
        )
        for w in _decimal_to_float(resp.get("Items", [])):
            sk = str(w.get("sk", ""))
            if "#WORKOUT#" in sk:
                by_id.setdefault(str(w.get("workout_id") or sk.split("#WORKOUT#", 1)[1]), w)
    except Exception as e:
        logger.warning(f"[training_overview] Whoop workout query failed (non-fatal): {e}")
    return avg_strain, list(by_id.values())


def _next_day(d: str) -> str:
    """A Whoop workout on a Pacific evening is keyed the next UTC day (#3913), so a read that
    ends on a Pacific day reaches one key further."""
    return (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")


def _row_day(w: dict) -> str:
    return (w.get("date") or w.get("sk", "").replace("DATE#", ""))[:10]


def training_overview(*, _g) -> dict:
    """
    GET /api/training_overview
    Returns: workout frequency, zone 2 minutes, training load, strength summary.
    Sources: Strava (cardio), Hevy (strength), Whoop (strain).
    Cache: 3600s.
    """
    table = _g["table"]
    _query_source = _g["_query_source"]
    _experiment_date = _g["_experiment_date"]
    EXPERIMENT_START = _g["EXPERIMENT_START"]
    today = datetime.now(PT).strftime("%Y-%m-%d")
    d90 = _experiment_date(90)
    d30 = _experiment_date(30)

    # #1084 (ADR-077 "clamped, not hidden"): the "30d" window above is genesis-
    # clamped by _experiment_date, so early in a cycle it spans far fewer than 30
    # days. Weekly averages must divide by the REAL window length (the fixed /4.3
    # understated a 2-day cycle spread over "4.3 weeks") and read None below the
    # floor rather than extrapolating a day or two out to a week.
    _win_days = max((datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(d30, "%Y-%m-%d")).days, 0)
    _win_weeks = _win_days / 7.0 if _win_days >= _MIN_WEEKLY_WINDOW_DAYS else None
    # #4370: the `_30d` counts are honest (a short window understates), but a reader
    # label "in 30 days" is not — Day 22 cannot have 30 days behind it. Publish the
    # real inclusive span of [d30, today] so the front end names the window it has.
    _win_span = _window_span(d30, today, 30)

    # Strava activities (90 days)
    strava_items = _query_source("strava", d90, today)

    # #4627: Zone 2 is THE shared computation (`training.zone2_minutes`) — minutes actually in
    # each recording device's own Zone 2 band, from the stored time-in-zone rows, each session
    # counted once across Strava + Whoop; Hevy cardio blocks are reported, never Zone 2. The
    # average-HR-in-60–70%-of-184 whole-activity method this replaced is gone from every split.
    z2_target = zone2_minutes.WEEKLY_TARGET_MIN  # minutes/week
    # #5369: Hevy (the routine source) anchors each gym visit's parts over the sessions' own 90 days;
    # the cardio-minutes bucket keeps its 30-day window.
    _z2_hevy_90 = _query_source("hevy", d90, today)
    _z2_hevy = [r for r in _z2_hevy_90 if str(r.get("date") or str(r.get("sk", ""))[5:15])[:10] >= d30]
    z2_sessions = zone2_minutes.counted_sessions(
        strava_items,
        _query_source("whoop", d90, _next_day(today)),
        _query_source("apple_health", d90, _next_day(today)),  # #5353: the watch is the third source (UTC-start keyed)
        hevy_rows=_z2_hevy_90,
    )
    z2_by_sid = zone2_minutes.zone2_by_strava_id(z2_sessions)

    def _z2_weekly_stats(total_min):
        # #1084: weekly average over the real (genesis-clamped) window — None
        # below the _MIN_WEEKLY_WINDOW_DAYS floor; z2_pct rides along.
        wa = round(total_min / _win_weeks) if _win_weeks is not None else None
        pct = round(wa / z2_target * 100) if (wa is not None and z2_target) else None
        return wa, pct

    # #5387: sessions and minutes are THE count (`training.session_count`): the resolver's parts (the
    # lift, the ride, the mobility block), one visit per occasion, minutes claimed once — never Hevy's
    # whole-session push plus the ride inside it. Hevy (read above) anchors its own sessions.
    visits_90d = session_count.in_window(session_count.visits(strava=strava_items, hevy=_z2_hevy_90), d90, today)
    visits_30d = session_count.in_window(visits_90d, d30, today)
    counted_30d = session_count.totals(visits_30d)
    all_activities_30d = _dated_activities(visits_30d)

    total_workouts_90d = len(visits_90d)
    total_workouts_30d = counted_30d["sessions"]
    # #1084: real-window weekly rate, None below the floor (was a fixed /4.3).
    weekly_avg = round(total_workouts_30d / _win_weeks, 1) if _win_weeks is not None else None

    # Activity type breakdown (30d) — each part once, under its sport
    top_activities = sorted(((k, v["parts"]) for k, v in counted_30d["by_sport"].items()), key=lambda x: -x[1])[:8]

    # Total training minutes and distance (30d)
    def _act_miles(a):
        if a.get("distance_miles"):
            return float(a["distance_miles"])
        if a.get("distance_meters"):
            return float(a["distance_meters"]) * 0.000621371
        if a.get("distance"):
            return float(a["distance"]) / 1609.34
        return 0.0

    total_minutes_30d = counted_30d["minutes"]
    total_distance_mi = sum(_act_miles(a) for a in all_activities_30d)

    # ── Modality breakdown (30d) — group by sport_type with per-modality stats ──
    from collections import defaultdict as _dd2

    modality_map: dict[str, dict[str, float]] = _dd2(
        lambda: {
            "count": 0,
            "total_min": 0,
            "total_mi": 0,
            "total_elev_ft": 0,
            "hr_sum": 0,
            "hr_count": 0,
            "z2_min": 0,
        }
    )
    # Also compute prior 30d for trend (days 31-60)
    d60 = _experiment_date(60)
    _prior_end = (datetime.strptime(d30, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    prior_type_counts = {k: v["parts"] for k, v in session_count.totals(visits_90d, d60, _prior_end)["by_sport"].items()}

    # #1919 — `trend_vs_prior_30d` is a window-OVER-window comparison, so it needs
    # BOTH 30-day windows to be genuinely full, not just the current one: when the
    # cycle is younger than 60 days, `d60` is genesis-clamped equal to (or past)
    # `d30`, so `prior_30d_acts` is silently empty and every modality's "trend"
    # collapses to its raw current-window count minus zero — a false "up from
    # nothing" read, not an honest comparison. Gate the published field on the
    # prior window actually spanning 30 real days; `count_30d` (already EXTENSIVE
    # and unconditional) stays the real, always-published number.
    # #2338: `_window_span` counts INCLUSIVELY now, and the prior window here is the
    # half-open `d60 <= d < d30` used by the loop above — its real inclusive end is the
    # day BEFORE d30, not d30 itself. Passing d30 would count 31 dates and call a
    # 29-real-day prior window "full". Measure the window the loop actually reads.
    _prior_window_full = _window_span(d60, _prior_end, 30)["full"]

    for p in (p for v in visits_30d for p in v["parts"]):  # #5387: each part once, its minutes once
        m = modality_map[p["sport"]]
        m["count"] += 1
        m["total_min"] += p["seconds"] / 60.0
        for a in p["activities"]:
            m["total_mi"] += _act_miles(a)
            m["total_elev_ft"] += float(a.get("total_elevation_gain_feet") or 0)
            avg_hr = a.get("average_heartrate") or a.get("avg_hr")
            if avg_hr:
                m["hr_sum"] += float(avg_hr)
                m["hr_count"] += 1  # session-count: the average-HR denominator, not a session count
            m["z2_min"] += z2_by_sid.get(str(a.get("strava_id")), 0.0)

    modality_breakdown = []
    for sport, m in sorted(modality_map.items(), key=lambda x: -x[1]["count"]):
        prior_count = prior_type_counts.get(sport, 0)
        trend = m["count"] - prior_count  # positive = more active
        modality_breakdown.append(
            {
                "type": sport,
                "count_30d": m["count"],
                "total_minutes_30d": round(m["total_min"]),
                "avg_duration_min": round(m["total_min"] / m["count"]) if m["count"] else 0,
                "avg_hr": round(m["hr_sum"] / m["hr_count"]) if m["hr_count"] else None,
                "total_distance_mi": round(m["total_mi"], 1),
                "total_elevation_ft": round(m["total_elev_ft"]),
                "z2_minutes": round(m["z2_min"]),
                "trend_vs_prior_30d": trend if _prior_window_full else None,
            }
        )

    # Staleness honesty (truth audit 2026-07-10): the 30d average masks a quiet current
    # week, so the trailing-7d Z2 rides alongside it. #4627: both windows are THE shared
    # computation; the trailing window is exactly the 7 dates [today-6, today].
    z2_30d = zone2_minutes.zone2_window(None, None, _z2_hevy, d30, today, sessions=z2_sessions)
    z2_7d = zone2_minutes.zone2_window(None, None, _z2_hevy, *zone2_minutes.trailing_window(today), sessions=z2_sessions)
    z2_trailing_7d = z2_7d["zone_2_minutes"]
    z2_weekly_avg, z2_pct = _z2_weekly_stats(z2_30d["zone_2_minutes"])

    # ── Walking stats — per-day steps through the ONE resolver (#4630) ──
    # The registry METRIC_TRUTH facet decides: Whoop's step_count, else Apple Health, else
    # Garmin at >=1000 — the floor that still drops the phantom ~298 Garmin record (#8).
    whoop_30d = _query_source("whoop", d30, today)
    garmin_30d = _query_source("garmin", d30, today)
    ah_30d = _query_source("apple_health", d30, today)
    steps_by_date: dict = resolved_steps_by_date({"whoop": whoop_30d, "apple_health": ah_30d, "garmin": garmin_30d})
    # #1084 root cause: this mean divided by however few days existed — including
    # an n=1 "average" of ONLY today's partial count on Day 1 (ADR-105 violation:
    # no n, no uncertainty). Guard: today never counts (steps accrue until
    # midnight) and the mean needs _MIN_DAILY_AVG_N complete days; below the
    # floor it is None with an explicit reason. The per-day trend still charts
    # today — a labeled daily value, not a fabricated average.
    _complete_step_days = {d: v for d, v in steps_by_date.items() if d < today}
    avg_daily_steps_n = len(_complete_step_days)
    if avg_daily_steps_n >= _MIN_DAILY_AVG_N:
        avg_daily_steps = round(sum(_complete_step_days.values()) / avg_daily_steps_n)
        avg_daily_steps_reason = None
    else:
        avg_daily_steps = None
        avg_daily_steps_reason = "insufficient_data"
    daily_steps_trend = []
    for _step_date in sorted(steps_by_date):
        try:
            _step_dow = datetime.strptime(_step_date, "%Y-%m-%d").weekday()
        except Exception:
            _step_dow = 0
        daily_steps_trend.append({"date": _step_date, "steps": steps_by_date[_step_date], "is_weekend": _step_dow >= 5})

    walk_activities = [a for a in all_activities_30d if (a.get("sport_type") or "").lower() in ("walk", "hike")]
    ruck_activities = [
        a for a in all_activities_30d if "ruck" in (a.get("name") or "").lower() or "ruck" in (a.get("sport_type") or "").lower()
    ]
    walking_data = {
        "avg_daily_steps": avg_daily_steps,
        # #1084 / ADR-105: the claim carries its n; when the avg is None the
        # reason says why (front-ends self-hide on the null either way).
        "avg_daily_steps_n": avg_daily_steps_n,
        "avg_daily_steps_reason": avg_daily_steps_reason,
        "total_walks_30d": len(walk_activities),  # session-count: walks among THE count's activities (seam-folded, echoes dropped)
        "total_rucks_30d": len(ruck_activities),  # session-count: the same list, rucks
        "total_miles_30d": round(sum(_act_miles(a) for a in walk_activities), 1),
        "avg_pace_min_per_mi": None,
        "z2_minutes_walking": round(sum(z2_by_sid.get(str(a.get("strava_id")), 0.0) for a in walk_activities)),
        "daily_steps_trend": daily_steps_trend,
    }
    # Avg walking pace (min/mi)
    walk_w_speed = [a for a in walk_activities if a.get("average_speed_ms") and float(a["average_speed_ms"]) > 0]
    if walk_w_speed:
        avg_speed_ms = sum(float(a["average_speed_ms"]) for a in walk_w_speed) / len(walk_w_speed)
        walking_data["avg_pace_min_per_mi"] = round(26.8224 / avg_speed_ms, 1) if avg_speed_ms > 0 else None

    # ── Breathwork stats (Apple Health — check both breathwork_minutes and mindful_minutes) ──
    ah_30d = _query_source("apple_health", d30, today)
    bw_sessions = 0
    bw_minutes = 0.0
    for h in ah_30d:
        _bw = float(h.get("breathwork_minutes") or 0)
        _bs = int(float(h.get("breathwork_sessions") or 0))
        _mm = float(h.get("mindful_minutes") or 0)
        if _mm > 0 and _bw == 0:
            _bw = _mm
            _bs = max(_bs, 1)
        bw_sessions += _bs
        bw_minutes += _bw
    bw_weekly_trend = []
    bw_week_map: dict[str, dict[str, float]] = _dd2(lambda: {"sessions": 0, "minutes": 0.0})
    for h in ah_30d:
        d = h.get("date") or h.get("sk", "").replace("DATE#", "")
        try:
            wk = datetime.strptime(d, "%Y-%m-%d").strftime("%G-W%V")
        except Exception:
            continue
        _bw = float(h.get("breathwork_minutes") or 0)
        _bs = int(float(h.get("breathwork_sessions") or 0))
        _mm = float(h.get("mindful_minutes") or 0)
        if _mm > 0 and _bw == 0:
            _bw = _mm
            _bs = max(_bs, 1)
        bw_week_map[wk]["sessions"] += _bs
        bw_week_map[wk]["minutes"] += _bw
    for wk in sorted(bw_week_map):
        bw_weekly_trend.append({"week": wk, **bw_week_map[wk]})
    breathwork_data = {
        "sessions_30d": bw_sessions,
        "total_minutes_30d": round(bw_minutes, 1),
        "avg_session_min": round(bw_minutes / bw_sessions, 1) if bw_sessions else None,
        "weekly_trend": bw_weekly_trend[-8:],
    }

    # ── V2: Daily modality minutes (30 days) for stacked bar chart ──
    daily_modality_minutes_30d = _daily_modality_minutes(visits_30d, ah_30d, EXPERIMENT_START)
    _exp_start_date = datetime.strptime(EXPERIMENT_START, "%Y-%m-%d")
    _days_since_exp = (datetime.now(timezone.utc) - _exp_start_date.replace(tzinfo=timezone.utc)).days + 1

    # Whoop strain (30d) + workouts — day rows and #WORKOUT# sub-rows kept apart (#4629, the #3442 class)
    avg_strain, whoop_workouts = _whoop_strain_and_workouts(table, whoop_30d, d30, today)  # #4630: the one whoop read, shared with steps

    # Hevy — latest strength session info
    hevy_items = _query_source("hevy", d30, today)
    strength_sessions_30d = len(hevy_items)
    # P1.3 — per-muscle weekly volume vs MEV/MAV/MRV (core-mapping bug fixed upstream, #186).
    _mv_weeks = max(1.0, min(30, _days_since_exp) / 7.0)
    muscle_volume = _compute_muscle_volume(hevy_items, _mv_weeks, start_date=d30, end_date=today)

    # P2.3 — present-vs-PROVEN_BLUEPRINT training benchmark (NEVER public — flag stays OFF).
    # With the flag off (default) training_reference is never queried; nothing blueprint-derived
    # enters the public response (ADR-089: the blueprint may not surface to any public surface).
    training_blueprint = None
    if _TRAIN_BLUEPRINT_PUBLIC:
        _tr = _query_source("training_reference", "2010-01-01", today)
        _latest_tr = sorted(_tr, key=lambda x: x.get("sk", ""))[-1] if _tr else None
        if _latest_tr:
            training_blueprint = {
                "public": True,
                "confidence": _latest_tr.get("confidence"),
                "note": "present training vs the proven loss-period blueprint",
            }

    # Weekly trend (for chart) — use flattened activities
    from collections import defaultdict as _dd

    week_buckets: dict[str, dict[str, float]] = _dd(lambda: {"workouts": 0, "minutes": 0, "z2_min": 0})
    for v in visits_90d:  # #5387: a visit once, its minutes once
        week_key = datetime.strptime(v["date"], "%Y-%m-%d").strftime("%G-W%V")
        week_buckets[week_key]["workouts"] += 1
        week_buckets[week_key]["minutes"] += v["minutes"]
    for _s in z2_sessions:  # #4627: the weekly Z2 bar is the shared computation's sessions
        if _s["source"] and _s["date"] >= d90:
            week_buckets[datetime.strptime(_s["date"], "%Y-%m-%d").strftime("%G-W%V")]["z2_min"] += _s["zone_2_minutes"]

    weekly_trend = sorted(
        [
            {"week": k, "workouts": v["workouts"], "minutes": round(v["minutes"]), "z2_min": round(v["z2_min"])}
            for k, v in week_buckets.items()
        ],
        key=lambda x: cast(str, x["week"]),
    )[
        -12:
    ]  # last 12 weeks

    # Recent cardio — the merged Strava + Whoop activity list, PLUS cardio/mobility logged
    # as Hevy exercises (Matthew logs Cycling/Elliptical/Stretching inside his Hevy sessions,
    # carrying distance/duration). Hevy was previously treated as strength-only, so cycling +
    # stretching never surfaced here (#5/#6). Newest first; distance in mi + km.
    _CARDIO = {
        "run",
        "running",
        "trailrun",
        "treadmill",
        "ride",
        "cycling",
        "virtualride",
        "ebikeride",
        "walk",
        "hike",
        "row",
        "rowing",
        "swim",
        "swimming",
        "elliptical",
        "stairmaster",
        "stairstepper",
    }
    cardio_sessions = []
    for a in sorted(all_activities_30d, key=lambda x: x.get("_day_date", "") or "", reverse=True):
        sport = (a.get("sport_type") or a.get("type") or "").strip()
        mi = _act_miles(a)
        if sport.lower() not in _CARDIO and not mi:
            continue
        cardio_sessions.append(
            {
                "date": a.get("_day_date"),
                "sport": sport or "Activity",
                "distance_mi": round(mi, 2) if mi else None,
                "minutes": round(_act_minutes(a)) or None,
                "avg_hr": a.get("average_heartrate") or a.get("avg_hr"),
                "source": "whoop" if a.get("strain") is not None else "strava",
            }
        )
        if len(cardio_sessions) >= 20:
            break

    # Fold in cardio/mobility-bearing Hevy exercises (#5/#6). Each exercise's sets carry
    # distance_m / duration_sec; sum per exercise per workout. Mobility (Stretching/Yoga)
    # shows as a session even with no distance.
    _HEVY_CARDIO = {"cycling", "elliptical", "rowing", "treadmill", "stair", "ski erg", "ski-erg", "assault", "echo bike", "air bike"}
    _HEVY_MOBILITY = {"stretching", "stretch", "mobility", "yoga", "foam roll"}
    hevy_cardio_30d = _z2_hevy
    for w in sorted(hevy_cardio_30d, key=lambda x: x.get("date") or x.get("sk", ""), reverse=True):
        wdate = w.get("date") or w.get("sk", "").replace("DATE#", "")[:10]
        for ex in w.get("exercises") or []:
            nm = (ex.get("name") or ex.get("exercise_name") or "").strip()
            nl = nm.lower()
            is_cardio = any(k in nl for k in _HEVY_CARDIO)
            is_mob = any(k in nl for k in _HEVY_MOBILITY)
            if not (is_cardio or is_mob):
                continue
            sets = ex.get("sets") or []
            dist_m = sum(float(s.get("distance_m") or 0) for s in sets)
            secs = sum(float(s.get("duration_sec") or 0) for s in sets)
            cardio_sessions.append(
                {
                    "date": wdate,
                    "sport": nm or ("Mobility" if is_mob else "Cardio"),
                    "distance_mi": round(dist_m * 0.000621371, 2) if dist_m else None,
                    "minutes": round(secs / 60) or None,
                    "avg_hr": None,
                    "modality": "mobility" if is_mob else "cardio",
                    "source": "hevy",
                }
            )
    cardio_sessions = sorted(cardio_sessions, key=lambda x: x.get("date") or "", reverse=True)[:20]

    # #4627: the P0.4 fold that added these Hevy blocks to Zone 2 is retired — a Hevy block is
    # cardio minutes (`hevy_cardio_minutes_30d`), and its HR minutes reach Zone 2 only through
    # the wearable that recorded them.

    return _ok(
        {
            "training": {
                "workouts_30d": total_workouts_30d,
                # #4370: the real span every `_30d` count here covers (genesis-clamped),
                # and whether it is the full 30 days yet.
                "window_days": _win_span["actual_days"],
                "window_full": _win_span["full"],
                "workouts_90d": total_workouts_90d,
                "weekly_avg": weekly_avg,
                "total_minutes_30d": round(total_minutes_30d),
                "total_distance_mi": round(total_distance_mi, 1),
                "z2_weekly_avg_min": z2_weekly_avg,
                "z2_target_min": z2_target,
                # Staleness honesty: z2_pct is the 30d AVERAGE vs target, served uncapped
                # (a capped 100 hid that it was an average at all); z2_trailing_7d_min is
                # the current week — the number that goes quiet when training stops.
                "z2_pct": z2_pct,
                "z2_trailing_7d_min": round(z2_trailing_7d),
                # #4627: the window the trailing figure covers (7 dates) and what it is.
                "z2_trailing_7d_window": {k: z2_7d[k] for k in ("start_date", "end_date", "dates", "zone_2_minutes", "by_source")},
                "z2_definition": zone2_minutes.DEFINITION,
                "hevy_cardio_minutes_30d": z2_30d["hevy_cardio_minutes"],
                "avg_strain": avg_strain,
                "strength_sessions_30d": strength_sessions_30d,
                "top_activities": [{"type": t, "count": c} for t, c in top_activities],
                "whoop_workout_count": len(whoop_workouts),
                "active_modalities": len(modality_breakdown),
                "avg_daily_steps": walking_data["avg_daily_steps"],
            },
            "modality_breakdown": modality_breakdown,
            "muscle_volume": muscle_volume,
            "training_blueprint": training_blueprint,
            "daily_modality_minutes_30d": daily_modality_minutes_30d,
            "walking": walking_data,
            "breathwork": breathwork_data,
            "weekly_trend": weekly_trend,
            "whoop_workouts": [
                {
                    "date": w.get("date"),
                    "sport_name": w.get("sport_name", "Activity"),
                    "strain": w.get("strain"),
                    "zone_2_minutes": w.get("zone_2_minutes"),
                    "zone_3_minutes": w.get("zone_3_minutes"),
                    "distance_meter": w.get("distance_meter"),
                    "average_heart_rate": w.get("average_heart_rate"),
                }
                for w in whoop_workouts[:20]
            ],
            "cardio_sessions": cardio_sessions,
        },
        cache_seconds=3600,
    )


def strength_benchmarks(*, _g) -> dict:
    """GET /api/strength_benchmarks — Current 1RM and progress from Hevy data."""
    _query_source = _g["_query_source"]
    from datetime import datetime, timedelta

    now = datetime.now(PT)
    end_date = now.strftime("%Y-%m-%d")
    start_date = (now - timedelta(days=90)).strftime("%Y-%m-%d")

    targets = {
        # Matthew's personal 1RM goals -- should migrate to profile.strength_targets
        "Deadlift": 315,
        "Squat": 265,
        "Bench Press": 185,
        "Overhead Press": 135,
    }

    try:
        items = _query_source("hevy", start_date, end_date)
        # Find max weight for each target lift, AND a per-session (per-day) estimated-1RM
        # history so the front-end can render the Lift Index trend (P0.1) — load moving up
        # over weeks, never a 1RM target/goal.
        best: dict[str, float] = {}
        history: dict[str, dict[str, float]] = {t: {} for t in targets}  # lift -> {date: best_e1rm_that_day}
        for day in items:
            d = day.get("date") or day.get("sk", "").replace("DATE#", "")[:10]
            exercises = day.get("exercises") or day.get("workout_exercises") or []
            for ex in exercises:
                name = ex.get("exercise_name") or ex.get("name") or ""
                for target_name in targets:
                    if target_name.lower() in name.lower():
                        sets = ex.get("sets") or []
                        for s in sets:
                            # Hevy stores set weight in weight_kg (native unit); the old
                            # weight_lbs/weight read was always 0 → every 1RM read 0. Convert,
                            # then estimate 1RM via Epley (the column promises "estimated 1RM").
                            w_kg = s.get("weight_kg")
                            w = float(w_kg) * 2.2046226 if w_kg not in (None, "") else float(s.get("weight_lbs") or s.get("weight") or 0)
                            reps = int(s.get("reps") or 0)
                            if w <= 0 or reps < 1 or reps > 12:
                                continue
                            e1rm = w * (1 + reps / 30.0)  # Epley estimated 1RM (lb)
                            if e1rm > best.get(target_name, 0):
                                best[target_name] = e1rm
                            if d and e1rm > history[target_name].get(d, 0):
                                history[target_name][d] = e1rm

        benchmarks = []
        for lift, target in targets.items():
            current = best.get(lift, 0)
            logged = current > 0  # a lift not performed in the window isn't "0 / 0%" — it's no-data
            exceeded = logged and current > target  # already past the goal → "exceeded", not "129%"
            hist = [{"date": dd, "e1rm": round(history[lift][dd])} for dd in sorted(history[lift])]
            benchmarks.append(
                {
                    "lift": lift,
                    "current_1rm": round(current) if logged else None,
                    "target": target,
                    # Clamp progress at 100 (a goal already beaten isn't "129% of progress");
                    # None when the lift wasn't logged this window so the UI shows "—" not 0%.
                    "progress_pct": (min(100, round((current / target) * 100)) if target > 0 else 0) if logged else None,
                    "exceeded": exceeded,
                    "logged": logged,
                    # P0.1 Lift Index: per-session estimated-1RM trend (lb) + the count gate.
                    "history": hist,
                    "sessions": len(hist),
                }
            )

        return _ok({"benchmarks": benchmarks, "period_days": 90}, cache_seconds=3600)
    except Exception as e:
        logger.warning(f"[strength_benchmarks] Failed: {e}")
        return _error(503, "Strength data temporarily unavailable.")


def strength_deep_dive(*, _g) -> dict:
    """
    GET /api/strength_deep_dive
    Returns: volume load trend, exercise variety, session patterns from Hevy data.
    Cache: 3600s.
    """
    _query_source = _g["_query_source"]
    _experiment_date = _g["_experiment_date"]
    today = datetime.now(PT).strftime("%Y-%m-%d")
    d90 = _experiment_date(90)
    d30 = (datetime.now(PT) - timedelta(days=30)).strftime("%Y-%m-%d")

    items = _query_source("hevy", d90, today)
    if not items:
        return _ok({"strength": None, "message": "No strength data available"}, cache_seconds=3600)

    from collections import Counter, defaultdict

    # Volume load per week (sets × reps × weight)
    weekly_volume: dict[str, float] = defaultdict(float)
    exercise_freq: Counter[str] = Counter()
    session_days: Counter[str] = Counter()  # day of week
    Counter()  # hour of day
    total_sets_30d = 0
    exercises_30d = set()

    for day in items:
        d = day.get("date") or day.get("sk", "").replace("DATE#", "")
        try:
            dt = datetime.strptime(d, "%Y-%m-%d")
            week_key = dt.strftime("%G-W%V")
        except Exception:
            continue

        exercises = day.get("exercises") or day.get("workout_exercises") or []
        for ex in exercises:
            name = ex.get("exercise_name") or ex.get("name") or "Unknown"
            sets = ex.get("sets") or []
            for s in sets:
                w = float(s.get("weight_lbs") or s.get("weight") or 0)
                r = int(s.get("reps") or 0)
                weekly_volume[week_key] += w * r
                total_sets_30d += 1 if d >= d30 else 0

            if d >= d30:
                exercise_freq[name] += 1
                exercises_30d.add(name)

        if d >= d30:
            session_days[dt.strftime("%a")] += 1

    volume_trend = sorted([{"week": k, "volume_lbs": round(v)} for k, v in weekly_volume.items()], key=lambda x: cast(str, x["week"]))[-12:]

    top_exercises = [{"name": n, "frequency": c} for n, c in exercise_freq.most_common(10)]

    return _ok(
        {
            "strength": {
                "sessions_90d": len(items),
                "sessions_30d": len([i for i in items if (i.get("date") or i.get("sk", "").replace("DATE#", "")) >= d30]),
                "distinct_exercises_30d": len(exercises_30d),
                "total_sets_30d": total_sets_30d,
            },
            "volume_trend": volume_trend,
            "top_exercises": top_exercises,
            "session_days": dict(session_days),
        },
        cache_seconds=3600,
    )


def benchmark_trends(*, _g) -> dict:
    """GET /api/benchmark_trends — Returns benchmark progress data."""
    table = _g["table"]
    try:
        # ADR-058: phase=pilot hidden by default; pre-genesis benchmarks won't leak.
        from experiment.phase_filter import with_phase_filter

        resp = table.query(
            **with_phase_filter(
                {
                    "KeyConditionExpression": "pk = :pk",
                    "ExpressionAttributeValues": {":pk": "USER#matthew#SOURCE#benchmarks"},
                    "ScanIndexForward": False,
                    "Limit": 30,
                }
            )
        )
        items = resp.get("Items", [])
        return {
            "statusCode": 200,
            "headers": {**CORS_HEADERS, "Cache-Control": "max-age=300"},
            "body": json.dumps({"trends": items}, default=str),
        }
    except Exception as e:
        logger.warning(f"[site_api] benchmark_trends: {e}")
        return {"statusCode": 200, "headers": {**CORS_HEADERS, "Cache-Control": "max-age=300"}, "body": json.dumps({"trends": []})}


def _public_note(ex: dict) -> str:
    """His workout note as the site may show it. Stretching is private (owner, 2026-12-28): never that block's note, and
    never a stretching-timer link pasted into another one."""
    from training.hevy_note_types import without_mobility

    return "" if "stretch" in str(ex.get("name") or "").lower() else without_mobility(ex.get("notes"))


def workouts(*, _g, window: tuple[str, str] | None = None) -> dict:
    """
    GET /api/workouts
    Recent Hevy strength sessions with their per-exercise sets (reps × weight).
    Read-only — queries SOURCE#hevy WORKOUT# records for the last 30 days (the 30 most recent).
    #5584: ``window`` = an inclusive ``(from, to)`` day pair (``web.day_window``) replaces the
    trailing 30 days with that range — same key condition, same phase filter, every session in
    it (the range is capped at ``day_window.MAX_SPAN_DAYS`` upstream), pages followed.
    Cache: 900s.
    """
    table = _g["table"]
    if window is None:
        today = datetime.now(PT).strftime("%Y-%m-%d")
        d30 = (datetime.now(PT) - timedelta(days=30)).strftime("%Y-%m-%d")
    else:
        d30, today = window
    try:
        kwargs = with_phase_filter(
            {  # ADR-058: hide pilot workouts
                "KeyConditionExpression": Key("pk").eq(f"{USER_PREFIX}hevy")
                & Key("sk").between(f"DATE#{d30}#WORKOUT#", f"DATE#{today}#WORKOUT#~"),
                "ScanIndexForward": False,
            }
        )
        resp = table.query(**kwargs)
        raw = list(resp.get("Items", []))
        while window is not None and resp.get("LastEvaluatedKey"):  # a long window can pass DynamoDB's 1 MB page
            resp = table.query(**kwargs, ExclusiveStartKey=resp["LastEvaluatedKey"])
            raw.extend(resp.get("Items", []))
        items = _decimal_to_float(raw)
    except Exception as exc:  # noqa: BLE001
        return _ok({"workouts": [], "error": str(exc)[:120]}, cache_seconds=300, degraded=exc)

    def _num(v):
        try:
            return round(float(v), 1)
        except (TypeError, ValueError):
            return None

    workouts = []
    for w in items if window is not None else items[:30]:
        exercises = []
        for ex in w.get("exercises") or []:
            sets = []
            for s in ex.get("sets") or []:
                sets.append(
                    {
                        "type": s.get("type") or "normal",
                        "reps": _num(s.get("reps")),
                        "weight_kg": _num(s.get("weight_kg")),
                        "rpe": _num(s.get("rpe")),
                        "distance_m": _num(s.get("distance_m")),
                    }
                )
            exercises.append({"name": ex.get("name"), "notes": _public_note(ex), "sets": sets})
        workouts.append(
            {
                "date": w.get("date"),
                "title": w.get("title"),
                "duration_min": round((_num(w.get("duration_sec")) or 0) / 60),
                "total_volume_kg": _num(w.get("total_volume_kg")),
                "exercise_count": w.get("exercise_count"),
                "set_count": w.get("set_count"),
                "exercises": exercises,
            }
        )
    return _ok({"workouts": workouts, "count": len(workouts)}, cache_seconds=900)


# ── /api/edition's narrow read (#4607) ─────────────────────────────────────────────
#: The Strava day-row fields `daily_modality_minutes_30d` depends on: the activities (whole —
#: the #4419 read seam and the #5387 session count read their start, device, duration and id), the
#: day, the seam's own marker, and the fields a row with no `activities` list is read by when it
#: stands in as one activity (its minutes, the sport, the device).
_EDITION_STRAVA_FIELDS = (
    "date",
    "activities",
    "activities_deduped",
    "sport_type",
    "type",
    "device_name",
    "duration_minutes",
    "moving_time_minutes",
    "moving_time_seconds",
)
#: The Apple Health fields the breathwork column reads.
_EDITION_AH_FIELDS = ("date", "breathwork_minutes")
#: The Hevy workout fields the session count anchors a gym visit with (#5387): its id, span and blocks.
_EDITION_HEVY_FIELDS = ("date", "workout_id", "workout_uid", "start_time", "end_time", "exercises")


def edition_training(*, _g) -> dict:
    """`/api/training_overview`'s `daily_modality_minutes_30d` — the one key the front page reads — from two
    projected reads (#4607).

    The route reads ~790 KB of DynamoDB JSON (90 days of Strava, Garmin, Apple Health twice,
    Whoop twice, Hevy twice and the training reference) to build a dozen panels; the edition's
    week block reads only the per-day modality minutes, which come from the 30-day Strava
    window, the 30-day Hevy window that anchors a gym visit's parts (#5387) and Apple Health's
    breathwork. Same windows, same `_query_source` (so the same phase decision and the same Strava
    read seam), the same session count → per-day sum the route itself calls. Returns
    `{"training": <body subset>}`; a failed read raises and the edition serves the training measure
    unavailable.
    """
    _query_source = _g["_query_source"]
    today = datetime.now(PT).strftime("%Y-%m-%d")
    d30 = _g["_experiment_date"](30)
    strava_30d = [
        s
        for s in _query_source("strava", d30, today, projection=_EDITION_STRAVA_FIELDS)
        if (s.get("date") or s.get("sk", "").replace("DATE#", "")) >= d30
    ]
    ah_30d = _query_source("apple_health", d30, today, projection=_EDITION_AH_FIELDS)
    hevy_30d = _query_source("hevy", d30, today, projection=_EDITION_HEVY_FIELDS)
    visits = session_count.in_window(session_count.visits(strava=strava_30d, hevy=hevy_30d), d30, today)
    minutes = _daily_modality_minutes(visits, ah_30d, _g["EXPERIMENT_START"])
    return {"training": {"daily_modality_minutes_30d": minutes}}
