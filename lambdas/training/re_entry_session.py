"""re_entry_session.py — the program session's re-entry sibling: the day's ROLE at one working set a movement (#6378).

Live finding (Hevy end-to-end review, 2026-11-29): after a layoff the re-entry routine was the same for upper_heavy,
shoulders_arms and upper_volume (machine chest press, pulldown, reverse pec deck, curl, pushdown), because the program
path called the muscle-budget generator's `routine_generator._make_re_entry`, which picks skill-tier-1 movements for the
archetype's target muscles. A shoulders-and-arms re-entry had no overhead press and no lateral raise, and the rotation,
the deload and the charter's `equipment.not_available` list never reached it.

The program path's re-entry is now built HERE from the role's own prescription as it was served
(`full_body_session._prescription`: the template's anchors and its accessory slots as rotated, after the deload trim and
the live pass): every template exposure — never a weekly-plan fill (`live_added`) — at ONE working set (its first set's
reps, or a carry's distance), unpaired with its own rest back, minus anything on the charter's `equipment.not_available`
list (`variant_rotation.not_available`, the owner-editable list the rotation already honours). No load is prescribed (a
re-entry never carried one). The muscle-budget path keeps `routine_generator._make_re_entry` unchanged.
"""

from __future__ import annotations

from typing import Any

from training import program_structure, session_shape, variant_rotation
from training.movement_catalog import credited_muscle
from training.routine_ir import RoutineSpec

RULE = "re-entry = the role's own served session (anchors + accessories as rotated), one working set each, nothing added (#6378)"


def _one_set(e: dict[str, Any]) -> list[dict[str, Any]]:
    """The exposure's re-entry set: one working set at its first set's reps (a carry: its distance)."""
    first = (e.get("sets") or [{}])[0]
    if first.get("distance_meters"):
        return [{"kind": "working", "distance_meters": int(first["distance_meters"])}]
    return [{"kind": "working", "reps": list(first.get("reps") or [8, 12])}]


def _rest(e: dict[str, Any]) -> int:
    """Its own rest: a superset member's `rest_unpaired_seconds`, an unpaired exposure's own, else its type's."""
    spec = program_structure.EXPOSURES.get("accessory" if e.get("kind") == "accessory" else str(e.get("intensity")))
    own = e.get("rest_unpaired_seconds") if e.get("superset_id") is not None else e.get("rest_seconds")
    return int(own or (spec or program_structure.EXPOSURES["accessory"])["rest_seconds"])


def re_entry_prescription(rx: dict[str, Any], catalog_movements: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """(the re-entry prescription, its rationale lines) from the role's served prescription `rx`. Pure."""
    missing = variant_rotation.not_available()
    exposures: list[dict[str, Any]] = []
    lines: list[str] = []
    for e in rx.get("exposures") or []:
        key = e.get("movement_key")
        if not key or not e.get("sets") or e.get("live_added"):
            continue  # unresolved, emptied by a trim, or a weekly-plan fill (re-entry adds nothing)
        hit = variant_rotation._unavailable(str(key), catalog_movements.get(str(key)) or {}, missing)
        if hit:
            lines.append(f"re-entry: {key} left out — on the charter's equipment.not_available list ({hit!r})")
            continue
        one = {k: v for k, v in e.items() if k not in ("superset_id", "rest_unpaired_seconds", "station_unpaired")}
        exposures.append({**one, "sets": _one_set(e), "rest_seconds": _rest(e)})
    return {**rx, "exposures": exposures, "supersets": None, "time_trim": None}, lines


def role_re_entry(
    inputs: Any, archetype: str, rx: dict[str, Any], catalog: dict[str, Any], sibling_id: str, deload: bool = False
) -> RoutineSpec:
    """The re-entry RoutineSpec for the program role `rx['session_role']` (`full_body_session.full_body_routines`)."""
    from training import warmup_sets
    from training.full_body_session import _blocks_from_prescription  # late: full_body_session imports this module
    from training.routine_generator import _new_routine_id, _now_iso

    movements = catalog.get("movements") or {}
    re_rx, lines = re_entry_prescription(rx, movements)
    blocks, _used, unresolved = _blocks_from_prescription(re_rx, catalog, None, "off")
    budget: dict[str, int] = {}
    for b in blocks:
        muscle = credited_muscle(movements.get(b.movement_key)) or "unknown"  # #6384: a volume credit counts
        budget[muscle] = budget.get(muscle, 0) + warmup_sets.working_set_count(b.sets)
    role = str(rx.get("session_role") or "")
    rationale = [
        f"re-entry mode — {rx.get('role_label') or role}: {RULE}",
        *lines,
        *[f"UNRESOLVED — {u}" for u in unresolved],
    ]
    if deload:
        rationale.append("deload: the deload week's session at re-entry volume; no load is prescribed")
    return RoutineSpec(
        routine_id=_new_routine_id(inputs.target_date, archetype, "re_entry"),
        target_date=inputs.target_date,
        archetype=archetype,
        variant="re_entry",
        title=f"Re-entry — {inputs.target_date}",
        notes="Re-entry after a break. Deliberately easy. No accumulated guilt-debt.",
        version=1,
        created_at=_now_iso(),
        created_by="cron",
        source_action="re_entry",
        status="draft",
        sibling_routine_id=sibling_id,
        exercises=blocks,
        budget_used=budget,
        inputs_snapshot={
            "variant": "re_entry",
            "days_since_last_workout": inputs.days_since_last_workout,
            "session_role": role,
            "deload": bool(deload),
            "rule": RULE,
        },
        rationale=rationale,
        caps={"total_sets": max(15, len(blocks)), "session_minutes": session_shape.lifting_minutes_cap()},  # the charter ceiling
    )
