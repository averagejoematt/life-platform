"""#6329 stage 2 — the private recompute over a MIXED-METHOD stored history, on stub storage only.

After the 2026-11-27 rollback the nightly kept writing each new day with the final engine, chained from the stored
old-method rows. ``mixed_store`` builds that shape synthetically: ``N_OLD`` old-method rows (the #6311 seed), then a
TAIL of ``N_TAIL`` rows written exactly as the final engine writes them, each chained from the stored rows before it
(the final method's own replay, seeded with the stored chain — what the nightly read). The rule under test is
``scripts/recompute_character_private_mixed.py``'s docstring.

Synthetic data throughout (no real reading); no AWS client is ever built.
"""

from __future__ import annotations

import copy
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import recompute_character_private as T  # noqa: E402
import recompute_character_private_apply as A  # noqa: E402
import recompute_character_private_mixed as M  # noqa: E402
import test_recompute_character_private_6311 as S  # noqa: E402 — the stub store and the synthetic seed
import test_recompute_key_order_6329 as K  # noqa: E402 — the driver-tie seed and the key-order relabels
from health import character_engine as ce  # noqa: E402

N_OLD, N_TAIL = 10, 3
FINAL = ce.ENGINE_VERSION
BOUNDARY = S._d(N_OLD)


def mixed_store(tmp_path, n_old: int = N_OLD, n_tail: int = N_TAIL) -> "S.StubStore":
    """Old-method rows, then a tail the final engine wrote chained from the STORED rows before it."""
    st = K.seed_ties(n_old + n_tail)
    snap = T.load_snapshot(st, S.GENESIS, None)
    snap["raw_effects"] = S.RAW_NONE
    inputs = T.child_inputs(snap)
    boundary = S._d(n_old)
    seed = {d: r for d, r in inputs["sheets"].items() if d < boundary}
    tail_in = dict(inputs, start=boundary, chain_start=S.GENESIS, chain_seed=seed)
    path = str(tmp_path / "gen_inputs.json")
    with open(path, "w", encoding="utf-8") as fh:
        import json

        json.dump(tail_in, fh, sort_keys=True)
    res = T.run_step(dict(T.PLAN_SPEC, emit="items"), path, str(tmp_path), S.TREES, "gen_tail")
    for d, attrs in res["sheet_attrs"].items():
        key = (T.SHEET_PK, f"DATE#{d}")
        old = st.items[key]
        engine = T.from_typed(attrs)
        keep = {k: v for k, v in old.items() if (k not in engine or k == "computed_at") and not k.startswith("pillar_")}
        keep.pop("character_xp_debt", None)  # the final engine writes no XP debt
        st.items[key] = S._normalise(dict(keep, **{k: v for k, v in engine.items() if k != "computed_at"}))
    return st


