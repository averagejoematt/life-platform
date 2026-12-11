"""tests/test_equipment_one_source_6379.py — every prescriber asks ONE equipment-availability answer (#6379).

THE DEFECT. Three layers say the gym cannot serve a movement: the owner's charter list `equipment.not_available`, the exercise
library's home_gym inventory, and the private overlay's `availability_learned` (a "my gym doesn't have X" note). Each
prescriber read its own subset (`training/equipment_access.py` has the table), so a movement one layer refused was still
prescribed by every path that skipped that layer — the shape of the 11-09/11-16/11-23 pec deck. Each test below takes ONE
layer and ONE prescriber that skipped it on origin/main (d4e0a774e) and asserts the movement is not prescribed:

  * the session fit (`live_session._blocked` — the engine's every exposure, the chat draft's equipment check, the week plan)
    and the chat draft end to end: the charter list;
  * the week's volume fill (`live_volume._fill_keys`): the charter list;
  * the rotation pools (`variant_rotation.library_unavailable`): the learned overlay;
  * the cardio machine (`live_balance._unavailable`): the charter list and the learned overlay;
  * the Minimum Viable Session sibling (`full_body_session._floor_prescription`): every layer (it read none);
  * the disruption short session at the club (`disruption.session`, `gym_minimum`): every layer (it read none);
  * the selection critic's served-lift check (`selection_critic._served_blocker`): the charter list.

Plus the substitution half: a chat-draft equipment swap records the lift it stands in for (`live_swap`, the shape the engine's
session fit has always recorded), so the pain rule's assess line and the stored `safety_pass` record see it.

Failing first: against origin/main's prescribers (d4e0a774e) 10 of these 12 red (the precondition and the one-answer unit test
pass). Mutation controls, run on the lane, each reds exactly its tests: (M1) `_blocked` judging the library alone -> the session
fit and chat tests; (M2) the rotation pools handed no overlay -> the pool test; (M3) the floor judging nothing -> the floor test;
(M4) the chat proxy dropping `swapped` -> both substitution tests; (M5) the club session judging nothing -> the disruption test.

Fixtures: the repo's own catalog and library (the committed config, not the S3 twin); the charter list and the overlay are
synthetic, shaped like the charter's `equipment.not_available` list and the overlay writer's `availability_learned` rows.
No AWS, no network, no clock.
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import sys
from typing import Any

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (REPO / "lambdas", REPO, REPO / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from training import (  # noqa: E402
    disruption,
    equipment_access as ea,
    exercise_library as xl,
    full_body_session,
    live_balance,
    live_session,
    live_volume,
    selection_critic,
    selection_engine as se,
    variant_rotation as vr,
)

LIB: dict[str, Any] = json.loads((REPO / "config" / "exercise_library.json").read_text())
CATALOG: dict[str, Any] = json.loads((REPO / "config" / "movement_catalog.json").read_text())["movements"]
CABLE_FLY = "cable_chest_fly"  # Cable Fly Crossovers — the library holds its cable_stack available (the chest fly slot's template)


def _learned(eid: str) -> dict[str, Any]:
    """The overlay writer's shape (`deploy/write_exercise_library_overlay.py::note_signals`) for one "gym doesn't have X" note."""
    row = {"state": "unavailable", "last_signal": "2026-11-16", "source": "owner note 2026-11-16", "owner_confirmable": True}
    return {"availability_learned": {eid: {xl.LOCATION_ID: row | {"signals": {"unavailable": 1}}}}}


@pytest.fixture(autouse=True)
def _committed_config(monkeypatch):
    """The committed library, never the S3 twin; no overlay and an empty charter list unless a test sets one."""
    monkeypatch.setattr(se, "load_library_failsoft", lambda: copy.deepcopy(LIB))
    monkeypatch.setattr(se, "load_overlay_failsoft", lambda: None)
    monkeypatch.setattr(vr, "not_available", lambda: [])


def _charter(monkeypatch, *items: str) -> None:
    monkeypatch.setattr(vr, "not_available", lambda: list(items))


def _ctx(overlay: Any = None) -> dict[str, Any]:
    return {"lib": LIB, "catalog": CATALOG, "idx": se.key_index(LIB, CATALOG), "overlay": overlay, "discomfort": set()}


# ── the precondition: each fixture movement is servable until a layer refuses it ─────────────────────────────────────
def test_every_fixture_movement_is_servable_with_no_layer_set():
    for key in (CABLE_FLY, "barbell_bench_press", "machine_chest_press", "lat_pulldown"):
        assert ea.why(key, CATALOG, LIB, None, not_available=[]) is None, key
    assert live_balance._unavailable("treadmill", LIB) is False


def test_the_one_answer_names_each_layer():
    assert ea.why(CABLE_FLY, CATALOG, LIB, None, not_available=["cable fly crossovers"])[0] == ea.CHARTER
    assert ea.why(CABLE_FLY, CATALOG, LIB, _learned("cable_stack"))[0] == ea.LIBRARY
    assert ea.why("butterfly_pec_deck", CATALOG, LIB, None, not_available=[])[0] == ea.LIBRARY  # pec_deck is `unknown`
    assert ea.why("not_a_catalog_key", CATALOG, LIB, None, not_available=[]) is None  # the library never judges what it lacks


# ── (a) every prescriber reads the layer it used to skip ─────────────────────────────────────────────────────────────
def test_the_session_fit_reads_the_charter_list(monkeypatch):
    _charter(monkeypatch, "cable fly crossovers")
    assert live_session._blocked(CABLE_FLY, _ctx(), False)[0] == "equipment"
    assert live_session._blocked("lat_pulldown", _ctx(), True) is None  # control: an unlisted lift is untouched


