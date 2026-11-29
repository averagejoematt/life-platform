"""tests/test_backfill_hevy_identity_6371.py — the #6371/#6381 backfill's plan, on the id-map shapes production holds.

Synthetic ids in the shapes the id map stores (32-hex routine ids, UUID Hevy ids), arranged as the 2026-11-29 dry-run
found them: one specimen sharing another routine's Hevy routine (HEVY# already naming the creator), and one Hevy id whose
HEVY# row still names the FIRST routine linked to it (first-link-wins).
"""

from __future__ import annotations

import importlib.util
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "backfill_6371", os.path.join(os.path.dirname(_HERE), "scripts", "backfill_hevy_identity_6371.py")
)
bf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bf)

SPECIMEN = "fcf63ab4" + "0" * 24
CREATOR = "76249c06" + "1" * 24
JUNE, SEPT = "7d20b767" + "2" * 24, "3c8455a3" + "3" * 24
H_SHARED, H_REUSED = "19fdeeca-0000-4000-8000-000000000001", "a98f6295-0000-4000-8000-000000000002"


def _rows():
    return [
        {"sk": f"PLATFORM#{CREATOR}", "hevy_routine_id": H_SHARED, "routine_id": CREATOR},
        {"sk": f"PLATFORM#{SPECIMEN}", "hevy_routine_id": H_SHARED, "routine_id": SPECIMEN},
        {"sk": f"HEVY#{H_SHARED}", "hevy_routine_id": H_SHARED, "routine_id": CREATOR},
        {"sk": f"PLATFORM#{JUNE}", "hevy_routine_id": H_REUSED, "routine_id": JUNE},
        {"sk": f"PLATFORM#{SEPT}", "hevy_routine_id": H_REUSED, "routine_id": SEPT},
        {"sk": f"HEVY#{H_REUSED}", "hevy_routine_id": H_REUSED, "routine_id": JUNE},
    ]


def _currents(specimen_status="active"):
    return {
        CREATOR: {"status": "active", "target_date": "2026-11-16", "hevy_pushed_at": "2026-11-15T19:23:00+00:00", "version": 2},
        SPECIMEN: {"status": specimen_status, "target_date": "2026-11-15", "hevy_pushed_at": "2026-11-15T19:41:44+00:00", "version": 2},
        JUNE: {"status": "active", "target_date": "2026-06-18", "hevy_pushed_at": "2026-06-18T01:54:00+00:00", "version": 2},
        SEPT: {"status": "active", "target_date": "2026-09-09", "hevy_pushed_at": "2026-09-08T23:38:00+00:00", "version": 2},
    }


def test_the_plan_supersedes_the_specimen_and_repoints_only_the_first_link_wins_row():
    p = bf.plan(_rows(), _currents())
    assert [s["routine_id"] for s in p["supersede"]] == [SPECIMEN]
    # the specimen pushed LATER than the creator, so without the supersede "latest" would have handed it the Hevy routine
    assert p["repairs"] == [{"hevy_routine_id": H_REUSED, "from": JUNE, "to": SEPT, "committed_at": "2026-09-08T23:38:00+00:00"}]
    assert set(p["duplicates"]) == {H_SHARED, H_REUSED} and not p["problems"]


def test_a_second_run_after_apply_is_empty():
    rows = [r for r in _rows() if r["sk"] != f"HEVY#{H_REUSED}"] + [{"sk": f"HEVY#{H_REUSED}", "routine_id": SEPT}]
    p = bf.plan(rows, _currents(specimen_status="superseded"))
    assert p["supersede"] == [] and p["repairs"] == []


def test_a_specimen_that_does_not_match_its_evidence_is_left_alone():
    rows = [r for r in _rows() if r["sk"] != f"PLATFORM#{CREATOR}" and r["sk"] != f"HEVY#{H_SHARED}"]
    p = bf.plan(rows, _currents())
    assert p["supersede"] == [] and any("no other routine" in x for x in p["problems"])


def test_the_render_names_every_change():
    p = bf.plan(_rows(), _currents())
    text = "\n".join(bf.render(p, _currents()))
    assert "SUPERSEDE (1)" in text and "fcf63ab4" in text and "HEVY#a98f6295: 7d20b767" in text and "-> 3c8455a3" in text
