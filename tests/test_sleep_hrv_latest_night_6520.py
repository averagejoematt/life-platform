#!/usr/bin/env python3
"""tests/test_sleep_hrv_latest_night_6520.py — #6520: the sleep expert's HRV average vs the latest night.

The live shape (2026-12-07 expert run, the coherence sentinel's one remaining `facts_agreement` offender): the sleep
pack's `avg_hrv` is the Whoop mean over the nights since `averages_since`, and it was RIGHT — it equals the
computed_metrics 30-day HRV to the decimal. The latest nights had risen to ~1.4x that mean. The expert wrote "your HRV
has averaged <avg> ms" with no window and no latest night, so the published sentence described a state the latest
night no longer showed, and the sentinel (which grades any "HRV ... N ms" against the latest night) read it at ~0.70x.

Fixed at the input and the gate, never at the sentinel:
  * the pack carries the latest night (`hrv_latest_night`, the same value + night the facts block names);
  * when the two have parted beyond the sentinel's own tolerance the prompt says so and prescribes the form;
  * the draft is run through the sentinel's own `check_facts_agreement` HRV check before it is cached, so the bare
    shape gets one corrective rewrite and holds if it persists. `coherence_invariants` is untouched.

Every number here is synthetic. Drives the REAL context builder, prompt and grounding chokepoint; only the model seam
and the canonical-facts read are faked (the #5458 suite's harness).
"""

import re
from decimal import Decimal

import pytest
import test_ai_expert_analyzer_behavior as base  # the analyzer's own DynamoDB double + frozen clock
from common import retry_utils
from experiment.coherence_invariants import check_facts_agreement
from pacific_clock import freeze_pacific

az, FakeModel = base.az, base.FakeModel
_days_ago = base._days_ago

BASE_NIGHT = 42.0  # synthetic: the run of ordinary nights
LATEST = 60.0  # synthetic: the latest night, ~1.4x the run — the live ratio, not the live values
NIGHTS = 20


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch):
    monkeypatch.setattr(az, "datetime", base._FrozenDatetime)
    freeze_pacific(monkeypatch, az, base._FrozenDatetime)
    az._CANON_FACTS_CACHE.clear()
    yield
    az._CANON_FACTS_CACHE.clear()


@pytest.fixture
def table(monkeypatch):
    t = base.FakeTable()
    monkeypatch.setattr(az, "table", t)
    return t


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    monkeypatch.setattr(az, "_HAS_INTELLIGENCE_COMMON", False)
    monkeypatch.setattr(az, "_HAS_AI_VALIDATOR", False)
    monkeypatch.setattr(az, "_persona_core", None)
    monkeypatch.setattr(az, "_presence_block", lambda: "")
    from intelligence import vendor_outage_breaker

    vendor_outage_breaker.begin_run()


@pytest.fixture
def model(monkeypatch):
    def _install(*replies):
        m = FakeModel(*replies)
        monkeypatch.setattr(retry_utils, "call_anthropic_raw", m)
        return m

    return _install


def _seed(table, latest=LATEST):
    """NIGHTS ordinary nights, then the latest one. Whoop rows are wake-date keyed; the newest is today."""
    for i in range(NIGHTS, 0, -1):
        table.add("whoop", _days_ago(i), hrv=Decimal(str(BASE_NIGHT)), sleep_duration_hours=Decimal("7.5"))
    table.add("whoop", _days_ago(0), hrv=Decimal(str(latest)), sleep_duration_hours=Decimal("7.5"))


def _canon(monkeypatch, hrv=LATEST):
    night = _days_ago(1)  # wake date today -> the night before (#1923)
    monkeypatch.setattr(az, "_load_canonical_facts", lambda: {"hrv_ms": hrv, "night_of": night, "as_of": _days_ago(0)})
    return night


def _bare(avg):
    """The 2026-12-07 sentence shape: a windowless average, no latest night."""
    return f"Your deep sleep is holding, your HRV has averaged {avg:g} ms, and the architecture is working."


def test_the_observed_shape_is_what_the_sentinel_flags():
    """The class this issue is: a correct trailing mean, stated bare, ~0.70x the latest night."""
    avg = round((BASE_NIGHT * NIGHTS + LATEST) / (NIGHTS + 1), 1)
    assert 0.65 < avg / LATEST < 0.75
    finding = check_facts_agreement([_bare(avg)], {"hrv_ms": LATEST})
    assert finding.offenders and "'hrv_ms'" in finding.offenders[0]


