"""nightly_predraft.py — tomorrow's session, drafted and red-teamed before the evening chat (#4084).

WHY THIS EXISTS
  Across eight coaching chats (2026-09-14 → 09-22) the evening turn spent most of its length
  BUILDING tomorrow's session — stage 1, a draft, stage 2 — and the wrong calls clustered in
  that build. The owner's ask: have the draft already made and red-teamed by ~19:00 PT, so the
  chat REVIEWS a draft instead of building one.

WHAT A RUN DOES — nothing a chat turn could not already do, in the same order
  0. `sweep_expired` (#4732): ARCHIVE — never delete — the pre-draft's own uncommitted drafts whose
     day has passed, or whose day already has a committed routine of the same archetype. The owner
     usually commits his own routine in chat, so without this every night left a pair behind.
     Routines the pre-draft did not author are left alone EXCEPT by the one owner-ruled rule
     (2026-10-11): a live-cycle draft the pre-draft did not author (chat-built, or an unmarked cron
     draft), never pushed to Hevy, whose day has passed and which nobody has touched for
     `STALE_DRAFT_DAYS` (14 = `routine_repo.ORPHAN_DRAFT_DAYS`) days is archived the same way (reason `stale_untouched`).
     #5795: and a pre-draft whose stamped `sequence_index` the sequence has since CREDITED (reason `sequence_done` —
     the session it drafted was performed after it was drafted: 2026-11-11, run 03:00:07Z, session over 03:01:30Z).
     That reason alone reaches past `today`, up to the run's target, because the stale draft IS tomorrow's.
     Fail-soft and reported as `sweep`.
  1. `scheduled_session(tomorrow)` — THE seam (below). No lifting session → the first-class
     `no_session` outcome, never a guessed one. Archetype-agnostic (full / upper / lower).
  2. Idempotency + ownership: a routine already on file for tomorrow decides the run —
     our own red-teamed pre-draft → `exists` (no-op); our own un-red-teamed pre-draft (a run
     that died mid-way) → resume at stage 2; ANY other routine (the owner drafted, or it is
     already committed / linked to Hevy) → `skipped_owner_routine`. The pre-draft never
     versions over a routine it did not author.
  3. `manage_hevy_routine draft` (`_action_draft`, called directly — never the dispatcher,
     so no action string can route this module to `commit`). Its freshness gate is honoured:
     a refusal is the outcome `blocked_stale_inputs`, never an override.
  4. Stamp `inputs_snapshot[MARKER]` on every routine the draft persisted — the ideal as
     `primary`, its floor / re-entry siblings as `sibling` (one version bump each) — BEFORE stage 2,
     because stage 2's commit binding (#4066) binds the version it writes — a stamp after it
     would un-bind the verdict.
  3b. #5080 THE SWITCH + SHADOW (`mcp/predraft_shadow.py`): SSM `/life-platform/training-plan-source` (`v04 | charter`,
     60-s cache, FAIL-SAFE to `charter` when absent or unreadable) picks which plan step 3 persists — the charter draft,
     or the FROZEN v0.4 plan (`program_v04.build_session`) through `draft_custom`'s action function. Only one is ever
     persisted; a v04 draft lands on the CHARTER's lifting days and never applies v0.4's calendar deload (#5070). For the
     first `SHADOW_NIGHTS` nights the other is built too and an owner-only diff row is written
     (`SHADOW#<date>`); fail-soft, never the outcome. Revert: `predraft_shadow.REVERT_COMMAND`.
  5. `plan_next_session(routine_id=…)` — stage 2, the four critics. Their model calls are
     gated by `budget_guard` feature `plan_critics` INSIDE stage 2 (`tools_plan._model_allowed`):
     at a paused tier the deterministic layer still runs and the record says the model did
     not. The outcome carries `model_ran` so the chat never reads a paused run as red-teamed.
  6. #6459 `_commit_check`: every refusal `commit` runs, in dry mode, on the routine stage 2 left (`predraft_commit_check`) —
     `committable_unchanged` with its reasons, stamped on the marker (the audit row: `inputs_snapshot` sits outside the
     red-team binding's content hash, so the verdict stays bound), carried in NIGHTLY_PREDRAFT_SUMMARY and emitted as
     `PredraftNotCommittable` (alarm `predraft-not-committable`). An `exists` night judges the waiting draft again, unstamped.

WHAT A RUN NEVER DOES
  Commit. Nothing here reaches `_action_commit`, `hevy_write_client.create_routine` or
  `update_routine`; `tests/test_nightly_predraft_4084.py` pins that on the source (AST) and
  on a full run with the Hevy write client booby-trapped. Committing stays the owner's act in
  chat, after he has read the verdicts.

THE SEAM (#4110 coordination)
  `scheduled_session` is the ONE place this module learns what tomorrow's session is. Today it
  is the exact function stage 1 uses to put `constraint_block.session` on the block —
  `plan_engine._scheduled_session` over `program_structure`'s block calendar. #4110 (sessions
  follow a SEQUENCE: the next undone session is served on whatever day he trains) re-points
  THIS function, one line, and nothing else here changes. The draft itself is built by the
  generator, which reads the same calendar through its own seam — #4110 moves both.

SCHEDULE AND DEAD-MAN (the registry — `JOB` below is the one declaration)
  An EventBridge Scheduler schedule at 19:00 Pacific wall clock (config/schedules.json, the
  platform_timezone — #4284, ADR-165) on the `life-platform-mcp-warmer` Lambda with the constant
  input `{"job": "nightly_predraft"}` (cdk/stacks/mcp_stack.py): 02:00Z under PDT, 03:00Z under
  PST; "tomorrow" is always the next PT day.
  Every run that reaches an HONEST terminal outcome (drafted, exists, no_session, skipped,
  blocked) emits `LifePlatform/HevyRoutine::PredraftOutcome{Job=nightly_predraft}` = 1 via EMF
  (stdout — no IAM). A run that FAILS emits the same series at 0 with `Outcome: failed` (#4568);
  a rule that stops firing (or a run killed before its last line) emits nothing. The alarm
  `nightly-predraft-missing` is `Sum < 1` over 24 consecutive hourly buckets with missing =
  BREACHING, so it goes red at the close of the 02:00–03:00Z bucket in BOTH cases — and the
  bucket's SampleCount tells them apart: 1 (Sum 0) is a run that crashed, 0 is a run that never
  happened. Before #4568 a crash emitted nothing and the two read the same.
  #6334: every start claims its target date first (`mcp/predraft_claim.py`) — a redelivery of the same start exits
  `duplicate` (no legs, NO datapoint: the holder emits it); a different start (the Hevy ingest trigger at the same
  :00) waits for the holder, then runs.

THE READ SIDE
  `predraft_for(target_date)` is what `plan_next_session` stage 1 attaches as `predraft`, so
  the evening chat's first call shows the waiting draft and its verdicts before anything else.
  Writer (`_mark_draft`) and reader share `MARKER`; the round trip through the real routine IR
  serializer is the contract test. #5795: a draft whose stamped slot is already credited reads
  `stale_sequence_done`, never `ready`.

THE INGEST TRIGGER (#5795, `mcp/predraft_ingest.py`)
  The Hevy poller (`ingestion/predraft_trigger.py`, behind `PREDRAFT_ON_INGEST`, default off) invokes the
  warmer with `{"job": "nightly_predraft", "trigger": "hevy_ingest", ...}`; that run is gated on the
  sequence crediting the ingested workout and emits NO dead-man datapoint — the 19:00 PT run is the one
  `nightly-predraft-missing` watches.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from training.routine_repo import ORPHAN_DRAFT_DAYS
from training.routine_variants import GENERATOR_VARIANTS  # #6476: the generator variants, named once beside the family rule

from mcp.plan_helpers import coach_context_brief  # #5071
from mcp.predraft_summary import summary_line  # #5199

logger = logging.getLogger("nightly_predraft")

MARKER = "nightly_predraft"
"""The inputs_snapshot key the writer stamps and `predraft_for` reads — one literal, both sides."""
PRIMARY = "primary"
SIBLING = "sibling"

ENGINE_VERSION = "1.0.0"

METRIC_NAMESPACE = "LifePlatform/HevyRoutine"
"""A module-level binding (not only a JOB key) so `deploy/emf_namespace_discovery.py` resolves the EMF
producer — the namespace's ledger row (`deploy/emf_namespace_ledger.py`) names this job."""

