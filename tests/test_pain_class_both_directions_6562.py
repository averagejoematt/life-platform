"""#6562 (owner ruling 2026-12-10): the single pain authority (`training_notes_pain.pain_class`, #6467) reads both directions.

UNDER-READS (closed first, never traded away): a pulled / strained / tweaked muscle, shin splints, numbness and tingling were
`None`, so training continued through them. They are `pain` now.

OVER-READS: an EXPLICIT resolution ("gone", "resolved", "went away") or a stated 0/10 straight after the pain word is not pain.
Conservative by construction: an improvement ("better", "gone down", "mostly gone", "2/10") stays pain, as does a resolution with
a return cue, a 0/10 beside a higher score, and a note naming a resolved site AND a new pain.

'sharp' is read as a WORD by the live rules (the mild line, the flag's reach, the low-discomfort set), never a substring.

Every phrase is synthetic. Each table is one test that reports every offender (one gate per table, not per phrase).
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas"))

from training import training_notes as tn  # noqa: E402
from training.training_notes_pain import PAIN, classify_pain, mentions_sharp, pain_class  # noqa: E402

# ── under-reads: must be pain ─────────────────────────────────────────────────────────────────────────────────────────────────
UNDER_READS = [
    "pulled my calf",
    "Pulled my calf on the last set",
    "pulled a hamstring",
    "pulled hamstring last week, careful",
    "pulled my left calf warming up",
    "pulled a muscle in my back",
    "pulled something in my hip",
    "pulled my groin",
    "pulled my back",
    "calf pull on the second set",
    "hamstring pull, stopped",
    "strained my calf",
    "tweaked my calf",
    "shin splints flaring",
    "shin splints",
    "shin splint on the left leg",
    "shinsplints again",
    "numbness",
    "numbness in my fingers on the carry",
    "left hand went numb",
    "toes numb after the bike",
    "tingling",
    "tingling down my arm",
    "fingers tingly on deadlifts",
    "pins and needles in my hand",
    # the kit rule (#6467) never takes a nerve word: a strap that numbs a hand is still pain
    "strap digging in, hand went numb",
]

# ── over-reads: explicit resolution / 0/10 is not pain ────────────────────────────────────────────────────────────────────────
OVER_READS = [
    "knee pain gone",
    "knee pain 0/10",
    "knee pain resolved",
    "Knee pain is gone now",
    "knee pain has gone away",
    "knee pain went away",
    "knee pain fully resolved",
    "knee pain: 0/10",
    "knee pain - gone",
    "0/10 knee pain",
    "knee pain 0 out of 10",
    "knee pain is at 0/10 today",
    "knee pain down to 0/10",
    "shin splints resolved",
    "numbness gone",
    "knee pain 0/10, RPE 8/10",
    # the negations that already worked stay working
    "no knee pain",
    "pain-free today",
    "no numbness",
    "no tingling today",
]

# ── conservative: an improvement, a partial or a returning resolution, and a mixed note stay pain ─────────────────────────────
STAYS_PAIN = [
    "knee pain is better",
    "knee pain better today",
    "knee pain 2/10",
    "knee pain 1/10",
    "knee pain gone down",
    "knee pain has gone down to 2/10",
    "knee pain mostly gone",
    "knee pain almost gone",
    "knee pain basically gone",
    "knee pain gone until the last set",
    "knee pain gone then came back",
    "knee pain gone. came back on set 3",
    "knee pain resolved but flared on lunges",
    "knee pain gone but shoulder pain today",
    "knee pain resolved, new hip pain",
    "knee pain 0/10 warm-up, 4/10 top set",
    "not sure knee pain gone",
    "knee pain still there",
]

# ── lift cues and substring look-alikes: not pain ─────────────────────────────────────────────────────────────────────────────
NOT_PAIN = [
    "pulled 315 off the floor",
    "pulled the bar into my hips",
    "pulled my shoulders back and down",
    "pulled my shoulder blades together",
    "pulled to my chest",
    "lat pull down felt good",
    "tricep pull down 3 sets",
    "band pull apart superset",
    "number of sets 3",
    "mind-numbing treadmill session",
    "used a sharpie to mark the bar",
]


def _offenders(phrases: list[str], want) -> list[str]:
    return [f"{p!r} -> {pain_class(p)!r}" for p in phrases if not want(pain_class(p))]


def test_under_reads_are_pain():
    bad = _offenders(UNDER_READS, lambda c: c == PAIN)
    assert not bad, "under-read (must be pain):\n  " + "\n  ".join(bad)


def test_under_read_phrases_enter_the_net_and_the_record():
    # the net is over-inclusive by design: a phrase pain_class calls pain must be in it, and the extractor's record must carry
    # the pain_discomfort signal and pain_net every reader looks for
    bad = [p for p in UNDER_READS if not tn.pain_lexicon_hit(p)]
    assert not bad, f"phrases outside the pain net: {bad}"
    for p in UNDER_READS:
        signals, net, cls = classify_pain([], False, p, None)
        assert cls == PAIN and net and any(s.get("class") == "pain_discomfort" and s.get("severity") == PAIN for s in signals), p


def test_explicit_resolution_is_not_pain():
    bad = _offenders(OVER_READS, lambda c: c != PAIN)
    assert not bad, "over-read (explicit resolution / 0/10 must not be pain):\n  " + "\n  ".join(bad)


def test_improvement_partial_return_and_mixed_notes_stay_pain():
    bad = _offenders(STAYS_PAIN, lambda c: c == PAIN)
    assert not bad, "conservative side lost (must stay pain):\n  " + "\n  ".join(bad)


def test_lift_cues_and_lookalikes_are_not_pain():
    bad = _offenders(NOT_PAIN, lambda c: c != PAIN)
    assert not bad, "false pain on a lift cue / look-alike:\n  " + "\n  ".join(bad)


def test_sharp_is_a_word_in_every_live_rule():
    from training import live_pain, live_safety

    words = {"sharp pain in the knee": True, "knee felt SHARP": True, "sharply worse": True, "not sharp": True}
    lookalikes = {"used a sharpie on the plate": False, "sharpened my bracing cue": False, "sharpen the setup": False}
    bad = [p for p, want in {**words, **lookalikes}.items() if mentions_sharp(p) is not want]
    assert not bad, f"mentions_sharp wrong on: {bad}"
    # the mild line (live_safety.mild) reads 'sharp' as a word: a 2/10 note with a sharpie in it is still mild
    assert live_safety.mild("knee 2/10, marked the bar with a sharpie")
    assert not live_safety.mild("knee 2/10 but sharp")
    # the low-discomfort set (live_pain) — same word rule on the latest note per template
    workouts = [{"date": "2026-01-05", "exercises": [{"template_id": "T1", "notes": "elbow 2/10, sharpened the grip cue"}]}]
    assert "T1" in live_pain.low_discomfort(workouts)
