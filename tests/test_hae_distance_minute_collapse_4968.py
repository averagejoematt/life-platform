"""#4968 — walking + running distance counts ONE reading per UTC minute.

Since the 2026-10-25 Health Auto Export reconfiguration two automations both deliver Walking + Running
Distance, each stamping a minute at its own run-second (`18:00:17` and `18:00:19` for one minute). The
additive archive dedups on the raw stamp, so the day summed that minute twice. `day_value` now collapses
the counted readings of a MINUTE_COLLAPSE_FIELDS field to one quantity per UTC minute (the largest) before
it sums; every other additive field keeps the per-stamp rule, and a day with one reading per minute sums
bit-for-bit as before.

Every quantity here is synthetic (the repo is public). The negative control is recorded in the PR: this
file fails against origin/main's `health_auto_export_additive.py` / `hae_additive_integrity_qa.py`.
"""

import importlib.util
import io
import json
import os
import sys
from contextlib import redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LAMBDAS = os.path.join(ROOT, "lambdas")
if LAMBDAS not in sys.path:
    sys.path.insert(0, LAMBDAS)

os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from ingestion import (
    health_auto_export_additive as additive,  # noqa: E402
    health_auto_export_echo as echo,  # noqa: E402
)
from ingestion.source_registry import raw_date_key  # noqa: E402
from operational import hae_additive_integrity_qa as integ  # noqa: E402

DIST = "distance_walk_run_miles"
WATCH = "Matthew’s Apple\xa0Watch"
COMBINED = "Matthew’s Apple\xa0Watch|Matt 17"
PHONE = "Matt 17"
DAY = "2026-11-24"
BUCKET = "matthew-life-platform"
PK = "USER#matthew#SOURCE#apple_health"


def _stamp(minute, second):
    return f"{DAY} 18:{minute:02d}:{second:02d} +0000"


def _old_day_value(field, readings, units):
    """origin/main's day_value, verbatim — the per-stamp sum the fix must equal on a day with no shared minute."""
    total = round(sum(q for tsq in echo.counted_by_source(readings).values() for q in tsq.values()), 2)
    return additive.to_miles(total, units) if field.endswith("_miles") else total


# ── the rule ───────────────────────────────────────────────────────────────────────────────────────


def test_distance_is_the_only_collapsed_field():
    assert additive.MINUTE_COLLAPSE_FIELDS == frozenset({DIST})
    assert DIST in additive.ADDITIVE_SUM_FIELDS


def test_two_deliveries_of_one_minute_count_once():
    """The `:17` / `:19` shape: two automations, one source tag, one minute — one count."""
    readings = {COMBINED: {_stamp(0, 17): 0.05, _stamp(0, 19): 0.05, _stamp(1, 17): 0.04, _stamp(1, 19): 0.04}}
    assert additive.day_value(DIST, readings, "mi") == 0.09


def test_the_largest_quantity_of_a_minute_is_kept():
    readings = {COMBINED: {_stamp(0, 17): 0.03, _stamp(0, 19): 0.06}}
    assert additive.day_value(DIST, readings, "mi") == 0.06
    readings = {COMBINED: {_stamp(0, 19): 0.06, _stamp(0, 17): 0.03}}
    assert additive.day_value(DIST, readings, "mi") == 0.06, "order of arrival does not matter"


def test_one_minute_tagged_differently_by_the_two_automations_counts_once():
    """The two automations tag a minute `Watch`, `Watch|Matt 17` or `Matt 17` — the same minute either way."""
    readings = {WATCH: {_stamp(0, 17): 0.02}, COMBINED: {_stamp(0, 19): 0.05}, PHONE: {_stamp(0, 43): 0.01}}
    assert additive.day_value(DIST, readings, "mi") == 0.05


def test_the_next_minute_is_not_a_duplicate():
    readings = {COMBINED: {_stamp(0, 59): 0.05, _stamp(1, 0): 0.05}}
    assert additive.day_value(DIST, readings, "mi") == 0.1


def test_the_collapse_is_within_the_counted_set():
    """An untagged echo of a watch minute is out before the collapse (#4969); a lone untagged minute still counts."""
    readings = {WATCH: {_stamp(0, 0): 0.02}, "_unknown": {_stamp(0, 14): 0.09, _stamp(5, 14): 0.03}}
    assert additive.day_value(DIST, readings, "mi") == 0.05


def test_kilometres_are_converted_after_the_collapse():
    readings = {COMBINED: {_stamp(0, 17): 1.0, _stamp(0, 19): 1.0}}
    assert additive.day_value(DIST, readings, "km") == additive.to_miles(1.0, "km")


