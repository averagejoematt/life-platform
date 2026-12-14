"""tests/test_monthly_fold_6395.py — the Monthly Coach's Letter folded into the first-Sunday weekly, BUILT DARK (#6395).

What is held here:

  * the fold ships dark and fails dark: ``outbound_trial.DARK`` is committed False, and only an exact ``True`` is live;
  * OFF, nothing changes: the Sunday mail is returned as the same object with no clock read and no table read, and
    the monthly letter's handler takes its usual path;
  * ON, one line drives both sides: the first Sunday's mail carries the month and the letter holds its send (one
    ``[outbound-trial]`` line, before any read or model call); on any other Sunday the mail is unchanged;
  * the month block's windows are the letter's own windows (a contract with ``monthly_digest_lambda``), and the two
    schedules fire on the same Sunday at the same hour (a contract with ``config/schedules.json``);
  * the block's rules are the Sunday email's rules over 30 days (absence never a zero, food over complete days with a
    majority of the window), it fits the three-minute first-Sunday page, and a failed read says so.

Every value is synthetic. Every day is fixed and passed in or pinned; nothing here reads the live clock (#4848).
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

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
for _p in (ROOT / "lambdas", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from common import outbound_trial as ot  # noqa: E402
from emails import monthly_fold as mf, sunday_what_changed as swc, weekly_what_changed_send as wws  # noqa: E402
from health import nutrition_logging  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")
COMMITTED_DARK = dict(ot.DARK)  # captured at import, before any fixture touches it

FIRST_SUNDAY = date(2026, 12, 6)  # day 6: the month's first Sunday
SECOND_SUNDAY = date(2026, 12, 13)
EMAIL = {
    "subject": "Week 13: your weekly assessment",
    "text": "Week 13 · Nov 29 – Dec 5\nA synthetic line.\n",
    "html": '<!DOCTYPE html><html><body><div style="max-width:640px;">A synthetic line.</div></body></html>',
}


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setitem(ot.DARK, ot.MONTHLY_INTO_FIRST_SUNDAY, True)


def _pin_pacific(monkeypatch, day: date):
    import common.pacific_time as pt

    monkeypatch.setattr(pt, "pacific_now", lambda: datetime(day.year, day.month, day.day, 9, 0, tzinfo=PT))


def _arm(**over):
    """A synthetic 30-day window in the weekly block's shape."""
    base = {
        "withings": {"weight_avg": 200.0},
        "whoop": {"recovery_avg": 60.0, "hrv_avg": 50.0, "rhr_avg": 55.0},
        "sleep": {"duration_avg_hrs": 7.0},
        "mf_workouts": {"workout_count": 12},
        "apple": {"steps_avg": 8000.0},
        "macrofactor": {"calories_avg": 2000.0, "protein_avg_g": 150.0, "complete_days": 20, "averages_withheld": False},
        "habitify": {"mvp_avg_pct": 70.0},
    }
    base.update(over)
    return base


W = mf.windows(FIRST_SUNDAY)


def _read(this=None, prior=None):
    return lambda table, user_id, sunday: (this or _arm(), prior or _arm(), mf.windows(sunday))


# ── the switch ──────────────────────────────────────────────────────────────────────────────────


def test_the_fold_ships_dark_and_only_an_exact_true_is_live(monkeypatch):
    """Committed False; a dropped line, 1, "true" or "live" reads dark. Mutation: `return bool(DARK.get(item))`."""
    assert COMMITTED_DARK[ot.MONTHLY_INTO_FIRST_SUNDAY] is False and not any(v is True for v in COMMITTED_DARK.values())
    assert set(ot.DARK_ITEMS) == set(ot.DARK) == set(ot.DARK_DESCRIPTIONS)
    assert not set(ot.DARK_ITEMS) & set(ot.ITEMS), "a dark item in TRIAL would inherit the reverse fail-safe"
    assert ot.is_live(ot.MONTHLY_INTO_FIRST_SUNDAY) is False
    for bad in ("<missing>", None, 1, "true", "True", "live", 1.0, [True]):
        if bad == "<missing>":
            monkeypatch.delitem(ot.DARK, ot.MONTHLY_INTO_FIRST_SUNDAY)
        else:
            monkeypatch.setitem(ot.DARK, ot.MONTHLY_INTO_FIRST_SUNDAY, bad)
        assert ot.is_live(ot.MONTHLY_INTO_FIRST_SUNDAY) is False, bad
    monkeypatch.setitem(ot.DARK, ot.MONTHLY_INTO_FIRST_SUNDAY, True)
    assert ot.is_live(ot.MONTHLY_INTO_FIRST_SUNDAY) is True
    with pytest.raises(KeyError):
        ot.is_live("monthly_into_first_sundy")
    with pytest.raises(KeyError):
        ot.is_live(ot.SUNDAY_WHAT_CHANGED)  # a TRIAL item is not a dark item


