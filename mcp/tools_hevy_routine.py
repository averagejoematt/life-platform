"""
tools_hevy_routine.py — `manage_hevy_routine` fat MCP tool (ADR-066, ADR-069).

One tool, eleven actions:

  draft         — generate IR via the deterministic programmer (no Hevy write)
  draft_custom  — author an IR from an explicit exercise/set/weight list (ADR-069)
  dry_run       — compile a draft IR into the Hevy wire body for preview
  commit        — push a draft IR to Hevy via the compiler (write tool)
  list          — list ROUTINE# items in a date range
  get           — return one IR by routine_id
  archive       — RENAME only (Hevy has no DELETE, and folder_id is create-only)
  floor         — generate floor variant explicitly
  re_entry      — force re-entry mode regardless of last-workout date
  adherence     — programmed-vs-performed report for a routine_id
  stall_check   — prescribed-vs-performed stall verdict for ONE movement (#3928; `step_due`, #5057)

`draft` is the opinionated, deterministic volume-landmark programmer — it
builds its own routine from your state and never takes an exercise list.
`draft_custom` (ADR-069) is the escape hatch: it accepts a fully specified
session (movements, sets, loads) and persists it as a normal draft IR, so the
dry_run → commit chain pushes it to Hevy unchanged. Loads in draft_custom are
user-supplied; the platform does NOT compute them (ADR-068's "LLM never
computes" applies only to the deterministic path).

Commit-gate principle: `commit` and `archive` require an explicit
routine_id. No write on inferred intent.

Reminder: the public site / chronicle must never describe this feature
as "autoregulated" while the readiness signal is unvalidated (per Lena's
dissent in REVIEW §4). Correct phrasing: "deterministic volume-landmark
programming with red-day deload guard."
"""

from __future__ import annotations

import logging
import time
import urllib.error
from datetime import datetime, timedelta
from typing import Any

from common.pacific_time import pacific_today  # #2798: target_date is a Pacific-day WRITE KEY
from training import commit_binding, superset_stations, week_commitments  # #4066 binding; #6457 gym stations; #5774
from training.warmup_sets import working_set_count  # #5049: the set ceilings count working sets

from mcp import hevy_stretching, tool_deadlines  # #6464: the commit's write is checked against the call's deadline BEFORE it starts
from mcp.draft_custom_session import custom_args_refusal, finish_custom_draft, lift_note_warnings  # #5005 #5049 #5057 #5055 #5428
from mcp.hevy_prescription_gate import prescription_gate, refusal as _gate_refusal, summary as _gate_summary

# #3670: everything the commit result must report honestly lives in its own module
# (the module-size ratchet's own instruction: extract, don't raise the cap).
# Re-exported under the historical private names so call sites and tests are unchanged.
from mcp.hevy_routine_commit_report import (
    UPDATE_FOLDER_NOTE as _UPDATE_FOLDER_NOTE,
    discarded_commit_title_warnings as _discarded_commit_title_warnings,
    ensure_folder as _ensure_folder,
    folder_title_for as _folder_title_for,
)

# #3971: the subtract-only rule as a GATE on this path rather than a discipline. Its own
# module for the same reason — this file sits at the ratchet's ceiling.
from mcp.plan_cardio_pick import attach_custom_cardio_notes, replaced_note_warnings  # #3700/#5048: the chat path's cardio note pass
from mcp.utils import mcp_error

logger = logging.getLogger("tools_hevy_routine")

_VALID_ACTIONS = {
    "draft",
    "draft_custom",
    "dry_run",
    "commit",
    "list",
    "get",
    "archive",
    "floor",
    "re_entry",
    "adherence",
    "stall_check",
}

# `stall_check`'s own arguments in the manage_hevy_routine schema (mcp/registry.py)
STALL_CHECK_INPUT = {
    "movement_key": {"type": "string", "description": "stall_check: the movement to assess (e.g. 'lat_pulldown')."},
    "template_id": {"type": "string", "description": "stall_check: exact Hevy template id, when movement_key misses."},
    "sessions": {"type": "integer", "default": 6, "description": "stall_check: recent sessions to read (3-20)."},
}

_LB_TO_KG = 0.45359237


def _make_resolver():
    """movement_key -> Hevy template_id resolver with a reconcile-by-title fallback.

    The catalog ships a `hevy_template_id_hint` for most movements; when one is
    missing (e.g. a movement added for draft_custom), fall back to searching the
    live Hevy template list by title (`reconcile_custom`). This keeps the
    compiler I/O-free and means a new movement only needs its exact Hevy title in
    the catalog — never a hand-transcribed template id, which could silently
    mis-map. A title miss raises MovementUnmappable loudly rather than pushing the
    wrong exercise.
    """
    from training import hevy_write_client as wc
    from training.hevy_template_cache import MovementUnmappable, reconcile_custom, resolve_movement

    def _resolve(movement_key: str) -> str:
        # ADR-069 (template index): keys of the form "tmpl:<id>" are already
        # resolved (draft_custom matched a title against the full Hevy index or
        # a live lookup). Short-circuit straight to the id — no catalog needed.
        if movement_key.startswith("tmpl:"):
            return movement_key[len("tmpl:") :]
        try:
            return resolve_movement(movement_key)
        except MovementUnmappable:
            return reconcile_custom(movement_key, wc.list_templates)

    from training.live_balance import template_resolver  # #5861 FIX3: the KB template setting (approved library only)

    return template_resolver(_resolve)


def _generator_inputs(args: dict[str, Any]):
    """Every draft path (chat, floor, re-entry, the nightly pre-draft and its shadow) builds its inputs through THE shared
    reader (`training.generator_inputs`, #6461): the real Whoop morning, sleep, ACWR, 7-day volume, days since the last
    workout, red-band mornings and stop line — each labelled — over `mcp.core.query_source_range`. A value the caller passes
    explicitly wins and is recorded as passed. #4410: the aerobic minutes from `mcp.shared_quantities.z2_minutes_7d`."""
    from training import generator_inputs

    from mcp.core import query_source_range
    from mcp.shared_quantities import z2_minutes_7d

    target_date = args.get("target_date") or pacific_today()
    overrides = {
        k: args[k] for k in ("recovery_tier", "acwr_flag", "volume_7d", "days_since_last_workout") if args.get(k) not in (None, "", {})
    }
    return generator_inputs.build(
        target_date,
        generator_inputs.gather(target_date, query_source_range),
        z2_minutes_7d=z2_minutes_7d(target_date),
        add_load_enabled=False,  # never permitted from chat; SSM-gated only
        overrides=overrides,
        deload_records=args.get("deload_records"),  # #5070: injected when the caller read the store; None = read once, fail-soft
        disruption_records=args.get("disruption_records"),  # #5088: the same contract for his disruption-mode records
    )


