"""nutrition_critics.py — three adversarial reviewers over the nutrition plan (#3754 boxes 3+4, epic #3742).

WHY THIS EXISTS

The 2026-09-20 red-team read `get_deficit_sustainability` saying SUSTAINABLE on a measured
1,533 kcal/day at 317 lb, protein 146 g mean with the 180 g floor hit on 3 of 14 days. Four
of five personas named that line as the most dangerous in the packet. Box 2 (#3998) made
the tool label its cutoffs; this module is box 3 — the nutrition plan runs through the SAME
critic structure the training draft does (`coach.critics`, #3752): three critics holding
DIFFERENT evidence built from the same measured inputs, each forced to name a number.

THE THREE CRITICS AND WHAT EACH ONE HOLDS

  deficit_advocate   argues FOR the owner's scheduled rate: the 14-day trend vs
                     `rate_target_lb_per_wk(weight)`, the overshoot rule, the IC-29 flag
  muscle_defense     the energy floor, the protein floor and target, the 7-day mean intake
                     vs the prescribed band, the deficit tool's own composite severity
  adherence          logging dark, walking collapse week-over-week, self-added volume

The packets are pairwise-disjoint by metric name (`tests/test_nutrition_critics_3754.py`
holds them apart): two critics reading the same number agree by construction.

ONE VERDICT RULE IN THE CODEBASE

`coach.critics.deterministic_verdict` and `coach.critics.reconcile` are imported and
reused, never copied. `coach.critics.run_critics` is NOT reused: it iterates the training
`CRITIC_IDS` by name, so this module runs the same two functions over its own ids. v1 is
deterministic (ADR-105: computation before any LLM verdict) — every verdict records
`model = {"paused": MODEL_PAUSED_REASON}`; a critic that did not run a model says so. The
model layer is a SEPARATE step, `health.nutrition_critics_ai` (#5114): it narrates these
verdicts under the `nutrition_critics` budget feature and may never move one.

WHERE EVERY THRESHOLD COMES FROM

`training.owner_redlines` (#3753), read BY ID AT CALL TIME — never a literal here — with
its `provenance` carried onto every flag. While `owner_redlines.ACTIVE` is False the
redlines are PROPOSED: a redline breach is a `change`, not a `veto`, and the reason says
so (the posture `coach/critics.py` documents). When ACTIVE is True the same breach is a
`veto`. The two thresholds this module owns itself (`STALL_FLAT_LB_WK`, the IC-29 bands it
reads off the tool's severity) are labelled population-derived at the point of use.

BOX 4 — DECISIONS, NEVER SILENT

`decisions_offered()` returns a PENDING decision record per tripped trigger, each carrying
the EXACT `log_decision` args. This module NEVER writes: no table handle, no import of
the decision-logging tool — the owner logs the decision himself and sets `followed`.

This module is PURE. Inputs are a plain dict resolved by the caller (the MCP layer,
`mcp/nutrition_critics_inputs.py`); an absent input is NAMED in `unknown`, never skipped.
"""

from __future__ import annotations

import itertools
from typing import Any

from coach.critics import deterministic_verdict, reconcile
from common import nutrition_consistency as _nc  # #6195: the target-neutral consistency switchboard
from training import owner_redlines, pace as _pace
from training.training_charter import charter_value

from health import (
    calorie_target,
    deficit_disclosures,
    macro_floors,
    protein_engine,
)  # #5098: THE protein hit; #5095: the ONE calorie target

CRITICS_VERSION = "nutrition-critics@1.0.0"
CRITIC_IDS = ("deficit_advocate", "muscle_defense", "adherence")
MODEL_PAUSED_REASON = "model layer not requested on this surface (#5114: it narrates on get_deficit_sustainability)"
DECISION_SOURCE = "nutrition_critics"
DECISION_PILLARS = ["nutrition"]

# The ONE cutoff this module owns: "flat" for the weight-stall trigger. The platform's own
# `get_weight_loss_progress` already calls a weekly rate under 0.25 lb/wk "very slow";
# reused here so the stall decision and the progress tool agree on what flat means.
STALL_FLAT_LB_WK = 0.25
STALL_FLAT_PROVENANCE = (
    "population-derived (the platform's own 0.25 lb/wk 'very slow' cutoff in get_weight_loss_progress — not his variance)"
)
IC29_PROVENANCE = "population-derived (IC-29 adaptation-ratio bands 0.60 / 0.35, Trexler/McDonald/Norton — not his variance)"
IC29_FLAG_SEVERITIES = ("MODERATE", "SEVERE")

# The inputs this module reads. Every key is optional; an absent one lands in `unknown`.
INPUT_KEYS = (
    "window_end",  # YYYY-MM-DD, the last day of the 14-day series (the floor-clamp re-read's date, #5794)
    "intake_kcal_by_day",  # 14 entries oldest->newest, None for an unlogged day
    "protein_g_by_day",  # 14 entries oldest->newest, None for an unlogged day
    "fat_g_by_day",  # 14 entries oldest->newest, None for an unlogged day (#5102)
    "carb_g_by_day",  # same shape (#5102)
    "fiber_g_by_day",  # same shape (#5102): graded against the charter's fibre floor
    "lifting_day_flags",  # 14 entries oldest->newest, True/False/None
    "weight_lb",  # latest weigh-in
    "weight_trend_lb_wk",  # SIGNED 14-day trend, negative = losing (health.tdee.weight_trend_lb_per_wk)
    "weighin_count",
    "weighin_span_days",
    "rate_provisional",  # bool: the trend window is too short to argue from
    "weekly_loss_rates_lb_wk",  # POSITIVE = loss, one per COUNTED (complete) trailing week, oldest->newest (#4150)
    "weekly_loss_rate_weeks",  # every trailing week with its status — partial/thin weeks reported, not counted (#4150)
    "weeks_since_genesis",
    "walking_hr_this_wk",
    "walking_hr_last_wk",
    "deficit_severity",  # tool_get_deficit_sustainability's composite verdict
    "degraded_count",
    "metabolic_adaptation_severity",  # IC-29 severity string, or None
    "metabolic_adaptation_flag",  # bool derived from the severity by the caller, or None
    "training_above_prescription_weeks",  # int, or None when the platform has no such read yet
    "estimated_maintenance_kcal",  # optional, for sizing a diet break
    "last_weighin_date",  # #5802: weigh_in_dark's input (health.tripwire_readers)
    "sleep_hours_by_day",  # #5802: 14 entries oldest->newest (Whoop sleep_duration_hours), None for an unmeasured night
    "rhr_by_day",  # #5802: same shape (Whoop resting_heart_rate) — the medical stop line's RHR arm
    "lab_draws",  # #5802: every labs draw, chronological — the medical stop lines' lab arms
    "mood_instrument",  # #5802: injected by the check-in lane (#5819); never resolved here
    "joy_answers",  # #5802: injected by the check-in lane (#5819); never resolved here
)


