"""tests/test_one_layoff_ladder_6502.py — ONE layoff ladder everywhere (#6502, owner ruling 2026-12-02 on #6461).

The ruling, verbatim in substance: under 10 days normal ("a week off is just a week off"); 10–20 days the same load at
RPE <= 8 and no new patterns; 21–89 days the re-entry session, about 10% lighter; 90+ days the long-layoff ramp (OD1). The
7-day re-entry trigger (`training_week.re_entry_days_threshold`) retires.

Before #6502 the engine carried four disagreeing lines: 7 (the generator's re-entry variant and the load floor's layoff
discount), 10/21 (`live_settings`), 28/90 (`layoff_tiers`, with 90 itself still a re-entry) and a fallback 7 in two
generators. The charter's `layoff_ladder` block is now the one place the numbers live; `training.layoff_tiers` is its one
reader, and `live_settings` reads the same block by path. Every test here names the behaviour at a gap length, then the
boundaries 10 / 21 / 90 either side, then proves each consumer MOVES when only the charter block moves (no second literal).

No personal data: every history below is synthetic (a 200-lb lifter, a 100-kg top set).
"""

from __future__ import annotations

import ast
import json
import pathlib

import pytest
from training import layoff_tiers as lt, live_load, live_settings, training_charter

REPO = pathlib.Path(__file__).resolve().parents[1]
TID = "SYN00001"
BODYWEIGHT_LB = 200.0
TOP_KG = 100.0
LADDER = {"hold_from_days": 10, "reentry_from_days": 21, "long_ramp_from_days": 90, "hold_rpe_max": 8, "reentry_lighter_pct": 10}


def _day(base: str, plus: int) -> str:
    from common.pacific_time import shift_day_key

    return shift_day_key(base, plus)


def _history(last_day: str) -> dict[str, list]:
    """One synthetic session of TID on `last_day`: 3 x 5 at 100 kg."""
    return {TID: [{"date": last_day, "sets": [{"weight_kg": TOP_KG, "reps": 5}] * 3, "top_weight_kg": TOP_KG}]}


def _weights(*days: str) -> dict[str, float]:
    return {d: BODYWEIGHT_LB for d in days}


def _shifted_charter(monkeypatch: pytest.MonkeyPatch, ladder: dict[str, int]) -> None:
    """Move ONLY the charter's `layoff_ladder` block; every other charter value reads as it is."""
    real = training_charter.charter_value

    def fake(dotted: str, default: object = None) -> object:
        if dotted == "layoff_ladder":
            return dict(ladder)
        if dotted.startswith("layoff_ladder."):
            return ladder.get(dotted.split(".", 1)[1], default)
        return real(dotted, default)

    monkeypatch.setattr(training_charter, "charter_value", fake)


# ── 1. the charter carries the one ladder, versioned, citing the ruling ─────────────────────────────────────────────────
def test_the_charter_carries_the_ruled_ladder_with_a_versioned_change_log_line():
    c = json.loads((REPO / "config" / "training_charter.json").read_text())
    block = c["layoff_ladder"]
    assert {k: block[k] for k in LADDER} == LADDER
    # the ladder's own line (1.57.0), wherever a later ruling has appended after it (#6462 added 1.58.0)
    line = [e for e in c["change_log"] if "#6502" in e["by"]]
    assert [e["version"] for e in line] == ["1.57.0"] and "2026-12-02" in line[0]["by"] and "layoff_ladder" in line[0]["what"]
    assert c["change_log"][-1]["version"] == c["version"]
    assert training_charter.charter_value("layoff_ladder.reentry_from_days") == 21


# ── 2. the rungs at the gaps the ruling names, and the boundaries either side ───────────────────────────────────────────
@pytest.mark.parametrize(
    "gap, rung",
    [
        (None, lt.RUNG_NORMAL),
        (7, lt.RUNG_NORMAL),
        (9, lt.RUNG_NORMAL),
        (10, lt.RUNG_HOLD),
        (12, lt.RUNG_HOLD),
        (20, lt.RUNG_HOLD),
        (21, lt.RUNG_REENTRY),
        (25, lt.RUNG_REENTRY),
        (89, lt.RUNG_REENTRY),
        (90, lt.RUNG_RAMP),
        (100, lt.RUNG_RAMP),
    ],
)
def test_each_gap_lands_on_its_ruled_rung(gap, rung):
    assert lt.rung(gap) == rung


