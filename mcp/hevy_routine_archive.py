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


def action_archive(args: dict[str, Any], make_resolver, ensure_folder) -> dict[str, Any]:
    """Archive (rename) one routine. `make_resolver` / `ensure_folder` are the tool module's, passed in so the
    tool's seams (and their tests) stay where they are."""
    routine_id = args.get("routine_id")
    if not routine_id:
        return mcp_error("archive requires explicit routine_id — no inferred intent", error_code="MISSING_ARG")
    from training import hevy_write_client as wc
    from training.hevy_compiler import MovementUnmappable, to_update_body
    from training.hevy_template_cache import MovementUnmappable as CatalogUnmappable
    from training.routine_repo import get_current, put_versioned

    ir = get_current(routine_id)
    if not ir:
        return mcp_error(f"routine_id={routine_id} not found", error_code="NOT_FOUND")
    if not ir.hevy_routine_id:
        return _archive_local_only(ir)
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
