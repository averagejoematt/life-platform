"""
compute_metadata.py — Phase 3.3 (2026-05-16): minimal observability for
compute Lambda writes. Tags every output record with `run_id` (UUID4 per
invocation) and `computed_at` (ISO timestamp).

Lighter than full idempotency: doesn't query before write, doesn't enforce
single-write. Just adds metadata so post-hoc analysis can detect double-runs
(e.g., two records with the same (pk, sk) but different run_ids written
within minutes of each other indicate accidental double-trigger).

Also emits one dimensionless CloudWatch metric `LifePlatform/Compute
RecordWritten` per write (the fleet's daily write count). #5888: it used to
carry `Source` x `LambdaFunction` dimensions for a per-source graph nobody
built — 21 live series, no alarm, no dashboard, no reader. The per-write
detail that a double-trigger investigation needs is the record's own
`run_id` / `computed_at`, not the metric. The emit itself stays: it is what
makes every compute Lambda a member of the producer census
(deploy/sentinel_producer_census.py), which reds on a silent producer.

Why not full idempotency? Compute Lambdas are intentionally re-runnable
(manual invocation for backfill, recovery). Blocking re-writes is wrong.
The OBSERVABILITY value is the win; full enforcement is overkill.

Usage:
    from common.compute_metadata import tag_record
    record = tag_record(record, source_id="character_sheet")
    table.put_item(Item=record)
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone

import boto3

logger = logging.getLogger(__name__)

# Per-invocation run_id, set lazily on first call.
_RUN_ID: str | None = None

# Per-Lambda CloudWatch client (lazy-init to avoid import-time cost).
_CW = None


def _get_run_id() -> str:
    """One run_id per Lambda warm invocation. Reset to None across cold starts."""
    global _RUN_ID
    if _RUN_ID is None:
        _RUN_ID = str(uuid.uuid4())
    return _RUN_ID


def tag_record(record: dict, source_id: str = "unknown", phase: str | None = None, as_of: str | None = None) -> dict:
    """Add run_id + computed_at + phase to a compute output record. Emits metric.

    Mutates and returns the dict (caller can chain). Safe to call multiple
    times on the same record — last call wins.

    ADR-058: every platform write should carry a `phase` attribute so the
    default-deny phase filter (with_phase_filter) hides pre-genesis records
    on the read path. Phase resolution order:
      1. Explicit `phase=` argument from caller (wins always).
      2. record["phase"] already set AS A STRING (preserved — no override). A
         non-string pre-set value is a domain field squatting on the provenance
         key; it is overwritten by step 3/4 with a warning (#5931).
      3. Auto-infer from record["sk"] if it matches DATE#YYYY-MM-DD:
         date < EXPERIMENT_START_DATE → "pilot", else "experiment".
      4. Otherwise from the WRITE'S OWN DATE (`as_of`, default: the Pacific calendar
         day) against EXPERIMENT_START_DATE — pre-genesis → "pilot" (#3598). The
         old default was the constant EXPERIMENT_PHASE_CURRENT, which stamped every
         undated countdown-window write as the experiment.

    #3049 (DIL-024): this is also where a compute output picks up its
    SOURCE-COMPLETENESS manifest — what the run could actually see when it ran.
    Same reason phase resolution lives here: this function is the one place every
    compute write already passes through on its way to put_item, so a contract
    stamped here cannot be forgotten at a call site. Only the partitions on
    ``input_manifest.MANIFEST_OUTPUTS`` are stamped, and the whole thing is inert
    outside a Lambda — see that module's docstring.
    """
    record["run_id"] = _get_run_id()
    record["computed_at"] = datetime.now(timezone.utc).isoformat()
    if phase is not None:
        record["phase"] = phase
    elif "phase" not in record:
        record["phase"] = _infer_phase_from_record(record, as_of=as_of)
    elif not isinstance(record["phase"], str):
        # #5931: `phase` is the PROVENANCE attribute — the string the ADR-058 read path
        # (with_phase_filter / singleton_visible) compares against. A writer that put a
        # domain value under the same key (state_of_matthew stored its day/week map
        # there) made every row invisible for a whole cycle. Overwrite, never raise:
        # raising would drop the write and leave the reader exactly as dark as the bug
        # did, and this function's rule is that provenance never breaks a write. The
        # clobbered domain value is the writer's defect, caught by
        # tests/test_tag_record_phase_shape_5931.py; the warning names it in the logs.
        logger.warning(
            "[compute_metadata] #5931 %s pre-set a non-string `phase` (%s) — overwritten with the provenance phase",
            source_id,
            type(record["phase"]).__name__,
        )
        record["phase"] = _infer_phase_from_record(record, as_of=as_of)
    try:
        from common.input_manifest import stamp_output

        stamp_output(record, source_id)
    except Exception:  # noqa: BLE001 — provenance must never be what breaks a write
        pass
    _emit_write_metric(source_id)
    return record


def _infer_phase_from_record(record: dict, as_of: str | None = None) -> str:
    """Infer phase from record sk if it embeds a date; else from the write's date.

    Returns "pilot" for pre-EXPERIMENT_START_DATE dates, else the current
    phase constant (typically "experiment"). An undated record takes the phase of
    the day it is WRITTEN (#3598) — the same rule experiment_stamp applies — so a
    countdown-window write can never claim the experiment it precedes.
    """
    try:
        from common.constants import EXPERIMENT_PHASE_CURRENT, EXPERIMENT_START_DATE
    except ImportError:
        return "experiment"  # Layer not loaded (local test) — safe default
    sk = record.get("sk", "")
    # Try patterns: "DATE#YYYY-MM-DD", "DATE#YYYY-MM-DD#anything"
    if isinstance(sk, str) and sk.startswith("DATE#") and len(sk) >= 15:
        date_str = sk[5:15]  # YYYY-MM-DD
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
            return "pilot" if date_str < EXPERIMENT_START_DATE else EXPERIMENT_PHASE_CURRENT
        except ValueError:
            pass
    if as_of is None:
        from experiment.phase_taxonomy import _write_date

        as_of = _write_date()
    return "pilot" if str(as_of)[:10] < EXPERIMENT_START_DATE else EXPERIMENT_PHASE_CURRENT


def _emit_write_metric(source_id: str) -> None:
    """One dimensionless RecordWritten datapoint. `source_id` is accepted for the call
    site's shape and deliberately NOT a dimension (#5888: one series, not one per source x
    Lambda — nothing read the split)."""
    global _CW
    try:
        if _CW is None:
            _CW = boto3.client("cloudwatch", region_name=os.environ.get("AWS_REGION", "us-west-2"))
        _CW.put_metric_data(
            Namespace="LifePlatform/Compute",
            MetricData=[
                {
                    "MetricName": "RecordWritten",
                    "Value": 1.0,
                    "Unit": "Count",
                }
            ],
        )
    except Exception:
        pass  # Non-fatal; metric emit failure shouldn't block writes
