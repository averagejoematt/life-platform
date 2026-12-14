"""tests/test_outbound_trial_6176.py — the owner's outbound-mail consolidation (#6176 ruling 2026-11-22 §9, made
standing by #6243, ruling 2026-11-23).

Held here, for every item of ``common/outbound_trial.py``:
  * the switchboard ships with every item ON and no end date; ON is the consolidated state and every fail-safe
    resolves to it: a missing line, a non-False value or a far-future day keeps the suppressed mail suppressed, and only
    an item's line set to exactly ``False`` restores that ONE item (the per-item rollback) — the Weekly Report above all;
  * OFF (the rollback) is the pre-#6176 behaviour: each gated sender takes its old path;
  * ON does what the ruling asked, and a suppressed send logs ONE ``[outbound-trial]`` line (a recognised state):
      1. the Sunday slot sends the "what changed" email (text + HTML, same recipient, no model call); Compass is held;
      2. the Plate is held and its code-built section rides the Nutrition Review (tested in
         test_nutrition_review_behavior.py, beside the Review's own handler harness), with no calorie target stated;
      3. the Review Pack is built and logged, not emailed;
      4. the story questions and the owner-words question are held before generation, and story_season_qa reads
         the pause as the recognised state (no false red);
      5. the Telegram 20:00 prompt is held but still stamps its EVAL# row (the dead-man stays fed), and the nudge
         drops items unlogged for 14+ days and sends nothing when none remain;
      6. the DLQ summary is held only when its SNS escalation went out; a canary failure is held only when a DECLARED
         alarm carries it; the Monday ops pack is logged, not emailed;
  * every reader passes a known item constant (a typo would raise in a sender, not read as anything);
  * the set of modules allowed to read the switchboard — no subscriber sender, no Morning Brief, no chronicle preview.

No test here reaches AWS or a real clock for an asserted value (#4848): every client is a fake and every day is passed in.
"""

from __future__ import annotations

import ast
import json
import os
import sys
from datetime import datetime, timezone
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
for _p in (ROOT / "lambdas", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from common import outbound_trial as ot  # noqa: E402

ITEMS = tuple(ot.TRIAL)
# The committed state, captured at import BEFORE any fixture touches it (the pin below reads these).
COMMITTED_TRIAL = dict(ot.TRIAL)


@pytest.fixture(autouse=True)
def trial_off(monkeypatch):
    """The consolidation is committed ON, so every test starts from an explicit OFF (every line exactly ``False``).

    OFF is the pre-#6176 behaviour; a test that wants an item on says so through ``trial_on`` (or ``committed``).
    """
    for item in ot.TRIAL:
        monkeypatch.setitem(ot.TRIAL, item, False)


@pytest.fixture
def trial_on(monkeypatch):
    """Turn the named items on for one test (never the committed default)."""

    def _on(*items):
        for item in items:
            monkeypatch.setitem(ot.TRIAL, item, True)

    return _on


@pytest.fixture
def committed(monkeypatch):
    """The switchboard exactly as committed (captured at import, before any fixture touched it)."""
    monkeypatch.setattr(ot, "TRIAL", dict(COMMITTED_TRIAL))
    return ot.TRIAL


def _trial_lines(caplog_or_list):
    return [ln for ln in caplog_or_list if str(ln).startswith(ot.LOG_TAG)]


# ── the switchboard ────────────────────────────────────────────────────────────────────────────


def test_the_committed_state_is_consolidated_standing_and_every_item_has_a_description():
    """#6243 (owner ruling 2026-11-23): the consolidation is permanent — every item ON, and NO end date.

    ROLLBACK, per item: set that ONE line to exactly ``False`` in common/outbound_trial.py, then deploy_fleet.sh (and
    deploy_site_api.sh for the status page). See test_rolling_back_one_item_leaves_every_other_item_consolidated.
    """
    assert len(COMMITTED_TRIAL) == 14 and all(v is True for v in COMMITTED_TRIAL.values()), COMMITTED_TRIAL
    assert set(ot.ITEMS) == set(COMMITTED_TRIAL) == set(ot.DESCRIPTIONS) and len(ot.ITEMS) == 14
    # no expiry of any spelling: the 2026-12-07 lapse that would have restored the old mail is gone
    assert not hasattr(ot, "TRIAL_ENDS_ON") and not hasattr(ot, "trial_ended")
    src = (ROOT / "lambdas" / "common" / "outbound_trial.py").read_text(encoding="utf-8")
    for clock in ("pacific_today", "pacific_now", "datetime", "date.today", "time.time", "os.environ", "ssm"):
        assert clock not in src, f"outbound_trial reads {clock!r}: a clock or runtime setting could turn an item off"
    assert list(inspect_params(ot.is_on)) == ["item"], "is_on must take no day: no date may turn an item off"


def inspect_params(fn):
    import inspect

    return inspect.signature(fn).parameters


def test_the_committed_state_holds_on_any_day(committed, monkeypatch):
    """The 12-07 lapse cannot come back by another route: with the Pacific clock moved past it, nothing turns off."""
    import common.pacific_time as pt

    for day in ("2026-12-06", "2026-12-07", "2026-12-08", "2027-06-01", "2099-01-01"):
        monkeypatch.setattr(pt, "pacific_today", lambda d=day: d)
        assert all(ot.is_on(i) for i in ot.ITEMS), day


@pytest.mark.parametrize("bad", ["<missing>", None, 0, "", "false", "False", "off", "no", [], {}, 0.0])
def test_a_missing_or_malformed_line_reads_consolidated_never_the_old_volume(committed, bad):
    """FAIL-SAFE (#6243): only an exact ``False`` restores an item; anything else — a dropped line, None, 0, an empty
    string, a 'false' typed as a string — keeps the suppressed mail suppressed. Mutation: `return bool(TRIAL[item])`."""
    for item in ot.ITEMS:
        if bad == "<missing>":
            del committed[item]
        else:
            committed[item] = bad
        assert ot.is_on(item) is True, f"{item}={bad!r} restored the old mail"
        committed[item] = True


def test_an_empty_or_replaced_switchboard_reads_consolidated(monkeypatch):
    monkeypatch.setattr(ot, "TRIAL", {})
    assert all(ot.is_on(i) for i in ot.ITEMS)


@pytest.mark.parametrize("item", ITEMS)
def test_rolling_back_one_item_leaves_every_other_item_consolidated(committed, item):
    """ROLLBACK is per item and explicit: that line set to exactly False — and only that item returns."""
    committed[item] = False
    assert ot.is_on(item) is False
    assert all(ot.is_on(other) for other in ot.ITEMS if other != item)


def test_an_unknown_item_raises_instead_of_reading_anything():
    with pytest.raises(KeyError):
        ot.is_on("sunday_what_chnaged")


# premerge-gate: 6243: an rglob sweep of lambdas/ for every outbound_trial.is_on(...) call — a reader that passes a misspelt name, a literal string or a day would raise or bypass the switchboard in a sender, so it must red BEFORE merge.
def test_every_reader_asks_about_a_known_item_constant_and_nothing_else():
    """The switchboard's only runtime failure is an unknown name (KeyError). Every call site in lambdas/ passes exactly
    one argument, ``outbound_trial.<CONST>`` (or ``ot.<CONST>``), naming an item in ITEMS — so no sender can raise."""
    const_to_item = {name: getattr(ot, name) for name in dir(ot) if name.isupper() and getattr(ot, name) in ot.ITEMS}
    seen = 0
    for path in (ROOT / "lambdas").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "is_on"):
                continue
            if not (isinstance(node.func.value, ast.Name) and node.func.value.id == "outbound_trial"):
                continue
            seen += 1
            where = f"{path.relative_to(ROOT)}:{node.lineno}"
            assert len(node.args) == 1 and not node.keywords, f"{where}: is_on takes the item only"
            arg = node.args[0]
            assert isinstance(arg, ast.Attribute) and arg.attr in const_to_item, f"{where}: not a known item constant"
    assert seen >= 13, f"only {seen} is_on call sites found — the sweep lost its readers"


