"""tests/test_tape_chat_log_6473.py — #6473: a tape measurement logged from chat lands in the CSV writer's row."""

import json
import os
import sys
from decimal import Decimal

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, ROOT)
for k, v in {"AWS_REGION": "us-west-2", "AWS_DEFAULT_REGION": "us-west-2", "S3_BUCKET": "test-bucket", "USER_ID": "matthew"}.items():
    os.environ.setdefault(k, v)

from ingestion import measurements_ingestion_lambda as csvw  # noqa: E402

from mcp import tools_tape  # noqa: E402

PK = "USER#matthew#SOURCE#measurements"


class FakeTable:
    def __init__(self):
        self.items = {}

    def get_item(self, Key):
        it = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(it)} if it else {}

    def put_item(self, Item):
        self.items[(Item["pk"], Item["sk"])] = dict(Item)

    def query(self, **kw):
        return {"Items": [{"sk": sk} for (pk, sk) in self.items if pk == PK]}


def _setup(monkeypatch):
    t = FakeTable()
    monkeypatch.setattr(tools_tape, "table", t)
    monkeypatch.setattr(tools_tape, "pacific_today", lambda: "2026-12-11")
    return t


def test_chat_call_writes_the_row_the_csv_path_writes(monkeypatch):
    t = _setup(monkeypatch)
    out = tools_tape.tool_log_tape_measurement({"sites": {"waist_navel_in": 34.5, "waist_narrowest_in": 32.0}, "date": "2026-12-10"})
    assert out["stored"] and out["created"] and out["missing_required"] == []
    row = t.items[(PK, "DATE#2026-12-10")]
    assert row["waist_navel_in"] == Decimal("34.5") and isinstance(row["waist_navel_in"], Decimal)
    assert row["unit"] == "in" and row["measured_by"] == "unrecorded" and row["phase"]
    # the same derived fields the CSV path computes, from the same function
    assert row["trunk_sum_in"] == Decimal("66.5")
    assert row["waist_height_ratio"] == csvw._compute_derived({"waist_navel_in": Decimal("34.5")}, 69)["waist_height_ratio"]


def test_idempotent_and_merges_per_site(monkeypatch):
    t = _setup(monkeypatch)
    a = {"sites": {"waist_navel_in": 34.5, "waist_narrowest_in": 32.0}, "date": "2026-12-10"}
    tools_tape.tool_log_tape_measurement(a)
    first = dict(t.items[(PK, "DATE#2026-12-10")])
    tools_tape.tool_log_tape_measurement(a)
    again = t.items[(PK, "DATE#2026-12-10")]
    assert {k: v for k, v in again.items() if k != "ingested_at"} == {k: v for k, v in first.items() if k != "ingested_at"}
    tools_tape.tool_log_tape_measurement({"sites": {"hips_in": 38, "waist_navel_in": 34.0}, "date": "2026-12-10"})
    row = t.items[(PK, "DATE#2026-12-10")]
    assert row["hips_in"] == Decimal("38") and row["waist_navel_in"] == Decimal("34.0") and row["waist_narrowest_in"] == Decimal("32.0")
    assert len([k for k in t.items if k[0] == PK]) == 1


def test_readers_pick_it_up_unchanged(monkeypatch):
    from training.may_tracker import _tape_cadence, waist_section  # the existing readers the weekly check-in uses

    t = _setup(monkeypatch)
    rows = list(t.items.values())
    assert _tape_cadence(rows, "2026-12-13")["last_logged"] is None
    tools_tape.tool_log_tape_measurement({"sites": {"waist_navel_in": 34.5, "waist_narrowest_in": 32.0}, "date": "2026-12-10"})
    rows = list(t.items.values())
    assert _tape_cadence(rows, "2026-12-13")["last_logged"] == "2026-12-10"
    assert "34.5" in json.dumps(waist_section(rows, "2026-12-13"), default=str)


def test_rejects_bad_input_and_writes_nothing(monkeypatch):
    t = _setup(monkeypatch)
    for args in (
        {"sites": {}},
        {"sites": {"waist_in": 30}},
        {"sites": {"neck_in": -1}},
        {"sites": {"neck_in": 15}, "date": "2027-01-01"},
        {"sites": {"neck_in": True}},
    ):
        assert "error" in tools_tape.tool_log_tape_measurement(args)
    assert not t.items


def test_csv_path_unchanged():
    s = csvw._parse_csv("date,waist_navel_in,waist_narrowest_in\n2026-12-10,34.5,32.0\n")
    assert s[0]["waist_navel_in"] == Decimal("34.5") and s[0]["measured_by"] == "unrecorded"


def test_chat_row_has_the_same_fields_as_the_csv_row(monkeypatch):
    """The shape contract behind the #2847 seam decision: same keys as the CSV writer's item for the same session."""
    t = _setup(monkeypatch)
    tools_tape.tool_log_tape_measurement({"sites": {"waist_navel_in": 34.5, "waist_narrowest_in": 32.0}, "date": "2026-12-10"})
    chat = t.items[(PK, "DATE#2026-12-10")]
    sess = csvw._parse_csv("date,waist_navel_in,waist_narrowest_in\n2026-12-10,34.5,32.0\n")[0]
    derived = csvw._compute_derived({k: v for k, v in sess.items() if k in csvw.MEASUREMENT_FIELDS}, 69)
    expected = {"pk", "sk", "date", "unit", "session_number", "measured_by", "ingested_at", "source_file", "phase"}
    expected |= {k for k in sess if k in csvw.MEASUREMENT_FIELDS} | set(derived)
    assert set(chat) == expected
