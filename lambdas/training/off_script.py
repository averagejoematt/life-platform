"""off_script.py — his off-script sets never become the pattern (owner ruling 1, 2026-11-30; #6468).

THE RULING. The heavy days are expert-designed prescriptions; going off script is his choice and never becomes the established
pattern. A performed set ABOVE the prescription — heavier than the prescribed load: a ramp set, an exploration set, an extra
pyramid set — never sets the next load, never holds a load, and never raises a floor.

THE SPECIMENS (2026-11-30 Hevy workflows review, sc-1): a lat pulldown held at one 200 x 5 ramp set against 160 working loads
(the live model's reference was the heaviest set by kg), and a squat whose 275 x 3 @ 9.5 against a 255 prescription became the
reference the next heavy day stepped down from.

ONE DEFINITION, read by every load path: a set is OFF SCRIPT when its load is over the load the routine he performed prescribed
for that movement (`TOLERANCE_KG` is a float guard, not a threshold). A load reader reads an exposure's on-script sets; an
exposure with NO set at or under the prescription is read AT the prescription (`read_sets`) — the day still counts, its load
never does. The prescription is the heaviest working load of the
movement in the pushed routine he performed (`hevy_routine_id`, the same join the RPE calibration marks use), the routine of
that Hevy id whose target date is the latest on or before the workout (a Hevy routine re-used across days). No prescription on
file (a Flex session, a routine older than the window, a failed read): nothing is off script by this rule — the rep-floor
reference (`live_load.on_script`) still keeps a sub-floor ramp set from being the reference.

`stamp` writes `prescribed_kg` onto the history-index sessions (the field `load_progression._fell_short` already reads);
`on_script_sets` is the readers' one filter. I/O is `load_failsoft` alone (one Query of the routine index + the current
pointers, in flight together); everything else is pure.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

logger = logging.getLogger(__name__)

ISSUE = "#6468"
RULING = "owner ruling 1, 2026-11-30: performed sets above the prescription never set the next load, hold a load or raise a floor"

TOLERANCE_KG = 0.5
"""A float guard only: a logged 160 lb is 72.57 kg against a prescribed 72.5748 — never a plate (2.5 lb is 1.13 kg)."""

LOOKBACK_DAYS = 63
"""The window the prescriptions are read over: the live model's `history_days` (56) plus a week, so every exposure either load
model reads as recent has its prescription on file. platform-proposed."""

_WARMUP = ("warmup", "warm_up", "warm-up")


def _f(v: Any) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def prescribed_loads(exercises: Iterable[Any], movements: dict[str, Any]) -> dict[str, float]:
    """{Hevy template id -> the heaviest prescribed working load (kg)} of one routine's exercises (IR blocks or their stored
    dicts). A movement the catalog cannot name a template for is left out (no prescription, nothing off script)."""
    out: dict[str, float] = {}
    for ex in exercises or []:
        get = ex.get if isinstance(ex, dict) else (lambda k, _e=ex: getattr(_e, k, None))
        key = str(get("movement_key") or "")
        hint = (movements.get(key) or {}).get("hevy_template_id_hint") or (key[len("tmpl:") :] if key.startswith("tmpl:") else "")
        tid = str(hint or "").upper()  # a committed routine names some blocks by template (`tmpl:<id>`)
        if not tid:
            continue
        for s in get("sets") or []:
            sget = s.get if isinstance(s, dict) else (lambda k, _s=s: getattr(_s, k, None))
            kg = _f(sget("weight_kg"))
            if kg and kg > 0 and str(sget("type") or "normal").lower() not in _WARMUP:
                out[tid] = max(out.get(tid, 0.0), kg)
    return out


def prescription_map(routines: Iterable[dict[str, Any]], movements: dict[str, Any]) -> dict[str, list[tuple[str, dict[str, float]]]]:
    """{Hevy routine id -> [(target date, {template id -> kg})]} from pushed routines (stored items or dicts with
    `hevy_routine_id`, `target_date`, `exercises`). Pure."""
    out: dict[str, list[tuple[str, dict[str, float]]]] = {}
    for r in routines or []:
        hid = str(r.get("hevy_routine_id") or "")
        if not hid or str(r.get("status") or "").lower() == "archived":
            continue
        loads = prescribed_loads(r.get("exercises") or [], movements)
        if loads:
            out.setdefault(hid, []).append((str(r.get("target_date") or ""), loads))
    for rows in out.values():
        rows.sort(key=lambda x: x[0])
    return out


def prescribed_kg(pmap: dict[str, list[tuple[str, dict[str, float]]]] | None, hevy_routine_id: Any, day: str, tid: str) -> float | None:
    """The load the routine he performed prescribed for template `tid`, or None. Time-aware: of the routines sharing this Hevy
    id, the one whose target date is the latest on or before `day` (else the earliest)."""
    rows = (pmap or {}).get(str(hevy_routine_id or "")) or []
    if not rows:
        return None
    before = [r for r in rows if r[0] and r[0] <= str(day or "")[:10]]
    loads = (before[-1] if before else rows[0])[1]
    return loads.get(str(tid or "").upper())


def is_off_script(kg: Any, prescribed: float | None) -> bool:
    """A set heavier than the prescription (ruling 1). No prescription: never."""
    v = _f(kg)
    return prescribed is not None and v is not None and v > float(prescribed) + TOLERANCE_KG


def reference_kg(sets: Iterable[tuple[float, int]], rep_lo: int | None) -> float | None:
    """The exposure's REFERENCE load over its on-script (load, reps) pairs — the ONE rule both load models read (#6468):
    the heaviest load of a set that met the slot's rep floor, so a heavier set under the floor (a ramp or exploration set:
    200 x 5 over 160 x 10s) is never the reference; with no set at the floor (a real miss) the working load — the load
    carrying the most sets, the heavier on a tie — so the under-the-floor rules still see the miss. None: no sets."""
    pairs = [(float(kg), int(reps)) for kg, reps in sets or []]
    if not pairs:
        return None
    met = [kg for kg, reps in pairs if reps >= int(rep_lo or 0)]
    if met:
        return max(met)
    n: dict[float, int] = {}
    for kg, _r in pairs:
        n[round(kg, 1)] = n.get(round(kg, 1), 0) + 1
    best = max(n, key=lambda kg: (n[kg], kg))
    return max(kg for kg, _r in pairs if round(kg, 1) == best)


def read_sets(sets: list[dict[str, Any]] | None, prescribed: Any, key: str = "weight_kg") -> list[tuple[int, dict[str, Any]]]:
    """The (index, set) pairs a LOAD reader reads from one exposure (ruling 1): every set when no prescription is on file; else
    the sets at or under it; and when EVERY set was above it, each set read AT the prescription (`off_script_kg` keeps what he
    logged) — he did at least what was prescribed, so the prescription's load is the evidence, never his heavier one (the
    next load progresses the prescription by its own rule; it never jumps to the off-script load, and never forgets the day)."""
    rx = _f(prescribed)
    pairs = list(enumerate(sets or []))
    if rx is None:
        return pairs
    on = [(i, s) for i, s in pairs if not is_off_script(s.get(key), rx)]
    return on or [(i, {**s, key: rx, "off_script_kg": s.get(key)}) for i, s in pairs]


def on_script_sets(session: dict[str, Any], key: str = "weight_kg") -> list[dict[str, Any]]:
    """The session's sets as a load reader reads them against its stamped prescription (`prescribed_kg`, `stamp`; `read_sets`)."""
    return [s for _i, s in read_sets(session.get("sets"), session.get("prescribed_kg"), key)]


