"""adherence_lift_swap.py — a lifting substitution linked to the programmed slot it replaced (#6379).

THE DEFECT. Adherence matched performed exercises to programmed slots by template id alone. When the gym had no pec deck
and he did a chest-fly machine in its place, the record read the slot `missing` AND the substitute `extra` — one real
movement graded as two failures — three weeks running. Cardio has linked its swaps to the block since #5374/#5796
(`adherence_calc._extra_cardio_shapes`); lifting never did.

THE RULE (mirrors the cardio swap: exactly one missing, exactly one performed, never a guess). A programmed LIFTING slot
with no performed set is linked to a performed exercise the routine did not program when both:

  * credit the same catalog `primary_muscle` (the planner key `per_muscle` already reads), and
  * classify the same by `program_structure.classify_movement` — the same anchor family, or both accessories — so a fly
    never credits a press slot and an accessory never stands in for an anchor;

AND that (muscle, class) group holds exactly one missing slot and exactly one such performed exercise. Two missing chest
accessories and one performed fly link nothing: which slot it replaced is not knowable from the log (ADR-104). An
exercise the catalog cannot place (no entry, `other`/`cardio`/unknown muscle) never links; cardio stays with its own
swap logic. A pair the owner ruled DIFFERENT movements (the alias registry's `split` map, #5773 — the overhead cable
triceps extension for the neutral-arm one) is never linked: his ruling is that it grades as one missing + one extra.

A linked slot is graded on the substitute's sets (its sets done, its intensity against the slot's own ceiling) and
names it in `substituted_by`; the substitute leaves `extra`, and the session's `substitutions` lists each link with its
basis. Pure: the catalog and the titles come in from `calculate_adherence`.
"""

from __future__ import annotations

from typing import Any, Callable

from training.program_structure import classify_movement

_NO_PURPOSE = frozenset({"", "other", "unknown", "cardio"})


def _purpose(entry: dict[str, Any], title: str) -> tuple[str, str] | None:
    """(primary muscle, movement class) — the 'same purpose' key — or None when the catalog cannot place it."""
    muscle = str((entry or {}).get("primary_muscle") or "")
    cls = classify_movement(title) if title else ""
    if muscle in _NO_PURPOSE or not cls or cls == "cardio":
        return None
    return muscle, cls


def _catalog_by_tid(catalog: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for key, entry in (catalog.get("movements") or {}).items():
        tid = str((entry or {}).get("hevy_template_id_hint") or "").strip().upper()
        if tid:
            out.setdefault(tid, (key, entry))
    return out


def link(
    programmed: list[dict[str, Any]],
    performed_by_tid: dict[str, int],
    catalog: dict[str, Any],
    entry_of: Callable[[str], dict[str, Any]],
    title_of: Callable[[str], str],
    kind_of: Callable[[str], str],
    never: frozenset[frozenset[str]] = frozenset(),
) -> dict[str, dict[str, Any]]:
    """{programmed slot template id: the link record} for every slot a same-purpose performed exercise replaced.

    `programmed` is `calculate_adherence`'s list (movement_key, template_id); `performed_by_tid` its performed set counts
    by (alias-resolved) template id. `entry_of` / `title_of` / `kind_of` are adherence_calc's own catalog lookups, so a
    slot is placed exactly as `per_muscle` and the intensity default place it. `never` holds upper-cased template-id pairs
    the owner ruled distinct (the registry's `split`), which are never linked."""
    programmed_tids = {p["template_id"] for p in programmed if p.get("template_id")}
    missing: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for p in programmed:
        if not p.get("template_id") or performed_by_tid.get(p["template_id"], 0) or kind_of(p["movement_key"]) != "lifting":
            continue
        key = _purpose(entry_of(p["movement_key"]), title_of(p["movement_key"]))
        if key:
            missing.setdefault(key, []).append(p)
    if not missing:
        return {}
    by_tid = _catalog_by_tid(catalog)
    extra: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for tid, n in performed_by_tid.items():
        hit = by_tid.get(str(tid).upper()) if n and tid not in programmed_tids else None
        if hit is None or kind_of(hit[0]) != "lifting":
            continue
        key = _purpose(hit[1], str(hit[1].get("title") or ""))
        if key:
            extra.setdefault(key, []).append((tid, hit[0]))
    out: dict[str, dict[str, Any]] = {}
    for key, slots in missing.items():
        subs = extra.get(key) or []
        if len(slots) == 1 and len(subs) == 1 and frozenset({str(subs[0][0]).upper(), str(slots[0]["template_id"]).upper()}) not in never:
            tid, sub_key = subs[0]
            out[slots[0]["template_id"]] = {
                "slot": slots[0]["movement_key"],
                "template_id": tid,
                "movement_key": sub_key,
                "basis": {"primary_muscle": key[0], "movement_class": key[1]},
            }
    return out
