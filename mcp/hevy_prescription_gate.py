# gate-entrypoint: this file computes the commit refusal and `tools_hevy_routine.
# _action_commit` blocks on it — `mcp_error(refusal_message(gate), error_code=
# SUBTRACT_ONLY_VIOLATION)`, and the routine never reaches Hevy. Nothing here raises or
# exits, so the census's structural classifier cannot see that enforcement; this is the
# `declared-entrypoint` case (scripts/gate_census_enforcement.py). #3220 Q1 YES — a
# blocking consumer obeys this file's verdict. Q2 NO COVERING ROW — the only other row
# that could report this verdict would be a structural:: test, and
# tests/test_subtract_only_commit_gate_behavior.py is a behaviour test, not a
# tree-sweeping one, so it is not in that family. Proof record:
# scripts/gate_census_proofs.py::GUARD_PROOFS["guard::mcp/hevy_prescription_gate.py"].
"""hevy_prescription_gate.py — subtract-only as a GATE on the chat path (#3971).

WHY THIS EXISTS

#3927 made the subtract-only rule real on the CRON path: `routine_generator.
_enforce_load_floors()` raises every working set to the movement's band-matched
prescription floor and records the pass in `inputs_snapshot["load_floors"]`. The
chat path — `manage_hevy_routine draft -> dry_run -> commit`, which is the
surface that authored BOTH #3927 specimens — was left governed only by SKILL.md
prose plus `recovery_authoring.audit_prescription()`, which the authoring session
has to REMEMBER to call. A rule that depends on remembering is a discipline, not a
gate: a routine whose notes say "if set 1 feels good, go up to 85" could still be
committed, and one of them was.

So this module is the refusal. It is shaped after the #3752 critic veto in
`coach.critics` (`veto_reason` -> `mcp_error(..., error_code=...)`): a NAMED error
code, the offending clause quoted, and — for a below-floor set — the floor's
PROVENANCE, because "you prescribed too little" is unactionable without the date,
the load and the bodyweight the floor was drawn from.

WHAT IT DOES NOT DO

It does not raise the load. ADR-069's escape hatch exists precisely so the chat
path can prescribe what the platform did not compute; silently rewriting a
caller-supplied number would be a different (and worse) surprise than refusing.
The cron path applies; the chat path refuses. Both derive the floor the same way,
from `routine_generator.prescription_floor`, so there is ONE definition of a floor.
#4107: while the v0.3 program is ACTIVE the floor is `load_ramp.v03_floor` on both paths
(the band anchor, the nearest-band fallback, the week's §3 entry ramp) — the chat path
used to hold a draft_custom routine to the 100 % best-load floor the generator no longer
prescribes, so the two paths disagreed about the same session.

#6462: a lift under an OPEN pain flag (the live joint rule's own reach over the fresh note layer) may go lighter than its
floor — up to the charter's `progression.pain_lighter.max_pct` under it (owner ruling 2026-12-05), no deeper — and the row records why (`apply_pain_lighter`). Without a
flag a lighter load is still refused; a pain read that fails allows the same capped lighter load and says so.

`floor` and `re_entry` variants are exempt BY DESIGN and say so in the result:
they prescribe a deliberately reduced session, and a floor asserted over one would
be the exact inverse of the rule.

I/O: the floor arm needs the Hevy history + Withings bodyweight indexes, so it is
NOT pure — but every load is fail-soft and the absence is reported BY NAME
(`indexes_unavailable`, `no_current_bodyweight`) rather than passing for a clean
audit. The conditional-up arm is pure text and always runs; a DynamoDB hiccup can
cost the floor check, never the prose check. Both index arguments are injectable
so the gate tests against the live wire shapes in
tests/fixtures/subtract_only_3927/ with no AWS.

COST, MEASURED not assumed (2026-09-21, from a laptop over the internet — in-region
from the MCP Lambda it is faster): the 3,650-day Hevy history Query returned 502
templates in 2.95s and the Withings bodyweight Query 1,047 weigh-ins in 0.03s. So
the gate adds roughly one such pair to `dry_run` and one to `commit`. That is the
same pair `_action_draft` already pays per call, and it is deliberately NOT cached:
a memoised history index is a stale floor, and a stale floor is the exact defect
#3927 was filed on.
"""

from __future__ import annotations

import functools
import logging
from typing import Any

logger = logging.getLogger("hevy_prescription_gate")

# The named refusal, in the shape of #3752's CRITIC_VETO.
SUBTRACT_ONLY_ERROR_CODE = "SUBTRACT_ONLY_VIOLATION"

# Variants that prescribe no load by design (#3927: "a floor stamped on a
# deliberately-easy variant would be the opposite rule").
NO_LOAD_VARIANTS = frozenset({"floor", "re_entry", "disruption"})  # #5088: the owner-switched short session is reduced by design

