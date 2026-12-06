"""routine_variants.py — the generator's variant FAMILY of a session: one (date, archetype), every variant (#6476).

A generator draft persists several routines for one session — the ideal and its floor / re-entry / disruption
siblings — each on its own partition, `_new_routine_id(date, archetype, variant)` (#3115). Archiving the ideal used to
leave the siblings live: on 2026-11-29 the archived 11-30 ideal's floor sibling stayed `draft`, unmarked, and the
nightly pre-draft read it as an owner routine and skipped the date. Two readers need the family, so it is named once:
`manage_hevy_routine archive` (archive the siblings too) and the pre-draft (a leftover sibling is stale, not his).

A `draft_custom` routine is never in a family: its id also hashes its hand-authored blocks, so it never equals a
generator id — which is exactly what keeps a genuine chat routine out of both rules.
"""

from __future__ import annotations

from typing import Any

GENERATOR_VARIANTS = ("ideal", "floor", "re_entry", "disruption")  # #5088: the owner-switched short session
"""The variants `routine_generator` persists for a lifting session — with the date and the archetype,
each is one routine PARTITION (`_new_routine_id`, #3115)."""


def family_ids(target_date: str, archetype: str) -> set[str]:
    """The routine ids every generator variant of (date, archetype) lands on."""
    from training.routine_generator import _new_routine_id

    arch = str(archetype or "").lower()
    return {_new_routine_id(str(target_date), arch, variant) for variant in GENERATOR_VARIANTS}


def family_of(ir: Any) -> set[str]:
    """The family `ir` belongs to — empty when it is not a generator routine (a `draft_custom` one, or a foreign id)."""
    ids = family_ids(str(getattr(ir, "target_date", "") or ""), str(getattr(ir, "archetype", "") or ""))
    return ids if getattr(ir, "routine_id", None) in ids else set()
