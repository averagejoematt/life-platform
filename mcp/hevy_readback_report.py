"""
hevy_readback_report.py — the prescribed-vs-performed readbacks (#412, #3714, #3928).

`training.stall_detector` is the pure core: session points in, verdict out, no I/O. This
is the half that has to go and GET the two things it needs — what was performed (Hevy
`/v1/workouts`) and what was PRESCRIBED for each of those days (the ROUTINE# IR) — and
pair them per session.

It lives in its own module for the reason `mcp/hevy_routine_commit_report.py` does: at the
time of writing `mcp/tools_hevy_routine.py` measures 994 logical lines against the #1665
ratchet's 1,000-line hard ceiling. The ratchet's own instruction is *extract, don't raise
the cap* — so the tool file gains an import and a dispatch row, and the work lands here.

THE ONE RULE THIS FILE ENFORCES BY SHAPE
----------------------------------------
Every session point it builds carries its prescription or explicitly carries None. There
is no path that hands the detector a performed-only series while quietly implying a plan
existed: an unmatched workout, an ambiguous day (two routines pushed, neither a confident
match) and a movement performed off-plan all arrive as `prescribed_* = None`, which is
what makes the detector refuse to call a stall rather than guess (ADR-104).

READ-ONLY. It resolves movement→template through `hevy_template_cache.peek_template_id`,
not `resolve_movement`, because the latter writes a hint promotion back to S3 and a report
must never mutate `config/` to answer a question.
"""

from __future__ import annotations

import logging
from typing import Any

from common.pacific_time import pacific_date_of  # #2798: a Hevy start_time is a UTC instant; its DAY is Pacific
from training import logging_conventions  # #5373: the dated per-hand / total-carried load convention

from mcp.utils import mcp_error

logger = logging.getLogger("hevy_readback_report")

PAGE_SIZE = 10  # Hevy's own /v1/workouts page cap
MAX_PAGES = 5  # ≤50 workouts walked — bounded I/O, never an open-ended crawl
DEFAULT_SESSIONS = 6
MIN_SESSIONS = 3
MAX_SESSIONS = 20


def _template_map_for(ir: Any) -> dict[str, str]:
    """movement_key → Hevy template id for one IR, read-only (see module docstring)."""
    from training.hevy_template_cache import peek_template_id

    out: dict[str, str] = {}
    for ex in getattr(ir, "exercises", []) or []:
        key = getattr(ex, "movement_key", "") or ""
        try:
            tid = peek_template_id(key)
        except Exception as e:  # noqa: BLE001 — an unresolvable movement is a None, not a 500
            logger.warning("template peek failed for %s (non-fatal): %s", key, e)
            tid = None
        if tid:
            out[key] = tid
    return out


def _limits_for(ir: Any) -> dict[str, float | None]:
    """#5052: movement_key -> the charter effort limit for its class (top-set reading), so a
    heavier top set at or under it reads `progressed`, not `deviated`. Fail-soft: an unreadable
    catalog or charter is an empty map (the pre-#5052 three states), never a guessed limit."""
    try:
        from health.adherence_calc import _catalog_entry_for, _load_catalog
        from training import load_progression as lp

        catalog, limits = _load_catalog(), lp.effort_limits()
        keys = [getattr(ex, "movement_key", "") or "" for ex in getattr(ir, "exercises", []) or []]
        return {k: lp.grading_limits(lp.movement_class(_catalog_entry_for(k, catalog)), limits)["limit_rpe"] for k in keys if k}
    except Exception as e:  # noqa: BLE001 — a stall check never fails on the progression read
        logger.warning("progression limits unavailable (non-fatal): %s", e)
        return {}


def _rep_range_for(ir: Any, movement_key: str) -> tuple[int, int] | None:
    """The (bottom, top) rep range one IR prescribed for `movement_key` (#5057), or None."""
    from training.load_ramp import _rep_range_of

    for ex in getattr(ir, "exercises", []) or []:
        if (getattr(ex, "movement_key", "") or "") == movement_key:
            return _rep_range_of(getattr(ex, "sets", None))
    return None


