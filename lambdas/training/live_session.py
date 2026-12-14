"""live_session.py — the session-level half of the LIVE policy (#5861 L6): what the drafted session itself must respect
once the exercise library is `approved` (`selection_engine.mode() == "live"`). In shadow every function here returns its
input untouched, before reading anything (tests/test_no_live_change_5861_l6.py proves the served drafts byte-identical).

WHY IT EXISTS. The integrated engine was run over synthetic sample weeks (scripts/sample_weeks_5861.py) and inspected like a
coach would. Four things the selection engine cannot see — it ranks accessory slots, like for like — broke the session:

  1. EQUIPMENT AND PAIN ON EVERY EXPOSURE. The selection excludes an unavailable or pain-flagged movement from an accessory
     slot, but an ANCHOR is resolved by `program_structure` from its catalog list, and a slot with no eligible candidate
     falls back to the template's accessory: both could prescribe a machine the gym lacks or the press his pain note named.
     Here every exposure is checked against the library's home_gym availability (`selection_engine.availability`) and the
     #5806 pain class (`selection_engine.pain_exclusion`): an anchor takes the next member of its pattern that is available,
     pain-free and prescribable; an accessory takes the slot's first usable selection fallback; with neither the exposure is
     SKIPPED and said so — never an impossible or painful prescription, never a filler.
  2. ONE GRADED REDUCER. Today a red readiness tier (or an ACWR "high") drops EVERY accessory (`_autoreg_multiplier` 0.6).
     Both are HR-derived (Whoop recovery, Whoop strain), and HR is not effort evidence until a post-regime baseline exists
     (owner ruling); a red week stripped the aesthetic day to one press set and left every muscle under its MEV. Under live
     the fatigue model is the one reducer: readiness and ACWR are ONE vote among its independent strain signals (sleep, cardio
     load, weekly sets, the one performance read), and two or more take accessory sets off in steps, anchors held.
  3. THE 75-MINUTE CEILING ON THE ROUTINE AS WRITTEN. The prescription is fitted to the ceiling before the warm-up pass, which
     adds a "find the load" set to every movement with no recent load — so a session with new accessories ran ~80 minutes.
     Here the routine's own minutes (`session_shape.routine_minutes`, warm-ups as written) are fitted: accessories go,
     last-listed first; anchors never (the charter's rule, `trim_to_time`).
  4. ONE STORY. The rotation's pool lines ("rotated: X -> Y") describe the #5075 pools the live selection replaced; under live
     only the selection's own lines are kept, and every live change (a fatigue reduction, a skipped or swapped exposure, a
     time trim) is written into the rationale and onto the first lift's Hevy note.

Every rule here is a heuristic over existing owner rulings (75-minute ceiling, accessories first, anchors never cut, the pain
class, home_gym availability); none is a new number.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from typing import Any

ISSUE = "#5861"
MODE_LIVE = "live"
MARK = "live_session"
"""The prescription key that says this draft ran the live session fit (absent in shadow, so every later hook is a no-op)."""
POOL_LINE_PREFIXES = ("rotated:", "held:")
GRADED_MARK = "live: one HR-derived vote"
"""The rationale words a live draft writes when readiness/ACWR reached the drop line; `routine_title.format_why_note` reads
them so the WHY line never says "deloading today" for a session the fatigue model only trimmed."""
SKILL_CEILING = 2  # the week grid's accessory ceiling (#4080); the four core anchor families resolve at the ruling's own


def is_live(rotation: dict[str, Any] | None) -> bool:
    return ((rotation or {}).get("selection") or {}).get("mode") == MODE_LIVE


# ── 1. equipment and pain on every exposure ──────────────────────────────────
STRESS_ORDER = {"low": 0, "moderate": 1, "high": 2}
JOINTS = ("shoulder", "elbow", "wrist", "spinal_load", "shear", "knee", "hip")  # #5861 FIX4: knee + hip (the pain map)
NOT_LIFTS = ("duration", "distance_duration", "short_distance_weight", "weight_duration", "floors_duration", "steps_duration")


def _deload_records(inputs: Any) -> list[dict[str, Any]]:
    # #6100: every production writer leaves `deload_records` None ("None = read it here") and the generator's sequence read
    # keeps its records local, so the excusal reads them itself, fail-soft ([] when unreadable — nothing excused, no cut).
    got = getattr(inputs, "deload_records", None)
    if got is not None:
        return got
    from training import deload_word

    return deload_word.load_records_failsoft()


def _entry(key: str | None, ctx: dict[str, Any]) -> dict[str, Any] | None:
    lid = ctx["idx"]["to_lib"].get(str(key)) if key else None
    return (ctx["lib"].get("movements") or {}).get(lid) if lid else None


def _blocked(key: str | None, ctx: dict[str, Any], anchor: bool) -> tuple[str, str] | None:
    """(code, why) when `key` can't be prescribed today — `equipment` (home_gym: the ONE answer, `equipment_access`, #6379),
    `pain` (a #5806 pain-class note) or, on an anchor, `discomfort` (two discomfort-class notes in 14 days: an accessory's own
    discomfort is the selection's call) — else None. A movement the library can't place is judged by the charter list alone."""
    from training import equipment_access, fresh_pain

    if not key or key not in ctx["catalog"]:
        return ("catalog", "not in the movement catalog")
    why = equipment_access.for_ctx(key, ctx)
    if why:
        return ("equipment", why)
    entry = _entry(key, ctx)
    if entry is None:
        return None
    why = fresh_pain.exclusion(entry, ctx["overlay"])  # #6467: a fresh note-layer pain note, or the classed overlay
    from training.live_safety import blocked_pain_is_mild

    if why and not blocked_pain_is_mild(entry, ctx):  # #5861 FIX4: a mild (<= 3/10, not sharp) note keeps the lift, lighter
        return ("pain", why)
    if anchor and str(entry.get("template_id") or "").upper() in ctx["discomfort"]:
        return ("discomfort", "two discomfort-class notes on it inside 14 days (fatigue_model, heuristic)")
    return None


def _worst_joint(entry: dict[str, Any] | None) -> tuple[str, int] | None:
    stress = (entry or {}).get("joint_stress") or {}
    known = [(j, STRESS_ORDER[str(stress.get(j))]) for j in JOINTS if str(stress.get(j)) in STRESS_ORDER]
    return max(known, key=lambda x: x[1]) if known else None


def _anchor_candidates(e: dict[str, Any], ctx: dict[str, Any], role: str | None) -> list[str]:
    """The role's own pinned members for the pattern (`anchor_keys`), else the pattern's listed members (moderate members
    first on a moderate exposure), then every catalog movement of that anchor family, best strength-then-hypertrophy rating
    first — the order the anchor lists themselves encode."""
    from training import program_structure as ps

    a = ps.ANCHORS.get(str(e.get("pattern"))) or {}
    pinned = list(((ps.SESSION_TEMPLATES.get(str(role)) or {}).get("anchor_keys") or {}).get(str(e.get("pattern"))) or [])
    keys = list(a.get("moderate_catalog_keys") or []) if e.get("intensity") == "moderate" else []
    keys = pinned + keys + list(a.get("catalog_keys") or [])
    rank = {t: i for i, t in enumerate("SABCD")}

    def tier(k: str) -> tuple[int, int, str]:
        r = (_entry(k, ctx) or {}).get("ratings") or {}
        return (rank.get(str((r.get("strength") or {}).get("tier")), 9), rank.get(str((r.get("hypertrophy") or {}).get("tier")), 9), k)

    family = sorted((k for k, c in ctx["catalog"].items() if c.get("anchor_family") == e.get("pattern")), key=tier)
    return list(dict.fromkeys(keys + family))


def _slot_fallbacks(e: dict[str, Any], rotation: dict[str, Any]) -> list[str]:
    sel = (rotation.get("selection") or {}).get("slots") or []
    role = ((rotation.get("slots") or [{}])[0]).get("role")
    hit: dict[str, Any] = next((s for s in sel if s.get("role") == role and s.get("incumbent") == e.get("slot")), {})
    return [str(f["catalog_key"]) for f in hit.get("fallbacks") or [] if f.get("catalog_key")]


def _replacement(
    e: dict[str, Any],
    code: str,
    ctx: dict[str, Any],
    rotation: dict[str, Any],
    taken: set[str],
    limit: tuple[str, int] | None = None,
    unilateral: bool = False,
) -> str | None:
    """The first usable replacement: for an anchor its pattern's members (`_anchor_candidates`) at the ceiling the anchor
    resolves at (the #4080 exemption for the four core families only); for an accessory the slot's selection fallbacks.
    After a PAIN or DISCOMFORT flag the replacement must load the flagged movement's worst joint strictly less (the library's
    joint-stress ratings) — another press with the same shoulder stress is not an answer to a shoulder pain note. `limit`
    (live_program: a joint flag, axial stacking) caps one joint below a stress level; `unilateral` prefers a unilateral member
    (a single-leg slot stays single-leg) before any other. Every replacement, whatever the code, passes THE equivalence rule
    against the movement it replaces (`swap_breaks`, #6019): the same purpose, function and stimulus and no added joint
    stress; with none the caller skips the exposure and says so — never an unrelated fill."""
    from training import program_conflicts

    anchor = e.get("kind") == "anchor"
    ruling = program_conflicts.ANCHOR_SKILL_CEILING_RULING
    exempt = anchor and e.get("pattern") in ruling["exempt_families"]
    ceiling = int(ruling["effective_ceiling"]) if exempt else ctx["ceiling"]
    worst = _worst_joint(_entry(e.get("movement_key"), ctx)) if code in ("pain", "discomfort") else limit
    if code == "pain":  # #5861 FIX4: the joint the pain NOTE names, when it names one the library rates
        from training.live_safety import pain_limit

        worst = pain_limit(_entry(e.get("movement_key"), ctx), ctx) or worst
    pool = _anchor_candidates(e, ctx, ctx.get("role")) if anchor else _slot_fallbacks(e, rotation)
    if not anchor:  # #5861 FIX3: then the library's same-pattern, same-muscle members (a banded curl for a garage leg curl)
        from training.live_balance import library_fallbacks

        pool = list(dict.fromkeys(pool + library_fallbacks(e, ctx)))
    if unilateral:
        uni = [k for k in pool if "unilateral" in (((_entry(k, ctx) or {}).get("objective_inputs") or {}).get("functional") or [])]
        pool = uni + [k for k in pool if k not in uni]
    for k in pool:
        c = ctx["catalog"].get(k) or {}
        if k in taken or int(c.get("skill_tier", 99)) > ceiling or c.get("hevy_type") in NOT_LIFTS:
            continue
        if worst and STRESS_ORDER.get(str(((_entry(k, ctx) or {}).get("joint_stress") or {}).get(worst[0])), 9) >= worst[1]:
            continue
        if swap_breaks(e.get("movement_key"), k, ctx):
            continue
        if _blocked(k, ctx, anchor) is None and _servable(k, ctx) is None:
            return k
    return None


def swap_breaks(old: str | None, new: str, ctx: dict[str, Any]) -> list[str]:
    """#6019: the clauses of THE equivalence rule (`library_integrity.substitution_problems`) that `new` breaks standing in
    for `old`, both catalog keys. Empty = the same slot purpose, function and stimulus, and no added joint stress, skill,
    impact or ballistic load. A movement the library does not hold breaks `function` (fail-closed: unjudged is unequal)."""
    from training import library_integrity as li

    to_lib = ctx["idx"]["to_lib"]
    return li.substitution_problems(ctx["lib"], str(to_lib.get(str(old)) or ""), str(to_lib.get(str(new)) or ""))


def _servable(key: str, ctx: dict[str, Any]) -> str | None:
    """A REPLACEMENT must also be servable the way the selection serves one: no locking gate (fail-closed here — the swap
    never opens a gate the selection has not) and no `not_for_you_now`. The served movement itself is never re-judged on these."""
    from training import selection_engine as se

    entry = _entry(key, ctx)
    if entry is None:
        return None
    return ("gate locked" if se.locked_gates(entry, ctx["lib"]) else None) or se.not_for_you_now(entry)


def fit_exposures(rx: dict[str, Any], rotation: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    """IN PLACE on `rx["exposures"]`: every exposure the gym can't serve or his pain note names is swapped (module doc 1) or
    skipped. Returns the rationale lines. Sets, reps, rest and the slot are kept; only the movement changes."""
    from training import pain_return

    lines: list[str] = []
    keep: list[dict[str, Any]] = []
    taken = {str(e.get("movement_key")) for e in rx["exposures"] if e.get("movement_key")}
    for e in rx["exposures"]:
        hit = _blocked(e.get("movement_key"), ctx, e.get("kind") == "anchor") if e.get("movement_key") else None
        if not hit:
            keep.append(e)
            continue
        code, why = hit
        old = e["movement_key"]
        if code in pain_return.FIT_CODES:  # #6469: kept out for pain — the draft records it (the per-lift return ramp reads it)
            pain_return.note(ctx, f"session fit: {code}", key=old)
        new = _replacement(e, code, ctx, rotation, taken)
        name = (ctx["catalog"].get(old) or {}).get("title") or old
        if not new and code == "equipment":  # a vertical pull keeps a vertical pull (VERTICAL_PULL_FALLBACK, heuristic; fail-closed)
            from training import live_week

            new = live_week.vertical_pull_fallback(e, ctx, taken)
            why = f"{why}; no pulldown — the first servable vertical pull (VERTICAL_PULL_FALLBACK, heuristic)" if new else why
        if new:
            taken.add(new)
            keep.append(e | {"movement_key": new, "template_id": None, "live_swap": {"from": old, "code": code}})
            lines.append(f"swapped (live): {name} -> {(ctx['catalog'].get(new) or {}).get('title') or new} — {code}: {why}")
        elif code == "discomfort":
            keep.append(e)
            lines.append(f"kept (live): {name} — {why}, but no member loads its joints less; the fatigue model weighs it")
        else:
            lines.append(
                f"skipped (live): {name} — {code}: {why}; "
                + (
                    "no usable same-purpose member of its pattern loads that joint less"
                    if code != "equipment"
                    else "no available member of its pattern serves the same purpose without more joint stress"
                )
                + " — nothing fills it"
            )
    rx["exposures"] = [{k: v for k, v in e.items() if not (k == "template_id" and v is None)} for e in keep]
    return lines


PAIN_UNVERIFIED = "the pain rule did not run, so the pain context is unverified"


def for_live_draft(
    rx: dict[str, Any],
    rotation: dict[str, Any] | None,
    inputs: Any,
    block_workouts: list[dict[str, Any]] | None,
    catalog_movements: dict[str, Any] | None = None,
    week: dict[str, Any] | None = None,
    set_cap: int | None = None,
) -> dict:
    """The draft path's live hook (`full_body_session._prescription`). In shadow: `rx` itself, nothing read. Never raises.
    Fix round 9's ONE pass, in order: the week's volume plan (`live_volume`: this morning's share, a short week's full-body
    composition), equipment and pain on every exposure, novelty (`live_load.mark_novelty`), the joint / stacking / lead-lift
    programming (`live_program.plan`), the systemic slump (`live_load.slump`), the fatigue model's one reducer, the set ceiling.
    `week`: the served day's week plan (`live_sequence.entry_week`, on the day entry); `set_cap` the session set ceiling."""
    if not is_live(rotation):
        return rx
    from training import fatigue_model, live_commitments, live_load, live_program, live_sequence, live_settings, live_volume

    out = copy.deepcopy(rx)
    lines: list[str] = []
    ctx: dict[str, Any] | None = None
    hold_all = None
    slump = None
    plan_rows: dict[str, float] = {}
    plan: dict[str, Any] = {}
    lib: dict[str, Any] = {}
    catalog = catalog_movements or {}
    try:
        from training import selection_engine as se

        lib = se.load_library_failsoft() or {}
        target = str(getattr(inputs, "target_date", "") or "")
        ctx, sig = pain_context(lib, catalog, block_workouts, target, rx.get("session_role"))
        ctx |= _week_ctx(week, inputs)
        from training import in_block_variant

        ctx["in_block"] = in_block_variant.performed_in_block(block_workouts, catalog, target)  # a guest anchor's variant
        mornings = int((week or {}).get("days") or 5)
        last = live_volume.last_trained(block_workouts, catalog, lib, target)  # the weekly memory (ties: longest ago first)
        monday = live_sequence.week_start(target)  # before this week only: the plan is the same for every morning of the week
        ctx["logged_tids"] = frozenset(
            str(x.get("template_id") or "").upper()
            for w in block_workouts or []
            if str(w.get("date") or str(w.get("sk") or "")[5:15])[:10] < monday
            for x in w.get("exercises") or []
            if x.get("sets")
        )
        ctx["no_new"] = fatigue_model.strained_inputs(inputs, block_workouts, lib)  # a high-fatigue day adds nothing new
        back = None if ctx["no_new"] else live_load.no_new_patterns(block_workouts, target)  # #6502: the ladder's hold rung too
        ctx["no_new"], ctx["no_new_why"] = bool(ctx["no_new"] or back), (back or {}).get("why") or "a strained day"
        plan = live_volume.week_plan(
            catalog,
            lib,
            mornings,
            last=last,
            overlay=ctx["overlay"],
            logged=ctx["logged_tids"],
            in_block=ctx["in_block"],
            variants=(rotation or {}).get("week_variants"),  # fix round 14: the plan counts the accessories the week serves
            set_cap=set_cap,
        )
        ctx["volume_plan"] = plan
        role_rows = [r for r in plan["rows"] if r["role"] == rx.get("session_role")]
        plan_rows = dict(live_volume._count(role_rows))
        lines += [str((week or {})["line"])] if (week or {}).get("line") else []
        if rx.get("session_role") == plan["week"]["roles"][0]:  # once a week, on its first morning
            lines += [str(plan["priority_line"])] if plan.get("priority_line") else []
            lines += [f"moved (live): {ln[len('moved: ') :]}" for ln in plan["lines"] if ln.startswith("moved: ")]
            lines += [f"abs (live): {ln[len('abs: ') :]}" for ln in plan["lines"] if ln.startswith("abs: ")]
            lines += [ln for ln in plan["lines"] if ln.startswith(live_volume.SHORT_HEAD)]  # owner ruling R1: said, never forced
        lines += live_volume.apply(out, ctx, plan)
        lines += live_commitments.hold(out, rx, rotation, ctx, protect=False)  # #6459: a slot the week commitment needs comes back
        lines += fit_exposures(out, rotation or {}, ctx) + _no_new_on_a_strained_day(out, rotation or {}, ctx)
        live_load.mark_novelty(out, ctx, block_workouts)
        lines += live_program.plan(out, rotation or {}, ctx, block_workouts)
        lines += _reps_follow_the_movement(out, ctx) + live_volume.pair_anchors(out, plan)
        tids = {live_load.tid_of(e.get("movement_key"), catalog, lib, ctx["idx"]) for e in out["exposures"]}
        anchors = _anchor_tids(catalog)
        rx_loads = _prescriptions(inputs, block_workouts, target, catalog)  # #6468 (owner ruling 1): what each routine prescribed
        hist = live_load.history(block_workouts, (tids | anchors) - {""}, _anchor_roles(catalog, ctx.get("in_block")), rx_loads)
        slump = live_load.slump(hist, anchors, fatigue_model.in_deficit(getattr(inputs, "weights_by_day", None)), target)
        if slump:
            hold_all = "slump week"
            lines += [f"slump (live): {slump['declining']} of {slump['judged']} anchors declining together — no load steps up"]
            held = live_volume.floor_slack(plan, str(rx.get("session_role") or ""))  # fix round 12: a ruled floor is not trimmed
            prio = {str(e.get("movement_key")) for e in out["exposures"] if live_volume._prio(e.get("movement_key"), catalog, lib, held)}
            lines += live_load.slump_trim(out, prio)
        _refit(out)
    except Exception as e:  # noqa: BLE001 — the live fit never blocks a draft
        # #6467 (owner ruling 2026-12-07): the pain rule ran inside the fit, so a void fit is an UNVERIFIED pain context — the
        # prescription's lifts stand, but no load steps up, and the draft says so (never a silently unrestricted prescription)
        lines.append(
            f"live session fit failed ({type(e).__name__}) — the prescription is unchanged; "
            f"held (live): no load steps up today — {PAIN_UNVERIFIED}"
        )
        hold_all = PAIN_UNVERIFIED
        out = copy.deepcopy(rx)
        sig, hist, slump, ctx = {}, {}, None, None  # the fit is void: nothing of it is read below
    before = [len(x["sets"]) for x in out["exposures"]]
    order = live_program.trim_order(surplus_first(catalog))
    out = fatigue_model.for_live_draft(out, rotation, inputs, block_workouts, trim_order=order, slump=slump)
    for x, n in zip(out["exposures"], before):
        if len(x["sets"]) < n:
            x["live_reduced"] = n - len(x["sets"])
    # #6459: the commit gate's week record holds the morning — restore, size, then stamp what no trim below may take
    lines += live_commitments.hold(out, rx, rotation, ctx) if ctx is not None else []
    fat = out.get("fatigue") or {}
    strained = fat.get("state") in ("strained", "overreached")
    if strained or fat.get("strain_signals"):
        # recovery-aware effort (fix round 12, `effort_targets`): ONE strain signal holds every compound at the hard-set line (RPE
        # 8: a heavy lift's last-set allowance goes) before isolation changes; two or more — a hold day, loads held — hold every
        # lift there. Never under it: an anchor's top set stays a hard set unless a deload is confirmed (the deload shape's own cap)
        for x in out["exposures"]:
            if strained or (x.get("intensity") != "carry" and x.get("live_cost") in ("high", "moderate")):  # a carry too, on a hold day
                x["live_effort"] = min(int(live_settings.value("first_back_rpe")), int(x.get("live_effort") or 99))
    slack = live_volume.floor_slack(plan, str(rx.get("session_role") or "")) if ctx is not None else {}
    lines += live_volume.fit_sets(out, set_cap, catalog, lib, slack)
    _refit(out)
    from training import session_shape

    for sid in session_shape.unpair_orphans(out["exposures"]):  # a pass above took one member of a pair: the other runs alone
        lines.append(f"unpaired (live): superset {sid} lost its partner — the remaining exercise runs alone with its own rest")
    if ctx is not None:
        from training import live_rulings

        lines += live_rulings.evidence_line(out, ctx)
    trends = {tid: str(v.get("trend")) for tid, v in (sig or {}).items()}
    from training import live_balance, live_week, pain_return

    skip = (ctx or {}).get("week_skip") or _week_ctx(week, inputs)["week_skip"]
    extra = {
        "aerobic": live_program.aerobic(inputs),
        "trends": trends,
        "symptom_tripwire": live_week.symptom_gate(
            getattr(inputs, "medical_stop_lines", None), block_workouts, getattr(inputs, "target_date", None)
        ),
        "conditioning_host": (
            live_volume.conditioning_host(plan) if ctx is not None else (week or {}).get("host") or live_balance.conditioning_host(skip)
        ),  # fix round 10: the morning with the most free minutes
        "week_skip": list(skip),
        "hist": hist,
        # #6015 a recorded deload; #6461 a red-band morning (the reader's `red_days`) — never a failed exposure at a held step
        "excused_days": live_load.excused_days(_deload_records(inputs), hist, getattr(inputs, "red_days", None)),
        "hold_all": hold_all,
        "layoff": (ctx or {}).get("layoff"),
        # #6469: what this draft kept out for pain (None: the fit did not run), and the history the return ramp reads
        pain_return.SNAPSHOT_KEY: pain_return.record(ctx),
        "pain_history": pain_return.history_for(inputs, str(getattr(inputs, "target_date", "") or ""), block_workouts, hist, ctx),
        "no_new_why": (ctx or {}).get("no_new_why"),  # #6502: what the no-new switch was for (a strained day, the hold rung)
        "plan_rows": plan_rows if ctx is not None else {},
        "floor_slack": slack,
    }
    from training import live_rulings

    rate = live_rulings.rate_line(inputs, out.get("fatigue"), out.get("session_role"))
    out[MARK] = {"issue": ISSUE, "lines": lines + ([rate] if rate else []), **extra}
    return out


def pain_context(
    lib: dict[str, Any], catalog: dict[str, Any], block_workouts: list[dict[str, Any]] | None, target: str, role: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(ctx, the fatigue model's per-template signals): the context the pain rule and the session fit read — the library join,
    the private overlay (the #5806 pain class), the repeated-discomfort and light-discomfort templates (`fatigue_model`), the
    mild-pain templates and each template's latest note (`live_safety`). ONE builder for the engine draft (`for_live_draft`)
    and the chat's draft (`live_custom`, #6460), so both read a pain note the same way. #6467: the FRESH pain read
    (`fresh_pain.read` — the note layer's records, the joints critic's window, the owner's dismissals) rides on the overlay
    copy every pain exclusion reads, its notes on `pain_notes` / `mild_pain`, its unread templates on `fresh_pain`."""
    from training import fatigue_model, fresh_pain, live_pain, live_safety, selection_engine as se

    fresh = fresh_pain.read(block_workouts, target, catalog=catalog)
    overlay, fresh["overlay"] = fresh_pain.overlay_state(se.load_overlay_failsoft)  # #6467: a FAILED overlay load is not "no tags"
    sig: dict[str, Any] = fatigue_model.movement_signals(block_workouts, as_of=target, signals=fresh["signals"]) if block_workouts else {}
    n_hurt = fatigue_model.THRESHOLDS["discomfort_sessions"]["value"]
    hurts = {tid for tid, v in sig.items() if v.get("discomfort_sessions", 0) >= n_hurt} - live_pain.low_discomfort(block_workouts)
    light = {tid for tid, v in sig.items() if v.get("light_sessions", 0) + v.get("discomfort_sessions", 0) >= n_hurt} - hurts
    ctx = {
        "lib": lib,
        "catalog": catalog,
        "idx": se.key_index(lib, catalog),
        "overlay": fresh_pain.carry(overlay, fresh),
        "ceiling": SKILL_CEILING,
        "role": role,
        "discomfort": hurts,
        "light_discomfort": light,
        "target_date": target,
        "mild_pain": live_safety.mild_pain_tids(block_workouts) | fresh_pain.mild_tids(fresh),
        "pain_notes": live_safety.latest_notes(block_workouts) | fresh_pain.notes(fresh),
        "fresh_pain": fresh,
    }
    return ctx, sig


def _reps_follow_the_movement(rx: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    """IN PLACE (fix round 11, the tenth red team: a hip thrust swapped into the deadlift slot inherited its 4-6 reps): an exposure
    swapped to a movement of ANOTHER pattern — or (fix round 12: a leg press and a wall squat at 4-6) to one whose own range does
    not reach the slot's — takes that movement's own rep range (the catalog's `default_rep_range`): a slot's reps belong to its
    movement, not to the slot. Returns the lines."""
    lines = []
    for e in rx["exposures"]:
        frm = (e.get("live_swap") or {}).get("from")
        new, old = _entry(e.get("movement_key"), ctx) or {}, _entry(frm, ctx) or {}
        rr = (ctx["catalog"].get(str(e.get("movement_key"))) or {}).get("default_rep_range") or {}
        if not frm or not new or not rr.get("start") or not rr.get("end"):
            continue
        slot = [int(x) for st in e.get("sets") or [] for x in (st.get("reps") or []) if isinstance(st.get("reps"), list | tuple)]
        apart = bool(slot) and (int(rr["start"]) > max(slot) or int(rr["end"]) < min(slot))
        if new.get("pattern") == old.get("pattern") and not apart:
            continue
        reps = [int(rr["start"]), int(rr["end"])]
        if any(st.get("reps") != reps for st in e.get("sets") or []):
            e["sets"] = [st | {"reps": list(reps)} for st in e.get("sets") or []]
            lines.append(f"reps (live): {new.get('title') or e.get('movement_key')} {reps[0]}-{reps[1]} — its own range, not the slot's")
    return lines


def _no_new_on_a_strained_day(rx: dict[str, Any], rotation: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    """IN PLACE (owner ruling: a bad day adds nothing; fix round 12 — the final review found two new movements in his
    high-fatigue week): when the day's inputs read strained (`fatigue_model.strained_inputs`), an ACCESSORY he has not logged in
    this block goes back to the movement its slot served last phase when he has logged that one; with no familiar movement to go
    back to it is not served today. Anchors and forced pain / equipment routes (which run after this) are untouched."""
    if not ctx.get("no_new"):
        return []
    logged = ctx.get("logged_tids") or frozenset()

    def known(key: Any) -> bool:
        return str((_entry(str(key), ctx) or {}).get("template_id") or "").upper() in logged

    prev = {str(s.get("incumbent")): str(s.get("previous") or "") for s in rotation.get("slots") or []}
    taken = {str(e.get("movement_key")) for e in rx["exposures"]}
    keep, lines = [], []
    for e in rx["exposures"]:
        key = str(e.get("movement_key"))
        if e.get("kind") != "accessory" or e.get("intensity") == "carry" or known(key) or _entry(key, ctx) is None:
            keep.append(e)
            continue
        name = (ctx["catalog"].get(key) or {}).get("title") or key
        back = prev.get(str(e.get("slot")))
        if back and back not in taken and back in ctx["catalog"] and known(back) and _blocked(back, ctx, False) is None:
            taken.add(back)
            keep.append({k: v for k, v in e.items() if k != "template_id"} | {"movement_key": back})
            lines.append(
                f"kept (live): {(ctx['catalog'].get(back) or {}).get('title') or back} — {ctx['no_new_why']} introduces no movement "
                f"new to you; {name} waits"
            )
        else:
            lines.append(
                f"not served (live): {name} — {ctx['no_new_why']} introduces no movement new to you, and its slot has no familiar one"
            )
    rx["exposures"] = keep
    return lines


def _anchor_tids(catalog: dict[str, Any]) -> set[str]:
    """The template ids of every anchor the five templates serve (the slump's anchors)."""
    from training import program_structure as ps

    out = set()
    for role in ps.SPLIT_ROLES:
        for e in ps.session_prescription_for_role(role, catalog_movements=catalog)["exposures"]:
            if e.get("kind") == "anchor":
                out.add(str((catalog.get(str(e.get("movement_key"))) or {}).get("hevy_template_id_hint") or "").upper())
    return out - {""}


def _anchor_roles(catalog: dict[str, Any], in_block: Any = None) -> dict[str, set[str]]:
    """Template id -> the roles whose template serves it as an anchor (this block's variants): an untitled workout's role is read
    from it (`live_load.content_role`)."""
    from training import program_structure as ps

    out: dict[str, set[str]] = {}
    for role in ps.SPLIT_ROLES:
        for e in ps.session_prescription_for_role(role, catalog_movements=catalog, in_block=in_block)["exposures"]:
            tid = str((catalog.get(str(e.get("movement_key"))) or {}).get("hevy_template_id_hint") or "").upper()
            if e.get("kind") == "anchor" and tid:
                out.setdefault(tid, set()).add(str(role))
    return out


def _week_ctx(week: dict[str, Any] | None, inputs: Any) -> dict[str, Any]:
    """The week plan's context keys: `short_week_host`, `week_skip` (the roles this week does not draft), `partner` (this
    session's full-body partners) and `week_mode`."""
    if week:
        return {
            "short_week_host": week.get("host"),
            "week_skip": tuple(week.get("skip") or ()),
            "partner": week.get("partner"),
            "week_mode": week.get("mode"),
            "heavy_lower_tomorrow": bool(week.get("heavy_lower_tomorrow")),
        }
    return {"short_week_host": None, "week_skip": (), "partner": None}


def surplus_first(catalog: dict[str, Any]) -> Any:
    """The fatigue model's trim order: take sets first from the accessory whose muscle the program's week loads furthest above
    its MEV landmark (config/training_landmarks.json), ties last-listed first — a recovery trim never takes a muscle sitting at
    its minimum effective dose below it while the delts sit near MAV. Heuristic over existing data."""
    from training import block_model, live_volume, program_structure as ps, selection_engine as se

    marks = block_model.load_landmarks() or {}
    lib = se.load_library_failsoft() or {}

    def muscle(key: Any) -> str:
        c = live_volume.credits(live_volume.lib_entry(key, catalog, lib), key, catalog)
        return max(c, key=c.get) if c else "other"

    week: Counter = Counter()
    for role in ps.SPLIT_ROLES:
        for e in ps.session_prescription_for_role(role, catalog_movements=catalog)["exposures"]:
            week[muscle(e.get("movement_key"))] += len(e["sets"])

    def surplus(e: dict[str, Any]) -> float:
        m = muscle(e.get("movement_key"))
        return week[m] - float((marks.get(m) or {}).get("MEV") or week[m])

    def order(exposures: list[dict[str, Any]]) -> list[dict[str, Any]]:
        acc = [e for e in exposures if e.get("kind") == "accessory"]
        ranked = sorted(acc, key=lambda e: (-surplus(e), -acc.index(e)))
        return [e for e in ranked for _ in range(max(1, len(e.get("sets") or []) - 1))]

    return order


def _refit(rx: dict[str, Any]) -> None:
    from training.session_cues import exposure_cue
    from training.session_shape import session_minutes_estimate

    for e in rx["exposures"]:
        e["cue"] = exposure_cue(e["intensity"], e["sets"])
    rx["total_sets"] = sum(len(e["sets"]) for e in rx["exposures"])
    rx["session_minutes"] = session_minutes_estimate(rx["exposures"])


# ── 2. one graded reducer ────────────────────────────────────────────────────
def drop_accessories(autoreg: float, rx: dict[str, Any], rationale: list[str], drop_at: float) -> bool:
    """Shadow: today's rule exactly (`autoreg <= drop_at`, 0.6, drops every accessory). Live: never wholesale — the fatigue
    model's graded reduction already took its sets (module doc 2), and the HR-derived tier is one of its votes."""
    if MARK not in rx:
        return autoreg <= drop_at
    if autoreg <= drop_at:
        fat = rx.get("fatigue") or {}
        rationale.append(
            f"readiness/ACWR at the drop line (autoreg {autoreg:.2f}) — {GRADED_MARK} in the fatigue model, not a "
            f"wholesale accessory drop; the model reads {fat.get('state') or 'unknown'}: {sets_off(rx)}"
        )
    return False


# ── 3. the 75-minute ceiling on the routine as written ───────────────────────
def _unpair(blocks: list[Any], sid: Any) -> None:
    from training.program_structure import EXPOSURES

    for b in blocks:
        if sid is not None and getattr(b, "superset_id", None) == sid:
            b.superset_id = None
            if not getattr(b, "rest_seconds", None):
                b.rest_seconds = int(EXPOSURES["accessory"]["rest_seconds"])


def fit_routine(blocks: list[Any], rx: dict[str, Any], cap: int, movements: dict[str, Any], rationale: list[str], shape: dict) -> dict:
    """IN PLACE: under live, the ONE time fit (`live_volume.time_fit`) on the routine as written (warm-ups included). Returns the
    session shape (re-measured when anything went). Shadow: `shape`."""
    if MARK not in rx or shape.get("lifting_minutes") is None:
        return shape
    cap = cap - _dose_reserve(rx)
    if shape["lifting_minutes"] > cap:
        from training import live_volume, program_structure, warmup_sets

        rx[MARK]["lines"] += live_volume.time_fit(blocks, rx, movements, int(cap))
        rationale[:] = [r for r in rationale if not r.startswith(f"OVER the {cap}-min lifting cap")]
        shape = program_structure.enforce_session_shape(blocks, movements) | {
            "working_sets": sum(warmup_sets.working_set_count(b.sets) for b in blocks)
        }
    # fix round 14 (the owner's duration requirement): the prescription carries the minutes the 75-minute fit enforced — ONE
    # model, the routine as written (warm-ups included) — never the pre-routine estimate its exposures were drafted with
    rx["session_minutes"] = dict(rx.get("session_minutes") or {}) | {
        "lifting_minutes": shape["lifting_minutes"],
        "within_cap": shape["lifting_minutes"] <= cap,
        "basis": "the routine as written, warm-ups included (session_shape.routine_minutes, the 75-minute fit's model)",
    }
    rx[MARK]["summary"] = summary(blocks, rx, movements)
    rx[MARK]["contradictions"] = contradictions(blocks, rx)
    return shape


def _dose_reserve(rx: dict[str, Any]) -> int:
    """The minutes the week's hard conditioning dose keeps on its host morning under the shared cap (owner rulings 1 and 8; fix
    round 12): the plan leaves them free, and the time fit holds the routine as written to the rest — so no added lifting set
    ever squeezes the dose out. 0 on any other morning, with the dose off, or on a day it is dropped (a strained read)."""
    from training import live_rulings, live_settings, live_volume, selection_engine as se

    lib = se.load_library_failsoft()
    fat = rx.get("fatigue") or {}
    host = str((rx.get(MARK) or {}).get("conditioning_host") or "")
    if not live_settings.settings(lib).get("session_cap_includes_cardio") or rx.get("session_role") not in live_rulings.conditioning_hosts(
        host, lib
    ):
        return 0
    if fat.get("state") in ("strained", "overreached") or fat.get("action") == "deload_recommended" or fat.get("strain_signals"):
        return 0
    if len((rx.get(MARK) or {}).get("week_skip") or ()) >= 3:  # fix round 14: a 1-2 morning week reserves none (as the plan)
        return 0
    return int(live_volume.reserve_minutes())


def _title(key: Any, movements: dict[str, Any]) -> str:
    return str((movements.get(str(key)) or {}).get("title") or key)


def summary(blocks: list[Any], rx: dict[str, Any], movements: dict[str, Any]) -> list[str]:
    """The 3-5 rationale lines that change what he does today, generated from the FINAL routine (fix round 9: the rest of the
    live lines stay on the record as `rx[MARK]["lines"]`, the debug view). Never a line about something the routine lacks."""
    mark = rx.get(MARK) or {}
    here = {b.movement_key for b in blocks}
    exp = {e.get("movement_key"): e for e in rx.get("exposures") or [] if e.get("movement_key") in here}
    out = [ln for ln in mark.get("lines") or [] if ln.startswith(("short week (live", "adherence dip week (live"))][:1]
    guard = [d for d in mark.get("load_guard") or [] if d["key"] in here]
    for mode, head in (("up", "heavier"), ("down", "lighter")):
        names = [_title(d["key"], movements) + (f" ({d['why']})" if mode == "down" else "") for d in guard if d["mode"] == mode]
        if names:
            out.append(f"today: {head}: {', '.join(names)}")
    flagged = [_title(d["key"], movements) for d in guard if d.get("flag")]
    if flagged:  # fix round 12: two step-downs did not bring the reps back — held, and said so for a look
        out.append(f"today: flagged, not cut again — {', '.join(flagged)}: check technique and recovery, or swap the lift")
    if mark.get("hold_all"):
        out.append(f"today: no load steps up — {mark['hold_all']}")
    back = [_title(k, movements) for k, e in exp.items() if e.get("live_first_back")]
    new = [_title(k, movements) for k, e in exp.items() if e.get("live_new")]
    if back:
        out.append(
            f"today: first session back after {((mark.get('layoff') or {}).get('gap_days')) or '10+'} days off — RPE 8, no step: {', '.join(back)}"
        )
    if new:
        out.append(f"today: new to you, RPE 7 once: {', '.join(new)}")
    out += _zero_by_design(blocks, rx, movements) + _short_morning(blocks, rx, movements)
    gone = [ln for ln in mark.get("lines") or [] if ln.startswith(("skipped (live)", "swapped (live)"))]
    out += [ln.split(" — ")[0].replace(" (live)", "") for ln in gone][:1]
    waits = [
        ln.split(": ", 1)[1].split(" — ")[0] for ln in mark.get("lines") or [] if ln.startswith(("not added (live)", "not served (live)"))
    ]
    out += [f"today: nothing new on {mark.get('no_new_why') or 'a strained day'} — {', '.join(waits)} waits"] if waits else []
    fat = rx.get("fatigue") or {}
    if fat.get("state") in ("strained", "overreached") or fat.get("sets_removed"):
        out.append(f"today: recovery reads {fat.get('state')} — {sets_off(rx)}")
    return out[:5]


def sets_off(rx: dict[str, Any]) -> str:
    """What the fatigue model took, as it was taken (fix round 12: the line said "accessory set(s) off, anchors kept" when the
    sets were the anchors' back-offs): compound back-off sets first, every top set kept."""
    ex = rx.get("exposures") or []
    comp = sum(int(e.get("live_reduced") or 0) for e in ex if e.get("kind") == "anchor")
    acc = sum(int(e.get("live_reduced") or 0) for e in ex if e.get("kind") != "anchor")
    if not comp + acc:
        return "no set taken off"
    parts = ([f"{comp} anchor back-off set(s)"] if comp else []) + ([f"{acc} accessory set(s)"] if acc else [])
    return f"{' and '.join(parts)} off, every top set kept"


def _zero_by_design(blocks: list[Any], rx: dict[str, Any], movements: dict[str, Any]) -> list[str]:
    """A muscle the week's plan gives this morning that the pain rule took to ZERO (no reviewed low-stress route) is said plainly,
    priority muscles first — never "held" (fix round 9 F; fix round 10: every muscle, ruling 16 — no unreviewed route stands in)."""
    from training import live_settings, live_volume, selection_engine as se

    lib = se.load_library_failsoft() or {}
    plan = (rx.get(MARK) or {}).get("plan_rows") or {}
    prio = [str(m) for m in live_settings.settings(lib).get("priority_muscles") or []]
    final = live_volume.hard_sets(
        (live_volume.lib_entry(b.movement_key, movements, lib), 1, None, b.movement_key, movements) for b in blocks
    )
    pain = [ln for ln in (rx.get(MARK) or {}).get("lines") or [] if ln.startswith("skipped (live)") and (" pain" in ln or "flag" in ln)]
    marks = live_volume._marks()
    zero = [m for m in dict.fromkeys(prio + sorted(plan)) if m in marks and plan.get(m, 0) >= 1 and not final.get(m)]
    if not (zero and pain):
        return []
    names = ", ".join(zero)
    return [
        f"today: {names} 0 here by design — the pain rule took that work off and no reviewed lower-stress option is available; "
        "it returns when the flag clears"
    ]


def _short_morning(blocks: list[Any], rx: dict[str, Any], movements: dict[str, Any]) -> list[str]:
    """A morning the pain rule left under `min_session_minutes` is said plainly, with why — never padded with a filler (fix round
    11: the one spend step already put back every reviewed low-stress option the gym serves)."""
    from training import live_settings
    from training.session_shape import routine_minutes

    pain = [ln for ln in (rx.get(MARK) or {}).get("lines") or [] if ln.startswith(("skipped (live)", "swapped (live)")) and "flag" in ln]
    mins = float(routine_minutes(blocks, movements)["lifting_minutes"])
    if not pain or mins >= float(live_settings.value("min_session_minutes")):
        return []
    return [f"today: a short morning (~{mins:.0f} min) — the pain rule took work and no reviewed low-stress option the gym serves fills it"]


def contradictions(blocks: list[Any], rx: dict[str, Any]) -> list[str]:
    """Where a lift's note says something its own rows or the live decision contradict (fix round 9, G): a heavier/lighter
    reason against the decision, a "find the load" over a written load, a layoff line on a lift of a familiar pattern, or ANY
    in-session load-step line (fix round 12: the in-session step is off — double progression is the one load rule). [] =
    consistent. (The low-energy line's cardio promise is fitted on the WHY block, `live_balance.why_effort`.)"""
    from training import hevy_note_grammar as g, live_safety

    mark = rx.get(MARK) or {}
    guard = {d["key"]: d for d in mark.get("load_guard") or []}
    exp = {e.get("movement_key"): e for e in rx.get("exposures") or []}
    out = []
    for b in blocks:
        note, d, e = str(getattr(b, "notes", "") or ""), guard.get(b.movement_key), exp.get(b.movement_key) or {}
        work = [s for s in b.sets or [] if str(getattr(s, "type", "") or "normal") != "warmup"]
        if d and d["mode"] == "up" and ("Lighter today" in note or "Same load" in note):
            out.append(f"{b.movement_key}: steps up but the note holds or lightens it")
        if d and d["mode"] == "down" and "Heavier" in note:
            out.append(f"{b.movement_key}: steps down but the note says heavier")
        if g.PICK_LOAD_OPEN_TAIL in note and work and all(getattr(s, "weight_kg", None) for s in work):
            out.append(f"{b.movement_key}: 'find the load' over a written load")
        if (e.get("live_familiar") or e.get("live_first_back")) and ("first time in" in note or "session back after" in note):
            out.append(f"{b.movement_key}: a layoff line on a familiar pattern")
        if any(live_safety._step_line(ln) for ln in note.split("\n")):
            out.append(f"{b.movement_key}: the note steps the load in-session — double progression is the one load rule")
    return out


# ── 4. one story ─────────────────────────────────────────────────────────────
def rotation_lines(rotation: dict[str, Any]) -> list[str]:
    """The rotation's rationale. Live: the #5075 pool lines for slots the selection served are dropped (they name movements
    the session does not serve); the selection's own lines say what serves and why. Shadow: unchanged."""
    lines = list(rotation.get("rationale") or [])
    if is_live(rotation):  # fix round 12: live serves no kettlebell slot (rulings #2/#6/#7) — its pool lines name nothing served
        lines = [ln for ln in lines if not _KB_LINE.search(ln)]
    if not is_live(rotation) or rotation.get("source") != "selection":
        return lines
    slots = rotation.get("slots") or []
    served = {s.get("slot_id") for s in slots if s.get("source") in ("selection", "owner_approved")}
    return [ln for ln in lines if not (ln.startswith(POOL_LINE_PREFIXES) and any(f"[{sid}," in ln for sid in served))]


_KB_LINE = re.compile(r"kettlebell slot|^kettlebell weekly:|\.kettlebell_swing\b")


def rationale_lines(rx: dict[str, Any]) -> list[str]:
    """The rationale's live lines: the 3-5 that change what he does (`summary`, from the final routine) and the fatigue model's
    decision; the rest of the live lines stay on the record (`rx[MARK]["lines"]`, the debug view). Shadow: []."""
    if MARK not in rx:
        return []
    out = list(rx[MARK].get("summary") or [])
    # ruling 16 (evidence and completeness VISIBLE) and ruling 11 (the advisory loss-rate line) stay on the rationale
    out += [
        ln
        for ln in rx[MARK].get("lines") or []
        # owner ruling R1 (2026-11-29): every fill is NAMED on the rationale ("added (live)") and the week's unmet aims are said
        if ln.startswith(
            ("evidence (live): ", "loss rate (advisory", "priority (live): ", "moved (live): ", "abs (live): ", "added (live): ")
            + ("commitment (live): ",)  # #6459: what the week commitment kept or sized, said
        )
        or ln.startswith("short this week: ")
    ]
    fat = rx.get("fatigue") or {}
    if fat:
        sig = ", ".join(fat.get("strain_signals") or []) or "none"
        out.append(
            f"fatigue (live): {fat.get('state')} — strain signals: {sig}; {fat.get('action')}"
            + (f" ({'; '.join(fat.get('reduce_reasons') or [])})" if fat.get("reduce_reasons") else "")
            + (f", {sets_off(rx)}" if fat.get("sets_removed") else "")
            # #6503 (owner ruling 2, 2026-11-30): no deload proposal on the rationale — the fatigue model's flag stays internal
        )
    return out


def annotate_blocks(blocks: list[Any], rx: dict[str, Any]) -> None:
    """IN PLACE, live only: each lift the fatigue model took sets from says so on its own Hevy note, in the critic-change
    grammar (`session_block.applied_clause` — "2 sets today: recovery."). Matched by movement key (unique in a session).
    Shadow: nothing."""
    if MARK not in rx:
        return
    from training import live_program, session_block, warmup_sets

    live_program.annotate(blocks, rx)  # #5861 red team: the load guard's reason, the deload / joint-flag effort caps
    guarded = {d["key"] for d in rx[MARK].get("load_guard") or []}  # one reason per lift: the load line outranks the count
    cut = {e.get("movement_key") for e in rx.get("exposures") or [] if e.get("live_reduced") and e.get("kind") == "accessory"} - guarded
    for b in blocks:
        if b.movement_key in cut:
            clause = session_block.applied_clause("set_count", working_sets=warmup_sets.working_set_count(b.sets), reason="recovery")
            b.notes = session_block.add_reason(b.notes, clause)
    # owner ruling R1 (2026-11-29, #6365): a fill the weekly plan added says so on its own note, never silently
    from training.hevy_note_grammar import added_line

    fills = {e.get("movement_key"): str(e["live_added"])[len("fill_") :] for e in rx.get("exposures") or [] if e.get("live_added")}
    for b in blocks:
        if b.movement_key in fills and added_line(fills[b.movement_key]) not in (b.notes or "").split("\n"):
            b.notes = ((b.notes or "").rstrip("\n") + "\n" + added_line(fills[b.movement_key])).lstrip("\n")
    from training import live_safety

    live_safety.cap_lines(blocks)  # fix round 12: the set-count clause never takes a note past four phone lines


def _prescriptions(inputs: Any, block_workouts: Any, target: str, catalog: dict[str, Any]) -> dict[str, Any]:
    """#6468 (owner ruling 1, 2026-11-30): the load each pushed routine in the window prescribed, by Hevy routine id
    (`off_script.load_failsoft`), so a set he performed above it is never a load reference. `inputs.prescribed_loads` injects
    it; with no workout naming its Hevy routine there is nothing to join and nothing is read. Fail-soft: {}."""
    given = getattr(inputs, "prescribed_loads", None)
    if given is not None:
        return dict(given)
    if not any(isinstance(w, dict) and w.get("hevy_routine_id") for w in block_workouts or []):
        return {}
    from common.pacific_time import shift_day_key

    from training import off_script, routine_repo

    return off_script.load_failsoft(routine_repo._table, shift_day_key(target, -off_script.LOOKBACK_DAYS), catalog)
