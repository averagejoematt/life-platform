"""equipment_access.py — the ONE answer to "can the gym serve this movement?", read by every prescriber (#6379).

THREE LAYERS SAY A MOVEMENT CANNOT BE SERVED AT home_gym
  1. the owner's charter list `equipment.not_available` (owner-editable, owner ruling 2026-10-18 on #5075): an item names a
     catalog key, the catalog entry's equipment or a word of its title (`variant_rotation._unavailable`, the one matcher);
  2. the exercise library's home_gym availability over its gym inventory (`selection_engine.availability`): a movement or
     an item held `unknown` is never served (owner rulings 2026-11-11 and 2026-11-14);
  3. the owner-private overlay's `availability_learned`: a "my gym doesn't have X" note, owner-confirmable (the same
     function, handed the overlay).

THE DEFECT. Each prescriber read its own subset. The accessory selection read all three; the rotation pools 1 and 2 (never
the overlay); the session fit, the chat draft's equipment check, the week's volume fills and anchor commitments, the pain
route and the selection critic 2 and 3 (never the charter list); the cardio machine 2 alone; the Minimum Viable Session
sibling and the disruption short session none. So a movement one layer refused was still prescribed by every path that
skipped that layer — the shape of the 11-09/11-16/11-23 pec deck, which reached him through a path the library's verdict
never reached.

THE RULE. `why(key, ...)` is the first layer that refuses a catalog key, as `(source, reason)`, else None. A key the library
cannot place is judged by the charter list alone (the library's own rule: it never judges a movement it does not hold).
`judge(catalog)` reads the layers once and returns a per-key judge for a caller that holds no context. Pure apart from the
fail-soft reads when the caller passes none (no library read = the charter list alone, as before the library existed).
"""

from __future__ import annotations

from typing import Any, Callable

ISSUE = "#6379"
CHARTER = "charter"
LIBRARY = "library"


def missing() -> list[str]:
    """The charter's `equipment.not_available` list (one cached charter read)."""
    from training import variant_rotation as vr

    return vr.not_available()


def charter_hit(key: str, catalog_entry: dict[str, Any] | None, not_available: list[str]) -> str | None:
    """Why the charter's list refuses `key` (the rotation's own wording), else None."""
    from training import variant_rotation as vr

    hit = vr._unavailable(str(key), catalog_entry or {}, not_available)
    return f"on the charter's equipment.not_available list ({hit!r})" if hit else None


def why(
    key: str | None,
    catalog: dict[str, Any],
    lib: dict[str, Any] | None,
    overlay: dict[str, Any] | None,
    *,
    not_available: list[str] | None = None,
    idx: dict[str, dict[str, str]] | None = None,
    inventory: dict[str, Any] | None = None,
) -> tuple[str, str] | None:
    """(source, reason) for the first layer that refuses catalog key `key` at home_gym, else None (module doc)."""
    from training import selection_engine as se

    if not key:
        return None
    hit = charter_hit(key, catalog.get(key), missing() if not_available is None else not_available)
    if hit:
        return CHARTER, hit
    if not isinstance(lib, dict):
        return None
    lid = (se.key_index(lib, catalog) if idx is None else idx)["to_lib"].get(key)
    entry = (lib.get("movements") or {}).get(lid) if lid else None
    if entry is None:
        return None
    reason = se.availability(entry, lib, overlay, inventory)
    return (LIBRARY, reason) if reason else None


def for_ctx(key: str | None, ctx: dict[str, Any]) -> str | None:
    """`why` over a live-session context (`lib`, `catalog`, `idx`, `overlay`; the charter list is read once onto it)."""
    if "missing" not in ctx:
        ctx["missing"] = missing()
    got = why(key, ctx["catalog"], ctx["lib"], ctx.get("overlay"), not_available=ctx["missing"], idx=ctx.get("idx"))
    return got[1] if got else None


def judge(catalog: dict[str, Any], lib: Any = ..., overlay: Any = ...) -> Callable[[str], str | None]:
    """A per-key judge over one read of every layer (fail-soft: an unreadable library leaves the charter list alone)."""
    from training import selection_engine as se

    lib = se.load_library_failsoft() if lib is ... else lib
    overlay = (se.load_overlay_failsoft() if isinstance(lib, dict) else None) if overlay is ... else overlay
    ctx = {"catalog": catalog, "lib": lib, "overlay": overlay, "missing": missing()}
    ctx["idx"] = se.key_index(lib, catalog) if isinstance(lib, dict) else None
    return lambda key: for_ctx(key, ctx)