SKIP_NOTE = (
    "subtract-only gate SKIPPED — variant={variant} prescribes a deliberately reduced session and asserts no load "
    "floor by design (#3927/#3971). Conditional up-branches and below-floor sets are NOT checked on this variant."
)

# `status` vocabulary is deliberately the SAME as `_enforce_load_floors`'s, because the
# live readback (#3971 acceptance box 4) reads `inputs_snapshot.load_floors.status` and
# must not have to know which path authored the routine. "applied" means the floor pass
# RAN against a resolved bodyweight — on this path enforcement is a refusal rather than a
# silent raise, which `enforcement` records.
ENFORCEMENT = "chat_commit_gate_refusal"


def _catalog_movements() -> dict[str, Any]:
    from training.routine_generator import _load_json

    return (_load_json("movement_catalog.json") or {}).get("movements", {})


def _template_id_for(
    movement_key: str | None, movements: dict[str, Any], performed: list[dict[str, Any]] | None = None
) -> tuple[str | None, str | None]:
    """movement_key -> `(Hevy template id, source)`, WITHOUT any network resolve.

    #4431: this is `in_block_variant.template_id_for` — the ONE slot-template resolver the
    generator and the planner also call — never a second reading. `tmpl:<id>` keys carry the
    id; curated keys carry a catalog hint; a title-only key (ADR-069, `db_shoulder_press`)
    takes the id Hevy served on its in-block performed record (`performed`), exactly as the
    generator floors it. None of the three yields None, which `prescription_floor` reports
    as `no_template_id` — an absence, never a guess.
    """
    from training import in_block_variant

    return in_block_variant.template_id_for(movement_key, movements, performed)