# ── helpers ────────────────────────────────────────────────────────────────────────────
def _redline(rid: str) -> dict[str, Any]:
    return owner_redlines.REDLINES[rid]


def _energy(inputs: dict[str, Any] | None = None) -> dict[str, Any]:
    """The `energy_floor_kcal` redline with its band, floors and target from the ONE calorie resolver
    (health.calorie_target, #5095) for the window's week — a titration week moves the critics too."""
    e = dict(_redline("energy_floor_kcal"))
    r = calorie_target.resolve((inputs or {}).get("window_end") or None)
    if r["band_low"] is not None and r["band_high"] is not None:
        e["prescribed"] = [r["band_low"], r["band_high"]]
    e["floor_any_day"] = r["floor_any_day_kcal"] or e["floor_any_day"]
    e["floor_lifting_day"] = r["floor_lifting_day_kcal"] or e["floor_lifting_day"]
    e["target_kcal"], e["target_source"] = r["kcal"], r["source"]
    # the titrated BASE is what a calorie step moves; the served day is that base clamped at its floor (#5794)
    e["base_kcal"] = r.get("base_kcal")
    # owner ruling 2026-10-23 R1 (#5091): the energy floors and the rate-ceiling flags stay, as WARNINGS — a breach is
    # reported, never a veto or an automatic "eat more"; one calorie step everywhere (#5205): the titration cap
    e["floors_are_warnings"] = charter_value("nutrition.calories.floor_role") == "warning"
    e["ceiling_is_warning"] = charter_value("nutrition.titration.above_ceiling_action") == "warn"
    e["step_kcal"] = _num(charter_value("nutrition.titration.max_step_kcal"))
    return e


def _step_text(energy: dict[str, Any]) -> str:
    """The one calorie step, as the lines that offer it state it ("+150 kcal/day"); unreadable is said so."""
    step = energy.get("step_kcal")
    return f"+{int(step)} kcal/day" if step is not None else "a step (nutrition.titration.max_step_kcal unreadable)"


def _overshoot_cap_flag(
    energy: dict[str, Any], cap: Any, run: list[float], weeks: Any, mean14: float | None, rule: str, provenance: str
) -> dict[str, Any]:
    """The over-the-cap run as a flag: a WARNING under owner ruling 2026-10-23 R1 (`above_ceiling_action` warn — food is
    not pushed up), else a `change` of the one calorie step (#5205) from the 14-day mean."""
    step, warn = energy.get("step_kcal"), energy.get("ceiling_is_warning")
    base = energy.get("base_kcal")  # the resolver's titrated base (#5095, #5794), never the logged mean (#5325): the step moves the PLAN
    to = (base + step) if (base is not None and step is not None and not warn) else None
    return _flag(
        "rate_over_cap_consecutive_weeks",
        "info" if warn else "change",
        ("WARNING (owner ruling 2026-10-23: the ceiling flag is a warning, food is not pushed up): " if warn else "")
        + f"trend above the {cap} lb/wk cap for {len(run)} consecutive weeks ({', '.join(str(r) for r in run)}) in week {weeks} — '{rule}'",
        provenance=provenance,
        field=None if warn else "intake_kcal_per_day",
        to=to,
    )


def _overshoot_to_text(energy: dict[str, Any]) -> str:
    """The decision option's destination — the resolver's target + one step, exactly as
    `_overshoot_cap_flag` computes `to` (#5325 box 3), never the logged mean."""
    base, step = energy.get("base_kcal"), energy.get("step_kcal")
    if base is not None and step is not None and _nc.on(_nc.OVERSHOOT_OPTION_LAYERS):
        return _overshoot_layers_text(energy, base, step)
    return f"to {base + step:.0f}" if (base is not None and step is not None) else "from an unknown target"


def _overshoot_layers_text(energy: dict[str, Any], base: float, step: float) -> str:
    """#6195 F14: what the one step moves — the base, and the served rest-day and lifting-day minimums before and after
    (``max(base, any-day floor)``, ``max(base + lifting uplift, lifting-day floor)``, owner ruling 2026-11-13, #5794).
    A restatement of the resolver's rule: no number here is new, and the step itself is unchanged."""
    fa, fl = energy.get("floor_any_day"), energy.get("floor_lifting_day")
    up = _num(charter_value(calorie_target.BAND_UPLIFT_PATH))
    nb = base + step
    if fa is None or fl is None or up is None:
        return f"base {base:.0f} -> {nb:.0f}"
    return (
        f"base {base:.0f} -> {nb:.0f}; served minimums: rest days {max(base, fa):.0f} -> {max(nb, fa):.0f}, "
        f"lifting days {max(base + up, fl):.0f} -> {max(nb + up, fl):.0f}"
    )


def _energy_floor_tripped(
    p: dict[str, Any], energy: dict[str, Any], floor_t: dict[str, Any], counts: tuple, provenance: str, lo: Any
) -> None:
    """The intake-floor tripwire fired: a WARNING flag when the charter's floors are warnings (owner ruling 2026-10-23 R1,
    never a veto), else the redline breach (a veto while the redlines are ACTIVE)."""
    below, measured, breaches = counts
    reason = (
        f"{below} of {measured} measured days below the energy floor ({energy['floor_any_day']} kcal; {energy['floor_lifting_day']} on a lifting day) — "
        f"lowest {min(breaches):.0f} kcal; tripwire `{floor_t['id']}` threshold {floor_t['threshold_days']} days — {floor_t['action']}"
    )
    if energy.get("floors_are_warnings"):
        warning = "WARNING (owner ruling 2026-10-23: the floors are warnings, not a veto): "
        p["flags"].append(_flag("energy_floor_days_below_7d", "info", warning + reason, provenance=provenance))
        return
    _redline_breach(
        p,
        redline="energy_floor_kcal",
        metric="energy_floor_days_below_7d",
        reason=reason,
        provenance=provenance,
        field="intake_kcal_per_day",
        to=lo,
    )


def _tripwire(tid: str) -> dict[str, Any]:
    return next(t for t in owner_redlines.TRIPWIRES if t["id"] == tid)


def _flag(metric: str, severity: str, reason: str, *, provenance: str, field: str | None = None, to: Any = None) -> dict[str, Any]:
    return {"metric": metric, "severity": severity, "reason": reason, "provenance": provenance, "field": field, "to": to}


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _series(inputs: dict[str, Any], key: str, n: int = 14) -> list[Any] | None:
    s = inputs.get(key)
    if not isinstance(s, (list, tuple)):
        return None
    s = list(s)
    return s[-n:] if len(s) >= n else [None] * (n - len(s)) + s


def _logged(values: list[Any] | None) -> list[float]:
    return [x for x in (_num(v) for v in (values or [])) if x is not None]


def _protein7_counts(inputs: dict[str, Any]) -> tuple[int | None, int]:
    """(missed, measured) over the trailing 7 days of `protein_g_by_day` — THE count (`owner_redlines.protein_days_missed`)."""
    s = _series(inputs, "protein_g_by_day")
    return owner_redlines.protein_days_missed([_num(v) for v in s[-7:]] if s is not None else None)


