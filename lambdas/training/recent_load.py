"""recent_load.py — the load is based on the movement's LAST exposures, not an anchor (#6372, #6373; owner ruling R2).

WHY THIS EXISTS

The v0.3 load path (`load_ramp.v03_floor`) built every load from a band ANCHOR — the best load ever carried at the current
bodyweight band — and ramped a share of that anchor's Epley e1RM. Two live specimens (Hevy end-to-end review, 2026-11-29):

  * #6372 — calf press prescribed 495–535 lb against a best ever performed of 500 lb. The anchor was 500 x 15; its Epley
    e1RM read 750 (Epley at 15–21 reps is far outside the range it was fitted on), and 71 % of 750 is 535.
  * #6373 — lateral raise prescribed 20 lb five sessions running while he lifted 17.5 every session at RPE 8.5–9. The anchor
    was a 2024 set (25 x 10); 85 % of it after the detraining discount is 20.

OWNER RULING R2 (2026-11-29, #6014 — he delegated the method to evidence-based practice), implemented deterministically:

  1. The load is based on the last 2–3 exposures of the movement. An old or nearest-band anchor serves RE-ENTRY only, and
     never above the latest performed load.
  2. Double progression: hold until every working set reaches the top of the rep range at or under the target RPE, then the
     smallest real step (`load_progression`, the charter's gain rule). A last set at RPE >= 9.5 holds. R2a (2026-11-29,
     resolving the step-down against #5861's "effort never lowers a load"): ONE load step down when the last two exposures
     at one load each ended at RPE >= 9.5 and the reps did not improve between them (`grind_step_due`); reps that improved
     hold; one RPE 10 alone never moves a load, and RPE >= 9.5 on every set is effort unknown (#5861). The live model
     reads the same predicate.
  3. When the smallest load step is too big a jump, progress reps (or add a set) instead (`load_progression.fit_step`).
  4. The e1RM is computed only from sets of <= 12 reps (`E1RM_MAX_REPS`). High-rep work progresses by reps, never by an Epley
     load from 15–20-rep sets.
  5. A falling e1RM across 3 exposures at high RPE is a deload signal, not a push (`decide`: the load holds, no step up).

WHAT STILL HOLDS. R2 binds as a CEILING on the anchor-built load (`apply`): it lowers an over-prescription, it never raises
one. So subtract-only (#3927) is still the #4408 hold's and the #5428 achieved floor's guarantee from below — with no grind
the ceiling IS the latest performed load, so nothing he moved comfortably with nothing harder since is undercut by it. The OD1 layoff tiers (#4503): the recent base applies in the HOLD
tier only (the latest exposure under the ladder's re-entry line, `layoff_tiers.hold_max_gap_days`, and no longer layoff on the record); past it the
ramp and the 85–90 % re-entry stand — capped here at the latest performed load. The heavy slot's 85 % redline (#4397) and the
exposure caps live on the ramp, which is the re-entry path, unchanged.

WHICH SESSIONS COUNT. An exposure is a session in which he moved a working load for at least the slot's rep floor (the #4408
hold's own test) and whose first set at that top load did not run past the slot's rep ceiling + 1 — so a heavy 4–6 slot does
not read the volume day's 12-rep set, and a 21-rep calf session is not an 8–15 exposure. A caller that cannot say the slot
gets no recent base, only the cap (never above the latest performed load). Any bodyweight band (#5428: a band
is how an anchor is picked, not evidence he got weaker). A calibration set (#5797) is never read.

Pure: inputs are values the caller already loaded. No boto3, no clock.
"""

from __future__ import annotations

from typing import Any

ISSUE = "#6372/#6373"
RULING = "owner ruling R2, 2026-11-29 (#6014): the load is based on the movement's most recent sessions; evidence-based double progression"

E1RM_MAX_REPS = 12
"""R2 rule 4 — the largest rep count an e1RM is computed from. Population-derived (ADR-105 rule 4): rep-based 1RM prediction
equations (Epley, Brzycki) are accurate to ~10 reps and diverge past it (LeSuer et al. 1997, J Strength Cond Res 11(4):211;
Reynolds et al. 2006, J Strength Cond Res 20(3):584). Read by `load_ramp.band_e1rm_kg` and the #4408 hold."""

