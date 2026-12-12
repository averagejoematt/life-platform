"""tests/test_character_mind_journal_habits_6293.py — #6293 v1.12.0: the last journaling-frequency path into Mind.

Owner ruling 2026-12-11 on #6293: "keep and fix — a public number that partly measures how much he writes (ADR-104)."
Engine v1.10.0 already removed `journal_consistency` and `values_alignment` and took Relationships out. One path was
left: on a day whose habit record is TIER-WEIGHTED (the core-12 set not armed), `t1_habit_compliance` read the record's
tier-1 share, and the Morning and Evening Journal habits are tier-1 habits. The record stores only the share, so the
journal ticks cannot be taken back out of it; v1.12.0 does not compute t1 on such a day (out of the sum AND the
coverage, never a zero). Core-set days and days with no habit record are unchanged.

Four checks:
  * the SET — every journal-derived input a compute day can carry moves no private score (one test, every offender);
  * the core-12 set the charter defines holds no journal habit (what keeps a core-set day's t1 journal-free);
  * PRIVACY — the public variant the live compute attaches is byte-identical whether or not he journaled, and names no
    journal-derived field;
  * BEFORE/AFTER on a synthetic fixture — the v1.11.0 arithmetic rebuilt through the engine's own weighting function.

Every fixture is synthetic. The engine runs under the repo config (the deployable twin of the S3 config).
"""

import copy
import json
import sys
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO / "scripts"))

import backfill_public_variant as B  # noqa: E402
from health import (
    character_engine as ce,  # noqa: E402
    character_public,  # noqa: E402
)

CONFIG = json.loads((REPO / "config" / "character_sheet.json").read_text(encoding="utf-8"))
MIND = CONFIG["pillars"]["mind"]["components"]
GENESIS = "2026-09-06"

# A tier-weighted habit record (the shape daily-metrics-compute wrote before the core-12 set was armed).
TIER_RECORD = {"scoring_method": "tier_weighted_v1", "tier0_pct": 0.7, "tier1_pct": 0.4}
CORE_RECORD = {"scoring_method": "core_set_v1", "core_pct": 0.7}


def _journal_day(d: str) -> dict:
    """Every journal-derived input a compute day can carry: the entries, the merged view, the 14-day count, the
    enrichment's flourishing row (the model's values and social reads)."""
    return {
        "journal_entries": [{"sk": f"DATE#{d}#journal#evening", "enriched_mood": 5, "enriched_social_quality": "deep"}],
        "journal": {"themes": ["friends", "family"], "mood_avg": 9.0},
        "journal_14d_count": 14,
        "flourishing": {"values_lived_count": 4, "social_quality_score": 10.0, "enrichment_model": "synthetic-model"},
    }


def _ticked(record: dict) -> dict:
    """The same habit record with the two journal habits ticked: on a tier-weighted day the tier-1 share rises."""
    out = dict(record)
    if "tier1_pct" in out:
        out["tier1_pct"] = 0.9
    return out


# The set: (name, how the day changes when he journals). A member that moves any private score is an offender.
JOURNAL_SET = (
    ("journal_entries", lambda day: day.update(journal_entries=_journal_day(day["date"])["journal_entries"])),
    ("journal (merged view)", lambda day: day.update(journal=_journal_day(day["date"])["journal"])),
    ("journal_14d_count", lambda day: day.update(journal_14d_count=14)),
    ("flourishing (values, social)", lambda day: day.update(flourishing=_journal_day(day["date"])["flourishing"])),
    ("journal habits in the tier-1 share", lambda day: day.update(habit_scores=_ticked(day["habit_scores"]))),
)


