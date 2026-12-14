"""
cost_governor_lambda.py — near-real-time AWS spend estimator + budget-tier setter.

Why this exists: AWS Bedrock cost lags 24-48h in Cost Explorer / AWS Budgets,
so budgets alone can't enforce a hard monthly ceiling. This Lambda estimates
month-to-date total spend in near-real-time and projects month-end, then writes
a "budget tier" to SSM that the AI features read (budget_guard.py) to degrade
gracefully. The hard stop lives in bedrock_client.invoke() (Tier 3). AWS Budgets
is the lagged secondary backstop + notice.

Estimate = non-AI (Cost Explorer, all services EXCEPT Bedrock, month-to-date)
         + AI    (AWS/Bedrock per-model token metrics × Bedrock prices, ×buffer)

CALLER-CLASS ATTRIBUTION (#2892, epic #2801). Month-to-date spend — the actual
money, the thing the ceiling is about — is TOTAL, unchanged, and remains what
bounds the tier (`_decide_tier` caps the tier at what actual mtd justifies, so a
dev spike still counts in full the moment it is billed). What changed is the
FORWARD extrapolation: the projection multiplies a trailing daily rate by the
days remaining, and only spend that will recur belongs in that multiplication.
`bedrock_client.invoke()` now stamps a `CallerClass` dimension on
LifePlatform/AI::EstimatedCostUSD (prod-cron | ci | dev-session | remediation,
derived from the execution context, not self-reported); this Lambda reads that
split, applies the prod-class SHARE to the authoritative AWS/Bedrock trailing
figure, and projects on that — reporting the excluded remainder as its own
breakdown line (dev-session only since #4652; `ci` joined the projection). Before #2892 a single dev session ($18.33 on 2026-08-10 against
a ~$1.9/day steady state) extrapolated into a permanent run-rate change and
tripped tiers. Fail-closed: with no CallerClass datapoints (nothing redeployed
yet, or CloudWatch unreadable) the share is None and the arithmetic is
bit-identical to the pre-#2892 projection. See PROJECTED_CALLER_CLASSES.

Tiers (projected month-end total vs the EFFECTIVE ceiling — the base/surge pair
in force today is whatever _active_ceilings() returns; see MONTHLY_CEILING and
SURGE_CEILING_USD for the current values and their derivation). The tier bands
are fixed FRACTIONS of the ceiling (≈73%/87%/97%, the original $75 calibration
in _TIER_THRESHOLDS, scaled by _tier_for):
  0 Normal    < 73% of ceiling
  1 Caution   73–87%            → pause internal/dev AI (ensemble, chronicle editor,
                                  coherence-semantic)
  2 Restrict  87–97%            → + pause reader narratives (coach commentary,
                                  State of Matthew, Panel podcast)
  3 Hard stop ≥ 97% of ceiling  → + pause the ask endpoints
                                  (/api/ask, /api/board_ask), daily-brief AI and
                                  the weekly chronicle (#6664); brief goes data-only
(NO dollar figures here, deliberately. This block carried the $85-base table for
two amendments after the base left $85, and separately claimed a base and surge
pair that were both wrong — a hardcoded ceiling figure in a docstring is exactly
what check_doc_facts exists to catch, and module-docstring prose is the one place
it cannot see. The bands are fractions: read the dollars off the constants, or off
/life-platform/budget-breakdown for what is actually in force.)
(Bands are the audience-ordered ADR-125 ladder — the authority is
budget_guard._FEATURE_CUTOFF, which these labels must mirror; tests/
test_budget_guard_ladder.py pins them in lockstep.)

Runs every 8h (cron(0 0/8 * * ? *)). Sets SSM /life-platform/budget-tier
(default 0). Alerts on change.
Also persists the projection breakdown (mtd/projected/ai+non-ai daily burn) to
SSM /life-platform/budget-breakdown every enforcement run so the daily brief can
render a one-line headroom readout (#822 — a dev sprint alone can trip the tier).
Publishes month-to-date dev-session spend (`DevSessionSpendMTD`, #5135) for the
dev-session envelope's alarm; that envelope is enforced on the laptop, not here.
Auto-resets to 0 at month rollover (estimate is month-to-date).

SURGE MODE (ADR-133, #739): the base ceiling is calibrated for near-zero reader
traffic. Real reader arrival (e.g. a Reddit hit) would auto-outage the reader
AI at the moment of success. When the traffic digest's trailing 7-day unique
visitor count (LifePlatform/Traffic::UniqueVisitors7d, emitted weekly by
traffic_digest_lambda) crosses SURGE_UNIQUES_THRESHOLD, the effective monthly
ceiling floats from the base to the surge ceiling — the pair in effect today
comes from _active_ceilings (module defaults, unless a dated window is running;
see _TEMP_CEILING_WINDOW), and surge is floored at the base so it can never
tighten the guard. See _effective_ceiling. (Values deliberately not restated
here; this line carried the retired $115/$135 window pair for two amendments.)
Tier thresholds scale proportionally with whatever ceiling is in effect (see
_tier_for). Surge is a pure function of reader traffic, never of spend — so a
dev-caused spend spike can NOT trigger it (isolates cause from effect, per
ADR-125's audience-based degradation ladder). Surge state is persisted to SSM
/life-platform/surge-active (for edge-triggered alerting) and reflected in the
budget-breakdown JSON so the daily brief's headroom line can say so.

IAM: ce:GetCostAndUsage, cloudwatch:GetMetricData, cloudwatch:PutMetricData,
     ssm:GetParameter, ssm:PutParameter, sns:Publish.
Schedule: every 8h (EventBridge — cron(0 0/8 * * ? *)).

#2116 (completes #1961): every run also publishes
LifePlatform/AI::TokenAlarmGenesisWindowActive — a 1/0 gauge derived from
`common/token_alarm_window.py`'s stamped genesis rebuild window. This Lambda's
existing 8h cron is the "periodic gauge metric... from existing machinery, no
new cron" the story calls for. `cdk/stacks/monitoring_stack.py` gates the raw
`ai-tokens-platform-daily-total` alarm's urgent-topic SNS action behind a
composite alarm keyed on this gauge, closing #1961's residual gap (the direct
human EmailSubscription had no window awareness even after #2114 fixed the
automated-triage path). See that module's docstring for the full rationale.
"""

import calendar
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone

import boto3

try:
    from common.platform_logger import get_logger

    logger = get_logger("cost-governor")
except ImportError:
    logger = logging.getLogger("cost-governor")
    logger.setLevel(logging.INFO)

from common.ops_digest import enqueue_digest_line  # #5821: a non-cutoff tier change is a digest line
from common.token_alarm_window import is_within_token_alarm_window

# #3554: the premise guard on the word "episodic" — rule, bar and measurement.
from operational import cost_governor_surge, episodic_premise as _episodic
from operational.cost_governor_surge import (  # noqa: F401 — the historic addresses
    SURGE_BASELINE_MIN_READINGS,
    SURGE_BASELINE_WEEKS,
    SURGE_DISENGAGE_RATIO,
    SURGE_FLIPS_30D_ALARM,
    SURGE_SIGMA_K,
    SURGE_UNIQUES_THRESHOLD,
    decode_surge_state,
    encode_surge_state,
    held_by_note,
    surge_threshold_from_baseline,
)

try:
    from ai.bedrock_client import CALLER_CLASS_DIMENSION, CALLER_CLASSES, PRICES as _BEDROCK_PRICES, PROFILE_PREMIUM
except ImportError:  # pragma: no cover - packaging drift; the class split degrades to "no signal"
    CALLER_CLASS_DIMENSION = "CallerClass"
    CALLER_CLASSES = ("prod-cron", "ci", "dev-session", "remediation")
    # #2883: the degraded-packaging copy. tests/test_price_registry_lockstep_2883.py
    # AST-parses this literal and asserts it equals ai.bedrock_client.PRICES, so the
    # fallback cannot become the second hand-maintained table this issue was caused by.
    PROFILE_PREMIUM = 1.10  # #6409: lockstep-tested against ai.bedrock_client.PROFILE_PREMIUM
    _BEDROCK_PRICES = {
        "fable-5-1": {"in": 11.00, "out": 55.00, "cache_read": 0.275, "cache_write": 13.75, "cache_write_1h": 22.00},
        "opus-5-5": {"in": 4.40, "out": 22.00, "cache_read": 0.22, "cache_write": 5.50, "cache_write_1h": 8.80},
        "opus-5": {"in": 5.50, "out": 27.50, "cache_read": 0.55, "cache_write": 6.875, "cache_write_1h": 11.00},
        "haiku-5-5": {"in": 0.11, "out": 0.55, "cache_read": 0.011, "cache_write": 0.1375, "cache_write_1h": 0.22},
        "sonnet-5-5": {"in": 2.20, "out": 11.00, "cache_read": 0.11, "cache_write": 2.75, "cache_write_1h": 4.40},
        "sonnet-5": {"in": 2.20, "out": 11.00, "cache_read": 0.22, "cache_write": 2.75, "cache_write_1h": 4.40},
        "fable": {"in": 11.00, "out": 55.00, "cache_read": 1.10, "cache_write": 13.75, "cache_write_1h": 22.00},
        "opus": {"in": 5.50, "out": 27.50, "cache_read": 0.55, "cache_write": 6.875, "cache_write_1h": 11.00},
        "sonnet": {"in": 3.30, "out": 16.50, "cache_read": 0.33, "cache_write": 4.125, "cache_write_1h": 6.60},
        "haiku": {"in": 1.10, "out": 5.50, "cache_read": 0.11, "cache_write": 1.375, "cache_write_1h": 2.20},
        "titan": {"in": 0.02, "out": 0.00, "cache_read": 0.00, "cache_write": 0.00, "cache_write_1h": 0.00},
        "gpt-oss-120b": {"in": 0.15, "out": 0.60, "cache_read": 0.00, "cache_write": 0.00, "cache_write_1h": 0.00},
        "gpt-oss-20b": {"in": 0.07, "out": 0.30, "cache_read": 0.00, "cache_write": 0.00, "cache_write_1h": 0.00},
        "qwen3-32b": {"in": 0.15, "out": 0.60, "cache_read": 0.00, "cache_write": 0.00, "cache_write_1h": 0.00},
        "nova-micro": {"in": 0.035, "out": 0.14, "cache_read": 0.00, "cache_write": 0.00, "cache_write_1h": 0.00},
    }

