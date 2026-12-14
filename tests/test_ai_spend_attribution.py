"""
tests/test_ai_spend_attribution.py — per-feature AI spend ranking (#808 · R22-COST-02).

Covers scripts/ai_spend_attribution.py with a fully stubbed CloudWatch client (no
AWS). Exercises the model back-solve, the window resolver, the month-end projection,
and one end-to-end main() render/JSON pass over canned metric data.

Run:  python3 -m pytest tests/test_ai_spend_attribution.py -v
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import ai_spend_attribution as asa  # noqa: E402

# ── model back-solve ─────────────────────────────────────────────────────────


def _tok(cost, i=0, o=0, cr=0, cw=0):
    return {"cost": cost, "in": i, "out": o, "cache_read": cr, "cache_write": cw}


def test_guess_model_haiku():
    # A datapoint written BEFORE #6409 was priced at list: 1M in @ $1 + 1M out @ $5 = $6.00 → haiku
    assert asa._guess_model(_tok(6.0, i=1_000_000, o=1_000_000)) == "haiku"


def test_guess_model_sonnet():
    # Before #6409, at list: 1M in @ $3 + 1M out @ $15 = $18.00 → sonnet
    assert asa._guess_model(_tok(18.0, i=1_000_000, o=1_000_000)) == "sonnet"


def test_guess_model_matches_the_billed_price_and_a_window_that_spans_the_change_6409():
    """Since #6409 the metric is priced at list x the 10% inference-profile premium, so the
    same tokens read $6.60 (haiku) and $19.80 (sonnet). A window that spans the change sums
    datapoints at both prices and lands between them; that is still one model, not "mixed"."""
    assert asa._guess_model(_tok(6.6, i=1_000_000, o=1_000_000)) == "haiku"
    assert asa._guess_model(_tok(19.8, i=1_000_000, o=1_000_000)) == "sonnet"
    assert asa._guess_model(_tok(6.3, i=1_000_000, o=1_000_000)) == "haiku"
    assert asa._guess_model(_tok(18.9, i=1_000_000, o=1_000_000)) == "sonnet"
    # ...and the band does not swallow a genuinely different price: 10% ABOVE the billed rate is no tier.
    assert asa._guess_model(_tok(7.3, i=1_000_000, o=1_000_000)) == "mixed"


def test_guess_model_mixed_when_no_tier_matches():
    # A cost that sits BETWEEN two tiers for the same tokens matches neither. The
    # ladder for 1M in + 1M out, from ai.bedrock_client.PRICES: haiku $6 · sonnet-5 $12
    # · sonnet $18 · opus-5-5 $24 · opus / opus-5 $30 · fable / fable-5-1 $60. This
    # test used $12 while that was a gap; #4275 added Sonnet 5, whose 1M/1M price IS
    # exactly $12, so `_guess_model` correctly answered "sonnet-5" and the premise, not
    # the function, was wrong. $9 is 50% off haiku and 25% off sonnet-5 — far outside
    # _MODEL_MATCH_TOL (2%) — and no row prices 1M/1M anywhere near it. (#6409: those
    # are the LIST figures; at the billed rates the ladder reads $6.60 · $13.20 · $19.80 …
    # and $9 is still 27% from the nearest edge of any tier's list-to-billed band.)
    ladder = sorted(asa.estimate_cost_usd({"input_tokens": 1_000_000, "output_tokens": 1_000_000}, k) for k in asa._PRICES)
    assert all(abs(9.0 - c) / 9.0 > asa._MODEL_MATCH_TOL for c in ladder), f"$9 now sits on a tier: {ladder}"
    assert asa._guess_model(_tok(9.0, i=1_000_000, o=1_000_000)) == "mixed"


def test_guess_model_no_signal():
    assert asa._guess_model(_tok(0.0)) == "-"
    assert asa._guess_model(_tok(5.0, i=0, o=0)) == "-"


# ── month-end projection ─────────────────────────────────────────────────────


def test_project_full_past_month_no_scaling():
    # A full June window (elapsed >= days_in_month) → factor clamped to 1.0.
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert asa._project(10.0, start, end) == pytest.approx(10.0)


def test_project_partial_month_scales_up():
    # 10 days into a 30-day month → ×3.
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 6, 11, tzinfo=timezone.utc)
    assert asa._project(10.0, start, end) == pytest.approx(30.0, rel=1e-3)


# ── window resolver ──────────────────────────────────────────────────────────


class _Args:
    def __init__(self, month=None, days=None):
        self.month = month
        self.days = days


def test_window_month():
    start, end, label = asa._window(_Args(month="2026-06"))
    assert start == datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert "2026-06" in label


def test_window_days():
    start, end, label = asa._window(_Args(days=7))
    assert (end - start).days == 7
    assert "trailing 7d" in label


def test_window_default_is_month_to_date():
    start, end, label = asa._window(_Args())
    assert start.day == 1
    assert "month-to-date" in label


# ── GetMetricData period (#1335) ─────────────────────────────────────────────
#
# CloudWatch rejects any Period that isn't a multiple of 60. Now-anchored windows
# (MTD, --days, a partial --month clipped to `now`) almost never are, so the raw
# `int(total_seconds())` formula crashed every default invocation.

# Arbitrary now-anchored instants with odd seconds/microseconds — none of these
# produce a window length that is already a multiple of 60.
_ARBITRARY_NOWS = [
    datetime(2026, 7, 18, 17, 23, 41, 123456, tzinfo=timezone.utc),
    datetime(2026, 2, 1, 0, 0, 7, tzinfo=timezone.utc),
    datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc),
]


@pytest.mark.parametrize("now", _ARBITRARY_NOWS)
def test_metric_period_multiple_of_60_for_mtd_window(now):
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    period = asa._metric_period(start, now)
    assert period % 60 == 0
    # one-bucket contract: the period must cover the whole window
    assert period >= (now - start).total_seconds()


@pytest.mark.parametrize("now", _ARBITRARY_NOWS)
@pytest.mark.parametrize("offset_s", [1, 41, 3599, 86399])
def test_metric_period_multiple_of_60_for_arbitrary_trailing_windows(now, offset_s):
    start = now - timedelta(days=9, seconds=offset_s)
    period = asa._metric_period(start, now)
    assert period % 60 == 0
    assert period >= (now - start).total_seconds()


def test_metric_period_exact_multiple_unchanged():
    # A completed --month window (whole days) is already a multiple of 60 — keep it.
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert asa._metric_period(start, end) == 30 * 86400


def test_metric_period_rounds_up_never_down():
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert asa._metric_period(start, start + timedelta(seconds=61)) == 3600
    assert asa._metric_period(start, start + timedelta(seconds=3601)) == 7200


def test_metric_period_floor_for_degenerate_windows():
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert asa._metric_period(start, start) == 3600
    assert asa._metric_period(start, start + timedelta(seconds=5)) == 3600


def test_metric_period_is_a_multiple_of_the_coarsest_retention_resolution():
    """#5136: a Period that is a multiple of 60 but not of 300 (data 15-63 days old) or
    3600 (older) does not error — CloudWatch silently returns only the recent datapoints.
    The October 2026 run lost $30.72 of the `unknown` row and half the AWS/Bedrock total
    that way. NEGATIVE CONTROL: reverting the rounding to 60 turns this red (verified).
    One test over every window, reporting all offenders (one census gate, not twelve)."""
    offenders = []
    for now in _ARBITRARY_NOWS:
        for offset_s in (1, 41, 3599, 86399):
            start = now - timedelta(days=40, seconds=offset_s)
            period = asa._metric_period(start, now)
            if period % 3600 or period < (now - start).total_seconds():
                offenders.append((now.isoformat(), offset_s, period))
    assert not offenders, offenders


# ── stubbed CloudWatch end-to-end ────────────────────────────────────────────


class _FakePaginator:
    def __init__(self, pages):
        self._pages = pages

    def paginate(self, **kwargs):
        yield from self._pages


class _FakeCW:
    """Minimal CloudWatch stub: two features (one haiku, one sonnet) in
    LifePlatform/AI, plus one ModelId in AWS/Bedrock for the footer."""

    def get_paginator(self, op):
        if op == "list_metrics":
            return self  # dispatch in paginate via the last Namespace seen
        if op == "get_metric_data":
            return self
        raise AssertionError(op)

    # list_metrics + get_metric_data both route through paginate; branch on kwargs.
    def paginate(self, **kwargs):
        ns = kwargs.get("Namespace")
        if ns == asa.NAMESPACE:  # list_metrics for features
            yield {
                "Metrics": [
                    {"Dimensions": [{"Name": "LambdaFunction", "Value": "haiku-feat"}]},
                    {"Dimensions": [{"Name": "LambdaFunction", "Value": "sonnet-feat"}]},
                ]
            }
            return
        if ns == "AWS/Bedrock":  # list_metrics for ModelIds
            yield {"Metrics": [{"Dimensions": [{"Name": "ModelId", "Value": "us.anthropic.claude-haiku-4-5"}]}]}
            return
        # get_metric_data (no Namespace kwarg — has MetricDataQueries)
        queries = kwargs["MetricDataQueries"]
        results = []
        for q in queries:
            metric = q["MetricStat"]["Metric"]
            name = metric["MetricName"]
            dims = {d["Name"]: d["Value"] for d in metric.get("Dimensions", [])}
            feat = dims.get("LambdaFunction")  # None for AWS/Bedrock ModelId queries
            results.append({"Id": q["Id"], "Values": [self._value(name, feat)]})
        yield {"MetricDataResults": results}

    @staticmethod
    def _value(name, feat):
        # per-feature LifePlatform/AI values
        if feat == "haiku-feat":
            return {
                "EstimatedCostUSD": 6.0,  # 1M in @1 + 1M out @5
                "AnthropicInputTokens": 1_000_000,
                "AnthropicOutputTokens": 1_000_000,
                "AnthropicCacheReadTokens": 0,
                "AnthropicCacheWriteTokens": 0,
            }.get(name, 0.0)
        if feat == "sonnet-feat":
            return {
                "EstimatedCostUSD": 18.0,  # 1M in @3 + 1M out @15
                "AnthropicInputTokens": 1_000_000,
                "AnthropicOutputTokens": 1_000_000,
                "AnthropicCacheReadTokens": 0,
                "AnthropicCacheWriteTokens": 0,
            }.get(name, 0.0)
        # AWS/Bedrock authoritative (feat is None; keyed on metric name)
        return {
            "InputTokenCount": 5_000_000,
            "OutputTokenCount": 1_000_000,
            "CacheReadInputTokenCount": 0,
            "CacheWriteInputTokenCount": 0,
        }.get(name, 0.0)


def test_list_and_fetch(monkeypatch):
    cw = _FakeCW()
    feats = asa._list_features(cw)
    assert feats == ["haiku-feat", "sonnet-feat"]
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    totals = asa._fetch(cw, feats, start, end)
    assert totals["haiku-feat"]["cost"] == pytest.approx(6.0)
    assert totals["sonnet-feat"]["out"] == pytest.approx(1_000_000)


def test_main_json_end_to_end(monkeypatch, capsys):
    monkeypatch.setattr(asa, "_cw", lambda: _FakeCW())
    rc = asa.main(["--month", "2026-06", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    feats = {f["feature"]: f for f in out["features"]}
    # ranked by cost desc: sonnet-feat ($18) before haiku-feat ($6)
    assert out["features"][0]["feature"] == "sonnet-feat"
    assert feats["haiku-feat"]["model"] == "haiku"
    assert feats["sonnet-feat"]["model"] == "sonnet"
    # authoritative footer: haiku ModelId → 5M in @ $1.10 + 1M out @ $5.50 = $11 — AWS's own token
    # counts at the price the account is charged (#6409; $10 at list until then). The per-feature
    # dollars above are the fake's RECORDED metric, written at list, and still back-solve.
    assert out["by_model_authoritative"]["haiku"] == pytest.approx(11.0)


def test_main_table_renders(monkeypatch, capsys):
    monkeypatch.setattr(asa, "_cw", lambda: _FakeCW())
    rc = asa.main(["--month", "2026-06"])
    assert rc == 0
    text = capsys.readouterr().out
    assert "Per-feature AI spend" in text
    assert "haiku-feat" in text
    assert "Authoritative per-model" in text
