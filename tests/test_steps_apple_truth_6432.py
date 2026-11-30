"""#6432 — Apple Health's PACIFIC-day step total is the steps truth from the watch's first day; Whoop before it.

Owner ruling 2026-11-29: "Apple step counts should be source of truth now I have an Apple Watch."
The switch is ONE dated facet in `METRIC_TRUTH["steps"]` (`effective_from` + `before`), applied by
the one resolver (`common.metric_truth`). From the switch the Apple field is `steps_pacific_day`
(the Pacific calendar day, written by `health_auto_export_additive`), never the UTC-day `steps`.
Every value below is synthetic.
"""

from __future__ import annotations

import io
import json
import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if os.path.join(ROOT, "lambdas") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from common import metric_truth as mt  # noqa: E402
from ingestion import (
    health_auto_export_additive as additive,  # noqa: E402
    source_registry as sr,  # noqa: E402
)

SWITCH = "2026-10-18"
EVE = "2026-10-17"
PAC = additive.PACIFIC_STEPS_FIELD


def _rows(day: str, whoop=None, apple=None, garmin=None, apple_utc=None) -> dict:
    """A day's rows; `apple` lands in the field the facet reads for that day's period."""
    out = {}
    if whoop is not None:
        out["whoop"] = {"sk": f"DATE#{day}", "step_count": whoop}
    apple_row = {}
    if apple is not None:
        apple_row[PAC if day >= SWITCH else "steps"] = apple
    if apple_utc is not None:
        apple_row["steps"] = apple_utc
    if apple_row:
        out["apple_health"] = {"sk": f"DATE#{day}", **apple_row}
    if garmin is not None:
        out["garmin"] = {"sk": f"DATE#{day}", "steps": garmin}
    return out


def test_the_switch_is_the_watch_first_day_and_the_field_is_the_pacific_total():
    facet = sr.METRIC_TRUTH["steps"]
    # The first FULL day worn: the day after watch_first_day (owner ruling 2026-11-29).
    assert facet["effective_from"] == SWITCH == sr.STEPS_APPLE_FIRST_FULL_DAY
    assert sr.SOURCE_REGISTRY["apple_health"]["watch_first_day"]["date"] == "2026-10-17"
    assert facet["truth_source"] == "apple_health" and facet["fallback_order"][:2] == ("apple_health", "whoop")
    assert facet["field_by_source"]["apple_health"] == PAC == "steps_pacific_day"
    assert facet["before"]["fallback_order"] == ("whoop", "apple_health", "garmin")
    assert facet["before"]["field_by_source"]["apple_health"] == "steps"
    ruling = facet["ruling"]
    assert "2026-11-29" in ruling and "212" in ruling and "0.95" in ruling and "20 of 43" in ruling
    assert "344" in ruling and "0.96" in ruling and "17 of 42" in ruling  # the Pacific-day agreement, from the switch


def test_both_sides_of_the_switch():
    bad = []
    for day, expected, value in (
        ("2026-10-01", "whoop", 8000),
        (EVE, "whoop", 8000),
        (SWITCH, "apple_health", 7600),
        ("2026-11-20", "apple_health", 7600),
    ):
        res = mt.resolve_steps(_rows(day, whoop=8000, apple=7600))
        if (res.source, res.count) != (expected, value):
            bad.append((day, res.source, res.count))
    assert not bad, bad


def test_a_post_switch_row_with_only_the_utc_sum_is_not_an_apple_count():
    """Mutation: fall back to the UTC-day `steps` after the switch (an evening walk on the next day's row)."""
    res = mt.resolve_steps(_rows(SWITCH, whoop=8000, apple_utc=2000))
    assert (res.source, res.count) == ("whoop", 8000)
    assert res.candidates["apple_health"] is None
    # before the switch the UTC-day `steps` is still the Apple fallback
    assert mt.resolve_steps(_rows(EVE, apple_utc=2000)).source == "apple_health"


def test_an_explicit_day_overrides_rows_without_a_date():
    undated = {"whoop": {"step_count": 8000}, "apple_health": {"steps": 7000, PAC: 7600}}
    assert mt.resolve_steps(undated, EVE).count == 8000
    assert mt.resolve_steps(undated, SWITCH).count == 7600
    assert mt.resolve_steps(undated).count == 7600  # no day anywhere: the current precedence


