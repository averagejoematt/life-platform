"""evidence_reads.py — the read layer of the evidence package (#6407). OWNER-PRIVATE; read-only.

Query only. It fetches the partitions `intelligence.evidence_package` assembles from and hands
them over as plain rows; every rule (as-of filtering, exclusion, minimum n) lives in the pure
module, so nothing here decides anything. Built dark: no handler, schedule or IAM grant reads
through it yet — a consuming lane supplies the table.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

from common import constants
from common.pacific_time import PACIFIC

from intelligence.evidence_package import EvidenceInputs

#: Sources read as a DATE# window from the cycle start (or the lookback floor) to the send day.
WINDOWED = ("whoop", "withings", "apple_health", "macrofactor", "hevy", "habitify", "eightsleep", "computed_metrics", "anomalies")
#: Small partitions read whole.
WHOLE = ("sick_days", "travel", "clinical", "nutrition_titration", "weight_episodes", "weekly_correlations", "hypotheses")
#: Days before the cycle start that the excluded-day rule needs (`hr_regime`: a 30-day trailing maximum).
LOOKBACK_FLOOR_DAYS = 60


def _plain(o: Any) -> Any:
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, dict):
        return {k: _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v) for v in o]
    if isinstance(o, set):
        return sorted(_plain(v) for v in o)
    return o


def _query(table: Any, pk: str, lo: Optional[str] = None, hi: Optional[str] = None) -> list:
    from boto3.dynamodb.conditions import Key  # noqa: PLC0415 — keeps the module importable without boto3 loaded

    cond = Key("pk").eq(pk)
    if lo and hi:
        cond = cond & Key("sk").between(lo, hi)
    items: list = []
    kwargs: dict[str, Any] = {"KeyConditionExpression": cond}
    while True:
        resp = table.query(**kwargs)
        items += resp.get("Items", [])
        if "LastEvaluatedKey" not in resp:
            return _plain(items)
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def read_inputs(as_of: datetime, table: Any = None, *, user_id: Optional[str] = None, said_before: tuple = ()) -> EvidenceInputs:
    """The stored rows a package built at `as_of` reads. `table` is a DynamoDB Table resource; absent,
    the platform table is opened (read-only use)."""
    if table is None:
        import boto3  # noqa: PLC0415

        table = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-west-2")).Table(
            os.environ.get("TABLE_NAME", "life-platform")
        )
    prefix = f"USER#{user_id or os.environ.get('USER_ID', 'matthew')}#SOURCE#"
    start = datetime.strptime(constants.EXPERIMENT_START_DATE, "%Y-%m-%d").date()
    lo = f"DATE#{(start - timedelta(days=LOOKBACK_FLOOR_DAYS)).isoformat()}"
    hi = f"DATE#{as_of.astimezone(PACIFIC).date().isoformat()}~"
    rows = {source: _query(table, prefix + source, lo, hi) for source in WINDOWED}
    rows.update({source: _query(table, prefix + source) for source in WHOLE})
    return EvidenceInputs(
        rows=rows,
        experiment_start=constants.EXPERIMENT_START_DATE,
        goal_weight_lbs=constants.EXPERIMENT_GOAL_WEIGHT_LBS,
        said_before=tuple(said_before),
    )
