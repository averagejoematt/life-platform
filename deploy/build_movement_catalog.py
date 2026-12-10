#!/usr/bin/env python3
"""build_movement_catalog.py — build `config/movement_catalog.json` from the whole Hevy history (#4108).

WHY

The catalog is the routine generator's entire vocabulary, and until #4108 it held the 26
movements hand-written on 2026-05-31 (ADR-066). The owner has logged 538 distinct exercises in
Hevy since 2021-04-12 (136 of them in ≥ 5 workouts); Squat (Barbell) alone appears in 85
workouts and was not catalogued, so every generated plan chose from ~5 % of what he actually
trains. Owner, 2026-09-23: "update the catalog to pull every worked exercise in Hevy ever as a
starting point".

WHAT IT DOES

  1. Reads every per-workout Hevy row (`pk=USER#matthew#SOURCE#hevy`, `sk=DATE#…#WORKOUT#…`),
     BOTH phases (pilot + experiment — no phase filter), skipping the legacy daily aggregates
     (`tombstoned_reason=legacy_daily_aggregate_superseded_by_per_workout`). Read-only query.
  2. Keys each logged exercise by `mcp.strength_helpers.exercise_identity()` through the ONE
     alias table (`config/hevy_template_aliases.json`, resolved by
     `health.adherence_calc._resolve_alias_canonical_tids`) — a confirmed alias id folds into its
     canonical id and is never catalogued twice. Counts sessions (distinct workouts), first, last.
  3. Enriches every id from Hevy's own exercise-template metadata — READ-ONLY GETs through the
     existing client (`training.hevy_write_client.list_templates` walked by
     `training.hevy_template_index.walk_templates`, ~9 pages at the client's 1 req/s throttle;
     `get_template` only for an id the walk did not return). No Hevy write of any kind.
  4. Merges, by provenance (`training/movement_catalog.py` documents all three):
       * hand-curated entries (and any `hevy_history` entry a human has set `reviewed: true`)
         keep ALL their fields and gain `reviewed: true` + the measured `sessions` /
         `first_done` / `last_done`;
       * `coach_added` entries (never-trained exercises added on purpose) keep every written
         field, get each ABSENT field from Hevy metadata, the measured fields, and
         `reviewed: false` unless written;
       * every other logged id becomes a generated `provenance: hevy_history`,
         `reviewed: false` entry, rebuilt from scratch on each run.
     Every entry gets `anchor_family` from `training.movement_catalog.anchor_family`, and the owner's
     logging conventions (#5373 — `distance_unit_convention: steps`, `load_convention: total_carried |
     per_hand` + the dated `load_convention_history`) from `training.logging_conventions.derive_conventions`, written only where the field
     is absent, so a value a human writes on a kept entry wins.

THE DERIVATION RULES (each stated with its reason)

  * `skill_tier` from Hevy's `equipment` — see `EQUIPMENT_SKILL_TIER` — raised for bodyweight-loaded
    titles (pull-up, chin-up, dip, inverted row; the advanced skills at 3), see `BODYWEIGHT_SKILL_TIER_*`. 382 of 538 titles carry no
    equipment word, so the title cannot carry this; Hevy's own field can.
  * `primary_muscle` / `secondary_muscles` from Hevy's muscle groups through
    `training.muscle_volume.HEVY_MUSCLE_GROUP` — the one table (column 1 is the planner key the
    generator matches on, column 0 the `muscle_volume.MUSCLES` label written as `volume_muscle`).
  * `joint_friendly_score` = `UNREVIEWED_JOINT_FRIENDLY_SCORE` for every generated entry.
  * `default_rep_range` by tier (`TIER_REP_RANGE`) for rep-based types only.
  * Generator eligibility is NOT written into the file — it is a rule over these fields, owned
    by `training.movement_catalog.generator_eligible` (reviewed OR a prescribable rep range, and
    always under the skill ceiling — owner ruling C: no frequency gate), so the file and the
    rule cannot disagree.

DETERMINISTIC: no wall clock in the output; entries are ordered curated-first (in their
existing order) then by sessions desc, key asc. The same history + template metadata produce
byte-identical output. `--save-inputs` / `--inputs` capture and replay those inputs offline.

    python3 deploy/build_movement_catalog.py                 # dry-run: summary, writes nothing
    python3 deploy/build_movement_catalog.py --write         # overwrite config/movement_catalog.json
    python3 deploy/build_movement_catalog.py --save-inputs /path/in.json   # snapshot the live reads
    python3 deploy/build_movement_catalog.py --inputs /path/in.json --write # rebuild offline

The runtime reads the S3 twin (`s3://matthew-life-platform/config/movement_catalog.json` — the
file is NOT staged into the Lambda bundle); a merged change reaches S3 through site-deploy's
`config_twin_sync.py --apply` step (`config/**` is in its path filter). This script never
writes S3.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from typing import Any, Iterable

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO_ROOT, "lambdas"), REPO_ROOT]

from training.logging_conventions import derive_conventions  # noqa: E402
from training.movement_catalog import (  # noqa: E402
    PROVENANCE_COACH,
    PROVENANCE_CURATED,
    PROVENANCE_HISTORY,
    REP_BASED_TYPES,
    anchor_family,
)
from training.muscle_volume import HEVY_MUSCLE_GROUP  # noqa: E402
from training.template_muscle_overrides import is_retired_template  # noqa: E402

CATALOG_PATH = os.path.join(REPO_ROOT, "config", "movement_catalog.json")
LIBRARY_PATH = os.path.join(REPO_ROOT, "config", "exercise_library.json")
ALIASES_PATH = os.path.join(REPO_ROOT, "config", "hevy_template_aliases.json")
TABLE_NAME = "life-platform"
HEVY_PK = "USER#matthew#SOURCE#hevy"
LEGACY_TOMBSTONE = "legacy_daily_aggregate_superseded_by_per_workout"
GENERATED_BY = "deploy/build_movement_catalog.py"

#: Hevy `equipment` -> skill tier. The issue's mapping (#4108), and why:
#:   1 — machine, resistance band, bodyweight ("none"): the path of the load is fixed or the load
#:       is the body; the lowest technical demand and the lowest cost of a bad rep.
#:   2 — dumbbell, kettlebell, cable (a Hevy "machine" whose title names a cable — see
#:       `_skill_tier`), plate, suspension, "other": free or semi-free load the lifter must
#:       stabilise; "other" (box jump, farmers walk, bench dip in his history) is unknown kit and
#:       sits in the middle rather than claiming either end.
#:   3 — barbell (and the Smith machine, by title): the highest-skill loaded patterns.
#: An id whose metadata Hevy no longer serves has no equipment → tier 3 (never under-state an
#: unknown's demand); such an entry has no rep range, so it is catalogued but never auto-picked.
EQUIPMENT_SKILL_TIER: dict[str, int] = {
    "machine": 1,
    "resistance_band": 1,
    "none": 1,
    "dumbbell": 2,
    "kettlebell": 2,
    "plate": 2,
    "suspension": 2,
    "other": 2,
    "barbell": 3,
}
UNKNOWN_EQUIPMENT_TIER = 3

#: Movements whose load IS the lifter's body, so Hevy's equipment word ("none", or "machine"/band
#: where Hevy files a pull-up bar or ring under the wrong kit) understates the demand (#5054).
#: Matched on the TITLE, because the equipment field cannot tell a pull-up from a stretch. Two bands:
#:   tier 2 — pull-up, chin-up, dip, inverted row: the whole bodyweight must be pulled/pressed and
#:            stabilised, the same "free or semi-free load" rung as a dumbbell (2), not the
#:            fixed-path rung (1). Tier 3 stays the barbell's: a loaded barbell carries injury cost a
#:            bodyweight pull does not.
#:   tier 3 — muscle-up, pistol squat, Nordic curl, handstand push-up, human flag, one-arm
#:            push/pull-up: gated skills most lifters cannot do for a work set at all, so they must
#:            never be auto-picked under the skill ceiling of 2.
#: An assisted/machine/band-assisted variant (title says "assisted", "machine" or "band") is NOT
#: bodyweight-loaded — the stack takes part of the load — and keeps its equipment tier; so does
#: every other equipment-none title (mobility, stretching, plank, push-up) at tier 1. Known gap: a
#: title with no pull/chin/dip/inverted-row word (e.g. "Plyo Inverted Chins") stays at its equipment
#: tier; the rule is deliberately title-word based, review such a row by hand (`reviewed: true`).
BODYWEIGHT_SKILL_TIER_3 = re.compile(
    r"\bmuscle[\s-]?ups?\b|\bpistol\b|\bnordic\b|\bhandstand\s+push|\bflag\b|\b(?:1|one)[\s-]?arm\s+(?:push|pull|chin)[\s-]?ups?\b", re.I
)
BODYWEIGHT_SKILL_TIER_2 = re.compile(r"\bpull[\s-]?ups?\b|\bchin[\s-]?ups?\b|\bdips?\b|\binverted\s+rows?\b", re.I)
BODYWEIGHT_ASSISTED = re.compile(r"\bassist|\bmachine\b|\bband(?:ed)?\b|\bcable\b", re.I)
BODYWEIGHT_EQUIPMENT = frozenset({"none", "machine", "resistance_band", None})

#: Every generated (unreviewed) entry's joint_friendly_score. 1 = below every curated entry
#: scored 2 or 3, so the muscle selector (which sorts by joint_friendly_score desc) keeps the
#: hand-reviewed pool first until a human reviews the new entry and scores it.
UNREVIEWED_JOINT_FRIENDLY_SCORE = 1

#: Default rep range for a generated rep-based entry, by tier — the curated catalog's own
#: pattern (machines 10–15, dumbbell/cable 8–12, the barbell bench 5–8).
TIER_REP_RANGE: dict[int, dict[str, int]] = {1: {"start": 10, "end": 15}, 2: {"start": 8, "end": 12}, 3: {"start": 5, "end": 8}}
_WORKOUT_SK = re.compile(r"^DATE#(\d{4}-\d{2}-\d{2})#WORKOUT#")

CATALOG_COMMENT = (
    "Internal movement vocabulary. Maps a stable internal key -> Hevy exercise_template_id. Tags every movement with primary "
    "muscle (the config/training_landmarks.json key the generator matches on), secondary muscles, skill_tier "
    "(1=machine/band/mobility; 2=dumbbell/cable/kettlebell; 3=barbell/smith; bodyweight-loaded titles 2-3 by title, see _rules.skill_tier) and joint_friendly_score (3=highest, 0=lowest). "
    "Consumed by routine_generator.py for selection + hevy_template_cache.py for resolution. Entries with `reviewed: true` "
    "are hand-curated and are preserved verbatim by the builder; `provenance: hevy_history` entries are GENERATED from the "
    "owner's whole Hevy history by deploy/build_movement_catalog.py (#4108) — review one by setting `reviewed: true` and "
    "editing its fields, never by hand-adding a generated-shaped entry. Which entries the generator may auto-program is "
    "training/movement_catalog.generator_eligible (reviewed OR a default_rep_range, under the skill ceiling — no frequency "
    "gate). `coach_added` entries are never-trained exercises added on purpose (see training/movement_catalog.py)."
)


#: #6384 — the movements whose `primary_muscle` is the EXERCISE LIBRARY's reviewed target (`config/exercise_library.json`,
#: the library row `selection_engine.key_index` joins, `target.primary` through `LIBRARY_TARGET_TO_PLANNER`), not Hevy's own
#: muscle label. Two layers, applied after every entry is built so a rebuild keeps the correction:
#:   * NAMED (`LIBRARY_TARGET_MUSCLE`): reviewed one by one, the reason beside each; applied to any entry, even where the new
#:     muscle moves it into an anchor family (the leg press joins the squat family on purpose).
#:   * THE SWEEP (`library_muscle_plan`, 2026-11-29): every other entry the builder generates or enriches (an unreviewed
#:     `hevy_history` entry, a `coach_added` one) whose library target maps to a planner muscle unambiguously. Never a guess:
#:     an entry is HELD at Hevy's label — and named in `_provenance.library_muscle.held` for an owner ruling — when its
#:     target has no planner muscle or is in `HELD_TARGETS`, when the new muscle would move it into or out of an anchor
#:     family (`anchor_family` is a programming rule, not a label), or when `HELD_KEYS` names it.
#: The library stays the one source: neither layer restates a muscle.
LIBRARY_TARGET_MUSCLE: dict[str, str] = {
    "cable_pallof_press": "Hevy files it under shoulders; a Pallof press is anti-rotation trunk work (library audit #5861)",
    "pallof_press": "the same movement as cable_pallof_press (library duplicate_of), the same Hevy mislabel",
    "linear_leg_press": "a custom template Hevy files under `other`; a leg press trains the quadriceps (joins the squat family)",
}

#: Library targets the sweep never maps: an entry carrying one is held unless its planner muscle is already `other`.
#:   full_body — the library grades it against no single muscle (`other`), but the owner's farmers-walk ruling (B3, restated
#:               2026-11-29) overrode exactly that mapping on its one live instance, so `full_body -> other` is an owner call.
#:   adductors — no planner muscle carries them (no training_landmarks row; Hevy's own adductors row is `other`).
HELD_TARGETS: dict[str, str] = {
    "full_body": "graded against no single muscle; an owner call since the B3 farmers-walk ruling",
    "adductors": "no planner muscle carries the adductors",
}

#: Catalog keys the sweep holds by name: a design ruling keeps the label. The kettlebell slot's swing is `other` by design
#: (#5774: the slot never moves a weekly muscle count); the 2026-11-29 ruling credits volume to the kettlebell deadlift only.
HELD_KEYS: dict[str, str] = {"kettlebell_swing": "#5774 design: the kettlebell slot's swing never moves a weekly muscle count"}

#: Owner rulings on a movement's muscle credit, in the library's vocabulary (mapped through `LIBRARY_TARGET_TO_PLANNER`). They
#: win over the library. `volume_only` writes a `volume_credit` (`training.movement_catalog.credited_muscle`: the weekly set
#: tallies count it) and counts the entry `other` for `primary_muscle` — so the selection pools, the rotation signature and
#: `anchor_family` never see the credited muscle (#6442: a generated entry arrives on Hevy's label and is relabelled `other`;
#: one already `other`, the curated kettlebell deadlift, is left as written).
#: A ruling's secondaries are recorded (`ruled_secondary_muscles` / `volume_credit.secondary`); no planner tally reads a
#: secondary today, and Hevy's own `secondary_muscles` stay — the exercise library reads those, so a ruling never moves it.

#: The source marker of a sweep correction. `deploy/build_exercise_library.py` reads Hevy's own label back for a sweep or an
#: owner-ruled entry (its `target.audit.from` says what Hevy filed), never the library's answer; the three NAMED entries above
#: were fed back on purpose by the library's 0.4.2 build (#6402) and keep the plain `(#6384)` marker.
SWEEP_SOURCE = "#6384 sweep"
_FARMERS_WALK_RULING: dict[str, Any] = {
    "primary": "traps",
    "secondary": ["forearms", "abs"],
    "ruling": "owner ruling B3 (#5318), restated 2026-11-29 on #6014: the carry replaced the shrug — traps, then grip and core",
}
OWNER_MUSCLE_RULINGS: dict[str, dict[str, Any]] = {
    "farmers_walk": _FARMERS_WALK_RULING,
    "farmers_walk_8d414b80": _FARMERS_WALK_RULING,  # his custom 'Farmers Walk' template: the library's canonical is farmers_walk
    "kettlebell_deadlift": {
        "volume_only": True,
        "primary": "glutes",
        "secondary": ["hamstrings"],
        "ruling": "owner ruling 2026-11-29 on #6014: glutes and hamstrings for volume only, never the hinge anchor",
    },
    # #6442: his barbell sumo deadlifts log under Hevy's Sumo Deadlift (D20D7BBE, filed under glutes). Generated from history,
    # so Hevy's glutes label would put it in the hinge family; volume_only counts it `other` there (see apply_owner_ruling).
    "sumo_deadlift": {
        "volume_only": True,
        "primary": "glutes",
        "secondary": ["hamstrings"],
        "ruling": "owner ruling 2026-11-29 on #6384 (PR #6440's blast radius): glutes and hamstrings for volume, never the "
        "deadlift/RDL anchor — the kettlebell deadlift's treatment",
    },
}

#: The library's target vocabulary -> the catalog's planner key (`config/training_landmarks.json` muscles, plus `other` and
#: `cardio`). Only the UNAMBIGUOUS mappings: a target the planner has no row for is absent (or in `HELD_TARGETS`).
LIBRARY_TARGET_TO_PLANNER: dict[str, str] = {
    **{m: m for m in ("chest", "back", "shoulders", "biceps", "triceps", "quadriceps", "hamstrings", "glutes", "calves", "abs")},
    "forearms": "forearms",
    "front_delts": "shoulders",
    "side_delts": "shoulders",
    "rear_delts": "shoulders",
    "traps": "back",  # HEVY_MUSCLE_GROUP's own traps row credits Back
    "hip_abductors": "glutes",  # the `abductors` row
    "cardio": "cardio",
    "other": "other",
}


#: #6384 (the panel-rubric residual) — the finer muscles a planner key collapses. The planner (`config/training_landmarks.json`)
#: has no traps row: Hevy's own traps row, the library's `traps` target and the B3 farmers-walk ruling all credit `back`. An
#: entry whose muscle came from a traps source keeps that answer as `fine_muscle`, so a reader that splits traps out of
#: `back` (the panel rubric's trap floor, which still classifies shrugs and carries by title until it switches) can read the
#: catalog instead. No planner tally reads it: `primary_muscle` stays the selection and volume key.
FINE_MUSCLES: tuple[str, ...] = ("traps",)


def fine_muscle(key: str, entry: dict[str, Any], library_target: str | None) -> str | None:
    """Pure. The finer muscle behind `entry`'s planner key, from the SAME source its `primary_muscle` came from — an owner
    ruling (a volume-only one credits no primary), else the library target when it is the one the entry carries, else Hevy's
    label when it is — or None when that source names no `FINE_MUSCLES` muscle."""
    primary = entry.get("primary_muscle")
    ruling = OWNER_MUSCLE_RULINGS.get(key)
    if ruling is not None:
        source = None if ruling.get("volume_only") else ruling["primary"]
    elif library_target and LIBRARY_TARGET_TO_PLANNER.get(library_target) == primary:
        source = library_target
    elif entry.get("hevy_primary_muscle_group") and _planner_muscle(entry["hevy_primary_muscle_group"]) == primary:
        source = entry["hevy_primary_muscle_group"]
    else:
        source = None
    return source if source in FINE_MUSCLES else None


def apply_fine_muscles(movements: dict[str, dict[str, Any]], targets: dict[str, str]) -> None:
    """In place: every entry carries `fine_muscle` exactly when `fine_muscle` derives one (a stale value is dropped)."""
    for key, entry in movements.items():
        fine = fine_muscle(key, entry, targets.get(key))
        if fine:
            entry["fine_muscle"] = fine
        else:
            entry.pop("fine_muscle", None)


def load_library_targets(movements: dict[str, Any] | None = None, path: str = LIBRARY_PATH) -> dict[str, str]:
    """{catalog key: the joined library row's target.primary} (by `selection_engine.key_index`, the selection's own join);
    keyed by library key when `movements` is None."""
    with open(path, encoding="utf-8") as f:
        lib = json.load(f)
    rows = lib.get("movements") or {}
    targets = {k: str((v.get("target") or {}).get("primary") or "") for k, v in rows.items()}
    if movements is None:
        return targets
    from training.selection_engine import key_index

    return {ck: targets[lid] for ck, lid in key_index(lib, movements)["to_lib"].items() if targets.get(lid)}


def _volume_label(planner: str) -> str | None:
    """The `muscle_volume.MUSCLES` label HEVY_MUSCLE_GROUP pairs with a planner key (its first row), None when none does."""
    return next((label for label, key in HEVY_MUSCLE_GROUP.values() if key == planner and label), None)


def _relabel(entry: dict[str, Any], planner: str, source: str) -> None:
    """In place: the entry's primary muscle (+ its volume label and anchor family) is `planner`, recorded as from `source`."""
    entry |= {
        "primary_muscle": planner,
        "volume_muscle": _volume_label(planner),
        "secondary_muscles": [m for m in entry.get("secondary_muscles") or [] if m != planner],
        "primary_muscle_source": source,
    }
    entry["anchor_family"] = anchor_family(entry)


