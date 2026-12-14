"""tests/test_public_brief_absent_coach_6564.py - the glucose coach steps out of the public brief while its CGM is dark (#6564).

Owner ruling 2026-12-10: no recent CGM data -> the glucose coach is absent from the public brief (no model call, no held row,
no stamp entry, not served, not expected by the dead-man); it returns on its own when the sensor is live again. "Dark" is the
registry-derived liveness `/api/source_freshness` serves (health.instrument_presence) - no day count lives in the brief.
Synthetic values only.
"""

import json
import os
import sys

os.environ.setdefault("TABLE_NAME", "life-platform-test")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "FAKE")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "FAKE")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("CONTENT_FILTER_JSON", json.dumps({"blocked_vices": [], "blocked_vice_keywords": ["fixtureblockedword"]}))

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
sys.path.insert(0, os.path.join(_REPO, "tests"))

from coach import persona_registry, public_brief as PB  # noqa: E402
from health import instrument_presence as IP  # noqa: E402
from test_public_brief import Table, _series, tolerance_for  # noqa: E402
from web import site_api_coach_brief as SB  # noqa: E402

GLUCOSE = "glucose_coach"
CYCLE = "2026-11-16"


def _sentinel(dark: bool) -> dict:
    row = {"key": "cgm", "label": "CGM (glucose)", "last_seen": "2026-08-27" if dark else "2026-11-15", "dark": dark}
    return {"pk": IP.USER_PREFIX + "apple_health", "sk": IP.DATATYPE_LIVENESS_SK, "datatypes": [row]}


def _run(dark: bool):
    calls = []

    def invoke(*a, **k):
        calls.append(1)
        return {"text": "not json", "usage": {}}

    table = Table([_sentinel(dark)])
    series = {
        "blood_glucose_avg": _series("2026-10-19", 28, 95.0, 0.0),
        "blood_glucose_std_dev": _series("2026-10-19", 28, 12.0, 0.0),
        "total_calories_kcal": _series("2026-10-19", 28, 2100.0, 0.0),
    }
    personas = {GLUCOSE: persona_registry.personas()[GLUCOSE]}
    out = PB.run(
        table,
        today=CYCLE,
        invoke=invoke,
        allow=lambda f: True,
        readings=lambda m, s, e: [(d, v) for d, v in series.get(m, []) if s <= d <= e],
        tolerance_for=tolerance_for,
        personas=personas,
    )
    return out, calls, table


def test_dark_cgm_the_coach_is_absent_with_no_call_and_no_row():
    out, calls, table = _run(dark=True)
    assert GLUCOSE not in out["results"]
    assert calls == []
    assert not table.puts


def test_live_cgm_the_coach_is_briefed():
    out, calls, _t = _run(dark=False)
    assert GLUCOSE in out["results"]
    assert calls  # the model was asked: the coach returned with the data


def test_brief_coaches_filters_only_the_absent_coach():
    everyone = PB.brief_coaches()
    assert GLUCOSE in everyone
    assert PB.brief_coaches(absent=PB.absent_brief_coaches(Table([_sentinel(True)]))) == [c for c in everyone if c != GLUCOSE]
    assert PB.brief_coaches(absent=PB.absent_brief_coaches(Table([_sentinel(False)]))) == everyone


def test_an_unreadable_sentinel_fails_open():
    class Boom:
        def get_item(self, **_k):
            raise RuntimeError("ddb down")

        query = get_item

    assert GLUCOSE in PB.brief_coaches(absent=PB.absent_brief_coaches(Boom()))


def test_the_serve_route_404s_the_absent_coach_and_serves_the_live_one():
    ev = {"queryStringParameters": {"coach": GLUCOSE}}
    assert SB.handle_coach_brief(ev, table=Table([_sentinel(True)]), live=True, today=CYCLE)["statusCode"] == 404
    assert SB.handle_coach_brief(ev, table=Table([_sentinel(False)]), live=True, today=CYCLE)["statusCode"] == 200
