"""snapshot_age.py — how old the homepage's static snapshot is, judged without a model (#6654).

The v9 homepage is a static Astro build rebuilt once a day from a live snapshot
(`.github/workflows/web-preview-deploy.yml`, `scripts/publish_snapshot.py`). The page
prints when that snapshot was taken and carries the instant machine-readably:

    <p class="ed-dataline ed-stamp" data-snapshot-at="2026-12-13T15:36:08Z">Snapshot taken …</p>

(`www/src/lib/editorial.js::snapshotStamp`, from the manifest's `generated_at` — the
snapshot's only clock). This module reads that instant and judges its age. Two callers:

  * `qa_check_snapshot_age` — the nightly deterministic check: FAIL when the daily
    rebuild did not land (failed, deferred or rolled back);
  * `reader_truth_rulings.is_snapshot_lag_beside_live_payload` — a one-day lag between a
    FRESH snapshot and the live API is the static design, not a contradiction.

Both use ONE threshold, so "fresh" means the same thing to the alarm and to the ruling.

Leaf module: stdlib plus common.pacific_time's ISO parser; imports nothing from the operational package (the ruling
ledger imports it, and must stay importable anywhere).
"""

import re
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime

# ── THE THRESHOLD, derived (not tuned) ────────────────────────────────────────
# The rebuild is `cron: "30 15 * * *"` (15:30 UTC daily). The snapshot is taken a
# couple of minutes into the run and the root sync lands ~2-3 minutes after it
# (2026-12-13: run created 15:33:45Z, root `Last-Modified` 15:36:08Z). So on a
# healthy schedule two consecutive snapshots are 24 h apart, plus the difference
# between the two runs' start delays. Measured over the 30 scheduled runs
# 2026-11-14 → 2026-12-13 (`gh run list --workflow web-preview-deploy.yml --event
# schedule`), run creation ranged 15:32:44Z → 15:40:00Z: a jitter of ~7 minutes.
#
#   healthy maximum age  = 24 h + jitter (+ the minutes until the next sync lands)
#                        ≈ 24 h 10 min
#   threshold            = 24 h + 2 h margin = 26 h  (the margin is >10x the
#                          measured jitter, so a slow GitHub scheduler cannot trip it)
#
# A missed or rolled-back rebuild always crosses it by the nightly qa-smoke run
# (19:3x UTC): the newest snapshot is then yesterday's, ~28 h old. (A rolled-back
# root serves the PREVIOUS green build, whose stamp is that build's — the 2026-12-07
# rollback served the 12-06 snapshot on Day 93.) Age exactly AT the threshold is
# still fresh: the check fails only when the snapshot is OLDER than it.
SNAPSHOT_MAX_AGE = timedelta(hours=26)

# A stamp more than this far in the FUTURE of the judging clock is not a time this
# page can have been built at (the build runner's clock and the Lambda's are both
# NTP-synced; minutes of skew are tolerated, more is a malformed stamp).
FUTURE_TOLERANCE = timedelta(minutes=10)

# The machine-readable stamp. Matched on the page's own attribute, never on prose.
STAMP_ATTR = "data-snapshot-at"
_STAMP_RE = re.compile(r'\bdata-snapshot-at="([^"]*)"')


# A zone suffix ("Z", "+00:00", "-0800"). parse_iso_utc reads a naive stamp as UTC; this page's stamp is always
# written with a zone, so one without is malformed rather than silently UTC.
_ZONE_SUFFIX_RE = re.compile(r"(?:[Zz]|[+-]\d{2}:?\d{2})$")


def parse_instant(value):
    """An aware UTC datetime for an ISO instant WITH a zone ("…Z" / "…+00:00"), else None.
    Parsed by THE ISO parser (common.pacific_time.parse_iso_utc, #1964/#3609)."""
    from common.pacific_time import parse_iso_utc

    if not isinstance(value, str) or not _ZONE_SUFFIX_RE.search(value.strip()):
        return None  # an instant without a zone is not a time
    dt = parse_iso_utc(value.strip())
    return dt.astimezone(timezone.utc) if dt is not None and dt.tzinfo is not None else None


