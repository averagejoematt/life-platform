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
    lines = [ln for ln in SRC.splitlines() if "strava.com" in ln and not ln.lstrip().startswith(("#", "STRAVA_"))]
    assert not [ln for ln in lines if re.search(r"https://[^\"']*strava\.com", ln) and "docstring" not in ln], lines


def test_oauth_refresh_stays_on_token_endpoint():
    assert sl.STRAVA_OAUTH_TOKEN_URL == "https://www.strava.com/oauth/token"