def test_nothing_short_of_an_explicit_rollback_sends_the_weekly_report(digest, monkeypatch):
    """The Weekly Report prints stored owner notes, stale and private ones included (#6243). Under the committed
    state, an empty switchboard, a dropped line, a malformed value, a far-future day or every OTHER item rolled back,
    the Sunday slot sends the "what changed" email and never gathers the report. Only SUNDAY_WHAT_CHANGED = False does."""
    import common.pacific_time as pt
    from emails import weekly_what_changed_send as wws

    wd, _sent, _ = digest
    took = []
    monkeypatch.setattr(wws, "send", lambda *a, **k: took.append("what_changed") or {"statusCode": 200})
    monkeypatch.setattr(wd, "gather_all", lambda: took.append("weekly_report") or None)

    def run(trial):
        took.clear()
        monkeypatch.setattr(ot, "TRIAL", trial)
        wd.lambda_handler({}, None)
        return list(took)

    base = dict(COMMITTED_TRIAL)
    others_off = {i: (i == ot.SUNDAY_WHAT_CHANGED) for i in ot.ITEMS}
    cases = {
        "committed": base,
        "empty": {},
        "line dropped": {k: v for k, v in base.items() if k != ot.SUNDAY_WHAT_CHANGED},
        "None": {**base, ot.SUNDAY_WHAT_CHANGED: None},
        "0": {**base, ot.SUNDAY_WHAT_CHANGED: 0},
        "'false'": {**base, ot.SUNDAY_WHAT_CHANGED: "false"},
        "every other item rolled back": others_off,
    }
    for label, trial in cases.items():
        assert run(dict(trial)) == ["what_changed"], f"{label}: the Weekly Report path was taken"
    monkeypatch.setattr(pt, "pacific_today", lambda: "2027-01-03")
    assert run(dict(base)) == ["what_changed"], "a later day brought the Weekly Report back"
    assert run({**base, ot.SUNDAY_WHAT_CHANGED: False}) == ["weekly_report"], "the explicit rollback must still work"


def test_a_suppression_is_one_parseable_line():
    lines = []
    rec = ot.suppressed(ot.OPS_MONDAY_PACK, "life-platform-traffic-digest", log=lines.append, subject="x")
    assert len(lines) == 1 and lines[0].startswith("[outbound-trial] ")
    parsed = json.loads(lines[0][len("[outbound-trial] ") :])
    assert parsed == rec and parsed["event"] == "suppressed" and parsed["reason"] == ot.DESCRIPTIONS[ot.OPS_MONDAY_PACK]


def test_status_page_reads_a_paused_sender_as_paused_only_when_on(trial_on):
    assert ot.status_page_note("weekly_plate") is None
    trial_on(ot.PLATE_INTO_NUTRITION_REVIEW, ot.SUNDAY_WHAT_CHANGED)
    assert "folded into the Saturday Nutrition Review" in ot.status_page_note("weekly_plate")
    note = ot.status_page_note("monday_compass")
    assert note.startswith("Paused by the owner's email consolidation") and "trial" not in note  # #6243: no longer a trial
    assert ot.status_page_note("nutrition_review") is None  # the Review keeps its weekly cadence
    assert ot.status_page_note("weekly_digest") is None  # its slot still sends (the new email)


# ── who may read the switchboard ───────────────────────────────────────────────────────────────

