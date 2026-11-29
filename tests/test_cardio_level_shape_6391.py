"""tests/test_cardio_level_shape_6391.py — a multi-level bike note parses to a STRUCTURED shape (#6391).

Before this, `cardio_progression.structured_level` returned `level=None` for every multi-level ride (status
`multi_level_session`, by design) and read his 11-20 ramp note — "Up every minute to level 20 from 10 and then down" —
as `ok`, level 20: the ONE "level N" token in it is the ramp's peak, and "from 10" carries no level word. A replay as of
11-21 would have served an easy ride at L20.

The fixtures are his stored cycling notes, verbatim (the last 60 days, Hevy cycling template D8F7F851, read 2026-11-29).
The treadmill grammar (`cardio_menu.walk_dose_of`) is untouched; its negative control is below. No clock is read.
"""

from __future__ import annotations

import os
import pathlib
import sys

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))

from training import (
    cardio_menu as cm,  # noqa: E402
    cardio_note as cn,  # noqa: E402
    cardio_progression as cp,  # noqa: E402
)

CYCLING_TID = "D8F7F851"

# his stored notes, verbatim
RAMP = "Up every minute to level 20 from 10 and then down"  # 2026-11-20
SURGES = "Mostly level 12 with some 15 and 5 mins of level 20"  # 2026-11-17
SURGES_FLAT = "Mostly flat level 11, some slight phases of l15"  # 2026-11-13
INTERVALS_3 = "Level 10 for 5 mins, level 12 for 5 mins, level 15 for 5 mins, repeat 3 times"  # 2026-11-27
INTERVALS_2 = "I did level 10 for 5 mins then level 15 for 5 mins repeated"  # 2026-11-08
CLOCK = "8/12 for 2 mins for 20 mins\n8/14 for 2 mins for 20 mins \n8 level up every 2 mins from 40 to 60 to level 18"  # 10-25
SINGLES = ("Level 10 flat recovery", "Level 11 flat", "Level 12 flat", "Level 9 - 5.6 miles")


def test_the_ramp_note_is_a_ramp_from_10_to_20_not_level_20():
    """The issue's failing-first box. Mutation control: drop the bare-level read ("from 10") — the note carries one
    level token again, reads `ok` level 20, and this reds."""
    lvl = cp.structured_level(RAMP)
    assert lvl["level"] is None and lvl["status"] == "multi_level_session", lvl
    shape = lvl["shape"]
    assert shape["form"] == "ramp"
    assert (shape["min_level"], shape["max_level"]) == (10, 20)
    assert shape["pattern"] == "up_then_down"
    assert shape["step"] == {"levels": 1, "every_min": 1}
    assert shape["dominant_level"] is None  # no level dominates a ramp — and the peak is never "the" level
    assert lvl["min_level"] == 10 and lvl["max_level"] == 20


def test_mostly_12_with_some_15_and_20_is_dominant_12_with_peaks():
    lvl = cp.structured_level(SURGES)
    shape = lvl["shape"]
    assert shape["form"] == "steady_with_surges"
    assert shape["dominant_level"] == 12 and shape["peaks"] == [15, 20]
    assert (shape["min_level"], shape["max_level"]) == (12, 20)
    assert shape["level_minutes"] == {"20": 5}  # only what he timed; the "some 15" carries no minutes
    flat = cp.structured_level(SURGES_FLAT)["shape"]
    assert (flat["form"], flat["dominant_level"], flat["peaks"]) == ("steady_with_surges", 11, [15])


def test_a_repeated_level_sequence_is_intervals():
    three = cp.structured_level(INTERVALS_3)["shape"]
    assert three["form"] == "intervals"
    assert three["levels"] == [10, 12, 15] and three["repeats"] == 3
    assert three["level_minutes"] == {"10": 15, "12": 15, "15": 15}
    assert three["dominant_level"] is None and (three["min_level"], three["max_level"]) == (10, 15)
    two = cp.structured_level(INTERVALS_2)["shape"]
    assert two["form"] == "intervals" and two["levels"] == [10, 15] and two["repeats"] is None
    assert two["level_minutes"] == {"10": 5, "15": 5}  # one stated round; the repeat count is unknown


