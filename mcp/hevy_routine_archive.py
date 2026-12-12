"""hevy_routine_archive.py — `manage_hevy_routine archive` (#6387; extracted from `mcp/tools_hevy_routine.py`, which
sits at the #1665 size ratchet's ceiling — the ratchet's instruction is extract, don't raise the cap).

Hevy has no DELETE and no folder move (`folder_id` is create-only; `to_update_body` omits it), so archiving is a
RENAME: `[archived <day>] <the title Hevy shows>`. Three defects, one order of operations (#6387):

  * it resolved movements with the raw catalog `resolve_movement`, which raises `MovementUnmappable` on every
    `tmpl:<id>` key a `draft_custom` routine carries — so archiving a chat-built routine crashed;
  * it renamed from `ir.title`, the draft PLACEHOLDER (`Push — 2026-11-15`), not the rendered title on his phone;
  * it stored `hevy_folder_id` = the Archive folder although nothing moved, so the record lied about where it was.

Now: read the live title and compile the body (through `_make_resolver`, which short-circuits `tmpl:` keys) BEFORE any
side effect; rename; only then ensure the Archive folder exists for the hand-drag; never record a folder that the
routine is not in.

#6476: and the routine's unpushed generator siblings (same date + archetype) are archived with it — a live floor left
behind read as an owner routine and made the nightly pre-draft skip the date (`_archive_siblings`).

#6474 ux-9 (owner ruling 2026-12-12): a routine he PERFORMED is renamed out of his list by the nightly pre-draft
(`auto_archive_performed`) through the same rename (`_rename_on_hevy`). It is not recorded `archived` — that status means a
plan withdrawn — but stamped `inputs_snapshot["archived_on_hevy"]`, because a performed routine is the plan he got.
"""

from __future__ import annotations

from typing import Any

from common import pacific_time

from mcp.utils import mcp_error

ARCHIVED_PREFIX = "[archived "


def archived_title(live_title: str, fallback: str, day: str) -> str:
    """The rename: the title Hevy shows, prefixed once (re-archiving never stacks a second prefix)."""
    base = (live_title or "").strip() or fallback
    return base if base.startswith(ARCHIVED_PREFIX) else f"[archived {day}] {base}"


def _archive_local_only(ir: Any) -> dict[str, Any]:
    from training.routine_repo import put_versioned

    ir.status = "archived"
    ir.parent_version = ir.version
    ir.version += 1
    put_versioned(ir)
    return {
        "status": "archived_local_only",
        "routine_id": ir.routine_id,
        "note": "Routine was never pushed to Hevy; nothing to rename.",
        **_archive_siblings(ir),
    }


def _archive_siblings(ir: Any) -> dict[str, Any]:
    """#6476: archive the other live variants of this routine's generator family (same date + archetype: ideal, floor,
    re-entry, disruption), or name the ones left. A sibling never pushed is archived locally, as its next version. A
    sibling on Hevy is LEFT, by name — renaming it is a Hevy write this call was not asked for; archive it by its own id.
    One that cannot be read or written is named too. A `draft_custom` routine has no family: nothing else is touched."""
    from training.routine_repo import get_current, put_versioned
    from training.routine_variants import family_of

    archived: list[str] = []
    left: list[dict[str, Any]] = []
    for sid in sorted(family_of(ir) - {ir.routine_id}):
        try:
            sib = get_current(sid)
            if sib is None or getattr(sib, "status", None) in ("archived", "superseded"):
                continue
            if getattr(sib, "hevy_routine_id", None):
                left.append(
                    {"routine_id": sid, "variant": sib.variant, "reason": f"on Hevy ({sib.hevy_routine_id}) — archive it by its own id"}
                )
                continue
            sib.status, sib.parent_version, sib.version = "archived", sib.version, int(sib.version) + 1
            put_versioned(sib)
            archived.append(sid)
        except Exception as e:  # noqa: BLE001 — the target is already archived; a sibling miss is reported, never fatal
            left.append({"routine_id": sid, "reason": f"not archived ({type(e).__name__}: {e})"})
    out: dict[str, Any] = {"siblings_archived": archived}
    if left:
        out["siblings_left"] = left
    return out


