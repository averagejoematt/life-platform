"""training/weekly_checkin_store.py — the Sunday check-in's store, its answer path and its dead-man (#6484). OWNER-ONLY.

THE PARTITION. `USER#matthew#SOURCE#weekly_checkin` (Tier owner-only, CROSS_PHASE — docs/SCHEMA.md):
  WEEK#<sunday>      the check-in `training.weekly_checkin.evaluate` built on the Saturday-night run. Written ONCE
                     (a conditional put): the read he answers never changes under him; a later run is `exists`.
  DECISION#<sunday>  his answer: each lever's yes or no, his words as given, the bindings a yes wrote, and when.
                     Written ONCE too — the first recorded answer stands (a second is `exists`, never a silent edit).

THE BINDINGS (C5: "the accepted levers write into next week's inputs"). A yes is a one-week trial from the Monday:
  intake_step       -> `health.titration.apply_proposal` on the coming week's record (proposal mode only): the
                       resolver serves the stepped target from Monday; a "no" leaves the hold the record already is
  every other lever -> the decision row's `bindings`, which `accepted_trials` hands every planning surface through
                       the ONE coach context (`training.coach_context`, owner channel): the step-gap walk prompts, the
                       weekend walk, the conditioning hold or step, the protein and eat-to-floor days
  No answer = no row = no change.

THE DEAD-MAN (charter rule 4, "every scheduled thing gets a dead-man at birth"). `deadman_row` is a row in
`training.calibration_cadence`'s block, the titration's pattern: no WEEK#<sunday> for the newest Sunday once armed ->
`missed_2` with its own alert. The block is read by the Telegram dead-man sweep (`coach.calibration_deadman_alert`,
the 09:00 Pacific event sweep — a plain text at any budget tier, once per Sunday) and by the nightly calibration
witness (`mcp/calibration_leg.py` -> the `calibration-deadman` email alarm). So a Saturday run that did not happen
reads as an alert by 09:00 Pacific on the Sunday.

Every read and write takes an injected table; nothing here imports boto3 at module load.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

from training import weekly_checkin as wc

logger = logging.getLogger(__name__)

CALIBRATION_KIND = "weekly_checkin"
DEADMAN_LOG_MARK = "WEEKLY_CHECKIN_MISSED"
EXISTS, WRITTEN = "exists", "written"


def _is_conditional(e: BaseException) -> bool:
    return "ConditionalCheckFailed" in type(e).__name__ or "ConditionalCheckFailed" in str(e)


def write_row(table: Any, row: Mapping[str, Any]) -> str:
    """Write the week's check-in once: `written`, or `exists` when the Sunday already has one."""
    from common.numeric import floats_to_decimal

    if row.get("pk") != wc.PK or not str(row.get("sk") or "").startswith(wc.SK_PREFIX):
        raise ValueError("not a weekly_checkin row")
    try:
        table.put_item(Item=floats_to_decimal(dict(row)), ConditionExpression="attribute_not_exists(sk)")
    except Exception as e:  # noqa: BLE001 — only the conditional failure is "exists"; anything else propagates
        if _is_conditional(e):
            return EXISTS
        raise
    return WRITTEN


def _get(table: Any, sk: str) -> Optional[dict[str, Any]]:
    from common.numeric import decimals_to_float
    from experiment.phase_filter import singleton_visible  # the #946 item-level tombstone rule

    item = (table.get_item(Key={"pk": wc.PK, "sk": sk}) or {}).get("Item")
    return decimals_to_float(dict(item)) if item and singleton_visible(item) else None


def read_row(table: Any, sunday: str) -> Optional[dict[str, Any]]:
    """The stored check-in for `sunday`, or None. Raises on a failed read (a broken read is never 'no row')."""
    return _get(table, wc.SK_PREFIX + sunday)


def read_decision(table: Any, sunday: str) -> Optional[dict[str, Any]]:
    """His recorded answer for `sunday`, or None (no answer = no change)."""
    return _get(table, wc.DECISION_PREFIX + sunday)


def recent_rows(table: Any, before_sunday: str, weeks: int = 4) -> list[dict[str, Any]]:
    """Check-in rows for the `weeks` Sundays before `before_sunday`, newest first (the two- and three-Sunday streaks)."""
    from common.numeric import decimals_to_float

    lo, hi = wc.SK_PREFIX + wc.shift(before_sunday, -7 * weeks), wc.SK_PREFIX + wc.shift(before_sunday, -1)
    resp = table.query(
        KeyConditionExpression="pk = :pk AND sk BETWEEN :lo AND :hi",
        ExpressionAttributeValues={":pk": wc.PK, ":lo": lo, ":hi": hi},
        ScanIndexForward=False,
    )
    return [decimals_to_float(dict(i)) for i in resp.get("Items") or [] if not i.get("tombstone")]


def latest(table: Any, today: str) -> dict[str, Any]:
    """`{state, row, decision}` for the newest Sunday on or before `today` — what the coach context carries. `absent`
    when no row exists for that Sunday (the dead-man alerts it), `read_failed` with the class on a broken read."""
    sunday = wc.expected_sunday(today)
    try:
        row, decision = read_row(table, sunday), read_decision(table, sunday)
    except Exception as e:  # noqa: BLE001 — named by class; the context states it
        return {"state": wc.READ_FAILED, "row": None, "decision": None, "sunday": sunday, "error": type(e).__name__}
    if row is None:
        return {"state": wc.ABSENT, "row": None, "decision": None, "sunday": sunday, "detail": f"no check-in is stored for {sunday}"}
    return {"state": wc.MEASURED, "row": row, "decision": decision, "sunday": sunday}


