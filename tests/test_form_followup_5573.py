"""tests/test_form_followup_5573.py — the form follow-up: detector misses, repeat call-out, one email per note (#5573).

Owner ruling R3, 2026-11-29 (on #6014): "Email per note, next morning" — a named exception to ADR-170. Each Hevy form
note gets ONE email the morning after: the exercise, what to feel, the common faults, 2–3 cues and video links taken
ONLY from the channel allowlist (`config/form_video_channel_allowlist.json`, owner-approved 2026-11-29; he strikes entries). A repeat
note on the same exercise is called out and flagged for the next coach session.

Fixtures: his form notes since 11-09, verbatim (Hevy exercise notes, read 2026-11-29). The 11-20 and 11-25 notes raised
no request — the misses this file pins. The negative control stays the issue's own ("felt off on rep 6").
Clock: every "today"/"now" is passed in, and `frozen_clock` pins the defaults to the constants (#4848, #2376). Nothing
here reaches AWS: the table and SES are fakes.
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest

for _k, _v in (("TABLE_NAME", "life-platform-test"), ("USER_ID", "matthew"), ("S3_BUCKET", "test-bucket"), ("AWS_REGION", "us-west-2")):
    os.environ.setdefault(_k, _v)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas"))
sys.path.insert(0, str(ROOT))

from training import (
    form_cue_sheets as fcs,  # noqa: E402
    form_followup as ff,  # noqa: E402
    note_requests as nr,  # noqa: E402
    training_notes as tn,  # noqa: E402
)

# his form-help notes since 11-09, verbatim: (date, exercise, template id, note)
CALF = ("Seated Calf Raise", "062AB91A")
FORM_NOTES = [
    (
        "2026-11-09",
        "Chest Supported Reverse Fly (Dumbbell)",
        "B582299E",
        "Need to double check form - i dont tend to get my arms behind my back",
    ),
    ("2026-11-13", *CALF, "Still need help with form on this machine"),
    (
        "2026-11-15",
        "Lying Db Tricep Extension",
        "2affffa8",
        "Still need help on form with this - doesnt really seem to be engaging triceps",
    ),
    ("2026-11-18", "Chest Supported Reverse Fly (Dumbbell)", "B582299E", "Still not sure my form is good"),
    ("2026-11-20", *CALF, "Form still not good on this machine - feel its more the very lower part only just above foot"),
    (
        "2026-11-25",
        "Overhead Triceps Extension (Cable)",
        "B5EFBF9C",
        "I tried focusing more on form today as still isnt obvious to me if im engaging it correctly",
    ),
    ("2026-11-27", *CALF, "Still not sure on form doesnt feel im doing the movement fully"),
]
MISSES = {"2026-11-20", "2026-11-25"}
NOW = "2026-11-29T18:00:00Z"
TODAY = "2026-11-29"


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """#4848 / #2376: every call here passes its day and instant, and any path that would default one reads THESE
    constants instead of the wall clock — the Pacific day, and the UTC instant both request modules stamp with."""
    from common import pacific_time

    monkeypatch.setattr(pacific_time, "pacific_today", lambda *a, **k: TODAY)
    monkeypatch.setattr(nr, "_now_z", lambda: NOW)
    monkeypatch.setattr(ff, "_now_z", lambda: NOW)


# ── 1. the detector misses ───────────────────────────────────────────────────────────────────
def test_the_two_missed_notes_raise_form_guidance():
    """Failing-first: before the fix `owner_request_of` returned None for both (no ask + medium, no question form).
    Mutation control: delete `_FORM_CONCERN_RE` from the precedence — both go back to None."""
    got = {d: tn.owner_request_of(n) for d, _, _, n in FORM_NOTES if d in MISSES}
    assert {d: (r or {}).get("subtype") for d, r in got.items()} == {"2026-11-20": "form_guidance", "2026-11-25": "form_guidance"}


def test_every_form_help_note_since_11_09_detects_deterministically():
    """One test, every offender reported (a parametrized test is one census gate per parameter)."""
    offenders = {d: n for d, _, _, n in FORM_NOTES if (tn.owner_request_of(n) or {}).get("subtype") != "form_guidance"}
    assert not offenders, offenders


def test_plain_form_notes_and_questions_keep_their_reading():
    """The negative control and the notes that are not a form ask stay as they were."""
    not_requests = [
        "felt off on rep 6",  # the issue's negative control
        "Also today i went lighter to really focus on form.",
        "Form slipped on the last set",  # a report about one set, no uncertainty about how to do it
        "Different machine today",
    ]
    offenders = {n: tn.owner_request_of(n) for n in not_requests if tn.owner_request_of(n) is not None}
    assert not offenders, offenders
    pushdown = (
        "I have seen people suggesting this is not one of the better tricep exercises? Not sure how true that is but cable "
        "extensions overhead have been recommended to me more.  Also today i went lighter to really focus on form."
    )
    assert tn.owner_request_of(pushdown)["subtype"] == "question"  # the question still wins over a form word
    # the deterministic output moved, so the version moves (#3816); #6562 moved it again (1.5.0, the pain class)
    assert tn.ALGO_VERSION >= "note-extractor@1.4.0"


# ── 2. the repeat call-out ───────────────────────────────────────────────────────────────────
class FakeTable:
    """put_item / query / update_item with the condition shapes this path writes, evaluated for real."""

    def __init__(self):
        self.items: dict[tuple[str, str], dict] = {}

    def _check(self, cond, cur):
        if cond is None:
            return True
        expr = cond.get_expression()
        op, vals = expr["operator"], expr["values"]
        if op == "attribute_not_exists":
            return cur is None if vals[0].name == "sk" else (cur is not None and vals[0].name not in cur)
        if op == "=":
            return cur is not None and cur.get(vals[0].name) == vals[1]
        raise AssertionError(f"unhandled condition {op}")  # pragma: no cover

    def put_item(self, Item, ConditionExpression=None):
        key = (Item["pk"], Item["sk"])
        if not self._check(ConditionExpression, self.items.get(key)):
            raise type("ConditionalCheckFailedException", (Exception,), {})("ConditionalCheckFailed")
        self.items[key] = copy.deepcopy(Item)

    def query(self, KeyConditionExpression, **kw):
        expr = KeyConditionExpression.get_expression()
        pk = expr["values"][0].get_expression()["values"][1]
        prefix = expr["values"][1].get_expression()["values"][1]
        return {"Items": [copy.deepcopy(v) for (p, s), v in sorted(self.items.items()) if p == pk and s.startswith(prefix)]}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues=None, ExpressionAttributeNames=None, ConditionExpression=None):
        key = (Key["pk"], Key["sk"])
        cur = self.items.get(key)
        if cur is None or not self._check(ConditionExpression, cur):
            raise type("ConditionalCheckFailedException", (Exception,), {})("ConditionalCheckFailed")
        names, vals = ExpressionAttributeNames or {}, ExpressionAttributeValues or {}
        for part in UpdateExpression.split(" REMOVE "):
            if part.startswith("SET "):
                for a in part[4:].split(","):
                    k, v = (x.strip() for x in a.split("="))
                    cur[names.get(k, k)] = copy.deepcopy(vals[v])
            else:
                for k in part.replace("REMOVE ", "").split(","):
                    cur.pop(names.get(k.strip(), k.strip()), None)


def _item(date, exercise, tid, note):
    items = tn.build_workout_note_items(date, f"hevy:w-{date}", [{"name": exercise, "template_id": tid, "notes": note}], now_iso=NOW)
    assert items, (date, note)
    return items[0]


def _raise_all(table, notes, now=NOW):
    for d, ex, tid, note in notes:
        nr.raise_requests(table, [_item(d, ex, tid, note)], today=d, now_iso=now, movements={})


def _calf_rows(table):
    return [r for r in nr.read_rows(table) if r["template_id"] == CALF[1]]


def test_a_repeat_form_note_on_the_same_exercise_is_called_out_and_flagged():
    t = FakeTable()
    _raise_all(t, [n for n in FORM_NOTES if n[1] == CALF[0]])
    by_date = {r["date"]: r for r in _calf_rows(t)}
    assert "repeat" not in by_date["2026-11-13"]
    assert by_date["2026-11-20"]["repeat"] == {"count": 2, "since": "2026-11-13", "dates": ["2026-11-13", "2026-11-20"]}
    third = by_date["2026-11-27"]
    assert third["repeat"]["count"] == 3 and third["coach_flag"] == nr.COACH_FLAG_REPEAT
    flagged = nr.view(nr.read_rows(t), "2026-11-28")["flagged_for_coach"]
    assert [f["date"] for f in flagged] == ["2026-11-27", "2026-11-20"]
    assert (
        ff.repeat_line(third, nr.read_rows(t)) == "This is the third form note on Seated Calf Raise since 13 Nov (13 Nov, 20 Nov, 27 Nov)."
    )


# ── 3. the email ─────────────────────────────────────────────────────────────────────────────
def _allowlist():
    return json.loads((ROOT / "config" / "form_video_channel_allowlist.json").read_text())


def test_the_allowlist_is_an_owner_approved_list_of_channel_pages_only():
    a = _allowlist()
    # owner 2026-11-29, "Keep all six" (recorded on #6014): approved as proposed
    assert a["status"] == "approved" and a["approved_by_owner"] and len(a["channels"]) >= 4
    for c in a["channels"]:
        u = urlparse(c["url"])
        assert (u.scheme, u.netloc) == ("https", "www.youtube.com") and u.path.startswith("/@") and u.path.count("/") == 1, c
        assert c["name"] and c["why"], c


def test_the_email_for_the_11_27_note_carries_answer_repeat_and_only_allowlisted_links():
    """v2 (#6497): the answer to the note leads, then the cues; the note is still quoted verbatim, the repeat called out,
    and every link is a verified video on an allow-listed channel or a labelled search of one (test_form_email_v2_6497)."""
    t = FakeTable()
    _raise_all(t, [n for n in FORM_NOTES if n[1] == CALF[0]])
    rows = nr.read_rows(t)
    row = next(r for r in rows if r["date"] == "2026-11-27")
    mail = ff.render(row, rows, _allowlist())
    assert mail["subject"] == "Form follow-up: Seated Calf Raise (your 27 Nov note)"
    body = mail["text"]
    assert "Still not sure on form doesnt feel im doing the movement fully" in body  # verbatim
    assert nr.GENERAL_GUIDANCE_LABEL in body and "not an assessment of your form" in body
    assert fcs.sheet_for("Seated Calf Raise") is None and ff.sheet_for("Seated Calf Raise") is not None  # the selection sheet
    assert body.index("A full rep on this machine") < body.index("Still not sure on form")  # the answer before the quote
    assert "third form note on Seated Calf Raise since 13 Nov" in body and "next coach session" in body
    handles = {urlparse(c["url"]).path for c in _allowlist()["channels"]}
    links = [w.strip("()") for w in body.split() if w.strip("(").startswith("http")]
    assert links and len(links) <= ff.MAX_LINKS
    for link in links:
        u = urlparse(link)
        assert u.netloc == "www.youtube.com", link
        assert "/" + u.path.split("/")[1] in handles or u.path in ("/watch", "/shorts"), link


def test_a_movement_with_no_sheet_still_gets_its_email_and_says_so():
    row = {
        "date": "2026-11-26",
        "exercise_name": "Hack Squat",
        "template_id": "ZZ",
        "note_raw": "not sure my form is right",
        "subtype": "form_guidance",
    }
    body = ff.render(row, [row], _allowlist())["text"]
    assert "can't answer this note" in body and "coach session" in body


# ── 4. sending: once per note, the next morning, dry run sends nothing ──────────────────────
class FakeSES:
    def __init__(self, fail=False):
        self.sent: list[dict] = []
        self.fail = fail

    def send_email(self, **kw):
        if self.fail:
            raise RuntimeError("ses down")
        self.sent.append(kw)
        return {"MessageId": f"m-{len(self.sent)}"}


def _send(t, ses, today, dry_run=False):
    return ff.send_due(
        t, ses, sender="s@example.com", recipient="r@example.com", dry_run=dry_run, today=today, now_iso=NOW, allowlist=_allowlist()
    )


def test_one_email_per_exercise_the_next_morning_and_never_twice(monkeypatch):
    """v2 (#6497): the two calf notes due the same morning share one email (each answered in it); the 11-09 note is before
    the note-day cutoff and is never mailed retroactively. `FORM_FOLLOWUP_GROUPING=note` restores one email per note."""
    t = FakeTable()
    _raise_all(t, FORM_NOTES[-3:], now=NOW)  # 11-20 calf, 11-25 triceps, 11-27 calf
    _raise_all(t, FORM_NOTES[:1], now="2026-11-10T03:00:00Z")  # 11-09: before the cutoff day, never mailed retroactively
    ses = FakeSES()
    first = _send(t, ses, "2026-11-30")
    assert first["due"] == 3 and first["sent"] == 2 and len(ses.sent) == 2
    subjects = sorted(m["Content"]["Simple"]["Subject"]["Data"] for m in ses.sent)
    assert subjects == [
        "Form follow-up: Overhead Triceps Extension (Cable) (your 25 Nov note)",
        "Form follow-up: Seated Calf Raise (your 20 Nov + 27 Nov notes)",
    ]
    again = _send(t, ses, "2026-12-01")
    assert again["sent"] == 0 and len(ses.sent) == 2
    calf = {r["date"]: r for r in _calf_rows(t)}
    assert calf["2026-11-27"]["followup_email"]["status"] == "sent" and calf["2026-11-20"]["followup_email"]["status"] == "sent"
    assert calf["2026-11-27"]["status"] == nr.STATUS_ANSWERED  # the email answered it: answered, channel email
    assert calf["2026-11-27"]["channel"] in (nr.CHANNEL_EMAIL, nr.CHANNEL_PACKET)
    monkeypatch.setenv(ff.GROUPING_SWITCH, "note")
    t2 = FakeTable()
    _raise_all(t2, FORM_NOTES[-3:], now=NOW)
    assert _send(t2, FakeSES(), "2026-11-30")["sent"] == 3


def test_a_note_written_today_waits_for_tomorrow_morning():
    t = FakeTable()
    _raise_all(t, FORM_NOTES[-1:])
    assert _send(t, FakeSES(), "2026-11-27")["sent"] == 0
    assert _send(t, FakeSES(), "2026-11-28")["sent"] == 1


def test_a_dry_run_builds_the_email_and_writes_nothing():
    t = FakeTable()
    _raise_all(t, FORM_NOTES[-1:])
    before = copy.deepcopy(t.items)
    ses = FakeSES()
    out = _send(t, ses, "2026-11-28", dry_run=True)
    assert out["would_send"] == 1 and not ses.sent and t.items == before


def test_a_failed_send_releases_the_claim_for_the_next_morning():
    t = FakeTable()
    _raise_all(t, FORM_NOTES[-1:])
    out = _send(t, FakeSES(fail=True), "2026-11-28")
    assert out["failed"] == 1 and out["sent"] == 0
    assert "followup_email" not in _calf_rows(t)[0]
    assert _send(t, FakeSES(), "2026-11-29")["sent"] == 1


# ── 5. the morning job: the ADR-170 owner-email path carries it, behind its switch ─────────────
def test_the_alert_digest_runs_the_followup_in_the_lambda_and_honours_the_kill_switch(monkeypatch):
    from unittest.mock import MagicMock, patch

    monkeypatch.setenv("DIGEST_QUEUE_URL", "https://sqs.fake/queue")
    sys.path.insert(0, str(ROOT / "lambdas" / "operational"))
    sys.modules.pop("alert_digest_lambda", None)
    cw = MagicMock()
    cw.describe_alarms.return_value = {"MetricAlarms": [], "CompositeAlarms": []}
    sqs = MagicMock()
    sqs.receive_message.return_value = {"Messages": []}
    with patch("boto3.client", side_effect=lambda svc, **kw: {"sqs": sqs, "sesv2": MagicMock(), "cloudwatch": cw}[svc]):
        import alert_digest_lambda as adl
    calls = []
    monkeypatch.setattr(adl, "_run_form_followups", lambda dry_run: calls.append(dry_run) or {"sent": 1})
    monkeypatch.delenv(adl.FORM_FOLLOWUP_SWITCH, raising=False)
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    assert "form_followups" not in adl.lambda_handler({}, None) and not calls  # off outside the Lambda runtime
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "life-platform-alert-digest")
    adl.lambda_handler({}, None)
    assert calls == [False]  # on by default in the deployed function
    monkeypatch.setenv(adl.FORM_FOLLOWUP_SWITCH, "off")
    adl.lambda_handler({}, None)
    assert calls == [False]  # the kill switch
    calls.clear()
    monkeypatch.setenv(adl.FORM_FOLLOWUP_SWITCH, "on")
    out = adl.lambda_handler({}, None)
    assert out["form_followups"] == {"sent": 1} and calls == [False]

    def boom(dry_run):
        raise RuntimeError("table unreachable")

    monkeypatch.setattr(adl, "_run_form_followups", boom)
    out = adl.lambda_handler({}, None)  # the alarm digest still runs
    assert out["statusCode"] == 200 and out["form_followups"]["error"] == "RuntimeError"


def test_the_alert_digest_role_reads_only_the_request_partition_and_the_allowlist():
    """Read from the role-policy SOURCE, not by importing the CDK module: importing `stacks.*` here would bind
    `stacks.constants` under this file's test env and poison the IAM-gate tests that share the worker."""
    src = (ROOT / "cdk" / "stacks" / "role_policies_operational.py").read_text()
    fn = src[src.index("def operational_alert_digest()") : src.index("def operational_traffic_digest()")]
    ddb = fn[fn.index('sid="FormFollowupRequestRows"') : fn.index('sid="FormFollowupAllowlistRead"')]
    assert 'actions=["dynamodb:Query", "dynamodb:UpdateItem"]' in ddb
    assert '{"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#training_constraints"]}}' in ddb
    assert "USER#matthew#SOURCE#training_constraints" == nr.REQUEST_PK
    s3 = fn[fn.index('sid="FormFollowupAllowlistRead"') : fn.index('sid="FormFollowupKMS"')]
    assert 'actions=["s3:GetObject"]' in s3 and f'resources=[f"{{BUCKET_ARN}}/{ff.ALLOWLIST_KEY}"]' in s3
    assert "dynamodb:PutItem" not in fn and "dynamodb:DeleteItem" not in fn
