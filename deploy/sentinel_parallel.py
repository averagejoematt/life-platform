#!/usr/bin/env python3
"""
deploy/sentinel_parallel.py — the parallel week between the drift sentinel's two homes
(#6349). TEMPORARY: this module is deleted by the cut-over that removes the sentinel
step from `.github/workflows/remediation-agent.yml`.

WHY IT EXISTS
─────────────
The sentinel ran only as a step inside the remediation workflow. That workflow is due to
be retired, and retiring it as written would end the only scheduled check of the backup
configuration (raw/ replication, the bucket-policy delete-protection Deny, the S3
lifecycle rules). `.github/workflows/drift-sentinel.yml` is the sentinel's own home. The
owner's rule is that the old step is not removed until the replacement has been verified
independently, so for one week both run on the same days and their reports are compared.

TWO THINGS LIVE HERE
────────────────────
1. THE REPORT LANE. Both runs call `drift_sentinel.persist()`. Without a lane the second
   run of the day would overwrite `drift-log/{date}.json` and `drift-log/latest.json`,
   and no comparison would be possible. `DRIFT_REPORT_LANE=standalone` (set only by
   `drift-sentinel.yml`) moves that run's two keys under `drift-log/standalone/`. With
   the variable unset the keys are exactly what they were, so the remediation step's
   report — the one `remediation/drift_report.py` and the cadence dead-man read — is
   untouched. The lane sits inside `drift-log/*`, which the remediation role can already
   write and read (infra/iam/github-actions-remediation-role.permissions.json, `S3Log` /
   `S3Read`); no IAM change.

   A lane name that is not a plain slug raises. `persist()` reports that as a failed
   write and writes NOTHING: a misconfigured lane must never fall back to the canonical
   keys, because that is the overwrite this module exists to prevent.

2. THE COMPARISON. One read-only command:

       python3 deploy/sentinel_parallel.py --date 2026-11-30

   reads the two reports for that day and prints, check by check, whether the check sets
   and the verdicts (`status`) match. Exit 0 = match, 1 = mismatch, 2 = a report is
   missing or unreadable (never reported as a match). Only verdicts are compared: the
   two runs are hours apart, so details such as counts and timestamps differ by design,
   and a real change in between (a deploy, a new CodeQL alert) is a true difference that
   a person reads, not noise to filter.

   Output is check names and verdict words only — the same words the sentinel already
   prints to its own log — so it is safe in a public workflow log. The reports
   themselves are never uploaded as a workflow artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone

CANONICAL_PREFIX = "drift-log/"
LANE_ENV = "DRIFT_REPORT_LANE"
STANDALONE_LANE = "standalone"

# One path segment, nothing that could climb out of drift-log/ or name a dated record.
_LANE_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def report_prefix(lane=None):
    """`drift-log/` for the canonical report, `drift-log/<lane>/` for a parallel one.

    `lane=None` reads the environment. Raises ValueError on a lane that is not a slug."""
    if lane is None:
        lane = os.environ.get(LANE_ENV, "")
    lane = lane.strip()
    if not lane:
        return CANONICAL_PREFIX
    if not _LANE_RE.match(lane):
        raise ValueError(f"{LANE_ENV}={lane!r} is not a lane name (lowercase letters, digits, hyphens; starts with a letter)")
    return f"{CANONICAL_PREFIX}{lane}/"


def report_keys(day, lane=None):
    """The (dated, latest) S3 keys one sentinel run writes."""
    prefix = report_prefix(lane)
    return f"{prefix}{day}.json", f"{prefix}latest.json"


def verdicts(record):
    """{check name: status} for one report. A check with no status reads as `missing-status`
    so it can never compare equal to a real verdict by both sides being None."""
    checks = (record or {}).get("checks")
    if not isinstance(checks, dict):
        return {}
    return {name: (c.get("status") if isinstance(c, dict) and c.get("status") else "missing-status") for name, c in checks.items()}


def verdict_digest(record):
    """sha256 over the sorted check→verdict pairs: two reports with the same digest have
    the same check set and the same verdicts."""
    return hashlib.sha256(json.dumps(sorted(verdicts(record).items())).encode()).hexdigest()


def compare(canonical, standalone):
    """Pure. Compare two sentinel reports by check set and per-check verdict."""
    a, b = verdicts(canonical), verdicts(standalone)
    differing = {name: (a[name], b[name]) for name in sorted(set(a) & set(b)) if a[name] != b[name]}
    only_canonical = sorted(set(a) - set(b))
    only_standalone = sorted(set(b) - set(a))
    empty = not a or not b
    return {
        "match": not (differing or only_canonical or only_standalone or empty),
        "empty": empty,
        "checks": sorted(set(a) | set(b)),
        "same": sorted(name for name in set(a) & set(b) if a[name] == b[name]),
        "differing": differing,
        "only_canonical": only_canonical,
        "only_standalone": only_standalone,
        "canonical": a,
        "standalone": b,
    }


def render(day, canonical, standalone, result):
    """The comparison as printable lines: verdict words and check names only."""
    lines = [f"── drift sentinel parallel-week comparison, {day} (#6349) ──"]
    for label, rec in (("remediation step", canonical), ("standalone workflow", standalone)):
        lines.append(
            f"   {label}: overall {rec.get('status')}, {len(verdicts(rec))} checks, generated {rec.get('generated_at')}, "
            f"verdict digest {verdict_digest(rec)[:16]}"
        )
    for name in result["checks"]:
        a = result["canonical"].get(name, "ABSENT")
        b = result["standalone"].get(name, "ABSENT")
        lines.append(f"   {'same  ' if a == b else 'DIFFER'} {name}: {a} | {b}")
    if result["match"]:
        lines.append(f"MATCH: {len(result['same'])} checks, same check set, same verdict on every check.")
    else:
        parts = []
        if result["empty"]:
            parts.append("a report carries no checks")
        if result["differing"]:
            parts.append(f"{len(result['differing'])} verdict(s) differ: {', '.join(result['differing'])}")
        if result["only_canonical"]:
            parts.append(f"only in the remediation step's report: {', '.join(result['only_canonical'])}")
        if result["only_standalone"]:
            parts.append(f"only in the standalone report: {', '.join(result['only_standalone'])}")
        lines.append("MISMATCH: " + "; ".join(parts))
    return lines


def _read(s3, bucket, key):
    """(record, None) or (None, reason). A report that cannot be read is never a match."""
    try:
        rec = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode())
    except Exception as e:  # noqa: BLE001 — absent and unreadable both mean "no comparison"
        return None, f"{type(e).__name__}: {str(e)[:200]}"
    if not isinstance(rec, dict):
        return None, "not a JSON object"
    return rec, None


def run(day, s3, bucket, lane=STANDALONE_LANE, out=print):
    """Read both reports for `day` and print the comparison. Returns 0 / 1 / 2."""
    canonical_key = report_keys(day, "")[0]
    standalone_key = report_keys(day, lane)[0]
    canonical, err_a = _read(s3, bucket, canonical_key)
    standalone, err_b = _read(s3, bucket, standalone_key)
    if err_a or err_b:
        out(f"── drift sentinel parallel-week comparison, {day} (#6349) ──")
        for label, key, err in (("remediation step", canonical_key, err_a), ("standalone workflow", standalone_key, err_b)):
            out(f"   {label}: s3://{bucket}/{key} — {'read' if not err else 'NOT READ (' + err + ')'}")
        out("INCOMPLETE: both reports are needed for a comparison; this day does not count as a match.")
        return 2
    result = compare(canonical, standalone)
    for line in render(day, canonical, standalone, result):
        out(line)
    return 0 if result["match"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Compare the remediation step's drift report with the standalone workflow's (read-only).")
    ap.add_argument("--date", help="report day, YYYY-MM-DD (UTC). Default: today, UTC.")
    ap.add_argument("--lane", default=STANDALONE_LANE, help="the parallel report lane (default: standalone)")
    ap.add_argument("--bucket", default=os.environ.get("S3_BUCKET", "matthew-life-platform"))
    ap.add_argument("--report-only", action="store_true", help="always exit 0: print the verdict, never fail the caller")
    args = ap.parse_args(argv)

    day = args.date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        ap.error(f"--date {day!r} is not YYYY-MM-DD")

    import boto3

    s3 = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-west-2"))
    rc = run(day, s3, args.bucket, lane=args.lane)
    return 0 if args.report_only else rc


if __name__ == "__main__":  # pragma: no cover — exercised by hand and by drift-sentinel.yml
    sys.exit(main())
