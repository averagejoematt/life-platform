"""tests/test_stage1_live_skip_6390.py — #6390: stage 1 / the pre-draft serve the same session the generator drafts.

On a short or adherence-dip week the live week rule skips roles (`live_sequence.cron_skip`). The generator applied it
(`routine_generator._schedule_entry_for_date`) but `program_structure.planned_session` — stage 1 and the nightly pre-draft —
never passed a skip, so a dip week drafted upper_volume while stage 1 served shoulders_arms (reproduced read-only on the
2026-11-30 record). Both now read the one rule. Control: with no live skip (library not live) both serve the sequence as it
slides, unchanged."""

from __future__ import annotations

import os
import pathlib
import sys
from unittest.mock import patch

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from training import live_sequence, program_structure, session_sequence  # noqa: E402

SEQ = {"source": "session_sequence", "session_role": "shoulders_arms", "sequence_index": 42, "week": 10}
SKIPPED = {**SEQ, "session_role": "upper_volume", "live_week": {"line": "adherence dip week — shoulders_arms skipped"}}


def _stage1(skip):
    seen = {}

    def next_session(day, workouts, records, skip=None):
        seen["skip"] = skip
        return dict(SEQ)

    with (
        patch.object(live_sequence, "cron_skip", lambda w: (skip, {"lib": True})),
        patch.object(live_sequence, "cron_entry", lambda seq, day, w, lib: dict(SKIPPED)),
        patch.object(session_sequence, "next_session", next_session),
    ):
        out = program_structure.planned_session("2026-11-30", block_workouts=[], catalog_movements={})
    return out, seen


def test_a_dip_week_skip_reaches_stage_1():
    rule = object()
    out, seen = _stage1(rule)
    assert seen["skip"] is rule and out["session_role"] == "upper_volume", out.get("session_role")


def test_control_no_live_skip_serves_the_sequence_unchanged():
    out, seen = _stage1(None)
    assert seen["skip"] is None and out["session_role"] == "shoulders_arms"
