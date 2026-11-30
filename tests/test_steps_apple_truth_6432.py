"""#6432 — Apple Health is the steps truth from the Apple Watch's first stored day; Whoop before it.

Owner ruling 2026-11-29: "Apple step counts should be source of truth now I have an Apple Watch."
The switch is ONE dated facet in `METRIC_TRUTH["steps"]` (`effective_from` + `before`), applied by
the one resolver (`common.metric_truth`). Every value below is synthetic.
"""

from __future__ import annotations

import pytest
from common import metric_truth as mt
from ingestion import source_registry as sr

SWITCH = "2026-10-18"
EVE = "2026-10-17"


def _rows(day: str, whoop=None, apple=None, garmin=None) -> dict:
    out = {}
    if whoop is not None:
        out["whoop"] = {"sk": f"DATE#{day}", "step_count": whoop}
    if apple is not None:
        out["apple_health"] = {"sk": f"DATE#{day}", "steps": apple}
    if garmin is not None:
        out["garmin"] = {"sk": f"DATE#{day}", "steps": garmin}
    return out


def test_the_switch_date_is_pinned_and_is_the_first_utc_day_after_the_watch_first_day():
    facet = sr.METRIC_TRUTH["steps"]
    assert facet["effective_from"] == SWITCH
    # apple_health DATE# keys are UTC days; the watch was first worn on the evening of its
    # registry first day (Pacific), so the first stored row it contributed to is the next day.
    assert sr.SOURCE_REGISTRY["apple_health"]["day_key_frame"] == "utc"
    assert sr.SOURCE_REGISTRY["apple_health"]["watch_first_day"]["date"] == EVE
    assert facet["truth_source"] == "apple_health"
    assert facet["fallback_order"][:2] == ("apple_health", "whoop")
    assert facet["before"]["fallback_order"] == ("whoop", "apple_health", "garmin")
    assert "2026-11-29" in facet["ruling"] and "212" in facet["ruling"] and "0.95" in facet["ruling"] and "20 of 43" in facet["ruling"]


@pytest.mark.parametrize(
    "day, expected",
    [("2026-10-01", "whoop"), (EVE, "whoop"), (SWITCH, "apple_health"), ("2026-11-20", "apple_health")],
)
def test_both_devices_counted_the_winner_follows_the_day(day, expected):
    res = mt.resolve_steps(_rows(day, whoop=8000, apple=7600))
    assert res.source == expected
    assert res.count == (8000 if expected == "whoop" else 7600)


def test_an_explicit_day_overrides_rows_without_a_date():
    undated = {"whoop": {"step_count": 8000}, "apple_health": {"steps": 7600}}
    assert mt.resolve_steps(undated, EVE).source == "whoop"
    assert mt.resolve_steps(undated, SWITCH).source == "apple_health"
    # no day anywhere: the current precedence
    assert mt.resolve_steps(undated).source == "apple_health"


def test_steps_by_date_crosses_the_switch_through_the_resolver():
    rows = {
        "whoop": [{"sk": f"DATE#{EVE}", "step_count": 9000}, {"sk": f"DATE#{SWITCH}", "step_count": 9000}],
        "apple_health": [{"sk": f"DATE#{EVE}", "steps": 5000}, {"sk": f"DATE#{SWITCH}", "steps": 8500}],
    }
    assert mt.steps_by_date(rows) == {EVE: 9000, SWITCH: 8500}
    assert mt.steps_sources_by_date(rows) == {EVE: "whoop", SWITCH: "apple_health"}


@pytest.mark.parametrize("day", [EVE, SWITCH])
def test_a_day_with_only_one_device(day):
    only_whoop = mt.resolve_steps(_rows(day, whoop=6000))
    only_apple = mt.resolve_steps(_rows(day, apple=5500))
    assert (only_whoop.source, only_whoop.count) == ("whoop", 6000)
    assert (only_apple.source, only_apple.count) == ("apple_health", 5500)


def test_whoop_is_the_fallback_after_the_switch():
    res = mt.resolve_steps(_rows(SWITCH, whoop=6000, apple=None, garmin=4000))
    assert res.source == "whoop" and "fallback #2" in res.reason


@pytest.mark.parametrize("day", [EVE, SWITCH])
def test_zero_step_handling_is_unchanged(day):
    # a zero report never zeroes a day another device counted, either side of the switch
    assert mt.resolve_steps(_rows(day, whoop=0, apple=4000)).count == 4000
    assert mt.resolve_steps(_rows(day, whoop=4000, apple=0)).count == 4000
    # only zeros: the highest-precedence zero report of THAT period stands
    both_zero = mt.resolve_steps(_rows(day, whoop=0, apple=0))
    assert both_zero.value == 0.0
    assert both_zero.source == ("whoop" if day < SWITCH else "apple_health")
    # a zero-report day stays out of the per-day map
    assert mt.steps_by_date({"whoop": [{"sk": f"DATE#{day}", "step_count": 0}]}) == {}


def test_the_fetch_set_does_not_depend_on_the_day():
    assert set(mt.steps_sources()) == set(sr.METRIC_TRUTH["steps"]["before"]["fallback_order"])


def test_the_validator_refuses_a_malformed_period(monkeypatch):
    good = sr.METRIC_TRUTH["steps"]
    bad_cases = [
        {k: v for k, v in good.items() if k != "before"},  # effective_from without before
        {**good, "effective_from": "18 Oct"},
        {**good, "before": {**good["before"], "fallback_order": ("whoop", "apple_health")}},  # different source set
        {**good, "before": {**good["before"], "truth_source": "apple_health"}},  # order not led by its truth
        {**good, "before": {**good["before"], "mode": "mean"}},  # a key a period cannot carry
    ]
    for bad in bad_cases:
        monkeypatch.setitem(sr.METRIC_TRUTH, "steps", bad)
        with pytest.raises(ValueError):
            sr._validate_metric_truth()
    monkeypatch.setitem(sr.METRIC_TRUTH, "steps", good)
    sr._validate_metric_truth()


def test_the_public_words_name_both_periods():
    from web import instruments

    steps = next(i for i in instruments.instruments() if i["measure"] == "Steps")
    assert steps["answers"].startswith("The phone and Apple Watch first; when it has none, Whoop")
    assert steps["answers"].endswith("Before 18 October 2026, Whoop first.")
    assert mt.steps_label().startswith("Apple Health, else Whoop") and "before it Whoop" in mt.steps_label()