def _day(d: str, habit_record: dict) -> dict:
    """A synthetic, fully-measured day with no journal at all."""
    return {
        "date": d,
        "sleep": {"sleep_duration_hours": 7.4, "sleep_efficiency_pct": 88, "deep_sleep_pct": 0.18, "rem_sleep_pct": 0.21},
        "apple": {"steps": 9000, "blood_glucose_time_in_range_pct": 90},
        "bp_data": {"systolic": 118, "diastolic": 76},
        "whoop": {"resting_heart_rate": 56},
        "strava_7d": [],
        "hevy_workout_days_7d": ["a", "b"],
        "macrofactor": {"calories_kcal": 2300, "protein_g": 175},
        "latest_weight": 250.0,
        "habit_scores": dict(habit_record),
        "habit_scores_status": "ready",
        "state_of_mind": {"som_avg_valence": 0.2},
        "vice_streaks": {"synthetic_a": 6},
        "reading_session_days_7d": ["d1", "d2"],
        "data_completeness_pct": 80.0,
        "todoist": {"overdue_count": 1},
        "journal_14d_count": 0,
        "journal_entries": [],
        "journal": None,
        "flourishing": None,
        "engagement_state": {
            "presence_class": "present",
            "gap_days": 0,
            "planned_pause": False,
            "public": {"presence_class": "present", "gap_days": 0, "planned_pause": False},
        },
    }


def _days(n: int) -> list:
    return [(date.fromisoformat(GENESIS) + timedelta(days=i)).isoformat() for i in range(n)]


def _chain(n: int, habit_record: dict, journals_on=frozenset(), member=None):
    """The live compute's per-day path: method 1, then the public variant attached to it. ``journals_on`` are the day
    indexes on which he journals — every JOURNAL_SET member applied, or only ``member`` when one is named."""
    records = {}
    for i, d in enumerate(_days(n)):
        data = _day(d, habit_record)
        if i in journals_on:
            for name, apply in JOURNAL_SET:
                if member is None or name == member:
                    apply(data)
        hist = B.window_records(records, d)
        data.update(ce.derive_consistency_inputs(hist, d))
        prev = B.previous_record(records, d)
        rec = ce.compute_character_sheet(data, prev, B.raw_histories(hist), CONFIG)
        reason = character_public.attach_public_variant(rec, data, prev, hist, CONFIG)
        assert reason is None, reason
        rec.pop("progression_transitions", None)
        rec["sk"] = f"DATE#{d}"
        records[d] = B.as_stored(rec)
    return records


PRIVATE_KEYS = ("pillar_mind", "pillar_consistency", "character_level", "character_xp", "character_mood")


def _private_view(records: dict) -> str:
    return json.dumps({d: {k: r.get(k) for k in PRIVATE_KEYS} for d, r in records.items()}, sort_keys=True, default=str)


def _public_view(records: dict) -> str:
    out = {}
    for d, r in records.items():
        block = copy.deepcopy(r[character_public.PUBLIC_KEY])
        block.pop("computed_at", None)
        out[d] = {"public": block, "transitions": r.get("public_progression_transitions")}
    return json.dumps(out, sort_keys=True, default=str)


def _v1_11_mind(data: dict) -> float:
    """Mind under engine v1.11.0, rebuilt through the engine's own weighting: v1.12.0's computed components with the
    tier-1 share put back exactly as v1.11.0 read it."""
    _raw, details = ce.compute_mind_raw(data, CONFIG)
    scores = {k: v["score"] for k, v in details.items() if not k.startswith("_") and isinstance(v, dict)}
    hs = data.get("habit_scores") or {}
    if "t1_habit_compliance" not in scores:
        t1 = hs.get("tier1_pct")
        scores["t1_habit_compliance"] = None if t1 is None else round(t1 * 100, 1)
    return ce._weighted_pillar_score(scores, MIND)[0]


# ══════════════════════════════════════════════════════════════════════════════


def test_set_no_journal_derived_input_moves_a_private_score():
    """THE SET. Each journal-derived input, varied alone on half the days of a 14-day chain, under both habit-record
    shapes: the private Mind, Consistency, level, XP and mood are identical to the chain in which he never journals.
    Every offender is reported. Control: under v1.11.0's arithmetic the tier-1 member DID move Mind (the test can red)."""
    offenders = []
    on = frozenset(range(0, 14, 2))
    for label, record in (("tier-weighted", TIER_RECORD), ("core-set", CORE_RECORD)):
        base = _private_view(_chain(14, record))
        for name, _apply in JOURNAL_SET:
            if _private_view(_chain(14, record, on, member=name)) != base:
                offenders.append(f"{label}: {name}")
    assert offenders == [], f"journal-derived inputs still reach a private score: {offenders}"

    quiet = _day("2026-09-10", TIER_RECORD)
    ticked = _day("2026-09-10", _ticked(TIER_RECORD))
    assert _v1_11_mind(quiet) != _v1_11_mind(ticked), "control: v1.11.0 scored the journal habits through the tier-1 share"
    assert ce.compute_mind_raw(quiet, CONFIG) == ce.compute_mind_raw(ticked, CONFIG)