def library_muscle_plan(movements: dict[str, dict[str, Any]], targets: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Pure. ({key: library target} the sweep applies, {key: why it is held}) over the entries the builder generates or
    enriches whose library target disagrees with their planner muscle. Named and owner-ruled keys are not the sweep's."""
    apply: dict[str, str] = {}
    held: dict[str, str] = {}
    for key, entry in movements.items():
        target = targets.get(key)
        if not target or key in LIBRARY_TARGET_MUSCLE or key in OWNER_MUSCLE_RULINGS or _kind(entry) == "preserve":
            continue
        planner = LIBRARY_TARGET_TO_PLANNER.get(target)
        if planner == entry.get("primary_muscle") or (planner is None and entry.get("primary_muscle") == "other"):
            continue  # agrees (an unmapped target on an `other` entry already credits no muscle)
        before, after = entry.get("anchor_family"), anchor_family(dict(entry, primary_muscle=planner)) if planner else None
        if target in HELD_TARGETS:
            held[key] = f"library {target}: {HELD_TARGETS[target]}"
        elif planner is None:
            held[key] = f"library {target}: no planner muscle carries it"
        elif key in HELD_KEYS:
            held[key] = f"library {target}: {HELD_KEYS[key]}"
        elif after != before:
            held[key] = f"library {target}: {planner} moves anchor family {before} -> {after} (a programming ruling)"
        else:
            apply[key] = target
    return apply, held


def apply_library_muscles(movements: dict[str, dict[str, Any]], targets: dict[str, str]) -> dict[str, Any]:
    """#6384, in place: each `LIBRARY_TARGET_MUSCLE` entry, then each entry the sweep clears, takes its primary muscle from the
    library's target, and each `OWNER_MUSCLE_RULINGS` entry its ruled credit; every one records its source. Returns
    {applied, held} for `_provenance`. Raises when a named or ruled entry has no mappable muscle — an override that
    silently did nothing would be the defect again."""
    for key in LIBRARY_TARGET_MUSCLE:
        if key not in movements:
            continue
        target = targets.get(key)
        if target not in LIBRARY_TARGET_TO_PLANNER:
            raise SystemExit(f"#6384: {key} has no mappable exercise-library target ({target!r})")
        _relabel(movements[key], LIBRARY_TARGET_TO_PLANNER[target], f"exercise_library.target:{target} (#6384)")
    apply, held = library_muscle_plan(movements, targets)
    for key, target in apply.items():
        _relabel(movements[key], LIBRARY_TARGET_TO_PLANNER[target], f"exercise_library.target:{target} ({SWEEP_SOURCE})")
    for key, ruling in OWNER_MUSCLE_RULINGS.items():
        if key in movements:
            apply_owner_ruling(movements[key], key, ruling)
    swept = sum(1 for e in movements.values() if str(e.get("primary_muscle_source") or "").endswith(f"({SWEEP_SOURCE})"))
    return {"applied": swept, "held": dict(sorted(held.items()))}  # `applied`: every entry carrying the sweep's muscle (stable)


def apply_owner_ruling(entry: dict[str, Any], key: str, ruling: dict[str, Any]) -> None:
    """In place: one `OWNER_MUSCLE_RULINGS` row — the primary credit (or, `volume_only`, a `volume_credit`)."""
    muscles = [ruling["primary"], *ruling.get("secondary", [])]
    if any(m not in LIBRARY_TARGET_TO_PLANNER for m in muscles):
        raise SystemExit(f"#6384: the owner ruling on {key} names an unmapped muscle ({muscles})")
    planner, secondary = LIBRARY_TARGET_TO_PLANNER[ruling["primary"]], [LIBRARY_TARGET_TO_PLANNER[m] for m in ruling.get("secondary", [])]
    if ruling.get("volume_only"):
        if entry.get("primary_muscle") != "other":  # #6442: a Hevy label (a generated entry's) would fill slots and anchor
            hevy_secondary = list(entry.get("secondary_muscles") or [])
            _relabel(entry, "other", f"owner_ruling:volume_only ({ruling['ruling']})")
            entry["secondary_muscles"] = hevy_secondary  # Hevy's, kept: the exercise library reads them
        entry["volume_credit"] = {"primary": planner, "secondary": secondary, "source": ruling["ruling"]}
        return
    hevy_secondary = list(entry.get("secondary_muscles") or [])
    _relabel(entry, planner, f"owner_ruling:{ruling['primary']} ({ruling['ruling']})")
    entry["secondary_muscles"] = hevy_secondary  # Hevy's, kept: the exercise library reads them (never the ruling, below)
    entry["ruled_secondary_muscles"] = [m for m in secondary if m != planner]


# ── inputs ──────────────────────────────────────────────────────────────────────


def load_alias_map(catalog: dict[str, Any]) -> dict[str, str]:
    """alias id -> canonical id (upper), through adherence_calc's own resolver — the ONE alias table."""
    from health.adherence_calc import _resolve_alias_canonical_tids

    with open(ALIASES_PATH, encoding="utf-8") as f:
        aliases = json.load(f).get("aliases", {})
    resolved = _resolve_alias_canonical_tids(catalog, {}, aliases)
    return {str(a).strip().upper(): str(c).strip().upper() for a, c in resolved.items() if a and c}


def fetch_workout_rows() -> list[dict[str, Any]]:
    """Every row under the Hevy partition (read-only Query, paged)."""
    import boto3
    from boto3.dynamodb.conditions import Key

    table = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-west-2")).Table(TABLE_NAME)
    kw: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(HEVY_PK)}
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kw)
        items.extend(resp.get("Items") or [])
        if "LastEvaluatedKey" not in resp:
            return items
        kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def summarize_history(rows: Iterable[dict[str, Any]], alias_map: dict[str, str]) -> dict[str, Any]:
    """Pure. Per-workout rows -> {workouts, first, last, templates: {identity: {sessions, first_done, last_done, names}}}.

    A session is a distinct workout that logged the exercise at least once. Legacy daily
    aggregates and any non-workout sk are skipped; a phase is never filtered.
    """
    from mcp.strength_helpers import exercise_identity

    templates: dict[str, dict[str, Any]] = {}
    dates: list[str] = []
    untagged = 0
    for row in rows:
        m = _WORKOUT_SK.match(str(row.get("sk") or ""))
        if not m or row.get("tombstoned_reason") == LEGACY_TOMBSTONE:
            continue
        day = m.group(1)
        dates.append(day)
        seen: set[str] = set()
        for ex in row.get("exercises") or []:
            ident = exercise_identity(ex.get("template_id"), ex.get("name"), alias_map)
            if ident.startswith("untagged:"):
                untagged += 1
                continue
            rec = templates.setdefault(ident, {"sessions": 0, "first_done": day, "last_done": day, "names": Counter()})
            rec["names"][str(ex.get("name") or "").strip()] += 1
            if ident in seen:
                continue
            seen.add(ident)
            rec["sessions"] += 1
            rec["first_done"] = min(rec["first_done"], day)
            rec["last_done"] = max(rec["last_done"], day)
    return {
        "workouts": len(dates),
        "first": min(dates) if dates else None,
        "last": max(dates) if dates else None,
        "untagged_exercises": untagged,
        "templates": {
            k: {"sessions": v["sessions"], "first_done": v["first_done"], "last_done": v["last_done"], "names": dict(v["names"])}
            for k, v in sorted(templates.items())
        },
    }