@pytest.fixture(scope="module")
def mixed(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mixed")
    store = mixed_store(tmp)
    return store, K._plan(store, tmp, "plan")


def test_the_fixture_is_a_mixed_history_the_old_engine_cannot_read(mixed):
    store, _plan = mixed
    versions = [store.items[(T.SHEET_PK, f"DATE#{S._d(i)}")]["engine_version"] for i in range(N_OLD + N_TAIL)]
    assert versions == ["1.8.0"] * N_OLD + [FINAL] * N_TAIL
    tail = store.items[(T.SHEET_PK, f"DATE#{BOUNDARY}")]
    assert tail["pillar_relationships"].get("raw_score") is None  # not instrumented: no number the old EMA can multiply


def test_the_boundary_is_the_first_final_method_row_and_a_broken_tail_refuses():
    sheets = {S._d(i): {"engine_version": "1.8.0" if i < 4 else FINAL} for i in range(6)}
    assert M.method_boundary(sheets, FINAL) == S._d(4)
    assert M.method_boundary({d: {"engine_version": "1.8.0"} for d in sheets}, FINAL) is None
    sheets[S._d(5)] = {"engine_version": "1.8.0"}
    with pytest.raises(T.PlanGuardError, match="contiguous"):
        M.method_boundary(sheets, FINAL)


def test_the_tail_replays_under_the_final_method_and_reproduces_from_the_stored_chain(mixed):
    _store, plan = mixed
    mh = plan["method_history"]
    assert mh["boundary"] == BOUNDARY and mh["final_engine_version"] == FINAL
    assert (mh["old_method_rows"], mh["final_method_rows"]) == (N_OLD, N_TAIL)
    assert mh["tail_replay_residual"] == {}  # the final method's replay from the stored chain IS the stored tail


def test_the_tail_moves_only_through_the_chain_and_every_change_names_a_cause(mixed):
    _store, plan = mixed
    tail_rows = [r for r in plan["rows"] if r["pk"] == T.SHEET_PK and r["date"] >= BOUNDARY]
    assert len(tail_rows) == N_TAIL
    assert all(r["planned_item"]["engine_version"] == FINAL for r in tail_rows)
    written = [r for r in tail_rows if r["action"] == "write"]
    assert written, "the recomputed old rows change the chain the tail continues from"
    for r in written:
        assert all(r["attribute_causes"][a] for a in r["changed_attributes"]), r["date"]
        assert "method_version_stamp" not in r["causes"]  # already the final method: no version change on a tail row


def test_one_consistent_history_verify_is_zero_write_and_a_fresh_dry_run_plans_nothing(mixed, tmp_path):
    store, plan = mixed
    store = K._relabel(store, lambda v: v)
    done = A.apply_plan(store, S.saved_plan(plan, tmp_path), str(tmp_path / "out"), "all", "2026-11-26T01:00:00+00:00")
    assert done["aborted"] == [] and all(w["verified"] for w in done["written"])
    assert A.verify(store, str(tmp_path / "v"), trees=S.TREES)["planned_writes"] == 0
    again = K._plan(store, tmp_path, "after")
    assert again["method_history"]["boundary"] == S.GENESIS  # every row is now a final-method row
    assert again["counts"]["character_sheet"]["rows_to_write"] == 0 and again["counts"]["character_receipt"]["rows_to_write"] == 0


def test_mixed_history_phased_apply_and_rollback_reproduce_the_plan_id(mixed, tmp_path):
    store, plan = mixed
    store = K._relabel(store, lambda v: v)
    plan_file = S.saved_plan(plan, tmp_path)
    K._approve_and_apply(store, plan_file, tmp_path, "sheets", "2026-11-26T01:00:00+00:00")
    two = K._approve_and_apply(store, plan_file, tmp_path, "receipts", "2026-11-26T02:00:00+00:00")
    back = A.rollback(store, two["export"], apply=True)
    assert back["refused"] == [] and back["verified"]["mismatches"] == []
    assert K._plan(store, tmp_path, "after_rollback")["plan_id"] == plan["plan_id"]


@pytest.mark.skipif(not K._old_tree_available(), reason="the pre-amendment engine commit is not in this checkout's history")
def test_the_old_tree_ladder_crashes_on_the_tail_without_the_rule_and_completes_with_it(tmp_path, monkeypatch):
    """The live 2026-12-01 failure, reproduced: the old tree's fidelity step over a final-method row multiplies a None.
    With the two-part rule the same ladder completes and the old tree never sees a tail row."""
    store = mixed_store(tmp_path)
    old = T.materialize_old_tree(str(tmp_path / "work"), T.OLD_TREE_COMMIT)
    ladder = (("fidelity", "replay_residual", dict(T._BASE_OLD)), ("plan", "missing_data", T.PLAN_SPEC))
    kw = dict(ladder=ladder, trees={"new": ROOT, "old": old}, planned_at=K.PLANNED_AT, raw_effects=S.RAW_NONE)
    (tmp_path / "with").mkdir()
    plan = T.dry_run(copy.deepcopy(store), str(tmp_path / "with"), **kw)
    assert plan["method_history"]["boundary"] == BOUNDARY
    assert {r["date"] for r in plan["rows"] if r["pk"] == T.SHEET_PK} >= {S._d(N_OLD + i) for i in range(N_TAIL)}
    monkeypatch.setattr(M, "method_boundary", lambda *_a: None)  # the rule off: the old tree replays the tail too
    (tmp_path / "without").mkdir()
    with pytest.raises(RuntimeError, match="NoneType"):
        T.dry_run(copy.deepcopy(store), str(tmp_path / "without"), **kw)
