"""
routine_generator.py — Deterministic routine generator.

Implements PREREQS §B. No per-day LLM. Inputs are pulled from configs +
caller-supplied state (volume snapshot, recovery, ACWR, z2). Outputs are
RoutineSpec IR records (ideal + floor; re-entry when triggered).

Invariants:
  - Asymmetric autoregulation: red recovery / high ACWR may only SUBTRACT
    load. Add-load is gated by autoreg_add_load_enabled (default false)
    and never increases beyond the MEV baseline anyway.
  - Subtract-only has a FLOOR as well as a ceiling (#3927): the prescribed
    load for a movement is never below the best load already achieved for it
    at the current bodyweight band, unless a documented layoff applies the
    detraining discount. `prescription_floor` derives it, `_enforce_load_floors`
    applies it, and `inputs_snapshot["load_floors"]` records what it did —
    including every movement that got no floor, and why.
  - Bounded outputs: session_set_ceiling, session_minutes_ceiling,
    weekly_volume_cap_per_muscle. Hard asserts.
  - Joint-friendly bias: catalog skill_ceiling filter; selection sorts by
    joint_friendly_score then recency.

All randomness is seeded by (target_date + variant) so the same inputs
yield the same routine. Tested via golden + property + cap tests.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
from datetime import date
from typing import Any, Callable

from common.repo_config import config_dir

from training import generator_inputs, layoff_tiers, program_conflicts, program_structure  # #3755; #6461; #6502 the ONE layoff ladder
from training.band_reference import band_key  # #3927: ONE definition of a bodyweight band
from training.cardio_cues import attach_cardio_cues  # #3700/#5048: the cardio note pass, re-exported for its callers
from training.lift_note import compose_blocks, render_floor_cue  # noqa: F401 — #5428: the note composer; the floor line moved (chat only)
from training.movement_catalog import generator_eligible  # #4108: the ONE auto-programming rule
from training.program_seam import resolve_week_grid  # #3755: ONE source for the week grid
from training.routine_ir import ExerciseBlock, RoutineBranch, RoutineSpec, Set

logger = logging.getLogger("routine_generator")

# Depth-independent default — see common.repo_config (#1653). The literal
# `dirname(__file__)/../config` assumed this module sat directly under the repo root.
CONFIG_DIR = os.environ.get("TRAINING_CONFIG_DIR", config_dir())
S3_BUCKET = os.environ.get("S3_BUCKET", "matthew-life-platform")
S3_CONFIG_PREFIX = os.environ.get("TRAINING_CONFIG_S3_PREFIX", "config/")

_s3_loader_client = None


def _load_json(name: str) -> dict[str, Any]:
    """Load a config JSON. Tries local CONFIG_DIR first (tests + bundled
    Lambdas), then falls back to S3 (s3://${S3_BUCKET}/config/<name>) which
    is the Lambda runtime path. Result is not cached here — Lambda warm
    containers naturally cache the parsed dict via the generator caller.
    """
    local = os.path.join(CONFIG_DIR, name)
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            return json.load(f)
    global _s3_loader_client
    if _s3_loader_client is None:
        import boto3

        _s3_loader_client = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-west-2"))
    obj = _s3_loader_client.get_object(Bucket=S3_BUCKET, Key=f"{S3_CONFIG_PREFIX}{name}")
    return json.loads(obj["Body"].read())


def _config_hash(payload: dict[str, Any]) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:10]


class GeneratorInputs:
    """Caller-supplied runtime inputs. Keep this thin; everything else is config."""

    def __init__(
        self,
        target_date: str,
        recovery_tier: str = "yellow",  # green | yellow | red
        acwr_flag: str = "safe",  # safe | caution | high | very_high
        volume_7d: dict[str, int] | None = None,  # muscle -> sets completed in last 7d
        z2_minutes_7d: float | None = None,  # #4410: None = UNKNOWN (ADR-104) — callers derive it from recent_aerobic, never 0
        days_since_last_workout: int = 1,
        history_last_dates: dict[str, str] | None = None,  # movement_key -> last YYYY-MM-DD
        add_load_enabled: bool = False,  # SSM gate — default false until N>=30
        block_workouts: list[dict[str, Any]] | None = None,  # #4110: Hevy rows since the program's block start; None = read it here
        deload_records: list[dict[str, Any]] | None = None,  # #5070: the owner's recorded deload words; None = read it here (fail-soft)
        disruption_records: list[dict[str, Any]] | None = None,  # #5088: his disruption-mode records; None = read it here (fail-soft)
        fitness_batteries: list[dict[str, Any]] | None = None,  # #5078: the battery records; None = read it here on a test day only
        rotation_rows: list[dict[str, Any]] | None = None,  # #5075: the rotation ledger's rows; None = read it here (fail-soft)
    ) -> None:
        self.target_date = target_date
        self.recovery_tier = recovery_tier
        self.acwr_flag = acwr_flag
        self.volume_7d = volume_7d or {}
        self.z2_minutes_7d = z2_minutes_7d
        self.days_since_last_workout = days_since_last_workout
        self.history_last_dates = history_last_dates or {}
        self.add_load_enabled = add_load_enabled
        self.block_workouts = block_workouts
        self.deload_records = deload_records
        self.disruption_records = disruption_records
        self.fitness_batteries = fitness_batteries
        self.rotation_rows = rotation_rows


def _archetype_for_date(target_date: str, week_cfg: dict[str, Any]) -> str:
    dow = date.fromisoformat(target_date).weekday()
    return week_cfg["schedule"][str(dow)]["archetype"]


def _schedule_entry_for_date(
    target_date: str,
    week_cfg: dict[str, Any],
    source: str | None = None,
    block_workouts: list[dict[str, Any]] | None = None,
    deload_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The whole schedule entry for the day. #3755: the module grid carries a key the JSON grid
    never had — `session_role` (the five roles of the charter's split, #5069; v0.4's four, #4147) —
    which routes the day to the program's session and rides on the rationale and title.

    #4110 (replacing #4064's weekday calendar): when the seam served the MODULE grid
    (`source == "module"`, i.e. the program is ACTIVE), the session SEQUENCE answers first —
    the next undone session, which advances only on a completed loaded Hevy session, so a walk
    on a lifting day postpones the session instead of skipping it. Before the block start it
    returns None and the weekday grid answers, as it always has. If the Hevy record could not
    be read the next session is UNKNOWN, and the entry says so: no lifting session is drafted —
    never the nominal weekday's session and never a silent session 1, the same answer
    `program_structure.planned_session` gives (`sequence_unreadable`, no prescription). The JSON
    grid (v0.2 / any inactive program) never consults the sequence."""
    dow = date.fromisoformat(target_date).weekday()
    if source == "module":
        from training import deload_word, session_sequence

        records = deload_records if deload_records is not None else deload_word.load_records_failsoft()  # #5070: his word
        from training import live_sequence  # #5861 FIX5: LIVE only — the short / dip week's skipped roles; None today

        skip, lib = live_sequence.cron_skip(block_workouts)
        seq = session_sequence.next_session(target_date, block_workouts, records, skip=skip)
        if seq is not None and seq.get("source") == "session_sequence":
            return live_sequence.cron_entry(seq, target_date, block_workouts, lib) if skip is not None else seq
        if seq is not None:
            # #4110 review: a non-lifting placeholder that names the unreadable record — the one
            # outcome that cannot prescribe a session the sequence did not choose (walking is every day).
            return {
                "archetype": "aerobic",
                "source": "sequence_unreadable",
                "sequence_unreadable": seq["note"],
                "label": "session sequence UNREADABLE — no lifting session drafted",
            }
    return dict(week_cfg["schedule"].get(str(dow)) or {})


def _deload_records_for(inputs: GeneratorInputs) -> list[dict[str, Any]]:
    """The owner's recorded deload words (#5070): the caller's, else one fail-soft read ([] when unreadable — no deload)."""
    if inputs.deload_records is not None:
        return inputs.deload_records
    from training import deload_word

    return deload_word.load_records_failsoft()


def _block_workouts_for(inputs: GeneratorInputs) -> list[dict[str, Any]] | None:
    """The Hevy record since the program's block start (#4110): the caller's, else one DDB read.
    A failed read is None (the sequence position is then unknown, and the entry says so)."""
    if inputs.block_workouts is not None:
        return inputs.block_workouts
    from training import session_sequence

    try:
        return session_sequence.load_block_workouts(inputs.target_date)
    except Exception as e:  # noqa: BLE001 — reported on the entry, never a silent session 1
        logger.warning(f"session sequence read failed (the next session is unknown): {e}")
        return None


def _trim_budgets_to_ceiling(budgets: dict[str, int], ceiling: int) -> dict[str, int]:
    """Scale per-muscle set budgets so their sum fits `session_set_ceiling` (#3755 v0.3).

    Six landmark muscles on a full-body day ask for ~23 sets at MEV//2 each; the v0.3 grid
    caps a session at 18. Before this the ceiling was ASSERTED after selection (the
    `BUG: total_sets > cap` line below), which is a crash in a Lambda, not a program. The
    trim is proportional and deterministic: floor each share, then hand the remainder out
    by largest fractional part, ties in target order. A budget of 0 stays 0.
    """
    total = sum(budgets.values())
    if ceiling <= 0 or total <= ceiling:
        return dict(budgets)
    scaled: dict[str, int] = {}
    fractions: list[tuple[float, int, str]] = []
    for order, (muscle, b) in enumerate(budgets.items()):
        exact = b * ceiling / total
        scaled[muscle] = int(exact)
        fractions.append((exact - int(exact), -order, muscle))
    remainder = ceiling - sum(scaled.values())
    for _frac, _neg_order, muscle in sorted(fractions, reverse=True)[: max(0, remainder)]:
        scaled[muscle] += 1
    return scaled


def _seeded_random(target_date: str, variant: str) -> random.Random:
    return random.Random(f"{target_date}:{variant}")


def _autoreg_multiplier(recovery: str, acwr_flag: str) -> float:
    if recovery == "red" or acwr_flag in ("high", "very_high"):
        return 0.6
    if recovery == "yellow" or acwr_flag == "caution":
        return 0.85
    return 1.0


# ══════════════════════════════════════════════════════════════════════════════
# SUBTRACT-ONLY AUTOREGULATION — the prescription FLOOR (#3927)
# ══════════════════════════════════════════════════════════════════════════════
# Owner ruling, 2026-09-19 (§7 of the owner-private TRAINING_CALIBRATION.md at the
# S3 coaching home): autoregulation subtracts, it never adds. The athlete may take a
# prescribed load DOWN on the day; he is never handed the job of triggering his own
# progression ("if set 1 is <=7.5 go 80" — the live 2026-09-19 incline cue, against a
# 80x8 @RPE9 he had already put on the board on 09-11). A prescription below a load
# already achieved at the CURRENT bodyweight band, with no layoff, is a bug.
#
# The three numbers below are the whole rule, and each says where it comes from:
#   • the band is `band_reference.band_key` — the platform's ONE definition of a
#     bodyweight band (10 lb), reused rather than redefined so the planner and the
#     weight-matched reference cannot drift apart;
#   • the layoff threshold is the ONE layoff ladder's (#6502, `layoff_tiers.rung`): from its
#     hold rung (10+ days) on. The discount is a PERMISSION (it prescribes nothing lighter):
#     it lets the hold rung's same load and the re-entry rung's ~10 %-lighter session stand;
#   • the detraining discount is the owner's documented 10-15% band. The FLOOR takes
#     the deepest end (15%), because a floor is the lowest load the rule permits — a
#     post-layoff prescription anywhere in 85-100% of best is legal, below 85% is not.
#
# ABSENCE IS ABSENCE (ADR-104). A session whose bodyweight cannot be resolved from a
# real weigh-in inside `BODYWEIGHT_TOLERANCE_DAYS` is not band-matched and does not
# raise the floor; no bodyweight is ever interpolated to make a session countable, and
# a movement with no band-matched history yields NO floor rather than a guessed one.
SUBTRACT_ONLY_RULE = (
    "Autoregulation is subtract-only. The prescribed load IS the floor: take it down on the day if you have to, "
    "never up, and never wait to be asked to progress. A load below one already achieved at this bodyweight band, "
    "with no layoff, is a bug — not conservatism."
)

# The exact international definition, not an approximation — the same factor
# `hevy_common._lbs_to_kg` puts on the wire, so a floor round-trips to the pound
# Matthew actually reads on the dumbbell.
LB_IN_KG = 0.45359237

# The owner's documented detraining band. The floor takes the deepest end.
DETRAINING_DISCOUNT_PCT_RANGE = (10, 15)


def _kg_to_lb(kg: float) -> float:
    return kg / LB_IN_KG


def _floor_half_kg(kg: float) -> float:
    """Round DOWN to the nearest 0.5 kg — the precision `exercise_history` already
    renders at. Down, because rounding a floor up would invent load the rule does not
    license; 0.5 kg rather than a plate/dumbbell increment, because equipment
    granularity is an assumption this module has no evidence for."""
    return int(kg * 2) / 2


def _fmt_load(kg: float) -> str:
    lb = _kg_to_lb(kg)
    return f"{lb:.0f} lb" if abs(lb - round(lb)) < 0.05 else f"{lb:.1f} lb"


def band_matched_best(
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    as_of: str | None = None,
    tolerance_days: int | None = None,
) -> dict[str, Any]:
    """Best load this movement has ACTUALLY carried at the current bodyweight band.

    Pure: every input is a value the caller already loaded (`load_recent_history`,
    `load_bodyweight_index`). `as_of` excludes sessions on or after the target date —
    a routine authored the night before cannot cite a session that has not happened.

    Returns a dict that always carries `status`, so "no floor" is legible as WHICH
    absence it is (`no_history`, `no_band_matched_history`, `no_current_bodyweight`)
    and never as "no floor needed".
    """
    from training.exercise_history import BODYWEIGHT_TOLERANCE_DAYS, nearest_bodyweight

    tol = BODYWEIGHT_TOLERANCE_DAYS if tolerance_days is None else tolerance_days
    out: dict[str, Any] = {
        "template_id": template_id,
        "band": None,
        "best_kg": None,
        "basis": None,
        "sessions_in_band": 0,
        "sessions_other_band": 0,
        "sessions_unweighed": 0,
        "status": "",
    }
    if not template_id:
        out["status"] = "no_template_id"
        return out
    if not current_weight_lb:
        out["status"] = "no_current_bodyweight"
        return out

    band = band_key(float(current_weight_lb))
    out["band"] = band
    sessions = list((history_index or {}).get(template_id) or [])
    if as_of:
        sessions = [s for s in sessions if str(s.get("date") or "") < as_of]
    if not sessions:
        out["status"] = "no_history"
        return out

    best: dict[str, Any] | None = None
    for s in sessions:
        lbs = nearest_bodyweight(str(s.get("date") or ""), weight_index, tol)
        if lbs is None:
            out["sessions_unweighed"] += 1
            continue
        if band_key(lbs) != band:
            out["sessions_other_band"] += 1
            continue
        out["sessions_in_band"] += 1
        from training.off_script import session_top

        top, sets = session_top(s)  # #6468 (owner ruling 1): the band best is never a set above the prescription
        if top <= 0:
            continue
        if best is None or top > best["weight_kg"]:
            best = {
                "date": str(s.get("date") or ""),
                "weight_kg": top,
                "reps": [int(x.get("reps") or 0) for x in sets if float(x.get("weight_kg") or 0) >= top - 1e-9],
                "bodyweight_lb": round(float(lbs), 1),
            }

    if best is None:
        out["status"] = "no_band_matched_history"
        return out
    out["best_kg"] = best["weight_kg"]
    out["basis"] = best
    out["status"] = "ok"
    return out


def prescription_floor(
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    days_since_last_workout: int | None = 1,
    as_of: str | None = None,
    tolerance_days: int | None = None,
) -> dict[str, Any]:
    """`band_matched_best` plus the ONE sanctioned subtraction: the layoff discount.

    Without a layoff the floor IS the best achieved load. With one — the ladder's hold rung
    or past it (`layoff_tiers.rung`, #6502) — the floor drops by the deepest documented
    detraining percentage and carries `layoff_reason` — the "documented layoff reason"
    acceptance box 1 requires. There is no other path to a floor below an achieved load.
    """

    out = band_matched_best(template_id, history_index, weight_index, current_weight_lb, as_of=as_of, tolerance_days=tolerance_days)
    out.update({"floor_kg": None, "discount_pct": 0, "days_since_last_workout": days_since_last_workout, "layoff_reason": None})
    if out["status"] != "ok":
        return out

    floor = float(out["best_kg"])
    rung = layoff_tiers.rung(days_since_last_workout)
    if rung != layoff_tiers.RUNG_NORMAL:
        low, deep = DETRAINING_DISCOUNT_PCT_RANGE
        out["discount_pct"] = deep
        out["layoff_rung"] = rung
        out["layoff_reason"] = (
            f"{int(days_since_last_workout)}d since the last logged session (the layoff ladder's {rung} rung, from "
            f"{layoff_tiers.hold_from_days()}d) — the documented {low}-{deep}% detraining discount applies, and the floor "
            "takes the deepest end."
        )
        # ONLY the discounted floor is rounded. The undiscounted floor is an achieved
        # load and is passed through EXACTLY: a 80 lb dumbbell reaches DDB as
        # 36.28743275485118 kg, and rounding that down to 36.0 would land at 79.4 lb —
        # a floor below the very set it was derived from, which is the defect.
        out["floor_kg"] = _floor_half_kg(floor * (100 - deep) / 100.0)
        return out
    out["floor_kg"] = floor
    return out


def _set_field(s: Any, name: str, value: Any) -> None:
    if isinstance(s, dict):
        s[name] = value
    else:
        setattr(s, name, value)


def _get_field(s: Any, name: str, default: Any = None) -> Any:
    return s.get(name, default) if isinstance(s, dict) else getattr(s, name, default)


def floor_rule_label(floor: dict[str, Any]) -> str:
    """Which rule set this floor's load, in a few words (#5008 C3) — the correction line used to say
    only "(the floor)" even when the prescription HELD an achieved load. Reads the floor's own
    record; it derives no number and changes none."""
    from training import load_ramp as load_ramp_mod, recent_load

    r = (floor or {}).get("ramp") or {}
    basis = (floor or {}).get("basis") or {}
    date = basis.get("date")
    hold = r.get("hold") or {}
    achieved = r.get("achieved_floor") or {}
    if recent_load.applied(floor):  # #6372/#6373 (R2): the last exposures set the load — the hold/ramp below were superseded
        return str(recent_load.label(floor))
    if achieved.get("applies"):
        a = achieved.get("achieved") or {}
        return f"held from the {a.get('date') or date} performance (a load moved in the last 14 days is never undercut, #5428)"
    if hold.get("applies"):
        a = hold.get("achieved") or {}
        if a.get("stepped_down_from"):  # #6369
            return load_ramp_mod.stepped_down_label(a)
        return f"held from the {a.get('date') or date} performance (the achieved load is never undercut)"
    if r:
        return f"week {r.get('week')} ramp from the {date} anchor" if r.get("week") and date else "the entry ramp"
    if floor.get("layoff_reason"):
        return f"best achieved load ({date}) less the {floor.get('discount_pct')}% layoff discount"
    if date:
        return f"best achieved load, {date}"
    return "the floor"


def apply_prescription_floor(sets: list[Any], floor: dict[str, Any]) -> list[str]:
    """Raise every working set to the floor, IN PLACE. Returns one line per correction.

    Works on IR `Set` dataclasses and on plain dicts (the wire/replay shape), because
    the two specimens this exists for are stored routines, not freshly generated ones.
    Warm-ups and non-load sets (distance/duration) are untouched — a floor is a claim
    about working load, and stamping it on a warm-up would be a different lie.
    """
    corrections: list[str] = []
    floor_kg = (floor or {}).get("floor_kg")
    if not floor_kg:
        return corrections
    floor_kg = float(floor_kg)
    rule = floor_rule_label(floor)
    for i, s in enumerate(sets or []):
        if str(_get_field(s, "type", "normal") or "normal").lower() == "warmup":
            continue
        if _get_field(s, "distance_meters") or _get_field(s, "duration_seconds"):
            continue
        current = _get_field(s, "weight_kg")
        if current is None:
            _set_field(s, "weight_kg", floor_kg)
            corrections.append(f"set {i + 1}: no load prescribed -> {_fmt_load(floor_kg)} (the floor: {rule})")
        elif float(current) < floor_kg - 1e-6:
            corrections.append(f"set {i + 1}: {_fmt_load(float(current))} -> {_fmt_load(floor_kg)} (below the floor: {rule})")
            _set_field(s, "weight_kg", floor_kg)
    return corrections


def _muscle_budget(
    muscle: str,
    landmarks: dict[str, Any],
    week_cfg: dict[str, Any],
    volume_7d: dict[str, int],
    autoreg: float,
    add_load_enabled: bool,
) -> int:
    mv = landmarks["muscles"][muscle]
    weekly_target = mv["MEV"]
    completed = volume_7d.get(muscle, 0)
    remaining = max(0, weekly_target - completed)
    session_share = remaining // 1 if remaining < weekly_target else weekly_target // 2
    session_share = max(mv["MIN_PER_SESSION"], min(session_share, mv["MAX_PER_SESSION"]))
    capped = min(session_share, week_cfg["weekly_volume_cap_per_muscle"])
    adjusted = int(round(capped * autoreg))
    # add_load_enabled does NOT permit increase past the baseline above; reserved
    # for the validation-pass branch (PREREQS §C). Today this is identity.
    if add_load_enabled:
        adjusted = adjusted  # no-op until validation passes
    return max(0, adjusted)


def _select_movements_for_muscle(
    muscle: str,
    set_count: int,
    catalog: dict[str, Any],
    skill_ceiling: int,
    history_last_dates: dict[str, str],
    rng: random.Random,
    chosen_so_far: list[str],
) -> list[tuple[str, dict[str, Any]]]:
    """Return [(movement_key, movement_def)] picks for this muscle.

    Selection bias: higher joint_friendly_score first, then least-recently-used,
    then a seeded tiebreaker. Rotation prevents picking the same movement twice
    in the same session.
    """
    if set_count <= 0:
        return []
    candidates = [
        (k, v)
        for k, v in catalog["movements"].items()
        # #4108: the skill ceiling AND the prescribable-shape rule (reviewed, or carries a rep
        # range) — one predicate in training.movement_catalog, no frequency gate (owner ruling C).
        if v.get("primary_muscle") == muscle and generator_eligible(v, skill_ceiling, key=k) and k not in chosen_so_far
    ]
    if not candidates:
        return []

    def _sort_key(item):
        k, v = item
        last_date = history_last_dates.get(k, "0000-00-00")
        return (-v.get("joint_friendly_score", 0), last_date, rng.random())

    candidates.sort(key=_sort_key)
    # Two-block split when there's room; otherwise one block.
    if set_count >= 6 and len(candidates) >= 2:
        first, second = candidates[0], candidates[1]
        first_sets = (set_count + 1) // 2
        second_sets = set_count - first_sets
        return [(first[0], first[1] | {"_sets": first_sets}), (second[0], second[1] | {"_sets": second_sets})]
    chosen = candidates[0]
    return [(chosen[0], chosen[1] | {"_sets": set_count})]


def _block_from_pick(
    movement_key: str,
    movement_def: dict[str, Any],
    rationale_tag: str,
    note: str = "",
) -> ExerciseBlock:
    set_count = movement_def["_sets"]
    rep_range = movement_def.get("default_rep_range") or {"start": 8, "end": 12}
    sets = [
        Set(
            type="normal",
            rep_range_start=rep_range["start"],
            rep_range_end=rep_range["end"],
        )
        for _ in range(set_count)
    ]
    return ExerciseBlock(
        movement_key=movement_key,
        sets=sets,
        rest_seconds=120,
        notes=note,
        joint_friendly_score=movement_def.get("joint_friendly_score", 3),
        skill_tier=movement_def.get("skill_tier", 1),
        rationale_tag=rationale_tag,
    )


def _build_exercise_note(
    movement_key: str,
    catalog: dict[str, Any],
    history_index: dict[str, list],
    notes_mode: str,
    weight_index: dict[str, float] | None = None,
    cardio_index: dict[str, list] | None = None,
    whoop_index: dict[str, list] | None = None,
) -> str:
    """ADR-068: deterministic per-exercise note from real workout records.

    No LLM, no math. The hevy_template_id_hint is the lookup key into the
    pre-loaded history_index; render_history_cue formats the facts. AI
    comment hook is wired but currently always None — see ADR-068.

    #3700: the SAME path now carries cardio. `history_facts` falls through to the cardio
    arm when a template has rides and no weighted sessions, so a cycling block reaches the
    generated routine through this one function rather than a parallel one.
    """
    from training.exercise_history import history_facts, pick_note, render_history_cue

    template_id = catalog.get("movements", {}).get(movement_key, {}).get("hevy_template_id_hint")
    facts = history_facts(template_id, history_index, cardio_index=cardio_index, whoop_index=whoop_index)
    history_cue = render_history_cue(facts, weight_index=weight_index)
    return pick_note(history_cue, ai_comment=None, mode=notes_mode)


def _enforce_load_floors(
    exercises: list[ExerciseBlock],
    catalog: dict[str, Any],
    history_index: dict[str, list],
    weight_index: dict[str, float],
    target_date: str,
    days_since_last_workout: int | None,
    rationale: list[str],
    floor_fn: Callable[..., dict[str, Any]] | None = None,
    hold_reason: str | None = None,
) -> dict[str, Any]:
    """Derive and APPLY the prescription floor for every block, then the double progression
    (#5052, `_progress_block`) on top of it. Returns the audit dict.

    `floor_fn` (#4090/#4107) replaces `prescription_floor` with a function of the same
    signature — the v0.3 path passes `load_ramp.v03_floor` (band anchor -> nearest-band
    fallback -> the §3 entry ramp), so its sessions prescribe the ramp while every other
    path keeps the #3927 best-load floor unchanged. One function, so the generator and the
    chat commit gate cannot derive the v0.3 load two ways.

    This is acceptance box 1's enforcement point: one place where a prescribed load is
    compared against what he has already done at this bodyweight, and raised if it is
    lower. It is deliberately the LAST thing that touches load, so nothing downstream
    of it can undercut the floor without going through it.

    The audit dict lands in `inputs_snapshot["load_floors"]` — with the `status` of
    every block, including the ones that got NO floor and why. A silent absence would
    read as "the rule was satisfied"; it usually means the bodyweight or the history
    was missing.
    """
    from training.exercise_history import nearest_bodyweight
    from training.load_ramp import slot_of

    current_lb = nearest_bodyweight(target_date, weight_index)
    audit: dict[str, Any] = {
        "rule": SUBTRACT_ONLY_RULE,
        "current_bodyweight_lb": round(float(current_lb), 1) if current_lb else None,
        "band": band_key(float(current_lb)) if current_lb else None,
        "movements": {},
    }
    if not current_lb:
        audit["status"] = "no_current_bodyweight"
        rationale.append("load floors UNAVAILABLE: no weigh-in within tolerance of the target date — no floor was asserted (#3927)")
        return audit
    audit["status"] = "applied"

    for block in exercises:
        template_id = catalog.get("movements", {}).get(block.movement_key, {}).get("hevy_template_id_hint")
        # #4408: the v0.3 floor holds an achieved load RPE-adjusted to the slot (reps + RPE ceiling from the tag)
        extra = {"slot": slot_of(block.sets, block.rationale_tag)} if floor_fn is not None else {}
        floor = (floor_fn or prescription_floor)(
            template_id,
            history_index,
            weight_index,
            current_lb,
            days_since_last_workout=days_since_last_workout,
            as_of=target_date,
            **extra,
        )
        corrections = apply_prescription_floor(block.sets, floor)
        # #5008 C3 residual: the floor line lands BEFORE the progression's (the order the two rules ran in) —
        # it used to be appended after, so a draft read "floor_raise -> 27.5 lb" and then "floor applied -> 25 lb"
        floor_line_at = len(rationale)
        if corrections:
            rationale.append(f"{block.movement_key}: floor applied — " + "; ".join(corrections))
        cue = render_floor_cue(floor)
        if cue:
            block.notes = f"{block.notes} {cue}".strip() if block.notes else cue
        audit["movements"][block.movement_key] = {
            "status": floor["status"],
            "template_id": template_id,
            "floor_kg": floor.get("floor_kg"),
            "best_kg": floor.get("best_kg"),
            "basis": floor.get("basis"),
            "discount_pct": floor.get("discount_pct"),
            "layoff_reason": floor.get("layoff_reason"),
            "ramp": floor.get("ramp"),
            # #4107: where the anchor came from — the current band, or the nearest one he has lifted in
            "anchor_band": floor.get("anchor_band"),
            "anchor_date": floor.get("anchor_date"),
            "fallback": floor.get("fallback"),
            "fallback_detail": floor.get("fallback_detail"),
            "corrections": corrections,
            "progression": _progress_block(block, catalog, history_index, floor, hold_reason, rationale),
        }
        if cue and audit["movements"][block.movement_key]["progression"].get("changes"):
            # #5202: the progression moved the load, so the floor/ramp line (an older rule's rationale) is superseded
            block.notes = " ".join(block.notes.replace(cue, "").split())
        prog = audit["movements"][block.movement_key]["progression"]
        if corrections and prog.get("changes"):
            # named at the head of the line, not its tail: a 300-char cut of the rationale must not drop it
            rationale[floor_line_at] = (
                f"{block.movement_key}: floor applied, then superseded by {prog.get('basis')} (next line) — " + "; ".join(corrections)
            )
    return audit


def _progress_block(
    block: ExerciseBlock,
    catalog: dict[str, Any],
    history_index: dict[str, list],
    floor: dict[str, Any],
    hold_reason: str | None,
    rationale: list[str],
) -> dict[str, Any]:
    """#5052: the charter's double progression, AFTER the floor and BEFORE the back-offs and warm-ups.

    Reads the movement's performed sessions from the same history index the floor read, raises
    (never lowers) the working sets on a `step` / `floor_raise`, and writes the reason into the
    exercise note — the cue pass's channel, so the note says why the load moved or held. The reason
    leads the note (#5083): a cut of the visible note lands on the history cue behind it, never on it."""
    from training import load_progression as lp, logging_conventions as lc
    from training.load_ramp import _rep_range_of, recent_load

    entry = (catalog.get("movements") or {}).get(block.movement_key) or {}
    tid = entry.get("hevy_template_id_hint")
    current = max((float(s.weight_kg) for s in block.sets if s.weight_kg and str(s.type or "normal") != "warmup"), default=None)
    prog = lp.next_prescription(
        list((history_index or {}).get(tid) or []) if tid else [],
        current_kg=current,
        rep_range=_rep_range_of(block.sets),
        cls=lp.movement_class(entry),
        exposure=str(block.rationale_tag).split(":")[-1] if ":" in str(block.rationale_tag or "") else None,
        re_entry_reason=floor.get("layoff_reason"),
        hold_reason=hold_reason or recent_load.hold_reason(floor),  # #6372 (R2): a step DOWN holds — a floor raise would undo it
        load_convention=lc.current_load_convention_of(entry),  # #5373: a prescription is in the CURRENT convention (history is read in it)
    )
    lp.round_to_implement(prog, entry.get("equipment"))  # #5428: a step / floor-raise load lands on the rack's step (standard §5)
    prog["changes"] = lp.apply_to_sets(block.sets, prog)
    if prog["reason"] and (prog["changes"] or prog["basis"] != lp.BASIS_HOLD or current):
        block.notes = f"{prog['reason']}. {block.notes}".strip()  # #5083: the reason LEADS the note (hevy-render-table.md)
    if prog["changes"]:
        rationale.append(f"{block.movement_key}: {prog['basis']} — {prog['reason']}")
    return prog


def _portfolio_guard(z2_minutes_7d: float | None, z2_floor: float) -> bool:
    """Returns True if aerobic base is healthy; False means cap strength budget.

    #4410: None is UNKNOWN (the recent-aerobic read failed) and never trips the guard — an
    unread week is not a zero-minute week (ADR-104), so no "walk more" note and no trim."""
    return z2_minutes_7d is None or z2_minutes_7d >= z2_floor


Z2_UNKNOWN_NOTE = "z2 7d unknown (the recent-aerobic read failed or a source was unreadable) — no aerobic-floor note; unknown is not 0"


def _new_routine_id(*identity: object) -> str:
    """The routine's SEMANTIC id — 32 hex, the shape `uuid4().hex` had (#3115).

    It WAS `uuid.uuid4().hex`, and that is the whole bug: every draft minted a fresh
    `ROUTINE#` partition, so a re-run of the authoring cron or a retried `manage_hevy_
    routine draft` left two independent routines for the same session, and committing
    each POSTed a second routine to Hevy that Matthew had to delete by hand. Nothing
    anywhere deduped on `(target_date, archetype, variant)` — which is what actually
    identifies a programmed session.

    Callers pass the fields that make two drafts the SAME draft: the generator passes
    that triple; `draft_custom` passes the triple plus its hand-authored blocks, because
    two different custom sessions on one day are genuinely two routines.

    A collision is the POINT, not a hazard: `routine_repo.draft_versioned` turns a
    re-draft into a new VERSION of the existing routine and carries its Hevy link
    forward, so the following commit UPDATES the remote routine instead of re-creating it.
    """
    canonical = json.dumps([str(part) for part in identity], separators=(",", ":"), default=str, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _build_inputs_snapshot(inputs: GeneratorInputs, landmarks: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    return {
        "volume_7d": dict(inputs.volume_7d),
        "recovery_tier": inputs.recovery_tier,
        "acwr_flag": inputs.acwr_flag,
        "z2_minutes_7d": inputs.z2_minutes_7d,
        "days_since_last_workout": inputs.days_since_last_workout,
        "add_load_enabled": inputs.add_load_enabled,
        "landmarks_hash": _config_hash(landmarks),
        "catalog_hash": _config_hash(catalog),
        # #3755 — the program names anchor/accessory movements by catalog key, and a key
        # the catalog does not carry is one the selector can NEVER pick. Recorded on every
        # generation, not computed on demand, because the failure is silent by nature: the
        # session comes out fine, just without the lift the program said was an anchor.
        "program_catalog_gaps": program_conflicts.catalog_gaps((catalog.get("movements") or {}).keys()),
        # #6461: and, when THE reader built the inputs, what each readiness input was read from (`generator_inputs`)
    } | ({"readiness_inputs": vars(inputs)["readiness_inputs"]} if vars(inputs).get("readiness_inputs") else {})


def _load_note_indexes(
    week_cfg: dict[str, Any], notes_mode: str
) -> tuple[dict[str, list], dict[str, float], dict[str, list], dict[str, list]]:
    """(history, bodyweight, cardio, whoop) indexes for the exercise notes and the load floors.

    Lifted out of `generate_routines` unchanged (#4064) so the §3 full-body path reads the
    SAME history the muscle-budget path does — two loaders would be two answers.
    """
    history_index: dict[str, list] = {}
    weight_index: dict[str, float] = {}
    cardio_index: dict[str, list] = {}
    whoop_index: dict[str, list] = {}
    if notes_mode != "off":
        try:
            from training.exercise_history import (
                DEFAULT_LOOKBACK_DAYS,
                FLOOR_LOOKBACK_DAYS,
                load_history_indexes,
            )

            # #3708 — the floor is enforced HERE, not in the config file.
            # training_week.json is NOT staged into the bundle (build_bundle
            # stages only food_vocabulary/personas/coaches), so the runtime
            # reads the S3 copy — and a stale S3 copy still saying 180 would
            # silently reinstate the defect this issue fixes. Same shape as
            # #3671: derive the guarantee from code that ships in every
            # bundle, and let config widen the window but never narrow it
            # below the floor.
            configured = int(week_cfg.get("exercise_notes_lookback_days", DEFAULT_LOOKBACK_DAYS))
            # #3700 — ONE Query returns both indexes. The cardio one is separate rather
            # than merged so the load-floor pass below cannot start counting zero-weight
            # cycling blocks among a movement's sessions.
            history_index, cardio_index = load_history_indexes(lookback_days=max(configured, FLOOR_LOOKBACK_DAYS))
        except Exception as e:
            logger.warning(f"exercise_history load failed (notes will be empty): {e}")
        # #3708 — bodyweight context for historical cues. Failing this load
        # degrades the cue to a bare date; it never blocks generation and never
        # substitutes a guessed weight.
        try:
            from training.exercise_history import load_bodyweight_index

            weight_index = load_bodyweight_index()
        except Exception as e:
            logger.warning(f"bodyweight index load failed (cues lose the 'at X lb' clause): {e}")
        # #3700 — HR-at-level. Fail-soft in the same shape: without it the cardio cue
        # still renders speed-at-level, and the verdict reports the HR arm as absent by
        # name rather than substituting the day-level (24h) average heart rate.
        try:
            from training.exercise_history import load_whoop_workout_index

            whoop_index = load_whoop_workout_index()
        except Exception as e:
            logger.warning(f"whoop workout index load failed (cardio cue loses HR-at-level): {e}")

    return history_index, weight_index, cardio_index, whoop_index


def _disruption_mode(inputs: GeneratorInputs) -> dict[str, Any]:
    """#5088: the owner's disruption mode on the target day — injected records, else one fail-soft read (no record = off)."""
    from training import disruption

    records = inputs.disruption_records if inputs.disruption_records is not None else disruption.load_records_failsoft()
    return disruption.state(records, inputs.target_date)


def _with_fitness_battery(
    inputs: GeneratorInputs, day_entry: dict[str, Any], routines: list[RoutineSpec], catalog: dict[str, Any], block_workouts: Any
) -> list[RoutineSpec]:
    """#5078: on the block's due week the test-day role's ideal carries the fitness battery. The record is read only on a test day."""
    from training import fitness_tests

    if not fitness_tests.is_test_day(day_entry):
        return routines
    records = inputs.fitness_batteries if inputs.fitness_batteries is not None else fitness_tests.load_records_failsoft()
    return fitness_tests.place_battery(routines, day_entry, records, block_workouts, catalog.get("movements") or {})


def generate_routines(inputs: GeneratorInputs) -> list[RoutineSpec]:
    """Returns 1-3 RoutineSpec IR records (ideal, floor, optional re-entry).

    The caller persists, compiles, and pushes. This function is pure (apart from
    config reads) — no DDB, no Hevy.
    """
    landmarks = _load_json("training_landmarks.json")
    catalog = _load_json("movement_catalog.json")
    # #3755 — ONE seam decides whether the week grid comes from the live JSON or from
    # `program_structure.week_grid()`. `mcp.tools_hevy_routine` reads the same function,
    # so the generator and the session-ceiling warning can never grade against two
    # different weeks. The seam names its source; the rationale records it.
    resolved_week = resolve_week_grid(_load_json)
    week_cfg = resolved_week.week

    block_workouts = _block_workouts_for(inputs) if resolved_week.source == "module" else None
    if resolved_week.source == "module":
        # #6100: read the owner's deload records ONCE and keep them on the inputs — the session sequence reads them here, and
        # the live draft's held-step excusal (`live_session` -> `live_load.excused_days`) reads `inputs.deload_records`
        inputs.deload_records = _deload_records_for(inputs)
    day_entry = _schedule_entry_for_date(inputs.target_date, week_cfg, resolved_week.source, block_workouts, inputs.deload_records)
    archetype = day_entry.get("archetype") or _archetype_for_date(inputs.target_date, week_cfg)
    targets = week_cfg["archetype_targets"].get(archetype, [])
    if archetype in ("rest", "aerobic", "mobility"):
        # Non-lifting day — return a minimal placeholder ideal + floor.
        return _non_lifting_pair(inputs, archetype, week_cfg, landmarks, catalog, day_entry=day_entry)
    if day_entry.get("session_role") and (mode := _disruption_mode(inputs)).get("phase") != "off":
        from training import disruption  # #5088: his switched-on mode (or its step-back-up week) serves the short session

        return disruption.routines(inputs.target_date, day_entry["session_role"], mode, catalog, int(week_cfg.get("skill_ceiling", 2)))
    if day_entry.get("session_role") in program_structure.SESSION_TEMPLATES:
        # #4064/#4147/#5069 — a program role (the five-day split's) is the program's session
        # (anchors at heavy/moderate/volume, fixed accessories, the deload only on the owner's recorded word — #5070),
        # not a muscle-budget session with a role label on it. Only the module grid carries a
        # `session_role`; the JSON grid's upper/lower days still take the muscle-budget path.
        from training.full_body_session import full_body_routines

        out = full_body_routines(inputs, day_entry, week_cfg, landmarks, catalog, resolved_week, targets, block_workouts=block_workouts)
        return _with_fitness_battery(inputs, day_entry, out, catalog, block_workouts)

    autoreg = _autoreg_multiplier(inputs.recovery_tier, inputs.acwr_flag)
    z2_ok = _portfolio_guard(inputs.z2_minutes_7d, week_cfg.get("z2_floor_minutes", 90))
    rationale: list[str] = [f"week grid source={resolved_week.source} ({resolved_week.detail})"]
    rationale.append(f"archetype={archetype}; autoreg={autoreg:.2f} (recovery={inputs.recovery_tier}, acwr={inputs.acwr_flag})")
    rationale += generator_inputs.rationale_lines(inputs)  # #6461: what each readiness input was read from, or that it was not
    if day_entry.get("session_role"):
        rationale.append(f"session_role={day_entry['session_role']}")
    if day_entry.get("optional"):
        rationale.append(f"OPTIONAL session — {day_entry.get('gate') or 'not required this week'}")
    if not z2_ok:
        rationale.append(f"z2 7d={inputs.z2_minutes_7d:.0f} < floor {week_cfg['z2_floor_minutes']}; portfolio guard active")
    elif inputs.z2_minutes_7d is None:
        rationale.append(Z2_UNKNOWN_NOTE)

    skill_ceiling = week_cfg.get("skill_ceiling", 2)
    notes_mode = week_cfg.get("exercise_notes_mode", "one_best_line")
    rng = _seeded_random(inputs.target_date, "ideal")
    budget_used: dict[str, int] = {}
    exercises: list[ExerciseBlock] = []

    # ADR-068: pre-load exercise history once per generation. Pure data;
    # downstream renderers can quote but cannot invent.
    history_index, weight_index, cardio_index, whoop_index = _load_note_indexes(week_cfg, notes_mode)

    budgets: dict[str, int] = {}
    for muscle in targets:
        budget = _muscle_budget(muscle, landmarks, week_cfg, inputs.volume_7d, autoreg, inputs.add_load_enabled)
        if not z2_ok:
            budget = min(budget, landmarks["muscles"][muscle]["MEV"] // 2)
        budgets[muscle] = max(0, budget)
    trimmed = _trim_budgets_to_ceiling(budgets, int(week_cfg["session_set_ceiling"]))
    if trimmed != budgets:
        rationale.append(
            f"session_set_ceiling {week_cfg['session_set_ceiling']}: budgets trimmed {sum(budgets.values())} -> {sum(trimmed.values())} sets"
        )
    for muscle in targets:
        budget = trimmed[muscle]
        if budget <= 0:
            continue
        picks = _select_movements_for_muscle(
            muscle,
            budget,
            catalog,
            skill_ceiling,
            inputs.history_last_dates,
            rng,
            [b.movement_key for b in exercises],
        )
        muscle_sets = 0
        for movement_key, mdef in picks:
            tag = f"{muscle}_MEV_{landmarks['muscles'][muscle]['MEV']}_remaining_{max(0, landmarks['muscles'][muscle]['MEV'] - inputs.volume_7d.get(muscle, 0))}"
            note = _build_exercise_note(
                movement_key,
                catalog,
                history_index,
                notes_mode,
                weight_index=weight_index,
                cardio_index=cardio_index,
                whoop_index=whoop_index,
            )
            exercises.append(_block_from_pick(movement_key, mdef, tag, note=note))
            muscle_sets += mdef["_sets"]
        budget_used[muscle] = muscle_sets
        rationale.append(f"{muscle}: {muscle_sets} sets ({len(picks)} movements)")

    # #3927 — the subtract-only pass. Runs AFTER selection, over the same history the
    # notes were rendered from, so the load a block carries and the load its cue quotes
    # cannot disagree. Ideal variant only: `floor`/`re_entry` prescribe no load at all,
    # and a floor stamped on a deliberately-easy variant would be the opposite rule.
    load_floors = _enforce_load_floors(
        exercises,
        catalog,
        history_index,
        weight_index,
        target_date=inputs.target_date,
        days_since_last_workout=inputs.days_since_last_workout,
        rationale=rationale,
    )
    # #5049: warm-up sets before the working sets of a qualifying compound — after the floor, so they climb to its load
    from training import warmup_sets

    warmups = warmup_sets.attach_and_note(exercises, catalog.get("movements") or {}, rationale)
    # #5428: the Hevy note is composed LAST, from what the passes decided (effort, one reason, one cue)
    note_record = (
        {}
        if notes_mode == "off"
        else compose_blocks(
            exercises, catalog.get("movements") or {}, load_floors=load_floors, history_index=history_index, target_date=inputs.target_date
        )
    )

    caps = {
        "total_sets": week_cfg["session_set_ceiling"],
        "session_minutes": week_cfg["session_minutes_ceiling"],
        "weekly_volume_per_muscle": week_cfg["weekly_volume_cap_per_muscle"],
    }
    total_sets = sum(warmup_sets.working_set_count(e.sets) for e in exercises)  # #5049: the ceiling counts working sets
    assert total_sets <= caps["total_sets"], f"BUG: total_sets {total_sets} > cap {caps['total_sets']}"
    est_minutes = total_sets * 3 + len(exercises) * 2
    assert est_minutes <= caps["session_minutes"], f"BUG: est_minutes {est_minutes} > cap {caps['session_minutes']}"

    ideal = RoutineSpec(
        routine_id=_new_routine_id(inputs.target_date, archetype, "ideal"),
        target_date=inputs.target_date,
        archetype=archetype,
        variant="ideal",
        title=f"{archetype.title()} — {inputs.target_date}" + (" (optional)" if day_entry.get("optional") else ""),
        notes="\n".join(rationale[:6]),
        version=1,
        created_at=_now_iso(),
        created_by="cron",
        source_action="cron_generated",
        status="draft",
        exercises=exercises,
        budget_used=budget_used,
        inputs_snapshot=_build_inputs_snapshot(inputs, landmarks, catalog) | {"load_floors": load_floors, "warmups": warmups} | note_record,
        rationale=rationale,
        caps=caps,
    )

    # #3700 — any cardio block in the generated routine carries the deterministic cue.
    # Today the selector above never picks one (it budgets by landmark muscle and none of
    # the eleven is cardio), so this is a no-op on a pure lifting day; it is the SAME call
    # the `draft_custom` path needs, wired here so the generator path can never diverge
    # from it.
    attach_cardio_cues(ideal, catalog=catalog, cardio_index=cardio_index, whoop_index=whoop_index, serve_baseline=True)  # #6477

    floor = _make_floor(inputs, archetype, targets, catalog, week_cfg, ideal.routine_id)
    ideal.sibling_routine_id = floor.routine_id
    floor.sibling_routine_id = ideal.routine_id

    result = [ideal, floor]
    if layoff_tiers.offers_re_entry(inputs.days_since_last_workout):  # #6502: the ladder's re-entry rung (#6461: None = unread)
        result.append(_make_re_entry(inputs, archetype, targets, catalog, week_cfg, ideal.routine_id))
    return result


# ── Branch model (#417 / TR-04) ──────────────────────────────────────────────
# The legacy output is a list of separate RoutineSpecs (ideal + floor + optional
# re-entry). emit_branch_model folds that list into ONE primary routine carrying
# first-class `branches`, so the scheduled authoring path pushes a single routine
# whose morning selection is a branch choice rather than three separate routines.
_BRANCH_LABELS = {
    # variant -> (label, recommended, order)
    "ideal": ("as-written", True, 0),
    "floor": ("easier", False, 1),
    "re_entry": ("re-entry", False, 2),
}


def _branch_cue(ir: RoutineSpec) -> str:
    """One-line cue for a branch, taken from the variant's own rationale/notes.

    No invention — the cue quotes the deterministic rationale the generator
    already produced for that variant.
    """
    if ir.rationale:
        return ir.rationale[0]
    if ir.notes:
        return ir.notes.splitlines()[0]
    return ""


def build_branches(routines: list[RoutineSpec]) -> list[RoutineBranch]:
    """Fold generated variant RoutineSpecs into an ordered list of RoutineBranch.

    Each variant becomes one branch carrying its own exercise content; the
    `ideal` variant is the recommended default. Never drops a variant — every
    generated option becomes a visible, choosable branch (self-selection).
    """
    branches: list[RoutineBranch] = []
    for ir in routines:
        label, recommended, order = _BRANCH_LABELS.get(ir.variant, (ir.variant, False, 9))
        branches.append(
            RoutineBranch(
                label=label,
                cue=_branch_cue(ir),
                recommended=recommended,
                order=order,
                rationale=ir.variant,
                exercises=list(ir.exercises),
            )
        )
    return branches


def emit_branch_model(routines: list[RoutineSpec]) -> RoutineSpec | None:
    """Return the primary (ideal) RoutineSpec with its `branches` field populated.

    The scheduled authoring path persists every variant (for the record) but
    pushes only this primary — one routine that carries the full branch menu.
    Returns None when the generator produced nothing. If more than one variant
    exists, the primary's `branches` folds them all in; a lone routine (e.g. a
    non-lifting day) still gets a single as-written branch so the model is
    uniform, but a routine with no siblings and no exercises stays branch-light.
    """
    if not routines:
        return None
    primary = next((r for r in routines if r.variant == "ideal"), routines[0])
    # Only attach branches when there is a genuine choice OR real content to
    # branch — a bare non-lifting placeholder (no exercises, no siblings) keeps
    # backward-compatible behaviour (no branch menu, pushes exactly as before).
    if len(routines) > 1 or primary.exercises:
        primary.branches = build_branches(routines)
    return primary


def _make_floor(
    inputs: GeneratorInputs,
    archetype: str,
    targets: list[str],
    catalog: dict[str, Any],
    week_cfg: dict[str, Any],
    sibling_id: str,
) -> RoutineSpec:
    """≈20-min minimum-effective-dose. One movement per major muscle, machine/DB only."""
    rng = _seeded_random(inputs.target_date, "floor")
    exercises: list[ExerciseBlock] = []
    floor_count = week_cfg.get("floor_session_set_count", 6)
    per_muscle = max(1, floor_count // max(1, len(targets)))
    for muscle in targets[:floor_count]:
        picks = _select_movements_for_muscle(
            muscle,
            per_muscle,
            catalog,
            skill_ceiling=1,
            history_last_dates=inputs.history_last_dates,
            rng=rng,
            chosen_so_far=[b.movement_key for b in exercises],
        )
        for mk, mdef in picks[:1]:  # always one movement per muscle in the floor variant
            tag = f"floor_{muscle}"
            exercises.append(_block_from_pick(mk, mdef, tag))
    return RoutineSpec(
        routine_id=_new_routine_id(inputs.target_date, archetype, "floor"),
        target_date=inputs.target_date,
        archetype=archetype,
        variant="floor",
        title=f"Floor — {inputs.target_date}",
        notes="Minimum effective dose, machine/DB only.",
        version=1,
        created_at=_now_iso(),
        created_by="cron",
        source_action="floor",
        status="draft",
        sibling_routine_id=sibling_id,
        exercises=exercises,
        budget_used={m: 1 for m in targets[:floor_count]},
        inputs_snapshot={"variant": "floor", "target_minutes": week_cfg.get("floor_session_minutes", 20)},
        rationale=["floor session — programmed for the version of Matthew who shows up tired."],
        caps={"total_sets": floor_count + 2, "session_minutes": week_cfg.get("floor_session_minutes", 20) + 5},
    )


def _make_re_entry(
    inputs: GeneratorInputs,
    archetype: str,
    targets: list[str],
    catalog: dict[str, Any],
    week_cfg: dict[str, Any],
    sibling_id: str,
) -> RoutineSpec:
    """Re-entry from the layoff ladder's re-entry rung (`layoff_tiers.offers_re_entry`): half the volume, skill_tier 1 only,
    no make-up volume."""
    rng = _seeded_random(inputs.target_date, "re_entry")
    exercises: list[ExerciseBlock] = []
    for muscle in targets:
        budget = max(1, week_cfg.get("floor_session_set_count", 6) // max(1, len(targets)))
        picks = _select_movements_for_muscle(
            muscle,
            budget,
            catalog,
            skill_ceiling=1,
            history_last_dates=inputs.history_last_dates,
            rng=rng,
            chosen_so_far=[b.movement_key for b in exercises],
        )
        for mk, mdef in picks:
            exercises.append(_block_from_pick(mk, mdef, f"re_entry_{muscle}"))
    return RoutineSpec(
        routine_id=_new_routine_id(inputs.target_date, archetype, "re_entry"),
        target_date=inputs.target_date,
        archetype=archetype,
        variant="re_entry",
        title=f"Re-entry — {inputs.target_date}",
        notes="Re-entry after a break. Deliberately easy. No accumulated guilt-debt.",
        version=1,
        created_at=_now_iso(),
        created_by="cron",
        source_action="re_entry",
        status="draft",
        sibling_routine_id=sibling_id,
        exercises=exercises,
        budget_used={m: 1 for m in targets},
        inputs_snapshot={"variant": "re_entry", "days_since_last_workout": inputs.days_since_last_workout},
        rationale=["re-entry mode — Pause-Mode principle applied to programming."],
        caps={"total_sets": 15, "session_minutes": 40},
    )


def _non_lifting_pair(
    inputs: GeneratorInputs,
    archetype: str,
    week_cfg: dict[str, Any],
    landmarks: dict[str, Any],
    catalog: dict[str, Any],
    day_entry: dict[str, Any] | None = None,
) -> list[RoutineSpec]:
    rationale = [f"non-lifting day: archetype={archetype}"]
    if day_entry and day_entry.get("sequence_unreadable"):
        rationale.append(
            f"session sequence UNREADABLE — {day_entry['sequence_unreadable']}; NO lifting session is drafted: the next session is "
            "unknown, and the nominal weekday is never served in its place (#4110)"
        )
    ideal = RoutineSpec(
        routine_id=_new_routine_id(inputs.target_date, archetype, "ideal"),
        target_date=inputs.target_date,
        archetype=archetype,
        variant="ideal",
        title=f"{archetype.title()} day — {inputs.target_date}",
        notes={
            "rest": "Full rest day.",
            "aerobic": "Zone 2 work — 45-60 min easy.",
            "mobility": "Mobility / movement quality. Hips, T-spine, ankles.",
        }.get(archetype, ""),
        version=1,
        created_at=_now_iso(),
        created_by="cron",
        source_action="cron_generated",
        status="draft",
        exercises=[],
        budget_used={},
        inputs_snapshot=_build_inputs_snapshot(inputs, landmarks, catalog)
        | (
            {"calendar": {"source": "sequence_unreadable", "week": None, "session_role": None}}
            if (day_entry or {}).get("sequence_unreadable")
            else {}
        ),
        rationale=rationale,
        caps={"total_sets": 0, "session_minutes": 60},
    )
    return [ideal]