# ──────────────────────────────────────────────────────────────────────────────
# Stage 2: recovery-adaptive authoring I/O (pure logic in mcp/recovery_authoring.py)
# ──────────────────────────────────────────────────────────────────────────────
def _authoring_freshness_gate(target_date: str) -> dict[str, Any]:
    """Gather volume-completeness + recovery freshness and decide if authoring may proceed.

    Structural enforcement (brief §6 / E3): the tool — not Claude's discipline — refuses
    to author when an input lags the latest ingested session. Reuses the Stage-1
    get_muscle_volume `completeness` signal and the Whoop recovery high-water mark.
    """
    from mcp.authoring_input_age import add_input_age
    from mcp.recovery_authoring import assess_authoring_freshness

    vol_completeness = None
    data_current_through = None
    try:
        from mcp.tools_strength import tool_get_muscle_volume

        start = (datetime.strptime(target_date, "%Y-%m-%d").date() - timedelta(days=30)).isoformat()
        mv = tool_get_muscle_volume({"start_date": start, "end_date": target_date})
        vol_completeness = mv.get("completeness")
        if vol_completeness:
            data_current_through = vol_completeness.get("data_current_through")
    except Exception as e:  # noqa: BLE001
        logger.warning("freshness gate: muscle-volume read failed: %s", e)

    latest_recovery = None
    try:
        from boto3.dynamodb.conditions import Key as _K

        from mcp.config import table

        r = table.query(
            KeyConditionExpression=_K("pk").eq("USER#matthew#SOURCE#whoop") & _K("sk").begins_with("DATE#"),
            Limit=1,
            ScanIndexForward=False,
            ProjectionExpression="sk",
        )
        items = r.get("Items", [])
        if items:
            latest_recovery = items[0]["sk"].split("DATE#", 1)[1][:10]
    except Exception as e:  # noqa: BLE001
        logger.warning("freshness gate: recovery read failed: %s", e)

    gate = assess_authoring_freshness(vol_completeness, latest_recovery, target_date)
    gate = add_input_age(gate, latest_recovery, target_date)  # #5085: a stale Whoop/Hevy refuses by name (registry stale_hours)
    gate["data_current_through"] = data_current_through
    return gate


