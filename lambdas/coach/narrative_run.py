"""narrative_run.py — run the long per-coach narratives: the daily brief's stage, and a run a person asks for (#6748).

`run_roster` is the loop the daily brief has always run on a narrative day, moved here so the two callers share it.
Which days have a roster at all is `coach.narrative_cadence`; this module never decides that.

THE ON-DEMAND RUN. ``{"narratives_on_demand": true}`` on the daily-brief function writes the narratives for today, on
any day, in the modes whose catalogue row accepts an on-demand run (`full`, `weekly`, `on_demand`) while the on-demand
switch is on. In `consolidated` and `off` it is refused before anything is read. It goes through the brief's own data
steps, so the coaches read the same facts as on a scheduled day, and it stops after the narratives and their ensemble
digest: no email is sent, no score, habit or guidance row is written, and the send record of the real brief is neither
read nor changed. It writes for today only. Nothing missed during a pause is generated.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

EVENT_KEY = "narratives_on_demand"


def requested(event: Mapping[str, Any]) -> bool:
    """True only for an exact ``true``: a truthy string on a scheduled event must not turn the brief into this."""
    return event.get(EVENT_KEY) is True


def refusal(logger) -> Optional[dict]:
    """The result of a request the operating profile does not accept, or None when it may run."""
    from ai import operating_profile, operating_profile_catalogue as cat

    if operating_profile.allowed(cat.COACH_NARRATIVES, cat.ON_DEMAND):
        return None
    mode = operating_profile.mode(cat.COACH_NARRATIVES)
    logger.info(f"[coach-cadence] on-demand narratives refused: the operating profile does not accept them (mode {mode})")
    return {"statusCode": 200, "skipped": "operating_profile", "key": cat.COACH_NARRATIVES, "mode": mode}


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


def run_on_demand(data: dict, profile: dict, *, day: str, ai_calls, lambda_client_factory, persist: bool, logger) -> dict:
    """The roster for `day` and its ensemble digest, and nothing else of the brief."""
    from coach import narrative_cadence

    ai_calls._comp_results_cache = None  # one computation per run, as the scheduled stage does
    held: set = set()
    texts = run_roster(roster(ai_calls), held, data, profile, ai_calls, logger)
    written = sorted(cid for cid, text in texts.items() if text)
    digest = narrative_cadence.fan_out_ensemble(lambda_client_factory, persist, day, bool(written), logger)
    return {"statusCode": 200, "narratives_on_demand": day, "written": written, "held": sorted(held), "ensemble_digest": digest}