RECENT_EXPOSURES = 3
"""R2 rule 1 — the exposures the base reads: the latest is the load, the two before it are the trend (grinds, reps, e1RM)."""

STEP_DOWN_PCT = 5
STEP_DOWN_MAX_PCT = 10
"""R2 rule 2 — a step down is 5–10 % under the latest load: the heaviest load on the engine's 5-lb grid at or under 95 %. A
coarse implement can make the one real step larger (a 17.5-lb dumbbell's next load down is 15, -14 %); the row says so."""

DELOAD_SIGNAL_RPE = 9.0
"""R2 rule 5's "high RPE": the top set at RPE >= 9 — the compounds band's ceiling (`effort_ceilings`, charter #5058)."""

LOAD_TOLERANCE_KG = 0.05  # a float-compare guard only (`load_progression.LOAD_TOLERANCE_KG`)

MODE_HOLD = "hold"
MODE_DOWN = "down"


def grind_rpe() -> float:
    from training.load_ramp import GRIND_LAST_SET_RPE

    return float(GRIND_LAST_SET_RPE)


def _f(v: Any) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _lb(kg: float) -> str:
    lb = float(kg) / 0.45359237
    return f"{lb:.0f} lb" if abs(lb - round(lb)) < 0.05 else f"{lb:.1f} lb"


def _working(session: dict[str, Any], min_reps: int | None = None) -> list[dict[str, Any]]:
    """The loaded working sets of one session, in order (warm-ups and the #5797 calibration set are not read; #6468, owner
    ruling 1: nor a set above the load the routine prescribed — `off_script.read_sets`)."""
    from training.off_script import read_sets

    cal = (session.get("calibration") or {}).get("set_index")
    out = []
    for i, st in read_sets(session.get("sets"), session.get("prescribed_kg"), rep_lo=min_reps, step=_f(session.get("prescribed_step_kg"))):
        if i == cal or str(st.get("type") or "normal").lower() in ("warmup", "warm_up", "warm-up"):
            continue
        if (_f(st.get("weight_kg")) or 0) > 0 and int(_f(st.get("reps")) or 0) > 0:
            out.append(st)
    return out


def e1rm_kg(weight_kg: float, reps: int, rpe: float | None) -> float | None:
    """The RPE-adjusted Epley e1RM of one set (reps + reps in reserve), or None — past `E1RM_MAX_REPS` (rule 4) or with no RPE."""
    if int(reps) > E1RM_MAX_REPS or rpe is None:
        return None
    return float(weight_kg) * (1 + (int(reps) + max(0.0, 10.0 - float(rpe))) / 30.0)


def _exposure(session: dict[str, Any], min_reps: int, max_reps: int | None) -> dict[str, Any] | None:
    work = _working(session, min_reps)
    qual = [st for st in work if int(_f(st.get("reps")) or 0) >= min_reps]
    if not qual:
        return None
    top = max(float(st["weight_kg"]) for st in qual)
    at_top = [st for st in qual if float(st["weight_kg"]) >= top - LOAD_TOLERANCE_KG]
    reps = [int(_f(st.get("reps")) or 0) for st in at_top]
    if max_reps and reps[0] > int(max_reps) + 1:
        return None  # another slot's work (a volume day's 8s for a 4–6 slot; a 21-rep calf set for an 8–15 slot)
    rpes = [_f(st.get("rpe")) for st in at_top]
    first = at_top[0]
    return {
        "date": str(session.get("date") or "")[:10],
        "top_kg": top,
        "reps": reps,
        "rpes": rpes,
        "last_rpe": _f(work[-1].get("rpe")),
        "top_rpe": rpes[0],
        "e1rm_kg": e1rm_kg(float(first["weight_kg"]), int(_f(first.get("reps")) or 0), _f(first.get("rpe"))),
    }


