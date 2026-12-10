"""#6379 — the #5075 rotation pools never serve a movement the exercise library holds not available at home_gym.

THE DEFECT. `variant_rotation.seed_pool` refused a pool candidate only when the charter's owner-editable
`equipment.not_available` list named it; it never read the library's gym inventory. The live selection engine does
(`selection_engine.availability`), but the pools are what a draft serves whenever the selection does not (block 1's
first phase, a gated draft with no approved proposal, a slot with no approved pick, a refused selection, a failed
library read). The chest-fly slot's vetted pool carries two pec-deck movements, so the pools served the pec deck for
a whole rotation phase while the inventory held it unconfirmed.

THE RULE. A pool member whose library entry is not `available` at home_gym (its equipment's evidence, or the movement's
own row) is refused with the library's reason; a ledger variant that has since left the pool is recomputed (the rule
`_slot_plan` already applies to a charter refusal). The library is read fail-soft: none read, no refusal from it.

Every input is the committed config (the library and catalog as they stand — this test does not edit the inventory);
no AWS, no network, no clock.
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (REPO / "lambdas", REPO):
    sys.path.insert(0, str(p))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from training import exercise_library as xl, selection_engine as se, variant_rotation as vr  # noqa: E402
from training.block_model import block_weeks  # noqa: E402

LIB = json.loads((REPO / "config" / "exercise_library.json").read_text())
CATALOG = json.loads((REPO / "config" / "movement_catalog.json").read_text())["movements"]
SLOT = "upper_volume.cable_chest_fly"


@pytest.fixture(autouse=True)
def _library(monkeypatch):
    """The committed library, never the S3 twin: the cached loader returns a copy of the file."""
    monkeypatch.setattr(se, "load_library_failsoft", lambda: copy.deepcopy(LIB))


def _entry(week: int, role: str = "upper_volume") -> dict:
    return {"week": week, "block": (week - 1) // block_weeks() + 1, "session_role": role, "date": "2026-11-09"}


def _unavailable_keys() -> dict[str, str]:
    """Catalog key -> the library's reason, computed here from the library itself (not through the code under test)."""
    idx = se.key_index(LIB, CATALOG)
    mv = xl.movements(LIB)
    return {ck: why for ck, lid in idx["to_lib"].items() if (why := se.availability(mv[lid], LIB, None))}


def test_the_chest_fly_pool_carries_pec_deck_members_the_library_holds_unconfirmed():
    """The precondition the replay rests on: the vetted pool names them and the library does not serve them."""
    bad = _unavailable_keys()
    pec = [k for k in vr.VETTED_POOLS["cable_chest_fly"]["candidates"] if k in bad]
    assert pec, "the chest-fly pool no longer carries an unavailable member — the replay below proves nothing"


def test_replaying_the_three_weeks_never_serves_the_pec_deck():
    """Block 2's first phase (weeks 7-9) is where the ledger recorded the pec deck. Replayed with that ledger row and
    without it, every week of the phase serves a chest-fly movement the library holds available."""
    bad = _unavailable_keys()
    recorded = [{"sk": vr.ledger_sk(2, SLOT), "block": 2, "slot_id": SLOT, "phase_1": {"variant": "butterfly_pec_deck"}}]
    offenders = []
    for rows in ([], recorded):
        for week in (7, 8, 9):
            out = vr.plan(_entry(week), CATALOG, role="upper_volume", rows=rows, ledger_state="injected", missing=[])
            served = out["variants"].get("cable_chest_fly")
            if served in bad:
                offenders.append((week, bool(rows), served, bad[served]))
    assert not offenders, offenders


def test_no_slot_serves_a_library_unavailable_movement_at_any_step():
    """The SET: every slot of the week, every rotation step of two blocks, ledger empty."""
    bad = _unavailable_keys()
    offenders = []
    for week in range(1, 2 * block_weeks() + 1, vr.rotate_every_weeks()):
        out = vr.plan(_entry(week), CATALOG, role="*", rows=[], ledger_state="injected", missing=[])
        for role, served in (out.get("variants_by_role") or {}).items():
            offenders += [(week, f"{role}.{inc}", key) for inc, key in served.items() if key in bad]
    assert not offenders, offenders


def test_the_refusal_names_the_library_reason():
    seeded = vr.seed_pool("cable_chest_fly", CATALOG, missing=[])
    refused = {e["key"]: e["reason"] for e in seeded["excluded"]}
    for key in ("butterfly_pec_deck", "chest_fly_machine"):
        assert key not in seeded["pool"]
        assert "not available at home_gym" in refused[key] and "pec_deck" in refused[key], refused.get(key)


def test_an_unavailable_incumbent_leaves_the_pool_unless_it_is_the_only_member():
    seeded = vr.seed_pool("cable_chest_fly", CATALOG, missing=[], unavailable={"cable_chest_fly": "synthetic: no cable stack"})
    assert "cable_chest_fly" not in seeded["pool"] and seeded["pool"]
    lone = vr.seed_pool("leg_curl", CATALOG, missing=[], unavailable={k: "synthetic" for k in ["leg_curl", "lying_leg_curl_machine"]})
    assert lone["pool"] == ["leg_curl"]  # every member refused: the template serves, as for the charter list


def test_no_library_read_refuses_nothing(monkeypatch):
    monkeypatch.setattr(se, "load_library_failsoft", lambda: None)
    assert vr.library_unavailable(CATALOG) == {}
    assert "butterfly_pec_deck" in vr.seed_pool("cable_chest_fly", CATALOG, missing=[])["pool"]
