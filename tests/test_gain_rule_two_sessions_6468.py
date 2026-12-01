"""#6468 — owner rulings 1 and 6 (2026-11-30), on synthetic fixtures (no real reading from the owner's data).

Ruling 6, the load step: the charter's gain rule governs — a step needs TWO consecutive topped same-role exposures, each with
its RPE LOGGED at or under target. The live engine's one-exposure step and its "unlogged RPE passes" are retired; the #6403/R2
high-rep wait and the R2a grind step-down stay as ruled.

Ruling 1, off-script sets (refined 2026-11-30 after the live before/after; charter 1.54.0 `progression.self_raised_load`): a
CLEAN set above the prescription moves the next load at most one implement step toward it; a GRIND above it (under the rep
floor, over the RPE ceiling) never counts; an inconsistent log holds at the prescription — in the live model (`live_load.on_script`), in
the engine floor (`recent_load`, `load_ramp.achieved_hold`, `routine_generator.band_matched_best`) and in the gain-rule audit
(`load_progression`), which no longer reads the volume day as the heavy slot's exposure (sc-5).
"""

from __future__ import annotations

import os
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))

from training import live_load, load_progression as lp, off_script, recent_load  # noqa: E402

LB = 0.45359237
TARGET = 9.0  # a synthetic working RPE target


def kg(lb: float) -> float:
    return lb * LB


def row(date: str, *sets: tuple[float, int, float | None], role: str = "upper_volume", rx_lb: float | None = None) -> dict:
    """A live-model exposure: sets as (lb, reps, rpe)."""
    out = {"date": date, "role": role, "sets": [{"kg": kg(lb), "reps": r, "rpe": rpe} for lb, r, rpe in sets]}
    return out | ({"rx_kg": kg(rx_lb)} if rx_lb is not None else {})


def decide(rows: list[dict], lo: int = 8, hi: int = 12, equipment: str = "barbell", **kw) -> dict:
    d = live_load.decide(rows, lo, hi, equipment, target_rpe=kw.pop("target_rpe", TARGET), **kw)
    assert d is not None
    return d


def lb_of(d: dict) -> float:
    return round(d["kg"] / LB * 2) / 2


# ── ruling 6: the load step ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_one_topped_exposure_holds():
    rows = [row("2026-01-08", (100, 12, 8), (100, 12, 8.5)), row("2026-01-01", (100, 10, 8), (100, 9, 8.5))]
    d = decide(rows)
    assert d["mode"] == "hold" and lb_of(d) == 100, d
    assert "two sessions running" in d["clause"]


def test_two_topped_exposures_with_logged_rpe_step():
    rows = [row("2026-01-08", (100, 12, 8), (100, 12, 8.5)), row("2026-01-01", (100, 12, 8.5), (100, 12, 9))]
    d = decide(rows)
    assert d["mode"] == "up" and lb_of(d) == 105, d


def test_two_topped_exposures_one_rpe_unlogged_hold():
    rows = [row("2026-01-08", (100, 12, 8), (100, 12, None)), row("2026-01-01", (100, 12, 8.5), (100, 12, 9))]
    d = decide(rows)
    assert d["mode"] == "hold" and lb_of(d) == 100, d
    older_unlogged = [row("2026-01-08", (100, 12, 8), (100, 12, 8)), row("2026-01-01", (100, 12, None), (100, 12, None))]
    assert decide(older_unlogged)["mode"] == "hold"


def test_two_topped_at_two_different_loads_hold():
    rows = [row("2026-01-08", (105, 12, 8), (105, 12, 8)), row("2026-01-01", (100, 12, 8), (100, 12, 8))]
    assert decide(rows)["mode"] == "hold"


def test_effort_unknown_never_earns_a_step():
    """Rule 3 no longer rides a step on reps alone: RPE 10 logged on everything is never 'at or under target'."""
    rows = [row("2026-01-08", (100, 12, 10), (100, 12, 10)), row("2026-01-01", (100, 12, 10), (100, 12, 10))]
    assert decide(rows)["mode"] == "hold"


def test_held_reason_reads_as_the_grammar():
    from training import hevy_note_grammar as g

    rows = [row("2026-01-08", (100, 12, 8), (100, 12, 8.5)), row("2026-01-01", (100, 10, 8))]
    assert g.HELD_TOP_RE.match(decide(rows)["clause"])


