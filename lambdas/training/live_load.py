"""live_load.py — THE one progression model of the live engine (#5861, fix round 9: consolidation). LIVE only.

Fix rounds 1-8 stacked eight load rules on the engine's template-keyed progression (a regression cut, an overshoot cut, a grind
hold, an evidence rule, one-retreat-a-week, a stall reset with a rep-scheme change, reset detection with a rebuild window, a
deficit hold) — and each one compensated for another. The eighth red team still found a ratchet (one Hevy template on a heavy
AND a volume day: 160 -> 140 -> 125 -> 160 on real data), a collapse under unreliable RPE (RPE 10 logged on every set: bench
185 -> 105 in five weeks) and a cascade of six 10% cuts in one week on a lifter losing 0.5% a week. Round 9 replaces all of
them with ONE model, keyed by SESSION ROLE (a heavy day and a volume day are two lifts, even on one template):

  1. DOUBLE PROGRESSION, UP — THE CHARTER'S GAIN RULE (owner ruling 6, 2026-11-30, #6468). The load is the lift's last
     same-role ON-SCRIPT reference (`on_script`, owner ruling 1: never a set above the prescription, never a ramp set over the
     working sets). It steps up one implement step only when the last TWO consecutive same-role exposures at that load each had
     every set at the top load reach the top of the rep range with RPE LOGGED at or under the target (`earned`); one topped
     exposure holds, and an unlogged RPE is never evidence. Otherwise it HOLDS and the reps climb. Nothing else moves a load up.
     A HOLD (a slump, a strained or deload-recommended day, a pain flag on the lift, a first session back) blocks only this step.
  2. DOWN, BELOW THE FLOOR (fix round 10, the ninth red team). The top set under the rep range's FLOOR in the last
     `below_floor_exposures` same-role exposures in a row -> down at least `step_down_pct`, and as far as the last exposure says
     reaches the floor with two in reserve (`floor_load`). Nothing blocks it: a hold may stop a step up, never a step down for reps
     under the floor, so a real decline is answered within two exposures and a lift never grinds under its floor for weeks. RPE
     never triggers it (it only sizes the step, read clamped like the slump's decline read).
  3. EFFORT UNKNOWN. RPE missing on every set, or >= 9.5 on every set: effort can never move a load down on its own (rule 2 reads
     reps only), and — owner ruling 6 retired the "reps alone" step up — it never earns a step up either (rule 1 needs RPE
     logged at or under the target, twice).
  4. SYSTEMIC SLUMP — THE ONE PERFORMANCE SIGNAL (fix round 11, the tenth red team: rep noise voted twice). Each anchor's
     same-role e1RM is read by ONE rule (`fatigue_model.declined`: the latest two exposures both under the median of the earlier
     ones by more than the noise band). Four or more anchors declined together (or, in a deficit, half or more): every load
     HOLDS (rule 1), non-priority accessories lose about a third of their sets (`slump_trim`), and the fatigue model counts it as
     its ONE performance strain vote (`strength`) — no separate effort-drift or per-lift regression vote reads the same series.
  5. FIRST SESSION BACK — THE ONE LADDER (owner ruling 2026-12-02, `layoff_tiers`; owner ruling #10 before it). Under
     `layoff_days` a week off is just a week off. The hold rung (`layoff_days` to `long_layoff_days` - 1): each lift's first
     session back runs at `first_back_rpe` at its last same-role load (a hold, rule 1) and the session adds no movement new to
     him (`no_new_patterns`). The re-entry rung (`long_layoff_days`+): it starts `long_layoff_pct` under that load. Past the
     ladder's long line no same-role exposure is in the window, so the engine's own long-layoff ramp stands.
  6. THE HEAVY LOWER MORNING (owner ruling 5; fix round 11 — the tenth red team's ratchet): the squat always leads at the
     session's effort; the deadlift is a top set + one back-off capped at RPE 8 (`live_rulings.lead_lift`). Each is an ordinary
     lift of this model: loaded from its NEWEST same-role exposure, down only after two exposures under the floor, up at the top
     of the range at or under its own target (the deadlift's is its cap).
  6b. HOLD-AND-BUILD (#6015, owner ruling 2026-11-16): the one-time effort fit (D7) never undoes the engine's own step up on one
     hard first exposure — at the new load a top set at or over the floor and within `step_up_hold_rpe_over` of the target holds
     and the reps build; a bigger miss, a slide under the floor while held, or a stall over `step_up_hold_exposures` exposures,
     reverts (`held_step`).
  7. NOVELTY (three rules). A NEW pattern (none logged in ~8 weeks) runs one exposure at RPE <= 7; a FAMILIAR pattern (a
     biomechanically similar swap included) works at normal effort with no re-entry cap; the layoff rule is 5.

Every number is a labelled heuristic in `live_settings.HEURISTICS`. The engine's own load (the v0.3 ramp) stands only for a lift
with no same-role exposure in the window. In shadow nothing here runs (the callers check the live mark first)."""

from __future__ import annotations

import math
from typing import Any

from training import live_settings as cfg

ISSUE = "#5861"
KG_PER_LB = 0.45359237


def effort_role(e: dict[str, Any]) -> str:
    """An exposure's row of the ONE effort table (`effort_targets`, fix round 12): a heavy-day anchor is a `heavy_compound`, any
    other anchor a `volume_compound`, every accessory slot (machine and isolation work) an `accessory`. The deadlift beside the
    squat takes its own row through its cap (`live_rulings.lead_lift`); fix round 14 (amended A1(f)): every compound on the heavy
    lower morning but the squat (a split squat in an accessory slot, a full-body guest press) carries the row `lead_lift` marks on
    it, `heavy_lower_other`."""
    if e.get("live_effort_role"):
        return str(e["live_effort_role"])
    if e.get("kind") != "anchor":
        return "accessory"
    return "heavy_compound" if e.get("intensity") == "heavy" else "volume_compound"


def step_rpe(e: dict[str, Any] | None = None) -> float:
    """The RPE at or under which the top of the rep range earns the step up: the role's working-set RPE, or the lift's own cap
    when that is lower (the deadlift, a pain hold, a strained day). No exposure: the accessory row's."""
    work = float(cfg.value("effort_targets")[effort_role(e or {})][0])
    cap = (e or {}).get("live_effort")
    return min(work, float(cap)) if cap else work


def effort_line(e: dict[str, Any]) -> str | None:
    """The note's effort line for a role whose target is not the composer's band: a heavy compound's `RPE 8, last set RPE 8–9`,
    the heavy lower morning's other compounds' `RPE 8` (None: the composer's line, or the lift's cap, stands)."""
    from training import hevy_note_grammar as g

    role = effort_role(e)
    if role not in ("heavy_compound", "heavy_lower_other"):
        return None
    work, last = cfg.value("effort_targets")[role]
    cap = e.get("live_effort")
    if cap and float(cap) < float(last):
        return None  # a capped lift reads its cap (`live_program._cap_effort`)
    return g.effort_line(work) if float(last) == float(work) else g.effort_line(work, (work, last))


def _day(w: dict[str, Any]) -> str:
    return str(w.get("date") or str(w.get("sk") or "")[5:15])[:10]


def content_role(w: dict[str, Any], anchor_roles: dict[str, set[str]] | None) -> str:
    """Fix round 14 (B2: role-less titles made the heavy day read the volume day's set): the role a workout whose title names none
    is assigned BY ITS CONTENT — the role whose template anchors (`anchor_roles`: template id -> the roles serving it as an anchor)
    it holds most of; '' on a tie or none (it is then no same-role reference, `same_role`)."""
    from collections import Counter

    votes: Counter = Counter()
    for x in w.get("exercises") or []:
        for r in (anchor_roles or {}).get(str(x.get("template_id") or "").upper()) or ():
            votes[r] += 1
    best = votes.most_common(2)
    return best[0][0] if best and (len(best) == 1 or best[0][1] > best[1][1]) else ""