def _protein7_window(inputs: dict[str, Any]) -> dict[str, str] | None:
    """The 7 days `_protein7_counts` read — the last 7 of the series ending `window_end` (a completed day,
    `_nutrition_through_date`), i.e. `owner_redlines.protein_window` for a plan on or after today (#4161)."""
    from common.pacific_time import parse_day_key, shift_day_key

    end = inputs.get("window_end")
    return {"start": shift_day_key(end, -6), "end": end} if end and parse_day_key(str(end)) else None


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 0) if values else None


def _redline_breach(
    packet: dict[str, Any],
    *,
    redline: str,
    metric: str,
    reason: str,
    provenance: str,
    field: str | None,
    to: Any,
) -> None:
    """A breach of an owner redline. `veto` when the owner has signed (#3753 ACTIVE); while
    the redlines are PROPOSED it is a `change` whose reason says so — a plan is not refused
    on a rule he has not yet signed (the posture coach/critics.py documents)."""
    if owner_redlines.ACTIVE:
        packet["violations"].append(
            {"redline": redline, "metric": metric, "reason": reason, "field": field, "to": to, "provenance": provenance}
        )
        return
    packet["flags"].append(
        _flag(
            metric,
            "change",
            f"{reason} [redline `{redline}` is PROPOSED — #3753 unsigned (v{owner_redlines.REDLINES_VERSION}): a breach is a change, not a veto, until the owner flips ACTIVE]",
            provenance=provenance,
            field=field,
            to=to,
        )
    )


def _new_packet(critic: str) -> dict[str, Any]:
    return {"critic": critic, "numbers": {}, "flags": [], "unknown": [], "violations": []}


def _loss_rate(inputs: dict[str, Any]) -> float | None:
    trend = _num(inputs.get("weight_trend_lb_wk"))
    return None if trend is None else round(-trend, 2)


# ── critic 1: the deficit advocate ─────────────────────────────────────────────────────
def _served_target(weight, p_missed, p_measured, inputs):
    """The rate target the critics argue against: protein-gated (#4161), body-fat tiered (#4166), guidance-capped (#5074)."""
    return owner_redlines.rate_target_lb_per_wk(
        weight,
        protein_missed_7d=p_missed,
        protein_measured_7d=p_measured,
        protein_window_days=_protein7_window(inputs),
        dxa_scans=inputs.get("dxa_scans"),
        guidance_cap_lb_wk=inputs.get("guidance_cap_lb_wk"),
    )


def build_deficit_advocate_packet(inputs: dict[str, Any]) -> dict[str, Any]:
    """Argues FOR the owner's scheduled rate. Below target is an ADHERENCE AUDIT, never
    "eat less" — unless mean intake sits above the prescribed band's top. Above the cap
    for two consecutive weeks after week 4 is the schedule's own overshoot rule."""
    p = _new_packet("deficit_advocate")
    n, flags, unknown = p["numbers"], p["flags"], p["unknown"]
    sched = _redline("rate_schedule_lb_wk")
    energy = _energy(inputs)
    overshoot_t = _tripwire("rate_overshoot")
    weight = _num(inputs.get("weight_lb"))
    # v3.3 ruling "B" (#4161): the target this critic argues against is the SERVED one — gated by protein adherence
    p_missed, p_measured = _protein7_counts(inputs)
    target = _served_target(weight, p_missed, p_measured, inputs)
    loss = _loss_rate(inputs)
    pos = _pace.served(loss, target, (inputs.get("loss_rate") or {}).get("rate_se_lb_wk"))  # #6471: THE pace comparison, a tolerance
    intake14 = _logged(_series(inputs, "intake_kcal_by_day"))
    mean14 = _mean(intake14)
    weeks = inputs.get("weeks_since_genesis")
    rates = [r for r in (_num(x) for x in (inputs.get("weekly_loss_rates_lb_wk") or [])) if r is not None]
    lo, hi = energy["prescribed"]
    n.update(
        {
            "weight_lb": weight,
            "loss_rate_14d_lb_wk": loss,
            "weighin_count": inputs.get("weighin_count"),
            "weighin_span_days": inputs.get("weighin_span_days"),
            "rate_provisional": inputs.get("rate_provisional"),
            "rate_target_lb_wk": (target or {}).get("target_lb_wk"),
            "rate_step_target_lb_wk": (target or {}).get("step_target_lb_wk"),
            "rate_protein_gate": ((target or {}).get("protein_gate") or {}).get("state"),
            "rate_protein_gate_tier": ((target or {}).get("protein_gate") or {}).get("tier"),
            "rate_cap_lb_wk": (target or {}).get("cap_lb_wk"),
            "rate_band_low_lb_wk": (target or {}).get("low_lb_wk"),
            # ruling 3: both units; % of bodyweight per week = rate (lb/wk) / current weight (lb) x 100 (#3725: name the base)
            "rate_band_floor_pct_bodyweight_per_wk": ((target or {}).get("band") or {}).get("floor_pct_bodyweight_per_wk"),
            "rate_band_ceiling_pct_bodyweight_per_wk": ((target or {}).get("band") or {}).get("ceiling_pct_bodyweight_per_wk"),
            "rate_band_high_lb_wk": (target or {}).get("high_lb_wk"),
            "loss_rate_14d_tolerance_lb_wk": pos["tolerance_lb_wk"],  # #6471: max(the 14-day slope's SE, the charter share)
            "mean_intake_kcal_14d": mean14,
            "prescribed_band_kcal": [lo, hi],
            "weeks_since_genesis": weeks,
            "weekly_loss_rates_lb_wk": rates or None,
            "weekly_loss_rate_weeks": inputs.get("weekly_loss_rate_weeks"),
            "metabolic_adaptation_severity": inputs.get("metabolic_adaptation_severity"),
        }
    )
    if weight is None or target is None:
        unknown.append("weight_lb")
    if loss is None:
        unknown.append("loss_rate_14d_lb_wk")
    if mean14 is None:
        unknown.append("mean_intake_kcal_14d")
    if weeks is None:
        unknown.append("weeks_since_genesis")
    if not rates:
        unknown.append("weekly_loss_rates_lb_wk")
    if inputs.get("metabolic_adaptation_severity") is None:
        unknown.append("metabolic_adaptation_severity")

    sched_prov = f"{sched['provenance']} ({sched['derived_by']})"
    if target is not None and loss is not None:
        tgt, cap = target["target_lb_wk"], target["cap_lb_wk"]
        gate = target.get("protein_gate") or {}
        sched_word = (
            f"PROTEIN-GATED ({'the step minus the brake' if gate.get('mode') == 'brake' else 'the lower band'} — "
            f"{gate.get('missed_7d')} of {gate.get('measured_7d')} measured days under the floor, ruling B, tier {gate.get('tier')})"
            if gate.get("applied")
            else "scheduled"
        )
        n_str = f"n={inputs.get('weighin_count')} weigh-ins over {inputs.get('weighin_span_days')} d"
        if inputs.get("rate_provisional"):
            flags.append(
                _flag(
                    "loss_rate_14d_lb_wk",
                    "info",
                    f"trend {loss} lb/wk is PROVISIONAL ({n_str}) — no change is argued from it; the {sched_word} target at {weight:.0f} lb is {tgt} lb/wk",
                    provenance=sched_prov,
                )
            )
        elif pos["position"] == _pace.BELOW:
            if mean14 is not None and mean14 > hi:
                flags.append(
                    _flag(
                        "loss_rate_14d_lb_wk",
                        "change",
                        f"losing {loss} lb/wk against the {sched_word} {tgt} lb/wk at {weight:.0f} lb ({n_str}), and mean intake {mean14:.0f} kcal "
                        f"is ABOVE the prescribed {lo}-{hi} band — bring intake to the band's top ({hi}), not below it",
                        provenance=sched_prov,
                        field="intake_kcal_per_day",
                        to=hi,
                    )
                )
            else:
                flags.append(
                    _flag(
                        "loss_rate_14d_lb_wk",
                        "change",
                        f"losing {loss} lb/wk against the {sched_word} {tgt} lb/wk at {weight:.0f} lb ({n_str}) with mean intake "
                        f"{'unknown' if mean14 is None else f'{mean14:.0f} kcal'} inside or below the prescribed {lo}-{hi} band — "
                        "an ADHERENCE AUDIT (gram-scale logging week), never 'eat less': the redline is eat MORE, not less",
                        provenance=sched_prov,
                        field="logging",
                        to="adherence_audit",
                    )
                )
        elif pos["position"] == _pace.ABOVE:
            flags.append(
                _flag(
                    "loss_rate_14d_lb_wk",
                    "info",
                    f"losing {loss} lb/wk, above the {cap} lb/wk cap at {weight:.0f} lb ({n_str}) — the overshoot rule counts consecutive weeks, below",
                    provenance=sched_prov,
                )
            )
        else:
            flags.append(
                _flag(
                    "loss_rate_14d_lb_wk",
                    "info",
                    f"losing {loss} lb/wk, on the schedule ({tgt} target, {cap} cap at {weight:.0f} lb; {n_str}; within tolerance)",
                    provenance=sched_prov,
                )
            )
        # the overshoot rule — the redline's own words, quoted
        need = int(overshoot_t["threshold_weeks"])
        over = [r > cap for r in rates[-need:]] if len(rates) >= need else []
        # CONSECUTIVE from the newest counted week back — the run stops at the first week under the
        # cap. `rates` holds only complete weeks (#4150), so a partial week never starts the clock.
        n["rate_over_cap_consecutive_weeks"] = sum(1 for _ in itertools.takewhile(lambda r: r > cap, reversed(rates))) if rates else None
        if over and all(over) and weeks is not None and weeks > 4:
            flags.append(_overshoot_cap_flag(energy, cap, rates[-need:], weeks, mean14, sched["overshoot_rule"], overshoot_t["provenance"]))
    sev = inputs.get("metabolic_adaptation_severity")
    if sev in IC29_FLAG_SEVERITIES:
        flags.append(
            _flag(
                "metabolic_adaptation_severity",
                "change",
                f"IC-29 reads {sev} adaptation (actual loss well under expected) — a diet-break decision for the owner, not a push-harder",
                provenance=IC29_PROVENANCE,
                field="diet_break",
                to="decision",
            )
        )
    elif sev is not None:
        flags.append(_flag("metabolic_adaptation_severity", "info", f"IC-29 adaptation {sev}", provenance=IC29_PROVENANCE))
    return p


