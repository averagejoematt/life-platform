"""tests/test_apple_health_pct_scale_6683.py — every apple_health `*_pct` field is stored 0–100 (#6683).

Pins three things:
  1. the live writer (the HAE webhook) stores its percent quantities as percents, never rescaled, and every
     `*_pct` field it can produce has a scale rule in the migration's contract;
  2. the migration's per-row plan: which stored values are fractions, which are genuine small percents,
     which are ambiguous and left alone; conditional writes; idempotence;
  3. the acceptance check: it fails on a fraction-scaled partition and passes once the plan is applied.

Every value is synthetic (the repo is public). The HAE envelope (`name`/`units`/`data`, `date`/`qty`/`source`,
the date format) is the one tests/test_watch_metrics_registry_4970.py documents from the measured raw drops.
"""

import os
import re
import sys
from decimal import Decimal

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
sys.path.insert(0, os.path.join(_REPO, "deploy"))
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

import normalise_apple_health_pct_6683 as mig  # noqa: E402
from ingestion import health_auto_export_lambda as hae  # noqa: E402

PK = mig.PK
WATCH = "Matthew’s Apple Watch"
PHONE = "Matt 17"
D = Decimal


def _row(day, **fields):
    return {"pk": PK, "sk": f"DATE#{day}", **{k: (D(str(v)) if isinstance(v, (int, float)) else v) for k, v in fields.items()}}


def _m(name, units, data):
    return {"name": name, "units": units, "data": data}


# ── 1. The writer ────────────────────────────────────────────────────────────


def _hae_payload():
    """One UTC day (2026-03-10) of percent quantities as HAE sends them: "%" units, 0–100 values (synthetic)."""
    return [
        _m(
            "blood_oxygen_saturation",
            "%",
            [
                {"date": "2026-03-10 02:00:00 -0700", "qty": 95.0, "source": WATCH},
                {"date": "2026-03-10 03:00:00 -0700", "qty": 97.0, "source": WATCH},
            ],
        ),
        _m("walking_double_support_percentage", "%", [{"date": "2026-03-10 09:00:00 -0700", "qty": 30.0, "source": PHONE}]),
        # a genuine sub-1 percent: asymmetry is often below 1 % — it must be stored as it came, never x100
        _m(
            "walking_asymmetry_percentage",
            "%",
            [
                {"date": "2026-03-10 09:00:00 -0700", "qty": 0.4, "source": PHONE},
                {"date": "2026-03-10 10:00:00 -0700", "qty": 0.6, "source": PHONE},
            ],
        ),
        _m("apple_walking_steadiness", "%", [{"date": "2026-03-10 09:00:00 -0700", "qty": 80.0, "source": PHONE}]),
        # body fat is Withings' (SKIP_METRICS): the webhook never writes body_fat_pct
        _m("body_fat_percentage", "%", [{"date": "2026-03-10 07:00:00 -0700", "qty": 30.0, "source": "Withings"}]),
    ]


def test_hae_stores_percent_quantities_unscaled():
    daily, stamps, _audit = hae.process_generic_metrics(_hae_payload())
    day = daily["2026-03-10"]
    assert day["spo2_pct_apple"] == 96.0
    assert day["walking_double_support_pct"] == 30.0
    assert day["walking_asymmetry_pct"] == 0.5  # the mean of 0.4 and 0.6 — a percent, not rescaled
    assert day["walking_steadiness_pct"] == 80.0
    assert "body_fat_pct" not in day
    # the reading maps the merge averages over carry the same scale
    assert set(stamps["2026-03-10"]["walking_asymmetry_pct"].values()) == {0.4, 0.6}
    # and the stored row (with its reading map) is on the contract
    row = _row("2026-03-10", **day)
    row["_rd_walking_asymmetry_pct"] = {k: D(str(v)) for k, v in stamps["2026-03-10"]["walking_asymmetry_pct"].items()}
    assert mig.row_violations(row) == []


def _glucose_day():
    """Four synthetic CGM readings on one day: one above 140 mg/dL."""
    readings = [{"date": f"2026-03-10 0{h}:00:00 -0700", "qty": q} for h, q in ((1, 90.0), (2, 100.0), (3, 110.0), (4, 150.0))]
    agg, _readings = hae.process_blood_glucose(readings, "mg/dL")
    return agg["2026-03-10"]


def test_hae_computes_glucose_time_in_band_as_a_percent():
    day = _glucose_day()
    assert day["blood_glucose_time_above_140_pct"] == 25.0 and day["blood_glucose_time_in_range_pct"] == 100.0


def _hae_pct_fields():
    """Every `*_pct` field name the webhook can write: its METRIC_MAP targets + the CGM day's computed fields."""
    mapped = {cfg["field"] for cfg in hae.METRIC_MAP.values() if mig.is_pct_field(cfg["field"])}
    return mapped | {f for f in _glucose_day() if mig.is_pct_field(f)}


