"""#6670 — the fuller Eight Sleep trends response rides the existing request.

Contracts:
  * one request per fetch, the 401 retry included, both carrying the three fuller-call
    parameters (an unofficial API: the request count must not go up);
  * the parsed DynamoDB record is IDENTICAL whether or not the day carries `sessions[]`
    — the fuller call adds the session block and changes nothing the parser reads
    (measured live 2026-12-14 over 112 nights; this pins it for the code);
  * the whole response, sessions included, reaches the raw archive.

The session block below is SYNTHETIC — same shape as the live payload, invented
values. This repository is public; no real night is committed.
"""

import copy
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from test_eightsleep_ingestion_behavior import (  # noqa: E402
    BASE_SECRET,
    WAKE_DATE,
    _http_error,
    canonical_day,
    canonical_trends,
    es,
)

FULL_PARAMS = {"include-main": "false", "include-all-sessions": "true", "model-version": "v2"}


def synthetic_session():
    return {
        "id": "s-1",
        "device": {"id": "dev-a", "side": "right", "specialization": "pod"},
        "score": 80,
        "sleepStart": "2026-05-10T06:00:00.000Z",
        "sleepEnd": "2026-05-10T14:00:00.000Z",
        "stages": [{"stage": "awake", "duration": 600}, {"stage": "light", "duration": 3600}, {"stage": "deep", "duration": 1800}],
        "stageSummary": {"totalDuration": 30000, "sleepDuration": 27000, "awakeDuration": 3000},
        "snoring": [{"intensity": "none", "duration": 25000}, {"intensity": "light", "duration": 60}],
        "timeseries": {
            "heartRate": [["2026-05-10T06:05:00.000Z", 55], ["2026-05-10T06:10:00.000Z", 54]],
            "hrv": [["2026-05-10T06:05:00.000Z", 40]],
            "rmssd": [["2026-05-10T06:05:00.000Z", 38]],
            "tempBedC": [["2026-05-10T06:00:00.000Z", 26.0]],
            "tempRoomC": [["2026-05-10T06:00:00.000Z", 18.0]],
            "tnt": [["2026-05-10T07:00:00.000Z", 3]],
            "shortAwakes": [["2026-05-10T07:30:00.000Z", 1]],
        },
    }


def with_sessions(trends):
    full = copy.deepcopy(trends)
    for d in full["days"]:
        d["sessions"] = [synthetic_session()]
    return full


def test_one_request_carries_the_fuller_parameters(monkeypatch):
    calls = []
    monkeypatch.setattr(es, "api_get", lambda p, t, params=None: calls.append(params) or with_sessions(canonical_trends()))
    raw = es.fetch_day(dict(BASE_SECRET), WAKE_DATE)
    assert len(calls) == 1
    assert {k: calls[0][k] for k in FULL_PARAMS} == FULL_PARAMS
    # the whole response — sessions included — is what transform/the archive receive
    assert raw["trends"]["days"][0]["sessions"][0]["timeseries"]["tempBedC"]


def test_the_401_retry_is_the_only_second_request_and_is_also_fuller(monkeypatch):
    calls = []

    def fake(p, t, params=None):
        calls.append(params)
        if len(calls) == 1:
            raise _http_error(401)
        return canonical_trends()

    monkeypatch.setattr(es, "api_get", fake)
    monkeypatch.setattr(es, "login", lambda e, p: {"access_token": "tok-fresh", "refresh_token": "r", "user_id": "u"})
    monkeypatch.setattr(es, "save_secret", lambda s: None)
    es.fetch_day(dict(BASE_SECRET), WAKE_DATE)
    assert len(calls) == 2
    assert all({k: c[k] for k in FULL_PARAMS} == FULL_PARAMS for c in calls)


# The fields only the session block can produce (#6670 normalization). Everything else the
# parser writes must be identical with or without sessions.
SESSION_ONLY_FIELDS = {"vendor_session_count"}