# ── OFF: nothing changes ────────────────────────────────────────────────────────────────────────


def test_off_the_sunday_mail_is_returned_untouched_without_a_clock_or_a_read(monkeypatch):
    import common.pacific_time as pt

    monkeypatch.setattr(pt, "pacific_now", lambda: pytest.fail("the dark fold read the clock"))
    monkeypatch.setattr(mf, "fold", lambda *a, **k: pytest.fail("the dark fold ran"))
    assert wws.with_month(EMAIL, table=object(), user_id="matthew", log=print) is EMAIL


def test_off_the_monthly_letter_takes_its_usual_path(monkeypatch):
    from emails import monthly_digest_lambda as m

    monkeypatch.setattr(m, "_already_sent_this_month", lambda today: True)
    assert m.lambda_handler({}, None) == {"statusCode": 200, "body": "skipped — already sent this month"}


# ── ON: one line drives both sides ──────────────────────────────────────────────────────────────


def test_on_the_letter_is_held_before_any_read_with_one_parseable_line(monkeypatch, live):
    from emails import monthly_digest_lambda as m

    lines = []
    monkeypatch.setattr(m.logger, "info", lambda msg, *a, **k: lines.append(str(msg)))
    monkeypatch.setattr(m, "_already_sent_this_month", lambda today: pytest.fail("a held letter read its send log"))
    monkeypatch.setattr(m, "gather_all", lambda: pytest.fail("a held letter read its data"))
    monkeypatch.setattr(m, "call_haiku_monthly", lambda *a: pytest.fail("a held letter called a model"))
    resp = m.lambda_handler({}, None)
    body = json.loads(resp["body"])
    assert resp["statusCode"] == 200 and body["suppressed"] is True
    assert body["item"] == ot.MONTHLY_INTO_FIRST_SUNDAY and body["function"] == "monthly-digest" and body["issue"] == "#6395"
    tagged = [ln for ln in lines if ln.startswith(ot.LOG_TAG)]
    assert len(tagged) == 1 and json.loads(tagged[0][len(ot.LOG_TAG) :])["event"] == "suppressed"


def test_on_the_first_sunday_mail_carries_the_month_and_any_other_sunday_is_unchanged(monkeypatch, live):
    monkeypatch.setattr(mf, "gather", _read(prior=_arm(withings={"weight_avg": 204.0})))
    logs: list = []
    _pin_pacific(monkeypatch, FIRST_SUNDAY)
    out = wws.with_month(EMAIL, table=object(), user_id="matthew", log=logs.append)
    assert out["subject"] == EMAIL["subject"] + mf.SUBJECT_TAIL
    assert out["text"].startswith(EMAIL["text"].rstrip("\n")) and "THE MONTH: Nov 6 – Dec 5, against Oct 7 – Nov 5" in out["text"]
    assert "Weight (mean): 204.0 lb → 200.0 lb (−4.0 lb)" in out["text"]
    assert out["html"].endswith("</div></body></html>") and out["html"].index("THE MONTH") < out["html"].rindex("</div>")
    assert EMAIL["subject"] == "Week 13: your weekly assessment", "the input mail was changed in place"
    assert len(logs) == 1 and logs[0].startswith(mf.LOG_TAG) and "over_budget=False" in logs[0]

    _pin_pacific(monkeypatch, SECOND_SUNDAY)
    assert wws.with_month(EMAIL, table=object(), user_id="matthew", log=logs.append) is EMAIL


def test_a_monday_redrive_folds_into_the_first_sundays_page():
    assert mf.sunday_of(date(2026, 12, 7)) == FIRST_SUNDAY and mf.is_first_sunday(date(2026, 12, 7))
    assert mf.sunday_of(FIRST_SUNDAY) == FIRST_SUNDAY
    assert not mf.is_first_sunday(date(2026, 12, 14)) and not mf.is_first_sunday(date(2026, 11, 8))
    assert mf.is_first_sunday(date(2026, 11, 1)) and mf.is_first_sunday(date(2027, 2, 7))


def test_a_failed_read_puts_one_line_on_the_page_never_nothing(monkeypatch, live):
    def boom(*a, **k):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(mf, "gather", boom)
    _pin_pacific(monkeypatch, FIRST_SUNDAY)
    out = wws.with_month(EMAIL, table=object(), user_id="matthew", log=lambda s: None)
    assert "The month could not be read this time (RuntimeError)" in out["text"] and "not sent on its own" in out["text"]