def _prescription_for(workout: dict[str, Any]) -> tuple[Any | None, str | None]:
    """The routine IR that was pushed for this workout, or (None, None).

    Two tiers, mirroring `health.adherence_calc.resolve_routine_for_workout`: the Hevy
    routine id the workout was started from, resolved to the routine committed to it most
    recently BEFORE the workout began (#6441 — Hevy reuses a routine id across cycles and
    the id map's HEVY# row names only the latest, so a June session read September's
    plan; `routine_repo.routine_for_hevy_id_at`, #6422), then the single routine PUSHED
    for that Pacific day (`pushed_only`, #6382: a draft or an archived routine was never
    shown to him). A day with two pushed routines is DELIBERATELY not resolved — "we
    don't know which plan this was" is reported as no prescription, and the detector then
    cannot call a stall on it.
    """
    from training import routine_repo

    try:
        hevy_rid = str(workout.get("routine_id") or "").strip()
        if hevy_rid:
            ir = routine_repo.routine_for_hevy_id_at(hevy_rid, workout.get("start_time"))
            if ir:
                return ir, "hevy_routine_id"
        pac = pacific_date_of(workout.get("start_time"))
        if pac:
            candidates = routine_repo.list_by_date_range(pac, pac, pushed_only=True)
            if len(candidates) == 1:
                return candidates[0], "date_single"
            if len(candidates) > 1:
                return None, "ambiguous"
    except Exception as e:  # noqa: BLE001 — a missing plan is a finding, never an error
        logger.warning("prescription lookup failed (non-fatal): %s", e)
    return None, None