# ── critic 2: muscle defense ───────────────────────────────────────────────────────────
def _energy_floor_days(intake7: list[Any], lifting7: list[Any] | None, energy: dict[str, Any]) -> tuple[int | None, int, list[float]]:
    """(days below the day's floor, days measured, the breaching intakes). An unlogged day
    is unmeasured, never a breach; a lifting flag of None takes the any-day floor."""
    below, measured, breaches = 0, 0, []
    for i, raw in enumerate(intake7):
        kcal = _num(raw)
        if kcal is None:
            continue
        measured += 1
        lifting = bool(lifting7[i]) if lifting7 is not None and i < len(lifting7) and lifting7[i] is not None else False
        floor = energy["floor_lifting_day"] if lifting else energy["floor_any_day"]
        if kcal < floor:
            below += 1
            breaches.append(kcal)
    return (below if measured else None), measured, breaches


def _macro_floor_flags(p: dict[str, Any], inputs: dict[str, Any]) -> None:
    """#5102: the fat, carbohydrate and fibre floors over the trailing 7 days (health.macro_floors, the charter's
    `nutrition.floors`). A miss is reported WITH the floor and the value; an unlogged day is unknown, never a miss."""
    n, flags, unknown = p["numbers"], p["flags"], p["unknown"]
    prov = "population-derived (the charter's nutrition.floors; red-team consensus 2026-09-22)"
    for macro, key in (("fat", "fat_g_by_day"), ("carb", "carb_g_by_day"), ("fibre", "fiber_g_by_day")):
        s = _series(inputs, key)
        n[f"{macro}_floor_g"] = macro_floors.floor_g(macro)
        if s is None:
            n[f"{macro}_days_missed_7d"] = None
            unknown.append(f"{macro}_days_missed_7d")
            continue
        graded = [macro_floors.grade(macro, v) for v in s[-7:]]
        measured = [g for g in graded if g["met"] is not None]
        if not measured:
            n[f"{macro}_days_missed_7d"] = None
            unknown.append(f"{macro}_days_missed_7d")
            continue
        missed = [g for g in measured if g["met"] is False]
        n[f"{macro}_days_measured_7d"] = len(measured)
        n[f"{macro}_days_missed_7d"] = len(missed)
        if missed:
            worst = min(missed, key=lambda g: g["value_g"])
            flags.append(
                _flag(
                    f"{macro}_days_missed_7d",
                    "info",
                    f"{len(missed)} of {len(measured)} measured days below the {macro} floor — lowest: {macro_floors.miss_text(macro, worst)}",
                    provenance=prov,
                    field=f"{macro}_g_per_day",
                    to=worst["floor_g"],
                )
            )