# ── #2892: which caller classes the month-end projection extrapolates ────────
# The projection multiplies a trailing daily rate by the days REMAINING in the
# month, so the only spend that belongs in it is spend that will actually recur.
#   • prod-cron   — EventBridge-scheduled Lambdas. Recurs by definition.
#   • remediation — the Mon/Wed/Fri remediation-agent cron. Also calendar-driven,
#                   so its trailing rate genuinely repeats; excluding a real
#                   recurring cost would systematically UNDER-project, which is
#                   the opposite of what this guard is for.
#   • ci          — GitHub Actions. JOINED THE PROJECTION 2026-10-04 (#4652). It was
#                   excluded as "tracks merge cadence, which tracks a human's session",
#                   and the #3554 premise guard then measured that claim false on every
#                   run it ever made: 12 of 12 days when filed, 30 of 30 on 2026-10-05.
#                   The class is two things — scheduled workflows (the daily reader-truth
#                   pass, the Sunday full-surface vision pass: a calendar, like prod-cron)
#                   and per-deploy judges that ran on 25 of the same 30 days. Neither half
#                   bills like a person, so the class is projected whole. Splitting it
#                   would need a fifth CallerClass and would leave BOTH halves over the
#                   25/30 bar; leaving it out under-projected by its full run-rate, which
#                   is the opposite of what this guard is for (same reason as remediation).
#   • dev-session — a laptop or an MCP session. The $18.33 on 2026-08-10.
# dev-session is the one EPISODIC class: its trailing rate says what a human did last
# week, not what the calendar will do next week (10 billing days of 30 on 2026-10-05).
# It is still fully counted in ACTUAL month-to-date spend — see _decide_tier: the tier
# is bounded by actual mtd, so this changes only the FORWARD extrapolation, never the
# money already spent. The premise guard keeps measuring it: a dev-session that starts
# billing 25 days in 30 will be named in `episodic_premise_violations` the same way.
PROJECTED_CALLER_CLASSES = ("prod-cron", "remediation", "ci")
EPISODIC_CALLER_CLASSES = ("dev-session",)

