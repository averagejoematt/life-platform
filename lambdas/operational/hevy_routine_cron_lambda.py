"""
hevy_routine_cron_lambda.py — Phase 3 scheduled routine generator (ADR-066).

Reads SSM gates: no-ops when paused, when cron_enabled=false, or when
budget tier ≥ 3. Otherwise generates a routine for the target date, persists
the IR, compiles via hevy_compiler, and pushes through hevy_write_client.

Default schedule: Sunday 06:30 PT (cron 30 13 * * SUN — UTC fixed). The
EventBridge rule ships disabled; operator flips it on after ~3 weeks of
Phase 1 chat-path usage justifies it.

Failures:
  HevyRetryable  → raise (Lambda async retry → DLQ → operator inspects)
  HevyConflict   → do NOT retry (re-read would see same mismatch); emit
                   metric, log, return success-with-warning so DLQ doesn't
                   poison-pill on a routine-edit-in-app conflict.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

import boto3
from common.pacific_time import pacific_today, shift_day_key  # #2798: routine target_date is a Pacific-day WRITE KEY

if TYPE_CHECKING:  # #1656: the annotation-only import (runtime import stays inside the function)
    from training.routine_generator import GeneratorInputs

try:
    from common.platform_logger import get_logger

    logger = get_logger("hevy-routine-cron")
except ImportError:
    logger = logging.getLogger("hevy-routine-cron")
    logger.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-west-2")
PAUSE_PARAM = os.environ.get("PAUSE_MODE_PARAM", "/life-platform/pause-mode")
BUDGET_TIER_PARAM = os.environ.get("BUDGET_TIER_PARAM", "/life-platform/budget-tier")
CRON_ENABLED_PARAM = os.environ.get("HEVY_CRON_ENABLED_PARAM", "/life-platform/hevy/cron_enabled")
ADD_LOAD_PARAM = os.environ.get("HEVY_ADD_LOAD_PARAM", "/life-platform/hevy/autoreg_add_load_enabled")

_ssm = boto3.client("ssm", region_name=REGION)
_cw = boto3.client("cloudwatch", region_name=REGION)


def _ssm_get(name: str, default: str = "") -> str:
    try:
        resp = _ssm.get_parameter(Name=name)
        return (resp.get("Parameter", {}).get("Value") or "").strip()
    except _ssm.exceptions.ParameterNotFound:
        return default
    except Exception as e:
        logger.warning(f"SSM read failed for {name}: {e}")
        return default


def _emit_metric(metric_name: str, value: float = 1.0, unit: str = "Count") -> None:
    try:
        _cw.put_metric_data(
            Namespace="LifePlatform/HevyRoutine",
            MetricData=[{"MetricName": metric_name, "Value": value, "Unit": unit}],
        )
    except Exception as e:
        logger.warning(f"metric emit failed for {metric_name}: {e}")


def _target_date_for_event(event: dict[str, Any]) -> str:
    if event.get("target_date"):
        return event["target_date"]
    # #2798 — THE PAIR. `target_date` is a WRITE KEY: `training.routine_repo` derives
    # `routine_id` from (target_date, archetype, variant) (#3115) and indexes the routine
    # at `DATE#{target_date}#ROUTINE#…`. The other author of that same key is
    # `mcp.tools_hevy_routine`, used interactively in PT evenings — so a UTC day here and
    # a UTC day there agreed only by accident of this cron's 06:30-PT slot. Both sides move
    # to Pacific in one change; converting either alone authors a different routine row.
    return pacific_today()


def _gates(event: dict[str, Any]) -> dict[str, str | bool | int]:
    pause = _ssm_get(PAUSE_PARAM, "active").lower()
    cron_enabled = _ssm_get(CRON_ENABLED_PARAM, "false").lower() in ("1", "true", "yes")
    budget_tier_raw = _ssm_get(BUDGET_TIER_PARAM, "0")
    try:
        budget_tier = int(budget_tier_raw)
    except ValueError:
        budget_tier = 0
    add_load_enabled = _ssm_get(ADD_LOAD_PARAM, "false").lower() in ("1", "true", "yes")
    force = bool(event.get("force"))
    return {
        "pause": pause,
        "cron_enabled": cron_enabled,
        "budget_tier": budget_tier,
        "add_load_enabled": add_load_enabled,
        "force": force,
    }


def _read_partition(source: str, start: str, end: str) -> list[dict[str, Any]]:
    """Every row of `source` in [start, end] — the bundled twin of `mcp.core.query_source`'s derived
    read: the phase decision from the taxonomy, full pagination, superseded (tombstoned) rows out."""
    from boto3.dynamodb.conditions import Key
    from common.strava_read_seam import strava_read_seam  # #4419: multi-device strava duplicates removed at the read
    from experiment.phase_filter import source_reads_cross_phase, with_phase_filter
    from training import exercise_history

    pk = f"USER#{exercise_history.USER_ID}#SOURCE#{source}"
    kwargs: dict[str, Any] = with_phase_filter(
        {"KeyConditionExpression": Key("pk").eq(pk) & Key("sk").between(f"DATE#{start}", f"DATE#{end}~")},
        include_pilot=source_reads_cross_phase(source),
    )
    rows: list[dict[str, Any]] = []
    while True:
        resp = exercise_history._table().query(**kwargs)
        rows.extend(i for i in resp.get("Items", []) if not i.get("tombstone"))
        if not resp.get("LastEvaluatedKey"):
            return strava_read_seam(source, rows)
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def _read_corrections(start: str, end: str) -> list[dict[str, Any]] | None:
    """The owner's WALK_CORRECTION# rows in [start, end] (#5669), the bundled twin of
    `mcp.shared_quantities._read_corrections`; a raise is None (unreadable — the corrected day keeps its gap)."""
    from training import exercise_history, walking_volume

    try:
        return walking_volume.query_corrections(exercise_history._table(), start, end)
    except Exception as e:  # noqa: BLE001 — unreadable is reported by the block, never raised past it
        logger.warning(f"recent-aerobic correction read failed: {e}")
        return None


def _z2_minutes_7d(target_date: str, read=None) -> float | None:
    """#4410: the generator's aerobic minutes from the ONE recent-aerobic quantity
    (`training.recent_aerobic`, the block `mcp.shared_quantities.recent_aerobic_layer` builds) —
    never a hard-coded 0. A source that cannot be read reaches the block as None, and the
    minutes come back None (UNKNOWN, ADR-104): no "walk more" note on an unread week."""
    from training import recent_aerobic, walking_volume

    w = recent_aerobic.window(target_date)

    def _safe(source: str) -> list[dict[str, Any]] | None:
        try:
            return (read or _read_partition)(source, w["start"], w["end"])
        except Exception as e:  # noqa: BLE001 — unreadable is unknown, never zero hours
            logger.warning(f"recent-aerobic read failed for {source}: {e}")
            return None

    def _safe_apple() -> list[dict[str, Any]] | None:
        # #5369: the watch backstop — one UTC day past the window (a workout is keyed by its UTC start day)
        try:
            return (read or _read_partition)("apple_health", w["start"], shift_day_key(w["end"], 1))
        except Exception as e:  # noqa: BLE001 — unreadable is a floor, never zero hours
            logger.warning(f"recent-aerobic read failed for apple_health: {e}")
            return None

    def _signals() -> dict[str, list[dict[str, Any]] | None]:
        # #5669: WHOOP one UTC day past the window (its rows are keyed by the UTC day of the start)
        out: dict[str, list[dict[str, Any]] | None] = {}
        for source, past in walking_volume.COMPLETENESS_READ_PAST_END_DAYS.items():
            try:
                out[source] = (read or _read_partition)(source, w["start"], shift_day_key(w["end"], past))
            except Exception as e:  # noqa: BLE001 — the check says it could not read the source
                logger.warning(f"recent-aerobic signal read failed for {source}: {e}")
                out[source] = None
        out[walking_volume.CORRECTION_INPUT] = _read_corrections(w["start"], w["end"])  # #5669: the owner's corrections
        return out

    block = recent_aerobic.build(
        target_date=target_date,
        today=pacific_today(),
        strava_items=_safe("strava"),
        hevy_workouts=_safe("hevy"),
        apple_items=_safe_apple(),
        completeness_inputs=_signals(),  # #5669: the walk-signal check
    )
    return recent_aerobic.aerobic_minutes_7d(block)


def _gather_inputs(target_date: str, add_load_enabled: bool) -> "GeneratorInputs":
    """The generator's inputs through THE shared reader (`training.generator_inputs`, #6461) — the same construction every
    MCP writer uses. The aerobic minutes are READ (#4410) — a placeholder 0 there wrote "walk more" into the note after 9 h of
    walking + cycling."""
    from training import generator_inputs

    return generator_inputs.build(
        target_date, _live_inputs(target_date), z2_minutes_7d=_z2_minutes_7d(target_date), add_load_enabled=add_load_enabled
    )


def _live_inputs(target_date: str, read=None) -> dict[str, Any]:
    """The real recovery tier, sleep, ACWR flag, 7-day hard sets per muscle, days since the last workout, red-band mornings,
    medical stop line, steps, recorded aerobic and weigh-ins — ONLY when the exercise library is approved (`selection_engine.mode`),
    through the ONE reader (`training.generator_inputs.gather`, #6461: moved from here so the chat and the nightly pre-draft
    read the same). Each read is fail-soft and labelled on the reading's `.record`; an unread value keeps the default."""
    from training import generator_inputs

    return generator_inputs.gather(target_date, read or _read_partition)


def lambda_handler(event, context):
    try:
        gates = _gates(event or {})
        logger.info(f"gates={gates}")

        if gates["pause"] == "paused" and not gates["force"]:
            _emit_metric("CronNoOpPaused")
            return {"status": "noop", "reason": "pause-mode=paused"}
        if not gates["cron_enabled"] and not gates["force"]:
            _emit_metric("CronNoOpDisabled")
            return {"status": "noop", "reason": "cron_enabled=false"}
        if gates["budget_tier"] >= 3 and not gates["force"]:
            _emit_metric("CronNoOpBudgetTier3")
            return {"status": "noop", "reason": "budget_tier>=3"}

        target_date = _target_date_for_event(event or {})
        inputs = _gather_inputs(target_date, gates["add_load_enabled"])

        from training import hevy_write_client as wc, routine_identity as ident, routine_repo as repo, session_block
        from training.hevy_compiler import to_create_body
        from training.hevy_template_cache import resolve_movement
        from training.routine_generator import emit_branch_model, generate_routines
        from training.routine_title import build_title_context, format_why_note

        routines = generate_routines(inputs)
        # #417 (TR-04): fold the generated variants (ideal + floor + optional
        # re-entry) into ONE primary routine carrying first-class branches. We
        # push the branch model — a single routine whose morning selection is a
        # branch choice — instead of the legacy "push only ideal, drop floor".
        primary = emit_branch_model(routines)
        logger.info(
            f"generated {len(routines)} variant(s) for {target_date}: "
            f"{[r.variant for r in routines]}; "
            f"branch model primary={getattr(primary, 'routine_id', None)} "
            f"branches={[b.label for b in (getattr(primary, 'branches', []) or [])]}"
        )

        summary: list[dict[str, Any]] = []
        pushed_one = False
        for ir in routines:
            # #3115: a re-run for the same target_date now lands on the same
            # routine_id, so persist as the next VERSION of it (carrying the Hevy
            # link forward) rather than raising RoutineConflict or forking a routine.
            repo.draft_versioned(ir)
            # Push only the primary (branch-carrying) routine. Siblings are
            # persisted above for the record but folded into the primary's
            # branch menu — they are not pushed as separate routines anymore.
            if primary is None or ir.routine_id != primary.routine_id or pushed_one or not ir.exercises:
                summary.append({"routine_id": ir.routine_id, "variant": ir.variant, "pushed": False})
                continue
            try:
                title_ctx = build_title_context(ir)
                why = session_block.why_note_for(ir, format_why_note(ir))  # #5428: no second session line over the block
                from training.live_balance import template_resolver  # #5861 FIX3: the KB template setting (approved only)

                body = to_create_body(ir, template_resolver(resolve_movement), title_context=title_ctx, why_note=why)
                resp = wc.create_routine(body)
                ident.confirm_link(ir.routine_id, resp, body)  # #6371: never adopt ANOTHER routine's Hevy routine by title
                from training.hevy_compiler import from_hevy_response

                parsed = from_hevy_response(resp)
                ir.hevy_routine_id = parsed["hevy_routine_id"]
                ir.hevy_updated_at = parsed["updated_at"]
                # #3115: routine_id is deterministic, so a cron re-run for the same day reaches this with the mapping
                # ALREADY present — the id map now says "unchanged" for that (#6381) instead of raising, and a real
                # failure rides in the summary row instead of a swallowed exception.
                map_lines = ident.record_commit(ir, "active")
                pushed_one = True
                _emit_metric("RoutinePushed")
                summary.append(
                    {
                        "routine_id": ir.routine_id,
                        "variant": ir.variant,
                        "pushed": True,
                        "hevy_routine_id": ir.hevy_routine_id,
                        "branches": [b.label for b in (ir.branches or [])],
                        **({"id_map": map_lines} if map_lines else {}),
                    }
                )
            except wc.HevyOrphanCreated as e:
                logger.warning(
                    f"HevyOrphanCreated on push for {ir.routine_id}: " f"Hevy returned {e.status} but created {e.hevy_routine_id}. Linking."
                )
                ir.hevy_routine_id = e.hevy_routine_id
                ir.hevy_updated_at = e.hevy_updated_at
                map_lines = ident.record_commit(ir, "active")
                _emit_metric("RoutineOrphanRecovered")
                summary.append(
                    {
                        "routine_id": ir.routine_id,
                        "variant": ir.variant,
                        "pushed": True,
                        "hevy_routine_id": ir.hevy_routine_id,
                        "warning": f"orphan-recovered (status={e.status})",
                        **({"id_map": map_lines} if map_lines else {}),
                    }
                )
                pushed_one = True
            except ident.HevyRoutineTaken as e:
                logger.warning(f"HevyRoutineTaken on push for {ir.routine_id}: {e}")
                _emit_metric("RoutineTitleTaken")
                summary.append({"routine_id": ir.routine_id, "variant": ir.variant, "pushed": False, "error": "hevy_routine_taken"})
            except wc.HevyConflict as e:
                logger.warning(f"HevyConflict on push for {ir.routine_id}: {e}")
                _emit_metric("RoutineConflict")
                summary.append({"routine_id": ir.routine_id, "variant": ir.variant, "pushed": False, "error": "conflict"})
            except wc.HevyRetryable:
                _emit_metric("RoutineRetryable")
                raise

        return {"status": "ok", "target_date": target_date, "gates": gates, "routines": summary}
    except Exception:
        # Let HevyRetryable + boto3 transient errors propagate to Lambda async
        # retry → DLQ. Log + re-raise rather than swallow.
        logger.exception("hevy-routine-cron failed; raising to DLQ")
        raise
