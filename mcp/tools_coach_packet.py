"""tools_coach_packet.py — ONE read of the coaching input packet (#4082).

WHY THIS EXISTS

The owner read eight Claude-chat coaching sessions (2026-09-14 .. 09-22). Each opened by
spending ten or more MCP calls re-verifying the same inputs — per-muscle working sets, the
last session of each type, a week of MacroFactor, walking hours, the streaks, readiness, where
the block is — and the call the session got wrong was, more than once, the one it skipped or
read off a different window than the planner. `get_coach_session_packet` returns them
together, each with a read state, so a chat starts from one fixed set instead of an improvised
one.

NO SECOND DERIVATION

Every number in the packet comes from the function that already owns it; this module only
reads, labels and arranges. The table below is the contract — `SOURCES`, echoed in the
payload, and `tests/test_coach_session_packet_4082.py` holds it by AST (this module may not
import the counting / estimating primitives themselves):

  muscle_volume            `get_muscle_volume` (training.muscle_volume.working_sets_by_muscle,
                           #4071), called with plan_next_session's exact window — the 28
                           completed days before the target — whose `trailing_windows` carry
                           the 7d and 28d tables.
  last_session_by_type     the ONE sanctioned Hevy read (`tools_strength._read_hevy_all_phases`,
                           #4030/#4032), normalised by `training.muscle_volume.normalize_hevy_items`,
                           typed by `training.routine_title.resolve_archetype` (the performed-type
                           resolver the routine counters use), its program role from the v0.4
                           session sequence (`session_sequence.completed_positions` (the #4161 ledger),
                           #4110), loaded-or-not by
                           `training_streaks.is_loaded_session` (#4067).
  nutrition_7d             `get_nutrition` view=summary over plan_next_session's protein window,
                           and `tools_plan._protein_days_7d` for the days-below-floor count.
  walking_hours_7d         `tools_plan._walking_volume_last_7d` -> `shared_quantities.walking_layer`
                           (#4068/#4105 — THE definition).
  steps_7d                 `training.steps_resolver.steps_range` (#5081) over the 7 completed days before the
                           target — each day's ONE steps figure through `common.metric_truth.resolve_steps`
                           (the registry's METRIC_TRUTH winner rule), losers kept, a no-source day null, the
                           Strava-walk figure a separate DERIVED estimate. Rows via `core.query_source_range`
                           (Hevy via the one sanctioned Hevy read).
  steps_ramp               `plan_engine._steps_ramp_block` -> `training.steps_ramp.compute` (#5082) over the SAME resolver window the plan's
                           constraint block reads (`tools_plan._steps_window`, the packet's `_steps_fetch`) —
                           the ramp to the charter floor, held by a lower-leg strain flag; no second computation. An unreadable
                           window / dismissal / deload / performed-lift read is `read_failed` (value state `unknown`), as in the plan.
  pace                     `mcp.coach_pace.read` (#6503) — THE pace: the Sunday check-in's own read (the 28 days ending the
                           day before the session, `training.weekly_checkin.pace_read` -> `training.pace.position`, the
                           slope's error or the charter share as tolerance) with its position in / above / below the band
                           and one `line`. It replaced the 14-day `loss_rate` field, whose figure contradicted it on
                           2026-12-02. `nutrition_7d.food_log` is the check-in's rule-1 food-log gap (`coach_pace.food_gap`).
  streaks                  `tools_plan._training_streaks` -> `training_streaks.streaks` (#4067).
  readiness                `get_readiness_score`, tiered by `tools_plan._recovery_tier`.
  readiness_low_streak     `tools_plan._readiness_low_streak` (Whoop, #4072).
  block_position           `session_sequence.next_session` + `session_sequence.program_week` (#4110/#4147),
                           over the planner's block read `plan_hevy_windows._block_workouts`.
  morning_note             `coach.morning_note.coach_fact` over `coach.morning_note.read_notes` (#4189) — the
                           owner's four words before the number, today's or yesterday's; the SAME
                           derivation `/api/morning_note` and the coach input read.
  today                    `coach_packet_today.today_view` (#4311): every activity on target_date - 1
                           (Pacific) from Hevy AND Strava, each once — `walking_volume.dedup_strava`
                           (the #4068 time rule), walking hours by `shared_quantities.walking_layer_for_day`,
                           each walk's average heart rate as a measurement with its basis (#5916: never
                           graded; the walking line is the talk test plus RPE). Labelled PARTIAL while the day is in
                           progress. The one window that is NOT completed days: it is the day a
                           night-before debrief reviews.
  guidance_freshness       `health.guidance_freshness.read_freshness` (#5059) — the owner guidance record's
                           `effective` date against his latest logged appointment (`APPT#`): fresh / stale /
                           no_appointment / unreadable, with the load prompt when stale. REFERENCE ONLY — never a
                           gate on intensity (owner ruling 7); the same read `plan_next_session` puts on its block.
  lift_history             `mcp.coach_packet_lift_history.lift_history` (#5501) — for each lift the program serves on
                           target_date (`draft_custom_session.resolve_program_session`), the newest performed sessions
                           (`get_exercise_history`) and the latest note + pain flag (`get_exercise_notes`), capped there.
                           A packet carrying it satisfies the two exercise pre-flight members (`coach_context.PRE_FLIGHT`).
  note_requests            `mcp.tools_training_notes.note_requests_packet_field` over `training.note_requests.read_rows` (#5573) — what
                           the owner ASKED for in a Hevy note (form guidance, a question, a rule): every open request
                           with its verbatim note, the overdue count (open > 7 days after the note — a count, not an
                           alarm) and the replies written in the last 14 days. OWNER-ONLY; the reply channel itself.
  training_phase           `mcp.phase_evaluator_leg.phase_brief_field` -> `training.phase_evaluator.phase_brief` (#5576) over
                           the weekly evaluator's PHASE#STATE row + newest PHASE#EVAL row (#5575): the current phase and
                           since when, the next phase, and the closest unmet gate (the evaluator's `blocking_gate`) with its
                           measured value. `absent` until the first Monday run seeds the state. OWNER-ONLY.
  open_corrections         `coach.coach_corrections.open_corrections_for` (#6149) — the training coach's OPEN
                           corrections from every owner-facing surface (`OWNER_FACING_SURFACES`: the brief and
                           chat), plus every surface-wide one, bounded (`PROMPT_MEMORY_MAX_PER_COACH`) and
                           newest-first: the same rows the daily brief and the Telegram chat read. OWNER-ONLY.
  deviations_last_session  `mcp.coach_packet_deviations.deviations_last_session` -> `training.session_deviations.read` (#6478) — the
                           last session's off-script choices against the routine it was graded on (load above the prescription,
                           a ramp to a heavier top set, effort past the ceiling, added sets or exercises, cardio far past the dose,
                           a skipped slot), at most 3, each with a one-line why from the charter. OWNER-ONLY; never the next
                           prescription (owner ruling 1, 2026-11-30).

WEEKDAYS (#5274)

Every date a coach reads here — the session rows (`by_session_role` / `by_archetype`), `today.day`
and its activity instants, the `steps_7d` and nutrition daily rows — carries a Pacific `weekday`
beside it from `common.pacific_time.pacific_weekday`, the one helper. The model quotes it; it never
derives a weekday from an ISO date (a coach labelled Fri/Sun/Mon/Wed as Thu/Sat/Sun/Tue, 2026-10-23).

READ STATES (#4072's vocabulary, `plan_engine.input_status`)

Every field is `measured`, `absent` (read, and nothing there) or `read_failed` (the read broke —
with its error class). A failed read is never shown as an empty week.
"""