def test_steps_by_date_crosses_the_switch_through_the_resolver():
    rows = {
        "whoop": [{"sk": f"DATE#{EVE}", "step_count": 9000}, {"sk": f"DATE#{SWITCH}", "step_count": 9000}],
        "apple_health": [{"sk": f"DATE#{EVE}", "steps": 5000, PAC: 5100}, {"sk": f"DATE#{SWITCH}", "steps": 4000, PAC: 8500}],
    }
    assert mt.steps_by_date(rows) == {EVE: 9000, SWITCH: 8500}
    assert mt.steps_sources_by_date(rows) == {EVE: "whoop", SWITCH: "apple_health"}


def test_a_day_with_only_one_device():
    bad = []
    for day in (EVE, SWITCH):
        w, a = mt.resolve_steps(_rows(day, whoop=6000)), mt.resolve_steps(_rows(day, apple=5500))
        if (w.source, w.count, a.source, a.count) != ("whoop", 6000, "apple_health", 5500):
            bad.append((day, w.source, w.count, a.source, a.count))
    assert not bad, bad


def test_whoop_is_the_fallback_after_the_switch():
    res = mt.resolve_steps(_rows(SWITCH, whoop=6000, garmin=4000))
    assert res.source == "whoop" and "fallback #2" in res.reason


def test_zero_step_handling_is_unchanged():
    for day in (EVE, SWITCH):
        assert mt.resolve_steps(_rows(day, whoop=0, apple=4000)).count == 4000
        assert mt.resolve_steps(_rows(day, whoop=4000, apple=0)).count == 4000
        both_zero = mt.resolve_steps(_rows(day, whoop=0, apple=0))
        assert both_zero.value == 0.0 and both_zero.source == ("whoop" if day < SWITCH else "apple_health")
        assert mt.steps_by_date({"whoop": [{"sk": f"DATE#{day}", "step_count": 0}]}) == {}


def test_the_fetch_set_does_not_depend_on_the_day():
    assert set(mt.steps_sources()) == set(sr.METRIC_TRUTH["steps"]["before"]["fallback_order"])