def test_every_pct_field_the_webhook_writes_has_a_scale_rule():
    fields = _hae_pct_fields()
    assert {"spo2_pct_apple", "walking_asymmetry_pct", "walking_double_support_pct", "blood_glucose_time_in_range_pct"} <= fields
    unclassified = sorted(f for f in fields if f not in mig.SCALE_RULES)
    assert not unclassified, f"a new *_pct field needs a scale rule in deploy/normalise_apple_health_pct_6683.py: {unclassified}"


# ── 2. The plan ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "fields, expected",
    [
        ({"spo2_pct": 0.95}, {"spo2_pct": D("95")}),
        ({"body_fat_pct": 0.3}, {"body_fat_pct": D("30")}),
        ({"walking_steadiness_pct": 1.0}, {"walking_steadiness_pct": D("100")}),
        ({"spo2_pct_apple": 96.0}, {}),  # already a percent
        ({"spo2_pct": 0}, {}),  # zero is the same on both scales
        # asymmetry beside a fraction double-support: the export path's row — both scaled together
        (
            {"walking_asymmetry_pct": 0.02, "walking_double_support_pct": 0.3},
            {"walking_asymmetry_pct": D("2"), "walking_double_support_pct": D("30")},
        ),
        # asymmetry beside a percent double-support: a genuine sub-1 percent, left alone
        ({"walking_asymmetry_pct": 0.5, "walking_double_support_pct": 30.0}, {}),
        ({"walking_asymmetry_pct": 3.0, "walking_double_support_pct": 0.3}, {"walking_double_support_pct": D("30")}),
        # the CGM time-in-band fields are computed x100 by every writer: a small value is a small percent
        ({"blood_glucose_time_above_140_pct": 0.7}, {}),
    ],
)
def test_plan_row(fields, expected):
    changes, ambiguous = mig.plan_row(_row("2026-01-01", **fields))
    assert {f: new for f, (_old, new) in changes.items()} == expected
    assert all(old == D(str(fields[f])) for f, (old, _new) in changes.items())
    assert ambiguous == []


def test_webhook_written_asymmetry_is_never_touched():
    row = _row("2026-01-01", walking_asymmetry_pct=0.5, walking_double_support_pct=0.3)
    row["_rd_walking_asymmetry_pct"] = {"2026-01-01 09:00:00 -0800": D("0.5")}
    changes, ambiguous = mig.plan_row(row)
    assert set(changes) == {"walking_double_support_pct"} and ambiguous == []


@pytest.mark.parametrize(
    "fields, field",
    [
        ({"walking_asymmetry_pct": 0.5}, "walking_asymmetry_pct"),  # no partner: cannot say which scale
        ({"spo2_pct": 0.005}, "spo2_pct"),  # implausible on either scale
    ],
)
def test_ambiguous_values_are_reported_never_written(fields, field):
    changes, ambiguous = mig.plan_row(_row("2026-01-01", **fields))
    assert changes == {} and ambiguous == [field]
    assert (field, "ambiguous scale") in mig.row_violations(_row("2026-01-01", **fields))


def _apply_in_memory(items):
    out = []
    for item in items:
        changes, _ = mig.plan_row(item)
        out.append({**item, **{f: new for f, (_old, new) in changes.items()}})
    return out


def _fraction_partition():
    return [
        _row("2016-05-01", body_fat_pct=0.3),
        _row("2022-04-01", spo2_pct=0.95, walking_double_support_pct=0.3, walking_asymmetry_pct=0.02, walking_steadiness_pct=0.9),
        _row("2022-04-02", walking_double_support_pct=0.25, walking_asymmetry_pct=0),
        _row("2025-12-10", spo2_pct_apple=96.0, walking_double_support_pct=30.0, walking_asymmetry_pct=0.5),
        _row("2025-12-11", blood_glucose_time_in_range_pct=90.0, blood_glucose_time_above_140_pct=0.5),
        {"pk": PK, "sk": "DATATYPE_LIVENESS", "note": "a singleton row with no percent field"},
    ]


def test_plan_is_idempotent():
    once = _apply_in_memory(_fraction_partition())
    assert [mig.plan_row(item) for item in once] == [({}, [])] * len(once)
    assert _apply_in_memory(once) == once


# ── 3. The acceptance check ──────────────────────────────────────────────────


def test_check_fails_before_and_passes_after():
    before = mig.check(_fraction_partition())
    assert {f for f, reason in before if reason == "fraction-scaled"} == {
        "body_fat_pct",
        "spo2_pct",
        "walking_double_support_pct",
        "walking_asymmetry_pct",
        "walking_steadiness_pct",
    }
    assert not mig.check(_apply_in_memory(_fraction_partition()))


@pytest.mark.parametrize(
    "row, reason",
    [
        (_row("2026-01-01", spo2_pct_apple=101.0), "outside 0-100"),
        (_row("2026-01-01", new_thing_pct=50.0), "unclassified *_pct field (add it to SCALE_RULES with a rule)"),
        (_row("2026-01-01", spo2_pct="96"), "not a number"),
        ({**_row("2026-01-01"), "_rd_walking_asymmetry_pct": {"t": D("150")}}, "reading outside 0-100"),
    ],
)
def test_check_names_each_kind_of_violation(row, reason):
    assert reason in {r for _f, r in mig.row_violations(row)}