from __future__ import annotations

import logging
from typing import Any

from common.pacific_time import pacific_today, pacific_weekday, shift_day_key
from training.routine_title import ROUTINE_INDEX_LOOKBACK_DAYS as _ROUTINE_INDEX_LOOKBACK_DAYS

from mcp.coach_packet_deviations import SOURCE as _DEVIATIONS_SOURCE

PACKET_VERSION = "coach-session-packet@1.16.0"  # 1.16.0 #6503: pace (THE 28-day pace + position) replaces the 14-day loss_rate, nutrition_7d.food_log (the gap line), deload proposals withheld; 1.15.0 #6478: deviations_last_session (the last session's off-script choices, owner-only); 1.14.0 #6149: open_corrections (what the owner already corrected this coach on); 1.13.0 #5576: training_phase (current phase, next phase, closest unmet gate + value); 1.12.0 #5573: note_requests (the owner's Hevy-note requests + their replies); 1.11.0 #5501: lift_history (the pre-flight exercise history + notes on the packet); 1.10.0 #5274: weekday on not_credited[] / advanced_by / steps_ramp / de-dup removed[] / morning_note / fitness latest; 1.9.0 #5274: a Pacific `weekday` beside every date; 1.8.0 #5078: fitness_tests; 1.7.0 #5061: calibration_cadence (tape / photos / DEXA due dates); 1.6.0 #5059: guidance_freshness (reference only); 1.5.0 #5082: steps_ramp; 1.4.0 #5081: steps_7d; 1.3.0 #4189: morning_note field; 1.2.0 #4313: today; 1.1.0 #4312: block_position.next_session.not_credited / credit_rule; last-session rows carry sequence_credit
# Long enough that each performed type is found once a block is running (a v0.4 role recurs
# weekly; an Engine day twice a week), bounded so the read stays one Hevy query.
LAST_SESSION_LOOKBACK_DAYS = 28
logger = logging.getLogger(__name__)
# The routine index's nearest-preceding-routine fallback needs rows from before the window.
ROUTINE_INDEX_LOOKBACK_DAYS = _ROUTINE_INDEX_LOOKBACK_DAYS  # one value (#4312): the block-read seams read the same lookback

