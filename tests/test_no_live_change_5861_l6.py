"""#5861 L6 — THE NO-LIVE-CHANGE PROOF for the validation lane: while the exercise library is `proposed`, every drafted week
SERVES exactly what the base tree served (base: the integration branch at ea3906604, before any L6 commit).

Two halves:
  1. PINNED DIGESTS — `scripts/sample_weeks_5861.served_digest("proposed")`: per synthetic profile, sha256 of everything a
     drafted week serves (titles, every lift's sets, reps and Hevy note, the compiled Hevy body, the cardio block, the
     rationale, the minutes). The world is built from the #5075 pools (`prior="pools"`), so it does not move when the library
     or the catalog is regenerated. The pins were computed by running this same harness against a `git archive` export of
     ea3906604 and against this branch: identical. The selection's SHADOW record (`inputs_snapshot.selection_shadow`) is not
     served and is not pinned — L6's catalog entries and cue sheets change what the shadow ranks, by design.
  2. LIVE CODE NEVER RUNS IN SHADOW — L6's live-only entry points are replaced by functions that FAIL the test, and every
     profile's week drafts clean in proposed mode.

Must-fail controls (run on the lane, recorded on the PR): `live_session.drop_accessories` ignoring its live mark (the
shadow red-day rule changed) -> half 1 red for the red-readiness profiles and half 2 red; `live_session.for_live_draft`
skipping its mode check -> half 2 red.
"""

from __future__ import annotations

import pathlib
import sys
from contextlib import ExitStack
from unittest.mock import patch

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
for _p in (REPO, REPO / "lambdas", REPO / "scripts"):
    sys.path.insert(0, str(_p))

import sample_weeks_5861 as sw  # noqa: E402

