"""coach_packet_deviations.py — the last session's off-script choices, on the coach-session packet (#6478).

`training.session_deviations.read` is the pure core. This module GETS its three inputs and hands them over:

  * the session   — the newest Pacific day with a Hevy workout in the `DEVIATION_LOOKBACK_DAYS` before target_date,
                    through the ONE sanctioned Hevy read (`tools_strength._read_hevy_all_phases`); on that day the
                    newest workout whose stored adherence MATCHED a routine (a second, ad hoc log the same day — a
                    stretch, a walk — is not the program session);
  * the routine   — `routine_repo.get_current(adherence.matched_routine_id)`: the routine ingest graded it against;
  * the templates — the movement -> template resolution adherence itself uses (`adherence_calc._ir_movement_to_template`
                    over the catalog and the template cache), and performed ids put through adherence's ONE alias table
                    (`adherence_calc.canonical_template_ids`), so a slot and its sets meet the way the stored counts did.

READ-ONLY: nothing here writes, and the field is OWNER-ONLY (the packet is the owner's coaching chat).

READ STATES

  measured  the last session matched a routine; `deviations` may be EMPTY — an as-prescribed session is an answer;
  absent    no Hevy workout in the window, or the last session day has no matched routine (ad hoc, ambiguous, or
            ingested before adherence was stored) — the detail says which;
  read_failed  the Hevy read or the routine read raised (via the packet's `_wrap`).
"""

from __future__ import annotations

from typing import Any

from common.pacific_time import pacific_weekday, shift_day_key

ISSUE = "#6478"
DEVIATION_LOOKBACK_DAYS = 7

SOURCE = (
    "mcp.coach_packet_deviations (#6478) -> training.session_deviations.read: the newest Hevy session day before target_date "
    f"(tools_strength._read_hevy_all_phases, last {DEVIATION_LOOKBACK_DAYS} days), its workout with a matched stored adherence, "
    "the routine it was graded against (routine_repo.get_current), template ids through adherence_calc's own resolver + alias "
    "table; at most 3 off-script choices with a one-line why from the charter; owner-only; never the next prescription"
)


def _template_maps(ir: Any) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """(movement_key -> template id, alias id -> canonical id, movement_key -> catalog title), adherence's own lookups."""
    from health import adherence_calc as ac

    catalog, cache = ac._load_catalog(), ac._load_template_cache()
    titles_registry = ac._load_template_aliases().get("titles", {})
    tmap: dict[str, str] = {}
    titles: dict[str, str] = {}
    for ex in getattr(ir, "exercises", []) or []:
        key = getattr(ex, "movement_key", "") or ""
        tid = ac._ir_movement_to_template(catalog, key, cache)
        if tid:
            tmap[key] = str(tid)
        title = ac._movement_title_for_classification(key, catalog, titles_registry)
        if title:
            titles[key] = title
    return tmap, ac.canonical_template_ids(), titles


def _canonical(performed: dict[str, Any], canon: dict[str, str]) -> dict[str, Any]:
    exercises = []
    for ex in performed.get("exercises") or []:
        tid = str(ex.get("template_id") or "")
        exercises.append({**ex, "template_id": canon.get(tid.upper(), tid)})
    return {**performed, "exercises": exercises}


def _last_session(target_date: str) -> tuple[dict[str, Any] | None, str]:
    """(the workout row, why not) — the newest matched workout on the newest session day."""
    from mcp.tools_strength import _read_hevy_all_phases

    start, end = shift_day_key(target_date, -DEVIATION_LOOKBACK_DAYS), shift_day_key(target_date, -1)
    items, _phases = _read_hevy_all_phases(start, end)
    rows = [it for it in items or [] if "#WORKOUT#" in str(it.get("sk") or "")]
    if not rows:
        return None, f"no Hevy session in {start}..{end}"
    day = max(str(r.get("date") or "")[:10] for r in rows)
    on_day = [r for r in rows if str(r.get("date") or "")[:10] == day]
    matched = [r for r in on_day if ((r.get("adherence") or {}).get("status")) == "matched"]
    if not matched:
        states = sorted({str((r.get("adherence") or {}).get("status") or "not graded") for r in on_day})
        return None, f"the last session ({day}) has no routine on file to compare against ({', '.join(states)})"
    return max(matched, key=lambda r: str(r.get("start_time") or "")), ""


def deviations_last_session(target_date: str) -> tuple[Any, dict[str, Any]]:
    """The packet reader: (value, status) for `deviations_last_session`."""
    from training import routine_repo, session_deviations
    from training.plan_engine import ABSENT, MEASURED, input_status

    row, why_not = _last_session(target_date)
    if row is None:
        return None, input_status(ABSENT, why_not)
    adherence = row.get("adherence") or {}
    ir = routine_repo.get_current(str(adherence.get("matched_routine_id") or ""))
    if ir is None:
        return None, input_status(ABSENT, f"routine {adherence.get('matched_routine_id')} is no longer on file")
    tmap, canon, titles = _template_maps(ir)
    out = session_deviations.read(ir, _canonical(row, canon), adherence, tmap, titles=titles)
    day = str(row.get("date") or "")[:10]
    value = {
        "session": {
            "date": day,
            "weekday": pacific_weekday(day),
            "title": row.get("title"),
            "routine_id": adherence.get("matched_routine_id"),
        },
        **out,
        "how_to_use": (
            "Owner-only. When `deviations` is non-empty, ask `question` ONCE (one line: the plan card's opening question or one "
            "'worth knowing' bullet), listen, then give the item's `why` in plain words — never scold, never re-argue. Record "
            "his reason with log_decision (decision = what was prescribed, followed=false, override_reason = his words, "
            "source='mcp', NO note). `rule`: a deviation is never the next prescription."
        ),
    }
    return value, input_status(MEASURED)
