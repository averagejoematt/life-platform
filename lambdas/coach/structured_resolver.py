"""structured_resolver.py — resolving a structured prediction from its own frozen rule (method 2, #6408).

Called by ``coach.coach_prediction_evaluator`` once a day, after and apart from the method 1 grading pass, and only
while ``structured_prediction_policy.ROUND_LIVE`` is on. Deterministic; no model call.

THE RULE IS THE ROW'S. Everything the resolution needs was frozen at filing and is read from the row: the target
window, the minimum readings, the frozen line / threshold / baseline, the first day it may resolve (``resolves_from``)
and the day it becomes void (``void_from``). The registry is NOT consulted, so a later registry cannot re-read an
earlier round.

SOURCE AVAILABILITY. A row filed with ``availability: source_reporting`` (the lifting-days count) has no reading
that means "nothing happened": an empty window is what a rest week AND an import outage both look like. Such a row
resolves only when ``source_reporting`` shows the window is covered; otherwise it waits, and at ``void_from`` it is
void with reason ``source_unavailable`` — never a zero.

WHY A SUCCESS AFTER THE WINDOW COVERS IT (owner observation (b), 2026-11-29). Hevy is not re-read by a lookback: the
hourly ``ingestion.hevy_backfill_lambda`` walks the vendor's change feed (``/v1/workouts/events?since=<cursor>``) and
saves ``since = poll start`` ONLY after a complete, untruncated walk with no cursor-blocking error; a failed or
truncated walk keeps the old cursor so the next run re-walks the same span. Every workout saved before a run's
poll started is therefore in the store once a run that started later records success — the ER-01 ``INGEST_HEALTH``
sentinel's ``last_success_ts``, stamped only on such a run (``_record_health``: any event error or a truncation is
a FAILED run). Two things weaken that, and both leave the window UNPROVEN (the row waits, then is void):
  * the day. A Hevy day row is the workout's PACIFIC start date (``training.hevy_common``), so the success must fall
    on a Pacific day after the window's last day — a UTC date would accept a success in the window's last evening;
  * a quarantined event (``INGESTION_QUARANTINE#hevy#WORKOUT#<id>`` under ``USER#system``, #4643): one event that
    failed three runs running stops holding the cursor, so a later success no longer proves it was stored. The
    record names no date, so ANY live quarantine leaves every open window unproven until it clears (the record is
    deleted when the event is ingested cleanly).
What it cannot cover, stated: a session he logs in the app after the resolution read (``resolves_from``, two days
after the window) was not in the store when the row resolved; the resolution reads what was logged by then.

OUTCOMES. ``resolved`` — the target value could be computed on or after ``resolves_from``: the forecaster's score and
every frozen reference's score on the same value are written together. ``void`` — on or after ``void_from`` the value
still cannot be computed (missing readings): no score for the forecaster and none for any reference. Otherwise the
row stays ``open``. There is no right or wrong, no confidence update, no learning row and no stance refresh.

IMMUTABLE AFTER RESOLUTION. The write is conditional on the row still being ``open``; a resolved or void row is never
written again. A data or code fault is recorded as an appended ERRATUM row (``file_erratum``, create-only) that names
the fault and the corrected value; the original row keeps what it said.

A row filed with ``shakedown: true`` is resolved the same way and never enters a score (``structured_scoring``).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from common import structured_prediction_policy as POL
from common.numeric import decimals_to_float, floats_to_decimal

from coach import structured_references as REF, structured_scoring as SC
from coach.structured_round import default_readings, nutrition_ready

logger = logging.getLogger(__name__)

RESOLVER_VERSION = "2.0"
VOID_MISSING = "missing_readings"
VOID_SOURCE = "source_unavailable"


def score(answer: Mapping, answer_type: str, value: float, threshold: Optional[float]) -> dict:
    """The score of one answer on the resolved value: pinball + interval hit, or Brier."""
    if answer_type == "probability":
        return {"brier": round(SC.brier(answer["probability"], value >= threshold), 6)}
    return {"pinball": round(SC.pinball_mean(answer, value), 6), "covered": SC.covered(answer, value)}


#: Where the Hevy poller records an event that stopped holding its cursor (``hevy_backfill_lambda``, #4643).
QUARANTINE_PK = "USER#system"


def _quarantine_prefix(source: str) -> str:
    return f"INGESTION_QUARANTINE#{source}#WORKOUT#"


def source_reporting(table: Any, source: str, window_end: str) -> Optional[bool]:
    """True when ``source``'s ingestion recorded a success on a PACIFIC day after ``window_end`` and holds no live
    quarantined event; False when it shows neither proof; None when either record cannot be read (the row waits)."""
    try:
        from common.pacific_time import pacific_date_of
        from ingestion.ingest_health import SYSTEM_PK, ingest_health_sk

        item = table.get_item(Key={"pk": SYSTEM_PK, "sk": ingest_health_sk(source)}).get("Item") or {}
        stamp = str(item.get("last_success_ts") or "")
        if not stamp or str(pacific_date_of(stamp) or "") <= window_end:
            return False
        resp = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
            ExpressionAttributeValues={":pk": QUARANTINE_PK, ":p": _quarantine_prefix(source)},
        )
        if any(q.get("quarantined") for q in resp.get("Items", [])):
            return False
        return None if "LastEvaluatedKey" in resp else True  # an unread page could hold one: unproven, the row waits
    except Exception as e:  # noqa: BLE001
        logger.info("[structured_resolver] ingest health unreadable for %s: %s", source, type(e).__name__)
        return None


def _void(reason: str, today: str) -> dict:
    return {"status": POL.VOID, "resolution": {"void_reason": reason, "resolved_on": today, "resolver_version": RESOLVER_VERSION}}


def resolve_row(row: Mapping, readings: Optional[Mapping], today: str, reporting: Optional[bool] = True) -> Optional[dict]:
    """What to write on ``row`` today, or None to leave it open. ``readings``: ``{day: value}`` for the row's metric
    over its target window (None when the read failed: the row waits, it is never voided on a read error).
    ``reporting``: for a row that needs it, whether its source was demonstrably reporting after the window. Pure."""
    if row.get("status") != POL.OPEN or today < str(row.get("resolves_from") or "9999"):
        return None
    if readings is None:
        return None
    if row.get("completeness") and not nutrition_ready():
        return None  # the complete-day rule is not in place: the row waits, it is never resolved on partial days
    target = row["target"]
    if row.get("availability") and reporting is not True:  # no demonstrated reporting: wait, then void — never a zero
        return None if today < str(row.get("void_from") or "9999") else _void(VOID_SOURCE, today)
    value = REF.target_value(readings, target["window_end"], target, line=target.get("line"), baseline=target.get("baseline"))
    if value is None:
        if today < str(row.get("void_from") or "9999"):
            return None
        return _void(VOID_MISSING, today)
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


def resolve_due(table: Any, today: str, readings: Optional[Callable] = None, reporting: Callable = source_reporting) -> dict:
    """The daily pass: ``{"status", "open", "resolved", "void", "waiting"}``. Off (no read at all) while the committed
    switch is off. ``readings(metric, start, end)`` -> ``[(day, value)]`` or None; the grader's own source reads by
    default. Never raises."""
    if not POL.ROUND_LIVE:
        return {"status": "off"}
    stats = {"status": "ok", "open": 0, "resolved": 0, "void": 0, "waiting": 0}
    try:
        if readings is None:
            readings = default_readings(table)
        rows = open_rows(table)
        stats["open"] = len(rows)
        for row in rows:
            got = readings(row["metric"], row["target"]["window_start"], row["target"]["window_end"])
            ok = reporting(table, row["source"], row["target"]["window_end"]) if row.get("availability") else True
            update = resolve_row(row, None if got is None else {str(d)[:10]: float(v) for d, v in got}, today, ok)
            if update is None or not write_resolution(table, row, update):
                stats["waiting"] += 1
                continue
            stats[update["status"]] += 1
        stats["structured_resolved"] = stats["resolved"]  # read by the evaluator's grading-stalled gauge (#6408)
    except Exception as e:  # noqa: BLE001 — this pass never sinks the method 1 evaluation it runs beside
        logger.warning("[structured_resolver] pass failed: %s", e, exc_info=True)
        stats["status"] = "error"
    logger.info("[structured_resolver] %s", stats)
    return stats
