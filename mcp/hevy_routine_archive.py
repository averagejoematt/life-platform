"""hevy_routine_archive.py — `manage_hevy_routine archive` (#6387; extracted from `mcp/tools_hevy_routine.py`, which
sits at the #1665 size ratchet's ceiling — the ratchet's instruction is extract, don't raise the cap).

Hevy has no DELETE and no folder move (`folder_id` is create-only; `to_update_body` omits it), so archiving is a
RENAME: `[archived <day>] <the title Hevy shows>`. Three defects, one order of operations (#6387):

  * it resolved movements with the raw catalog `resolve_movement`, which raises `MovementUnmappable` on every
    `tmpl:<id>` key a `draft_custom` routine carries — so archiving a chat-built routine crashed;
  * it renamed from `ir.title`, the draft PLACEHOLDER (`Push — 2026-11-15`), not the rendered title on his phone;
  * it stored `hevy_folder_id` = the Archive folder although nothing moved, so the record lied about where it was.

Now: read the live routine BEFORE any side effect; rename; only then ensure the Archive folder exists for the hand-drag;
never record a folder that the routine is not in. Since #6474 (2026-12-13) the rename is TITLE-ONLY — the PUT body is
the live routine with only its title changed, so nothing is compiled and no movement is resolved at all (`_rename_on_hevy`).

#6476: and the routine's unpushed generator siblings (same date + archetype) are archived with it — a live floor left
behind read as an owner routine and made the nightly pre-draft skip the date (`_archive_siblings`).

#6474 ux-9 (owner ruling 2026-12-12): a routine he PERFORMED is renamed out of his list by the nightly pre-draft
(`auto_archive_performed`) through the same rename (`_rename_on_hevy`). It is not recorded `archived` — that status means a
plan withdrawn — but stamped `inputs_snapshot["archived_on_hevy"]`, because a performed routine is the plan he got.

#6474 (live run 2026-12-13: 5 of 5 performed routines refused HEVY_CONFLICT): Hevy offers "update routine" after every
workout, so a performed routine has almost always been edited in the app. A compiled rename either overwrites that edit or
(guarded) refuses it; the title-only rename keeps it, byte for byte, and refuses only an edit made DURING the rename.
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


def _rename_on_hevy(ir: Any, readback: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The rename itself, shared by `action_archive` and `auto_archive_performed` — a TITLE-ONLY change (#6474).

    Read the live routine; build the PUT body from THAT body with only the title changed (`title_only_update_body`); PUT it
    under a strict guard (`update_title_only`: refused if the routine's `updated_at` moved since the read); read it back and
    require that only the title changed (`verify_title_only`). Nothing is compiled: the 2026-12-13 run refused all 5
    performed routines with HEVY_CONFLICT because the rename compiled the platform's IR, and every one had been updated in
    the app after the workout (Hevy's "update routine" prompt) — an archive must keep his in-app version, not refuse it or
    overwrite it. The callers keep their `make_resolver` argument (their seam; nothing here compiles). The compile path's
    own guard (`manage_hevy_routine` commit/push, `update_routine_with_guard`) is untouched.

    None once the readback shows the rename (or the live title already carries the prefix — an archived routine is a
    no-op, no PUT); ``ir.title`` then carries the title Hevy shows, and nothing is persisted here. Otherwise the mcp_error
    to return, with nothing changed on Hevy beyond what the error names.

    #6474 (live run 2026-12-13: 5 renames landed, all 5 reported unverified, and the log said only "rename refused"): every
    error carries `detail` — the failing comparison by field NAME (`verify_title_only`'s reason), never a value, since it
    reaches the HEVY_AUTO_ARCHIVE log line. A verified rename fills `readback` (when given) with what Hevy rewrote that the
    check tolerated or did not compare, also by name."""
    import urllib.error

    from training import hevy_write_client as wc
    from training.hevy_compiler import title_only_update_body

    try:
        live = wc.routine_of(wc.get_routine(ir.hevy_routine_id))
    except Exception as e:  # noqa: BLE001 — no live routine, no rename: renaming from the placeholder is the #6387 bug
        return mcp_error(
            f"Could not read Hevy routine {ir.hevy_routine_id} to rename it ({type(e).__name__}: {e})",
            error_code="HEVY_RETRYABLE",
            detail=_detail(f"read before rename failed ({type(e).__name__})"),
        )
    live_title = str(live.get("title") or "")
    if live_title.strip().startswith(ARCHIVED_PREFIX):
        ir.title = live_title.strip()  # already renamed (a re-run, or a rename that landed unrecorded): no write
        return None
    # read through the module at call time: the archive day is a clock read (#4848), and a name bound at import ignores a frozen clock
    new_title = archived_title(live_title, ir.title or ir.archetype, pacific_time.pacific_today())
    body = title_only_update_body(live, new_title)
    try:
        wc.update_title_only(ir.hevy_routine_id, body, live)
    except wc.HevyConflict as e:
        return mcp_error(
            f"Hevy routine changed while it was being renamed — refusing to overwrite it. {e}",
            error_code="HEVY_CONFLICT",
            detail=_detail(e),
        )
    except wc.HevyWriteUnverified as e:
        return mcp_error(f"Hevy did not confirm the rename: {e}", error_code="HEVY_WRITE_UNVERIFIED", detail=_detail(e))
    except wc.HevyRetryable as e:
        return mcp_error(f"Hevy did not confirm the rename: {e}", error_code="HEVY_RETRYABLE", detail=_detail(e))
    except urllib.error.HTTPError as e:  # a definite 4xx: Hevy's own words name the field (the commit path's handling)
        try:
            said = (e.read() or b"").decode("utf-8", errors="replace")[:1000]
        except Exception:  # noqa: BLE001
            said = ""
        return mcp_error(
            f"Hevy rejected the rename of {ir.hevy_routine_id} — HTTP {e.code}. Response body: {said or '(empty)'}",
            error_code="HEVY_BAD_REQUEST",
            detail=_detail(f"HTTP {e.code} on the rename PUT"),  # Hevy's body stays in the message, off the log line
        )
    # #6474 eng-13: a 200 is Hevy agreeing it received a request, not evidence of state (#3718). Read it back: the title is
    # the new one and NOTHING else differs from the routine the body was built from. Nothing is recorded on an unverified
    # rename; re-running is safe (an already-prefixed title is a no-op).
    check = wc.verify_title_only(ir.hevy_routine_id, live, new_title)
    if not check.get("verified"):
        return mcp_error(
            f"Hevy acknowledged the rename of {ir.hevy_routine_id} but a readback does not show a title-only change "
            f"({check.get('reason')}). Nothing was recorded as archived — re-run archive.",
            error_code="HEVY_WRITE_UNVERIFIED",
            detail=_detail(f"readback: {check.get('reason')}"),
        )
    ir.title = check.get("title") or new_title  # the title Hevy shows (it may re-space it)
    if readback is not None:
        readback.update({k: check[k] for k in ("tolerated", "unchecked") if check.get(k)})
    # The record's `hevy_updated_at` is the compile guard's "Hevy holds OUR version" stamp. It advances only when Hevy held
    # our version before the rename (no in-app edit since the push); after a title-only rename of HIS edit it stays, so a
    # later compiled push of this routine still meets the guard instead of overwriting that edit.
    if ir.hevy_updated_at and str(live.get("updated_at") or "") == str(ir.hevy_updated_at):
        ir.hevy_updated_at = check.get("updated_at") or ir.hevy_updated_at
    return None


