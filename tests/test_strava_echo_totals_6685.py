"""tests/test_strava_echo_totals_6685.py — #6685: the strava day totals count an echoed upload once.

Hevy's own push of a session and a WHOOP recording of the same session carry the same start and
elapsed time. #5696 stores both (capture-all), but the day totals the ingest writer derived were
summed over every stored activity, so `activity_count` / `total_moving_time_seconds` counted the
session twice. The writer now sums over `common.strava_read_seam.dedup_activities` — the read
seam's rule, not a second one — and `deploy/repair_strava_echo_totals_6685.py` recounts old rows.
All numbers are synthetic.
"""

import importlib.util
import os

for _k, _v in {"S3_BUCKET": "t", "TABLE_NAME": "life-platform", "USER_ID": "matthew", "AWS_DEFAULT_REGION": "us-west-2"}.items():
    os.environ.setdefault(_k, _v)

from common import strava_read_seam as seam  # noqa: E402
from ingestion import strava_lambda as strava  # noqa: E402

_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_spec = importlib.util.spec_from_file_location("repair_6685", os.path.join(_REPO, "deploy", "repair_strava_echo_totals_6685.py"))
repair = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(repair)


def _act(id_, start, elapsed, moving, device, sport="WeightTraining", **kw):
    return {
        "strava_id": id_,
        "sport_type": sport,
        "start_date_local": start,
        "elapsed_time_seconds": elapsed,
        "moving_time_seconds": moving,
        "device_name": device,
        **kw,
    }


def _echo_pair():
    return [
        _act("1", "2026-01-05T07:00:00Z", 3000, 3000, "Hevy"),
        _act("2", "2026-01-05T07:00:00Z", 3000, 2900, "WHOOP"),
    ]


def _second_session():
    return _act("3", "2026-01-05T18:00:00Z", 1200, 1200, "Apple Watch", sport="Walk", distance_miles=1.0)


def test_writer_counts_an_echoed_session_once_and_still_stores_both():
    rec = strava.transform({"activities": _echo_pair()}, "2026-01-05")[0]
    assert rec["activity_count"] == 1
    assert rec["total_moving_time_seconds"] == 2900  # the recording is kept over the push
    assert len(rec["activities"]) == 2  # capture-all: nothing is dropped from storage


def test_writer_still_counts_a_real_second_session():
    rec = strava.transform({"activities": _echo_pair() + [_second_session()]}, "2026-01-05")[0]
    assert rec["activity_count"] == 2
    assert rec["total_moving_time_seconds"] == 2900 + 1200
    assert rec["total_distance_miles"] == 1.0
    assert rec["sport_types"] == ["Walk", "WeightTraining"]


def test_writer_totals_equal_the_read_seam_totals():
    acts = _echo_pair() + [_second_session()]
    rec = strava.transform({"activities": acts}, "2026-01-05")[0]
    seamed = seam.dedup_strava_day(dict(rec, activities_deduped=False))
    for k, v in seam.day_totals(seam.dedup_activities(acts)).items():
        assert rec[k] == v == seamed[k], k


def test_no_duplicate_means_unchanged_totals():
    acts = [_second_session(), _act("4", "2026-01-05T09:00:00Z", 600, 600, "Hevy")]
    rec = strava.transform({"activities": acts}, "2026-01-05")[0]
    assert rec["activity_count"] == 2 and rec["total_moving_time_seconds"] == 1800


def _stored_row(activities, count, moving):
    return {
        "pk": repair.PK,
        "sk": "DATE#2026-01-05",
        "activities": activities,
        "activity_count": count,
        "total_moving_time_seconds": moving,
        "total_distance_miles": 1.0,
        "total_kilojoules": 0,
        "sport_types": ["Walk", "WeightTraining"],
    }


def test_repair_plans_only_the_day_totals_of_an_echo_day():
    acts = _echo_pair() + [_second_session()]
    row = _stored_row(acts, 3, 2900 + 3000 + 1200)
    plan = repair.plan_row(row)
    assert plan["activity_count"] == 2
    assert plan["total_moving_time_seconds"] == 4100
    assert "activities" not in plan and "duplicate_activity_count" not in plan and "activities_deduped" not in plan
    assert "total_kilojoules" not in plan  # unchanged totals are not rewritten


def test_repair_leaves_clean_days_and_tombstones_alone():
    clean = _stored_row([_second_session()], 1, 1200)
    assert repair.plan_row(clean) == {}
    tomb = dict(_stored_row([], 0, 0), tombstone=True)
    assert repair.plan_row(tomb) == {}


def test_repair_is_idempotent_over_its_own_output():
    acts = _echo_pair()
    row = _stored_row(acts, 2, 5900)
    row.update(repair.plan_row(row))
    assert repair.plan_row(row) == {}


def test_repair_apply_is_conditional_and_never_writes_activities():
    calls = []

    class _T:
        def update_item(self, **kw):
            calls.append(kw)

    row = _stored_row(_echo_pair(), 2, 5900)
    assert repair.apply_one(_T(), row, repair.plan_row(row)) is True
    (kw,) = calls
    assert "attribute_exists(pk)" in kw["ConditionExpression"] and "#c0 = :c0" in kw["ConditionExpression"]
    assert "activities" not in kw["ExpressionAttributeNames"].values()