def _assert_sessions_only_add(a, b):
    assert a is not None and b is not None
    assert {k: b[k] for k in a} == a  # nothing the plain call yields changes
    assert set(b) - set(a) <= SESSION_ONLY_FIELDS | MAIN_SESSION_FIELDS


def test_the_parsed_record_is_unchanged_by_the_session_block_except_for_session_fields():
    plain = canonical_trends(canonical_day(day="2026-05-09"), canonical_day())
    full = with_sessions(plain)
    for day in ("2026-05-09", WAKE_DATE):
        _assert_sessions_only_add(es.parse_trends_for_date(plain, day, "left"), es.parse_trends_for_date(full, day, "left"))


def test_transform_output_is_unchanged_by_the_session_block_except_for_session_fields():
    plain = {"trends": canonical_trends(), "bed_side": "left", "tz": "America/Los_Angeles"}
    full = dict(plain, trends=with_sessions(plain["trends"]))
    (a,), (b,) = es.transform(plain, WAKE_DATE), es.transform(full, WAKE_DATE)
    _assert_sessions_only_add(a, b)


# ── Pod 6 does not report tosses: absence with a reason, never a fabricated 0 ──


def _day_with(tnt, series):
    day = canonical_day(tnt=tnt)
    session = synthetic_session()
    session["timeseries"]["tnt"] = series
    day["sessions"] = [session]
    return canonical_trends(day)


def test_a_zero_with_an_empty_series_is_stored_as_absent_with_a_reason():
    rec = es.parse_trends_for_date(_day_with(0, []), WAKE_DATE, "left")
    assert "toss_turn_count" not in rec
    assert "did not report tosses" in rec["toss_turn_count_omitted_reason"]
    assert rec["sleep_score"] is not None  # the rest of the night is untouched


def test_a_reported_count_is_stored_as_sent():
    rec = es.parse_trends_for_date(_day_with(31, [["2026-05-10T07:00:00.000Z", 2]]), WAKE_DATE, "left")
    assert rec["toss_turn_count"] == 31.0
    assert "toss_turn_count_omitted_reason" not in rec


def test_a_zero_with_a_non_empty_series_is_a_measured_zero():
    rec = es.parse_trends_for_date(_day_with(0, [["2026-05-10T07:00:00.000Z", 0]]), WAKE_DATE, "left")
    assert rec["toss_turn_count"] == 0.0
    assert "toss_turn_count_omitted_reason" not in rec


def test_without_a_sessions_block_the_vendor_zero_is_kept_as_sent():
    rec = es.parse_trends_for_date(canonical_trends(canonical_day(tnt=0)), WAKE_DATE, "left")
    assert rec["toss_turn_count"] == 0.0


# ── #6670 normalization: night-level fields from the fuller response ──

MAIN_SESSION_FIELDS = {
    "device_id",
    "awake_before_sleep_min",
    "awake_after_sleep_min",
    "out_of_bed_min",
    "short_awake_count",
    "bed_temp_c_avg",
    "bed_temp_c_min",
    "bed_temp_c_max",
    "room_temp_c_avg",
    "room_temp_c_min",
    "room_temp_c_max",
    "hr_min_5m",
    "rmssd_median",
}


def _full_day(**overrides):
    day = canonical_day(
        snoreDuration=4050,
        heavySnoreDuration=150,
        snorePercent=20,
        heavySnorePercent=1,
        wasoDuration=540,
        wakeupCount=2,
        mainSessionId="s-1",
        sleepQualityScore={
            **canonical_day()["sleepQualityScore"],
            "total": 83,
            "sleepDebt": {"dailySleepDebtSeconds": 600, "baselineSleepDurationSeconds": 27000, "isCalibrating": False},
        },
        sleepRoutineScore={**canonical_day()["sleepRoutineScore"], "total": 88, "latencyOutSeconds": {"current": 60}},
    )
    session = synthetic_session()
    session["stageSummary"].update(awakeBeforeSleepDuration=600, awakeAfterSleepDuration=60, outDuration=1200)
    session["timeseries"]["tempBedC"] = [["t1", 25.0], ["t2", 27.0], ["t3", 26.0]]
    session["timeseries"]["tempRoomC"] = [["t1", 18.0], ["t2", 17.0]]
    session["timeseries"]["rmssd"] = [["t1", 40.0], ["t2", 503.0], ["t3", 44.0]]  # an artifact epoch
    day["sessions"] = [session]
    day.update(overrides)
    return day