# premerge-gate: 6176: an rglob sweep of lambdas/ for importers of common.outbound_trial — a subscriber sender, the Morning Brief or the chronicle preview that starts reading the owner's trial switchboard must red BEFORE merge.
ALLOWED_READERS = {
    "lambdas/emails/weekly_digest_lambda.py",
    "lambdas/emails/weekly_what_changed_send.py",
    "lambdas/emails/monday_compass_lambda.py",
    "lambdas/emails/monthly_digest_lambda.py",  # #6395: the letter's fold into the first-Sunday weekly (built dark)
    "lambdas/emails/weekly_plate_lambda.py",
    "lambdas/emails/nutrition_review_lambda.py",
    "lambdas/emails/ai_review_pack_lambda.py",
    "lambdas/emails/wednesday_chronicle_lambda.py",
    "lambdas/emails/evening_nudge_lambda.py",
    "lambdas/coach/evening_checkin.py",
    "lambdas/coach/morning_checkin_ledger.py",
    "lambdas/coach/coach_event_triggers.py",
    "lambdas/coach/calibration_deadman_alert.py",
    "lambdas/operational/dlq_consumer_lambda.py",
    "lambdas/operational/canary_lambda.py",
    "lambdas/operational/traffic_digest_lambda.py",
    "lambdas/operational/story_season_qa.py",
    "lambdas/web/site_api_status.py",
    "lambdas/operational/coherence_sentinel_lambda.py",  # #6395 stage 0 (dark): stands down from the retired narratives; no mail
    "lambdas/coach/narrative_stop.py",  # #6395 stage 1 (dark): the narratives' readers read the weekly public brief; no mail
}
#: Senders the trial must never touch: subscriber mail, the Morning Brief (#6175 owns it), the chronicle preview and
#: its approval path, the ADR-170 digest, the continuity switch, qa-smoke's urgent deploy-health mail.
NEVER_READERS = {
    "lambdas/compute/weekly_signal_lambda.py",
    "lambdas/emails/chronicle_email_sender_lambda.py",
    "lambdas/emails/between_chronicle_lambda.py",
    "lambdas/web/email_subscriber_lambda.py",
    "lambdas/web/subscriber_onboarding_lambda.py",
    "lambdas/emails/daily_brief_lambda.py",
    "lambdas/emails/chronicle_store.py",
    "lambdas/operational/alert_digest_lambda.py",
    "lambdas/operational/permanence_lambda.py",
    "lambdas/operational/qa_smoke_lambda.py",
}


