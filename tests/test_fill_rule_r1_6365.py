"""tests/test_fill_rule_r1_6365.py — owner ruling R1 (2026-11-29, #6365/#6366): a fill goes only where the program trains the
muscle, never deletes or shrinks a programmed slot, never takes a muscle below its band floor, and a target with no room is SAID.

Live, 2026-11-29: the weekly plan put a chest fly on shoulders+arms (a role that programs no chest) and paid for a calf fill by
deleting the rotated rear-delt slot, orphaning its superset partner. The owner's ruling, verbatim in substance: fills only on a
day whose program already trains that muscle (chest on upper_heavy / upper_volume, calves on the lower days), within that day's
minutes, without deleting or shrinking any programmed slot; otherwise the shortfall is stated; every fill is named in the
rationale and the exercise note; direct abs exempt (ruling 8's spread stands).

Fixtures: the program's own templates (`live_volume.day_rows`) and the approved library. Each test carries a control.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from training import (
    hevy_note_grammar as g,  # noqa: E402
    live_volume,  # noqa: E402
)

CATALOG = json.loads((REPO / "config" / "movement_catalog.json").read_text())["movements"]
LIB = json.loads((REPO / "config" / "exercise_library.json").read_text())
ROLES = ["upper_heavy", "lower_heavy", "shoulders_arms", "upper_volume", "lower_volume"]


def _rows() -> list[dict]:
    week = live_volume.week_shape(5)
    return [r for role in week["roles"] for r in live_volume.day_rows(role, week, CATALOG, LIB)]


def test_a_fill_goes_only_where_the_program_trains_the_muscle_abs_exempt():
    rows = _rows()
    allowed = {m: [r for r in ROLES if live_volume._half_ok(m, r, False, rows)] for m in ("chest", "calves", "abs")}
    assert allowed["chest"] == ["upper_heavy", "upper_volume"], allowed
    assert set(allowed["calves"]) <= {"lower_heavy", "lower_volume"} and allowed["calves"], allowed
    assert allowed["abs"] == ROLES, allowed  # ruling 8: direct abs spread over every morning
    assert live_volume._half_ok("chest", "shoulders_arms", False)  # control: the old half-of-the-body reading allowed it


def test_make_room_never_takes_a_set_from_any_slot():
    rows = _rows()
    before = [(r["role"], r["slot"], r["sets"]) for r in rows]
    budget = sum(r["sets"] for r in rows)  # the weekly redline is exactly full: a fill could only be paid for by a slot
    tg = {m: {"floor": 0.0, "aim": 0.0, "cap": 99.0} for m in live_volume._count(rows)}
    gave: list[str] = []
    ok = live_volume._make_room(rows, tg, "upper_volume", "chest", 0.0, 2, lambda role, m=None: 999.0, budget, gave, True)
    assert not ok and gave == [] and [(r["role"], r["slot"], r["sets"]) for r in rows] == before
    assert live_volume._make_room(rows, tg, "upper_volume", "chest", 0.0, 2, lambda role, m=None: 999.0, budget + 2, gave, True)


def test_spend_never_deletes_or_shrinks_a_programmed_slot_nor_takes_a_muscle_below_its_floor():
    rows = _rows()
    start = {(r["role"], r["slot"]): r["sets"] for r in rows}
    floors_before = live_volume._count(rows)
    tg = live_volume.targets(LIB, 5)
    budget = sum(r["sets"] for r in rows) + 6  # a few weekly sets of headroom, as on a real week

    def add(m, role, probe=False):
        if probe:
            return 1
        return {"role": role, "slot": f"fill_{m}", "kind": "accessory", "intensity": "accessory", "key": f"fill_{m}",
                "sets": 2, "credit": {m: 1.0}, "isolation": True, "fill": m}  # fmt: skip

    lines = live_volume.spend(rows, tg, ROLES, {r: False for r in ROLES}, lambda role, m=None: 30.0, add, None, budget)
    after = {(r["role"], r["slot"]): r["sets"] for r in rows if not r.get("fill")}
    assert set(start) <= set(after), sorted(set(start) - set(after))  # no programmed slot deleted
    assert all(after[k] >= v for k, v in start.items()), [(k, v, after[k]) for k, v in start.items() if after[k] < v]  # none shrunk
    counts = live_volume._count(rows)
    assert all(counts[m] + 1e-9 >= min(floors_before[m], t["floor"]) for m, t in tg.items()), "a muscle went under its floor"
    assert not [ln for ln in lines if ln.startswith("moved: ")]  # nothing was taken from another muscle
    fills = [r for r in rows if r.get("fill") and r["fill"] not in live_volume.PROGRAM_FREE]
    assert all(live_volume._role_trains(r["fill"], r["role"], rows) for r in fills), [(r["fill"], r["role"]) for r in fills]


def test_a_target_with_no_room_is_said_in_one_line():
    tg = {"chest": {"floor": 8.0, "aim": 10.0, "cap": 16.0}, "calves": {"floor": 6.0, "aim": 8.0, "cap": 16.0}}
    from collections import Counter

    line = live_volume.short_line(Counter({"chest": 9.0, "calves": 8.0}), tg)
    assert line and line[0].startswith(live_volume.SHORT_HEAD) and "chest 9 of 10" in line[0] and "calves" not in line[0]
    assert live_volume.stated_short(line, "chest") and not live_volume.stated_short(line, "calves")
    assert live_volume.short_line(Counter({"chest": 10.0, "calves": 8.0}), tg) == []  # control: every aim met -> silent


def test_a_fill_is_named_on_its_own_note_and_the_linter_reads_it_as_neither_reason_nor_cue():
    line = g.added_line("abs")
    assert line == "Added: abs under its weekly aim." and g.ADDED_RE.match(line)
    assert not g.REASON_RE.match(line) and not g.FALLBACK_RE.match(line)