PINNED = {
    "a_large_deficit_experienced": "beb15e71b3fef4a0",
    "b_shoulder_flag_low_recovery": "fd30c4179e79d358",
    "c_equipment_limited": "6bc643ac77109ae0",
    "d_stalled_anchor_adherence_dip": "6edb90c67bdec562",
    "e_short_week": "4de477653c523fb2",
    "f_high_fatigue_poor_sleep": "7bb8af3763f401df",
}
PINNED_BEFORE_6379 = {
    "a_large_deficit_experienced": "e12b667c4a7e0513",
    "b_shoulder_flag_low_recovery": "215fe3de555c8329",
    "c_equipment_limited": "e12b667c4a7e0513",
    "d_stalled_anchor_adherence_dip": "2b2d387dfc91b4d6",
    "e_short_week": "b0ee6455d21957bf",
    "f_high_fatigue_poor_sleep": "614bb5c53e2ccdc8",
}
"""The pins before #6379 moved every one of them on purpose (see `test_the_6379_pin_move_is_the_pools_inventory_and_nothing_else`)."""
PINNED_BEFORE_6460 = {
    "a_large_deficit_experienced": "720a4951e3976437",
    "b_shoulder_flag_low_recovery": "8cb0df9500bacb27",
    "c_equipment_limited": "720a4951e3976437",
    "d_stalled_anchor_adherence_dip": "256d49fbcdf07059",
    "e_short_week": "c57475b2302ce1a6",
    "f_high_fatigue_poor_sleep": "614bb5c53e2ccdc8",
}
"""The pins before #6460 moved five of them on purpose (see `test_the_6460_pin_move_is_the_retired_step_and_nothing_else`)."""
PINNED_BEFORE_6025 = {
    "a_large_deficit_experienced": "f5b248414c552ff3",
    "b_shoulder_flag_low_recovery": "ad631de9b35db625",
    "c_equipment_limited": "f5b248414c552ff3",
    "d_stalled_anchor_adherence_dip": "6c1a34a6687277e8",
    "e_short_week": "42372f68d3525bc1",
    "f_high_fatigue_poor_sleep": "4ce55cbe1c1cc4f5",
}
"""The pins before #6025 moved every one of them on purpose (see `test_the_6025_pin_move_is_the_kb_template_and_nothing_else`)."""
PINNED_BEFORE_6384 = {
    "a_large_deficit_experienced": "849f875e19ca220c",
    "b_shoulder_flag_low_recovery": "50970ff1f7245821",
    "c_equipment_limited": "849f875e19ca220c",
    "d_stalled_anchor_adherence_dip": "355906729d1890df",
    "e_short_week": "42372f68d3525bc1",
    "f_high_fatigue_poor_sleep": "57c863eefaee7ba2",
}
"""The #6014 pins, before #6384 moved five of them on purpose (see `test_the_6384_pin_move_is_the_pallof_label_and_nothing_else`)."""
"""Computed on the base tree (ea3906604) and on this branch — identical. (a) and (c) agreed until #6379 because the rollback
path ignored the equipment profile: the gap the live session fit closes.
#6379 moved every pin ON PURPOSE: the #5075 pools now refuse a movement the exercise library holds not available at home_gym
(`variant_rotation.library_unavailable`), as the live selection always did — so the pec-deck and unconfirmed calf-raise
members leave their pools, and (c)'s own unavailable equipment now reaches the rollback path's pools too, so (a) and (c) no
longer agree. With `library_unavailable` returning nothing (`_pre_6379`), `PINNED_BEFORE_6379` comes back exactly.
#6014 (coaching decision 2026-11-15, owner-vetoable) moved every pin ON PURPOSE: the heavy-upper row is pinned to the one-arm dumbbell row (`SESSION_TEMPLATES['upper_heavy']['anchor_keys']`),
so the rollback path serves it too. With that pin removed the previous pins (482036aa60a4ad1e, ...) come back exactly.
#6384 (2026-11-29) moved five pins ON PURPOSE: the movement catalog now credits the Pallof press to the core (abs, the
exercise library's reviewed target) instead of Hevy's `shoulders` label, so the charter's core pool admits it as listed. The
pool grows by one member, so the lower_volume core slot's week-4 rotation lands one member later (Side Bend -> Torso Rotation
instead of Torso Rotation -> Cable Twist). Nothing else served changes. With the two Pallof entries put back to `shoulders`,
the pre-#6384 pins (`PINNED_BEFORE_6384`) come back exactly.
#6460 (owner ruling 2026-11-30, decision 9: the in-session load step retired everywhere) moved (a)-(e) ON PURPOSE: the rollback
path no longer writes the session block's load rule, a held top-of-range lift's "on later sets" step (now `Same load: all sets
to N reps, then up.`) or a carry's set-2 step (now `Both RPE 7 or less → heavier next time.`), and the cue lines those steps had
crowded out of the phone budget come back (a prep or sheet cue). (f), a red-readiness week, carried no step. With the three
builders and exercise 1's budget put back (`_pre_6460`), `PINNED_BEFORE_6460` (the previous pins) come back exactly.
#6372/#6373 (owner rulings R2/R2a, 2026-11-29) moved (a), (c), (d) and (f) ON PURPOSE: the engine's v0.3 floor — which the
rollback path serves — is never above the movement's last performed load for the slot (`recent_load.apply`). With that one
step replaced by a no-op, the #6384 pins (7f2827b5b5b10d72, ad631de9b35db625, 6e9f0c44a32dd81f, 0bd966af66c094e9 …) come back
exactly; `PINNED_BEFORE_6384` is likewise R2-inclusive (computed on the combined tree, 2026-11-29).
#6025 (owner ruling 2026-11-29 on #6014) moved every pin ON PURPOSE: the kettlebell slot's entry logs under his own Hevy
template 'Deadlift (Kettlebell)' instead of Sumo Deadlift D20D7BBE — the served title, the compiled template id and the slot's
rationale line change, and a synthetic sumo log no longer counts as an entry exposure. With the catalog hint, the title and
`kb_entry`'s template put back, `PINNED_BEFORE_6025` (the previous pins) come back exactly; with the Pallof press also put
back, `PINNED_BEFORE_6384`. The same evening's #6384 muscle sweep and the farmers-walk / kettlebell-deadlift credit rulings
move NO pin (`test_the_2026_11_29_muscle_changes_move_no_served_week`)."""


def test_the_proposed_drafts_serve_exactly_what_the_base_tree_served():
    assert sw.served_digest("proposed") == PINNED


def _catalog_patched(mutate):
    """Every catalog read the drafted week makes (the generator's `_load_json`, the template resolver's cache) sees `mutate`."""
    import copy

    from training import hevy_template_cache as htc, routine_generator as rg

    real = rg._load_json

    def edited(data):
        data = copy.deepcopy(data)
        mutate(data["movements"])
        return data

    def load(name):
        return edited(real(name)) if name == "movement_catalog.json" else real(name)

    return [patch.object(rg, "_load_json", load), patch.dict(htc._mem_cache, {"_catalog": edited(real("movement_catalog.json"))})]


