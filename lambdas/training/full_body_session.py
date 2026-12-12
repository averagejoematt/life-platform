"""full_body_session.py — the program's session for one role, as IR (#4064; v0.4 #4147).

The module name is v0.3's (full body, superseded 2026-09-24); it now builds whatever the ACTIVE
program's role is — since #5069 the five roles of the charter's split (upper_heavy / lower_heavy /
shoulders_arms / upper_volume / lower_volume), archetype `upper` / `lower`, the Upper / Lower Hevy folders.

`routine_generator.generate_routines` hands a day here when the schedule entry carries a
program role (`program_structure.SESSION_TEMPLATES`). Split out of `routine_generator` so
neither module crosses the 1000-line ceiling (#1665); it reuses the generator's helpers rather
than copying them, so the load floor, the notes and the ceilings are the SAME code on both paths.

`program_structure.session_prescription_for_role` is the session as data; this turns it
into IR. Everything the muscle-budget path guarantees still holds here — the load floor
(#3927) is the last thing to touch a WORKING or TOP set's load, re-based onto v0.3 §3's
entry ramp (`load_ramp`, #4090: the week's share of the discounted band anchor, never
100 % of the band best), the ceilings are asserted,
the notes quote the same history — with one addition §3 names explicitly: a heavy
exposure's back-offs sit at −10 % of the top set. That is the one sanctioned set below the
floor, and every one is written into the rationale, never applied silently.
"""

from __future__ import annotations

import functools
from typing import Any

from training import (
    generator_inputs,
    gym_stations,
    in_block_variant,
    layoff_tiers,
    lift_note,
    live_load,
    live_session,
    load_ramp,
    program_structure,
    re_entry_session,
    routine_generator as _rg,
    rpe_calibration,
    selection_engine,
    session_shape,
    session_time,
    set_raise_word,
    variant_rotation,
    warmup_sets,
)
from training.movement_catalog import credited_muscle
from training.rep_scheme import round_to_implement_kg
from training.routine_generator import (
    GeneratorInputs,
    _autoreg_multiplier,
    _build_exercise_note,
    _build_inputs_snapshot,
    _enforce_load_floors,
    _floor_half_kg,
    _fmt_load,
    _new_routine_id,
    _now_iso,
    _portfolio_guard,
    attach_cardio_cues,
)
from training.routine_ir import ExerciseBlock, RoutineSpec, Set

_AUTOREG_DROP_ACCESSORIES_AT = 0.6
"""At the red autoregulation multiplier the accessories go — §3: 'first thing dropped on a
bad day'. Subtract-only: nothing is ever added on a green day."""


def _carry_stride(target_date: str) -> dict[str, Any]:
    """#5373: his stride for a carry's routine note (`logging_conventions.load_stride_failsoft` — the median watch step length
    over the 14 completed days before the target; a failed read is steps only). A module attribute, so a test can stub it."""
    from training.logging_conventions import load_stride_failsoft

    return load_stride_failsoft(target_date)


def _form_note_cues(inputs: GeneratorInputs) -> dict[str, dict[str, str]]:
    """#6497: {Hevy template id: {cue, date}} from his recent form notes (`form_followup.note_cues`) — a `form_note_rows`
    attribute on the inputs injects the rows (a test, a replay); absent, they are read here, fail-soft ({} on a failed read:
    the notes carry no form cue, as before)."""
    from training import form_followup

    rows = getattr(inputs, "form_note_rows", None)
    if rows is not None:
        return form_followup.note_cues(rows, inputs.target_date)
    return form_followup.note_cues_failsoft(inputs.target_date)


