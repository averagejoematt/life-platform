"""#6409 — the price table carries what the account is charged, and says what it is made of.

Until this issue `ai.bedrock_client.PRICES` held Anthropic's list price for every Claude row,
while the account is billed through the in-region / `us.` inference profiles at list + 10%.
The table is now three named things:

    LIST_PRICES       the model's list price (what a `global.` profile bills)
    PROFILE_PREMIUM   the 10% the `us.` profiles add, on the rows in PROFILE_PREMIUM_ROWS
    PRICES            list x premium: the pre-tax rate every consumer prices with

and tax is in none of them (the governor reads it from Cost Explorer's own "Tax" line).

What these tests hold:
  1. Both tables against a RECORDED read of the AWS Price List API
     (tests/fixtures/bedrock_pricing_6409/, public prices, read 2026-11-29): the `global`
     rows against LIST_PRICES, the `us_profile` rows against PRICES.
  2. PRICES == LIST_PRICES x premium, cell by cell, so neither literal can move alone.
  3. List price, premium and tax stay separately named; no row carries tax.
  4. The governor's AI estimate did not move: its buffer was restated as the margin alone,
     so (new price) x (new buffer) == (list price) x (the 1.15 it used before).
  5. The one synthesized value that DOES move — the token alarm's bar — is the dollar bar at
     the billed output rate.

The fixture is a file in the repo, read once; nothing here calls AWS or reads a clock.
"""

import json
import os
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(_ROOT, "lambdas"))
sys.path.insert(0, os.path.join(_ROOT, "scripts"))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_REGION", "us-west-2")

from ai import bedrock_client as bc  # noqa: E402
from operational import cost_governor_lambda as cg  # noqa: E402

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "bedrock_pricing_6409", "price_list_us-west-2_2026-11-29.json")
_LEGS = ("in", "out", "cache_read", "cache_write", "cache_write_1h")
_PER_MTOK = {"1M tokens": 1.0, "1K tokens": 1000.0}


def _fixture() -> dict:
    with open(_FIXTURE, encoding="utf-8") as f:
        return json.load(f)


def _usd_per_mtok(row: dict) -> float:
    return float(row["usd"]) * _PER_MTOK[row["unit"]]


def _billed_rate(list_rate: float, key: str) -> float:
    """List rate -> the pre-tax rate the account is charged on that row, to a millionth of a dollar."""
    return round(float(list_rate) * bc.profile_premium_for(key), 6)


# ── 1. Both tables against the recorded source ───────────────────────────────


def test_the_fixture_names_its_source_query_and_date():
    doc = _fixture()
    assert doc["source"] == "AWS Price List API"
    assert "aws pricing get-products" in doc["query"] and "regionCode,Value=us-west-2" in doc["query"]
    assert doc["read_on"] == "2026-11-29" and doc["region_code"] == "us-west-2"
    assert doc["rows"], "an empty fixture would pass every comparison below"
    # The registry cites the same read: a row re-verified later must move its date with a new fixture.
    for key in bc.PROFILE_PREMIUM_ROWS + ("titan",):
        assert bc.PRICE_PROVENANCE[key]["verified_on"] == doc["read_on"], key


def test_every_published_rate_matches_the_table_it_belongs_to():
    """`global` rows are the list price; `us_profile` rows are what this account pays.

    One test over every row, reporting every offender: a mistyped cell is named with the
    usage type AWS publishes it under."""
    offenders = []
    for row in _fixture()["rows"]:
        published = _usd_per_mtok(row)
        key, leg, scope = row["row"], row["leg"], row["scope"]
        expected = {
            "global": [("LIST_PRICES", bc.LIST_PRICES[key][leg])],
            "us_profile": [("PRICES", bc.PRICES[key][leg])],
            "in_region": [("LIST_PRICES", bc.LIST_PRICES[key][leg]), ("PRICES", bc.PRICES[key][leg])],
        }[scope]
        for table, ours in expected:
            if abs(ours - published) > 1e-9:
                offenders.append(f"{table}[{key!r}][{leg!r}] = {ours} but {row['model']} {row['usagetype']} publishes {published}")
    assert not offenders, "\n".join(offenders)