def _rename_on_hevy(ir: Any, make_resolver) -> dict[str, Any] | None:
    """The rename itself, shared by `action_archive` and `auto_archive_performed`: read the live title, compile, guarded PUT,
    read back. None once the readback shows it (``ir.title`` / ``ir.hevy_updated_at`` then carry the new state; nothing is
    persisted here); otherwise the mcp_error to return, with nothing changed on Hevy beyond what the error names."""
    from training import hevy_write_client as wc
    from training.hevy_compiler import MovementUnmappable, to_update_body
    from training.hevy_template_cache import MovementUnmappable as CatalogUnmappable

    # Everything that can fail runs BEFORE the first side effect (#6387).
    try:
        live = wc.routine_of(wc.get_routine(ir.hevy_routine_id))
    except Exception as e:  # noqa: BLE001 — no live title, no rename: renaming from the placeholder is the bug
        return mcp_error(
            f"Could not read Hevy routine {ir.hevy_routine_id} to rename it ({type(e).__name__}: {e})", error_code="HEVY_RETRYABLE"
        )
    # read through the module at call time: the archive day is a clock read (#4848), and a name bound at import ignores a frozen clock
    ir.title = archived_title(str(live.get("title") or ""), ir.title or ir.archetype, pacific_time.pacific_today())
    try:
        body = to_update_body(ir, make_resolver())
    except (MovementUnmappable, CatalogUnmappable) as e:
        return mcp_error(f"Refusing to archive — a movement does not resolve to a Hevy template: {e}", error_code="MOVEMENT_UNMAPPABLE")
    before_updated_at = ir.hevy_updated_at
    try:
        wc.update_routine_with_guard(ir.hevy_routine_id, body, expected_updated_at=before_updated_at)
    except wc.HevyConflict as e:
        return mcp_error(f"Hevy in-app edit detected on archive — refusing to clobber. {e}", error_code="HEVY_CONFLICT")
    except wc.HevyRetryable as e:
        return mcp_error(f"Hevy did not confirm the rename: {e}", error_code="HEVY_RETRYABLE")
    # #6474 eng-13: the rename is a full-body PUT, and a 200 is Hevy agreeing it received a request, not evidence of state
    # (#3718). Read it back before recording `archived`: a PUT that changed nothing leaves the routine on his phone under
    # its old title while the record says archived. Nothing is recorded on an unverified rename; re-running is safe
    # (`archived_title` never stacks a second prefix).
    check = wc.verify_commit_landed(ir.hevy_routine_id, body, before_updated_at)
    if not check.get("verified"):
        return mcp_error(
            f"Hevy acknowledged the rename of {ir.hevy_routine_id} but a readback does not show it ({check.get('reason')}). "
            "Nothing was recorded as archived — re-run archive.",
            error_code="HEVY_WRITE_UNVERIFIED",
        )
    ir.hevy_updated_at = check.get("updated_at") or ir.hevy_updated_at
    return None


def action_archive(args: dict[str, Any], make_resolver, ensure_folder) -> dict[str, Any]:
    """Archive (rename) one routine. `make_resolver` / `ensure_folder` are the tool module's, passed in so the
    tool's seams (and their tests) stay where they are."""
    routine_id = args.get("routine_id")
    if not routine_id:
        return mcp_error("archive requires explicit routine_id — no inferred intent", error_code="MISSING_ARG")
    from training.routine_repo import get_current, put_versioned

    ir = get_current(routine_id)
    if not ir:
        return mcp_error(f"routine_id={routine_id} not found", error_code="NOT_FOUND")
    if not ir.hevy_routine_id:
        return _archive_local_only(ir)
    err = _rename_on_hevy(ir, make_resolver)
    if err:
        return err
    # Resolved through ensure_folder so it walks EVERY page (Hevy caps pageSize at 10) and stays fail-soft. Its id is
    # REPORTED for the hand-drag and never stored: the routine did not move (#6387).
    archive_folder_id = ensure_folder("Archive")[0]
    ir.status = "archived"
    ir.parent_version = ir.version
    ir.version += 1
    put_versioned(ir)
    return {
        "status": "archived",
        "routine_id": ir.routine_id,
        "title": ir.title,
        "archive_folder_id": archive_folder_id,
        "folder": "unchanged — folder_id is create-only in Hevy; the routine was RENAMED, "
        "not moved. Drag it into Archive in the app if you want it out of the list.",
        **_archive_siblings(ir),
    }


