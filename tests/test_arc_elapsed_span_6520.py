"""#6520 (2026-12-13 hold) — the experiment arc's elapsed span is a computed input, never the model's arithmetic.

The owner-approved `arc_only` run of 2026-12-13T17:09Z was held on one finding: "the number 92 appears in the
narrative but nowhere in the data provided". 92 is not a health value. It is the experiment's day count at the last
day of the newest week the arc was given: genesis 2026-09-06 is Day 1, the newest note's week (2026-W49) ends
2026-12-06, and that Sunday is Day 92 (`common.constants.day_n`). The prompt carried the genesis date, each week's
BEHAVIORAL PRESENCE dates and "Today is Day 99", so the model did the date arithmetic itself, and the allow-list gate
refused the result because no input carried it.

The fix supplies that span, computed in code, in the prompt the gate reads its allow-list from
(`integrator_prompts.arc_span_line`). The gate is unchanged: the same arc without the span line still holds, and any
span the code did not compute still holds.

The fixture mirrors the live run's shape: the analyzer's real generator and real gate, run on Day 99, over notes
for Weeks 1-14 of the cycle with Weeks 4, 11 and 12 absent. Every date is derived from the live
`EXPERIMENT_START_DATE`, so a re-anchor moves the fixture with it. Note prose is synthetic and carries no figures.
"""

import json
from datetime import date, datetime, time, timedelta, timezone

import pytest
import test_ai_expert_analyzer_behavior as base  # the analyzer's own DynamoDB double + FakeModel
from common import retry_utils
from common.constants import day_n
from intelligence import integrator_prompts as ip
from pacific_clock import freeze_pacific
from test_arc_field_note_count_6520 import DdbTable

az, FakeModel = base.az, base.FakeModel
FN_PK = az.USER_PREFIX + "field_notes"
ARC_SK = (az.CACHE_PK, "EXPERT#experiment_arc")

GENESIS = date.fromisoformat(az.EXPERIMENT_START)
RUN_DAY = 99  # the live run's day: 2026-12-13 on a 2026-09-06 genesis
NOW = datetime.combine(GENESIS + timedelta(days=RUN_DAY - 1), time(17, 9), tzinfo=timezone.utc)
TODAY = NOW.date()
_MONDAY_1 = GENESIS - timedelta(days=GENESIS.weekday())  # Monday of the ISO week holding genesis = "Week 1"
N_WEEKS, ABSENT = 14, {4, 11, 12}
NEWEST_SUNDAY = _MONDAY_1 + timedelta(days=7 * (N_WEEKS - 1) + 6)
SPAN = (NEWEST_SUNDAY - GENESIS).days + 1  # 92 on the live genesis; derived independently of the code under test


def _frozen_at(instant):
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant if tz else instant.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return instant.replace(tzinfo=None)

    return _Frozen


def _freeze(monkeypatch, instant):
    frozen = _frozen_at(instant)
    monkeypatch.setattr(az, "datetime", frozen)
    freeze_pacific(monkeypatch, az, frozen)


def _week_key(i):
    y, w, _ = (_MONDAY_1 + timedelta(days=7 * i)).isocalendar()
    return f"{y}-W{w:02d}"


@pytest.fixture
def live_shape(monkeypatch):
    _freeze(monkeypatch, NOW)
    az._CANON_FACTS_CACHE.clear()
    monkeypatch.setattr(az, "_HAS_INTELLIGENCE_COMMON", False)
    monkeypatch.setattr(az, "_HAS_AI_VALIDATOR", False)
    monkeypatch.setattr(az, "_persona_core", None)
    monkeypatch.setattr(az, "_presence_block", lambda: "")
    monkeypatch.setattr(az, "_load_canonical_facts", dict)
    from intelligence import vendor_outage_breaker

    vendor_outage_breaker.begin_run()
    table = DdbTable()
    for i in range(N_WEEKS):
        if i + 1 in ABSENT:
            continue
        wk = _week_key(i)
        table.add_raw(FN_PK, f"WEEK#{wk}", week=wk, week_label=f"Week {i + 1}", ai_tone="mixed", ai_present="The week held its shape.")
    monkeypatch.setattr(az, "table", table)
    yield table
    az._CANON_FACTS_CACHE.clear()


def _arc(text):
    return json.dumps({"arc": text, "throughline": "Showing up held.", "chapters": [{"week_label": "Week 1", "headline": "A start"}]})


def _run(monkeypatch, table, text):
    table.items.pop(ARC_SK, None)
    m = FakeModel(_arc(text), _arc(text))  # the rewrite repeats the draft, so a finding the gate keeps is a hold
    monkeypatch.setattr(retry_utils, "call_anthropic_raw", m)
    az.generate_experiment_arc()
    return table.items.get(ARC_SK), m