def _imports_outbound_trial(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "common" and any(a.name == "outbound_trial" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module == "common.outbound_trial":
            return True
        if isinstance(node, ast.Import) and any(a.name == "common.outbound_trial" for a in node.names):
            return True
    return False


def test_only_the_owner_facing_senders_read_the_switchboard():
    readers = {str(p.relative_to(ROOT)) for p in (ROOT / "lambdas").rglob("*.py") if _imports_outbound_trial(p)}
    assert (
        readers == ALLOWED_READERS
    ), f"unexpected readers {sorted(readers - ALLOWED_READERS)}; missing {sorted(ALLOWED_READERS - readers)}"
    for path in NEVER_READERS:
        assert (ROOT / path).exists(), f"{path} moved — re-point this guard"
        assert path not in readers


# ── #6243: what still escalates at once (owner ruling 2026-11-23, Priority 3) ──────────────────

#: The immediate-escalation set the consolidation and the qa-smoke routing leave untouched. Each is pinned below to the
#: thing that delivers it, so a later "noise" change that drops one reds here as well as in its own test.
URGENT_PAGED = {  # ADR-143 page (email since 2026-12-13) — outage / spend hard stop / the alert email's sender (tests/test_paging_alarms_1333.py owns the wiring)
    "paging-budget-tier-3",
    "paging-pipeline-dead",
    "life-platform-canary-ddb-failure",
    "life-platform-canary-s3-failure",
    "life-platform-alert-digest-errors",
    "life-platform-alert-digest-queue-age",
}
URGENT_OWNER_ACTIONS = {  # ADR-170 `Do:` email — publication holds, a dead login, the tier-3 decision
    "chronicle-autopublish-held": "approve or hold the chronicle draft",
    "panelcast-autopublish-held": "approve or drop the held Panel episode",
    "ingest-auth-unhealthy-whoop": "reconnect a data source",
    "paging-budget-tier-3": "decide on AI spend (paused at the ceiling)",
}


def test_the_urgent_escalation_set_still_escalates():
    """Production, publication and spend incidents still reach a human at once; none reads this switchboard."""
    import importlib.util

    from operational import owner_actions

    spec = importlib.util.spec_from_file_location("paging_1333", ROOT / "tests" / "test_paging_alarms_1333.py")
    paging = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(paging)
    assert paging.PAGED_P1_SET == URGENT_PAGED, "the ADR-143 paged set changed — amend ADR-143 and this list together"
    stacks = (ROOT / "cdk" / "stacks" / "monitoring_stack.py").read_text() + (ROOT / "cdk" / "stacks" / "operational_stack.py").read_text()
    for name in URGENT_PAGED:
        assert f'"{name}"' in stacks, f"{name} is no longer declared"
    for alarm, short in URGENT_OWNER_ACTIONS.items():
        hit = owner_actions.owner_action_for(alarm)
        assert hit is not None and hit.short == short, f"{alarm} no longer mails the owner a `Do:` step"
    # the urgent topic still reaches the owner through the digest queue (ADR-170); its real-time
    # triage subscriber, the remediation dispatcher (ADR-170 §5), was retired by #6654
    assert "sns_subs.SqsSubscription(digest_queue, raw_message_delivery=False)" in stacks
    assert "LambdaSubscription(dispatcher_lambda)" not in stacks
    # a routine qa-smoke line is NOT an owner action (it is a digest record + the qa-smoke-failures alarm), by design
    assert owner_actions.owner_action_for("qa-smoke: deploy-health failures") is None


# ── item 1: the Sunday email; Compass held ─────────────────────────────────────────────────────


def _week(**over):
    base = {
        "withings": {"weight_avg": 288.0},
        "whoop": {"recovery_avg": 64.0, "hrv_avg": 55.5, "rhr_avg": 52.0},
        "sleep": {"duration_avg_hrs": 7.6},
        "mf_workouts": {"workout_count": 6},
        "apple": {"steps_avg": 9200.0},
        "macrofactor": {"calories_avg": 1198.0, "protein_avg_g": 145.0, "days_logged": 7},
        "habitify": {"mvp_avg_pct": 70.0},
    }
    base.update(over)
    return base


DATES = {"this_start": "2026-11-15", "this_end": "2026-11-21", "prior_start": "2026-11-08", "prior_end": "2026-11-14"}


def test_what_changed_splits_by_threshold_and_never_prints_an_absence_as_zero():
    from emails import sunday_what_changed as swc

    this = _week(withings={"weight_avg": 285.1}, apple={"steps_avg": None}, habitify=None)
    prior = _week(withings={"weight_avg": 290.7}, whoop={"recovery_avg": 66.0, "hrv_avg": 56.0, "rhr_avg": 52.0})
    out = swc.compare(this, prior)
    assert any(ln.startswith("Weight (weekly mean): 290.7 lb → 285.1 lb (−5.6 lb)") for ln in out["changed"])
    assert any(ln.startswith("Recovery (mean): 66% → 64%") for ln in out["unchanged"])  # 2 < the 5-point threshold
    assert any("Steps" in ln and "no Apple Health reading this week" in ln for ln in out["unknown"])
    assert any("Essential habits" in ln and "no Habitify reading" in ln for ln in out["unknown"])
    assert not any("Steps" in ln for ln in out["changed"] + out["unchanged"])


def test_the_sunday_email_has_one_decision_at_most_and_states_no_calorie_target():
    from emails import sunday_what_changed as swc

    advice = {"readable": True, "decisions_this_week": 0, "decisions_last_week": 6}
    email = swc.build({"this": _week(), "prior": _week(), "dates": DATES}, advice, week_number=11)
    assert email["subject"].startswith("Week 11: nothing new needs you")
    assert email["sections"]["ONE DECISION"] == ["Nothing new needs you this week."]
    status = " ".join(email["sections"]["ADVICE STATUS"])
    assert "not recorded" in status and "nothing is inferred from sensor, training or food data" in status
    for forbidden in ("target", "1,500", "1,600", "1,900", "Board", "Chair"):
        assert forbidden not in email["text"], forbidden
    assert email["html"].count("<h2") == 5 and "<script" not in email["html"]


def test_an_owner_marked_undecided_ask_is_the_one_decision():
    from emails import sunday_what_changed as swc

    advice = {"readable": True, "open_decision": {"coach_id": "nutrition_coach", "ask_id": "a1", "since": "2026-11-18"}}
    email = swc.build({"this": _week(), "prior": _week(), "dates": DATES}, advice)
    assert email["subject"].startswith("one decision")
    assert "'not yet decided' on 2026-11-18" in email["sections"]["ONE DECISION"][0]


def test_unreadable_advice_status_says_so_and_is_never_zero():
    from emails import sunday_what_changed as swc

    lines = swc.advice_lines({"readable": False, "error": "ClientError"})
    assert lines == ["Advice status could not be read this week, so none is shown. Nothing here is a zero."]
    assert swc.decision_lines({"readable": False}) == ["Nothing new needs you this week."]


def test_advice_status_counts_only_what_he_recorded():
    from emails import advice_status as AS

    decisions = [
        {"sk": "DECISION#2026-11-16T10:00:00.000Z", "date": "2026-11-16", "followed": True},
        {"sk": "DECISION#2026-11-10T10:00:00.000Z", "date": "2026-11-10", "followed": False},
    ]
    answers = {
        ("nutrition_coach", "a1"): {"state": "acted_on", "recorded_at": "2026-11-17T00:00:00Z", "revisions": 1},
        ("nutrition_coach", "a2"): {"state": "not_yet_decided", "recorded_at": "2026-11-12T00:00:00Z", "revisions": 1},
        ("sleep_coach", "a3"): {"state": "declined", "recorded_at": "2026-11-01T00:00:00Z", "revisions": 2},
    }
    out = AS.summarize(decisions, answers, "2026-11-15", "2026-11-21", "2026-11-08", "2026-11-14")
    assert (out["decisions_this_week"], out["decisions_last_week"]) == (1, 1)
    assert out["ask_answers_this_week"] == {"acted_on": 1}  # the 11-01 answer is not this week's
    assert out["open_decision"] == {"coach_id": "nutrition_coach", "ask_id": "a2", "since": "2026-11-12"}
    assert "linked_states" not in out  # links have one reader, the owner's MCP tool — never this email


def test_advice_status_narrows_on_decisions_hides_tombstones_and_reports_a_read_failure(monkeypatch):
    from emails import advice_status as AS

    seen = []

    class T:
        def __init__(self, items=None, err=None):
            self.items, self.err = items or [], err

        def query(self, **kw):
            seen.append(kw["KeyConditionExpression"].get_expression()["values"][1].get_expression()["values"][1])
            if self.err:
                raise self.err
            return {"Items": self.items}

    monkeypatch.setattr(AS, "_answers", lambda table, user_id: {})
    wiped = {"sk": "DECISION#2026-11-16T10:00:00.000Z", "date": "2026-11-16", "tombstone": True}
    assert AS.read(T([wiped]), "matthew", "2026-11-15", "2026-11-21", "2026-11-08", "2026-11-14")["decisions_this_week"] == 0
    assert seen == ["DECISION#"]
    assert AS.read(T(err=RuntimeError("x")), "matthew", "2026-11-15", "2026-11-21", "2026-11-08", "2026-11-14") == {
        "readable": False,
        "error": "RuntimeError",
    }


@pytest.fixture
def digest(monkeypatch):
    from emails import weekly_digest_lambda as wd, weekly_what_changed_send as wws

    sent, recorded = [], []
    monkeypatch.setattr(wd.send_ledger, "should_skip_replay", lambda *a, **k: False)
    monkeypatch.setattr(wws, "guarded_send_email", lambda ses, dry, **kw: sent.append(kw) or {"MessageId": "m"})
    monkeypatch.setattr(wd, "record_email_send", lambda table, name, key: recorded.append((name, key)))
    monkeypatch.setattr(wd, "call_haiku", lambda *a, **k: pytest.fail("the Sunday email makes no model call"))
    monkeypatch.setattr(wws.advice_status, "read", lambda *a, **k: {"readable": True, "decisions_this_week": 0, "decisions_last_week": 0})
    return wd, sent, recorded


def test_sunday_slot_off_is_the_weekly_report_path(digest, monkeypatch):
    wd, sent, _ = digest
    from emails import weekly_what_changed_send as wws

    monkeypatch.setattr(wws, "send", lambda *a, **k: pytest.fail("trial path taken with the item off"))
    monkeypatch.setattr(wd, "gather_all", lambda: None)
    assert wd.lambda_handler({}, None) == {"statusCode": 500, "body": "Failed to gather data"}
    assert sent == []


def test_sunday_slot_on_sends_the_what_changed_email_once(digest, monkeypatch, trial_on):
    wd, sent, recorded = digest
    trial_on(ot.SUNDAY_WHAT_CHANGED)
    monkeypatch.setattr(wd, "gather_all", lambda: ({"this": _week(), "prior": _week(), "dates": DATES}, {}))
    resp = wd.lambda_handler({}, None)
    assert resp["statusCode"] == 200 and len(sent) == 1
    msg = sent[0]
    assert msg["Destination"] == {"ToAddresses": [wd.RECIPIENT]}
    body = msg["Content"]["Simple"]["Body"]
    assert set(body) == {"Text", "Html"} and "WHAT CHANGED" in body["Text"]["Data"]
    assert msg["EmailTags"] == [{"Name": "message_type", "Value": "weekly_what_changed"}]
    assert recorded and recorded[0][0] == "weekly_digest"  # the same replay ledger: never twice in one week


def test_compass_is_held_before_any_read_when_on(monkeypatch, trial_on):
    from emails import monday_compass_lambda as mc

    monkeypatch.setattr(mc.send_ledger, "should_skip_replay", lambda *a, **k: True)
    assert "already sent" in mc.lambda_handler({}, None)["body"]  # OFF: today's path (the replay guard runs)
    trial_on(ot.SUNDAY_WHAT_CHANGED)
    monkeypatch.setattr(mc.send_ledger, "should_skip_replay", lambda *a, **k: pytest.fail("no read when held"))
    body = json.loads(mc.lambda_handler({}, None)["body"])
    assert body["suppressed"] is True and body["item"] == ot.SUNDAY_WHAT_CHANGED and body["function"] == "monday-compass"


# ── item 2: the Plate held (the fold is tested with the Review's own harness) ─────────────────


def test_plate_is_held_before_any_read_when_on(monkeypatch, trial_on):
    from emails import weekly_plate_lambda as wp

    monkeypatch.setattr(wp.send_ledger, "should_skip_replay", lambda *a, **k: True)
    assert "already sent" in wp.lambda_handler({}, None)["body"]
    trial_on(ot.PLATE_INTO_NUTRITION_REVIEW)
    monkeypatch.setattr(wp, "gather_data", lambda: pytest.fail("no read when held"))
    body = json.loads(wp.lambda_handler({}, None)["body"])
    assert body["suppressed"] is True and body["function"] == "weekly-plate"


def test_plate_fold_counts_foods_and_states_no_target():
    from emails import plate_fold

    rows = [
        {"food_log": [{"food_name": "Greek Yogurt"}, {"food_name": "Creatine"}, {"food_name": "eggs"}]},
        {"food_log": [{"food_name": "greek yogurt"}, {"food_name": "Eggs"}, {"food_name": "Eggs"}]},
        {"food_log": None},
    ]
    assert plate_fold.top_foods(rows) == [("eggs", 3), ("Greek Yogurt", 2)]
    html = plate_fold.html_section(plate_fold.top_foods(rows), menu_built=True)
    assert plate_fold.TARGET_NOTE in html and "kcal" not in html and "Creatine" not in html
    assert "nothing to count" in plate_fold.html_section([], menu_built=False)


# ── item 3: the Review Pack built and logged, not emailed ──────────────────────────────────────


@pytest.fixture
def pack(monkeypatch):
    from emails import ai_review_pack_lambda as arp

    sent, logged = [], []
    monkeypatch.setattr(arp.send_ledger, "should_skip_replay", lambda *a, **k: False)
    monkeypatch.setattr(arp, "gather_week", lambda dates: ({"chronicle": [{"_key": "k1", "date": "2026-11-18", "text": "draft"}]}, {}, 0))
    monkeypatch.setattr(arp, "compute_ranking", lambda by, **kw: None)
    monkeypatch.setattr(arp, "compute_promotion_proposals", lambda t: None)
    monkeypatch.setattr(arp, "guarded_send_email", lambda ses, dry, **kw: sent.append(kw))
    monkeypatch.setattr(arp, "record_email_send", lambda *a: None)
    monkeypatch.setattr(arp.logger, "info", lambda msg, *a: logged.append(str(msg)))
    return arp, sent, logged


def test_review_pack_off_still_emails(pack):
    arp, sent, logged = pack
    arp.lambda_handler({}, None)
    assert len(sent) == 1 and not _trial_lines(logged)


def test_review_pack_on_is_built_and_logged_not_emailed(pack, trial_on):
    arp, sent, logged = pack
    trial_on(ot.REVIEW_PACK_NOT_EMAILED)
    resp = arp.lambda_handler({}, None)
    assert sent == [] and resp["suppressed"] is True
    assert any(ln.startswith("[ai-review-pack] pack_record") and "key=k1" in ln for ln in logged)
    assert len(_trial_lines(logged)) == 1


# ── item 4: the story desk's questions held; its dead-man reads the pause ──────────────────────


def test_story_questions_are_held_before_generation(monkeypatch, trial_on):
    from emails import wednesday_chronicle_lambda as wc

    class Table:
        def get_item(self, **kw):
            raise AssertionError("no marker read when held")

    monkeypatch.setattr(wc, "table", Table())
    monkeypatch.setattr(wc, "ses", None)
    trial_on(ot.STORY_QUESTIONS_PAUSED)
    for event in ({"story_questions": True}, {"tuesday_question": True}):
        body = json.loads(wc.lambda_handler(event, None)["body"])
        assert body["status"] == "suppressed" and body["item"] == ot.STORY_QUESTIONS_PAUSED


def test_story_questions_off_take_the_old_path(monkeypatch):
    from emails import wednesday_chronicle_lambda as wc

    class Table:
        def get_item(self, **kw):
            return {"Item": {"sk": kw["Key"]["sk"]}}  # already sent -> the old idempotent no-op

    monkeypatch.setattr(wc, "table", Table())
    from content import story_dossier

    monkeypatch.setattr(story_dossier, "week_containing", lambda d: {"week": 11, "start": "2026-11-16", "end": "2026-11-22"})
    for event in ({"story_questions": True}, {"tuesday_question": True}):
        assert json.loads(wc.lambda_handler(event, None)["body"])["status"] == "already_sent"


def _questions_check(now):
    from operational import story_season_qa as ssq
    from operational.qa_check import CONTENT_TRUTH, Check

    class T:
        def query(self, **kw):
            return {"Items": []}

    out = ssq.check_story_season(T(), "USER#matthew#SOURCE#", Check, CONTENT_TRUTH, lambda: now, site_base_url="https://x.invalid")
    return next(c for c in out if c.name == ssq.QUESTIONS_CHECK)


def test_story_season_dead_man_reads_the_pause_as_recognised(trial_on, monkeypatch):
    import operational.story_season_qa as ssq

    monkeypatch.setattr(ssq, "week_containing", lambda d: {"week": 11, "start": "2026-11-16", "end": "2026-11-22"})
    now = datetime(2026, 11, 17, 20, 0, tzinfo=timezone.utc)  # Tuesday: Monday 09:00 PT's send is owed
    assert _questions_check(now).passed is False  # OFF: a missing marker is a miss, exactly as today
    trial_on(ot.STORY_QUESTIONS_PAUSED)
    c = _questions_check(now)
    assert c.passed is True and "paused by the owner's email consolidation" in c.message


# ── item 5: one channel at 20:00, and the quiet rule (items 7-8, #6290: the Telegram prompts have their own switches) ───────────────────────────────────────────


def test_telegram_prompt_is_held_and_still_feeds_its_dead_man(trial_on):
    from coach import evening_checkin as ec
    from common.pacific_time import PACIFIC

    stamps = []

    class T:
        def get_item(self, **kw):
            return {}

        def put_item(self, Item, **kw):
            stamps.append(Item)

        def update_item(self, **kw):
            raise AssertionError("no prompt claimed when held")

    evening = datetime(2026, 11, 20, 20, 0, tzinfo=PACIFIC)
    seat = lambda persona: ("tok", 1)  # noqa: E731
    trial_on(ot.TELEGRAM_EVENING_PROMPT_HELD)
    out = ec.run_prompt(T(), evening, seat, lambda *a: pytest.fail("held prompt was sent"), now_utc=evening.astimezone(timezone.utc))
    assert out["reason"] == ec.OUTBOUND_TRIAL_REASON
    assert [s["sk"] for s in stamps] == ["EVAL#2026-11-20"] and stamps[0]["reason"] == ec.OUTBOUND_TRIAL_REASON


def test_quiet_rule_split_is_pure():
    from emails import evening_nudge_lambda as en

    missing = [{"name": "Supplements"}, {"name": "Journal"}]
    kept, dropped = en.split_stale(missing, {"Supplements": 2, "Journal": None})
    assert [m["name"] for m in kept] == ["Supplements"] and [m["name"] for m in dropped] == ["Journal"]


@pytest.fixture
def nudge(monkeypatch):
    from emails import evening_nudge_lambda as en

    sent, logged = [], []
    today = "2026-11-21"
    monkeypatch.setattr(en, "pacific_today", lambda: today)
    monkeypatch.setattr(en, "_run_named_human_contact_leg", lambda *a: None)
    monkeypatch.setattr(en.send_ledger, "should_skip_replay", lambda *a, **k: False)
    monkeypatch.setattr(en.send_ledger, "record_sent", lambda *a, **k: None)
    monkeypatch.setattr(en, "guarded_send_email", lambda ses, dry, **kw: sent.append(kw))
    monkeypatch.setattr(en, "manual_capture_sources", lambda: {})
    monkeypatch.setattr(en, "_build_morning_note_section", lambda d: "")
    # Supplements were last logged 3 days ago; journal, How We Feel and the ritual not in the window.
    monkeypatch.setattr(en, "_check_supplements", lambda d: (d == "2026-11-18", ""))
    monkeypatch.setattr(en, "_check_journal", lambda d: (False, "No journal entries"))
    monkeypatch.setattr(en, "_check_how_we_feel", lambda d: (False, ""))
    monkeypatch.setattr(en, "_check_evening_ritual", lambda d: (["connection", "mood_valence", "intake_count"], "Not logged yet"))
    monkeypatch.setattr(en.logger, "info", lambda msg, *a: logged.append(str(msg)))
    return en, sent, logged


def _subject(msg):
    return msg["Content"]["Simple"]["Subject"]["Data"]


def test_nudge_off_lists_all_four_as_today(nudge):
    en, sent, _ = nudge
    en.lambda_handler({}, None)
    assert _subject(sent[0]) == "Evening nudge · 4 thing(s) to log before bed"


def test_nudge_on_drops_stale_items(nudge, trial_on):
    en, sent, logged = nudge
    trial_on(ot.EVENING_ONE_CHANNEL)
    en.lambda_handler({}, None)
    assert _subject(sent[0]) == "Evening nudge · 1 thing(s) to log before bed"
    html = sent[0]["Content"]["Simple"]["Body"]["Html"]["Data"]
    assert "one tap each" not in html and "/api/ritual_log" not in html  # #6243: the tap section is gone


def test_nudge_on_sends_nothing_when_every_item_is_stale(nudge, trial_on, monkeypatch):
    en, sent, logged = nudge
    monkeypatch.setattr(en, "_check_supplements", lambda d: (False, "No supplements logged"))
    trial_on(ot.EVENING_ONE_CHANNEL)
    resp = en.lambda_handler({}, None)
    assert sent == [] and resp["suppressed"] is True
    rec = json.loads(_trial_lines(logged)[0][len(ot.LOG_TAG) + 1 :])
    assert rec["function"] == "evening-nudge" and sorted(rec["dropped"]) == ["Evening Ritual", "How We Feel", "Journal", "Supplements"]


def test_an_item_logged_thirteen_days_ago_is_not_stale(monkeypatch):
    from emails import evening_nudge_lambda as en

    monkeypatch.setattr(en, "_check_supplements", lambda d: (d == "2026-11-08", ""))
    assert en.last_logged_within("Supplements", "2026-11-21") == 13
    monkeypatch.setattr(en, "_check_supplements", lambda d: (d == "2026-11-07", ""))
    assert en.last_logged_within("Supplements", "2026-11-21") is None  # 14 days unlogged, today included


# ── item 6: ordinary ops mail ──────────────────────────────────────────────────────────────────


@pytest.fixture
def dlq(monkeypatch):
    from operational import dlq_consumer_lambda as d

    calls = []
    monkeypatch.setattr(d, "send_alert", lambda esc, dry_run=False: calls.append("ses"))
    return d, calls


def _drive_dlq(d, monkeypatch, paged):
    monkeypatch.setattr(d, "DLQ_URL", "https://sqs.invalid/q")
    monkeypatch.setattr(d, "page_operator", lambda esc: paged)

    def process(msg, stats, escalations):
        escalations.append({"function_name": "whoop-data-ingestion", "message_id": "m1"})

    monkeypatch.setattr(d, "process_message", process)

    class SQS:
        n = 0

        def receive_message(self, **kw):
            SQS.n += 1
            return {"Messages": [{"MessageId": "m1"}]} if SQS.n == 1 else {"Messages": []}

    monkeypatch.setattr(d, "sqs", SQS())
    monkeypatch.setattr(d, "_time_left_ms", lambda ctx, started: 1000)
    d.lambda_handler({}, None)


@pytest.mark.parametrize("on,paged,emailed", [(False, True, True), (True, True, False), (True, False, True)])
def test_dlq_summary_held_only_when_the_sns_escalation_went_out(dlq, monkeypatch, trial_on, on, paged, emailed):
    d, calls = dlq
    if on:
        trial_on(ot.OPS_DLQ_SUMMARY)
    _drive_dlq(d, monkeypatch, paged)
    assert (calls == ["ses"]) is emailed


def test_canary_only_holds_failures_a_declared_alarm_carries():
    import platform_model_alarms as pma
    from operational import canary_lambda as cl

    declared = set(pma.extract_alarms())
    assert set(cl.CHECK_ALARM_NAMES.values()) <= declared, sorted(set(cl.CHECK_ALARM_NAMES.values()) - declared)
    email, alarmed = cl.split_alarmed([{"check_key": "dynamodb"}, {"check_key": "subscribe"}, {"check_key": "s3"}])
    assert [f["check_key"] for f in email] == ["subscribe"]  # no alarm behind it: still emailed
    assert [f["check_key"] for f in alarmed] == ["dynamodb", "s3"]


def test_ops_pack_text_is_readable():
    from operational import ops_pack_record

    text = ops_pack_record.pack_text(
        "<html><style>.x{}</style><h2>Weekly ops</h2><p>17 views &amp; 4 visitors</p><table><tr><td>a</td></tr></table></html>"
    )
    assert text.splitlines()[:2] == ["Weekly ops", "17 views & 4 visitors"] and ".x" not in text


# ── the measurement script ─────────────────────────────────────────────────────────────────────


def test_measurement_windows_are_consecutive_weeks_ending_on_the_end_day():
    from datetime import date

    import owner_outbound_volume as oov

    w = oov.windows(date(2026, 11, 20), 2)
    assert w == [(date(2026, 11, 7), date(2026, 11, 13)), (date(2026, 11, 14), date(2026, 11, 20))]
    assert all(group.startswith("/aws/lambda/") for _, group, _ in oov.SENDS)


# ── #6290: the Telegram evening prompt and morning check-in are held, evaluated and stamped, never sent ───────────────


class _Ledger:
    def __init__(self):
        self.puts, self.updates = [], []

    def get_item(self, **kw):
        return {}

    def put_item(self, Item, **kw):
        self.puts.append(Item)

    def update_item(self, **kw):
        self.updates.append(kw)


def _evening(trial_on_flag, trial_on, now_extra=None, item_5=False):
    from coach import evening_checkin as ec
    from common.pacific_time import PACIFIC

    t, sent = _Ledger(), []
    when = datetime(2026, 11, 26, 20, 0, tzinfo=PACIFIC)
    if trial_on_flag:
        trial_on(ot.TELEGRAM_EVENING_PROMPT_HELD)
    if item_5:
        trial_on(ot.EVENING_ONE_CHANNEL)
    out = ec.run_prompt(t, when.replace(hour=19), lambda p: ("tok", 1), lambda *a: sent.append(a), now_utc=when.astimezone(timezone.utc))
    return out, t, sent


def test_6290_evening_prompt_held_stamps_a_deliberate_hold_and_sends_nothing(trial_on):
    from coach import evening_checkin as ec

    out, t, sent = _evening(True, trial_on)
    assert sent == [] and t.updates == [] and out["reason"] == ec.OUTBOUND_TRIAL_REASON
    assert [p["sk"] for p in t.puts] == ["EVAL#2026-11-26"] and t.puts[0]["reason"] == "held_by_owner_ruling_not_sent"
    assert "sent" not in {t.puts[0]["reason"]}


def test_6290_evening_prompt_restored_by_its_own_one_line(trial_on):
    out, t, sent = _evening(False, trial_on)
    assert len(sent) == 1 and out["reason"] == "sent"
    assert [p["sk"] for p in t.puts] == ["PROMPT#2026-11-26", "EVAL#2026-11-26"]


def test_6290_evening_prompt_is_independent_of_the_evening_nudge_email_item(trial_on):
    """Restoring the Telegram prompt is its own line; the email's item 5 being ON must not hold it, nor OFF restore it."""
    out, t, sent = _evening(False, trial_on, item_5=True)
    assert len(sent) == 1 and out["reason"] == "sent"
    out, t, sent = _evening(True, trial_on, item_5=False)
    assert sent == []


def _morning(trial_on_flag, trial_on, weekday_day=26):
    from coach import morning_checkin_ledger as mcl
    from common.pacific_time import PACIFIC

    t, calls = _Ledger(), []
    if trial_on_flag:
        trial_on(ot.TELEGRAM_MORNING_CHECKIN_HELD)
    res = mcl.run_stamped(lambda: calls.append(1) or {"ok": True, "bubbles": 1}, t, datetime(2026, 11, weekday_day, 9, 15, tzinfo=PACIFIC))
    return res, t, calls


def test_6290_morning_checkin_held_runs_nothing_and_stamps_held(trial_on):
    res, t, calls = _morning(True, trial_on)  # Thu 2026-11-26
    assert calls == [] and res["sent"] is False and not res.get("bubbles")
    assert [(p["sk"], p["reason"]) for p in t.puts] == [("EVAL#2026-11-26", "held_by_owner_ruling")]


def test_6290_morning_checkin_restored_runs_and_stamps_sent(trial_on):
    res, t, calls = _morning(False, trial_on)
    assert calls == [1] and [(p["sk"], p["reason"]) for p in t.puts] == [("EVAL#2026-11-26", "sent")]


def test_6290_morning_hold_stamps_nothing_on_a_weekend(trial_on):
    from coach import morning_checkin_ledger as mcl
    from common.pacific_time import PACIFIC

    t, calls = _Ledger(), []
    trial_on(ot.TELEGRAM_MORNING_CHECKIN_HELD)
    mcl.run_stamped(lambda: calls.append(1) or {"ok": True, "reason": "weekend"}, t, datetime(2026, 11, 28, 9, 15, tzinfo=PACIFIC))  # Sat
    assert t.puts == []  # the rule is Mon-Fri: a weekend is never stamped, held or not


def test_6290_the_dead_man_reads_the_hold_as_a_status_not_a_fault_or_a_send():
    from coach import morning_checkin_ledger as mcl
    from operational import nudge_ledger_qa as q

    assert q.HELD_BY_RULING == mcl.HELD_BY_RULING and mcl.HELD_BY_RULING in mcl.SANCTIONED_SKIPS

    class C:
        def __init__(self, *a):
            self.state, self.msg = None, ""

        def ok(self, m=""):
            self.state, self.msg = "ok", m

        def fail(self, m=""):
            self.state, self.msg = "fail", m

        def warn(self, m="", chronic=False):
            self.state, self.msg = "warn", m

    days = ["2026-11-%02d" % d for d in (19, 20, 23, 24, 25)]
    rows = [{"sk": f"EVAL#{d}", "reason": mcl.HELD_BY_RULING} for d in days]

    class Tab:
        def query(self, **kw):
            return {"Items": rows}

    out = q.check_morning_checkin_liveness(
        Tab(), C, "t", lambda: datetime(2026, 11, 26, 18, 30, tzinfo=timezone.utc), armed_on="2026-10-01"
    )[0]
    assert out.state == "ok" and "HELD by owner ruling" in out.msg and "sent" not in out.msg.replace("not sent", "")


def test_6290_the_evening_dead_man_stays_green_on_a_held_day_and_reds_a_missing_one():
    from operational import nudge_ledger_qa as q

    class C:
        def __init__(self, *a):
            self.state, self.msg = None, ""

        def ok(self, m=""):
            self.state, self.msg = "ok", m

        def fail(self, m=""):
            self.state, self.msg = "fail", m

    held = [{"sk": "EVAL#2026-11-25", "reason": "held_by_owner_ruling_not_sent"}]

    class Tab:
        def __init__(self, items):
            self.items = items

        def query(self, **kw):
            return {"Items": self.items}

    now = lambda: datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)  # noqa: E731
    assert q.check_evening_checkin_liveness(Tab(held), C, "t", now, lookback_days=1, armed_on="2026-10-01")[0].state == "ok"
    assert q.check_evening_checkin_liveness(Tab([]), C, "t", now, lookback_days=1, armed_on="2026-10-01")[0].state == "fail"