SOURCES: dict[str, str] = {
    "muscle_volume": "get_muscle_volume (training.muscle_volume.working_sets_by_muscle, #4071) — plan_next_session's window; "
    "below_mev_14d = training.volume_floors over that tool's 14d trailing window vs config/training_landmarks.json (#5053)",
    "last_session_by_type": (
        "tools_strength._read_hevy_all_phases + training.muscle_volume.normalize_hevy_items; type = "
        "training.routine_title.resolve_archetype, role = session_sequence.completed_positions (#4110/#4161), loaded = training_streaks.is_loaded_session; "
        "a session the sequence refused (an off-program Flex complement, or content that does not match the role — #4312) carries sequence_credit"
    ),
    "nutrition_7d": "get_nutrition view=summary + tools_plan._protein_days_7d (plan_next_session's protein window)",
    "walking_hours_7d": "tools_plan._walking_volume_last_7d -> mcp.shared_quantities.walking_layer (#4068/#4105)",
    "steps_7d": "training.steps_resolver.steps_range (#5081) -> common.metric_truth.resolve_steps (the METRIC_TRUTH steps facet) — "
    "the 7 completed days before target_date, one winner per day, losers kept, no-source days null, Strava walks a DERIVED estimate",
    "steps_ramp": "training.plan_engine._steps_ramp_block -> training.steps_ramp.compute (#5082) over tools_plan._steps_window (training.steps_resolver.steps_range, the same read as "
    "steps_7d) — the ramp to the charter steps floor from the trailing average, held by a lower-leg strain flag; the plan's constraint_block "
    "carries the same object",
    "pace": "mcp.coach_pace.read (#6503) -> mcp.weekly_checkin_leg._pace_inputs + training.weekly_checkin.pace_read -> "
    "training.pace.position: the 28-day pace with its position against the band (THE pace; the check-in's)",
    "streaks": "tools_plan._training_streaks -> training.training_streaks.streaks (#4067)",
    "readiness": "get_readiness_score, tier by tools_plan._recovery_tier",
    "readiness_low_streak": "tools_plan._readiness_low_streak (Whoop recovery, #4072)",
    "block_position": "training.session_sequence.next_session + program_week over plan_hevy_windows._block_workouts (#4110/#4147); "
    "next_session.not_credited names every loaded log the sequence refused and why (#4312)",
    "morning_note": "coach.morning_note.coach_fact over coach.morning_note.read_notes (#4189) — the owner's four words for the target morning "
    "(or the morning before), the same derivation /api/morning_note serves",
    "today": (
        "mcp.coach_packet_today.today_view (#4311): Hevy via tools_strength._read_hevy_all_phases + Strava via core.query_source_range, "
        "de-dup = training.walking_volume.dedup_strava (#4068), walking = mcp.shared_quantities.walking_layer_for_day, "
        "walking intensity = training.recent_aerobic.EASY_EFFORT_CUE (the talk test plus the redline's easy-effort RPE, #5916); a walk's "
        "average heart rate is a measurement with its basis (walk_hr_measured), never graded against a ceiling"
    ),
    "fitness_tests": "mcp.tools_fitness_tests.read_view -> training.fitness_tests (#5078): the BATTERY# record + Hevy over "
    "plan_hevy_windows._block_workouts, each test's trend in its better direction and the cadence state (upcoming/due/overdue/missed, counted in program weeks) with its prompt",
    "guidance_freshness": "health.guidance_freshness.read_freshness (#5059) — the guidance record's effective date vs the latest "
    "logged appointment; reference only, never a gate on intensity (plan_next_session's constraint_block carries the same read)",
    "calibration_cadence": "training.calibration_cadence.read (#5061) — the charter's tape / progress-photo / DEXA cadences against the "
    "dates last logged (measurements, progress_photos index dates only, dexa scan_date); due_on, state ok|due|overdue|missed_2, the prompt; "
    "owner-only, no photo key or reading in it",
    "lift_history": (
        "mcp.coach_packet_lift_history.lift_history (#5501): the day's programmed lifts (draft_custom_session.resolve_program_session), "
        "per lift get_exercise_history (newest sessions: top set, working sets, note) + get_exercise_notes (latest note, pain flag); "
        "the pre-flight exercise history and notes, capped (cap block in the value)"
    ),
    "note_requests": (
        "mcp.tools_training_notes.note_requests_packet_field over training.note_requests.read_rows (#5573): the owner's requests in Hevy notes "
        "(training_constraints REQUEST# rows) — open ones with the verbatim note, overdue_count (open > 7 days after the note), "
        "and the replies of the last 14 days; owner-only"
    ),
    "training_phase": (
        "mcp.phase_evaluator_leg.phase_brief_field -> training.phase_evaluator.phase_brief (#5576) over the weekly evaluator's "
        "training_constraints PHASE#STATE + newest PHASE#EVAL rows (#5575): current phase + since, next phase, and the closest unmet "
        "gate (the evaluator's blocking_gate) with its measured value; owner-only"
    ),
    "open_corrections": (
        "coach.coach_corrections.open_corrections_for (#6149) over the coach_corrections ledger: this coach's OPEN corrections on "
        "every owner-facing surface (OWNER_FACING_SURFACES) plus the surface-wide ones, newest-first, bounded at "
        "PROMPT_MEMORY_MAX_PER_COACH — the same rows the daily brief and the Telegram chat read; owner-only"
    ),
    "deviations_last_session": _DEVIATIONS_SOURCE,
}
# #6149: the coach this packet serves, in the ledger's id form (`log_coach_correction` stores the bare id).
PACKET_COACH = "training"

# Model-facing prose + schema live beside the tool (the #4078 manage_pending_writes precedent), so
# mcp/registry.py pays one import line and one entry against its #1665 baseline.
COACH_PACKET_DESCRIPTION = (
    "CALL FIRST in any training-coaching conversation (#4082). ONE read of the coaching input packet a chat "
    "otherwise spends 10+ calls re-verifying: working sets per muscle over the 7 and 28 completed days, the "
    "last session of each type (and each v0.4 session role — the order-based sequence) with every set and every note, MacroFactor kcal + "
    "protein over 7 days with the protein-floor count, weekly walking hours (THE one definition), daily steps over the 7 "
    "completed days (one named winning source per day, the losers kept, a no-source day null — never 0), THE pace "
    "(the Sunday check-in's 28-day pace with its position against the band and one line to quote, #6503), the active-day and loaded-lifting streaks, readiness + the readiness-floor streak, the v0.4 "
    "sequence position (the next undone session, #4110), `today` (#4311) — every activity on the day BEFORE target_date (what a "
    "night-before debrief reviews) from Hevy AND Strava on every device (WHOOP, Garmin, Apple), de-duplicated in time, each with device, "
    "type, PT start, moving time, distance, avg/max HR and zones, plus walking hours so far and each walk's average heart rate as a measurement with its basis (never graded: the walking line is the talk test plus RPE); "
    "it is labelled PARTIAL while the day is in progress — and the owner's MORNING NOTE — his own four words "
    "before he opened any number (#4189; quote them verbatim or not at all), and `lift_history` (#5501) — for each lift the program "
    "serves on target_date, its newest performed sessions (top set, working sets, note) and latest note + pain flag: this IS the "
    "pre-flight get_exercise_history + get_exercise_notes read for those lifts, and `note_requests` (#5573) — what Matthew ASKED "
    "for in a Hevy note (form guidance, a question, a rule): open ones to answer once in the chat, overdue count, recent replies, "
    "and `training_phase` (#5576) — the computed phase, the next one and the closest unmet gate with its value. Every field states `measured`, `absent` (read, nothing there) or `read_failed` (with the "
    "error class) — a failed read is never an empty week — and names the canonical function it came from; "
    "nothing here is a second computation of any number. Quote it rather than re-pulling a measured field. "
    'Every date carries a Pacific `weekday` ("Fri") — quote it, never compute a weekday yourself (#5274). '
    "It is the planner's INPUTS, not its verdict: plan_next_session still builds the constraint block."
)

COACH_PACKET_INPUT = {
    "type": "object",
    "properties": {
        "target_date": {
            "type": "string",
            "description": "The session being coached, YYYY-MM-DD (default today, Pacific). Volume, walking and streaks read the completed days before it.",
        },
    },
    "required": [],
}


def _st(state: str, detail: str | None = None, **extra: Any) -> dict[str, Any]:
    from training.plan_engine import input_status

    return input_status(state, detail, **extra)


def _field(name: str, value: Any, status: dict[str, Any]) -> dict[str, Any]:
    return {**status, "source": SOURCES[name], "value": value}