def _single_delivery_day():
    """A day with one reading per minute: several sources, irregular synthetic floats, no shared minute."""
    readings = {}
    srcs = (PHONE, WATCH, COMBINED, "_unknown")
    for i in range(600):
        minute = i  # 600 distinct minutes from 08:00 UTC
        ts = f"{DAY} {8 + minute // 60:02d}:{minute % 60:02d}:{(i * 7) % 60:02d} +0000"
        readings.setdefault(srcs[i % 4], {})[ts] = ((i * 37) % 101) / 997.0 + 0.0001 * (i % 13)
    return readings


def test_a_single_delivery_day_sums_bit_for_bit_as_before():
    readings = _single_delivery_day()
    counted = echo.counted_by_source(readings)
    per_stamp = sum(q for tsq in counted.values() for q in tsq.values())
    assert sum(additive.minute_quantities(counted)) == per_stamp, "the unrounded float sum is identical"
    for units in ("mi", "km", "m", ""):
        assert additive.day_value(DIST, readings, units) == _old_day_value(DIST, readings, units)


def test_a_stamp_that_is_not_an_instant_keeps_its_own_slot():
    readings = {COMBINED: {DAY: 0.04, f"{DAY} ": 0.02, _stamp(0, 17): 0.05}}
    assert additive.day_value(DIST, readings, "mi") == _old_day_value(DIST, readings, "mi")


def test_the_other_additive_fields_keep_the_per_stamp_rule():
    """Same `:17` / `:19` shape on every non-distance additive field: both readings still count, exactly as before."""
    others = [f for f in additive.ADDITIVE_SUM_FIELDS if f != DIST]
    assert sorted(others) == ["active_calories", "basal_calories", "flights_climbed", "steps"]
    readings = {COMBINED: {_stamp(0, 17): 5.0, _stamp(0, 19): 7.0}, PHONE: {_stamp(0, 40): 3.0}}
    single = _single_delivery_day()
    wrong = [
        f
        for f in others
        if additive.day_value(f, readings, "") != 15.0 or additive.day_value(f, single, "") != _old_day_value(f, single, "")
    ]
    assert wrong == [], f"per-stamp rule changed for {wrong}"


# ── through the writer: the archive keeps every copy, the row counts the minute once ───────────────


class _NoSuchKey(Exception):
    pass


class _Exc:
    NoSuchKey = _NoSuchKey


