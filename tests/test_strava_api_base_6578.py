"""#6578 — Strava's REST base moves to https://api-v3.strava.com on 2027-01-04; pin the host."""

import os
import re
from datetime import datetime, timezone
from pathlib import Path

for _k, _v in {
    "S3_BUCKET": "test-bucket",
    "TABLE_NAME": "life-platform",
    "USER_ID": "matthew",
    "AWS_DEFAULT_REGION": "us-west-2",
    "AWS_REGION": "us-west-2",
}.items():
    os.environ.setdefault(_k, _v)

from ingestion import strava_lambda as sl  # noqa: E402

SRC = Path(sl.__file__).read_text()


def test_base_before_and_after_switch():
    before = datetime(2027, 1, 3, 23, 59, tzinfo=timezone.utc)
    after = datetime(2027, 1, 4, 0, 0, tzinfo=timezone.utc)
    assert sl.strava_api_base(before) == "https://www.strava.com/api/v3"
    assert sl.strava_api_base(after) == "https://api-v3.strava.com"


def test_urls_are_built_from_the_one_constant(monkeypatch):
    seen = []
    monkeypatch.setattr(sl, "strava_api_base", lambda now=None: "https://api-v3.strava.com")
    monkeypatch.setattr(sl, "_strava_get", lambda url, secret: (seen.append(url) or [], secret))
    sl._fetch_activities_in_range({}, 1, 2)
    sl._fetch_activity_zones("9", {})
    sl._fetch_activity_streams("9", {})
    assert len(seen) == 3 and all(u.startswith("https://api-v3.strava.com/") for u in seen)


def test_no_hardcoded_strava_host_outside_constants():
    host = re.compile(r"https://[^\"' ]*strava\.com")
    offenders = [ln for ln in SRC.splitlines() if host.search(ln) and not ln.lstrip().startswith(("#", "STRAVA_"))]
    assert not offenders, offenders


def test_oauth_refresh_stays_on_token_endpoint():
    assert sl.STRAVA_OAUTH_TOKEN_URL == "https://www.strava.com/oauth/token"


# --- fallback to the legacy base (coordinator ruling): new host only, 404 / URLError only ---
import urllib.error  # noqa: E402

_NEW = "https://api-v3.strava.com/athlete/activities"
_OLD = "https://www.strava.com/api/v3/athlete/activities"
_SECRET = {"access_token": "t", "expires_at": 4102444800}


def _run(monkeypatch, url, failures):
    calls = []

    def fake_open(u, secret):
        calls.append(u)
        if u in failures:
            raise failures[u]
        return {"ok": u}

    monkeypatch.setattr(sl, "_strava_open", fake_open)
    return calls


def _http(code):
    return urllib.error.HTTPError("u", code, "x", {}, None)


def test_new_host_404_retries_on_legacy(monkeypatch):
    calls = _run(monkeypatch, _NEW, {_NEW: _http(404)})
    data, _ = sl._strava_get(_NEW, dict(_SECRET))
    assert calls == [_NEW, _OLD] and data == {"ok": _OLD}


def test_new_host_urlerror_retries_on_legacy(monkeypatch):
    warned = []
    monkeypatch.setattr(sl.logger, "warning", lambda msg, *a, **k: warned.append(msg % a if a else msg))
    calls = _run(monkeypatch, _NEW, {_NEW: urllib.error.URLError("dns")})
    data, _ = sl._strava_get(_NEW, dict(_SECRET))
    assert calls == [_NEW, _OLD] and data == {"ok": _OLD}
    assert any("STRAVA-NEW-BASE-FALLBACK" in w for w in warned)


def test_real_errors_are_not_retried_on_legacy(monkeypatch):
    for code in (401, 429, 500, 503):
        calls = _run(monkeypatch, _NEW, {_NEW: _http(code)})
        try:
            sl._strava_get(_NEW, dict(_SECRET))
            raise AssertionError("expected HTTPError")
        except urllib.error.HTTPError as e:
            assert e.code == code
        assert calls == [_NEW]


def test_pre_cutover_legacy_only_no_fallback(monkeypatch):
    calls = _run(monkeypatch, _OLD, {_OLD: _http(404)})
    try:
        sl._strava_get(_OLD, dict(_SECRET))
        raise AssertionError("expected HTTPError")
    except urllib.error.HTTPError:
        pass
    assert calls == [_OLD]
