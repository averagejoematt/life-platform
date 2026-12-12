"""tests/test_reader_truth_dates_6242.py — the reader-truth judge is TOLD the week position and the UTC clock (#6242).

THE SPECIMENS. Visual QA (standalone) went red on reader-truth HIGH findings that reproduced on
the #3102 confirm pass:

  run 48866857405 (2026-12-11 20:15Z), Day 97 of the cycle that began 2026-09-06:
    /story/          "'13 full weeks and 6 days of week 14 so far' ... is impossible"
    /story/so-far/   "'Week 14 · 6 to 12 December' ... only 5 days of Week 14 can have elapsed"
  run 48925521322 (manual, 2026-12-12 03:30Z = 19:30 PST on 12-11):
    /method/pipeline/ "'2026-12-12 UTC' ... is a future date from today's Pacific perspective"
    /method/wrong/    a real labeling defect (the card's bare date is the GRADING day) —
                      fixed at the producer + renderer, tests in test_wrong_obituary_dates_6242.py

The prompt already stated "Week 14 = 2026-12-06..2026-12-12"; the judge re-derived the week from
the ISO calendar, called Day 97 a Thursday (it was a Friday) and counted the in-progress week
wrong. The fix gives it the facts it computed wrongly (weekdays, the experiment week's Sunday
start, today's position in the week, the run's UTC date) and backs the UTC half with a structural
ruling, because a bare UTC day key has no time for #5402's instant ruling to read.

Hermetic: no model call, no AWS, every clock pinned (#4848). The phase anchors are passed
explicitly — they claim no agreement with the live EXPERIMENT_START_DATE.
"""

import json
import os
import sys
import types
from datetime import date, datetime, timedelta, timezone
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_TESTS_DIR, "..", "lambdas"))
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from operational import (
    reader_truth_qa as rt,  # noqa: E402
    reader_truth_rulings as R,  # noqa: E402
)
from operational.reader_truth_evidence import utc_labeled_dates  # noqa: E402

START = "2026-09-06"  # the specimen cycle's Day 1 (a Sunday) — a fixture input, not the live constant
TODAY = "2026-12-11"  # Day 97, a Friday
RUN_UTC_EVENING = datetime(2026, 12, 12, 4, 4, tzinfo=timezone.utc)  # 20:04 PST on 12-11 (the specimen run)
RUN_UTC_MIDDAY = datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)  # 12:00 PST on 12-11 (UTC still 12-11)

# Synthetic copy of the /method/pipeline/ note (run 48925521322) — dates and frame words only.
PIPELINE_NOTE = (
    "The Apple Health source lists 'LAST UPDATE' as '2026-12-12 UTC 4h', which is tomorrow (UTC 2026-12-12 at some "
    "hour, whose Pacific date would be 2026-12-11 or 2026-12-12 depending on time). However, the phrasing '2026-12-12 "
    "UTC' unambiguously denotes the UTC calendar date 2026-12-12, which is a future date from today's Pacific "
    "perspective (2026-12-11). A source cannot have last-updated on a future UTC date."
)


def _phase(today=TODAY, start=START, utc_now=RUN_UTC_EVENING, cycle=17):
    s, t = date.fromisoformat(start), date.fromisoformat(today)
    return {
        "today": today,
        "start_date": start,
        "day_n": (t - s).days + 1,
        "pre_start": t < s,
        "days_until_start": 0,
        "cycle": cycle,
        "utc_today": rt.utc_run_date(today, utc_now),
    }


def _f(note, page="/method/pipeline/", category="temporal_contradiction", severity="high"):
    return {"page": page, "category": category, "severity": severity, "note": note}


# ── 1. the facts the judge computed wrongly are stated ─────────────────────────


def test_the_specimen_day_states_weekdays_week_start_and_position():
    line = rt._phase_line(_phase())
    assert "Today (2026-12-11, a Friday) is Day 97" in line
    assert "(Day 1 = 2026-09-06, a Sunday)" in line
    assert "every experiment week runs Sunday to Saturday, NOT Monday to Sunday" in line
    assert "Week 14 = 2026-12-06..2026-12-12)" in line
    assert "Week 14 holds Days 92–98, and today is day 6 of its 7, counting today" in line
    assert "Day 97 = 13 full week(s) + 6 day(s)" in line


def test_the_week_position_agrees_with_the_day_number_for_every_day_of_a_long_cycle():
    """Can-fail control: the stated 'full weeks + days' must rebuild the day number, and the
    stated weekday must be the stdlib's — an off-by-one in either arithmetic reds this."""
    start = date(2026, 12, 20)  # a Sunday start that crosses the year boundary
    for n in range(1, 120):
        today = start + timedelta(days=n - 1)
        line = rt._phase_line(_phase(today=today.isoformat(), start=start.isoformat(), utc_now=None))
        week = (n - 1) // 7 + 1
        k = n - (week - 1) * 7
        assert f"is day {k} of its 7" in line, (n, line)
        assert f"Day {n} = {week - 1} full week(s) + {k} day(s)" in line
        assert 7 * (week - 1) + k == n
        assert f"Week {week} holds Days {7 * (week - 1) + 1}–{7 * week}" in line
        assert f"({today.isoformat()}, a {today.strftime('%A')})" in line


