"""tests/test_draft_custom_equipment_6379.py — a chat-built routine never prescribes a lift the gym can't serve (#6379).

The pec deck was prescribed 11-09, 11-16 and 11-23 and never performed (he could not find one). #6402 set the library's
`pec_deck` availability to `unknown`, which the engine's own draft refuses (`live_session.fit_exposures` -> `_blocked` code
`equipment`). The chat's `manage_hevy_routine draft_custom` path never read that availability, so a chat-authored Butterfly
(Pec Deck) still drafted, and the 11-23 routine he was shown carried one. `live_custom._fit_equipment` now runs the engine's
own equipment check and replacement on the chat's lifts: same purpose (the slot's same-pattern, same-muscle members), no
more stress on the lift's worst-rated joint, never an unrelated fill; with none, the lift leaves the routine.

Failing first: on origin/main (9c5b322f8) `test_a_chat_authored_pec_deck_is_swapped_for_a_same_purpose_lift` reds — the drafted
routine still carries `butterfly_pec_deck`; so does the drop test. The untouched-lift test is the control and passes on both.

Synthetic inputs only: the library and catalog are the repo's config copies; loads are invented.
"""

from __future__ import annotations

from typing import Any

from test_draft_custom_safety_pass_6460 import CATALOG, _draft, _lift  # noqa: E402 — the #6460 draft_custom harness
from training import live_session, selection_engine as se  # noqa: E402

PEC_DECK_KEYS = {"butterfly_pec_deck", "chest_fly_machine"}  # both need the `pec_deck` the library holds at `unknown`


def _ctx() -> dict[str, Any]:
    ctx, _ = live_session.pain_context(se.load_library_failsoft(), CATALOG, [], "2026-11-30", "upper_volume")
    return ctx


def test_a_chat_authored_pec_deck_is_swapped_for_a_same_purpose_lift():
    ir, out = _draft([_lift("incline_db_press", 60), _lift("butterfly_pec_deck", 90, 3, 10, 15), _lift("lat_pulldown", 120)])
    keys = [str(b.movement_key) for b in ir.exercises]
    assert not PEC_DECK_KEYS & set(keys), keys
    assert len(keys) == 3 and keys[0] == "incline_db_press" and keys[2] == "lat_pulldown", keys
    new = keys[1]
    ctx = _ctx()
    assert live_session._blocked(new, ctx, False) is None  # servable at home_gym
    assert CATALOG[new].get("pattern") == CATALOG["butterfly_pec_deck"].get("pattern")  # same purpose: a fly for a fly
    from training import live_volume

    assert live_volume.landmark_muscle(new, CATALOG, ctx["lib"]) == live_volume.landmark_muscle("butterfly_pec_deck", CATALOG, ctx["lib"])
    joint, level = live_session._worst_joint(live_session._entry("butterfly_pec_deck", ctx))
    new_level = live_session.STRESS_ORDER[str((live_session._entry(new, ctx) or {}).get("joint_stress", {}).get(joint))]
    assert new_level <= level  # no added stress on the joint the pec deck loads most
    assert any("#6379" in ln and "Butterfly" in ln for ln in ir.rationale), ir.rationale
    assert out["safety_pass"]["say"].startswith("Swapped Butterfly (Pec Deck) for "), out["safety_pass"]  # never a silent swap


def test_an_available_lift_is_never_touched_by_the_equipment_pass():
    """Negative control: every lift the gym serves keeps its movement and its authored load."""
    ir, _ = _draft([_lift("incline_db_press", 60), _lift("cable_chest_fly", 30, 3, 10, 15), _lift("lat_pulldown", 120)])
    assert [str(b.movement_key) for b in ir.exercises] == ["incline_db_press", "cable_chest_fly", "lat_pulldown"]
    assert not [ln for ln in ir.rationale if "#6379" in ln], ir.rationale


def test_with_no_same_purpose_lift_available_the_lift_leaves_rather_than_an_unrelated_fill(monkeypatch):
    """Never an unrelated fill: when the engine's replacement finds nothing, the pec deck is dropped, not swapped for some
    other movement."""
    monkeypatch.setattr(live_session, "_replacement", lambda *a, **k: None)
    ir, _ = _draft([_lift("incline_db_press", 60), _lift("butterfly_pec_deck", 90, 3, 10, 15), _lift("lat_pulldown", 120)])
    assert [str(b.movement_key) for b in ir.exercises] == ["incline_db_press", "lat_pulldown"]
    assert any(ln.startswith("skipped (live): Butterfly") and "#6379" in ln for ln in ir.rationale), ir.rationale