def build_muscle_defense_packet(inputs: dict[str, Any]) -> dict[str, Any]:
    """The energy floor and the protein floor — the two redlines whose breach is where lean
    mass goes. Trailing 7 days, measured days only."""
    p = _new_packet("muscle_defense")
    n, flags, unknown = p["numbers"], p["flags"], p["unknown"]
    energy = _energy(inputs)
    protein = _redline("protein_floor_g")
    floor_t, prot_t = _tripwire("intake_floor_breached"), _tripwire("protein_floor_missed")
    intake14 = _series(inputs, "intake_kcal_by_day")
    protein14 = _series(inputs, "protein_g_by_day")
    lifting14 = _series(inputs, "lifting_day_flags")
    intake7 = intake14[-7:] if intake14 is not None else None
    protein7 = protein14[-7:] if protein14 is not None else None
    lifting7 = lifting14[-7:] if lifting14 is not None else None
    lo, hi = energy["prescribed"]
    energy_prov = f"{energy['provenance']} ({energy['derived_by']})"
    n.update(
        {
            "energy_floor_any_day_kcal": energy["floor_any_day"],
            "energy_floor_lifting_day_kcal": energy["floor_lifting_day"],
            "prescribed_low_kcal": lo,
            "protein_floor_g": protein["value"],
            "protein_target_g": protein["target_g"],
            "protein_target_days_of_7": protein["days_of_7"],
            "lifting_days_7d": (sum(1 for f in lifting7 if f) if lifting7 is not None else None),
            "deficit_tool_severity": inputs.get("deficit_severity"),
            "deficit_tool_degraded_count": inputs.get("degraded_count"),
        }
    )
    if lifting7 is None:
        unknown.append("lifting_days_7d")
        flags.append(
            _flag(
                "lifting_days_7d",
                "info",
                "lifting-day flags unreadable — every day is graded against the any-day floor, which UNDER-counts breaches on lifting days",
                provenance="owner",
            )
        )

    if intake7 is None:  # energy floor
        n["energy_floor_days_below_7d"] = None
        n["mean_intake_kcal_7d"] = None
        unknown += ["energy_floor_days_below_7d", "mean_intake_kcal_7d"]
    else:
        below, measured, breaches = _energy_floor_days(intake7, lifting7, energy)
        mean7 = _mean(_logged(intake7))
        n["energy_floor_days_below_7d"] = below
        n["intake_days_measured_7d"] = measured
        n["mean_intake_kcal_7d"] = mean7
        if below is None:
            unknown += ["energy_floor_days_below_7d", "mean_intake_kcal_7d"]
        else:
            if below >= floor_t["threshold_days"]:
                _energy_floor_tripped(p, energy, floor_t, (below, measured, breaches), energy_prov, lo)
            elif below > 0:
                flags.append(
                    _flag(
                        "energy_floor_days_below_7d",
                        "info",
                        f"{below} of {measured} measured days below the energy floor ({min(breaches):.0f} kcal) — one more is the tripwire",
                        provenance=energy_prov,
                    )
                )
            if mean7 is not None and mean7 < lo:
                flags.append(
                    _flag(
                        "mean_intake_kcal_7d",
                        "change",
                        f"mean intake {mean7:.0f} kcal over {measured} measured days is {lo - mean7:.0f} kcal BELOW the prescribed {lo}-{hi} band — eat more, not less",
                        provenance=energy_prov,
                        field="intake_kcal_per_day",
                        to=lo,
                    )
                )

    # protein floor + target
    if protein7 is None:
        n["protein_days_missed_7d"] = None
        n["protein_target_days_7d"] = None
        unknown += ["protein_days_missed_7d", "protein_target_days_7d"]
    else:
        grams = _logged(protein7)
        measured_p = len(grams)
        n["protein_days_measured_7d"] = measured_p
        if not grams:
            n["protein_days_missed_7d"] = None
            n["protein_target_days_7d"] = None
            unknown += ["protein_days_missed_7d", "protein_target_days_7d"]
        else:
            missed = owner_redlines.protein_days_missed(grams)[0] or 0  # #4161: THE count, shared with the rate gate
            at_target = sum(1 for g in grams if protein_engine.hit(g, protein["target_g"]))  # #5098: the one predicate, at the range high
            n["protein_days_missed_7d"] = missed
            n["protein_target_days_7d"] = at_target
            n["mean_protein_g_7d"] = _mean(grams)
            if missed >= prot_t["threshold_days"]:
                _redline_breach(
                    p,
                    redline="protein_floor_g",
                    metric="protein_days_missed_7d",
                    reason=(
                        f"{missed} of {measured_p} measured days below the {protein['value']} g floor (mean {n['mean_protein_g_7d']:.0f} g); "
                        f"tripwire `{prot_t['id']}` threshold {prot_t['threshold_days']} — {prot_t['action']}"
                    ),
                    provenance=prot_t["provenance"],
                    field="protein_g_per_day",
                    to=protein["value"],
                )
            elif missed > 0:
                flags.append(
                    _flag(
                        "protein_days_missed_7d",
                        "info",
                        f"{missed} of {measured_p} measured days below the {protein['value']} g floor",
                        provenance=prot_t["provenance"],
                    )
                )
            # the target is judged over 7 calendar days: an unmeasured day did not hit 200 g
            if at_target < protein["days_of_7"]:
                flags.append(
                    _flag(
                        "protein_target_days_7d",
                        "change",
                        f"{protein['target_g']} g reached on {at_target} of 7 days ({measured_p} measured) — the redline asks >= {protein['days_of_7']} of 7 in {protein['feedings']} feedings",
                        provenance=protein["provenance"],
                        field="protein_g_per_day",
                        to=protein["target_g"],
                    )
                )

    _macro_floor_flags(p, inputs)  # #5102; below, the deficit tool's composite — its OWN recommendation, labelled with its provenance
    sev = inputs.get("deficit_severity")
    bands = deficit_disclosures.CONCURRENT_DEGRADATION_BANDS
    if sev is None:
        unknown.append("deficit_tool_severity")
    elif sev == "CRITICAL":
        flags.append(
            _flag(
                "deficit_tool_severity",
                "change",
                f"get_deficit_sustainability reads CRITICAL ({inputs.get('degraded_count')} of 5 channels degraded, band >= {bands['critical']['min_channels']}) — "
                "its own recommendation is +300-400 kcal for 5-7 days; a decision for the owner",
                provenance=bands["critical"]["provenance"],
                field="intake_kcal_per_day",
                to="refeed_decision",
            )
        )
    elif sev == "WARNING":
        flags.append(
            _flag(
                "deficit_tool_severity",
                "info",
                f"get_deficit_sustainability reads WARNING ({inputs.get('degraded_count')} of 5 channels) — {deficit_disclosures.DEFICIT_SUSTAINABILITY_HONESTY[:80]}...",
                provenance=bands["warning"]["provenance"],
            )
        )
    return p


# ── critic 3: adherence ────────────────────────────────────────────────────────────────
def _trailing_none_run(values: list[Any]) -> int:
    run = 0
    for v in reversed(values):
        if v is None:
            run += 1
        else:
            break
    return run


def _max_none_run(values: list[Any]) -> int:
    best = run = 0
    for v in values:
        run = run + 1 if v is None else 0
        best = max(best, run)
    return best