def _in_block_performed(target_date: str, movements: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The block's performed record for the resolver (#4431) + its read status. Fail-soft: a read
    that fails resolves from the catalog alone and says so by name (`in_block.status`)."""
    from training import in_block_variant

    from mcp.plan_hevy_windows import _block_workouts

    try:
        rows = _block_workouts(target_date)
    except Exception as e:  # noqa: BLE001 — reported on the audit, never a silent catalog-only resolve
        return [], {"status": "read_failed", "error": f"{type(e).__name__}: {e}"}
    performed = in_block_variant.performed_in_block(rows, movements, target_date)
    return performed, {"status": "read", "performed_keys": sorted({p["movement_key"] for p in performed})}


def _days_since_last_workout(history_index: dict[str, list], target_date: str) -> int | None:
    """Derived from the history itself, never assumed.

    The layoff discount is the ONLY sanctioned path to a floor below an achieved load,
    so the number that triggers it has to come from evidence; where it triggers is the
    layoff ladder's (`layoff_tiers.rung`, #6502), never a line of this module's own. None
    (no prior session on record) means no discount — the strictest floor — rather than a guessed gap.
    """
    from common.pacific_time import parse_day_key

    latest = ""
    for sessions in (history_index or {}).values():
        for s in sessions or []:
            d = str((s or {}).get("date") or "")
            if d and (not target_date or d < target_date) and d > latest:
                latest = d
    if not latest or not target_date:
        return None
    # #3609: calendar-day arithmetic on two bare DATE# day keys goes through the ONE day-key
    # parser (never a hand-rolled fromisoformat — the registry of those is shrink-only).
    a, b = parse_day_key(target_date), parse_day_key(latest)
    if a is None or b is None:
        return None
    return (a - b).days


def _load_indexes() -> tuple[dict[str, list], dict[str, float], str | None]:
    """The two live indexes the floor needs. Fail-soft, and the failure is NAMED."""
    from mcp import plan_call_scope

    try:
        # #5313: memoized inside a plan_next_session call (the session loads read the same pair); a plain read elsewhere
        history, weights = plan_call_scope.anchor_indexes()
    except Exception as e:  # noqa: BLE001
        logger.warning("subtract-only gate: index load failed (%s) — the floor arm cannot run", e)
        return {}, {}, f"{type(e).__name__}: {e}"
    return history, weights, None


def derive_load_floors(
    ir: Any,
    *,
    movements: dict[str, Any] | None = None,
    history_index: dict[str, list] | None = None,
    weight_index: dict[str, float] | None = None,
    engine_routines: list[Any] | None = None,
) -> dict[str, Any]:
    """The `inputs_snapshot["load_floors"]` audit for a chat-authored routine.

    #6459 (owner rulings R2/R2a): a lift the same date's engine draft STEPPED DOWN (`live_load.sanctioned_step_down`, the one
    predicate the generator records) is floored at that sanctioned load, the reason on the row — never at the ramp floor the
    live model already decided against. `engine_routines`: injectable; else the date's routines are read (fail-soft, named).

    Same shape and same `status` vocabulary as `routine_generator._enforce_load_floors`
    so one readback serves both paths — including the movements that got NO floor and
    why, because a silent absence reads as "the rule was satisfied".
    """
    from training import layoff_tiers
    from training.band_reference import band_key
    from training.exercise_history import nearest_bodyweight
    from training.routine_generator import SUBTRACT_ONLY_RULE, prescription_floor

    target_date = str(getattr(ir, "target_date", "") or "")
    audit: dict[str, Any] = {
        "rule": SUBTRACT_ONLY_RULE,
        "source": "chat_commit_gate",
        "enforcement": ENFORCEMENT,
        "target_date": target_date,
        "current_bodyweight_lb": None,
        "band": None,
        "movements": {},
    }
    if history_index is None or weight_index is None:
        loaded_history, loaded_weights, err = _load_indexes()
        history_index = loaded_history if history_index is None else history_index
        weight_index = loaded_weights if weight_index is None else weight_index
        if err:
            audit["status"] = "indexes_unavailable"
            audit["reason"] = err
            return audit

    current_lb = nearest_bodyweight(target_date, weight_index) if target_date else None
    if not current_lb:
        audit["status"] = "no_current_bodyweight"
        audit["reason"] = "no weigh-in within tolerance of the target date — no floor was asserted (#3927)"
        return audit

    audit["current_bodyweight_lb"] = round(float(current_lb), 1)
    audit["band"] = band_key(float(current_lb))
    audit["status"] = "applied"
    dslw = _days_since_last_workout(history_index, target_date)
    audit["days_since_last_workout"] = dslw
    audit["layoff_rung"] = layoff_tiers.rung(dslw)  # #6502: the ONE ladder the floor's discount and the ramp's tier read
    movements = _catalog_movements() if movements is None else movements
    # #4065: the chat path's half of the #4090 back-off seam. The generator writes
    # `back_off_floor_kg` for the sets it authors; a hand-drafted v0.3 heavy exposure gets the
    # same field from the program's own scheme (`program_structure.EXPOSURES["heavy"]`, the dict
    # the generator prescribes from — never a hand list, never a second parse; −pct off the
    # floor, rounded DOWN to the rack step). An unreadable scheme writes none: back-offs fail closed.
    from training.rep_scheme import back_off_min_kg, heavy_back_off_scheme

    scheme = heavy_back_off_scheme()
    audit["back_off_scheme"] = {k: v for k, v in scheme.items() if k != "source_text"}

    floor_fn, back_off_pct = prescription_floor, None
    v03 = v03_load_rule(target_date)
    if v03 is not None:
        # #4107: under v0.3 the chat path's floor IS the generator's load — the same
        # `load_ramp.v03_floor` (band anchor -> nearest-band fallback -> the week's ramp),
        # not the #3927 100 % best-load floor. One load path, so a draft_custom routine
        # carrying the generator's own numbers commits, and one under them refuses.
        from training import load_ramp

        floor_fn = functools.partial(load_ramp.v03_floor, week=v03["week"])
        back_off_pct = v03["back_off_pct_of_top"]
        audit["load_rule"] = v03
        # #4431: under v0.3 a slot's template resolves in-block first, the generator's own order
        performed, audit["in_block"] = _in_block_performed(target_date, movements)
    else:
        performed = []

    stepped = _live_step_downs(ir, engine_routines, audit)
    for ex in getattr(ir, "exercises", None) or []:
        key = getattr(ex, "movement_key", None) or "?"
        # #4408: under v0.3 the floor holds an achieved this-cycle load RPE-adjusted to the slot — the same
        # `slot_of` the generator uses (sets + rationale tag), so a draft carrying the generator's loads commits
        slot = load_ramp.slot_of(getattr(ex, "sets", None), getattr(ex, "rationale_tag", None)) if v03 is not None else None
        extra = {"slot": slot} if v03 is not None else {}
        tid, tid_source = _template_id_for(key, movements, performed)
        floor = floor_fn(
            tid,
            history_index,
            weight_index,
            current_lb,
            days_since_last_workout=dslw,
            as_of=target_date,
            **extra,
        )
        floor = _honour_step_down(floor, stepped.get(key))
        row = {k: floor.get(k) for k in ("status", "template_id", "floor_kg", "best_kg", "basis", "discount_pct", "layoff_reason")}
        if floor.get("sanctioned_step_down"):
            row["sanctioned_step_down"] = floor["sanctioned_step_down"]
        row["template_id_source"] = tid_source
        if v03 is not None:
            row.update({k: floor.get(k) for k in ("ramp", "anchor_band", "anchor_date", "fallback", "fallback_detail")})
            if floor.get("floor_kg") and back_off_pct is not None:
                # §3's heavy exposure is [top, back-off, back-off] at −10 % of the top set; the
                # chat path cannot know which exposure a caller meant as heavy, so every set
                # after the first is judged against the back-off floor — the same number the
                # generator records as `back_off_floor_kg` (#4090).
                from training.routine_generator import _floor_half_kg

                row["back_off_floor_kg"] = _floor_half_kg(float(floor["floor_kg"]) * back_off_pct / 100.0)
        if "back_off_floor_kg" not in row and floor.get("floor_kg") and scheme.get("status") == "ok":
            # #4065: outside the v0.3 load rule the back-off floor comes from the same program scheme.
            row["back_off_floor_kg"] = back_off_min_kg(float(floor["floor_kg"]), scheme)
        audit["movements"][key] = row
    return audit


def _live_step_downs(ir: Any, engine_routines: list[Any] | None, audit: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{movement_key: sanctioned step-down} from the same date's engine draft for the same session role (`live_load.
    sanctioned_step_down` over its floor rows). The routine in hand is never its own source. A failed read is named on the
    audit (`live_step_downs`) and honours nothing — the strict floor stands."""
    from training import live_load

    day = str(getattr(ir, "target_date", "") or "")
    role = ((getattr(ir, "inputs_snapshot", None) or {}).get("calendar") or {}).get("session_role")
    try:
        if engine_routines is None:
            from training.routine_repo import list_by_date_range

            engine_routines = list_by_date_range(day, day) if day else []
    except Exception as e:  # noqa: BLE001
        audit["live_step_downs"] = {"state": "read_failed", "error": f"{type(e).__name__}: {e}"[:200]}
        return {}
    out: dict[str, dict[str, Any]] = {}
    for r in engine_routines:
        snap = getattr(r, "inputs_snapshot", None) or {}
        if getattr(r, "routine_id", None) == getattr(ir, "routine_id", None) or str(getattr(r, "source_action", "")) != "cron_generated":
            continue
        if str(getattr(r, "variant", "") or "") != "ideal" or (role and (snap.get("calendar") or {}).get("session_role") != role):
            continue
        for key, row in ((snap.get("load_floors") or {}).get("movements") or {}).items():
            if step := live_load.sanctioned_step_down(row):
                out[str(key)] = step | {"engine_routine_id": getattr(r, "routine_id", None)}
    audit["live_step_downs"] = {"state": "read", "honoured": sorted(out)}
    return out


