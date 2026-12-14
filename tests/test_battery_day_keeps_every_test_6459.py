"""tests/test_battery_day_keeps_every_test_6459.py — a fitness-battery day keeps all five tests AND its conditioning block (#6459).

THE EVIDENCE (the 2026-12-14 on-demand pre-draft, 2026-12-13T04:58Z; counts only). The battery session the generator built carried
the charter's five tests in order. The draft path then appended the day's conditioning block and re-ran the session shape
(`draft_standing_constraint._refresh_session_shape` -> `session_shape.enforce_session_shape`), whose rule is ONE cardio block per
session: the first timed test (the 6-minute walk on the treadmill) became the session's cardio block, and the 20-minute fixed
treadmill test, the 20-minute bike test and the conditioning block were dropped as 'a second cardio block'. The stored draft held
3 of the 5 tests and no conditioning.

THE RULING (owner, 2026-12-12, recorded on #6459): a battery day keeps ALL FIVE tests AND the conditioning block — `fitness_test:`
blocks are exempt from the one-cardio-block rule (and from its cap), and the day's conditioning block is kept.

What is asserted, on synthetic blocks built by the battery's own block builder (`fitness_tests._test_block`, the charter's protocol):
  * failing first: the shape rule over a battery day with a conditioning block keeps every test and the conditioning block;
  * a test is never cut to the cardio cap; the conditioning block still is;
  * control: two NON-test cardio blocks still keep only the first — the rule itself is unchanged;
  * a `draft_custom` re-tagged test (its note still `Test · …`) is a test too;
  * the chat path's shape check (`session_shape_problems`) does not flag a battery day with one conditioning block;
  * through the draft path's own refresh (`_refresh_session_shape`) on a battery IR, nothing is dropped.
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
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from training import fitness_tests as ft, session_shape  # noqa: E402
from training.routine_generator import _load_json  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402

CAT = _load_json("movement_catalog.json")["movements"]
HILLS_TAG = "cardio:cycling:menu:hills"


def _tests() -> list[ExerciseBlock]:
    spec = ft.tests_spec(ft.protocol())
    order = [s for s in ft.protocol()["order"] if s in spec]
    return [ft._test_block(t, spec[t], CAT) for t in order]


def _lift() -> ExerciseBlock:
    return ExerciseBlock(
        movement_key="db_shoulder_press",
        sets=[Set(weight_kg=20.0, reps=8, rep_range_start=6, rep_range_end=8) for _ in range(2)],
        notes="RPE 8–9",
        rationale_tag="anchor:overhead_press:moderate",
    )


def _conditioning(minutes: int = 16, key: str = "cycling", tag: str = HILLS_TAG) -> ExerciseBlock:
    return ExerciseBlock(movement_key=key, sets=[Set(duration_seconds=minutes * 60)], notes="RPE _", rationale_tag=tag)


def _battery_day() -> list[ExerciseBlock]:
    """The charter's order (the tests before `minimum_session`, the lift, the tests after it), then the appended conditioning."""
    tests = _tests()
    order = [s for s in ft.protocol()["order"] if s in ft.tests_spec(ft.protocol()) or s == "minimum_session"]
    split = order.index("minimum_session")
    return tests[:split] + [_lift()] + tests[split:] + [_conditioning()]


def _tags(blocks: list) -> list[str]:
    return [str(b.rationale_tag) for b in blocks]


def _minutes(b: ExerciseBlock) -> int:
    return sum(int(s.duration_seconds or 0) for s in b.sets) // 60


def test_the_battery_has_five_tests_and_more_than_one_of_them_is_timed():
    """The setting: the charter's five tests, at least two timed ones (so the one-cardio rule could take them)."""
    tests = _tests()
    assert len(tests) == 5, _tags(tests)
    assert sum(session_shape._block_kind(b, CAT) == "cardio" for b in tests) >= 3


def test_failing_first_the_shape_rule_keeps_every_test_and_the_conditioning_block():
    blocks = _battery_day()
    before = _tags(blocks)
    shape = session_shape.enforce_session_shape(blocks, CAT)
    assert _tags(blocks) == before, shape.get("actions")
    assert sum(t.startswith(ft.FITNESS_TEST_TAG_PREFIX) for t in _tags(blocks)) == 5
    assert HILLS_TAG in _tags(blocks)
    assert not any("dropped" in a for a in shape["actions"])
    assert len(shape["fitness_test_blocks"]) == 5 and "#6459" in shape["fitness_tests_exempt"]


def test_a_test_is_never_cut_to_the_cardio_cap_but_the_conditioning_block_is(monkeypatch):
    monkeypatch.setattr(session_shape, "_side_caps", lambda: {"cardio_block_max_minutes": 10, "stretching_max_minutes": 10})
    blocks = _battery_day()
    want = {i: _minutes(b) for i, b in enumerate(blocks) if str(b.rationale_tag).startswith(ft.FITNESS_TEST_TAG_PREFIX)}
    assert max(want.values()) > 10  # a 20-minute test is over this cap
    shape = session_shape.enforce_session_shape(blocks, CAT)
    assert {i: _minutes(blocks[i]) for i in want} == want
    assert _minutes(blocks[-1]) == 10 and any("cardio cap" in a for a in shape["actions"])


def test_control_two_non_test_cardio_blocks_still_keep_only_the_first():
    blocks = [_lift(), _conditioning(16), _conditioning(20, key="treadmill", tag="cardio:treadmill:menu:easy")]
    shape = session_shape.enforce_session_shape(blocks, CAT)
    assert _tags(blocks) == ["anchor:overhead_press:moderate", HILLS_TAG]
    assert any("dropped a second cardio block" in a for a in shape["actions"])
    assert "fitness_test_blocks" not in shape


def test_a_re_tagged_test_block_is_still_a_test_by_its_note():
    """A `draft_custom` re-tags its blocks; the test note (`Test · …`) still names the block (as `lift_note` reads it)."""
    blocks = _battery_day()
    for b in blocks:
        if str(b.rationale_tag).startswith(ft.FITNESS_TEST_TAG_PREFIX):
            b.rationale_tag = "custom"
    n = len(blocks)
    session_shape.enforce_session_shape(blocks, CAT)
    assert len(blocks) == n


def test_the_chat_paths_shape_check_does_not_flag_a_battery_day_with_one_conditioning_block():
    assert not [p for p in session_shape.session_shape_problems(_battery_day(), CAT) if "cardio" in p]
    two = _battery_day() + [_conditioning(10, key="treadmill", tag="cardio:treadmill:menu:easy")]
    assert any("2 cardio blocks" in p for p in session_shape.session_shape_problems(two, CAT))


def test_the_draft_paths_refresh_on_a_battery_ir_drops_nothing():
    """Through the step that dropped them on 12-14: `_refresh_session_shape` after the conditioning block is appended."""
    from mcp import draft_standing_constraint as dsc

    ideal = RoutineSpec(
        routine_id="synthetic-battery",
        target_date="2026-03-16",
        archetype="upper",
        variant="ideal",
        source_action="cron_generated",
        version=1,
        title="SHOULDERS+ARMS — W12",
        exercises=[_lift()],
        inputs_snapshot={},
    )
    ft.apply_battery(ideal, CAT, {"state": ft.DUE, "due_on": "2026-03-16", "due_program_week": 12})
    ideal.exercises.append(_conditioning())
    before = _tags(ideal.exercises)
    dsc._refresh_session_shape(ideal)
    assert _tags(ideal.exercises) == before
    assert sum(t.startswith(ft.FITNESS_TEST_TAG_PREFIX) for t in before) == 5 and before[-1] == HILLS_TAG
