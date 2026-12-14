"""tests/test_test_first_note_budget_6459.py — on a test-first session exercise 1 may carry a longer note (#6459, option (c)).

THE EVIDENCE (the stored 2026-12-14 battery pre-draft, routine 9c0e79d7 v5; counts only). Its note lint logged two L7 problems:
exercise 1's note at 13 phone lines over 11, and the 6-minute walk's test note at 7 over 6. On a battery day exercise 1 IS the
6-minute walk test, so it carries the session block (with its `Walk: ~` line, #5758), the test's protocol AND the optional walk
prompt (`live_shape.walk_note`); no other block on that day has room for the walk line either.

THE RULING (owner, 2026-12-13, option (c)): allow a longer first note. On a test-first session exercise 1's note may exceed its
normal L7 budget; the walk lines stay where they are; every other day and every other block keep the current budgets, the other
tests' 6 included. The raised budgets (`hevy_note_grammar.EX1_TEST_FIRST_MAX_LINES` / `TEST_FIRST_MAX_LINES`) are the measured
13 / 7 plus a small margin.

What is asserted, on synthetic notes in the standard's own grammar (the charter's protocol via `fitness_tests.test_note`):
  * failing first: the 12-14 shape on a test-first session lints with no L7;
  * the raise is bounded: over the raised budgets it is still L7;
  * control: the same exercise-1 overflow on a lifting day is still L7 > 11; a later test block keeps its 6;
  * a test-first session is read by the IR's `fitness_test:` tag too (`from_wire`), as `session_shape.is_fitness_test` reads it.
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

from training import fitness_tests as ft, hevy_note_grammar as g, hevy_note_lint as nl  # noqa: E402
from training.live_shape import WALK_LINE  # noqa: E402

SESSION = "Shoulders + arms · RPE 8–9 on big lifts\n" + g.LOW_ENERGY_LINE + "\nWalk: ~30 min today to close the step gap."
OPTIONAL_WALK = WALK_LINE.format(m=45)
PAD = "Keep the pace even."  # one phone line of the standard's plain wording


def _spec(test_id: str) -> dict:
    return ft.tests_spec(ft.protocol())[test_id]


def _ex(name: str, kind: str, note: str, rows: list | None = None) -> nl.LintExercise:
    return nl.LintExercise(name=name, kind=kind, rows=rows or [], note=note)


def _battery_day(extra_ex1: int = 0, extra_test: int = 0, second_test_extra: int = 0) -> nl.LintRoutine:
    """The 12-14 shape: exercise 1 = the session block + the 6-minute walk's test note + the optional walk prompt; then the
    dead-hang test. `extra_*` add one-phone-line lines (to the exercise-1 note, to its test note, to the second test)."""
    walk_test = ft.test_note(_spec("six_minute_walk")) + "".join(f"\n{PAD}" for _ in range(extra_test)) + "\n" + OPTIONAL_WALK
    ex1 = SESSION + "".join(f"\n{PAD}" for _ in range(extra_ex1)) + "\n\n" + walk_test
    hang = ft.test_note(_spec("dead_hang")) + "".join(f"\n{PAD}" for _ in range(second_test_extra))
    return nl.LintRoutine(exercises=[_ex("Treadmill", "cardio", ex1), _ex("Dead Hang", "other", hang)])


def _l7(res: nl.LintResult) -> list[str]:
    return [str(p) for p in res.problems if p.rule == "L7"]


def test_the_setting_is_the_measured_12_14_shape():
    rt = _battery_day()
    note = rt.exercises[0].note
    assert g.phone_lines(note) == 13
    assert g.phone_lines(note.split("\n\n", 1)[1]) == 7
    assert (g.EX1_TEST_FIRST_MAX_LINES, g.TEST_FIRST_MAX_LINES) == (15, 8)  # measured 13 / 7, plus the margin


def test_failing_first_a_test_first_session_lints_with_no_l7():
    assert _l7(nl.lint_routine(_battery_day())) == []


def test_the_raise_is_bounded_over_the_raised_budgets_it_is_still_l7():
    over_ex1 = _l7(nl.lint_routine(_battery_day(extra_ex1=3)))  # 16 phone lines
    assert any(f"> {g.EX1_TEST_FIRST_MAX_LINES}" in p for p in over_ex1), over_ex1
    over_test = _l7(nl.lint_routine(_battery_day(extra_test=2)))  # test note 9
    assert any(f"test note 9 phone lines > {g.TEST_FIRST_MAX_LINES}" in p for p in over_test), over_test


def test_control_a_lifting_day_keeps_exercise_1s_budget_of_11():
    lift = "RPE 8–9\n" + "\n".join([PAD] * 9)
    rt = nl.LintRoutine(exercises=[_ex("Shoulder Press (Dumbbell)", "other", SESSION + "\n\n" + lift)])
    assert any(f"> {g.EX1_MAX_LINES}" in p for p in _l7(nl.lint_routine(rt)))


def test_control_a_later_test_block_keeps_its_6_even_on_a_test_first_session():
    out = _l7(nl.lint_routine(_battery_day(second_test_extra=3)))  # the dead hang's own note padded past 6
    hang = g.phone_lines(_battery_day(second_test_extra=3).exercises[1].note)
    assert hang > g.TEST_MAX_LINES
    assert any("[2]" in p and f"> {g.TEST_MAX_LINES}" in p for p in out), out


def test_a_test_first_session_is_read_by_the_irs_fitness_test_tag():
    from training.routine_ir import ExerciseBlock, RoutineSpec

    def ir(tag: str) -> RoutineSpec:
        blocks = [ExerciseBlock(movement_key="treadmill", sets=[], rationale_tag=tag), ExerciseBlock(movement_key="dead_hang", sets=[])]
        return RoutineSpec(routine_id="synthetic", target_date="2026-03-16", archetype="upper", exercises=blocks, inputs_snapshot={})

    body = {"routine": {"title": "x", "exercises": [{"notes": "a", "sets": []}, {"notes": "b", "sets": []}]}}
    assert nl.from_wire(body, ir(f"{ft.FITNESS_TEST_TAG_PREFIX}six_minute_walk"), catalog={}).test_first is True
    assert nl.from_wire(body, ir("cardio:treadmill:menu:easy"), catalog={}).test_first is False
    # by the tag alone (exercise 1's own note does not open `Test · …`): the raised exercise-1 budget applies
    long = SESSION + "\n\n" + "\n".join([PAD] * 9)  # 15 phone lines
    rt = nl.from_wire(
        {"routine": {"title": "x", "exercises": [{"notes": long, "sets": []}]}}, ir(f"{ft.FITNESS_TEST_TAG_PREFIX}x"), catalog={}
    )
    assert not any("exercise 1 note" in p for p in _l7(nl.lint_routine(rt)))