def _honour_step_down(floor: dict[str, Any], step: dict[str, Any] | None) -> dict[str, Any]:
    """The ramp floor, lowered to the engine's sanctioned step-down when that is under it (never raised by it)."""
    if not step or not floor.get("floor_kg") or float(step["kg"]) >= float(floor["floor_kg"]):
        return floor
    return floor | {"floor_kg": float(step["kg"]), "sanctioned_step_down": step | {"ramp_floor_kg": float(floor["floor_kg"])}}


# ── #6462: a lighter load for a pain note is sanctioned, never a violation ───────────────────────────────────────────────
# The floor is a minimum against sandbagging; a lift under an OPEN pain flag is the one case where lighter is the point. The
# sanction is the live joint rule's own reach (`live_program.joint_flags` over `live_session.pain_context`, the fresh note
# layer of #6467, then `live_pain.hit`) — one predicate, never a second reading of a note. The depth is the owner's ruling of
# 2026-12-05 on #6462, the charter's `progression.pain_lighter.max_pct` (30 % lighter than the floor at most; it does NOT reuse
# the layoff ladder's 10 % re-entry rung), each floor rounded DOWN on the one 5-lb grid. A pain read that fails
# allows the same capped lighter load (owner boundary on #6014: conservative is LIGHTER) and says so. The path only lowers a
# minimum — it can never admit a heavier load — and it is recomputed at every gate run, so it lasts while the flag is open.
PAIN_ISSUE = "#6462"
PAIN_LINE = "lighter for a pain note on {site}; software allows it while the flag is open"
PAIN_UNREAD = "pain notes could not be read"
PAIN_UNREAD_LINE = PAIN_UNREAD + "; software allows a lighter load, no deeper than the charter's pain cap"
PAIN_CAP_KEY = "progression.pain_lighter.max_pct"
PAIN_CAP_RULE = "owner ruling 2026-12-05 (#6462), charter progression.pain_lighter.max_pct: up to that % lighter than the floor"


def pain_cap_pct() -> float:
    """The charter's pain cap, in percent. Raises KeyError when the charter does not state it: a depth is never invented."""
    from training.training_charter import charter_value

    got = charter_value(PAIN_CAP_KEY)
    if isinstance(got, bool) or not isinstance(got, int | float) or not 0 < float(got) < 100:
        raise KeyError(f"training charter {PAIN_CAP_KEY}: not found or out of range ({got!r})")
    return float(got)


def _pain_floor_kg(kg: float, cap_pct: float) -> float:
    """`kg` less `cap_pct` %, rounded DOWN on the one 5-lb grid (`rep_scheme.load_step_kg`)."""
    from training.rep_scheme import load_step_kg

    return load_step_kg(float(kg) * (100.0 - cap_pct) / 100.0, down=True)


PAIN_SITE_WORDS = {"spinal_load": "low back", "shear": "knee (shear)"}


def _pain_workouts(target_date: str) -> list[dict[str, Any]]:
    """The pain-note record the live draft reads (`chat_safety._workouts`: the block's Hevy rows, memoized per plan call)."""
    from mcp.plan_hevy_windows import _block_workouts

    return _block_workouts(target_date)


