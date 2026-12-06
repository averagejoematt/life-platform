"""load_ramp.py — v0.3 §3's entry ramp: the load a v0.3 session actually prescribes (#4090).

WHY THIS EXISTS

#4064 made 2026-09-24 the first full-body HEAVY session of block 1, and every working set
in it went through the #3927 prescription floor — which, with no layoff, IS the best load
carried at the current bodyweight band. So week 1 of a program the owner approved as a
return from detraining prescribed a 100 % top set. v0.3 §3 (approved 2026-09-21) says
otherwise, in one sentence:

    "Start at 60–65 % of the band-matched historical anchor after the 10–15 % detraining
     discount; ramp ~5 %/wk to week 6; ≤ 85 % of band e1RM until week 8; then hold."

THE RULE, AS ARITHMETIC

    top_kg = base_kg x (1 - discount) x ramp_pct(week)        to the NEAREST 5 lb (#4388)
    base_kg = band_e1rm_kg, or anchor_kg when novel-again      (#4388 — see the ruling below)
    top_kg <= cap_pct x band_e1rm_kg                           (the e1RM guard, rounded DOWN)
    ramp_pct(week) = min(start + step x (week - 1), cap_pct)   (held at cap_pct from then on)

  * `anchor_kg` is `routine_generator.band_matched_best` — the ONE definition of the band
    anchor (#3927), never re-derived here.
  * every number is read from `owner_redlines.REDLINES` (the machine twin of §3), so the
    provenance is the redline's: `lifting_sessions_per_wk.load_entry` (start / step /
    ramp_to_week / cap) and `load_anchoring.detraining_discount_pct`.
  * `start` is DERIVED, not picked: the ramp must reach the cap exactly at `ramp_to_week`,
    so start = cap - step x (ramp_to_week - 1) = 85 - 5 x 5 = 60. It is asserted to sit
    inside the declared 60–65 % — change any one number and the derivation either still
    lands in the band or refuses loudly.
  * the discount reads the deep end of `detraining_discount_pct`. #4090 took 15 % (the
    deep end of the owner's 10–15 % band); the owner ruled 10 % on 2026-09-23 (#4107), and
    the redline now carries [10, 10], so the ramp and every other reader see one number.
  * #4388 RULING — THE BASE IS BAND e1RM. The redline key says `start_pct_of_band_e1rm`
    and `max_pct_of_band_e1rm_until_week_8`; §3's prose says "of the band-matched historical
    anchor". #4090 read the prose as the anchor SET's load and applied e1RM only as the cap,
    so the 2026-09-28 squat floor was 60 % x 88.45 kg (195 lb x 5 on 09-24) = 53.5 kg
    (118 lb) for 8–12 reps. The owner reported that as a defect (2026-09-27), and his own
    hand-authored 09-28 routine loaded squat, leg curl and calf at "60 % of band e1RM"
    (squat 135 lb against 103.19 kg). The redline is his machine-readable wording and his
    own authoring follows it, so the ramp's percentage is now a share of the band e1RM —
    the same number the cap is a share of, so the ramp reaches the cap exactly at week 6
    (60 + 5 x 5 = 85) instead of stopping short of it.
  * #4388 — THE NOVEL-AGAIN EXCEPTION IS UNCHANGED. When the detraining discount applies
    (an anchor >= `DETRAINING_ANCHOR_AGE_DAYS` older than block 1, or undated — the pattern
    is novel-again), the base stays the anchor SET's load, exactly the #4090/#4107
    arithmetic. An Epley e1RM extrapolated from a set months old (the 09-28 trap bar: 225 lb
    x 5 on 2025-11-07, 325 days before) is not his current capacity, and the owner's own
    09-28 draft held the trap bar at this engine floor (55.5 kg) as a re-grooving session.
    `ramp.base` names which base a row used ("band_e1rm" | "anchor_set").

Rounding (owner ruling 2026-09-28, #4388) is to the NEAREST 5-lb step in the pound he loads —
`rep_scheme.load_step_kg`, the ONE rounding helper; the generator, the planner and the chat
commit gate all read it through this function. 60 % x 103.19 kg = 136.5 lb -> 135 lb, the load
he wrote by hand, so a week can land up to 2.5 lb under its exact percentage — the owner's call,
replacing #4090's round-UP-to-0.5-kg (which read 62.0 kg = 136.7 lb and refused his 135). The
e1RM cap is rounded DOWN on the same grid, so rounding never crosses it.

Week 1 therefore reads 0.90 x 0.60 = 54 % of an old (novel-again) anchor SET's load; week 6
onward, 0.90 x 0.85 = 76.5 %. A this-cycle anchor takes no discount (#4107) and ramps on its
band e1RM (#4388): 60 % of e1RM in week 1, 85 % — the cap itself — from week 6. On the
anchor-set base the e1RM cap cannot bind below the fraction cap by construction; on the e1RM
base it binds only through rounding (the ramp rounds to the nearest step, the cap DOWN). It is kept as a
guard either way, and `cap_bound` says when it did.

#4408 — THE RAMP IS A RE-ENTRY; A THIS-CYCLE LOAD AT THIS BAND IS HELD, NOT RAMPED UNDER

The ramp exists to bring him back to a load after time away from it. On 2026-09-29 it drafted
the bench top set (4–6 @ RPE 7–8) at 145 lb — 60 % of a band e1RM of 239 lb — six days after he
benched 205 x 5 @ RPE 8 at the same bodyweight band, with no discount (the anchor was this
cycle's) and no layoff: nothing to re-enter from. The routine's own note says the opposite rule
("a load below one already achieved at this bodyweight band, with no layoff, is a bug"). One rule
now, `achieved_hold`:

    top_kg = max(ramp top_kg, held_kg)
    held_kg = max over the qualifying sets of
              min(load_step_kg(e1RM_rpe / (1 + (target_reps + (10 - rpe_ceiling)) / 30), down=True), achieved_kg)
    e1RM_rpe = achieved_kg x (1 + (reps + RIR) / 30),  RIR = 10 - logged RPE

  * a QUALIFYING set: this cycle (`anchor_discount`'s own line — the detraining discount would
    NOT apply, < `DETRAINING_ANCHOR_AGE_DAYS` older than block 1; an older session is exactly what
    the ramp re-enters from), at the CURRENT band, before the session, and for at least the slot's
    rep floor. 205 x 5 qualifies for a 4–6 top set, not for an 8–12 set (205 lb was never moved for
    8): the 2026-09-28 squat (8–12) holds from 135 lb x 10, the load the owner wrote by hand — not
    from 195 lb x 5.
  * RPE-AWARE (driver review, PR #4417 — the owner's v0.5 brief, defect 3: RPE ceilings breached
    as the norm). A load he moved at RPE 9–10 is not a load he can move inside a slot capped at
    RPE 8, so holding it would re-prescribe the breach. The achieved set is converted to an
    RPE-adjusted e1RM with Epley on (reps + RIR) — the reps-in-reserve reading of RPE (Zourdos
    et al. 2016, J Strength Cond Res 30(1):267; Helms et al. 2016, Strength Cond J 38(4):42) — and
    the held load is what that e1RM allows at the slot's TARGET reps (the middle of its range) and
    its RPE CEILING (`slot_rpe_ceiling`, the charter's class band for the slot's exposure since
    #5058 — `training.effort_ceilings`, the high end of the ruled class band), rounded DOWN on
    the engine's one 5-lb grid (`rep_scheme.load_step_kg`), and never above the achieved load
    (it is a hold, not a progression). The one helper is Epley here because the repo's e1RM
    helpers (`band_e1rm_kg`, `stall_detector._e1rm_lb`) take no RPE. 205 x 5 @ RPE 8 into the 4–6
    top set @ <= 9 holds 205; 160 x 8 @ RPE 10 into a 6–10 slot @ <= 9 holds 155, not 160 (the
    charter compounds ceiling since #5058; at the pre-#5058 ceiling of 8 it held 150).
  * a set with NO logged RPE is read as at the ceiling: its hold is the achieved load, and the row
    says so (`hold.rpe_basis: "absent"`). `hold.rpe_basis` / `hold.e1rm_rpe_adjusted` record the
    basis on every row.
  * #5797 (owner ruling 2026-11-11): his RPE is CALIBRATED once it has been measured. The mean
    error of his calibration sets (actual - predicted reps in reserve, `training.rpe_calibration`)
    is added to the RIR of every RPE-logged set — only once n reaches the charter's
    `calibration.rpe.min_n` AND its interval excludes zero (`hold.rpe_basis:
    "rpe_adjusted_calibrated"`, `hold.rpe_calibration` the n, mean and interval). A calibration set
    itself (its RPE a prediction, its reps run to the first slow rep) is never a set to hold from.
  * #4503 OD1 (owner ruling 2026-09-30, `layoff_tiers`): the tier is the larger of the caller's days,
    the record's gap (`_lifting_gap_days`: the cron hands the generator a constant 2) and THIS
    movement's gap at this band, on the ONE layoff ladder (#6502, owner ruling 2026-12-02) — under the
    re-entry line held (qualifying sets from the same window), the re-entry rung about 10 % under the
    same slot-aware hold over the window up to the long line, the long line and past it the ramp — on a nearest-band
    fallback anchor (nothing at this band), or when the caller cannot say the slot (`slot` None or
    no RPE ceiling — the ramp alone, the lower number, so a caller that knows less can never refuse
    a draft that knows more: #4149).

The generator (`_enforce_load_floors`, the block's sets + its rationale tag), the planner
(`annotate_prescription`, the exposure) and the chat gate (`derive_load_floors`, the drafted sets
+ tag) all build the slot with `slot_of`, so the three still read one number.

#4397 — THE RAMP'S CAP IS REP-AWARE

After #4388 the ramp is a share of band e1RM on every session, and it reaches the redline's 85 % at
week 6 — but 85 % of e1RM is a ~5-rep load, so an 8–12 volume squat at week 6 would have been
prescribed ~87.5 kg, his 5-rep weight. The redline (`load_entry.max_pct_of_band_e1rm_until_week_8`)
carries no rep qualifier, so the cap now takes the lower of the two:

    top_kg <= min(cap_pct x band_e1rm, rep_ceiling_kg(band_e1rm, target_reps, rpe_ceiling))
    rep_ceiling_pct(reps, rpe) = 100 / (1 + (reps + RIR) / 30),   RIR = 10 - rpe

  * THE TABLE is the inverse of Epley's e1RM (Epley 1985, "Poundage Chart", Boyd Epley Workout,
    Body Enterprises, Lincoln NE) on (reps + reps in reserve): at RIR 0, 5 reps = 85.7 %, 8 = 78.9 %,
    10 = 75.0 %, 12 = 71.4 % — within ~3 points of the NSCA %1RM chart (Baechle & Earle, Essentials
    of Strength Training and Conditioning, 8 = 80 %, 10 = 75 %, 12 = 67 %). POPULATION-DERIVED
    (ADR-105 rule 4): nothing here is fitted to his own rep–load curve. The RIR reading of RPE is
    the #4417 hold's (Zourdos et al. 2016; Helms et al. 2016), and the e1RM is the ramp's own
    `band_e1rm_kg` — the same number the 85 % is a share of.
  * the slot's TARGET reps (the middle of its range) and its RPE CEILING come from `slot_of` — the
    same slot the hold reads. Volume 8–12 @ <= 9 -> 10 reps + 1 RIR = 73.2 %; moderate 6–10 @ <= 8
    -> 75.0 %; accessory 8–15 @ <= 9 -> 71.4 %. So the volume ramp binds from week 4 (75 % > 73.2 %).
  * THE HEAVY SLOT IS EXEMPT (owner ruling 2026-09-29, option (b)): the 4–6 @ <= 8 top set keeps the
    ramp's 85 %-of-band-e1RM week-6 redline. The table would read 81.1 % for it (85 % at RPE 8 is
    nearer a triple); the owner chose the redline. `ramp.rep_cap` still records the row, with
    `applies: False` and the ruling as its reason (`HEAVY_SLOT_RULING_4397`).
  * rounded DOWN on the one 5-lb grid (`rep_scheme.load_step_kg`), like the 85 % cap.
  * ONE helper, `rep_ceiling_kg`: the cap and the hold both call it, so they are the same function
    of an e1RM. The hold governs when it applies (it runs after the cap and only ever raises): its
    e1RM is the RPE-adjusted e1RM of a set he moved THIS cycle at THIS band for the slot's rep floor,
    better evidence than the RIR-0 Epley of the band anchor, and the hold is never above
    `rep_ceiling_kg` of its own e1RM. A set with no logged RPE is read AT the slot's ceiling (the
    #4417 docstring's own words) through the same helper. So the final load never exceeds what the
    one table allows on the best-evidenced e1RM (`ramp.rep_cap.governed_by` names which applied).
  * a caller that cannot say the slot's RPE ceiling (a hand draft with no rationale tag) caps at the
    LOWEST ceiling any program exposure carries — the lower number, so it can never refuse a draft
    the generator wrote with more knowledge (#4149). A slot with no reps at all has no rep ceiling;
    the row says so (`rep_cap.applies: False`).

Back-offs stay −10 % of the top set (`full_body_session._apply_back_offs`); they are the
one sanctioned set under the top-set floor, and `back_off_floor_kg` records it so the
commit gate (`recovery_authoring.audit_prescription`) checks them against their own floor.

SCOPE: v0.3 sessions only. `full_body_session` passes `v03_floor` into
`routine_generator._enforce_load_floors`; the muscle-budget (v0.1/v0.2) path and an
inactive program never reach this module.

#4107 — THE ANCHOR, WHEN THE CURRENT BAND HAS NONE, AND WHEN IT IS DISCOUNTED

`v03_floor` is the ONE v0.3 load path: the generator (`full_body_session`), the planner
(`annotate_prescription`) and the chat commit gate (`hevy_prescription_gate.
derive_load_floors`, the `draft_custom` path) all call it, and nothing else calls
`ramp_floor` or `nearest_band_anchor` (tests/test_v03_nearest_band_anchor_4107.py holds
that by AST). Two additions over #4090:

  * NEAREST-BAND FALLBACK. At 315 lb (band 310–319) the three heavy anchors of block 1 —
    leg press, flat DB bench, machine row — have no session in the band at all, so the
    #3927 floor returned `no_band_matched_history` and the 09-24 session said "choose your
    own weight" on exactly the lifts that matter. When (and only when) the current band has
    no history, the anchor comes from the nearest band he HAS lifted in, picked by
    `band_reference.resolve_band` — the platform's one nearest-band rule — over this
    movement's own per-band session counts, and the best load inside that band is
    `routine_generator.band_matched_best` evaluated at that band. The row carries
    `anchor_band`, `anchor_date`, `anchor_band_distance_lb` and `fallback: "nearest_band"`.
    Widening is not capped at `band_reference.MAX_WIDENING` (a walking-VOLUME bound): the
    issue's rule is "the nearest band he has actually lifted in", so the bound is his own
    record, and the distance is stated on the row instead of being hidden by a refusal.
    "Bodyweight-adjusted" is the band SELECTION (nearest by bodyweight); the load itself is
    NOT scaled by a bodyweight ratio — there is no evidence base in this repo for scaling a
    machine or dumbbell load by bodyweight, and at a heavier current bodyweight the only
    direction such a scale could move is up, which §3 does not license. The ramp's 54 %
    week-1 share is the conservatism.
  * THE DISCOUNT HAS AN AGE. §3 says "after the 10–15 % detraining discount": a discount
    for detraining, so an anchor he set days ago is not detrained. It applies only when the
    anchor is at least `DETRAINING_ANCHOR_AGE_DAYS` (28) older than the program's block-1
    start (`program_structure.BLOCK_CALENDAR['block_1_start']`, 2026-09-24). Measured to
    the block start rather than to each session's date, so the decision is FIXED per anchor
    for the whole program: an age measured to the session date would flip an in-cycle anchor
    to discounted four weeks in and cut the load 10 % mid-ramp, against "Loads HOLD". 28 d
    is population-derived (ADR-105 rule 4): short-term training cessation of under ~4 weeks
    largely preserves maximal strength in trained lifters (Mujika & Padilla 2000, Sports Med
    30(2); McMaster et al. 2013, Sports Med 43(6)); the owner's own calibration of the
    10–15 % band came from a ~10-week layoff (`owner_redlines.load_anchoring.note`), well
    past it. Every anchor set in cycle 17 before block 1 (genesis 2026-09-06, 18 d earlier)
    sits inside the 28 d, so none is discounted.
"""