# ── #6474 ux-9: a routine he performed leaves his Hevy list ─────────────────────────────────────────────────────────────
AUTO_ARCHIVE_LOOKBACK_DAYS = 7
"""Workouts ingested this recently are read. Forward-only: the routines already on his list before the rule shipped are not a
backlog this drains — a bulk rename is a backfill (dry run first, owner ruling R4, 2026-11-29)."""
AUTO_ARCHIVE_MAX_PER_RUN = 5
"""At most this many Hevy renames per run; the rest wait for the next run (they stay inside the lookback for days)."""
PERFORMED_KEY = "archived_on_hevy"
"""Where the rename of a performed routine is stamped (`inputs_snapshot`). NOT `status = archived`: that status means a
plan withdrawn, and the off-script detector, the weekly grade and the cardio week drop an archived record — a performed
routine is the plan he got."""


def _performed_routine_ids(start: str, today: str) -> dict[str, str]:
    """{Hevy routine id: the day it was performed} from the ingested workouts dated [start, today] (`routine_title`'s read of
    the hevy partition; a failed read is no rows, so nothing is renamed)."""
    from training.routine_title import _query_performed

    out: dict[str, str] = {}
    for r in _query_performed(start):
        hid, day = str(r.get("hevy_routine_id") or "").strip(), str(r.get("date") or "")[:10]
        if hid and start <= day <= today:
            out[hid] = max(out.get(hid, ""), day)
    return out


def auto_archive_performed(today: str, run_at: str, make_resolver) -> dict[str, Any]:
    """Rename every platform routine on Hevy that a recently ingested workout was performed from (#6474 ux-9; owner ruling
    2026-12-12). The rename is `action_archive`'s (`_rename_on_hevy`: live title, guarded PUT, readback); the record keeps its
    status, gains `inputs_snapshot[PERFORMED_KEY]`, and is the routine's next version. A refusal (an in-app edit, an
    unreadable routine, an unverified PUT) is named under `left` and nothing is recorded, so the next run tries again.
    Only routines the platform pushed are candidates (`list_by_date_range(pushed_only=True)`); his own Hevy routines are not
    in the repo and are never touched."""
    from common.pacific_time import shift_day_key
    from training.routine_repo import list_by_date_range, put_versioned

    start = shift_day_key(today, -AUTO_ARCHIVE_LOOKBACK_DAYS)
    # a routine is performed on or after its day — or the evening before, for the pre-draft's next-day session
    pushed = [
        ir
        for ir in list_by_date_range(start, shift_day_key(today, 1), limit=100, pushed_only=True)
        if PERFORMED_KEY not in (getattr(ir, "inputs_snapshot", None) or {})
    ]
    performed = _performed_routine_ids(start, today) if pushed else {}
    archived: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    for ir in pushed:
        day = performed.get(str(ir.hevy_routine_id))
        if not day:
            continue
        if len(archived) >= AUTO_ARCHIVE_MAX_PER_RUN:
            left.append({"routine_id": ir.routine_id, "reason": "per-run cap"})
            continue
        err = _rename_on_hevy(ir, make_resolver)
        if err:
            left.append({"routine_id": ir.routine_id, "reason": "rename refused", "error_code": err.get("error_code")})
            continue
        snap = dict(getattr(ir, "inputs_snapshot", None) or {})
        snap[PERFORMED_KEY] = {"at": run_at, "workout_date": day, "title": ir.title, "by": "hevy_routine_archive.auto_archive_performed"}
        ir.inputs_snapshot, ir.parent_version, ir.version = snap, int(ir.version), int(ir.version) + 1
        try:
            put_versioned(ir)
        except Exception as e:  # noqa: BLE001 — renamed on Hevy, not stamped: the next run re-renames (no second prefix) and stamps
            left.append({"routine_id": ir.routine_id, "reason": f"renamed, not recorded ({type(e).__name__})"})
            continue
        archived.append({"routine_id": ir.routine_id, "hevy_routine_id": ir.hevy_routine_id, "workout_date": day})
    return {"window": {"start": start, "end": today}, "candidates": len(pushed), "archived": archived, "left": left}
