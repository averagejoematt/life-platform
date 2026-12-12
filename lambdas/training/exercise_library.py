"""exercise_library.py — the owner's exercise library: loader, schema check, gate rules, private join (#5769).

WHAT IT IS

`config/exercise_library.json` is the coaching team's menu, written BEFORE any drafting: every
movement Matthew has logged in Hevy (all years, all phases, tombstones excluded) plus expansion
candidates he has not done, each tagged with what it trains, how (length bias, resistance
profile, stability), what it costs (joint stress, skill) and what it needs (equipment ids from a
controlled vocabulary). Each per-target hypertrophy row carries a QUALITY tier S-D that the written rubric
(`training.quality_rubric`, #5857) derives from those attributes, and its evidence confidence as a separate field: evidence
above `none_reviewed` needs a citation verified to exist (DOI or PMID), and only a direct trial may move a row one band off
its rubric tier, recorded with its citation.

It ships `status: "proposed"`. Only the selection engine (#5773, `selection_engine` / `selection_critic`)
reads it, and it changes no live draft until the owner approves the library: while `proposed` the engine
runs in SHADOW (`tests/test_exercise_library_5769.py` asserts no other module imports this one). Gate
evaluation is #5772.

TWO HALVES — PUBLIC AND PRIVATE

The repo is public, so the library carries no bodyweight, body-composition or note text. The N=1
half — best set per bodyweight band, coded signals from his Hevy notes (pain, sentiment, swaps,
equipment), the detail behind a `not_for_you_now`, and every gate threshold that is a bodyweight
number — lives in an OWNER-PRIVATE overlay, written by `deploy/write_exercise_library_overlay.py`
to `s3://matthew-life-platform/config/coaching/exercise_library.private.json` (the #3043
owner-private prefix: no public-read statement in `deploy/bucket_policy.json` covers `config/`,
and `config/*` is delete-protected). `load_private_overlay()` reads it env -> gitignored local file
-> S3, the same order `training_charter.load_private()` uses, and FAILS CLOSED: any failure returns
None, and `n1_view()` then reports the N=1 fit as `unknown` — it never raises.

GATES

A gate is DEFINED here and EVALUATED in #5772. Shape (`LIBRARY_GATE_KINDS`): every gate names its
`measured_input`, its `unlock_condition`, its `chain_prerequisites` (movement ids) and what an
unknown input means — always `locked`. A bodyweight threshold is never a number in this file: it
is `threshold.ref`, a key into the private overlay's `gate_thresholds`. A `clinical_cue` gate is a
CUE only (`locks: false`): it never caps intensity. `requires_*` below are the rules that say which
movements must carry which gate kind; the builder assigns gates from them and the tests hold every
entry to them.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional

from common import repo_config

from training import library_integrity as integrity, quality_rubric

logger = logging.getLogger("exercise_library")

LIBRARY_BASENAME = "exercise_library.json"
PRIVATE_ENV_VAR = "EXERCISE_LIBRARY_PRIVATE_JSON"
PRIVATE_LOCAL_BASENAME = "exercise_library.private.local.json"  # gitignored
PRIVATE_S3_KEY = "config/coaching/exercise_library.private.json"  # #3043 owner-private prefix

# ── controlled vocabularies (the equipment vocabulary lives IN the library, so the gym audit edits one file) ──
SOURCES = ("history", "expansion")
FAMILIES = ("hypertrophy", "strength_anchor", "carry_conditioning", "core_anti_movement", "skill_athletic", "corrective")
LENGTH_BIAS = ("lengthened", "mid", "shortened", "not_applicable", "unknown")
RESISTANCE_PROFILES = (
    "free_weight",
    "cable",
    "machine_selectorized",
    "machine_plate_loaded",
    "bodyweight",
    "band",
    "sled",
    "cardio_machine",
    "not_applicable",
    "unknown",
)
STABILITY = ("high", "moderate", "low", "unknown")
STRESS_LEVELS = ("low", "moderate", "high", "unknown")
JOINT_STRESS_KEYS = ("spinal_load", "shear", "wrist", "elbow", "shoulder")
PAIN_MAP_JOINTS = ("knee", "hip")
"""#5861 FIX4: the knee and hip ratings the live pain rule reads (`deploy/exercise_library_input_review.KNEE_HIP`, a class rule);
optional per entry, never read by the rubric's joint cost (`quality_rubric.RUBRIC_JOINTS`)."""
SKILL = ("low", "moderate", "high")
TIERS = quality_rubric.QUALITY_TIERS  # the QUALITY tier S-D, derived by the rubric (#5857) — never an evidence grade
EVIDENCE_CONFIDENCE = quality_rubric.EVIDENCE_CONFIDENCE  # evidence strength, its own field beside the tier
LIBRARY_GATE_KINDS = (
    "bodyweight_threshold",  # measured: the 7-day mean Withings bodyweight; threshold value lives in the private overlay
    "chain_prerequisite",  # measured: logged sessions of the prerequisite movement(s) meeting the stated standard
    "performance_threshold",  # measured: a logged performance on THIS movement (a hold time, an assistance fraction)
    "pain_flag_exclusion",  # measured: pain flags on this movement in the private overlay's note signals
    "charter_gate",  # the training charter already owns this gate (`charter_ref`); the library only points at it
    "owner_confirmation",  # measured: the owner (or a coached session) marks the technique confirmed
    "equipment_available",  # measured: gym_inventory states at home_gym; unavailable/unknown => locked; contention never locks
    "clinical_cue",  # a CUE, never a lock: breathing / no breath-hold. Clinical guidance is reference only.
)
UNKNOWN_INPUT = "locked"
PAIN_SOURCE_ID = "training_notes_pain.pain_class (#5806)"  # the rule behind the overlay's `pain_flag` tag (#5773)