def _pre_6025(mv):
    mv["kettlebell_deadlift"].update(hevy_template_id_hint="D20D7BBE", title="Sumo Deadlift")


def _pre_6025_kb_entry():
    """`kb_entry` as it read before #6025: Sumo Deadlift's id and title (and the note that named it Hevy's)."""
    from training import kb_entry

    note, exposures = kb_entry.note, kb_entry.exposures
    return [
        patch.object(kb_entry, "ENTRY_TEMPLATE_ID", "D20D7BBE"),
        patch.object(kb_entry, "ENTRY_TITLE", "Sumo Deadlift"),
        patch.object(kb_entry, "note", lambda n: note(n).replace("logged as his Hevy", "logged as Hevy's")),
        patch.object(kb_entry, "exposures", lambda w, d, template_ids=("D20D7BBE",): exposures(w, d, template_ids)),
    ]


def _pre_6460():
    """The note builders as they wrote before #6460 (owner ruling 2026-11-30, decision 9, retired the in-session load step
    everywhere): the session block's load rule (`rule_lines`), a held top-of-range lift's step on later sets (`held_top_line`)
    and a carry's set-2 step (`carry_adjust_line`) — verbatim from the pre-#6460 grammar."""
    from training import hevy_note_grammar as g

    def rule_lines(mode):
        return list(g.LOAD_RULE_LINES) if mode == "ex1" else list(g.OTHER_LIFTS_RULE_LINES) if mode == "others" else []

    def held_top_line(
        rep_hi, *, working_sets=2, row_lb=None, stack=False, per_hand=False, step_lb=None, next_step_lb=None, small_step_lb=None
    ):
        hi = g.fmt_num(rep_hi)
        if int(working_sets or 0) < 2:
            return f"{g.SAME_LOAD}: {hi} reps again → {g._step_text(next_step_lb or step_lb or 5, per_hand)} next session."
        lo_rpe, hi_rpe = g.fmt_num(g.ONE_STEP_RPE[0]), g.fmt_num(g.ONE_STEP_RPE[1])
        one = float(step_lb or 5)
        head = f"{g.SET_1_HEAD}{hi} reps at RPE"
        if stack:
            return f"{head} {hi_rpe} or less → next plate on later sets."
        if row_lb is not None and float(row_lb) < g.SMALL_LOAD_LB:
            return f"{head} {hi_rpe} or less → {g._step_text(small_step_lb or one, per_hand)} on later sets."
        return f"{head} 7 or less → {g._step_text(2 * one, per_hand)} on later sets; {lo_rpe}–{hi_rpe} → {g._step_text(one, per_hand)}."

    def carry_adjust_line(step_lb):
        return f"Set 1 at RPE 7 or less: {g._step_text(2 * float(step_lb or 5), True)}."

    def ex1_room():  # exercise 1's budget measured under the block as it then stood (#6460 holds the same number)
        block = session_block.render(max(g.SESSION_DAYS, key=len), session_block.compounds_band(), session_block.step_lb())
        return min(g.LIFT_MAX_LINES, g.EX1_MAX_LINES - 1 - g.phone_lines(block))

    from training import lift_note, session_block

    return [
        patch.object(g, "rule_lines", rule_lines),
        patch.object(g, "held_top_line", held_top_line),
        patch.object(g, "carry_adjust_line", carry_adjust_line),
        patch.object(lift_note, "_ex1_room", ex1_room),
    ]


def _pre_6379():
    """The #5075 pools as they read before #6379: the charter's `equipment.not_available` list only, never the library's gym
    inventory (`variant_rotation.library_unavailable` returning nothing)."""
    from training import variant_rotation as vr

    return [patch.object(vr, "library_unavailable", lambda catalog_movements, lib=...: {})]


def _digest_with(patches):
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        return sw.served_digest("proposed")


def test_the_6025_pin_move_is_the_kb_template_and_nothing_else():
    """Mutation control for the #6025 re-pin: put the kettlebell deadlift back on Sumo Deadlift's template (catalog + kb_entry)
    and every digest returns to its pre-#6025 value, so the template is the ONLY thing that moved what the week serves."""
    assert _digest_with(_catalog_patched(_pre_6025) + _pre_6025_kb_entry() + _pre_6460() + _pre_6379()) == PINNED_BEFORE_6025