SPAN_ARC = f"Across {SPAN} days of the experiment the weeks rhymed: he kept showing up, and the logging held."


class TestTheArcStatesTheSpanItWasGiven:
    def test_the_fixture_is_the_live_shape(self):
        """On the live genesis this is SPAN 92 through week 2026-W49, run on Day 99 (the 2026-12-13 hold)."""
        assert day_n(NEWEST_SUNDAY.isoformat()) == SPAN and day_n(TODAY.isoformat()) == RUN_DAY
        assert NEWEST_SUNDAY < TODAY and NEWEST_SUNDAY.weekday() == 6

    def test_an_arc_citing_the_notes_span_publishes(self, monkeypatch, live_shape):
        rec, m = _run(monkeypatch, live_shape, SPAN_ARC)
        assert rec is not None, "the arc citing the computed span was held"
        assert rec["arc"] == SPAN_ARC and rec["week_count"] == N_WEEKS - len(ABSENT)
        assert m.calls == 1, "a grounded draft needs no rewrite"
        assert f"{SPAN} days of the experiment" in m.prompts[0]

    def test_without_the_span_line_the_same_arc_holds(self, monkeypatch, live_shape):
        """Control, and the pre-fix behaviour: the gate is unchanged, so the figure is grounded only by the line."""
        monkeypatch.setattr(ip, "arc_span_line", lambda *a, **k: "")
        rec, m = _run(monkeypatch, live_shape, SPAN_ARC)
        assert rec is None and m.calls == 2
        assert str(SPAN) not in m.prompts[0], "the span reached the prompt by another road; the control proves nothing"

    def test_a_span_the_code_did_not_compute_still_holds(self, monkeypatch, live_shape):
        offenders = []
        for figure in (SPAN + 3, SPAN - 5, RUN_DAY - 1):  # a miscount either way, and "days since" (today minus genesis)
            rec, m = _run(monkeypatch, live_shape, f"Across {figure} days of the experiment he kept showing up.")
            assert figure not in base.gg.numbers_in_text(m.prompts[0]), f"{figure} is in the prompt; pick another"
            if rec is not None:
                offenders.append(figure)
        assert offenders == [], f"published an uncomputed span: {offenders}"

    def test_the_phase_block_and_the_gate_read_the_same_day(self, monkeypatch, live_shape):
        """Two frozen days, so at most one can coincide with the wall clock the phase block used to read on its own."""
        offenders = []
        for extra in (0, 1):
            _freeze(monkeypatch, NOW + timedelta(days=extra))
            _, m = _run(monkeypatch, live_shape, SPAN_ARC)
            want = f"Today ({(TODAY + timedelta(days=extra)).isoformat()}) is Day {RUN_DAY + extra} of the experiment"
            if want not in m.prompts[0]:
                offenders.append(want)
        assert offenders == [], f"the arc's phase block is not on the gate's day: {offenders}"


class TestArcSpanLine:
    START, TODAY_ISO = az.EXPERIMENT_START, TODAY.isoformat()

    def test_the_span_is_genesis_through_the_newest_weeks_sunday(self):
        line = ip.arc_span_line(_week_key(N_WEEKS - 1), start_date_iso=self.START, today_iso=self.TODAY_ISO)
        assert f"{SPAN} days of the experiment" in line and ip._prose_date(NEWEST_SUNDAY.isoformat()) in line

    def test_a_week_still_in_progress_is_clamped_to_today(self):
        mid = TODAY - timedelta(days=(TODAY.weekday() + 1) % 7 + 3)  # a Thursday at or before the run day: its week runs on
        y, w, _ = mid.isocalendar()
        line = ip.arc_span_line(f"{y}-W{w:02d}", start_date_iso=self.START, today_iso=mid.isoformat())
        assert mid.weekday() == 3 and f"{day_n(mid.isoformat())} days of the experiment" in line, line

    def test_no_line_without_a_computable_span(self):
        y, w, _ = (GENESIS - timedelta(days=14)).isocalendar()
        offenders = [
            week
            for week in (None, "", "bogus", "2026-W99", f"{y}-W{w:02d}")  # absent, malformed, no such week, wholly pre-genesis
            if ip.arc_span_line(week, start_date_iso=self.START, today_iso=self.TODAY_ISO) != ""
        ]
        assert offenders == [], offenders

    def test_no_today_means_no_clamp_and_no_clock(self):
        line = ip.arc_span_line(_week_key(N_WEEKS - 1), start_date_iso=self.START, today_iso=None)
        assert f"{SPAN} days of the experiment" in line