JOB: dict[str, Any] = {
    "name": "nightly_predraft",
    # the rule's constant input — mcp.handler dispatches on event["job"] == JOB["event"]["job"]
    "event": {"job": "nightly_predraft"},
    # Pacific wall clock (config/schedules.json platform_timezone, ADR-165): 19:00 PT all year
    "schedule_pt": "cron(0 19 * * ? *)",
    "function": "life-platform-mcp-warmer",
    "target_offset_days": 1,
    "metric_namespace": METRIC_NAMESPACE,
    "metric_name": "PredraftOutcome",
    "metric_dimension": {"Job": "nightly_predraft"},
    "deadman_alarm": "nightly-predraft-missing",
    # 24 consecutive empty hourly buckets: red at the close of the 02:00-03:00Z bucket the
    # run should have landed in — i.e. "no pre-draft by 03:00Z" (the issue's box).
    "deadman_period_s": 3600,
    "deadman_periods": 24,
}

# Terminal outcomes. Each is an HONEST answer, so each emits the dead-man datapoint.
DRAFTED = "drafted"
EXISTS = "exists"
NO_SESSION = "no_session"
SKIPPED_OWNER_ROUTINE = "skipped_owner_routine"
BLOCKED_STALE_INPUTS = "blocked_stale_inputs"
HONEST_OUTCOMES = (DRAFTED, EXISTS, NO_SESSION, SKIPPED_OWNER_ROUTINE, BLOCKED_STALE_INPUTS)
FAILED = "failed"  # NOT honest-terminal: emits PredraftOutcome = 0, so the dead-man (Sum < 1) still fires
SWEEP_LOOKBACK_DAYS = 120
"""#4732: how far back the expired-draft sweep looks (the orphan census's own lookback), floored at the genesis."""
SWEEP_LIMIT = 500
STALE_DRAFT_DAYS = ORPHAN_DRAFT_DAYS
"""#4732 owner ruling 2026-10-11: a non-pre-draft draft untouched this many days is auto-archived. Not a
local number: `routine_repo.ORPHAN_DRAFT_DAYS`, the same one the qa-smoke orphan-draft leg warns at."""
STALE_REASON = "stale_untouched"
SEQUENCE_DONE = "sequence_done"
"""#5795: the sweep reason for a pre-draft whose stamped `sequence_index` the sequence has credited since."""
INGEST_TRIGGER = "hevy_ingest"
"""#5795: `event["trigger"]` on the Hevy poller's invoke (`ingestion/predraft_trigger.TRIGGER` — pinned equal by test)."""
AUTO_ARCHIVE_KEY = "auto_archived"
"""Where a non-pre-draft archive is stamped — NEVER `MARKER`, which would make the row read as ours."""
"""#4732: the index Query page the sweep reads — the same bound `routine_repo.stale_draft_census` uses."""


# ── THE seam ────────────────────────────────────────────────────────────────────────────
def _block_record(target_date: str) -> list[dict[str, Any]] | None:
    """Stage 1's completed-session record since the block start (`plan_hevy_windows._block_workouts`).
    A read that RAISES is None — the session then says `sequence_unreadable` by name."""
    from mcp.plan_hevy_windows import _block_workouts

    try:
        return _block_workouts(target_date)
    except Exception as e:  # noqa: BLE001 — named on the session as sequence_unreadable, never a silent session 1
        logger.warning(f"nightly predraft: the Hevy record since the block start was not read ({type(e).__name__}: {e})")
        return None