def _blocks_from_prescription(
    rx: dict[str, Any],
    catalog: dict[str, Any],
    note_indexes: tuple[dict[str, list], dict[str, float], dict[str, list], dict[str, list]] | None,
    notes_mode: str,
    *,
    anchors_only: bool = False,
    top_plus_one: bool = False,
    stride: dict[str, Any] | None = None,
) -> tuple[list[ExerciseBlock], list[dict[str, Any]], list[str]]:
    """(blocks, exposures-in-block-order, unresolved lines). `top_plus_one` is the Minimum
    Viable Session: every anchor as its first two sets (top set + one back-off). `stride` (#5373):
    his measured stride, for a carry cue's labelled estimated distance; None = steps only."""
    history_index, weight_index, cardio_index, whoop_index = note_indexes or ({}, {}, {}, {})
    blocks: list[ExerciseBlock] = []
    used: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for e in rx["exposures"]:
        if anchors_only and e["kind"] != "anchor":
            continue
        key = e.get("movement_key")
        if not key:
            unresolved.append(f"{e.get('pattern') or 'accessory'}: {e.get('resolution_note')}")
            continue
        mdef = catalog.get("movements", {}).get(key, {})
        sets_spec = e["sets"][:2] if top_plus_one else e["sets"]
        # #5318/#5372: a carry set is distance-typed (his step count in the distance field; no rep range, no load — his
        # first-exposure pick); every other set is a rep range
        sets = [
            (
                Set(type="normal", distance_meters=int(sp["distance_meters"]))
                if sp.get("distance_meters")
                else Set(
                    type="dropset" if sp.get("kind") == "drop" else "normal",  # #5799: the owner-selected short-on-time row
                    rep_range_start=sp["reps"][0],
                    rep_range_end=sp["reps"][1],
                )
            )
            for sp in sets_spec
        ]
        note = ""
        if not anchors_only:
            note = _build_exercise_note(
                key,
                catalog,
                history_index,
                notes_mode,
                weight_index=weight_index,
                cardio_index=cardio_index,
                whoop_index=whoop_index,
            )
        # History first (the ADR-068 one-best-line convention every note reader expects to
        # lead), then the §3 prescription; the floor cue is appended after both.
        # #5317: the cue is generated from the sets THIS block carries (the Minimum Viable Session cuts them to two)
        # #5373: a carry's cue gets his stride (the labelled estimated distance); every other cue is called exactly as before
        carry_kw = {"stride": stride} if e["intensity"] == "carry" else {}
        cue = program_structure.exposure_cue(e["intensity"], sets_spec, **carry_kw)
        notes = f"{note} {cue}".strip() if note else cue
        tag = f"{e['kind']}:{e.get('pattern') or key}:{e['intensity']}"
        blocks.append(
            ExerciseBlock(
                movement_key=key,
                sets=sets,
                rest_seconds=e["rest_seconds"],
                superset_id=e.get("superset_id"),  # #5799: the charter's antagonist pair (`session_shape.pair_supersets`)
                notes=notes,
                joint_friendly_score=mdef.get("joint_friendly_score", 3),
                skill_tier=mdef.get("skill_tier", 1),
                rationale_tag=tag,
            )
        )
        used.append({**e, "sets": sets_spec, "cue": cue})
    return blocks, used, unresolved


def _apply_back_offs(
    blocks: list[ExerciseBlock],
    used: list[dict[str, Any]],
    rationale: list[str],
    floors: dict[str, Any] | None = None,
    catalog_movements: dict[str, Any] | None = None,
) -> list[str]:
    """Set every back-off to −10 % of its top set, rounded to the implement (#5428: `rep_scheme.round_to_implement` —
    a barbell back-off off 215 is 195, never the 192.9 the old 0.5 kg floor wrote). Runs AFTER the
    floor, which stamps the top set; a top set with no load leaves its back-offs unloaded.

    #4090: the back-off load is recorded as `back_off_floor_kg` on the movement's audit row,
    so the commit gate checks each back-off against ITS floor rather than the top set's —
    without it every §3 heavy exposure read as a subtract-only violation at commit."""
    lines: list[str] = []
    movements = (floors or {}).get("movements") or {}
    for block, e in zip(blocks, used):
        kinds = [sp["kind"] for sp in e["sets"]]
        if "top" not in kinds:
            continue
        pct = next((sp["pct_of_top"] for sp in e["sets"] if sp["kind"] == "back_off"), None)
        top = block.sets[kinds.index("top")].weight_kg
        if not top or pct is None:
            continue
        equipment = ((catalog_movements or {}).get(block.movement_key) or {}).get("equipment")
        back_off_kg = round_to_implement_kg(float(top) * pct / 100.0, equipment) if equipment else _floor_half_kg(float(top) * pct / 100.0)
        for s_obj, sp in zip(block.sets, e["sets"]):
            if sp["kind"] == "back_off":
                s_obj.weight_kg = back_off_kg
        if block.movement_key in movements:
            movements[block.movement_key]["back_off_floor_kg"] = back_off_kg
        line = (
            f"{block.movement_key}: back-offs at {pct}% of the {_fmt_load(float(top))} top set "
            "(§3 — the one sanctioned set below the floor)"
        )
        lines.append(line)
        rationale.append(line)
    return lines