def build_adherence_packet(inputs: dict[str, Any]) -> dict[str, Any]:
    """The behavioural prodromes: logging goes dark before the walks do, the walks go before
    the weight does. A check-in, not a scolding."""
    p = _new_packet("adherence")
    n, flags, unknown = p["numbers"], p["flags"], p["unknown"]
    dark_t = _tripwire("logging_dark")
    walk_t = _tripwire("walking_collapse")
    vol_t = _tripwire("self_added_volume")
    intake14 = _series(inputs, "intake_kcal_by_day")
    this_wk, last_wk = _num(inputs.get("walking_hr_this_wk")), _num(inputs.get("walking_hr_last_wk"))
    above = inputs.get("training_above_prescription_weeks")
    n.update(
        {
            "logging_dark_trailing_days": None if intake14 is None else _trailing_none_run(intake14),
            "logging_dark_longest_run_14d": None if intake14 is None else _max_none_run(intake14),
            "logged_days_14d": None if intake14 is None else sum(1 for v in intake14 if v is not None),
            "walking_hr_this_wk": this_wk,
            "walking_hr_last_wk": last_wk,
            "walking_wow_pct": None,
            "training_above_prescription_weeks": above,
        }
    )
    if intake14 is None:
        unknown += ["logging_dark_trailing_days", "logged_days_14d"]
    else:
        trailing, longest = n["logging_dark_trailing_days"], n["logging_dark_longest_run_14d"]
        if trailing >= dark_t["threshold_days"]:
            flags.append(
                _flag(
                    "logging_dark_trailing_days",
                    "change",
                    f"no food log for the last {trailing} days (tripwire `{dark_t['id']}`, threshold {dark_t['threshold_days']}) — {dark_t['action']}",
                    provenance=dark_t["provenance"],
                    field="logging",
                    to="check_in",
                )
            )
        elif longest >= dark_t["threshold_days"]:
            flags.append(
                _flag(
                    "logging_dark_longest_run_14d",
                    "info",
                    f"a {longest}-day gap in the food log inside the trailing 14, since resumed — logged as a mood signal, not a current change",
                    provenance=dark_t["provenance"],
                )
            )
    if this_wk is None or last_wk is None:
        unknown.append("walking_wow_pct")
    elif last_wk > 0:
        wow = round((this_wk - last_wk) / last_wk * 100, 1)
        n["walking_wow_pct"] = wow
        if wow < -walk_t["threshold_pct"]:
            # #4387: walking_collapse is `report_only` now (the self_added_volume branch below, #4111) —
            # read off the redline's own class, so the row and this flag cannot disagree.
            walk_report_only = walk_t.get("tripwire_class") == "report_only"
            flags.append(
                _flag(
                    "walking_wow_pct",
                    "info" if walk_report_only else "change",
                    f"walking+cycling {this_wk} hr vs {last_wk} hr last week ({wow}%, tripwire `{walk_t['id']}` at -{walk_t['threshold_pct']}%) — {walk_t['action']}",
                    provenance=walk_t["provenance"],
                    field=None if walk_report_only else "walking",
                    to=None if walk_report_only else "human_contact_and_mode_review",
                )
            )
        else:
            flags.append(
                _flag(
                    "walking_wow_pct",
                    "info",
                    f"walking+cycling {this_wk} hr vs {last_wk} hr last week ({wow:+}%)",
                    provenance=walk_t["provenance"],
                )
            )
    else:
        n["walking_wow_pct"] = None
        flags.append(
            _flag(
                "walking_wow_pct",
                "info",
                f"last week's walking read 0 hr — no week-over-week ratio; this week {this_wk} hr",
                provenance=walk_t["provenance"],
            )
        )
    if above is None:
        unknown.append("training_above_prescription_weeks")
    elif int(above) >= vol_t["threshold_weeks"]:
        # #4111 (owner ruling 2026-09-23): a `report_only` tripwire names the run length as
        # information for the end-of-week report — no change/veto, no mechanical `to`. The
        # branch reads the redline's own `tripwire_class` rather than assuming it, so a future
        # `report_only` tripwire gets the same treatment without a second edit here (a fixture
        # pins both arms in `tests/test_nutrition_critics_3754.py`).
        report_only = vol_t.get("tripwire_class") == "report_only"
        flags.append(
            _flag(
                "training_above_prescription_weeks",
                "info" if report_only else "change",
                f"training above the prescription {above} weeks running (tripwire `{vol_t['id']}`) — {vol_t['action']}",
                provenance=vol_t["provenance"],
                field=None if report_only else "training",
                to=None if report_only else "subtract_only",
            )
        )
    return p


BUILDERS = {
    "deficit_advocate": build_deficit_advocate_packet,
    "muscle_defense": build_muscle_defense_packet,
    "adherence": build_adherence_packet,
}


def _note_partial_days(packets: dict[str, dict[str, Any]], inputs: dict[str, Any]) -> None:
    """#6430: a partial day the resolver left out of the series (`partial_intake_days`) is named on muscle_defense — an
    info flag, so the floor counts and means above read 'of M measured' and the reader sees which day was not one."""
    from common.pacific_time import shift_day_key
    from training.redline_rate import partial_days_note

    p, end = inputs.get("partial_intake_days") or {}, inputs.get("window_end")
    days = [d for d in p.get("days") or [] if end and shift_day_key(end, -6) <= d <= end]
    if days and "muscle_defense" in packets:
        packets["muscle_defense"]["numbers"]["partial_intake_days_7d"] = days
        note = partial_days_note({**p, "days": days})[2:]
        packets["muscle_defense"]["flags"].append(
            _flag("partial_intake_days_7d", "info", note, provenance="heuristic (#6430, his own record)")
        )


def build_packets(inputs: dict[str, Any]) -> dict[str, dict[str, Any]]:
    packets = {cid: BUILDERS[cid](inputs or {}) for cid in CRITIC_IDS}
    _note_partial_days(packets, inputs or {})
    return packets


# ── verdicts ───────────────────────────────────────────────────────────────────────────
def _floor_miss_lines(packet: dict[str, Any]) -> list[str]:
    """#5102: the fat / carbohydrate / fibre floor-miss lines of one packet — each states the floor and the measured value.
    Approve-side information like `recommendation`: the flags are `info`, so they never touch the verdict."""
    metrics = {f"{m}_days_missed_7d" for m in macro_floors.MACROS}
    return [f["reason"] for f in packet.get("flags", []) if f["severity"] == "info" and f["metric"] in metrics]


def _state_over_cap_run(v: dict[str, Any], packet: dict[str, Any]) -> None:
    """#5325: an approve that sits beside a WARNING over-cap run (ruling R1: the ceiling is a warning) says so in its own
    rationale, so the verdict and its counter never disagree silently. The verdict itself is unchanged."""
    run_n = (packet.get("numbers") or {}).get("rate_over_cap_consecutive_weeks")
    warned = any(f["metric"] == "rate_over_cap_consecutive_weeks" and f["severity"] == "info" for f in packet.get("flags", []))
    if v.get("verdict") == "approve" and warned and run_n:
        v["reason"] = f"approve — ceiling is a warning by ruling R1; rate over cap {run_n} consecutive weeks"


