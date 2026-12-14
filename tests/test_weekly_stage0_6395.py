"""tests/test_weekly_stage0_6395.py — #6395 stage 0: the twice-weekly narratives' consumers re-pointed, BUILT DARK.

What is held here (every value synthetic; no test reads the live clock):

  * ONE switch: ``outbound_trial.DARK[NARRATIVE_CONSUMERS_REPOINTED]``, committed False; only an exact True is live;
  * OFF, nothing changes: the Sunday mail's "Needs you" is the coach ask exactly as before (same function, same input,
    no new read), the earlier Sunday format is byte-for-byte the render it was, and the coherence sentinel reads every
    coach's narrative row as before;
  * ON, the weekly page's "Needs you" is fed by the owner actions standing in alarm and the daily exception note's
    needs-you queues (owner ruling 2026-12-12), with the note's own reads and wording, owner actions first, one step
    never listed twice, and an unread source said, never shown as nothing;
  * ON, the sentinel reads no narrative row and still reads the experts;
  * with the narratives RETIRED and the switch ON, the prediction ledger is still filed, still graded, and the
    historical record is still computed: a structured round files and resolves through the real producer and
    resolver, the method 1 grades equal their golden file, and no producer, grader or record reader reads a
    narrative row or this switch.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("EMAIL_RECIPIENT", "owner@example.invalid")
os.environ.setdefault("EMAIL_SENDER", "platform@example.invalid")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AI_VALIDATOR_AUTOLOAD", "off")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "lambdas" / "operational", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import coherence_sentinel_lambda as sentinel  # noqa: E402
from common import outbound_trial as ot, pacific_time  # noqa: E402
from emails import (  # noqa: E402
    brief_note_trial as nt,
    sunday_what_changed as swc,
    weekly_assessment_mail as wam,
    weekly_needs_you as wny,
    weekly_what_changed_send as wws,
)
from intelligence import daily_note as dn  # noqa: E402
from operational import owner_actions as oa  # noqa: E402

COMMITTED_DARK = dict(ot.DARK)  # captured at import, before any fixture touches it
ITEM = ot.NARRATIVE_CONSUMERS_REPOINTED

DATES = {"this_start": "2026-11-29", "this_end": "2026-12-05", "prior_start": "2026-11-22", "prior_end": "2026-11-28"}
ADVICE = {
    "readable": True,
    "decisions_this_week": 1,
    "decisions_last_week": 0,
    "ask_answers_this_week": {"acted_on": 1},
    "open_decision": {"coach_id": "synthetic_coach", "ask_id": "ask-synthetic-1", "since": "2026-12-02"},
}
WINDOW = ("2026-11-29", "2026-12-05", "2026-11-22", "2026-11-28")


def _arm():
    """A synthetic week in ``gather_all``'s shape (values are placeholders, not readings)."""
    return {
        "withings": {"weight_avg": 200.0},
        "whoop": {"recovery_avg": 60.0, "hrv_avg": 50.0, "rhr_avg": 55.0},
        "sleep": {"duration_avg_hrs": 7.0},
        "mf_workouts": {"workout_count": 3},
        "apple": {"steps_avg": 8000.0},
        "macrofactor": {"calories_avg": 2000.0, "protein_avg_g": 150.0, "complete_days": 6, "averages_withheld": False},
        "habitify": {"mvp_avg_pct": 70.0},
    }


DATA = {"this": _arm(), "prior": _arm(), "dates": DATES}