def test_the_week_start_follows_day_one_not_a_fixed_monday():
    line = rt._phase_line(_phase(today="2026-10-01", start="2026-09-16"))  # a Wednesday genesis
    assert "every experiment week runs Wednesday to Tuesday" in line


# ── 2. the run's UTC date: bounded, pinned, stated ─────────────────────────────


def test_utc_run_date_is_clamped_to_the_pacific_day():
    cases = [
        (RUN_UTC_EVENING, "2026-12-12"),  # PST evening: UTC is a day ahead
        (RUN_UTC_MIDDAY, "2026-12-11"),  # PST midday: same day
        (datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc), "2026-12-12"),  # a later re-judge never stretches past T+1
        (datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc), "2026-12-11"),  # a pinned future today never goes below T
    ]
    got = [(utc_now, rt.utc_run_date(TODAY, utc_now)) for utc_now, _ in cases]
    assert [g for _, g in got] == [e for _, e in cases], got


def test_phase_context_carries_the_pinned_utc_date(monkeypatch):
    monkeypatch.setattr("common.constants.EXPERIMENT_START_DATE", START)
    p = rt.phase_context(TODAY, cycle=17, utc_now=RUN_UTC_EVENING)
    assert p["utc_today"] == "2026-12-12" and p["day_n"] == 97


def test_the_utc_clock_reaches_the_prompt_and_is_omitted_without_one():
    prompt = rt.build_prompt([{"name": "Pipeline", "path": "/method/pipeline/", "prose": "x"}], _phase())
    assert "This review runs while the UTC calendar date is 2026-12-12" in prompt
    assert "a calendar date labeled UTC on or before 2026-12-12 is NOT in the future" in prompt
    hand_built = {k: v for k, v in _phase().items() if k != "utc_today"}
    assert "This review runs while" not in rt._phase_line(hand_built)
    pre = dict(_phase(), pre_start=True, days_until_start=3)
    assert "UTC calendar date is 2026-12-12" in rt._phase_line(pre)


# ── 3. the structural ruling: a bare UTC day key that IS the run's UTC date ────


def test_the_parser_reads_every_utc_label_form_and_no_instant():
    assert utc_labeled_dates("'2026-12-12 UTC 4h' and 2026-12-10 (UTC) and UTC 2026-12-09") == ["2026-12-12", "2026-12-10", "2026-12-09"]
    assert utc_labeled_dates("generated 2026-12-12T04:00Z, today 2026-12-11") == []


def test_the_specimen_is_dropped_when_the_run_clock_is_already_on_that_utc_day():
    assert R.is_utc_date_read_as_future(_f(PIPELINE_NOTE), TODAY, "2026-12-12") is True


def test_the_same_note_gates_when_the_utc_day_has_not_arrived():
    """Negative control: on a PST-midday run UTC is still 12-11, so '2026-12-12 UTC' IS tomorrow."""
    assert R.is_utc_date_read_as_future(_f(PIPELINE_NOTE), TODAY, rt.utc_run_date(TODAY, RUN_UTC_MIDDAY)) is False


REAL_CONTRADICTIONS = (
    # a UTC day after the run's own UTC date — genuinely future
    "The row reads 'LAST UPDATE 2026-12-13 UTC', after today 2026-12-11; no source can deliver on a future day.",
    # a future date the page never labeled UTC
    "The row reads 'last update 2026-12-12', which is after today 2026-12-11.",
    # a staleness claim that also cites an older date
    "'2026-12-12 UTC' is shown, but the summary says data through 2026-12-02, nine days stale on 2026-12-11.",
    # a full instant is #5402's evidence, never this ruling's
    "'2026-12-12 UTC' and generated_at 2026-12-12T09:00:00Z are after today 2026-12-11.",
)


def test_real_contradictions_survive():
    dropped = [n for n in REAL_CONTRADICTIONS if R.is_utc_date_read_as_future(_f(n), TODAY, "2026-12-12")]
    assert dropped == [], dropped


def test_fail_closed_without_a_clock_or_in_another_category():
    assert R.is_utc_date_read_as_future(_f(PIPELINE_NOTE), TODAY, None) is False
    assert R.is_utc_date_read_as_future(_f(PIPELINE_NOTE), None, "2026-12-12") is False
    assert R.is_utc_date_read_as_future(_f(PIPELINE_NOTE, category="duplicated_narrative"), TODAY, "2026-12-12") is False


# ── 4. through the real assess_prose loop, canned judge, pinned clock ──────────


