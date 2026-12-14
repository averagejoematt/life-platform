"""tests/test_re_entry_role_6378.py — the re-entry sibling is the day's ROLE at one working set a movement (#6378).

Live finding (Hevy end-to-end review, 2026-11-29): after a layoff the re-entry routine was identical for upper_heavy,
shoulders_arms and upper_volume — machine chest press, pulldown, reverse pec deck, curl, pushdown, one set each —
because `full_body_session` called the muscle-budget `routine_generator._make_re_entry`, which picks by archetype
targets. A shoulders-and-arms re-entry had no overhead press and no lateral raise. The program path now builds the
re-entry from the role's own served prescription (its anchors and its accessories as rotated, after the deload trim),
one working set each, minus anything on the charter's `equipment.not_available` list (`training.re_entry_session`).

Mutation controls, run on the lane: (M1) point the program caller back at `_make_re_entry` -> the role tests red;
(M2) drop the not_available filter -> the equipment test reds; (M3) keep each exposure's full set list -> the
one-set test reds.
"""

from __future__ import annotations

import os
import pathlib
import sys
from unittest.mock import patch

import pytest

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

_REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "lambdas"))
sys.path.insert(0, str(_REPO / "tests"))

from test_program_session_4064_4147 import _done  # noqa: E402
from training import routine_generator, training_charter as tc  # noqa: E402


@pytest.fixture(autouse=True)
def _public_charter_only(monkeypatch):
    monkeypatch.delenv(tc.PRIVATE_ENV_VAR, raising=False)
    monkeypatch.setattr(tc, "_from_s3", lambda key: None)
    tc.reset_cache()
    yield
    tc.reset_cache()


def _rows(n_after: int) -> list[dict]:
    """The 4064 harness's post-cut-over record (25 v0.4 sessions, then `n_after` more): the five-role order from shoulders+arms."""
    from common.pacific_time import shift_day_key

    out = _done(25)
    for i in range(n_after):
        out.append({**_done(1)[0], "date": shift_day_key("2026-10-19", i), "source_workout_id": f"post{i}"})
    return out


def _by_role(**kw) -> dict:
    """{role: [ideal, floor, re_entry]} over one pass of the five-session sequence, 25 days since the last workout (the
    layoff ladder's re-entry rung, owner ruling 2026-12-02 / #6502 — ten days was the retired 7-day trigger's specimen)."""
    out = {}
    for n in range(5):
        with (
            patch.object(routine_generator, "_load_note_indexes", return_value=({}, {}, {}, {})),
            patch("training.full_body_session._carry_stride", return_value=None),  # offline: no stride read
            # #6502: this record's own last session sits 8-12 days before the target (the ladder's hold rung, whose no-new rule
            # would strip the synthetic accessories) while the caller passes 25 days; the re-entry variant is this file's
            # subject, the hold rung's no-new rule is tests/test_one_layoff_ladder_6502.py's
            patch("training.live_load.no_new_patterns", return_value=None),
        ):
            rs = routine_generator.generate_routines(
                routine_generator.GeneratorInputs(
                    target_date="2026-10-30",
                    days_since_last_workout=kw.get("days", 25),
                    block_workouts=_rows(n),
                    deload_records=kw.get("deload_records", []),
                    disruption_records=[],
                    fitness_batteries=[],
                    rotation_rows=[],
                )
            )
        out[rs[0].inputs_snapshot["calendar"]["session_role"]] = rs
    return out


def _re_entry(rs):
    return next(r for r in rs if r.variant == "re_entry")


def _keys(r) -> list[str]:
    return [b.movement_key for b in r.exercises]


def test_the_shoulders_arms_re_entry_has_its_overhead_press_and_its_lateral_raise():
    rs = _by_role()["shoulders_arms"]
    ideal, re = rs[0], _re_entry(rs)
    rx = ideal.inputs_snapshot["session_prescription"]
    press = next(e["movement_key"] for e in rx["exposures"] if e.get("pattern") == "overhead_press")
    lateral = next(e["movement_key"] for e in rx["exposures"] if e.get("slot") == "db_lateral_raise")
    assert press in _keys(re) and lateral in _keys(re), _keys(re)
    # the role's own movements, in the role's order — the served session at re-entry volume, nothing invented
    assert _keys(re) == [e["movement_key"] for e in rx["exposures"] if e.get("movement_key")]
    assert re.inputs_snapshot["session_role"] == "shoulders_arms" and re.sibling_routine_id == ideal.routine_id