def test_the_fixture_covers_every_leg_of_every_premium_row_in_both_scopes():
    """Coverage, so a row cannot pass by being absent from the recorded read."""
    seen = {(r["row"], r["scope"], r["leg"]) for r in _fixture()["rows"]}
    missing = [
        (key, scope, leg)
        for key in bc.PROFILE_PREMIUM_ROWS
        for scope in ("global", "us_profile")
        for leg in _LEGS
        if (key, scope, leg) not in seen
    ]
    assert not missing, missing
    assert ("titan", "in_region", "in") in seen


def test_the_published_premium_is_the_named_premium_on_every_leg():
    """The 10% is read off the source, not assumed: us_profile / global, per model and leg."""
    by_cell: dict = {}
    for r in _fixture()["rows"]:
        by_cell.setdefault((r["model"], r["leg"]), {})[r["scope"]] = _usd_per_mtok(r)
    ratios = {cell: scopes["us_profile"] / scopes["global"] for cell, scopes in by_cell.items() if {"us_profile", "global"} <= set(scopes)}
    assert len(ratios) >= len(bc.PROFILE_PREMIUM_ROWS) * len(_LEGS)
    off = {cell: ratio for cell, ratio in ratios.items() if abs(ratio - bc.PROFILE_PREMIUM) > 1e-9}
    assert not off, off


# ── 2. The two literals cannot move apart ────────────────────────────────────


def test_prices_is_list_price_times_the_profile_premium_cell_by_cell():
    assert list(bc.PRICES) == list(bc.LIST_PRICES), "same rows in the same order (first-match consumers depend on the order)"
    offenders = []
    for key, list_row in bc.LIST_PRICES.items():
        assert set(bc.PRICES[key]) == set(list_row), key
        for leg, list_rate in list_row.items():
            want = _billed_rate(list_rate, key)
            if bc.PRICES[key][leg] != want:
                offenders.append(
                    f"PRICES[{key!r}][{leg!r}] = {bc.PRICES[key][leg]}, list {list_rate} x {bc.profile_premium_for(key)} = {want}"
                )
    assert not offenders, "\n".join(offenders)


def test_the_premium_applies_to_the_claude_rows_and_to_nothing_else():
    assert bc.PROFILE_PREMIUM == 1.10
    assert set(bc.PROFILE_PREMIUM_ROWS) <= set(bc.LIST_PRICES)
    for key in bc.LIST_PRICES:
        carries = key in bc.PROFILE_PREMIUM_ROWS
        assert bc.profile_premium_for(key) == (bc.PROFILE_PREMIUM if carries else 1.0), key
    # Every Claude name the platform can resolve goes through a us. profile, onto a premium row.
    for name, model_id in bc._MODEL_MAP.items():
        if "anthropic" in model_id:
            assert model_id.startswith("us."), f"{name} resolves to {model_id}: not a us. profile, so the premium would be wrong for it"
            assert bc.price_key_for(model_id) in bc.PROFILE_PREMIUM_ROWS, name
        else:
            assert bc.price_key_for(model_id) not in bc.PROFILE_PREMIUM_ROWS, name
    assert bc.price_key_for("amazon.titan-embed-text-v2:0") == "titan" and "titan" not in bc.PROFILE_PREMIUM_ROWS