def test_the_core_set_the_charter_defines_holds_no_journal_habit():
    """A core-set day's t1 is the core-12 share, so it stays journal-free only while the core set holds no journal habit.
    This pins the charter's twelve (ids and labels). The registry flags that map habits onto them are owner data and
    are not readable here."""
    charter = json.loads((REPO / "config" / "training_charter.json").read_text(encoding="utf-8"))
    core = charter["habits"]["core"]
    assert core, "the charter's core set is empty"
    named = [e for e in core if "journal" in f"{e.get('id', '')} {e.get('label', '')}".lower()]
    assert named == []


def test_no_journal_derived_field_reaches_the_public_output():
    """PRIVACY. Two 21-day chains, tier-weighted habit records, identical except that in one he journals on a third of
    the days (every JOURNAL_SET member, the journal habits included). The public variant the live compute attaches —
    block and transitions — is byte-identical, and its text names no journal-derived field. The method-1 records are
    the control that the journal inputs were really there: their stored habit record differs."""
    quiet = _chain(21, TIER_RECORD)
    journaled = _chain(21, TIER_RECORD, frozenset(range(0, 21, 3)))
    assert _public_view(quiet) == _public_view(journaled)
    for name in ("journal", "flourishing", "values_alignment", "values_lived", "social_quality", "enriched_"):
        assert name not in _public_view(journaled).lower(), name

    # The public receipt names input rows from public sources only: a journal or flourishing row key never reaches it.
    rows = [
        {"pk": "USER#matthew#SOURCE#notion", "sks": ["DATE#2026-09-06#journal#evening"]},
        {"pk": "USER#matthew#SOURCE#flourishing", "sks": ["DATE#2026-09-06"]},
        {"pk": "USER#matthew#SOURCE#whoop", "sks": ["DATE#2026-09-06"]},
    ]
    assert [r["pk"].split("#SOURCE#")[-1] for r in character_public.public_input_rows(rows)] == ["whoop"]


def test_before_and_after_on_a_synthetic_fixture():
    """BEFORE (v1.11.0) and AFTER (v1.12.0) Mind on one synthetic day, per habit-record shape. Direction only:

    * tier-weighted, journal habits ticked (tier-1 share above the day's other components) — Mind falls;
    * tier-weighted, journal habits not ticked (tier-1 share below them) — Mind rises;
    * core-set record, or no habit record at all — Mind unchanged.
    """
    ticked = _day("2026-09-10", _ticked(TIER_RECORD))
    unticked = _day("2026-09-10", dict(TIER_RECORD, tier1_pct=0.1))
    core = _day("2026-09-10", CORE_RECORD)
    none = _day("2026-09-10", {})
    none["habit_scores"] = None

    after = {k: ce.compute_mind_raw(v, CONFIG)[0] for k, v in (("ticked", ticked), ("unticked", unticked), ("core", core), ("none", none))}
    before = {k: _v1_11_mind(v) for k, v in (("ticked", ticked), ("unticked", unticked), ("core", core), ("none", none))}
    assert after["ticked"] < before["ticked"]
    assert after["unticked"] > before["unticked"]
    assert after["core"] == before["core"]
    assert after["none"] == before["none"]
    # On the no-record day both habit components still score 0 at full weight (the owner's two-state rule).
    _raw, d = ce.compute_mind_raw(none, CONFIG)
    assert d["_absent_behaviors"][:2] == ["t0_habit_compliance", "t1_habit_compliance"]
    # The tier-weighted day's coverage is not lowered by the component that is no longer computed.
    assert ce.compute_mind_raw(ticked, CONFIG)[1]["_data_coverage"] == 1.0