def test_the_validator_refuses_a_malformed_period(monkeypatch):
    good = sr.METRIC_TRUTH["steps"]
    bad_cases = [
        {k: v for k, v in good.items() if k != "before"},  # effective_from without before
        {**good, "effective_from": "17 Oct"},
        {**good, "before": {**good["before"], "fallback_order": ("whoop", "apple_health")}},  # different source set
        {**good, "before": {**good["before"], "truth_source": "apple_health"}},  # order not led by its truth
        {**good, "before": {**good["before"], "mode": "mean"}},  # a key a period cannot carry
        {**good, "before": {**good["before"], "field_by_source": {"whoop": "step_count"}}},  # a field map missing sources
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


# ── the writer: the Pacific-day total from the UTC-day archive objects ─────────────────────

WATCH = "Synthetic Watch|Synthetic Phone"


def test_a_reading_is_placed_on_its_own_pacific_day():
    assert additive.reading_pacific_day("2026-11-16 18:00:00 -0800") == "2026-11-16"  # stored on UTC day 11-17
    assert additive.reading_pacific_day("2026-11-17 01:30:00 +0000") == "2026-11-16"
    assert additive.reading_pacific_day("2026-07-01 23:59:00 -0700") == "2026-07-01"  # PDT
    assert additive.reading_pacific_day("2026-11-17 03:00:00") == "2026-11-16"  # no offset: UTC, as parse_date_str keys it
    assert additive.reading_pacific_day("2026-05-02") == "2026-05-02"  # date-only: its own day, never UTC-midnight-shifted
    assert additive.reading_pacific_day("") is None


def test_the_pacific_total_sums_the_readings_of_that_day_across_both_utc_objects():
    """Mutation: sum one UTC object (the #6432 defect: the evening lands on the next day)."""
    utc_16 = {"readings": {WATCH: {"2026-11-15 17:00:00 -0800": 900.0, "2026-11-16 09:00:00 -0800": 3000.0}}}
    utc_17 = {"readings": {WATCH: {"2026-11-16 18:30:00 -0800": 4000.0, "2026-11-17 08:00:00 -0800": 1500.0}}}
    assert additive.pacific_day_total([utc_16, utc_17], "2026-11-16") == 7000.0
    assert additive.pacific_day_total([utc_16, utc_17], "2026-11-15") == 900.0
    assert additive.pacific_day_total([utc_16], "2026-11-20") is None


class _NoSuchKey(Exception):
    pass


class _S3:
    class exceptions:
        NoSuchKey = _NoSuchKey

    def __init__(self):
        self.objects = {}

    def get_object(self, Bucket=None, Key=None, **_):
        if Key not in self.objects:
            raise _NoSuchKey(Key)
        return {"Body": io.BytesIO(self.objects[Key].encode()), "ETag": '"e"'}

    def put_object(self, Bucket=None, Key=None, Body=None, **_):
        self.objects[Key] = Body
        return {}


def _metrics(readings):
    return [{"name": "step_count", "units": "count", "data": [{"date": ts, "qty": q, "source": WATCH} for ts, q in readings]}]


def test_a_steps_delivery_sets_the_pacific_total_on_both_pacific_days_it_touches():
    from ingestion import health_auto_export_lambda as hae

    s3 = _S3()
    first = _metrics([("2026-11-16 09:00:00 -0800", 3000.0), ("2026-11-16 15:00:00 -0800", 1000.0)])
    daily = {}
    additive.apply_archived_sums(daily, first, hae.METRIC_MAP, hae.parse_date_str, s3, "test-bucket")
    assert daily["2026-11-16"][PAC] == 4000.0 and daily["2026-11-16"]["steps"] == 4000.0
    # an evening walk: UTC day 11-17, Pacific day 11-16
    evening = _metrics([("2026-11-16 18:30:00 -0800", 4000.0)])
    daily = {}
    archived = additive.apply_archived_sums(daily, evening, hae.METRIC_MAP, hae.parse_date_str, s3, "test-bucket")
    assert daily["2026-11-17"]["steps"] == 4000.0  # the UTC-day sum is unchanged in meaning
    assert daily["2026-11-16"][PAC] == 8000.0  # the Pacific day gains its evening
    assert PAC in archived["2026-11-16"]  # SET as computed, never GREATEST-guarded
    assert PAC not in daily["2026-11-17"]  # no reading is stamped on Pacific 11-17 yet
    assert "delivered_readings_only" not in daily["2026-11-16"]  # the provenance stamp stays on the UTC-day row


def test_an_unreadable_archive_leaves_the_pacific_field_as_stored():
    class _Broken(_S3):
        def get_object(self, Bucket=None, Key=None, **_):
            if Key.endswith("/17.json"):
                raise RuntimeError("synthetic S3 blip")
            return super().get_object(Bucket=Bucket, Key=Key)

    s3 = _Broken()
    s3.objects[sr.raw_date_key("apple_health", "2026-11-16", sub="additive_steps")] = json.dumps(
        {"readings": {WATCH: {"2026-11-16 09:00:00 -0800": 3000.0}}}
    )
    assert additive.pacific_steps(s3, "test-bucket", "2026-11-16") is None


def test_the_backfill_plans_one_write_per_row_and_never_creates_one():
    import importlib.util

    spec = importlib.util.spec_from_file_location("bf6432", os.path.join(ROOT, "scripts", "hae_steps_pacific_backfill_6432.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    s3 = _S3()
    s3.objects[sr.raw_date_key("apple_health", "2026-11-16", sub="additive_steps")] = json.dumps(
        {"readings": {WATCH: {"2026-11-15 17:00:00 -0800": 900.0, "2026-11-16 09:00:00 -0800": 3000.0}}}
    )
    s3.objects[sr.raw_date_key("apple_health", "2026-11-17", sub="additive_steps")] = json.dumps(
        {"readings": {WATCH: {"2026-11-16 18:30:00 -0800": 4000.0}}}
    )
    rows = {"2026-11-16": {"sk": "DATE#2026-11-16", "steps": 3900}, "2026-11-17": {"sk": "DATE#2026-11-17", "steps": 4000, PAC: 1}}
    verdicts = {v["day"]: v for v in mod.plan(s3, "test-bucket", rows, "2026-11-15", "2026-11-18")}
    assert (verdicts["2026-11-16"]["value"], verdicts["2026-11-16"]["action"]) == (7000.0, "write")
    assert verdicts["2026-11-15"]["action"] == "skip:no_row"  # a reading, but no row: never created
    assert verdicts["2026-11-17"]["action"] == "skip:no_reading"
    assert verdicts["2026-11-18"]["action"] == "skip:no_reading"

    class _Table:
        def __init__(self):
            self.calls = []

        def update_item(self, **kw):
            self.calls.append(kw)

    t = _Table()
    assert mod.apply(t, "PK", list(verdicts.values())) == 1
    assert t.calls[0]["ConditionExpression"] == "attribute_exists(sk)" and t.calls[0]["ExpressionAttributeNames"] == {"#f": PAC}
