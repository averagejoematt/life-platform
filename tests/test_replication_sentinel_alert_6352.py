"""tests/test_replication_sentinel_alert_6352.py — the raw/ replication probe is ALERTED on,
and cannot be masked by a quiet source (#6352).

Two gaps found on 2026-12-07, both closed here:

  A. NOBODY WAS TOLD. `drift-sentinel.yml` ran the sweep without `--strict`, so a DRIFT
     verdict concluded success. Plain `--strict` would sit permanently red on unrelated
     drift. `--fail-on raw_replication` fails the run on THAT check only; GitHub's
     failed-run notice is the alert. Held: a not-clean `raw_replication` exits 1, unrelated
     drift exits 0, an unknown check name exits 1 (fail-closed), and the record that is
     printed and persisted is unchanged.

  B. THE SAMPLE WAS THIN. The candidate list took bluesky (empty), eightsleep and garmin
     (paused), so one source carried the whole probe. Now: candidates are the registry's
     daily writers only, an empty or quiet source is skipped as a sample, up to
     PROBE_SOURCES are probed within MAX_HEAD_CALLS head_object calls, and a newest object
     older than MAX_SAMPLE_AGE_HOURS across all of them is DEGRADED, never clean.

The S3 fakes answer the real method names and response shapes `sentinel_replication` calls
(fixture-must-be-the-wire). All keys, dates and values are synthetic; the clock is the
check's own `now=` argument. Nothing here reaches AWS.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timedelta, timezone

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "deploy"), os.path.join(_ROOT, "lambdas")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import drift_sentinel as ds  # noqa: E402
import sentinel_replication as sr  # noqa: E402

_RUN_AT = datetime(2031, 3, 10, 12, 0, tzinfo=timezone.utc)
_WORKFLOW = os.path.join(_ROOT, ".github", "workflows", "drift-sentinel.yml")


# ── S3 fakes on the real call shapes ─────────────────────────────────────────


class _Source:
    """The source bucket. `ages` maps a date-tree prefix to the age in hours of its newest
    object (None = nothing this month or last)."""

    def __init__(self, ages, status="COMPLETED"):
        self.ages = ages
        self.status = status
        self.heads = 0

    def get_bucket_replication(self, Bucket):  # noqa: N803 — boto3's kwarg name
        return {"ReplicationConfiguration": sr._load_desired()}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=None):  # noqa: N803
        base = next(p for p in self.ages if Prefix.startswith(p + "/"))
        age = self.ages[base]
        if age is None:
            return {}
        if MaxKeys == 1:
            return {"Contents": [{"Key": f"{base}/2029/01/2029-01-01.json", "LastModified": _RUN_AT - timedelta(days=800)}]}
        written = _RUN_AT - timedelta(hours=age)
        if Prefix != f"{base}/{written:%Y/%m}/":
            return {}
        return {"Contents": [{"Key": f"{base}/{written:%Y/%m}/{written:%Y-%m-%d}.json", "LastModified": written}]}

    def head_object(self, Bucket, Key):  # noqa: N803
        self.heads += 1
        return {"ReplicationStatus": self.status} if self.status else {}


class _Dest:
    def __init__(self):
        self.heads = 0

    def get_bucket_versioning(self, Bucket):  # noqa: N803
        return {"Status": "Enabled"}

    def head_object(self, Bucket, Key):  # noqa: N803
        self.heads += 1
        return {}


def _check(monkeypatch, ages, status="COMPLETED"):
    source, dest = _Source(ages, status), _Dest()
    monkeypatch.setattr(sr, "_sample_prefixes", lambda: [(p.rsplit("/", 1)[-1], p) for p in ages])
    out = sr.check_raw_replication(
        client_factory=lambda service, region: dest if region == "us-east-2" else source,
        source_bucket="synthetic-source-bucket",
        now=_RUN_AT,
    )
    return out, source, dest


# ── B. the sample: staleness bound, skipped sources, bounded head calls ──────


def test_fresh_sample_is_clean_and_names_what_it_sampled(monkeypatch):
    out, _, _ = _check(monkeypatch, {"raw/synthetic/alpha": 3.0, "raw/synthetic/beta": 5.0})
    assert out["status"] == "clean", out
    assert out["sampled_sources"] == ["alpha", "beta"]
    assert out["newest_sample_age_hours"] == 3.0


def test_newest_sample_past_the_staleness_bound_is_degraded(monkeypatch):
    """A quiet zone must not let a dead replication role read clean: every candidate's
    newest object is older than the bound, so nothing recent was observed."""
    age = sr.MAX_SAMPLE_AGE_HOURS + 1
    out, _, _ = _check(monkeypatch, {"raw/synthetic/alpha": age, "raw/synthetic/beta": age + 10})
    assert out["status"] == "degraded", out
    assert "staleness" in out["detail"] and "NOT verified" in out["detail"]
    assert out["sampled_sources"] == []
    assert out["newest_sample_age_hours"] == age

    # NEGATIVE CONTROL: the same zone one hour inside the bound is clean.
    out, _, _ = _check(monkeypatch, {"raw/synthetic/alpha": sr.MAX_SAMPLE_AGE_HOURS - 1})
    assert out["status"] == "clean", out


def test_a_quiet_or_empty_source_is_skipped_not_sampled(monkeypatch):
    """The 12-07 shape: the first candidates are empty or quiet. They are skipped and the
    probe moves on to sources that are writing."""
    out, _, _ = _check(
        monkeypatch,
        {
            "raw/synthetic/empty": None,
            "raw/synthetic/quiet": sr.MAX_SAMPLE_AGE_HOURS * 3,
            "raw/synthetic/fresh": 2.0,
        },
    )
    assert out["status"] == "clean", out
    assert out["sampled_sources"] == ["fresh"]
    verdicts = {p["source"]: p["verdict"] for p in out["probes"] if p["verdict"].startswith("skipped")}
    assert verdicts == {"empty": "skipped_empty", "quiet": "skipped_quiet"}


def test_every_source_empty_is_degraded(monkeypatch):
    out, _, _ = _check(monkeypatch, {"raw/synthetic/alpha": None, "raw/synthetic/beta": None})
    assert out["status"] == "degraded", out
    assert "none this month or last" in out["detail"]


def test_probe_is_bounded_and_covers_more_than_one_source(monkeypatch):
    ages = {f"raw/synthetic/s{i}": 1.0 + i for i in range(sr.SAMPLE_SOURCES)}
    out, source, dest = _check(monkeypatch, ages)
    assert out["status"] == "clean", out
    assert len(out["sampled_sources"]) == sr.PROBE_SOURCES > 1
    assert source.heads + dest.heads <= sr.MAX_HEAD_CALLS, (source.heads, dest.heads)


def test_only_history_confirmed_is_degraded(monkeypatch):
    """The backfilled OLD object proves the history is on the replica, not that the role
    replicates today. A fresh object with no replication status leaves today unverified."""
    out, _, _ = _check(monkeypatch, {"raw/synthetic/alpha": 2.0}, status=None)
    assert out["status"] == "degraded", out
    assert "replication today is NOT verified" in out["detail"]


def test_a_failed_recent_object_is_still_drift(monkeypatch):
    out, _, _ = _check(monkeypatch, {"raw/synthetic/quiet": 400.0, "raw/synthetic/alpha": 2.0}, status="FAILED")
    assert out["status"] == "drift", out
    assert "FAILED" in out["detail"]


def test_daily_writer_selection_reads_the_registry_facets():
    """The pure selection rule, on a synthetic registry: one source per exclusion."""
    layouts = {
        "daily": {"scheme": "date-tree", "prefix": "raw/synthetic/daily"},
        "paused": {"scheme": "date-tree", "prefix": "raw/synthetic/paused"},
        "logged": {"scheme": "date-tree", "prefix": "raw/synthetic/logged"},
        "weekly": {"scheme": "date-tree", "prefix": "raw/synthetic/weekly"},
        "flat": {"scheme": "flat-uuid", "prefix": "raw/synthetic/flat"},
        "outside": {"scheme": "date-tree", "prefix": "elsewhere/synthetic"},
        "onceaday": {"scheme": "date-tree", "prefix": "raw/synthetic/onceaday/"},
    }
    active = {"daily", "logged", "weekly", "flat", "outside", "onceaday"}  # "paused" is not active
    got = sr._select_daily_writers(
        layouts,
        active=active,
        behavioral={"logged"},
        stale_overrides={"weekly": 168, "onceaday": sr.DAILY_WRITER_MAX_STALE_HOURS},
        default_stale_hours=48,
    )
    assert got == [("daily", "raw/synthetic/daily"), ("onceaday", "raw/synthetic/onceaday")]


def test_the_live_registry_yields_several_daily_writers_and_no_paused_source():
    """Against the real registry: more than one candidate, none paused, none behavioral,
    and every prefix is the source's own `raw_layout` prefix (never hand-built)."""
    from ingestion import source_registry as reg  # noqa: PLC0415

    samples = sr._sample_prefixes()
    names = [s for s, _ in samples]
    assert len(samples) > 1, samples
    assert len(samples) <= sr.SAMPLE_SOURCES
    paused = {k for k, v in reg.SOURCE_REGISTRY.items() if v.get("paused")}
    assert paused, "the registry has no paused source — the exclusion below would pass vacuously"
    assert not paused & set(names), names
    assert not reg.behavioral_source_keys() & set(names), names
    layouts = reg.raw_layouts()
    for source, prefix in samples:
        assert prefix == layouts[source]["prefix"].rstrip("/"), (source, prefix)