def _session_from(
    target_date: str, block_workouts: list[dict[str, Any]] | None, deload_records: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    from training import plan_engine

    from mcp.plan_helpers import _catalog_and_ceiling

    catalog, ceiling = _catalog_and_ceiling()
    return plan_engine._scheduled_session(target_date, catalog, ceiling, block_workouts, deload_records)


def scheduled_session(target_date: str, deload_records: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The session the program serves on `target_date` — the SAME function stage 1 uses (#4064).

    #4110 / #4147 (PR #4120 — v0.4 Upper/Lower, ORDER-BASED: the next undone session in the
    sequence is served on whatever day he trains): the session picker is handed the same
    completed-session record stage 1 passes (`plan_hevy_windows._block_workouts`, re-exported as
    `tools_plan._block_workouts`). A read that RAISES hands it None, so the session says
    `sequence_unreadable` by name and carries no prescription — the first-class `no_session`
    outcome, never a silent session 1. Nothing here assumes a weekday grid or an archetype: a
    session is draftable iff it carries a `prescription` (`is_lifting_session`), whatever its
    archetype (`upper`, `lower`; `full` for v0.3 history).
    """
    from training import deload_word

    # #5070: the owner's recorded deload word rides the served session; the recommendation (signals) is stage 1's
    records = deload_records if deload_records is not None else deload_word.load_records_failsoft()
    return _session_from(target_date, _block_record(target_date), records)


def is_lifting_session(session: dict[str, Any] | None) -> bool:
    """A draftable session is one the program prescribes lifts for — nothing else is guessed."""
    return bool((session or {}).get("prescription"))


# ── registry reads ──────────────────────────────────────────────────────────────────────
def _routines_for(target_date: str) -> list[Any]:
    from training.routine_repo import list_by_date_range

    return list_by_date_range(target_date, target_date)


def _is_ours(ir: Any) -> bool:
    return bool((getattr(ir, "inputs_snapshot", None) or {}).get(MARKER))


def _is_primary(ir: Any) -> bool:
    """The routine the pre-draft red-teams — never one of the draft's floor / re-entry siblings."""
    return ((getattr(ir, "inputs_snapshot", None) or {}).get(MARKER) or {}).get("role") == PRIMARY


def _critics(ir: Any) -> dict[str, Any]:
    return (getattr(ir, "inputs_snapshot", None) or {}).get("critics") or {}


def _red_teamed(ir: Any) -> bool:
    rec = _critics(ir)
    return bool(rec.get("verdicts") is not None and rec.get("binding"))


def _is_owner_routine(ir: Any) -> bool:
    """Any live routine the pre-draft did not author — including a committed one."""
    if getattr(ir, "status", None) == "archived":
        return False
    return not _is_ours(ir) or bool(getattr(ir, "hevy_routine_id", None)) or getattr(ir, "status", None) == "active"


def _stale_siblings(existing: list[Any]) -> list[Any]:
    """#6476: the leftovers of an archived draft — never the owner's. A routine is one when it is an unmarked, unpushed
    `draft` of a generator family (same date + archetype) whose OTHER member is archived: archiving the ideal used to
    leave its floor sibling live, and on 2026-11-29 that sibling alone made the run skip 11-30 as `skipped_owner_routine`.
    A `draft_custom` routine is never in a family, and a committed or pushed one is never a draft — both stay his."""
    from training.routine_variants import family_of

    archived = {r.routine_id for r in existing if getattr(r, "status", None) == "archived"}
    return [
        r
        for r in existing
        if getattr(r, "status", None) == "draft"
        and not _is_ours(r)
        and not getattr(r, "hevy_routine_id", None)
        and (family_of(r) - {r.routine_id}) & archived
    ]


def _routine_role(ir: Any) -> tuple[str, str | None]:
    """(archetype, session_role or None) of a routine. The role is the generator's calendar stamp or
    the pre-draft marker's; a chat-authored routine carries only its archetype."""
    snap = getattr(ir, "inputs_snapshot", None) or {}
    role = (snap.get("calendar") or {}).get("session_role") or (snap.get(MARKER) or {}).get("session_role")
    return str(getattr(ir, "archetype", "") or "").lower(), role


def _performed_hevy_ids(block_workouts: list[dict[str, Any]] | None) -> set[str]:
    """Hevy routine ids of the loaded sessions already performed since the block start."""
    from training import training_streaks

    return {
        str(w.get("hevy_routine_id"))
        for w in block_workouts or []
        if w.get("hevy_routine_id") and not w.get("tombstone") and training_streaks.is_loaded_session(w)
    }


def _blocks_served_session(ir: Any, session: dict[str, Any], performed: set[str] | frozenset[str]) -> bool:
    """#4110/#4147: an owner routine blocks the pre-draft only when it IS the session the sequence
    now serves — the same role (or, for a chat-authored routine with no role stamp, the same
    archetype) — AND it has not been performed. The date alone decides nothing: under an ORDER a
    routine stamped for tomorrow can be done today (the committed Lower-heavy stamped 09-25,
    performed 09-24), and tomorrow's served session is then a different one. A superseded v0.3
    `full` draft is never the served v0.4 session."""
    if not _is_owner_routine(ir):
        return False
    hid = str(getattr(ir, "hevy_routine_id", None) or "")
    if hid and hid in performed:
        return False
    archetype, role = _routine_role(ir)
    if role:
        return role == session.get("session_role")
    return bool(archetype) and archetype == str(session.get("archetype") or "").lower()


# ── write side ──────────────────────────────────────────────────────────────────────────
def _draft_partitions(target_date: str, session: dict[str, Any]) -> set[str]:
    """The routine ids a draft of `session` on `target_date` lands on. Ids are SEMANTIC since #3115
    — `sha256(target_date, archetype, variant)` — so a draft does not mint a routine: it becomes the
    next VERSION of whatever already sits on that partition (`routine_repo.draft_versioned`)."""
    from training.routine_generator import _new_routine_id

    archetype = str(session.get("archetype") or "").lower()
    return {_new_routine_id(target_date, archetype, variant) for variant in GENERATOR_VARIANTS}


def _mark_draft(
    target_date: str,
    primary_id: str,
    session: dict[str, Any],
    run_at: str,
    before: dict[str, int] | None = None,
    owner_ids: frozenset[str] = frozenset(),
    plan_source: str = "charter",
    state: dict[str, Any] | None = None,
) -> None:
    """Stamp the marker on EVERY routine the draft just persisted (ideal + its floor / re-entry
    siblings — `_action_draft` writes all of them), each as its next version, before stage 2 (see
    module doc). Only `primary_id` is red-teamed; the siblings are marked so a re-run does not read
    them as the owner's routines.

    WHICH routines the draft persisted is read off the VERSION, never the id (#4568). `before` is
    {routine_id: version} for the date as it stood before the draft: a routine the draft wrote is one
    that is new OR whose version moved. The earlier rule — "any id already on the date is not ours"
    (#4110) — was wrong the first night a draft landed on an existing partition: ids are derived
    from (date, archetype, variant), so a draft for a date that already held an ARCHIVED lower/ideal
    became that routine's next version, was skipped as pre-existing, and the run died with nothing
    marked (2026-10-03: 8409f757… v2 archived → v3 drafted → "not readable back").

    `owner_ids` are the live routines the pre-draft did not author. A draft that moved one of them
    is refused here by name — `run` skips before drafting when a partition is the owner's, so this
    is the backstop for an id recipe that drifts from `_draft_partitions`."""
    from training.routine_repo import put_versioned

    before = before or {}
    written = [
        ir
        for ir in _routines_for(target_date)
        if getattr(ir, "status", None) != "archived" and (ir.routine_id not in before or int(ir.version) != int(before[ir.routine_id]))
    ]
    trampled = sorted(ir.routine_id for ir in written if ir.routine_id in owner_ids)
    if trampled:
        raise RuntimeError(f"the draft for {target_date} versioned over routine(s) the pre-draft did not author: {trampled}")
    if primary_id not in {ir.routine_id for ir in written}:
        raise LookupError(f"drafted routine {primary_id} is not readable back for {target_date}")
    for ir in written:
        ir.inputs_snapshot = {
            **(getattr(ir, "inputs_snapshot", None) or {}),
            MARKER: {
                "engine": ENGINE_VERSION,
                "role": PRIMARY if ir.routine_id == primary_id else SIBLING,
                "primary_routine_id": primary_id,
                "drafted_at": run_at,
                "session_label": session.get("label"),
                "session_role": session.get("session_role"),
                "sequence_index": session.get("sequence_index"),  # #5795: the slot drafted — the sweep's `sequence_done` reads it
                "optional": bool(session.get("optional")),
                "seam": "program_v04.build_session" if plan_source == "v04" else "plan_engine._scheduled_session",
                "charter_version": (ir.inputs_snapshot or {}).get("charter_version"),  # #5085: the version that drafted it
                "plan_source": plan_source,  # #5080: which engine this draft is (`charter`, or the frozen `v04` revert)
                "state": state,  # #6376: the deload / disruption state it was drafted under — a change makes it stale
            },
        }
        ir.parent_version = ir.version
        ir.version = int(ir.version) + 1
        put_versioned(ir)


STATE_CHANGED = "state_changed"


def _state_of(session: dict[str, Any] | None, mode: dict[str, Any] | None) -> dict[str, Any]:
    """#6376: what a draft must match to stay current — the served session's deload flag and the disruption phase."""
    return {"deload": bool((session or {}).get("deload")), "disruption": str((mode or {}).get("phase") or "off")}


def _drafted_state(ir: Any) -> dict[str, Any] | None:
    """The state a pre-draft was made under, or None for a draft from before #6376 (not judged)."""
    return ((getattr(ir, "inputs_snapshot", None) or {}).get(MARKER) or {}).get("state")


def _archive_state_changed(ir: Any, run_at: str, now: dict[str, Any]) -> dict[str, Any]:
    """Archive one pre-draft whose deload / disruption state no longer holds (the sweep's archive shape, a named reason)."""
    from training.routine_repo import put_versioned

    snap = dict(getattr(ir, "inputs_snapshot", None) or {})
    was = _drafted_state(ir)
    snap[MARKER] = {**(snap.get(MARKER) or {}), "archived": {"at": run_at, "reason": STATE_CHANGED, "was": was, "now": now}}
    ir.inputs_snapshot, ir.status = snap, "archived"
    ir.parent_version, ir.version = int(ir.version), int(ir.version) + 1
    put_versioned(ir)
    return {"routine_id": ir.routine_id, "was": was, "now": now}


def _week_gate(ir: Any) -> str | None:
    """#6393: the week-commitment commit gate (`week_commitments.commit_refusal`) on a waiting pre-draft — its refusal message,
    or None when it would commit. Fail-soft here (stage 1 must answer): an unreadable check is not a refusal; commit itself
    still fails closed."""
    try:
        from training import week_commitments

        hit = week_commitments.commit_refusal(ir, lambda msg, **kw: {"error": msg, **kw})
        return str(hit["error"])[:300] if hit else None
    except Exception as e:  # noqa: BLE001
        logger.warning(f"predraft_for: the week gate could not run ({type(e).__name__}: {e})")
        return None


def _disruption(target_date: str) -> dict[str, Any]:
    """#5088: his disruption mode on the date (a fail-soft read — no record is the full plan). The draft path serves
    the short session itself; this only decides whether an ACTIVE mode's weekly band is already met (travel: two or
    three a week), in which case nothing is drafted. The Hevy record is read only when the mode is on."""
    from training import disruption

    st = disruption.state(disruption.load_records_failsoft(), target_date)
    out = {k: st.get(k) for k in ("phase", "template", "until")}
    if st["phase"] == disruption.PHASE_ACTIVE:
        out.update(disruption.sessions_due(st, target_date, _block_record(target_date)))
    return out


def _draft(target_date: str) -> dict[str, Any]:
    """`manage_hevy_routine draft` for the date — the action function itself, never the dispatcher."""
    from mcp.tools_hevy_routine import _action_draft

    return _action_draft({"target_date": target_date})


def _switch(target_date: str) -> dict[str, Any]:
    """#5080: the plan-source switch (fail-safe to the default) and whether tonight is a shadow night. Never raises."""
    from mcp import predraft_shadow as ps

    src = ps.plan_source()
    return {**src, "shadow": ps.shadow_due(target_date)}


def _draft_by_source(target_date: str, switch: dict[str, Any]) -> dict[str, Any]:
    """#5080: persist ONE plan — the charter draft (`_draft`), or the frozen v0.4 plan when the switch says `v04`."""
    if switch.get("source") != "v04":
        return _draft(target_date)
    from mcp import predraft_shadow as ps

    plan = ps.v04_plan(target_date, _block_record(target_date))
    return {**ps.draft_v04(target_date, plan), "v04_plan": plan}


def _v04_marked(plan: dict[str, Any], sequence_index: Any = None) -> dict[str, Any]:
    """#5080: the marker's session for a v0.4 draft — the frozen plan's own role, so `_routine_role` reads what was drafted.
    #5795: the slot is the SEQUENCE's (the served session's `sequence_index`) — both engines fill the same next slot."""
    return {
        "label": f"v0.4 {plan['session_role']}",
        "session_role": plan["session_role"],
        "archetype": plan["archetype"],
        "sequence_index": sequence_index,
        "optional": False,
    }


def _shadow(target: str, switch: dict[str, Any], session: dict[str, Any], routine_id: str, run_at: str, v04: Any) -> dict[str, Any]:
    """#5080: the side NOT persisted, diffed against the one that was — owner-only, fail-soft, never the outcome."""
    if not (switch.get("shadow") or {}).get("due"):
        return {"outcome": "not_due", "reason": (switch.get("shadow") or {}).get("reason")}
    from mcp import predraft_shadow as ps

    ir = next((r for r in _routines_for(target) if r.routine_id == routine_id), None)
    blocks = None if v04 else _block_record(target)
    return ps.shadow_leg(target, switch.get("source") or ps.DEFAULT_SOURCE, session, ir, blocks, run_at, v04_built=v04)


def _stage_2(target_date: str, routine_id: str) -> dict[str, Any]:
    from mcp.tools_plan import tool_plan_next_session

    return tool_plan_next_session({"target_date": target_date, "routine_id": routine_id})


def _note_lint(target_date: str, routine_id: str) -> dict[str, Any]:
    """#5428 (2026-10-30 live proof): the predraft never compiled a body, so `check_compiled` never ran on it and "no
    `hevy note lint` problem line" was true by construction. After stage 2 the drafted routine is compiled the way the
    commit path compiles it (`to_update_body` when it is already linked to Hevy, else `to_create_body`) — compile only:
    the template resolver is offline (the movement key stands in for the id, which the linter never reads), so no Hevy
    call and no template-cache write. The compiler's own hook (`check_compiled`) logs the verdict: its WARNING line on a
    problem, one `hevy note lint (…): clean (…)` line when clean. The verdict rides on the result and in
    NIGHTLY_PREDRAFT_SUMMARY. Never raises: a failure is named, never the outcome."""
    try:
        from training import hevy_compiler, hevy_note_lint

        from mcp.tools_hevy_routine import _resolve_title_inputs

        ir = next((r for r in _routines_for(target_date) if r.routine_id == routine_id), None)
        if ir is None:
            return {"state": "not_run", "reason": "the drafted routine is not readable back"}
        if hevy_note_lint.lint_mode() == "off":
            return {"state": "off"}
        try:
            title_ctx, why = _resolve_title_inputs(ir)
        except Exception:  # noqa: BLE001 — the title is cosmetic to the lint; the WHY line falls back to none
            title_ctx, why = None, ""
        compile_body = hevy_compiler.to_update_body if getattr(ir, "hevy_routine_id", None) else hevy_compiler.to_create_body
        body = compile_body(ir, lambda key: key[len("tmpl:") :] if key.startswith("tmpl:") else key, title_context=title_ctx, why_note=why)
        res = hevy_note_lint.lint_wire(body, ir)  # the compiler's hook already logged this verdict; this is its record
        return {
            "state": "clean" if res.ok else "problems",
            "problems": len(res.problems),
            "rules": sorted(res.rules()),
            "lines": res.lines()[:12],
            "not_checked": len(res.not_checked),
        }
    except Exception as e:  # noqa: BLE001 — a lint failure never changes the pre-draft's outcome
        return {"state": "not_run", "error": f"{type(e).__name__}: {e}"[:200]}


def _critics_summary(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "model_ran": rec.get("model_ran"),
        "model_paused_reason": rec.get("model_paused_reason"),
        "veto": rec.get("veto"),
        "ran_at": rec.get("ran_at"),
        "verdicts": [{"critic": v.get("critic"), "verdict": v.get("verdict")} for v in rec.get("verdicts") or []],
        "recheck_passed": (rec.get("recheck") or {}).get("passed"),
    }


# ── #4732: the pre-draft archives what it left behind ───────────────────────────────────
# Every night drafts a primary + a floor sibling for tomorrow. In chat the owner reviews it and
# usually commits a DIFFERENT routine (his own draft) for the session, so the pre-draft's pair
# stays `draft` forever — nothing commits it and nothing archived it. The routine repo on
# 2026-10-09 held 19 live-cycle drafts older than 7 days; 14 of them were these marked pairs
# (09-26 → 10-02), which is the ~+2/day the `data:orphan_routine_drafts` census counted.
def _committed(ir: Any) -> bool:
    return bool(getattr(ir, "hevy_routine_id", None)) or getattr(ir, "status", None) == "active"


def _stamped_index(ir: Any) -> int | None:
    """#5795: the `sequence_index` the pre-draft stamped on its marker, or None (a pre-#5795 draft, a pre-block day)."""
    v = ((getattr(ir, "inputs_snapshot", None) or {}).get(MARKER) or {}).get("sequence_index")
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)  # DynamoDB hands it back as a Decimal
    except (TypeError, ValueError):
        return None


def _credited_before(day: str) -> int | None:
    """#5795: how many program sessions the sequence credits before `day` — `session_sequence.completed_sessions` over
    stage 1's own record (`_block_record`). None when the record was not read: an unknown is never read as done."""
    from training import session_sequence

    rows = _block_record(day)
    return None if rows is None else len(session_sequence.completed_sessions(rows, day))


def _slot_done(ir: Any, credited: int | None) -> bool:
    """#5795: the slot this pre-draft drafted is already credited — the session it drafts was performed after the draft.
    A session logged ON the draft's own day never counts (the sequence credits [block start, day)): it IS that day's."""
    idx = _stamped_index(ir)
    return idx is not None and credited is not None and idx < credited


def _sweep_reason(ir: Any, today: str, on_date: list[Any], credited: Any = None) -> str | None:
    """Why the pre-draft's OWN uncommitted draft is dead, or None to leave it.

    Only a routine the pre-draft stamped (`_is_ours`), still `draft`, never pushed to Hevy. Expired:
    its target day is before `today`. Superseded: a committed routine of the same archetype is on its
    date (the owner committed a session for that day — his own, or this primary, for a sibling).
    #5795 sequence_done: `credited(day)` (sessions credited before the draft's day) has passed its stamped
    slot — the ONE reason that also reaches a day after `today`."""
    if not _is_ours(ir) or getattr(ir, "status", None) != "draft" or getattr(ir, "hevy_routine_id", None):
        return None
    day = str(getattr(ir, "target_date", "") or "")
    if not day:
        return None
    if day < today:
        return "expired"
    if credited is not None and _stamped_index(ir) is not None and _slot_done(ir, credited(day)):
        return SEQUENCE_DONE
    if day > today:
        return None
    archetype = str(getattr(ir, "archetype", "") or "").lower()
    for other in on_date:
        if other.routine_id != ir.routine_id and _committed(other) and str(getattr(other, "archetype", "") or "").lower() == archetype:
            return "superseded"
    return None


def _last_touched_day(ir: Any) -> str:
    """The latest day any writer stamped this routine, as a day key ("" when none is stamped).

    The routine IR carries no `updated_at`; every write that touches a DRAFT stamps its own clock:
    a (re-)draft mints a fresh `created_at` (`draft`, `draft_custom`, the generator — `draft_versioned`
    writes the new IR as the next version), stage 2 stamps `critics.ran_at`, the pre-draft stamps its
    marker's `drafted_at`, and a Hevy push stamps `hevy_updated_at` / `hevy_pushed_at`. The newest of
    them is the last touch — so a 3-week-old draft red-teamed yesterday is NOT untouched."""
    snap = getattr(ir, "inputs_snapshot", None) or {}
    stamps = (
        getattr(ir, "created_at", None),
        (snap.get("critics") or {}).get("ran_at") if isinstance(snap.get("critics"), dict) else None,
        (snap.get(MARKER) or {}).get("drafted_at") if isinstance(snap.get(MARKER), dict) else None,
        getattr(ir, "hevy_updated_at", None),
        getattr(ir, "hevy_pushed_at", None),
    )
    return max((str(t)[:10] for t in stamps if t), default="")


def _stale_reason(ir: Any, today: str, cutoff: str) -> str | None:
    """#4732 owner ruling (2026-10-11): a draft the pre-draft did NOT author, never pushed to Hevy,
    whose target day has passed and whose last touch is on/before `cutoff` (today − STALE_DRAFT_DAYS)
    is dead. A draft with no stamp at all is left alone — an unknown age is never read as old."""
    if _is_ours(ir) or getattr(ir, "status", None) != "draft" or getattr(ir, "hevy_routine_id", None):
        return None
    day = str(getattr(ir, "target_date", "") or "")
    if not day or day >= today:
        return None
    touched = _last_touched_day(ir)
    if not touched or touched > cutoff:
        return None
    return STALE_REASON


def sweep_expired(today: str, run_at: str, genesis: str | None = None, horizon: str | None = None) -> dict[str, Any]:
    """Archive the pre-draft's own expired / superseded drafts — NEVER delete (#4732).

    The archive is `manage_hevy_routine archive`'s local-only branch (`_action_archive` for a routine
    never pushed to Hevy): status `archived` as the routine's next version, so every prior version stays
    readable. A routine the pre-draft did not author is touched by ONE rule only, the owner's
    (2026-10-11): a draft of his untouched for STALE_DRAFT_DAYS whose day has passed (`_stale_reason`),
    stamped under `AUTO_ARCHIVE_KEY` so it never reads as a pre-draft. Expired / superseded / stale never
    target a day after `today`. #5795: up to `horizon` (the run's target) a pre-draft whose slot is already
    credited is archived (`sequence_done`) — the run then drafts the slot the sequence now serves."""
    from common.pacific_time import shift_day_key
    from training.routine_repo import list_by_date_range, put_versioned

    if genesis is None:
        from training.routine_repo import _live_genesis

        genesis = _live_genesis()
    start = shift_day_key(today, -SWEEP_LOOKBACK_DAYS)
    if genesis and genesis > start:
        start = genesis  # a pre-genesis draft is history, never this sweep's business
    stale_cutoff = shift_day_key(today, -STALE_DRAFT_DAYS)
    rows = list_by_date_range(start, max(today, horizon or today), limit=SWEEP_LIMIT)
    credited_memo: dict[str, int | None] = {}

    def credited(day: str) -> int | None:  # one record read per day, and only for a draft carrying a stamped slot
        if day not in credited_memo:
            credited_memo[day] = _credited_before(day)
        return credited_memo[day]

    by_date: dict[str, list[Any]] = {}
    for ir in rows:
        by_date.setdefault(str(ir.target_date), []).append(ir)
    archived: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for ir in rows:
        reason = _sweep_reason(ir, today, by_date.get(str(ir.target_date), []), credited) or _stale_reason(ir, today, stale_cutoff)
        if not reason:
            continue
        snap = dict(getattr(ir, "inputs_snapshot", None) or {})
        stamp = {"at": run_at, "reason": reason, "by": "nightly_predraft.sweep_expired"}
        if reason == STALE_REASON:
            stamp["last_touched"] = _last_touched_day(ir)
            snap[AUTO_ARCHIVE_KEY] = stamp
        else:
            if reason == SEQUENCE_DONE:
                stamp["credited_before"] = credited(str(ir.target_date))
            snap[MARKER] = {**(snap.get(MARKER) or {}), "archived": stamp}
        ir.inputs_snapshot = snap
        ir.status = "archived"
        ir.parent_version = int(ir.version)
        ir.version = int(ir.version) + 1
        try:
            put_versioned(ir)
        except Exception as e:  # noqa: BLE001 — one refused write never stops the rest; it is named
            errors.append({"routine_id": ir.routine_id, "error": f"{type(e).__name__}: {e}"[:200]})
            continue
        archived.append({"routine_id": ir.routine_id, "target_date": ir.target_date, "reason": reason})
    return {
        "window": {"start": start, "end": today, "horizon": max(today, horizon or today), "stale_cutoff": stale_cutoff},
        "scanned": len(rows),
        "archived": archived,
        "errors": errors,
    }


def run(target_date: str | None = None) -> dict[str, Any]:
    """One pre-draft for `target_date` (default: tomorrow, Pacific). Never commits."""
    from common.pacific_time import pacific_today, shift_day_key

    target = target_date or shift_day_key(pacific_today(), JOB["target_offset_days"])
    run_at = datetime.now(timezone.utc).isoformat()
    out: dict[str, Any] = {"job": JOB["name"], "target_date": target, "run_at": run_at, "engine": ENGINE_VERSION}
    # #4732: archive last nights' leftovers first. The sweep's "today" is the run's own day (target −
    # offset) CLAMPED to the real Pacific today: a back-dated run never reaches past its own target, and
    # an on-demand run for a FUTURE date (e.g. D+3) never treats D+2 as today and archives a real D+1
    # pre-draft as "expired" before its day. Fail-soft: a sweep error is named, never fatal.
    try:
        sweep_today = min(shift_day_key(target, -JOB["target_offset_days"]), pacific_today())
        out["sweep"] = sweep_expired(sweep_today, run_at, horizon=target)  # #5795: + a stale-slot draft for the target
    except Exception as e:  # noqa: BLE001 — the draft still runs; the sweep's failure is on the record
        logger.warning(f"nightly predraft: the expired-draft sweep failed ({type(e).__name__}: {e})")
        out["sweep"] = {"error": f"{type(e).__name__}: {e}"[:300]}

    session = scheduled_session(target) or {}
    # #4161: the week counter's basis (sessions AND days) and the deload ride with the pre-draft too; #5077: the block model
    keys = (
        "label",
        "archetype",
        "session_role",
        "optional",
        "source",
        "week",
        "deload",
        "deload_recommendation",
        "block_model",  # #5077: the block mesocycle week the draft is built in (set targets, ramp stage, next block)
        "week_basis",
        "advance_blocked_by",
        "note",
    )
    out["session"] = {k: session.get(k) for k in keys}
    if not is_lifting_session(session):
        out.update(
            outcome=NO_SESSION,
            reason=f"the program serves no lifting session on {target} ({session.get('label') or session.get('note') or 'no session returned'})",
        )
        return out

    out["plan_source"] = switch = _switch(target)  # #5080: which ONE plan persists, and whether tonight shadows the other
    out["disruption"] = mode = _disruption(target)
    if mode.get("due") is False:
        out.update(
            outcome=NO_SESSION,
            reason=f"disruption mode ({mode['template']}): {mode['done_7d']} session(s) in the last 7 days meets the week's {mode['band']}",
        )
        return out

    existing = _routines_for(target)
    if stale := _stale_siblings(existing):  # #6476: an archived draft's leftover sibling is not his — named, then drafted over
        out["stale_siblings"] = [{"routine_id": r.routine_id, "variant": getattr(r, "variant", None)} for r in stale]
        existing = [r for r in existing if r not in stale]
    mine = [r for r in existing if _is_primary(r) and getattr(r, "status", None) != "archived"]
    # #5795: a draft of an EARLIER slot than the one now served is never `exists` / resumed (the sweep archives it)
    mine = [r for r in mine if not _slot_done(r, session.get("sequence_index"))]
    owners = [r for r in existing if _blocks_served_session(r, session, frozenset())]
    if owners:  # the served role is on file: read the record once to drop any already PERFORMED
        performed = _performed_hevy_ids(_block_record(target))
        owners = [r for r in owners if _blocks_served_session(r, session, performed)]
    if owners:
        out.update(
            outcome=SKIPPED_OWNER_ROUTINE,
            reason=(
                f"a routine the pre-draft did not author is already on file for this date AND is the session the sequence serves "
                f"({session.get('session_role')}, not yet performed) — it is never versioned over"
            ),
            routines=[{"routine_id": r.routine_id, "status": r.status, "hevy_linked": bool(r.hevy_routine_id)} for r in owners],
        )
        return out
    others = [r for r in existing if _is_owner_routine(r)]
    if others:  # on file for the date but NOT the served session — named, never blocking, never touched
        out["other_routines_on_date"] = [
            {"routine_id": r.routine_id, "archetype": _routine_role(r)[0], "session_role": _routine_role(r)[1]} for r in others
        ]
    changed = [r for r in mine if _drafted_state(r) not in (None, _state_of(session, mode))]
    if changed:  # #6376: a deload recorded or disruption switched since the draft — it is archived and the slot redrafted
        out["archived_state_changed"] = [_archive_state_changed(r, run_at, _state_of(session, mode)) for r in changed]
        mine = [r for r in mine if r not in changed]
    done = [r for r in mine if _red_teamed(r)]
    if done:
        r = done[0]
        out.update(outcome=EXISTS, routine_id=r.routine_id, routine_version=int(r.version), critics=_critics_summary(_critics(r)))
        out["commit_check"] = _commit_check(target, r.routine_id, stamp=False)  # #6459: the waiting draft, judged again tonight
        return out

    v04_built = None
    if mine:  # a run that died between the draft and stage 2 — resume, never redraft
        routine_id = mine[0].routine_id
        out["resumed"] = True
    else:
        # #4568: a draft lands on the (date, archetype, variant) partition. An ARCHIVED routine there
        # is simply re-drafted as its next version; a LIVE one the pre-draft did not author would be
        # versioned over (and its Hevy link carried), so that is a skip — before anything is written.
        taken = _draft_partitions(target, session)
        in_the_way = [r for r in others if r.routine_id in taken]
        if in_the_way:
            out.update(
                outcome=SKIPPED_OWNER_ROUTINE,
                reason=(
                    f"a live routine the pre-draft did not author already holds the partition a {session.get('archetype')} draft for "
                    "this date is written to (same date, archetype and variant, a different session) — drafting would version over "
                    "it, so nothing is drafted; archive it or draft in chat"
                ),
                routines=[{"routine_id": r.routine_id, "status": r.status, "hevy_linked": bool(r.hevy_routine_id)} for r in in_the_way],
            )
            return out
        drafted = _draft_by_source(target, switch)
        v04_built = drafted.pop("v04_plan", None)
        if drafted.get("status") != "drafted" or not drafted.get("ideal_routine_id"):
            out.update(
                outcome=BLOCKED_STALE_INPUTS if drafted.get("status") == "blocked_stale_inputs" else FAILED,
                reason=drafted.get("note") or drafted.get("error") or f"draft returned status {drafted.get('status')!r}",
                gaps=drafted.get("gaps"),
            )
            return out
        routine_id = drafted["ideal_routine_id"]
        _mark_draft(
            target,
            routine_id,
            (
                _v04_marked(v04_built, session.get("sequence_index")) if v04_built else session
            ),  # #5080: a v0.4 draft carries ITS role, never the charter's
            run_at,
            {r.routine_id: int(r.version) for r in existing},
            frozenset(r.routine_id for r in others),
            "v04" if v04_built else "charter",
            _state_of(session, mode),
        )

    out["shadow"] = _shadow(target, switch, session, routine_id, run_at, v04_built)
    res = _stage_2(target, routine_id)
    rec = (res or {}).get("critics") or {}
    if not rec:
        out.update(
            outcome=FAILED, routine_id=routine_id, reason=f"stage 2 returned no critics record: {str((res or {}).get('error'))[:200]}"
        )
        return out
    out.update(
        outcome=DRAFTED,
        routine_id=routine_id,
        routine_version=rec.get("routine_version"),
        critics=_critics_summary(rec),
        note_lint=_note_lint(target, routine_id),  # #5428: the drafted body, compiled and linted (compile only)
        committed=False,
        coach_context=coach_context_brief(target),  # #5071: the charter version + May frame the evening chat explains it in
        commit_check=_commit_check(target, routine_id),  # #6459: would commit take the engine's own draft unchanged?
    )
    return out


def _commit_check(target_date: str, routine_id: str, stamp: bool = True) -> dict[str, Any]:
    """#6459: the commit gate's refusals, in dry mode, on the pre-draft as stage 2 left it (`predraft_commit_check`) — stamped on
    its marker (the audit row) when `stamp`, and emitted as `PredraftNotCommittable` by `_claimed_run`. Never raises."""
    from mcp import predraft_commit_check as pcc

    try:
        ir = next((r for r in _routines_for(target_date) if r.routine_id == routine_id), None)
        if ir is None:
            return {"committable_unchanged": None, "degraded": ["the drafted routine is not readable back"], "issue": "#6459"}
        rec = pcc.check(ir)
        if stamp:
            try:
                pcc.stamp(ir, rec, MARKER)
            except Exception as e:  # noqa: BLE001 — the verdict still rides the summary and the metric
                rec["stamp_error"] = f"{type(e).__name__}: {e}"[:200]
        return rec
    except Exception as e:  # noqa: BLE001 — unknown, named; never a pass and never the run's outcome
        return {"committable_unchanged": None, "degraded": [f"{type(e).__name__}: {e}"[:200]], "issue": "#6459"}


# ── the dead-man datapoint ──────────────────────────────────────────────────────────────
def emf_line(outcome: str) -> str:
    """The EMF record for a run's outcome: 1 for an honest terminal outcome, 0 for anything else.

    #4568: a failed run used to emit NOTHING, so the dead-man could not tell a run that crashed
    from a rule that never fired. It now emits the same series at 0 — the alarm is `Sum < 1`, so a
    0 keeps the bucket breaching exactly as absence did, while the datapoint (SampleCount 1) and its
    `Outcome` property say the run happened and failed."""
    dims = JOB["metric_dimension"]
    return json.dumps(
        {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": METRIC_NAMESPACE,
                        "Dimensions": [sorted(dims)],
                        "Metrics": [{"Name": JOB["metric_name"], "Unit": "Count"}],
                    }
                ],
            },
            **dims,
            JOB["metric_name"]: 1 if outcome in HONEST_OUTCOMES else 0,
            "Outcome": outcome,
        }
    )