class NoTouch:
    """A table or client that must not be used: any attribute access fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"read while off: {name}")


class CW:
    """A synthetic CloudWatch client: ``pages`` of alarm names, paginated by NextToken."""

    def __init__(self, *pages, boom=False):
        self.pages, self.boom, self.calls = list(pages), boom, []

    def describe_alarms(self, **kw):
        self.calls.append(kw)
        if self.boom:
            raise RuntimeError("AccessDenied")
        i = int(kw.get("NextToken") or 0)
        resp = {"MetricAlarms": [{"AlarmName": n} for n in self.pages[i]], "CompositeAlarms": []}
        if i + 1 < len(self.pages):
            resp["NextToken"] = str(i + 1)
        return resp


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setitem(ot.DARK, ITEM, True)


@pytest.fixture
def fixed_week(monkeypatch):
    """The experiment week number and the assessment window, pinned (they read a constant and the clock)."""
    monkeypatch.setattr(wws, "week_number", lambda end: 13)
    monkeypatch.setattr(wws, "_assessment_window", lambda: WINDOW)
    monkeypatch.setattr(wws.advice_status, "read", lambda *a, **k: dict(ADVICE))


# ── the switch ──────────────────────────────────────────────────────────────────────────────────
def test_stage_0_ships_dark_and_only_an_exact_true_is_live(monkeypatch):
    """Mutation: ``return bool(DARK.get(item))`` in ``is_live`` reds this on 1 / "true"."""
    assert COMMITTED_DARK[ITEM] is False
    assert ITEM in ot.DARK_ITEMS and ITEM not in ot.ITEMS and ITEM in ot.DARK_DESCRIPTIONS
    assert wws.repointed() is False and sentinel._narratives_repointed() is False
    for bad in ("<missing>", None, 1, "true", "live", 1.0):
        if bad == "<missing>":
            monkeypatch.delitem(ot.DARK, ITEM)
        else:
            monkeypatch.setitem(ot.DARK, ITEM, bad)
        assert wws.repointed() is False and sentinel._narratives_repointed() is False, bad
    monkeypatch.setitem(ot.DARK, ITEM, True)
    assert wws.repointed() is True and sentinel._narratives_repointed() is True


# ── OFF: nothing changes ────────────────────────────────────────────────────────────────────────
def test_off_the_assessment_needs_you_is_the_coach_ask_exactly_as_before_with_no_new_read(fixed_week):
    got = wws.needs_you_lines(ADVICE, table=NoTouch(), user_id="matthew", week_end=DATES["this_end"], log=print)
    assert got == wam.needs_you_from_advice(ADVICE) and len(got) == 1 and "ask-synthetic-1" in got[0]


def test_off_the_earlier_sunday_format_is_the_render_it_was_byte_for_byte(monkeypatch, fixed_week):
    """The whole ``send`` on the earlier format: the SES payload equals the render main sent (``sunday_what_changed.build``
    over the same data and advice), and the exception-note and alarm reads are never reached."""
    sent = []
    monkeypatch.setattr(wws, "switch_live", lambda **k: False)
    monkeypatch.setattr(wws, "guarded_send_email", lambda ses, dry, **kw: sent.append(kw))
    monkeypatch.setattr(wny, "read", lambda **k: pytest.fail("the needs-you read ran while off"))
    kw = dict(table=NoTouch(), ses=None, sender="s", recipient="r", user_id="matthew", record=lambda *a: None, ledger_name="x")
    wws.send(True, "week:2026-W49", gather=lambda: (DATA, {}), log=lambda s: None, **kw)
    want = swc.build(DATA, ADVICE, week_number=13)
    body = sent[0]["Content"]["Simple"]
    assert body["Subject"]["Data"] == want["subject"]
    assert body["Body"]["Text"]["Data"] == want["text"] and body["Body"]["Html"]["Data"] == want["html"]
    assert swc.build(DATA, ADVICE, week_number=13, needs_you=None) == want


def test_off_the_assessment_mail_is_handed_the_same_needs_you(monkeypatch, fixed_week):
    seen = []

    def prepare(**k):
        seen.append(list(k["needs_you"]))
        return {"subject": "Week 13: synthetic", "text": "t", "html": "<p>h</p>", "result": {"mode": "model"}}, (lambda: None)

    monkeypatch.setattr(wam, "prepare", prepare)
    monkeypatch.setattr(wny, "read", lambda **k: pytest.fail("the needs-you read ran while off"))
    wws.assessment_email(table=NoTouch(), user_id="matthew", context=None, log=lambda s: None)
    assert seen == [wam.needs_you_from_advice(ADVICE)]


class SentinelTable:
    def __init__(self, day):
        self.day, self.queried, self.got = day, [], []

    def get_item(self, Key):
        self.got.append(Key["sk"])
        return {}

    def query(self, **kw):
        pk = kw["KeyConditionExpression"].get_expression()["values"][0].get_expression()["values"][1]
        self.queried.append(pk)
        return {"Items": [{"sk": f"OUTPUT#{self.day}#x", "content": "A synthetic read."}]}


def _sentinel_gather(monkeypatch):
    from datetime import datetime

    now = datetime(2026, 12, 10, 12, 0, tzinfo=pacific_time.PACIFIC)
    monkeypatch.setattr(pacific_time, "pacific_now", lambda: now)
    t = SentinelTable("2026-12-10")
    monkeypatch.setattr(sentinel, "table", t)
    monkeypatch.setattr(sentinel, "_latest", lambda src: {})
    return t, sentinel._gather_facts_and_narratives()


def test_off_the_sentinel_reads_every_coach_narrative_and_on_reads_none(monkeypatch):
    t, (_f, narratives, labels, _o) = _sentinel_gather(monkeypatch)
    assert t.queried == [f"COACH#{c}" for c in sentinel.V2_COACHES] and sentinel.V2_COACHES
    assert [x for x in labels if x.startswith("coach:")] == [f"coach:{c}" for c in sentinel.V2_COACHES]
    experts_read = list(t.got)
    monkeypatch.setitem(ot.DARK, ITEM, True)
    t, (_f, narratives, labels, _o) = _sentinel_gather(monkeypatch)
    assert t.queried == [] and not [x for x in labels if x.startswith("coach:")], "on: no narrative row is read"
    assert t.got == experts_read, "on: the experts and the integrator are still read"


# ── ON: the weekly page's "Needs you" ───────────────────────────────────────────────────────────
def _item(key, what, waited=0):
    return dn.Item(key, what, "Do the synthetic step.", waited, ((key + ":x", waited, 0),))


def test_owner_actions_come_first_in_registry_order_once_each_then_the_note_in_its_own_order():
    alarms = ["fitness-battery-missed", "ingest-auth-unhealthy-synthetic", "ingest-auth-unhealthy-other", "not-an-owner-alarm"]
    items = [_item("habits_to_settle", "Habit entries"), _item("pending_writes", "Queued writes", 4), _item("chapter_draft", "Draft", 2)]
    got = wny.compose(alarms, items)
    reconnect, battery = (oa.owner_action_for(n).do for n in ("ingest-auth-unhealthy-x", "fitness-battery-missed"))
    order = [a.do for a in oa.OWNER_ACTIONS]
    assert got["lines"][:2] == sorted([reconnect, battery], key=order.index), "registry order, one line per action"
    assert got["lines"][2:] == [i.line for i in dn.rank(items)], "the note's own ranking and wording"
    assert got["unread"] == ""


def test_a_chapter_draft_standing_as_the_owner_action_is_one_step():
    action = oa.owner_action_for("chronicle-autopublish-held")
    assert action is not None and action.short == wny.CHAPTER_ACTION_SHORT, "the one literal kept in step with the registry"
    got = wny.compose(["chronicle-autopublish-held"], [_item("chapter_draft", "Draft"), _item("pending_writes", "Queued")])
    assert got["lines"] == [action.do, _item("pending_writes", "Queued").line]


def test_nothing_standing_and_nothing_queued_is_an_empty_list_and_an_unread_source_is_said():
    assert wny.compose([], []) == {"lines": [], "unread": ""}
    got = wny.compose([], [], ["owner_actions", "pending_writes"])
    assert got["lines"] == [] and got["unread"].startswith("Not read this week: owner actions, queued writes")
    assert wny.as_list(got) == [got["unread"]]


def test_read_uses_the_notes_own_queue_reads_for_the_weeks_saturday(monkeypatch):
    """Through the REAL ``brief_note_trial.queue_items``: the note's three reads, its constructors and its wording,
    called with the data day the week's Saturday note is built for (so the Saturday habit review is included)."""
    asked = {}
    monkeypatch.setattr(
        nt, "chapter_drafts", lambda table, prefix, today: asked.setdefault("chapter", today) and [{"week": 3, "day": "2026-12-01"}]
    )
    monkeypatch.setattr(nt, "pending_write_days", lambda table: ["2026-12-03"])
    monkeypatch.setattr(nt, "habit_skips", lambda table, today, user_id: asked.setdefault("habits", today) and [("2026-12-04", 2)])
    got = wny.read(table=object(), user_id="matthew", week_end="2026-12-05", log=lambda s: None, cloudwatch=CW(["fitness-battery-missed"]))
    assert asked == {"chapter": "2026-12-05", "habits": "2026-12-05"}, "the note's run for the week's last day"
    want_items = [
        dn.chapter_item([{"week": 3, "day": "2026-12-01"}], "2026-12-05"),
        dn.pending_writes_item(["2026-12-03"], "2026-12-05"),
        dn.habits_item([("2026-12-04", 2)], "2026-12-05"),
    ]
    assert got["lines"] == [oa.owner_action_for("fitness-battery-missed").do] + [i.line for i in dn.rank(want_items)]
    assert got["unread"] == ""