def test_the_od1_load_tier_follows_the_ladder_at_21_and_90():
    """OD1's load tiers keep their internals (the RPE-adjusted hold, 90 % of the band best, the 60–65 % ramp with exposure
    caps 1–3) but sit on the ruled boundaries: a 21-day gap re-enters (was a hold to 28), a 90-day gap ramps (was re-entry)."""
    assert [lt.od1_tier(g) for g in (None, 9, 12, 20)] == [lt.TIER_HOLD] * 4
    assert [lt.od1_tier(g) for g in (21, 25, 89)] == [lt.TIER_REENTRY] * 3
    assert [lt.od1_tier(g) for g in (90, 100)] == [lt.TIER_RAMP] * 2


def test_the_re_entry_load_is_about_ten_percent_lighter():
    kg, pct = lt.reentry_load_kg(TOP_KG)
    assert pct <= 90.0 and pct >= 85.0 and kg <= TOP_KG * 0.90


# ── 3. the live progression model: 12 days holds at RPE 8, 25 days is about 10 % lighter ────────────────────────────────
def test_the_live_settings_rows_read_the_charter_ladder_and_hold_no_number_of_their_own():
    for name, path in (
        ("layoff_days", "layoff_ladder.hold_from_days"),
        ("long_layoff_days", "layoff_ladder.reentry_from_days"),
        ("long_layoff_pct", "layoff_ladder.reentry_lighter_pct"),
        ("first_back_rpe", "layoff_ladder.hold_rpe_max"),
    ):
        row = live_settings.HEURISTICS[name]
        assert row.get("charter") == path and "value" not in row, name
    assert live_settings.value("layoff_days") == 10 and live_settings.value("long_layoff_days") == 21
    assert live_settings.value("long_layoff_pct") == 10 and live_settings.value("first_back_rpe") == 8


def test_a_twelve_day_gap_holds_the_last_load_and_a_twenty_five_day_gap_is_about_ten_percent_lighter():
    rows = [{"date": "2026-10-01", "role": "upper_heavy", "sets": [{"kg": TOP_KG, "reps": 5, "rpe": 8.0}]}]
    short = live_load.decide(rows, 4, 6, "barbell", hold="first session back", layoff_days=12)
    assert short["mode"] == "hold" and short["kg"] == TOP_KG
    edge = live_load.decide(rows, 4, 6, "barbell", hold="first session back", layoff_days=20)
    assert edge["mode"] == "hold" and edge["kg"] == TOP_KG
    back = live_load.decide(rows, 4, 6, "barbell", hold="first session back", layoff_days=21)
    assert back["mode"] == "down" and back["kg"] <= TOP_KG * 0.90
    long = live_load.decide(rows, 4, 6, "barbell", hold="first session back", layoff_days=25)
    assert long["mode"] == "down" and TOP_KG * 0.85 <= long["kg"] <= TOP_KG * 0.90 and "25 days off" in long["clause"]


def _workouts(*days: str) -> list[dict]:
    return [{"date": d, "exercises": [{"template_id": TID, "sets": [{"weight_kg": TOP_KG, "reps": 5}]}]} for d in days]


def test_the_live_layoff_starts_at_ten_days():
    target = "2026-11-20"
    assert live_load.layoff(_workouts(_day(target, -9)), target) is None
    assert live_load.layoff(_workouts(_day(target, -7)), target) is None
    assert live_load.layoff(_workouts(_day(target, -10)), target)["gap_days"] == 10


def test_no_new_patterns_only_on_the_hold_rung_and_only_for_the_session_that_ends_the_gap():
    target = "2026-11-20"
    assert live_load.no_new_patterns(_workouts(_day(target, -9)), target) is None
    held = live_load.no_new_patterns(_workouts(_day(target, -12)), target)
    assert held is not None and held["gap_days"] == 12 and "12 days off" in held["why"]
    assert live_load.no_new_patterns(_workouts(_day(target, -20)), target) is not None
    assert live_load.no_new_patterns(_workouts(_day(target, -21)), target) is None  # re-entry: the ruling names no pattern rule
    # a 12-day gap he has already come back from (a session since) is not this session's gap
    assert live_load.no_new_patterns(_workouts(_day(target, -15), _day(target, -2)), target) is None


