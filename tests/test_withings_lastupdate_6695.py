"""#6695: the daily Withings run also asks what changed since the last runs (`lastupdate`).

#6679 found three weigh-ins Withings attributed to the account months after they were
taken. The daily run only asked for groups by measurement date over the last few days, so
nothing ever fetched them again. These tests pin the request and the path a late group
takes to the store: a group dated outside the date window but modified after it was stored
is named by `modified_days`, fetched for its own day only, and transformed into a record.
"""

import datetime as dt
import json
import os
import sys
import urllib.parse
from unittest.mock import MagicMock, patch

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "lambdas", "ingestion"))

for _k, _v in {
    "S3_BUCKET": "test-bucket",
    "TABLE_NAME": "life-platform",
    "USER_ID": "matthew",
    "AWS_DEFAULT_REGION": "us-west-2",
    "AWS_REGION": "us-west-2",
}.items():
    os.environ.setdefault(_k, _v)

from ingestion import withings_lambda  # noqa: E402

UTC = dt.timezone.utc
OLD_DAY = "2025-12-31"
OLD_TS = int(dt.datetime(2025, 12, 31, 15, 0, tzinfo=UTC).timestamp())


def _secret():
    return {"client_id": "cid", "client_secret": "cs", "refresh_token": "r", "access_token": "a"}


def _grp(ts, modified, weight_g=80000):
    return {"date": ts, "created": modified, "modified": modified, "attrib": 0, "measures": [{"type": 1, "value": weight_g, "unit": -3}]}


class _Recorder:
    """Fake urlopen: records each getmeas form and answers from a list of bodies."""

    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.params = []

    def __call__(self, req, timeout=30):
        self.params.append(dict(urllib.parse.parse_qsl(req.data.decode())))
        body = self.bodies.pop(0) if self.bodies else {"measuregrps": []}
        cm = MagicMock()
        cm.__enter__.return_value.read.return_value = json.dumps({"status": 0, "body": body}).encode()
        cm.__enter__.return_value.headers = {}
        cm.__enter__.return_value.status = 200
        return cm


class _Table:
    def __init__(self, items):
        self.items = items
        self.keys = []

    def query(self, KeyConditionExpression, **_):
        # Key("pk").eq(..) & Key("sk").eq(..) -> the sk value is the second operand's value.
        sk = KeyConditionExpression.get_expression()["values"][1].get_expression()["values"][1]
        self.keys.append(sk)
        item = self.items.get(sk)
        return {"Items": [item] if item is not None else []}


@pytest.fixture(autouse=True)
def _reset():
    for cache in (withings_lambda._range_cache,):
        cache["window"] = None
        cache["by_date"] = {}
    withings_lambda._secret_cache["secret"] = _secret()
    yield
    withings_lambda._range_cache["window"] = None
    withings_lambda._range_cache["by_date"] = {}
    withings_lambda._secret_cache["secret"] = None


def test_the_daily_run_wires_the_lastupdate_discovery():
    assert withings_lambda._config.extra_dates_fn is withings_lambda.modified_days


def test_modified_days_asks_by_lastupdate_over_a_fixed_lookback_not_the_whole_history():
    now = dt.datetime.now(UTC)
    rec = _Recorder([{"measuregrps": []}])
    with patch("urllib.request.urlopen", side_effect=rec):
        assert withings_lambda.modified_days(_Table({}), now.date()) == []
    (params,) = rec.params
    assert params["action"] == "getmeas"
    assert "startdate" not in params and "enddate" not in params
    since = int(params["lastupdate"])
    hours = withings_lambda.LASTUPDATE_LOOKBACK_HOURS
    assert abs((now.timestamp() - since) - hours * 3600) < 120