def test_every_night_level_field_is_derived_by_hand():
    rec = es.parse_trends_for_date(canonical_trends(_full_day()), WAKE_DATE, "left")
    expected = {
        "snore_minutes": 67.5,  # 4050 / 60
        "heavy_snore_minutes": 2.5,  # 150 / 60
        "snore_pct": 20,
        "heavy_snore_pct": 1,
        "vendor_waso_minutes": 9.0,  # 540 / 60
        "wakeup_count": 2,
        "sleep_debt_minutes": 10.0,  # 600 / 60
        "sleep_debt_baseline_hours": 7.5,  # 27000 / 3600
        "sleep_debt_calibrating": False,
        "vendor_sleep_quality_score": 83,
        "vendor_sleep_routine_score": 88,
        "latency_out_min": 1.0,
        "vendor_session_count": 1,
        "device_id": "dev-a",
        "awake_before_sleep_min": 10.0,
        "awake_after_sleep_min": 1.0,
        "out_of_bed_min": 20.0,
        "short_awake_count": 1,
        "bed_temp_c_avg": 26.0,  # (25 + 27 + 26) / 3
        "bed_temp_c_min": 25.0,
        "bed_temp_c_max": 27.0,
        "room_temp_c_avg": 17.5,
        "room_temp_c_min": 17.0,
        "room_temp_c_max": 18.0,
        "hr_min_5m": 54.0,
        "rmssd_median": 44.0,  # median, so the 503 artifact does not move it
    }
    assert {k: rec.get(k) for k in expected} == expected


def test_the_main_session_is_never_guessed():
    # no mainSessionId -> no session fields, even with one session present
    rec = es.parse_trends_for_date(canonical_trends(_full_day(mainSessionId=None)), WAKE_DATE, "left")
    assert not (MAIN_SESSION_FIELDS & set(rec))
    # a mainSessionId that names no returned session -> same
    rec = es.parse_trends_for_date(canonical_trends(_full_day(mainSessionId="other")), WAKE_DATE, "left")
    assert not (MAIN_SESSION_FIELDS & set(rec))


def test_a_measured_zero_is_kept_and_a_missing_input_is_absent():
    day = _full_day(snoreDuration=0, wakeupCount=0)
    del day["heavySnoreDuration"]
    day["sessions"][0]["timeseries"]["tempBedC"] = []
    rec = es.parse_trends_for_date(canonical_trends(day), WAKE_DATE, "left")
    assert rec["snore_minutes"] == 0.0 and rec["wakeup_count"] == 0
    assert "heavy_snore_minutes" not in rec
    assert not {"bed_temp_c_avg", "bed_temp_c_min", "bed_temp_c_max"} & set(rec)


def test_new_fields_never_override_an_existing_parser_field():
    rec = es.parse_trends_for_date(canonical_trends(_full_day()), WAKE_DATE, "left")
    base = es.parse_trends_for_date(canonical_trends(canonical_day()), WAKE_DATE, "left")
    for k, v in base.items():
        assert rec[k] == v


def test_every_new_field_is_owner_only():
    from privacy.field_tiers import TIER_OWNER_ONLY, tier_of

    rec = es.parse_trends_for_date(canonical_trends(_full_day()), WAKE_DATE, "left")
    base = es.parse_trends_for_date(canonical_trends(canonical_day()), WAKE_DATE, "left")
    new = set(rec) - set(base) | {"snore_minutes", "heavy_snore_minutes", "snore_pct", "heavy_snore_pct"}
    assert new, "fixture produced no new fields"
    assert {f: tier_of("eightsleep", f) for f in new} == {f: TIER_OWNER_ONLY for f in new}