def _may_tracker_leg() -> dict[str, Any]:
    """#5073: a second, fail-soft leg on the same run — it never changes the pre-draft's outcome or its dead-man."""
    try:
        from mcp.tools_may_tracker import nightly_leg
    except Exception as e:  # noqa: BLE001 — an import failure is named on the result, never raised into the pre-draft
        return {"outcome": "failed", "error": type(e).__name__}
    return nightly_leg()


def _fitness_battery_leg() -> dict[str, Any]:
    """#5078: the battery's dead-man — a named, fail-soft check on the same run; never the pre-draft's outcome."""
    try:
        from mcp.tools_fitness_tests import nightly_leg
    except Exception as e:  # noqa: BLE001 — an import failure is named on the result, never raised into the pre-draft
        return {"outcome": "failed", "error": type(e).__name__}
    return nightly_leg()


def _calibration_leg() -> dict[str, Any]:
    from mcp.calibration_leg import calibration_leg

    return calibration_leg()


def _titration_leg() -> dict[str, Any]:
    from mcp.titration_leg import nightly_leg  # #5096: the weekly calorie titration (Fri-Sun nights); fail-soft

    return nightly_leg()


def _weekly_checkin_leg() -> dict[str, Any]:
    """#6484: the Sunday check-in, built on the Saturday run (after the titration leg, whose record it reads); fail-soft."""
    try:
        from mcp.weekly_checkin_leg import nightly_leg
    except Exception as e:  # noqa: BLE001 — an import failure is named on the result, never raised into the pre-draft
        return {"outcome": "failed", "error": type(e).__name__}
    return nightly_leg()