def test_a_group_filed_late_against_an_old_date_is_named_and_written():
    """The acceptance case: dated outside the window, modified after it was stored."""
    changed = int(dt.datetime.now(UTC).timestamp()) - 3600
    table = _Table({f"DATE#{OLD_DAY}": {"captured_at": "2026-02-21T10:00:00+00:00"}})
    rec = _Recorder([{"measuregrps": [_grp(OLD_TS, changed)]}, {"measuregrps": [_grp(OLD_TS, changed)]}])
    with patch("urllib.request.urlopen", side_effect=rec):
        days = withings_lambda.modified_days(table, dt.datetime.now(UTC).date())
        assert days == [OLD_DAY]
        raw = withings_lambda.fetch_day(_secret(), OLD_DAY)

    # The old day is fetched on its own: one day, never a range reaching back to it from today.
    day_call = rec.params[1]
    assert int(day_call["startdate"]) == int(dt.datetime(2025, 12, 31, tzinfo=UTC).timestamp())
    assert int(day_call["enddate"]) == int(dt.datetime(2026, 1, 1, tzinfo=UTC).timestamp())

    records = withings_lambda.transform(raw, OLD_DAY)
    assert len(records) == 1 and records[0]["date"] == OLD_DAY
    assert any("weight" in k for k in records[0])


def test_a_day_stored_after_its_newest_change_is_not_refetched():
    changed = int(dt.datetime(2026, 4, 1, 15, 38, tzinfo=UTC).timestamp())
    table = _Table({f"DATE#{OLD_DAY}": {"captured_at": "2026-12-15T20:00:00+00:00"}})
    rec = _Recorder([{"measuregrps": [_grp(OLD_TS, changed)]}])
    with patch("urllib.request.urlopen", side_effect=rec):
        assert withings_lambda.modified_days(table, dt.datetime.now(UTC).date()) == []


def test_a_day_with_no_stored_record_is_named():
    changed = int(dt.datetime.now(UTC).timestamp()) - 60
    rec = _Recorder([{"measuregrps": [_grp(OLD_TS, changed)]}])
    with patch("urllib.request.urlopen", side_effect=rec):
        assert withings_lambda.modified_days(_Table({}), dt.datetime.now(UTC).date()) == [OLD_DAY]


def test_getmeas_follows_more_and_offset_pages():
    changed = int(dt.datetime.now(UTC).timestamp()) - 60
    second = OLD_TS + 86400 * 5
    rec = _Recorder(
        [
            {"measuregrps": [_grp(OLD_TS, changed)], "more": 1, "offset": 1},
            {"measuregrps": [_grp(second, changed)], "more": 0},
        ]
    )
    with patch("urllib.request.urlopen", side_effect=rec):
        days = withings_lambda.modified_days(_Table({}), dt.datetime.now(UTC).date())
    assert days == [OLD_DAY, "2026-01-05"]
    assert "offset" not in rec.params[0] and rec.params[1]["offset"] == "1"


def test_named_days_are_capped_per_run():
    changed = int(dt.datetime.now(UTC).timestamp()) - 60
    groups = [_grp(OLD_TS - 86400 * i, changed) for i in range(30)]
    rec = _Recorder([{"measuregrps": groups}])
    with patch("urllib.request.urlopen", side_effect=rec):
        days = withings_lambda.modified_days(_Table({}), dt.datetime.now(UTC).date())
    assert len(days) == withings_lambda.LASTUPDATE_MAX_DAYS_PER_RUN
    assert days == sorted(days)  # oldest first


def test_in_window_dates_still_share_one_range_call():
    now = dt.datetime.now(UTC)
    d1 = (now - dt.timedelta(days=1)).strftime("%Y-%m-%d")
    d2 = (now - dt.timedelta(days=2)).strftime("%Y-%m-%d")
    ts1 = int((now - dt.timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0).timestamp())
    rec = _Recorder([{"measuregrps": [_grp(ts1, ts1)]}])
    with patch("urllib.request.urlopen", side_effect=rec):
        assert withings_lambda.fetch_day(_secret(), d1) is not None
        assert withings_lambda.fetch_day(_secret(), d2) is None
    assert len(rec.params) == 1