def accepted_trials(envelope: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The levers he said yes to for the current week, with what each binds (`[{lever_id, short, binds}]`)."""
    decision = (envelope or {}).get("decision") or {}
    return [
        {"lever_id": a.get("lever_id"), "short": wc.LEVERS.get(str(a.get("lever_id")), {}).get("short"), "binds": a.get("binds") or {}}
        for a in decision.get("answers") or []
        if a.get("answer") == "yes"
    ]


# ── the answer path ─────────────────────────────────────────────────────────────────────


def decision_item(row: Mapping[str, Any], answers: Mapping[int, bool], words: str, answered_on: str) -> dict[str, Any]:
    """The DECISION# item for `row` and parsed `answers` ({lever number: yes?}); unanswered levers are `none` (no change)."""
    out = []
    for lv in row.get("levers") or []:
        n = int(lv.get("n") or 0)
        word = "yes" if answers.get(n) is True else "no" if answers.get(n) is False else "none"
        out.append({"n": n, "lever_id": lv.get("id"), "answer": word, "binds": lv.get("binds") if word == "yes" else None})
    return {
        "pk": wc.PK,
        "sk": wc.DECISION_PREFIX + str(row["sunday"]),
        "sunday": row["sunday"],
        "answered_on": answered_on,
        "answers": out,
        "words": str(words or "")[:200],
        "rule": row.get("rule"),
        "version": wc.CHECKIN_VERSION,
        "tier": "owner_only",
    }


def record_answer(table: Any, sunday: str, words: str, answered_on: str) -> dict[str, Any]:
    """Record his yes/no for `sunday`'s check-in and apply what a yes binds. `{outcome, answers, bindings}`: outcome
    `recorded`, `exists` (an answer is already on file — it stands), `no_checkin` (no row for that Sunday), or
    `no_levers` (nothing was proposed). An unreadable answer raises ValueError and records nothing."""
    from common.numeric import floats_to_decimal

    row = read_row(table, sunday)
    if row is None:
        return {"outcome": "no_checkin", "sunday": sunday}
    levers = row.get("levers") or []
    if not levers:
        return {"outcome": "no_levers", "sunday": sunday, "bullet": row.get("bullet")}
    answers = wc.parse_answer(words, len(levers))
    item = decision_item(row, answers, words, answered_on)
    try:
        table.put_item(Item=floats_to_decimal(item), ConditionExpression="attribute_not_exists(sk)")
    except Exception as e:  # noqa: BLE001 — only the conditional failure is "exists"
        if _is_conditional(e):
            return {"outcome": EXISTS, "sunday": sunday, "recorded": read_decision(table, sunday)}
        raise
    return {"outcome": "recorded", "sunday": sunday, "answers": item["answers"], "bindings": bind(table, item, answered_on)}


def bind(table: Any, decision: Mapping[str, Any], answered_on: str) -> list[dict[str, Any]]:
    """Apply each yes: the titration step through its own record; every other lever rides the decision row into the
    next week's planning context (`accepted_trials`). Never raises — a failed apply is named on its binding."""
    out = []
    for a in decision.get("answers") or []:
        if a.get("answer") != "yes":
            continue
        binds = a.get("binds") or {}
        if binds.get("kind") == "titration":
            from health import titration

            try:
                state = titration.apply_proposal(table, str(binds.get("week")), answered_on)
            except Exception as e:  # noqa: BLE001 — named; the record keeps its hold, so nothing changed
                logger.warning("[weekly_checkin] titration apply failed (%s)", type(e).__name__)
                state = f"failed:{type(e).__name__}"
            out.append({"lever_id": a.get("lever_id"), "applied": state, "where": "nutrition_titration WEEK#" + str(binds.get("week"))})
        else:
            out.append({"lever_id": a.get("lever_id"), "applied": "context", "where": "the coach context's accepted trials (Monday on)"})
    return out


# ── the dead-man (a row in training.calibration_cadence's block) ─────────────────────────


def deadman_row(today: str, has_row: Optional[bool], armed_from: Optional[str]) -> dict[str, Any]:
    """The newest Sunday's check-in as a calibration-block row. `has_row` None = the read failed. `missed_2` (the block's
    dead-man state) once armed with no row for the Sunday; the alert names the run, never a value. Pure."""
    from training import calibration_cadence as cc

    sunday = wc.expected_sunday(today)
    row: dict[str, Any] = {"kind": CALIBRATION_KIND, "week": sunday, "cycle_start": sunday, "prompt": None, "source": wc.PK}
    if has_row is None:
        return {**row, "state": cc.READ_FAILED}
    if has_row:
        return {**row, "state": cc.OK}
    if not armed_from or sunday < str(armed_from):
        return {**row, "state": cc.OK, "detail": f"no check-in for {sunday}; the dead-man is armed from {armed_from}"}
    logger.warning("%s sunday=%s", DEADMAN_LOG_MARK, sunday)
    return {
        **row,
        "state": cc.MISSED_2,
        "missed_cycles": 1,
        "last_logged": None,
        "alert": (
            f"No Sunday check-in was built for {sunday}. The Saturday-night run (the nightly pre-draft's check-in leg) did "
            "not run or failed, so this week's read and its yes/no levers are missing; nothing changes without them."
        ),
    }


def calibration_row_from_table(table: Any, today: str) -> dict[str, Any]:
    """The dead-man row over one table. Never raises (a failed read is `read_failed`)."""
    try:
        has: Optional[bool] = read_row(table, wc.expected_sunday(today)) is not None
    except Exception as e:  # noqa: BLE001 — named on the row
        logger.warning("[weekly_checkin] dead-man read failed (%s)", type(e).__name__)
        has = None
    return deadman_row(today, has, wc.settings().get("dead_man_armed_from"))
