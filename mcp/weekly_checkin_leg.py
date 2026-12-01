"""mcp/weekly_checkin_leg.py — the Sunday check-in's reads and its Saturday-night write (#6484). OWNER-ONLY.

HOST: `nightly_predraft.lambda_entry` (the EventBridge Scheduler run at 19:00 Pacific wall clock on
`life-platform-mcp-warmer`; no new schedule, no CDK change). The leg BUILDS only on a Pacific Saturday — the Sunday
after it — and writes `weekly_checkin / WEEK#<sunday>` once (a conditional put), so the row is on file the evening
before he reads it, well before 07:00 Pacific. A Sunday run retries only when Saturday's row is missing (late, and the
dead-man has already said so). Every other night it returns `not_checkin_day`. It runs AFTER the titration leg, so the
coming week's titration record (and its proposal, in proposal mode) is the one it reads.

THE READ WINDOW ENDS SATURDAY (C1). The run is at 19:00 on that Saturday, so Saturday itself is the day so far: a food
day not yet complete is not complete (never a miss), and its steps are the count at the run.

THE READS (`training.weekly_checkin` computes nothing from a store; this module computes nothing of its own):
  pace       the Withings partition through `mcp.shared_quantities.loss_rate_from_rows` — 28 days ending Saturday (the
             C1 window) and 14 days (the titration's window), each with the slope's standard error; the band through
             `health.titration.band_for` with the clinical cap (`training.rate_band.guidance_cap_for`), the one band
             the titration steers into (charter band above the landing, the landing step below it)
  weigh-ins  the distinct weighed days in the 7 and 14 days ending Saturday, and the 7-day days without one
  food       MacroFactor: complete days (`titration_leg.complete_days`, the titration's own definition), each day's
             intake against the served floor of its kind (`nutrition.calories.floor_lifting_day_kcal` on a lifting
             day — `nutrition_critics_inputs.lifting_day_flags` — else `floor_any_day_kcal`); protein through
             `training.redline_rate.protein_days_missed` (THE count, measured days only, #6439) with partial days
             dropped first (`nutrition_logging.drop_partial_days`)
  steps      `training.steps_resolver.steps_range` (device counts only, derived=False) split weekday / weekend
             (`weekly_checkin.steps_split`); walks: each day's OUTSIDE walking minutes (`step_gap_walk.performed_minutes`,
             the in-session treadmill block excluded, #6472)
  strength   ONE Hevy read: the four core anchors' trend and trip state (`may_tracker.anchors_section` over
             `tools_may_tracker._anchor_series`) and their top-set RPE drift (`weekly_checkin.rpe_drift`)
  recovery   Whoop `recovery_score`, 42 days ending Saturday (`weekly_checkin.recovery_trend`)
  body scan  `training.bodyscan_lean.between_dxa_read` (noise-banded; a fact, never a trigger)
  tape       the tape cadence as of Sunday (`may_tracker._tape_cadence`)
  titration  the coming week's record (`health.titration.read_record`): its proposal in proposal mode
  history    the last four check-in rows and last Sunday's answer (`training.weekly_checkin_store`)
Each failed read is named under `read_errors` by class — never read as an empty week.

DRY RUN (the read-only proof): `run(today, dry_run=True)` and `compute(saturday)` write nothing.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from training import weekly_checkin as wc

logger = logging.getLogger(__name__)

WALK_DAY_MIN = 20  # a weekday "walk" for the rung-1 trial report: >= this many outside walking minutes [heuristic]
ANCHOR_LOOKBACK_DAYS = 84  # the May tracker's anchor window (9 sessions of one identity)
RECOVERY_DAYS = 42  # this week + last week, each against its own prior 28 days


def _read(errors: dict[str, str], name: str, fn, *a, **kw) -> Any:
    try:
        return fn(*a, **kw)
    except Exception as e:  # noqa: BLE001 — every failure is named on the inputs, never an empty read
        logger.warning("[weekly_checkin] read %s failed (%s)", name, type(e).__name__)
        errors[name] = type(e).__name__
        return None


def _days(end: str, n: int) -> list[str]:
    return [wc.shift(end, -(n - 1 - i)) for i in range(n)]


def _day_of(r: dict[str, Any]) -> str:
    return str(r.get("date") or str(r.get("sk") or "").replace("DATE#", ""))[:10]


def _pace_inputs(errors: dict[str, str], saturday: str) -> dict[str, Any]:
    from health import titration
    from training import rate_band

    from mcp import core, shared_quantities as sq

    rows = _read(errors, "weigh_ins", core.query_source, sq.LOSS_RATE_SOURCE, wc.shift(saturday, -34), saturday)
    if rows is None:
        return {"pace28": None, "rate14": None, "band": None, "weighins_7": None, "weighins_14": None}
    weighed = {d for d, _w in sq._weighins(rows)}
    pts = [p for p in sq._weighins(rows) if p[0] <= saturday]
    cap = _read(errors, "guidance", rate_band.guidance_cap_for, core.table)
    band = None if "guidance" in errors else titration.band_for(pts[-1][1] if pts else None, cap)
    return {
        "pace28": sq.loss_rate_from_rows(rows, saturday, window_days=28),
        "rate14": sq.loss_rate_from_rows(rows, saturday, window_days=sq.LOSS_RATE_WINDOW_DAYS),
        "band": {k: band.get(k) for k in ("floor_lb_wk", "ceiling_lb_wk", "source", "guidance_capped")} if band else None,
        "weighins_7": sum(1 for d in _days(saturday, 7) if d in weighed),
        "weighins_14": sum(1 for d in _days(saturday, 14) if d in weighed),
        "weighin_days_missing_7": [d for d in _days(saturday, 7) if d not in weighed],
    }


def _food_inputs(errors: dict[str, str], saturday: str, hevy: Optional[list]) -> tuple[dict[str, Any], dict[str, Any]]:
    from common.macrofactor_fields import macro_value
    from health import nutrition_logging, titration
    from training import redline_rate
    from training.training_charter import charter_value

    from mcp import core, nutrition_critics_inputs as nci, titration_leg

    keys = _days(saturday, 7)
    mf = _read(errors, "food_logs", core.query_source, "macrofactor", wc.shift(saturday, -27), saturday)
    if mf is None:
        return {"complete_logs_7": None}, {"floor_days": None}
    complete = titration_leg.complete_days(mf, titration.settings().get("complete_log_kcal"), macro_value) or set()
    kept, partial = nutrition_logging.drop_partial_days(nutrition_logging.complete_logs(mf), keys)
    intake, protein = nci.macrofactor_series(kept, keys)
    lifting = nci.lifting_day_flags(hevy, keys) if hevy is not None else None
    f_lift, f_any = charter_value("nutrition.calories.floor_lifting_day_kcal"), charter_value("nutrition.calories.floor_any_day_kcal")
    under = lift_under = 0
    shortfall, measured = 0.0, 0
    for i, kcal in enumerate(intake or []):
        if kcal is None or f_lift is None or f_any is None:
            continue
        measured += 1
        lift = bool(lifting[i]) if lifting is not None else False
        floor = float(f_lift if lift else f_any)
        if kcal < floor:
            under += 1
            if lift:
                lift_under += 1
                shortfall += floor - kcal
    missed, p_measured = redline_rate.protein_days_missed(protein)
    food = {
        "complete_logs_7": sum(1 for d in keys if d in complete),
        "incomplete_days_7": [d for d in keys if d not in complete],
        "under_floor_days": under if measured else None,
        "measured_days": measured,
        "lifting_days_under": lift_under if lifting is not None and measured else None,
        "lifting_shortfall_kcal": round(shortfall, 1) if lifting is not None and measured else None,
    }
    prot = {
        "floor_days": (p_measured - missed) if missed is not None else None,
        "measured_days": p_measured,
        "partial_days": list((partial or {}).get("days") or []),
    }
    return food, prot


def _walk_inputs(saturday: str, strava: Optional[list], hevy: Optional[list]) -> dict[str, Any]:
    from training import step_gap_walk

    if strava is None or hevy is None:
        return {"weekday_walk_days": None, "weekend_longest_outside_min": None}
    mins = {d: step_gap_walk.performed_minutes(d, strava, hevy) for d in _days(saturday, 7)}
    weekday = [m for d, m in mins.items() if wc._day(d).weekday() < 5]
    weekend = [m for d, m in mins.items() if wc._day(d).weekday() >= 5 and m is not None]
    return {
        "weekday_walk_days": sum(1 for m in weekday if m is not None and m >= WALK_DAY_MIN),
        "weekend_longest_outside_min": max(weekend) if weekend else 0.0,
        "basis": "each day's outside walking minutes (step_gap_walk.performed_minutes, the in-session treadmill excluded)",
    }


def _strength_inputs(errors: dict[str, str], saturday: str, items: Optional[list]) -> tuple[dict[str, Any], dict[str, Any]]:
    from training import may_tracker

    from mcp.tools_may_tracker import _anchor_series

    if items is None:
        return {"state": wc.READ_FAILED}, {"state": wc.READ_FAILED, "drifting": None}
    series = _read(errors, "anchors", _anchor_series, items)
    if series is None:
        return {"state": wc.READ_FAILED}, {"state": wc.READ_FAILED, "drifting": None}
    sec = may_tracker.anchors_section(series, saturday)
    anchors = sec.get("anchors") or {}
    out = {
        "state": sec.get("state"),
        "tripped": sorted(f for f, a in anchors.items() if a.get("tripped")),
        "down": sorted(f for f, a in anchors.items() if a.get("down")),
    }
    return out, wc.rpe_drift(series, saturday)


def _bodyscan(errors: dict[str, str], saturday: str, withings: Optional[list]) -> dict[str, Any]:
    from training import bodyscan_lean

    from mcp import shared_quantities as sq

    dxa = _read(errors, "dexa", sq.dxa_scans, saturday)
    read = bodyscan_lean.between_dxa_read(withings, dxa, saturday)
    d = (read.get("deltas") or {}).get("total_ffm_kg") or {}
    if read.get("state") != "measured" or not d:
        return {"state": wc.ABSENT if read.get("state") != "read_failed" else wc.READ_FAILED}
    beyond, delta = d.get("beyond_noise"), float(d.get("delta_kg") or 0)
    word = "noise band unknown" if beyond is None else "within noise" if not beyond else ("down" if delta < 0 else "up") + " beyond noise"
    return {"state": wc.MEASURED, "line": f"fat-free mass since {read['baseline']['date']}: {word} (bioimpedance)"}


def _titration(errors: dict[str, str], sunday: str) -> dict[str, Any]:
    from health import titration

    from mcp import core

    week = wc.shift(sunday, 1)
    rec = _read(errors, "titration", titration.read_record, core.table, week)
    prop = (rec or {}).get("proposed") if (rec or {}).get("reason_code") == titration.PROPOSED else None
    return {"week": week, "record": bool(rec), "proposal": dict(prop) if isinstance(prop, dict) else None}


def gather(saturday: str) -> dict[str, Any]:
    """Every input `weekly_checkin.evaluate` takes for the Sunday after `saturday`. Never raises."""
    from training import may_tracker
    from training.steps_resolver import steps_range
    from training.training_charter import charter_value

    from mcp import core, nutrition_critics_inputs as nci
    from mcp.tools_may_tracker import _steps_fetch
    from mcp.tools_strength import _read_hevy_all_phases

    errors: dict[str, str] = {}
    sunday = wc.shift(saturday, 1)
    hevy_got = _read(errors, "strength_sessions", _read_hevy_all_phases, wc.shift(saturday, -ANCHOR_LOOKBACK_DAYS), saturday)
    hevy = None if hevy_got is None else list(hevy_got[0] or [])
    week_hevy = None if hevy is None else [r for r in hevy if _day_of(r) >= wc.shift(saturday, -6)]
    strava = _read(errors, "walks", core.query_source_range, "strava", wc.shift(saturday, -6), saturday)
    srange = _read(errors, "steps", steps_range, wc.shift(saturday, -6), saturday, fetch=_steps_fetch, derived=False)
    whoop = _read(errors, "recovery", core.query_source, "whoop", wc.shift(saturday, -(RECOVERY_DAYS - 1)), saturday)
    withings_all = _read(errors, "body_scan", core.query_source, "withings", "2000-01-01", saturday)
    tape_rows = _read(errors, "tape", core.query_source, "measurements", "2000-01-01", sunday)
    food, protein = _food_inputs(errors, saturday, week_hevy)
    anchors, drift = _strength_inputs(errors, saturday, hevy)
    return {
        "saturday": saturday,
        **_pace_inputs(errors, saturday),
        "food": food,
        "protein": protein,
        "steps": wc.steps_split(None if srange is None else srange.get("days") or [], charter_value("steps.floor")),
        "walks": _walk_inputs(saturday, strava, week_hevy),
        "anchors": anchors,
        "rpe_drift": drift,
        "recovery": wc.recovery_trend(None if whoop is None else nci.whoop_series(whoop, _days(saturday, RECOVERY_DAYS), "recovery_score")),
        "bodyscan": _bodyscan(errors, saturday, withings_all),
        "tape": {"state": wc.READ_FAILED} if tape_rows is None else {**may_tracker._tape_cadence(tape_rows, sunday)},
        "cardio": {"effort": "unknown", "hard_doses": None, "why": "HR effort (ruling 5) is not wired into the engine yet"},
        "titration": _titration(errors, sunday),
        "read_errors": errors,
    }


def compute(
    saturday: str, *, prior: Optional[list] = None, prior_decision: Optional[dict] = None, read_history: bool = True
) -> dict[str, Any]:
    """The check-in row for the Sunday after `saturday` — no write. `read_history` reads the stored prior rows and last
    Sunday's answer; a replay passes `prior` itself (rows it computed, newest first)."""
    from common.pacific_time import pacific_today
    from training import weekly_checkin_store as store

    from mcp import core

    sunday = wc.shift(saturday, 1)
    errors: dict[str, str] = {}
    if read_history:  # a broken history read is named; with no prior rows no streak is claimed (never "behind" on one Sunday)
        prior = _read(errors, "history", store.recent_rows, core.table, sunday) if prior is None else prior
        prior_decision = _read(errors, "decision", store.read_decision, core.table, wc.shift(sunday, -7))
    inputs = gather(saturday)
    inputs["read_errors"] = {**inputs.get("read_errors", {}), **errors}
    return wc.evaluate(inputs, prior=prior or [], prior_decision=prior_decision, built_at=pacific_today())