def test_the_6384_pin_move_is_the_pallof_label_and_nothing_else():
    """Mutation control for the #6384 re-pin: put the Pallof press back under Hevy's `shoulders` label (and the kettlebell
    deadlift back on Sumo Deadlift, #6025) and every digest returns to its pre-#6384 value, so the Pallof correction is the
    ONLY other thing that moved what the week serves."""

    def hevy_label(mv):
        _pre_6025(mv)
        for key in ("cable_pallof_press", "pallof_press"):
            mv[key]["primary_muscle"] = "shoulders"

    assert _digest_with(_catalog_patched(hevy_label) + _pre_6025_kb_entry() + _pre_6460() + _pre_6379()) == PINNED_BEFORE_6384


def test_the_6460_pin_move_is_the_retired_step_and_nothing_else():
    """Mutation control for the #6460 re-pin: put the three retired in-session step builders back (and exercise 1's budget as
    it was measured beside them) and every digest returns to its pre-#6460 value, so the retired step and the cue room it had
    taken are the ONLY things that moved what the rollback path serves."""
    assert _digest_with(_pre_6460() + _pre_6379()) == PINNED_BEFORE_6460


def test_the_6379_pin_move_is_the_pools_inventory_and_nothing_else():
    """Mutation control for the #6379 re-pin: the pools read the charter's not_available list alone again (no library
    inventory refusal) and every digest returns to its pre-#6379 value, so the inventory read is the ONLY thing that moved
    what the rollback path serves."""
    assert _digest_with(_pre_6379()) == PINNED_BEFORE_6379


def test_the_2026_11_29_muscle_changes_move_no_served_week():
    """The #6384 sweep, the farmers-walk ruling and the kettlebell deadlift's volume credit: put every swept entry back on
    Hevy's label, the farmers walk back to `other`, and drop the credit — the served weeks are exactly the pins. The muscle
    changes move what is COUNTED (per_muscle, the week's tallies), never what is SERVED here."""
    from training.muscle_volume import HEVY_MUSCLE_GROUP

    def hevy_labels(mv):
        for key, e in mv.items():
            if str(e.get("primary_muscle_source") or "").startswith(("exercise_library.target:", "owner_ruling:")):
                if key in ("cable_pallof_press", "pallof_press", "linear_leg_press"):
                    continue  # lane E's named three: pinned above
                label, planner = HEVY_MUSCLE_GROUP.get(str(e.get("hevy_primary_muscle_group") or "other"), (None, "other"))
                e.update(primary_muscle=planner, volume_muscle=label)
            e.pop("volume_credit", None)

    assert _digest_with(_catalog_patched(hevy_labels)) == PINNED


def _poisoned():
    from health import rate_policy
    from training import (
        cardio_model,
        live_balance,
        live_load,
        live_rules,
        live_rulings,
        live_safety,
        live_sequence,
        live_session,
        live_settings,
        live_shape,
        live_volume,
        live_week,
        selection_live,
    )

    def boom(name):
        def _f(*a, **k):
            pytest.fail(f"live-only {name} ran while the library is proposed")

        return _f

    targets = [
        (live_session, "fit_exposures"),
        (live_session, "_replacement"),
        (live_session, "_refit"),
        (live_session, "_unpair"),
        (live_session, "summary"),
        (live_session, "contradictions"),
        (selection_live, "build_policy"),
        (selection_live, "select_slot"),
        (selection_live, "changes_served"),
        (live_week, "cardio_progress"),
        (live_week, "vertical_pull_fallback"),
        (live_week, "symptom_gate"),
        (live_balance, "pain_assess"),
        (live_balance, "library_fallbacks"),
        (live_balance, "one_effort"),
        (live_balance, "cardio_machine"),
        (live_balance, "machine_label"),
        (live_safety, "flag_joints"),
        (live_safety, "mild_pain_tids"),
        (live_safety, "no_step"),
        (live_safety, "coherent_effort"),
        (live_safety, "fix_block"),
        (live_shape, "order_lower_volume"),
        (live_shape, "deadlift_shape"),
        (live_shape, "walk_prompt"),
        (live_shape, "walk_note"),
        (live_rules, "isolation_joint_cap"),
        (live_rules, "note_class"),
        (live_rules, "self_report"),
        (live_sequence, "week_plan"),
        (live_sequence, "plan_for_days"),
        (live_sequence, "declared_days"),
        (live_sequence, "entry_week"),
        (live_rulings, "lead_lift"),
        (live_rulings, "purpose_line"),
        (live_rulings, "doses"),
        (live_rulings, "evidence_line"),
        (live_rulings, "rate_line"),
        # #5861 fix round 9: the consolidated rules never run in shadow (set_loads / familiar_keys are reached and return first)
        (live_settings, "settings"),
        (live_volume, "week_plan"),
        (live_volume, "apply"),
        (live_volume, "pair_anchors"),
        (live_volume, "fit_sets"),
        (live_volume, "time_fit"),
        (live_load, "decide"),
        (live_load, "step_rpe"),
        (live_load, "effort_line"),
        (live_load, "previous_clause"),
        (live_load, "history"),
        (live_load, "mark_novelty"),
        (live_load, "slump"),
        (live_load, "slump_trim"),
        (cardio_model, "recorded_aerobic"),
        (rate_policy, "advisory_ceiling"),
    ]
    return [patch.object(mod, name, boom(f"{mod.__name__}.{name}")) for mod, name in targets]


