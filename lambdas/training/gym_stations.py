"""gym_stations.py — a superset may hold at most ONE fixed gym station (#6392, owner-endorsed 2026-11-29).

He trains in a commercial gym. A superset whose two members need two fixed stations (a lateral raise machine and a bench
across the floor; an incline bench and the cable stack) cannot be run as a superset there: someone takes the other station
between rounds. On 2026-11-18 he split the incline curl + rope pushdown pair himself; on 2026-11-29 the rotation served a
machine lateral raise and a bench reverse fly into the same pair.

The rule:
  * fixed stations are the cable stack, any machine, any bench (flat / incline / adjustable / preacher), any rack or barbell
    station — every library equipment token NOT in `PORTABLE_EQUIPMENT`, including a token this table has never seen
    (fail-safe: an unknown is fixed, so the worst case is an unpaired superset, never an impossible one);
  * portable kit (dumbbells, kettlebells, bands, bodyweight …) travels to the partner's station;
  * a movement's station is the SET of its fixed tokens, read from `config/exercise_library.json` `equipment` (no second
    station table). Two movements fit one station when one's set holds the other's: two moves on the same cable stack, or
    a cable move that itself uses a bench at the stack (the partner's cable is that stack) — anything else is two stations;
  * a movement with no library entry is its own unknown fixed station.

This module only JUDGES a pair. The callers only ever UNPAIR — never add a pair (owner ruling 2026-11-14 on #5811: no pair
without his approval) — and say it on the rationale with `clash`'s line: `session_shape.unpair_station_clashes`, the
draft's post-pass over the charter's slot pairs as served (`full_body_session._prescription`), and the live full-body
anchor pairs (`live_volume._pair_anchors`, via `mark_clash`). The charter's pairs stay by slot upstream, so the rotation's
week arithmetic (`variant_rotation.volume_check`) is unchanged; the time an unpaired pair costs is the draft's time fit's.
#6457: every OTHER writer too — the chat's `draft_custom` unpairs through `superset_stations.unpair_blocks`, and
`manage_hevy_routine commit` refuses a routine that still carries a two-station superset (`superset_stations.commit_refusal`).

Owner ruling 2026-11-29 on #6392, "same station first, then trim" (`RULING`): FIRST the live selection prefers, as a tie-break,
a pair-slot pick that keeps the pair on one station (`station_first.prefer`); THEN a pair still on two stations unpairs and the
75-minute fit trims in its normal order, the trim named on the rationale (`full_body_session._fit_session_shape`).
"""

from __future__ import annotations

from typing import Any, Iterable

PORTABLE_EQUIPMENT: frozenset[str] = frozenset(
    {
        "bodyweight",
        "dumbbell",
        "kettlebell",
        "resistance_band",
        "weight_plate",
        "medicine_ball",
        "ab_wheel",
        "jump_rope",
        "ruck_vest",
        "wrist_roller",
        "hand_gripper",
        "foam_roller",
        "stability_ball",
    }
)
"""The library's equipment tokens (`exercise_library.json` `equipment_vocabulary`) that TRAVEL to the partner's station:
hand-held or worn kit and bodyweight. Every other token is a fixed station — the cable stack, every machine, every bench,
the rack, the barbell and its platform, a bar or a box someone else can take — and so is any token not named anywhere.
Owner-endorsed classes (2026-11-29, #6392): dumbbells, kettlebells, bands, bodyweight; the rest are the same class of
hand-held kit (a plate, a ball, an ab wheel)."""

ISSUE = "#6392"
RULING = "same station first, then trim — owner ruling 2026-11-29, #6392"
_INDEX: dict[str, Any] = {}  # the catalog -> library join last used (`held` keeps both objects alive, so the ids stay theirs)


def station(equipment: Iterable[Any]) -> frozenset[str]:
    """The fixed station a movement needs: its equipment tokens less the portable ones (an unknown token stays — fixed)."""
    return frozenset(str(t) for t in equipment or [] if str(t) not in PORTABLE_EQUIPMENT)


def clash_of(a_equipment: Iterable[Any], b_equipment: Iterable[Any]) -> frozenset[str] | None:
    """None when the two fit one station (or none); else the two stations' tokens together. One fits the other's station
    when its fixed set is a subset of the other's (the same stack; a cable move with its bench at the stack)."""
    a, b = station(a_equipment), station(b_equipment)
    if a <= b or b <= a:
        return None
    return a | b


def _entry(key: Any, lib: dict[str, Any] | None, catalog: dict[str, Any] | None) -> dict[str, Any] | None:
    """The library entry for a movement key: itself a library id, else the catalog key's library id (`key_index`)."""
    from training import selection_engine as se

    movements = (lib or {}).get("movements") or {}
    if str(key) in movements:
        return movements[str(key)]
    if not (lib and catalog):
        return None
    if _INDEX.get("of") != (id(lib), id(catalog)):  # one join per library + catalog pair (both are cached per container)
        _INDEX.update(of=(id(lib), id(catalog)), held=(lib, catalog), to_lib=se.key_index(lib, catalog)["to_lib"])
    lid = _INDEX["to_lib"].get(str(key))
    return movements.get(lid) if lid else None


def _defaults(lib: dict[str, Any] | None, catalog: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if lib is None:
        from training import selection_engine as se

        lib = se.load_library_failsoft()
    if catalog is None:
        from training import logging_conventions

        catalog = logging_conventions.catalog_movements()
    return lib, catalog


def _kit(tokens: Iterable[str], lib: dict[str, Any] | None) -> str:
    vocab = (lib or {}).get("equipment_vocabulary") or {}
    return ", ".join(str(vocab.get(t) or t) for t in sorted(tokens)) or "no station"


def clash(a_key: Any, b_key: Any, lib: dict[str, Any] | None = None, catalog: dict[str, Any] | None = None) -> str | None:
    """The rationale line when `a_key` + `b_key` need two fixed stations; None when the pair fits one. A movement the
    library cannot name is its own unknown fixed station (fail-safe: unpaired)."""
    lib, catalog = _defaults(lib, catalog)
    ea, eb = _entry(a_key, lib, catalog), _entry(b_key, lib, catalog)
    eq_a = (ea or {}).get("equipment") if ea else [f"unknown:{a_key}"]
    eq_b = (eb or {}).get("equipment") if eb else [f"unknown:{b_key}"]
    if clash_of(eq_a, eq_b) is None:
        return None
    ta, tb = (ea or {}).get("title") or str(a_key), (eb or {}).get("title") or str(b_key)
    return (
        f"unpaired: {ta} ({_kit(station(eq_a), lib)}) + {tb} ({_kit(station(eq_b), lib)}) — two fixed stations, "
        f"so each runs alone with its own rest (gym station rule, {ISSUE})"
    )


def mark_clash(a: dict[str, Any], b: dict[str, Any], lib: dict[str, Any] | None = None, catalog: Any = None) -> bool:
    """True when exposures `a` + `b` need two fixed stations — both then carry the line (`station_unpaired`) for the
    rationale, and the caller does not pair them. Pairs nothing itself."""
    line = clash(a.get("movement_key"), b.get("movement_key"), lib, catalog)
    if line:
        a["station_unpaired"] = b["station_unpaired"] = line
    return bool(line)


def station_lines(exposures: list[dict[str, Any]]) -> list[str]:
    """The rationale lines for every pair the station rule unpaired (each line once, in exposure order)."""
    return list(dict.fromkeys(str(e["station_unpaired"]) for e in exposures if e.get("station_unpaired")))
