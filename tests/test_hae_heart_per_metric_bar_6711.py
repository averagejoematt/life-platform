"""tests/test_hae_heart_per_metric_bar_6711.py - HRV and resting HR each carry their own 2-day bar (#6711).

The specimen: from 2026-11-13 to 12-04 the phone's HAE heart automation (HRV / resting HR /
HR) delivered nothing, because its catch-up payload was rejected with HTTP 413. Walking HR
rides a different automation. It kept landing, and it shared the any-of `watch_heart` group,
so the group stayed green for all 23 days. The contract: a heart stream that can stall alone
is never an any-of member beside a field that cannot, so a stalled HRV or resting-HR stream
reads stale on its own bar after 2 days.

The must-fail control evaluates the SAME synthetic partition against the pre-#6711 group
shape and shows it reading `ok`. That is the hiding this story removes, and it proves the
specimen assertion can tell the two registries apart.

Synthetic values only; every clock is a fixed instant (#4848).
"""

import os
import sys
from datetime import datetime, timedelta, timezone

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from emails.freshness_checker_lambda import compute_datatype_liveness  # noqa: E402
from ingestion import watch_presence as wp  # noqa: E402
from ingestion.source_registry import hae_datatype_thresholds  # noqa: E402

# A fixed checker-run instant, injected into every call below (the functions under test take it
# as an argument and never read a clock), so the result cannot move with the wall clock (#4848).
CHECKER_RUN_AT = datetime(2026, 12, 4, 16, 45, tzinfo=timezone.utc)
HEART_STREAMS = {"hrv_sdnn_apple": "watch_hrv", "resting_heart_rate_apple": "watch_resting_hr"}

# The pre-#6711 shape, verbatim: one any-of group over the heart automation's two daily
# streams AND the activity automation's walking HR / cardio recovery.
PRE_6711_WATCH_HEART = {
    "key": "watch_heart",
    "label": "Apple Watch heart (HRV / resting / walking HR / cardio recovery)",
    "fields": ["hrv_sdnn_apple", "resting_heart_rate_apple", "walking_heart_rate_avg", "cardio_recovery_bpm_apple"],
    "stale_days": 2.0,
}


def _day(age):
    return (CHECKER_RUN_AT.date() - timedelta(days=age)).isoformat()


def _stalled_heart_partition():
    """Walking HR lands every day; the heart automation's two streams stopped 3 days ago."""
    rows = [{"sk": f"DATE#{_day(a)}", "walking_heart_rate_avg": 1} for a in range(0, 6)]
    for a in range(3, 6):
        rows[a].update({"hrv_sdnn_apple": 1, "resting_heart_rate_apple": 1})
    return rows


def _stale_keys(specs, records):
    return {r["key"] for r in wp.evaluate_groups(specs, records, CHECKER_RUN_AT.date()) if r["status"] == wp.STATUS_STALE}


def test_each_heart_stream_is_the_sole_field_of_its_own_two_day_watch_group():
    by_key = {d["key"]: d for d in hae_datatype_thresholds()}
    for field, key in HEART_STREAMS.items():
        d = by_key[key]
        assert d["fields"] == [field], f"{key} must read {field} alone, got {d['fields']}"
        assert (d["stale_days"], d.get("device_group"), d["manual"]) == (2, "watch", False)
        sharing = [k for k, other in by_key.items() if field in other["fields"] and k != key]
        assert not sharing, f"{field} is also an any-of member of {sharing}: a fresh sibling would hide its stall"


def test_a_heart_stall_behind_fresh_walking_hr_reads_stale_on_both_report_paths():
    records = _stalled_heart_partition()
    # The MCP / get_freshness_status path (watch_presence.check_metric_groups' pure core).
    assert _stale_keys(wp.metric_group_specs("watch"), records) & {"watch_hrv", "watch_resting_hr", "watch_heart"} == {
        "watch_hrv",
        "watch_resting_hr",
    }
    # The freshness checker's stored DATATYPE_LIVENESS map (/api/source_freshness reads it).
    by = {d["key"]: d for d in compute_datatype_liveness(records, CHECKER_RUN_AT)}
    assert (by["watch_hrv"]["dark"], by["watch_resting_hr"]["dark"], by["watch_heart"]["dark"]) == (True, True, False)
    assert by["watch_hrv"]["age_days"] == by["watch_resting_hr"]["age_days"] == 3


def test_the_bar_is_two_days_not_one():
    records = [{"sk": f"DATE#{_day(2)}", "hrv_sdnn_apple": 1, "resting_heart_rate_apple": 1, "walking_heart_rate_avg": 1}]
    rows = {r["key"]: r for r in wp.evaluate_groups(wp.metric_group_specs("watch"), records, CHECKER_RUN_AT.date())}
    assert {k: (rows[k]["status"], rows[k]["age_days"]) for k in HEART_STREAMS.values()} == {
        k: (wp.STATUS_OK, 2) for k in HEART_STREAMS.values()
    }


def test_must_fail_control_the_pre_6711_any_of_group_hides_the_same_stall():
    """The control: on the old shape the specimen reads ok, so the assertion above discriminates."""
    records = _stalled_heart_partition()
    assert _stale_keys([PRE_6711_WATCH_HEART], records) == set()
    new_specs = [s for s in wp.metric_group_specs("watch") if s["key"] in HEART_STREAMS.values()]
    assert _stale_keys(new_specs, records) == set(HEART_STREAMS.values())