def run(inputs: dict[str, Any], *, model_allowed: bool = False) -> dict[str, Any]:
    """Three verdicts over three packets, through `coach.critics`' deterministic layer and
    `reconcile` (the ONE verdict rule). This never runs a model: `model_allowed` is accepted
    for shape parity and refused — the narrative is `health.nutrition_critics_ai.apply` (#5114)."""
    inputs = inputs or {}
    packets = build_packets(inputs)
    verdicts: list[dict[str, Any]] = []
    for cid in CRITIC_IDS:
        packet = packets[cid]
        det = deterministic_verdict(packet)
        v = reconcile(det, None, packet)
        v["model"] = {"paused": MODEL_PAUSED_REASON}
        v["unknown"] = list(packet.get("unknown", []))
        _state_over_cap_run(v, packet)
        if lines := _floor_miss_lines(packet):
            v["floor_misses"] = lines
        if v.get("verdict") == "veto":
            # ADR-105: a population-derived redline keeps its label even once it is a veto —
            # coach.critics stamps violations "owner" (his calibration doc); ours carry their own.
            for viol in packet.get("violations", []):
                if viol["metric"] == v.get("metric") and viol.get("provenance"):
                    v["provenance"] = viol["provenance"]
        verdicts.append(v)
    return {
        "engine": CRITICS_VERSION,
        "critic_ids": list(CRITIC_IDS),
        "model_ran": False,
        "model_paused_reason": MODEL_PAUSED_REASON,
        "redlines_active": bool(owner_redlines.ACTIVE),
        "redlines_version": owner_redlines.REDLINES_VERSION,
        "verdicts": verdicts,
        "veto": any(v.get("verdict") == "veto" for v in verdicts),
        "floor_misses": [line for v in verdicts for line in v.get("floor_misses", [])],  # #5102: also on the deterministic path
        "packet_numbers": {cid: p["numbers"] for cid, p in packets.items()},
        "unknown": {cid: p["unknown"] for cid, p in packets.items() if p["unknown"]},
    }


# ── box 4: decisions the owner sees, never silent ──────────────────────────────────────
def _decision(trigger_id: str, values: dict[str, Any], *, provenance: str, options: list[str], decision: str) -> dict[str, Any]:
    note = f"trigger={trigger_id}; " + "; ".join(f"{k}={v}" for k, v in values.items())
    return {
        "state": "pending",
        "trigger": {"id": trigger_id, "values": values, "provenance": provenance},
        "options": options,
        "log_decision_payload": {
            "decision": f"[{trigger_id}] {decision}"[:500],
            "source": DECISION_SOURCE,
            "pillars": list(DECISION_PILLARS),
            "note": note[:500],
            "followed": None,
        },
        "owner_sets": ["followed (True = accepted, False = declined)", "override_reason (when declined)"],
        "how": "log_decision with `log_decision_payload` exactly — this module never writes it for you",
    }


def _already(trigger_id: str, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "state": "already_decided",
        "trigger": {"id": trigger_id},
        "already_decided": row.get("sk") or row.get("date"),
        "decided_on": row.get("date"),
        "followed": row.get("followed"),
        "decision": row.get("decision"),
    }


