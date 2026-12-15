"""#6670: get_daily_metrics(view="bed") — the owner's Eight Sleep night-level read.

Synthetic rows only (the repo is public). Pins: the view is field-selective (owner-only names come from
FIELD_TIERS, an unrelated row key never leaks), each night is labelled with the device that measured it
from the registry boundary, a missing field is absent rather than zero, and bad windows are refused.
"""

from __future__ import annotations

import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (REPO, os.path.join(REPO, "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from decimal import Decimal  # noqa: E402

from privacy.field_tiers import FIELD_TIERS  # noqa: E402

import mcp.tools_health as th  # noqa: E402

ROWS = [
    {
        "date": "2026-12-12",
        "sleep_score": Decimal("80"),
        "toss_turn_count": Decimal("30"),
        "bed_temp_c_avg": Decimal("31.5"),
        "snore_minutes": Decimal("0"),
        "some_unrelated_key": "leak",
    },
    {
        "date": "2026-12-13",
        "sleep_score": Decimal("75"),
        "toss_turn_count_omitted_reason": "sensor gap",
        "room_temp_c_min": Decimal("18.0"),
    },
    {"date": "2026-12-14", "sleep_score": Decimal("70")},
]


def _run(monkeypatch, args, rows=ROWS):
    seen = {}

    def fake_query(source, start, end, **kw):
        seen.update(source=source, start=start, end=end)
        return [dict(r) for r in rows]

    monkeypatch.setattr(th, "query_source", fake_query)
    return th.tool_get_daily_metrics({"view": "bed", **args}), seen


def test_bed_view_labels_device_and_selects_fields(monkeypatch):
    out, seen = _run(monkeypatch, {"start_date": "2026-12-12", "end_date": "2026-12-14"})
    assert seen == {"source": "eightsleep", "start": "2026-12-12", "end": "2026-12-14"}
    by = {n["date"]: n for n in out["nights"]}
    assert by["2026-12-12"]["device"] == "Pod 3"
    assert by["2026-12-13"]["device"] == "Pod 6"
    assert by["2026-12-14"]["device"] == "Pod 6"
    assert by["2026-12-12"]["bed_temp_c_avg"] == 31.5
    assert by["2026-12-12"]["snore_minutes"] == 0  # a measured zero is kept
    assert "some_unrelated_key" not in by["2026-12-12"]  # field-selective, never a row dump
    assert by["2026-12-13"]["toss_turn_count_omitted_reason"] == "sensor gap"
    assert "toss_turn_count" not in by["2026-12-13"]  # absent stays absent
    assert set(by["2026-12-14"]) == {"date", "device", "sleep_score"}
    assert out["nights_with_fuller_fields"] == 2
    assert out["device_boundaries"][0]["date"] == "2026-12-13"


def test_every_returned_extra_field_is_owner_only_or_context(monkeypatch):
    row = {"date": "2026-12-14", **{f: Decimal("1") for f in FIELD_TIERS["eightsleep"]}, "sleep_score": Decimal("1")}
    out, _ = _run(monkeypatch, {"start_date": "2026-12-14", "end_date": "2026-12-14"}, rows=[row])
    keys = set(out["nights"][0]) - {"date", "device"}
    assert keys == set(FIELD_TIERS["eightsleep"]) | {"sleep_score"}


def test_bed_view_refuses_bad_windows(monkeypatch):
    out, _ = _run(monkeypatch, {"start_date": "2026-12-14", "end_date": "2026-12-01"})
    assert "error" in out
    out, _ = _run(monkeypatch, {"start_date": "2026-01-01", "end_date": "2026-12-14"})
    assert "error" in out
    out, _ = _run(monkeypatch, {"start_date": "12/01/2026"})
    assert "error" in out


def test_bed_view_is_in_the_tool_schema():
    from mcp.registry import TOOLS

    enum = TOOLS["get_daily_metrics"]["schema"]["inputSchema"]["properties"]["view"]["enum"]
    assert "bed" in enum
