"""qa_check_snapshot_age.py — the homepage snapshot-age check's wrap half, own module (#6654).

The v9 homepage is a static build rebuilt each morning (15:30 UTC) from a live
snapshot. When that rebuild fails, is deferred, or is rolled back by the visual gate,
the page keeps serving an older snapshot and nothing said so: on 2026-12-07 the root
served the 12-06 build on Day 93, and the only signal was the AI judge's WARN.

This check reads the instant the page says its snapshot was taken (the
`data-snapshot-at` stamp; `Last-Modified` as a fallback that can only ever WARN) and
FAILS when it is older than a healthy daily rebuild can ever be. Judging is pure
(`operational/snapshot_age`, where the threshold is derived); this module only wraps.

It reads the `/` surface the Reader Truth fetch already made (ONE fetch of the page
per run — the same instant the reader-truth ruling ledger adjudicates with), and runs
from `check_reader_truth` beside the other deterministic passes: zero AI tokens, so
never budget-paused and run on the deploy-triggered invocation too. CONTENT_TRUTH
partition (ADR-147): a stale snapshot is not evidence against the deploy in flight,
and reverting code cannot rebuild the site, so this check may never revert a deploy;
it reports through the same qa-smoke-failures path as its siblings. Fail-soft when
`/` was not fetched. Lives outside qa_smoke_lambda (at the size ceiling, #1665) —
the qa_check_as_of idiom.
"""

from datetime import datetime, timezone

from operational import snapshot_age
from operational.qa_check import CONTENT_TRUTH, Check

HOME_PATH = "/"


def home_snapshot_fields(path, body, headers):
    """The fields the Reader Truth fetch records on the `/` surface: the raw stamp and the
    Last-Modified header. Empty for every other surface. Never raises (a stub response
    with no headers simply has no Last-Modified)."""
    if path != HOME_PATH:
        return {}
    try:
        last_modified = headers.get("Last-Modified") if headers is not None else None
    except Exception:  # noqa: BLE001 — a header read must never cost the surface
        last_modified = None
    stamp = snapshot_age.stamp_value(body)
    return {"snapshot_stamp": stamp, "last_modified": last_modified, "snapshot_at": snapshot_age.parse_instant(stamp)}


def check_snapshot_age(surfaces, now=None):
    check = Check("reader_truth:snapshot_age", "Reader Truth", CONTENT_TRUTH)
    home = next((s for s in surfaces or () if s.get("path") == HOME_PATH), None)
    if home is None:
        return [check.warn("/ was not fetched — snapshot age not judged this run (fail-soft)")]
    verdict = snapshot_age.assess_snapshot_age(home.get("snapshot_stamp"), home.get("last_modified"), now or datetime.now(timezone.utc))
    if verdict["state"] == "fail":
        return [check.fail(verdict["message"])]
    if verdict["state"] == "warn":
        return [check.warn(verdict["message"])]
    return [check.ok(verdict["message"])]