DETAIL_MAX_CHARS = 300


def _detail(what: Any) -> str:
    """The value-free one-liner an archive error carries into `left[].detail` and the log line (#6474)."""
    return str(what)[:DETAIL_MAX_CHARS]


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
    readback: dict[str, Any] = {}
    err = _rename_on_hevy(ir, readback)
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
        **({"readback": readback} if readback else {}),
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
    2026-12-12). The rename is `action_archive`'s (`_rename_on_hevy`: the live body, title-only PUT, readback); the record keeps its
    status, gains `inputs_snapshot[PERFORMED_KEY]`, and is the routine's next version. His in-app edits after the workout are
    kept (the PUT body is the live routine). A refusal (an edit made between the read and the PUT, an unreadable routine,
    an unverified PUT) is named under `left` and nothing is recorded, so the next run tries again.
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
        readback: dict[str, Any] = {}
        err = _rename_on_hevy(ir, readback)
        if err:  # #6474: `detail` names the failing check (field names, never values) — the 2026-12-13 log had only the code
            left.append(
                {"routine_id": ir.routine_id, "reason": "rename refused", "error_code": err.get("error_code"), "detail": err.get("detail")}
            )
            continue
        snap = dict(getattr(ir, "inputs_snapshot", None) or {})
        snap[PERFORMED_KEY] = {"at": run_at, "workout_date": day, "title": ir.title, "by": "hevy_routine_archive.auto_archive_performed"}
        ir.inputs_snapshot, ir.parent_version, ir.version = snap, int(ir.version), int(ir.version) + 1
        try:
            put_versioned(ir)
        except Exception as e:  # noqa: BLE001 — renamed on Hevy, not stamped: the next run re-renames (no second prefix) and stamps
            left.append({"routine_id": ir.routine_id, "reason": f"renamed, not recorded ({type(e).__name__})"})
            continue
        archived.append(
            {
                "routine_id": ir.routine_id,
                "hevy_routine_id": ir.hevy_routine_id,
                "workout_date": day,
                **({"readback": readback} if readback else {}),
            }
        )
    return {"window": {"start": start, "end": today}, "candidates": len(pushed), "archived": archived, "left": left}
