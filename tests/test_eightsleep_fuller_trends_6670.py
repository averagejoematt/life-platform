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


def test_the_parsed_record_is_identical_with_and_without_sessions():
    plain = canonical_trends(canonical_day(day="2026-05-09"), canonical_day())
    full = with_sessions(plain)
    for day in ("2026-05-09", WAKE_DATE):
        a = es.parse_trends_for_date(plain, day, "left")
        b = es.parse_trends_for_date(full, day, "left")
        assert a is not None and a == b


def test_transform_output_is_unchanged_by_the_session_block():
    plain = {"trends": canonical_trends(), "bed_side": "left", "tz": "America/Los_Angeles"}
    full = dict(plain, trends=with_sessions(plain["trends"]))
    assert es.transform(plain, WAKE_DATE) == es.transform(full, WAKE_DATE)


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