class _ConflictOrExists(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3:
    exceptions = _Exc()

    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.puts = []

    def get_object(self, Bucket=None, Key=None, **_):
        if Key not in self.objects:
            raise _NoSuchKey(Key)
        body = self.objects[Key]
        return {"Body": io.BytesIO(body if isinstance(body, bytes) else body.encode()), "ETag": f'"{hash(body)}"'}

    def put_object(self, Bucket=None, Key=None, Body=None, IfNoneMatch=None, **_):
        if IfNoneMatch == "*" and Key in self.objects:
            raise _ConflictOrExists("PreconditionFailed")
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.encode() if isinstance(Body, str) else Body
        self.puts.append(Key)


def test_the_writer_archives_both_deliveries_and_counts_the_minute_once():
    s3 = FakeS3()
    first = {"units": "mi", "readings": {COMBINED: {_stamp(0, 17): 0.05, _stamp(1, 17): 0.04}}}
    second = {"units": "mi", "readings": {COMBINED: {_stamp(0, 19): 0.05, _stamp(1, 19): 0.04}}}
    assert additive.archive_and_sum(s3, BUCKET, DAY, DIST, first) == 0.09
    assert additive.archive_and_sum(s3, BUCKET, DAY, DIST, second) == 0.09
    stored = json.loads(s3.objects[raw_date_key("apple_health", DAY, sub=f"additive_{DIST}")])
    assert len(stored["readings"][COMBINED]) == 4, "capture-all: the archive keeps every copy"


# ── the integrity check stays one-sided against the collapsed writer ────────────────────────────────


def _dist_payload(stamps_qty, source=COMBINED):
    data = [{"date": ts, "qty": q, "source": source} for ts, q in stamps_qty]
    return {"data": {"metrics": [{"name": "walking_running_distance", "units": "mi", "data": data}]}}


def test_integrity_check_reads_distance_once_per_minute():
    payloads = [
        _dist_payload([(_stamp(0, 17), 0.05), (_stamp(1, 17), 0.04)]),
        _dist_payload([(_stamp(0, 19), 0.05), (_stamp(1, 19), 0.03)]),
    ]
    delivered = integ.delivered_day_values(payloads, [DAY])
    assert delivered[(DAY, DIST)] == pytest.approx(0.08), "smallest delivered quantity per minute: at or below the writer"
    archive = {COMBINED: {_stamp(0, 17): 0.05, _stamp(1, 17): 0.04, _stamp(0, 19): 0.05, _stamp(1, 19): 0.03}}
    stored = {(DAY, DIST): additive.day_value(DIST, archive, "mi")}
    assert integ.shortfall_counts(delivered, stored)["short"] == 0, "the fixed writer's value is not a shortfall"


def test_integrity_check_keeps_steps_per_stamp():
    payload = {
        "data": {
            "metrics": [
                {"name": "step_count", "units": "count", "data": [{"date": _stamp(0, s), "qty": 10, "source": COMBINED} for s in (17, 19)]}
            ]
        }
    }
    assert integ.delivered_day_values([payload], [DAY]) == {(DAY, "steps"): 20.0}


# ── the repair script ─────────────────────────────────────────────────────────────────────────────


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "hae_distance_minute_repair_4968", os.path.join(ROOT, "scripts", "hae_distance_minute_repair_4968.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


repair = _load_script()


class _CondFailed(Exception):
    pass


class FakeTable:
    """Applies update_item SETs; evaluates the repair's `#f = :old` condition."""

    def __init__(self, items):
        self.items = {it["sk"]: dict(it) for it in items}
        self.updates = []
        self.on_update = None

    def query(self, **_):
        return {"Items": [dict(v) for v in self.items.values()]}

    def get_item(self, Key=None, **_):
        it = self.items.get(Key["sk"])
        return {"Item": dict(it)} if it else {}

    def update_item(self, **kw):
        from botocore.exceptions import ClientError

        if self.on_update:
            self.on_update(self, kw)
        it = self.items.get(kw["Key"]["sk"])
        f = kw["ExpressionAttributeNames"]["#f"]
        if it is None or it.get(f) != kw["ExpressionAttributeValues"][":old"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "x"}}, "UpdateItem")
        it[f] = kw["ExpressionAttributeValues"][":new"]
        it[kw["ExpressionAttributeNames"]["#m"]] = kw["ExpressionAttributeValues"][":marker"]
        self.updates.append(kw)


DAYS = ("2026-11-23", "2026-11-24", "2026-11-25")
NOW = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)


def _world():
    objects, items = {}, []
    for i, day in enumerate(DAYS):
        if i < 2:  # two duplicated days
            readings = {COMBINED: {f"{day} 18:00:17 +0000": 0.05, f"{day} 18:00:19 +0000": 0.05, f"{day} 18:01:17 +0000": 0.03}}
            stored = Decimal("0.13")
        else:  # one clean day: one reading per minute, already correct
            readings = {COMBINED: {f"{day} 18:00:17 +0000": 0.05, f"{day} 18:01:17 +0000": 0.03}}
            stored = Decimal("0.08")
        objects[raw_date_key("apple_health", day, sub=f"additive_{DIST}")] = json.dumps({"units": "mi", "readings": readings})
        items.append({"pk": PK, "sk": f"DATE#{day}", DIST: stored, "steps": Decimal("1000")})
    return FakeS3(objects), FakeTable(items)


def _run(argv, s3, table):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = repair.main(argv, s3=s3, table=table, now=NOW)
    return rc, buf.getvalue()


def test_repair_dry_run_writes_nothing_and_prints_no_value(tmp_path):
    s3, table = _world()
    rc, out = _run(["--out", str(tmp_path)], s3, table)
    assert rc == 0 and table.updates == [] and s3.puts == []
    summary = json.loads(out[out.index("{") :])
    assert summary["range"] == ["2026-10-25", "2026-11-25"] and summary["rows_to_change"] == 2
    assert summary["actions"]["unchanged"] == 1 and summary["median_change_pct"] == pytest.approx(-38.5)
    assert "0.13" not in out and "0.08" not in out, "stdout carries counts and percentages only"
    rows = json.load(open(next(p for p in tmp_path.iterdir() if p.name.startswith("hae_distance_4968_dry-run"))))["rows"]
    by_day = {r["day"]: r for r in rows}
    assert by_day["2026-11-24"]["stored"] == "0.13" and by_day["2026-11-24"]["new"] == 0.08