# ── controls: R2 high-rep wait and R2a grind step-down, unchanged ───────────────────────────────────────────────────────────
def test_control_r2_high_rep_wait_unchanged():
    rows = [row("2026-01-08", (300, 15, 8), (300, 15, 8)), row("2026-01-01", (300, 13, 8), (300, 12, 8))]
    d = decide(rows, 8, 15, "machine")
    assert (d["mode"], d["why"]) == ("hold", "high-rep work: the top twice first"), d
    twice = [row("2026-01-08", (300, 15, 8), (300, 15, 8)), row("2026-01-01", (300, 15, 8), (300, 15, 8))]
    assert decide(twice, 8, 15, "machine")["mode"] == "up"


def test_control_r2a_grind_step_down_unchanged():
    rows = [row("2026-01-08", (200, 8, 8), (200, 8, 9.5)), row("2026-01-01", (200, 8, 8.5), (200, 8, 10))]
    d = decide(rows)
    assert d["mode"] == "down" and lb_of(d) < 200, d
    assert d["why"] == "two hard sessions at this load, reps not improving"


# ── ruling 1: off-script sets ────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_ramp_set_above_the_working_sets_is_not_the_reference():
    """The issue's specimen shape: one heavy set under the rep floor over working sets at a lighter load holds the working load."""
    rows = [row("2026-01-08", (120, 10, 8), (120, 10, 8.5), (150, 5, 9.5)), row("2026-01-01", (120, 10, 8), (120, 10, 8))]
    d = decide(rows, 8, 12, "machine")
    assert lb_of(d) == 120 and d["mode"] == "hold", d


def test_a_set_above_the_prescribed_load_is_not_the_reference():
    """Meeting the rep floor is not enough: a set heavier than the prescription is off script (ruling 1)."""
    rows = [row("2026-01-08", (120, 8, 8), (135, 8, 9.5), rx_lb=120), row("2026-01-01", (120, 9, 8), rx_lb=120)]
    d = decide(rows, 8, 12, "machine")
    assert lb_of(d) == 120, d
    assert all(s["kg"] <= kg(120) + 0.01 for s in live_load.on_script(rows, 8)[0]["sets"])


def test_an_above_prescription_grind_does_not_move_the_live_floor():
    """Two heavy days each opened with a 3-rep grind above the prescription, then back-offs AT the floor: no step-down from the
    grind (the old reference read 'under 4 reps two sessions running' and stepped down from the off-script load)."""
    a = row("2026-01-08", (260, 3, 9.5), (230, 4, 8), (230, 4, 8), role="lower_heavy", rx_lb=245)
    b = row("2026-01-01", (260, 3, 9.5), (245, 5, 9), (230, 5, 8.5), role="lower_heavy", rx_lb=250)
    d = decide([a, b], 4, 6, "barbell", target_rpe=8.0)
    assert (d["mode"], lb_of(d)) == ("hold", 230), d  # main: "down: under 4 reps 2 sessions running" from the 260 grind
    assert "under 4 reps" not in d["why"]


def test_a_clean_set_above_reads_one_step_over_and_a_grind_is_not_read():
    """Charter 1.54.0: a CLEAN set above the prescription (rep floor met, RPE logged at or under the ceiling) is read at most one
    implement step over it; a GRIND above it (over the ceiling) is not read at all."""
    rows = [row("2026-01-08", (140, 10, 8), (140, 6, 9.5), rx_lb=120), row("2026-01-01", (120, 10, 8), rx_lb=120)]
    read = live_load.on_script(rows, 8, "machine")
    assert [r["date"] for r in read] == ["2026-01-08", "2026-01-01"]
    assert [(round(s["kg"] / LB), s["reps"]) for s in read[0]["sets"]] == [(125, 10)]
    assert lb_of(decide(rows, 8, 12, "machine")) == 125
    grinds = [row("2026-01-08", (140, 6, 9.5), (140, 10, None), rx_lb=120), row("2026-01-01", (120, 10, 8), rx_lb=120)]
    assert [r["date"] for r in live_load.on_script(grinds, 8, "machine")] == ["2026-01-01"]  # nothing clean: no exposure


def test_the_owner_example_a_clean_raise_moves_one_step():
    """The ruling's own shape on synthetic numbers (deadlift 245 x 5 @ 8.5 against 230 -> about 235): working at the
    prescription minus one step, then clean sets 15 lb over it -> the next load is ONE step over the prescription."""
    a = row("2026-01-08", (195, 5, 8), (215, 5, 8.5), (215, 5, 8.5), role="lower_heavy", rx_lb=200)
    b = row("2026-01-01", (195, 6, 8), (195, 6, 8), role="lower_heavy", rx_lb=200)
    d = decide([a, b], 4, 6, "barbell", target_rpe=8.0)
    assert lb_of(d) == 205, d  # not 195 (the on-script set), not 215 (the raised load)