def test_the_three_upper_roles_get_three_different_re_entries():
    roles = _by_role()
    keys = {r: tuple(_keys(_re_entry(roles[r]))) for r in ("upper_heavy", "shoulders_arms", "upper_volume")}
    assert len(set(keys.values())) == 3, keys


def test_re_entry_is_one_working_set_per_movement_and_unpaired():
    """Negative control on volume: one working set each (no warm-up climb, no back-offs), no superset left at rest 0."""
    for role, rs in _by_role().items():
        re = _re_entry(rs)
        assert re.exercises, role
        for b in re.exercises:
            assert len(b.sets) == 1 and b.sets[0].type == "normal", (role, b.movement_key, b.sets)
            assert b.superset_id is None and b.rest_seconds, (role, b.movement_key)


def test_an_item_on_the_charters_not_available_list_is_left_out_of_re_entry():
    real = tc.charter_value

    def missing_lateral(path, default=None):
        if path == "equipment.not_available":
            return list(real(path, default) or []) + ["Lateral Raise"]
        return real(path, default)

    from training import re_entry_session, variant_rotation

    movements = routine_generator._load_json("movement_catalog.json")["movements"]
    listed = ["Lateral Raise"]
    with patch.object(tc, "charter_value", missing_lateral), patch("training.variant_rotation.charter_value", missing_lateral, create=True):
        rs = _by_role()["shoulders_arms"]
        # the re-entry's own filter (M2), pure: a listed exposure in the served prescription is left out and said
        rx = {"exposures": [{"movement_key": "db_lateral_raise", "kind": "accessory", "sets": [{"reps": [10, 15]}]}]}
        re_rx, re_lines = re_entry_session.re_entry_prescription(rx, movements)
    hit = [k for r in (rs[0], _re_entry(rs)) for k in _keys(r) if variant_rotation._unavailable(k, movements.get(k) or {}, listed)]
    assert not hit, hit
    # #6379: the served session never prescribes a listed item either — the session fit swaps it and says so (the one answer,
    # `equipment_access`), so the re-entry built from that served session inherits the stand-in, not the listed lift
    slot = next(e for e in rs[0].inputs_snapshot["session_prescription"]["exposures"] if e.get("slot") == "db_lateral_raise")
    assert (slot.get("live_swap") or {}).get("code") == "equipment", slot
    assert any(ln.startswith("swapped: Lateral Raise") for ln in rs[0].rationale), rs[0].rationale
    assert re_rx["exposures"] == [] and any("not_available" in ln for ln in re_lines), re_lines


def test_a_deload_re_entry_holds_one_set_and_says_deload():
    """The owner's recorded deload word (#5070, the 4161 fixture's shape) covering the target day: the role's deload
    session is the source, the re-entry still one set a movement, and the record and the rationale say deload."""
    word = {"sk": "DELOAD#2026-10-28", "start_date": "2026-10-28", "days": 7, "sets_pct": -40, "loads": "held", "words": "deload"}
    roles = _by_role(deload_records=[word])
    deloaded = {role: rs for role, rs in roles.items() if rs[0].inputs_snapshot["calendar"].get("deload")}
    assert deloaded, {r: rs[0].inputs_snapshot["calendar"] for r, rs in roles.items()}
    for role, rs in deloaded.items():
        re = _re_entry(rs)
        assert re.inputs_snapshot["deload"] is True and all(len(b.sets) == 1 for b in re.exercises), role
        assert any(ln.startswith("deload: ") for ln in re.rationale), re.rationale


def test_the_program_re_entry_is_offered_from_the_ladders_re_entry_rung_only():
    """#6502 (owner ruling 2026-12-02, the ONE layoff ladder): the program path's re-entry sibling is offered from 21 days, not
    at 10 or 20 (the hold rung: the same load at RPE <= 8) — the retired 7-day trigger offered it at both."""
    for days, offered in ((10, False), (20, False), (21, True)):
        variants = {r.variant for rs in _by_role(days=days).values() for r in rs}
        assert ("re_entry" in variants) is offered, (days, variants)