def _back_offs_then_warmups(
    blocks: list[ExerciseBlock], used: list[dict[str, Any]], rationale: list[str], load_floors: dict[str, Any], movements: dict[str, Any]
) -> dict[str, Any]:
    """The last two passes over a block's sets, in this order: §3's back-offs, then #5049's warm-up
    climb — prepended after every load pass, so it climbs to the load the block finally carries."""
    load_floors["back_offs"] = _apply_back_offs(blocks, used, rationale, load_floors, movements)
    return warmup_sets.attach_and_note(blocks, movements, rationale)


def _compose_notes(
    blocks: list[ExerciseBlock],
    load_catalog: dict[str, Any],
    load_floors: dict[str, Any],
    history_index: dict[str, list],
    inputs: GeneratorInputs,
    rotation: dict[str, Any] | None = None,
    deload: bool = False,
    accessories_dropped: bool = False,
) -> dict[str, Any]:
    """#5428: every lift note composed from what the passes decided (`lift_note.compose_blocks`) — the inputs_snapshot record.
    #5083: a rotated accessory's note names the exercise it replaces (`variant_rotation.swaps`). #5771: each lift's ranked
    same-stimulus fallback (`selection_engine.note_fallbacks`) — on the wire once the library is approved, recorded either way.
    #5797 (owner ruling 2026-11-11): then the RPE calibration line on a due non-barbell exposure (`rpe_calibration`) —
    never on a deload or a red day; it outranks the fallback line; its marks and the calibration report ride the record.
    #6497: the form follow-up's one-line cue rides the lift's next note after a form note (`_form_note_cues`).
    #6461 (safety-13): a red day is the day's OWN tier (red band) — this parameter used to be `red_day` and was handed the autoreg
    accessory drop, which a live draft never makes, so the calibration set was never skipped on a red-band morning."""
    target_date = inputs.target_date
    red_day = inputs.recovery_tier == "red" or accessories_dropped
    movements = load_catalog.get("movements") or {}
    fb = selection_engine.note_fallbacks(rotation, [str(b.movement_key) for b in blocks], movements)
    record = lift_note.compose_blocks(
        blocks,
        movements,
        load_floors=load_floors,
        history_index=history_index,
        target_date=target_date,
        rotations=variant_rotation.swaps(rotation, movements),
        fallbacks=fb["by_key"] if fb.get("render") else None,
        **({"familiar": set(load_floors["live_familiar"])} if "live_familiar" in (load_floors or {}) else {}),  # #5861 round 9, live
        form_cues=_form_note_cues(inputs),  # #6497: the form follow-up's cue on the lift's next note after a form note
    )
    ctx = {"deload": deload, "red_day": red_day, "load_floors": load_floors, "history_index": history_index, "target_date": target_date}
    cal = rpe_calibration.mark_session(blocks, movements, note_record=record, context=ctx)
    record[rpe_calibration.SNAPSHOT_KEY] = {**cal, "report": rpe_calibration.report(history_index, movements)}
    return record | {"note_fallbacks": fb}


def _sequence_line(day_entry: dict[str, Any]) -> str:
    """The rationale line naming where the session came from: the sequence position (and what advanced it), or the weekday grid."""
    if day_entry.get("source") != "session_sequence":
        return f"weekday grid: {day_entry.get('label')}"
    adv = day_entry.get("advanced_by")
    return f"session sequence: {day_entry['position_label']}, block {day_entry['block']}" + (
        f"; advanced by {adv['date']} {adv.get('title') or ''} ({adv['was']})".rstrip() if adv else "; the first session of the program"
    )