# ── 4. the load floor's layoff discount ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("gap, discounted", [(7, False), (9, False), (10, True), (12, True), (21, True), (25, True), (100, True)])
def test_the_floor_discount_reads_the_ladder_a_week_off_is_just_a_week_off(gap, discounted):
    """The floor's discount is a PERMISSION (a floor below the band best), never a prescription: under 10 days the band best
    IS the floor (subtract-only, owner ruling 2026-09-19); from the hold rung on, the held last load is legal."""
    from training.routine_generator import prescription_floor

    target = "2026-11-20"
    last = _day(target, -gap)
    floor = prescription_floor(TID, _history(last), _weights(last, target), BODYWEIGHT_LB, days_since_last_workout=gap, as_of=target)
    assert (floor["discount_pct"] > 0) is discounted
    assert (floor["floor_kg"] < TOP_KG) is discounted
    if discounted:
        assert f"{gap}d since the last logged session" in floor["layoff_reason"]


# ── 5. the re-entry variant: 21+ days, never at 7 or 9 or 12 ────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "gap, offered", [(None, False), (7, False), (9, False), (12, False), (20, False), (21, True), (25, True), (100, True)]
)
def test_the_re_entry_variant_is_offered_from_the_re_entry_rung(gap, offered):
    assert lt.offers_re_entry(gap) is offered


@pytest.mark.parametrize("gap, offered", [(9, False), (12, False), (21, True), (25, True)])
def test_the_muscle_budget_generator_emits_the_re_entry_variant_from_twenty_one_days(gap, offered, monkeypatch):
    import os

    from training import routine_generator as rg

    monkeypatch.setattr(rg, "CONFIG_DIR", os.path.join(str(REPO), "config"))
    inputs = rg.GeneratorInputs(
        target_date="2026-06-01",
        recovery_tier="green",
        acwr_flag="safe",
        volume_7d={},
        z2_minutes_7d=120,
        days_since_last_workout=gap,
        add_load_enabled=False,
    )
    assert ("re_entry" in {r.variant for r in rg.generate_routines(inputs)}) is offered


# ── 6. the long-layoff line (lift note L14, the critic's capped clause, the reader's window) ───────────────────────────
@pytest.mark.parametrize("gap, long", [(21, False), (89, False), (90, True), (100, True)])
def test_the_long_layoff_line_is_ninety_days(gap, long):
    from training import lift_note, session_block

    target = "2026-11-20"
    assert lift_note.is_layoff_return(None, {"date": _day(target, -gap)}, target) is long
    assert session_block.layoff_capped(gap, None) is long
    assert lt.is_long_layoff(gap) is long


def test_the_od1_exposure_caps_start_at_ninety_days():
    target = "2026-11-20"
    assert lt.exposure_caps(TID, _history(_day(target, -89)), target) is None
    caps = lt.exposure_caps(TID, _history(_day(target, -90)), target)
    assert caps is not None and caps["exposure"] == 1 and caps["gap_days"] == 90


def test_the_readiness_reader_reads_back_to_the_long_ramp_line():
    from training import generator_inputs

    assert generator_inputs.gap_window_days() == 90
    assert lt.rung(generator_inputs.gap_window_days()) == lt.RUNG_RAMP  # a 'no workout in the window' lower bound ramps


# ── 7. the retired 7-day key ────────────────────────────────────────────────────────────────────────────────────────────
def test_the_seven_day_re_entry_key_is_gone_from_config_and_the_generated_grid():
    from training import program_structure

    assert "re_entry_days_threshold" not in json.loads((REPO / "config" / "training_week.json").read_text())
    assert "re_entry_days_threshold" not in program_structure.week_grid()


# ── 8. every consumer reads the ONE source: move only the charter block and each one moves ──────────────────────────────
def test_every_consumer_moves_when_only_the_charter_ladder_moves(monkeypatch):
    """Mutation control for "no second literal": shift the charter block to 5 / 15 / 60 and every consumer follows — a
    consumer holding its own copy of 10, 21 or 90 stays put and fails here."""
    from training import generator_inputs, lift_note, session_block
    from training.routine_generator import prescription_floor

    _shifted_charter(monkeypatch, {**LADDER, "hold_from_days": 5, "reentry_from_days": 15, "long_ramp_from_days": 60})
    target = "2026-11-20"
    assert [lt.rung(g) for g in (4, 5, 14, 15, 59, 60)] == [lt.RUNG_NORMAL, lt.RUNG_HOLD, lt.RUNG_HOLD] + [lt.RUNG_REENTRY] * 2 + [
        lt.RUNG_RAMP
    ]
    assert lt.od1_tier(15) == lt.TIER_REENTRY and lt.od1_tier(60) == lt.TIER_RAMP
    assert live_settings.value("layoff_days") == 5 and live_settings.value("long_layoff_days") == 15
    assert live_load.layoff(_workouts(_day(target, -5)), target) is not None
    assert lt.offers_re_entry(15) and not lt.offers_re_entry(14)
    assert lift_note.is_layoff_return(None, {"date": _day(target, -60)}, target)
    assert session_block.layoff_capped(60, None) and not session_block.layoff_capped(59, None)
    assert generator_inputs.gap_window_days() == 60
    last = _day(target, -5)
    floor = prescription_floor(TID, _history(last), _weights(last, target), BODYWEIGHT_LB, days_since_last_workout=5, as_of=target)
    assert floor["discount_pct"] > 0