def test_the_whole_sunday_send_carries_the_month_only_while_live(monkeypatch):
    """The wiring in `send`, end to end on the earlier Sunday format: OFF the subject is today's; ON it says the month."""
    sent = []
    monkeypatch.setattr(wws, "switch_live", lambda **k: False)
    monkeypatch.setattr(wws, "guarded_send_email", lambda ses, dry, **kw: sent.append(kw))
    monkeypatch.setattr(wws.advice_status, "read", lambda *a, **k: {"readable": True, "decisions_this_week": 0, "decisions_last_week": 0})
    monkeypatch.setattr(mf, "gather", _read())
    _pin_pacific(monkeypatch, FIRST_SUNDAY)
    dates = {"this_start": "2026-11-29", "this_end": "2026-12-05", "prior_start": "2026-11-22", "prior_end": "2026-11-28"}
    kw = dict(
        table=object(), ses=None, sender="s", recipient="r", user_id="matthew", record=lambda *a: None, ledger_name="x", log=lambda s: None
    )
    wws.send(True, "week:2026-W49", gather=lambda: ({"this": _arm(), "prior": _arm(), "dates": dates}, {}), **kw)
    monkeypatch.setitem(ot.DARK, ot.MONTHLY_INTO_FIRST_SUNDAY, True)
    wws.send(True, "week:2026-W49", gather=lambda: ({"this": _arm(), "prior": _arm(), "dates": dates}, {}), **kw)
    off, on = (m["Content"]["Simple"] for m in sent)
    assert not off["Subject"]["Data"].endswith(mf.SUBJECT_TAIL) and "THE MONTH" not in off["Body"]["Text"]["Data"]
    assert on["Subject"]["Data"] == off["Subject"]["Data"] + mf.SUBJECT_TAIL and "THE MONTH" in on["Body"]["Text"]["Data"]
    assert on["Body"]["Text"]["Data"].startswith(off["Body"]["Text"]["Data"].rstrip("\n"))


# ── the contracts: the letter's windows and the two schedules ───────────────────────────────────


def test_the_month_windows_are_the_letters_own_windows(monkeypatch):
    from emails import monthly_digest_lambda as m
    from pacific_clock import freeze_pacific

    for sunday in (FIRST_SUNDAY, date(2026, 3, 1), date(2027, 1, 3)):
        freeze_pacific(monkeypatch, m, datetime(sunday.year, sunday.month, sunday.day, 9, 0, tzinfo=PT))
        letter = m.get_date_windows()
        assert mf.windows(sunday) == {k: letter[k] for k in ("cur_start", "cur_end", "prior_start", "prior_end")}, sunday


# premerge-gate: 6395: reads config/schedules.json — the month fold assumes the letter fires on the first Sunday at the weekly's hour, so a schedule edit that breaks that must red before merge.
def test_the_letter_and_the_weekly_fire_on_the_same_first_sunday_at_the_same_hour():
    sched = json.loads((ROOT / "config" / "schedules.json").read_text(encoding="utf-8"))

    def fields(name):
        rows = [v for v in _walk(sched) if isinstance(v, dict) and v.get("function") == name and "expression" in v]
        assert len(rows) == 1, f"{name}: {len(rows)} schedule rows"
        m = re.fullmatch(r"cron\((\S+) (\S+) \? \* (\S+) \*\)", rows[0]["expression"])
        assert m, rows[0]["expression"]
        return m.groups()

    w_min, w_hour, w_dow = fields("weekly-digest")
    m_min, m_hour, m_dow = fields("monthly-digest")
    assert (w_dow, m_dow) == ("SUN", "1#1") and (w_min, w_hour) == (m_min, m_hour)
    assert mf.FIRST_SUNDAY_LAST_DAY == 7  # `1#1`: the first Sunday falls on day 1-7


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


# ── the block ───────────────────────────────────────────────────────────────────────────────────


