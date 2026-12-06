"""live_commitments.py — the week commitments the live draft is held to BY CONSTRUCTION (#6428, #6459).

WHY THIS EXISTS

The commit gate (`week_commitments.commit_refusal`, called from `manage_hevy_routine commit`) judges the program WEEK — the
routines committed this week, the draft in hand, the plan for the rest — on the charter's weekly commitments: the side/rear-delt
band, the kettlebell slot, carries, single-leg, corrective work, the free-weight compounds. The live engine drafted without
reading that gate, so on about ten of eleven nights (2026-11-16 .. 11-30) its own draft was refused and the chat rebuilt the
routine (`draft_custom`): the band one set short after the press trade took a lateral-raise set, the kettlebell slot removed by
the live plan, a reverse fly trimmed for MAV. #6428 fixed one of those paths (the weekly plan's surplus step, `allows`).

ONE RULE, TWO READERS. Nothing here restates a commitment: every judgement is `week_commitments.week_record` — the function
`commit_refusal` refuses on — over a stand-in for this morning's draft (`_draft`), with the week's routines read the way the
gate reads them (`week_routines`, ONE patch point). `hold` runs inside the live session fit (`live_session.for_live_draft`):

  1. RESTORE — a template exposure of this morning that a live pass dropped (the plan's kettlebell-slot removal, a trim) comes
     back when it cures a blocking row and is servable (no locked gate, not `not_for_you_now`). Said: `commitment (live): …`.
  2. SIZE — the side/rear-delt band short of its floor grows this morning's band members one set at a time (the slot cap
     holds; a member the fatigue model reduced on a strained read is never grown back — that reduction is sanctioned, and the
     pre-draft's commit check records the refusal it causes as such); over its ceiling, it trims them. Said.
  3. PROTECT — each exposure is stamped `live_protected`: the fewest working sets the week still passes with (a cumulative
     greedy over the gate's own predicate; monotone, so any trim that keeps every stamp keeps the verdict). The session set
     ceiling (`live_volume.fit_sets`) and the 75-minute fit (`live_volume.time_fit`) never take an exposure under its stamp.

`hold` runs twice: right after the plan's share (restore only — a restored slot then goes through every live pass: equipment,
pain, novelty, effort) and after the fatigue model (restore, size, stamp). A slot it restored carries `live_kept`; the stacking
limit (`live_program.avoid_stacking`) never drops it — on the lower-volume morning the kettlebell slot is the third
spine-loading lift, and the commit gate refuses the week without it (owner ruling 2026-12-02 on #6459, "keep the KB slot",
superseding rulings #2/#6/#7 and the third red team's no-exemption line for this slot only). A short week (`week_skip`: 1-4 mornings) is not held: the gate reads the template for every role the week
skips, which is not the week served, and ruling 3 holds a short week's delts and arms at MEV — the pre-draft's commit check
names what the gate then refuses. A strained day restores no movement new to him (fix round 12's rule wins; the gate's
refusal is then named). A deload day (the owner's recorded word) is not held — said. A week the gate cannot read
(no rotation record, no catalog) is left alone. A failed routine read judges the week as this draft + the plan, named. Never
raises: a failure leaves the draft as it was and says so.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any

PROTECT = "live_protected"
LINE = "commitment (live)"
BAND_ID = "side_rear_delt_band"


def _served(rows: list[dict[str, Any]], minus: dict[str, Any] | None = None, sets_off: int = 0) -> list[dict[str, Any]]:
    return [{"key": str(x.get("key")), "sets": int(x["sets"]) - (int(sets_off) if x is minus else 0)} for x in rows]


def allows(r: dict[str, Any], rows: list[dict[str, Any]], sets_off: int) -> bool:
    """Owner ruling 2026-11-29 ("keep the rear-delt slot"; "Band wins, 19 is fine"): the weekly plan's surplus step never takes a
    side/rear-delt set the charter's week commitment needs. #6459: read through the gate's own band reading
    (`week_commitments.band_row`) — a slot whose sets do not move the band is not a member and may give. Fail-open on an
    unread band."""
    try:
        from training import week_commitments as wc

        before, after = wc.band_row(_served(rows)), wc.band_row(_served(rows, r, sets_off))
    except Exception:  # noqa: BLE001
        return True
    if not before or not after or after["member_sets"] == before["member_sets"]:
        return True
    return all(n >= int(after["band"][0]) for n in after["member_sets"])


def kb_slot_needed(lib: Any) -> bool:
    """#6459: the kettlebell slot stays in the live plan while the week's kettlebell commitment BLOCKS a week without one
    (`week_floors.kettlebell_enforced`, the gate's own switch: the library approved). Rulings #2/#6/#7 removed it under live and
    the gate then refused every lower-volume week (11-17, 11-24); the owner ruling 2026-12-02 on #6459 ("keep the KB slot")
    supersedes that removal while the switch is on. Off the switch, the removal stands. Fail-open: False."""
    try:
        from training import week_floors

        return bool(week_floors.kettlebell_enforced(None, week_floors.library_status(data=lib)))
    except Exception:  # noqa: BLE001
        return False


def week_routines(day: str | None) -> list[Any]:
    """The routines around `day` exactly as the commit gate reads them (`week_commitments._routines_around`). ONE patch point
    (tests, the offline sample-week harness). Raises — `read_week` names the failure."""
    from training import week_commitments as wc

    return wc._routines_around(day, None)


def read_week(day: str | None) -> tuple[list[Any], str | None]:
    """(routines, read error) — a failed read is the plan + this draft, named, never assumed empty in silence."""
    try:
        return list(week_routines(day)), None
    except Exception as e:  # noqa: BLE001
        return [], f"{type(e).__name__}: {e}"[:200]


def _slot(e: dict[str, Any]) -> str:
    return str(e.get("slot") or e.get("pattern") or e.get("movement_key"))


def _draft(exposures: list[dict[str, Any]], counts: list[int], rx: dict[str, Any], rotation: Any, day: str) -> Any:
    """A stand-in routine IR for this morning: what `week_record` reads off a draft (its rotation, calendar and exercises)."""
    pos = (rotation or {}).get("position") or {}
    cal = {"block": pos.get("block"), "week": pos.get("week"), "session_role": rx.get("session_role")}
    ex = [
        SimpleNamespace(movement_key=str(e.get("movement_key")), sets=[SimpleNamespace(type="normal") for _ in range(n)])
        for e, n in zip(exposures, counts)
        if n and e.get("movement_key")
    ]
    snap = {"rotation": rotation, "calendar": cal}
    return SimpleNamespace(
        routine_id=None, target_date=day, variant="ideal", source_action="cron_generated", inputs_snapshot=snap, exercises=ex
    )


def _judge(rx: dict[str, Any], rotation: Any, day: str, ctx: dict[str, Any], routines: list[Any]) -> Any:
    """`(exposures, counts) -> week record`: `week_commitments.week_record` with the library and the private overlay read once
    (the overlay the session fit already read — `selection_engine.load_overlay_failsoft`, the gate's own read)."""
    from training import selection_engine as se, week_commitments as wc, week_floors

    lib, catalog = week_floors.library(), ctx["catalog"]
    overlay = ctx["overlay"] if "overlay" in ctx else se.load_overlay_failsoft()

    def judge(exposures: list[dict[str, Any]], counts: list[int]) -> dict[str, Any]:
        return wc.week_record(_draft(exposures, counts, rx, rotation, day), routines, catalog, library=lib, overlay=overlay)

    return judge


def _counts(exposures: list[dict[str, Any]]) -> list[int]:
    return [len(e.get("sets") or []) for e in exposures]


def _blocking(rec: dict[str, Any]) -> set[str]:
    return set(rec.get("blocking") or [])


def _title(key: Any, catalog: dict[str, Any]) -> str:
    return str((catalog.get(str(key)) or {}).get("title") or key)


def _ledger(rec: dict[str, Any], row_id: str) -> str:
    return next((str(r.get("ledger")) for r in rec.get("rows") or [] if r.get("id") == row_id), row_id)


def _restore(out: dict, rx: dict, judge: Any, rec: dict, ctx: dict) -> tuple[dict, list[str]]:
    """Step 1: a dropped template exposure that cures a blocking row (and adds none) comes back, servable only."""
    from training import live_session, live_settings

    lines: list[str] = []
    hi = int(live_settings.value("slot_max_sets"))
    for e in rx.get("exposures") or []:
        if not _blocking(rec):
            break
        present = {_slot(x) for x in out["exposures"]} | {str(x.get("movement_key")) for x in out["exposures"]}
        key = e.get("movement_key")
        if not key or e.get("kind") == "anchor" or _slot(e) in present or str(key) in present or live_session._servable(str(key), ctx):
            continue
        if ctx.get("no_new") and _new_to_him(str(key), ctx):
            why = ctx.get("no_new_why") or "a strained day"  # #6502: or the layoff ladder's hold rung
            lines.append(f"{LINE}: not kept {_title(key, ctx['catalog'])} — {why} introduces no movement new to you")
            continue
        back = copy.deepcopy(e)
        if back.get("intensity") != "carry":
            back["sets"] = list(back.get("sets") or [])[:hi]
        trial = out["exposures"] + [back]
        after = judge(trial, _counts(trial))
        cured = _blocking(rec) - _blocking(after)
        if cured and _blocking(after) < _blocking(rec):
            back["live_kept"] = sorted(cured)
            out["exposures"].insert(_place(out["exposures"], rx["exposures"], e), back)
            lines.append(
                f"{LINE}: kept {_title(key, ctx['catalog'])} {len(back['sets'])} sets — the week's {', '.join(sorted(cured))} "
                f"commitment needs it ({'; '.join(_ledger(rec, c) for c in sorted(cured))})"
            )
            rec = after
    return rec, lines


def _place(exposures: list[dict[str, Any]], template: list[dict[str, Any]], e: dict[str, Any]) -> int:
    """Where a restored exposure goes: after the last exposure that comes before it in the template (its own place)."""
    before = {_slot(t) for t in template[: template.index(e)]}
    return max((i + 1 for i, x in enumerate(exposures) if _slot(x) in before), default=0)


def _new_to_him(key: str, ctx: dict[str, Any]) -> bool:
    """No set logged under its template before this week (`ctx["logged_tids"]`, the session fit's own reading)."""
    from training import live_load

    tid = live_load.tid_of(key, ctx["catalog"], ctx.get("lib"), ctx.get("idx"))
    return bool(tid) and tid not in (ctx.get("logged_tids") or frozenset())


def _band(rec: dict[str, Any]) -> tuple[int, int, int] | None:
    row = next((r for r in rec.get("rows") or [] if r.get("id") == BAND_ID), None)
    if not row or not row.get("member_sets") or not row.get("band"):
        return None
    return int(min(row["member_sets"])), int(row["band"][0]), int(row["band"][1])


def _size(out: dict, judge: Any, rec: dict, ctx: dict) -> tuple[dict, list[str]]:
    """Step 2: the side/rear-delt band, read off the gate's own row, sized on this morning's members (a member is an exposure
    whose sets move the band — `week_commitments.band_row`, never a list of our own)."""
    from training import live_settings, week_commitments as wc

    lo_sets, hi_sets = int(live_settings.value("slot_min_sets")), int(live_settings.value("slot_max_sets"))
    ex = out["exposures"]
    members = [
        e
        for e in ex
        if e.get("kind") != "anchor"
        and ((wc.band_row([{"key": str(e.get("movement_key")), "sets": 1}]) or {}).get("member_sets") or [0])[0]
    ]
    before = {id(e): len(e["sets"]) for e in members}
    for _ in range(12):
        band = _band(rec)
        if BAND_ID not in _blocking(rec) or band is None:
            break
        n, lo, hi = band
        grow = n < lo
        # a set the fatigue model took (`live_reduced`, a strained read) is a sanctioned reduction — never grown back here
        pool = [e for e in members if (len(e["sets"]) < hi_sets and not e.get("live_reduced") if grow else len(e["sets"]) > lo_sets)]
        if not pool:
            break
        e = min(pool, key=lambda x: (len(x["sets"]), ex.index(x))) if grow else max(pool, key=lambda x: (len(x["sets"]), ex.index(x)))
        e["sets"] = list(e["sets"]) + [dict(e["sets"][-1])] if grow else list(e["sets"])[:-1]
        rec = judge(ex, _counts(ex))
    lines = [
        f"{LINE}: {_title(e.get('movement_key'), ctx['catalog'])} {before[id(e)]} -> {len(e['sets'])} sets — the side/rear-delt "
        f"week band ({_ledger(rec, BAND_ID)})"
        for e in members
        if len(e["sets"]) != before[id(e)]
    ]
    return rec, lines


def _protect(out: dict, judge: Any, rec: dict) -> None:
    """Step 3: `live_protected` = the fewest working sets each exposure may keep with the week no worse (a cumulative greedy
    over the gate's predicate, the latest-listed first — the order the trims take). 0 stamps nothing."""
    from training import live_settings

    lo = int(live_settings.value("slot_min_sets"))
    ex = out["exposures"]
    base = _blocking(rec)
    counts = _counts(ex)
    for i in reversed(range(len(ex))):
        if ex[i].get("kind") == "anchor":
            continue
        while counts[i]:
            trial = list(counts)
            trial[i] = counts[i] - 1 if counts[i] - 1 >= lo else 0
            if not _blocking(judge(ex, trial)) <= base:
                break
            counts[i] = trial[i]
        if counts[i]:
            ex[i][PROTECT] = counts[i]


def hold(out: dict[str, Any], rx: dict[str, Any], rotation: Any, ctx: dict[str, Any] | None, protect: bool = True) -> list[str]:
    """IN PLACE on `out` (this morning's live prescription; `rx` the template as the rotation serves it, before any live pass):
    restore, size and (with `protect`) stamp, by the commit gate's own week record. Returns the lines. Never raises."""
    if ctx is None or ctx.get("week_skip"):
        return []  # a short week: the gate reads the template for every role it skips; ruling 3 holds its delts and arms at MEV
    if rx.get("deload") or out.get("deload"):
        return [f"{LINE}: not held on a deload day (the owner's recorded word) — the commit gate judges the week as drafted"]
    try:
        day = str(ctx.get("target_date") or "")
        routines, err = ctx["week_routines"] if "week_routines" in ctx else read_week(day)
        ctx["week_routines"] = (routines, err)
        judge = _judge(rx, rotation, day, ctx, routines)
        rec = judge(out["exposures"], _counts(out["exposures"]))
        if rec.get("verdict") not in ("pass", "fail"):
            return []
        rec, lines = _restore(out, rx, judge, rec, ctx)
        rec, more = _size(out, judge, rec, ctx)
        lines += more
        if protect:
            _protect(out, judge, rec)
        if _blocking(rec):
            lines.append(f"{LINE}: the week still misses {', '.join(sorted(_blocking(rec)))} — nothing on this morning can carry it")
        return lines + ([f"{LINE}: the week's routines were not read ({err}) — judged as this draft + the plan"] if err else [])
    except Exception as e:  # noqa: BLE001 — the hold never blocks a draft; the commit gate still judges it
        return [f"{LINE}: not checked ({type(e).__name__}: {e})"[:300]]
