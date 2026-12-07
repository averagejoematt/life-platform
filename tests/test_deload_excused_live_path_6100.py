"""tests/test_deload_excused_live_path_6100.py — a recorded deload is excused on the LIVE progression path (#6100).

The defect: `live_load.excused_days` (#6015) excuses the exposure dates a recorded deload covers, but `live_session` read the
records off `inputs.deload_records` — and every production writer (`mcp.tools_hevy_routine._generator_inputs`, the cron) leaves
that None ("None = read it here"). `routine_generator._schedule_entry_for_date` then read the records into a local for the
session sequence and never handed them on, so on the live path no deload date was ever excused at a held step: a deload week
could count toward the stall that reverts a just-raised load. The red-band half was wired by #6461
(`tests/test_real_readiness_inputs_6461.py::test_a_red_band_exposure_is_excused_in_the_live_draft_FAILS_ON_MAIN`).

The fix: `live_session._deload_records` reads the records itself (fail-soft) when the inputs carry none, so the excusal sees
the owner's recorded deloads on the production path. It lives in `live_session` rather than `generate_routines` because the
generator sits at the module-size ceiling (#1665); the cost is a second fail-soft read per draft.

Every value here is SYNTHETIC. Failing-first: `test_a_recorded_deload_is_excused_in_the_live_draft` is red on origin/main
(the deload date is absent from `excused_days`); negative control: the same draft with no record excuses nothing.
"""

from __future__ import annotations

import os
import pathlib
import sys
from unittest.mock import patch

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

REPO = pathlib.Path(__file__).resolve().parent.parent
for p in (REPO / "lambdas", REPO / "tests", REPO):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_real_readiness_inputs_6461 import DAY, _mcp_inputs, _offline, _reader, _world  # noqa: E402,F401  (_offline: autouse)
from training import deload_word, live_session, routine_generator  # noqa: E402


def _generate_production(inputs, logged_tid: str | None, records: list, calls: list):
    """The #6378 record, with `inputs.deload_records` left as every production writer leaves it (None); the generator's own
    read (`deload_word.load_records_failsoft`) returns `records` and counts its calls."""
    from test_re_entry_role_6378 import _rows

    rows = _rows(0)
    if logged_tid:
        sets = [{"type": "normal", "weight_kg": 20.0, "reps": 10, "rpe": 9}]
        rows[-1] = {**rows[-1], "exercises": list(rows[-1]["exercises"]) + [{"template_id": logged_tid, "sets": sets}]}
    inputs.block_workouts, inputs.disruption_records = rows, []
    inputs.fitness_batteries, inputs.rotation_rows = [], []
    assert inputs.deload_records is None  # the production default: nothing injected

    def _read():
        calls.append(1)
        return list(records)

    with (
        patch.object(deload_word, "load_records_failsoft", _read),
        patch.object(routine_generator, "_load_note_indexes", return_value=({}, {}, {}, {})),
        patch("training.full_body_session._carry_stride", return_value=None),
    ):
        return routine_generator.generate_routines(inputs)


def test_a_recorded_deload_is_excused_in_the_live_draft_FAILS_ON_MAIN(monkeypatch):
    """A deload the owner recorded over the last logged session's date: that exposure is in the draft's history and in its
    `excused_days`. Negative control: no record -> the same date is not excused."""
    from test_re_entry_role_6378 import _rows as block

    calls: list = []
    probe = _generate_production(_mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8))), DAY, monkeypatch), None, [], calls)[0]
    cat = routine_generator._load_json("movement_catalog.json")["movements"]
    tid = next(
        str(cat[b.movement_key]["hevy_template_id_hint"])
        for b in probe.exercises
        if (cat.get(b.movement_key) or {}).get("hevy_template_id_hint")
    )
    day = str(block(0)[-1]["date"])[:10]
    record = {"start_date": day, "days": 1}

    calls = []
    inputs = _mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8))), DAY, monkeypatch)
    mark = _generate_production(inputs, tid, [record], calls)[0].inputs_snapshot["session_prescription"][live_session.MARK]
    assert day in [r["date"] for rows in mark["hist"].values() for r in rows]  # the exposure is in the draft's history
    assert day in mark["excused_days"], (day, mark["excused_days"])
    assert len(calls) == 2, calls  # the sequence's read and the excusal's read, both of the same store

    calls = []
    inputs = _mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8))), DAY, monkeypatch)
    control = _generate_production(inputs, tid, [], calls)[0].inputs_snapshot["session_prescription"][live_session.MARK]
    assert day not in control["excused_days"], control["excused_days"]  # negative control: no record, nothing excused


def test_an_injected_record_set_is_not_re_read():
    """A caller that read the store itself (`deload_records` passed) is not read again — the injected list stands."""
    inputs = routine_generator.GeneratorInputs(target_date=DAY, deload_records=[{"start_date": DAY, "days": 1}])
    with patch.object(deload_word, "load_records_failsoft", side_effect=AssertionError("re-read")):
        assert live_session._deload_records(inputs) == [{"start_date": DAY, "days": 1}]