def test_the_month_block_keeps_the_sunday_rules_over_thirty_days():
    this = _arm(
        mf_workouts={"workout_count": 14},  # +2 sessions: under the month's 4
        apple=None,  # no reading: named, never a zero
        macrofactor={"calories_avg": None, "protein_avg_g": None, "complete_days": 9, "averages_withheld": True, "min_complete_days": 16},
    )
    prior = _arm(mf_workouts={"workout_count": 7}, whoop={"recovery_avg": 50.0, "hrv_avg": 50.0, "rhr_avg": 55.0})
    b = mf.block(this, prior, W)
    changed, steady, unknown = (b["sections"][k] for k in ("Changed", "Held steady", "Not known"))
    assert "Recovery (mean): 50% → 60% (+10%)" in changed
    assert "Lifting sessions: 7 → 14 (+7)" in changed
    assert any(ln.startswith("Weight (mean): 200.0 lb → 200.0 lb") for ln in steady)
    assert "Steps (daily mean): no Apple Health reading these 30 days (the 30 days before 8,000)" in unknown
    food = [ln for ln in unknown if ln.startswith("Food logged")]
    assert food and "not stated these 30 days (9 complete days of food data, under the 16 a 30-day mean needs)" in food[0]
    assert not any(re.search(r"\b0(\.0)?( |%|$)", ln) for ln in unknown), "an absence printed as a zero"
    assert mf.ON_REQUEST in b["text"] and mf.INTRO in b["text"]
    # a 2-session move is "held steady" over a month (threshold 4) while the weekly threshold stays 1
    b2 = mf.block(_arm(mf_workouts={"workout_count": 14}), _arm(mf_workouts={"workout_count": 12}), W)
    assert any(ln.startswith("Lifting sessions: 12 → 14") for ln in b2["sections"]["Held steady"])
    week = swc.compare(_arm(mf_workouts={"workout_count": 14}), _arm(mf_workouts={"workout_count": 12}))
    assert any(ln.startswith("Lifting sessions: 12 → 14") for ln in week["changed"])


def test_the_month_block_fits_the_three_minute_first_sunday_page():
    """The longest block the rules can print stays under MONTH_WORD_CAP, so the page holds ~3 minutes by construction."""
    big = {"calories_avg": 22222.0, "protein_avg_g": 2222.0, "complete_days": 30, "averages_withheld": False}
    held = {"calories_avg": None, "protein_avg_g": None, "complete_days": 15, "averages_withheld": True, "min_complete_days": 16}
    none_arm = {k: None for k in _arm()}
    huge = _arm(
        withings={"weight_avg": 1234.5},
        whoop={"recovery_avg": 100.0, "hrv_avg": 1234.5, "rhr_avg": 123.0},
        sleep={"duration_avg_hrs": 12.5},
        mf_workouts={"workout_count": 99},
        apple={"steps_avg": 123456.0},
        macrofactor=big,
        habitify={"mvp_avg_pct": 100.0},
    )
    worst = max(
        mf.block(a, b, W)["words"]
        for a, b in (
            (none_arm, huge),
            (_arm(macrofactor=held), huge),
            (huge, _arm(macrofactor=held)),
            (huge, none_arm),
            (huge, _arm()),
            (_arm(macrofactor={**big, "complete_days": None}), huge),
        )
    )
    assert worst <= mf.MONTH_WORD_CAP, f"{worst} words > {mf.MONTH_WORD_CAP}"
    assert mf.failed_block("RuntimeError")["words"] < 60
    assert mf.MONTH_WORD_CAP + mf.WEEKLY_PAGE_WORDS == mf.WORD_BUDGET  # the page's three minutes, one definition


def test_gather_reads_each_source_once_and_splits_the_two_windows():
    calls = []

    def q(src, s, e):
        calls.append((src, s, e))
        if src == "withings":
            return {W["cur_start"]: {"weight_lbs": 200.0}, W["prior_end"]: {"weight_lbs": 210.0}}
        return {}

    def ql(src, s, e):
        calls.append((src, s, e))
        return [{"date": W["cur_end"], "exercises": []}, {"date": W["prior_start"], "exercises": []}, {"date": "2026-12-06"}]

    this, prior, w = mf.gather(object(), "matthew", FIRST_SUNDAY, query_range=q, query_range_list=ql, profile={})
    assert w == W
    read = [c[0] for c in calls]
    assert len(read) == len(set(read)) == 6 and "hevy" in read and "withings" in read  # one read per source
    assert all((s, e) == (W["prior_start"], W["cur_end"]) for _src, s, e in calls)
    assert this["mf_workouts"]["workout_count"] == 1 and prior["mf_workouts"]["workout_count"] == 1
    assert this["withings"] and prior["withings"] and this["withings"] != prior["withings"]


def test_the_food_minimum_is_a_majority_of_thirty_days_and_the_week_is_unchanged():
    from emails import weekly_digest_extractors as X

    assert nutrition_logging.min_complete_days(mf.WINDOW_DAYS) == 16
    week_min = nutrition_logging.MIN_COMPLETE_DAYS_OF_7
    assert nutrition_logging.min_complete_days(7) == week_min
    row = {"date": "2026-11-20", "total_calories_kcal": 2000, "total_protein_g": 150, "ingested_at": "2026-11-22T12:00:00Z"}
    assert X.ex_macrofactor({"2026-11-20": row}, {})["min_complete_days"] == week_min
    assert X.ex_macrofactor({"2026-11-20": row}, {}, window_days=30)["min_complete_days"] == 16
