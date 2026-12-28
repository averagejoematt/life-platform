"""The mobility partition: what was planned, what was performed, and the profile."""

import os
import sys

import pytest
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from training import mobility_repo as repo  # noqa: E402
from training.mobility_generator import Profile  # noqa: E402
from training.mobility_routine import Performed, PerformedStep, Routine, Step  # noqa: E402

DAY = "2026-12-30"


class Table:
    """The few DynamoDB calls the repository makes, in memory."""

    def __init__(self):
        self.rows = {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeValues=None):
        key = (Item["pk"], Item["sk"])
        if ConditionExpression == "rev = :seen":
            refused = self.rows.get(key, {}).get("rev") != ExpressionAttributeValues[":seen"]
        else:
            assert ConditionExpression in (None, "attribute_not_exists(pk)")
            refused = bool(ConditionExpression) and key in self.rows
        if refused:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        wire = TypeSerializer().serialize(Item)  # refuses a float, and hands numbers back as Decimal
        self.rows[key] = TypeDeserializer().deserialize(wire)

    def get_item(self, Key, **_):
        row = self.rows.get((Key["pk"], Key["sk"]))
        return {"Item": row} if row else {}

    def query(self, ExpressionAttributeValues, **_):
        v = ExpressionAttributeValues
        return {"Items": [r for (pk, sk), r in sorted(self.rows.items()) if pk == v[":pk"] and v[":lo"] <= sk <= v[":hi"]]}


def routine(sid="aaaaaaaaaaaa", day=DAY):
    steps = [Step("pigeon", "Pigeon", s, 90, None, 90, 10, "why") for s in ("left", "right")]
    steps.append(Step("cat-cow", "Cat Cow", "both", None, 10, 60, 10, "why"))
    return Routine(sid, day, "hips", "express", "standalone", tuple(steps))


def performed(r, *ends, started="2026-12-31T04:10:00.000Z", confirms=(None, None, None)):
    steps = tuple(PerformedStep(i, e, 90 if e == "timer" else 5, c) for i, (e, c) in enumerate(zip(ends, confirms)))
    return Performed(r, started, "2026-12-31T04:20:00.000Z", steps)


def test_a_plan_is_written_once_and_reads_back_with_its_reasons():
    t = Table()
    assert repo.put_plan(t, routine()) is True
    assert repo.put_plan(t, routine()) is False
    assert repo.get_plan(t, "aaaaaaaaaaaa", DAY) == routine()
    assert repo.get_plan(t, "bbbbbbbbbbbb", DAY) is None


def test_a_session_is_logged_once_on_the_pacific_day_it_was_done():
    t = Table()
    r = routine()
    assert repo.put_done(t, performed(r, "timer", "timer", "timer")) == "logged"
    assert repo.put_done(t, performed(r, "timer", "timer", "timer")) == "already_logged"
    assert [sk for _, sk in t.rows] == ["DATE#2026-12-30#DONE#aaaaaaaaaaaa"]
    assert repo.done_rows(t, DAY, DAY)[0]["date"] == DAY  # 04:10Z is the evening before in Seattle


def test_answers_given_later_update_the_same_record():
    t = Table()
    r = routine()
    repo.put_done(t, performed(r, "timer", "timer", "timer"), notes="felt good")
    assert repo.put_done(t, performed(r, "timer", "timer", "timer", confirms=("done", "done", "modified"))) == "updated"
    assert len(t.rows) == 1 and repo.done_rows(t, DAY, DAY)[0]["notes"] == "felt good"
    assert repo.put_done(t, performed(r, "timer", "timer", "timer")) == "already_logged"  # never downgraded


def test_a_corrected_answer_replaces_the_first_one():
    t = Table()
    repo.put_done(t, performed(routine(), "timer", "timer", "timer", confirms=("done", "done", "done")))
    assert repo.put_done(t, performed(routine(), "timer", "timer", "timer", confirms=("not_done", "not_done", "done"))) == "updated"
    assert repo.history(t, DAY, DAY)[0].pose_ids == ("cat-cow",)


