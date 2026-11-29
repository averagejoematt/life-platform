"""structured_resolver.py — resolving a structured prediction from its own frozen rule (method 2, #6408).

Called by ``coach.coach_prediction_evaluator`` once a day, after and apart from the method 1 grading pass, and only
while ``structured_prediction_policy.ROUND_LIVE`` is on. Deterministic; no model call.

THE RULE IS THE ROW'S. Everything the resolution needs was frozen at filing and is read from the row: the target
window, the minimum readings, the frozen line / threshold / baseline, the first day it may resolve (``resolves_from``)
and the day it becomes void (``void_from``). The registry is NOT consulted, so a later registry cannot re-read an
earlier round.

OUTCOMES. ``resolved`` — the target value could be computed on or after ``resolves_from``: the forecaster's score and
every frozen reference's score on the same value are written together. ``void`` — on or after ``void_from`` the value
still cannot be computed (missing readings): no score for the forecaster and none for any reference. Otherwise the
row stays ``open``. There is no right or wrong, no confidence update, no learning row and no stance refresh.

IMMUTABLE AFTER RESOLUTION. The write is conditional on the row still being ``open``; a resolved or void row is never
written again. A data or code fault is recorded as an appended ERRATUM row (``file_erratum``, create-only) that names
the fault and the corrected value; the original row keeps what it said.

A row filed with ``scored: false`` (a shakedown round) is resolved the same way and never enters a score.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from common import structured_prediction_policy as POL
from common.numeric import decimals_to_float, floats_to_decimal

from coach import structured_references as REF, structured_scoring as SC
from coach.structured_round import nutrition_ready

logger = logging.getLogger(__name__)

RESOLVER_VERSION = "2.0"
VOID_MISSING = "missing_readings"


def score(answer: Mapping, answer_type: str, value: float, threshold: Optional[float]) -> dict:
    """The score of one answer on the resolved value: pinball + interval hit, or Brier."""
    if answer_type == "probability":
        return {"brier": round(SC.brier(answer["probability"], value >= threshold), 6)}
    return {"pinball": round(SC.pinball_mean(answer, value), 6), "covered": SC.covered(answer, value)}


def resolve_row(row: Mapping, readings: Optional[Mapping], today: str) -> Optional[dict]:
    """What to write on ``row`` today, or None to leave it open. ``readings``: ``{day: value}`` for the row's metric
    over its target window (None when the read failed: the row waits, it is never voided on a read error). Pure."""
    if row.get("status") != POL.OPEN or today < str(row.get("resolves_from") or "9999"):
        return None
    if readings is None:
        return None
    if row.get("completeness") and not nutrition_ready():
        return None  # the complete-day rule is not in place: the row waits, it is never resolved on partial days
    target = row["target"]
    value = REF.target_value(readings, target["window_end"], target, line=target.get("line"), baseline=target.get("baseline"))
    if value is None:
        if today < str(row.get("void_from") or "9999"):
            return None
        return {"status": POL.VOID, "resolution": {"void_reason": VOID_MISSING, "resolved_on": today, "resolver_version": RESOLVER_VERSION}}
    threshold = row.get("threshold")
    resolution = {
        "value": round(value, 4),
        "resolved_on": today,
        "resolver_version": RESOLVER_VERSION,
        "score": score(row["answer"], row["answer_type"], value, threshold),
        "reference_scores": {
            name: score(ref, row["answer_type"], value, threshold) for name, ref in (row.get("references") or {}).items() if ref
        },
    }
    if row["answer_type"] == "probability":
        resolution["happened"] = bool(value >= threshold)
    return {"status": POL.RESOLVED, "resolution": resolution}


def write_resolution(table: Any, row: Mapping, update: Mapping) -> bool:
    """Write a resolution onto a row that is still open. Refused (False) for a row that is not."""
    try:
        table.update_item(
            Key={"pk": row["pk"], "sk": row["sk"]},
            UpdateExpression="SET #s = :new, resolution = :r, resolved_at = :at",
            ConditionExpression="attribute_exists(sk) AND #s = :open",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":new": update["status"],
                ":open": POL.OPEN,
                ":r": floats_to_decimal(update["resolution"]),
                ":at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return True
    except Exception as e:  # noqa: BLE001 — ConditionalCheckFailed (already resolved) or a transport error
        logger.info("[structured_resolver] not written %s: %s", row.get("sk"), type(e).__name__)
        return False


def file_erratum(table: Any, row: Mapping, fault: str, corrected_value: Optional[float], at_iso: str) -> bool:
    """Append an erratum to a resolved or void row (create-only). The original row is not touched."""
    item = {
        "pk": row["pk"],
        "sk": POL.erratum_sk(row["round_id"], row["question_id"], at_iso),
        "record": "erratum",
        "method_version": row.get("method_version"),
        "round_id": row["round_id"],
        "question_id": row["question_id"],
        "fault": str(fault)[:500],
        "corrected_value": corrected_value,
        "original_status": row.get("status"),
        "filed_at": at_iso,
    }
    try:
        table.put_item(
            Item=floats_to_decimal({k: v for k, v in item.items() if v is not None}), ConditionExpression="attribute_not_exists(sk)"
        )
        return True
    except Exception as e:  # noqa: BLE001
        logger.info("[structured_resolver] erratum not written %s: %s", item["sk"], type(e).__name__)
        return False


def open_rows(table: Any) -> list:
    """Every open question row of the partition (paginated)."""
    kwargs = {
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :p)",
        "ExpressionAttributeValues": {":pk": POL.PARTITION_PK, ":p": POL.ROUND_SK_PREFIX},
    }
    out: list = []
    while True:
        resp = table.query(**kwargs)
        out += [decimals_to_float(i) for i in resp.get("Items", []) if POL.is_question_sk(i.get("sk")) and i.get("status") == POL.OPEN]
        if "LastEvaluatedKey" not in resp:
            return out
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def resolve_due(table: Any, today: str, readings: Optional[Callable] = None) -> dict:
    """The daily pass: ``{"status", "open", "resolved", "void", "waiting"}``. Off (no read at all) while the committed
    switch is off. ``readings(metric, start, end)`` -> ``[(day, value)]`` or None; the grader's own source reads by
    default. Never raises."""
    if not POL.ROUND_LIVE:
        return {"status": "off"}
    stats = {"status": "ok", "open": 0, "resolved": 0, "void": 0, "waiting": 0}
    try:
        if readings is None:
            from coach import metric_trailing_series as MTS

            readings = lambda m, s, e: MTS.window_readings(table, POL.USER_ID, m, s, e)  # noqa: E731
        rows = open_rows(table)
        stats["open"] = len(rows)
        for row in rows:
            got = readings(row["metric"], row["target"]["window_start"], row["target"]["window_end"])
            update = resolve_row(row, None if got is None else {str(d)[:10]: float(v) for d, v in got}, today)
            if update is None or not write_resolution(table, row, update):
                stats["waiting"] += 1
                continue
            stats[update["status"]] += 1
    except Exception as e:  # noqa: BLE001 — this pass never sinks the method 1 evaluation it runs beside
        logger.warning("[structured_resolver] pass failed: %s", e, exc_info=True)
        stats["status"] = "error"
    logger.info("[structured_resolver] %s", stats)
    return stats
