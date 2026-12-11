"""off_script.py — his off-script sets never become the pattern (owner ruling 1, 2026-11-30; #6468).

THE RULING (owner ruling 1, 2026-11-30, refined the same evening after the #6483 live before/after — charter 1.54.0
`progression.self_raised_load`). The heavy days are expert-designed prescriptions; going off script never becomes the pattern.

  * A CLEAN set above the prescription — heavier than the prescribed load, at or over the slot's rep floor, its RPE logged at
    or under the RPE ceiling — is strength evidence: it is read at no more than ONE implement step over the prescription
    (`read_sets`), so the next load may step up by at most one increment toward it and is never adopted outright. Deadlift
    245 x 5 @ 8.5 against 230 reads as 235 — not 225, not 245.
  * A GRIND above the prescription — under the rep floor, or over the RPE ceiling (or with no RPE logged) — never counts: it
    never sets a load, a floor, a band anchor or an achieved hold. The lat pulldown's 200 x 5 @ 9.5 ramp set against 160 and
    the squat's 275 x 3 @ 9.5 against 255 are grinds by both tests.
  * An INCONSISTENT log (heuristic, `INCONSISTENT_LOAD_RATIO`): one session's sets for a movement at the same reps and the
    same logged RPE at loads more than 1.5x apart (Lying Leg Curl 65 x 12 twice and 125 x 12 once, all RPE 7.5, against 115)
    is unreliable for load-setting — it is read AT the prescription (held there until a clean session sets it), and with no
    prescription on file it is not read at all.

A set at or under the prescription is on script and is read as logged. The prescription is the heaviest working load of the
movement in the pushed routine he performed (`hevy_routine_id`, the same join the RPE calibration marks use), the routine of
that Hevy id whose target date is the latest on or before the workout (a Hevy routine re-used across days). No prescription on
file (a Flex session, a routine older than the window, a failed read): nothing is off script by this rule — the rep-floor
reference (`reference_kg`) still keeps a sub-floor ramp set from being the reference.

ONE RULE, BOTH MODELS: the live model (`live_load.on_script`) and the engine's readers (`recent_load`, `load_ramp.achieved_hold`,
`routine_generator.band_matched_best`, `load_progression.top_sets`) all read an exposure through `read_sets` and pick its
reference with `reference_kg`.

`stamp` writes `prescribed_kg` (the field `load_progression._fell_short` already reads) and `prescribed_step_kg` onto the
history-index sessions; `on_script_sets` is the readers' one filter. I/O is `load_failsoft` alone (one Query of the routine index + the current
pointers, in flight together); everything else is pure.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

logger = logging.getLogger(__name__)

ISSUE = "#6468"
RULING = (
    "owner ruling 1, 2026-11-30 (charter 1.54.0 progression.self_raised_load): a clean set above the prescription moves the next"
    " load at most one implement step toward it; a grind above it never counts"
)

TOLERANCE_KG = 0.5
"""A float guard only: a logged 160 lb is 72.57 kg against a prescribed 72.5748 — never a plate (2.5 lb is 1.13 kg)."""

LOOKBACK_DAYS = 63
"""The window the prescriptions are read over: the live model's `history_days` (56) plus a week, so every exposure either load
model reads as recent has its prescription on file. platform-proposed."""

INCONSISTENT_LOAD_RATIO = 1.5
"""HEURISTIC (owner ruling 2026-11-30, the 11-06 leg curl): two sets of one session at the same reps and the same logged RPE whose
loads differ by more than this factor cannot both be what he lifted — a mis-keyed load or a different machine logged under one
template. Same effort, same reps, half again the load is outside any day-to-day variation; platform-proposed, retune on the
block retro's list of sessions it flagged."""

KG_PER_LB = 0.45359237
_WARMUP = ("warmup", "warm_up", "warm-up")
Rx = list[tuple[str, dict[str, float], dict[str, float]]]


def _f(v: Any) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def prescribed_loads(exercises: Iterable[Any], movements: dict[str, Any]) -> tuple[dict[str, float], dict[str, float]]:
    """({Hevy template id -> the heaviest prescribed working load, kg}, {template id -> one implement step there, kg}) of one
    routine's exercises (IR blocks or their stored dicts). A movement the catalog cannot name a template for is left out (no
    prescription, nothing off script); a committed routine names some blocks by template (`tmpl:<id>`)."""
    loads: dict[str, float] = {}
    steps: dict[str, float] = {}
    for ex in exercises or []:
        get = ex.get if isinstance(ex, dict) else (lambda k, _e=ex: getattr(_e, k, None))
        key = str(get("movement_key") or "")
        entry = movements.get(key) or {}
        tid = str(entry.get("hevy_template_id_hint") or (key[len("tmpl:") :] if key.startswith("tmpl:") else "") or "").upper()
        if not tid:
            continue
        for s in get("sets") or []:
            sget = s.get if isinstance(s, dict) else (lambda k, _s=s: getattr(_s, k, None))
            kg = _f(sget("weight_kg"))
            if kg and kg > 0 and str(sget("type") or "normal").lower() not in _WARMUP:
                loads[tid] = max(loads.get(tid, 0.0), kg)
        if tid in loads:
            steps[tid] = step_kg(loads[tid], entry.get("equipment"))
    return loads, steps