def test_read_pages_the_alarms_and_a_failed_source_costs_only_its_own_lines():
    cw = CW(["a-synthetic-alarm"], ["calibration-deadman"])
    got = wny.read(table=None, user_id="matthew", week_end="2026-12-05", log=lambda s: None, cloudwatch=cw, queue_items=lambda *a: ([], []))
    assert [c.get("StateValue") for c in cw.calls] == ["ALARM", "ALARM"] and len(cw.calls) == 2
    assert got["lines"] == [oa.owner_action_for("calibration-deadman").do]
    logs = []
    got = wny.read(
        table=None,
        user_id="matthew",
        week_end="2026-12-05",
        log=logs.append,
        cloudwatch=CW(boom=True),
        queue_items=lambda *a: ([_item("pending_writes", "Queued")], ["habits_to_settle"]),
    )
    assert got["lines"] == [_item("pending_writes", "Queued").line]
    assert got["unread"] == "Not read this week: owner actions, habits to settle. This list may be incomplete."
    assert any("could not be read (RuntimeError)" in x for x in logs)

    def boom(*a):
        raise RuntimeError("throttled")

    got = wny.read(table=None, user_id="matthew", week_end="2026-12-05", log=lambda s: None, cloudwatch=CW([]), queue_items=boom)
    assert got["lines"] == [] and "chapter drafts, queued writes, habits to settle" in got["unread"]


