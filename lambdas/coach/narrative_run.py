"""narrative_run.py — run the long per-coach narratives: the daily brief's stage, and a run a person asks for (#6748).

`run_roster` is the loop the daily brief has always run on a narrative day, moved here so the two callers share it.
Which days have a roster at all is `coach.narrative_cadence`; this module never decides that.

THE ON-DEMAND RUN. ``{"narratives_on_demand": true}`` on the daily-brief function writes the narratives for today, on
any day, in the modes whose catalogue row accepts an on-demand run (`full`, `weekly`, `on_demand`) while the on-demand
switch is on. In `consolidated` and `off` it is refused before anything is read. It goes through the brief's own data
steps, so the coaches read the same facts as on a scheduled day, and it stops after the narratives and their ensemble
digest: no email is sent, no score, habit or guidance row is written, and the send record of the real brief is neither
read nor changed. It writes for today only. Nothing missed during a pause is generated.

ONE ROSTER AT A TIME. Both callers claim the day's row (``CLAIM_PK / NARRATIVES#<day>#<dry run>``) with one conditional write
immediately before the first coach, so whichever comes second knows:
  * a request finds any claim for today, running or finished, scheduled or asked for: refused. ``{"force": true}`` beside
    the request overrides a finished one, never one that is running;
  * the scheduled stage finds a request running: it writes no narratives (the request is writing them, for the same day) and the
    brief goes out with its short daily pieces. It is never stopped by a finished request or by its own earlier attempt.
A claim runs out after ``LEASE_S``, longer than the function can live, so a killed run blocks nobody for good. When the
claim cannot be written, the scheduled stage proceeds as it always has and a request is refused.
"""

from __future__ import annotations

import time
from typing import Any, Mapping, Optional

from botocore.exceptions import ClientError
from common import pacific_time

EVENT_KEY = "narratives_on_demand"
FORCE_KEY = "force"

CLAIM_PK = "SYSTEM#daily-brief-lock"  # the brief's own lock partition; the sort keys do not meet
SCHEDULED, REQUEST = "scheduled", "request"
LEASE_S = 1200  # past the daily-brief function's 900 s limit, as the brief's own lease
_KEEP_S = 3 * 86400  # the table's TTL sweeps the row away some days after the day it is about


def requested(event: Mapping[str, Any]) -> bool:
    """True only for an exact ``true``: a truthy string on a scheduled event must not turn the brief into this."""
    return event.get(EVENT_KEY) is True


def refusal(logger) -> Optional[dict]:
    """The result of a request the operating profile does not accept, or None when it may run."""
    from ai import operating_profile_catalogue as cat

    from coach import narrative_cadence

    key, today = cat.COACH_NARRATIVES, pacific_time.pacific_today()
    accepted = narrative_cadence.in_force(
        lambda reader, state: reader.allowed_in(state, key, cat.ON_DEMAND, today),
        lambda state: cat.OFF not in (state.all_ai, state.on_demand_ai) and cat.ON_DEMAND in cat.KEYS[key].modes[state.history[key][-1][1]],
        True,
    )
    if accepted:
        return None
    mode = narrative_cadence.in_force(lambda _reader, state: state.mode_on(key, today), lambda state: state.history[key][-1][1], "unknown")
    logger.info(f"[coach-cadence] on-demand narratives refused: the operating profile does not accept them (mode {mode})")
    return {"statusCode": 200, "skipped": "operating_profile", "key": key, "mode": mode}


def _claim_key(day: str, dry_run: bool) -> dict:
    return {"pk": CLAIM_PK, "sk": f"NARRATIVES#{day}#{bool(dry_run)}"}


def claim(table, day: str, holder: str, *, dry_run: bool, logger, force: bool = False) -> bool:
    """Claim the roster of `day` for `holder`. True: this run may write it (module docstring: who gives way to whom)."""
    now = int(time.time())
    if holder == SCHEDULED:
        free = "attribute_not_exists(pk) OR claimed_by = :holder OR lease_until < :now"
    else:
        free = "attribute_not_exists(pk) OR lease_until < :now" if force else "attribute_not_exists(pk)"
    values: dict = {":holder": holder, ":now": now}
    try:
        table.put_item(
            Item={**_claim_key(day, dry_run), "claimed_by": holder, "lease_until": now + LEASE_S, "ttl": now + _KEEP_S},
            ConditionExpression=free,
            **({"ExpressionAttributeValues": {k: v for k, v in values.items() if k in free}} if ":" in free else {}),
        )
        return True
    except Exception as e:  # noqa: BLE001 — told apart below; a broken claim must not cost the brief its narratives
        if isinstance(e, ClientError) and e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            logger.info(f"[coach-cadence] the {holder} narratives of {day} give way: the day's roster is already claimed")
            return False
        logger.error(f"[coach-cadence] the claim on the narratives of {day} could not be written ({holder}): {e}")
        return holder == SCHEDULED