# ── The script: dry run, conditional writes, refusals ────────────────────────


class _ConditionalFailed(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class _FakeTable:
    """A partition in memory: query pages through it; update_item applies the SET only when the condition holds."""

    def __init__(self, items, page=2):
        self.items = {it["sk"]: dict(it) for it in items}
        self.page = page
        self.updates = []

    def query(self, **kw):
        keys = sorted(self.items)
        start = keys.index(kw["ExclusiveStartKey"]["sk"]) + 1 if "ExclusiveStartKey" in kw else 0
        chunk = keys[start : start + self.page]
        resp = {"Items": [dict(self.items[k]) for k in chunk]}
        if start + self.page < len(keys):
            resp["LastEvaluatedKey"] = {"pk": PK, "sk": chunk[-1]}
        return resp

    def update_item(self, **kw):
        self.updates.append(kw)
        row = self.items[kw["Key"]["sk"]]
        names, values = kw["ExpressionAttributeNames"], kw["ExpressionAttributeValues"]
        for cond in kw["ConditionExpression"].split(" AND "):
            m = re.fullmatch(r"attribute_not_exists\((#\w+)\)", cond)
            if m:
                ok = names[m.group(1)] not in row
            else:
                n, v = cond.split(" = ")
                ok = row.get(names[n]) == values[v]
            if not ok:
                raise _ConditionalFailed()
        for clause in kw["UpdateExpression"].removeprefix("SET ").split(", "):
            n, v = clause.split(" = ")
            row[names[n]] = values[v]


def test_dry_run_writes_nothing_and_reports_counts(capsys):
    table = _FakeTable(_fraction_partition())
    assert mig.main([], table=table) == 0
    out = capsys.readouterr().out
    assert table.updates == [] and "dry run — nothing written" in out
    assert re.search(r"walking_double_support_pct\s+3\s+2\s+0\s+fraction_impossible", out)
    assert "rows to write: 3" in out


def test_check_mode_exit_codes(capsys):
    assert mig.main(["--check"], table=_FakeTable(_fraction_partition())) == 1
    assert "CHECK FAIL" in capsys.readouterr().out
    assert mig.main(["--check"], table=_FakeTable(_apply_in_memory(_fraction_partition()))) == 0
    assert "CHECK PASS" in capsys.readouterr().out


def test_apply_writes_conditionally_then_passes_the_check(tmp_path, capsys):
    table = _FakeTable(_fraction_partition())
    undo = tmp_path / "undo.jsonl"
    assert mig.main(["--apply", "--undo-log", str(undo)], table=table) == 0
    assert len(table.updates) == 3
    out = capsys.readouterr().out
    assert "written 3 row(s); 0 changed since the read" in out and "CHECK PASS" in out
    assert len(undo.read_text().splitlines()) == 6  # one line per rescaled field, before the write
    upd = next(u for u in table.updates if u["Key"]["sk"] == "DATE#2022-04-01")
    assert "attribute_not_exists" in upd["ConditionExpression"]  # the webhook's reading map must still be absent
    assert upd["ConditionExpression"].count(" = ") == 4  # every rescaled field is conditioned on the value read
    # a second run plans nothing
    assert mig.main(["--apply", "--undo-log", str(undo)], table=table) == 0
    assert len(table.updates) == 3


def test_a_row_changed_since_the_read_is_skipped_not_overwritten(tmp_path, capsys):
    table = _FakeTable([_row("2022-04-01", spo2_pct=0.95)])
    stale = list(mig.iter_partition(table))
    table.items["DATE#2022-04-01"]["spo2_pct"] = D("97")  # a writer landed between the read and the write
    done = mig.apply(table, stale, str(tmp_path / "undo.jsonl"))
    assert done["changed_since_read"] == 1 and done["written"] == 0
    assert table.items["DATE#2022-04-01"]["spo2_pct"] == D("97")


def test_apply_refuses_without_an_undo_log_outside_the_repo(capsys):
    table = _FakeTable(_fraction_partition())
    assert mig.main(["--apply"], table=table) == 2
    assert mig.main(["--apply", "--undo-log", os.path.join(_REPO, "undo_6683.jsonl")], table=table) == 2
    assert table.updates == []
    assert not os.path.exists(os.path.join(_REPO, "undo_6683.jsonl"))


def test_the_script_installs_the_prod_write_guard_first():
    with open(mig.__file__, encoding="utf-8") as fh:
        main_block = fh.read().split('if __name__ == "__main__":', 1)[1]
    first = [line.strip() for line in main_block.splitlines() if line.strip()][:2]
    assert first[0].startswith("from lib.prod_write_guard import install_prod_write_guard")
    assert first[1] == "install_prod_write_guard()"