def _fuel_loop_leg() -> dict[str, Any]:
    """#5792: a tripped protein/fat/fibre floor -> the window's menu + one Todoist prep task; fail-soft, never the outcome."""
    try:
        from mcp.fuel_loop import nightly_leg
    except Exception as e:  # noqa: BLE001 — an import failure is named on the result, never raised into the pre-draft
        return {"outcome": "failed", "error": type(e).__name__}
    return nightly_leg()


def _charter_version() -> Any:
    try:
        from training.training_charter import charter_version

        return charter_version()
    except Exception:  # noqa: BLE001 — the summary names a missing version as null, never raises
        return None


def lambda_entry(event: dict[str, Any]) -> dict[str, Any]:
    """The scheduled entry. Never raises: a failure is logged with its class and emits the
    datapoint at 0 (#4568), so the dead-man — not a misattributed warmer Errors alarm — reports it.
    #5200: the tracker leg runs FIRST so the draft's coach context reads the week this run just wrote.
    #5795: an ingest-triggered invoke goes to its own entry — gated on a credited session, no legs, no dead-man datapoint."""
    if (event or {}).get("trigger") == INGEST_TRIGGER:
        from mcp.predraft_ingest import lambda_entry as ingest_entry

        return ingest_entry(event)
    from common.pacific_time import pacific_today, shift_day_key

    from mcp import predraft_claim as pc

    asked = (event or {}).get("target_date")
    target = asked or shift_day_key(pacific_today(), JOB["target_offset_days"])
    claim = pc.take(target, pc.ON_DEMAND if asked else pc.SCHEDULED)  # #6334: one run per target date, before any write
    if claim["state"] == pc.DUPLICATE:  # no sweep, no draft, no legs, no dead-man datapoint — the holder answers for the night
        result = pc.duplicate_result(target, claim, job=JOB["name"])
        logger.info("%s", summary_line(result, None))
        logger.info("NIGHTLY_PREDRAFT %s", json.dumps(result, default=str)[:4000])
        return {"statusCode": 200, "body": json.dumps(result, default=str), "headers": {"Content-Type": "application/json"}}
    try:
        result = _claimed_run(target, claim)
    finally:
        pc.release(target, claim)
    return {"statusCode": 200, "body": json.dumps(result, default=str), "headers": {"Content-Type": "application/json"}}