def _fit_session_shape(
    blocks: list[ExerciseBlock], rx: dict[str, Any], caps: dict[str, Any], load_catalog: dict[str, Any], rationale: list[str]
) -> dict[str, Any]:
    """#5069 (owner ruling 5): ONE lifting-minute estimate (sets as written, warm-ups included, x set time + rest) and the
    charter's session shape — one cardio block and the stretching cut to their caps (`program_structure.enforce_session_shape`).
    The lifting minutes were fitted upstream (`session_prescription_for_role` trims accessories first); an overrun that
    survives is flagged, never cut from the anchors."""
    shape = program_structure.enforce_session_shape(blocks, load_catalog.get("movements") or {})
    rationale += [f"session shape: {a}" for a in shape["actions"]]
    rationale += gym_stations.station_lines(rx["exposures"])  # #6392: every pair the gym station rule unpaired, said once
    t = rx.get("time_trim") or {}
    if t.get("dropped_accessories"):
        rationale.append(
            f"time: ~{t['estimate_before_min']} min > the {t['cap_minutes']}-min lifting cap — dropped "
            f"{', '.join(map(str, t['dropped_accessories']))} (accessories first) -> ~{t['estimate_after_min']} min"
        )
    if shape["lifting_minutes"] > caps["session_minutes"]:
        rationale.append(
            f"OVER the {caps['session_minutes']}-min lifting cap at ~{shape['lifting_minutes']} min — anchors are never cut for time; flagged"
        )
    # #5861 L6, live only: a fatigue-trimmed lift says so on its note; the routine as written (warm-ups included) is fitted to the
    # ceiling, accessories first; then the live fit's and the fatigue model's lines. Shadow: nothing changes, `shape` returns.
    live_session.annotate_blocks(blocks, rx)
    shape = live_session.fit_routine(blocks, rx, int(caps["session_minutes"]), load_catalog.get("movements") or {}, rationale, shape)
    if gym_stations.station_lines(rx["exposures"]):  # #6392 "then trim": what the 75-minute fit took once a superset split is NAMED
        lines = (rx.get(live_session.MARK) or {}).get("lines") or []
        rationale += [f"then trim ({gym_stations.RULING}): {ln[len('time (live): '):]}" for ln in lines if ln.startswith("time (live): ")]
    rationale += live_session.rationale_lines(rx)
    return shape


def _session_loads(
    blocks: list[ExerciseBlock],
    load_catalog: dict[str, Any],
    history_index: dict[str, list],
    weight_index: dict[str, float],
    inputs: GeneratorInputs,
    week_cfg: dict[str, Any],
    rationale: list[str],
    ramp_week: int,
    rx: dict[str, Any],
    deload: bool,
) -> dict[str, Any]:
    """The floor (#4107: the ONE v0.3 load path, `load_ramp.v03_floor`) and then the double
    progression (#5052) — held on a deload the owner applied, whose loads are held as written. Then (#5861, LIVE only,
    `live_load.set_loads`): the one load model — double progression keyed by session role, one evidence-gated step-down — sets the
    top load before the back-offs and warm-ups, which follow it. Shadow: it returns before reading anything."""
    load_floors = _enforce_load_floors(
        blocks,
        load_catalog,
        history_index,
        weight_index,
        target_date=inputs.target_date,
        days_since_last_workout=inputs.days_since_last_workout,
        rationale=rationale,
        floor_fn=functools.partial(load_ramp.v03_floor, week=ramp_week),
        hold_reason="a deload the owner applied holds every load" if deload else None,
    )
    load_floors["load_rule"] = {"rule": "v0.3 §3 entry ramp", "week": ramp_week, "params": load_ramp.params()}
    live_load.set_loads(blocks, rx, load_floors, load_catalog.get("movements") or {}, inputs.target_date, rationale)
    return load_floors