# ── the readers that are this module's own (arrangement only — no counting) ───────────
def _muscle_volume(target_date: str) -> tuple[Any, dict[str, Any]]:
    from training.plan_engine import ABSENT, READ_FAILED

    from mcp.tools_plan import _VOLUME_TABLE_KEYS, _read
    from mcp.tools_strength import tool_get_muscle_volume

    start, end = shift_day_key(target_date, -28), shift_day_key(target_date, -1)
    vol, status = _read("muscle_volume", tool_get_muscle_volume, {"start_date": start, "end_date": end})
    if vol is None:
        return None, status
    if not any(k in vol for k in _VOLUME_TABLE_KEYS) or "trailing_windows" not in vol:
        return None, _st(READ_FAILED, error=f"InputShapeError: get_muscle_volume carried no muscle table (keys: {sorted(vol)[:12]})")
    trailing = vol.get("trailing_windows") or {}
    value = {
        "window_7d": trailing.get("7d"),
        "window_28d": trailing.get("28d"),
        "below_mev_14d": vol.get("below_mev_14d"),  # #5053: training.volume_floors over the 14d trailing window — no second count
        "landmark_status_28d": {m: r.get("volume_landmark_status") for m, r in (vol.get("muscle_volume") or {}).items()},
        "unattributed": vol.get("unattributed"),
        "completeness": vol.get("completeness"),
        "method": vol.get("method"),
    }
    if not any((r or {}).get("total_sets") for r in ((trailing.get("28d") or {}).get("muscles") or {}).values()):
        return value, _st(ABSENT, f"no working set in {start}..{end}")
    return value, status


def _session_row(item: dict[str, Any], archetype: str | None, role: str | None) -> dict[str, Any]:
    from training.muscle_volume import normalize_hevy_items
    from training.training_streaks import is_loaded_session

    norm = (normalize_hevy_items([item]) or [{}])[0]
    adh = item.get("adherence") if isinstance(item.get("adherence"), dict) else {}
    return {
        "date": str(item.get("date") or "")[:10],
        "weekday": pacific_weekday(str(item.get("date") or "")[:10]),  # #5274: quote it, never derive it
        "title": item.get("title") or norm.get("workout_name"),
        "workout_uid": item.get("workout_uid"),
        "archetype": archetype,
        "session_role": role,
        "loaded": is_loaded_session(item),
        "duration_sec": item.get("duration_sec"),
        "adherence": {"status": adh.get("status"), "overall_pct": adh.get("overall_pct")} if adh else None,
        "description": item.get("description") or "",
        "exercises": norm.get("exercises") or [],
    }


def _sequence_positions(target_date: str) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """{day: the program position the session sequence credited to that day's session}, through
    `target_date` inclusive — `session_sequence.completed_positions` (#4110; weeks per #4161's ledger), over the
    planner's own block read (`plan_hevy_windows._block_workouts`). The role is the SEQUENCE's,
    never a weekday calendar's (v0.3's lives in `training.program_v03`, SUPERSEDED)."""
    from training import session_sequence
    from training.plan_engine import error_label

    from mcp.plan_hevy_windows import _block_workouts

    after = shift_day_key(target_date, 1)
    try:
        rows = _block_workouts(after)
        done = session_sequence.completed_positions(rows, after)  # #4161: the ledger's hybrid week, one definition
        refused = session_sequence.uncredited_sessions(rows, after)  # #4312: the loaded logs the sequence would not credit
    except Exception as e:  # noqa: BLE001 — roles go unassigned and say why; the sessions still read
        return {}, {"state": "read_failed", "error": error_label(e)}
    out = {c["date"]: {k: v for k, v in c.items() if k not in ("title", "start_time", "loaded_logs_that_day")} for c in done}
    return out, {
        "state": "measured",
        "block_start": session_sequence.block_start(),
        "sessions_credited": len(done),
        "not_credited": [{k: v for k, v in r.items() if k not in ("start_time", "content_check")} for r in refused],
    }


def _last_sessions(target_date: str) -> dict[str, Any]:
    """The newest performed session of each type, with every set and every note."""
    from training.routine_title import _load_routine_index, resolve_archetype

    from mcp.tools_strength import _read_hevy_all_phases

    start = shift_day_key(target_date, -LAST_SESSION_LOOKBACK_DAYS)
    items, phases = _read_hevy_all_phases(start, target_date)
    workouts = sorted(
        (it for it in items or [] if "#WORKOUT#" in str(it.get("sk") or "")),
        key=lambda it: (str(it.get("date") or ""), str(it.get("start_time") or "")),
        reverse=True,
    )
    if items and not workouts:
        # Rows came back and none is a per-workout row: the writer's key scheme moved (#2847 seam,
        # hevy_common writes). That is a FAILED read, never "no session in the window" (#4072).
        from mcp.tools_plan import InputShapeError

        raise InputShapeError(f"{len(items)} Hevy row(s) in {start}..{target_date} and none is a DATE#<day>#WORKOUT#<id> row")
    index_state: dict[str, Any] = {"state": "measured"}
    try:
        index = _load_routine_index(shift_day_key(start, -ROUTINE_INDEX_LOOKBACK_DAYS))
    except Exception as e:  # noqa: BLE001 — the TYPE goes unresolved and says why; the sessions still read
        from training.plan_engine import error_label

        index, index_state = [], {"state": "read_failed", "error": error_label(e)}
    positions, sequence_state = _sequence_positions(target_date)
    refused = {r.get("workout_id"): r for r in sequence_state.get("not_credited") or []}
    by_type: dict[str, dict[str, Any]] = {}
    by_role: dict[str, dict[str, Any]] = {}
    for it in workouts:
        day = str(it.get("date") or "")[:10]
        pos = positions.get(day) or {}
        wid = it.get("source_workout_id") or it.get("workout_id")
        # The ONE loaded session the sequence credited for that day — a second log that day, or an
        # unloaded one, is not a program session and claims no role.
        credited = bool(pos) and pos.get("workout_id") in (None, wid)
        role = pos.get("session_role") if credited else None
        archetype = resolve_archetype(it, index) or "unresolved"
        if archetype in by_type and (not role or role in by_role):
            continue
        row = _session_row(it, archetype, role)
        if credited:
            row["sequence_position"] = pos.get("position_label")
        elif wid in refused:  # #4312: an off-program complement, or content that does not match the role it would take
            row["sequence_credit"] = {k: refused[wid][k] for k in ("credited", "reason") if k in refused[wid]}
        by_type.setdefault(archetype, row)
        if role:
            by_role.setdefault(role, row)
    return {
        "window": {"start": start, "end": target_date},
        "sessions_read": len(workouts),
        "phases_read": phases,
        "routine_index": index_state,
        "session_sequence": sequence_state,
        "by_archetype": by_type,
        "by_session_role": by_role,
    }


