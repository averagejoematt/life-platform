"""tests/test_next_rep_target_6017.py — a lift held for reps names TODAY's rep, one more than last time (#6017).

Owner-approved 2026-12-06. The evidence: a volume-day anchor sat at the same reps on every set for six sessions under a note
that only named the far end ("all sets to 12 reps, then up"). The hold now reads `Same load: 11 reps today, 12 then up.` —
one phone line, accepted by the note grammar — when a rep was in hand. Synthetic fixtures (no reading from the owner's data).

Mutation controls, run on the lane: (M1) `next_rep_target` returns None always -> the named-rep tests red; (M2) drop the RPE
evidence test -> the no-RPE and the grind tests red; (M3) `nxt <= rep_hi` -> the at-the-top test reds.
"""

from __future__ import annotations

import os
import pathlib
import sys

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

_REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "lambdas"))

from training import hevy_note_grammar as g, live_load  # noqa: E402

LB = 0.45359237
TARGET = 9.0  # a volume-day compound's working RPE (`effort_targets.volume_compound`)


def row(date: str, *sets: tuple[float, int, float | None], role: str = "upper_volume") -> dict:
    return {"date": date, "role": role, "sets": [{"kg": lb * LB, "reps": r, "rpe": rpe} for lb, r, rpe in sets]}


def decide(rows: list[dict], lo: int = 8, hi: int = 12, **kw) -> dict:
    d = live_load.decide(rows, lo, hi, "dumbbell", target_rpe=TARGET, **kw)
    assert d is not None
    return d


# two volume-day exposures, most recent first (synthetic)
ROW_1130 = row("2026-11-30", (60, 10, 8), (60, 10, 8.5), (60, 10, 9))
ROW_1123 = row("2026-11-23", (60, 10, 9), (60, 10, 9.5), (60, 10, 9.5))


def test_the_stuck_row_names_eleven_today():
    d = decide([ROW_1130, ROW_1123])
    assert (d["mode"], d["why"], d["next_reps"]) == ("hold", "reps first", 11), d
    assert d["clause"] == "Same load: 11 reps today, 12 then up."
    assert abs(d["kg"] - 60 * LB) < 0.01  # the load is untouched: the rule only names a rep


def test_the_line_is_one_phone_line_and_the_grammar_accepts_it():
    clause = decide([ROW_1130, ROW_1123])["clause"]
    assert g.phone_lines(clause) == 1 and len(clause) <= g.PHONE_CHARS
    assert g.HELD_TOP_RE.match(clause) and g.REASON_RE.match(clause)
    assert g.HELD_TOP_RE.match("Same load: all sets to 12 reps, then up.")  # the standing line still reads


def test_the_target_is_one_over_the_fewest_reps_at_the_load():
    d = decide([row("2026-11-30", (60, 11, 8), (60, 10, 9), (60, 9, 9.5))])
    assert d["next_reps"] == 10 and d["clause"] == "Same load: 10 reps today, 12 then up."


def test_no_logged_rpe_names_nothing():
    """Owner ruling 6: absence is not evidence — the standing line stays."""
    d = decide([row("2026-11-30", (60, 10, None), (60, 10, None), (60, 10, None))])
    assert "next_reps" not in d and d["clause"] == "Same load: all sets to 12 reps, then up."


def test_a_grind_is_never_asked_for_one_more():
    d = decide([row("2026-11-30", (60, 10, 9.5), (60, 10, 10), (60, 10, 10))])
    assert "next_reps" not in d and "today" not in d["clause"], d


def test_one_rep_short_of_the_top_keeps_the_standing_line():
    """At 11 of 12 the next rep IS the top, which the standing line already names."""
    d = decide([row("2026-11-30", (60, 11, 8), (60, 11, 8.5), (60, 11, 9))])
    assert "next_reps" not in d and d["clause"] == "Same load: all sets to 12 reps, then up."
    # a heavy anchor at 5 in a 4–6 range: the same — the line already says 6
    h = live_load.decide([row("2026-12-02", (70, 5, 9), (70, 5, 9), role="upper_heavy")], 4, 6, "dumbbell", target_rpe=9.0)
    assert h is not None and "next_reps" not in h


def test_nothing_else_about_the_decision_moves():
    """The step up, the wait for a second topped session and the hold reasons are the load model's, untouched."""
    top = row("2026-11-30", (60, 12, 8), (60, 12, 8.5), (60, 12, 9))
    assert decide([top, top | {"date": "2026-11-23"}])["mode"] == "up"
    assert decide([top, ROW_1123])["why"] == "the top once: twice running first"
    held = decide([ROW_1130, ROW_1123], hold="slump week")
    assert held["clause"] == "Same load: slump week." and "next_reps" not in held


def test_next_rep_target_is_pure_and_bounded():
    sets = ROW_1130["sets"]
    before = [dict(s) for s in sets]
    assert live_load.next_rep_target(sets, 12, TARGET) == 11 and sets == before
    assert live_load.next_rep_target([], 12, TARGET) is None
    assert live_load.next_rep_target(sets, 10, TARGET) is None  # already at the top


def test_a_lift_trained_on_both_days_still_gets_todays_rep():
    """The PREVIOUS explainer replaces the hold line when Hevy's PREVIOUS column shows the other day's load (heavy day last,
    volume day today) — the case of every anchor with two roles. It carries the rep, on one phone line."""
    heavy = row("2026-12-02", (70, 5, 9), (70, 5, 9), role="upper_heavy")
    d = decide([ROW_1130, ROW_1123])
    line = live_load.previous_clause(d, [ROW_1130, ROW_1123], [heavy, ROW_1130, ROW_1123], "dumbbell", "2026-12-07")
    assert line == "Lighter: PREVIOUS was heavy. 11 reps.", line
    assert g.phone_lines(line) == 1 and g.REASON_RE.match(line)
    # no rep in hand: the standing explainer, word for word
    plain = {k: v for k, v in d.items() if k != "next_reps"}
    old = live_load.previous_clause(plain, [ROW_1130, ROW_1123], [heavy, ROW_1130, ROW_1123], "dumbbell", "2026-12-07")
    assert old == "Lighter: PREVIOUS was the heavy day."