# ── A. --fail-on: who is told ────────────────────────────────────────────────


def _record(**statuses):
    checks = {name: {"status": st, "detail": f"synthetic {st}"} for name, st in statuses.items()}
    return {"date": "2031-03-10", "generated_at": "2031-03-10T19:50:00+00:00", "status": "x", "summary": "s", "checks": checks}


def _main(monkeypatch, record, argv):
    persisted = []
    monkeypatch.setattr(ds, "run_sweep", lambda: record)
    monkeypatch.setattr(ds, "persist", lambda rec: persisted.append(rec) or "s3://synthetic/drift-log/latest.json")
    return ds.main(argv), persisted


def test_fail_on_raw_replication_exits_nonzero_when_it_is_not_clean(monkeypatch, capsys):
    """One test that iterates every not-clean verdict and reports each offender."""
    wrong = []
    for verdict in ("drift", "degraded", "error"):
        rc, _ = _main(monkeypatch, _record(cfn_drift="clean", raw_replication=verdict), ["--fail-on", "raw_replication"])
        out = capsys.readouterr().out
        if rc != 1 or f"FAIL-ON: raw_replication: {verdict}" not in out:
            wrong.append((verdict, rc))
    assert not wrong, wrong
    # NEGATIVE CONTROL: the same flag on a clean replication verdict passes.
    assert _main(monkeypatch, _record(cfn_drift="clean", raw_replication="clean"), ["--fail-on", "raw_replication"])[0] == 0


