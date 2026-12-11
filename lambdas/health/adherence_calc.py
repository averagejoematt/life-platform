"""
adherence_calc.py — Phase 2 readback: programmed-vs-performed adherence.

Inputs:
  ir            — the RoutineSpec that was pushed to Hevy (system of record)
  performed     — the Hevy workout as we received it (dict with exercises[]
                  + sets[]). Same shape as /v1/workouts response items.

Output:
  {
    "overall_pct": float,           # 0..100 — SET COMPLETION ONLY (see below)
    "overall_pct_dimension": "sets_only",
    "per_muscle": {muscle: pct},
    "movements": [{movement_key, programmed_sets, performed_sets, pct, intensity}],
    "missing": [movement_keys],
    "extra":   [exercise_template_ids],      # never a template a `substitutions` link placed in a slot
    "substitutions": [{slot, template_id, movement_key, basis}],  # #6379, `adherence_lift_swap`
    "sets_adherence":      {...},   # #3714 — the set-count dimension, named
    "intensity_adherence": {...},   # #3714 — the RPE-ceiling dimension
    "as_prescribed":       {...},   # #3714 — the AND of the two, never their average
    "as_prescribed_by_kind": {"lifting": {...}|None, "cardio": {...}|None},  # #5058
  }

LIFTING AND CARDIO ARE GRADED APART (#5058, owner ruling 2026-10-23). One cycling block with an
RPE ceiling and no RPE logged used to turn the whole session `unknown` — the 2026-10-21 session's
24 lifting sets, all inside their ceilings, read no verdict at all. Each movement now carries its
`kind` (cardio by `program_structure.classify_movement`, everything else lifting) and each kind
gets its own `_as_prescribed` verdict over its own sets and its own intensity rollup
(`as_prescribed_by_kind`). The session's `as_prescribed` is the lifting verdict on a day that
programmed lifting (`scope: "lifting"`, with the cardio verdict named beside it when it is not
`yes`), the cardio verdict on a cardio-only day. `overall_pct` and `intensity_adherence` keep
their whole-session meaning — they are stored on every earlier record.

TWO DIMENSIONS, NEVER ONE NUMBER (#3714). Adherence used to be set-count overlap
alone, so the 2026-09-07 push session read `overall_pct: 100.0` while its incline DB
press was logged at RPE 10 — trained to failure on a day whose own plan said "No
failure sets today". `intensity_adherence` is the missing half, graded against the
ceiling the routine ITSELF named (see `training.intensity_prescription` — nothing
there invents a cutoff). The two are reported SEPARATELY on purpose: averaging "he did
every set" with "he blew the ceiling on five of them" back into one percentage would
reproduce the same defect one level up, hiding which half failed. `as_prescribed` is
the composite the story asks for, and it is an AND of two verdicts with its reasons
named — not a blend of two percentages.

`overall_pct` deliberately KEEPS its set-completion meaning: it is already stored on
every pre-#3714 workout record, and silently redefining a number that is written down
is its own lie. It gains `overall_pct_dimension` so no reader can mistake it for the
whole story, and `sets_adherence.pct` is its named twin.

Movement matching: by Hevy exercise_template_id when present; falls back to
title prefix on the catalog title.

TEMPLATE-ID ALIASES (#3929). Hevy's own catalog carries the same movement under more
than one exercise_template_id (the original specimen, `21310F5F` "Triceps Extension (Cable)" vs
`B5EFBF9C` "Overhead Triceps Extension (Cable)", was SPLIT by owner ruling 2026-11-11 (#5773) into
two movements — the registry's `split` map records it). Matched by
raw template_id alone, a performed set logged under the alias id scored as BOTH one
missing (the prescribed id never seen performed) and one extra (the alias id never
seen prescribed) — a single real movement double-penalized. `config/hevy_template_aliases.json`
(`aliases`: alias `template_id` -> canonical `movement_key`, read by `_load_template_aliases`)
is resolved to a canonical template_id via the SAME `_ir_movement_to_template` path
programmed exercises already use, and applied to the performed side BEFORE missing/extra
are computed. The registry is shrink-only-honest: it is the ONLY source of resolution —
nothing here infers or auto-merges a pairing at runtime. `find_alias_candidates()` is the
reporting tool for an unconfirmed pairing; it never feeds back into scoring.
`canonical_template_ids()` is the same resolution exposed for OTHER readers (#4069's
exercise-history / anchor-lift trend key in `mcp/strength_helpers.exercise_identity()`) —
one alias table, read once, never a second one grown beside it (#4073).

PROGRAM-DEFAULT INTENSITY CEILING (#4073). `intensity_prescription.resolve_ceiling`
correctly refuses to invent a ceiling — a movement whose OWN prescription names no RPE/RIR
returns `{"rpe": None}` on purpose (ADR-105: no invented thresholds). But a `None` ceiling
made `grade_sets` report `status: "unprescribed"` and drop the movement out of the
intensity denominator entirely — so an isolation accessory logged at RPE 9.5 (to-failure
territory) still read a clean `as_prescribed` verdict, because nothing was ever compared.
The program itself already names a ceiling for every movement CLASS even when a specific
session's notes don't repeat it — since #5058 the charter's (`effort_ceilings.by_movement_class`, the ruled bands,
read through `training.effort_ceilings`): an anchor
pattern reads the compounds band's ceiling, an accessory its earlier sets at the compounds
ceiling and its LAST set at the last-isolation-set ceiling. `_program_default_ceiling` applies that class-level default
ONLY when the routine's own prescription is silent (`resolve_ceiling` returned `rpe: None`)
— an explicit routine/exercise ceiling always wins, this is a fallback, never an override.
Classification is by the SAME `program_structure.classify_movement` the accessory-rotation
check already uses, read against the movement's Hevy catalog/alias title (never the raw
movement_key string, which has no spaces for the title hints to match). A movement that
classifies `cardio` — or that cannot be classified at all because no title is available —
gets no default: ADR-104 absence semantics still apply where the program truly has nothing
to say. `intensity["basis"]` names a defaulted ceiling `"program_default:accessory"` /
`"program_default:anchor:<family>"` so a reader can always tell an inherited program number
from the routine's own words.

A SELF-RAISED LOAD IS PROGRESS, NOT A BREACH (#5052). 20 of 22 graded sessions read
`as_prescribed: no`, mostly because the owner raised a load and logged it above the routine's
own RPE note. #5058 adds the charter's overage tolerance: a set within
`overage_tolerance_rpe` above its ceiling is `within_tolerance`, never a breach.
A working set carried ABOVE the heaviest prescribed load, at or under the
charter's effort limit for the movement's class (`training.load_progression`, read from
`effort_ceilings` — ceiling plus `overage_tolerance_rpe`), is graded `progressed`: counted in
`sets_progressed`, kept out of every percentage, and the session verdict reads `progressed`
when nothing else failed. A raised set above that limit is still a breach.

ROUTINE-NOTE CEILINGS ARE SCOPED TO THE MOVEMENT THEY NAME (#4160). A routine note that
names a specific movement — "Squat novel-again: exposure 1 of 3, RPE 7 max." (live,
09-24) — used to be read by `resolve_ceiling` as a SESSION-WIDE cap: every other
movement in that session (RDL, leg press, leg curl, calf press) was graded against RPE 7
too, instead of falling through to its own or the #4073 program-default ceiling. This
module resolves each exercise's catalog title (`_movement_title_for_classification`,
the SAME lookup #4073 already built) and hands it to `resolve_ceiling` as
`movement_title` so the note's parser (`training.intensity_prescription`, which stays
catalog-free on purpose) can tell a clause that names THIS movement from a clause that
names a different one or none at all. See that module's docstring for the ruling and
grammar. Only an unscoped clause still reads session-wide.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

from common.pacific_time import pacific_date_of
from common.repo_config import config_dir
from training import effort_ceilings
from training.cardio_menu import SWAP_EFFORT_NOT_LOGGED, SWAP_MET, SWAP_NOT_MET  # #5796: a swap's three states, one rule
from training.intensity_prescription import grade_sets, resolve_ceiling
from training.movement_catalog import canonical_key, credited_muscle
from training.program_structure import classify_movement
from training.routine_ir import RoutineSpec

from health import adherence_effort

logger = logging.getLogger("adherence_calc")

# Depth-independent default — see common.repo_config (#1653). The literal
# `dirname(__file__)/../config` assumed this module sat directly under the repo root.
CONFIG_DIR = os.environ.get("TRAINING_CONFIG_DIR", config_dir())
S3_BUCKET = os.environ.get("S3_BUCKET", "matthew-life-platform")
S3_CONFIG_PREFIX = os.environ.get("TRAINING_CONFIG_S3_PREFIX", "config/")

_s3_loader_client = None


def _load_catalog() -> dict[str, Any]:
    local = os.path.join(CONFIG_DIR, "movement_catalog.json")
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            return json.load(f)
    global _s3_loader_client
    if _s3_loader_client is None:
        import boto3

        _s3_loader_client = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-west-2"))
    # #5813: the bundle does not stage the 437 KB catalog — fetched once per plan call (`common.call_memo`), parsed per caller
    from common import call_memo

    return json.loads(call_memo.s3_body(_s3_loader_client, S3_BUCKET, f"{S3_CONFIG_PREFIX}movement_catalog.json"))


def _load_template_cache() -> dict[str, Any]:
    """The resolved movement→Hevy-template map the compiler actually pushed
    (`config/hevy_template_cache.json`). Enrichment over the catalog hints, used only
    for ADR-069 title-resolved movements that deliberately carry NO hint — their real
    id lives here. Absent cache is non-fatal: we fall back to hints (empty → {})."""
    local = os.path.join(CONFIG_DIR, "hevy_template_cache.json")
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            return json.load(f)
    global _s3_loader_client
    if _s3_loader_client is None:
        import boto3

        _s3_loader_client = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-west-2"))
    try:
        obj = _s3_loader_client.get_object(Bucket=S3_BUCKET, Key=f"{S3_CONFIG_PREFIX}hevy_template_cache.json")
        return json.loads(obj["Body"].read())
    except Exception as e:  # noqa: BLE001 — enrichment only; hints still resolve most movements
        logger.warning("template cache load failed (non-fatal, hints still apply): %s", e)
        return {}


def _load_template_aliases() -> dict[str, Any]:
    """The confirmed template-ID alias registry (`config/hevy_template_aliases.json`,
    #3929) — alias `exercise_template_id` -> canonical `movement_key`. Absent registry
    is non-fatal: no aliasing applied, matching pre-#3929 behavior exactly."""
    local = os.path.join(CONFIG_DIR, "hevy_template_aliases.json")
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            return json.load(f)
    global _s3_loader_client
    if _s3_loader_client is None:
        import boto3

        _s3_loader_client = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-west-2"))
    try:
        obj = _s3_loader_client.get_object(Bucket=S3_BUCKET, Key=f"{S3_CONFIG_PREFIX}hevy_template_aliases.json")
        return json.loads(obj["Body"].read())
    except Exception as e:  # noqa: BLE001 — resolution is best-effort; absence must not break scoring
        logger.warning("template alias registry load failed (non-fatal, no aliasing applied): %s", e)
        return {}


def _ir_movement_to_template(catalog: dict[str, Any], movement_key: str, cache: dict[str, Any] | None = None) -> str | None:
    """Resolve a programmed movement_key to the Hevy template id it was pushed as.
    Three tiers: (1) ADR-069 template-index keys of the form "tmpl:<id>" already carry
    the resolved id in the suffix (a movement added by raw template, not a catalog entry
    — mirrors tools_hevy_routine.py); resolve it directly or it would be counted "missing"
    even when performed, deflating adherence. (2) catalog hint (authoritative for hinted
    movements). (3) resolved template cache for title-resolved movements (no hint on purpose)."""
    if movement_key and movement_key.startswith("tmpl:"):
        return movement_key[len("tmpl:") :]
    movement_key = canonical_key(movement_key)  # #5372: a stored IR still naming a retired key reads as the key it folded into
    hint = catalog.get("movements", {}).get(movement_key, {}).get("hevy_template_id_hint")
    if hint:
        return hint
    return ((cache or {}).get("movements", {}).get(movement_key) or {}).get("hevy_template_id")


def _resolve_alias_canonical_tids(catalog: dict[str, Any], cache: dict[str, Any], aliases: dict[str, str]) -> dict[str, str]:
    """Resolve the alias registry's `template_id -> movement_key` entries down to
    `template_id -> canonical template_id`, through the SAME movement_key namespace
    `_ir_movement_to_template` already reads (catalog hint / cache / the ADR-069
    `tmpl:<id>` escape hatch). An entry whose movement_key does not resolve to a
    template id is skipped (logged, non-fatal) rather than applied half-resolved —
    an unresolvable alias must fail open to pre-#3929 behavior, never raise."""
    resolved: dict[str, str] = {}
    for alias_tid, movement_key in (aliases or {}).items():
        canonical_tid = _ir_movement_to_template(catalog, movement_key, cache)
        if canonical_tid:
            resolved[alias_tid] = canonical_tid
        else:
            logger.warning(
                "template alias %s -> %s: movement_key did not resolve to a template id; alias skipped",
                alias_tid,
                movement_key,
            )
    return resolved


def canonical_template_ids() -> dict[str, str]:
    """alias template_id -> canonical template_id, both upper-cased — the registry above,
    resolved through the SAME `_resolve_alias_canonical_tids` path adherence scoring uses.

    Public for the exercise-history and anchor-lift reads (#4069), so identity has ONE alias
    table (#3929's) and not a second one grown beside it. Raises if the catalog cannot be
    read; the caller decides how an unreadable registry is reported (never as "no aliases")."""
    resolved = _resolve_alias_canonical_tids(_load_catalog(), _load_template_cache(), _load_template_aliases().get("aliases", {}))
    return {str(a).strip().upper(): str(c).strip().upper() for a, c in resolved.items() if a and c}


# ── program-default intensity ceiling (#4073; the charter's since #5058) ──────
# Read through `training.effort_ceilings` at call time, never a module literal — a ruled
# band change in the charter moves the default with it.


def _catalog_entry_for(movement_key: str, catalog: dict[str, Any]) -> dict[str, Any]:
    """The catalog entry for one IR movement_key — by key, or for the ADR-069 `tmpl:<id>` form
    by the entry whose `hevy_template_id_hint` IS that id (#4073, live 2026-09-23).

    Chat-authored routines key their movements `tmpl:<id>`, and since #4108 the catalog holds
    the whole Hevy history keyed by name with the template id as a hint. A by-key lookup alone
    therefore missed 7 of 9 movements on the 09-22 legs session — no default ceiling, and
    `per_muscle: {unknown: 100}`. Case-insensitive: Hevy ids appear in both cases."""
    movements = catalog.get("movements", {}) or {}
    movement_key = canonical_key(movement_key)  # #5372: a retired key reads as the key it folded into
    entry = movements.get(movement_key)
    if entry or not (movement_key or "").startswith("tmpl:"):
        return entry or {}
    tid = movement_key[len("tmpl:") :].upper()
    return next((e for e in movements.values() if str(e.get("hevy_template_id_hint") or "").upper() == tid), {})


def _movement_title_for_classification(movement_key: str, catalog: dict[str, Any], alias_titles: dict[str, str]) -> str:
    """The Hevy-catalog title for one movement_key, for `program_structure.classify_movement`
    — which matches against TITLE substrings ("bench press", "pulldown") and would silently
    miss every one of them if handed a raw movement_key (`db_bench_press_flat` has no space).

    Catalog entry title first; the ADR-069 `tmpl:<id>` escape hatch (a movement with no
    catalog entry of its own — the exact case the #3929 alias specimen is) falls back to the
    alias registry's OWN `titles` map, keyed by the plain template id — the same file already
    read for aliasing, not a second title source (#4073)."""
    entry = _catalog_entry_for(movement_key, catalog)
    if entry.get("title"):
        return str(entry["title"])
    if movement_key and movement_key.startswith("tmpl:"):
        return str(alias_titles.get(movement_key[len("tmpl:") :], "") or "")
    return ""


def _program_default_ceiling(movement_key: str, catalog: dict[str, Any], alias_titles: dict[str, str]) -> dict[str, Any]:
    """The program's own class-level RPE ceiling for a movement whose OWN prescription
    named none (#4073). Never consulted when `resolve_ceiling` already found one — this is
    the fallback, not an override.

    Classification is `program_structure.classify_movement` against the movement's title.
    A movement with no resolvable title, or one that classifies `cardio`, gets no default —
    ADR-104 absence semantics: "the plan never said" stays legible, it is not manufactured.
    Returns {"rpe": float|None, "basis": str|None}, the same shape `resolve_ceiling` returns.
    """
    title = _movement_title_for_classification(movement_key, catalog, alias_titles)
    if not title:
        return {"rpe": None, "basis": None}
    cls = classify_movement(title)
    if cls == "cardio":
        return {"rpe": None, "basis": None}
    compound = effort_ceilings.ceiling(effort_ceilings.COMPOUNDS)
    if compound is None:
        return {"rpe": None, "basis": None}  # an unreadable charter names no default (ADR-104)
    if cls.startswith("anchor:"):
        return {"rpe": compound, "basis": f"program_default:{cls}"}
    return {
        "rpe": compound,
        "last_set_rpe": effort_ceilings.ceiling(effort_ceilings.LAST_ISOLATION_SET),
        "basis": "program_default:accessory",
    }


def _progression_for(
    movement_key: str, ir_sets: Any, catalog: dict[str, Any], alias_titles: dict[str, str], limits: dict[str, Any]
) -> dict[str, Any]:
    """#5052: the `grade_sets(progression=...)` input for one programmed movement — its heaviest
    prescribed working load and the charter's effort limits for its class. A catalog
    `anchor_family` (or an anchor title) is a compound; anything else an isolation movement."""
    from training import load_progression as lp

    entry = _catalog_entry_for(movement_key, catalog)
    cls = lp.movement_class(entry)
    if cls != lp.CLASS_COMPOUND and classify_movement(_movement_title_for_classification(movement_key, catalog, alias_titles)).startswith(
        "anchor:"
    ):
        cls = lp.CLASS_COMPOUND
    loads = []
    for st in ir_sets or []:
        t = st.get("type") if isinstance(st, dict) else getattr(st, "type", None)
        w = st.get("weight_kg") if isinstance(st, dict) else getattr(st, "weight_kg", None)
        if str(t or "normal").lower() != "warmup" and w:
            loads.append(float(w))
    return {"prescribed_kg": max(loads) if loads else None, **lp.grading_limits(cls, limits)}


# Conservative on purpose (#3929): only orientation/variant words known to describe the
# SAME movement pattern under a different Hevy catalog entry. Deliberately excludes
# words like "incline"/"decline" that name a genuinely different movement (see
# `incline_db_press` vs `db_bench_press_flat` in config/movement_catalog.json) — a wider
# list would surface false candidates faster than a human could review them.
_ALIAS_TITLE_MODIFIER_WORDS = {"overhead"}


def _normalize_alias_title(title: str) -> str:
    """The grouping key `find_alias_candidates` groups titles by: lowercase, collapse
    whitespace, drop `_ALIAS_TITLE_MODIFIER_WORDS` tokens. NOT used for scoring —
    candidate generation only."""
    t = re.sub(r"\s+", " ", (title or "").strip().lower())
    words = [w for w in t.split(" ") if w and w not in _ALIAS_TITLE_MODIFIER_WORDS]
    return " ".join(words)


def find_alias_candidates(
    titles: dict[str, str], known_aliases: dict[str, str] | None = None, known_split: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Report UNCONFIRMED alias candidates — never applied to scoring (shrink-only-honest,
    #3929's acceptance: "an unrecognized template pairing is reported as a candidate,
    never silently merged"). `titles` is `{exercise_template_id: title}` (e.g. from
    `config/hevy_template_aliases.json`'s own `titles` map, or a Hevy template-index
    walk); `known_aliases` is the registry's confirmed `aliases` map, used only to
    exclude ids the registry already accounts for so the output is the unconfirmed
    residue a human still needs to review. `known_split` is the registry's `split` map
    (ids the owner ruled a DIFFERENT movement from their former canonical, #5773): those
    ids are never re-proposed.

    A group of >=2 template ids that normalize (see `_normalize_alias_title`) to the
    same core title is a candidate. This function performs NO resolution — it is a
    reporting tool, called by a human/script curating the registry, never by
    `calculate_adherence`."""
    known_aliases = known_aliases or {}
    groups: dict[str, list[str]] = {}
    for tid, title in (titles or {}).items():
        key = _normalize_alias_title(title)
        if not key:
            continue
        groups.setdefault(key, []).append(tid)

    candidates: list[dict[str, Any]] = []
    for key, ids in groups.items():
        if len(ids) < 2:
            continue
        unconfirmed = sorted(tid for tid in ids if tid not in known_aliases and tid not in (known_split or {}))
        if len(unconfirmed) < 2:
            continue  # the registry already accounts for every id but one in this group
        candidates.append({"normalized_title": key, "template_ids": unconfirmed})
    return sorted(candidates, key=lambda c: c["normalized_title"])


def _intensity_rollup(movements: list[dict[str, Any]]) -> dict[str, Any]:
    """Roll the per-movement intensity grades into the session's intensity dimension.

    The denominator is GRADED working sets only — sets that carried both a prescribed
    ceiling and a logged RPE. Sets with no logged RPE are reported in `sets_rpe_absent`
    and never counted as within-ceiling (ADR-104: absence is absence, not compliance).

    `status`:
      graded       — at least one working set had a ceiling AND an RPE
      unreadable   — a ceiling was prescribed but no working set carried an RPE
      unprescribed — the routine named no intensity anywhere (pct is None, never 100)
    """
    grades = [m["intensity"] for m in movements if m.get("intensity")]
    # Only movements that were actually PRESCRIBED an intensity contribute to the
    # rollup. A movement with no ceiling has nothing to be compliant or non-compliant
    # with; counting its sets as "graded" would silently manufacture a denominator.
    prescribed = [g for g in grades if g["ceiling_rpe"] is not None]
    graded = sum(g["sets_graded"] for g in prescribed)
    over = sum(g["sets_over_ceiling"] for g in prescribed)
    absent = sum(g["sets_rpe_absent"] for g in prescribed)
    progressed = sum(g.get("sets_progressed") or 0 for g in prescribed)  # #5052: never in the percentage
    within_tol = sum(g.get("sets_within_tolerance") or 0 for g in prescribed)  # #5058: above the ceiling, not a breach
    overages = [g["max_overage"] for g in prescribed if g.get("max_overage")]

    if graded:
        status = "graded"
        pct: float | None = round((graded - progressed - over) / (graded - progressed) * 100, 1) if graded > progressed else None
    elif prescribed:
        status, pct = "unreadable", None
    else:
        status, pct = "unprescribed", None

    return {
        "status": status,
        "pct": pct,
        "sets_graded": graded,
        "sets_over_ceiling": over,
        "sets_within_tolerance": within_tol,
        "sets_beat_ceiling": over + within_tol,
        "sets_rpe_absent": absent,
        "movements_with_ceiling": len(prescribed),
        "max_overage": max(overages) if overages else (0.0 if graded else None),
        "over_ceiling_movements": sorted(m["movement_key"] for m in movements if (m.get("intensity") or {}).get("sets_over_ceiling")),
        "sets_progressed": progressed,
        "progressed_movements": sorted(m["movement_key"] for m in movements if (m.get("intensity") or {}).get("sets_progressed")),
    }


def _as_prescribed(sets_pct: float, intensity: dict[str, Any], movements: list[dict[str, Any]]) -> dict[str, Any]:
    """ "Did he train the session as prescribed?" — an AND of the two dimensions.

    Never an average. `no` names which dimension failed; `unknown` is returned rather
    than `yes` whenever the intensity half could not be read, because "we couldn't tell"
    has never been the same claim as "he complied" (ADR-104). `progressed` (#5052) is the
    third named verdict: every set done, no breach, and at least one set carried above the
    prescribed load at or under the charter effort ceiling — he beat the plan, not broke it.
    """
    reasons: list[str] = []
    if sets_pct < 100.0:
        reasons.append(f"sets: {sets_pct}% of programmed sets completed")
    if intensity["sets_over_ceiling"]:
        names = ", ".join(intensity["over_ceiling_movements"])
        reasons.append(f"intensity: {intensity['sets_over_ceiling']} set(s) above the prescribed RPE ceiling ({names})")
    if reasons:
        return {"verdict": "no", "reasons": reasons}

    if intensity["status"] != "graded":
        return {"verdict": "unknown", "reasons": [f"intensity: {intensity['status']} — no RPE-vs-ceiling comparison was possible"]}
    blind = sorted(
        m["movement_key"]
        for m in movements
        if (m.get("intensity") or {}).get("sets_rpe_absent") and str((m["intensity"] or {}).get("basis") or "").startswith("exercise")
    )
    if blind:
        return {
            "verdict": "unknown",
            "reasons": [f"intensity: RPE not logged on movements that carried their own ceiling ({', '.join(blind)})"],
        }
    if intensity.get("sets_progressed"):
        # #5052: he raised the load himself and stayed at or under the charter effort ceiling — progress, a named
        # third verdict, never `no` and never folded into `yes`.
        names = ", ".join(intensity.get("progressed_movements") or [])
        return {
            "verdict": "progressed",
            "reasons": [f"load: {intensity['sets_progressed']} set(s) above the prescribed load at or under the effort ceiling ({names})"],
        }
    return {"verdict": "yes", "reasons": []}


KIND_LIFTING = "lifting"
KIND_CARDIO = "cardio"
KINDS = (KIND_LIFTING, KIND_CARDIO)


def _kind_of(movement_key: str, catalog: dict[str, Any], alias_titles: dict[str, str]) -> str:
    """#5058 (owner ruling 2026-10-23): `cardio` when the movement's title classifies as cardio
    (`program_structure.classify_movement`, the same classifier the program default reads), else
    `lifting`. A movement with no resolvable title is lifting — the pre-ruling whole-session grade."""
    title = _movement_title_for_classification(movement_key, catalog, alias_titles)
    return KIND_CARDIO if title and classify_movement(title) == "cardio" else KIND_LIFTING


def _sets_pct(rows: list[tuple[str, int, int]]) -> float:
    """Set completion over (muscle, programmed, performed) rows — `overall_pct`'s own per-muscle arithmetic."""
    prog: dict[str, int] = {}
    perf: dict[str, int] = {}
    for muscle, p, d in rows:
        prog[muscle] = prog.get(muscle, 0) + p
        perf[muscle] = perf.get(muscle, 0) + d
    total = sum(prog.values())
    done = sum(min(prog[m], perf.get(m, 0)) for m in prog)
    return round((done / total) * 100, 1) if total else 0.0


def _as_prescribed_by_kind(
    movements: list[dict[str, Any]], muscle_of: dict[str, str], extra_shapes: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    """#5058 (owner ruling 2026-10-23, "grade lifting and cardio separately"): one `_as_prescribed`
    verdict per kind, each over its own movements — its own set completion and its own intensity
    rollup. A kind the routine did not program is None (absent, never `yes`). An un-RPE'd cardio
    block reads `unknown` on the cardio verdict and no longer touches the lifting one.

    `extra_shapes` (#5374) are the performed shapes of cardio blocks the routine did not program
    (`_extra_cardio_shapes`), keyed by their movement key beside the programmed ones. With no programmed cardio there is no
    cardio entry to carry them (None stays None). #5796: a paired swap that meets the served block under #5505's one rule
    (`cardio_menu.swap_counts`, `counts_as_performed` on its shape) is graded AS that block — its sets done, its intensity
    the swap's own logged RPE against the block's ceiling — and `substituted_by` names it. A swap that ran the served minutes
    with no effort logged reads `done_effort_not_logged` (owner ruling 2026-11-11): never `yes`, never folded into `no`,
    named in `effort_not_logged`. Before #5796 the swap was read and never graded, so the block stayed at 0 sets and the
    cardio verdict read `no` on a day he did the work."""
    out: dict[str, Any] = {}
    for kind in KINDS:
        mine = [m for m in movements if m.get("kind") == kind]
        if not mine:
            out[kind] = None
            continue
        credited: dict[str, tuple[str, dict[str, Any], str]] = {}
        for m in mine if kind == KIND_CARDIO else []:
            if (c := _swap_credit(m, extra_shapes)) is not None:
                credited[m["movement_key"]] = c
        subs = {k: c[0] for k, c in credited.items() if c[2] == SWAP_MET}
        not_logged = {k: c[0] for k, c in credited.items() if c[2] == SWAP_EFFORT_NOT_LOGGED}
        mine = [credited[m["movement_key"]][1] if m["movement_key"] in credited else m for m in mine]
        pct = _sets_pct([(muscle_of.get(m["movement_key"], "unknown"), m["programmed_sets"], m["performed_sets"]) for m in mine])
        rollup = _intensity_rollup(mine)
        out[kind] = {
            **_as_prescribed(pct, rollup, mine),
            "sets_pct": pct,
            "intensity_status": rollup["status"],
            "movements": sorted(m["movement_key"] for m in mine),
        }
        if kind == KIND_CARDIO:
            # #5374: the performed clock shape against the prescribed one, per block — named facts beside the verdict,
            # never folded into it (the verdict is still sets AND intensity)
            out[kind]["shape"] = {m["movement_key"]: m["shape"] for m in mine if m.get("shape")}
            for key, shape in (extra_shapes or {}).items():
                out[kind]["shape"][key if key not in out[kind]["shape"] else f"{key}:performed_extra"] = shape
            if subs:
                out[kind]["substituted_by"] = subs
            out[kind]["reasons"] += _uncounted_swap_reasons(mine, extra_shapes)
            adherence_effort.fold_verdict(out[kind], mine)  # #6477 (owner ruling 5): HR / settings evidence an unlogged block
            if not_logged:
                # #5796 (owner ruling 2026-11-11): the work was done, the effort was not logged — its own verdict, never
                # `yes` and never folded into `no` (a block that failed on its own still reads `no`)
                out[kind]["effort_not_logged"] = not_logged
                out[kind]["reasons"] += [
                    f"effort not logged: {v} for {k} ran the served minutes with no RPE" for k, v in not_logged.items()
                ]
                if out[kind]["verdict"] != "no":
                    out[kind]["verdict"] = SWAP_EFFORT_NOT_LOGGED
                    out[kind]["reasons"] = [r for r in out[kind]["reasons"] if "no RPE-vs-ceiling comparison" not in r]
    return out


def _uncounted_swap_reasons(mine: list[dict[str, Any]], extra_shapes: dict[str, dict[str, Any]] | None) -> list[str]:
    """#5796: one line per paired swap the #5505 rule did not count — the `no` names why, never only "0% of sets"."""
    out = []
    for m in mine:
        key = (m.get("shape") or {}).get("substituted_by") if m["performed_sets"] == 0 else None
        swap = (extra_shapes or {}).get(key) if key else None
        if swap and (swap.get("counting") or {}).get("state") == SWAP_NOT_MET:
            out.append(f"swap: {key} for {m['movement_key']} not counted — {(swap.get('counting') or {}).get('reason')}")
    return out


def _swap_credit(m: dict[str, Any], extra_shapes: dict[str, dict[str, Any]] | None) -> tuple[str, dict[str, Any], str] | None:
    """#5796: (the swap's key, the programmed block as the swap did it, the swap's state) when a paired swap replaced `m`
    and ran its duration: `met` carries the swap's graded intensity; `done_effort_not_logged` has its sets done and nothing
    graded (no effort to grade). None for a `not_met` swap or no swap."""
    key = (m.get("shape") or {}).get("substituted_by")
    swap: dict[str, Any] = ((extra_shapes or {}).get(key) if key else None) or {}
    state = (swap.get("counting") or {}).get("state")
    if state == SWAP_MET and isinstance(swap.get("intensity"), dict):
        return (
            str(key),
            {**m, "performed_sets": m["programmed_sets"], "intensity": swap["intensity"], "effort": swap.get("counting")},
            state,
        )
    if state == SWAP_EFFORT_NOT_LOGGED:
        return str(key), {**m, "performed_sets": m["programmed_sets"]}, state
    return None


def _cardio_shape(
    prescribed_note: str, performed_exs: list[dict[str, Any]], prescribed_minutes: int | None = None, movement_key: str | None = None
) -> dict[str, Any]:
    """#5374: `wrist_clock.grade` of the performed block's own note (`training_notes.performed_shape`) against the clock
    rule the routine's note prescribed (`cardio_note.clock_of`). Pure over its inputs; every absence is a named status.
    #5428: the prescribed note no longer states its minutes, so the block's own (`prescribed_minutes`) close its clock,
    and the movement key lets his treadmill shorthand ("3.3 / 1.5 incline") read as speed / incline."""
    from training import cardio_note, wrist_clock

    performed = _performed_cardio_shape(performed_exs, movement_key)
    return wrist_clock.grade(cardio_note.clock_of(prescribed_note, prescribed_minutes), performed)


def _performed_cardio_shape(performed_exs: list[dict[str, Any]], movement_key: str | None = None) -> dict[str, Any] | None:
    """#5374: the performed blocks' own note as a clock shape (`training_notes.performed_shape`) over their logged minutes,
    read on the machine they were done on; None when he left no note."""
    from training.training_notes import performed_shape

    note, minutes = _performed_note_minutes(performed_exs)
    machine = movement_key or " ".join(str(ex.get("title") or "") for ex in performed_exs)
    return performed_shape(note, minutes, machine=machine) if note else None


def _performed_note_minutes(performed_exs: list[dict[str, Any]]) -> tuple[str, int | None]:
    """The performed blocks' joined note and their logged minutes (None when no set carries a duration)."""
    note = " / ".join(str(ex.get("notes") or "").strip() for ex in performed_exs if str(ex.get("notes") or "").strip())
    secs = sum(int(st.get("duration_seconds") or 0) for ex in performed_exs for st in ex.get("sets") or [])
    return note, (round(secs / 60) if secs else None)


def _cardio_sets_with_note_rpe(performed_exs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """#5796: a cardio block's performed sets with the RPE his note logs (`cardio_menu.logged_rpe`, #5505's evidence) on
    each set that carries none — Hevy offers no RPE field on a timed set (#5372), so the note is the only place he can log
    it. A note that logs no RPE leaves the sets unchanged (absence stays absence, ADR-104)."""
    from training.cardio_menu import logged_rpe

    rpe = logged_rpe(_performed_note_minutes(performed_exs)[0])
    sets = [st for ex in performed_exs for st in ex.get("sets") or []]
    return sets if rpe is None else [st if st.get("rpe") is not None else {**st, "rpe": rpe} for st in sets]


def _extra_cardio_shapes(
    movements: list[dict[str, Any]],
    programmed: list[dict[str, Any]],
    performed_exs_by_tid: dict[str, list[dict[str, Any]]],
    extra: list[str],
    catalog: dict[str, Any],
    alias_titles: dict[str, str],
    tolerance_rpe: float | None = None,
    effort: tuple[dict[int, dict[str, Any]], Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """#5374: the cardio blocks he performed that the routine did not program, read rather than dropped into `extra`.

    The 10-26 and 10-28 sessions prescribed a cycling hills ride and he rode the treadmill instead — "3.5 incline / 3.2
    speed" landed as a bare template id and the engine never read what he did. Each extra template that is a cardio
    machine (`cardio_menu.machine_template_ids`, the catalog's own tid map) has its note read on its own machine.
    Exactly one programmed cardio block missing (0 sets) and exactly one extra cardio machine performed is a SWAP: graded
    against the missing block's clock (`wrist_clock.grade`), with `substituted_for` naming it, and the missing block's
    own entry gains `substituted_by`. Anything else — two blocks missing, two machines added, nothing missing — is
    `unprogrammed`: his performed shape only, no grade, never a guess at which block it replaced.

    #5796: the paired swap is then put to #5505's one counting rule (`cardio_menu.swap_counts`: his note's logged RPE at or
    above the served kind's band, and at least the served block's minutes). `counts_as_performed` and `counting` record the
    answer; a counted swap carries `intensity` — its sets (RPE from his note) graded against the block's own ceiling, within
    the charter's `tolerance_rpe` — and `_as_prescribed_by_kind` grades the block as done by it."""
    from training import cardio_menu, cardio_note, wrist_clock

    by_tid = {tid.upper(): key for tid, key in cardio_menu.machine_template_ids(catalog).items()}
    cardio_extra = [
        (tid, by_tid[str(tid).upper()])
        for tid in extra
        if str(tid).upper() in by_tid and _kind_of(by_tid[str(tid).upper()], catalog, alias_titles) == KIND_CARDIO
    ]
    if not cardio_extra:
        return {}
    missing = [m for m in movements if m.get("kind") == KIND_CARDIO and m["performed_sets"] == 0]
    out: dict[str, dict[str, Any]] = {}
    if len(missing) == 1 and len(cardio_extra) == 1:
        tid, key = cardio_extra[0]
        gone = missing[0]
        p = next(x for x in programmed if x["movement_key"] == gone["movement_key"])
        exs = performed_exs_by_tid.get(tid, [])
        performed = _performed_cardio_shape(exs, key)
        note, minutes = _performed_note_minutes(exs)
        set_rpes = [float(st["rpe"]) for ex in exs for st in ex.get("sets") or [] if st.get("rpe") is not None]
        hr = adherence_effort.block_hr(exs, effort[0]) if effort else None
        unlogged = not set_rpes and cardio_menu.logged_rpe(note) is None
        rule = cardio_menu.swap_counts(
            p.get("served_kind"),
            note,
            minutes,
            p.get("minutes"),
            max(set_rpes) if set_rpes else None,
            hr=hr,  # #6477: the swap's ride-scoped heart rate is evidence when no RPE is logged (owner ruling 5)
            reference=effort[1].get(hr.get("modality")) if effort and hr and unlogged else None,
        )
        out[key] = {
            **wrist_clock.grade(cardio_note.clock_of(p["notes"], p.get("minutes")), performed),
            "substituted_for": gone["movement_key"],
            "template_id": tid,
            "counts_as_performed": rule["counts"],
            "counting": adherence_effort.summary(rule) | {"served_kind": p.get("served_kind")},
        }
        if rule["counts"]:
            ceiling = p["ceiling"]
            out[key]["intensity"] = {
                **grade_sets(
                    ceiling["rpe"],
                    _cardio_sets_with_note_rpe(exs),
                    progression=p["progression"],
                    tolerance_rpe=tolerance_rpe,
                    last_set_ceiling=ceiling.get("last_set_rpe"),
                ),
                "basis": ceiling["basis"],
            }
        if isinstance(gone.get("shape"), dict):
            gone["shape"]["substituted_by"] = key
        return out
    for tid, key in cardio_extra:
        performed = _performed_cardio_shape(performed_exs_by_tid.get(tid, []), key)
        read = {k: v for k, v in wrist_clock.grade(None, performed).items() if k != "status"}
        out[key] = {**read, "status": "unprogrammed", "template_id": tid}
    return out


def _in_place_effort(p: dict[str, Any], exs: list[dict[str, Any]], hr_by_ex: dict[int, dict[str, Any]], reference: Any) -> dict[str, Any]:
    """#6477: `{"effort": …}` for a programmed cardio block he performed on its own machine (`adherence_effort.in_place`),
    `{}` when he did not perform it."""
    if not exs:
        return {}
    note, minutes = _performed_note_minutes(exs)
    rule = adherence_effort.in_place(p, exs, note, minutes, adherence_effort.block_hr(exs, hr_by_ex), reference)
    return {"effort": adherence_effort.summary(rule)}


def _session_verdict(by_kind: dict[str, Any], whole: dict[str, Any]) -> dict[str, Any]:
    """The session's `as_prescribed`: the LIFTING verdict when the routine programmed any lifting, else the
    cardio verdict (a cardio-only day), else the whole-session one. `scope` names which it is; a cardio
    verdict other than `yes` on a lifting day is carried as one named line, never as the session's verdict."""
    lift, cardio = by_kind.get(KIND_LIFTING), by_kind.get(KIND_CARDIO)
    if lift is None and cardio is None:
        return {**whole, "scope": "session"}
    chosen: dict[str, Any] = lift if lift is not None else cardio
    scope = KIND_LIFTING if lift is not None else KIND_CARDIO
    out = {"verdict": chosen["verdict"], "reasons": list(chosen["reasons"]), "scope": scope}
    if scope == KIND_LIFTING and cardio is not None and cardio["verdict"] != "yes":
        out["cardio_verdict"] = cardio["verdict"]
        out["cardio_note"] = f"cardio graded on its own: {cardio['verdict']}" + (
            f" ({'; '.join(cardio['reasons'])})" if cardio["reasons"] else ""
        )
    return out


def _working(sets: Any) -> int:
    """Count of non-warm-up sets, on IR `Set`s or performed-set dicts (#5008 C4)."""
    n = 0
    for st in sets or []:
        t = st.get("type") if isinstance(st, dict) else getattr(st, "type", None)
        n += 0 if str(t or "").strip().lower() == "warmup" else 1
    return n


def _lift_substitutions(
    programmed: list[dict[str, Any]], performed_by_tid: dict[str, int], catalog: dict[str, Any], registry: dict[str, Any], cache: dict
) -> dict[str, dict[str, Any]]:
    """#6379: {slot template id: link} — `adherence_lift_swap.link` over this module's own catalog lookups. A pair the
    registry's `split` map records (#5773, owner-ruled distinct) is never linked."""
    from health import adherence_lift_swap

    alias_titles = registry.get("titles", {})
    never = frozenset(
        frozenset({str(tid).upper(), str(_ir_movement_to_template(catalog, str((info or {}).get("was_alias_of") or ""), cache)).upper()})
        for tid, info in (registry.get("split") or {}).items()
    )
    return adherence_lift_swap.link(
        programmed,
        performed_by_tid,
        catalog,
        lambda k: _catalog_entry_for(k, catalog),
        lambda k: _movement_title_for_classification(k, catalog, alias_titles),
        lambda k: _kind_of(k, catalog, alias_titles),
        never,
    )


def calculate_adherence(ir: RoutineSpec, performed: dict[str, Any], cardio_hr: dict[str, Any] | None = None) -> dict[str, Any]:
    """`cardio_hr` (#6477) is the workout's stored cardio-HR join (`training.cardio_hr.join_workout`): its ride-scoped heart
    rate per block is effort evidence when no RPE is logged (owner ruling 5, `adherence_effort`)."""
    catalog = _load_catalog()
    cache = _load_template_cache()
    alias_registry = _load_template_aliases()  # #3929's one registry — aliases AND titles read from it
    alias_to_canonical_tid = _resolve_alias_canonical_tids(catalog, cache, alias_registry.get("aliases", {}))
    alias_titles = alias_registry.get("titles", {})
    routine_notes = getattr(ir, "notes", "") or ""
    recovery_branches = ((getattr(ir, "inputs_snapshot", None) or {}) or {}).get("recovery_branches")
    programmed: list[dict[str, Any]] = []
    template_to_key: dict[str, str] = {}
    from training.cardio_menu import served_kind_of
    from training.load_progression import effort_limits

    limits = effort_limits()  # #5052: the charter's ceilings, read once per session
    for ex in ir.exercises:
        tid = _ir_movement_to_template(catalog, ex.movement_key, cache)
        sets = len(ex.sets)
        # #4160 — the title a routine-note clause naming a movement is matched against
        # (SAME lookup #4073 already resolves through; no second matcher).
        movement_title = _movement_title_for_classification(ex.movement_key, catalog, alias_titles) or None
        ceiling = resolve_ceiling(
            ex.movement_key, getattr(ex, "notes", "") or "", routine_notes, recovery_branches, movement_title=movement_title
        )
        if ceiling["rpe"] is None:
            # #4073 — the routine's own words named no ceiling; fall back to the program's
            # class-level default (accessory / anchor pattern) before calling it ungraded.
            ceiling = _program_default_ceiling(ex.movement_key, catalog, alias_titles)
        programmed.append(
            {
                "movement_key": ex.movement_key,
                "template_id": tid,
                "sets": sets,
                "working_sets": _working(ex.sets),
                "notes": getattr(ex, "notes", "") or "",
                # #5428: the block's minutes (its set rows) — a composed cardio note no longer states them
                "minutes": round(sum(int(getattr(st, "duration_seconds", 0) or 0) for st in ex.sets or []) / 60) or None,
                "ceiling": ceiling,
                "progression": _progression_for(ex.movement_key, ex.sets, catalog, alias_titles, limits),
                "served_kind": served_kind_of(ex),  # #5796: the menu kind a swap is counted against (#5505)
            }
        )
        if tid:
            template_to_key[tid] = ex.movement_key

    performed_by_tid: dict[str, int] = {}
    performed_exs_by_tid: dict[str, list[dict[str, Any]]] = {}  # #5374: the performed blocks, for their notes
    performed_sets_by_tid: dict[str, list[dict[str, Any]]] = {}
    performed_working_by_tid: dict[str, int] = {}
    for ex in performed.get("exercises", []):
        tid = ex.get("exercise_template_id")
        if not tid:
            continue
        tid = alias_to_canonical_tid.get(tid, tid)  # #3929 — resolved BEFORE missing/extra
        ex_sets = ex.get("sets", []) or []
        performed_by_tid[tid] = performed_by_tid.get(tid, 0) + len(ex_sets)
        performed_exs_by_tid.setdefault(tid, []).append(ex)
        performed_sets_by_tid.setdefault(tid, []).extend(ex_sets)
        performed_working_by_tid[tid] = performed_working_by_tid.get(tid, 0) + _working(ex_sets)

    hr_by_ex = adherence_effort.ride_hr_by_exercise(performed, cardio_hr)
    reference = adherence_effort.Reference(pacific_date_of(performed.get("start_time")))
    movements: list[dict[str, Any]] = []
    per_muscle_programmed: dict[str, int] = {}
    per_muscle_performed: dict[str, int] = {}
    muscle_of: dict[str, str] = {}
    subs = _lift_substitutions(programmed, performed_by_tid, catalog, alias_registry, cache)  # #6379: a same-purpose swap fills its slot
    for p in programmed:
        src = (subs.get(p["template_id"]) or {}).get("template_id", p["template_id"])  # the substitute's sets, when linked
        performed_sets = performed_by_tid.get(src, 0)
        pct = round(min(1.0, performed_sets / p["sets"]) * 100, 1) if p["sets"] else 0.0
        kind = _kind_of(p["movement_key"], catalog, alias_titles)
        intensity = grade_sets(
            p["ceiling"]["rpe"],
            # #5796: a cardio block's RPE is the one his note logs — the same evidence a counted swap is graded on
            (
                _cardio_sets_with_note_rpe(performed_exs_by_tid.get(p["template_id"], []))
                if kind == KIND_CARDIO
                else performed_sets_by_tid.get(src, [])
            ),
            progression=p["progression"],
            tolerance_rpe=limits.get("tolerance_rpe"),  # #5058: within the charter's tolerance is never a breach
            last_set_ceiling=p["ceiling"].get("last_set_rpe"),
        )
        intensity["basis"] = p["ceiling"]["basis"]
        intensity["movement_class"] = p["progression"].get("movement_class")  # #5058: the ceiling-change proposal groups by it
        movements.append(
            {
                "movement_key": p["movement_key"],
                "programmed_sets": p["sets"],
                "performed_sets": performed_sets,
                # #5008 C4: the counts above include warm-ups (#3714, unchanged); these are the working-set twins the
                # self-added-volume report reads, so a warm-up is never "programmed" or "added" volume
                "programmed_working_sets": p["working_sets"],
                "performed_working_sets": performed_working_by_tid.get(src, 0),
                **({"substituted_by": subs[p["template_id"]]} if p["template_id"] in subs else {}),
                "pct": pct,
                "intensity": intensity,
                "kind": kind,  # #5058: lifting and cardio are graded apart
                **(
                    {
                        "shape": _cardio_shape(
                            p["notes"], performed_exs_by_tid.get(p["template_id"], []), p.get("minutes"), p["movement_key"]
                        ),
                        **_in_place_effort(p, performed_exs_by_tid.get(p["template_id"], []), hr_by_ex, reference),
                    }
                    if kind == KIND_CARDIO
                    else {}
                ),
            }
        )
        muscle = credited_muscle(_catalog_entry_for(p["movement_key"], catalog)) or "unknown"  # #6384: a volume credit counts
        muscle_of[p["movement_key"]] = muscle
        per_muscle_programmed[muscle] = per_muscle_programmed.get(muscle, 0) + p["sets"]
        per_muscle_performed[muscle] = per_muscle_performed.get(muscle, 0) + performed_sets

    missing = [m["movement_key"] for m in movements if m["performed_sets"] == 0]
    programmed_tids = {p["template_id"] for p in programmed if p["template_id"]}
    extra = [tid for tid in performed_by_tid if tid not in programmed_tids and tid not in {s["template_id"] for s in subs.values()}]

    per_muscle = {
        muscle: round(min(1.0, per_muscle_performed.get(muscle, 0) / max(1, sets)) * 100, 1)
        for muscle, sets in per_muscle_programmed.items()
    }
    total_programmed = sum(per_muscle_programmed.values())
    total_performed = sum(min(per_muscle_programmed[m], per_muscle_performed.get(m, 0)) for m in per_muscle_programmed)
    overall_pct = round((total_performed / total_programmed) * 100, 1) if total_programmed else 0.0

    intensity_adherence = _intensity_rollup(movements)
    extra_cardio = _extra_cardio_shapes(
        movements,
        programmed,
        performed_exs_by_tid,
        extra,
        catalog,
        alias_titles,
        tolerance_rpe=limits.get("tolerance_rpe"),
        effort=(hr_by_ex, reference),
    )
    by_kind = _as_prescribed_by_kind(movements, muscle_of, extra_cardio)

    return {
        "overall_pct": overall_pct,
        # #3714: name the dimension on the number so nothing can read set completion
        # as "trained as prescribed". The two dimensions below are never averaged.
        "overall_pct_dimension": "sets_only",
        "sets_adherence": {
            "pct": overall_pct,
            "programmed_sets": total_programmed,
            "performed_sets": total_performed,
        },
        "intensity_adherence": intensity_adherence,
        # #5058 (owner ruling 2026-10-23): the lifting verdict on a lifting day; cardio is graded on its own
        "as_prescribed": _session_verdict(by_kind, _as_prescribed(overall_pct, intensity_adherence, movements)),
        "as_prescribed_by_kind": by_kind,
        "per_muscle": per_muscle,
        "movements": movements,
        "missing": missing,
        "extra": extra,
        "substitutions": list(subs.values()),  # #6379: each lifting slot a same-purpose exercise was done in place of
    }


def _best_by_overlap(candidates: list[RoutineSpec], performed: dict[str, Any]) -> tuple[RoutineSpec | None, str | None]:
    """When several routines were pushed for one day (ideal/floor/re-entry siblings),
    pick the one whose programmed template-ids best overlap what was actually performed.
    Returns (ir, "date_overlap") or (None, None) on a zero-overlap or a tie — we do not
    guess between equally-plausible plans (ADR-104)."""
    catalog = _load_catalog()
    cache = _load_template_cache()
    alias_to_canonical_tid = _resolve_alias_canonical_tids(catalog, cache, _load_template_aliases().get("aliases", {}))
    performed_tids = {
        alias_to_canonical_tid.get(t, t)  # #3929 — same alias resolution as calculate_adherence
        for t in (ex.get("exercise_template_id") for ex in performed.get("exercises", []))
        if t
    }
    scored: list[tuple[int, RoutineSpec]] = []
    for c in candidates:
        prog_tids = {t for t in (_ir_movement_to_template(catalog, ex.movement_key, cache) for ex in c.exercises) if t}
        scored.append((len(prog_tids & performed_tids), c))
    scored.sort(key=lambda s: s[0], reverse=True)
    if not scored or scored[0][0] == 0:
        return None, None
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None, None  # a genuine tie — don't fabricate a match
    return scored[0][1], "date_overlap"


def resolve_routine_for_workout(performed: dict[str, Any]) -> tuple[RoutineSpec | None, str | None, list[RoutineSpec]]:
    """THE routine<->workout matcher (#4177) — the one derivation every adherence reader shares.

    Given a RAW Hevy /v1/workouts item, return ``(ir, match_method, candidates)``:

      1. ``hevy_routine_id`` — the workout carries the Hevy routine id it was started from;
         reverse the id-map to our routine_id. Immune to the UTC-date keying bug, and to
         the day the session was actually done (a routine dated D performed on D-1 still
         resolves to ITS routine). Hevy reuses a routine id across cycles, so the answer is
         the routine committed to it most recently BEFORE the workout started (#6422,
         ``routine_repo.routine_for_hevy_id_at``), not the id's latest link for all time.
      2. ``date_single`` — no id link; exactly one routine was pushed for the workout's
         Pacific calendar day. "Pushed" is enforced in the repo listing (#6382,
         ``list_by_date_range(pushed_only=True)``): a draft that never reached Hevy, or an
         archived routine, is not a candidate — a day with none is ad_hoc.
      3. ``date_overlap`` — several routines for that day; the one whose programmed
         template-ids best overlap what was performed (``_best_by_overlap``; a tie or a
         zero overlap resolves to nothing rather than a guess, ADR-104).

    ``candidates`` is the day's routine list when the date path ran (empty otherwise), so
    a caller can name an ambiguous result instead of grading a stranger's session.

    Ingestion (``derive_adherence``) and the MCP readback (``mcp.hevy_readback_report.
    action_adherence`` via ``find_workout_for_routine``) BOTH call this — the pre-#4177
    readback kept a private date-only matcher and graded the 09-25-dated Lower-heavy
    (done early, on 09-24) against Friday's Upper session: 0/12 sets, 9 extras.
    """
    from common.pacific_time import pacific_date_of
    from training import routine_repo

    pac_date = pacific_date_of(performed.get("start_time"))
    ir: RoutineSpec | None = None
    match_method: str | None = None
    candidates: list[RoutineSpec] = []

    hevy_rid = str(performed.get("routine_id") or "").strip()
    if hevy_rid:
        ir = routine_repo.routine_for_hevy_id_at(hevy_rid, performed.get("start_time"))  # #6422: the one pushed before it
        if ir:
            match_method = "hevy_routine_id"

    if ir is None and pac_date:
        # #6382: only a routine he was SHOWN — pushed to Hevy and not archived; a draft or an archived plan is never a match
        candidates = routine_repo.list_by_date_range(pac_date, pac_date, pushed_only=True)
        if len(candidates) == 1:
            ir, match_method = candidates[0], "date_single"
        elif len(candidates) > 1:
            ir, match_method = _best_by_overlap(candidates, performed)

    return ir, match_method, candidates


def find_workout_for_routine(ir: RoutineSpec, workouts: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str | None]:
    """The inverse question, answered by the SAME derivation: which of these performed
    workouts was ``ir``? (#4177)

    Walks ``workouts`` in the order given (Hevy returns newest first) and returns the
    first one that ``resolve_routine_for_workout`` resolves to ``ir.routine_id``, with
    the match method it resolved by. Returns ``(None, None)`` when none does — the caller
    says ``no_workout_for_routine``; it never falls back to "whatever was done on the
    routine's date", which is exactly how a different routine's session got graded.
    """
    for w in workouts:
        resolved, method, _ = resolve_routine_for_workout(w)
        if resolved is not None and getattr(resolved, "routine_id", None) == ir.routine_id:
            return w, method
    return None, None


def _session_time(performed: dict[str, Any], ir: RoutineSpec | None) -> dict[str, Any] | None:
    """#5799: the session's measured lifting minutes beside its routine's estimate and the ceiling (`training.session_time`).
    Fail-soft: a measurement error leaves the field None and never costs the adherence record."""
    try:
        from training import session_time

        movements = ((_load_catalog() or {}).get("movements") or {}) if ir is not None else {}
        return session_time.measure(performed, ir, movements)
    except Exception as e:  # noqa: BLE001 — a projection; never break ingestion
        logger.warning("session_time measure failed (non-fatal): %s", type(e).__name__)
        return None


def derive_adherence(raw_workout: dict[str, Any], cardio_hr: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """On-ingest deviation readback (#412): match a performed Hevy workout to the plan
    that was pushed for it, and compute programmed-vs-performed adherence.

    `raw_workout` is the RAW Hevy /v1/workouts item — it carries `routine_id`,
    `start_time`, and `exercises[].exercise_template_id` + `sets[]`. Do NOT pass the
    normalized record: normalization renames `exercise_template_id` → `template_id`,
    which would break the template match.

    Returns exactly one of (never raises — a projection must never break ingestion):
      • {"status": "matched",   "matched_routine_id", "match_method", "routine_target_date",
         "workout_pacific_date", "computed_at", **calculate_adherence(...)}
      • {"status": "ad_hoc",    "matched_routine_id": None, ...}      — no pushed plan
      • {"status": "ambiguous", "candidate_routine_ids": [...], ...}  — plans existed, none matched confidently
      • None                                                          — unexpected error (logged, non-fatal)

    ad_hoc / ambiguous deliberately omit every pct / movement field so nothing downstream
    can render a fabricated number (ADR-104).

    `cardio_hr` (#6477): the same workout's cardio-HR join, when the caller has it (ingest attaches it first; the hourly
    rejoin re-grades with the fresh one) — the block heart rate the effort evidence reads."""
    try:
        from common.pacific_time import pacific_date_of

        performed = raw_workout or {}
        pac_date = pacific_date_of(performed.get("start_time"))
        base = {
            "workout_pacific_date": pac_date,
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }

        ir, match_method, candidates = resolve_routine_for_workout(performed)

        if ir is None:
            if candidates:  # plans existed but none matched confidently → say so, don't guess
                return {
                    **base,
                    "status": "ambiguous",
                    "matched_routine_id": None,
                    "candidate_routine_ids": [getattr(c, "routine_id", None) for c in candidates],
                }
            return {**base, "status": "ad_hoc", "matched_routine_id": None, "session_time": _session_time(performed, None)}

        return {
            **base,
            "status": "matched",
            "matched_routine_id": getattr(ir, "routine_id", None),
            "match_method": match_method,
            "routine_target_date": getattr(ir, "target_date", None),
            **calculate_adherence(ir, performed, cardio_hr),
            "session_time": _session_time(performed, ir),  # #5799: measured lifting minutes vs the estimate and the ceiling
        }
    except Exception as e:  # noqa: BLE001 — deviation is a projection; never break ingestion
        logger.warning("adherence derive failed (non-fatal): %s", e)
        return None