def test_two_timed_blocks_keep_the_refusal_and_gain_structure():
    """The pinned 06-22 note keeps `multi_level_session` + level None, and now says which level dominated."""
    lvl = cp.structured_level("Level 9 for 20 and then level 6 for 10 - more of a flush")
    assert lvl["status"] == "multi_level_session" and lvl["level"] is None
    assert lvl["shape"]["form"] == "blocks" and lvl["shape"]["dominant_level"] == 9
    assert lvl["shape"]["level_minutes"] == {"9": 20, "6": 10}


def test_single_level_and_clock_notes_are_unchanged():
    for note in SINGLES:
        lvl = cp.structured_level(note)
        assert lvl["status"] == "ok" and "shape" not in lvl, (note, lvl)
    assert cp.structured_level(CLOCK)["status"] == "shaped_session"
    assert cp.structured_level("L9-10 i think is easy")["status"] == "level_range"
    # a bare number that is a count, not a level, never becomes one
    assert cp.structured_level("Level 12 with 3 sprints")["status"] == "ok"
    assert cp.structured_level("Level 11 flat and 5 mins cooldown")["status"] == "ok"


def test_treadmill_parsing_is_unchanged_negative_control():
    """Treadmill notes are read by `cardio_menu.walk_dose_of`, never by the bike level grammar."""
    for note in ("3.3 / 1.5 incline", "3.5 incline / 3.2 speed"):
        assert cp.structured_level(note)["status"] == "no_level_in_note"
    dose = cm.walk_dose_of({"date": "2026-11-20", "note": "3.3 / 1.5 incline", "duration_sec": 2700.0, "distance_m": 9999.0})
    assert (dose["incline_pct"], dose["mph"], dose["from_note"]) == (1.5, 3.3, True)


def _index(rows):
    return {CYCLING_TID: [{"duration_sec": 1800, "distance_m": 9000, **r} for r in rows]}


def test_facts_carry_the_multi_level_shapes_and_the_base_level_never_takes_a_peak():
    """The 11-21 replay: his last ride was the ramp. Before, `last_level` was 20 and the next easy ride served L20.
    Now the last level is None, the steady level reads his single-level rides plus the DOMINANT level of a
    mostly-one-level ride, and a ramp or interval ride contributes no steady level at all."""
    rows = [
        {"date": "2026-11-20", "note": RAMP},
        {"date": "2026-11-17", "note": SURGES},
        {"date": "2026-11-13", "note": SURGES_FLAT},
        {"date": "2026-11-08", "note": INTERVALS_2},
        {"date": "2026-10-18", "note": "Level 11 flat"},
        {"date": "2026-10-16", "note": "Level 11 flat"},
    ]
    facts = cp.cardio_facts(CYCLING_TID, _index(rows))
    assert facts["last_level"] is None and facts["last_level_status"] == "multi_level_session"
    assert facts["last_shape"]["form"] == "ramp" and facts["last_shape"]["top_level"] == 20
    assert [m["date"] for m in facts["multi_level"]] == ["2026-11-08", "2026-11-13", "2026-11-17", "2026-11-20"]
    assert facts["excluded"]["multi_level_session"] == 4  # still out of the speed series
    assert cn.steady_level(facts) == 11  # 11, 11, 11 (11-13 mostly), 12 (11-17 mostly) -> median_low 11
    base, basis = cn._base_level(facts)
    assert base == 11 and "steady" in basis
    level, hold = cn.prescribed_level(facts, None, constrained=False)
    assert level == 11 and level != 20


def test_with_no_single_level_ride_the_base_is_the_dominant_or_the_floor_never_the_peak():
    ramp_only = cp.cardio_facts(CYCLING_TID, _index([{"date": "2026-11-20", "note": RAMP}]))
    assert cn._base_level(ramp_only)[0] == 10
    surges_only = cp.cardio_facts(CYCLING_TID, _index([{"date": "2026-11-17", "note": SURGES}]))
    assert cn._base_level(surges_only)[0] == 12


def test_the_cue_names_the_shape_not_one_level():
    facts = cp.cardio_facts(CYCLING_TID, _index([{"date": "2026-11-20", "note": RAMP}]))
    cue = cp.render_cardio_cue(facts)
    assert cue.startswith("Last: levels 10–20, "), cue