def step_kg(load_kg: float, equipment: Any = None) -> float:
    """ONE implement step at `load_kg` (`rep_scheme.implement_step_lb`; an implement with no fixed step — a stack, an unknown
    one — the charter's `gain_rule.step_lb`), in kg."""
    from training.load_progression import gain_rule
    from training.rep_scheme import implement_step_lb

    lb = implement_step_lb(equipment, float(load_kg) / KG_PER_LB) or _f(gain_rule().get("step_lb")) or 5.0
    return float(lb) * KG_PER_LB


def prescription_map(routines: Iterable[dict[str, Any]], movements: dict[str, Any]) -> dict[str, Rx]:
    """{Hevy routine id -> [(target date, {template id -> kg}, {template id -> step kg})]} from pushed routines (stored items or
    dicts with `hevy_routine_id`, `target_date`, `exercises`). Pure."""
    out: dict[str, Rx] = {}
    for r in routines or []:
        hid = str(r.get("hevy_routine_id") or "")
        if not hid or str(r.get("status") or "").lower() == "archived":
            continue
        loads, steps = prescribed_loads(r.get("exercises") or [], movements)
        if loads:
            out.setdefault(hid, []).append((str(r.get("target_date") or ""), loads, steps))
    for rows in out.values():
        rows.sort(key=lambda x: x[0])
    return out


def _routine(pmap: dict[str, Rx] | None, hevy_routine_id: Any, day: str) -> tuple[str, dict[str, float], dict[str, float]] | None:
    rows = (pmap or {}).get(str(hevy_routine_id or "")) or []
    if not rows:
        return None
    before = [r for r in rows if r[0] and r[0] <= str(day or "")[:10]]
    return before[-1] if before else rows[0]


def prescribed_kg(pmap: dict[str, Rx] | None, hevy_routine_id: Any, day: str, tid: str) -> float | None:
    """The load the routine he performed prescribed for template `tid`, or None. Time-aware: of the routines sharing this Hevy
    id, the one whose target date is the latest on or before `day` (else the earliest)."""
    r = _routine(pmap, hevy_routine_id, day)
    return r[1].get(str(tid or "").upper()) if r else None


def prescribed_step_kg(pmap: dict[str, Rx] | None, hevy_routine_id: Any, day: str, tid: str) -> float | None:
    """One implement step at that prescription (kg), from the same routine as `prescribed_kg`; None when none is on file."""
    r = _routine(pmap, hevy_routine_id, day)
    return r[2].get(str(tid or "").upper()) if r else None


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


def inconsistent(sets: list[dict[str, Any]] | None, key: str = "weight_kg") -> bool:
    """HEURISTIC (`INCONSISTENT_LOAD_RATIO`): two loaded sets at the same reps and the same logged RPE whose loads differ by
    more than the ratio — the session cannot tell what he lifted."""
    seen: dict[tuple[int, float], list[float]] = {}
    for st in sets or []:
        kg, rpe, reps = _f(st.get(key)), _f(st.get("rpe")), int(_f(st.get("reps")) or 0)
        if kg and kg > 0 and rpe is not None and reps > 0:
            seen.setdefault((reps, rpe), []).append(kg)
    return any(max(v) > min(v) * INCONSISTENT_LOAD_RATIO for v in seen.values() if len(v) > 1)


def _ceiling() -> float | None:
    """The default RPE ceiling of an above-prescription set: the compounds band's high end (`effort_ceilings`, charter #5058)."""
    from training.load_progression import effort_limits

    return _f((effort_limits().get("compound") or {}).get("ceiling_rpe"))


def clean(st: dict[str, Any], rep_lo: int | None, ceiling_rpe: float | None) -> bool:
    """A set that is strength evidence, not a grind: at or over the rep floor, its RPE LOGGED at or under the ceiling."""
    rpe, reps = _f(st.get("rpe")), int(_f(st.get("reps")) or 0)
    return reps >= max(1, int(rep_lo or 0)) and rpe is not None and ceiling_rpe is not None and rpe <= float(ceiling_rpe)