def test_on_the_assessment_mail_carries_the_new_needs_you_and_not_the_coach_ask(monkeypatch, fixed_week, live):
    seen = []

    def prepare(**k):
        seen.append(list(k["needs_you"]))
        return {"subject": "s", "text": "t", "html": "h", "result": {}}, (lambda: None)

    monkeypatch.setattr(wam, "prepare", prepare)
    reads = []
    monkeypatch.setattr(wny, "read", lambda **k: reads.append(k["week_end"]) or {"lines": ["Synthetic owner step."], "unread": "Not read."})
    wws.assessment_email(table=object(), user_id="matthew", context=None, log=lambda s: None)
    assert reads == [WINDOW[1]] and seen == [["Synthetic owner step.", "Not read."]]
    package = {"period": {"week_no": 13, "start": "2026-11-29", "end": "2026-12-05"}}
    monkeypatch.setattr(wam.wa, "objective_line", lambda p: "Synthetic objective line.")
    result = {"mode": wam.wa.MODE_NO_FOCUS, "fallback": {}}
    text = wam.build(result, package, needs_you=seen[0])["text"]
    assert "Needs you: Synthetic owner step." in text and "ask-synthetic-1" not in text


def test_on_the_earlier_sunday_format_keeps_one_decision_from_the_new_source(monkeypatch, fixed_week, live):
    monkeypatch.setattr(wny, "read", lambda **k: {"lines": ["First synthetic step.", "Second.", "Third."], "unread": ""})
    mail = wws.build(DATA, table=object(), user_id="matthew", log=lambda s: None)
    decision = mail["sections"]["ONE DECISION"]
    assert decision == ["First synthetic step.", "2 more need you; each is in the daily note or the owner-action email."]
    assert mail["subject"].startswith("Week 13: one decision;") and "ask-synthetic-1" not in mail["text"]
    monkeypatch.setattr(wny, "read", lambda **k: {"lines": [], "unread": ""})
    mail = wws.build(DATA, table=object(), user_id="matthew", log=lambda s: None)
    assert mail["sections"]["ONE DECISION"] == ["Nothing new needs you this week."]
    assert mail["subject"].startswith("Week 13: nothing new needs you;"), "an open coach ask no longer makes a decision"