def test_the_routed_models_meter_at_the_rates_on_the_bill():
    """Haiku 4.5, Sonnet 4.6 and Opus 4.6 as Cost Explorer shows them (UnblendedCost / UsageQuantity,
    October 2026): in, out, cache read, 5-minute cache write, per 1M tokens, before tax."""
    billed = {
        "us.anthropic.claude-haiku-4-5-20251001-v1:0": (1.10, 5.50, 0.11, 1.375),
        "us.anthropic.claude-sonnet-4-6": (3.30, 16.50, 0.33, 4.125),
        "us.anthropic.claude-opus-4-6-v1": (5.50, 27.50, 0.55, 6.875),
    }
    for model_id, rates in billed.items():
        for price in (bc._price_for(model_id), cg._price_for(model_id)):
            assert (price["in"], price["out"], price["cache_read"], price["cache_write"]) == rates, model_id
    assert bc.PRICES["sonnet"]["cache_write_1h"] == 6.60
    one_of_each = {
        "input_tokens": 1_000_000,
        "output_tokens": 1_000_000,
        "cache_read_input_tokens": 1_000_000,
        "cache_creation_input_tokens": 1_000_000,
    }
    assert bc.estimate_cost_usd(one_of_each, "us.anthropic.claude-haiku-4-5-20251001-v1:0") == pytest.approx(1.10 + 5.50 + 0.11 + 1.375)


# ── 3. List price, premium and tax stay separately named ─────────────────────


def test_list_price_premium_and_tax_are_three_separate_names():
    assert isinstance(bc.LIST_PRICES, dict) and isinstance(bc.PRICES, dict) and bc.LIST_PRICES is not bc.PRICES
    assert isinstance(bc.PROFILE_PREMIUM, float)
    assert bc.PRICES_INCLUDE_TAX is False
    assert "tax included" in cg.CEILING_BASIS and "before tax" in cg.AI_ESTIMATE_BASIS
    # The list price is still readable on its own: no premium has leaked into it.
    assert (bc.LIST_PRICES["haiku"]["in"], bc.LIST_PRICES["sonnet"]["in"], bc.LIST_PRICES["opus"]["in"]) == (1.00, 3.00, 5.00)


def test_no_row_is_a_tax_inclusive_rate():
    """The account's sales tax has run 10.2-10.4% of usage (Cost Explorer record types, Aug-Nov
    2026). A rate that had tax folded in would sit that far above list x premium; none does."""
    offenders = []
    for tax_rate in (0.10, 0.1028, 0.1035, 0.1043):
        for key, list_row in bc.LIST_PRICES.items():
            for leg, list_rate in list_row.items():
                if list_rate and abs(bc.PRICES[key][leg] - _billed_rate(list_rate, key) * (1 + tax_rate)) <= 1e-6:
                    offenders.append((key, leg, tax_rate))
    assert not offenders, offenders


def test_the_governor_reads_tax_from_cost_explorer_and_drops_only_the_bedrock_lines(monkeypatch):
    """Why tax must stay out of the price: the non-AI side already carries the "Tax" service
    line, which is the tax on the whole bill, inference included."""

    class _CE:
        def get_cost_and_usage(self, **kwargs):
            def group(service, amount):
                return {"Keys": [service], "Metrics": {"UnblendedCost": {"Amount": str(amount), "Unit": "USD"}}}

            return {
                "ResultsByTime": [
                    {
                        "TimePeriod": {"Start": "2026-03-01", "End": "2026-03-02"},
                        "Groups": [
                            group("Tax", 10.00),
                            group("AmazonCloudWatch", 3.00),
                            group("Claude Haiku 4.5 (Amazon Bedrock Edition)", 40.00),
                            group("Amazon Bedrock", 0.25),
                        ],
                    }
                ]
            }

    monkeypatch.setattr(cg, "_ce", _CE())
    from datetime import datetime, timezone

    series = cg._non_ai_daily_series(datetime(2026, 3, 1, tzinfo=timezone.utc), datetime(2026, 3, 2, tzinfo=timezone.utc))
    assert series == [("2026-03-01", 13.00)], "Tax and CloudWatch counted; both Bedrock lines left to the token estimate"


# ── 4. The governor's AI estimate did not move ───────────────────────────────