def test_a_chat_drafted_lift_on_the_charter_list_is_swapped_or_dropped(monkeypatch):
    from test_draft_custom_safety_pass_6460 import _draft, _lift

    _charter(monkeypatch, "cable fly crossovers")
    ir, out = _draft([_lift("incline_db_press", 60), _lift(CABLE_FLY, 30, 3, 10, 15), _lift("lat_pulldown", 120)])
    keys = [str(b.movement_key) for b in ir.exercises]
    assert CABLE_FLY not in keys, keys
    assert keys[0] == "incline_db_press" and keys[-1] == "lat_pulldown", keys
    assert any("#6379" in ln and "Cable Fly Crossovers" in ln for ln in ir.rationale), ir.rationale


def test_the_weekly_volume_fill_reads_the_charter_list(monkeypatch):
    assert CABLE_FLY in live_volume._fill_keys("chest", CATALOG, LIB, set())  # precondition: it is the first chest fill
    _charter(monkeypatch, "cable fly crossovers")
    fills = live_volume._fill_keys("chest", CATALOG, LIB, set())
    assert CABLE_FLY not in fills and fills, fills


def test_the_rotation_pools_read_the_learned_overlay(monkeypatch):
    assert CABLE_FLY not in vr.library_unavailable(CATALOG)  # precondition
    monkeypatch.setattr(se, "load_overlay_failsoft", lambda: _learned("cable_stack"))
    assert "learned unavailable" in vr.library_unavailable(CATALOG).get(CABLE_FLY, ""), vr.library_unavailable(CATALOG)


def test_the_cardio_machine_reads_the_charter_list_and_the_learned_overlay(monkeypatch):
    assert live_balance._unavailable("treadmill", LIB, _learned("treadmill")) is True
    _charter(monkeypatch, "treadmill")
    assert live_balance._unavailable("treadmill", LIB) is True


def test_the_minimum_viable_session_reads_every_layer(monkeypatch):
    keys = lambda rx: [e.get("movement_key") for e in rx["exposures"]]  # noqa: E731
    rx, lines = full_body_session._floor_prescription("upper_heavy", CATALOG)
    assert "machine_chest_press" in keys(rx) and not lines  # precondition: the floor's press anchor
    _charter(monkeypatch, "machine_chest_press")
    rx, lines = full_body_session._floor_prescription("upper_heavy", CATALOG)
    assert "machine_chest_press" not in keys(rx) and "lat_pulldown" in keys(rx), keys(rx)
    assert any("machine_chest_press" in ln and "#6379" in ln for ln in lines), lines


def test_the_disruption_short_session_at_the_club_reads_every_layer(monkeypatch):
    first = lambda: disruption.session("upper_heavy", "gym_minimum", CATALOG)["exposures"][0]["movement_key"]  # noqa: E731
    assert first() == "barbell_bench_press"  # precondition
    _charter(monkeypatch, "barbell_bench_press")
    assert first() not in ("barbell_bench_press", None)
    hotel = disruption.session("upper_heavy", "hotel", CATALOG)  # control: away from the club the gym's list is not read
    _charter(monkeypatch)
    assert hotel["exposures"] == disruption.session("upper_heavy", "hotel", CATALOG)["exposures"]


def test_the_selection_critic_reads_the_charter_list(monkeypatch):
    lid = se.key_index(LIB, CATALOG)["to_lib"][CABLE_FLY]
    entry = LIB["movements"][lid]
    assert selection_critic._served_blocker(entry, LIB, None, None, CABLE_FLY, CATALOG) is None  # precondition
    _charter(monkeypatch, "cable fly crossovers")
    assert "not_available" in (selection_critic._served_blocker(entry, LIB, None, None, CABLE_FLY, CATALOG) or "")


# ── (b) a substitution records the lift it stands in for ─────────────────────────────────────────────────────────────
def test_a_chat_draft_equipment_swap_records_the_lift_it_replaced():
    from test_draft_custom_safety_pass_6460 import _draft, _lift

    ir, out = _draft([_lift("incline_db_press", 60), _lift("butterfly_pec_deck", 90, 3, 10, 15), _lift("lat_pulldown", 120)])
    swaps = ir.inputs_snapshot["safety_pass"].get("swaps") or []
    assert len(swaps) == 1 and swaps[0]["from"] == "butterfly_pec_deck" and swaps[0]["code"] == "equipment", swaps
    assert swaps[0]["to"] == str(ir.exercises[1].movement_key) != "butterfly_pec_deck"


def test_the_swap_rides_the_proxy_exposure_the_pain_rule_reads():
    """`live_pain.assess_target` finds a flagged lift's stand-in by `live_swap.from` (the engine draft's record); the chat proxy
    now carries it, so a pain flag on the lift the gym could not serve reaches its replacement."""
    from training import live_custom, live_pain
    from training.routine_ir import ExerciseBlock

    blocks = [ExerciseBlock(movement_key="incline_db_press"), ExerciseBlock(movement_key="cable_chest_fly")]
    rx = live_custom.proxy(blocks, CATALOG, "upper_volume", swapped={id(blocks[1]): ("butterfly_pec_deck", "equipment")})
    ctx = _ctx()
    flag = {"movement_id": ctx["idx"]["to_lib"]["butterfly_pec_deck"]}
    assert live_pain.assess_target(rx, ctx, [flag]) is rx["exposures"][1]
    assert live_pain.assess_target(live_custom.proxy(blocks, CATALOG, "upper_volume"), ctx, [flag]) is None  # control