def test_the_sleep_pack_carries_the_latest_night_and_the_prompt_says_they_parted(table, monkeypatch):
    _seed(table)
    night = _canon(monkeypatch)
    data = az.gather_data_for_expert("sleep")
    assert data["hrv_latest_night"] == {"hrv_ms": LATEST, "night_of": night}
    assert data["avg_hrv"] < LATEST * 0.75, "the fixture must reproduce the parted shape"

    prompt = az.build_prompt("sleep", dict(data))
    assert "THE LATEST NIGHT HAS PARTED FROM THE AVERAGE" in prompt
    assert f"read {LATEST:g} ms" in prompt and f"avg_hrv ({data['avg_hrv']:g} ms)" in prompt


def test_no_rider_when_the_latest_night_sits_inside_the_tolerance(table, monkeypatch):
    _seed(table, latest=BASE_NIGHT + 1)
    _canon(monkeypatch, hrv=BASE_NIGHT + 1)
    data = az.gather_data_for_expert("sleep")
    assert data["hrv_latest_night"]["hrv_ms"] == BASE_NIGHT + 1
    assert "PARTED FROM THE AVERAGE" not in az.build_prompt("sleep", dict(data))


def test_the_prescribed_form_publishes_and_the_sentinel_agrees(table, model, monkeypatch):
    """The two sentences the rider prescribes, lifted from the prompt itself so the prompt and the check cannot drift."""
    _seed(table)
    _canon(monkeypatch)
    data = az.gather_data_for_expert("sleep")
    prompt = az.build_prompt("sleep", dict(data))
    latest_sentence = re.search(r'\("(HRV read [\d.]+ ms on the night of [A-Z][a-z]+ \d+, \d{4})"\)', prompt).group(1)
    avg_sentence = re.search(r'\("([\d.]+ ms on average since [A-Z][a-z]+ \d+)"\)', prompt).group(1)

    text = f"{latest_sentence}. Your HRV ran {avg_sentence}, and the newest reading stands well clear of that run."
    m = model(text)
    published = az.generate_and_cache("sleep")
    assert published, "the prescribed HRV sentences were held"
    assert m.calls == 1, "a grounded draft must not be regenerated"
    assert check_facts_agreement([published], {"hrv_ms": LATEST}).offenders == []


def test_the_bare_average_is_corrected_or_held_never_published(table, model, monkeypatch):
    """The observed shape gets one corrective rewrite naming the latest night; repeated, it holds (prior record serves)."""
    _seed(table)
    _canon(monkeypatch)
    avg = az.gather_data_for_expert("sleep")["avg_hrv"]

    m = model(_bare(avg), _bare(avg))
    assert az.generate_and_cache("sleep") == "", "a windowless HRV average 0.70x the latest night must not publish"
    assert (az.CACHE_PK, "EXPERT#sleep") not in table.items
    assert m.calls == 2 and f"{LATEST:g} ms" in m.prompts[-1] and "latest night" in m.prompts[-1]

    fixed = f"HRV read {LATEST:g} ms on the night of the latest reading, up from the run of quieter nights."
    m = model(_bare(avg), fixed)
    published = az.generate_and_cache("sleep")
    assert published and f"{LATEST:g} ms" in published
    assert check_facts_agreement([published], {"hrv_ms": LATEST}).offenders == []


def test_the_check_is_the_sentinels_own_and_scoped_to_hrv():
    """Same function, same tolerance: a latest-night citation passes, an HRV figure inside the band passes, a bpm
    unit error is left to grounding_findings, and no HRV fact means no check."""
    from intelligence import analyzer_grounding as ag

    facts = {"hrv_ms": LATEST, "night_of": "2026-01-01"}
    assert ag.hrv_agreement_findings(_bare(LATEST * 0.9), facts) == []
    assert ag.hrv_agreement_findings(f"HRV {LATEST:g} ms last night; it averaged {BASE_NIGHT:g} ms before that.", facts) == []
    assert ag.hrv_agreement_findings("HRV sat at 45 bpm.", facts) == []
    assert ag.hrv_agreement_findings(_bare(BASE_NIGHT), {}) == []
    [finding] = ag.hrv_agreement_findings(_bare(BASE_NIGHT), facts)
    assert finding["type"] == "hrv_latest_night_missing" and f"{LATEST:g} ms" in finding["detail"]