def exposures(
    template_id: str | None,
    history_index: dict[str, list],
    *,
    as_of: str | None,
    slot: dict[str, Any] | None,
    limit: int = RECENT_EXPOSURES,
) -> list[dict[str, Any]]:
    """This movement's last `limit` exposures for the slot before `as_of`, most recent first (module docstring)."""
    min_reps = int((slot or {}).get("min_reps") or 1)
    max_reps = (slot or {}).get("max_reps")
    rows = sorted((history_index or {}).get(template_id or "") or [], key=lambda s: str(s.get("date") or ""), reverse=True)
    out: list[dict[str, Any]] = []
    for s in rows:
        if as_of and str(s.get("date") or "") >= as_of:
            continue
        e = _exposure(s, min_reps, max_reps)
        if e is not None:
            out.append(e)
        if len(out) >= limit:
            break
    return out


def from_live(row: dict[str, Any]) -> dict[str, Any]:
    """A live-model exposure (`live_load.history`: {date, sets: [{kg, reps, rpe}]}) in this module's exposure shape."""
    sets = row.get("sets") or []
    top = max(float(st["kg"]) for st in sets)
    at_top = [st for st in sets if float(st["kg"]) >= top - LOAD_TOLERANCE_KG]
    rpes = [_f(st.get("rpe")) for st in at_top]
    first = at_top[0]
    return {
        "date": str(row.get("date") or "")[:10],
        "top_kg": top,
        "reps": [int(st["reps"]) for st in at_top],
        "rpes": rpes,
        "last_rpe": _f(sets[-1].get("rpe")),
        "top_rpe": rpes[0],
        "e1rm_kg": e1rm_kg(top, int(first["reps"]), rpes[0]),
    }


def latest_performed(template_id: str | None, history_index: dict[str, list], as_of: str | None) -> dict[str, Any] | None:
    """The latest session of the movement before `as_of` with a loaded working set — {date, top_kg} — whatever its reps."""
    for s in sorted((history_index or {}).get(template_id or "") or [], key=lambda s: str(s.get("date") or ""), reverse=True):
        if as_of and str(s.get("date") or "") >= as_of:
            continue
        work = _working(s)
        if work:
            return {"date": str(s.get("date") or "")[:10], "top_kg": max(float(st["weight_kg"]) for st in work)}
    return None


def grinding(e: dict[str, Any]) -> bool:
    """A grind (#6369, R2a): the session's LAST working set at RPE >= 9.5 — over every slot's RPE ceiling."""
    return e["last_rpe"] is not None and float(e["last_rpe"]) >= grind_rpe()


