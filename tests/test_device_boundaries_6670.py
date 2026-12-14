"""#6670 — a hardware change inside one source is recorded once, in the registry.

The Eight Sleep Pod 3 → Pod 6 swap (first wake date 2026-12-13) changed the sensor
under an unchanged partition and schema. Trend readers must be able to ask which
device epoch a date belongs to instead of hand-stating the date.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas"))

from ingestion import source_registry as sr  # noqa: E402


def test_the_pod6_boundary_is_recorded():
    (b,) = sr.device_boundaries("eightsleep")
    assert b["date"] == "2026-12-13"
    assert (b["from_device"], b["to_device"]) == ("Pod 3", "Pod 6")


@pytest.mark.parametrize(
    "day,epoch",
    [("2026-12-12", None), ("2026-12-13", "2026-12-13"), ("2026-12-14", "2026-12-13"), ("2026-12-13T07:00:00Z", "2026-12-13")],
)
def test_device_epoch_start(day, epoch):
    assert sr.device_epoch_start("eightsleep", day) == epoch


def test_the_epoch_splits_at_the_boundary():
    e = sr.device_epoch_start
    assert e("eightsleep", "2026-12-13") == e("eightsleep", "2026-12-20")
    assert e("eightsleep", "2026-11-01") == e("eightsleep", "2026-12-12")
    assert e("eightsleep", "2026-12-12") != e("eightsleep", "2026-12-13")


def test_a_source_without_boundaries_is_one_epoch():
    assert sr.device_boundaries("whoop") == ()
    assert sr.device_epoch_start("whoop", "2030-01-01") is None
    assert sr.device_boundaries("no-such-source") == ()


def test_the_validator_rejects_malformed_boundaries(monkeypatch):
    bad = dict(sr.SOURCE_REGISTRY)
    bad["eightsleep"] = dict(
        bad["eightsleep"], device_boundaries=({"date": "12/13/2026", "from_device": "a", "to_device": "b", "evidence": "x"},)
    )
    monkeypatch.setattr(sr, "SOURCE_REGISTRY", bad)
    with pytest.raises(ValueError, match="ISO day"):
        sr._validate_device_boundaries()
    bad["eightsleep"] = dict(
        bad["eightsleep"],
        device_boundaries=(
            {"date": "2026-12-13", "from_device": "a", "to_device": "b", "evidence": "x"},
            {"date": "2026-12-01", "from_device": "b", "to_device": "c", "evidence": "x"},
        ),
    )
    with pytest.raises(ValueError, match="ascending"):
        sr._validate_device_boundaries()