def test_the_buffer_is_the_margin_alone_and_the_product_is_unchanged():
    """1.15 over LIST price before; (1.15 / 1.10) over the profile price now. Keeping 1.15 on the
    corrected table would count the premium twice and move every tier ~10% of AI spend earlier."""
    assert cg.PROFILE_PREMIUM == bc.PROFILE_PREMIUM
    assert cg._AI_BUFFER_OVER_LIST_PRICE == 1.15
    assert cg._AI_SAFETY_BUFFER == pytest.approx(1.15 / 1.10)
    assert 1.0 < cg._AI_SAFETY_BUFFER < cg._AI_BUFFER_OVER_LIST_PRICE
    for key in bc.PROFILE_PREMIUM_ROWS:
        for leg in _LEGS:
            before = bc.LIST_PRICES[key][leg] * cg._AI_BUFFER_OVER_LIST_PRICE
            assert bc.PRICES[key][leg] * cg._AI_SAFETY_BUFFER == pytest.approx(before, rel=1e-9), (key, leg)


def test_ai_cost_for_a_month_of_tokens_reads_what_it_read_at_list_price(monkeypatch):
    """`_ai_cost` end to end on synthetic token counts: same dollars as list x 1.15."""
    tokens = {
        "us.anthropic.claude-haiku-4-5-20251001-v1:0": {
            "InputTokenCount": 30e6,
            "OutputTokenCount": 2e6,
            "CacheReadInputTokenCount": 15e6,
            "CacheWriteInputTokenCount": 1e6,
        },
        "us.anthropic.claude-sonnet-4-6": {
            "InputTokenCount": 18e6,
            "OutputTokenCount": 1.4e6,
            "CacheReadInputTokenCount": 0.9e6,
            "CacheWriteInputTokenCount": 0.6e6,
        },
    }
    monkeypatch.setattr(cg, "_list_bedrock_models", lambda: sorted(tokens))
    monkeypatch.setattr(cg, "_bedrock_metric_sum", lambda metric, model_id, start, now: tokens[model_id][metric])
    metric_leg = {
        "InputTokenCount": "in",
        "OutputTokenCount": "out",
        "CacheReadInputTokenCount": "cache_read",
        "CacheWriteInputTokenCount": "cache_write",
    }
    at_list = (
        sum(
            count * bc.LIST_PRICES[bc.price_key_for(m)][metric_leg[metric]]
            for m, counts in tokens.items()
            for metric, count in counts.items()
        )
        / 1e6
    )
    got = cg._ai_cost(None, None)
    assert got == pytest.approx(at_list * 1.15, rel=1e-9)
    # ...and the unbuffered figure the drift ratio divides is the pre-tax bill: list x premium.
    assert got / cg._AI_SAFETY_BUFFER == pytest.approx(at_list * bc.PROFILE_PREMIUM, rel=1e-9)


# ── 5. The synthesized value that does move ──────────────────────────────────


def test_the_token_alarm_bar_is_the_dollar_bar_at_the_billed_output_rate():
    """cdk synth reads PRICES through scripts/budget_ceilings. The routed output rate is the dearest
    routed model's billed rate: Opus 4.6 at $27.50 since the integrated weekly assessment routes it
    (#6419, merged 2026-11-30; Sonnet 4.6's $16.50 before), so the token bar is the same dollar bar in
    fewer tokens. The Budgets backstop amount and the ceiling do not read the price table at all."""
    import budget_ceilings

    assert "claude-opus-4-6" in budget_ceilings.routed_models()
    assert budget_ceilings.routed_output_usd_per_mtok() == bc.PRICES["opus"]["out"] == 27.50
    spend_bar = round(budget_ceilings.base_ceiling_usd() * budget_ceilings.narrowest_rung_fraction(), 2)
    assert int(round(spend_bar / budget_ceilings.routed_output_usd_per_mtok() * 1_000_000, -3)) == 834_000
    assert budget_ceilings.budget_amount_usd() == cg.MONTHLY_CEILING == 215.0