def test_a_session_ended_by_mistake_then_resumed_is_one_session_with_the_later_result():
    t = Table()
    early = performed(routine(), "timer", "abandoned", "abandoned", confirms=("done", None, None))
    late = Performed(early.routine, early.started_at, "2026-12-31T04:40:00.000Z", performed(routine(), "timer", "timer", "timer").steps)
    repo.put_done(t, early)
    assert repo.put_done(t, late) == "updated"
    assert [s["confirm"] for s in repo.done_rows(t, DAY, DAY)[0]["steps"]] == ["done", None, None]  # his answer is kept
    assert repo.put_done(t, early) == "already_logged"  # the older code cannot undo it


def test_an_evening_session_is_still_reported_when_the_morning_one_is_logged():
    t = Table()
    evening = Routine("cccccccccccc", DAY, "pre_sleep", "express", "standalone", routine().steps)
    repo.put_plan(t, routine(), seq=0)
    repo.put_plan(t, evening, seq=1)
    repo.put_done(t, performed(routine(), "timer", "timer", "timer"))
    assert [r.session_id for r in repo.planned_unlogged(t, DAY, DAY)] == ["cccccccccccc"]


LATER = "2026-12-31T06:10:00.000Z"


def said(day=DAY, everything=True, skipped=(), modified=None, minutes=None, notes=""):
    return repo.Said(day, everything, frozenset(skipped), dict(modified or {}), minutes, notes)


def only(t):
    rows = [r for (_, sk), r in t.rows.items() if "#DONE#" in sk]
    assert len(rows) == 1, [r["sk"] for r in rows]
    return rows[0]


def test_a_second_timer_run_is_never_added_silently():
    t = Table()
    repo.put_done(t, performed(routine(), "timer", "timer", "timer"))
    with pytest.raises(ValueError, match="already recorded"):
        repo.put_done(t, performed(routine(), "timer", "timer", "timer", started=LATER))
    only(t)
    assert repo.put_done(t, performed(routine(), "timer", "timer", "timer", started=LATER), again=True) == "logged"
    for again in (True, False):  # the same code again, either way, is the same run
        assert repo.put_done(t, performed(routine(), "timer", "timer", "timer", started=LATER), again=again) == "already_logged"
    assert len(repo.history(t, DAY, DAY)) == 2


def test_his_word_then_the_timer_code_is_one_record_and_his_word_stands():
    t = Table()
    assert repo.put_said(t, routine(), said(skipped=[2], modified={0: "bent knee", 1: "bent knee"}, minutes=9, notes="tight")) == "logged"
    code = performed(routine(), "timer", "abandoned", "timer", confirms=("not_done", None, "done"))
    assert repo.put_done(t, code) == "updated"
    row = only(t)
    assert [s["confirm"] for s in row["steps"]] == ["modified", "modified", "not_done"] and row["steps"][0]["change"] == "bent knee"
    assert row["started_at"] == code.started_at and row["steps"][0]["held_s"] == 90
    assert row["minutes"] == 9 and row["notes"] == "tight" and row["confirmed"] is True
    assert repo.put_done(t, code) == "already_logged"
    assert repo.history(t, DAY, DAY)[0].pose_ids == ("pigeon",)


def test_the_timer_code_then_his_word_is_one_record():
    t = Table()
    repo.put_done(t, performed(routine(), "timer", "timer", "timer"), notes="by the timer")
    assert repo.put_said(t, routine(), said(skipped=[2], minutes=12, notes="felt good")) == "updated"
    assert repo.put_said(t, routine(), said(skipped=[2], minutes=12, notes="felt good")) == "already_logged"
    row = only(t)
    assert [s["confirm"] for s in row["steps"]] == ["done", "done", "not_done"] and row["steps"][0]["end"] == "timer"
    assert row["notes"] == "by the timer\nfelt good" and row["started_at"]
    repo.put_done(t, performed(routine(), "timer", "timer", "timer", confirms=("done",) * 3))
    assert [s["confirm"] for s in only(t)["steps"]] == ["done", "done", "not_done"]  # a later tap does not undo his word


