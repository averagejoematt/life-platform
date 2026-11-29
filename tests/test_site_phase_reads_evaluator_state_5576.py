"""#5576 (box added 2026-11-29) — the site names the SAME phase the Hevy titles do.

The Hevy title reads the weekly phase evaluator's PHASE#STATE row first (`routine_title.resolve_title_phase`). The site's
phase reader (`site_api_data._load_phase_state`, served by `/api/routine` through `site_api_protocols.routine`) still read
only `config/training_phases.json` — and neither the evaluator's transition nor `manage_training_phase` writes that file, so
the first Foundation -> Build advance would have split Hevy from the site. A STATE row flip now moves both together.
"""

from __future__ import annotations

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

FILE_STATE = {"phases": ["Foundation", "Build", "Forge", "Sustain"], "current": "Foundation", "current_started": "2026-09-06"}


def _state_row(stage, title, since):
    return {"pk": pe.pk(), "sk": pe.SK_STATE, "stage": stage, "title": title, "since": since, "origin": "evaluator", "pending": None}


@pytest.fixture(autouse=True)
def _uncached(monkeypatch):
    monkeypatch.setattr(sad, "_phase_state_cache", None)
    monkeypatch.setattr(sad, "_phase_state_cache_at", None)
    monkeypatch.setattr(sad, "_load_s3_json", lambda key, label: dict(FILE_STATE))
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
        patch.object(rt, "load_phase_state", return_value=dict(FILE_STATE)),
        patch.object(rt, "_query_performed", return_value=[]),
        patch.object(rt, "_load_routine_index", return_value=[]),
    ):
        ctx = rt.build_title_context(ir)
    return rt.format_title(ir, ctx).split(" - ")[0], ctx["phase_started"]


def test_a_state_flip_moves_the_site_and_the_title_together():
    before = _state_row("foundation", "Foundation", "2026-09-06")
    after = _state_row("build", "Build", "2026-11-16")
    assert _site_phase(before) == _title_prefix(before) == ("Foundation", "2026-09-06")
    assert _site_phase(after) == _title_prefix(after) == ("Build", "2026-11-16")


def test_the_file_still_answers_while_no_state_row_exists():
    assert _site_phase(None) == _title_prefix(None) == ("Foundation", "2026-09-06")


def test_an_unreadable_state_row_is_the_file_never_an_error():
    def _boom():
        raise RuntimeError("ddb down")

    with patch.object(rt, "read_phase_state_row", _boom):
        state = sad._load_phase_state()
    assert (state["current"], state["phase_source"]) == ("Foundation", "training_phases_json")


def test_the_route_serves_the_evaluator_phase_and_only_its_two_fields(monkeypatch):
    """`/api/routine`'s block reads the STATE row's phase through the reader above; the row's other fields (origin, the
    pending transition) never leave — the block is exactly {phase, phase_started}."""
    import json

    from web import site_api_protocols as sap

    row = dict(_state_row("build", "Build", "2026-11-16"), pending={"stage": "forge"}, origin="override")
    monkeypatch.setattr(sad, "pre_start_meta", lambda: None)
    monkeypatch.setattr(sap, "pick_todays_routine", lambda table, today, program: {"ir": None, "rows": [], "declined": set()})
    with patch.object(rt, "read_phase_state_row", return_value=row):
        resp = sad.handle_routine()
    body = json.loads(resp["body"]) if isinstance(resp.get("body"), str) else resp["body"]
    assert body["block"] == {"phase": "Build", "phase_started": "2026-11-16"}
    assert "forge" not in json.dumps(body) and "override" not in json.dumps(body)