def pain_reach(ir: Any) -> dict[str, Any]:
    """{state, by_key: {movement_key: {kind: open|unread, site, ...}}} for one routine. `not_read` outside a Lambda (the laptop
    and test path read nothing, as `fresh_pain.reader`); `read_failed` names why when any part of the pain context failed."""
    import os

    from training import fresh_pain, live_custom, live_pain, live_program, live_session, selection_engine as se

    target = str(getattr(ir, "target_date", "") or "")
    if not os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or not target:
        return {"state": fresh_pain.NOT_READ, "by_key": {}, "issue": PAIN_ISSUE}
    role = ((getattr(ir, "inputs_snapshot", None) or {}).get("calendar") or {}).get("session_role")
    try:
        lib = se.load_library_failsoft()
        if not isinstance(lib, dict):
            raise LookupError("the exercise library could not be read")
        catalog = _catalog_movements()
        workouts = _pain_workouts(target)
        ctx, _sig = live_session.pain_context(lib, catalog, workouts, target, role)
        flags = [f for f in live_program.joint_flags(ctx, workouts, set()) if f.get("source") == "pain"]
    except Exception as e:  # noqa: BLE001 — a pain context that cannot be read allows LIGHTER (capped), never heavier
        logger.warning("subtract-only gate: pain context unreadable (%s) — lighter loads allowed to the cap", e)
        return {"state": fresh_pain.READ_FAILED, "by_key": {}, "error": f"{type(e).__name__}: {e}"[:200], "issue": PAIN_ISSUE}
    fresh = ctx.get("fresh_pain") or {}
    # #6467: a lift held on an unsettled note (`review`) or a wholly failed read (`unread_all`) is unverified exactly as an unread one
    unread = {str(t).upper() for t in fresh.get("unread") or ()} | {str(t).upper() for t in fresh.get("review") or ()}
    by_key: dict[str, dict[str, Any]] = {}
    for ex in getattr(ir, "exercises", None) or []:
        key = str(getattr(ex, "movement_key", None) or "?")
        ck = live_custom.catalog_key(key, catalog)
        entry = live_program._entry(ck, ctx) if ck else {}
        hit = live_pain.hit(entry, {"movement_key": ck}, flags, ctx) if entry else None
        if hit:
            _tier, f, joint = hit
            by_key[key] = {"kind": "open", "site": PAIN_SITE_WORDS.get(joint, joint), "flag_on": f.get("title"), "tier": f.get("tier")}
        elif str((entry or {}).get("template_id") or key.removeprefix("tmpl:")).upper() in unread:
            by_key[key] = {"kind": "unread", "site": None}
    return {"state": fresh.get("state") or fresh_pain.NOT_READ, "mode": se.mode(lib), "by_key": by_key, "issue": PAIN_ISSUE}


def _restore_ramp_floor(row: dict[str, Any]) -> dict[str, Any]:
    """A stored row's floors as they were before any earlier pain exemption — a flag that closed takes its exemption with it."""
    prior = row.get("pain_lighter") or {}
    if not prior:
        return row
    out = {k: v for k, v in row.items() if k != "pain_lighter"} | {"floor_kg": prior.get("ramp_floor_kg")}
    if prior.get("ramp_back_off_floor_kg") is not None:
        out["back_off_floor_kg"] = prior["ramp_back_off_floor_kg"]
    return out


def _lighter_row(row: dict[str, Any], why: dict[str, Any]) -> dict[str, Any]:
    """The row with its floors lowered by the charter's pain cap (rounded DOWN on the one 5-lb grid), the reason on it."""
    cap = pain_cap_pct()
    top = float(row["floor_kg"])
    back = row.get("back_off_floor_kg")
    line = PAIN_LINE.format(site=why["site"]) if why.get("kind") == "open" else PAIN_UNREAD_LINE
    record = why | {
        "issue": PAIN_ISSUE,
        "reason": line,
        "ramp_floor_kg": top,
        "ramp_back_off_floor_kg": float(back) if back else None,
        "cap_pct": cap,
        "cap_rule": PAIN_CAP_RULE,
        "used": False,
    }
    out = row | {"floor_kg": _pain_floor_kg(top, cap), "pain_lighter": record}
    if back:
        out["back_off_floor_kg"] = _pain_floor_kg(float(back), cap)
    return out