def test_the_alarm_read_is_granted_and_a_denied_read_is_still_said_on_the_page(monkeypatch):
    """The weekly-digest role's ``cloudwatch:DescribeAlarms`` is an OWNER-REQUIRED IAM change (the #2834 additive gate:
    a wildcard resource). #6395's launch-plan PR adds it to the role, so the first assert is flipped as this test said
    it would be. The grant reaches the live role only with ``bash deploy/cdk_deploy.sh LifePlatformEmail``; until then
    (and on any later denial) the owner-action read is denied, and the page says so in one line while the note's items
    still show. That fail-soft half is unchanged."""
    import ast

    tree = ast.parse((ROOT / "cdk" / "stacks" / "role_policies_email.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "email_weekly_digest")
    stmts = []
    for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "PolicyStatement"):
        kw = {k.arg: k.value for k in call.keywords}
        stmts.append(
            {
                k: (ast.unparse(v) if k in ("resources", "conditions") else ast.literal_eval(v) if k in ("sid", "actions") else v)
                for k, v in kw.items()
            }
        )
    alarm = [s for s in stmts if "cloudwatch:DescribeAlarms" in s.get("actions", [])]
    assert len(alarm) == 1, "the weekly-digest role carries exactly one alarm-read statement"
    assert alarm[0]["sid"] == "OwnerActionAlarmRead" and alarm[0]["actions"] == ["cloudwatch:DescribeAlarms"]
    assert alarm[0]["resources"] == "['*']" and "conditions" not in alarm[0] and "effect" not in alarm[0]  # Allow, read-only
    got = wny.read(
        table=None,
        user_id="matthew",
        week_end="2026-12-05",
        log=lambda s: None,
        cloudwatch=CW(boom=True),
        queue_items=lambda *a: ([_item("pending_writes", "Queued")], []),
    )
    assert wny.as_list(got) == [_item("pending_writes", "Queued").line, wny.unread_line(["owner_actions"])]


# ── with the narratives retired: the ledger, the grading and the record keep being produced ──────
PRODUCERS = (
    "lambdas/coach/structured_round.py",  # the method 2 round: the only method 2 producer
    "lambdas/coach/structured_round_door.py",
    "lambdas/coach/structured_resolver.py",
    "lambdas/coach/structured_scoring.py",
    "lambdas/coach/coach_prediction_evaluator.py",  # the only grader
    "lambdas/coach/coach_calibration.py",  # the record, computed on read
    "lambdas/coach/authoritative_grades.py",
    "lambdas/coach/public_brief.py",  # the Monday public brief's filed calls
)


def test_no_producer_grader_or_record_reader_reads_a_narrative_row_or_this_switch():
    for rel in PRODUCERS:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "OUTPUT#" not in src, f"{rel} reads a narrative row: it would stop with the narratives"
        assert "outbound_trial" not in src and "weekly_needs_you" not in src, f"{rel} reads the stage 0 switch"


def test_with_the_narratives_retired_and_stage_0_live_the_ledger_is_filed_graded_and_scored(monkeypatch, live):
    import test_structured_cutover_6408 as C
    import test_structured_predictions_6408 as T
    from coach import coach_prediction_evaluator as ev, narrative_cadence, structured_scoring as SC
    from common import structured_prediction_policy as POL

    monkeypatch.setattr(C.RND, "nutrition_ready", lambda: True)
    monkeypatch.setattr(C.RES, "nutrition_ready", lambda: True)
    monkeypatch.setattr(narrative_cadence, "RETIRED_ON", "2026-12-28")  # before the synthetic rounds
    assert not narrative_cadence.is_narrative_day(T.ROUND) and narrative_cadence.plan(T.ROUND, [("x", 1)]) == ([], set())
    table = C._resolved_record(monkeypatch, rounds=2)  # filed by the real producer, resolved by the real resolver
    rows = [r for (pk, sk), r in table.items.items() if pk == POL.PARTITION_PK and "#Q#" in sk]
    assert len({r["round_id"] for r in rows}) == 2, "both rounds filed"
    resolved = [r for r in rows if r.get("status") == POL.RESOLVED]
    assert resolved and SC.scored_rows(resolved) == resolved, "graded, and the record scores what was graded"
    with open(T.GOLDEN, encoding="utf-8") as fh:
        assert T.v1_sample_evaluations(ev) == json.load(fh), "method 1 grading is what it was"