from __future__ import annotations

from typing import Any

from training import off_script, recent_load
from training.rep_scheme import load_step_kg

ISSUE = "#4090"
SECTION = "TRAINING_PROGRAM_v0.3.md §3 — 'Start at 60–65 % of the band-matched historical anchor after the 10–15 % detraining discount'"

# #4107 — the detraining discount applies to an anchor at least this many days older than
# block 1's start. Population-derived (ADR-105 rule 4): < ~4 weeks of cessation largely
# preserves maximal strength (Mujika & Padilla 2000; McMaster et al. 2013). See the module
# docstring for why the age is measured to the block start and not to the session date.
DETRAINING_ANCHOR_AGE_DAYS = 28

FALLBACK_NEAREST_BAND = "nearest_band"

# #4388: what the week's percentage is a share of. Band e1RM is the rule; the anchor set's own
# load is the novel-again exception (the detraining discount applies), unchanged from #4090.
BASE_BAND_E1RM = "band_e1rm"
BASE_ANCHOR_SET = "anchor_set"
_BASE_LABEL = {BASE_BAND_E1RM: "band e1RM", BASE_ANCHOR_SET: "band anchor set (novel-again: an old anchor's e1RM is not today's)"}


def params() -> dict[str, Any]:
    """Every constant the ramp uses, read from `owner_redlines` — with provenance."""
    from training import owner_redlines

    lift = owner_redlines.REDLINES["lifting_sessions_per_wk"]
    entry = lift["load_entry"]
    anchoring = owner_redlines.REDLINES["load_anchoring"]
    lo, hi = entry["start_pct_of_band_e1rm"]
    step = int(entry["ramp_pct_per_wk"])
    to_week = int(entry["ramp_to_week"])
    cap = int(entry["max_pct_of_band_e1rm_until_week_8"])
    start = cap - step * (to_week - 1)
    if not lo <= start <= hi:
        raise ValueError(f"load ramp: derived start {start}% (cap {cap} - {step} x {to_week - 1}) is outside the redline's {lo}–{hi}%")
    _d_lo, d_deep = anchoring["detraining_discount_pct"]
    return {
        "start_pct": start,
        "start_pct_declared": [lo, hi],
        "step_pct_per_wk": step,
        "ramp_to_week": to_week,
        "cap_pct": cap,
        "then": entry.get("then"),
        "discount_pct": int(d_deep),
        "discount_pct_declared": list(anchoring["detraining_discount_pct"]),
        "provenance": {
            "load_entry": "owner_redlines.REDLINES['lifting_sessions_per_wk']['load_entry'] (" + str(lift.get("provenance")) + ")",
            "discount": "owner_redlines.REDLINES['load_anchoring']['detraining_discount_pct'] ("
            + str(anchoring.get("detraining_discount_provenance") or anchoring.get("provenance"))
            + ")",
            "section": SECTION,
        },
    }