def _without_partial_days(rows: list[dict[str, Any]], partial: dict[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """(the packet window's COMPLETE rows less its partial days, the exclusion — None when no day is partial) (#6430).

    The threshold is the protein read's (`tools_plan._protein_days_7d(...).partial`, over the rule's reference window),
    applied to this window's own rows, so the packet's averages and the plan's floor count leave out the same days.
    Composed with #6401: only a row whose `log_state` is complete (a row without one is read as before) is read or
    judged — a partial, missing or completeness-unknown day is already out under #6401's own label, never this one's."""
    from health import nutrition_logging as nl

    whole = [r for r in rows if r.get("log_state", nl.DAY_COMPLETE) == nl.DAY_COMPLETE]
    if not partial or not partial.get("evaluated"):
        return whole, None
    days = [r.get("date") for r in whole if nl.is_partial_day(r.get("calories_kcal"), partial)]
    return [r for r in whole if r.get("date") not in days], ({**partial, "days": days} if days else None)


def _complete_average(rows: list[dict[str, Any]], field: str, res: dict[str, Any], partial: dict[str, Any] | None) -> dict[str, Any]:
    """`{average, vs_target}` — the tool's own figures (complete days only, #6401), or (a partial day in the window,
    #6430) re-derived over the complete days the heuristic kept, with the tool's target, so a half-logged day never
    drags a mean the coach quotes."""
    avg, cmp_ = (res.get("daily_averages") or {}).get(field), (res.get("target_comparison") or {}).get(field)
    if not partial:
        return {"average": avg, "vs_target": cmp_}
    vals = [float(r[field]) for r in rows if r.get(field) is not None]
    avg = round(sum(vals) / len(vals), 1) if vals else None
    if cmp_ and avg is not None:
        t = cmp_["target"]
        cmp_ = {**cmp_, "average": avg, "gap": round(avg - t, 1), "pct_of_target": round(avg / t * 100, 1), "n": len(vals)}
    return {"average": avg, "vs_target": cmp_ if avg is not None else None, "partial_days_excluded": len(partial["days"])}


def _averages_over(res: dict[str, Any], partial: dict[str, Any] | None) -> Any:
    """The tool's `averages_over` (#6401: "N complete days of the 7 in the window"), plus — when the #6430 heuristic
    left complete days out of the re-derived means — how many, so the sentence quoted beside a mean stays true."""
    over = (res.get("period") or {}).get("averages_over")
    k = len((partial or {}).get("days") or ())
    if not over or not k:
        return over
    return f"{over}, less {k} day{'s' if k != 1 else ''} the partial-day heuristic (#6430) left out"


def _nutrition(target_date: str) -> tuple[Any, dict[str, Any]]:
    from training import owner_redlines
    from training.plan_engine import ABSENT, READ_FAILED

    from mcp.tools_nutrition import tool_get_nutrition
    from mcp.tools_plan import _protein_days_7d, _read

    start = shift_day_key(target_date, -6)
    res, status = _read("nutrition_7d", tool_get_nutrition, {"view": "summary", "start_date": start, "end_date": target_date})
    if res is None:
        return None, status
    if "daily_breakdown" not in res:
        return None, _st(READ_FAILED, error=f"InputShapeError: get_nutrition summary carried no daily_breakdown (keys: {sorted(res)[:12]})")
    pair, pstatus = _read("protein_days_missed_7d", _protein_days_7d, target_date)
    missed, measured = pair or (None, None)
    rows, partial = _without_partial_days(res["daily_breakdown"], getattr(pair, "partial", None))
    value = {
        "window": {"start": start, "end": target_date},
        "days_logged": (res.get("period") or {}).get("days_with_data"),
        "complete_days": (res.get("period") or {}).get("complete_days"),  # #6401: the complete days in the window
        "averages_over": _averages_over(res, partial),  # say this beside either average
        "calories_kcal": _complete_average(rows, "calories_kcal", res, partial),
        "protein_g": _complete_average(rows, "protein_g", res, partial),
        "protein_floor_g": owner_redlines.REDLINES["protein_floor_g"]["value"],
        "protein_days_below_floor": missed,
        "protein_days_measured": measured,
        "protein_floor_read": pstatus,
        "partial_days": partial,  # #6430: the days the partial-day rule left out of the averages and the floor count
        "daily": [
            {
                "date": r.get("date"),
                "weekday": pacific_weekday(r.get("date")),  # #5274
                "calories_kcal": r.get("calories_kcal"),
                "protein_g": r.get("protein_g"),
                "log_state": r.get("log_state"),  # #6401: complete | partial | missing | unknown — only complete is read
                "log_state_basis": r.get("log_state_basis"),  # confirmed by export metadata, or inferred from timing
                **({"partial": True} if r.get("date") in (partial or {}).get("days", ()) else {}),  # #6430 heuristic
            }
            for r in res["daily_breakdown"]
        ],
    }
    value["food_log"] = _food_log(target_date)  # #6503: the check-in's rule 1 — a food-log gap is said as a gap
    if not res["daily_breakdown"]:
        return value, _st(ABSENT, f"no MacroFactor day logged in {start}..{target_date}")
    return value, status


def _food_log(target_date: str) -> dict[str, Any]:
    """#6503: the food-log gap (`mcp.coach_pace.food_gap`) over the 7 days ending the last COMPLETED day before the session
    — MacroFactor lands a day late, so a day still in progress or not yet uploaded is never counted as unlogged — read
    through the same `get_nutrition` summary as `nutrition_7d`. A failed read is `unknown`, never a gap."""
    from mcp import coach_pace, shared_quantities
    from mcp.tools_nutrition import tool_get_nutrition
    from mcp.tools_plan import _read

    end = shared_quantities.completed_end(shift_day_key(target_date, -1))
    res, _status = _read("food_log", tool_get_nutrition, {"view": "summary", "start_date": shift_day_key(end, -6), "end_date": end})
    if not isinstance(res, dict) or "daily_breakdown" not in res:
        return {"state": "unknown", "line": None, "window_end": end, "source": coach_pace.GAP_SOURCE}
    return {**coach_pace.food_gap(res["daily_breakdown"], coach_pace.min_complete_food_logs(), end), "window_end": end}


def _walking(target_date: str) -> tuple[Any, dict[str, Any]]:
    from training.plan_engine import ABSENT, READ_FAILED

    from mcp.tools_plan import _read, _walking_volume_last_7d

    layer, status = _read("walking_hours_7d", _walking_volume_last_7d, target_date)
    if status["state"] == READ_FAILED:
        return None, status
    if not layer:
        return None, _st(READ_FAILED, error="ValueError: the walking-volume layer could not be built for this window")
    keep = (
        "total_hr",
        "hr_wk",
        "window",
        "by_source",
        "by_modality",
        "total_is_floor",
        "honesty",
        "definition",
        "counting_rule",
        "overlap_rule",
    )
    value = {k: layer.get(k) for k in keep}
    if layer.get("total_hr") is None:
        srcs = layer.get("by_source") or {}
        if srcs and all((b or {}).get("status") == "unreadable" for b in srcs.values()):
            return value, _st(READ_FAILED, error="SourceReadError: neither Strava nor Hevy could be read for the window")
        return value, _st(ABSENT, "no walking/treadmill/cycling duration recorded in the 7 completed days")
    return value, status


def _steps_fetch(source: str, start: str, end: str) -> list[dict[str, Any]]:
    """Rows for the steps resolver: Hevy through the ONE sanctioned Hevy read, every other source
    through the MCP range read (Strava's multi-device duplicates removed there, #4419)."""
    if source == "hevy":
        from mcp.tools_strength import _read_hevy_all_phases

        items, _phases = _read_hevy_all_phases(start, end)
        return list(items or [])
    from mcp import core

    return list(core.query_source_range(source, start, end) or [])


def _steps(target_date: str) -> tuple[Any, dict[str, Any]]:
    """The 7 completed days of steps, resolved by `training.steps_resolver` (#5081) — carried, not counted."""
    from training.plan_engine import ABSENT, MEASURED
    from training.steps_resolver import steps_range

    out = steps_range(shift_day_key(target_date, -7), shift_day_key(target_date, -1), fetch=_steps_fetch)
    if not out["summary"]["days_measured"]:
        return out, _st(ABSENT, f"no steps source has a count in {out['window']['start']}..{out['window']['end']}")
    return out, _st(MEASURED)


def _steps_ramp(target_date: str) -> tuple[Any, dict[str, Any]]:
    """The steps ramp (#5082) — `training.steps_ramp.compute` over the resolver window and the plan's own pain/deload reads."""
    from training import pain_read_safety, plan_engine as _plan_engine
    from training.plan_engine import READ_FAILED

    from mcp.core import LAYER_UNKNOWN
    from mcp.tools_plan import _deload_records, _gather_performed_evidence, _pain_dismissals, _pain_instances, _read, _steps_window

    window, status = _read("steps_window", _steps_window, target_date)
    if window is None:
        return None, status
    dismissals, dis_st = _read("pain_dismissals", _pain_dismissals)
    deload, del_st = _read("deload_records", _deload_records)
    performed, perf_st = _read("pain_evidence_scope", _gather_performed_evidence, target_date, LAYER_UNKNOWN)
    perf_st = pain_read_safety.input_status_for((performed or {}).get("scope"), perf_st)  # #6466: a partial read is a failed one
    flagged = [r for r in (performed or {}).get("exercises") or [] if r.get("pain_flag_any")]
    states = {"pain_dismissals": dis_st, "deload_records": del_st, "pain_evidence_scope": perf_st, "steps_window": status}
    out = _plan_engine._steps_ramp_block(target_date, window, _pain_instances(flagged), dismissals, deload, states)
    out["input_states"] = {k: v["state"] for k, v in states.items() if k != "steps_window"}
    if out.get("state") == "unknown":
        return out, _st(READ_FAILED, error=out.get("reason"))
    if not out["days_counted"]:
        return out, _st("absent", "no measured steps day in the ramp window")
    return out, _st("measured")


def _pace(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#6503: THE pace (`mcp.coach_pace.read`) — carried, not computed. A failed weigh-in or band read is `read_failed`."""
    from training.plan_engine import ABSENT, MEASURED, READ_FAILED

    from mcp import coach_pace

    block = coach_pace.read(target_date)
    errors = block.get("read_errors") or {}
    if errors:
        return block, _st(READ_FAILED, error="; ".join(f"{k}: {v}" for k, v in sorted(errors.items())))
    if block.get("position") is None:
        return block, _st(ABSENT, block.get("line"))
    return block, _st(MEASURED)


def _streaks(target_date: str) -> tuple[Any, dict[str, Any]]:
    from mcp.tools_plan import _read, _training_streaks

    return _read("streaks", _training_streaks, target_date)


def _readiness(target_date: str) -> tuple[Any, dict[str, Any]]:
    from training.plan_engine import ABSENT, READ_FAILED

    from mcp.tools_health import tool_get_readiness_score
    from mcp.tools_plan import _READINESS_SCORE_KEYS, _read, _recovery_tier

    res, status = _read("readiness", tool_get_readiness_score, {"date": target_date})
    if res is None:
        return None, status
    tier = _recovery_tier(res)
    value = {
        "readiness_score": res.get("readiness_score"),
        "label": res.get("label"),
        "recovery_tier": tier,
        "as_of": res.get("date"),
        "is_forward_dated": res.get("is_forward_dated"),
        "label_confidence": (res.get("label_confidence") or {}).get("level"),
        "missing_components": res.get("missing_components"),
        "recommendation": res.get("recommendation"),
    }
    if tier is None:
        if res and not any(k in res for k in _READINESS_SCORE_KEYS):
            return None, _st(READ_FAILED, error=f"InputShapeError: get_readiness_score carried none of {list(_READINESS_SCORE_KEYS)}")
        return value, _st(ABSENT, "get_readiness_score returned no score for the day")
    return value, status


def _readiness_low_streak(target_date: str) -> tuple[Any, dict[str, Any]]:
    from mcp.tools_plan import _read, _readiness_low_streak as reader

    pair, status = _read("readiness_low_streak", reader, target_date)
    if not pair:
        return None, status
    days, inner = pair
    return {"days_below_floor": days, "threshold": inner.get("threshold"), "latest_day": inner.get("latest_day")}, inner


def _block_position(target_date: str) -> tuple[Any, dict[str, Any]]:
    """Where the program is: `session_sequence.next_session` over the planner's own block read
    (#4110/#4147 — v0.4 served IN ORDER). Passed through whole: position_label, week, role,
    advanced_by. A failed Hevy read raises -> `_wrap` -> read_failed (never session 1)."""
    from training import plan_engine, program_structure, session_sequence

    from mcp.plan_hevy_windows import _block_workouts

    if not program_structure.ACTIVE:
        return None, _st(plan_engine.ABSENT, f"TRAINING_PROGRAM v{program_structure.PROGRAM_VERSION} is not active — no session sequence")
    rows = _block_workouts(target_date)
    entry = session_sequence.next_session(target_date, rows)
    if isinstance(entry, dict) and "deload_recommendation" in entry:  # #6503 (ruling 2): his word only, never a proposal
        from training import deload_word

        entry = {**entry, "deload_recommendation": deload_word.owner_view(entry["deload_recommendation"])}
    value = {
        "program_version": program_structure.SESSION_SEQUENCE.get("program_version"),
        "block_start": session_sequence.block_start(),
        "program_week": session_sequence.program_week(target_date, rows),
        "next_session": entry,
    }
    if entry is None:
        value["note"] = f"{target_date} is before the block start ({session_sequence.block_start()}) — week 0"
    return value, _st(plan_engine.MEASURED)


def _today(target_date: str) -> tuple[Any, dict[str, Any]]:
    """The day before `target_date`, across sources, each activity once (#4311) — arranged by
    `coach_packet_today`; this module only carries it."""
    from mcp.coach_packet_today import today_view

    return today_view(target_date)


def _lift_history(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#5501: per-lift history for the day's programmed lifts — `coach_packet_lift_history` arranges, this module carries."""
    from mcp.coach_packet_lift_history import lift_history

    return lift_history(target_date)


def _note_requests(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#5573: the owner's Hevy-note requests — `tools_training_notes` reads the rows, this module carries them."""
    from mcp.tools_training_notes import note_requests_packet_field

    return note_requests_packet_field(target_date)


def _training_phase(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#5576: the computed phase brief — `phase_evaluator_leg` reads the rows, `phase_evaluator.phase_brief` arranges them."""
    from mcp.phase_evaluator_leg import phase_brief_field

    return phase_brief_field()


def _open_corrections(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#6149: what the owner has already corrected this coach on — `coach_corrections` reads and bounds, this module carries."""
    from coach import coach_corrections as cc
    from training.plan_engine import ABSENT, MEASURED

    from mcp.config import table

    rows = cc.open_corrections_for(table, coach=PACKET_COACH, surfaces=cc.OWNER_FACING_SURFACES)
    keep = ("sk", "created_at", "error_class", "correction_text")
    value = [
        {
            **{k: r.get(k) for k in keep},
            "cycle": None if r.get("cycle") is None else int(r["cycle"]),
            "surface": (r.get("item_ref") or {}).get("surface"),
        }
        for r in rows
    ]
    if not value:
        return value, _st(ABSENT, "no open correction for this coach on an owner-facing surface")
    return value, _st(MEASURED)


def _deviations_last_session(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#6478: the last session's off-script choices — `coach_packet_deviations` reads, `session_deviations` decides."""
    from mcp.coach_packet_deviations import deviations_last_session

    return deviations_last_session(target_date)


def _wrap(fn):
    """A reader that returns (value, status) and may raise -> (value, status) that never raises."""

    def run(target_date: str) -> tuple[Any, dict[str, Any]]:
        from training.plan_engine import READ_FAILED, error_label

        try:
            return fn(target_date)
        except Exception as e:  # noqa: BLE001 — reported by name, never swallowed into an empty field
            return None, _st(READ_FAILED, error=error_label(e))

    return run


def _last_sessions_field(target_date: str) -> tuple[Any, dict[str, Any]]:
    from training.plan_engine import ABSENT, MEASURED

    from mcp.tools_plan import _read

    value, status = _read("last_session_by_type", _last_sessions, target_date)
    if value is None:
        return None, status
    if not value["sessions_read"]:
        return value, _st(ABSENT, f"no Hevy session in {value['window']['start']}..{value['window']['end']}")
    return value, _st(MEASURED)


def _morning_note(target_date: str) -> tuple[Any, dict[str, Any]]:
    """The owner's four words for `target_date`'s morning, or the morning before (#4189) — read
    through `coach.morning_note`, the one derivation, never a second query of the partition."""
    from coach import morning_note as mn
    from training.plan_engine import ABSENT, MEASURED, READ_FAILED

    from mcp.config import table

    rows = mn.read_notes(table, target_date, mn.COACH_LOOKBACK_DAYS)
    if rows is None:
        return None, _st(READ_FAILED, error="ReadError: the morning-note query failed")
    if not rows:
        return None, _st(ABSENT, f"no morning note on {target_date} or the morning before")
    fact = mn.coach_fact(rows[0])
    return {k: v for k, v in fact.items() if k != "state"}, _st(MEASURED)


def _guidance_freshness(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#5059: the guidance-record freshness flag, the plan's own read (`tools_plan._guidance_freshness`). A failed
    partition read is `read_failed`; every other answer (incl. no record on file) is the measured state word."""
    from training.plan_engine import MEASURED, READ_FAILED

    from mcp.tools_plan import _guidance_freshness as reader

    flag = reader()
    if flag.get("read_failed"):
        return flag, _st(READ_FAILED, error="ReadError: the clinical partition read failed")
    return flag, _st(MEASURED)


def _fitness_tests(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#5078: the battery's trend and cadence (owner-only). A failed record read is `read_failed`, never 'no battery'."""
    from training.plan_engine import ABSENT, MEASURED, READ_FAILED

    from mcp.tools_fitness_tests import packet_value

    value = packet_value(target_date)
    rec = (value.get("reads") or {}).get("record")
    if isinstance(rec, dict):
        return value, _st(READ_FAILED, error=rec.get("error"))
    if not value["batteries_on_file"]:
        return value, _st(ABSENT, "no fitness-test battery on file yet")
    return value, _st(MEASURED)


def _calibration_cadence(target_date: str) -> tuple[Any, dict[str, Any]]:
    """#5061: the calibration cadence block (`training.calibration_cadence.read`). All three kinds unreadable is `read_failed`;
    a single kind's failure rides its own row (`state: read_failed`)."""
    from training import calibration_cadence as cc
    from training.plan_engine import MEASURED, READ_FAILED

    from mcp import core

    block = cc.read(core.table, target_date)
    if all(r.get("state") == cc.READ_FAILED for r in block["kinds"].values()):
        return block, _st(READ_FAILED, error="ReadError: the tape, photo and DEXA reads all failed")
    return block, _st(MEASURED)


READERS = {
    "muscle_volume": _muscle_volume,
    "last_session_by_type": _last_sessions_field,
    "nutrition_7d": _nutrition,
    "walking_hours_7d": _walking,
    "steps_7d": _steps,
    "steps_ramp": _steps_ramp,
    "pace": _pace,
    "streaks": _streaks,
    "readiness": _readiness,
    "readiness_low_streak": _readiness_low_streak,
    "block_position": _block_position,
    "morning_note": _morning_note,
    "today": _today,
    "guidance_freshness": _guidance_freshness,
    "fitness_tests": _fitness_tests,
    "calibration_cadence": _calibration_cadence,
    "lift_history": _lift_history,
    "note_requests": _note_requests,
    "training_phase": _training_phase,
    "open_corrections": _open_corrections,
    "deviations_last_session": _deviations_last_session,
}


def tool_get_coach_session_packet(args):
    """Every coaching input in one read, each with measured / absent / read_failed (#4082)."""
    args = args or {}
    target_date = str(args.get("target_date") or pacific_today())[:10]
    from common.pacific_time import parse_day_key

    if parse_day_key(target_date) is None:
        from mcp.utils import mcp_error

        return mcp_error(f"target_date must be YYYY-MM-DD, got {target_date!r}", error_code="INVALID_ARG")
    fields: dict[str, Any] = {}
    for name, reader in READERS.items():
        value, status = _wrap(reader)(target_date)
        fields[name] = _field(name, value, status)
    states = {name: f["state"] for name, f in fields.items()}
    # #5501: the eval's fixture capture reads this line — a packet call whose lift_history was not read_failed satisfies
    # the exercise_history / exercise_notes pre-flight members (coach_context.PACKET_LIFT_HISTORY).
    logger.info(
        "[#5501] coach packet lift_history state=%s lifts=%d",
        states["lift_history"],
        len((fields["lift_history"].get("value") or {}).get("lifts") or []),
    )
    out = {
        "target_date": target_date,
        "packet_version": PACKET_VERSION,
        "states": states,
        "not_measured": sorted(n for n, s in states.items() if s != "measured"),
        "fields": fields,
        "how_to_use": (
            "Call this FIRST in a coaching session and quote its numbers — do not re-pull a field whose state is "
            "`measured` unless the owner disputes it. `absent` = read, nothing there (say so); `read_failed` = the "
            "read broke (name the error, never read it as zero). Windows: volume and walking are COMPLETED days before "
            "target_date; nutrition is plan_next_session's protein window; `today` is the ONE day before target_date across "
            "Hevy AND Strava — review it in a night-before debrief, and read it as PARTIAL (a floor) while the day is in progress. "
            "Every date here carries a Pacific `weekday` beside it (#5274) — quote it whenever you name a day of the week; "
            "never derive a weekday from an ISO date or a UTC timestamp yourself. Planning a session is still "
            "plan_next_session (the constraint block + the red team) — this packet is its inputs, not its verdict. `lift_history` "
            "is the pre-flight exercise history + notes for the day's programmed lifts (#5501): call get_exercise_history / "
            "get_exercise_notes only for a lift it does not carry, or one whose read failed. `note_requests` (#5573) lists what "
            "Matthew asked for in his Hevy notes: deliver each `answered_recent` reply as written, answer each `open` one ONCE, "
            "then record it (its own how_to_answer says how). `training_phase` (#5576) is the computed phase: name it, the next "
            "phase and its closest unmet gate with the gate's value (a private threshold stays private) — never a phase of your own. "
            "`open_corrections` (#6149) is what Matthew has ALREADY corrected this coach on: do not repeat any of those errors, "
            "and do not recite a correction back to him unprompted. `deviations_last_session` (#6478) is what he did off script last "
            "session: ask its `question` once, explain its `why` after he answers, record his reason; a deviation is never the "
            "next prescription. `pace` (#6503) is THE pace: quote its `line` and its position against the band; never put a "
            "7- or 14-day rate against the band. When `nutrition_7d.food_log.state` is `data_gap`, say its `line` and nothing "
            "else about food: no adherence, under-reporting or intake conclusion from the days that were logged."
        ),
        "_disclaimer": (
            "For personal health tracking only. Not medical advice. Descriptive of Matthew's own n=1 history. "
            "Consult a qualified healthcare provider before making health decisions based on this data."
        ),
    }
    from coach import coach_context_pilot  # #6158: priorities, recommendations and the one due follow-up — dark until LIVE

    from mcp.config import table as _pilot_table

    pilot = coach_context_pilot.packet_context(_pilot_table, target_date)
    if pilot is not None:
        out["coaching_context"] = pilot
    from mcp.plan_helpers import attach_coach_context  # #5071: the pre-flight call carries the guidance, the charter and the May tracker

    return attach_coach_context(out, target_date, packet=out, with_checkin=True)  # #6484: the Sunday bullet leads the plan card