def sets_by_template(workout: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """One performed workout → {Hevy template id: its performed sets}.

    THE ONE PLACE in this feature that reads the Hevy wire key
    (`tests/test_hevy_compiler_isolation.py` — "an API change touches one file"). The
    pure detector takes this mapping, never the raw payload. Both spellings are read:
    the raw `/v1/workouts` item says `exercise_template_id`, the normalized DDB record
    says `template_id`.
    """
    out: dict[str, list[dict[str, Any]]] = {}
    for ex in workout.get("exercises") or []:
        tid = str(ex.get("exercise_template_id") or ex.get("template_id") or "")
        if not tid:
            continue
        out.setdefault(tid, []).extend(ex.get("sets") or [])
    return out


def stall_check(args: dict[str, Any], *, get_workouts: Any = None) -> dict[str, Any]:
    """Prescribed-vs-performed stall check for ONE movement.

    Args: `movement_key` OR `template_id` (required), `sessions` (how many of that
    movement's most recent sessions to read; 3–20, default 6).

    `get_workouts` is a test seam — production passes nothing and the real Hevy client
    is used.
    """
    from training.stall_detector import assess_stall, diff_prescribed_vs_performed, session_point_from_diff, top_working_set

    movement_key = str(args.get("movement_key") or "").strip()
    template_id = str(args.get("template_id") or "").strip()
    if not movement_key and not template_id:
        return mcp_error("stall_check requires movement_key or template_id", error_code="MISSING_ARG")

    try:
        wanted = int(args.get("sessions") or DEFAULT_SESSIONS)
    except (TypeError, ValueError):
        wanted = DEFAULT_SESSIONS
    wanted = max(MIN_SESSIONS, min(wanted, MAX_SESSIONS))

    if not template_id:
        from training.hevy_template_cache import peek_template_id

        template_id = peek_template_id(movement_key) or ""
    if not template_id:
        return mcp_error(
            f"movement_key={movement_key!r} does not resolve to a Hevy template id — pass template_id explicitly.",
            error_code="UNRESOLVED_MOVEMENT",
        )

    if get_workouts is None:
        from training import hevy_write_client as wc

        get_workouts = wc.get_workouts

    points: list[Any] = []
    provenance: list[dict[str, Any]] = []
    rep_range: tuple[int, int] | None = None  # #5057: the latest prescription's range sizes a step_due
    for page in range(1, MAX_PAGES + 1):
        workouts = (get_workouts(page=page, page_size=PAGE_SIZE) or {}).get("workouts") or []
        if not workouts:
            break
        for w in workouts:
            grouped = sets_by_template(w)
            performed_sets = grouped.get(template_id) or []
            if not performed_sets:
                continue
            when = pacific_date_of(w.get("start_time")) or str(w.get("start_time") or "")[:10]
            ir, method = _prescription_for(w)
            row: dict[str, Any] = {}
            if ir is not None:
                diff = diff_prescribed_vs_performed(ir, grouped, _template_map_for(ir), limit_for=_limits_for(ir))
                for key, candidate in diff.items():
                    if str(candidate.get("template_id") or "") == template_id:
                        row = candidate
                        movement_key = movement_key or key
                        rep_range = rep_range or _rep_range_for(ir, key)
                        break
            if not row:
                # No plan on file for this session (unmatched, ambiguous, or the movement
                # was performed off-plan). Say so by carrying None — never by omitting it.
                top = top_working_set(performed_sets)
                row = {
                    "performed_load_kg": top["weight_kg"],
                    "performed_reps": top["reps"],
                    "performed_rpe": top["rpe"],
                    "prescribed_load_kg": None,
                    "prescribed_reps": None,
                    "match": "unreadable",
                }
            # #5373: a stall is read across sessions, so every load is put in the movement's CURRENT unit — a two-dumbbell
            # carry logged as the TOTAL before 2026-10-27 is halved to the per-hand number logged now (a drop 140 -> 70 is no
            # drop). `when` is the session's Pacific date; the prescription and the performance of one session share a unit.
            title = next(
                (
                    e.get("title") or e.get("name") or ""
                    for e in w.get("exercises") or []
                    if str(e.get("exercise_template_id") or e.get("template_id") or "") == template_id
                ),
                "",
            )
            scale = logging_conventions.current_unit_scale(title, template_id, performed_sets, day=when)
            if scale != 1.0:
                row = {
                    **row,
                    **{k: row[k] * scale for k in ("performed_load_kg", "prescribed_load_kg") if isinstance(row.get(k), (int, float))},
                }
            points.append(session_point_from_diff(when, row))
            provenance.append(
                {"date": when, "prescription": method or "none", "routine_id": getattr(ir, "routine_id", None), "match": row.get("match")}
            )
            if len(points) >= wanted:
                break
        if len(points) >= wanted:
            break

    points.reverse()  # the detector reads OLDEST first
    provenance.reverse()
    verdict = assess_stall(points, movement_key=movement_key or f"tmpl:{template_id}", rep_range=rep_range)
    return {
        "status": "ok",
        "movement_key": movement_key or None,
        "template_id": template_id,
        "sessions_examined": len(points),
        "sessions_requested": wanted,
        "prescription_provenance": provenance,
        "stall": verdict,
        # #5057: the prescription's own failure to progress, with the step the next draft carries
        "step_due": verdict.get("step") if verdict.get("verdict") == "step_due" else None,
    }


def action_adherence(args: dict[str, Any]) -> dict[str, Any]:
    """`manage_hevy_routine action=adherence` — one session, programmed vs performed."""
    routine_id = args.get("routine_id")
    if not routine_id:
        return mcp_error("adherence requires routine_id", error_code="MISSING_ARG")
    from health.adherence_calc import calculate_adherence, find_workout_for_routine
    from training import hevy_write_client as wc
    from training.routine_repo import get_current

    ir = get_current(routine_id)
    if not ir:
        return mcp_error(f"routine_id={routine_id} not found", error_code="NOT_FOUND")
    workouts = wc.get_workouts(page=1, page_size=10).get("workouts") or []
    # #4177: the SAME matcher ingestion uses (hevy_routine_id -> Pacific date -> overlap),
    # asked in reverse. The private date-only matcher this replaced picked the first
    # workout whose Pacific day equalled `ir.target_date` — so the 09-25-dated Lower-heavy,
    # done early on 09-24, was graded against Friday's Upper session (0/12 sets).
    performed, match_method = find_workout_for_routine(ir, workouts)
    if performed is None:
        # A named absence (ADR-104): no recent workout resolves to THIS routine. Never
        # grade a different routine's session because it shares the date.
        return {
            "status": "no_workout_for_routine",
            "routine_id": routine_id,
            "target_date": ir.target_date,
            "hevy_routine_id": ir.hevy_routine_id or None,
            "workouts_searched": len(workouts),
        }
    return {
        "status": "ok",
        "routine_id": routine_id,
        "match_method": match_method,
        "workout_id": performed.get("id"),
        "workout_pacific_date": pacific_date_of(performed.get("start_time")),
        "target_date": ir.target_date,
        "adherence": calculate_adherence(ir, performed),
    }