def fetch_template_metadata(ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Hevy template metadata keyed by UPPER id — the account's full list, plus a GET per straggler.

    Read-only: `list_templates` / `get_template` are both GETs. An id Hevy no longer serves
    (a deleted custom exercise) is simply absent from the result.
    """
    import urllib.error

    from training import hevy_write_client as hevy
    from training.hevy_template_index import walk_templates

    out = {str(t["id"]).upper(): t for t in walk_templates(hevy.list_templates) if t.get("id")}
    for tid in sorted(set(ids) - set(out)):
        try:
            t = hevy.get_template(tid)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        t = t.get("exercise_template") or t
        if t.get("id"):
            out[str(t["id"]).upper()] = t
    return out


# ── derivation ─────────────────────────────────────────────────────────────────


def _skill_tier(equipment: str | None, title: str) -> tuple[int, str]:
    """(tier, source) from Hevy equipment, refined by the two kits Hevy files under another value."""
    tl = title.lower()
    if re.search(r"\bsmith\b", tl):
        return 3, "title:smith"
    if equipment in BODYWEIGHT_EQUIPMENT and not BODYWEIGHT_ASSISTED.search(tl):
        if BODYWEIGHT_SKILL_TIER_3.search(tl):
            return 3, "title:bodyweight_loaded"
        if BODYWEIGHT_SKILL_TIER_2.search(tl):
            return 2, "title:bodyweight_loaded"
    if equipment == "machine" and re.search(r"\bcable\b", tl):
        return 2, "title:cable"  # Hevy files cable exercises under "machine"; the issue's mapping puts cable at 2
    if equipment in EQUIPMENT_SKILL_TIER:
        return EQUIPMENT_SKILL_TIER[equipment], f"hevy_equipment:{equipment}"
    return UNKNOWN_EQUIPMENT_TIER, "hevy_equipment:unknown"


def _planner_muscle(group: str | None) -> str:
    return HEVY_MUSCLE_GROUP.get(str(group or "other"), (None, "other"))[1]


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "exercise"


def enrichment(tid: str, meta: dict[str, Any] | None, fallback_title: str) -> dict[str, Any]:
    """Pure. The fields Hevy's template metadata determines for one id (history AND coach_added entries)."""
    title = str((meta or {}).get("title") or fallback_title).strip()
    entry: dict[str, Any] = {"title": title, "hevy_template_id_hint": str((meta or {}).get("id") or tid)}
    if meta is None:
        tier, source = UNKNOWN_EQUIPMENT_TIER, "hevy_metadata:unavailable"
        entry |= {"primary_muscle": "other", "secondary_muscles": [], "volume_muscle": None, "hevy_metadata": "unavailable"}
    else:
        tier, source = _skill_tier(meta.get("equipment"), title)
        group = meta.get("primary_muscle_group")
        primary = _planner_muscle(group)
        secondary: list[str] = []
        for g in meta.get("secondary_muscle_groups") or []:
            s = _planner_muscle(g)
            if s not in ("other", "cardio", primary) and s not in secondary:
                secondary.append(s)
        entry |= {
            "primary_muscle": primary,
            "secondary_muscles": secondary,
            "volume_muscle": HEVY_MUSCLE_GROUP.get(str(group or "other"), (None, "other"))[0],
            "hevy_primary_muscle_group": group,
            "hevy_type": meta.get("type"),
            "is_custom": bool(meta.get("is_custom")),
        }
    entry["skill_tier"] = tier
    entry["skill_tier_source"] = source
    entry["joint_friendly_score"] = UNREVIEWED_JOINT_FRIENDLY_SCORE
    if entry.get("hevy_type") in REP_BASED_TYPES:
        entry["default_rep_range"] = dict(TIER_REP_RANGE[tier])
    equipment = (meta or {}).get("equipment")
    if source == "title:cable":
        equipment = "cable"
    elif source == "title:smith":
        equipment = "smith"
    entry["equipment"] = equipment
    return entry


def _measured(h: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "sessions": int(h["sessions"]) if h else 0,
        "first_done": h["first_done"] if h else None,
        "last_done": h["last_done"] if h else None,
    }


def generated_entry(tid: str, hist: dict[str, Any], meta: dict[str, Any] | None) -> dict[str, Any]:
    """Pure. One history identity + its Hevy template metadata -> a generated catalog entry."""
    names = hist.get("names") or {}
    fallback_title = sorted(names.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if names else tid
    entry = enrichment(tid, meta, fallback_title)
    entry |= {"provenance": PROVENANCE_HISTORY, "reviewed": False} | _measured(hist)
    entry["anchor_family"] = anchor_family(entry)
    return entry


def _kind(entry: dict[str, Any]) -> str:
    """How the builder treats an existing entry: regenerated, enriched-if-absent, or preserved."""
    prov = entry.get("provenance")
    if prov == PROVENANCE_HISTORY and not entry.get("reviewed"):
        return "regenerate"
    if prov == PROVENANCE_COACH:
        return "coach"
    return "preserve"


def with_coach_additions(current: dict[str, Any], additions: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The current catalog with every `deploy/movement_catalog_additions.py` stub (#5861 L6) merged as a `coach_added` entry
    when its key is absent — a key already in the file (written, curated or generated) is never touched. Pure."""
    if additions is None:
        from movement_catalog_additions import stubs

        additions = stubs()
    movements = dict(current.get("movements") or {})
    for key, stub in additions.items():
        movements.setdefault(key, dict(stub))
    return {**current, "movements": movements}


def build_catalog(
    current: dict[str, Any], history: dict[str, Any], metadata: dict[str, dict[str, Any]], library_targets: dict[str, str] | None = None
) -> dict[str, Any]:
    """Pure + deterministic. The current catalog + history summary + template metadata -> the new catalog. `library_targets`
    (#6384, `load_library_targets(movements)` when None) supplies the library target the muscle layer reads."""
    title_to_tid: dict[str, str] = {}
    for tid, m in sorted(metadata.items()):
        t = str(m.get("title") or "").strip().lower()
        if t and not is_retired_template(tid):
            title_to_tid.setdefault(t, tid)
    hist = history["templates"]

    kept: dict[str, dict[str, Any]] = {}
    claimed: dict[str, str] = {}  # template id -> kept key
    coach_added = 0
    for key, entry in (current.get("movements") or {}).items():
        kind = _kind(entry)
        if kind == "regenerate":
            continue
        tid = str(entry.get("hevy_template_id_hint") or "").upper() or title_to_tid.get(str(entry.get("title") or "").strip().lower(), "")
        out = dict(entry)
        if kind == "coach":
            coach_added += 1
            meta = metadata.get(tid) if tid else None
            if meta is not None:
                for field, value in enrichment(tid, meta, str(entry.get("title") or tid)).items():
                    out.setdefault(field, value)
            out.setdefault("reviewed", False)
        else:
            out.setdefault("provenance", PROVENANCE_CURATED)
            out["reviewed"] = True
        out |= _measured(hist.get(tid) if tid else None)
        out["anchor_family"] = anchor_family(out)
        kept[key] = out
        if tid:
            claimed.setdefault(tid, key)

    retired: list[str] = []
    unavailable: list[str] = []
    generated: dict[str, dict[str, Any]] = {}
    prior_notes = {
        str(v.get("hevy_template_id_hint") or "").upper(): v["notes"]
        for v in (current.get("movements") or {}).values()
        if v.get("notes") and _kind(v) == "regenerate"
    }
    for tid in sorted(hist):
        if tid in claimed:
            continue
        if is_retired_template(tid):
            retired.append(tid)
            continue
        meta = metadata.get(tid)
        if meta is None:
            unavailable.append(tid)
        entry = generated_entry(tid, hist[tid], meta)
        if tid.upper() in prior_notes:  # hand-written provenance (#4169/#4176) survives regeneration
            entry.setdefault("notes", prior_notes[tid.upper()])
        key = _slug(entry["title"])
        if key in kept or key in generated:
            key = f"{key}_{_slug(tid)[:8]}"
        generated[key] = entry

    ordered = dict(sorted(generated.items(), key=lambda kv: (-kv[1]["sessions"], kv[0])))
    movements = kept | ordered
    targets = load_library_targets(movements) if library_targets is None else library_targets
    library_muscle = apply_library_muscles(movements, targets)
    for entry in movements.values():  # #5373: the owner's logging conventions — absent fields only, so a written value wins
        for field, value in derive_conventions(entry).items():
            entry.setdefault(field, value)
    apply_fine_muscles(movements, targets)  # #6384: after every muscle source has spoken
    tiers = Counter(int(v.get("skill_tier", 0)) for v in movements.values())
    families = Counter(v["anchor_family"] for v in movements.values() if v.get("anchor_family"))
    return {
        "_comment": CATALOG_COMMENT,
        "_version": 2,
        "_id_format": "8-char uppercase hex for a Hevy standard template; a custom template's id is a UUID. The hint is the id "
        "Hevy serves (GET /v1/exercise_templates).",
        "_provenance": {
            "generated_by": GENERATED_BY,
            "source": f"DynamoDB {TABLE_NAME} pk={HEVY_PK} per-workout rows, every phase (read-only query) + Hevy "
            "GET /v1/exercise_templates (read-only)",
            "history_first": history.get("first"),
            "history_through": history.get("last"),
            "workouts": history.get("workouts"),
            "distinct_templates": len(hist),
            "entries": len(movements),
            "reviewed": sum(1 for v in movements.values() if v.get("reviewed")),
            "coach_added": coach_added,
            "generated": len(ordered),
            "entries_by_skill_tier": {str(t): n for t, n in sorted(tiers.items())},
            "entries_by_anchor_family": dict(sorted(families.items())),
            "excluded_retired_template_ids": retired,
            "metadata_unavailable_template_ids": unavailable,
            "library_muscle": library_muscle,  # #6384: the sweep's applied count + every held entry and why
        },
        "_rules": {
            "skill_tier": "Hevy equipment: machine/resistance_band/none -> 1; dumbbell/kettlebell/plate/suspension/other and "
            "cable (by title) -> 2; barbell and smith (by title) -> 3; metadata unavailable -> 3. See "
            "deploy/build_movement_catalog.py EQUIPMENT_SKILL_TIER. Bodyweight-loaded titles (pull/chin-up, dip, inverted row -> 2; "
            "muscle-up, pistol, Nordic, handstand push-up, flag, one-arm push/pull -> 3; never an assisted/machine/band title) are "
            "raised above their equipment tier by title (#5054, BODYWEIGHT_SKILL_TIER_*).",
            "joint_friendly_score_unreviewed": UNREVIEWED_JOINT_FRIENDLY_SCORE,
            "primary_muscle": "Hevy primary_muscle_group through training/muscle_volume.HEVY_MUSCLE_GROUP (column 1); "
            "volume_muscle is column 0 (muscle_volume.MUSCLES). Exception (#6384): the exercise library's reviewed target "
            "wins — each LIBRARY_TARGET_MUSCLE entry, and every generated/coach_added entry whose target maps unambiguously and "
            "moves no anchor family (else held, _provenance.library_muscle.held) — and an OWNER_MUSCLE_RULINGS row wins over both "
            "(a volume_only ruling writes volume_credit, read by training/movement_catalog.credited_muscle). primary_muscle_source "
            "names the source.",
            "fine_muscle": "#6384: the finer muscle a planner key collapses (traps -> back), from the same source as "
            "primary_muscle (owner ruling, else the library target it carries, else Hevy's label); absent otherwise. For a "
            "reader that splits traps out of back (training/panel_rubric's trap floor); no planner tally reads it. See "
            "build_movement_catalog.fine_muscle.",
            "generator_eligibility": "training/movement_catalog.generator_eligible: skill_tier <= ceiling AND (reviewed OR a "
            "default_rep_range) AND not plyometric, bar the charter's lower-leg prep carve-out while the prep is on (#5090). "
            "No frequency gate (owner ruling C, #4108).",
            "anchor_family": "training/movement_catalog.anchor_family: program_structure.classify_movement(title) AND primary "
            "muscle in the anchor's primary_muscles AND loaded (Hevy weight_reps; any rep-based type for vertical_pull).",
            "coach_added": "A never-trained exercise may be added as {title, hevy_template_id_hint, provenance: coach_added}; "
            "the builder fills absent fields from Hevy metadata and keeps every written field. See "
            "training/movement_catalog.py.",
            "logging_conventions": "training/logging_conventions.derive_conventions (#5373, the owner's rules): "
            "distance_unit_convention=steps on every Hevy short_distance_weight entry (he counts steps and types the count in "
            "the yards field; no gym markings); load_convention (the CURRENT one) = per_hand on a bilateral dumbbell exercise AND on a "
            "two-implement carry (farmers walk; the owner's one-hand rule from 2026-10-27), total_carried on a one-object carry "
            "(sandbag, suitcase); load_convention_history = [{until: 2026-10-26, convention: total_carried}] on a two-implement "
            "carry (a session on or before `until` reads the total it was logged as); absent = as logged. Written only where "
            "absent, so a hand-written value wins.",
        },
        "movements": movements,
    }


# ── cli ────────────────────────────────────────────────────────────────────────


def _summary(new: dict[str, Any]) -> str:
    from training.movement_catalog import generator_eligible

    mv = new["movements"]
    lines = [json.dumps(new["_provenance"], indent=2)]
    for ceiling in (1, 2, 3):
        lines.append(f"eligible at skill_ceiling {ceiling}: {sum(1 for v in mv.values() if generator_eligible(v, ceiling))}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help=f"overwrite {os.path.relpath(CATALOG_PATH, REPO_ROOT)} (default: dry-run)")
    ap.add_argument("--inputs", help="replay a --save-inputs snapshot instead of reading DynamoDB + Hevy")
    ap.add_argument("--save-inputs", help="write the history summary + template metadata read live to this path")
    args = ap.parse_args(argv)

    with open(CATALOG_PATH, encoding="utf-8") as f:
        current = with_coach_additions(json.load(f))  # #5861 L6: the coach_added library movements

    if args.inputs:
        with open(args.inputs, encoding="utf-8") as f:
            snap = json.load(f)
        history, metadata = snap["history"], snap["metadata"]
    else:
        history = summarize_history(fetch_workout_rows(), load_alias_map(current))
        coach_ids = [
            str(v.get("hevy_template_id_hint")).upper()
            for v in (current.get("movements") or {}).values()
            if v.get("hevy_template_id_hint") and v.get("provenance") == PROVENANCE_COACH
        ]
        metadata = fetch_template_metadata(list(history["templates"]) + coach_ids)
    if args.save_inputs:
        with open(args.save_inputs, "w", encoding="utf-8") as f:
            json.dump({"history": history, "metadata": metadata}, f, indent=2, sort_keys=True)
            f.write("\n")

    new = build_catalog(current, history, metadata)
    print(_summary(new))
    if not args.write:
        print("\ndry-run — nothing written (pass --write)")
        return 0
    with open(CATALOG_PATH, "w", encoding="utf-8") as f:
        json.dump(new, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"\nwrote {os.path.relpath(CATALOG_PATH, REPO_ROOT)} ({len(new['movements'])} movements)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