def stamp_value(html):
    """The raw `data-snapshot-at` value on a page, or None when the page carries no stamp."""
    m = _STAMP_RE.search(html or "")
    return m.group(1) if m else None


def parse_last_modified(value):
    """The `Last-Modified` header (RFC 7231 date) as an aware UTC datetime, else None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None or dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def snapshot_age(instant, now):
    """`now - instant` as a timedelta, or None when either is missing."""
    if instant is None or now is None:
        return None
    return now.astimezone(timezone.utc) - instant


def is_fresh(instant, now):
    """True / False / None — the ONE freshness test the check and the ruling share.

    None when the instant is unknown (or stamped implausibly in the future): a caller
    that cannot tell must not act as if the snapshot were fresh."""
    age = snapshot_age(instant, now)
    if age is None or age < -FUTURE_TOLERANCE:
        return None
    return age <= SNAPSHOT_MAX_AGE


def _hours(age):
    return f"{age.total_seconds() / 3600:.1f} h"


def assess_snapshot_age(stamp, last_modified, now):
    """The nightly verdict, pure: {"state": "ok"|"fail"|"warn", "message", "age", "source"}.

    `stamp` is the page's raw `data-snapshot-at` value (None when the page has none),
    `last_modified` the response header, `now` an aware datetime.

    * the stamp parses → judged on it: OLDER than SNAPSHOT_MAX_AGE → fail.
    * a stamp that does not parse, or one in the future → warn (a defect to name, not
      evidence that the rebuild failed).
    * no stamp → judged on `Last-Modified` (the root sync's time) and capped at WARN: it
      is not the snapshot's clock, and a rollback (an S3 → S3 copy) resets it, so it
      can never prove the rebuild failed. This is also what makes the deploy order
      safe: before the stamped page is live the check reads the header and stays
      green on a healthy site. Neither readable → warn.
    """
    limit = _hours(SNAPSHOT_MAX_AGE)
    if stamp is not None:
        instant = parse_instant(stamp)
        if instant is None:
            return {
                "state": "warn",
                "age": None,
                "source": "stamp",
                "message": f"the homepage's {STAMP_ATTR} stamp {stamp[:40]!r} does not parse — age not judged",
            }
        age = snapshot_age(instant, now)
        at = instant.strftime("%Y-%m-%dT%H:%M:%SZ")
        if age < -FUTURE_TOLERANCE:
            return {
                "state": "warn",
                "age": age,
                "source": "stamp",
                "message": f"the homepage's snapshot stamp {at} is in the future — age not judged",
            }
        if age > SNAPSHOT_MAX_AGE:
            return {
                "state": "fail",
                "age": age,
                "source": "stamp",
                "message": f"the homepage snapshot is {_hours(age)} old (taken {at}, limit {limit}): "
                "the daily rebuild did not land (failed, deferred or rolled back)",
            }
        return {
            "state": "ok",
            "age": age,
            "source": "stamp",
            "message": f"the homepage snapshot is {_hours(age)} old (taken {at}, limit {limit})",
        }
    lm = parse_last_modified(last_modified)
    if lm is None:
        return {
            "state": "warn",
            "age": None,
            "source": None,
            "message": f"the homepage carries no {STAMP_ATTR} stamp and no readable Last-Modified — age not judged",
        }
    age = snapshot_age(lm, now)
    base = f"the homepage carries no {STAMP_ATTR} stamp; its Last-Modified is {_hours(age)} old (limit {limit})"
    if age > SNAPSHOT_MAX_AGE:
        return {
            "state": "warn",
            "age": age,
            "source": "last-modified",
            "message": f"{base} — the rebuild may not have landed (not proven: Last-Modified is the sync time)",
        }
    return {"state": "ok", "age": age, "source": "last-modified", "message": f"{base} (fallback: Last-Modified cannot see a rollback)"}