def test_unrelated_drift_with_fail_on_exits_zero(monkeypatch):
    record = _record(cfn_drift="drift", doc_literals="drift", codeql_alerts="error", raw_replication="clean")
    rc, persisted = _main(monkeypatch, record, ["--fail-on", "raw_replication"])
    assert rc == 0
    # The record that is printed and persisted is the sweep's own, unchanged.
    assert persisted == [record]
    # And without the flag the sweep stays report-only, exactly as before.
    record = _record(cfn_drift="drift", raw_replication="drift")
    assert _main(monkeypatch, record, [])[0] == 0


def test_fail_on_an_unknown_check_is_a_finding_not_a_pass(monkeypatch, capsys):
    rc, _ = _main(monkeypatch, _record(raw_replication="clean"), ["--fail-on", "raw_replicaton"])
    assert rc == 1
    assert "no such check" in capsys.readouterr().out


def test_the_workflow_fails_on_a_check_the_sweep_actually_runs():
    """The workflow's --fail-on names must each be a key of run_sweep()'s checks dict, or
    the alert is vacuous."""
    with open(_WORKFLOW, encoding="utf-8") as f:
        wf = f.read()
    names = re.findall(r"drift_sentinel\.py --fail-on (\S+)", wf)
    assert len(names) == 1 and "raw_replication" in names[0].split(","), names
    with open(os.path.join(_ROOT, "deploy", "drift_sentinel.py"), encoding="utf-8") as f:
        src = f.read()
    spread = set(
        re.findall(r'"(\w+)"', re.search(r"POSTFLIGHT_SUBCHECKS\s*=\s*\(([^)]*)\)", src).group(1))
    )  # #6238: spread by check_postflight()
    for name in names[0].split(","):
        if name in spread:
            continue
        assert re.search(rf'^\s+"{re.escape(name)}": check_\w+\(\),$', src, re.M), name