def test_repair_recomputes_through_the_writer_function(tmp_path, monkeypatch):
    s3, table = _world()
    calls = []
    real = repair.additive.day_value
    monkeypatch.setattr(repair.additive, "day_value", lambda *a: calls.append(a[0]) or real(*a))
    _run(["--out", str(tmp_path), "--since", DAYS[0], "--until", DAYS[-1]], s3, table)
    assert calls == [DIST] * 3


def test_repair_refuses_an_out_dir_inside_the_repo(tmp_path):
    s3, table = _world()
    rc, _ = _run(["--out", os.path.join(ROOT, "tmp_4968_out")], s3, table)
    assert rc == 2 and not os.path.exists(os.path.join(ROOT, "tmp_4968_out"))


def test_repair_apply_backs_up_then_writes_one_field_with_a_marker(tmp_path):
    s3, table = _world()
    order = []
    table.on_update = lambda t, kw: order.append(("update", any(k.startswith(repair.BACKUP_PREFIX) for k in s3.objects)))
    rc, out = _run(["--out", str(tmp_path), "--since", DAYS[0], "--until", DAYS[-1], "--apply"], s3, table)
    assert rc == 0
    assert order == [("update", True), ("update", True)], "the S3 backup exists before the first write"
    for kw in table.updates:
        assert kw["UpdateExpression"] == "SET #f = :new, #m = :marker"
        assert kw["ConditionExpression"] == "attribute_exists(sk) AND #f = :old"
        assert kw["ExpressionAttributeNames"] == {"#f": DIST, "#m": repair.MARKER}
    row = table.items[f"DATE#{DAYS[1]}"]
    assert row[DIST] == Decimal("0.08") and row["steps"] == Decimal("1000")
    assert row[repair.MARKER] == {"corrected_at": "2026-11-26T12:00:00Z", "previous": Decimal("0.13"), "rule": repair.RULE}
    assert repair.MARKER not in table.items[f"DATE#{DAYS[2]}"], "an unchanged row is not touched"
    backup_key = next(k for k in s3.objects if k.endswith("export.json"))
    backup = json.loads(s3.objects[backup_key])
    assert [r["sk"] for r in backup["rows"]] == [f"DATE#{DAYS[0]}", f"DATE#{DAYS[1]}"]
    assert backup["rows"][0]["pre_image"][DIST] == {"N": "0.13"}
    applied = json.loads(out[out.index("{") :])["applied"]
    assert applied["written"] == 2 and applied["verified"] == 2 and applied["refused"] == []
    rc, out = _run(["--out", str(tmp_path / "again"), "--since", DAYS[0], "--until", DAYS[-1]], s3, table)
    assert json.loads(out[out.index("{") :])["rows_to_change"] == 0, "a second run finds nothing to change"


def test_repair_apply_leaves_a_row_the_writer_moved_since(tmp_path):
    s3, table = _world()

    def _writer_races(t, kw):
        if kw["Key"]["sk"] == f"DATE#{DAYS[0]}":
            t.items[kw["Key"]["sk"]][DIST] = Decimal("0.09")

    table.on_update = _writer_races
    rc, out = _run(["--out", str(tmp_path), "--since", DAYS[0], "--until", DAYS[-1], "--apply"], s3, table)
    applied = json.loads(out[out.index("{") :])["applied"]
    assert applied["refused"] == [DAYS[0]] and applied["written"] == 1
    assert table.items[f"DATE#{DAYS[0]}"][DIST] == Decimal("0.09") and repair.MARKER not in table.items[f"DATE#{DAYS[0]}"]


def test_repair_apply_writes_nothing_when_the_backup_fails(tmp_path):
    s3, table = _world()

    def _denied(**_):
        raise RuntimeError("AccessDenied")

    s3.put_object = _denied
    rc, _ = _run(["--out", str(tmp_path), "--since", DAYS[0], "--until", DAYS[-1], "--apply"], s3, table)
    assert rc == 3 and table.updates == []


def test_repair_apply_writes_nothing_when_a_row_changed_since_the_plan(tmp_path, monkeypatch):
    s3, table = _world()
    real_get = table.get_item

    def _moved(Key=None, **kw):
        out = real_get(Key=Key, **kw)
        if kw.get("ConsistentRead") and out.get("Item"):
            out["Item"][DIST] = Decimal("0.5")
        return out

    table.get_item = _moved
    rc, _ = _run(["--out", str(tmp_path), "--since", DAYS[0], "--until", DAYS[-1], "--apply"], s3, table)
    assert rc == 3 and table.updates == [] and s3.puts == []