def test_an_inconsistent_log_holds_at_the_prescription():
    """Heuristic (`off_script.INCONSISTENT_LOAD_RATIO`): one session's sets at the same reps and RPE at loads more than 1.5x
    apart cannot tell what he lifted — it reads AT the prescription, and it is never one of the gain rule's two sessions.
    With no prescription on file it is not read. Control: a 1.4x spread is an ordinary pyramid, read as logged."""
    from training import off_script as osc

    bad = row("2026-01-08", (55, 15, 7.5), (55, 15, 7.5), (110, 15, 7.5), role="lower_heavy", rx_lb=100)
    good = row("2026-01-01", (100, 15, 7.5), (100, 15, 7.5), role="lower_heavy", rx_lb=100)
    assert osc.inconsistent(bad["sets"], "kg") and not osc.inconsistent(good["sets"], "kg")
    read = live_load.on_script([bad, good], 8, "machine")
    assert read[0]["unreliable"] and {round(s["kg"] / LB) for s in read[0]["sets"]} == {100}
    d = decide([bad, good], 8, 15, "machine")
    assert (d["mode"], lb_of(d)) == ("hold", 100), d  # topped twice, but the inconsistent session is not evidence
    assert live_load.on_script([{k: v for k, v in bad.items() if k != "rx_kg"}], 8, "machine") == []
    pyramid = row("2026-01-08", (80, 12, 8), (110, 12, 8))  # 1.375x: an ordinary pyramid
    assert not osc.inconsistent(pyramid["sets"], "kg") and osc.INCONSISTENT_LOAD_RATIO == 1.5


def _session(date: str, *sets: tuple[float, int, float | None], rx_lb: float | None = None) -> dict:
    out = {"date": date, "sets": [{"weight_kg": kg(lb), "reps": r, "rpe": rpe} for lb, r, rpe in sets]}
    out["top_weight_kg"] = max(s["weight_kg"] for s in out["sets"])
    return out | ({"prescribed_kg": kg(rx_lb)} if rx_lb is not None else {})


def test_an_above_prescription_grind_never_raises_the_engine_floor():
    """recent_load (R2's base, the floor's last step) and the band best never read a set above the prescription."""
    idx = {"TID": [_session("2026-01-08", (265, 4, 9.5), (240, 5, 8), rx_lb=245), _session("2026-01-01", (240, 5, 8), rx_lb=245)]}
    exps = recent_load.exposures("TID", idx, as_of="2026-01-10", slot={"min_reps": 4, "max_reps": 6})
    assert round(exps[0]["top_kg"] / LB) == 240, exps
    assert round(recent_load.latest_performed("TID", idx, "2026-01-10")["top_kg"] / LB) == 240
    from training.routine_generator import band_matched_best

    best = band_matched_best("TID", idx, {"2026-01-08": 250.0, "2026-01-01": 250.0}, 250.0, as_of="2026-01-10")
    assert round(best["best_kg"] / LB) == 240, best


def test_achieved_hold_never_holds_from_a_grind_and_a_clean_raise_only_one_step():
    from training import load_ramp

    slot = {"min_reps": 4, "target_reps": 5, "rpe_ceiling": 9}
    grind = {"TID": [_session("2026-01-08", (265, 5, 9.5), (240, 5, 8), rx_lb=245)]}
    a = load_ramp.achieved_hold("TID", grind, {"2026-01-08": 250.0}, 250.0, slot=slot, as_of="2026-01-10", since="2026-01-01")
    assert a is not None and round(a["weight_kg"] / LB) == 240, a  # the grind is never held from
    clean = {"TID": [_session("2026-01-08", (265, 5, 8), (240, 5, 8), rx_lb=245)]}
    a = load_ramp.achieved_hold("TID", clean, {"2026-01-08": 250.0}, 250.0, slot=slot, as_of="2026-01-10", since="2026-01-01")
    assert a is not None and round(a["weight_kg"] / LB) == 250, a  # the clean raise: one step over the prescription, never 265


