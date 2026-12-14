"""#6329 — the private character recompute is independent of the stored map KEY ORDER, on stub storage only.

The 2026-11-27 apply was rolled back because a restored row (its pre-image exported with sorted keys) re-derived a
different plan than the engine-written row it replaced. The order-sensitive path is the engine's own driver selection
over a pillar taken VERBATIM from the stored row (sleep, metabolic): ``character_engine.pillar_drivers`` iterates the
component map, so the ``no_data`` list follows the stored key order and a tie between two equally weighted, equally
scored components keeps whichever the map lists first (Python's sort is stable). ``seed_ties`` builds that shape: two
equal-weight sleep components with the same score (a top-driver tie) and two components with no data.

Synthetic data throughout (no real reading); no AWS client is ever built.
"""

from __future__ import annotations

import copy
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import recompute_character_private as T  # noqa: E402
import recompute_character_private_apply as A  # noqa: E402
import test_recompute_character_private_6311 as S  # noqa: E402 — the stub store and the synthetic seed
from common.numeric import floats_to_decimal  # noqa: E402
from health import character_engine as ce  # noqa: E402

PLANNED_AT = "2026-11-26T00:00:00+00:00"
TIED_SLEEP = {"duration_vs_target": 90.0, "efficiency": 85.0, "deep_sleep_pct": 85.0, "rem_pct": None, "onset_consistency": None}


def _reverse(obj):
    """Every map's keys in reverse order (lists keep theirs): what a store that does not keep the engine's order holds."""
    if isinstance(obj, dict):
        return {k: _reverse(obj[k]) for k in reversed(list(obj))}
    if isinstance(obj, list):
        return [_reverse(v) for v in obj]
    return obj


def _sorted(obj):
    """Every map's keys sorted: the shape of a row restored from the sort_keys pre-image export."""
    if isinstance(obj, dict):
        return {k: _sorted(obj[k]) for k in sorted(obj)}
    if isinstance(obj, list):
        return [_sorted(v) for v in obj]
    return obj


def seed_ties(n: int = S.N_DAYS) -> "S.StubStore":
    """The #6311 seed with every sheet's sleep pillar carrying a driver tie and two no-data components, in the engine's
    own component order (the order ``_weighted_pillar_score`` writes, as the nightly compute stores it)."""
    st = S.seed_store(n)
    comps = S._cfg()["pillars"]["sleep"]["components"]
    raw, det = ce._weighted_pillar_score(dict(TIED_SLEEP), comps)
    for key, item in list(st.items.items()):
        if key[0] != T.SHEET_PK:
            continue
        rec = copy.deepcopy(item)
        rec["pillar_sleep"] = floats_to_decimal({"raw_score": raw, "components": det, "level": 1, "xp_total": 0, "xp_debt": 0}, precision=4)
        st.items[key] = S._normalise(rec)
    return st


def _relabel(store: "S.StubStore", fn) -> "S.StubStore":
    out = S.StubStore()
    out.items = {k: fn(copy.deepcopy(v)) for k, v in store.items.items()}
    return out


def _plan(store, tmp_path, name: str) -> dict:
    out = tmp_path / name
    out.mkdir(exist_ok=True)
    return T.dry_run(store, str(out), ladder=S.TEST_LADDER, trees=S.TREES, planned_at=PLANNED_AT, raw_effects=S.RAW_NONE)


def _digests(plan: dict) -> list:
    return [(r["pk"], r["sk"], r["stored_digest"], r.get("planned_digest"), r.get("planned_compare_digest")) for r in plan["rows"]]


@pytest.fixture(scope="module")
def tied(tmp_path_factory):
    store = seed_ties()
    return store, _plan(store, tmp_path_factory.mktemp("tied"), "engine_order")


def test_the_fixture_exercises_the_order_sensitive_driver_path():
    """The negative control: the engine's driver selection over the SAME details depends on their key order. The engine
    is deliberately unchanged (a change would move the nightly's output and break the frozen-tree controls); the tools
    read every stored row in one canonical order instead."""
    comps = S._cfg()["pillars"]["sleep"]["components"]
    _raw, det = ce._weighted_pillar_score(dict(TIED_SLEEP), comps)
    assert ce.pillar_drivers(det) != ce.pillar_drivers(_reverse(det))


def _old_tree_available() -> bool:
    import subprocess

    return all(
        subprocess.run(["git", "-C", ROOT, "cat-file", "-e", c], capture_output=True).returncode == 0
        for c in (T.OLD_TREE_COMMIT, T.AMENDED_TREE_COMMIT)
    )