def release(table, day: str, *, dry_run: bool, logger) -> None:
    """End a claim's lease. The row stays: it is what refuses a second request for the day."""
    try:
        table.update_item(Key=_claim_key(day, dry_run), UpdateExpression="SET lease_until = :done", ExpressionAttributeValues={":done": 0})
    except Exception as e:  # noqa: BLE001 — the lease runs out by itself
        logger.warning(f"[coach-cadence] the claim on the narratives of {day} was not released, it expires by itself: {e}")


def scheduled_roster(to_run: list, table, day: str, *, dry_run: bool, logger) -> list:
    """The roster the scheduled stage may run: `to_run`, or nothing while a request is writing the same day's narratives.
    A day without a roster claims nothing."""
    return to_run if to_run and claim(table, day, SCHEDULED, dry_run=dry_run, logger=logger) else []


def roster(ai_calls) -> list:
    """(domain, call, label) per coach. The training seat is retired — its `_v2_text` stays "" so renderers never show it."""
    return [
        ("sleep", ai_calls.call_sleep_coach_v2, "Sleep"),
        ("nutrition", ai_calls.call_nutrition_coach_v2, "Nutrition"),
        ("mind", ai_calls.call_mind_coach_v2, "Mind"),
        ("physical", ai_calls.call_physical_coach_v2, "Physical"),
        ("glucose", ai_calls.call_glucose_coach_v2, "Glucose"),
        ("labs", ai_calls.call_labs_coach_v2, "Labs"),
        ("explorer", ai_calls.call_explorer_coach_v2, "Explorer"),
    ]


def run_roster(to_run: list, held: set, data: dict, profile: dict, ai_calls, logger) -> dict:
    """{domain: text} for the coaches in `to_run`; a domain a gate held is added to `held` (#966) and answers ""."""
    texts = {}
    for cid, call, label in to_run:
        try:
            raw = call(data, profile)
            if isinstance(raw, ai_calls.CoachHold):
                # #966: deliberate gate hold — terminal. Render nothing for this
                # domain AND suppress its legacy fallback in the brief.
                held.add(cid)
                logger.info(f"{label} Coach V2 HELD by {raw.reason} gate — terminal for this domain, legacy fallback skipped (#966)")
                raw = None
            texts[cid] = raw or ""
            if raw:
                logger.info(f"{label} Coach V2: {raw[:80]}")
            elif cid not in held:
                logger.info(f"{label} Coach V2 returned None — will use legacy")
        except Exception as e:  # noqa: BLE001 — one coach never costs the others
            logger.warning(f"{label} Coach V2 failed (non-blocking): {e}")
    return texts


def run_on_demand(
    data: dict, profile: dict, *, day: str, table, ai_calls, lambda_client_factory, persist: bool, force: bool, logger
) -> dict:
    """The roster for `day` and its ensemble digest, and nothing else of the brief. Refused when the day is claimed."""
    from coach import narrative_cadence

    if not claim(table, day, REQUEST, dry_run=not persist, logger=logger, force=force):
        return {"statusCode": 200, "skipped": "already_claimed", "day": day}
    try:
        ai_calls._comp_results_cache = None  # one computation per run, as the scheduled stage does
        held: set = set()
        texts = run_roster(roster(ai_calls), held, data, profile, ai_calls, logger)
        written = sorted(cid for cid, text in texts.items() if text)
        digest = narrative_cadence.fan_out_ensemble(lambda_client_factory, persist, day, bool(written), logger)
        return {"statusCode": 200, "narratives_on_demand": day, "written": written, "held": sorted(held), "ensemble_digest": digest}
    finally:
        release(table, day, dry_run=not persist, logger=logger)
