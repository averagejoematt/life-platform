"""The two 2026-11 backfills (lane E): the pure halves — what they compare, how they attribute a change, what they write.

`scripts/backfill_adherence_regrade_2026_11.py` (#6382/#6379/#6384) and `scripts/backfill_total_volume_2026_11.py` (#6383)
are dry-run by default and read AWS only there; these tests drive the pure functions on synthetic rows and a recording
table stub, so nothing here reaches AWS.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
from decimal import Decimal

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


regrade = _load("backfill_adherence_regrade_2026_11")
volume = _load("backfill_total_volume_2026_11")


class _Recorder:
    def __init__(self):
        self.updates = []

    def update_item(self, **kw):
        self.updates.append(kw)


def _adh(**over):
    base = {"status": "matched", "matched_routine_id": "r", "match_method": "date_overlap", "overall_pct": Decimal("50")}
    return base | {"missing": ["a"], "extra": ["x"], "per_muscle": {"chest": Decimal("50")}, "as_prescribed": {"verdict": "no"}} | over


def test_the_summary_reads_decimals_as_numbers_and_ignores_timestamps():
    a = regrade.summary(_adh(computed_at="t1"))
    b = regrade.summary(_adh(computed_at="t2", overall_pct=50.0, per_muscle={"chest": 50.0}))
    assert regrade.diff(a, b) == {}


def test_each_change_is_attributed_to_the_step_that_made_it():
    v0 = regrade.summary(_adh())
    v1 = regrade.summary({"status": "ad_hoc"})
    assert regrade.attribute([v0, v1, v1, v1]) == ["#6382"]
    swapped = regrade.summary(_adh(missing=[], extra=[], substitutions=[{"slot": "a", "movement_key": "x"}]))
    assert regrade.attribute([v0, v0, swapped, swapped]) == ["#6379"]
    assert regrade.attribute([v0, v0, v0, v0]) == []


def test_the_pre_6384_catalog_reads_hevys_label_again():
    cat = {"movements": {"p": {"primary_muscle": "abs", "volume_muscle": "Core", "hevy_primary_muscle_group": "shoulders"}}}
    cat["movements"]["p"]["primary_muscle_source"] = "exercise_library.target:abs (#6384)"
    old = regrade._pre_6384(cat)["movements"]["p"]
    assert (old["primary_muscle"], old["volume_muscle"]) == ("shoulders", "Shoulders") and "primary_muscle_source" not in old
    assert cat["movements"]["p"]["primary_muscle"] == "abs"  # the input is never mutated


def test_apply_writes_only_changed_graded_rows_and_skips_lane_a_rows_by_default():
    rows = [
        {"sk": "DATE#1#WORKOUT#a", "changes": {"status": ("matched", "ad_hoc")}, "record": {"status": "ad_hoc"}, "lane_a": None},
        {"sk": "DATE#2#WORKOUT#b", "changes": {}, "record": {"status": "matched"}, "lane_a": None},
        {"sk": "DATE#3#WORKOUT#c", "changes": {"overall_pct": (7.1, 100.0)}, "record": {"overall_pct": 100.0}, "lane_a": ["r1", "r2"]},
        {"sk": "DATE#4#WORKOUT#d", "changes": {"status": (None, "ad_hoc")}, "record": {"status": "ad_hoc"}, "lane_a": None},
    ]
    for r in rows:
        r["graded"] = r["sk"] != "DATE#4#WORKOUT#d"  # the last row was ingested before #412: no stored grade
    t = _Recorder()
    assert regrade.apply(t, rows, include_lane_a=False) == 1
    assert [u["Key"]["sk"] for u in t.updates] == ["DATE#1#WORKOUT#a"]
    assert t.updates[0]["UpdateExpression"] == "SET adherence = :a" and "ConditionExpression" in t.updates[0]
    assert regrade.apply(_Recorder(), rows, include_lane_a=True) == 2
    assert regrade.apply(_Recorder(), rows, include_lane_a=True, include_ungraded=True) == 3


def test_the_volume_recompute_reports_only_a_changed_row():
    dumbbell = {"name": "Incline Bench Press (Dumbbell)", "template_id": "07B38369", "sets": [{"weight_kg": Decimal("20"), "reps": 10}]}
    machine = {"name": "Leg Press (Machine)", "template_id": "C7973E0E", "sets": [{"weight_kg": Decimal("100"), "reps": 10}]}
    row = {
        "sk": "DATE#2026-11-16#WORKOUT#w",
        "date": "2026-11-16",
        "title": "t",
        "total_volume_kg": Decimal("200"),
        "exercises": [dumbbell],
    }
    assert volume.recompute(row) == {"sk": row["sk"], "date": "2026-11-16", "title": "t", "before_kg": 200.0, "after_kg": 400.0}
    assert volume.recompute({**row, "total_volume_kg": Decimal("1000"), "exercises": [machine]}) is None  # barbell/machine unchanged


def test_the_volume_apply_writes_only_the_total():
    t = _Recorder()
    volume.apply(t, [{"sk": "DATE#2026-11-16#WORKOUT#w", "after_kg": 400.0}])
    (u,) = t.updates
    assert u["UpdateExpression"] == "SET total_volume_kg = :v" and u["ExpressionAttributeValues"] == {":v": Decimal("400.0")}
    assert json.dumps(sorted(u)) == json.dumps(sorted(["Key", "UpdateExpression", "ConditionExpression", "ExpressionAttributeValues"]))


def test_the_pre_6384_catalog_drops_the_volume_credit_and_restores_the_pre_6025_template():
    """The 2026-11-29 step's reverse: no volume-only credit, and the kettlebell deadlift reads Hevy's Sumo Deadlift id again
    (the regrade attributes the #6025 template move to this step). Synthetic entries; the ids are public Hevy template ids."""
    cat = {
        "movements": {
            "kettlebell_deadlift": {
                "title": "Deadlift (Kettlebell)",
                "hevy_template_id_hint": "6c4e54c2-c4b8-4e42-b712-e4f879d57d80",
                "primary_muscle": "other",
                "volume_credit": {"primary": "glutes", "secondary": ["hamstrings"]},
            }
        }
    }
    old = regrade._pre_6384(cat)["movements"]["kettlebell_deadlift"]
    assert (old["hevy_template_id_hint"], old["title"]) == ("D20D7BBE", "Sumo Deadlift") and "volume_credit" not in old
    assert cat["movements"]["kettlebell_deadlift"]["volume_credit"]["primary"] == "glutes"  # the input is never mutated
