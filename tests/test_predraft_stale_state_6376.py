"""tests/test_predraft_stale_state_6376.py — #6376: a pre-draft made before a deload / disruption change is never `ready`.

Before: `run()` returned EXISTS and `predraft_for` returned `ready` for any red-teamed draft, whatever was recorded after it; a
deload worded in the evening chat left the full-set draft waiting. Now each pre-draft carries the state it was drafted under
(`state` on its marker); a draft whose state no longer holds is archived by the run and reported `stale_state` to stage 1.
A draft from before the stamp (no `state`) is not judged. Control: an unchanged state stays `ready`."""

from __future__ import annotations

import os
import pathlib
import sys
from types import SimpleNamespace

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from mcp import nightly_predraft as npd  # noqa: E402

FULL = {"deload": False, "disruption": "off"}


def _draft(state):
    marker = {"role": npd.PRIMARY, "drafted_at": "2026-11-29T03:00:00Z", **({"state": state} if state is not None else {})}
    return SimpleNamespace(
        routine_id="r-1", version=3, status="draft", target_date="2026-11-30", inputs_snapshot={npd.MARKER: marker, "critics": {}}
    )


def _ready(monkeypatch, draft, state):
    if not getattr(npd._week_gate, "__wrapped_by_test__", False) and npd._week_gate.__module__ == npd.__name__:
        monkeypatch.setattr(npd, "_week_gate", lambda r: None)  # the week read is AWS; tests that need it patch it themselves
    monkeypatch.setattr(npd, "_routines_for", lambda d: [draft])
    monkeypatch.setattr(npd, "_red_teamed", lambda r: True)
    monkeypatch.setattr(npd, "_critics_summary", lambda rec: {"model_ran": True, "veto": False})
    return npd.predraft_for("2026-11-30", state)


def test_a_deload_recorded_after_the_draft_makes_it_stale(monkeypatch):
    out = _ready(monkeypatch, _draft(FULL), {"deload": True, "disruption": "off"})
    assert out["status"] == "stale_state" and out["drafted_under"] == FULL, out
    assert "do not review or commit it" in out["how_to_use"]


def test_disruption_switched_on_after_the_draft_makes_it_stale(monkeypatch):
    assert _ready(monkeypatch, _draft(FULL), {"deload": False, "disruption": "active"})["status"] == "stale_state"


def test_control_an_unchanged_state_stays_ready_and_an_unstamped_draft_is_not_judged(monkeypatch):
    assert _ready(monkeypatch, _draft(FULL), FULL)["status"] == "ready"
    assert _ready(monkeypatch, _draft(None), {"deload": True, "disruption": "off"})["status"] == "ready"


def test_the_state_reads_the_served_deload_and_the_disruption_phase():
    assert npd._state_of({"deload": True}, {"phase": "active"}) == {"deload": True, "disruption": "active"}
    assert npd._state_of({}, {}) == FULL


# ── #6393: a pre-draft its own commit gate refuses is never `ready` ────────────────────────────────────────────────────────
def test_a_predraft_the_week_gate_refuses_is_gate_refused_not_ready(monkeypatch):
    monkeypatch.setattr(npd, "_week_gate", lambda r: "side/rear delt band 11 of 14-18")
    out = _ready(monkeypatch, _draft(FULL), FULL)
    assert out["status"] == "gate_refused" and "side/rear delt band" in out["how_to_use"], out
    assert "Do not present it to Matthew as an option" in out["how_to_use"]


def test_control_a_passing_or_unreadable_gate_stays_ready(monkeypatch):
    monkeypatch.setattr(npd, "_week_gate", lambda r: None)
    assert _ready(monkeypatch, _draft(FULL), FULL)["status"] == "ready"
