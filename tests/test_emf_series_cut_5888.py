"""tests/test_emf_series_cut_5888.py — #5888: `LifePlatform/Compute::RecordWritten` is ONE series.

It carried `Source` x `LambdaFunction` dimensions for a per-source graph nobody built: 21 live
series on 2026-12-09 against a census budget of 15, with no alarm, no dashboard widget and no
code reader (deploy/emf_namespace_ledger.py marks the namespace a retire-candidate). The emit
itself stays — it is what makes every compute Lambda a member of the producer census
(deploy/sentinel_producer_census.py) — so the cut is the dimensions, not the call.

Must-fail control: re-adding either dimension to `_emit_write_metric` reds the first test.
"""

import os
import sys

os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas"))

from common import compute_metadata  # noqa: E402


class _CW:
    def __init__(self):
        self.calls = []

    def put_metric_data(self, **kw):
        self.calls.append(kw)


def test_record_written_is_one_dimensionless_series(monkeypatch):
    cw = _CW()
    monkeypatch.setattr(compute_metadata, "_CW", cw)
    for source in ("character_sheet", "computed_metrics", "forecast"):
        compute_metadata._emit_write_metric(source)
    data = [m for call in cw.calls for m in call["MetricData"]]
    assert {call["Namespace"] for call in cw.calls} == {"LifePlatform/Compute"}
    assert [m["MetricName"] for m in data] == ["RecordWritten"] * 3
    dims = {tuple(sorted(d["Name"] for d in m.get("Dimensions", []))) for m in data}
    assert dims == {()}, f"RecordWritten must stay dimensionless (one series), got dimension sets {dims}"


def test_a_cloudwatch_outage_never_blocks_the_write(monkeypatch):
    class _Broken:
        def put_metric_data(self, **kw):
            raise RuntimeError("cloudwatch down")

    monkeypatch.setattr(compute_metadata, "_CW", _Broken())
    compute_metadata._emit_write_metric("character_sheet")  # must not raise