def run(today: Optional[str] = None, *, dry_run: bool = False) -> dict[str, Any]:
    """Build (and, unless `dry_run`, write) the Sunday check-in. A Saturday builds tomorrow's; a Sunday retries only a
    missing row; any other day is `not_checkin_day` (a dry run builds the coming Sunday's on any day)."""
    from common.pacific_time import pacific_today
    from training import weekly_checkin_store as store

    from mcp import core

    today = today or pacific_today()
    weekday = wc._day(today).weekday()
    if not dry_run and weekday not in (5, 6):
        return {"outcome": "not_checkin_day", "today": today}
    sunday = wc.checkin_sunday(today)
    if not dry_run and store.read_row(core.table, sunday) is not None:
        return {"outcome": store.EXISTS, "sunday": sunday}
    row = compute(wc.shift(sunday, -1))
    out = {"sunday": sunday, "rule": row["rule"], "levers": [lv["id"] for lv in row["levers"]], "read_errors": row.get("read_errors")}
    if dry_run:
        return {"outcome": "dry_run", **out, "row": row}
    out["outcome"] = store.write_row(core.table, row)
    logger.info("WEEKLY_CHECKIN sunday=%s rule=%s levers=%s outcome=%s", sunday, row["rule"], ",".join(out["levers"]), out["outcome"])
    return out


def nightly_leg(today: Optional[str] = None) -> dict[str, Any]:
    """The fail-soft leg the nightly pre-draft calls. Never raises; logs ids and codes only (no values)."""
    try:
        return run(today)
    except Exception as e:  # noqa: BLE001 — named on the run result; the dead-man row alerts a Sunday with no row
        logger.warning("[weekly_checkin] nightly leg failed (%s)", type(e).__name__)
        return {"outcome": "failed", "error": type(e).__name__}