@pytest.mark.skipif(not _old_tree_available(), reason="the frozen engine commits are not in this checkout's history")
def test_the_tree_controls_stay_zero_on_a_seed_full_of_ties(tmp_path):
    """The frozen amended tree and the final tree share the driver selection, and both read the same canonical inputs, so
    the final_switch_residual control (amended tree vs the final tree with its switches off) stays 0 on driver ties. A
    tie-break changed in the engine alone moved this control on every date of a live run (165 attributes): it is a
    method change, which is why the fix lives in what the tools read, not in the engine."""
    amended = T.materialize_old_tree(str(tmp_path / "work"), T.AMENDED_TREE_COMMIT)
    ladder = (
        ("md", "missing_data", dict(T._BASE_AMENDED, tree="amended")),
        ("final0", "final_switch_residual", dict(T._BASE_AMENDED, switches=[])),
        ("plan", "mood_label_presence", T.PLAN_SPEC),
    )
    (tmp_path / "out").mkdir()
    plan = T.dry_run(
        seed_ties(),
        str(tmp_path / "out"),
        ladder=ladder,
        trees={"new": ROOT, "amended": amended},
        planned_at=PLANNED_AT,
        raw_effects=S.RAW_NONE,
    )
    assert plan["accounting"]["ladder_totals"]["final_switch_residual"]["attributes"] == 0


@pytest.mark.skipif(not _old_tree_available(), reason="the pre-amendment engine commit is not in this checkout's history")
def test_the_frozen_old_engine_is_order_sensitive_and_the_canonical_inputs_make_its_steps_deterministic(tmp_path):
    """The old tree (engine 1.8.0, the ladder's first steps) cannot be fixed: its ``pillar_drivers`` follows the map
    order (the negative control). The replay therefore reads every stored row in ``canonical_order``, and the old-tree
    step's attribution and ladder states are the same over the engine-ordered and the key-reversed rows."""
    from health import character_privacy

    old = T.materialize_old_tree(str(tmp_path / "work"), T.OLD_TREE_COMMIT)
    with open(os.path.join(old, "lambdas", "health", "character_engine.py"), encoding="utf-8") as fh:
        src = fh.read()
    body = src[src.index("def pillar_drivers") :]
    body = body[: body.index("\ndef ", 10)]
    assert "reverse=True" in body  # the old selection: a stable sort, so a tie keeps the map's order
    old_ns: dict = {"character_privacy": character_privacy, "Any": object}
    exec(compile(body, "old_pillar_drivers", "exec"), old_ns)  # noqa: S102 — the repo's own historical source
    _raw, det = ce._weighted_pillar_score(dict(TIED_SLEEP), S._cfg()["pillars"]["sleep"]["components"])
    assert old_ns["pillar_drivers"](det) != old_ns["pillar_drivers"](_reverse(det))  # the negative control

    ladder = (("fidelity", "replay_residual", dict(T._BASE_OLD)), ("plan", "missing_data", T.PLAN_SPEC))
    trees = {"new": ROOT, "old": old}
    store = seed_ties()
    plans = []
    for name, st in (("engine_order", store), ("reversed", _relabel(store, _reverse))):
        (tmp_path / name).mkdir()
        plans.append(T.dry_run(st, str(tmp_path / name), ladder=ladder, trees=trees, planned_at=PLANNED_AT, raw_effects=S.RAW_NONE))
    a, b = plans
    assert a["plan_id"] == b["plan_id"]
    assert json.dumps(a["attribution"], sort_keys=True) == json.dumps(b["attribution"], sort_keys=True)
    assert json.dumps(a["ladder_states"], sort_keys=True) == json.dumps(b["ladder_states"], sort_keys=True)


@pytest.mark.parametrize("relabel", [_reverse, _sorted], ids=["key_reversed", "key_sorted"])
def test_the_plan_is_independent_of_stored_key_order(tied, tmp_path, relabel):
    store, plan = tied
    other = _plan(_relabel(store, relabel), tmp_path, relabel.__name__)
    assert other["plan_id"] == plan["plan_id"]
    assert [r[3:] for r in _digests(other)] == [r[3:] for r in _digests(plan)]


def test_the_zero_write_verify_holds_whatever_order_the_applied_rows_come_back_in(tied, tmp_path):
    store, plan = tied
    store = _relabel(store, lambda v: v)
    A.apply_plan(store, S.saved_plan(plan, tmp_path), str(tmp_path / "out"), "all", "2026-11-26T01:00:00+00:00")
    for relabel in (_reverse, _sorted):
        done = A.verify(_relabel(store, relabel), str(tmp_path / relabel.__name__), trees=S.TREES)
        assert done["planned_writes"] == 0, done["pending"]


