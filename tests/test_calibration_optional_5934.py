"""tests/test_calibration_optional_5934.py — tape and progress photos are OPTIONAL measurements (#5934).

Owner ruling 2026-12-07: "retire the persistently red calibration alarm if its only trigger is my decision not to log
tape or photos. Preserve optional measurements. Do not build #6473 merely to clear the alarm."

Holds: with charter `calibration.tape_and_photos.dead_man: "none"` a tape/photo kind that is years overdue is never at the
dead-man (metric 0, no Telegram alert, no CALIB_DEADMAN line) yet still shows overdue / last logged / its prompt; the
nutrition titration's dead-man still counts and alerts; and a NEGATIVE CONTROL: with the switch removed (the pre-ruling
charter) the same tape/photo history IS a dead-man, so the test can fail. Dates are fixed (#4848); synthetic.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas"))
sys.path.insert(0, str(ROOT))

from coach import calibration_deadman_alert as cda  # noqa: E402
from training import calibration_cadence as cc  # noqa: E402

TODAY = "2026-12-07"
LAST = "2026-09-06"  # a stale last-log: well past two four-week cycles
SWITCH = "calibration.tape_and_photos.dead_man"


def _block():
    return cc.compute(
        TODAY,
        {"tape": lambda: [LAST], "photos": lambda: [LAST], "dexa": lambda: [], "lab_draw": lambda: [], "food_delivery_upload": lambda: []},
        anchor="2026-09-06",
    )


def _old_charter(monkeypatch):
    real = cc._cv
    monkeypatch.setattr(cc, "_cv", lambda path, default=None: default if path == SWITCH else real(path, default))


def test_the_charter_carries_the_ruling():
    ch = json.loads((ROOT / "config" / "training_charter.json").read_text())
    assert ch["calibration"]["tape_and_photos"]["dead_man"] == "none"
    note = [c for c in ch["change_log"] if c["version"] == ch["version"]][0]
    assert "2026-12-07" in note["date"] and "5934" in note["by"] and "optional" in note["what"]


def test_overdue_tape_and_photos_are_not_a_deadman():
    b = _block()
    for k in ("tape", "photos"):
        r = b["kinds"][k]
        assert r["state"] == cc.OVERDUE and r["missed_cycles"] >= 2 and r["optional"] is True
        assert r["last_logged"] == LAST and r["due_on"] and r["prompt"]  # still shows due / last logged, still prompts
    assert cc.deadman_kinds(b) == []
    assert cda.due(b) == []


def test_the_nightly_leg_emits_zero_and_no_deadman_line(monkeypatch, capsys, caplog):
    import types

    import mcp
    from mcp import calibration_leg as leg

    fake_core = types.ModuleType("mcp.core")
    fake_core.table = object()
    monkeypatch.setitem(sys.modules, "mcp.core", fake_core)
    monkeypatch.setattr(mcp, "core", fake_core, raising=False)
    monkeypatch.setattr(cc, "read", lambda table, today: _block())
    out = leg.calibration_leg(TODAY)
    emf = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    assert [e["CalibrationDeadman"] for e in emf] == [0]
    assert out["deadman"] == [] and cc.DEADMAN_TOKEN not in caplog.text


def test_titration_still_counts_and_alerts():
    b = _block()
    b["kinds"]["nutrition_titration"] = {
        "kind": "nutrition_titration",
        "state": cc.MISSED_2,
        "missed_cycles": 2,
        "cycle_start": "2026-11-30",
        "due_on": "2026-12-07",
        "alert": "Titration week has no record.",
    }
    assert cc.deadman_kinds(b) == ["nutrition_titration"]
    alerts = cda.due(b)
    assert [a["kind"] for a in alerts] == ["nutrition_titration"]


def test_negative_control_the_old_charter_made_the_same_history_a_deadman(monkeypatch):
    _old_charter(monkeypatch)
    b = _block()
    assert cc.deadman_kinds(b) == ["tape", "photos"]
    assert [a["kind"] for a in cda.due(b)] == ["tape", "photos"]
    assert "optional" not in b["kinds"]["tape"]