def _prescription(
    inputs: GeneratorInputs,
    day_entry: dict[str, Any],
    catalog: dict[str, Any],
    block_workouts: Any,
    deload: bool,
    skill_ceiling: int,
    week_cfg: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    """(in-block record, rotation, prescription) for the served role. #4409: within a block an ANCHOR slot keeps the variant
    he performed in it (`in_block_variant`); #5075: each ACCESSORY slot serves its rotation variant
    (`variant_rotation`, the ledger read here unless `inputs.rotation_rows` injects it) — anchors are fixed for the block."""
    movements = catalog.get("movements") or {}
    in_block = in_block_variant.performed_in_block(block_workouts, movements, inputs.target_date)
    rotation = variant_rotation.for_session(
        {**day_entry, "date": inputs.target_date},
        movements,
        rows=inputs.rotation_rows,
        skill_ceiling=skill_ceiling,
        block_workouts=block_workouts,  # #5774: the kettlebell slot's entry exposures are counted from the record
        select=True,  # #5773: the selection engine — shadow while the library is proposed
    )
    rx = program_structure.session_prescription_for_role(
        day_entry["session_role"],
        deload=deload,
        catalog_movements=movements,
        skill_ceiling=skill_ceiling,
        in_block=in_block,
        accessory_variants=rotation["variants"],
        measured_minutes=session_time.role_median_minutes(block_workouts, day_entry["session_role"]),  # #5799
    )
    # #6392: the charter's slot pairs as the rotation serves them — a pair needing two fixed gym stations unpairs BEFORE the live
    # pass (its time fit then counts the real rests), and again after it (a live swap can move a member onto a second station)
    session_shape.unpair_station_clashes(rx["exposures"], catalog=movements, record=rx.get("supersets"))
    # #5861 L3/L6: LIVE only — equipment and pain on every exposure, then the fatigue model; in shadow it returns rx itself
    # #5861 FIX5: the served day's week plan (`live_sequence`, carried on the entry) and the session set cap, read under live only
    set_cap = (week_cfg or {}).get("session_set_ceiling")
    rx = live_session.for_live_draft(rx, rotation, inputs, block_workouts, movements, week=day_entry.get("live_week"), set_cap=set_cap)
    # #5796: an approved set raise (his recorded word, never his deviation by itself), after the live fit sized the slots
    words = getattr(inputs, "set_raise_records", None)
    words = words if words is not None else set_raise_word.load_records_failsoft()
    set_raise_word.apply(rx, words, inputs.target_date, set_cap, movements)
    session_shape.unpair_station_clashes(rx["exposures"], catalog=movements, record=rx.get("supersets"))
    return in_block, rotation, rx


def _floor_prescription(role: str, movements: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """(the Minimum Viable Session's prescription, its lines): the role at skill tier 1, the #4080 exemption off. #6379: an
    exposure the gym cannot serve (`equipment_access`, the one answer every prescriber reads) is left out and said — never an
    impossible prescription on the tired-day floor (the re-entry sibling's rule, #6378). The floor read no layer before."""
    from training import equipment_access

    rx = program_structure.session_prescription_for_role(
        role, deload=False, catalog_movements=movements, skill_ceiling=1, anchor_exempt=False
    )
    judge = equipment_access.judge(movements)
    keep, lines = [], []
    for e in rx.get("exposures") or []:
        why = judge(str(e["movement_key"])) if e.get("movement_key") else None
        if why:
            lines.append(f"floor: {e['movement_key']} left out — {why} ({equipment_access.ISSUE})")
        else:
            keep.append(e)
    return {**rx, "exposures": keep}, lines


def full_body_routines(
    inputs: GeneratorInputs,
    day_entry: dict[str, Any],
    week_cfg: dict[str, Any],
    landmarks: dict[str, Any],
    catalog: dict[str, Any],
    resolved_week: Any,
    targets: list[str],
    block_workouts: list[dict[str, Any]] | None = None,
) -> list[RoutineSpec]:
    """The program session for `day_entry['session_role']` — ideal + Minimum Viable Session
    floor (+ re-entry after a layoff). Pure apart from the same config/history reads as the
    muscle-budget path."""
    role = day_entry["session_role"]
    archetype = program_structure.SESSION_TEMPLATES[role]["archetype"]
    deload = bool(day_entry.get("deload"))
    skill_ceiling = int(week_cfg.get("skill_ceiling", 2))
    in_block, rotation, rx = _prescription(inputs, day_entry, catalog, block_workouts, deload, skill_ceiling, week_cfg)
    # a kept title-only variant (ADR-069) loads from its wire template id; the snapshot keeps the catalog's own hash
    load_catalog = in_block_variant.with_performed_template_ids(catalog, rx, in_block)  # #4431: the one resolver
    autoreg = _autoreg_multiplier(inputs.recovery_tier, inputs.acwr_flag)
    rationale: list[str] = [
        f"week grid source={resolved_week.source} ({resolved_week.detail})",
        f"archetype={archetype}; program=v{program_structure.PROGRAM_VERSION}; session_role={role}; autoreg={autoreg:.2f} (recovery={inputs.recovery_tier}, acwr={inputs.acwr_flag})",
    ]
    rationale += [*generator_inputs.rationale_lines(inputs), _sequence_line(day_entry)]  # #6461: what each input was read from
    rationale += live_session.rotation_lines(rotation)  # #5861 L6: live drops the pool lines the selection replaced
    rationale += set_raise_word.rationale_lines(rx)  # #5796: every approved set raise, applied or not
    if deload and rx.get("deload_trim"):
        t = rx["deload_trim"]
        rationale.append(f"deload: sets {t['sets_before']} -> {t['sets_after']} ({t['pct']}%), loads held")
    if day_entry.get("optional"):
        rationale.append(f"OPTIONAL session — {day_entry.get('gate') or 'not required this week'}")
    drop_accessories = live_session.drop_accessories(autoreg, rx, rationale, _AUTOREG_DROP_ACCESSORIES_AT)  # shadow: as before
    if drop_accessories:
        rationale.append("recovery/ACWR red: accessories dropped (§3 — the first thing dropped on a bad day); anchors unchanged")
    z2_floor = week_cfg.get("z2_floor_minutes", 90)
    if not _portfolio_guard(inputs.z2_minutes_7d, z2_floor):
        rationale.append(
            f"z2 7d={inputs.z2_minutes_7d:.0f} < floor {z2_floor}: the §3 session is already the minimum effective dose, "
            "so the strength budget is NOT trimmed further — walk more instead"
        )
    elif inputs.z2_minutes_7d is None:
        rationale.append(_rg.Z2_UNKNOWN_NOTE)

    notes_mode = week_cfg.get("exercise_notes_mode", "one_best_line")
    # through the module attribute, so ONE patch point (routine_generator._load_note_indexes)
    # stubs the history read for both paths
    note_indexes = _rg._load_note_indexes(week_cfg, notes_mode)
    # #5373: his stride, read only when the session carries a carry (one fail-soft apple_health read, the same patch-point shape)
    has_carry = not drop_accessories and any(e.get("intensity") == "carry" for e in rx["exposures"])
    stride = _carry_stride(inputs.target_date) if has_carry else None
    blocks, used, unresolved = _blocks_from_prescription(
        rx, load_catalog, note_indexes, notes_mode, anchors_only=drop_accessories, stride=stride
    )
    for line in unresolved:
        rationale.append(f"UNRESOLVED — {line}")

    history_index, weight_index, _cardio, _whoop = note_indexes
    # #4090: v0.3 §3's entry ramp — the week's share of band e1RM (#4388; a novel-again anchor's set), never 100 %
    # of the band best. The week is the session sequence's (#4110 — completed sessions, not
    # calendar weeks); a day with no program week (before the block start) ramps as week 1.
    ramp_week = int(day_entry.get("week") or 1)
    ramp_p = load_ramp.params()
    rationale.append(
        f"loads: v0.3 §3 entry ramp, week {ramp_week} = {load_ramp.ramp_pct(ramp_week, ramp_p)}% of band e1RM — of the anchor set, "
        f"after the {ramp_p['discount_pct']}% detraining discount, on novel-again anchors >= {load_ramp.DETRAINING_ANCHOR_AGE_DAYS} d "
        "older than block 1 (#4388) "
        f"(cap {ramp_p['cap_pct']}% of band e1RM; no in-band history -> the nearest band he has lifted in); "
        "a load already moved at the set's rep floor at this band this cycle, no layoff, is held — never ramped under (#4408); "
        "back-offs −10 % of the top set"
    )
    load_floors = _session_loads(blocks, load_catalog, history_index, weight_index, inputs, week_cfg, rationale, ramp_week, rx, deload)
    warmups = _back_offs_then_warmups(blocks, used, rationale, load_floors, load_catalog.get("movements") or {})
    # #5428: the Hevy note is composed LAST, from what every load and warm-up pass decided — the effort, at most one
    # reason (a row more than one step from PREVIOUS, or a scheme change), at most one cue; the passes' own text is kept
    # on inputs_snapshot["lift_notes"], never on the wire
    note_record = _compose_notes(blocks, load_catalog, load_floors, history_index, inputs, rotation, deload, drop_accessories)
    caps = {
        "total_sets": week_cfg["session_set_ceiling"],
        "session_minutes": week_cfg["session_minutes_ceiling"],
        "weekly_volume_per_muscle": week_cfg["weekly_volume_cap_per_muscle"],
    }
    total_sets = sum(warmup_sets.working_set_count(b.sets) for b in blocks)
    assert total_sets <= caps["total_sets"], f"BUG: total_sets {total_sets} > cap {caps['total_sets']}"
    shape = _fit_session_shape(blocks, rx, caps, load_catalog, rationale)  # #5069: the charter's session shape (#5861 L6 live fit)
    est_minutes, total_sets = shape["lifting_minutes"], shape.get("working_sets", total_sets)  # #5861 L6: after a live time fit

    budget_used: dict[str, int] = {}
    for b in blocks:
        muscle = credited_muscle(catalog.get("movements", {}).get(b.movement_key)) or "unknown"  # #6384: a volume credit counts
        budget_used[muscle] = budget_used.get(muscle, 0) + warmup_sets.working_set_count(b.sets)
    rationale.append(f"{total_sets} sets over {len(blocks)} movements (~{est_minutes} min) + {warmups['warmup_sets']} warm-up set(s)")

    label = rx["role_label"]
    week_tag = f" — W{day_entry['week']}" if day_entry.get("week") else ""
    title = f"{label}{week_tag}" + (" DELOAD" if deload else "") + f" — {inputs.target_date}"  # e.g. "LOWER-HEAVY — W1 — 2026-09-25"
    if day_entry.get("optional"):
        title += " (optional)"
    calendar_snapshot = {
        k: day_entry.get(k)
        for k in ("source", "week", "block", "deload", "label", "session_role", "session_in_week", "sequence_index", "position_label")
    }
    calendar_snapshot["advanced_by"] = day_entry.get("advanced_by")
    ideal = RoutineSpec(
        routine_id=_new_routine_id(inputs.target_date, archetype, "ideal"),
        target_date=inputs.target_date,
        archetype=archetype,
        variant="ideal",
        title=title,
        notes="\n".join(rationale[:6]),
        version=1,
        created_at=_now_iso(),
        created_by="cron",
        source_action="cron_generated",
        status="draft",
        exercises=blocks,
        budget_used=budget_used,
        inputs_snapshot=_build_inputs_snapshot(inputs, landmarks, catalog)
        | {
            "load_floors": load_floors,
            "session_prescription": rx,
            "calendar": calendar_snapshot,
            "warmups": warmups,
            "session_shape": shape,
            "rotation": rotation,  # #5075: routine_repo.draft_versioned records its ledger_writes
        }
        | selection_engine.snapshot_fields(rotation)  # #5773: selection_shadow (proposed library) or selection (approved)
        | note_record,
        rationale=rationale,
        caps=caps,
    )
    attach_cardio_cues(ideal, catalog=catalog, cardio_index=note_indexes[2], whoop_index=note_indexes[3], serve_baseline=True)  # #6477

    # The Minimum Viable Session (§3): anchors only, top set + one back-off, ~25 min.
    # Resolved at skill tier 1 — the floor has always been machine/DB-only for the version
    # of Matthew who shows up tired, so the bench anchor is the machine press here.
    # anchor_exempt=False: the #4080 exemption targets the interim Sports-Medicine ceiling
    # (2), not this deliberately lower tired-day floor — a barbell top set has no business
    # on the Minimum Viable Session regardless of which pattern family it belongs to.
    mvs_rx, mvs_lines = _floor_prescription(role, catalog.get("movements") or {})
    mvs_blocks, _mvs_used, _ = _blocks_from_prescription(mvs_rx, catalog, None, "off", anchors_only=True, top_plus_one=True)
    floor_cap = int(week_cfg.get("floor_session_set_count", 6)) + 2
    floor = RoutineSpec(
        routine_id=_new_routine_id(inputs.target_date, archetype, "floor"),
        target_date=inputs.target_date,
        archetype=archetype,
        variant="floor",
        title=f"Floor — {inputs.target_date}",
        notes="Minimum Viable Session (§3): anchors only, top set + one back-off, ~25 min.",
        version=1,
        created_at=_now_iso(),
        created_by="cron",
        source_action="floor",
        status="draft",
        sibling_routine_id=ideal.routine_id,
        exercises=mvs_blocks,
        budget_used={b.movement_key: len(b.sets) for b in mvs_blocks},
        inputs_snapshot={"variant": "floor", "target_minutes": week_cfg.get("floor_session_minutes", 25), "session_role": role},
        rationale=["Minimum Viable Session — anchors only, top set + one back-off (§3).", *mvs_lines],
        caps={
            "total_sets": max(floor_cap, sum(len(b.sets) for b in mvs_blocks)),
            "session_minutes": week_cfg.get("floor_session_minutes", 25) + 5,
        },
    )
    ideal.sibling_routine_id = floor.routine_id
    result = [ideal, floor]
    if layoff_tiers.offers_re_entry(inputs.days_since_last_workout):  # #6502: the ladder's re-entry rung (#6461: None = unread)
        result.append(re_entry_session.role_re_entry(inputs, archetype, rx, catalog, ideal.routine_id, deload))  # #6378: the role
    return result