def _approve_and_apply(store, plan_file: dict, tmp_path, phase: str, now: str) -> dict:
    """The CLI's --apply path minus the CLI (the approval re-derived through the pre-image overlay, then the apply)."""
    overlay = A.PreimageOverlay(store, A.existing_preimages(store, plan_file))
    fresh = _plan(overlay, tmp_path, f"approve_{phase}")
    refusal = A.check_approval(plan_file["plan_id"], plan_file, fresh["plan_id"])
    assert refusal is None, refusal
    assert [r.get("planned_digest") for r in fresh["rows"]] == [r.get("planned_digest") for r in plan_file["rows"]]
    return A.apply_plan(store, plan_file, str(tmp_path / "out"), phase, now, approved_plan_id=plan_file["plan_id"])


def test_a_phased_apply_passes_its_second_phase_approval(tied, tmp_path):
    """End to end on an insertion-order-preserving store: phase 1 (sheets), then phase 2 (receipts) re-derives the
    approved plan through the pre-image overlay — whose rows come back from the export with sorted keys."""
    store, plan = tied
    store = _relabel(store, lambda v: v)
    plan_file = S.saved_plan(plan, tmp_path)
    one = _approve_and_apply(store, plan_file, tmp_path, "sheets", "2026-11-26T01:00:00+00:00")
    assert one["written"] and one["aborted"] == []
    two = _approve_and_apply(store, plan_file, tmp_path, "receipts", "2026-11-26T02:00:00+00:00")
    assert two["aborted"] == [] and two["resumed"] is True
    assert A.verify(store, str(tmp_path / "v"), trees=S.TREES)["planned_writes"] == 0


def test_apply_rollback_then_dry_run_reproduces_the_plan_id(tied, tmp_path):
    store, plan = tied
    store = _relabel(store, lambda v: v)
    plan_file = S.saved_plan(plan, tmp_path)
    done = A.apply_plan(store, plan_file, str(tmp_path / "out"), "all", "2026-11-26T01:00:00+00:00", approved_plan_id=plan["plan_id"])
    assert done["written"] and done["aborted"] == []
    back = A.rollback(store, done["export"], apply=True)
    assert back["refused"] == [] and back["verified"]["mismatches"] == []
    restored = next(v for (pk, _sk), v in store.items.items() if pk == T.SHEET_PK)
    assert list(restored) == sorted(restored)  # the restore really changed the stored order (the #6329 condition)
    again = _plan(store, tmp_path, "after_rollback")
    assert again["plan_id"] == plan["plan_id"]
    assert [r.get("planned_digest") for r in again["rows"]] == [r.get("planned_digest") for r in plan["rows"]]


def test_the_replay_child_reads_canonically_ordered_inputs(tied):
    store, _plan_ = tied
    snap = T.load_snapshot(_relabel(store, _reverse), S.GENESIS, None)
    snap["raw_effects"] = S.RAW_NONE
    inputs = T.child_inputs(snap)
    for part in ("sheets", "receipts", "engagement", "habit_scores", "config_items"):
        assert json.dumps(inputs[part]) == json.dumps({k: _sorted(v) for k, v in inputs[part].items()}), part


# ── the public tool (backfill_public_variant*.py) reads the same rows the same way ───────────────────────────────────


def _planned_sheets(plan: dict) -> dict:
    return {r["date"]: T.as_float(r["planned_item"]) for r in plan["rows"] if r["pk"] == T.SHEET_PK and r["planned_item"]}


@pytest.mark.parametrize("relabel", [_reverse, _sorted], ids=["key_reversed", "key_sorted"])
def test_the_public_replay_is_independent_of_stored_key_order(tied, relabel):
    import backfill_public_variant as B

    _store, plan = tied
    sheets = {d: _reverse(v) for d, v in _planned_sheets(plan).items()}  # not already canonical: the control has teeth
    cfg = S._cfg()
    a = B.replay_character(sheets, {}, {}, cfg, PLANNED_AT)
    b = B.replay_character({d: relabel(v) for d, v in sheets.items()}, {}, {}, cfg, PLANNED_AT)
    assert {d: json.dumps(r["public"], sort_keys=True) for d, r in a.items()} == {
        d: json.dumps(r["public"], sort_keys=True) for d, r in b.items()
    }


def test_the_public_cli_replays_read_the_snapshot_in_canonical_order(tied):
    import backfill_public_variant_cli as CLI

    _store, plan = tied
    sheets = _planned_sheets(plan)
    empty = {"receipts": {}, "grades": {}, "engagement": {}, "habit_scores": {}}
    a, _ra, _ga = CLI.run_replays(dict(empty, sheets={d: _reverse(v) for d, v in sheets.items()}), S._cfg(), PLANNED_AT)
    b, _rb, _gb = CLI.run_replays(dict(empty, sheets={d: _sorted(v) for d, v in sheets.items()}), S._cfg(), PLANNED_AT)
    assert json.dumps({d: r["public"] for d, r in a.items()}, sort_keys=True) == json.dumps(
        {d: r["public"] for d, r in b.items()}, sort_keys=True
    )