def _gather_training_context(target_date: str) -> dict[str, Any]:
    """Loaded-lifting streak / deficit / tissue context → ceiling+floor modulation (brief §4).

    #4411: the streak is the LOADED-lifting streak (`plan_draft_evidence._training_streaks`, the
    critics' own read) — never a count of days with any Hevy row. A failed read is None (unknown)."""
    from mcp.plan_draft_evidence import _training_streaks
    from mcp.recovery_authoring import derive_training_context

    loaded_streak = None
    try:
        loaded_streak = _training_streaks(target_date).get("loaded_lifting_streak")
    except Exception as e:  # noqa: BLE001
        logger.warning("training context: loaded-lifting streak read failed: %s", e)

    deficit_state = "moderate"
    try:
        from mcp.tools_nutrition import tool_get_deficit_sustainability

        ds = tool_get_deficit_sustainability({"critics_model": False})
        label = ((ds or {}).get("deficit") or {}).get("deficit_label")
        deficit_state = {"aggressive": "deep", "moderate": "moderate", "mild": "maintenance", "maintenance": "maintenance"}.get(
            label, "moderate"
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("training context: deficit read failed: %s", e)

    return derive_training_context(loaded_streak, deficit_state, target_date)


def _apply_recovery_adaptation(
    ir: Any, ctx: dict[str, Any], inputs_current_through: str | None, constraint: dict | None = None, green_withheld: str | None = None
) -> dict[str, Any]:
    """Write the session block into exercise 1's note and stash the structured top-set branches.

    #5428: the note carries the three-line session block (`training.session_block`, HEVY_NOTE_STANDARD
    §3.1) at the head of exercise 1 (#3938: Hevy has no routine-level notes field). The GREEN/YELLOW/RED
    branches are STORED in `inputs_snapshot["recovery_branches"]` (adherence and the dry-run read them),
    never written into a note.
    """
    # #5000: an active standing constraint (`constraint`) replaced the band block with the ECG + feel
    # gate (`mcp.draft_standing_constraint.apply_gate`); `green_withheld` (a tripped `protein_floor_missed`)
    # omits the 🟢 branch on either path.
    # #5428 (owner rulings 2026-10-27): from the gate's retirement day the wire carries ONE thing here — the
    # three-line session block at the head of exercise 1 (`training.session_block`). The branches, the streak,
    # `inputs_current_through` and the 🟢 withheld state stay STORED (`inputs_snapshot`) and in the dry-run,
    # never in a note. A gated draft dated before the gate's retirement keeps its pre-#5428 output byte-identical.
    from training import session_block, standing_constraints

    from mcp.recovery_authoring import RPE_BASE_YELLOW, build_top_set_branches

    if not getattr(ir, "exercises", None):
        return {}

    day = str(getattr(ir, "target_date", "") or "")[:10] or None
    if constraint and standing_constraints.daily_gate_active(constraint, day):
        from mcp.draft_standing_constraint import apply_gate

        structured = apply_gate(ir, ctx, inputs_current_through, constraint, green_withheld)
    else:
        session_block.place_on_first(ir)
        structured = {"session": ctx, "exercises": {}, "session_block": session_block.block_of(ir)}
        if green_withheld:
            structured["green_withheld"] = green_withheld
        for ex in [ex for ex in ir.exercises if getattr(ex, "skill_tier", 1) >= 2][:2]:
            structured["exercises"][ex.movement_key] = build_top_set_branches(RPE_BASE_YELLOW, ctx, green_withheld)

    ir.inputs_snapshot = {
        **(getattr(ir, "inputs_snapshot", None) or {}),
        "recovery_branches": structured,
        "inputs_current_through": inputs_current_through,
        "adaptive": True,
    }
    return structured


def _action_draft(args: dict[str, Any]) -> dict[str, Any]:
    from training.routine_generator import generate_routines
    from training.routine_repo import draft_versioned  # #3115: re-draft = next VERSION, never a 2nd routine

    target_date = args.get("target_date") or pacific_today()

    # Freshness/completeness gate (brief §6/E3) — refuse to author on stale inputs.
    gate = _authoring_freshness_gate(target_date)
    if not gate.get("ok") and not args.get("override_freshness_gate"):
        return {
            "status": "blocked_stale_inputs",
            "target_date": target_date,
            "gaps": gate.get("gaps", []),
            "note": (
                "Authoring refused: an input lags the latest ingested session — refresh ingestion and retry, "
                "or pass override_freshness_gate=true to author anyway (NOT recommended for a session you'll train on)."
            ),
        }

    inputs = _generator_inputs(args)
    routines = generate_routines(inputs)
    ideal = next((r for r in routines if r.variant == "ideal"), None)
    floor = next((r for r in routines if r.variant == "floor"), None)
    # #5088: under his disruption mode the served session is the short one; it carries its own notes, so the
    # recovery branches and the appended cardio block (a full-session adaptation) are not run over it
    short = next((r for r in routines if r.variant == "disruption"), None)

    # Tier-agnostic adaptation: the ideal routine becomes the self-adapting carrier.
    ctx = _gather_training_context(target_date)
    inputs_current_through = gate.get("data_current_through")
    # #5000: the standing constraint, the 🟢 tripwire and the cardio block — each read fail-soft and named
    from mcp.draft_standing_constraint import gate_draft

    gated = gate_draft(ideal, inputs.target_date, lambda c, w: _apply_recovery_adaptation(ideal, ctx, inputs_current_through, c, w))
    adaptation = gated.pop("adaptation")
    for ir in routines:
        draft_versioned(ir)
    return {
        "status": "drafted",
        "target_date": inputs.target_date,
        "ideal_routine_id": getattr(ideal or short, "routine_id", None),
        "disruption": (short.inputs_snapshot or {}).get("disruption") if short else None,
        "floor_routine_id": getattr(floor, "routine_id", None),
        "variants_persisted": [r.variant for r in routines],
        "rationale": getattr(ideal or short, "rationale", None) or [],
        "freshness_gate": {"ok": gate.get("ok"), "gaps": gate.get("gaps", []), "inputs_current_through": inputs_current_through},
        "recovery_adaptation": {
            "applied": bool(adaptation),
            "loaded_lifting_streak": ctx.get("loaded_lifting_streak"),
            "deficit_state": ctx.get("deficit_state"),
            "green_ceiling_quality": ctx.get("green_ceiling_quality"),
            "branched_lifts": list(adaptation.get("exercises", {}).keys()),
        },
        **gated,
        "note": "Use action=dry_run before action=commit. Commit requires explicit routine_id.",
    }


def _catalog_movements() -> dict[str, Any]:
    from training.routine_generator import _load_json

    return (_load_json("movement_catalog.json") or {}).get("movements", {})


# #3763: title resolution lives in `mcp/hevy_resolution.py` (a cohesive seam, extracted
# under the #1665 size ratchet). Re-exported here because every existing caller and test
# reaches these through this module — the names are the module's public surface.
from mcp.hevy_resolution import (  # noqa: E402
    _index_fuzzy,
    _index_fuzzy_titles,
    _live_template_id_by_title,
    _LiveWalk,
    _normalize_title,
    _template_index,
    ambiguity_note,
    note_ambiguous,
    note_resolution,
    resolved_titles,
)


def _loose_hit(nlow: str, entry: dict[str, Any]) -> bool:
    title = (entry.get("title") or "").strip().lower()
    return bool(title) and (nlow in title or title in nlow)


def _resolve_movement_key(ex: dict[str, Any], catalog: dict[str, Any], walk: "_LiveWalk | None" = None) -> str | None:
    """Map a caller-supplied exercise onto a resolvable movement key.

    Resolution order — every FREE step before the paid one (#3763). Until this fix the
    live Hevy walk sat at step 4, ahead of the in-memory curated match that would have
    answered instantly, so a single imprecise title cost ~9s and three of them reached the
    30s soft timeout. The measured shape: 20 exact titles resolved in 0.01s, 3 non-exact
    titles took 27.5s. Exercise COUNT never mattered — which is the whole origin of the
    "draft_custom times out above ~7 exercises" folklore (#3771).

      1. explicit `movement_key` that is a curated catalog key (keeps generator
         metadata + ADR-067/068 semantics)
      2. exact title match against the curated catalog
      3. exact normalized-title match against the full Hevy index -> "tmpl:<id>"
      4. unambiguous token-subset match against the index -> "tmpl:<id>"
      5. loose contains match within the small curated catalog only — ONE reviewed entry, and
         never after step 4 found the title ambiguous (#6375)
      6. the live Hevy list (self-heal for templates newer than the index) -> "tmpl:<id>",
         walked at most ONCE per draft and shared across every unresolved title

    Returns None when nothing maps — caller surfaces a loud, listy error. #6375: a step-4/5
    resolution is not exact, so it is recorded on `walk` (`note_resolution`) and `draft_custom`
    echoes it; an ambiguous title is recorded with its candidates (`note_ambiguous`).
    """
    mk = (ex.get("movement_key") or "").strip()
    if mk and mk in catalog:
        return mk
    name = (ex.get("title") or ex.get("name") or mk or "").strip()
    if not name:
        return None
    nlow = name.lower()

    # 2. curated catalog, exact title — #4108: reviewed entries only; a Hevy-history entry's
    #    title is an index title, and step 3 resolves it to the same template id
    for k, v in catalog.items():
        if v.get("reviewed", True) and (v.get("title") or "").strip().lower() == nlow:
            return k

    # 3. full Hevy index, exact normalized title
    norm = _normalize_title(name)
    hit = _template_index().get(norm)
    if hit and hit.get("id"):
        return "tmpl:" + str(hit["id"])

    # 4. index, unambiguous token-subset ("Leg Curl (Machine)" -> "Seated Leg Curl (Machine)")
    fuzzy_id = _index_fuzzy(name)
    candidates = _index_fuzzy_titles(name)
    if fuzzy_id:
        note_resolution(walk, name, candidates[0] if len(candidates) == 1 else "")
        return "tmpl:" + fuzzy_id

    # 5. loose contains within the curated catalog only (small + trusted). #4108: the catalog also
    #    carries every Hevy-history exercise (`reviewed: false`); a substring match over ~540
    #    titles is a guess, so this step still reads ONLY the reviewed entries. #6375: it used to
    #    run after step 4 REFUSED the title as ambiguous and pick the first contains-hit anyway
    #    ("Deadlift" -> Sumo Deadlift); now an ambiguous title, or two catalog hits, refuses.
    hits = [k for k, v in catalog.items() if v.get("reviewed", True) and _loose_hit(nlow, v)]
    if len(candidates) < 2 and len(hits) == 1:
        note_resolution(walk, name, str(catalog[hits[0]].get("title") or ""))
        return hits[0]
    if len(candidates) > 1 or hits:
        note_ambiguous(walk, name, candidates if len(candidates) > 1 else [str(catalog[k].get("title")) for k in hits])

    # 6. LAST: the live Hevy walk. Everything above is in-memory; this is ~9s of paged
    #    HTTP at the client throttle, so it runs only when nothing free could answer.
    live_id = (walk.id_for(name) if walk is not None else _live_template_id_by_title(name)) or None
    if live_id:  # an EXACT live title is never a guess, ambiguous neighbours or not
        (getattr(walk, "ambiguous", None) or {}).pop(name, None)
        return "tmpl:" + live_id
    return None


# Hevy create-side enums (POST /v1/exercise_templates — verified live 2026-06-01).
# NOTE: the create-side field names + type enum DIFFER from the GET-side object
# (create wants muscle_group/exercise_type/equipment_category; GET returns
# primary_muscle_group/type/equipment). Body wrapper is {"exercise": {...}}.
_HEVY_MUSCLE_GROUPS = {
    "abdominals",
    "shoulders",
    "biceps",
    "triceps",
    "forearms",
    "quadriceps",
    "hamstrings",
    "calves",
    "glutes",
    "abductors",
    "adductors",
    "lats",
    "upper_back",
    "traps",
    "lower_back",
    "chest",
    "cardio",
    "neck",
    "full_body",
    "other",
}
_HEVY_EXERCISE_TYPES = {
    "weight_reps",
    "reps_only",
    "bodyweight_reps",
    "bodyweight_assisted_reps",
    "duration",
    "weight_duration",
    "distance_duration",
    "short_distance_weight",
}
_HEVY_EQUIPMENT = {
    "none",
    "barbell",
    "dumbbell",
    "kettlebell",
    "machine",
    "plate",
    "resistance_band",
    "suspension",
    "other",
}

# Title-keyword hints for inferring create metadata when the caller omits it.
_EQUIP_KEYWORDS = [
    ("barbell", "barbell"),
    ("landmine", "barbell"),
    ("ez bar", "barbell"),
    ("dumbbell", "dumbbell"),
    ("db ", "dumbbell"),
    ("kettlebell", "kettlebell"),
    ("kb ", "kettlebell"),
    ("cable", "machine"),
    ("machine", "machine"),
    ("smith", "machine"),
    ("band", "resistance_band"),
    ("suspension", "suspension"),
    ("trx", "suspension"),
    ("plate", "plate"),
]
_MUSCLE_KEYWORDS = [
    ("bench", "chest"),
    ("chest", "chest"),
    ("fly", "chest"),
    ("pec", "chest"),
    ("press", "shoulders"),
    ("shoulder", "shoulders"),
    ("delt", "shoulders"),
    ("lateral raise", "shoulders"),
    ("snatch", "full_body"),
    ("clean", "full_body"),
    ("thruster", "full_body"),
    ("burpee", "full_body"),
    ("row", "upper_back"),
    ("pulldown", "lats"),
    ("pull-up", "lats"),
    ("pullup", "lats"),
    ("curl", "biceps"),
    ("tricep", "triceps"),
    ("pushdown", "triceps"),
    ("dip", "triceps"),
    ("squat", "quadriceps"),
    ("lunge", "quadriceps"),
    ("leg press", "quadriceps"),
    ("deadlift", "hamstrings"),
    ("hamstring", "hamstrings"),
    ("leg curl", "hamstrings"),
    ("hip thrust", "glutes"),
    ("glute", "glutes"),
    ("calf", "calves"),
    ("crunch", "abdominals"),
    ("plank", "abdominals"),
    ("ab ", "abdominals"),
    ("run", "cardio"),
    ("cycl", "cardio"),
    ("bike", "cardio"),
    ("row erg", "cardio"),
    ("climber", "cardio"),
    ("jump rope", "cardio"),
]


def _infer_exercise_type(ex: dict[str, Any]) -> str:
    """Pick a create-side exercise_type. Explicit override wins; else infer from
    the set shape (duration/distance/reps/weight)."""
    override = (ex.get("exercise_type") or ex.get("type") or "").strip().lower()
    if override in _HEVY_EXERCISE_TYPES:
        return override
    sets = ex.get("sets") or []
    has_dur = any(isinstance(s, dict) and s.get("duration_seconds") is not None for s in sets)
    has_dist = any(isinstance(s, dict) and s.get("distance_meters") is not None for s in sets)
    has_weight = any(isinstance(s, dict) and (s.get("weight_lbs") is not None or s.get("weight_kg") is not None) for s in sets)
    has_reps = any(isinstance(s, dict) and s.get("reps") is not None for s in sets)
    if has_dist:
        return "distance_duration"
    if has_dur and not has_weight:
        return "duration"
    if has_dur and has_weight:
        return "weight_duration"
    if has_reps and not has_weight:
        return "reps_only"
    return "weight_reps"


def _infer_from_keywords(name: str, keywords: list, allowed: set, default: str) -> str:
    n = " " + _normalize_title(name) + " "
    for kw, val in keywords:
        if kw in n and val in allowed:
            return val
    return default


def _explicit_muscle_group(ex: dict[str, Any], name: str) -> str:
    """#3770: a NEW Hevy template's muscle group must be stated, never guessed. Hevy exposes no
    template edit, so a guessed group is permanent: on 2026-09-08 the keyword guess filed
    'Calf Press on Leg Press Machine' under SHOULDERS and every set since counted there in
    get_muscle_volume. A caller that wants the template created says which group it is."""
    override = (ex.get("muscle_group") or ex.get("primary_muscle") or "").strip().lower()
    if override in _HEVY_MUSCLE_GROUPS:
        return override
    raise ValueError(
        f"refusing to create {name!r} without an explicit muscle_group (got {override!r}) — Hevy has no template "
        f"edit, so a guessed group is permanent (#3770). Pass muscle_group as one of: {', '.join(sorted(_HEVY_MUSCLE_GROUPS))}"
    )


def _infer_equipment(ex: dict[str, Any], name: str) -> str:
    override = (ex.get("equipment_category") or ex.get("equipment") or "").strip().lower()
    if override in _HEVY_EQUIPMENT:
        return override
    return _infer_from_keywords(name, _EQUIP_KEYWORDS, _HEVY_EQUIPMENT, "none")


def _create_template_for(ex: dict[str, Any], title: str) -> tuple[str, dict[str, Any]]:
    """Create a custom Hevy exercise and return (canonical_id, metadata).

    Hevy's create response is a bare id string (not reliable JSON), and the
    PREREQS warn the id may come back in a non-canonical form — so we create,
    then RECONCILE the canonical string id by title (a couple of retries for
    eventual consistency). A real validation failure (bad enum) surfaces because
    the title never appears in the list.
    """
    from training import hevy_write_client as wc

    meta = {
        "title": title,
        "muscle_group": _explicit_muscle_group(ex, title),  # #3770: explicit or refused, never guessed
        "exercise_type": _infer_exercise_type(ex),
        "equipment_category": _infer_equipment(ex, title),
    }
    create_exc = None
    try:
        wc.create_template({"exercise": meta})
    except Exception as e:  # noqa: BLE001 — response may be a bare-string body
        create_exc = e
    # A6 (WORKORDER_HEVY_COMMIT_HARDENING): a just-created custom template is not
    # instantly usable in a routine POST — Hevy needs a beat to propagate. The old
    # reconcile loop polled the LIST with no backoff and fired all 3 tries in <1ms,
    # so a 1–2s lag slipped through and the next commit 400'd with "invalid exercise
    # template id" (the f2e0a92d failure). Add backoff, AND confirm the id is GET-able
    # by id (a stronger propagation signal than appearing in the list) before handing
    # it to a routine POST. Done here at creation — duplicate-safe — not in the commit
    # error path, where a retry could mint an orphan twin.
    tid = None
    for attempt in range(4):
        tid = _live_template_id_by_title(title)
        if tid:
            break
        time.sleep(min(0.5 * (attempt + 1), 1.5))
    if not tid:
        raise RuntimeError(f"could not create/resolve Hevy exercise {title!r}" + (f" (create error: {create_exc})" if create_exc else ""))
    # Confirm GET-by-id resolves before the template is referenced in a commit.
    for attempt in range(3):
        try:
            if wc.get_template(tid):
                break
        except Exception:  # noqa: BLE001 — not yet propagated; back off and retry
            pass
        time.sleep(min(0.5 * (attempt + 1), 1.5))
    return tid, {**meta, "id": tid}


def _index_suggestions(name: str, limit: int = 8) -> list[str]:
    """Closest index titles sharing a token with `name` — for loud-error help."""
    tokens = {w for w in _normalize_title(name).split() if len(w) > 2}
    if not tokens:
        return []
    out = []
    for v in _template_index().values():
        title = v.get("title") or ""
        if tokens & set(_normalize_title(title).split()):
            out.append(title)
            if len(out) >= limit:
                break
    return out


def _coerce_sets(raw_sets: list[dict[str, Any]] | None) -> list:
    """Build IR Set objects from a caller spec. lbs -> kg (Hevy stores kg);
    `count` repeats a set N times (ergonomic for '15 lb x 15 (x3)')."""
    from training.routine_ir import Set

    sets: list = []
    for s in raw_sets or []:
        if not isinstance(s, dict):
            continue
        weight_kg = s.get("weight_kg")
        if weight_kg is None and s.get("weight_lbs") is not None:
            weight_kg = round(float(s["weight_lbs"]) * _LB_TO_KG, 4)
        reps = int(s["reps"]) if s.get("reps") is not None else None
        n = max(1, int(s.get("count") or 1))
        for _ in range(n):
            sets.append(
                Set(
                    type=s.get("type", "normal"),
                    weight_kg=weight_kg,
                    reps=reps,
                    rep_range_start=s.get("rep_range_start"),
                    rep_range_end=s.get("rep_range_end"),
                    distance_meters=s.get("distance_meters"),
                    duration_seconds=s.get("duration_seconds"),
                    custom_metric=s.get("custom_metric"),
                )
            )
    return sets


_CUSTOM_RATIONALE = [
    "custom-authored via chat (action=draft_custom)",
    "loads + sets are user-specified; the generator did NOT compute them",
]


def _action_draft_custom(args: dict[str, Any]) -> dict[str, Any]:
    """Author an IR from an explicit exercise/set/weight list (ADR-069).

    Bypasses the deterministic generator. Loads + sets are taken verbatim from
    the caller; the platform does not compute them. The resulting draft IR is
    identical in shape to a generator draft, so dry_run/commit work unchanged.
    """
    from training.routine_generator import _new_routine_id, _now_iso
    from training.routine_ir import ExerciseBlock, RoutineSpec
    from training.routine_repo import draft_versioned  # #3115

    refusal = custom_args_refusal(args)  # the exercises list + #5055's departure_reason
    if refusal:
        return mcp_error(refusal[0], error_code=refusal[1])
    raw_exercises = args["exercises"]

    # #3718 — DEFAULT FLIPPED TO FALSE. On 2026-09-08 create_missing invented
    # "Calf Press on Leg Press Machine" and guessed `shoulders` as its muscle
    # group. Had it gone through, every calf session would have counted toward
    # shoulder volume and get_muscle_volume would have reported calves untrained
    # while inflating a muscle already worked three ways — a silent, permanent
    # corruption of the aggregation, from a guess nobody was asked to approve.
    # Failing loudly costs one round trip; guessing costs the data.
    create_missing = args.get("create_missing", False)
    if isinstance(create_missing, str):
        create_missing = create_missing.lower() not in ("false", "0", "no")

    catalog = _catalog_movements()
    # #3763: ONE live walk for the whole draft, lazily started and only if some title
    # cannot be resolved for free. Shared across every exercise in this call.
    walk = _LiveWalk()
    blocks: list = []
    unknown: list[str] = []  # unresolved + (no human title OR create disabled)
    created: list[dict] = []  # newly created Hevy exercises this draft
    creation_errors: list[str] = []  # create attempts that failed
    newly_created: dict[str, str] = {}  # norm-title -> "tmpl:<id>" (dedupe within draft)
    for ex in raw_exercises:
        if not isinstance(ex, dict):
            continue
        raw_label = str(ex.get("title") or ex.get("name") or ex.get("movement_key") or "?")
        human_title = (ex.get("title") or ex.get("name") or "").strip()
        mk = _resolve_movement_key(ex, catalog, walk)
        if not mk:
            norm = _normalize_title(human_title)
            if norm and norm in newly_created:  # already created earlier this draft
                mk = newly_created[norm]
            elif create_missing and human_title:
                # Don't get stuck: create the missing exercise in Hevy, then use it.
                # Only from a human title — never from a bare movement_key (likely a typo).
                try:
                    new_id, cmeta = _create_template_for(ex, human_title)
                    mk = "tmpl:" + new_id
                    newly_created[norm] = mk
                    created.append(cmeta)
                except Exception as e:  # noqa: BLE001
                    creation_errors.append(f"{raw_label}: {e}")
                    continue
            else:
                unknown.append(raw_label)
                continue
        mdef = catalog.get(mk, {})  # empty for index-resolved / created ("tmpl:") movements
        blocks.append(
            ExerciseBlock(
                movement_key=mk,
                sets=_coerce_sets(ex.get("sets")),
                superset_id=(int(ex["superset_id"]) if ex.get("superset_id") is not None else None),
                rest_seconds=(int(ex["rest_seconds"]) if ex.get("rest_seconds") is not None else None),
                notes=(ex.get("notes") or ""),
                joint_friendly_score=int(mdef.get("joint_friendly_score", 3)),
                skill_tier=int(mdef.get("skill_tier", 1)),
                # human label for traceability — curated movements keep "custom",
                # index-resolved / created ones record the title behind the template id.
                rationale_tag=(mdef.get("title") or raw_label) if mk.startswith("tmpl:") else "custom",
            )
        )

    # Unresolvable with no way to create (bare movement_key, or create disabled) → loud fail.
    if unknown:
        msg = (
            "Unknown movement(s): " + ", ".join(unknown) + ". "
            "Pass a curated movement_key or an exact Hevy exercise title "
            "(any built-in or custom Hevy exercise resolves by title; a new one "
            "is auto-created when you give a human title and create_missing is on)."
        )
        msg += ambiguity_note(walk)  # #6375: a refused ambiguous title names its candidates
        suggestions = []
        for u in unknown:
            suggestions += _index_suggestions(u, limit=6)
        if suggestions:
            msg += " Did you mean: " + ", ".join(sorted(set(suggestions))) + "?"
        return mcp_error(msg, error_code="MOVEMENT_UNMAPPABLE")
    if not blocks:
        return mcp_error(
            "No valid exercises after parsing 'exercises'"
            + (f" (creation errors: {'; '.join(creation_errors)})" if creation_errors else ""),
            error_code="MISSING_ARG",
        )

    archetype = (args.get("archetype") or "custom").strip().lower()
    target_date = args.get("target_date") or pacific_today()
    total_sets = sum(working_set_count(b.sets) for b in blocks)  # #5049: working sets — what the ceilings count

    warnings: list[str] = []
    try:
        # #3755 — through the SAME seam the generator uses. This used to call
        # `_load_json("training_week.json")` directly, which meant a program served from
        # `program_structure` would have left this ceiling warning grading a custom
        # session against the old JSON grid, silently.
        from training.program_seam import resolve_week_grid
        from training.routine_generator import _load_json

        resolved_week = resolve_week_grid(_load_json)
        from training import green_block

        ceiling = int((resolved_week.week or {}).get("session_set_ceiling") or 0)
        # #4503 OD4: on the program's grid, base sets grade against 20 and `bonus:` (🟢) sets on their own caps, to 24
        if ceiling == green_block.BASE_SESSION_SET_CEILING:
            found = green_block.session_set_check(blocks, archetype)
        else:
            found = [f"total_sets {total_sets} exceeds session_set_ceiling {ceiling}"] if ceiling and total_sets > ceiling else []
        warnings += [f"{w} (week grid source={resolved_week.source}); allowed for a custom session, just flagging." for w in found]
    except Exception:
        pass

    from mcp.plan_cardio_pick import draft_cardio_warnings  # #4387: the modality is picked, not copied

    warnings += draft_cardio_warnings(blocks, archetype, target_date)
    # Title lockdown: the compiler renders Phase - Type - N - Y on commit and
    # ignores any caller title. force_title=true is the explicit escape hatch —
    # only then is the caller's title kept (and a warning logged at commit).
    forced = str(args.get("force_title", "")).lower() in ("true", "1", "yes") or args.get("force_title") is True
    supplied_title = args.get("title")
    placeholder = f"{archetype.title()} — {target_date}"  # ignored on the wire unless forced
    title = ((supplied_title if forced and supplied_title else placeholder) or placeholder)[:60]

    ir = RoutineSpec(
        routine_id=_new_routine_id(target_date, archetype, "custom", blocks),  # #3115: content-derived, not uuid4
        target_date=target_date,
        archetype=archetype,
        variant="ideal",
        title=title,
        notes=(args.get("notes") or ""),
        version=1,
        created_at=_now_iso(),
        created_by="chat",
        source_action="draft_custom",
        status="draft",
        exercises=blocks,
        budget_used={},
        inputs_snapshot={
            "authored": "custom",
            "total_sets": total_sets,
            "exercise_count": len(blocks),
            "created_exercises": created,
            "force_title": forced,
        },
        rationale=_CUSTOM_RATIONALE + [f"{len(blocks)} exercises, {total_sets} total sets"],
        caps={},
    )
    # #3700/#5048 — the chat path gets the SAME prescription-first cardio note the cron path stamps,
    # AFTER `_new_routine_id` and BEFORE `draft_versioned`, so the persisted draft carries it.
    cardio_cues = attach_custom_cardio_notes(ir, target_date)
    ir.inputs_snapshot["cardio_cues"] = cardio_cues
    # #5005 slot tags, #6460 the engine's safety pass, #5049 warm-ups, #5057 the step, #5428 the notes and the session block
    finished = finish_custom_draft(ir, catalog, args)
    draft_versioned(ir)
    resp = {
        "status": "drafted_custom",
        "routine_id": ir.routine_id,
        "target_date": target_date,
        "archetype": archetype,
        "exercise_count": len(blocks),
        "total_sets": total_sets,
        "cardio_cues": cardio_cues,
        **finished,  # warmup_sets, program_slot, step_due, cardio_block, safety_pass (#6460: the one line the chat says)
        "warnings": warnings + replaced_note_warnings(ir) + lift_note_warnings(ir),  # #5312, #5428
        **resolved_titles(walk),  # #6375: every non-exact title resolution, requested -> resolved
        "note": "Run action=dry_run with this routine_id to preview the exact Hevy "
        "body, then action=commit to push. Commit requires explicit routine_id.",
    }
    if supplied_title and not forced:
        resp["warnings"] = warnings + [
            f"Ignored title {supplied_title!r}: the compiler auto-renders the "
            "convention (Phase - Type - N - Y). Pass force_title=true to override."
        ]
    if created:
        resp["created_exercises"] = created
        resp["note"] = (
            f"Created {len(created)} new Hevy exercise(s): "
            + ", ".join(f"{c['title']} ({c['muscle_group']}/{c['exercise_type']})" for c in created)
            + ". "
            + resp["note"]
        )
    if creation_errors:
        resp["creation_errors"] = creation_errors
    return resp


def _resolve_title_inputs(ir: Any) -> tuple[dict[str, Any] | None, str]:
    """Return (title_context, why_note) for the compiler.

    The compiler is the single source of truth for the title: when a
    title_context is supplied it renders `Phase - Type - N - Y` and IGNORES any
    caller-supplied ir.title. The ONLY escape hatch is a force_title flag
    (stored on the IR at draft time) — when set, we return a None context so the
    compiler keeps the caller's literal title, and we log a warning. force_title
    is off by default; the rendered convention is always the normal path."""
    from training import session_block
    from training.routine_title import build_title_context, format_why_note

    why = session_block.why_note_for(ir, format_why_note(ir))  # #5428: the block's first line IS the session line
    if (getattr(ir, "inputs_snapshot", None) or {}).get("force_title"):
        print(
            f"[WARN] force_title set on routine {getattr(ir, 'routine_id', '?')} — "
            f"using caller title {getattr(ir, 'title', '')!r} instead of the rendered convention"
        )
        return None, why
    return build_title_context(ir), why


def _validate_ir_for_hevy(ir: Any) -> dict[str, Any]:
    """A5 (WORKORDER_HEVY_COMMIT_HARDENING): pre-commit validation that fails
    loudly naming the offending field, so a bad routine never reaches a silent
    Hevy 400. Returns {errors, corrections, warnings}:
      - errors      → block commit (e.g. an unmappable set type).
      - corrections → auto-fixed at the wire boundary (e.g. drop→dropset); shown
                      so Matthew sees what will actually be sent.
      - warnings    → non-blocking (e.g. control chars stripped from a note).
    """
    from training.hevy_compiler import HEVY_SET_TYPES, normalize_set_type, sanitize_note

    errors: list[str] = []
    corrections: list[str] = []
    warnings: list[str] = []
    for ei, ex in enumerate(getattr(ir, "exercises", []) or []):
        loc = f"exercises[{ei}] ({getattr(ex, 'movement_key', '?')})"
        for si, s in enumerate(getattr(ex, "sets", []) or []):
            raw_type = getattr(s, "type", None)
            mapped = normalize_set_type(raw_type)
            if mapped is None:
                errors.append(f"{loc}.sets[{si}].type={raw_type!r} is not a valid Hevy set type " f"(allowed: {', '.join(HEVY_SET_TYPES)})")
            elif raw_type and str(raw_type).strip().lower() != mapped:
                corrections.append(f"{loc}.sets[{si}].type {raw_type!r} → {mapped!r}")
        note = getattr(ex, "notes", "") or ""
        cleaned = sanitize_note(note)
        if cleaned != note:
            warnings.append(f"{loc}.notes: stripped {len(note) - len(cleaned)} unsupported control char(s)")
        elif note and any(ord(c) > 0x7F for c in note):
            warnings.append(f"{loc}.notes contains non-ASCII (emoji/unicode) — preserved; will be sent as-is")
    return {"errors": errors, "corrections": corrections, "warnings": warnings}


def _action_dry_run(args: dict[str, Any]) -> dict[str, Any]:
    routine_id = args.get("routine_id")
    if not routine_id:
        return mcp_error("dry_run requires routine_id", error_code="MISSING_ARG")
    from training import hevy_compiler, hevy_render, routine_repo, session_block

    ir = routine_repo.get_current(routine_id)
    if not ir:
        return mcp_error(f"routine_id={routine_id} not found", error_code="NOT_FOUND")
    # Preview the title the way commit will actually render it (the compiler
    # convention), not the raw ir.title placeholder — else dry_run lies about
    # the title (the 2026-06-15 "Push — {date}" false alarm).
    title_ctx, why = _resolve_title_inputs(ir)
    # #3938: the critics' block already rides on ir.exercises[0].notes (placed at plan time); the
    # compiler puts the WHY line ahead of it there. Composing the block into `why` again would
    # stack it twice on the one channel that lands.
    body = hevy_compiler.to_create_body(ir, _make_resolver(), title_context=title_ctx, why_note=why)
    out = {
        "status": "preview",
        "routine_id": routine_id,
        "wire_body": body,
        "rationale": ir.rationale,
        "validation": _validate_ir_for_hevy(ir),
        # #3971 box 1 — dry_run REPORTS what commit will refuse on: the derived load
        # floors and every find_conditional_up hit, before anything reaches Hevy.
        "prescription_audit": prescription_gate(ir),
        "station_rule": superset_stations.audit(ir),  # #6457: a two-station superset commit refuses, previewed here
        # #5083: each charter field and where it shows; #5428: the session block heads exercise 1 when there is no WHY line
        "render_check": hevy_render.render_check(body, session_note=why or session_block.block_of(ir), ir=ir),
    }
    # Recovery-adaptive preflight (brief §6.5): show the inputs_current_through line +
    # the per-lift branch blocks Matthew eyeballs in 30s, so he sleeps trusting it.
    snap = getattr(ir, "inputs_snapshot", None) or {}
    if snap.get("adaptive"):
        from mcp.recovery_authoring import render_branch_block

        rb = snap.get("recovery_branches", {}) or {}
        out["adaptive_preflight"] = {
            "inputs_current_through": snap.get("inputs_current_through"),
            "session_branch_block": (ir.exercises[0].notes if ir.exercises else ""),
            "branched_lifts": {k: render_branch_block(v) for k, v in (rb.get("exercises") or {}).items()},
        }
    # Preview the per-type folder commit will file a NEW routine into (pure —
    # the folder is only created/resolved at commit, never in dry_run). Existing
    # routines keep their folder (create-only in Hevy), so only annotate new ones.
    if not ir.hevy_routine_id:
        out["target_folder"] = _folder_title_for(ir)
    out.update(hevy_stretching.attach(ir, body, args, store=False))  # after the checks, which are about the lifting
    return out


def _action_commit(args: dict[str, Any]) -> dict[str, Any]:
    routine_id = args.get("routine_id")
    if not routine_id:
        return mcp_error(
            "commit requires explicit routine_id — no inferred intent",
            error_code="MISSING_ARG",
        )
    from training import hevy_write_client as wc, routine_identity as ident  # #6371 #6381 #6385: one owner of link + record
    from training.hevy_compiler import from_hevy_response, to_create_body, to_update_body
    from training.routine_repo import get_current

    ir = get_current(routine_id)
    if not ir:
        return mcp_error(f"routine_id={routine_id} not found", error_code="NOT_FOUND")
    if superseded := ident.superseded_refusal(ir):
        return mcp_error(superseded, error_code="ROUTINE_SUPERSEDED")
    # A5: fail loud BEFORE the POST if the IR carries a field Hevy will reject,
    # naming it — so a bad routine never reaches a silent 400 at commit.
    _v = _validate_ir_for_hevy(ir)
    if _v["errors"]:
        return mcp_error(
            "Refusing to commit — Hevy would reject these fields: " + "; ".join(_v["errors"]),
            error_code="HEVY_PRECHECK_FAILED",
        )
    # #3670: title/force_title are DRAFT-time arguments. _resolve_title_inputs reads
    # ir.inputs_snapshot and never the commit args, so passing either here has always
    # been a no-op — and the call still returned "committed", so the caller believed a
    # rename landed that never did. Warn by name rather than discard in silence.
    warnings: list[str] = _discarded_commit_title_warnings(args, ir)
    # #3752: a critic veto blocks the commit; the verdicts ride into the notes (create AND update).
    from coach.critics import commit_status, veto_reason

    veto = veto_reason(ir)
    if veto:
        return mcp_error("Refusing to commit — critic veto (#3752): " + veto, error_code="CRITIC_VETO")
    # #3971: subtract-only is a GATE here, not a discipline. A conditional up-branch or a
    # working set under the movement's band-matched floor refuses BY NAME, with the floor's
    # provenance; `floor`/`re_entry` are exempt by design and say so. The audit is stamped
    # into inputs_snapshot so the stored IR records what ran (box 4's readback).
    gate = prescription_gate(ir)
    # #4172: message AND suggestions derived from the violations; #5774: then the week fails stage 1 on a ledger commitment;
    # #6457: and a superset still on two fixed gym stations, whatever wrote it — no override (the #4066 one is the binding's)
    if refused := (
        _gate_refusal(gate, mcp_error) or week_commitments.commit_refusal(ir, mcp_error) or superset_stations.commit_refusal(ir, mcp_error)
    ):
        return refused
    # #4066: the commit must be the routine stage 2 verdicted, unchanged since — or an explicit owner override.
    binding_refusal, binding_line, binding_warnings = commit_binding.preflight(ir, args, mcp_error)
    if binding_refusal:
        return binding_refusal
    warnings += binding_warnings
    if gate.get("load_floors"):
        ir.inputs_snapshot = {**(getattr(ir, "inputs_snapshot", None) or {}), "load_floors": gate["load_floors"]}
    folder_note: str | None = None
    try:
        resolve = _make_resolver()
        title_ctx, why = _resolve_title_inputs(ir)  # #3938: the verdict block is already on exercises[0].notes
        before_updated_at = ir.hevy_updated_at
        took_update_branch = bool(ir.hevy_routine_id)
        if took_update_branch:
            body = to_update_body(ir, resolve, title_context=title_ctx, why_note=why)
        else:
            # File new routines into a per-type folder so the Hevy home page
            # doesn't accumulate every routine. folder_id is create-only in Hevy
            # (PUT omits it), so it must be set here, before to_create_body.
            folder_title = _folder_title_for(ir)
            if not ir.hevy_folder_id:
                ir.hevy_folder_id, folder_miss = _ensure_folder(folder_title)
                folder_note = folder_title if ir.hevy_folder_id else f"unfoldered: {folder_miss}"
            else:
                folder_note = folder_title
            body = to_create_body(ir, resolve, title_context=title_ctx, why_note=why)
        stretching = hevy_stretching.attach(ir, body, args, store=True)
        # #6464: the deadline is checked HERE, before the routine write, and never again until the record is written —
        # past this line the handler waits for the commit instead of cutting it between Hevy and record_commit.
        if late := tool_deadlines.begin_write("the Hevy commit", tool_deadlines.HEVY_COMMIT_RESERVE_SECS):
            return mcp_error(late, error_code="COMMIT_NOT_STARTED")
        if took_update_branch:
            resp = wc.update_routine_with_guard(ir.hevy_routine_id, body, expected_updated_at=ir.hevy_updated_at)
        else:
            resp = ident.create_once(ir.routine_id, body)  # #6465 pending-push row; #6371 a title link to ANOTHER routine refuses
        parsed = from_hevy_response(resp)  # #6386: an errored PUT that landed arrives here reconciled
        ir.hevy_routine_id = parsed["hevy_routine_id"] or ir.hevy_routine_id
        ir.hevy_updated_at = parsed["updated_at"]

        # #3718 — verify against Hevy, not against its acknowledgement; and record
        # the folder the READBACK found, never the one we intended (folder_id is
        # create-only, so on the update branch an intended value is fiction).
        check = wc.verify_commit_landed(ir.hevy_routine_id, body, before_updated_at)
        ir.hevy_folder_id = check.get("folder_id")
        ir.hevy_updated_at = ir.hevy_updated_at or check.get("updated_at")
        # #6385: ONE versioned write, with the status the readback earned; #6381: the id map's outcome is reported
        warnings += ident.record_commit(ir, "active" if check.get("verified") else ident.UNVERIFIED)
        out: dict[str, Any] = {
            "status": "committed" if check.get("verified") else "unverified",
            "routine_id": ir.routine_id,
            "hevy_routine_id": ir.hevy_routine_id,
            "version": ir.version,
            # #3670: the foldering outcome rides in the RESULT, never only in a log.
            # "unfoldered: <reason>" is how a caller reading nothing but this dict
            # learns the routine landed in the Hevy account root instead of its folder.
            "folder": folder_note or _UPDATE_FOLDER_NOTE,
            # #3752 — whether the red team ran on THIS routine, in the result, never only in a log.
            "critics": commit_status(ir),
            "redteam_binding": binding_line,  # #4066
            # #3971 — whether the subtract-only gate ran, was clean, or was SKIPPED (floor/re_entry).
            "prescription_gate": _gate_summary(gate),
            # #3718 — what Hevy actually holds, read back after the write.
            **wc.readback_fields(check, took_update_branch),
        }
        from mcp.routine_spec_ledger import save_routine_spec  # #4079: private spec ledger, fail-soft, no git step

        out["routine_spec"] = save_routine_spec(ir)
        if "warning" in stretching:
            warnings.append(stretching["warning"])
        else:
            out.update(stretching)
        if not check.get("verified"):
            out["error"] = wc.UNVERIFIED_NOTE.format(reason=check.get("reason"))
            warnings.append(out["error"])
        if warnings:
            out["warnings"] = warnings
        return out
    except wc.HevyOrphanCreated as e:
        # Hevy returned 4xx but created the routine anyway. Link the id locally
        # so future updates target it (instead of POSTing a third copy).
        ir.hevy_routine_id = e.hevy_routine_id
        ir.hevy_updated_at = e.hevy_updated_at
        map_lines = ident.record_commit(ir, "active")
        return mcp_error(
            f"Hevy returned {e.status} but created routine {e.hevy_routine_id}. "
            f"Local IR linked to it so future commits target the same routine. "
            f"Inspect in the Hevy app and delete or fix as needed. "
            f"Original Hevy body: {e.body[:200]}" + "".join(" " + m for m in map_lines),
            error_code="HEVY_ORPHAN_CREATED",
        )
    except ident.HevyRoutineTaken as e:
        return mcp_error(str(e), error_code="HEVY_ROUTINE_TAKEN")
    except wc.HevyWriteUnverified as e:  # #6386: named apart from an in-app edit
        return mcp_error(f"Hevy write not confirmed: {e}", error_code="HEVY_WRITE_UNVERIFIED")
    except wc.HevyConflict as e:
        return mcp_error(
            f"Hevy in-app edit detected — refusing to clobber. {e}",
            error_code="HEVY_CONFLICT",
        )
    except wc.HevyAuthError as e:
        return mcp_error(f"Hevy auth failed (rotate life-platform/hevy-write?): {e}", error_code="HEVY_AUTH")
    except wc.HevyRetryable as e:
        return mcp_error(f"Hevy transient error after retries: {e}", error_code="HEVY_RETRYABLE")
    except urllib.error.HTTPError as e:
        # A1 (WORKORDER_HEVY_COMMIT_HARDENING): a non-orphan 4xx (e.g. a bad set-type enum or
        # rejected notes) previously bubbled up as a bare "HTTP Error 400" with no detail. The
        # body is still UNREAD here — _maybe_recover_orphan only consumes it on a title match —
        # so read it and surface Hevy's actual rejection instead of guessing.
        try:
            body_text = (e.read() or b"").decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            body_text = ""
        logger.warning("[hevy commit] %s rejected routine %s — body: %s", e.code, routine_id, body_text[:1000])
        # #4066: a 404 on the update branch is a routine deleted in the app — name both ids.
        if gone := commit_binding.deleted_routine_error(e.code, body_text, ir, bool(ir.hevy_routine_id), mcp_error):
            return gone
        return mcp_error(
            f"Hevy rejected the routine — HTTP {e.code}. Response body: {body_text[:1000] or '(empty)'}",
            error_code="HEVY_BAD_REQUEST",
        )


def _action_list(args: dict[str, Any]) -> dict[str, Any]:
    from training.routine_repo import list_for_tool  # #3772: the payload is built beside the listing it filters

    return list_for_tool(args)


def _action_get(args: dict[str, Any]) -> dict[str, Any]:
    routine_id = args.get("routine_id")
    if not routine_id:
        return mcp_error("get requires routine_id", error_code="MISSING_ARG")
    from training.routine_ir import serialize
    from training.routine_repo import get_current

    ir = get_current(routine_id)
    if not ir:
        return mcp_error(f"routine_id={routine_id} not found", error_code="NOT_FOUND")
    return {"status": "ok", "routine": serialize(ir)}


def _action_archive(args: dict[str, Any]) -> dict[str, Any]:
    """#6387: the rename lives in `mcp/hevy_routine_archive.py`; this module's resolver and folder seams are passed in."""
    from mcp.hevy_routine_archive import action_archive

    return action_archive(args, _make_resolver, _ensure_folder)


def _action_floor(args: dict[str, Any]) -> dict[str, Any]:
    from training.routine_generator import generate_routines
    from training.routine_repo import draft_versioned  # #3115

    inputs = _generator_inputs(args)
    routines = generate_routines(inputs)
    floor = next((r for r in routines if r.variant == "floor"), None)
    if not floor:
        return mcp_error("Generator did not produce a floor variant", error_code="INTERNAL")
    draft_versioned(floor)
    return {"status": "drafted_floor", "routine_id": floor.routine_id, "target_date": floor.target_date}


def _action_re_entry(args: dict[str, Any]) -> dict[str, Any]:
    from training import layoff_tiers  # #6502: forced to the ladder's re-entry rung, never a typed 7
    from training.routine_generator import generate_routines
    from training.routine_repo import draft_versioned  # #3115

    inputs = _generator_inputs(args)  # add_load_enabled is already False on every chat path
    inputs.days_since_last_workout = max(inputs.days_since_last_workout or 0, layoff_tiers.reentry_from_days())
    routines = generate_routines(inputs)
    re_entry = next((r for r in routines if r.variant == "re_entry"), None)
    if not re_entry:
        return mcp_error("Generator did not produce a re_entry variant", error_code="INTERNAL")
    draft_versioned(re_entry)
    return {"status": "drafted_re_entry", "routine_id": re_entry.routine_id, "target_date": re_entry.target_date}


# #3928: both prescribed-vs-performed readbacks — `adherence` (one session) and
# `stall_check` (one movement across sessions) — live in `mcp/hevy_readback_report.py`.
# This module sits at the #1665 ratchet's ceiling and that ratchet's own instruction is
# extract, don't raise the cap (the #3670 precedent). Re-exported under the historical
# private name so existing call sites and tests are unchanged.
from mcp.hevy_readback_report import (  # noqa: E402
    action_adherence as _action_adherence,
    stall_check as _action_stall_check,
)

_DISPATCH = {
    "draft": _action_draft,
    "draft_custom": _action_draft_custom,
    "dry_run": _action_dry_run,
    "commit": _action_commit,
    "list": _action_list,
    "get": _action_get,
    "archive": _action_archive,
    "floor": _action_floor,
    "re_entry": _action_re_entry,
    "adherence": _action_adherence,
    "stall_check": _action_stall_check,
}


def tool_manage_hevy_routine(args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Single fat tool for the Hevy routine write-loop. See module docstring."""
    args = args or {}
    action = (args.get("action") or "").strip().lower()
    if action not in _VALID_ACTIONS:
        return mcp_error(f"action must be one of: {sorted(_VALID_ACTIONS)}", error_code="INVALID_ACTION")
    return _DISPATCH[action](args)