def apply_pain_lighter(floors: dict[str, Any], ir: Any, reach_fn: Any = None) -> dict[str, Any]:
    """`floors` with every pain-sanctioned movement's floor lowered (a NEW dict; a stored audit is never mutated). The reach is
    read only when some movement carries a floor. A cap that cannot be read (the charter) lowers nothing — a depth is never
    invented; the strict floor stands and the record says why."""
    rows = {k: _restore_ramp_floor(dict(v or {})) for k, v in (floors.get("movements") or {}).items()}
    if not any(r.get("floor_kg") for r in rows.values()):
        return floors | {"movements": rows} if floors.get("movements") else floors
    try:
        reach = (reach_fn or pain_reach)(ir)
    except Exception as e:  # noqa: BLE001
        reach = {"state": "read_failed", "by_key": {}, "error": f"{type(e).__name__}: {e}"[:200], "issue": PAIN_ISSUE}
    failed = reach.get("state") == "read_failed"
    record: dict[str, Any] = {k: reach.get(k) for k in ("state", "mode", "error", "issue") if reach.get(k) is not None}
    record["sanctioned"] = []
    for key, row in rows.items():
        why = (reach.get("by_key") or {}).get(key) or ({"kind": "unread", "site": None} if failed else None)
        if not why or not row.get("floor_kg"):
            continue
        try:
            rows[key] = _lighter_row(row, why)
        except (KeyError, TypeError, ValueError) as e:  # the charter's cap unreadable: no depth is invented, the floor stands
            record["cap_error"] = f"{type(e).__name__}: {e}"[:200]
            continue
        record["sanctioned"].append(key)
    return floors | {"movements": rows, "pain_lighter": record}


def _mark_pain_used(floors: dict[str, Any], exercises: list[Any]) -> None:
    """IN PLACE: `used` on each sanctioned row whose sets go under the floor it would have had without the flag — the rows the
    chat line names. Judged by `audit_prescription` itself over the ramp floors, never by a second comparison."""
    from mcp.recovery_authoring import audit_prescription

    rows = floors.get("movements") or {}
    sanctioned = {k: r for k, r in rows.items() if r.get("pain_lighter")}
    if not sanctioned:
        return
    ramp = {k: _restore_ramp_floor(r) for k, r in sanctioned.items()}
    strict = audit_prescription([ex for ex in exercises if getattr(ex, "movement_key", None) in ramp], "", ramp)
    for key in {v.get("where") for v in strict["violations"] if v.get("kind") == "below_floor"}:
        if key in sanctioned:
            sanctioned[key]["pain_lighter"]["used"] = True


def pain_line(gate: dict[str, Any] | None) -> str | None:
    """The one line the chat says when a commit carries a pain-sanctioned lighter load, else None."""
    rows = ((gate or {}).get("load_floors") or {}).get("movements") or {}
    used = [f"{k}: {r['pain_lighter']['reason']}" for k, r in sorted(rows.items()) if (r.get("pain_lighter") or {}).get("used")]
    return ("Pain (#6462) — " + " | ".join(used)) if used else None