def test_a_correction_changes_only_what_he_names():
    t = Table()
    repo.put_said(t, routine(), said(minutes=10))
    assert repo.put_said(t, routine(), said(everything=False, skipped=[2])) == "updated"
    assert [s["confirm"] for s in only(t)["steps"]] == ["done", "done", "not_done"] and only(t)["minutes"] == 10
    assert repo.put_said(t, routine(), said(everything=False, notes="hips easier")) == "updated"
    assert repo.put_said(t, routine(), said()) == "updated"  # "actually I did it all"
    assert [s["confirm"] for s in only(t)["steps"]] == ["done"] * 3 and repo.history(t, DAY, DAY)[0].pose_ids == ("pigeon", "cat-cow")


def test_his_word_after_midnight_and_the_code_still_meet_in_one_record():
    """The key is the planned day, so the day each one believes it was done cannot split the session in two."""
    t = Table()
    repo.put_said(t, routine(), said(day="2026-12-31"))
    repo.put_done(t, performed(routine(), "timer", "timer", "timer"))
    assert only(t)["date"] == DAY and [h.date for h in repo.history(t, DAY, DAY)] == [DAY]
    assert repo.history(t, "2026-12-31", "2026-12-31") == []


def test_two_writers_at_once_lose_nothing():
    class Raced(Table):
        rival = None

        def put_item(self, **kw):
            rival, self.rival = self.rival, None
            if rival:
                rival()
            return super().put_item(**kw)

    code = performed(routine(), "timer", "timer", "timer")
    for before in (None, lambda t: repo.put_said(t, routine(), said(everything=False, skipped=[0]))):
        t = Raced()
        if before:
            before(t)
        t.rival = lambda: repo.put_said(t, routine(), said(skipped=[2], notes="his"))
        repo.put_done(t, code)
        row = only(t)
        assert row["steps"][2]["confirm"] == "not_done" and row["notes"] == "his" and row["started_at"] == code.started_at


def test_a_second_time_by_his_word_is_one_more_record_and_no_more():
    t = Table()
    repo.put_said(t, routine(), said())
    assert repo.put_said(t, routine(), said(notes="evening"), again=True) == "logged"
    assert repo.put_said(t, routine(), said(notes="evening"), again=True) == "already_logged"
    assert len(repo.history(t, DAY, DAY)) == 2


def test_a_session_done_far_from_its_day_is_refused():
    t = Table()
    with pytest.raises(ValueError, match="plan it again"):
        repo.put_said(t, routine(), said(day="2027-03-01"))
    assert not t.rows


def test_history_counts_only_what_was_performed():
    t = Table()
    repo.put_done(t, performed(routine(), "timer", "skipped", "abandoned"))
    assert [(h.date, h.pose_ids, h.kind) for h in repo.history(t, DAY, DAY)] == [(DAY, ("pigeon",), "hips")]
    t = Table()
    repo.put_done(t, performed(routine(), "timer", "timer", "timer", confirms=("not_done", "not_done", "done")))
    assert repo.history(t, DAY, DAY)[0].pose_ids == ("cat-cow",)


def test_a_plan_without_a_result_is_unlogged_not_done():
    t = Table()
    repo.put_plan(t, routine(), seq=0)
    repo.put_plan(t, routine("bbbbbbbbbbbb"), seq=1)
    assert [r.session_id for r in repo.planned_unlogged(t, DAY, DAY)] == ["bbbbbbbbbbbb"]  # the re-plan replaces the first
    assert repo.history(t, DAY, DAY) == []
    repo.put_done(t, performed(routine("bbbbbbbbbbbb"), "timer", "timer", "timer"))
    assert repo.planned_unlogged(t, DAY, DAY) == []


def test_profile_round_trip_and_empty_default():
    t = Table()
    assert repo.get_profile(t) == Profile()
    p = Profile(
        frozenset({"frog"}),
        frozenset({"pigeon"}),
        frozenset(),
        frozenset({"eagle"}),
        frozenset({"strap"}),
        frozenset({"reverse-prayer"}),
        frozenset({"lizard"}),
    )
    repo.put_profile(t, p)
    assert repo.get_profile(t) == p


def test_other_storage_errors_are_not_swallowed():
    class Broken(Table):
        def put_item(self, **_):
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "PutItem")

    with pytest.raises(ClientError):
        repo.put_plan(Broken(), routine())