def history(
    workouts: Any, tids: set[str], anchor_roles: dict[str, set[str]] | None = None, prescribed: dict[str, Any] | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Template id -> its logged exposures, most recent first: {date, role, sets: [{kg, reps, rpe}], rx_kg?} (working sets with a
    load). A workout whose title names no role takes its role from its content (`content_role`). `prescribed` (#6468,
    `off_script.load_failsoft`): the load the routine he performed prescribed rides each exposure as `rx_kg` (`on_script`)."""
    from training import off_script
    from training.fatigue_model import session_role

    out: dict[str, list[dict[str, Any]]] = {}
    for w in workouts or []:
        role, day = session_role(w) or content_role(w, anchor_roles), _day(w)
        for x in w.get("exercises") or []:
            tid = str(x.get("template_id") or "").upper()
            if tid not in tids:
                continue
            sets = [
                {"kg": float(s["weight_kg"]), "reps": int(s["reps"]), "rpe": float(s["rpe"]) if s.get("rpe") is not None else None}
                for s in x.get("sets") or []
                if str(s.get("type") or "normal") != "warmup" and s.get("weight_kg") and s.get("reps")
            ]
            if sets:
                rx = off_script.prescribed_kg(prescribed, w.get("hevy_routine_id"), day, tid)
                step = off_script.prescribed_step_kg(prescribed, w.get("hevy_routine_id"), day, tid)
                extra = {"rx_kg": rx, "rx_step_kg": step} if rx is not None else {}
                out.setdefault(tid, []).append({"date": day, "role": role, "sets": sets} | extra)
    for rows in out.values():
        rows.sort(key=lambda r: r["date"], reverse=True)
    return out


def same_role(rows: list[dict[str, Any]], role: str, target_date: str, rep_lo: int, rep_hi: int) -> list[dict[str, Any]]:
    """The exposures of today's session role in the window, most recent first. A row of today's role counts (its title names it,
    or fix round 14 its content does: `content_role`, so a new untitled session is never ignored for an older titled one). A
    row with NO role is never a reference for a named role (fix round 14, B2: the band test let the heavy day read the volume
    day's 10-rep set); only the any-role read (`role` '') takes it, when its top set sits in the band (one under the floor at
    most, never over the top)."""
    from common.pacific_time import shift_day_key

    since = shift_day_key(target_date, -int(cfg.value("history_days")))
    out = []
    for r in rows:
        read = on_script([r], rep_lo)  # the band test reads the exposure as the load models do; the row itself is returned
        if not read or not since <= r["date"] < target_date:
            continue
        reps = _top(read[0])["reps"]
        if (role and r["role"] == role) or (not role and not r["role"] and rep_lo - 1 <= reps <= max(rep_hi, rep_lo)):
            out.append(r)
    return sorted(out, key=lambda r: (r["date"], bool(r["role"])), reverse=True)


def _top(r: dict[str, Any]) -> dict[str, Any]:
    """The exposure's reference set: its heaviest set by load (then reps) — over the ON-SCRIPT sets once `on_script` read it."""
    return max(r["sets"], key=lambda s: (s["kg"], s["reps"]))


def on_script(
    rows: list[dict[str, Any]], rep_lo: int, equipment: str | None = None, ceilings: tuple[Any, Any] | None = None
) -> list[dict[str, Any]]:
    """OWNER RULING 1 (2026-11-30, charter 1.54.0 `progression.self_raised_load`, #6468): his off-script sets never become the
    pattern. Each exposure is read through `off_script.read_sets` — the ONE rule the engine's readers use too:

      * a set at or under the prescription (`rx_kg`) as logged;
      * a CLEAN set above it (the rep floor, RPE logged at or under the ceiling — `ceilings` = (the lift's class ceiling, its
        last set's), default the compounds' ceiling) at no more than the prescription plus one implement step (`rx_step_kg`,
        else the step of `equipment`): the next load moves at most one step toward it;
      * a GRIND above it (under the floor, over the ceiling, no RPE) not at all — an exposure of nothing else is dropped;
      * an INCONSISTENT log (`off_script.inconsistent`, a heuristic) AT the prescription, marked `unreliable` (never one of the
        gain rule's two sessions), or — with no prescription — dropped.

    Of what is read, the reference is `off_script.reference_kg`: the heaviest set that met the slot's rep floor (a heavier ramp
    set under it is not read); with none at the floor (a real miss) the working load, so the under-the-floor rule still sees
    the miss. The rest ride on `off_script` (read by nothing that sets a load). Idempotent; pure."""
    from training import off_script as osc

    out = []
    for r in rows:
        if "off_script" in r:
            out.append(r)
            continue
        rx, (ceiling, last_ceiling) = r.get("rx_kg"), (ceilings or (None, None))
        step = r.get("rx_step_kg") or (osc.step_kg(rx, equipment) if rx else None)
        pairs = osc.read_sets(r["sets"], rx, "kg", rep_lo=rep_lo, ceiling_rpe=ceiling, last_set_ceiling_rpe=last_ceiling, step=step)
        if not pairs:
            continue
        ref = float(osc.reference_kg([(s["kg"], s["reps"]) for _i, s in pairs], rep_lo) or 0)
        pairs = [(i, s) for i, s in pairs if s["kg"] <= ref + 0.2]
        kept = {i for i, _s in pairs}
        unreliable = any(str(s.get("read_at") or "").endswith("inconsistent log") for _i, s in pairs)
        sets = [{k: v for k, v in s.items() if k in ("kg", "reps", "rpe")} for _i, s in pairs]
        out.append(
            r
            | {"sets": sets, "off_script": [s for i, s in enumerate(r["sets"]) if i not in kept]}
            | ({"unreliable": True} if unreliable else {})
        )
    return out


def e1rm(r: dict[str, Any]) -> float:
    """Effort-adjusted Epley of an exposure's top set (reps + reps in reserve, RPE clamped 6-10; unlogged reads as 8)."""
    t = _top(r)
    rpe = t["rpe"] if t["rpe"] is not None else 8.0
    return t["kg"] * (1 + (t["reps"] + 10.0 - min(10.0, max(6.0, rpe))) / 30.0)


def read_e1rm(r: dict[str, Any]) -> float:
    """The decline read (rule 4): effort-adjusted Epley with the logged RPE clamped to 6-9 — a set logged 9.5-10 reads as RPE 9, so
    an RPE-10 habit never manufactures a decline while the reps at the load hold; unlogged reads as 8."""
    t = _top(r)
    rpe = min(9.0, max(6.0, t["rpe"] if t["rpe"] is not None else 8.0))
    return t["kg"] * (1 + (t["reps"] + 10.0 - rpe) / 30.0)


def effort_unknown(rows: list[dict[str, Any]]) -> bool:
    """Rule 3: the logged RPE carries no information — no RPE on any set of the window's same-role exposures, or every logged
    set at >= implausible_rpe (a lifter who logs 10 on every set, whatever the reps). Progress then rides on reps and load only,
    and the lift never steps down on effort."""
    rpes = [s["rpe"] for r in rows for s in r["sets"]]
    known = [x for x in rpes if x is not None]
    return not known or all(x >= float(cfg.value("implausible_rpe")) for x in known)


def below_floor(rows: list[dict[str, Any]], rep_lo: int, n: int | None = None) -> bool:
    """Rule 2: each of the last `below_floor_exposures` (or `n`) same-role exposures had its top set under `rep_lo` (reps only)
    — AT THE CURRENT LOAD (fix round 12): after a step-down the count starts again, so a second step needs two fresh exposures
    under the floor at the new load, never one (a stalled lift ran 190, 170, 155, 140 ... a step a week)."""
    n = int(cfg.value("below_floor_exposures")) if n is None else n
    if len(rows) < n:
        return False
    load = _top(rows[0])["kg"]
    return all(_top(r)["reps"] < rep_lo and _top(r)["kg"] <= load * 1.01 for r in rows[:n])


def steps_down(rows: list[dict[str, Any]]) -> int:
    """How many times this lift's same-role top load came DOWN in its current decline (most recent first): a load more than 2 %
    under the exposure before it, counted back to the last time the load went UP — a lift that climbed since is a new episode
    (a step-down months ago, then progress, never reads as "already cut twice")."""
    tops = [_top(r)["kg"] for r in rows]
    n = 0
    for new, old in zip(tops, tops[1:]):
        if new > old + 0.5:  # any step up (half a kilo) ends the episode
            break
        n += new < old * 0.98
    return n


def floor_load(r: dict[str, Any], rep_lo: int) -> float:
    """The load exposure `r` says reaches `rep_lo` reps with three in reserve (its decline read, `read_e1rm`): the step-down's size
    when one 5% step would leave him under the floor again — the margin covers a week more of a fast decline (3 %/week is about
    one rep), so a declining lift is not under the floor again at the next exposure."""
    return read_e1rm(r) / (1 + (rep_lo + 3.0) / 30.0)


def topped(r: dict[str, Any], rep_hi: int, target_rpe: float) -> bool:
    """Rule 1: every set at the exposure's top load reached the top of the range with its RPE LOGGED at or under the target.
    Owner ruling 6 (2026-11-30) retired the old pass for an unlogged RPE (and for effort unknown): absence is not evidence."""
    load = _top(r)["kg"]
    at = [s for s in r["sets"] if s["kg"] >= load - 0.2]
    return all(s["reps"] >= rep_hi and s["rpe"] is not None and s["rpe"] <= target_rpe for s in at)


def earned(rows: list[dict[str, Any]], rep_hi: int, target_rpe: float) -> bool:
    """OWNER RULING 6 (2026-11-30, #6468) — the charter's gain rule (`progression.gain_rule`): a step needs the last TWO
    consecutive same-role exposures (most recent first) at one load, each `topped` (the top of the range, RPE logged at or
    under the target). One topped exposure holds."""
    need = int(_gain_rule().get("consecutive_same_type_exposures") or 2)
    run = rows[:need]
    return len(run) == need and all(
        not r.get("unreliable") and _same_load(_top(r)["kg"], _top(rows[0])["kg"]) and topped(r, rep_hi, target_rpe) for r in run
    )


def _gain_rule() -> dict[str, Any]:
    from training.load_progression import gain_rule

    return gain_rule()


def declining(rows: list[dict[str, Any]]) -> bool:
    """Rule 4: the ONE performance read (`fatigue_model.declined`) over this lift's same-role decline reads (most recent first)."""
    from training.fatigue_model import declined

    return declined([read_e1rm(r) for r in reversed(rows)])


def slump(hist: dict[str, list[dict[str, Any]]], anchor_tids: set[str], deficit: bool | None, target_date: str) -> dict[str, Any] | None:
    """Rule 4: {declining, judged} when the anchors decline together (`slump_anchors`, or half of them in a deficit), else None.
    Each anchor is judged per session role (the role of its latest exposure)."""
    from common.pacific_time import shift_day_key

    since = shift_day_key(target_date, -int(cfg.value("history_days")))
    judged, down = 0, []
    for tid in sorted(anchor_tids):
        rows = [r for r in on_script(hist.get(tid) or [], 0) if since <= r["date"] < target_date]  # ruling 1: never an off-script set
        if len(rows) < 3:
            continue
        rows = [r for r in rows if r["role"] == rows[0]["role"]]
        judged += 1
        if declining(rows):
            down.append(tid)
    need = int(cfg.value("slump_anchors"))
    if len(down) >= need or (deficit and judged >= need and len(down) * 2 >= judged and len(down) >= 3):
        return {"declining": len(down), "judged": judged}
    return None


def layoff(workouts: Any, target_date: str) -> dict[str, Any] | None:
    """Rule 5: the latest gap of `layoff_days`+ with no logged session before `target_date` — {gap_days, last, end} — or None."""
    from common.pacific_time import parse_day_key

    days = sorted(
        {_day(w) for w in workouts or [] if _day(w) and _day(w) < target_date and any(x.get("sets") for x in w.get("exercises") or [])}
    )
    points = days + [target_date]
    for a, b in reversed(list(zip(points, points[1:]))):
        da, db = parse_day_key(a), parse_day_key(b)
        if da is not None and db is not None and (db - da).days >= int(cfg.value("layoff_days")):
            return {"gap_days": (db - da).days, "last": a, "end": b}
    return None


def no_new_patterns(workouts: Any, target_date: str) -> dict[str, Any] | None:
    """The ladder's hold rung (owner ruling 2026-12-02: 10–20 days off -> the same load at RPE <= 8, NO NEW PATTERNS): the gap
    that ends at THIS session when it sits on the hold rung — {gap_days, last, end, why} — else None. A gap he has already
    come back from (a session since) is not this session's; the re-entry and ramp rungs carry their own rules. The session
    fit reads it as its no-new switch (`live_session`: `ctx["no_new"]`, the strained day's own mechanism)."""
    from training import layoff_tiers as lt

    gap = layoff(workouts, target_date)
    if not gap or gap["end"] != target_date or lt.rung(gap["gap_days"]) != lt.RUNG_HOLD:
        return None
    return gap | {"why": f"a first session back after {gap['gap_days']} days off"}


def _floor_to_implement(kg: float, equipment: str | None) -> float:
    from training.rep_scheme import implement_step_lb, load_step_kg

    lb = kg / KG_PER_LB
    step = implement_step_lb(equipment, lb)
    if not step:
        return load_step_kg(kg, down=True)
    return math.floor(lb / step + 1e-9) * step * KG_PER_LB


def _step_up(kg: float, equipment: str | None) -> float:
    from training.rep_scheme import implement_step_lb

    lb = kg / KG_PER_LB
    step = implement_step_lb(equipment, lb) or 5.0
    return (round(lb / step) * step + step) * KG_PER_LB


def decide(
    rows: list[dict[str, Any]],
    rep_lo: int,
    rep_hi: int,
    equipment: str | None,
    *,
    hold: str | None = None,
    target_rpe: float | None = None,
    layoff_days: int | None = None,
    top_set: bool = False,
    excused: Any = (),
    ceilings: tuple[Any, Any] | None = None,
) -> dict[str, Any] | None:
    """One lift's load: {kg, mode: up|hold|down, why, clause} from its same-role exposures (most recent first, the NEWEST is the
    reference, read ON SCRIPT — `on_script`, owner ruling 1), or None (no exposure in the window: the engine's own load stands).
    Two rules (module doc 1-2): DOWN when the top set sat under the floor in the last two exposures — first, so nothing blocks it;
    UP when the last two exposures at one load each topped the range with RPE logged at or under `target_rpe` (`earned`, owner
    ruling 6; the lift's own effort cap when it has one: the capped deadlift steps up after two easy top sets) unless `hold`
    (the day's or the lift's reason: a slump, a strained day, a pain flag, a first session back) stops it. `layoff_days`: a first
    session back after `long_layoff_days`+ starts `long_layoff_pct` under the last load (rule 5). `excused`: dates of exposures
    that are never a failed exposure at a held step (a deload day, a red-recovery day — `held_step`). Pure."""
    rows = on_script(rows, rep_lo, equipment, ceilings)  # owner ruling 1 (charter 1.54.0): read on script (idempotent)
    if not rows:
        return None
    target_rpe = step_rpe() if target_rpe is None else target_rpe
    last = _top(rows[0])["kg"]
    if below_floor(rows, rep_lo):
        n = int(cfg.value("below_floor_exposures"))
        if steps_down(rows) >= int(cfg.value("step_downs_per_window")):
            # fix round 12: two step-downs inside the window did not bring the reps back — the load is not the cause. HELD and
            # flagged for a look (technique, recovery, a swap), never cut again (a stalled lift was halved in eight weeks)
            why = f"still under {rep_lo} reps after {steps_down(rows)} step-downs"
            return {"kg": last, "mode": "hold", "why": why, "clause": f"Same load: {why}.", "flag": True}
        return {
            "kg": _floor_step(rows, rep_lo, equipment),
            "mode": "down",
            "why": f"under {rep_lo} reps {n} sessions running",
            "clause": f"Lighter today: under {rep_lo} reps {n} sessions running.",
        }
    if held_step(rows, rep_lo, rep_hi, target_rpe, equipment, excused) == "slipped":
        # #6015: a held step that slid under the floor is rule 2's evidence a session early (the held exposure missed, this one
        # is under the floor) — rule 2's step-down at once, never above the load he topped (never blocked: a step down)
        back = next(_top(r)["kg"] for r in rows if not _same_load(_top(r)["kg"], last))
        why = f"under {rep_lo} reps at the new load"
        return {"kg": min(back, _floor_step(rows, rep_lo, equipment)), "mode": "down", "why": why, "clause": f"Lighter today: {why}."}
    r2a = _r2a_step_down(rows, equipment)
    if r2a is not None:
        return r2a
    if layoff_days is not None and layoff_days >= int(cfg.value("long_layoff_days")):  # rule 5: the dose scales with the gap
        pct = float(cfg.value("long_layoff_pct"))
        return {
            "kg": _floor_to_implement(last * (1 - pct / 100.0), equipment),
            "mode": "down",
            "why": f"first session back after {layoff_days} days off",
            "clause": f"Lighter today: first session back after {layoff_days} days off.",
        }
    if not hold and topped(rows[0], rep_hi, target_rpe) and not earned(rows, rep_hi, target_rpe):
        return _wait_for_second(rows, rep_hi, target_rpe, top_set)
    if not hold and earned(rows, rep_hi, target_rpe):
        up = _step_up(last, equipment)
        easy = target_rpe - float(cfg.value("step_up_hold_rpe_over"))
        rpe = _top(rows[0])["rpe"]
        if (
            not effort_unknown(rows)
            and stalled_at(rows, up, rep_lo, rep_hi, target_rpe, equipment, excused)
            and (rpe is None or rpe > easy)
        ):
            # #6015: this lift stalled at that load inside the window and was reverted — retried only on evidence it got stronger
            why = f"stalled at {_lb(up)} lb: {rep_hi} reps at RPE {easy:g} first"
            return {"kg": last, "mode": "hold", "why": why, "clause": f"Same load: {rep_hi} reps at RPE {easy:g} or less, then up."}
        return {
            "kg": up,
            "mode": "up",
            "why": f"{rep_hi} reps reached two sessions running",
            "clause": f"Heavier: {rep_hi} reps reached two sessions running.",
        }
    fit = effort_fit(rows, rep_lo, target_rpe, equipment, rep_hi=rep_hi, excused=excused)
    if fit is not None:
        return fit
    if hold:
        return {"kg": last, "mode": "hold", "why": hold, "clause": f"Same load: {hold}."}
    top = _top(rows[0])
    if _fit_due(rows, rep_lo, target_rpe) and held_step(rows, rep_lo, rep_hi, target_rpe, equipment, excused) == "hold":
        # #6015: the engine's own step up, not yet built — the load holds and the reps climb (the note is the reps-first line)
        which = "top set" if top_set else "all sets"
        return {"kg": last, "mode": "hold", "why": "new load: reps first", "clause": f"Same load: {which} to {rep_hi} reps, then up."}
    at = [st for st in rows[0]["sets"] if st["kg"] >= top["kg"] - 0.2]
    if all(st["reps"] >= rep_hi for st in at):  # the top of the range reached, at too high an effort (or none logged)
        why = f"the top at RPE {target_rpe:g} first" if all(st["rpe"] is not None for st in at) else "no RPE logged at the top"
        return {"kg": last, "mode": "hold", "why": why, "clause": twice_clause(rep_hi, target_rpe)}
    # fix round 12: every held lift says what moves it (the one load rule, on the lift's own note)
    which = "top set" if top_set else "all sets"  # `top_set`: a top set + back-offs — the top set alone earns the step
    nxt = next_rep_target(at, rep_hi, target_rpe)
    if nxt is not None:
        # #6017 (owner-approved 2026-12-06): the hold names TODAY's rep, one more than last time, and the rep that earns the step
        return {
            "kg": last,
            "mode": "hold",
            "why": "reps first",
            "clause": f"Same load: {nxt} reps today, {rep_hi} then up.",
            "next_reps": nxt,
        }
    return {"kg": last, "mode": "hold", "why": "reps first", "clause": f"Same load: {which} to {rep_hi} reps, then up."}


def next_rep_target(at: list[dict[str, Any]], rep_hi: int, target_rpe: float) -> int | None:
    """#6017 (owner-approved 2026-12-06): today's rep target on a lift held for reps — ONE more than the fewest reps he logged
    at the load last time — or None. The evidence: a volume-day anchor sat at the same reps for six sessions under a note that only
    named the far end ("all sets to 12 reps, then up"); a held lift moves a rep at a time. Named only when
      * that rep is still short of the top of the range (at the top, the standing line already names the rep), and
      * a rep was in hand: a set at the load was logged at or under the role's working RPE (`target_rpe`). No RPE, or every set
        over it, names nothing — absence is not evidence (owner ruling 6), and a grind is never asked for one more.
    Pure."""
    if not at or not any(s["rpe"] is not None and s["rpe"] <= target_rpe for s in at):
        return None
    nxt = int(min(s["reps"] for s in at)) + 1
    return nxt if nxt < int(rep_hi) else None


def _r2a_step_down(rows: list[dict[str, Any]], equipment: str | None) -> dict[str, Any] | None:
    """OWNER RULING R2a (2026-11-29): ONE step down (`step_down_pct`, on the implement) when the last two same-role exposures at
    one load each ended at RPE >= 9.5 and the reps did not improve — the engine floor's own predicate
    (`recent_load.grind_step_due`), so the two agree. Reps that improved at the load hold it; ONE RPE 10 alone never moves a
    load (rule 3's guard keeps its point). Never blocked by a hold (a hold stops a step up, never a step down); a lift already
    stepped down `step_downs_per_window` times in this decline is the below-floor rule's to hold and flag."""
    from training import recent_load as rl

    if len(rows) < 2 or not rl.grind_step_due([rl.from_live(r) for r in rows[:2]]):
        return None
    if steps_down(rows) >= int(cfg.value("step_downs_per_window")):
        return None
    last = _top(rows[0])["kg"]
    kg = _floor_to_implement(last * (1 - float(cfg.value("step_down_pct")) / 100.0), equipment)
    if not _lighter(kg, last):
        return None
    why = "two hard sessions at this load, reps not improving"
    return {"kg": kg, "mode": "down", "why": why, "clause": f"Lighter today: {why}."}


def twice_clause(rep_hi: int, target_rpe: float) -> str:
    """The one-reason line of a lift that waits on the gain rule's evidence (owner ruling 6): what moves it, in full."""
    return f"Same load: {rep_hi} reps at RPE {target_rpe:g} or less two sessions running, then up."


def _wait_for_second(rows: list[dict[str, Any]], rep_hi: int, target_rpe: float, top_set: bool) -> dict[str, Any]:
    """OWNER RULING 6: the newest exposure topped the range, the one before it did not (or not at this load) — the step waits
    for a second. High-rep work (#6372, owner ruling R2 rule 4: over `recent_load.E1RM_MAX_REPS` reps) keeps its own line."""
    from training.recent_load import E1RM_MAX_REPS

    last = _top(rows[0])["kg"]
    if _top(rows[0])["reps"] > E1RM_MAX_REPS:
        which = "top set" if top_set else "all sets"
        return {
            "kg": last,
            "mode": "hold",
            "why": "high-rep work: the top twice first",
            "clause": f"Same load: {which} to {rep_hi} reps, then up.",
        }
    return {"kg": last, "mode": "hold", "why": "the top once: twice running first", "clause": twice_clause(rep_hi, target_rpe)}


def _fit_due(rows: list[dict[str, Any]], rep_lo: int, target_rpe: float) -> bool:
    """The effort fit's evidence (D7): the newest top set logged ABOVE the target RPE at the floor or floor + 1, effort known, and
    no reduction yet in this episode (a calibration, once: after any reduction only the two-exposure rule moves it down)."""
    top = _top(rows[0])
    if effort_unknown(rows) or top["rpe"] is None or top["rpe"] <= target_rpe or not rep_lo <= top["reps"] <= rep_lo + 1:
        return False
    return not steps_down(rows)


def _floor_step(rows: list[dict[str, Any]], rep_lo: int, equipment: str | None) -> float:
    """Rule 2's step-down load: at least one step (`step_down_pct`); as far as the last exposure's own read says reaches the floor
    (`floor_load`) — never more than `step_down_max_pct`, the cap on the implement's grid, never the old load."""
    last = _top(rows[0])["kg"]
    size = _floor_to_implement(min(last * (1 - float(cfg.value("step_down_pct")) / 100.0), floor_load(rows[0], rep_lo)), equipment)
    cap = _floor_to_implement(last * (1 - float(cfg.value("step_down_max_pct")) / 100.0), equipment)
    cap = cap if cap >= last * (1 - float(cfg.value("step_down_max_pct")) / 100.0) - 1e-6 else _step_up(cap, equipment)
    return max(size, min(cap, _floor_to_implement(last * 0.999, equipment)))


def effort_fit(
    rows: list[dict[str, Any]],
    rep_lo: int,
    target_rpe: float,
    equipment: str | None,
    *,
    rep_hi: int | None = None,
    excused: Any = (),
) -> dict[str, Any] | None:
    """Fix round 14 (D7: the target RPE dropped to 8 while the load stayed where he last logged RPE 9 at 4 reps — an impossible
    prescription). ONE rule for every lift: when the newest same-role top set, at the load it would hold, was logged ABOVE the
    target RPE at or near the rep floor (the floor or floor + 1; UNDER the floor is the two-exposure rule's alone), the load is the one that set's own effort-adjusted e1RM (`e1rm`)
    supports at the target RPE for the floor — never above the last load. Effort unknown (no RPE, or RPE 10 on everything): no
    fit, the reps decide. None when the last set already fits.

    #6015 (owner ruling 2026-11-16, hold-and-build): NOT on a load the engine's own step just raised while the miss is a normal
    first exposure at it (`held_step` 'hold', given `rep_hi`) — the load holds and the reps build. A step missed by more than
    the tolerance, or a stall at the held load, is fitted exactly as before."""
    if not _fit_due(rows, rep_lo, target_rpe):
        return None
    state = held_step(rows, rep_lo, rep_hi, target_rpe, equipment, excused) if rep_hi is not None else None
    if state == "hold":
        return None
    top = _top(rows[0])
    kg = _floor_to_implement(e1rm(rows[0]) / (1 + (rep_lo + 10.0 - target_rpe) / 30.0), equipment)
    if not _lighter(kg, top["kg"]):
        return None  # #6468: the implement's own load (110 lb = 49.895 kg against a logged 49.9) is not a lighter one
    why = f"{top['reps']} reps at RPE {top['rpe']:g} last time"
    if state == "stalled":
        why = f"{top['reps']} reps at RPE {top['rpe']:g}, {int(cfg.value('step_up_hold_exposures'))} sessions at this load"
    return {
        "kg": kg,
        "mode": "down",
        "why": why,
        "clause": f"Lighter: {top['reps']} reps was RPE {top['rpe']:g} last time; this load is RPE {target_rpe:g} for {rep_lo}.",
    }


def _lighter(kg: float, than: float) -> bool:
    """`kg` is a LIGHTER load than `than` on the lb grid the note prints (`_lb`) — never a float residue of the kg<->lb round
    trip: a logged 49.9 kg is 110 lb, and the implement's 110 lb (49.895 kg) is the same load (IR 28fae6c3 printed a "Lighter"
    clause at an unchanged 110)."""
    return float(_lb(kg)) < float(_lb(than))


def _same_load(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.5, 0.01 * max(a, b))


def _missed(r: dict[str, Any], rep_hi: int, target_rpe: float) -> bool:
    """A failed exposure at a held step: the top set short of the top of the range AND logged above the target RPE."""
    t = _top(r)
    return t["rpe"] is not None and t["rpe"] > target_rpe and t["reps"] < rep_hi


def _fits(r: dict[str, Any], rep_lo: int, target_rpe: float) -> bool:
    """He handled the load: the top set at or over the floor, logged at or under the target RPE."""
    t = _top(r)
    return t["rpe"] is not None and t["rpe"] <= target_rpe and t["reps"] >= rep_lo


def held_step(
    rows: list[dict[str, Any]], rep_lo: int, rep_hi: int, target_rpe: float, equipment: str | None, excused: Any = ()
) -> str | None:
    """#6015 — the hold-and-build rule's read of the newest exposure (most recent first). None unless the load was JUST RAISED
    BY THE ENGINE'S OWN STEP: the run of newest exposures at one load sits one implement step (`_step_up`) over the exposure
    before it, that exposure topped the range at or under the target (the step-up's own condition), and no exposure at the new
    load before the newest has yet come in at or over the floor at or under the target (`_fits` — once he has handled the load,
    a later miss is a decline, not a first exposure, and the D7 fit reads it exactly as before). Excused dates are skipped. Then:

      * 'hold'    — the newest exposure is a normal first exposure at a new load: at or over the floor (under it is the
                    two-exposure rule's alone) and at most `step_up_hold_rpe_over` over the target — or it was an excused day;
      * 'over'    — more than `step_up_hold_rpe_over` over the target: a too-heavy step (the effort fit reverts it);
      * 'slipped' — under the floor after an earlier exposure at this load was held: the bet that the reps build has failed
                    (on main the effort fit had already reverted it a session earlier) — `decide` steps back to the load he
                    topped, at once. A FIRST exposure under the floor stays the two-exposure rule's (None);
      * 'stalled' — `step_up_hold_exposures` or more failed exposures at this load (`_missed`; an excused date is skipped,
                    neither counted nor resetting the count), the newest with no rep gained and
                    no RPE shed since the FIRST of them (the charter's stall: the same load and reps, exposure after exposure —
                    a lifter who gained even half a point of RPE is building, and keeps the load).
    """
    if not rows:
        return None
    excused = set(excused or ())
    load = _top(rows[0])["kg"]
    run = []
    for r in rows:
        if not _same_load(_top(r)["kg"], load):
            break
        run.append(r)
    if len(run) == len(rows):
        return None  # no exposure before this load in the window: not known to be the engine's step
    prev = rows[len(run)]
    p = _top(prev)["kg"]
    if not (p < load - 0.5 and load <= _step_up(p, equipment) + 0.5 and topped(prev, rep_hi, target_rpe)):
        return None
    counted = [r for r in run if r["date"] not in excused]
    if any(_fits(r, rep_lo, target_rpe) for r in counted[1:]):
        return None  # established at the new load: not a first exposure any more
    newest = run[0]
    if newest["date"] in excused:
        return "hold"
    top = _top(newest)
    if top["reps"] < rep_lo:
        return "slipped" if len(counted) > 1 and counted[0] is newest else None
    if top["rpe"] is not None and top["rpe"] > target_rpe + float(cfg.value("step_up_hold_rpe_over")):
        return "over"
    n = int(cfg.value("step_up_hold_exposures"))
    failed = [r for r in counted if _missed(r, rep_hi, target_rpe)]
    if len(failed) >= n and failed[0] is newest:
        a, b = _top(failed[0]), _top(failed[-1])
        if a["reps"] <= b["reps"] and a["rpe"] >= b["rpe"]:
            return "stalled"
    return "hold"


def stalled_at(
    rows: list[dict[str, Any]], kg: float, rep_lo: int, rep_hi: int, target_rpe: float, equipment: str | None, excused: Any = ()
) -> bool:
    """#6015: this lift STALLED at load `kg` inside the window (`held_step` 'stalled' at an exposure there) — after the revert the
    engine retries that load only when the top of the range comes `step_up_hold_rpe_over` under the target (`decide`), so a
    plateau between two implement steps sits at the lower load instead of bouncing every few weeks."""
    return any(
        _same_load(_top(r)["kg"], kg) and held_step(rows[i:], rep_lo, rep_hi, target_rpe, equipment, excused) == "stalled"
        for i, r in enumerate(rows)
        if i
    )


def excused_days(deload_records: Any, rows_by_tid: dict[str, list[dict[str, Any]]] | None, red_days: Any = None) -> list[str]:
    """#6015: the exposure dates a recorded deload covers (`deload_word.active_record` — the owner's word is the only way a
    deload applies). Never a failed exposure at a held step. #6461 (safety-13): and the exposure dates that fell on a red-band
    Whoop morning (`red_days`, read per date by `training.generator_inputs` — the caller that has them): a poor set on a
    red-band morning is the morning's, not the load's."""
    days = {r["date"] for rows in (rows_by_tid or {}).values() for r in rows}
    out = {d for d in days if d in set(red_days or ())}
    if deload_records:
        from training import deload_word

        out |= {d for d in days if deload_word.active_record(deload_records, d)}
    return sorted(out)


def previous_clause(d: dict[str, Any], rows: list[dict[str, Any]], all_rows: list[dict[str, Any]], kind: str, day: str) -> str | None:
    """Fix round 12 (a PREVIOUS load from another day quoted without saying so): Hevy's PREVIOUS column shows his LAST session of
    the template, whatever its day. When that is not the exposure this load was read from (a heavy day before a volume day of the
    same lift) and the row sits more than one implement step from it, the lift's one reason line says so — the standard's own
    `Lighter:` / `Heavier:` word, by the direction against PREVIOUS. A step-down keeps its own reason. None: nothing to say."""
    from training import hevy_note_grammar as g

    prev = next((r for r in all_rows if r["date"] < day), None)
    if prev is None or prev["date"] == rows[0]["date"] or d["mode"] == "down":
        return None
    row_lb, prev_lb = d["kg"] / KG_PER_LB, _top(prev)["kg"] / KG_PER_LB
    word = g.delta_word(row_lb, prev_lb, g.implement_step_lb(kind, prev_lb))
    if not word and str(d.get("clause") or "").startswith(g.SAME_LOAD) and abs(row_lb - prev_lb) > 0.1:
        # #6373: "Same load" only when the row IS the PREVIOUS load — a one-step difference says which way it went
        word = g.LIGHTER if row_lb < prev_lb else g.HEAVIER
    if not word:
        return None
    other = "heavy" if word == g.LIGHTER else "volume"
    if d.get("next_reps"):
        # #6017: the PREVIOUS line takes the lift's one reason slot on a lift trained on both days (the row, the squat, the
        # bench) — it carries today's rep with it, on one phone line, or the rep target never reaches the lifts it is for
        return f"{word}: PREVIOUS was {other}. {int(d['next_reps'])} reps."
    return f"{word}: PREVIOUS was the {other} day."


# ── novelty ──────────────────────────────────────────────────────────────────
def familiar_patterns(workouts: Any, lib: dict[str, Any] | None, target_date: str) -> set[str]:
    """The library patterns he logged in the last `familiar_days` (rule 7: familiar, a similar swap included)."""
    from common.pacific_time import shift_day_key

    from training import fatigue_model as fm

    idx = fm.library_index(lib)
    since = shift_day_key(target_date, -int(cfg.value("familiar_days")))
    out = set()
    for w in workouts or []:
        if since <= _day(w) < target_date:
            for x in w.get("exercises") or []:
                pat = (idx.get(str(x.get("template_id") or "").upper()) or {}).get("pattern")
                if pat and x.get("sets"):
                    out.add(str(pat))
    return out


def mark_novelty(rx: dict[str, Any], ctx: dict[str, Any], workouts: Any) -> None:
    """IN PLACE: each exposure's novelty state — `live_familiar` (a familiar pattern: normal effort, no re-entry cap), a NEW pattern
    capped at `new_pattern_rpe` for this one exposure, `live_first_back` (rule 5, RPE 8, no step). Stores the layoff on ctx."""
    target = str(ctx.get("target_date") or "")
    seen = familiar_patterns(workouts, ctx.get("lib"), target)
    gap = layoff(workouts, target)
    ctx["layoff"] = gap
    from training.fatigue_model import session_role

    role = str(rx.get("session_role") or "")
    since = {  # fix round 11: keyed by session role — a heavy and a volume day of one template are two lifts (rule 5 per lift)
        (str(x.get("template_id") or "").upper(), session_role(w))
        for w in workouts or []
        if gap and gap["end"] <= _day(w)
        for x in w.get("exercises") or []
    }
    logged = {str(x.get("template_id") or "").upper() for w in workouts or [] for x in w.get("exercises") or [] if x.get("sets")}
    for e in rx.get("exposures") or []:
        if e.get("intensity") == "carry":
            continue
        entry = _lib(e, ctx)
        tid = tid_of(e.get("movement_key"), ctx["catalog"], ctx.get("lib"), ctx.get("idx"))
        start = start_point(e.get("movement_key"), ctx, workouts, logged)
        if start is not None:  # fix round 14: the note's starting point from the closest logged movement, and why it is here
            fill = str(e.get("live_added") or "")
            e["live_start"] = start | ({"for": fill[len("fill_") :].replace("_", " ")} if fill.startswith("fill_") else {})
        # fix round 14 (B8): an accessory trained since the gap on ANY morning is back — a stale "first session back" line came
        # from the mark kept per role; an anchor keeps it per role (a heavy and a volume day of one template are two lifts)
        back = (tid, role) in since or (tid, "") in since or (e.get("kind") != "anchor" and any(t == tid for t, _r in since))
        if gap and tid and tid in logged and not back:
            e["live_first_back"] = True
            e["live_effort"] = min(int(cfg.value("first_back_rpe")), int(e.get("live_effort") or 99))
            e["live_familiar"] = True
        elif entry.get("pattern") in seen or (tid and tid in logged and not gap):
            e["live_familiar"] = True
        else:
            e["live_new"] = True
            e["live_effort"] = min(int(cfg.value("new_pattern_rpe")), int(e.get("live_effort") or 99))


def start_point(key: Any, ctx: dict[str, Any], workouts: Any, logged: set[str]) -> dict[str, Any] | None:
    """Fix round 14 (B9: "find the load" on a curl while his curls sat in the record): a movement with no logged set in the
    window gets a starting point from the CLOSEST logged movement — the same pattern on the same equipment (a dumbbell curl's
    per-hand load never starts a cable curl), his most recent top working set of it. {lb, title, new} (`new`: never logged at
    all, per the catalog's history), or {lb: None, new} when no such movement is on file ("find the load" stands)."""
    from training import fatigue_model as fm

    catalog = ctx.get("catalog") or {}
    tid = tid_of(key, catalog, ctx.get("lib"), ctx.get("idx"))
    if not tid or tid in logged:
        return None
    idx = fm.library_index(ctx.get("lib"))
    by_tid = {str(v.get("hevy_template_id_hint") or "").upper(): v for v in catalog.values() if v.get("hevy_template_id_hint")}
    pattern, kit = (idx.get(tid) or {}).get("pattern"), (catalog.get(str(key)) or {}).get("equipment")
    new = not ((catalog.get(str(key)) or {}).get("sessions") or (catalog.get(str(key)) or {}).get("last_done"))
    best: tuple[str, float, str] | None = None
    for w in workouts or []:
        for x in w.get("exercises") or []:
            t = str(x.get("template_id") or "").upper()
            if t == tid or not pattern or (idx.get(t) or {}).get("pattern") != pattern or (by_tid.get(t) or {}).get("equipment") != kit:
                continue
            kg = max(
                (float(st.get("weight_kg") or 0) for st in x.get("sets") or [] if str(st.get("type") or "normal") != "warmup"), default=0
            )
            if kg and (best is None or _day(w) > best[0]):
                best = (_day(w), kg, str((idx.get(t) or {}).get("title") or (by_tid.get(t) or {}).get("title") or t))
    if best is None:
        return {"lb": None, "new": new}
    hand = (catalog.get(str(key)) or {}).get("load_convention") == "per_hand" or kit == "dumbbell"
    return {"lb": round(best[1] / KG_PER_LB * 2) / 2, "title": best[2], "new": new} | ({"per_hand": True} if hand else {})


def _lib(e: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    lid = ctx["idx"]["to_lib"].get(str(e.get("movement_key"))) if e.get("movement_key") else None
    return ((ctx["lib"].get("movements") or {}).get(lid) or {}) if lid else {}


def start_line(note: str, start: dict[str, Any] | None) -> str:
    """The note with its "find the load" line replaced by the starting point (`start_point`): `Start light near your Seated Incline
    Curl (30 lb), find the working load.` under a `New: replaces …` line, else `New to you: start light, …` (`Not done lately: …` for a movement
    he logged long ago; `…, for calves` on a fill: the reason it is in the week); with no movement on file, `New to you: W set
    up to 8 easy reps, find the load.` The first form that
    fits the phone budget wins (a fallback line, then the `New: replaces` line, give way); else the note is unchanged."""
    from training import hevy_note_grammar as g

    lines = (note or "").split("\n")
    i = next((n for n, ln in enumerate(lines) if g.PICK_LOAD_OPEN_TAIL in ln), None)
    if i is None or not start:
        return note
    head = ("New to you" if start.get("new") else "Not done lately") + (f", for {start['for']}" if start.get("for") else "")
    if start.get("lb"):
        # owner 2026-11-15: comparable history informs the start, never a computed equivalent load
        tail = f"start light near your {start['title']} ({start['lb']:g} lb{' per hand' if start.get('per_hand') else ''}), find the working load."
        own, said = f"{head}: {tail}", "Start" + tail[len("start") :]
    else:
        own = said = f"{head}: W set up to {g.PICK_LOAD_W_REPS} easy reps, {g.PICK_LOAD_OPEN_TAIL}"
    rotated = any(ln.startswith(g.ROTATION_HEAD) for ln in lines)
    first = lines[:i] + [said if rotated and start.get("lb") else (lines[i] if rotated else own)] + lines[i + 1 :]
    no_fb = [ln for ln in first if not g.FALLBACK_RE.match(ln)]
    merged = [own if n == i else ln for n, ln in enumerate(lines) if not ln.startswith(g.ROTATION_HEAD) and not g.FALLBACK_RE.match(ln)]
    for out in (first, no_fb, merged):
        if g.phone_lines("\n".join(out)) <= g.LIFT_MAX_LINES:
            return "\n".join(out)
    return note


def familiar_keys(rx: dict[str, Any] | None) -> set[str] | None:
    """The movement keys whose re-entry (OD1) cap and layoff-return line the note composer drops under live (rule 7: a familiar
    pattern works at normal effort; rule 5: a first session back is this model's RPE 8 at the last load, never the OD1 ladder);
    None in shadow (the composer is then exactly as before)."""
    from training import live_session as ls

    if not rx or ls.MARK not in rx:
        return None
    return {str(e.get("movement_key")) for e in rx.get("exposures") or [] if e.get("live_familiar") or e.get("live_first_back")}


# ── the draft hook ───────────────────────────────────────────────────────────
def set_loads(
    blocks: list[Any], rx: dict[str, Any], load_floors: dict[str, Any], movements: dict[str, Any], target_date: str, rationale: list[str]
) -> list[dict[str, Any]]:
    """IN PLACE, live only, after the engine's floor and BEFORE the back-offs and warm-ups (which follow the top set): every lift
    with a same-role exposure in the window takes `decide`'s load. The audit row the commit gate reuses gets the load and a
    `live_load` record. Returns the decisions (also on `rx[live_session.MARK]["load_guard"]`)."""
    from training import live_session as ls, pain_return

    if ls.MARK not in (rx or {}):
        return []
    mark = rx[ls.MARK]
    hist = mark.get("hist") or {}
    role = str(rx.get("session_role") or "")
    fat = rx.get("fatigue") or {}
    hold_all = mark.get("hold_all") or (
        "recovery first" if fat.get("state") in ("strained", "overreached") or fat.get("action") == "deload_recommended" else None
    )
    by_key = {e.get("movement_key"): e for e in rx.get("exposures") or []}
    excused = set(mark.get("excused_days") or ())  # #6015: a recorded deload's exposures never count as a failed exposure
    rows_out = (load_floors or {}).get("movements") or {}
    from training import selection_engine as se

    lib = se.load_library_failsoft() or {}
    idx = se.key_index(lib, movements)
    out = []
    for b in blocks:
        e = by_key.get(b.movement_key) or {}
        entry = movements.get(b.movement_key) or {}
        tid = tid_of(b.movement_key, movements, lib, idx)
        # fix round 12: a lift the engine left UNLOADED is read too — a familiar movement the plan added (a curl he logged three
        # weeks ago) was served with empty rows and no instruction while its last load sat in the record
        # — unless the engine holds NO history of it (its "find the load" set then stands as written)
        work = [s for s in b.sets if str(getattr(s, "type", "") or "normal") != "warmup"]
        unloaded = all(getattr(s, "weight_kg", None) is None for s in work)
        if not e or not tid or e.get("intensity") == "carry" or not work or not any(getattr(s, "rep_range_end", None) for s in work):
            continue
        if unloaded and (rows_out.get(b.movement_key) or {}).get("status") == "no_history":
            continue
        lo = min(int(getattr(s, "rep_range_start", 0) or 0) or 99 for s in work)
        hi = max(int(getattr(s, "rep_range_end", 0) or 0) for s in work) or lo
        lo = lo if lo != 99 else hi
        tmpl = [r for r in (x.get("reps") for x in e.get("sets") or []) if isinstance(r, list | tuple) and r]
        if tmpl and (min(int(r[0]) for r in tmpl), max(int(r[-1]) for r in tmpl)) != (lo, hi):
            # fix round 11: the ONE model judges the prescription's own range — the engine's rep step ("+2 reps to 6", #5052)
            # moved the floor under it and the next session read 4 reps in a 4-6 range as "under 6" (a second rule, undone here)
            lo, hi = min(int(r[0]) for r in tmpl), max(int(r[-1]) for r in tmpl)
            for s in work:
                s.rep_range_start, s.rep_range_end = lo, hi
        lift_role = str(e.get("live_full_body") or role)  # fix round 12: a full-body guest is its partner role's lift
        mine = hist.get(tid) or []
        if e.get("kind") != "anchor":
            # #6372 (owner ruling R2, rule 1): an accessory's load is its LAST exposures, whatever day they fell on — one 8–15
            # slot on every role, so the role key read a 5-week-old lower-heavy 410 x 21 over last week's 500 x 15 calf press
            mine = [r | {"role": lift_role} for r in mine]
        ceilings = lift_ceilings(entry)  # #6468 (charter 1.54.0): an above-prescription set is clean at or under these
        rows = on_script(same_role(mine, lift_role, target_date, lo, hi), lo, entry.get("equipment"), ceilings)
        if not rows and hold_all:  # a hold day holds a lift with no same-role exposure at its latest load of any role
            rows = on_script(same_role([r | {"role": ""} for r in hist.get(tid) or []], "", target_date, 0, 99), 0, None, ceilings)
        flag = e.get("live_load") or {}
        hold = "first session back" if e.get("live_first_back") else (str(flag.get("why") or "held") if flag.get("hold") else hold_all)
        gap = int((mark.get("layoff") or {}).get("gap_days") or 0) if e.get("live_first_back") else None
        target = step_rpe(e)  # the role's working RPE (`effort_targets`), or the lift's own cap
        shaped = any(x.get("kind") == "top" for x in e.get("sets") or [])
        d = decide(
            rows,
            lo,
            hi,
            entry.get("equipment"),
            hold=hold,
            target_rpe=target,
            layoff_days=gap,
            top_set=shaped,
            excused=excused,
            ceilings=ceilings,
        )
        # #6469: a lift back after a pain-route pause (or a per-lift gap whose cause is unread) rides its per-lift return ramp
        back = pain_return.ramp(
            e,
            d,
            rows,
            hist.get(tid) or [],
            mark.get("pain_history"),
            {tid, str(b.movement_key)},
            target_date,
            lo,
            entry.get("equipment"),
            hold if hold != "first session back" else hold_all,
        )
        d = back or d
        if d is None:
            if hold and not unloaded:  # fix round 12: a LOADED lift held for a reason says it with no same-role exposure too
                out.append({"key": b.movement_key, "kg": None, "mode": "hold", "why": hold, "clause": f"Same load: {hold}."})
            continue
        for s in work:
            s.weight_kg = d["kg"]
        from training import hevy_note_lint

        other = (
            None if back else previous_clause(d, rows, hist.get(tid) or [], hevy_note_lint.kind_of(str(b.movement_key), entry), target_date)
        )
        d = d | ({"clause": other} if other else {})
        rec = {"key": b.movement_key, **d, "last": {"date": rows[0]["date"], "role": rows[0]["role"], **_top(rows[0])}}
        out.append(rec)
        row = rows_out.get(b.movement_key)
        if row is not None:
            row["floor_kg"] = d["kg"]
            row["live_load"] = rec
            row["progression"] = one_model(row.get("progression"), d)
            if step := sanctioned_step_down(row):  # #6459: the reason the gate (and the chat path) honours, on the row
                row["sanctioned_step_down"] = step
        t = rec["last"]
        mark.setdefault("lines", []).append(
            f"load (live): {entry.get('title') or b.movement_key} {_lb(d['kg'])} lb — {d['mode']}: {d['why']} (last "
            f"{(t['role'] or 'same band').replace('_', ' ')} {_lb(t['kg'])} lb x {t['reps']}"
            + (f" @ RPE {t['rpe']:g}" if t["rpe"] is not None else ", no RPE")
            + ")"
        )
    mark["load_guard"] = out
    if load_floors is not None:  # rule 7: the note composer drops the re-entry cap and layoff line on a familiar pattern
        load_floors["live_familiar"] = sorted(familiar_keys(rx) or ())
    return out


def lift_ceilings(entry: dict[str, Any] | None) -> tuple[float | None, float | None]:
    """(set ceiling, last set ceiling) of a lift's class (`load_progression.grading_limits`' ceilings, charter #5058): a compound
    reads the compounds' high end on every set; an isolation movement's last set reads its own band's (owner ruling 1, 1.54.0)."""
    from training import load_progression as lp

    cls = lp.movement_class(entry)
    return lp.set_ceiling(cls, False)["ceiling_rpe"], lp.set_ceiling(cls, True)["ceiling_rpe"]


def sanctioned_step_down(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """THE one predicate (#6459, owner rulings R2/R2a 2026-11-29): a lift's floor row whose live load decision STEPPED IT DOWN —
    the grind step-down (R2a), the under-floor step (rule 2), the effort fit's revert — carries a sanctioned load under the ramp
    floor, exactly as a layoff discount is sanctioned. `{kg, reason, from_kg}`, or None (a hold or a step up sanctions nothing).
    The generator records it on the row it writes (`set_loads`); the chat path's subtract-only gate
    (`hevy_prescription_gate.derive_load_floors`) honours it from the same date's engine draft, so one decision binds both."""
    d = (row or {}).get("live_load") or {}
    if d.get("mode") != "down" or not d.get("kg"):
        return None
    last = (d.get("last") or {}).get("kg")
    return {"kg": float(d["kg"]), "from_kg": last, "reason": f"live load model, sanctioned step-down: {d.get('why')}"}


_AUDIT_ONLY = ("next_reps", "from_load_kg", "trigger", "step_kind", "rounded_from_kg", "smallest_real_step_lb", "step_rep_cost")


def one_model(prog: dict[str, Any] | None, d: dict[str, Any]) -> dict[str, Any]:
    """#6468 (sc-5: the gain-rule audit said "hold 110: top sets 11-23 at 95" beside this model's load on the same draft): under
    live the floor row's progression record IS this model's decision — its basis, its load, its ONE reason. The engine audit's
    own verdict fields go; its context (class, convention, range, charter version) stays."""
    keep = {k: v for k, v in (prog or {}).items() if k not in _AUDIT_ONLY}
    return keep | {"basis": d["mode"], "next_load_kg": d["kg"], "reason": f"{d['mode']}: {d['why']}", "changes": [], "live_guard": True}


def tid_of(key: Any, movements: dict[str, Any], lib: dict[str, Any] | None, idx: dict[str, Any] | None = None) -> str:
    """A movement's Hevy template id: the catalog's hint, else (a title-only catalog entry) its library row's template."""
    hint = (movements.get(str(key)) or {}).get("hevy_template_id_hint")
    if hint:
        return str(hint).upper()
    lid = ((idx or {}).get("to_lib") or {}).get(str(key))
    return str((((lib or {}).get("movements") or {}).get(lid) or {}).get("template_id") or "").upper()


def _lb(kg: float) -> str:
    return f"{round(kg / KG_PER_LB * 2) / 2:g}"


def slump_trim(rx: dict[str, Any], keep: set[str] | None = None) -> list[str]:
    """IN PLACE, rule 4's volume answer: the session's NON-PRIORITY accessory sets come down by about a third (fix round 14, B5:
    a per-slot third of 2-set slots took nothing, 2 of 44 sets a week, while the line said "a third"). As close to the third as
    whole sets allow: one set off the largest slot over 2 first, then — every slot at 2 — the last such slot whole. An accessory
    for a priority muscle (`keep`, its movement keys) and the carry keep theirs; anchors are never touched. Returns the line,
    which says exactly what was taken."""
    cut = float(cfg.value("slump_accessory_cut"))
    floor = int(cfg.value("slot_min_sets"))
    pool = [
        e
        for e in rx["exposures"]
        if e.get("kind") == "accessory" and e.get("intensity") != "carry" and str(e.get("movement_key")) not in (keep or set())
    ]
    total = sum(len(e.get("sets") or []) for e in pool)
    exact, taken, dropped = total * cut, 0, []
    while pool:
        over = [e for e in pool if len(e.get("sets") or []) > floor]
        e = max(over, key=lambda x: (len(x["sets"]), pool.index(x))) if over else pool[-1]
        n = 1 if over else len(e.get("sets") or [])
        if abs(taken + n - exact) >= abs(taken - exact):
            break
        taken += n
        if over:
            e["sets"] = list(e["sets"])[:-1]
        else:
            pool.remove(e)
            rx["exposures"].remove(e)
            dropped.append(str(e.get("movement_key")))
    left = f"; left out: {', '.join(dropped)}" if dropped else ""
    return [f"slump (live): non-priority accessories -{taken} of {total} set(s) (about a third{left}), no load steps up"] if taken else []