# ── availability (owner rulings 2026-11-11 and 2026-11-14) ──
# One location id, never a name: `home_gym`. Every equipment id and every movement carries one of five EVIDENCE states
# (`library_integrity.AVAILABILITY_EVIDENCE`: owner-confirmed, recent inferred, historical-only, unknown, confirmed
# unavailable) and the engine's `state` follows from it (`library_integrity.EVIDENCE_STATE`): a machine known only from old
# logs is `unknown`, never served. A swap note saying the gym does not have X marks X unavailable (owner-confirmable);
# "X was taken" / "no bench free" is CONTENTION, which never makes anything unavailable.
LOCATION_ID = integrity.LOCATION
AVAILABILITY_STATES = ("available", "unavailable", "unknown")
AVAILABLE_LOOKBACK_YEARS = 5  # the input review's "a movement he uses" window; NOT an availability rule since fix round 13
FALLBACK_REASONS = integrity.FALLBACK_REASONS

# A template id is 8-char uppercase hex (Hevy standard; a few legacy ids carry other characters) or a custom UUID.
_TID_RE = re.compile(r"^(?:[0-9A-Z]{8}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# ── which movements must carry a gate (the builder assigns, the tests hold every entry to these) ──
# Bodyweight-loaded: he moves (most of) his own mass, so the load IS the bodyweight. Incline / wall / knee push-ups,
# inverted rows and assisted variants are the on-ramps, not the gated lift.
_BODYWEIGHT_LOADED_RE = re.compile(
    r"\b(pull[\s-]?ups?|chin[\s-]?ups?|muscle[\s-]?ups?|dips?|nordic|hanging (?:leg|knee) raises?|toes to bar|"
    r"push[\s-]?ups?|pushups?|pistol|handstand|dragon flag|l[\s-]?sit|front lever|back lever)\b",
    re.IGNORECASE,
)
_BODYWEIGHT_ONRAMP_RE = re.compile(r"\b(assisted|incline push|knee push|wall push|bench dip|band(?:ed)?|negative|machine)\b", re.IGNORECASE)
_PLYO_RE = re.compile(
    r"\b(jumps?|jumping|hops?|hopping|bounds?|bounding|pogos?|plyo\w*|sprints?|sprinting|skips?|burpees?|tuck|box jump|broad jump|"
    r"depth jump|run|running|jog|jogging|shuttle|back pedals?)\b",
    re.IGNORECASE,
)


def requires_bodyweight_gate(entry: dict[str, Any]) -> bool:
    """True when the movement loads (most of) his bodyweight and is not itself an on-ramp variant."""
    title = str(entry.get("title") or "")
    return bool(_BODYWEIGHT_LOADED_RE.search(title)) and not _BODYWEIGHT_ONRAMP_RE.search(title)


def requires_impact_gate(entry: dict[str, Any]) -> bool:
    """True for jumps, hops, sprints and runs — the charter's plyometric exclusion / running gate owns these."""
    if entry.get("family") == "carry_conditioning" and re.search(
        r"\b(walk|walking|treadmill|cycling|bike|row|stair)\b", str(entry.get("title") or ""), re.I
    ):
        return False
    return bool(_PLYO_RE.search(str(entry.get("title") or "")))


def requires_skill_gate(entry: dict[str, Any]) -> bool:
    """True for skill/athletic movements and any high-skill lift: a chain prerequisite or an owner confirmation."""
    return entry.get("family") == "skill_athletic" or entry.get("skill_complexity") == "high"


# ── loading ───────────────────────────────────────────────────────────────────────────────────────────────────────


def library_path() -> str:
    return repo_config.config_path(LIBRARY_BASENAME)


def load_library(path: Optional[str] = None) -> dict[str, Any]:
    """The public library (local/bundle copy). Raises on a missing or unreadable file — the caller is offline tooling."""
    with open(path or library_path(), encoding="utf-8") as f:
        return json.load(f)


def movements(lib: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return lib.get("movements") or {}


# ── schema check (hand-written: no jsonschema dependency in the Lambda bundle) ─────────────────────────────────────


def _err(errors: list[str], where: str, msg: str) -> None:
    errors.append(f"{where}: {msg}")


def _equivalence_errors(lib: dict[str, Any]) -> list[str]:
    """An equivalence adjustment (#5857 rubric v2, board rec 6) names a comparator whose tier for the same target sits
    ABOVE this row's rubric tier — parity with a higher-tier movement is what earns the +1."""
    out: list[str] = []
    mv = lib["movements"]
    for mid, e in mv.items():
        for row in e.get("hypertrophy") or []:
            adj = row.get("evidence_adjustment") or {}
            if adj.get("basis") != "equivalence":
                continue
            comp = next(
                (r for r in (mv.get(adj.get("comparator")) or {}).get("hypertrophy") or [] if r.get("target") == row.get("target")), None
            )
            order = quality_rubric.QUALITY_TIERS
            if (
                comp is None
                or comp.get("tier") not in order
                or row.get("rubric_tier") not in order
                or order.index(str(comp.get("tier"))) >= order.index(str(row.get("rubric_tier")))
            ):
                out.append(
                    f"movements.{mid}: equivalence with {adj.get('comparator')!r} needs a higher-tier comparator for {row.get('target')}"
                )
    return out


def _hypertrophy_row_errors(errors: list[str], w: str, e: dict[str, Any], row: dict[str, Any], citations: Any) -> None:
    """One per-target row (#5857): a quality tier S-D the rubric derives (plus at most one recorded evidence band), and
    its evidence confidence beside it. Evidence above `none_reviewed` cites a registered reference and carries a date."""
    if row.get("tier") not in TIERS and not (row.get("tier") is None and row.get("applicable") is False):
        _err(errors, w, f"tier {row.get('tier')!r} (S-D, or None only on a not-applicable row, #5861)")
    for why in quality_rubric.derivation_problems(e, row):
        _err(errors, w, f"{row.get('target')}: {why}")
    if row.get("evidence_confidence") not in EVIDENCE_CONFIDENCE:
        _err(errors, w, f"evidence_confidence {row.get('evidence_confidence')!r}")
    if row.get("evidence_confidence") not in (None, "none_reviewed"):
        cites = row.get("citations") or []
        if not cites or any(c not in citations for c in cites):
            _err(errors, w, f"evidence {row.get('evidence_confidence')} for {row.get('target')} needs >=1 registered citation")
        if not _DATE_RE.match(str(row.get("last_reviewed"))):
            _err(errors, w, "a reviewed row carries a dated last_reviewed")
    elif row.get("evidence_adjustment"):
        _err(errors, w, "an unreviewed row never moves off its rubric tier")


def approved_stamp(lib: dict[str, Any] | None) -> str | None:
    """The library's `approved_on` day (YYYY-MM-DD) when it is a real calendar date, else None (#5861 fix round 11: live mode
    needs it — `selection_engine.mode`, `week_floors.library_status`)."""
    from common.pacific_time import parse_day_key  # THE calendar-day parse (#3741)

    raw = str((lib or {}).get("approved_on") or "") if isinstance(lib, dict) else ""
    day = parse_day_key(raw) if len(raw) == 10 else None
    return day.isoformat() if day else None


def validate(lib: dict[str, Any]) -> list[str]:
    """Every schema violation in the library, as readable strings. Empty list = valid."""
    errors: list[str] = []
    for key in (
        "version",
        "status",
        "change_log",
        "equipment_vocabulary",
        "citations",
        "gate_schema",
        "gates",
        "gym_inventory",
        "movements",
    ):
        if key not in lib:
            _err(errors, "library", f"missing top-level `{key}`")
    if errors:
        return errors
    if lib["status"] not in ("proposed", "approved", "retired"):
        _err(errors, "library", f"status {lib['status']!r} not in proposed|approved|retired")
    if lib["status"] == "approved":  # #5861 fix round 11: approval needs its day — without it the library runs as proposed
        if not approved_stamp(lib):
            _err(errors, "library", "status approved without a valid `approved_on` (YYYY-MM-DD): it behaves exactly as proposed")
    if not re.match(r"^\d+\.\d+\.\d+$", str(lib["version"])):
        _err(errors, "library", "version must be semver")
    if not lib["change_log"] or not all({"version", "date", "by", "what"} <= set(c) for c in lib["change_log"]):
        _err(errors, "change_log", "every line needs version, date, by, what")
    vocab = set(lib["equipment_vocabulary"])
    if lib["gym_inventory"].get("location_id") != LOCATION_ID:
        _err(errors, "gym_inventory", f"location_id must be {LOCATION_ID!r} (a gym is never named)")
    for eid, row in (lib["gym_inventory"].get("items") or {}).items():
        if eid not in vocab:
            _err(errors, f"gym_inventory.{eid}", "not in equipment_vocabulary")
        st = (row or {}).get(LOCATION_ID) or {}
        if st.get("state") not in AVAILABILITY_STATES or not st.get("source"):
            _err(errors, f"gym_inventory.{eid}", f"needs {LOCATION_ID}.state in {AVAILABILITY_STATES} + a source")
    citations = lib["citations"]
    for cid, c in citations.items():
        if not (c.get("doi") or c.get("pmid")):
            _err(errors, f"citations.{cid}", "needs a doi or pmid")
        for k in ("title", "authors", "year", "journal", "verified_on"):
            if not c.get(k):
                _err(errors, f"citations.{cid}", f"missing {k}")
    gates = lib["gates"]
    for gid, g in gates.items():
        if g.get("kind") not in LIBRARY_GATE_KINDS:
            _err(errors, f"gates.{gid}", f"kind {g.get('kind')!r} not in LIBRARY_GATE_KINDS")
        for k in ("measured_input", "unlock_condition"):
            if not g.get(k):
                _err(errors, f"gates.{gid}", f"missing {k}")
        if g.get("unknown_input") != UNKNOWN_INPUT:
            _err(errors, f"gates.{gid}", "unknown_input must be 'locked'")
        if g.get("kind") == "clinical_cue" and g.get("locks") is not False:
            _err(errors, f"gates.{gid}", "a clinical_cue never locks (locks: false)")
        if g.get("kind") != "clinical_cue" and g.get("locks") is not True:
            _err(errors, f"gates.{gid}", "every non-cue gate locks (locks: true)")
        if g.get("kind") == "bodyweight_threshold":
            thr = g.get("threshold") or {}
            if not str(thr.get("ref") or "").startswith("overlay:gate_thresholds.") and not thr.get("charter_ref"):
                _err(errors, f"gates.{gid}", "a bodyweight threshold is an overlay ref or a charter ref, never a value")
            if "value" in thr:
                _err(errors, f"gates.{gid}", "a bodyweight threshold value never sits in the public library")
        if g.get("kind") == "charter_gate" and not g.get("charter_ref"):
            _err(errors, f"gates.{gid}", "a charter_gate names its charter_ref")
        for pre in g.get("chain_prerequisites") or []:
            if pre not in lib["movements"]:
                _err(errors, f"gates.{gid}", f"chain prerequisite {pre!r} is not a library movement")
    seen_tids: dict[str, str] = {}
    for mid, e in lib["movements"].items():
        w = f"movements.{mid}"
        if e.get("source") not in SOURCES:
            _err(errors, w, f"source {e.get('source')!r}")
        tid = e.get("template_id")
        if tid is not None:
            if not _TID_RE.match(str(tid)):
                _err(errors, w, f"template_id {tid!r} malformed")
            if str(tid).upper() in seen_tids:
                _err(errors, w, f"template_id {tid} also on {seen_tids[str(tid).upper()]}")
            seen_tids[str(tid).upper()] = mid
        elif not e.get("template_note"):
            _err(errors, w, "template_id null needs a template_note")
        if e.get("source") == "history":
            h = e.get("history") or {}
            if not (_DATE_RE.match(str(h.get("first_done"))) and _DATE_RE.match(str(h.get("last_done")))):
                _err(errors, w, "history needs first_done/last_done dates")
            if not isinstance(h.get("exposures"), int) or h["exposures"] < 1:
                _err(errors, w, "history.exposures must be an int >= 1")
            if not tid:
                _err(errors, w, "a history entry carries its logged template_id")
        if e.get("family") not in FAMILIES:
            _err(errors, w, f"family {e.get('family')!r}")
        if e.get("job") not in quality_rubric.JOBS:
            _err(errors, w, f"job {e.get('job')!r} (compound | isolation, #5857 rubric v2)")
        if e.get("length_bias") not in LENGTH_BIAS:
            _err(errors, w, f"length_bias {e.get('length_bias')!r}")
        if e.get("resistance_profile") not in RESISTANCE_PROFILES:
            _err(errors, w, f"resistance_profile {e.get('resistance_profile')!r}")
        if e.get("stability") not in STABILITY:
            _err(errors, w, f"stability {e.get('stability')!r}")
        if e.get("skill_complexity") not in SKILL:
            _err(errors, w, f"skill_complexity {e.get('skill_complexity')!r}")
        js = e.get("joint_stress") or {}
        if set(js) - set(PAIN_MAP_JOINTS) != set(JOINT_STRESS_KEYS) or any(v not in STRESS_LEVELS for v in js.values()):
            _err(errors, w, "joint_stress needs exactly spinal_load/shear/wrist/elbow/shoulder (+ knee/hip) in low|moderate|high|unknown")
        tgt = e.get("target") or {}
        if not tgt.get("primary") or not tgt.get("region"):
            _err(errors, w, "target needs primary + region")
        eq = e.get("equipment")
        if not isinstance(eq, list) or not eq or any(x not in vocab for x in eq):
            _err(errors, w, f"equipment {eq!r} must be a non-empty list of equipment_vocabulary ids")
        hyp = e.get("hypertrophy")
        if not isinstance(hyp, list) or not hyp:
            _err(errors, w, "hypertrophy needs at least one per-target row")
        for row in hyp or []:
            _hypertrophy_row_errors(errors, w, e, row, citations)
        av = (e.get("availability") or {}).get(LOCATION_ID) or {}
        if av.get("state") not in AVAILABILITY_STATES:
            _err(errors, w, f"availability.{LOCATION_ID}.state must be one of {AVAILABILITY_STATES}")
        for g in e.get("gates") or []:
            if g not in gates:
                _err(errors, w, f"gate {g!r} not defined")
        nfy = e.get("not_for_you_now")
        if nfy is not None and not (nfy.get("reason_code") and nfy.get("unlock_condition")):
            _err(errors, w, "not_for_you_now needs reason_code + unlock_condition")
        kinds = {gates[g]["kind"] for g in e.get("gates") or [] if g in gates}
        if requires_bodyweight_gate(e) and "bodyweight_threshold" not in kinds:
            _err(errors, w, "bodyweight-loaded movement without a bodyweight_threshold gate")
        if requires_impact_gate(e) and "charter_gate" not in kinds:
            _err(errors, w, "impact movement without its charter gate")
        if requires_skill_gate(e) and not kinds & {"chain_prerequisite", "owner_confirmation", "charter_gate"}:
            _err(errors, w, "skill movement without a chain / owner-confirmation / charter gate")
    errors += _equivalence_errors(lib)
    errors += _evaluation_errors(lib)
    errors += integrity.problems(lib)  # #5861 fix round 13: loggable, availability evidence, the fallback rule, gate chains
    return errors


def _target_matches(target: str, muscle: str) -> bool:
    t, m = str(target or "").lower(), str(muscle or "").lower()
    if not t or not m:
        return False
    sub = {"calves": ("gastrocnemius", "soleus")}
    return t == m or t.startswith(m) or m.startswith(t) or t.startswith(sub.get(m, ("\0",)))


def rows_for(entry: dict[str, Any], muscle: str) -> list[dict[str, Any]]:
    """The entry's hypertrophy rows for `muscle`, a sub-target included (`triceps_long_head` is triceps, `gastrocnemius` and
    `soleus` are calves). Moved here from `selection_engine` (#5861: the engine sits at the module-size ceiling)."""
    return [r for r in entry.get("hypertrophy") or [] if _target_matches(r.get("target"), muscle)]


def canonical_of(lib: dict[str, Any], ref: str) -> Optional[str]:
    """The canonical movement key for a library key OR a Hevy template id (#5861 alias layer); None when unknown. Every
    pre-existing key and template id resolves: aliases and variants keep their own entries and name their canonical."""
    mv = movements(lib)
    e = mv.get(ref) or next((x for x in mv.values() if str(x.get("template_id") or "").upper() == str(ref).upper()), None)
    return None if e is None else str(e.get("canonical") or next(k for k, x in mv.items() if x is e))


def _input_ok(k: str, v: Any) -> bool:
    """One objective input against its vocabulary: `functional` a list of qualities, `conditioning` None or a
    {aerobic, control, impact, recovery} map of levels, every other input a single allowed value."""
    allowed = quality_rubric.OBJECTIVE_INPUTS[k]
    if k == "functional":
        return isinstance(v, list) and all(x in allowed for x in v)
    if k == "conditioning":
        return v is None or (isinstance(v, dict) and set(v) == set(allowed) and all(x in quality_rubric.LEVELS for x in v.values()))
    return v in allowed


_ALIAS_SAME = ("family", "job", "pattern", "length_bias", "resistance_profile", "stability", "joint_stress", "skill_complexity")


def _evaluation_errors(lib: dict[str, Any]) -> list[str]:
    """#5861: category / trunk_function / functions in vocabulary, objective inputs well-formed, every rating what the
    objective rubrics derive, and the canonical layer coherent (each canonical resolves; an alias carries its canonical's
    attributes; the index and the entries agree)."""
    errors: list[str] = []
    qr = quality_rubric
    mv = movements(lib)
    for mid, e in mv.items():
        w = f"movements.{mid}"
        if e.get("category") not in qr.CATEGORIES:
            _err(errors, w, f"category {e.get('category')!r}")
        if "trunk_function" in e and e["trunk_function"] not in qr.TRUNK_FUNCTIONS:
            _err(errors, w, f"trunk_function {e.get('trunk_function')!r}")
        if any(f not in qr.FUNCTIONS for f in e.get("functions") or []):
            _err(errors, w, f"functions {e.get('functions')!r}")
        inp = e.get("objective_inputs") or {}
        for k in qr.OBJECTIVE_INPUTS:
            if k not in inp or not _input_ok(k, inp.get(k)):
                _err(errors, w, f"objective_inputs.{k} {inp.get(k)!r}")
        errors += [f"{w}: {why}" for why in qr.rating_problems(e)]
        head = canonical_of(lib, mid)
        if head not in mv:
            _err(errors, w, f"canonical {e.get('canonical')!r} is not a library movement")
        elif (e.get("variant") or {}).get("duplicate_of") and any(e.get(f) != mv[head].get(f) for f in _ALIAS_SAME):
            _err(errors, w, f"an alias of {head} carries different attributes")
    for head, fam in (lib.get("canonical_families") or {}).items():
        for k in list(fam.get("aliases") or []) + list(fam.get("variants") or {}):
            if (mv.get(k) or {}).get("canonical") != head:
                _err(errors, f"canonical_families.{head}", f"{k} does not name {head} as its canonical")
    return errors


# ── the owner-private overlay (N=1 fit) — fail closed ────────────────────────────────────────────────────────────


def _overlay_from_env() -> Optional[dict[str, Any]]:
    raw = os.environ.get(PRIVATE_ENV_VAR)
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except ValueError:
        logger.warning("%s is set but not valid JSON; ignoring", PRIVATE_ENV_VAR)
        return None


def _overlay_from_local() -> Optional[dict[str, Any]]:
    path = repo_config.config_path(PRIVATE_LOCAL_BASENAME)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        logger.warning("private overlay local file unreadable; ignoring")
        return None


OVERLAY_READ: dict[str, Any] = {"n": 0, "state": "not_attempted"}
"""The last `load_private_overlay` call: `n` counts the calls, `state` is `loaded` | `absent` (no overlay anywhere, or the S3
object does not exist) | `failed` (an S3 error other than a missing object, or an object that is not a JSON dict). The return
value alone cannot tell `absent` from `failed`, and the live pain rule must (#6467: a failed overlay is UNKNOWN pain tags, never
no pain tags — `fresh_pain.overlay_state`)."""
_ABSENT_CODES = ("NoSuchKey", "404", "NotFound")


def _overlay_from_s3() -> Optional[dict[str, Any]]:
    try:
        import boto3

        bucket = os.environ.get("S3_BUCKET", "matthew-life-platform")
        region = os.environ.get("S3_REGION") or os.environ.get("AWS_REGION") or "us-west-2"
        body = boto3.client("s3", region_name=region).get_object(Bucket=bucket, Key=PRIVATE_S3_KEY)["Body"].read()
        data = json.loads(body)
        if not isinstance(data, dict):
            OVERLAY_READ["state"] = "failed"
        return data if isinstance(data, dict) else None
    except Exception as e:  # noqa: BLE001 — fail closed: any failure means "N=1 fit unknown"
        code = str(((getattr(e, "response", None) or {}).get("Error") or {}).get("Code") or "")
        OVERLAY_READ["state"] = "absent" if code in _ABSENT_CODES else "failed"
        logger.warning("private exercise-library overlay unavailable (%s); N=1 fit is unknown", type(e).__name__)
        return None


def load_private_overlay(allow_s3: bool = True) -> Optional[dict[str, Any]]:
    """env -> gitignored local file -> owner-private S3. None on any failure (never raises); `OVERLAY_READ` says which."""
    OVERLAY_READ.update(n=int(OVERLAY_READ["n"]) + 1, state="absent")
    try:
        got = _overlay_from_env() or _overlay_from_local() or (_overlay_from_s3() if allow_s3 else None)
        if got is not None:
            OVERLAY_READ["state"] = "loaded"
        return got
    except Exception:  # noqa: BLE001
        OVERLAY_READ["state"] = "failed"
        logger.warning("private overlay load failed; N=1 fit is unknown")
        return None


def n1_view(entry: dict[str, Any], overlay: Optional[dict[str, Any]]) -> dict[str, Any]:
    """The selection-time join of one library entry with the private overlay.

    Overlay missing, malformed or silent on this template => `n1_fit: "unknown"` (never an error, never a pass).
    """
    unknown = {"n1_fit": "unknown", "best_set_by_band": None, "note_signals": None, "pain_flagged": None}
    if not isinstance(overlay, dict):
        return unknown
    per = overlay.get("per_template")
    tid = str(entry.get("template_id") or "").upper()
    if not isinstance(per, dict) or not tid or not isinstance(per.get(tid), dict):
        return unknown
    row = per[tid]
    signals = row.get("note_signals") if isinstance(row.get("note_signals"), dict) else {}
    return {
        "n1_fit": "known",
        "best_set_by_band": row.get("best_set_by_band"),
        "note_signals": signals,
        "pain_flagged": bool(signals.get("pain_flag")),
    }


# ── availability learned from swap notes (pure; the overlay writer runs it over his notes) ──────────────────────
# Phrase -> equipment id. Longest phrase first, so "preacher curl machine" never resolves as a bare "machine".
EQUIPMENT_PHRASES: tuple[tuple[str, str], ...] = (
    ("preacher curl machine", "preacher_machine"),
    ("preacher machine", "preacher_machine"),
    ("standing calf machine", "calf_raise_standing_machine"),
    ("standing calf raise machine", "calf_raise_standing_machine"),
    ("seated calf machine", "calf_raise_seated_machine"),
    ("calf machine", "calf_raise_standing_machine"),
    ("machine for calf", "calf_raise_standing_machine"),
    ("pec deck machine", "pec_deck"),
    ("pec deck", "pec_deck"),
    ("hip thrust machine", "hip_thrust_machine"),
    ("leg press", "leg_press_machine"),
    ("hack squat", "hack_squat_machine"),
    ("squat rack", "squat_rack"),
    ("rack", "squat_rack"),
    ("incline bench", "bench_adjustable"),
    ("bench", "bench_flat"),
    ("kettlebells", "kettlebell"),
    ("kettlebell", "kettlebell"),
    ("dumbbells", "dumbbell"),
    ("dumbbell", "dumbbell"),
    ("ez bar", "ez_bar"),
    ("trap bar", "trap_bar"),
    ("barbell", "barbell"),
    ("cable", "cable_stack"),
    ("treadmills", "treadmill"),
    ("treadmill", "treadmill"),
    ("bike", "stationary_bike"),
    ("sled", "sled"),
    ("landmine", "landmine"),
    ("smith machine", "smith_machine"),
)
_EQ_ALT = "|".join(re.escape(p) for p, _ in EQUIPMENT_PHRASES)
_ART = r"(?:an?\s+|the\s+|any\s+)?"
_UNAVAILABLE_RES = (
    re.compile(r"(?:my|this|the)\s+gym\s+(?:does\s*n[o']?t|doesnt|does not|don'?t)\s+(?:have|has)\s+" + _ART + r"(" + _EQ_ALT + r")"),
    re.compile(r"(?:do\s*n[o']?t|dont)\s+think\s+(?:my|this|the)\s+gym\s+(?:has|have)\s+" + _ART + r"(" + _EQ_ALT + r")"),
    re.compile(r"(?:gym|they)\s+(?:has|have)\s+no\s+(" + _EQ_ALT + r")"),
    re.compile(r"no\s+(" + _EQ_ALT + r")\s+(?:at|in)\s+(?:my|this|the)\s+gym"),
)
_CONTENTION_RES = (
    re.compile(r"(" + _EQ_ALT + r")\s+(?:was|were|is|are)\s+(?:all\s+)?(?:taken|busy|occupied|in use|full)"),
    re.compile(r"(?:all|every)\s+(?:the\s+)?(" + _EQ_ALT + r")\s+(?:was|were)\s+(?:taken|busy|occupied|in use)"),
    re.compile(r"no\s+(" + _EQ_ALT + r")\s+(?:free|available|open)"),
    re.compile(r"(?:waiting|wait)\s+(?:for|on)\s+" + _ART + r"(" + _EQ_ALT + r")"),
    re.compile(r"(" + _EQ_ALT + r")\s+had\s+a\s+long\s+(?:wait|weight)"),
)
_QUESTION_RES = (
    re.compile(
        r"(?:see|check|find out)\s+if\s+(?:my|this|the)\s+(?:other\s+rooms?\s+in\s+my\s+)?gym\s+(?:has|have)\s+"
        + _ART
        + r"("
        + _EQ_ALT
        + r")"
    ),
)
_CEILING_RES = (re.compile(r"no\s+heavier\s+(" + _EQ_ALT + r")"),)


def _eq_id(phrase: str) -> Optional[str]:
    p = phrase.strip().lower()
    for k, v in EQUIPMENT_PHRASES:
        if p == k:
            return v
    return None


def classify_availability_note(text: str) -> list[dict[str, str]]:
    """Pure. One swap/equipment note -> coded availability signals, never the note text.

    `unavailable`  the gym does not have X ("I don't think my gym has a preacher curl machine") — owner-confirmable;
    `contention`   X exists but was busy ("kettlebell was taken", "no bench available") — NEVER unavailability;
    `question`     he is checking whether the gym has X — changes nothing;
    `load_ceiling` the gym's X does not go heavy enough ("no heavier kettlebells").
    One signal per (kind, equipment); an equipment named as unavailable is not also reported as contention.
    """
    t = " ".join((text or "").lower().replace("\u2019", "'").split())
    if not t:
        return []
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for kind, regs in (
        ("unavailable", _UNAVAILABLE_RES),
        ("question", _QUESTION_RES),
        ("load_ceiling", _CEILING_RES),
        ("contention", _CONTENTION_RES),
    ):
        for rx in regs:
            for m in rx.finditer(t):
                eid = _eq_id(m.group(1))
                if not eid or (kind, eid) in seen:
                    continue
                if kind in ("contention", "question") and ("unavailable", eid) in seen:
                    continue
                if kind == "contention" and ("question", eid) in seen:
                    continue
                seen.add((kind, eid))
                out.append({"signal": kind, "equipment": eid})
    return out


# ── fallbacks ────────────────────────────────────────────────────────────────────────────────────────────────────
_PATTERNS: tuple[tuple[str, str], ...] = (
    ("calf", r"calf"),
    # #5861 L6: a reverse Nordic is a knee EXTENSION (it was read as a leg curl); internal/external rotation is the cuff (it
    # was read as trunk rotation); a curl-up is trunk flexion (it was read as a biceps curl); a band walk is hip abduction
    # (any "walk" was read as cardio)
    ("leg_extension", r"leg extension|sissy|reverse nordic|spanish squat"),
    ("leg_curl", r"leg curl|nordic|hamstring curl"),
    ("shoulder_rotation", r"(?:external|internal) rotation|rotator cuff"),
    ("hip_abduction", r"hip abduction|band walks?|monster walk|lateral (?:band )?steps?|clam ?shell"),
    ("hip_adduction", r"hip adduction|copenhagen"),
    ("hip_extension", r"hip thrust|glute bridge|back extension|hyperextension|pull through|kickback|rear kick|reverse hyper"),
    ("hinge", r"deadlift|\brdl\b|good morning|swing"),
    ("squat", r"squat|leg press|lunge|step up|split"),
    ("vertical_pull", r"pull ?up|chin ?up|pulldown|pullover"),
    ("horizontal_pull", r"\brows?\b|rowing|t bar"),
    ("triceps_extension", r"tricep|triceps|skull|pushdown|push ?away|kickback|jm press|dip"),
    ("core_flexion_curl_up", r"curl[- ]ups?\b"),
    ("curl", r"curl|21s"),
    ("vertical_press", r"overhead press|shoulder press|military press|arnold|landmine press|pike|handstand"),
    ("lateral_raise", r"lateral raise|upright row|y raise"),
    ("rear_delt", r"rear delt|reverse fly|face pull|scarecrow|pull ?apart"),
    ("chest_fly", r"\bfly\b|flyes?|crossover|pec deck"),
    ("horizontal_press", r"bench press|chest press|push ?ups?|pushups?|floor press|dip"),
    ("carry", r"carry|carries|farmers|suitcase|sled|prowler"),
    ("core_anti", r"plank|pallof|dead bug|bird dog|ab wheel|rollout"),
    ("core_flexion", r"crunch|sit up|v up|leg raise|knee raise|rotation|twist|side bend|oblique"),
    ("cardio", r"treadmill|cycling|bike|elliptical|rowing machine|stair|\bwalk(?:ing|s)?\b"),
    ("olympic", r"clean|snatch|jerk|high pull"),
    ("shrug", r"shrug"),
)


def movement_pattern(title: str) -> str:
    t = (title or "").lower()
    for name, pat in _PATTERNS:
        if re.search(pat, t):
            return "core_flexion" if name == "core_flexion_curl_up" else name
    return "other"


def fallback_candidates(lib: dict[str, Any], key: str) -> list[tuple[str, str]]:
    """Ranked (movement_id, reason) fallbacks for `key` under THE equivalence rule (`library_integrity`, #5861 fix round 13):
    the same purpose, movement function and stimulus, and valid in itself (available, ungated, loggable, suitable). A
    movement with no equivalent has none — nothing is added to fill the list."""
    return integrity.fallback_candidates(lib, key)


def stands_in(lib: Optional[dict[str, Any]], key: str, fb: str) -> bool:
    """#6019: `fb` may stand in for `key` under THE equivalence rule's swap clauses (`library_integrity.substitution_problems`:
    the same purpose, function and stimulus; no added joint stress, skill, impact or ballistic load). The selection's named
    fallbacks pass it; a slot's job can span patterns (a rear-delt row and a reverse fly share the face-pull slot), and only
    the pick's equivalents are named — fewer, or none, is correct. `lib` None (a unit fixture with no library) admits."""
    return lib is None or not integrity.substitution_problems(lib, str(key), str(fb))


# ── coded note signals (pure; feeds the PRIVATE overlay only — never the public library) ────────────────────────
_NEGATION_RE = re.compile(r"(?:\bno|\bnot|\bwasn'?t|\bisn'?t|\bwithout|\bnever|\bzero)\s+(?:\w+\s+){0,2}$")
_SWAP_RE = re.compile(r"\bswap(?:ped)?\b|\binstead\b|\bsubstitut\w*|\bin place of\b")
_EFFICACY_RE = re.compile(r"\befficacy\b|\btop tier\b|\beffective(?:ness)?\b")
_FIT_RE = re.compile(r"\bmachine\s+(?:does\s*n[o']?t|doesnt)\s+let\b|\bgetting used to\b|\bnew machine\b|\bdifferent machine\b")
_NEG_SENT_EXTRA = re.compile(r"\bfrustrat\w*")


def _word_hit(words: list[str], text: str, negatable: bool = False) -> bool:
    for w in words:
        for m in re.finditer(r"\b" + re.escape(w) + r"\b", text):
            if negatable and _NEGATION_RE.search(text[max(0, m.start() - 40) : m.start()]):
                continue
            return True
    return False


def note_signal_tags(text: str, signals: list | None = None) -> list[str]:
    """Pure. One Hevy exercise note -> sorted coded tags. NEVER returns note text.

    Reuses the training_notes lexicons (joint regions, sentiment), matched as WHOLE WORDS. The pain tags are the note layer's
    RECORD class (`training_notes_pain.record_pain_class` — ONE classifier since #6467; `signals` are the stored record's when
    the caller has them): `pain` -> `pain_flag` (`PAIN_SOURCE_ID`, stamped on the overlay), `discomfort` -> `joint_discomfort`,
    `form_or_equipment` -> `form_or_equipment`. A negated pain word, a discomfort note or a form/equipment note is never a pain
    flag, and a form/equipment note is never joint discomfort (#6467: the overlay read 'uncomfortable' beside a joint word as
    joint discomfort when the layer read the same note as a set-up note).
    """
    from training.training_notes import _JOINT_REGIONS, _SENTIMENT_NEG, _SENTIMENT_POS, _strip_grip_modality
    from training.training_notes_pain import DISCOMFORT, FORM_OR_EQUIPMENT, PAIN, record_pain_class
    from training.training_notes_requests import form_check_ask

    t = " ".join(_strip_grip_modality((text or "").lower().replace("’", "'")).split())
    if not t:
        return []
    tags: set[str] = set()
    regions = [r for r in _JOINT_REGIONS if re.search(r"\b" + re.escape(r) + r"s?\b", t)]
    cls = record_pain_class({"note_raw": text or "", "signals": list(signals or [])})
    pain = cls == PAIN
    if pain:
        tags.add("pain_flag")
    if cls == DISCOMFORT:
        tags.add("joint_discomfort")
    if cls == FORM_OR_EQUIPMENT:
        tags.add("form_or_equipment")
    if pain or "joint_discomfort" in tags:
        tags.update(f"region:{r.replace(' ', '_')}" for r in regions)
    if _word_hit(_SENTIMENT_POS, t):
        tags.add("sentiment_positive")
    if _word_hit(_SENTIMENT_NEG, t) or _NEG_SENT_EXTRA.search(t):
        tags.add("sentiment_negative")
    if _SWAP_RE.search(t):
        tags.add("swap")
    if form_check_ask(t):  # #6474 safety-9: the request detector's own reading, so a tagged note always raises a form request
        tags.add("form_check_requested")
    if _EFFICACY_RE.search(t):
        tags.add("efficacy_question")
    if _FIT_RE.search(t):
        tags.add("equipment_fit")
    for sig in classify_availability_note(t):
        tags.add(f"availability:{sig['signal']}:{sig['equipment']}")
    return sorted(tags)


# ── private-side gate completeness (owner requirement 2026-11-11) ───────────────────────────────────────────────
PRIVATE_GATE_FIELDS = ("measured_input", "comparator", "value")


def threshold_unset(g: dict[str, Any], row: Any) -> bool:
    """A bodyweight gate whose private threshold the owner has not set: LOCKED, and VALID (owner ruling 19, 2026-11-13 — no
    bodyweight cut-off is ever derived, so `null` is the correct state and `exercise_gates.bodyweight_verdict` reads it
    locked). Only the overlay-owned thresholds: a charter-owned number that cannot be read is a gap, not a choice."""
    thr = g.get("threshold") or {}
    owned = g.get("kind") == "bodyweight_threshold" and str(thr.get("ref") or "").startswith("overlay:gate_thresholds.")
    return owned and isinstance(row, dict) and row.get("value") is None


def unset_thresholds(lib: dict[str, Any], overlay: Optional[dict[str, Any]]) -> list[str]:
    """The gate ids that are locked with no threshold set (ids only) — reported by the private check, never an error."""
    rows = (overlay or {}).get("gates") if isinstance(overlay, dict) else None
    return sorted(gid for gid, g in (lib.get("gates") or {}).items() if isinstance(rows, dict) and threshold_unset(g, rows.get(gid)))


def private_gate_gaps(lib: dict[str, Any], overlay: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pure. Every public gate must resolve in the private overlay to a complete row.

    Returns one finding per incomplete gate: {gate_id, movement_ids, missing: [field names]}. Field names and ids
    only — NEVER a threshold value, because this output may land in logs. Empty list = complete.
    A missing / unreadable overlay fails every gate (`missing: ["overlay"]`) — fail closed. A bodyweight gate with no
    threshold set is LOCKED and complete (`threshold_unset`, #5861 fix round 13): its row still needs its measured input
    and comparator, and a threshold that IS set must be a number — a gate that could open is never under-specified.
    """
    mv = movements(lib)
    carriers: dict[str, list[str]] = {}
    for k, e in mv.items():
        for g in e.get("gates") or []:
            carriers.setdefault(g, []).append(k)
    rows = (overlay or {}).get("gates") if isinstance(overlay, dict) else None
    findings: list[dict[str, Any]] = []
    for gid, g in sorted((lib.get("gates") or {}).items()):
        who = ["all"] if g.get("applies_to") == "all" else sorted(carriers.get(gid, []))
        missing: list[str] = []
        if not isinstance(rows, dict):
            missing.append("overlay")
        elif not isinstance(rows.get(gid), dict):
            missing.append("gate_row")
        else:
            row = rows[gid]
            for f in PRIVATE_GATE_FIELDS:
                v = row.get(f)
                if f == "value" and threshold_unset(g, row):
                    continue  # locked, valid: no threshold is the owner's ruling, not a gap
                if v is None or v == "" or v == {} or v == []:
                    missing.append(f)
            if g.get("kind") == "bodyweight_threshold" and "value" not in missing and not threshold_unset(g, row):
                if not isinstance(row.get("value"), (int, float)) or isinstance(row.get("value"), bool):
                    missing.append("value_numeric")
            for p in list(g.get("chain_prerequisites") or []) + list(row.get("chain_prerequisites") or []):
                if p not in mv:
                    missing.append(f"chain_prerequisite:{p}")
        if not g.get("unlock_condition"):
            missing.append("unlock_condition")
        if missing:
            findings.append({"gate_id": gid, "movement_ids": who, "missing": sorted(set(missing))})
    return findings