REGION = os.environ.get("AWS_REGION", "us-west-2")
ACCT = os.environ.get("CDK_ACCOUNT", "205930651321")
SSM_TIER_PARAM = os.environ.get("BUDGET_TIER_PARAM", "/life-platform/budget-tier")
# R22-COST-05 (#822): the tier alone tells you WHAT changed, not WHY there's no
# headroom left. Only the tier survived each run (SSM); the projection/burn-rate
# breakdown that produced it was logged and thrown away. Persisting it lets the
# daily brief surface a one-line "a dev sprint alone can trip this" fact (see
# budget_guard.read_breakdown / format_headroom_line, the consumer side).
SSM_BREAKDOWN_PARAM = os.environ.get("BUDGET_BREAKDOWN_PARAM", "/life-platform/budget-breakdown")
ALERTS_TOPIC = os.environ.get("ALERTS_TOPIC_ARN", f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts")
# Base $215 since 2026-08-28 (ADR-133 amendment, #2801 — the September base;
# was $150 from 2026-08-18 (#2836), $85 from 2026-07-08, $75 originally per
# ADR-063). Derived from MEASURED steady state, not from a projection: Cost
# Explorer unblended daily total 2026-08-01..08-25 was $5.74/day (sd $4.32,
# n=25, 95% CI $4.04-7.43) -> ~$172/mo; the trailing-10d window is $4.91/day
# -> ~$147/mo. 08-26/27 are excluded as INCOMPLETE, not as outliers — CE's
# Bedrock line lags 24-48h. Month actuals: May $48.19, Jun $79.80, Jul $98.35,
# Aug ~$165 — sustained growth, so a base priced at today's rate is under water
# within a month, which is the ADR-133 rationale for a base raise over a fourth
# dated window.
#
# WHY $215 AND NOT LESS OR MORE — produced by executing _decide_tier over a
# simulated September at three burn rates (the bands are fractions of the base,
# so the whole ladder moves with this one number):
#   base  governor-live 6.21/d   CE 10d 4.91/d    CE Aug 5.74/d
#   $150  t1 Sep8  t2 18  t3 21  t1 17 t2 24 t3 30  t1 11 t2 20 t3 23
#   $195  t1 Sep18 t2 25  t3 --  t1 29 t2 -- t3 --  t1 21 t2 30 t3 --
#   $205  t1 Sep20 t2 28  t3 --  never           t1 24 t2 -- t3 --
#   $215  t1 Sep22 t2 --  t3 --  never           t1 26 t2 -- t3 --
#   $240  t1 Sep27 t2 --  t3 --  never           never
# $215 is the lowest base that NEVER reaches tier 2 (reader narratives pause) in
# ANY of the three scenarios, while still engaging the tier-1 ladder in two of
# them — so it buys ADR-133's accepted dev-heavy posture without making tier 0
# the cosmetic norm, which that ADR explicitly rejects. $240 would.
# UNCERTAINTY, stated: the 95% CI on the measured rate ($121-223/mo) is wide
# enough to contain both "this base is generous" and "this base is tight". It is
# priced against the pessimistic end on purpose; the tier ladder, not the
# ceiling, is what degrades if the rate runs hotter than measured.
MONTHLY_CEILING = float(os.environ.get("MONTHLY_CEILING_USD", "215"))
# ADR-133 (#739): surge-mode ceiling. When trailing 7-day unique visitors
# (traffic_digest_lambda's UniqueVisitors7d metric) cross this threshold, the
# effective ceiling floats from MONTHLY_CEILING to SURGE_CEILING_USD. The
# threshold is derived from the real recent baseline (165-288 uniques/week
# observed 2026-06-29..2026-07-06) — see ADR-133 for the exact derivation.
# Both are env-overridable so the numbers are a one-line adjustment, never a
# code change.
# #3510: the surge ENGAGE RULE and its constants live in the extracted sibling
# `cost_governor_surge` (#1665 — this module is against the 1,000-line ceiling and the
# standing rule is extraction, never a baseline raise). Re-exported under the historic
# names so every reader — tests, scripts/v4_build_stack_manifest.py, the stack manifest
# drift test — keeps one address. `SURGE_UNIQUES_THRESHOLD` is now the FLOOR: the live
# bar is `surge_threshold_from_baseline(...)`, re-derived on every run, which is the
# carrier ADR-133's own "revisit the threshold as the baseline traffic grows" clause
# never had (the baseline grew 3-4x and 900 ended up at its MEAN — five surge flips in
# seven weeks, each a 17% swing in the effective ceiling).
# $252 moves WITH the base at the established ratio (~1.173: 85→100, 115→135,
# 150→176, 200→235). It has to — _effective_ceiling returns the surge ceiling
# unconditionally, so a surge ceiling below the base would tighten the guard at
# the exact moment readers arrive. The max() floor in _effective_ceiling is the
# structural guard; keeping the pair coherent here means it never has to fire.
SURGE_CEILING_USD = float(os.environ.get("SURGE_CEILING_USD", "252"))
SSM_SURGE_PARAM = os.environ.get("SURGE_ACTIVE_PARAM", "/life-platform/surge-active")
# OCTOBER 2026 ONLY (auto-reverts 2026-11-01, no manual step): Matthew's call on
# 2026-10-18 (#5135) — "lets up the budget just for october this time", choosing
# $300. The 10-18 governor read: Cost Explorer MTD $134.69, governor MTD $154.42,
# recurring-only projection $204.18, all-classes projection $262.73 against the
# $215 base; tier 1 since 2026-10-12 and tier 2 forecast for 2026-10-20, with two
# owner-approved charter builds (epics #5067 and #5091-#5094) about to fan out.
# The window's END DATE is the revert: on 2026-11-01 the pair falls back to the
# permanent $215/$252 above with no deploy, no SSM flip and no human step.
# $300 puts the bands (fixed FRACTIONS of the ceiling) at ≈$220/$260/$292: with
# _decide_tier's actual+1 cap, tier 2 then needs real MTD past $220 instead of
# pausing reader narratives from 10-20. $352 = 300 x ~1.173, the
# established surge ratio: _effective_ceiling returns the surge ceiling
# unconditionally, so it must never sit below the base (the max() floor there is
# the structural guard; keeping the pair coherent means it never has to fire).
# The AWS Budgets backstop (core_stack.py) parses MONTHLY_CEILING only, so it
# stays at the permanent base through this window — notice-only, by design.
# History: August 2026 used this same mechanism at $200/$235 (ADR-133 amendments
# 2026-08-09 and 2026-08-16, #2381/#2734).
_TEMP_CEILING_WINDOW = (date(2026, 10, 1), date(2026, 11, 1))  # [start, end)
_TEMP_CEILING_USD = 300.0
_TEMP_SURGE_CEILING_USD = 352.0
# One sentence of WHY, carried in the breakdown payload so a public receipt can
# explain its own raised ceiling instead of leaving the delta unattributed
# (#1999). Reader-facing prose: no dollar figures (the payload carries those),
# no operator jargon.
_TEMP_CEILING_REASON = (
    "A one-month raise Matthew approved on 2026-10-18 so the reader-facing AI stays on through "
    "October while two large planned builds run. It reverts on its own date."
)
# An explicit MONTHLY_CEILING_USD in the environment is an operator override and
# defeats the window entirely — otherwise setting the env var during July would
# silently do nothing, which is the sort of surprise that costs an afternoon.
_CEILING_ENV_OVERRIDE = "MONTHLY_CEILING_USD" in os.environ
# Phase B ships observe-only (emit metrics, don't set tier/alert). Phase C flips
# this to "false" via env to enable enforcement once the estimate is validated.
OBSERVE_MODE = os.environ.get("OBSERVE_MODE", "true").lower() in ("1", "true", "yes")

# Bedrock on-demand prices, USD per 1M tokens, AS THIS ACCOUNT IS CHARGED BEFORE TAX: the
# model's list price times the 10% premium of the us. inference profiles the platform invokes
# (#6409 — `ai.bedrock_client.LIST_PRICES`, `PROFILE_PREMIUM`, `PRICES`). Re-read against the
# AWS Price List API on model changes; tests/test_inference_profile_prices_6409.py pins the read.
# We bias conservative (a buffer below) so the estimate never under-counts the real bill.
#
# #2883: IMPORTED, never hand-copied — `ai.bedrock_client.PRICES` is the registry, and
# `site_api_budget` in turn imports this name, so the whole platform prices a model in
# exactly one place. It used to be a second literal here, and it had drifted: it carried
# no `titan` row, so `_price_for("amazon.titan-embed-text-v2:0")` fell through to
# _DEFAULT_PRICE (the fable tier, $10/1M input) while the chokepoint priced the same
# tokens at the verified $0.02/1M (#1384). Because `_ai_cost()` is the NUMERATOR of
# CostMetricDriftRatio and `_self_reported_cost_mtd()` is the denominator, that one
# missing dict key inflated the ratio and read as an attribution gap. Measured
# 2026-08-30: 576,561 Titan input tokens MTD priced at $5.77 against $0.0115 of real
# cost — $5.76 of the $22.92 total MTD drift gap was this bug, not unattributed spend.
#
# "Bias conservative" is about the ±buffer and about UNKNOWN models (_DEFAULT_PRICE),
# not about known models: pricing a $0.02/1M embedding model at 500x is not caution,
# it is a wrong number in the input to a ceiling decision (epic #2801).
_PRICES = _BEDROCK_PRICES
_DEFAULT_PRICE = _PRICES["fable"]  # unknown model → price as the most expensive tier
# The AI estimate is biased high so we degrade early, never overshoot. Until #6409 the table held
# LIST prices and this buffer was 1.15, which had to cover two things at once: the 10% inference-
# profile premium the table left out, and a margin on top. The premium is now inside the table, so
# the buffer is restated as the MARGIN ALONE: 1.15 / 1.10 = 1.0455. The product is unchanged —
# native tokens x list x 1.15 before, native tokens x (list x 1.10) x 1.0455 now — so the tier
# arithmetic, the month-end projection and every dollar on the public receipt read exactly as
# they did. Leaving 1.15 on top of the corrected table would have counted the premium twice and
# moved every tier ~10% of AI spend earlier, which is a ceiling decision (ADR-133), not a price fix.
# Measured (October 2026 usage, Cost Explorer booked one day later): native tokens x list $120.11;
# x premium $132.12; Bedrock billed before tax $132.48; this estimate $138.12, 4.3% above the bill.
_AI_BUFFER_OVER_LIST_PRICE = 1.15  # the pre-#6409 buffer, kept as the named origin of the number below
_AI_SAFETY_BUFFER = _AI_BUFFER_OVER_LIST_PRICE / PROFILE_PREMIUM

# #2883 box 3: the acceptance bar for CostMetricDriftRatio (AI-only, unbuffered
# native estimate ÷ self-reported LifePlatform/AI::EstimatedCostUSD, see
# _emit_metrics). < DRIFT_RATIO_BAR means the per-caller attribution can be
# trusted to plan a cut; at or above it, the self-emitted metrics are
# under-counting and any per-caller ranking is a guess about the unattributed
# remainder. The `cost-metric-drift-sustained` CloudWatch alarm
# (cdk/stacks/monitoring_stack.py) uses THIS SAME numeric bar —
# tests/test_cost_drift_alarm_2883.py asserts the two literals match by AST,
# so neither can drift alone. (Numerically equal to _AI_SAFETY_BUFFER by
# coincidence, not by construction — they mean different things; do not merge.)
DRIFT_RATIO_BAR = 1.15

# ── WHAT THE CEILING AND ITS BANDS ARE MEASURED IN (#6409) ───────────────────
# The ceiling is ALL-AWS BILLED SPEND FOR THE MONTH, TAX INCLUDED — not AI alone, not pre-tax.
# "All-AWS" means everything Cost Explorer returns to this account's query: `_non_ai_daily_series`
# filters by service name only, never by linked account or record type.
#   • It was set from Cost Explorer UnblendedCost for the whole account (the derivation at
#     MONTHLY_CEILING above), and that total carries the "Tax" service line.
#   • The month-to-date figure the bands are compared with is built on the same basis:
#       non-AI = Cost Explorer UnblendedCost for every service line except the Bedrock ones.
#                "Tax" is one of those lines and it is the tax on the WHOLE bill, inference
#                included (Cost Explorer books the month's running tax on day 1 of the month).
#       AI     = AWS/Bedrock token counts x `_PRICES` (list x inference-profile premium, BEFORE
#                tax) x `_AI_SAFETY_BUFFER`. No tax here: it is already in the non-AI side.
#     So the premium is counted once (in the price), the tax once (in the Tax line), and the
#     only deliberate over-read is the buffer.
#   • The AWS Budgets backstop (core_stack.py) is on the same basis: a COST budget with no
#     CostTypes override tracks unblended cost with tax included, with no account or service
#     filter, and its amount is MONTHLY_CEILING itself (read live 2026-11-29: limit 215.0,
#     IncludeTax true, UseBlended false).
# Two known gaps against that basis, both in the lenient direction and both left as they are:
# the tax on spend not yet billed is not projected (the Tax line sits on day 1, so the trailing
# 7-day rate excludes it — about 10% of the remaining days' spend), and Cost Explorer's own
# 24-48h lag applies to the Tax line as it does to everything else it reports.
CEILING_BASIS = "all-AWS billed spend for the calendar month (Cost Explorer UnblendedCost), tax included"
AI_ESTIMATE_BASIS = "AWS/Bedrock token counts x inference-profile price (list x premium), before tax, x safety buffer"

# Tier thresholds on PROJECTED month-end total (USD), calibrated against the
# ORIGINAL $75 ceiling (ADR-063). _tier_for scales them by
# ceiling / _THRESHOLD_REFERENCE_CEILING, so the bands are fixed FRACTIONS of
# whatever ceiling is in effect (≈73%/87%/97%). The dollar amounts are NOT
# restated here: this comment carried the $150-base trio for an amendment after
# the base moved, and a band table that disagrees with the constant above it is
# worse than no table. Compute them as base × (55, 65, 73)/75, or read
# /life-platform/budget-breakdown for what is actually in force.
_THRESHOLD_REFERENCE_CEILING = 75.0
_TIER_THRESHOLDS = [(73, 3), (65, 2), (55, 1)]  # checked high→low; else tier 0


# The June-2026 threshold override (#169) was removed 2026-07-21 — its window
# closed 2026-07-01 and it could never fire again. The seam below is kept: it is
# where a future calendar-scoped THRESHOLD override goes, and the tests pin it.
# Note that temporary headroom is now expressed as a raised CEILING
# (_TEMP_CEILING_WINDOW) rather than as shifted thresholds. That is the better
# lever — the bands are fractions of the ceiling, so one number moves the whole
# ladder coherently instead of hand-computing three.
def _active_thresholds():
    return _TIER_THRESHOLDS


# Days at the start of the month during which the month-end projection is too
# noisy to trust (fixed monthly charges are front-loaded onto day 1). Inside this
# window we escalate on ACTUAL mtd vs ceiling instead of the projection.
EARLY_MONTH_DAYS = 5.0

_cw = boto3.client("cloudwatch", region_name=REGION)
_ssm = boto3.client("ssm", region_name=REGION)
_sns = boto3.client("sns", region_name=REGION)
# Cost Explorer is a global service homed in us-east-1.
_ce = boto3.client("ce", region_name="us-east-1")


def _month_bounds(now: datetime):
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    return start, days_in_month


def _non_ai_daily_series(month_start: datetime, now: datetime) -> list[tuple[str, float]]:
    """Per-day non-Bedrock spend this month via ONE Cost Explorer DAILY call.

    Returns [(YYYY-MM-DD, cost), ...]. Both the MTD total (sum all) and the
    trailing-window run-rate (sum the last N days) derive from this single call,
    so adding the trailing projection costs no extra CE request. DAILY end is
    exclusive, so today's partial day is excluded (same as the prior MTD query).

    Bedrock is billed under per-MODEL service names — "Claude Haiku 4.5 (Amazon
    Bedrock Edition)", "Claude Sonnet 4.6 (Amazon Bedrock Edition)" — NOT a service
    literally named "Amazon Bedrock". The old ``Not Dimensions == "Amazon Bedrock"``
    filter therefore matched nothing, silently letting Bedrock into the "non-AI"
    total — which then DOUBLE-COUNTED against the token-based AI estimate added in
    the handler (observed 2026-06-17: real spend $42.70 MTD, but the governor saw
    $42.70 non-AI + $25.73 AI = $68.43 → projected $119 → false tier-3 hard cutoff).
    Fix: group by SERVICE and drop any service whose name contains "bedrock" in code
    (robust to model-name rotation). AI is metered separately from token metrics
    because CE Bedrock cost lags 24-48h."""
    # A Cost Explorer TimePeriod bound. CE's own day/month boundaries are UTC, so a Pacific
    # day here would ask AWS for a window AWS does not bill in — the "billing calendar" case
    # utc-exempt(#2798): genuinely UTC, not a DATE# key. Both bounds, one ruling.
    start_str = month_start.strftime("%Y-%m-%d")
    end_str = now.strftime("%Y-%m-%d")
    if start_str == end_str:
        return []  # 1st of month, no full day yet
    try:
        resp = _ce.get_cost_and_usage(
            TimePeriod={"Start": start_str, "End": end_str},
            Granularity="DAILY",
            Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        )
        out: list[tuple[str, float]] = []
        for r in resp.get("ResultsByTime", []):
            day_total = 0.0
            for g in r.get("Groups", []):
                svc = (g.get("Keys") or [""])[0]
                if "bedrock" in svc.lower():
                    continue  # AI is metered separately, from token metrics
                day_total += float(g["Metrics"]["UnblendedCost"]["Amount"])
            out.append((r["TimePeriod"]["Start"], day_total))
        return out
    except Exception as e:
        logger.warning(f"Cost Explorer daily query failed (non-AI): {e}")
        return []


def _price_for(model_id: str) -> dict:
    # #4275: LONGEST key first, mirroring `ai.bedrock_client.price_key_for`, so the
    # specific "sonnet-5" / "opus-5-5" rows beat their family rows here too. The
    # numerator of CostMetricDriftRatio must price a model exactly as the denominator
    # does, or the ratio measures a matching-order difference (#2883's lesson, again).
    m = (model_id or "").lower()
    for key in sorted(_PRICES, key=len, reverse=True):
        if key in m:
            return _PRICES[key]
    return _DEFAULT_PRICE


def _bedrock_metric_sum(metric: str, model_id: str, start: datetime, now: datetime) -> float:
    """Sum an AWS/Bedrock token metric for one ModelId over the month-to-date."""
    try:
        resp = _cw.get_metric_statistics(
            Namespace="AWS/Bedrock",
            MetricName=metric,
            Dimensions=[{"Name": "ModelId", "Value": model_id}],
            StartTime=start,
            EndTime=now,
            Period=2678400,  # 31 days — one bucket
            Statistics=["Sum"],
        )
        return sum(d["Sum"] for d in resp.get("Datapoints", []))
    except Exception as e:
        logger.warning(f"Bedrock metric {metric}/{model_id} failed: {e}")
        return 0.0


def _list_bedrock_models() -> list[str]:
    """Discover which ModelIds emitted token metrics this month."""
    try:
        resp = _cw.list_metrics(Namespace="AWS/Bedrock", MetricName="InputTokenCount")
        ids = set()
        for m in resp.get("Metrics", []):
            for d in m.get("Dimensions", []):
                if d["Name"] == "ModelId":
                    ids.add(d["Value"])
        return sorted(ids)
    except Exception as e:
        logger.warning(f"list_metrics failed: {e}")
        return []


def _ai_cost(start: datetime, now: datetime) -> float:
    """Bedrock spend over [start, now) from per-model token metrics × prices."""
    total = 0.0
    for model_id in _list_bedrock_models():
        p = _price_for(model_id)
        inp = _bedrock_metric_sum("InputTokenCount", model_id, start, now)
        out = _bedrock_metric_sum("OutputTokenCount", model_id, start, now)
        cr = _bedrock_metric_sum("CacheReadInputTokenCount", model_id, start, now)
        cw = _bedrock_metric_sum("CacheWriteInputTokenCount", model_id, start, now)
        cost = (inp * p["in"] + out * p["out"] + cr * p["cache_read"] + cw * p["cache_write"]) / 1_000_000
        if cost:
            logger.info(f"AI model {model_id}: in={inp:.0f} out={out:.0f} " f"cache_r={cr:.0f} cache_w={cw:.0f} → ${cost:.2f}")
        total += cost
    return total * _AI_SAFETY_BUFFER


def _ai_active_days(month_start: datetime, now: datetime) -> int:
    """Distinct days this month with Bedrock activity. Bedrock only began on the
    ADR-062 migration (mid-month), so projecting AI over total elapsed days would
    dilute it — we project over the days AI was actually billing instead."""
    try:
        resp = _cw.get_metric_statistics(
            Namespace="AWS/Bedrock",
            MetricName="InputTokenCount",
            StartTime=month_start,
            EndTime=now,
            Period=86400,
            Statistics=["Sum"],
        )
        return sum(1 for d in resp.get("Datapoints", []) if d["Sum"] > 0)
    except Exception as e:
        logger.warning(f"active-days query failed: {e}")
        return 0


def _project_month_end(
    mtd: float, elapsed_days: float, days_in_month: int, non_ai_recent: float, ai_recent: float, trailing_days: float
) -> float:
    """Month-end projection = already-spent (mtd) + run-rate × days remaining.

    BOTH the AI and non-AI run-rates use a TRAILING window (`recent / trailing_days`),
    not the month-to-date average. The MTD average over-projects two ways:
      • AI: lumpy one-time AI earlier in the month (resets, podcast generation, dev
        batches) inflates the per-day rate.
      • Non-AI: the recurring monthly fixed charges (Secrets Manager, Route53, KMS)
        all land on day 1, so MTD/elapsed treats a one-time lump as a daily rate.
        Those charges are already banked in `mtd` and won't recur this month, so the
        REMAINING days should accrue only the variable daily rate — exactly what the
        trailing window measures (it excludes the day-1 lump once the window clears it).
    Observed 2026-06-15: the MTD method projected ~$115 (and forced a tier-2
    website-AI pause) against a real ~$60-90 run-rate. Trailing tracks the current
    rate. This can only *reduce* false escalation; a genuine runaway still shows up
    in actual mtd within a day and trips the actual-spend cap in _decide_tier.
    """
    days_remaining = max(days_in_month - elapsed_days, 0.0)
    daily_rate = (non_ai_recent + ai_recent) / max(trailing_days, 0.5)
    return mtd + daily_rate * days_remaining


def _tier_for(projected: float, ceiling: float = None) -> int:
    """Tier for `projected` against `ceiling` (default: the current base,
    MONTHLY_CEILING). The thresholds in _active_thresholds() are calibrated
    against the ORIGINAL $75 ceiling (_THRESHOLD_REFERENCE_CEILING); they scale
    by ceiling/reference so the tier BANDS (≈73%/87%/97% of ceiling) stay
    proportionally identical under ANY ceiling — the current base or surge pair,
    or a dated window's — only the dollar amounts that trip them move.
    ceiling is resolved at call time (None sentinel) so tests can monkeypatch
    MONTHLY_CEILING without hitting the frozen-default trap."""
    if ceiling is None:
        ceiling = MONTHLY_CEILING
    thresholds = _active_thresholds()
    if ceiling != _THRESHOLD_REFERENCE_CEILING:
        ratio = ceiling / _THRESHOLD_REFERENCE_CEILING
        thresholds = [(t * ratio, tier) for t, tier in thresholds]
    for threshold, tier in thresholds:
        if projected >= threshold:
            return tier
    return 0


def _active_ceilings() -> tuple[float, float]:
    """(base, surge) ceilings in effect today.

    Mirrors _active_thresholds: a calendar-scoped override that reverts on its
    own date rather than needing anyone to remember. See _TEMP_CEILING_WINDOW
    for why October 2026 is raised and what its pair is.
    """
    if _CEILING_ENV_OVERRIDE:
        return MONTHLY_CEILING, SURGE_CEILING_USD
    start, end = _TEMP_CEILING_WINDOW
    # utc-exempt(#2798): the dated ceiling window is scoped to a BILLING month (ADR-133's
    # dated raise reverts as the AWS budget month rolls). Pacific would revert it 7-8h late.
    if start <= datetime.now(timezone.utc).date() < end:
        return _TEMP_CEILING_USD, _TEMP_SURGE_CEILING_USD
    return MONTHLY_CEILING, SURGE_CEILING_USD


def _active_ceiling_window():
    """Descriptor for the dated temp-ceiling window in effect today, or None.

    #1999: `_active_ceilings()` returns the pair but not WHY it differs from the
    module defaults, so a raised base rendered on the public receipt as an
    unexplained delta (the module base literal, a higher ceiling in effect, and
    surge_active false — every number honest, the mechanism invisible). This is
    the missing attribution:
    the window's dates, the pair it imposes, the pair it reverts to, and one
    sentence of reason, all derived from the same constants `_active_ceilings()`
    reads so the two can never disagree.

    Returns None when no window is active — including when an operator
    MONTHLY_CEILING_USD override has defeated the window entirely, matching
    `_active_ceilings()` exactly (an override means the window is NOT what set
    today's ceiling, so claiming it would be the same lie in the other
    direction).
    """
    if _CEILING_ENV_OVERRIDE:
        return None
    start, end = _TEMP_CEILING_WINDOW
    # utc-exempt(#2798): mirrors `_active_ceilings()` byte-for-byte on purpose — the pair must
    # never disagree about which window is in effect (billing calendar, see above).
    if not (start <= datetime.now(timezone.utc).date() < end):
        return None
    return {
        "start": start.isoformat(),
        # Exclusive by construction (the comparison above is `< end`); named so a
        # consumer can't render an off-by-one last day.
        "end_exclusive": end.isoformat(),
        "base_ceiling": _TEMP_CEILING_USD,
        "surge_ceiling": _TEMP_SURGE_CEILING_USD,
        "reverts_to_base_ceiling": MONTHLY_CEILING,
        "reverts_to_surge_ceiling": SURGE_CEILING_USD,
        "reason": _TEMP_CEILING_REASON,
    }


def _surge_reading_and_baseline(now: datetime) -> tuple:
    """(recent_uniques, baseline) from ONE UniqueVisitors7d read (#5936).

    traffic_digest_lambda emits ONE datapoint per week, so a daily-period Maximum query
    returns the weekly series itself. The window spans the baseline weeks PLUS the
    reading-under-test lookback, and `split_reading_and_baseline` (pure) takes the
    baseline strictly before that reading — the two used to be separate windows that
    both ended at `now`, so a traffic jump sat inside its own bar. (None, []) on any
    read error: no signal fails closed to non-surge, the bar falls back to the floor.
    """
    try:
        resp = _cw.get_metric_statistics(
            Namespace="LifePlatform/Traffic",
            MetricName="UniqueVisitors7d",
            StartTime=now - timedelta(days=7 * SURGE_BASELINE_WEEKS + cost_governor_surge.SURGE_RECENT_LOOKBACK_DAYS),
            EndTime=now,
            Period=86400,
            Statistics=["Maximum"],
        )
        points = [(p["Timestamp"], p["Maximum"]) for p in resp.get("Datapoints", [])]
        return cost_governor_surge.split_reading_and_baseline(points, now)
    except Exception as e:
        logger.warning(
            f"traffic metric read failed (fails closed to non-surge, bar falls back to the {SURGE_UNIQUES_THRESHOLD} floor): {e}"
        )
        return None, []


def _effective_ceiling(recent_uniques, threshold: int | None = None, prev_surge_active: bool = False) -> tuple[float, bool]:
    """(ceiling, surge_active) from the trailing 7-day unique-visitor count.

    Surge is a pure function of reader traffic — never of spend — so it can
    only be triggered BY readers arriving, not by a dev/internal spend spike
    (#739 scope constraint: "the ceiling stays at the base when uniques are
    below threshold regardless of projection"). `recent_uniques` is None when
    the metric hasn't been read yet (e.g. transient CloudWatch error) — fails
    closed to the base ceiling, never the surge one.

    #3510: `threshold` is the DERIVED bar (`surge_threshold_from_baseline`), defaulting
    to the floor constant when the caller has no baseline. Engagement is hysteretic —
    engage at >= T, and once engaged hold until traffic falls below
    ``SURGE_DISENGAGE_RATIO * T`` — so a series sitting on the bar cannot mint an
    unbounded run of edges (five in seven weeks, each an owner email, is what the
    un-hysteretic form actually produced).

    Surge is floored at the base: surging must never LOWER the ceiling. Without
    the max() a base above SURGE_CEILING_USD would invert the whole mechanism —
    reader arrival would tighten the guard at the moment surge exists to loosen
    it. Latent at any base over $100; live during the July 2026 window.
    """
    base, surge = _active_ceilings()
    surge = max(surge, base)
    return (surge, True) if cost_governor_surge.engaged(recent_uniques, threshold, prev_surge_active) else (base, False)


def _surge_flips_30d(now: datetime) -> int | None:
    """Count of surge engage/disengage edges in the trailing 30 days, from the
    governor's own `LifePlatform/Budget::SurgeFlip` series. None when the series
    cannot be read — an unknown flip count must never render as a calm zero."""
    try:
        resp = _cw.get_metric_statistics(
            Namespace="LifePlatform/Budget",
            MetricName="SurgeFlip",
            StartTime=now - timedelta(days=30),
            EndTime=now,
            Period=86400,
            Statistics=["Sum"],
        )
        return int(sum(p["Sum"] for p in resp.get("Datapoints", [])))
    except Exception as e:
        logger.warning(f"SurgeFlip series read failed: {e}")
        return None


def _emit_surge_flip() -> None:
    """One datapoint per edge — the series `_surge_flips_30d` and monthly_close read."""
    try:
        _cw.put_metric_data(Namespace="LifePlatform/Budget", MetricData=[{"MetricName": "SurgeFlip", "Value": 1, "Unit": "Count"}])
    except Exception as e:
        logger.warning(f"SurgeFlip PutMetricData failed: {e}")


def _emit_surge_flip_gauge(flips_30d: int | None) -> None:
    """Publish the trailing-30d flip count as a gauge on every enforcement run, so the
    series exists between edges (a metric that only appears when it is already bad is a
    dashboard nobody can read). None means the count could not be measured — nothing is
    emitted, which keeps `SurgeFlips30d` free of a fabricated zero."""
    if flips_30d is None:
        return
    try:
        _cw.put_metric_data(
            Namespace="LifePlatform/Budget",
            MetricData=[{"MetricName": "SurgeFlips30d", "Value": float(flips_30d), "Unit": "Count"}],
        )
    except Exception as e:
        logger.warning(f"SurgeFlips30d PutMetricData failed: {e}")


def _alert_surge_flapping(flips_30d: int, threshold: int, rule: str, recent_uniques) -> None:
    """#3510: two flips in 30 days is itself a finding — the threshold is inside the
    baseline's noise, not above it. Sent on an EDGE only (a flip is what increments the
    count), so it is rate-limited by construction rather than by a suppression window."""
    # The text is the PURE half (cost_governor_surge, #4776 extraction under the #1665 ceiling);
    # the SNS send stays here where the tests monkeypatch `_sns`.
    subj, body = cost_governor_surge.flapping_alert_text(flips_30d, threshold, rule, recent_uniques)
    try:
        _sns.publish(TopicArn=ALERTS_TOPIC, Subject=subj[:99], Message=body)
        logger.warning(f"Surge-flapping alert sent: flips_30d={flips_30d}")
    except Exception as e:
        logger.warning(f"Surge-flapping SNS publish failed: {e}")


def _decide_tier(projected: float, mtd: float, elapsed_days: float, ceiling: float = None) -> int:
    """Tier from the projection, bounded by ACTUAL month-to-date spend.

    The projection is an early-warning signal, but it has two failure modes that
    made it untrustworthy as the SOLE tier input (N-08, 2026-06-06):
      1. Early month: fixed monthly charges (Route53, Secrets Manager, ...) all
         land on day 1, so mtd/elapsed overstates the run-rate (e.g. $15 mtd on
         day 2 → $233 projected → false tier-3 cutoff).
      2. After a pause: ai_daily is a month-average over ACTIVE days, so pausing
         AI freezes the numerator AND the denominator — the projection stays
         inflated for weeks and the tier can never de-escalate (observed: tier 3
         set Jun 5 at $28 mtd would have held until ~Jun 22 with AI fully off).
    Rule: the projection may escalate at most ONE tier above what actual mtd
    justifies. So the harsh tiers (2: website AI off, 3: hard stop) require real
    dollars, not extrapolation — a genuine runaway shows up in actual spend
    within a day and unlocks them — while the projection still buys one tier of
    preemptive degradation (tier 1 pauses the heaviest spender). Inside the
    first EARLY_MONTH_DAYS the projection gets no benefit of the doubt at all.
    """
    projected_tier = _tier_for(projected, ceiling)
    actual_tier = _tier_for(mtd, ceiling)
    if elapsed_days < EARLY_MONTH_DAYS:
        tier = min(projected_tier, actual_tier)
    else:
        tier = min(projected_tier, actual_tier + 1)
    if tier != projected_tier:
        logger.info(
            f"Projection tier {projected_tier} (${projected:.2f}) capped to {tier} "
            f"by actual mtd ${mtd:.2f} (actual tier {actual_tier}, "
            f"{elapsed_days:.1f}d elapsed)"
        )
    return tier


def _tier_crossing_forecast(mtd: float, projected: float, daily_burn: float, now: datetime, ceiling: float = None) -> dict:
    """#2381: the projected DATE each tier band comes into force this month.

    _decide_tier caps the tier at actual_tier + 1 outside the early-month
    window, so once the projection has pinned above a band the binding
    constraint for tier t (t >= 2) is ACTUAL mtd crossing the band BELOW it —
    the derivation that put July's tier-2 scramble a week earlier than the
    naive projection read, and the reason this forecast exists: the next
    posture decision's date should be visible ~two weeks out in the daily
    brief, not discovered at the cutoff. Tier 1 needs no actual spend once the
    projection clears its own band (the +1 cap always allows it).

    A crossing later than the month's last day is None — the month rolls over
    (and the estimate resets) before it happens. Day arithmetic treats mtd as
    an end-of-day figure, so the crossing lands on the first day whose close
    is over the band. Returns {"1": iso-date|None, "2": ..., "3": ...} with
    string keys because the dict ships inside the breakdown JSON. Total
    function: any bad input returns the all-None shape (the payload is
    display-only and must never sink the breakdown write).
    """
    empty = {"1": None, "2": None, "3": None}
    out = dict(empty)
    try:
        if ceiling is None:
            ceiling = MONTHLY_CEILING
        ratio = ceiling / _THRESHOLD_REFERENCE_CEILING
        bands = {tier: threshold * ratio for threshold, tier in _active_thresholds()}
        projected_tier = _tier_for(projected, ceiling)
        _, days_in_month = _month_bounds(now)
        # utc-exempt(#2798): both days are positions inside the AWS BILLING month that `mtd`
        # and `daily_burn` were measured over — the projection must use the same calendar CE does.
        month_end = now.replace(day=days_in_month).date()
        today = now.date()
        for t in (1, 2, 3):
            if projected_tier < t:
                continue  # the projection arm of _decide_tier's min() blocks this tier outright
            needed = 0.0 if t == 1 else bands[t - 1]
            if mtd >= needed:
                out[str(t)] = today.isoformat()
            elif daily_burn > 0:
                crossing = today + timedelta(days=int((needed - mtd) / daily_burn) + 1)
                if crossing <= month_end:
                    out[str(t)] = crossing.isoformat()
    except Exception:
        return empty
    return out


def _read_tier() -> int:
    try:
        return int(_ssm.get_parameter(Name=SSM_TIER_PARAM)["Parameter"]["Value"])
    except _ssm.exceptions.ParameterNotFound:
        return 0
    except Exception as e:
        logger.warning(f"SSM read failed: {e}")
        return 0


def _write_tier(tier: int) -> None:
    _ssm.put_parameter(Name=SSM_TIER_PARAM, Value=str(tier), Type="String", Overwrite=True)


def _read_surge_state() -> tuple:
    """(prev_surge_active, engaged_at_bar) — the persisted state AND the bar that minted it.

    #3661: the bar rides the same parameter (`true@1188`), because until it did, an
    engaged surge could not be attributed to any threshold and was inherited across
    bar moves it would never have crossed. Fails closed to (False, None) — a transient
    SSM read error never fabricates a surge→normal transition alert that didn't happen,
    and never fabricates an attribution either."""
    try:
        return decode_surge_state(_ssm.get_parameter(Name=SSM_SURGE_PARAM)["Parameter"]["Value"])
    except _ssm.exceptions.ParameterNotFound:
        return False, None
    except Exception as e:
        logger.warning(f"Surge-state SSM read failed: {e}")
        return False, None


def _write_surge_active(active: bool, engaged_at_bar: int = None) -> None:
    _ssm.put_parameter(Name=SSM_SURGE_PARAM, Value=encode_surge_state(active, engaged_at_bar), Type="String", Overwrite=True)


def _write_breakdown(
    tier: int,
    mtd: float,
    projected: float,
    ai_daily: float,
    non_ai_daily: float,
    now: datetime,
    ceiling: float = None,
    surge_active: bool = False,
    recent_uniques=None,
    surge_threshold: int | None = None,
    surge_threshold_rule: str | None = None,
    surge_flips_30d: int | None = None,
    surge_held_by: str | None = None,
    surge_engaged_at_bar: int | None = None,
    ai_class_split: dict | None = None,
    prod_class_share=None,
    projected_all_classes: float | None = None,
    active_days_by_class: dict | None = None,
) -> None:
    """Persist the projection breakdown alongside the tier (#822).

    Every field is code-derived from this same run's estimate (no user input,
    no LLM). Written as a plain JSON string — this parameter is a display
    artifact only, never read by budget_guard.allow()/current_tier() (the tier
    param remains the sole gating input), so a malformed or stale breakdown
    can never affect AI enforcement — only the brief's headroom line degrades.

    `ceiling`/`surge_active`/`recent_uniques` reflect the surge-mode ceiling
    rule (ADR-133, #739) — `ceiling` is the EFFECTIVE ceiling this run used
    (may be SURGE_CEILING_USD), so the brief's headroom line is always honest
    about what limit is actually in effect.

    `base_ceiling`/`surge_ceiling`/`ceiling_window` (#1999) are the ADR-133
    ENVELOPE the effective ceiling was drawn from. Without them the payload
    stated a single number and left every consumer to hardcode the base
    literal — which is how a raised July base reached the public receipt as an
    unexplained ceiling delta with `surge_active: false`. Publishing the pair
    plus the window descriptor makes the receipt self-explaining, and demotes
    each consumer's literal to a fail-closed fallback for the window between a
    ceiling change and the governor's next 8h run.
    """
    if ceiling is None:
        ceiling = MONTHLY_CEILING
    base_ceiling, surge_ceiling = _active_ceilings()
    payload = {
        "tier": int(tier),
        "mtd": round(mtd, 2),
        "projected": round(projected, 2),
        "ceiling": ceiling,
        "ai_daily": round(ai_daily, 2),
        "non_ai_daily": round(non_ai_daily, 2),
        "computed_at": now.isoformat(),
        "surge_active": bool(surge_active),
        "recent_uniques": recent_uniques,
        # #3510: the EFFECTIVE (derived) bar, not the floor constant — /api/receipts
        # serves this field, and publishing a 900 the governor no longer decides on
        # would be the same un-carried claim ADR-133's revisit clause already was.
        "surge_threshold": SURGE_UNIQUES_THRESHOLD if surge_threshold is None else int(surge_threshold),
        "surge_threshold_rule": surge_threshold_rule,
        "surge_threshold_floor": SURGE_UNIQUES_THRESHOLD,
        "surge_flips_30d": surge_flips_30d,
        # #3661: WHICH of the two rules is holding surge on — the bar itself, or the
        # hysteresis band below it — and the bar that minted the engaged state. A $252
        # ceiling against a $215 base is 17% on every tier band; a reader of the receipt
        # must not have to open the source to learn which reading bought it.
        "surge_held_by": surge_held_by,
        "surge_engaged_at_bar": surge_engaged_at_bar,
        "base_ceiling": base_ceiling,
        # Floored at the base exactly as _effective_ceiling() floors it, so the
        # payload can never advertise a surge ceiling BELOW the base — a pair the
        # enforcement path would never actually use.
        "surge_ceiling": max(surge_ceiling, base_ceiling),
        # None when no dated window is in effect (the normal case) — the key is
        # always present so a consumer distinguishes "no window" from "old payload".
        "ceiling_window": _active_ceiling_window(),
        # #2381: projected in-force date per tier band at this run's actual mtd
        # and run-rate, so the brief can say WHEN the next pause arrives, not
        # just that headroom is thin. Derivation in _tier_crossing_forecast.
        "tier_crossings": _tier_crossing_forecast(mtd, projected, ai_daily + non_ai_daily, now, ceiling),
        # ── #2892: spike vs. steady, as a reportable line ────────────────────
        # `ai_daily` above stays the TOTAL AI burn (honest: that is the money).
        # These say how it splits. `prod_class_share` is None when the CallerClass
        # dimension has produced no data yet, in which case `projected` and
        # `projected_all_classes` are equal by construction and no attribution
        # claim is being made.
        "ai_class_split": {k: round(float(v or 0.0), 4) for k, v in (ai_class_split or {}).items()},
        "prod_class_share": None if prod_class_share is None else round(float(prod_class_share), 4),
        "projected_all_classes": None if projected_all_classes is None else round(projected_all_classes, 2),
        "projected_classes": list(PROJECTED_CALLER_CLASSES),
        "episodic_classes": list(EPISODIC_CALLER_CLASSES),
        # #3554: those two say WHAT the narrowing is; these say whether its premise holds.
        **_episodic.premise_fields(active_days_by_class or {}, EPISODIC_CALLER_CLASSES),
    }
    try:
        _ssm.put_parameter(Name=SSM_BREAKDOWN_PARAM, Value=json.dumps(payload), Type="String", Overwrite=True)
    except Exception as e:
        # Display-only artifact — never let a breakdown-write failure affect
        # the tier decision above it (which has already been written by now).
        logger.warning(f"Breakdown SSM write failed (non-fatal, display-only): {e}")


# Tier-change alert copy. These MUST mirror budget_guard._FEATURE_CUTOFF's
# audience bands (ADR-125): a label that names the wrong pause misinforms the
# on-call about what actually degraded. tests/test_budget_guard_ladder.py derives
# the expected band per tier from _FEATURE_CUTOFF and asserts each label matches.
_TIER_LABELS = {
    0: "Normal — all AI features active",
    1: "Caution — internal/dev AI paused (ensemble, chronicle editor, coherence-semantic)",
    2: "Restrict — + reader narratives paused (coach commentary, State of Matthew, Panel podcast)",
    3: (
        "Hard stop — + ask endpoints (/api/ask, /api/board_ask), daily-brief AI, the weekly chronicle and the two AI CI gates "
        "(reader-truth, visual-vision) paused; brief is data-only"
    ),
}


def _alert(prev: int, new: int, mtd: float, projected: float, ceiling: float = None) -> None:
    if ceiling is None:
        ceiling = MONTHLY_CEILING
    direction = "raised" if new > prev else "lowered"
    urgent = new >= 3
    subj = f"{'🛑' if urgent else '⚠️'} Budget tier {direction} {prev}→{new}: {_TIER_LABELS[new]}"
    body = (
        f"Budget tier {direction}: {prev} → {new}\n\n"
        f"{_TIER_LABELS[new]}\n\n"
        f"Month-to-date estimated total: ${mtd:.2f}\n"
        f"Projected month-end:           ${projected:.2f}\n"
        f"Ceiling:                       ${ceiling:.0f}\n\n"
        f"Auto-resumes at month rollover. AI = Bedrock (per-model token metrics "
        f"× the account's inference-profile price, +{(_AI_SAFETY_BUFFER - 1) * 100:.1f}% buffer); non-AI = Cost Explorer, tax included."
    )
    # #5821 (owner ruling 2026-11-15): only the ADR-125 tier-3 hard cutoff still mails at once
    # (the brief goes data-only, the ask endpoints and both AI CI gates stop). Tiers 1-2 pause
    # internal and reader AI that resumes by itself, and stepping DOWN to a tier below 3 restores
    # features; both become one line in the daily LP digest. A failed digest publish falls back
    # to the alerts-topic email below (fail towards delivery).
    if not urgent:
        reason = f"{_TIER_LABELS[new]}. MTD ${mtd:.2f}, projected ${projected:.2f}, ceiling ${ceiling:.0f}."
        if enqueue_digest_line(_sns, f"budget-tier: {direction} {prev}→{new}", reason, state=f"TIER {new}"):
            logger.info(f"Tier-change digest line queued: {prev}→{new}")
            return
    try:
        _sns.publish(TopicArn=ALERTS_TOPIC, Subject=subj[:99], Message=body)
        logger.info(f"Tier-change alert sent: {prev}→{new}")
    except Exception as e:
        logger.warning(f"SNS publish failed: {e}")


def _alert_surge(active: bool, recent_uniques, mtd: float, projected: float, threshold: int | None = None, rule: str | None = None) -> None:
    """Edge-triggered alert when surge mode engages or disengages (#739 scope
    item 2: "alert Matthew when surge mode engages"). Reuses the same alerts
    topic as the tier-change alert.

    Dollar figures are formatted from `_active_ceilings()` — the base/surge
    pair actually in effect today — not from the bare MONTHLY_CEILING/
    SURGE_CEILING_USD module constants. Those constants are the OUT-OF-WINDOW
    default; during a dated temp-ceiling window (_TEMP_CEILING_WINDOW) the
    real enforcement math floats to a different pair, and an alert that still
    quotes the module constants would email the wrong dollars for the
    duration of the window (#1998).
    """
    base, surge = _active_ceilings()
    # #3510: quote the DERIVED bar and its derivation, never the floor constant — the
    # same reason #1998 made the dollars read from _active_ceilings().
    bar = SURGE_UNIQUES_THRESHOLD if threshold is None else int(threshold)
    derivation = f" [{rule}]" if rule else ""
    if active:
        subj = f"🚀 Surge mode ENGAGED — ceiling ${base:.0f} → ${surge:.0f}"
        body = (
            f"Trailing 7-day unique visitors ({recent_uniques}) crossed the surge "
            f"threshold ({bar}){derivation}.\n\n"
            f"Effective monthly ceiling floated: ${base:.0f} → ${surge:.0f} (ADR-133).\n"
            f"Month-to-date estimated total: ${mtd:.2f}\n"
            f"Projected month-end:           ${projected:.2f}\n\n"
            f"This is reader traffic, not spend creep — the extra headroom exists "
            f"specifically so the reader-facing AI doesn't outage at the moment of "
            f"success. Auto-reverts to ${base:.0f} when uniques drop back "
            f"below the threshold."
        )
    else:
        subj = f"Surge mode ended — ceiling back to ${base:.0f}"
        body = (
            f"Trailing 7-day unique visitors ({recent_uniques}) dropped back below "
            f"{SURGE_DISENGAGE_RATIO:g}x the surge threshold ({bar}){derivation}.\n\n"
            f"Effective monthly ceiling reverted: ${surge:.0f} → ${base:.0f}."
        )
    try:
        _sns.publish(TopicArn=ALERTS_TOPIC, Subject=subj[:99], Message=body)
        logger.info(f"Surge-mode alert sent: active={active}")
    except Exception as e:
        logger.warning(f"Surge alert SNS publish failed: {e}")


def _self_reported_cost_mtd(start: datetime, now: datetime) -> float:
    """Sum LifePlatform/AI::EstimatedCostUSD over [start, now). This is the
    self-emitted metric from bedrock_client._emit_usage_metrics() — it under-counts
    because it only fires for calls with EMF instrumentation (misses dev sessions,
    MCP direct calls, etc.). Used only to compute the drift ratio vs the authoritative
    AWS/Bedrock-derived estimate; never used for tier decisions."""
    try:
        resp = _cw.get_metric_statistics(
            Namespace="LifePlatform/AI",
            MetricName="EstimatedCostUSD",
            StartTime=start,
            EndTime=now,
            Period=2678400,
            Statistics=["Sum"],
        )
        return sum(d["Sum"] for d in resp.get("Datapoints", []))
    except Exception as e:
        logger.debug(f"self-reported cost query failed (non-critical): {e}")
        return 0.0


def _self_reported_cost_by_class(start: datetime, now: datetime) -> dict:
    """LifePlatform/AI::EstimatedCostUSD split by CallerClass over [start, now).

    One GetMetricStatistics per class (4 total, ~12/day at the 8h cadence — noise
    against the CloudWatch line). Same self-emitted metric as
    _self_reported_cost_mtd(); the absolute dollars under-count for the reasons
    that function documents, but the SHARE between classes is what this is used
    for, and the undercount (missing cache tokens, un-metered paths) is not
    class-specific. Any class with no datapoints reads 0.0 — and a class that is
    genuinely 0 is indistinguishable from a class that failed to query, which is
    why _projected_class_share() treats an all-zero split as NO SIGNAL rather than
    as "100% episodic."
    """
    out: dict = {}
    for cls in CALLER_CLASSES:
        try:
            resp = _cw.get_metric_statistics(
                Namespace="LifePlatform/AI",
                MetricName="EstimatedCostUSD",
                Dimensions=[{"Name": CALLER_CLASS_DIMENSION, "Value": cls}],
                StartTime=start,
                EndTime=now,
                Period=2678400,
                Statistics=["Sum"],
            )
            out[cls] = sum(d["Sum"] for d in resp.get("Datapoints", []))
        except Exception as e:
            logger.warning(f"caller-class cost query failed for {cls} (non-critical): {e}")
            out[cls] = 0.0
    return out


def _projected_class_share(by_class: dict):
    """Fraction of self-reported AI spend belonging to PROJECTED_CALLER_CLASSES.

    Returns None when there is no signal at all (every class zero — no fleet has
    redeployed with the CallerClass dimension yet, or CloudWatch was unreadable).
    None is the FAIL-CLOSED answer: the handler then projects on the full AI rate,
    i.e. exactly the pre-#2892 arithmetic. The guard is never loosened by a
    telemetry gap — it is only tightened by evidence.

    Negative sums are impossible for a cost metric but are clamped anyway so a
    corrupt datapoint can't produce a share above 1.0 (which would INFLATE the
    projected prod rate above the measured total).
    """
    values = {c: max(float(by_class.get(c, 0.0) or 0.0), 0.0) for c in CALLER_CLASSES}
    total = sum(values.values())
    if total <= 0:
        return None
    return sum(values[c] for c in PROJECTED_CALLER_CLASSES) / total


def _emit_metrics(
    mtd: float,
    projected: float,
    tier: int,
    self_reported_mtd: float,
    ai: float,
    projected_all_classes: float | None = None,
) -> None:
    data = [
        {"MetricName": "EstimatedMonthToDateSpend", "Value": mtd, "Unit": "None"},
        {"MetricName": "ProjectedMonthlySpend", "Value": projected, "Unit": "None"},
        {"MetricName": "BudgetTier", "Value": tier, "Unit": "None"},
        # AuthoritativeCostMTD = the governor's own accurate AI estimate (AWS/Bedrock
        # token metrics × prices) + non-AI (Cost Explorer). Allows dashboards to compare
        # against the self-reported LifePlatform/AI::EstimatedCostUSD metric, which only
        # counts calls made through bedrock_client._emit_usage_metrics() and therefore
        # under-counts (dev sessions, MCP calls without EMF instrumentation, etc.).
        # This stays the WHOLE-BILL, buffered figure — box 2 (#2883) only changed what
        # CostMetricDriftRatio divides, not what this metric means.
        {"MetricName": "AuthoritativeCostMTD", "Value": mtd, "Unit": "None"},
    ]
    # #2892: ProjectedMonthlySpend is now the PROD-CLASS projection (the one that
    # gates the tier). Publish the all-class figure alongside it rather than
    # silently changing what the existing series means — the delta between the two
    # IS the dev/CI spike, visible on the ops dashboard without a query.
    if projected_all_classes is not None:
        data.append({"MetricName": "ProjectedMonthlySpendAllClasses", "Value": projected_all_classes, "Unit": "None"})
    # Drift metric: how much the AI estimate under-counts self-reported AI spend.
    # #2883 box 2: `mtd` (= non_ai + ai) and self_reported_mtd are NOT the same scope —
    # mtd is the whole AWS bill (non-AI + AI) and self_reported_mtd is AI-only, so
    # dividing mtd/self_reported_mtd mixed a scope mismatch (the non_ai dollars) and a
    # deliberate padding (_AI_SAFETY_BUFFER, applied inside _ai_cost()) into what reads
    # as "self-reported metrics are under-counting." Compare AI-only to AI-only,
    # unbuffered on both sides, so the ratio measures the actual self-report gap —
    # see docs/audits/AI_COST_DRIFT_ATTRIBUTION_2026-08-18.md ("## Left").
    ai_unbuffered = ai / _AI_SAFETY_BUFFER
    if self_reported_mtd > 0:
        drift_ratio = ai_unbuffered / self_reported_mtd
        data.append({"MetricName": "CostMetricDriftRatio", "Value": drift_ratio, "Unit": "None"})
        # #2883 box 3: warn at the SAME bar the cost-metric-drift-sustained alarm
        # uses (was 1.5 — a log threshold above the acceptance bar meant the
        # governor's own log stayed quiet through a breaching 1.37).
        if drift_ratio >= DRIFT_RATIO_BAR:
            logger.warning(
                f"CostMetricDrift: native AI (unbuffered) ${ai_unbuffered:.2f} vs self-reported "
                f"${self_reported_mtd:.2f} = {drift_ratio:.2f}x — at/above the {DRIFT_RATIO_BAR}x bar (#2883); "
                f"self-emitted AI metrics are under-counting"
            )
    try:
        _cw.put_metric_data(Namespace="LifePlatform/Budget", MetricData=data)
    except Exception as e:
        logger.warning(f"PutMetricData failed: {e}")


def _emit_token_alarm_window_gauge() -> None:
    """#2116: publish whether TODAY falls inside the stamped genesis rebuild
    window (`common/token_alarm_window.py`) as a periodic 1/0 gauge. This is
    the "periodic gauge metric... from existing machinery, no new cron" the
    story's acceptance criteria call for — this Lambda already runs every 8h.

    `cdk/stacks/monitoring_stack.py`'s composite alarm reads this gauge (via a
    sub-alarm on it) to decide whether the raw `ai-tokens-platform-daily-total`
    threshold breach should route to the urgent topic or the digest topic —
    closing the residual #1961 gap the raw CloudWatch alarm's SNS action had
    (it kept paging on a predicted spike even after #2114 fixed the automated-
    triage path). Namespace/metric match the alarm's own `LifePlatform/AI`
    namespace so they read as one family in the console.

    Never raises: a PutMetricData failure here must not fail the governor's
    real job (budget-tier enforcement). A missing/stale gauge fails safe on
    the ALARM side (NOT_BREACHING => "assume not in window" => the raw breach
    still pages) — see monitoring_stack.py's comment at the gauge alarm.
    """
    try:
        active = 1 if is_within_token_alarm_window() else 0
        _cw.put_metric_data(
            Namespace="LifePlatform/AI",
            MetricData=[{"MetricName": "TokenAlarmGenesisWindowActive", "Value": active, "Unit": "None"}],
        )
    except Exception as e:
        logger.warning(f"PutMetricData (TokenAlarmGenesisWindowActive) failed: {e}")


def lambda_handler(event, context):
    try:
        now = datetime.now(timezone.utc)
        month_start, days_in_month = _month_bounds(now)
        elapsed_days = max((now - month_start).total_seconds() / 86400.0, 0.5)

        non_ai_series = _non_ai_daily_series(month_start, now)
        non_ai = sum(c for _, c in non_ai_series)
        ai = _ai_cost(month_start, now)
        mtd = non_ai + ai

        # Month-end = what's ALREADY spent (mtd, captured precisely) + the daily
        # run-rate × days REMAINING. BOTH AI and non-AI rates use a TRAILING 7-day
        # window — the MTD average over-projects (lumpy one-time AI; day-1 monthly
        # fixed charges already banked in mtd). See _project_month_end. The window
        # is clamped to month_start so early in the month it degrades to MTD.
        trailing_start = max(now - timedelta(days=7), month_start)
        trailing_days = max((now - trailing_start).total_seconds() / 86400.0, 0.5)
        trailing_start_str = trailing_start.strftime("%Y-%m-%d")
        non_ai_recent = sum(c for d, c in non_ai_series if d >= trailing_start_str)
        ai_recent = _ai_cost(trailing_start, now)
        ai_daily = ai_recent / trailing_days
        non_ai_daily = non_ai_recent / trailing_days

        # #2892: extrapolate only the AI classes that recur. The authoritative
        # AWS/Bedrock token metrics carry no caller dimension (they are dimensioned
        # by ModelId), so the SPLIT comes from the self-emitted
        # LifePlatform/AI::EstimatedCostUSD CallerClass series and is applied as a
        # SHARE to the authoritative trailing figure — the accurate dollars keep
        # setting the magnitude, the self-report only says how they divide.
        # prod_class_share is None until the fleet redeploys with the dimension;
        # then ai_recent_projected == ai_recent and this is a no-op.
        ai_class_split = _self_reported_cost_by_class(trailing_start, now)
        prod_class_share = _projected_class_share(ai_class_split)
        ai_recent_projected = ai_recent if prod_class_share is None else ai_recent * prod_class_share
        ai_dev_ci_daily = (ai_recent - ai_recent_projected) / trailing_days
        projected = _project_month_end(mtd, elapsed_days, days_in_month, non_ai_recent, ai_recent_projected, trailing_days)
        # The pre-#2892 projection, kept as a published series so the change in what
        # ProjectedMonthlySpend means is auditable instead of silent.
        projected_all_classes = _project_month_end(mtd, elapsed_days, days_in_month, non_ai_recent, ai_recent, trailing_days)
        # #3554: measure the premise the narrowing rests on. Reports; never re-scopes.
        active_days_by_class = _episodic.active_days_by_class(_cw, CALLER_CLASSES, CALLER_CLASS_DIMENSION, now)
        premise_broken = _episodic.report(active_days_by_class, EPISODIC_CALLER_CLASSES, projected, projected_all_classes)

        # ADR-133 (#739): surge-mode ceiling. Pure function of reader traffic
        # (trailing 7d uniques) — never of spend — so it floats the ceiling up
        # for readers arriving but can't be triggered by a dev/internal spend
        # spike. Computed BEFORE _decide_tier so the effective ceiling — not
        # always MONTHLY_CEILING — is what tiers are measured against.
        # #5936: one read, split so the baseline ends BEFORE the reading under test.
        recent_uniques, uniques_baseline = _surge_reading_and_baseline(now)
        # #3510: the bar is DERIVED from the trailing weekly baseline on every run
        # (ADR-133's revisit clause, carried), and engagement is hysteretic against the
        # PREVIOUSLY persisted state — read here rather than at the alert site below so
        # both the decision and the edge detection see the same prior.
        surge_threshold, surge_threshold_rule = surge_threshold_from_baseline(uniques_baseline)
        # #3661: the persisted state carries the bar that MINTED it, and `decide` re-decides
        # from OFF when that bar is not the bar in force — hysteresis may hold a state
        # across noise, never across a threshold the reading would not have crossed.
        prev_surge_active, prev_engaged_bar = _read_surge_state()
        surge = cost_governor_surge.decide(recent_uniques, surge_threshold, prev_surge_active, prev_engaged_bar)
        surge_held_by = held_by_note(surge, recent_uniques)
        # `surge.active` is passed as the prior deliberately: _effective_ceiling re-runs the
        # same hysteretic predicate, and feeding it the DECIDED state makes the two agree by
        # construction. test_effective_ceiling_agrees_with_decide pins that identity.
        effective_ceiling, surge_active = _effective_ceiling(recent_uniques, surge_threshold, surge.active)

        # Projection escalates at most ONE tier above actual mtd spend (and not at
        # all in the early-month window) — see _decide_tier for the two failure
        # modes (front-loaded day-1 charges; post-pause projection that can't decay).
        computed_tier = _decide_tier(projected, mtd, elapsed_days, effective_ceiling)
        prev = _read_tier()

        self_reported = _self_reported_cost_mtd(month_start, now)
        logger.info(
            f"Spend: non_ai=${non_ai:.2f} ai=${ai:.2f} (trailing_7d over {trailing_days:.1f}d: "
            f"non_ai ~${non_ai_daily:.2f}/day + ai ~${ai_daily:.2f}/day) mtd=${mtd:.2f} projected=${projected:.2f} "
            f"computed_tier={computed_tier} prev={prev} observe={OBSERVE_MODE} "
            f"self_reported_mtd=${self_reported:.2f} recent_uniques={recent_uniques} "
            f"surge_active={surge_active} effective_ceiling=${effective_ceiling:.0f} "
            f"surge_threshold={surge_threshold} [{surge_threshold_rule}] surge_held_by={surge_held_by} "
            f"prod_class_share={prod_class_share} ai_class_split={ai_class_split} "
            f"ai_dev_ci ~${ai_dev_ci_daily:.2f}/day projected_all_classes=${projected_all_classes:.2f}"
        )
        _emit_metrics(mtd, projected, computed_tier, self_reported, ai, projected_all_classes)
        # #2116: independent of OBSERVE_MODE/budget-tier enforcement — the
        # genesis-window gauge is a pure calendar fact, not a spend decision.
        _emit_token_alarm_window_gauge()
        _episodic.publish_dev_session_month(_cw, CALLER_CLASS_DIMENSION, month_start, now)  # #5135: the envelope's alarm

        # Phase B ships in OBSERVE mode: emit metrics + log the computed tier, but
        # do NOT write SSM or alert — lets us validate the estimate vs the real
        # AWS bill for a few days before enforcement (Phase C sets OBSERVE_MODE=false).
        if OBSERVE_MODE:
            return {
                "statusCode": 200,
                "body": json.dumps(
                    {
                        "observe_mode": True,
                        "non_ai_mtd": round(non_ai, 2),
                        "ai_mtd": round(ai, 2),
                        "ai_per_day": round(ai_daily, 2),
                        "non_ai_per_day": round(non_ai_daily, 2),
                        "mtd_total": round(mtd, 2),
                        "projected": round(projected, 2),
                        "projected_all_classes": round(projected_all_classes, 2),
                        "prod_class_share": None if prod_class_share is None else round(prod_class_share, 4),
                        "ai_dev_ci_per_day": round(ai_dev_ci_daily, 2),
                        "computed_tier": computed_tier,
                        "active_tier": prev,
                        "ceiling": effective_ceiling,
                        "surge_active": surge_active,
                        "recent_uniques": recent_uniques,
                        "surge_threshold": surge_threshold,
                        "surge_threshold_rule": surge_threshold_rule,
                        "surge_held_by": surge_held_by,
                    }
                ),
            }

        # force_tier in the event lets an AWS-Budgets action pin a floor.
        tier = computed_tier
        forced = event.get("force_tier") if isinstance(event, dict) else None
        if forced is not None:
            tier = max(tier, int(forced))

        if tier != prev:
            _write_tier(tier)
            _alert(prev, tier, mtd, projected, effective_ceiling)

        # Edge-triggered surge alert (#739 scope item 2) — fires only on the
        # engage/disengage transition, not every run, same pattern as the tier
        # alert above. `prev_surge_active` was read above, before the decision, because
        # since #3510 the decision itself depends on it (hysteresis).
        surge_flips_30d = _surge_flips_30d(now)
        if surge_active != prev_surge_active:
            _write_surge_active(surge_active, surge.engaged_at_bar)
            _emit_surge_flip()
            # This edge is part of the count the operator is being told about.
            surge_flips_30d = None if surge_flips_30d is None else surge_flips_30d + 1
            _alert_surge(surge_active, recent_uniques, mtd, projected, surge_threshold, surge_threshold_rule)
            if surge_flips_30d is not None and surge_flips_30d >= SURGE_FLIPS_30D_ALARM:
                _alert_surge_flapping(surge_flips_30d, surge_threshold, surge_threshold_rule, recent_uniques)
        elif surge.active and surge.engaged_at_bar != prev_engaged_bar:
            # #3661: NOT an edge — surge stayed on, but the bar moved and this reading
            # cleared the new one, so the state is now attributable to it. Persisting the
            # re-attribution is what stops the next run re-deciding against a bar that is
            # already retired. No SurgeFlip and no alert: nothing flipped.
            _write_surge_active(True, surge.engaged_at_bar)
        _emit_surge_flip_gauge(surge_flips_30d)

        # #822: persist the projection breakdown EVERY enforcement run (not just
        # on tier change) so the daily brief's headroom line reads THIS run's
        # burn rates, not the ones from whenever the tier last flipped. Now also
        # carries the surge state (ADR-133) so the headroom line is honest about
        # which ceiling is actually in effect.
        _write_breakdown(
            tier,
            mtd,
            projected,
            ai_daily,
            non_ai_daily,
            now,
            effective_ceiling,
            surge_active,
            recent_uniques,
            surge_threshold=surge_threshold,
            surge_threshold_rule=surge_threshold_rule,
            surge_flips_30d=surge_flips_30d,
            surge_held_by=surge_held_by,
            surge_engaged_at_bar=surge.engaged_at_bar,
            ai_class_split=ai_class_split,
            prod_class_share=prod_class_share,
            projected_all_classes=projected_all_classes,
            active_days_by_class=active_days_by_class,
        )

        return {
            "statusCode": 200,
            "body": json.dumps(
                {
                    "non_ai_mtd": round(non_ai, 2),
                    "ai_mtd": round(ai, 2),
                    "ai_per_day": round(ai_daily, 2),
                    "non_ai_per_day": round(non_ai_daily, 2),
                    "mtd_total": round(mtd, 2),
                    "projected": round(projected, 2),
                    "projected_all_classes": round(projected_all_classes, 2),
                    "prod_class_share": None if prod_class_share is None else round(prod_class_share, 4),
                    "episodic_premise_violations": premise_broken,
                    "ai_dev_ci_per_day": round(ai_dev_ci_daily, 2),
                    "tier": tier,
                    "prev_tier": prev,
                    "ceiling": effective_ceiling,
                    "surge_active": surge_active,
                    "recent_uniques": recent_uniques,
                }
            ),
        }
    except Exception as e:
        logger.error("cost_governor failed: %s", e, exc_info=True)
        raise