def session_top(session: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    """(top load, sets) of one history-index session as a load reader reads it: its stored `top_weight_kg` and sets when no
    prescription is stamped, else over `on_script_sets` (the band best, `routine_generator.band_matched_best`)."""
    if session.get("prescribed_kg") is None:
        return float(_f(session.get("top_weight_kg")) or 0.0), list(session.get("sets") or [])
    sets = on_script_sets(session)
    return max((_f(s.get("weight_kg")) or 0.0 for s in sets), default=0.0), sets


def stamp(index: dict[str, list[dict[str, Any]]], pmap: dict[str, list[tuple[str, dict[str, float]]]] | None) -> int:
    """IN PLACE: `prescribed_kg` on every history-index session (template id -> sessions with `hevy_routine_id`, `date`) whose
    routine prescribed the movement. Returns the number stamped."""
    n = 0
    for tid, sessions in (index or {}).items():
        for s in sessions or []:
            kg = prescribed_kg(pmap, s.get("hevy_routine_id"), str(s.get("date") or ""), tid)
            if kg is not None:
                s["prescribed_kg"] = kg
                n += 1
    return n


def load_failsoft(table: Any, start: str, movements: dict[str, Any] | None = None) -> dict[str, list[tuple[str, dict[str, float]]]]:
    """The prescription map of every pushed routine with a target date from `start` on: one Query of the routine index, then
    the current pointers (in flight together). {} when any read fails — absence then reads as no prescription (the rep-floor
    rule still holds), never as a guessed one."""
    from concurrent.futures import ThreadPoolExecutor

    from boto3.dynamodb.conditions import Key

    from training.routine_repo import INDEX_PK, _pk

    try:
        if movements is None:
            from training.logging_conventions import catalog_movements

            movements = catalog_movements()
        rows: dict[str, dict[str, Any]] = {}
        kwargs: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(INDEX_PK) & Key("sk").gte(f"DATE#{start}")}
        while True:
            resp = table.query(**kwargs)
            rows |= {
                str(r["routine_id"]): r
                for r in resp.get("Items", [])
                if str(r.get("hevy_routine_id") or "").strip() and r.get("routine_id")
            }
            if not resp.get("LastEvaluatedKey"):
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

        def _current(rid: str) -> dict[str, Any] | None:
            item = table.get_item(Key={"pk": _pk(rid), "sk": "VERSION#current"}).get("Item")
            row = rows[rid]  # the index row names the Hevy routine and the day even when the pointer's copy does not
            return item and {
                **item,
                "hevy_routine_id": item.get("hevy_routine_id") or row.get("hevy_routine_id"),
                "target_date": row.get("target_date") or item.get("target_date"),
            }

        with ThreadPoolExecutor(max_workers=max(1, min(len(rows), 8))) as pool:
            items = [i for i in pool.map(_current, sorted(rows)) if i]
        return prescription_map(items, movements or {})
    except Exception as e:  # noqa: BLE001 — fail-soft: no prescription on file is the rep-floor rule alone
        logger.warning("off-script: prescription read failed (%s) — no set is read as off script this run", type(e).__name__)
        return {}
