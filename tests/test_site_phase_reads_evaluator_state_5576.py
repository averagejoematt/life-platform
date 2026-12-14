"""#5576 — the site names the SAME phase the Hevy titles do, through ONE accessor.

The Hevy title and the site's phase reader (`site_api_data._load_phase_state`, served by `/api/routine` through
`site_api_protocols.routine`) both call `routine_title.current_phase`: the weekly phase evaluator's PHASE#STATE row, or
the evaluator's own seed while no row is stored. The hand-set `config/training_phases.json` both used to fall back to is
retired — neither the evaluator's transition nor `manage_training_phase` ever wrote it, so any fallback to it could split
Hevy from the site on the first Foundation -> Build advance.
"""

from __future__ import annotations

import json
import os
import sys
from unittest.mock import patch

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_REGION", "us-west-2")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))

import pytest  # noqa: E402
from training import (
    phase_evaluator as pe,  # noqa: E402
    routine_title as rt,  # noqa: E402
)
from training.routine_ir import RoutineSpec  # noqa: E402
from web import site_api_data as sad  # noqa: E402


def _state_row(stage, title, since):
    return {"pk": pe.pk(), "sk": pe.SK_STATE, "stage": stage, "title": title, "since": since, "origin": "evaluator", "pending": None}


@pytest.fixture(autouse=True)
def _uncached(monkeypatch):
    monkeypatch.setattr(sad, "_phase_state_cache", None)
    monkeypatch.setattr(sad, "_phase_state_cache_at", None)
    yield


def _site_phase(row):
    with patch.object(rt, "read_phase_state_row", return_value=row):
        sad._phase_state_cache = None
        state = sad._load_phase_state()
    return state["current"], state["current_started"]


def _title_prefix(row):
    ir = RoutineSpec(routine_id="r", target_date="2026-11-18", archetype="upper")
    with (
        patch.object(rt, "read_phase_state_row", return_value=row),
        patch.object(rt, "_query_performed", return_value=[]),
        patch.object(rt, "_load_routine_index", return_value=[]),
    ):
        ctx = rt.build_title_context(ir)
    return rt.format_title(ir, ctx).split(" - ")[0], ctx["phase_started"]


def _route_block(monkeypatch):
    from web import site_api_protocols as sap

    monkeypatch.setattr(sad, "pre_start_meta", lambda: None)
    monkeypatch.setattr(sap, "pick_todays_routine", lambda table, today, program: {"ir": None, "rows": [], "declined": set()})
    resp = sad.handle_routine()
    body = json.loads(resp["body"]) if isinstance(resp.get("body"), str) else resp["body"]
    return body


def test_a_state_flip_moves_the_site_and_the_title_together():
    before = _state_row("foundation", "Foundation", "2026-09-06")
    after = _state_row("build", "Build", "2026-11-16")
    assert _site_phase(before) == _title_prefix(before) == ("Foundation", "2026-09-06")
    assert _site_phase(after) == _title_prefix(after) == ("Build", "2026-11-16")


def test_no_state_row_is_the_same_seed_on_both_surfaces_never_the_retired_file(monkeypatch):
    """No row stored: both surfaces name the evaluator's seed (the charter's first phase, from EXPERIMENT_START_DATE).
    Fails on main, where the site read config/training_phases.json (`_load_s3_json`) and served its `current_started`.
    Mutation: give either surface its own fallback (a file, a cached value, a different seed)."""
    from training import training_charter

    def _no_file(*a, **k):
        raise AssertionError("the retired config/training_phases.json was read")

    monkeypatch.setattr(sad, "_load_s3_json", _no_file, raising=False)
    monkeypatch.setattr(rt, "EXPERIMENT_START_DATE", "2026-10-04")
    charter = training_charter.load_charter()
    seed_title = pe.title_of(charter, pe.order(charter)[0])
    assert _site_phase(None) == _title_prefix(None) == (seed_title, "2026-10-04")
    sad._phase_state_cache = None
    with patch.object(rt, "read_phase_state_row", return_value=None):
        assert sad._load_phase_state()["phase_source"] == rt.PHASE_SOURCE_SEED


def test_an_unreadable_state_row_hides_the_site_block_and_is_not_cached(monkeypatch):
    """A failed STATE read is `{}` (the route's block self-hides) and the failure is not cached — the next request
    reads again. Fails on main, where the site served the hand-set file's phase instead.
    Mutation: cache the failure, or serve any phase without a STATE read behind it."""

    def _boom(*a, **k):
        raise RuntimeError("ddb down")

    with patch.object(rt, "read_phase_state_row", _boom):
        assert sad._load_phase_state() == {}
        assert sad._phase_state_cache is None
        assert _route_block(monkeypatch)["block"] is None
    with patch.object(rt, "read_phase_state_row", return_value=_state_row("build", "Build", "2026-11-16")):
        assert sad._load_phase_state()["current"] == "Build"  # the next read recovers — nothing stale was pinned


def test_the_route_serves_the_evaluator_phase_and_only_its_two_fields(monkeypatch):
    """`/api/routine`'s block reads the STATE row's phase through the reader above; the row's other fields (origin, the
    pending transition) never leave — the block is exactly {phase, phase_started}."""
    row = dict(_state_row("build", "Build", "2026-11-16"), pending={"stage": "forge"}, origin="override")
    with patch.object(rt, "read_phase_state_row", return_value=row):
        body = _route_block(monkeypatch)
    assert body["block"] == {"phase": "Build", "phase_started": "2026-11-16"}
    assert "forge" not in json.dumps(body) and "override" not in json.dumps(body)