def _same_load(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return abs(float(a["top_kg"]) - float(b["top_kg"])) <= LOAD_TOLERANCE_KG


def reps_improved(latest: dict[str, Any], prev: dict[str, Any]) -> bool:
    """At the SAME top load, more reps over the sets both sessions carried at it (the first k, k = the fewer of the two)."""
    k = min(len(latest["reps"]), len(prev["reps"]))
    return k > 0 and sum(latest["reps"][:k]) > sum(prev["reps"][:k])


def grind_step_due(exps: list[dict[str, Any]]) -> bool:
    """OWNER RULING R2a (2026-11-29, resolving R2 rule 2 against #5861's "effort never lowers a load"): ONE load step down when
    the last TWO exposures were at the same load, EACH with its last working set at RPE >= 9.5, and the reps did not improve
    between them (same or fewer on the comparable sets). Reps that improved at the load HOLD it (effort without fatigue); one
    RPE 10 alone never moves a load. The live model reads the same predicate (`live_load._r2a_step_down`)."""
    if len(exps) < 2:
        return False
    latest, prev = exps[0], exps[1]
    if not effort_informative(exps[:2]):
        return False  # #5861 rule 3's point: RPE >= 9.5 on EVERY set (or none logged) says nothing about effort
    return _same_load(latest, prev) and grinding(latest) and grinding(prev) and not reps_improved(latest, prev)


def effort_informative(exps: list[dict[str, Any]]) -> bool:
    """The logged RPE can tell a grind from a habit: at least one set at the top load logged under 9.5 across these exposures.
    A lifter who logs 10 on every set (the #5861 red team's bench, 185 -> 105 in five weeks) is EFFORT UNKNOWN —
    `live_load.effort_unknown`'s own line, read here so the engine floor and the live model step down on one predicate."""
    return any(r is not None and r < grind_rpe() for e in exps for r in e["rpes"])


def falling_e1rm(exps: list[dict[str, Any]]) -> bool:
    """R2 rule 5: the e1RM (sets <= 12 reps, RPE logged) fell across the last 3 exposures, each top set at RPE >= 9."""
    run = exps[:3]
    if len(run) < 3 or any(e["e1rm_kg"] is None or e["top_rpe"] is None or e["top_rpe"] < DELOAD_SIGNAL_RPE for e in run):
        return False
    return run[0]["e1rm_kg"] < run[1]["e1rm_kg"] < run[2]["e1rm_kg"]


def step_down_kg(load_kg: float) -> float:
    """5–10 % under `load_kg`: the heaviest load on the engine's 5-lb grid at or under 95 % (`STEP_DOWN_PCT`)."""
    from training.rep_scheme import load_step_kg

    return load_step_kg(float(load_kg) * (100 - STEP_DOWN_PCT) / 100.0, down=True)


def decide(exps: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The base load from the last exposures (most recent first): {mode, kg, why, rule} — or None with none on record.

    Never a step up: the step is the gain rule's (`load_progression`), on top of this. Down ONE step only on R2a
    (`grind_step_due`). Two grinds at two DIFFERENT loads are not two at one load: he already stepped down between them
    (#6369's shoulder press, 95 then 90 — R2's worked check holds 90). Rule 5, a falling e1RM over three exposures at RPE 9+,
    is a deload SIGNAL: the load holds and no step up is taken this session (`hold_reason`) — never a cut on its own."""
    if not exps:
        return None
    latest = exps[0]
    load = float(latest["top_kg"])
    if grind_step_due(exps):
        why = f"two grinding sessions running at {_lb(load)}, reps not improving (last set RPE {grind_rpe():g}+)"
        return {"mode": MODE_DOWN, "kg": step_down_kg(load), "from_kg": load, "why": why, "rule": "2a"}
    held = "a grind holds" if grinding(latest) else "the top of the range at or under the target RPE first"
    out = {"mode": MODE_HOLD, "kg": load, "why": f"the latest load, {_lb(load)} on {latest['date']}: {held}", "rule": 1}
    if falling_e1rm(exps):
        out.update(deload_signal=True, why=f"e1RM falling 3 sessions running at RPE {DELOAD_SIGNAL_RPE:g}+: a deload signal, not a push")
        out["rule"] = 5
    return out


def _tier_gap(latest: dict[str, Any], history_index: dict[str, list], as_of: str | None, days_since_last_workout: int | None) -> int | None:
    """The OD1 tier's gap: the larger of the caller's days, the record's lifting gap, and this movement's own gap."""
    from common.pacific_time import parse_day_key

    from training.load_ramp import _lifting_gap_days

    a, b = parse_day_key(str(as_of or "")), parse_day_key(latest["date"])
    move = (a - b).days if (a is not None and b is not None) else None
    gaps = [int(d) for d in (days_since_last_workout, _lifting_gap_days(history_index, as_of), move) if d is not None]
    return max(gaps) if gaps else None


def apply(
    ramped: dict[str, Any],
    template_id: str | None,
    history_index: dict[str, list],
    *,
    as_of: str | None,
    slot: dict[str, Any] | None,
    days_since_last_workout: int | None = None,
) -> None:
    """IN PLACE, the last step of `load_ramp.v03_floor`. R2 binds as a CEILING on what the anchor-built passes wrote (the ramp,
    the #4408 hold, the OD1 re-entry, the #5428 achieved floor), never as a raise — every one of the 2026-11 specimens was an
    over-prescription, and those passes already guarantee subtract-only from below:

      * OD1 hold tier, the slot's reps known: the floor is at most the recent base (`decide` — the latest load, or a 5–10 %
        step down on grinding / falling evidence);
      * otherwise (re-entry, or a caller that cannot say the slot — #4149: a caller that knows less never asserts more): at
        most the latest performed load for this slot (rule 1: an anchor serves re-entry only, never above it).

    Recorded on `ramp.recent` on every ramped row — applies (it lowered the floor) or not, and why."""
    from training import layoff_tiers as lt

    r = ramped.get("ramp")
    if not r or not template_id or not as_of:
        return
    latest = latest_performed(template_id, history_index, as_of)
    if latest is None:
        r["recent"] = {"applies": False, "reason": "no performed session of this movement: the anchor's ramp stands", "rule": RULING}
        return
    gap = _tier_gap(latest, history_index, as_of, days_since_last_workout)
    tier = lt.od1_tier(gap)
    exps = exposures(template_id, history_index, as_of=as_of, slot=slot)
    before = float(ramped.get("floor_kg") or 0)
    rec: dict[str, Any] = {"applies": False, "tier": tier, "tier_gap_days": gap, "latest_performed": latest, "before_kg": before}
    rec.update({"exposures": exps, "rule": RULING, "e1rm_max_reps": E1RM_MAX_REPS})
    d = decide(exps) if tier == lt.TIER_HOLD and (slot or {}).get("min_reps") else None
    if d is None:
        # the latest performed load FOR THIS SLOT (a volume day's 12s are not a heavy slot's latest load); none: any reps
        ref = exps[0] if exps else latest
        d = {"mode": "cap", "kg": float(ref["top_kg"]), "why": f"never above the latest performed load ({ref['date']})", "rule": 1}
    rec["decision"] = d
    if before > float(d["kg"]) + LOAD_TOLERANCE_KG:
        rec.update(applies=True, kg=float(d["kg"]))
        ramped["floor_kg"] = rec["kg"]
        r["top_kg"] = ramped["floor_kg"]
    else:
        rec["reason"] = "the anchor-built load is at or under the recent base: it stands"
    r["recent"] = rec


def applied(floor: dict[str, Any] | None) -> dict[str, Any] | None:
    """The `ramp.recent` record when it set the floor, else None."""
    rec = ((floor or {}).get("ramp") or {}).get("recent") or {}
    return rec if rec.get("applies") else None


def label(floor: dict[str, Any] | None) -> str | None:
    """The floor's rationale words when the recent base set it (`routine_generator.floor_rule_label`), else None."""
    rec = applied(floor)
    if rec is None:
        return None
    d = rec["decision"]
    if d["mode"] == MODE_DOWN:
        return f"stepped down from {_lb(d['from_kg'])}: {d['why']} (R2, {ISSUE})"
    if d["mode"] == MODE_HOLD:
        return f"based on the last exposures — {d['why']} (R2, {ISSUE})"
    return f"re-entry, {d['why']} (R2, {ISSUE})"


def hold_reason(floor: dict[str, Any] | None) -> str | None:
    """A step DOWN holds the double progression this session (`load_progression.next_prescription(hold_reason=)`): its
    floor raise would put back the very load the step-down took off."""
    d = (((floor or {}).get("ramp") or {}).get("recent") or {}).get("decision") or {}
    if d.get("deload_signal"):
        return d["why"]  # R2 rule 5: no push this session, whether or not the ceiling bound
    rec = applied(floor)
    if rec is None or rec["decision"]["mode"] != MODE_DOWN:
        return None
    return f"stepped down — {rec['decision']['why']}"


def cue(floor: dict[str, Any]) -> str | None:
    """The chat / dry-run line for a recent-base load (`load_ramp.render_ramp_cue`), else None."""
    rec = applied(floor)
    if rec is None:
        return None
    seen = "; ".join(
        f"{_lb(e['top_kg'])} x {'/'.join(str(x) for x in e['reps'])}"
        + (f" @ RPE {e['last_rpe']:g}" if e["last_rpe"] is not None else "")
        + f" on {e['date']}"
        for e in rec.get("exposures") or []
    )
    return f"Load {_lb(float(floor['floor_kg']))} — {label(floor)}. Last sessions: {seen or 'none in range'}. Down on the day if you must, never up."