def test_no_l6_live_only_code_runs_in_shadow():
    with ExitStack() as stack:
        for p in _poisoned():
            stack.enter_context(p)
        for name, prof in sw.load_profiles().items():
            world = sw.build_world(prof, "proposed", prior="pools")
            week = sw.generate_week(prof, "proposed", world)
            for s in week["sessions"]:
                assert s["live_fit"] is None and s["fatigue"] is None, name
                assert not any(
                    ln.startswith(("swapped (live)", "skipped (live)", "time (live)", "fatigue (live)")) for ln in s["rationale"]
                )


def test_the_crons_session_sequence_is_unchanged_while_the_library_is_proposed():
    """#5861 FIX5: the week rule is wired into the cron's sequence (`routine_generator._schedule_entry_for_date` ->
    `session_sequence.next_session(skip=...)`, `live_sequence`) behind `mode() == "live"`. With the committed library rolled back (status proposed)
    the served entry is exactly `next_session` without a skip, on every day of a DIP week (the case the live rule changes) —
    and the live week plan never runs. Control: the same record under an approved copy serves a different week (no
    shoulders+arms) and carries `live_week`."""
    import copy
    import json

    from training import live_sequence, routine_generator as rg, selection_engine as se, session_sequence as ss

    prof = sw.load_profiles()["a_large_deficit_experienced"]
    world = sw.build_world(prof, "proposed")
    start = sw._day(prof["as_of"], -14)
    keep = {sw._day(start, d) for d in (0, 3, 7, 8, 11)}  # five of ten mornings: a dip (tests/test_programming_fix3_5861.py)
    record = [w for w in world["record"] if w["date"] < start or w["date"] in keep]
    lib = json.loads((REPO / "config" / "exercise_library.json").read_text())
    assert lib["status"] == "approved"  # owner approval 2026-11-14: the rollback copy (status proposed) is what is held here
    lib["status"] = "proposed"
    lib.pop("approved_on", None)
    week_cfg = {"schedule": {}}
    days = [sw._day(prof["as_of"], n) for n in range(5)]
    with (
        patch.object(se, "load_library_failsoft", lambda: lib),
        patch.object(live_sequence, "week_plan", lambda *a, **k: pytest.fail("the live week plan ran while the library is proposed")),
    ):
        served = [rg._schedule_entry_for_date(d, week_cfg, "module", record, []) for d in days]
    assert served == [ss.next_session(d, record, []) for d in days]
    assert all("live_week" not in e for e in served)
    live = copy.deepcopy(lib) | {"status": "approved", "approved_on": "2026-01-02"}  # fix round 11: live needs the stamp
    with patch.object(se, "load_library_failsoft", lambda: live):
        roles = [rg._schedule_entry_for_date(d, week_cfg, "module", record, []).get("live_week") for d in days]
    assert all(r and "shoulders_arms" in r["skip"] for r in roles)  # control: live, the dip week skips shoulders+arms