def _find_logged(trigger_id: str, already_logged: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in already_logged or []:
        if not isinstance(row, dict) or row.get("source") != DECISION_SOURCE:
            continue
        if f"trigger={trigger_id}" in str(row.get("note") or "") or f"[{trigger_id}]" in str(row.get("decision") or ""):
            return row
    return None


def _break_options(inputs: dict[str, Any]) -> list[str]:
    maint = _num(inputs.get("estimated_maintenance_kcal"))
    at = (
        f"~{maint:.0f} kcal"
        if maint is not None
        else "estimated maintenance (TDEE unpublished — derive it from the 14-day trend first, #3931)"
    )
    energy = _energy(inputs)
    return [
        f"diet break: 7-14 days at {at} (IC-29's own MODERATE recommendation)",
        f"refeed: 2 days at {at}, then resume the prescribed {energy['prescribed'][0]}-{energy['prescribed'][1]} band",
        "hold: no change this week",
    ]


FLOOR_CLAMP_REREAD_PATH = "nutrition.calories.floor_clamp_reread"
FLOOR_CLAMP_REREAD_ID = "floor_clamp_reread"


def _floor_clamp_reread(inputs: dict[str, Any], energy: dict[str, Any]) -> dict[str, Any] | None:
    """The owner's re-read rule on the clamped floors (owner ruling 2026-11-11, #5794): from the charter's `reread_on`
    date, a 14-day loss rate under `decide_below_lb_per_wk` is a PENDING owner decision; before it, or at or above the
    rate, None. An unreadable rule, date or rate is `unevaluable`, never a silent pass."""
    rule = charter_value(FLOOR_CLAMP_REREAD_PATH) or {}
    on, below = str(rule.get("reread_on") or "")[:10], _num(rule.get("decide_below_lb_per_wk"))
    end, loss = str(inputs.get("window_end") or "")[:10], _loss_rate(inputs)
    missing = [k for k, ok in (("reread_on", on), ("decide_below_lb_per_wk", below is not None), ("window_end", end)) if not ok]
    if missing:
        return {"state": "unevaluable", "trigger": {"id": FLOOR_CLAMP_REREAD_ID}, "unknown": missing}
    if end < on:
        return None
    if loss is None:
        return {"state": "unevaluable", "trigger": {"id": FLOOR_CLAMP_REREAD_ID}, "unknown": ["weight_trend_lb_wk"]}
    if loss >= below:
        return None
    lift, rest = energy.get("floor_lifting_day"), energy.get("floor_any_day")
    return _decision(
        FLOOR_CLAMP_REREAD_ID,
        {"loss_rate_14d_lb_wk": loss, "decide_below_lb_per_wk": below, "reread_on": on, "window_end": end},
        provenance=f"owner ruling 2026-11-11 (#5794): charter {FLOOR_CLAMP_REREAD_PATH}",
        options=[
            f"keep the clamped floors (lifting day {lift} kcal, every other day {rest} kcal)",
            "change the floors: a charter ruling on floor_lifting_day_kcal / floor_any_day_kcal",
        ],
        decision=f"14-day loss {loss} lb/wk under {below} lb/wk at the {on} re-read of the clamped floors — keep or change them",
    )


def decisions_offered(
    verdicts: list[dict[str, Any]], inputs: dict[str, Any], *, already_logged: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """A PENDING decision record per tripped trigger, or `already_decided` when a
    `nutrition_critics` decision naming that trigger sits in `already_logged`. A trigger
    whose inputs cannot be read is returned `unevaluable` with the missing names."""
    inputs = inputs or {}
    out: list[dict[str, Any]] = []
    energy = _energy(inputs)
    protein = _redline("protein_floor_g")
    lifts = _redline("lifting_sessions_per_wk")
    stall_t = _tripwire("weight_stall_with_adherence")
    over_t = _tripwire("rate_overshoot")
    loss = _loss_rate(inputs)
    intake14 = _series(inputs, "intake_kcal_by_day")
    protein14 = _series(inputs, "protein_g_by_day")
    lifting14 = _series(inputs, "lifting_day_flags")
    lo, hi = energy["prescribed"]

    def emit(trigger_id: str, record: dict[str, Any]) -> None:
        prior = _find_logged(trigger_id, already_logged)
        out.append(_already(trigger_id, prior) if prior else record)

    # 1. weight stall WITH adherence — the diet-break / refeed decision
    missing = [
        k
        for k, v in (
            ("weight_trend_lb_wk", loss),
            ("intake_kcal_by_day", intake14),
            ("protein_g_by_day", protein14),
            ("lifting_day_flags", lifting14),
        )
        if v is None
    ]
    if missing or loss is None or intake14 is None or protein14 is None or lifting14 is None:
        out.append({"state": "unevaluable", "trigger": {"id": stall_t["id"]}, "unknown": missing})
    else:
        logged14 = _logged(intake14)
        mean14 = _mean(logged14)
        grams7 = _logged(protein14[-7:])
        prot_ok_days = sum(1 for g in grams7 if protein_engine.hit(g))  # #5098: THE hit (the charter range low)
        lift_days = sum(1 for f in lifting14[-7:] if f)
        flat = loss < STALL_FLAT_LB_WK
        in_band = mean14 is not None and lo <= mean14 <= hi
        adherent = in_band and prot_ok_days >= protein["days_of_7"] and lift_days >= lifts["low"]
        values = {
            "loss_rate_14d_lb_wk": loss,
            "flat_below_lb_wk": STALL_FLAT_LB_WK,
            "mean_intake_kcal_14d": mean14,
            "logged_days_14d": len(logged14),
            "prescribed_band_kcal": f"{lo}-{hi}",
            "protein_floor_days_7d": prot_ok_days,
            "lifting_days_7d": lift_days,
        }
        if flat and adherent:
            emit(
                stall_t["id"],
                _decision(
                    stall_t["id"],
                    values,
                    provenance=f"{stall_t['provenance']}; flat = {STALL_FLAT_PROVENANCE}",
                    options=["audit first: a gram-scale logging week (the redline: 'an unaudited stall is a logging problem first')"]
                    + _break_options(inputs),
                    decision=f"14-day trend {loss} lb/wk with intake {mean14:.0f} kcal in band, protein floor {prot_ok_days}/7, lifting {lift_days}/7 — {stall_t['action']}",
                ),
            )

    # 2. rate overshoot — the schedule's own rule, at the one calorie step (#5205: 150 kcal everywhere)
    weight = _num(inputs.get("weight_lb"))
    target = owner_redlines.rate_target_lb_per_wk(weight, guidance_cap_lb_wk=inputs.get("guidance_cap_lb_wk"))
    rates = [r for r in (_num(x) for x in (inputs.get("weekly_loss_rates_lb_wk") or [])) if r is not None]
    weeks = inputs.get("weeks_since_genesis")
    need = int(over_t["threshold_weeks"])
    if target is None or len(rates) < need or weeks is None:
        out.append(
            {
                "state": "unevaluable",
                "trigger": {"id": over_t["id"]},
                "unknown": [
                    k
                    for k, ok in (
                        ("weight_lb", target is not None),
                        ("weekly_loss_rates_lb_wk", len(rates) >= need),
                        ("weeks_since_genesis", weeks is not None),
                    )
                    if not ok
                ],
            }
        )
    elif weeks > 4 and all(r > target["cap_lb_wk"] for r in rates[-need:]):
        mean14 = _mean(_logged(intake14)) if intake14 is not None else None
        emit(
            over_t["id"],
            _decision(
                over_t["id"],
                {
                    "weekly_loss_rates_lb_wk": rates[-need:],
                    "cap_lb_wk": target["cap_lb_wk"],
                    "weeks_since_genesis": weeks,
                    "mean_intake_kcal_14d": mean14,
                },
                provenance=over_t["provenance"],
                options=[
                    f"{_step_text(energy)} ({_overshoot_to_text(energy)}) — '{over_t['action']}'",
                    "hold",
                ],
                decision=f"trend over the {target['cap_lb_wk']} lb/wk cap {need} weeks running ({', '.join(str(r) for r in rates[-need:])}) — {over_t['action']}",
            ),
        )

    # 3. IC-29 adaptation
    sev = inputs.get("metabolic_adaptation_severity")
    flag = inputs.get("metabolic_adaptation_flag")
    if flag is None and sev is None:
        out.append({"state": "unevaluable", "trigger": {"id": "metabolic_adaptation"}, "unknown": ["metabolic_adaptation_severity"]})
    elif flag or sev in IC29_FLAG_SEVERITIES:
        emit(
            "metabolic_adaptation",
            _decision(
                "metabolic_adaptation",
                {"severity": sev},
                provenance=IC29_PROVENANCE,
                options=_break_options(inputs),
                decision=f"IC-29 adaptation {sev} — diet break or refeed, the owner's call",
            ),
        )

    # 4. the deficit tool's CRITICAL composite
    dsev = inputs.get("deficit_severity")
    if dsev is None:
        out.append({"state": "unevaluable", "trigger": {"id": "deficit_critical"}, "unknown": ["deficit_severity"]})
    elif dsev == "CRITICAL":
        emit(
            "deficit_critical",
            _decision(
                "deficit_critical",
                {"severity": dsev, "degraded_count": inputs.get("degraded_count")},
                provenance=deficit_disclosures.CONCURRENT_DEGRADATION_BANDS["critical"]["provenance"],
                options=["refeed: +300-400 kcal/day for 5-7 days (the tool's own recommendation)"] + _break_options(inputs)[:1] + ["hold"],
                decision=f"get_deficit_sustainability CRITICAL ({inputs.get('degraded_count')} of 5 channels) — refeed or diet break, the owner's call",
            ),
        )

    # 5. the floor-clamp re-read (owner ruling 2026-11-11, #5794)
    reread = _floor_clamp_reread(inputs, energy)
    if reread is not None and reread["state"] == "pending":
        emit(FLOOR_CLAMP_REREAD_ID, reread)
    elif reread is not None:
        out.append(reread)
    return out


def block(inputs: dict[str, Any], *, already_logged: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The whole owner-facing block: verdicts + decisions, one call."""
    from health import tripwire_readers  # imported here: tripwire_readers reads this module's helpers

    res = run(inputs)
    res["decisions_offered"] = decisions_offered(res["verdicts"], inputs, already_logged=already_logged or [])
    res["tripwire_reports"] = tripwire_readers.evaluate(inputs)  # #5802: report-only rows for the tripwires nothing else read
    return res