def v03_load_rule(target_date: str, block_workouts: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The v0.3 load rule for `target_date`, or None (#4107).

    None when the program is not ACTIVE, or when the date is before the block start — the
    program's loads begin with its sequence, and a pre-block chat routine keeps the #3927
    best-load floor it was always judged against.

    #4110/#4161: the week is the session SEQUENCE's (`session_sequence.next_session` over `ledger()`) — HYBRID:
    a week advances only when its session cycle is complete AND >= 7 days have passed since the previous
    advance (`session_sequence.WEEK_RULE`) — the same week `full_body_session` ramps and the
    `not_before_week` gate reads. `block_workouts` is the Hevy record since the block start;
    None reads it (`plan_hevy_windows._block_workouts`, the sanctioned MCP Hevy read). A read
    that fails leaves the week UNKNOWN: the rule then ramps as week 1 — the lowest ramp floor,
    so an unreadable record can never refuse the generator's own loads — and says so in
    `week_state` rather than presenting week 1 as measured."""
    from training import program_structure, session_sequence

    if not program_structure.ACTIVE or not target_date:
        return None
    if target_date < session_sequence.block_start():
        return None
    read_error = None
    if block_workouts is None:
        from mcp.plan_hevy_windows import _block_workouts

        try:
            block_workouts = _block_workouts(target_date)
        except Exception as e:  # noqa: BLE001 — reported on the rule as week_state, never a silent week
            read_error = f"{type(e).__name__}: {e}"
    try:
        entry = session_sequence.next_session(target_date, block_workouts)
    except ValueError:
        return None
    if entry is None:
        return None
    known = entry.get("source") == "session_sequence"
    pct = 100 + int(program_structure.EXPOSURES["heavy"]["back_off_pct"])  # §3: back-offs at −10 % of the top set
    return {
        "rule": "§3 entry ramp (load_ramp.v03_floor)",
        "program_version": entry.get("program_version") or program_structure.PROGRAM_VERSION,  # #5069: a v0.4 day says v0.4
        "week": int(entry.get("week") or 1),
        "week_state": "measured" if known else "unreadable",
        "week_source": (
            f"session sequence: {entry.get('position_label')}"
            if known
            else f"session sequence UNREADABLE ({read_error or entry.get('note')}) — ramped as week 1, the lowest v0.3 floor"
        ),
        "block": entry.get("block"),
        "back_off_pct_of_top": pct,
    }


def prescription_gate(ir: Any, *, pain_reach_fn: Any = None, **kw: Any) -> dict[str, Any]:
    """The verdict for ONE routine IR: clean, refuse, or skipped.

    A routine the generator already floored carries its own `load_floors` audit; that
    one is REUSED rather than recomputed — the cron path raised the sets, so re-deriving
    would only invite the two derivations to disagree about the same routine.

    #6462: either way the floors then pass `apply_pain_lighter` — a lift under an open pain flag (or whose pain notes could
    not be read) may go lighter than its floor, by the charter's pain cap at most. `pain_reach_fn`: injectable.
    """
    from training.routine_generator import SUBTRACT_ONLY_RULE

    from mcp.recovery_authoring import audit_prescription

    variant = str(getattr(ir, "variant", "") or "ideal").lower()
    out: dict[str, Any] = {"rule": SUBTRACT_ONLY_RULE, "variant": variant, "error_code": SUBTRACT_ONLY_ERROR_CODE}
    if variant in NO_LOAD_VARIANTS:
        out.update(
            {
                "enforced": False,
                "verdict": "skipped",
                "skipped_reason": SKIP_NOTE.format(variant=variant),
                "load_floors": {"status": "not_applicable", "reason": SKIP_NOTE.format(variant=variant)},
                "audit": None,
            }
        )
        return out

    stored = ((getattr(ir, "inputs_snapshot", None) or {}).get("load_floors")) or {}
    if stored.get("status") == "applied":
        floors = dict(stored)
        floors.setdefault("source", "routine_generator")
    else:
        floors = derive_load_floors(ir, **kw)
    floors = apply_pain_lighter(floors, ir, pain_reach_fn)

    audit = audit_prescription(getattr(ir, "exercises", None) or [], getattr(ir, "notes", "") or "", floors.get("movements"))
    _mark_pain_used(floors, getattr(ir, "exercises", None) or [])
    out.update(
        {
            "enforced": True,
            "verdict": "clean" if audit["ok"] else "refuse",
            "skipped_reason": None,
            "load_floors": floors,
            "audit": audit,
        }
    )
    return out


def critic_set_floors(ir: Any, **kw: Any) -> Any:
    """Stage 2's critic clamp (#4149): `exercise -> [floor_kg | None per set]`, or None.

    The floors are `prescription_gate`'s own — the stored generator audit or
    `derive_load_floors` (under v0.3, `load_ramp.v03_floor`) — and the per-set split is
    `recovery_authoring.set_floors_kg`, the function `audit_prescription` judges with. So a
    critic change held to these floors is, by construction, one the commit gate accepts. None
    (no clamp) only where the gate itself asserts no floor: a no-load variant, or floors it
    could not derive — `critics.apply_changes` then records nothing it did not check."""
    from mcp.recovery_authoring import _n_back_offs, set_floors_kg

    try:
        gate = prescription_gate(ir, **kw)
    except Exception as e:  # noqa: BLE001 — a clamp that cannot read its floors is absent, not fatal
        logger.warning("critic floor clamp: prescription gate failed (%s) — no clamp this run", e)
        return None
    movements = (gate.get("load_floors") or {}).get("movements") or {}
    if not gate.get("enforced") or not movements:
        return None
    n_back_offs, _ = _n_back_offs(None)

    def floors_of(ex: Any) -> list:
        return set_floors_kg(ex, movements.get(getattr(ex, "movement_key", None) or "?") or {}, n_back_offs)

    return floors_of


def _fmt(kg: Any) -> str:
    from training.routine_generator import _fmt_load

    return _fmt_load(float(kg))


def _provenance(gate: dict[str, Any], v: dict[str, Any]) -> str:
    """Where this floor came from — a load, a date, a bodyweight, a band.

    Without it the refusal is "your number is too low", which Matthew cannot act on at
    11pm. With it he can check the claim against his own log in one glance.
    """
    floors = gate.get("load_floors") or {}
    movement = (floors.get("movements") or {}).get(v.get("where")) or {}
    basis = v.get("basis") or movement.get("basis") or {}
    bits: list[str] = []
    if basis:
        reps = "/".join(str(r) for r in (basis.get("reps") or []))
        bits.append(f"floor from {_fmt(basis.get('weight_kg') or 0)}{f' x {reps}' if reps else ''} on {basis.get('date')}")
        if basis.get("bodyweight_lb") is not None:
            bits.append(f"at {basis['bodyweight_lb']} lb")
    if floors.get("band"):
        bits.append(f"band {floors['band']}")
    if movement.get("layoff_reason"):
        bits.append(str(movement["layoff_reason"]))
    if pl := movement.get("pain_lighter"):
        bits.append(
            f"{pl.get('reason')} — to {pl.get('cap_pct'):g} % under the {_fmt(pl.get('ramp_floor_kg') or 0)} floor, no deeper (#6462)"
        )
    bits.append(f"floors source={floors.get('source', '?')}, status={floors.get('status', '?')}")
    return "; ".join(bits)


def refusal_message(gate: dict[str, Any] | None) -> str | None:
    """The commit refusal, or None. Names the clause or the set — never just the verdict."""
    if not gate or gate.get("verdict") != "refuse":
        return None
    lines: list[str] = []
    for v in (gate.get("audit") or {}).get("violations") or []:
        if v.get("kind") == "conditional_up":
            lines.append(
                f"conditional up-branch in {v.get('where')} [{v.get('pattern')}]: \"{v.get('clause')}\" "
                f"(matched {v.get('match')!r}) — progression is the platform's job, never his to trigger mid-set at 5am"
            )
        else:
            lines.append(
                f"{v.get('where')} set {v.get('set')} prescribes {_fmt(v.get('prescribed_kg'))} "
                f"against a floor of {_fmt(v.get('floor_kg'))} — {_provenance(gate, v)}"
                + (f" — not a prescribed back-off: {v['back_off_note']}" if v.get("back_off_note") else "")
            )
    return (
        f"Refusing to commit — subtract-only violation (#3927/#3971), {len(lines)} finding(s): "
        + " | ".join(lines)
        + f" || Rule: {gate.get('rule')} || Fix the draft (re-run draft) and commit again — "
        "the gate is not overridable from chat (a lighter load is sanctioned only by an open pain note on the lift's joint, "
        "by the charter's pain cap at most, #6462)."
    )


def refusal_suggestions(gate: dict[str, Any] | None) -> list[str]:
    """The ways forward, one per finding, derived from the refusal itself (#4172).

    A floor violation names the set and the number that clears it; a conditional
    up-branch names the clause to remove. Every path is a NEW draft — the gate has no
    chat override, and a retry of the same routine_id refuses identically.
    """
    if not gate or gate.get("verdict") != "refuse":
        return []
    out: list[str] = []
    for v in (gate.get("audit") or {}).get("violations") or []:
        if v.get("kind") == "conditional_up":
            out.append(
                f"Remove the conditional up-branch from {v.get('where')}'s notes (\"{v.get('clause')}\") in a new routine "
                "(manage_hevy_routine draft by default; draft_custom + departure_reason to keep a deliberate departure) — "
                "progression is the platform's job, never his to trigger mid-set."
            )
        else:
            out.append(
                f"Prescribe {v.get('where')} set {v.get('set')} at or above its floor of {_fmt(v.get('floor_kg'))} "
                f"(now {_fmt(v.get('prescribed_kg'))}; {_provenance(gate, v)}) in a new routine (draft by default; draft_custom + departure_reason to keep a departure at or above the floor)"
                + (" — or mark it a prescribed back-off in the set notes if it is one." if not v.get("back_off_note") else ".")
            )
    out.append(
        "Then run plan_next_session with the new routine_id (stage 2) and commit what it verdicts — "
        "the gate is not overridable from chat, and committing this routine_id again refuses the same way."
    )
    return out


def refusal(gate: dict[str, Any] | None, err: Any) -> dict[str, Any] | None:
    """The commit refusal as the caller's error envelope (`mcp.utils.mcp_error`), or None.
    Message AND suggestions are derived here from the same violations (#4172)."""
    msg = refusal_message(gate)
    if not msg or gate is None:
        return None
    return err(
        msg, error_code=SUBTRACT_ONLY_ERROR_CODE, suggestions=refusal_suggestions(gate), detail=(gate.get("audit") or {}).get("violations")
    )


def summary(gate: dict[str, Any] | None) -> str:
    """One line for the commit/dry_run result: what the gate did, in the result itself."""
    if not gate:
        return "subtract-only gate: not run"
    if gate.get("verdict") == "skipped":
        return gate.get("skipped_reason") or "subtract-only gate: skipped"
    floors = gate.get("load_floors") or {}
    movements = floors.get("movements") or {}
    with_floor = sum(1 for m in movements.values() if m.get("floor_kg"))
    reason = f" ({floors['reason']})" if floors.get("reason") else ""
    audit = gate.get("audit") or {}
    return (
        f"subtract-only gate: {'clean' if gate.get('verdict') == 'clean' else 'REFUSED'} — "
        f"load_floors status={floors.get('status', '?')}{reason}, source={floors.get('source', '?')}, "
        f"{with_floor}/{len(movements)} movement(s) carry a band-matched floor; "
        f"conditional-up scan ran on routine notes + every exercise note, "
        f"{len(audit.get('violations') or [])} violation(s), floors_checked={audit.get('floors_checked')}, "
        f"{audit.get('back_offs_checked', 0)} back-off set(s) held to their back-off floor "
        f"(rep scheme {(audit.get('back_off_scheme') or {}).get('status', '?')}, #4065/#4090)"
        + (f" || {said}" if (said := pain_line(gate)) else "")
    )
