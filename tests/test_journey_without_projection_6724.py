"""#6724 — a break in weigh-ins must not take the Journey page, or the whole site build, down with it.

The API withholds the goal date while the weigh-ins in its 28-day window span under 21 days, and the interval once fewer
than five remain. Both are honest answers. The exporter read them as an incomplete record and dropped the page, and the
heart-chart check then refused every daily build.
"""

import os
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "scripts"), os.path.join(ROOT, "lambdas")]

import publish_snapshot_contract as contract  # noqa: E402
import publish_snapshot_journey as journey  # noqa: E402
from health.weight_trend import weight_trajectory  # noqa: E402

START, LAST = date(2026, 9, 6), date(2026, 12, 19)


def days(last=LAST):
    return [((START + timedelta(n)).isoformat(), 300.0 - n * 0.3) for n in range((last - START).days + 1)]


def export(as_of, series=None):
    """The exporter over the platform's own trajectory for synthetic weigh-ins that stop on LAST."""
    series = series or days()
    t = weight_trajectory(series, series[-1][1], 185.0, ref_dt=datetime.fromisoformat(as_of))
    api = {
        **{k: v for k, v in t.items() if k != "slope_per_day"},
        "start_weight_lbs": 300.0, "goal_weight_lbs": 185.0, "current_weight_lbs": series[-1][1], "lost_lbs": 31.2, "remaining_lbs": 83.8,
        "progress_pct": 27.1, "weighin_count": len(series), "started_date": START.isoformat(), "last_weighin_date": series[-1][0], "day_n": 116,
    }  # fmt: skip
    ctx = SimpleNamespace(
        fetched={"journey": {"journey": api}},
        series={"weight_lbs": {"days": [{"date": d, "value": w, "gap": False} for d, w in series]}},
        objs={"method": []}, as_of=as_of, journey="unset",
    )  # fmt: skip
    journey.live_journey(ctx, list)
    return ctx.journey


def check(j):
    contract.validate_journey_figures(j)


def test_a_full_record_still_carries_its_pace_and_goal_date():
    j = export("2026-12-20")
    assert j["projected_goal_date"] and j["days_to_goal"] and j["weekly_rate_lbs"] < 0
    check(j)


def test_a_withheld_goal_date_leaves_the_page_and_its_pace():
    j = export("2026-12-30")
    assert j is not None and j["projected_goal_date"] is None and j["days_to_goal"] is None
    assert j["weekly_rate_lbs"] < 0 and j["current_weight_lbs"] and j["silent_days"] == 11
    check(j)


@pytest.mark.parametrize("as_of", [(LAST + timedelta(n)).isoformat() for n in range(1, 60)])
def test_the_page_survives_every_length_of_break(as_of):
    check(export(as_of))


def test_too_few_weigh_ins_is_no_pace_and_never_zero_pounds_a_week():
    j = export("2027-01-15")
    assert [j[k] for k in ("weekly_rate_lbs", "weekly_rate_ci_low", "weekly_rate_ci_high")] == [None] * 3


def test_a_missing_weight_is_still_an_incomplete_record():
    ctx = SimpleNamespace(
        fetched={"journey": {"journey": {"goal_weight_lbs": 185.0}}},
        series={"weight_lbs": {"days": []}},
        objs={"method": []},
        as_of="2026-12-30",
    )
    ctx.series["weight_lbs"]["days"] = [{"date": "2026-12-19", "value": 270.0, "gap": False}]
    journey.live_journey(ctx, list)
    assert ctx.journey is None


@pytest.mark.parametrize(
    "change",
    [
        {"current_weight_lbs": None},
        {"last_weighin_date": None},
        {"projected_goal_date": None},  # a day count without its date
        {"days_to_goal": None},
        {"weekly_rate_ci_low": None},  # a rate without its interval
        {"projected_goal_date": "soon"},
        {"projected_goal_date": None, "days_to_goal": None},  # a range without its date
    ],
)
def test_half_an_answer_is_refused(change):
    with pytest.raises(contract.SchemaError):
        check({**export("2026-12-20"), **change})