def ramp_pct(week: int | None, p: dict[str, Any] | None = None) -> int:
    """The week's share of the ramp's base (band e1RM, or a novel-again anchor set — #4388), in whole percent. Week < 1 (or unknown) is week 1."""
    p = p or params()
    w = max(1, int(week or 1))
    return min(p["start_pct"] + p["step_pct_per_wk"] * (w - 1), p["cap_pct"])


def _floor_half_kg(kg: float) -> float:
    return int(kg * 2) / 2


def band_e1rm_kg(best_kg: float, reps: list[int] | None) -> float:
    """Epley e1RM of the anchor set. No reps recorded -> the load itself (the conservative read). #6372 (owner ruling R2,
    rule 4): reps past `recent_load.E1RM_MAX_REPS` (12) are read AT 12 — Epley is not extrapolated from a 15–21-rep set
    (500 x 15 read 750, and 71 % of it prescribed 535 against a best of 500)."""
    r = min(max([int(x) for x in (reps or []) if x] or [0]), recent_load.E1RM_MAX_REPS)
    return float(best_kg) * (1 + r / 30.0) if r > 0 else float(best_kg)


def _rep_range_of(sets: list[Any] | None) -> tuple[int, int] | None:
    """(lowest rep floor, highest rep ceiling) among an exercise's working sets, or None.

    Reads an IR `Set` / wire dict (`rep_range_start`/`rep_range_end`, else `reps`) and a
    `program_structure` exposure set (`reps: [lo, hi]`). Warm-ups are not working sets."""
    lows: list[int] = []
    highs: list[int] = []
    for s in sets or []:
        get = s.get if isinstance(s, dict) else (lambda k, _s=s: getattr(_s, k, None))
        if str(get("type") or "normal").lower() == "warmup":
            continue
        reps = get("reps")
        pair = list(reps) if isinstance(reps, (list, tuple)) and reps else [reps, reps]
        lo = get("rep_range_start") if get("rep_range_start") is not None else pair[0]
        hi = get("rep_range_end") if get("rep_range_end") is not None else pair[-1]
        try:
            lo_n, hi_n = int(lo), int(hi if hi is not None else lo)
        except (TypeError, ValueError):
            continue
        if lo_n > 0:
            lows.append(lo_n)
            highs.append(max(lo_n, hi_n))
    return (min(lows), max(highs)) if lows else None


def slot_rpe_ceiling(intensity: str | None) -> int | None:
    """The RPE ceiling of a program exposure (#4408 review), read off the charter since #5058.

    `program_structure.EXPOSURES[intensity]["effort"]` names the class band the slot is
    prescribed at (heavy / moderate / volume: the compounds band; accessory: the compounds band
    for its earlier sets — the slot's load is set by those, the last set's band is a cue); the
    ceiling is that band's high end (`training.effort_ceilings`, `effort_ceilings.by_movement_class`).
    None for an unknown intensity or an unreadable charter — the caller then gets no hold (the ramp alone)."""
    from training import effort_ceilings, program_structure

    spec = program_structure.EXPOSURES.get(str(intensity or "")) or {}
    c = effort_ceilings.ceiling(spec["effort"]) if spec.get("effort") else None
    return int(c) if c is not None else None


