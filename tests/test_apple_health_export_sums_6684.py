"""#6684 — Apple Health export day sums that add every HealthKit writer: tagged at the row, hidden at the read.

All values here are synthetic round numbers; none is a reading from the owner's data.
"""

import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from common import (
    apple_health_export_sums as aes,  # noqa: E402
    metric_truth,  # noqa: E402
)
from common.strava_read_seam import strava_read_seam  # noqa: E402

STAMP = "2026-01-01T00:00:00+00:00"


def _script():
    path = os.path.join(ROOT, "deploy", "tag_apple_health_export_sums_6684.py")
    spec = importlib.util.spec_from_file_location("tag_apple_health_export_sums_6684", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tagged_row(date="2021-03-04", **extra):
    row = {
        "pk": "USER#matthew#SOURCE#apple_health",
        "sk": f"DATE#{date}",
        "date": date,
        "ingested_at": STAMP,
        "steps": 10000.0,
        "basal_calories": 2000.0,
        "active_calories": 500.0,
        "walking_speed_mph": 3.0,
        "resting_heart_rate": 60.0,
        aes.FIELDS_ATTR: ["active_calories", "basal_calories", "steps"],
        aes.REASON_ATTR: aes.EXPORT_SUM_REASON,
    }
    row.update(extra)
    return row


# ── the read rule ────────────────────────────────────────────────────────────


def test_mask_hides_only_the_tagged_fields_and_keeps_the_rest():
    row = _tagged_row()
    out = aes.mask_export_sums("apple_health", [row])[0]
    for f in ("steps", "basal_calories", "active_calories"):
        assert f not in out, f"{f} is tagged as a multi-source export sum and must read as absent"
    assert out["walking_speed_mph"] == 3.0 and out["resting_heart_rate"] == 60.0
    assert out[aes.FIELDS_ATTR] == ["active_calories", "basal_calories", "steps"], "the tag stays visible so a reader can say why"
    assert row["steps"] == 10000.0, "the caller's row is not mutated (the stored value is kept)"


def test_mask_leaves_untagged_rows_and_other_sources_alone():
    plain = {"sk": "DATE#2026-11-01", "steps": 9000.0, "basal_calories": 1900.0}
    assert aes.mask_export_sums("apple_health", [plain])[0] is plain
    tagged = _tagged_row()
    assert aes.mask_export_sums("garmin", [tagged])[0] is tagged, "only the apple_health partition is masked"
    assert aes.mask_export_sums("apple_health", None) is None
    assert aes.mask_export_sums("apple_health", []) == []


def test_mask_takes_every_shape_the_read_seam_takes():
    row = _tagged_row()
    single = aes.mask_export_sums("apple_health", row)
    assert "steps" not in single and single["sk"] == row["sk"]
    by_date = aes.mask_export_sums("apple_health", {"2021-03-04": row})
    assert "steps" not in by_date["2021-03-04"]


def test_tag_shapes_a_dynamodb_set_or_garbage():
    assert aes.unreliable_fields({aes.FIELDS_ATTR: {"steps"}}) == frozenset({"steps"})
    assert aes.unreliable_fields({aes.FIELDS_ATTR: "steps"}) == frozenset(), "a bare string is not a field list"
    assert aes.unreliable_fields({aes.FIELDS_ATTR: None}) == frozenset()
    assert aes.unreliable_fields("not a row") == frozenset()


def test_the_shared_read_seam_applies_the_mask_and_honours_its_opt_out():
    row = _tagged_row()
    assert "basal_calories" not in strava_read_seam("apple_health", [row])[0]
    verbatim = strava_read_seam("apple_health", [row], keep_duplicates="data export must see the stored row")
    assert verbatim[0]["basal_calories"] == 2000.0
    other = {"sk": "DATE#2021-03-04", "steps": 1.0, aes.FIELDS_ATTR: ["steps"]}
    assert strava_read_seam("whoop", [other])[0] is other


def test_a_masked_apple_day_falls_through_to_the_next_steps_source():
    """The steps resolver's order is whoop, apple_health, garmin: with the apple count hidden, Garmin answers."""
    if "garmin" not in metric_truth.steps_sources():
        pytest.skip("garmin is no longer a steps source")
    apple = strava_read_seam("apple_health", [_tagged_row("2022-05-05")])
    garmin = [{"sk": "DATE#2022-05-05", "date": "2022-05-05", "steps": 7000}]
    answered = metric_truth.steps_sources_by_date({"whoop": [], "apple_health": apple, "garmin": garmin})
    assert answered.get("2022-05-05") == "garmin"


# ── which fields the tag may list ────────────────────────────────────────────


def test_summed_field_set_is_the_parsers_and_leaves_the_percent_fields_to_6683():
    for f in ("steps", "active_calories", "basal_calories", "distance_walk_run_miles", "flights_climbed"):
        assert f in aes.EXPORT_SUM_FIELDS
    for f in ("spo2_pct", "body_fat_pct", "heart_rate", "resting_heart_rate", "walking_speed_mph"):
        assert f not in aes.EXPORT_SUM_FIELDS, f"{f} was averaged by the parser, not summed"
    assert len(aes.EXPORT_SUM_FIELDS) == 38


def test_a_field_is_listed_only_while_it_still_holds_the_parsers_value():
    parsed = {"date": "2021-03-04", "ingested_at": STAMP, "steps": 10000.004, "basal_calories": 2000.0, "heart_rate": 70.0}
    row = {"sk": "DATE#2021-03-04", "ingested_at": STAMP, "steps": 10000.0, "basal_calories": 1500.0, "heart_rate": 70.0}
    assert aes.fields_still_from_export(row, parsed) == ["steps"], "basal was replaced by a later writer; heart_rate is averaged"
    assert aes.fields_still_from_export(dict(row, ingested_at="2026-03-01T00:00:00+00:00"), parsed) == [], "another writer's row"
    assert aes.fields_still_from_export({}, parsed) == []


# ── the tagging script ───────────────────────────────────────────────────────


def test_script_lists_both_export_copies_from_the_registry_and_only_day_leaves():
    mod = _script()
    prefixes = mod.export_prefixes()
    assert "raw/apple_health/" in prefixes and "raw/matthew/apple_health/" in prefixes
    assert mod.day_of_key("raw/matthew/apple_health/2021/03/04.json.gz") == "2021-03-04"
    assert mod.day_of_key("raw/health_auto_export/2026/03/04_101010.json") is None


def test_script_plan_split_and_write_requests():
    mod = _script()
    untagged = dict(_tagged_row("2021-03-04"))
    for k in (aes.FIELDS_ATTR, aes.REASON_ATTR):
        untagged.pop(k)
    already = _tagged_row("2021-03-05")
    replaced = dict(untagged, sk="DATE#2021-03-06", steps=1.0, basal_calories=1.0, active_calories=1.0)
    live = {"sk": "DATE#2026-11-01", "ingested_at": None, "steps": 1.0}
    export_days = {
        d: [{"date": d, "ingested_at": STAMP, "steps": 10000.0, "basal_calories": 2000.0, "active_calories": 500.0}]
        for d in ("2021-03-04", "2021-03-05", "2021-03-06")
    }
    plan = mod.plan_rows([untagged, already, replaced, live], export_days)
    assert [p[1] for p in plan] == ["DATE#2021-03-04", "DATE#2021-03-05", "DATE#2021-03-06"]
    to_tag, done, untouched = mod.split(plan)
    assert [p[1] for p in to_tag] == ["DATE#2021-03-04"]
    assert [p[1] for p in done] == ["DATE#2021-03-05"]
    assert [p[1] for p in untouched] == ["DATE#2021-03-06"]

    _d, sk, fields, row = to_tag[0]
    req = mod.tag_request(sk, fields, row, "2026-12-16T00:00:00Z")
    assert req["UpdateExpression"] == "SET #tf = :f, #tr = :r, #ta = :at", "the tag never sets or removes a value"
    assert "#ia = :stamp" in req["ConditionExpression"] and req["ExpressionAttributeValues"][":stamp"] == STAMP
    for i, f in enumerate(fields):
        assert f"#v{i} = :v{i}" in req["ConditionExpression"] and req["ExpressionAttributeNames"][f"#v{i}"] == f
    undo = mod.untag_request(sk)
    assert undo["UpdateExpression"].startswith("REMOVE") and undo["ExpressionAttributeValues"][":r"] == aes.EXPORT_SUM_REASON


class _FakeTable:
    def __init__(self, items):
        self.items, self.writes = items, []

    def query(self, **_kw):
        return {"Items": list(self.items)}

    def update_item(self, **kw):
        self.writes.append(kw)


class _FakeS3:
    def __init__(self, objects):
        self.objects = objects

    def list_objects_v2(self, Bucket, Prefix, **_kw):
        return {"Contents": [{"Key": k} for k in self.objects if k.startswith(Prefix)], "IsTruncated": False}

    def get_object(self, Bucket, Key):
        import gzip
        import io
        import json

        return {"Body": io.BytesIO(gzip.compress(json.dumps(self.objects[Key]).encode()))}


def test_script_dry_run_writes_nothing_and_apply_refuses_an_unmeasured_partition(monkeypatch, capsys):
    import boto3

    mod = _script()
    row = dict(_tagged_row("2021-03-04"))
    for k in (aes.FIELDS_ATTR, aes.REASON_ATTR):
        row.pop(k)
    table = _FakeTable([row])
    s3 = _FakeS3(
        {
            "raw/matthew/apple_health/2021/03/04.json.gz": {
                "date": "2021-03-04",
                "ingested_at": STAMP,
                "steps": 10000.0,
                "basal_calories": 2000.0,
            }
        }
    )
    monkeypatch.setattr(boto3, "resource", lambda *a, **k: type("R", (), {"Table": lambda self, name: table})())
    monkeypatch.setattr(boto3, "client", lambda *a, **k: s3)

    assert mod.main([]) == 2, "one synthetic row is not the measured partition: refused"
    assert table.writes == []
    out = capsys.readouterr().out
    assert "to tag: 1" in out and "REFUSED" in out

    monkeypatch.setattr(mod, "EXPECTED_EXPORT_ROWS", 1)
    monkeypatch.setattr(mod, "EXPECTED_TAG_ROWS", 1)
    assert mod.main([]) == 0 and table.writes == [], "a dry run writes nothing"
    assert mod.main(["--apply"]) == 0
    assert len(table.writes) == 1 and table.writes[0]["ExpressionAttributeValues"][":f"] == ["basal_calories", "steps"]
