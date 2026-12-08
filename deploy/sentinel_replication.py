#!/usr/bin/env python3
"""
deploy/sentinel_replication.py — the standing live assertion behind DIL-027 (#3042):
is the irreplaceable `raw/` zone actually being replicated to the isolated backup?

Its own module (imported by `deploy/drift_sentinel.py` with a one-line registration)
for two reasons: the sentinel is at 912 lines against a 1,200 hard ceiling
(tests/test_module_size_guard.py), and it is being edited concurrently — the same
split shape `sentinel_github.py` / `sentinel_quota.py` already use.

WHY A CHECK AT ALL, AND WHY IT MUST BE ABLE TO FAIL (#2578)
────────────────────────────────────────────────────────────
A replication configuration is exactly the kind of control that is verified once on
the day it ships and then believed forever. It is also trivially breakable from
outside CDK: a `put-bucket-replication` with a different payload replaces the whole
configuration, an IAM change can revoke the role's read on the source, and a
destination-bucket policy change can start silently rejecting writes. None of that
raises anything — replication just stops, and the backup quietly ages out.

So this check asserts three separable things, and each can independently turn the
weekly sentinel red:

  1. CONFIGURATION — the live configuration on the source bucket matches
     `deploy/s3_replication.json` (role, rule status, prefix, destination, and the
     load-bearing `DeleteMarkerReplication: Disabled`).
  2. DESTINATION — the replica bucket exists and has versioning Enabled (S3 stops
     replicating to an unversioned destination).
  3. BEHAVIOUR — a registry-driven sample of real `raw/` objects is checked on the
     wire: a recent object must be `COMPLETED` and its replica must actually
     head_object on the destination, and an OLD object must have a replica too.

Point 3's second half is not redundant. **S3 replication is not retroactive** — the
37,665 objects already in `raw/` when this ships are unprotected until an S3 Batch
Replication job copies them. The old-key probe is what makes that impossible to
forget: this check reports DRIFT, loudly, from the moment replication is configured
until the backfill actually lands. That is a true statement about the backup, not a
nuisance red.

WHO IS TOLD, AND THE STALENESS BOUND (#6352)
─────────────────────────────────────────────
The drift-sentinel workflow runs Mon/Wed/Fri with `--fail-on raw_replication`: a drift,
degraded or error verdict from THIS check fails the workflow, and GitHub's failed-run
notice is the alert. The rest of the sweep stays report-only. Worst-case latency is about 72 h (Fri → Mon) plus the PENDING
grace below — the owner accepts 2–3 days, provided it is demonstrated (#6352).

The sample is drawn only from sources the registry says write daily (not paused, not
behavioral, stale window ≤ DAILY_WRITER_MAX_STALE_HOURS), a source with nothing recent is
skipped, and if the newest object across all of them is older than MAX_SAMPLE_AGE_HOURS
the verdict is degraded: a quiet source must not let a dead replication role read clean.

THE VACUOUS-PASS TRAP, HANDLED EXPLICITLY
─────────────────────────────────────────
If nothing could be sampled — registry import failed, no objects listed, every
sampled object predates the configuration — this returns **degraded** with a stated
reason, never `clean`. A check that observed nothing has not passed; it has not run.
(`reference_absent_check_invisible_to_fail_filter` / the #2578 can-it-fail question.)

Cost: a handful of LIST calls and at most MAX_HEAD_CALLS HEAD calls per run. No new infrastructure.
"""

import json
import os
from datetime import datetime, timedelta, timezone

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CONFIG_PATH = os.path.join(_ROOT, "deploy", "s3_replication.json")

# How long a freshly-written object may sit PENDING before that counts as drift.
# S3's own Replication Time Control SLA is 15 minutes; without RTC the normal case
# is seconds. An hour is generous on purpose — this runs weekly, and a false red on
# a control this important costs more trust than an hour of latency costs coverage.
PENDING_GRACE_MINUTES = 60

# How many registry sources may be LISTED as sampling candidates (LIST calls only; each costs
# at most two month-LISTs). Deterministic (sorted), small on purpose: the point is a
# wire-real observation, not an inventory.
SAMPLE_SOURCES = 5