def slot_of(sets: list[Any] | None, intensity_or_tag: str | None) -> dict[str, Any] | None:
    """The slot a hold is computed for: rep floor, target reps (the middle of the range) and the
    RPE ceiling. `intensity_or_tag` is an exposure intensity or an IR `rationale_tag`
    ("anchor:row:heavy" — its last field). None when the sets say no reps."""
    rng = _rep_range_of(sets)
    if rng is None:
        return None
    intensity = str(intensity_or_tag or "").split(":")[-1] or None
    # #6372: `max_reps` — the recent base (`recent_load.exposures`) never reads another slot's work as this slot's exposure
    return {
        "min_reps": rng[0],
        "target_reps": (rng[0] + rng[1]) // 2,
        "rpe_ceiling": slot_rpe_ceiling(intensity),
        "intensity": intensity,
        "max_reps": rng[1],
    }


def rpe_adjusted_e1rm_kg(weight_kg: float, reps: int, rpe: float) -> float:
    """Epley on (reps + RIR), RIR = 10 - RPE (floored at 0): the reps-in-reserve reading of RPE. The hold passes a
    CALIBRATED RPE (#5797: the logged RPE minus his measured RIR error, `_calibration_basis`) — the same RIR shift."""
    return float(weight_kg) * (1 + (int(reps) + max(0.0, 10.0 - float(rpe))) / 30.0)


REP_TABLE_SOURCE = (
    "inverse Epley on (reps + RIR), RIR = 10 - RPE — population-derived (ADR-105 rule 4): Epley 1985 'Poundage Chart'; "
    "RIR reading of RPE per Zourdos et al. 2016 / Helms et al. 2016; agrees with the NSCA %1RM chart within ~3 points to 12 reps (#4397)"
)


def rep_ceiling_pct(target_reps: int, rpe_ceiling: float) -> float:
    """The most a set of `target_reps` at RPE <= `rpe_ceiling` can carry, as % of e1RM (#4397): the
    rep -> %1RM table, 100 / (1 + (reps + RIR) / 30). The inverse of `rpe_adjusted_e1rm_kg`."""
    return 100.0 / (1 + (int(target_reps) + max(0.0, 10.0 - float(rpe_ceiling))) / 30.0)


def rep_ceiling_kg(e1rm_kg: float, target_reps: int, rpe_ceiling: float) -> float:
    """THE rep-aware load ceiling (#4397) — `rep_ceiling_pct` of `e1rm_kg`, rounded DOWN on the one
    5-lb grid. The ramp's cap and the #4408 hold both call it, so they cannot disagree on the table."""
    return load_step_kg(float(e1rm_kg) * rep_ceiling_pct(target_reps, rpe_ceiling) / 100.0, down=True)


HEAVY_SLOT_RULING_4397 = (
    "owner ruling 2026-09-29 (b): the heavy slot keeps the ramp's 85% week-6 redline; the rep-aware cap "
    "applies to the moderate, volume and accessory slots only (#4397)"
)


def lowest_program_rpe_ceiling() -> int:
    """The lowest RPE ceiling any program exposure carries — the rep cap's read for a slot whose
    intensity is unknown (#4149: a caller that knows less must land at or under the generator)."""
    from training import program_structure

    return min(c for c in (slot_rpe_ceiling(i) for i in program_structure.EXPOSURES) if c is not None)


def achieved_hold(
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    *,
    slot: dict[str, Any] | None,
    as_of: str | None = None,
    tolerance_days: int | None = None,
    p: dict[str, Any] | None = None,
    since: str | None = None,
    any_band: bool = False,
) -> dict[str, Any] | None:
    """The best RPE-adjusted hold over the sets moved for >= the slot's rep floor at the current band
    this cycle, before `as_of` — or None (#4408; module docstring for the arithmetic). `since` (#4503
    OD1) reads "this cycle" as on/after that date instead of the block-1 line. `any_band` (#5428, the
    achieved-load floor) reads every weighed set, whatever band its bodyweight fell in."""
    from training.band_reference import band_key
    from training.exercise_history import BODYWEIGHT_TOLERANCE_DAYS, nearest_bodyweight

    if not template_id or not current_weight_lb or not slot or not slot.get("min_reps") or not slot.get("rpe_ceiling"):
        return None
    min_reps, target, ceiling = int(slot["min_reps"]), int(slot["target_reps"]), int(slot["rpe_ceiling"])
    p = p or params()
    band = band_key(float(current_weight_lb))
    tol = BODYWEIGHT_TOLERANCE_DAYS if tolerance_days is None else tolerance_days
    best: dict[str, Any] | None = None
    sessions = (history_index or {}).get(template_id) or []
    calibration = _calibration_basis(sessions)
    by_date: dict[str, dict[str, Any]] = {}  # #6369: each read session's own best hold, top load and last-set RPE
    for s in sessions:
        d = str(s.get("date") or "")
        if (as_of and d >= as_of) or (d < since if since else anchor_discount(d, p)[1]["applies"]):
            continue
        lbs = nearest_bodyweight(d, weight_index, tol)
        if lbs is None or (band_key(lbs) != band and not any_band):
            continue
        # #6468 (charter 1.54.0): a grind above the prescription is never held from; a clean one at most one step over it
        read = off_script.read_sets(
            s.get("sets"), s.get("prescribed_kg"), rep_lo=min_reps, ceiling_rpe=ceiling, step=s.get("prescribed_step_kg")
        )
        work = [st for _i, st in read if float(st.get("weight_kg") or 0) > 0]
        if work:
            last_rpe = work[-1].get("rpe")
            by_date[d] = {
                "top_kg": max(float(st.get("weight_kg") or 0) for st in work),
                "last_rpe": float(last_rpe) if last_rpe is not None else None,
                "best": None,
            }
        cal_index = (s.get("calibration") or {}).get("set_index")
        for i, st in read:
            w, r = float(st.get("weight_kg") or 0), int(st.get("reps") or 0)
            # #5797: a calibration set's RPE is a PREDICTION and its reps run to the first slow rep — not a set to hold from
            if w <= 0 or r < min_reps or i == cal_index:
                continue
            rpe = st.get("rpe")
            if r > recent_load.E1RM_MAX_REPS:
                # #6372 (R2 rule 4): no e1RM from a set past 12 reps — high-rep work holds its load and progresses by reps
                e1, basis, held = None, "high_rep_load", w
            elif rpe is None:
                # no RPE logged: read AT the ceiling (#4397 — through the same rep table as the cap). At or
                # past the target reps that is the load itself; between the rep floor and the target it is
                # what the table allows for the target, so a 6-rep set never holds an 8-rep slot at its load.
                e1, basis = None, "absent"
                held = w if r >= target else min(rep_ceiling_kg(rpe_adjusted_e1rm_kg(w, r, ceiling), target, ceiling), w)
            else:
                # #5797: RIR + offset == RPE - offset; the offset is 0 until the calibration interval excludes zero
                e1 = rpe_adjusted_e1rm_kg(w, r, float(rpe) - calibration["rir_offset"])
                held = min(rep_ceiling_kg(e1, target, ceiling), w)
                basis = "rpe_adjusted_calibrated" if calibration["adjusts"] else "rpe_adjusted"
            cand = {
                "weight_kg": w,
                "reps": r,
                "rpe": float(rpe) if rpe is not None else None,
                "date": d,
                "bodyweight_lb": round(float(lbs), 1),
                "band": band_key(lbs),
                "held_kg": held,
                "rpe_basis": basis,
                "e1rm_rpe_adjusted": round(e1, 3) if e1 is not None else None,
                "target_reps": target,
                "rpe_ceiling": ceiling,
                "rpe_calibration": calibration,
            }
            mine = by_date.get(d)
            if mine is not None and (mine["best"] is None or held > mine["best"]["held_kg"]):
                mine["best"] = cand
            if best is None or (held, d) > (best["held_kg"], best["date"]):
                best = cand
    return _latest_grind(best, by_date)


GRIND_LAST_SET_RPE = 9.5
"""#6369 (owner, 2026-11-29): a session whose last working set ran at RPE >= 9.5 was a grind. platform-proposed threshold: the
half-point under failure, where the load rule (`hevy_note_grammar.load_rule_line`) never steps a load up."""