# ── sc-5: one model — the audit's heavy slot never reads the volume day ─────────────────────────────────────────────────────
def test_the_volume_day_is_not_the_heavy_slots_exposure():
    heavy = [(225, 6, 8), (225, 6, 8)]
    sessions = [
        _session("2026-01-12", (185, 10, 8), (185, 10, 8)),  # volume day, newest
        _session("2026-01-08", *heavy),
        _session("2026-01-05", (185, 10, 8)),
        _session("2026-01-01", *heavy),
    ]
    limits = lp.effort_limits()
    exps = lp._same_type(sessions, None, 4, lp.CLASS_COMPOUND, limits, 6)
    assert [s["date"] for s, _t in exps] == ["2026-01-08", "2026-01-01"]
    audit = lp.next_prescription(sessions, current_kg=kg(225), rep_range=(4, 6), cls=lp.CLASS_COMPOUND)
    assert audit["basis"] == lp.BASIS_STEP and "185" not in audit["reason"], audit
    live = decide(
        [row(s["date"], *[(225, 6, 8)] * 2, role="lower_heavy") for s in sessions if s["date"] in ("2026-01-08", "2026-01-01")], 4, 6
    )
    assert live["mode"] == "up" and abs(live["kg"] - lp.round_to_implement(audit, "barbell")["next_load_kg"]) < 0.3


def test_under_live_the_ir_carries_one_reason():
    audit = {"basis": "hold", "reason": "hold 110 lb: the top sets on 01-05 were at 95 lb", "next_load_kg": kg(110), "trigger": "x"}
    d = {"kg": kg(110), "mode": "hold", "why": "reps first", "clause": "Same load: all sets to 6 reps, then up."}
    out = live_load.one_model(audit, d)
    assert out["reason"] == "hold: reps first" and "trigger" not in out and out["live_guard"]


# ── the cosmetic effort-fit clause ───────────────────────────────────────────────────────────────────────────────────────────
def test_no_lighter_clause_at_an_unchanged_load():
    """A logged 49.9 kg top set is 110 lb; the fit's own 110 lb (49.895 kg) is not 'Lighter'."""
    rows = [{"date": "2026-01-08", "role": "upper_heavy", "sets": [{"kg": 49.9, "reps": 5, "rpe": 8.5}] * 3}]
    d = live_load.decide(rows, 4, 6, "dumbbell", target_rpe=8.0)
    assert not (d["mode"] == "down" and lb_of(d) == 110), d


# ── the prescription join ────────────────────────────────────────────────────────────────────────────────────────────────────
def test_prescription_join_is_time_aware():
    movements = {"lift": {"hevy_template_id_hint": "tid1"}}
    items = [
        {"hevy_routine_id": "H", "target_date": "2026-01-01", "exercises": [{"movement_key": "lift", "sets": [{"weight_kg": 50}]}]},
        {"hevy_routine_id": "H", "target_date": "2026-01-08", "exercises": [{"movement_key": "lift", "sets": [{"weight_kg": 55}]}]},
        {"hevy_routine_id": "A", "target_date": "2026-01-08", "status": "archived", "exercises": [{"movement_key": "lift", "sets": []}]},
    ]
    items.append(
        {
            "hevy_routine_id": "T",
            "target_date": "2026-01-02",
            "exercises": [{"movement_key": "tmpl:abc1", "sets": [{"weight_kg": 40, "type": "warmup"}, {"weight_kg": 60}]}],
        }
    )
    pmap = off_script.prescription_map(items, movements)
    assert off_script.prescribed_kg(pmap, "T", "2026-01-02", "ABC1") == 60  # a template-keyed block, warm-ups not read
    assert off_script.prescribed_kg(pmap, "H", "2026-01-05", "TID1") == 50
    assert off_script.prescribed_kg(pmap, "H", "2026-01-09", "TID1") == 55
    assert abs(off_script.prescribed_step_kg(pmap, "H", "2026-01-09", "TID1") - 5 * LB) < 1e-9  # no equipment: the charter's step
    assert off_script.prescribed_kg(pmap, "A", "2026-01-09", "TID1") is None
    idx = {"TID1": [{"date": "2026-01-09", "hevy_routine_id": "H", "sets": []}]}
    assert off_script.stamp(idx, pmap) == 1 and idx["TID1"][0]["prescribed_kg"] == 55
    hist = live_load.history(
        [{"date": "2026-01-09", "hevy_routine_id": "H", "exercises": [{"template_id": "tid1", "sets": [{"weight_kg": 60, "reps": 8}]}]}],
        {"TID1"},
        prescribed=pmap,
    )
    assert hist["TID1"][0]["rx_kg"] == 55