def _claimed_run(target: str, claim: dict[str, Any]) -> dict[str, Any]:
    """The scheduled run's body, under the #6334 claim: the tracker leg, the pre-draft, the other legs, the dead-man."""
    tracker = _may_tracker_leg()  # #5073: the newest completed week's tracker row; fail-soft, never the outcome
    try:
        result = run(target)
    except Exception as e:  # noqa: BLE001 — reported by name; the dead-man reads the 0
        logger.exception("nightly pre-draft failed")
        result = {"job": JOB["name"], "outcome": FAILED, "error": f"{type(e).__name__}: {e}"[:300]}
    result["claim"] = claim
    result["may_tracker"] = tracker
    result["fitness_battery"] = _fitness_battery_leg()  # #5078: upcoming|due|overdue|missed + FitnessBatteryMissed; never the outcome
    result["calibration"] = _calibration_leg()  # #5061: the tape/photo dead-man witness; fail-soft, never the outcome
    result["titration"] = _titration_leg()  # #5096: the coming week's calorie titration record; never the outcome
    result["weekly_checkin"] = _weekly_checkin_leg()  # #6484: Saturday builds Sunday's check-in; never the outcome
    result["fuel_loop"] = _fuel_loop_leg()  # #5792: the kitchen intervention a tripped floor names; never the outcome
    print(emf_line(result.get("outcome") or FAILED))
    from mcp.predraft_commit_check import emf_line as commit_emf

    if commit_line := commit_emf(result.get("commit_check"), JOB["metric_dimension"]):  # #6459: alarm `predraft-not-committable`
        print(commit_line)
    logger.info("%s", summary_line(result, _charter_version()))  # #5199: FIRST and compact — the detail line below is clipped
    logger.info("NIGHTLY_PREDRAFT %s", json.dumps(result, default=str)[:4000])
    return result