def stepped_down_label(a: dict[str, Any]) -> str:
    """#6369: the floor's rationale words for a hold read from a lighter latest grind (`_latest_grind`)."""
    down = a.get("stepped_down_from") or {}
    return (
        f"held from the {a.get('date')} performance — lighter than {down.get('date')} and its last set at "
        f"RPE {a.get('grind_last_set_rpe'):g}, so the heavier load waits for the load rule (#6369)"
    )


def _latest_grind(best: dict[str, Any] | None, by_date: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """#6369: the hold never reaches back past a harder, lighter latest session. When the LATEST session read moved a lower top
    load than the best's and its last working set was a grind (RPE >= `GRIND_LAST_SET_RPE`), the hold is that session's own:
    he stepped down and it was still hard, so the cycle's best is not today's start (2026-11-29: 95 x 8 @ 8.5 on 11-15, then
    90 x 8 @ 9 / 9 / 10 on 11-22 — the draft prescribed 95 x 3). The load rule decides any step up from there."""
    if best is None or not by_date:
        return best
    latest_day = max(by_date)
    latest = by_date[latest_day]
    if (
        latest_day > best["date"]
        and latest["best"] is not None
        and latest["top_kg"] < float(best["weight_kg"]) - 1e-9
        and latest["last_rpe"] is not None
        and latest["last_rpe"] >= GRIND_LAST_SET_RPE
    ):
        stepped = {k: best[k] for k in ("weight_kg", "reps", "rpe", "date", "held_kg")}
        return {**latest["best"], "stepped_down_from": stepped, "grind_last_set_rpe": latest["last_rpe"]}
    return best


def _calibration_basis(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """#5797: this movement's RPE calibration (`rpe_calibration.hold_basis`) — its n, mean error and interval, and the
    RIR offset the hold applies (0 until n reaches the charter's minimum AND the interval excludes zero)."""
    from training import rpe_calibration

    return rpe_calibration.hold_basis(sessions)


def block_1_start() -> str:
    """The program's block-1 start — the ONE date the anchor's age is measured to (#4107)."""
    from training import program_structure

    return str(program_structure.BLOCK_CALENDAR["block_1_start"])


def anchor_discount(anchor_date: str | None, p: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    """(discount %, the ruling) for one anchor (#4107).

    The deepest documented discount when the anchor is at least `DETRAINING_ANCHOR_AGE_DAYS`
    older than block 1's start; 0 when it is younger (a load set this cycle is not detrained,
    and discounting it would take the ramp twice). An anchor with no readable date is treated
    as old — the conservative read, and the #4090 behaviour."""
    from common.pacific_time import parse_day_key

    p = p or params()
    start = block_1_start()
    a, b = parse_day_key(str(anchor_date or "")[:10]), parse_day_key(start)
    age = (b - a).days if (a is not None and b is not None) else None
    applies = age is None or age >= DETRAINING_ANCHOR_AGE_DAYS
    pct = int(p["discount_pct"]) if applies else 0
    return pct, {
        "applies": applies,
        "discount_pct": pct,
        "anchor_date": anchor_date,
        "anchor_age_days_at_block_1": age,
        "threshold_days": DETRAINING_ANCHOR_AGE_DAYS,
        "measured_to": f"block 1 start {start}",
        "rule": (
            f"the {p['discount_pct']}% detraining discount applies to an anchor >= {DETRAINING_ANCHOR_AGE_DAYS} d older than "
            f"block 1 ({start}); younger anchors are this cycle's and are not detrained (#4107)"
        ),
        "threshold_provenance": (
            "population-derived (ADR-105 rule 4): < ~4 weeks of training cessation largely preserves maximal strength "
            "(Mujika & Padilla 2000, Sports Med 30(2); McMaster et al. 2013, Sports Med 43(6))"
        ),
    }


def ramp_floor(floor: dict[str, Any], week: int | None) -> dict[str, Any]:
    """A `prescription_floor` result, re-based onto the week's ramp. Pure; returns a copy.

    #4388: the week's percentage is of band e1RM, except for a novel-again anchor (the
    detraining discount applies), which keeps the anchor-set base — `ramp.base` says which.

    Recomputes from `best_kg` (the undiscounted band anchor), so a layoff discount the floor
    may already have taken is never applied twice. A floor without a band-matched anchor
    passes through unchanged — no anchor, no ramp, and the status says which absence.
    The detraining discount is `anchor_discount`'s: the deep end for an old anchor, 0 for
    one set this cycle (#4107)."""
    out = dict(floor or {})
    if out.get("status") != "ok" or not out.get("best_kg"):
        return out
    p = params()
    pct = ramp_pct(week, p)
    anchor = float(out["best_kg"])
    basis = out.get("basis") or {}
    discount, discount_ruling = anchor_discount(basis.get("date"), p)
    e1rm = band_e1rm_kg(anchor, basis.get("reps"))
    # #4388: the percentage is of band e1RM (the redline's wording and the owner's own 09-28
    # authoring); a novel-again anchor — one the detraining discount applies to — keeps the
    # anchor-set base, unchanged from #4090/#4107 (see the module docstring).
    base_kind = BASE_ANCHOR_SET if discount_ruling["applies"] else BASE_BAND_E1RM
    base = anchor if base_kind == BASE_ANCHOR_SET else e1rm
    discounted = base * (100 - discount) / 100.0
    raw = discounted * pct / 100.0
    cap_kg = e1rm * p["cap_pct"] / 100.0
    # #4388 owner ruling: NEAREST 5-lb step for the ramp, DOWN for the cap — one helper (rep_scheme)
    top = min(load_step_kg(raw), load_step_kg(cap_kg, down=True))
    out["floor_kg"] = top
    out["discount_pct"] = discount
    out["layoff_reason"] = None
    out["ramp"] = {
        "week": max(1, int(week or 1)),
        "ramp_pct": pct,
        "discount_pct": discount,
        "discount": discount_ruling,
        "anchor_kg": anchor,
        "band_e1rm_kg": round(e1rm, 3),
        "base": base_kind,
        "base_kg": round(base, 3),
        "discounted_base_kg": round(discounted, 3),
        "cap_kg": round(cap_kg, 3),
        "cap_bound": cap_kg < raw,
        "top_kg": top,
        "pct_of_anchor": round(100.0 * top / anchor, 1),
        "pct_of_band_e1rm": round(100.0 * top / e1rm, 1),
        "pct_of_discounted_base": round(100.0 * top / discounted, 1),
        "rule": (
            f"v0.3 §3 entry ramp: {pct}% of the {_BASE_LABEL[base_kind]} after a {discount}% detraining discount "
            f"(start {p['start_pct']}%, +{p['step_pct_per_wk']}%/wk to week {p['ramp_to_week']}, <= {p['cap_pct']}% of band e1RM, "
            f"then {p['then']})"
        ),
        "provenance": p["provenance"],
    }
    return out


def _per_band_sessions(
    template_id: str,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    as_of: str | None,
    tolerance_days: int | None,
) -> dict[str, dict[str, Any]]:
    """This movement's LOADED, weighed sessions per bodyweight band — the evidence
    `resolve_band` ranks. Same filters as `band_matched_best` (as_of, weigh-in tolerance, a
    top set above 0), so a band offered here is one `band_matched_best` can answer from."""
    from training.band_reference import band_key
    from training.exercise_history import BODYWEIGHT_TOLERANCE_DAYS, nearest_bodyweight

    tol = BODYWEIGHT_TOLERANCE_DAYS if tolerance_days is None else tolerance_days
    bands: dict[str, dict[str, Any]] = {}
    for s in (history_index or {}).get(template_id) or []:
        d = str(s.get("date") or "")
        if as_of and d >= as_of:
            continue
        if float(s.get("top_weight_kg") or 0) <= 0:
            continue
        lbs = nearest_bodyweight(d, weight_index, tol)
        if lbs is None:
            continue
        # `n_weighins` is the count `resolve_band` gates on (min 1 here: one session IS
        # history). `n_days` is 0 on purpose: resolve_band's first pass ranks by the
        # walking-VOLUME floor (21 effective days), which is not a load question — a band
        # with more sessions must never outrank a NEARER band with fewer.
        row = bands.setdefault(band_key(lbs), {"n_weighins": 0, "n_days": 0, "sessions": 0})
        row["n_weighins"] += 1
        row["sessions"] += 1
    return bands


def nearest_band_anchor(
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    as_of: str | None = None,
    tolerance_days: int | None = None,
) -> dict[str, Any] | None:
    """The band anchor from the NEAREST band with history, or None (#4107).

    `band_reference.resolve_band` picks the band (nearest by bodyweight; ties to the heavier
    band, its own rule), widened as far as his record reaches; `band_matched_best` then
    answers inside that band, so the anchor is the same definition the in-band floor uses."""
    from training.band_reference import BAND_WIDTH_LB, band_key, band_low, resolve_band
    from training.routine_generator import band_matched_best

    if not template_id or not current_weight_lb:
        return None
    bands = _per_band_sessions(template_id, history_index, weight_index, as_of, tolerance_days)
    if not bands:
        return None
    target = band_low(band_key(float(current_weight_lb)))
    reach = max(abs(band_low(k) - target) // BAND_WIDTH_LB for k in bands)
    picked = resolve_band(float(current_weight_lb), bands, max_widening=max(1, int(reach)), min_weighins=1)
    if not picked or picked.get("exact"):
        return None
    anchor = band_matched_best(
        template_id, history_index, weight_index, float(band_low(picked["band"])), as_of=as_of, tolerance_days=tolerance_days
    )
    if anchor.get("status") != "ok":
        return None
    anchor["fallback"] = {
        "kind": FALLBACK_NEAREST_BAND,
        "band_requested": picked["band_requested"],
        "anchor_band": picked["band"],
        "anchor_band_distance_lb": picked["band_distance_lb"],
        "sessions_in_anchor_band": int(picked.get("sessions") or 0),
        "bands_with_history": sorted(bands, key=band_low),
        "resolver": "band_reference.resolve_band (nearest by bodyweight, ties to the heavier band), widened to his whole record",
        "load_scaling": "none — the load is the anchor band's best as lifted; bodyweight picks the band, it does not scale the load",
    }
    return anchor


def v03_floor(
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    days_since_last_workout: int | None = None,
    as_of: str | None = None,
    tolerance_days: int | None = None,
    *,
    week: int | None,
    slot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """THE v0.3 load for one movement (#4090 + #4107 + #4408): band anchor -> nearest-band
    fallback -> the week's ramp -> the achieved-load hold. Same leading signature as
    `routine_generator.prescription_floor`, so `_enforce_load_floors` takes either. The ramp
    re-bases from the undiscounted anchor and applies its own discount; the days since the last
    workout decide only the OD1 tier on the layoff ladder (`layoff_tiers`, #6502) — whether the #4408 hold applies.

    Every returned row names its anchor: `anchor_band`, `anchor_date`, and `fallback`
    (None when the current band answered, "nearest_band" when it did not)."""
    from training.routine_generator import prescription_floor

    floor = prescription_floor(
        template_id,
        history_index,
        weight_index,
        current_weight_lb,
        days_since_last_workout=None,
        as_of=as_of,
        tolerance_days=tolerance_days,
    )
    floor["fallback"] = None
    if floor.get("status") == "no_band_matched_history":
        near = nearest_band_anchor(template_id, history_index, weight_index, current_weight_lb, as_of=as_of, tolerance_days=tolerance_days)
        if near is not None:
            in_band = {k: floor.get(k) for k in ("sessions_in_band", "sessions_other_band", "sessions_unweighed")}
            floor.update({k: near[k] for k in ("best_kg", "basis", "status")})
            floor["floor_kg"] = float(near["best_kg"])
            floor["fallback"] = FALLBACK_NEAREST_BAND
            floor["fallback_detail"] = {**near["fallback"], "current_band_counts": in_band}
    ramped = ramp_floor(floor, week)
    _apply_rep_cap(ramped, slot)  # #4397: before the hold — the hold only ever raises, on its own e1RM
    _apply_hold(
        ramped,
        template_id,
        history_index,
        weight_index,
        current_weight_lb,
        days_since_last_workout,
        as_of,
        tolerance_days,
        slot,
    )
    _apply_achieved_floor(ramped, template_id, history_index, weight_index, current_weight_lb, as_of, tolerance_days, slot)
    # #6372/#6373 (owner ruling R2): in the OD1 hold tier the load IS the movement's last exposures; an anchor serves re-entry
    # only, never above the latest performed load — the LAST step, so nothing above it can put the anchor back
    recent_load.apply(ramped, template_id, history_index, as_of=as_of, slot=slot, days_since_last_workout=days_since_last_workout)
    basis = ramped.get("basis") or {}
    ramped["anchor_band"] = (ramped.get("fallback_detail") or {}).get("anchor_band") or (ramped.get("band") if basis else None)
    ramped["anchor_date"] = basis.get("date")
    return ramped


def _apply_rep_cap(ramped: dict[str, Any], slot: dict[str, Any] | None) -> None:
    """#4397, IN PLACE: cap the ramped floor at what the slot's target reps at its RPE ceiling allow
    of band e1RM (`rep_ceiling_kg`; module docstring). Records `ramp.rep_cap` on every ramped row."""
    r = ramped.get("ramp")
    if not r:
        return
    if (slot or {}).get("intensity") == "heavy":
        # Owner ruling 2026-09-29, option (b): the heavy top set (4–6 @ <= 8) keeps the ramp's own
        # ceiling, the 85 %-of-band-e1RM week-6 redline, and is NOT rep-capped (the table would read
        # 81.1 %). The rep-aware cap governs the moderate, volume and accessory slots only.
        r["rep_cap"] = {
            "applies": False,
            "binds": False,
            "slot": slot,
            "governed_by": "ramp",
            "reason": HEAVY_SLOT_RULING_4397,
        }
        return
    target = int((slot or {}).get("target_reps") or 0)
    if target <= 0:
        r["rep_cap"] = {"applies": False, "binds": False, "slot": slot, "reason": "no slot reps: nothing to read the rep table at"}
        return
    ceiling, ceiling_basis = (slot or {}).get("rpe_ceiling"), "slot"
    if not ceiling:
        ceiling, ceiling_basis = lowest_program_rpe_ceiling(), "unknown intensity: the lowest program ceiling (#4149)"
    e1rm = band_e1rm_kg(float(ramped["best_kg"]), (ramped.get("basis") or {}).get("reps"))
    cap = rep_ceiling_kg(e1rm, target, ceiling)
    ramp_top = float(ramped.get("floor_kg") or 0)
    binds = cap < ramp_top - 1e-9
    r["rep_cap"] = {
        "applies": True,
        "binds": binds,
        "target_reps": target,
        "rpe_ceiling": int(ceiling),
        "rir": max(0, 10 - int(ceiling)),
        "ceiling_basis": ceiling_basis,
        "pct_of_band_e1rm": round(rep_ceiling_pct(target, ceiling), 1),
        "cap_kg": cap,
        "ramp_top_kg": ramp_top,
        "governed_by": "rep_cap" if binds else "ramp",
        "table": REP_TABLE_SOURCE,
        "rule": "the ramp's cap = min(the week's % of band e1RM, the rep table's % for the slot's target reps at its RPE ceiling) (#4397)",
    }
    if binds:
        ramped["floor_kg"] = cap
        r["top_kg"] = cap
        r["pct_of_band_e1rm"] = round(100.0 * cap / e1rm, 1)
        r["pct_of_anchor"] = round(100.0 * cap / float(r["anchor_kg"]), 1)
        r["pct_of_discounted_base"] = round(100.0 * cap / float(r["discounted_base_kg"]), 1)


def _lifting_gap_days(history_index: dict[str, list], as_of: str | None) -> int | None:
    """Days from the last loaded session on record to `as_of` — the layoff read from the evidence,
    whatever a caller passes (the cron hands the generator a constant). None: nothing on record."""
    from common.pacific_time import parse_day_key

    latest = max(
        (str(s.get("date") or "") for ss in (history_index or {}).values() for s in ss or [] if str(s.get("date") or "") < (as_of or "~")),
        default="",
    )
    a, b = parse_day_key(str(as_of or "")), parse_day_key(latest)
    return (a - b).days if (a is not None and b is not None) else None


def _apply_hold(
    ramped: dict[str, Any],
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    days_since_last_workout: int | None,
    as_of: str | None,
    tolerance_days: int | None,
    slot: dict[str, Any] | None,
) -> None:
    """#4408, IN PLACE: raise a ramped floor to the achieved this-cycle load at this band (module docstring)."""
    r = ramped.get("ramp")
    if not r:
        return
    if ramped.get("fallback"):
        r["hold"] = {
            "applies": False,
            "achieved": None,
            "slot": slot,
            "rpe_basis": None,
            "reason": "nearest-band anchor: nothing lifted at this band",
        }
        return
    # #4503 OD1 (owner, 2026-09-30) on the ONE layoff ladder (#6502, owner 2026-12-02): the tier is read off the larger
    # of the caller's days, the record's gap and THIS movement's gap at this band — under the re-entry line held, the
    # re-entry rung about 10 % under the band best, the long line and past it the ramp (`layoff_tiers`).
    from common.pacific_time import shift_day_key

    from training import layoff_tiers as lt

    gap = _lifting_gap_days(history_index, as_of)
    move_gap = lt.movement_band_gap_days(template_id, history_index, weight_index, current_weight_lb, as_of, tolerance_days)
    tier_gap = max((int(d) for d in (days_since_last_workout, gap, move_gap) if d is not None), default=None)
    tier = lt.od1_tier(tier_gap)
    layoff = tier != lt.TIER_HOLD
    hold = None
    if tier != lt.TIER_RAMP:
        # the hold window's hold, and the re-entry load off the re-entry window's band best — whichever is higher (a set
        # aged out of the hold window still re-enters at the re-entry load, never at the ramp)
        def _best(window: int) -> dict[str, Any] | None:
            since = shift_day_key(as_of, -window) if as_of else None
            return achieved_hold(
                template_id,
                history_index,
                weight_index,
                current_weight_lb,
                slot=slot,
                as_of=as_of,
                tolerance_days=tolerance_days,
                since=since,
            )

        held = _best(lt.hold_max_gap_days()) if tier == lt.TIER_HOLD else None
        best = _best(lt.reentry_max_gap_days()) if as_of else None
        if best is not None:
            kg, pct = lt.reentry_load_kg(float(best["held_kg"]))
            best = {**best, "band_best_kg": best["held_kg"], "held_kg": kg, "pct_of_band_best": pct}
        hold = max((h for h in (held, best) if h is not None), key=lambda h: float(h["held_kg"]), default=None)
    caps = lt.exposure_caps(template_id, history_index, as_of)
    if caps:
        r["exposure_caps"] = caps
    applies = hold is not None and float(hold["held_kg"]) > float(ramped.get("floor_kg") or 0) + 1e-9
    r["hold"] = {
        "applies": applies,
        "achieved": hold,
        "slot": slot,
        "held_kg": hold["held_kg"] if hold else None,
        "rpe_basis": hold["rpe_basis"] if hold else None,
        "e1rm_rpe_adjusted": hold["e1rm_rpe_adjusted"] if hold else None,
        "rpe_calibration": hold.get("rpe_calibration") if hold else None,  # #5797: n, mean error, interval, the offset applied
        "layoff": layoff,
        "tier": tier,
        "layoff_evidence": {
            "caller_days_since_last_workout": days_since_last_workout,
            "record_gap_days": gap,
            "movement_band_gap_days": move_gap,
            "tier_gap_days": tier_gap,
            "threshold_days": lt.hold_max_gap_days(),
            "reentry_max_days": lt.reentry_max_gap_days(),
            "rung": lt.rung(tier_gap),
            "threshold_source": lt.OD1_RULING,
            "ladder_source": lt.LADDER_RULING,
        },
        "ramp_top_kg": ramped.get("floor_kg"),
        "rule": (
            "a load already moved for the slot's rep floor at this bodyweight band, this cycle, with no layoff, is never ramped "
            "under — held at what its RPE-adjusted e1RM allows at the slot's target reps and RPE ceiling, never above the load "
            "itself; the ramp applies only when there is something to re-enter from (#4408)"
        ),
    }
    if applies and hold:
        ramped["floor_kg"] = float(hold["held_kg"])
        r["top_kg"] = ramped["floor_kg"]
        if (r.get("rep_cap") or {}).get("applies"):
            # #4397: the hold is the same rep table on a better-evidenced (RPE-adjusted, this-cycle) e1RM
            r["rep_cap"]["governed_by"] = "hold"


ACHIEVED_FLOOR_DAYS = 14
"""#5428 (the 2026-10-23 squat): a top set is never prescribed under a load he moved in the last 14 days for at least the
slot's rep floor, inside the slot's RPE ceiling — whatever bodyweight band that session fell in. platform-proposed: two
weeks is inside every detraining window the module cites (< ~4 weeks largely preserves maximal strength), so a load he
moved that recently is not one to re-enter from."""


def _apply_achieved_floor(
    ramped: dict[str, Any],
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    as_of: str | None,
    tolerance_days: int | None,
    slot: dict[str, Any] | None,
) -> None:
    """#5428, IN PLACE: the achieved-load floor — the ramped load never sits under the RPE-adjusted hold of a set moved in
    the last `ACHIEVED_FLOOR_DAYS` days, at ANY bodyweight band.

    THE DEFECT (2026-10-23): a week after 245 x 5 @ RPE 8, the bodyweight crossed a 10-lb band line, the band anchor fell back
    to the nearest band, `_apply_hold` skips a nearest-band anchor ('nothing lifted at this band'), and the ramp's week-4 75 %
    prescribed a 215 top set. A band is a way to pick a historical anchor; it is not evidence he got weaker in a week.
    Recorded on `ramp.achieved_floor` on every ramped row (applies or not, and why)."""
    r = ramped.get("ramp")
    if not r or not as_of:
        return
    from common.pacific_time import shift_day_key

    a = achieved_hold(
        template_id,
        history_index,
        weight_index,
        current_weight_lb,
        slot=slot,
        as_of=as_of,
        tolerance_days=tolerance_days,
        since=shift_day_key(as_of, -ACHIEVED_FLOOR_DAYS),
        any_band=True,
    )
    current = float(ramped.get("floor_kg") or 0)
    applies = a is not None and float(a["held_kg"]) > current + 1e-9
    r["achieved_floor"] = {
        "applies": applies,
        "window_days": ACHIEVED_FLOOR_DAYS,
        "achieved": a,
        "before_kg": current,
        "rule": "a top set is never under a load moved in the last 14 days for the slot's rep floor inside its RPE ceiling, any band (#5428)",
    }
    if applies and a:
        ramped["floor_kg"] = float(a["held_kg"])
        r["top_kg"] = ramped["floor_kg"]


def render_ramp_cue(floor: dict[str, Any]) -> str:
    """The reader-facing line for a ramped load. Factual: the load, the share, the anchor, the date."""
    from training.routine_generator import _fmt_load

    r = (floor or {}).get("ramp") or {}
    if not r or not floor.get("floor_kg"):
        return ""
    if recent_load.applied(floor):  # #6372/#6373: the last exposures set it, not the ramp or the hold
        return str(recent_load.cue(floor))
    caps = r.get("exposure_caps")
    capped = (
        f"Exposure {caps['exposure']} of 3 after a {caps['gap_days']}-day gap: RPE <= {caps['rpe_max']}, reps <= {caps['reps_max']} (OD1). "
        if caps
        else ""
    )
    hold = r.get("hold") or {}
    if hold.get("applies"):
        a = hold["achieved"]
        moved = f"{_fmt_load(float(a['weight_kg']))} x {a['reps']}" + (f" @ RPE {a['rpe']:g}" if a.get("rpe") is not None else "")
        if a["rpe_basis"] == "absent":
            why = "no RPE logged, so held at the load itself"
        elif a["rpe_basis"] == "high_rep_load":
            why = f"more than {recent_load.E1RM_MAX_REPS} reps, so held at the load itself (no e1RM read past 12 reps)"
        else:
            why = f"what that allows for {a['target_reps']} reps at RPE <= {a['rpe_ceiling']} (RPE-adjusted e1RM {_fmt_load(float(a['e1rm_rpe_adjusted']))})"
        return (
            f"Week {r['week']} load {_fmt_load(float(floor['floor_kg']))} — held from what you already moved: {moved} on {a['date']} "
            f"at {a['bodyweight_lb']} lb, this band, "
            + (
                f"a {hold['layoff_evidence']['tier_gap_days']}-day gap, so {a['pct_of_band_best']:g}% of it (OD1)"
                if a.get("pct_of_band_best")
                else "no layoff"
            )
            + f"; {why}. The entry ramp "
            f"({r['ramp_pct']}% = {_fmt_load(float(hold['ramp_top_kg']))}) is for re-entry and never goes under an achieved load. {capped}"
            "Down on the day if you must, never up."
        )
    basis = floor.get("basis") or {}
    reps = "/".join(str(x) for x in (basis.get("reps") or []))
    got = _fmt_load(float(basis.get("weight_kg") or r["anchor_kg"])) + (f" x {reps}" if reps else "")
    discount = (
        f"after the {r['discount_pct']}% detraining discount" if r.get("discount_pct") else "no detraining discount (a this-cycle anchor)"
    )
    where = f"at {basis.get('bodyweight_lb')} lb"
    fb = floor.get("fallback_detail") or {}
    if floor.get("fallback") == FALLBACK_NEAREST_BAND and fb:
        where += f", nearest band you have lifted in: {fb.get('anchor_band')} — none yet at {fb.get('band_requested')}"
    if r.get("base") == BASE_BAND_E1RM:
        share = f"{r['ramp_pct']}% of your band e1RM {_fmt_load(float(r['band_e1rm_kg']))}"
    else:
        share = f"{r['ramp_pct']}% of your band anchor"
    rc = r.get("rep_cap") or {}
    if rc.get("binds"):
        share = (
            f"capped at {rc['pct_of_band_e1rm']:g}% of your band e1RM {_fmt_load(float(r['band_e1rm_kg']))} — the most "
            f"{rc['target_reps']} reps at RPE <= {rc['rpe_ceiling']} allow (this week's ramp is {r['ramp_pct']}%)"
        )
    return (
        f"Week {r['week']} load {_fmt_load(float(floor['floor_kg']))} — {share} {discount} "
        f"(anchor {got} on {basis.get('date')} {where}; v0.3 §3). {capped}"
        "Down on the day if you must, never up."
    )


PROVENANCE_FIELDS = ("anchor_band", "anchor_date", "fallback", "fallback_detail")


def _provenance_fields(floor: dict[str, Any]) -> dict[str, Any]:
    """The anchor's provenance, copied onto every audit/planner row (#4107)."""
    return {k: (floor or {}).get(k) for k in PROVENANCE_FIELDS}


def _exposure_progression(e: dict[str, Any], entry: dict[str, Any], sessions: list, ramped: dict[str, Any], top: float) -> dict[str, Any]:
    """`load_progression.next_prescription` for one planner exposure (#5052) — the same inputs the
    generator's `_progress_block` hands it, so the plan and the draft cannot disagree on the load."""
    from training import load_progression as lp
    from training.logging_conventions import current_load_convention_of

    prog = lp.next_prescription(
        list(sessions),
        current_kg=top,
        rep_range=_rep_range_of(e.get("sets")),
        cls=lp.movement_class(entry),
        exposure=e.get("intensity"),
        re_entry_reason=ramped.get("layoff_reason"),
        load_convention=current_load_convention_of(entry or {}),  # #5373: the CURRENT convention, as the note carries
    )
    return lp.round_to_implement(prog, (entry or {}).get("equipment"))  # #5428: the generator's rounding, so the plan agrees


def annotate_prescription(
    rx: dict[str, Any],
    catalog_movements: dict[str, Any] | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    *,
    target_date: str,
    week: int | None,
) -> dict[str, Any]:
    """Stamp each exposure of a `program_structure` prescription with its ramped load, IN
    PLACE, and return a summary. The planner's read of the same numbers the generator
    writes into the routine — both go through `v03_floor` (#4107)."""
    from training.exercise_history import nearest_bodyweight

    current = nearest_bodyweight(target_date, weight_index)
    summary: dict[str, Any] = {"status": "applied" if current else "no_current_bodyweight", "week": week, "params": params()}
    summary["current_bodyweight_lb"] = round(float(current), 1) if current else None
    for e in rx.get("exposures") or []:
        key = e.get("movement_key")
        # #4409: a kept title-only in-block variant carries its wire template id on the exposure
        tid = (((catalog_movements or {}).get(key) or {}).get("hevy_template_id_hint") or e.get("template_id")) if key else None
        if not current:
            e["load"] = {"status": "no_current_bodyweight"}
            continue
        # the ONE v0.3 load path (#4107) — the generator and the chat gate call the same function
        ramped = v03_floor(
            tid, history_index, weight_index, current, as_of=target_date, week=week, slot=slot_of(e.get("sets"), e.get("intensity"))
        )
        load: dict[str, Any] = {"status": ramped.get("status"), "template_id": tid, "top_kg": None}
        load.update(_provenance_fields(ramped))
        if ramped.get("ramp"):
            top = float(ramped["floor_kg"])
            # #5052: the generator's double progression on top of the ramp — the planner and the draft read ONE rule
            prog = _exposure_progression(e, (catalog_movements or {}).get(key) or {}, history_index.get(tid) or [], ramped, top)
            top = max(top, float(prog.get("next_load_kg") or 0))
            load.update({"top_kg": top, "ramp": ramped["ramp"], "basis": ramped.get("basis"), "progression": prog})
            pct = next((s.get("pct_of_top") for s in e.get("sets") or [] if s.get("kind") == "back_off"), None)
            if pct is not None:
                # #5428: the back-off the planner quotes is the generator's — rounded to the implement
                from training.rep_scheme import round_to_implement_kg

                equipment = ((catalog_movements or {}).get(key) or {}).get("equipment")
                load["back_off_kg"] = (
                    round_to_implement_kg(top * pct / 100.0, equipment) if equipment else _floor_half_kg(top * pct / 100.0)
                )
        e["load"] = load
    return summary