def _assess(monkeypatch, findings, utc_now):
    monkeypatch.setattr("common.constants.EXPERIMENT_START_DATE", START)
    monkeypatch.setattr(rt, "_current_cycle", lambda: 17)
    real = rt.utc_run_date
    monkeypatch.setattr(rt, "utc_run_date", lambda today_iso, _now=None: real(today_iso, utc_now))
    reply = {"findings": findings, "severity": "high"}

    def fake_invoke(body, model_name=None):
        return {"content": [{"type": "text", "text": json.dumps(reply)}]}

    pages = sorted({f["page"] for f in findings}) or ["/method/pipeline/"]
    out, _errors = rt.assess_prose([{"name": p, "path": p, "prose": "x"} for p in pages], fake_invoke, today_iso=TODAY)
    return out


def test_the_specimen_is_dropped_by_the_real_pipeline_and_printed(monkeypatch, capsys):
    assert _assess(monkeypatch, [_f(PIPELINE_NOTE)], RUN_UTC_EVENING) == []
    assert "the run's own UTC date 2026-12-12 (#6242)" in capsys.readouterr().out


def test_mutation_control_without_the_ruling_the_specimen_reaches_the_gate(monkeypatch):
    monkeypatch.setattr(rt, "is_utc_date_read_as_future", lambda f, today=None, utc_today=None: False)
    out = _assess(monkeypatch, [_f(PIPELINE_NOTE)], RUN_UTC_EVENING)
    assert len(out) == 1 and out[0]["severity"] == "high"


def test_a_seeded_week_contradiction_still_reaches_the_gate_at_high(monkeypatch):
    """The week facts add NO exemption: a page claiming a day past today still gates."""
    note = "The header reads 'DAY 104 · WEEK 15' but today is Day 97 of Week 14; Day 104 has not happened yet."
    out = _assess(monkeypatch, [_f(note, page="/story/")], RUN_UTC_EVENING)
    assert [(f["page"], f["severity"]) for f in out] == [("/story/", "high")]


# ── 5. the CI gate end-to-end: qa/visual_ai_qa.assess_reader_truth ────────────


def _gate(monkeypatch, tmp_path, page, prose, note, utc_now):
    """assess_reader_truth with the REAL rubric + rulings; only Bedrock, budget and the
    debt ledger are stubbed. The judge answers the same finding on both passes, so a
    finding the rulings keep reproduces on the #3102 confirm pass and FAILs the page."""
    import truth_baseline_audit as tba
    import visual_ai_qa
    from ai import budget_guard

    monkeypatch.setattr("common.constants.EXPERIMENT_START_DATE", START)
    monkeypatch.setattr(rt, "_current_cycle", lambda: 17)
    real = rt.utc_run_date
    monkeypatch.setattr(rt, "utc_run_date", lambda today_iso, _now=None: real(today_iso, utc_now))
    shot = tmp_path / "page.txt"
    shot.write_text(prose)
    reply = {"findings": [_f(note, page=page)], "severity": "high"}

    def fake_invoke(body, **_kw):
        return {"content": [{"type": "text", "text": json.dumps(reply)}]}

    results = [{"page": page, "path": page, "status": "PASS", "screenshots": [{"kind": "prose", "path": str(shot), "today_pt": TODAY}]}]
    with (
        mock.patch.object(visual_ai_qa, "_import_bedrock", return_value=types.SimpleNamespace(invoke=fake_invoke)),
        mock.patch.object(budget_guard, "allow", lambda *a, **k: True),
        mock.patch.object(tba, "load_baseline", return_value={"_meta": {}, "pages": {}}),
    ):
        status = visual_ai_qa.assess_reader_truth(results, today_iso=TODAY)
    assert status["status"] == "ok", status
    return results[0]


def test_gate_passes_the_specimen_on_the_evening_run(monkeypatch, tmp_path):
    row = _gate(monkeypatch, tmp_path, "/method/pipeline/", "Apple Health 2026-12-12 UTC 4h", PIPELINE_NOTE, RUN_UTC_EVENING)
    assert row["status"] == "PASS", row.get("issues")


def test_gate_fails_a_seeded_real_contradiction(monkeypatch, tmp_path):
    """The negative control the issue asked for: a genuinely future UTC day key FAILs the page."""
    note = "The row reads 'LAST UPDATE 2026-12-13 UTC', after today 2026-12-11; no source can deliver on a future day."
    row = _gate(monkeypatch, tmp_path, "/method/pipeline/", "Apple Health 2026-12-13 UTC 4h", note, RUN_UTC_EVENING)
    assert row["status"] == "FAIL"
    assert any("2026-12-13 UTC" in i for i in row["issues"])


def test_gate_fails_the_specimen_shape_before_the_utc_day_arrives(monkeypatch, tmp_path):
    row = _gate(monkeypatch, tmp_path, "/method/pipeline/", "Apple Health 2026-12-12 UTC 4h", PIPELINE_NOTE, RUN_UTC_MIDDAY)
    assert row["status"] == "FAIL"