# How many of those candidates are actually PROBED (#6352). A probe is three head_object
# calls (the newest object on the source, its replica, and the oldest object's replica), so
# the check makes at most MAX_HEAD_CALLS of them a run. More than one source, so a single
# quiet or broken source cannot make the check vacuous on its own.
PROBE_SOURCES = 3
HEAD_CALLS_PER_PROBE = 3
MAX_HEAD_CALLS = PROBE_SOURCES * HEAD_CALLS_PER_PROBE

# A candidate must be a source the registry says writes at least this often: its own
# stale window (`stale_hours`, or the registry's DEFAULT_STALE_HOURS) may be no longer than
# this (#6352). 72 h admits the once-a-day pulls (todoist) and excludes weekly and episodic
# sources, whose silence says nothing about replication.
DAILY_WRITER_MAX_STALE_HOURS = 72

# The staleness bound (#6352). If the newest object across every candidate is older than
# this, the probe has only seen history: a replication role that died yesterday would still
# read clean on an object replicated last week. That is reported DEGRADED (not verified),
# never clean. A candidate quieter than this is skipped as a sample; the bound applies to
# the newest object across all of them. 48 h is two daily write cycles.
MAX_SAMPLE_AGE_HOURS = 48


def _load_desired():
    """The checked-in replication configuration, minus its `_comment` rationale block."""
    with open(_CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.pop("_comment", None)
    return cfg


def _desired_facts(cfg):
    """Flatten the one rule we care about into comparable scalars."""
    rule = (cfg.get("Rules") or [{}])[0]
    return {
        "role": cfg.get("Role"),
        "status": rule.get("Status"),
        "prefix": (rule.get("Filter") or {}).get("Prefix"),
        "delete_marker": (rule.get("DeleteMarkerReplication") or {}).get("Status"),
        "destination": (rule.get("Destination") or {}).get("Bucket"),
    }


def _dest_bucket_name(arn):
    return arn.rsplit(":::", 1)[-1] if arn else None


def _select_daily_writers(layouts, active, behavioral, stale_overrides, default_stale_hours):
    """The pure half of `_sample_prefixes` (#6352): which registry sources are sampling
    candidates, from the registry's own facets. Kept pure so the offline tests drive it
    with a synthetic registry.

    A candidate must be ALL of:
      * a `date-tree` raw layout under `raw/` — its layout gives a deterministic
        `{prefix}/{YYYY}/{MM}/` path, so "the newest object" is one cheap LIST of the
        current month rather than a walk of the whole zone. The flat UUID-keyed source
        (hevy) has no chronological key order and is skipped: the sample is a probe, not
        a census;
      * active — in the freshness pool, monitored and NOT `paused` (`active`, i.e.
        `checker_sources()`). A paused source writes nothing, so it can only ever show
        an old object;
      * not `behavioral` — a behavioral source's silence is a logging lapse, so its
        newest object can legitimately be days old;
      * a daily writer — its stale window is at most DAILY_WRITER_MAX_STALE_HOURS.
    """
    out = []
    for source, layout in sorted(layouts.items()):
        if layout.get("scheme") != "date-tree":
            continue
        prefix = layout.get("prefix")
        if not prefix or not prefix.startswith("raw/"):
            continue
        if source not in active or source in behavioral:
            continue
        if stale_overrides.get(source, default_stale_hours) > DAILY_WRITER_MAX_STALE_HOURS:
            continue
        out.append((source, prefix.rstrip("/")))
    return out[:SAMPLE_SOURCES]


def _sample_prefixes():
    """Registry-driven `raw/` prefixes to probe — never a hand-typed key list.

    Every fact comes from `lambdas/ingestion/source_registry.py`: the S3 layout from the
    `raw_layout` facet, and paused / monitored / behavioral / cadence from the public
    helpers over its facets. See `_select_daily_writers` for the rule.

    Imported lazily: `lambdas/` is not on this module's path at import time, and
    inserting it there at module scope is how a package-name collision becomes an
    unreproducible import failure inside the sentinel (the pattern
    `cdk/stacks/core_stack.py` documents for the same reason).
    """
    import sys

    lambdas_dir = os.path.join(_ROOT, "lambdas")
    if lambdas_dir not in sys.path:
        sys.path.insert(0, lambdas_dir)
    from ingestion import source_registry as reg  # noqa: PLC0415 — see docstring

    return _select_daily_writers(
        reg.raw_layouts(),
        active=set(reg.checker_sources()),
        behavioral=reg.behavioral_source_keys(),
        stale_overrides=reg.stale_hours_overrides(),
        default_stale_hours=reg.DEFAULT_STALE_HOURS,
    )


def _newest_key(s3, bucket, prefix, now):
    """The newest object under a date-tree prefix, via the current month then the
    previous one (a source can legitimately have written nothing yet this month)."""
    this_month = now.replace(day=1)
    last_month = (this_month - timedelta(days=1)).replace(day=1)
    for month in (this_month, last_month):
        page = s3.list_objects_v2(Bucket=bucket, Prefix=f"{prefix}/{month:%Y/%m}/")
        contents = page.get("Contents") or []
        if contents:
            return max(contents, key=lambda o: o["LastModified"])
    return None


def _oldest_key(s3, bucket, prefix):
    """The lexicographically-first object under the prefix. Date-tree keys sort
    chronologically, so this is the zone's earliest capture for that source — the
    object that only a BACKFILL can have put on the replica."""
    page = s3.list_objects_v2(Bucket=bucket, Prefix=f"{prefix}/", MaxKeys=1)
    contents = page.get("Contents") or []
    return contents[0] if contents else None


def _replica_exists(s3_dest, dest_bucket, key):
    try:
        s3_dest.head_object(Bucket=dest_bucket, Key=key)
        return True
    except Exception as e:  # noqa: BLE001 — a 404 and an AccessDenied are both "no usable replica"
        return f"{type(e).__name__}: {e}"


def _probe_newest(s3, s3_dest, source_bucket, dest_bucket, source, newest, now, probes, problems):
    """The newest object of one sampled source: is it replicated (or inside the PENDING
    grace)? Appends to `probes` / `problems`; at most two head_object calls."""
    key = newest["Key"]
    try:
        head = s3.head_object(Bucket=source_bucket, Key=key)
    except Exception as e:  # noqa: BLE001
        probes.append({"source": source, "key": key, "verdict": "error", "detail": str(e)})
    else:
        rs = head.get("ReplicationStatus")
        age_min = (now - newest["LastModified"]).total_seconds() / 60.0
        if rs == "COMPLETED":
            replica = _replica_exists(s3_dest, dest_bucket, key)
            if replica is True:
                probes.append({"source": source, "key": key, "verdict": "replicated"})
            else:
                probes.append({"source": source, "key": key, "verdict": "replica_missing", "detail": replica})
                problems.append(f"{source}: source reports COMPLETED but {dest_bucket}/{key} does not exist ({replica})")
        elif rs == "FAILED":
            probes.append({"source": source, "key": key, "verdict": "failed"})
            problems.append(f"{source}: replication FAILED for {key}")
        elif rs == "PENDING":
            if age_min <= PENDING_GRACE_MINUTES:
                probes.append({"source": source, "key": key, "verdict": "pending_in_grace", "age_minutes": round(age_min, 1)})
            else:
                probes.append({"source": source, "key": key, "verdict": "pending_stuck", "age_minutes": round(age_min, 1)})
                problems.append(f"{source}: {key} still PENDING after {age_min:.0f}m (grace {PENDING_GRACE_MINUTES}m)")
        else:
            # No replication status at all == written before the configuration existed.
            probes.append({"source": source, "key": key, "verdict": "predates_config"})


def _probe_oldest(s3_dest, dest_bucket, source, oldest, probes, problems):
    """The zone's earliest object for one sampled source must have a replica (the
    backfill). At most one head_object call."""
    if not oldest:
        return
    key = oldest["Key"]
    replica = _replica_exists(s3_dest, dest_bucket, key)
    if replica is True:
        probes.append({"source": source, "key": key, "verdict": "backfilled"})
    else:
        probes.append({"source": source, "key": key, "verdict": "backfill_missing", "detail": replica})
        problems.append(
            f"{source}: the zone's earliest object {key} has no replica — S3 replication is not "
            f"retroactive, so the pre-existing raw/ history is UNPROTECTED until an S3 Batch "
            f"Replication backfill runs (deploy/apply_s3_replication.sh header)"
        )


def _probe_samples(s3, s3_dest, source_bucket, dest_bucket, samples, now):
    """Walk the candidates in order, skip empty and quiet ones, and probe the first
    PROBE_SOURCES with a recent object. Returns (probes, problems, probed, newest_age_hours),
    the last being the newest object's age across every candidate listed (#6352)."""
    probes: list[dict] = []
    problems: list[str] = []
    newest_age_hours = None
    probed: list[str] = []
    for source, prefix in samples:
        if len(probed) >= PROBE_SOURCES:
            break
        try:
            newest = _newest_key(s3, source_bucket, prefix, now)
        except Exception as e:  # noqa: BLE001
            probes.append({"source": source, "verdict": "error", "detail": str(e)})
            continue
        if not newest:
            # Nothing written this month or last: an empty source cannot be a sample.
            probes.append({"source": source, "verdict": "skipped_empty"})
            continue
        age_hours = (now - newest["LastModified"]).total_seconds() / 3600.0
        if newest_age_hours is None or age_hours < newest_age_hours:
            newest_age_hours = age_hours
        if age_hours > MAX_SAMPLE_AGE_HOURS:
            # A quiet source is skipped as a sample: its newest object is history, and a
            # replication role that died since would still show it replicated.
            probes.append({"source": source, "verdict": "skipped_quiet", "age_hours": round(age_hours, 1)})
            continue
        probed.append(source)
        try:
            oldest = _oldest_key(s3, source_bucket, prefix)
        except Exception as e:  # noqa: BLE001
            probes.append({"source": source, "verdict": "error", "detail": str(e)})
            oldest = None

        _probe_newest(s3, s3_dest, source_bucket, dest_bucket, source, newest, now, probes, problems)
        _probe_oldest(s3_dest, dest_bucket, source, oldest, probes, problems)
    return probes, problems, probed, newest_age_hours


def _verdict(result, probes, problems, probed, newest_age_hours):
    """Fold the probes into the check's verdict: drift on any problem, degraded on the
    staleness bound or when nothing recent was confirmed, else clean."""
    result["probes"] = probes
    result["sampled_sources"] = probed
    result["newest_sample_age_hours"] = None if newest_age_hours is None else round(newest_age_hours, 1)
    if problems:
        return {**result, "status": "drift", "problems": problems, "detail": "; ".join(problems)}

    if not probed:
        seen = ", ".join(f"{p['source']}: {p['verdict']}" for p in probes) or "no daily-writer source in the registry"
        newest_txt = "none this month or last" if newest_age_hours is None else f"{newest_age_hours:.0f}h old"
        return {
            **result,
            "status": "degraded",
            "detail": (
                f"configuration and destination are correct, but no daily-writer source could be sampled ({seen}); "
                f"the newest raw/ object across them is {newest_txt}, against a {MAX_SAMPLE_AGE_HOURS}h staleness "
                f"bound — a quiet zone would hide a dead replication role, so the backup is NOT verified end to end"
            ),
        }

    observed = [p for p in probes if p["verdict"] in ("replicated", "backfilled", "pending_in_grace")]
    if not observed:
        return {
            **result,
            "status": "degraded",
            "detail": (
                "configuration and destination are correct, but NOT ONE sampled raw/ object could be "
                "confirmed replicated — this check has not verified the backup end to end"
            ),
        }
    # #6352: a backfilled OLD object proves the history is on the replica, not that the role
    # is replicating today. Clean needs at least one recent object confirmed as well.
    if not any(p["verdict"] in ("replicated", "pending_in_grace") for p in observed):
        return {
            **result,
            "status": "degraded",
            "detail": (
                f"only history was confirmed on the replica; no recent object (within {MAX_SAMPLE_AGE_HOURS}h) on "
                f"{probed} was confirmed replicated — replication today is NOT verified"
            ),
        }

    return {**result, "status": "clean", "objects_confirmed": len(observed)}


def check_raw_replication(client_factory=None, source_bucket=None, now=None):
    """Assert the raw/ zone's cross-region backup is configured AND working.

    `client_factory(service, region)` is injected so the offline tests drive this
    against fakes on the real call shapes (fixture-must-be-the-wire).
    """
    if client_factory is None:  # pragma: no cover — exercised live, faked in tests
        from drift_sentinel import _client as client_factory  # noqa: PLC0415
    source_bucket = source_bucket or os.environ.get("S3_BUCKET", "matthew-life-platform")
    now = now or datetime.now(timezone.utc)

    try:
        desired = _desired_facts(_load_desired())
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "detail": f"read deploy/s3_replication.json: {e}"}

    dest_bucket = _dest_bucket_name(desired["destination"])
    if not dest_bucket:
        return {"status": "error", "detail": "deploy/s3_replication.json declares no destination bucket"}

    src_region = os.environ.get("AWS_REGION", "us-west-2")
    try:
        s3 = client_factory("s3", src_region)
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "detail": f"s3 client: {e}"}

    result = {"destination_bucket": dest_bucket, "expected": desired}

    # ── 1. Configuration ──────────────────────────────────────────────────────
    try:
        live_cfg = s3.get_bucket_replication(Bucket=source_bucket)["ReplicationConfiguration"]
    except Exception as e:  # noqa: BLE001
        # botocore raises ClientError with Error.Code ReplicationConfigurationNotFoundError;
        # the string form carries the same code, so both shapes are recognised (a fake in
        # the tests need not reproduce botocore's full response envelope to be honest).
        code = (getattr(e, "response", None) or {}).get("Error", {}).get("Code", "")
        if "ReplicationConfigurationNotFound" in f"{code} {type(e).__name__} {e}":
            return {
                **result,
                "status": "drift",
                "detail": (
                    f"no replication configuration on {source_bucket} — the raw/ zone has NO cross-region "
                    f"backup. Re-apply: bash deploy/apply_s3_replication.sh --apply"
                ),
            }
        return {**result, "status": "error", "detail": f"get_bucket_replication: {e}"}

    live = _desired_facts(live_cfg)
    result["live"] = live
    mismatches = [f"{k}: expected {desired[k]!r}, live {live[k]!r}" for k in sorted(desired) if desired[k] != live[k]]
    if len(live_cfg.get("Rules") or []) != 1:
        mismatches.append(f"rule count: expected 1, live {len(live_cfg.get('Rules') or [])}")
    if mismatches:
        return {
            **result,
            "status": "drift",
            "mismatches": mismatches,
            "detail": "live replication configuration diverges from deploy/s3_replication.json",
        }

    # ── 2. Destination ────────────────────────────────────────────────────────
    dest_region = os.environ.get("RAW_BACKUP_REGION", "us-east-2")
    try:
        s3_dest = client_factory("s3", dest_region)
        dest_versioning = s3_dest.get_bucket_versioning(Bucket=dest_bucket).get("Status")
    except Exception as e:  # noqa: BLE001
        return {**result, "status": "error", "detail": f"destination bucket {dest_bucket}: {e}"}
    result["destination_versioning"] = dest_versioning
    if dest_versioning != "Enabled":
        return {
            **result,
            "status": "drift",
            "detail": f"destination {dest_bucket} versioning is {dest_versioning!r} — S3 will not replicate to it",
        }

    # ── 3. Behaviour: the wire-real probe ─────────────────────────────────────
    try:
        samples = _sample_prefixes()
    except Exception as e:  # noqa: BLE001
        return {
            **result,
            "status": "degraded",
            "detail": f"configuration is correct, but the object probe could not run (source registry: {e}) — NOT verified end to end",
        }

    probes, problems, probed, newest_age_hours = _probe_samples(s3, s3_dest, source_bucket, dest_bucket, samples, now)
    return _verdict(result, probes, problems, probed, newest_age_hours)