def read_sets(
    sets: list[dict[str, Any]] | None,
    prescribed: Any,
    key: str = "weight_kg",
    *,
    rep_lo: int | None = None,
    ceiling_rpe: float | None = None,
    last_set_ceiling_rpe: float | None = None,
    step: float | None = None,
) -> list[tuple[int, dict[str, Any]]]:
    """The (index, set) pairs a LOAD reader reads from one exposure — owner ruling 1 as charter 1.54.0 states it:

    * no prescription on file: every set, as logged (an INCONSISTENT session: none — it cannot set a load);
    * an inconsistent session (`inconsistent`) with a prescription: every set read AT the prescription (`read_at` says so);
    * a set at or under the prescription: as logged;
    * a CLEAN set above it (`clean`: the rep floor `rep_lo`, RPE logged at or under `ceiling_rpe` — the last set under
      `last_set_ceiling_rpe` when given; default the compounds' ceiling): read at no more than the prescription plus ONE
      implement step (`step`, kg; default `step_kg` on the charter's grid) — `logged_kg` keeps what he lifted;
    * a GRIND above it (anything else): not read at all."""
    rx = _f(prescribed)
    pairs = list(enumerate(sets or []))
    if inconsistent(sets, key):
        return [(i, {**s, key: rx, "logged_kg": s.get(key), "read_at": "prescription: inconsistent log"}) for i, s in pairs] if rx else []
    if rx is None:
        return pairs
    ceiling = _ceiling() if ceiling_rpe is None else ceiling_rpe
    cap = rx + (step if step else step_kg(rx))
    last = max((i for i, s in pairs), default=-1)
    out = []
    for i, s in pairs:
        kg = _f(s.get(key))
        if not is_off_script(kg, rx):
            out.append((i, s))
        elif clean(s, rep_lo, last_set_ceiling_rpe if i == last and last_set_ceiling_rpe is not None else ceiling):
            read = float(kg or 0) if float(kg or 0) <= cap + TOLERANCE_KG else cap  # within one step: as logged; past it: the step
            out.append((i, {**s, key: read, "logged_kg": kg, "read_at": "at most one step over the prescription"}))
    return out


def on_script_sets(session: dict[str, Any], key: str = "weight_kg", **kw: Any) -> list[dict[str, Any]]:
    """The session's sets as a load reader reads them against its stamped prescription (`prescribed_kg`, `prescribed_step_kg`,
    `stamp`; `read_sets`, whose keywords pass through)."""
    kw.setdefault("step", _f(session.get("prescribed_step_kg")))
    return [s for _i, s in read_sets(session.get("sets"), session.get("prescribed_kg"), key, **kw)]


def session_top(session: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    """(top load, sets) of one history-index session as a load reader reads it: its stored `top_weight_kg` and sets when no
    prescription is stamped, else over `on_script_sets` (the band best, `routine_generator.band_matched_best`)."""
    if session.get("prescribed_kg") is None and not inconsistent(session.get("sets")):
        return float(_f(session.get("top_weight_kg")) or 0.0), list(session.get("sets") or [])
    sets = on_script_sets(session)
    return max((_f(s.get("weight_kg")) or 0.0 for s in sets), default=0.0), sets


def stamp(index: dict[str, list[dict[str, Any]]], pmap: dict[str, Rx] | None) -> int:
    """IN PLACE: `prescribed_kg` and `prescribed_step_kg` on every history-index session (template id -> sessions with
    `hevy_routine_id`, `date`) whose routine prescribed the movement. Returns the number stamped."""
    n = 0
    for tid, sessions in (index or {}).items():
        for s in sessions or []:
            kg = prescribed_kg(pmap, s.get("hevy_routine_id"), str(s.get("date") or ""), tid)
            if kg is not None:
                s["prescribed_kg"] = kg
                s["prescribed_step_kg"] = prescribed_step_kg(pmap, s.get("hevy_routine_id"), str(s.get("date") or ""), tid)
                n += 1
    return n


def load_failsoft(table: Any, start: str, movements: dict[str, Any] | None = None) -> dict[str, Rx]:
    """The prescription map of every pushed routine with a target date from `start` on: one Query of the routine index, then
    the current pointers (in flight together). {} when any read fails — absence then reads as no prescription (the rep-floor
    rule still holds), never as a guessed one."""
    from concurrent.futures import ThreadPoolExecutor

    from boto3.dynamodb.conditions import Key

    from training.routine_repo import INDEX_PK, _batch_client, _pk, current_items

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

        def _merged(rid: str, item: dict[str, Any] | None) -> dict[str, Any] | None:
            row = rows[rid]  # the index row names the Hevy routine and the day even when the pointer's copy does not
            return item and {
                **item,
                "hevy_routine_id": item.get("hevy_routine_id") or row.get("hevy_routine_id"),
                "target_date": row.get("target_date") or item.get("target_date"),
            }

        if _batch_client(table) is not None:
            # #5813: one BatchGetItem for every pointer (and, inside a plan call's stage 1, the pointers the week check
            # already read are not read again) — `routine_repo.current_items`
            got = current_items(sorted(rows), table)
            items = [i for i in (_merged(rid, got.get(rid)) for rid in sorted(rows)) if i]
        else:

            def _current(rid: str) -> dict[str, Any] | None:
                return _merged(rid, table.get_item(Key={"pk": _pk(rid), "sk": "VERSION#current"}).get("Item"))

            with ThreadPoolExecutor(max_workers=max(1, min(len(rows), 8))) as pool:
                items = [i for i in pool.map(_current, sorted(rows)) if i]
        return prescription_map(items, movements or {})
    except Exception as e:  # noqa: BLE001 — fail-soft: no prescription on file is the rep-floor rule alone
        logger.warning("off-script: prescription read failed (%s) — no set is read as off script this run", type(e).__name__)
        return {}