def test_an_unreadable_ladder_raises_rather_than_inventing_a_line(monkeypatch):
    _shifted_charter(monkeypatch, {})
    with pytest.raises(KeyError):
        lt.rung(12)


# The modules that apply a layoff line. Each must hold NO integer literal in a comparison against a gap / days-since /
# layoff name, and none may name the retired constants or key.
CONSUMERS = (
    "lambdas/training/layoff_tiers.py",
    "lambdas/training/live_load.py",
    "lambdas/training/live_settings.py",
    "lambdas/training/pain_return.py",  # #6469: the per-lift return ramp reads the same ladder
    "lambdas/training/load_ramp.py",
    "lambdas/training/recent_load.py",
    "lambdas/training/routine_generator.py",
    "lambdas/training/full_body_session.py",
    "lambdas/training/re_entry_session.py",
    "lambdas/training/lift_note.py",
    "lambdas/training/session_block.py",
    "lambdas/training/generator_inputs.py",
    "lambdas/training/program_structure.py",
    "mcp/hevy_prescription_gate.py",
    "mcp/tools_hevy_routine.py",
)
RETIRED = ("re_entry_days_threshold", "LAYOFF_DAYS_DEFAULT", "HOLD_MAX_GAP_DAYS", "REENTRY_MAX_GAP_DAYS", "REENTRY_PCT_OF_BAND_BEST")
_GAP_WORDS = ("gap", "days_since", "layoff", "dslw")


def _literal_gap_compares(src: str) -> list[str]:
    hits = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            text = " ".join(ast.unparse(s) for s in sides if not isinstance(s, ast.Constant)).lower()
            ints = [s.value for s in sides if isinstance(s, ast.Constant) and type(s.value) is int and s.value > 1]
            if ints and any(w in text for w in _GAP_WORDS):
                hits.append(f"line {node.lineno}: {ast.unparse(node)}")
        elif isinstance(node, ast.Call) and ast.unparse(node.func).endswith(".get") and len(node.args) == 2:
            key, dflt = node.args
            if isinstance(key, ast.Constant) and isinstance(dflt, ast.Constant) and type(dflt.value) is int:
                if any(w in str(key.value) for w in ("re_entry", "layoff")):
                    hits.append(f"line {node.lineno}: {ast.unparse(node)}")
    return hits


def test_no_consumer_holds_a_second_literal_of_a_layoff_line():
    offenders = []
    for rel in CONSUMERS:
        src = (REPO / rel).read_text()
        offenders += [f"{rel} {h}" for h in _literal_gap_compares(src)]
        offenders += [f"{rel}: names retired {name}" for name in RETIRED if name in src]
    if "re_entry_days_threshold" in (REPO / "config" / "training_week.json").read_text():
        offenders.append("config/training_week.json: names retired re_entry_days_threshold")
    rule = training_charter.charter_value("effort_ceilings.layoff_return_rule") or ""  # the live rule text, not the change log
    offenders += [f"charter effort_ceilings.layoff_return_rule: names retired {n}" for n in RETIRED if n in rule]
    assert not offenders, "\n".join(offenders)


def test_the_literal_detector_sees_the_specimens_it_exists_for():
    """Positive controls: the two retired gate shapes and the old long-layoff compare are hits; the ladder's own read is not."""
    specimens = (
        "if (inputs.days_since_last_workout or 0) >= week_cfg.get('re_entry_days_threshold', 7):\n    pass\n",
        "x = gap is not None and gap > 90\n",
        "y = int(days_since_last_workout) >= 7\n",
    )
    for s in specimens:
        assert _literal_gap_compares(s), s
    assert not _literal_gap_compares("z = gap is not None and gap >= lt.long_ramp_from_days()\n")