# ── read side: what plan_next_session stage 1 shows the evening chat ────────────────────
def predraft_for(target_date: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
    """The nightly pre-draft waiting for `target_date`, or an honest statement that none is. `state` (#6376): the served
    session's current deload / disruption state — a draft made under another state is `stale_state`, never `ready`."""
    mine = [r for r in _routines_for(target_date) if _is_primary(r) and getattr(r, "status", None) != "archived"]
    if not mine:
        return {
            "status": "none",
            "target_date": target_date,
            "detail": (
                f"no nightly pre-draft on file for {target_date} — either no lifting session is served that day, a routine "
                "already existed, the draft was refused on stale inputs, or the run did not happen (the "
                f"`{JOB['deadman_alarm']}` alarm covers the last). Build the session as usual."
            ),
        }
    stale: list[Any] = []
    if any(_stamped_index(r) is not None for r in mine):  # #5795: a slot credited since the draft is not ready
        n = _credited_before(target_date)
        stale = [r.routine_id for r in mine if _slot_done(r, n)]
        mine = [r for r in mine if r.routine_id not in stale] or mine
    r = mine[0]
    rec = _critics(r)
    base = {"target_date": target_date, "routine_id": r.routine_id, "routine_version": int(r.version), "status_in_repo": r.status}
    base["drafted_at"] = ((r.inputs_snapshot or {}).get(MARKER) or {}).get("drafted_at")
    base["plan_source"] = ((r.inputs_snapshot or {}).get(MARKER) or {}).get("plan_source") or "charter"  # #5080: which engine drafted it
    if r.routine_id in stale:
        return {
            **base,
            "status": "stale_sequence_done",
            "sequence_index": _stamped_index(r),
            "how_to_use": (
                "This pre-draft is of a session ALREADY PERFORMED — its sequence slot was credited after it was drafted — so do "
                "not review or commit it; build the session the sequence now serves. The next pre-draft run archives it."
            ),
        }
    if state is not None and _drafted_state(r) not in (None, state):
        return {
            **base,
            "status": "stale_state",
            "drafted_under": _drafted_state(r),
            "now": state,
            "how_to_use": (
                "This pre-draft was built before a deload was recorded or disruption mode changed — do not review or commit it; "
                "draft the session again (manage_hevy_routine draft). The next pre-draft run archives it."
            ),
        }
    if not _red_teamed(r):
        return {**base, "status": "drafted_not_red_teamed", "how_to_use": "Run stage 2 on this routine_id before anything else."}
    refused = _week_gate(r)
    if refused:  # #6393: the engine's own draft fails its own commit gate — never offered as "ready" to arbitrate
        return {
            **base,
            "status": "gate_refused",
            "gate": refused,
            "how_to_use": (
                "The engine's own pre-draft FAILS its commit gate (" + refused + "). Do not present it to Matthew as an option or "
                "repair it silently in chat: say once what fails, then redraft (manage_hevy_routine draft) and run stage 2 again."
            ),
        }
    summary = _critics_summary(rec)
    how = (
        "A draft for this date was built and red-teamed overnight — REVIEW it rather than building a new one: "
        "manage_hevy_routine dry_run with this routine_id shows the body; the critics' verdicts are below. "
        "It is NOT committed; commit stays Matthew's call."
    )
    if not summary.get("model_ran"):
        how += " The critics' MODEL did not run (see model_paused_reason) — the deterministic layer only; say so."
    if ((rec.get("plan_conformance") or {}) if isinstance(rec, dict) else {}).get("failed"):
        # a malformed routine (a one-member superset), not a critic's judgement: no override clears it (#6366)
        how += " The routine is malformed (plan conformance FAILED) — redraft; a veto_override cannot clear it."
    elif summary.get("veto"):
        how += " A veto stands: redraft or re-run stage 2 with veto_override before any commit."
    return {**base, "status": "ready", "critics": summary, "how_to_use": how}


def attach_to_stage_1(out: dict[str, Any], target_date: str) -> None:
    """Put `predraft` on a stage-1 payload and, when a red-teamed draft is waiting, lead `how_to_use`
    with it. A failed read is reported `unreadable`, never as "no pre-draft" (ADR-104)."""
    try:
        session = ((out or {}).get("constraint_block") or {}).get("session") or {}
        try:
            mode = _disruption(target_date)
        except Exception:  # noqa: BLE001 — an unread disruption state is not a change; the deload flag is still compared
            mode = {}
        pre = predraft_for(target_date, _state_of(session, mode) if session else None)
    except Exception as e:  # noqa: BLE001 — stage 1 must still answer; the read's failure is named
        pre = {"status": "unreadable", "target_date": target_date, "error": f"{type(e).__name__}: {e}"[:200]}
    out["predraft"] = pre
    if pre.get("status") == "ready":
        out["how_to_use"] = pre["how_to_use"] + " " + str(out.get("how_to_use") or "")
