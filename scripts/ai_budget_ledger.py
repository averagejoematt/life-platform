#!/usr/bin/env python3
"""scripts/ai_budget_ledger.py — the per-feature AI budget ledger (#3374 R3).

The ``deploy/emf_namespace_ledger.py`` pattern applied to Bedrock spend: **every
budget-guard AI feature carries a row naming who owns it, where its dollars land
in the attribution instrument, and — where attribution is clean — a monthly
budget the close is graded against.** The instrument is
``scripts/ai_spend_attribution.py`` (LifePlatform/AI::EstimatedCostUSD per
``LambdaFunction`` dimension, self-emitted at the ``bedrock_client`` chokepoint);
this ledger stores exactly the facts that instrument cannot derive: the mapping
from a ``budget_guard._FEATURE_CUTOFF`` feature to the dimension value(s) that
carry its spend, and the operator's ceiling for each.

THE LEDGER'S KEYS ARE EXACTLY ``_FEATURE_CUTOFF``'s KEYS PLUS ``unknown`` — the
contract test (tests/test_ai_budget_ledger_3374.py) asserts set equality, not
containment, so a NEW AI feature cannot ship without declaring its budget row,
and a row describing a deleted feature cannot survive.

THE ``unknown`` ROW IS DOWN-ONLY, FOUNDED AT $33.19 (the August 2026 actual —
8,524 unattributed calls before #2888/#2892 closed the gap; a 2026-09-01 re-read
of the same window gave $33.21, the $0.02 being late-arriving datapoints). The
committed budget may only ever move DOWN from the founding value: unattributed
spend shrinking is the proof attribution landed; growing past the ratchet reds
the close. Raising it is deliberately a two-place edit (here AND the founding
pin in the contract test) — i.e. a reviewed decision, never a drive-by.

ATTRIBUTION HONESTY (ADR-104/105 — stated, never faked). The dimension is
per-LAMBDA, so per-feature dollars exist only where feature <-> lambda is 1:1
(``attribution=EXCLUSIVE``). Features that share an emitting lambda
(``SHARED``) or have no dedicated dimension value observed (``NONE``) carry
``monthly_budget_usd=None`` and are gated only by the ADR-063 ceiling — the gap
is visible in the row, not hidden. Budgeted rows covered $41.28 of the $84.87
August stamped spend; with ``unknown`` ($33.21) the close check grades ~88% of
stamped dollars. **The true ungraded remainder is $10.38** (August stamped
$84.87 minus $74.49 graded), not the "~$1.2/mo residual" the founding PR (#3427)
stated — that figure counted only SHARED-claimed rows and missed the $9.22 that
sits in named-lambda dimensions with NO ledger row at all (#3447; see the
unclaimed-dimension check below, which is what closes that gap going forward).

THE BUDGET RULE IS DERIVED, NOT CHOSEN: ``round(max($1.00, 1.15 x founding
August actual), 2)``. 1.15 is R2's MoM growth clause (calibrated so the Jul->Aug
floor creep just trips it — see ``doc_facts_ops.monthly_close_driver_hits``);
the $1.00 floor keeps sub-dollar features from flapping the close while still
capping any of them at <0.5% of the $215 ceiling. ``validate()`` recomputes the
rule, so a budget can't drift from its stated derivation.

FOUR GUARDS WERE FOUNDING-MONTH SNAPSHOTS, NOT INVARIANTS (#3447, the Session S
calculation-proof pass) — each is now closed, at the plane named:
  (a) unclaimed dimensions were invisible — a named LambdaFunction dimension
      with real spend, claimed by NO row (EXCLUSIVE or SHARED) and not
      ``unknown`` either, passed the close silently ($9.22/10.9% of August's
      stamped dollars, 8 dimensions incl. ai-expert-analyzer $4.45,
      coach-quality-gate $2.66, remediation-agent $1.96). ``evaluate_close()``
      now sums every dimension no row claims and reds above a floor.
  (b) the down-only ``unknown`` ratchet checked only the FOUNDING pin, so
      ratchet-to-$5-then-reraise-to-$20 (still <= founding $33.19) was a
      quiet one-file edit. The contract test now pins the CURRENT committed
      value too (equality, not <=), so ANY move off it — up or down, anywhere
      in the range — requires touching the test file as well.
  (c) absence graded as a quiet pass — ``spend.get(k, 0.0)`` reads $0.00 for a
      dead or renamed emitter forever. A founding->=$1 EXCLUSIVE row reading
      $0.00 now fails as a probable absent/renamed emitter, not a clean bill.
  (d) the secrets population in the R1 cost-surface plane counts
      ``tests/test_secret_references.KNOWN_SECRETS`` — a CODE-REFERENCE
      registry (lambdas/+mcp/ scan) — and calls it the billable estate; the
      live Secrets Manager estate already disagrees (28 registry vs 26 live,
      and ``life-platform/github-billing`` is live+billed but referenced only
      from ``deploy/``, outside the scan). ``scripts/monthly_close.py`` now
      prints a read-only registry-vs-estate reconciliation line at close.

ENFORCEMENT PLANES (no new alarm, cron, or runtime — #3374's constraint):
  * pre-merge  — the contract test (set equality, down-only unknown incl. the
                 current-value pin, rule conformance, mutation controls);
  * at close   — ``scripts/monthly_close.py`` step [5/5] evaluates this ledger
                 (unclaimed dimensions, per-budget overage, absent-emitter
                 flags, the down-only ratchet) against its own attribution run
                 and exits 1 on any failure, plus a separate secrets
                 registry-vs-estate line; standalone form:
                 ``python3 scripts/ai_budget_ledger.py --month 2026-09``
                 (read-only CloudWatch, via the instrument).

Usage
-----
    python3 scripts/ai_budget_ledger.py --check          # structural, no AWS
    python3 scripts/ai_budget_ledger.py --month 2026-09  # close-time grade
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUDGET_GUARD_PATH = ROOT / "lambdas" / "ai" / "budget_guard.py"

# ── attribution classes ──────────────────────────────────────────────────────
EXCLUSIVE = "exclusive"  # the row's keys carry ONLY this feature's spend → budgeted
SHARED = "shared"  # keys carry >1 feature's spend → per-feature dollars don't exist
NONE = "none"  # no dedicated dimension value observed for this feature
ATTRIBUTION_KINDS = (EXCLUSIVE, SHARED, NONE)

UNKNOWN_KEY = "unknown"
# The August 2026 actual for the unattributed bucket — the down-only ratchet's
# founding value. The committed unknown budget below may equal it or move DOWN;
# tests/test_ai_budget_ledger_3374.py pins this literal too, so a raise is a
# two-file, reviewed act.
UNKNOWN_FOUNDING_USD = 33.19

# R2's MoM growth clause, reused as the per-feature headroom over the founding
# month; the floor keeps sub-dollar rows from flapping the close.
GROWTH_FACTOR = 1.15
BUDGET_FLOOR_USD = 1.00

FOUNDING_WINDOW = "2026-08"  # ai_spend_attribution --month 2026-08, run 2026-09-01

# #3447 leg (a): a named LambdaFunction dimension with real spend, claimed by NO
# row's attribution_keys and not `unknown` either, is invisible to every check
# above — reusing the $1 floor keeps a handful of cents from flapping the close
# while still catching the founding $9.22/8-dimension escape (each of those
# dimensions individually clears $1).
UNCLAIMED_DIMENSION_FLOOR_USD = BUDGET_FLOOR_USD

# #3447 leg (c): a row whose founding month cleared this floor is a KNOWN-ACTIVE
# emitter — reading exactly $0.00 later is not a clean bill, it is indistinguishable
# from the emitter being dead or renamed (the class the same finding's leg (a) sees
# from the other side: the renamed lambda's dollars land as an unclaimed dimension).
ABSENT_EMITTER_FOUNDING_FLOOR_USD = BUDGET_FLOOR_USD


def _row(*, owner, attribution, attribution_keys=(), founding_usd=None, monthly_budget_usd=None, note):
    return {
        "owner": owner,  # the module that gates on this feature (budget_guard.allow site)
        "attribution": attribution,  # EXCLUSIVE / SHARED / NONE — see module docstring
        "attribution_keys": tuple(attribution_keys),  # LifePlatform/AI LambdaFunction dimension values
        "founding_usd": founding_usd,  # measured spend over attribution_keys, FOUNDING_WINDOW
        "monthly_budget_usd": monthly_budget_usd,  # the close ceiling; None = not per-feature gateable
        "note": note,
    }


LEDGER: dict[str, dict] = {
    # ── band 1: internal/dev AI ──────────────────────────────────────────────
    "ensemble": _row(
        owner="lambdas/coach/coach_ensemble_digest.py",
        attribution=EXCLUSIVE,
        attribution_keys=("coach-ensemble-digest",),
        founding_usd=0.25,
        monthly_budget_usd=1.00,
        note="cross-coach meta-synthesis; single-purpose lambda, clean 1:1 attribution",
    ),
    "chronicle_editor": _row(
        owner="lambdas/ai/margaret_editor_pass.py",
        attribution=SHARED,
        attribution_keys=("wednesday-chronicle",),
        note="runs inside the wednesday-chronicle lambda alongside the `chronicle` feature — "
        "one dimension value, two features; Aug combined $0.29",
    ),
    "coherence_semantic": _row(
        owner="lambdas/operational/coherence_sentinel_lambda.py",
        attribution=EXCLUSIVE,
        attribution_keys=("life-platform-coherence-sentinel",),
        founding_usd=0.02,
        monthly_budget_usd=1.00,
        note="the sentinel's advisory Haiku read; single-purpose lambda",
    ),
    "eyeball_estimate": _row(
        owner="lambdas/experiment/eyeball_calibration.py",
        attribution=NONE,
        note="meal-photo vision probe; no dedicated LambdaFunction value observed in the founding window — "
        "spend lands under its host lambda's key. Budget at first close with a dedicated signal",
    ),
    "conversation_enrichment": _row(
        owner="lambdas/ai/conversation_enrichment.py",
        attribution=SHARED,
        attribution_keys=("journal-enrichment",),
        note="hosted by journal-enrichment AND journal-analyzer, both of which run other AI — "
        "per-feature dollars not separable; Aug journal-enrichment $0.01",
    ),
    "comprehension_qa": _row(
        owner="qa/comprehension_qa.py",
        attribution=EXCLUSIVE,
        attribution_keys=("comprehension_qa",),
        founding_usd=0.00,
        monthly_budget_usd=1.00,
        note="#4182 M4: the newcomer-comprehension judge — a blind Haiku reader + a text-only "
        "grader over the six flagship doors, once per visual-qa.yml fire. Did not exist in the "
        "founding window, so $0 stamped; dedicated allowlisted CI label (#2888), same pattern as "
        "visual_ai_qa/reader_truth_qa above but band 1 (advisory triage signal, not a deploy gate)",
    ),
    "charter_judge": _row(
        owner="lambdas/training/charter_ai.py",
        attribution=SHARED,
        attribution_keys=("life-platform-mcp-warmer",),
        note="#5084/#5072: the charter's panel-rubric judge, the WEEKLY real-plan grade — one Sonnet call per plan with "
        "every seat in it, the real plan + 4 negative controls, then the food plan + 2 (#5110), back-to-back, the cached "
        "charter block written once and read by the rest. Hosted by life-platform-mcp-warmer's PanelWeeklyGrade rule "
        "(mcp_stack, Monday 15:30Z): in a Lambda the dimension is the function name, and the warmer also carries the "
        "02:00Z nightly pre-draft's AI, so the key is SHARED (no per-feature dollars). Estimate (#5110): ~$0.30 a "
        "weekly run, ~$1.30/month",
    ),
    "charter_judge_gate": _row(
        owner="lambdas/training/panel_judge.py",
        attribution=NONE,
        note="#5072: the same judge as the CI regression gate over the golden plan cases (band 3, an operator-truth CI "
        "gate). Path-filtered to charter / engine-template / skill / coach-prompt changes, so it bills only on those "
        "merges; lands under the ci (or dev-session) caller class. Estimate: ~$0.30 a run (8 cases: 5 training, 3 food)",
    ),
    "structured_forecast": _row(
        owner="lambdas/coach/structured_round.py",
        attribution=NONE,
        note="#6408: the weekly structured prediction round — ONE Sonnet call a week (two if the first reply is refused), "
        "built dark: no host Lambda or schedule yet, so no LambdaFunction dimension exists and the row is not per-feature "
        "gateable here. Its ceiling is the owner's $0.75 a month (2026-11-29), which is under this ledger's $1 floor, so "
        "the PRODUCER enforces it: structured_prediction_policy.MONTHLY_ALLOWANCE_USD against the cost recorded on the "
        "month's own round rows, with a refused round recorded as missed. Measured: $0.035 a round (5,730 tok in / "
        "1,217 out), about $0.15 a month",
    ),
    "nutrition_critics": _row(
        owner="lambdas/health/nutrition_critics_ai.py",
        attribution=SHARED,
        attribution_keys=("life-platform-mcp",),
        note="#5114: the nutrition critics' model layer — three short Haiku narratives per get_deficit_sustainability "
        "call (the plan, Hevy and benchmark readers of that tool pass critics_model=False), inside the MCP Lambda "
        "beside plan_critics, so the dimension is shared. Band 1: $0 while the tier is >= 1. Estimate: ~$0.006 per "
        "call (3 x ~1,250 tok in / ~150 out on Haiku 4.5), ~1-3 calls a day = $0.2-0.55/mo at tier 0",
    ),
    "charter_retro": _row(
        owner="lambdas/training/charter_ai.py",
        attribution=NONE,
        note="#5084: the block retro (#5079) — the judge's rubric, one call per seat, once per block from the "
        "/training-review skill on a workstation, so its spend lands under dev-session. Estimate: $0.0746 per retro",
    ),
    # ── band 2: reader narrative ─────────────────────────────────────────────
    "coach_narrative": _row(
        owner="lambdas/coach/coach_narrative_orchestrator.py",
        attribution=EXCLUSIVE,
        attribution_keys=(
            "coach-narrative-orchestrator",
            "coach-state-updater",
            "coach-history-summarizer",
            "coach-daily-reflection",
            "elena-state-updater",
        ),
        founding_usd=10.05,
        monthly_budget_usd=11.56,
        note="the coach pipeline as a group — orchestrator/history-summarizer/elena-state-updater "
        "gate on coach_narrative directly; state-updater and daily-reflection are stages of the "
        "same pipeline with no other feature's spend (#4583, 2026-10-23: coach-daily-reflection "
        "now runs only the board's daily moves — its per-coach reflection calls are retired)",
    ),
    "state_of_matthew": _row(
        owner="lambdas/compute/state_of_matthew_lambda.py",
        attribution=EXCLUSIVE,
        attribution_keys=("state-of-matthew",),
        founding_usd=0.04,
        monthly_budget_usd=1.00,
        note="weekly brief narration; single-purpose lambda",
    ),
    "daily_debrief": _row(
        owner="lambdas/emails/daily_debrief_lambda.py",
        attribution=EXCLUSIVE,
        attribution_keys=("daily-debrief",),
        founding_usd=0.07,
        monthly_budget_usd=1.00,
        note="single-purpose lambda",
    ),
    "chronicle": _row(
        owner="lambdas/emails/wednesday_chronicle_lambda.py",
        attribution=SHARED,
        attribution_keys=("wednesday-chronicle",),
        note="shares its lambda's dimension value with chronicle_editor (Margaret's pass) — see that row",
    ),
    "horizons_retrospective": _row(
        owner="lambdas/reading/horizons_retrospective.py",
        attribution=NONE,
        note="the Mind coach's weekly grounded retrospective; no dedicated LambdaFunction value observed "
        "in the founding window — spend lands under its host lambda's key",
    ),
    "coach_nudge": _row(
        owner="lambdas/coach/coach_nudge_engine.py",
        attribution=EXCLUSIVE,
        attribution_keys=("coach-nudge",),
        founding_usd=0.00,
        monthly_budget_usd=1.00,
        note="dedicated coach-nudge lambda (email_stack); $0 stamped in the founding window — "
        "the floor budget means growth past $1/mo gets a look at close",
    ),
    "plan_critics": _row(
        owner="mcp/tools_plan.py",
        attribution=SHARED,
        attribution_keys=("life-platform-mcp",),
        note="#3752: the four debrief critics — four short Haiku calls per drafted routine, at most once a night, "
        "inside the MCP Lambda. EXCLUSIVE with a $1 floor budget until #5114 (2026-10-19) wired the nutrition "
        "critics' narrative into the same Lambda: life-platform-mcp now carries two features' spend, so per-feature "
        "dollars no longer exist for either and the row is SHARED (gated by the ADR-063 ceiling). "
        "Re-measure from LifePlatform/AI::EstimatedCostUSD{LambdaFunction=life-platform-mcp}",
    ),
    "charter_narrative": _row(
        owner="lambdas/training/charter_ai.py",
        attribution=NONE,
        note="#5084: the plan's charter-frame explanation lines, three back-to-back Haiku calls a night in the nightly "
        "pre-draft. Its expected host is life-platform-mcp-warmer (mcp_stack: the NightlyPredraft rule targets the warmer), "
        "where the pre-draft's plan_critics stage also runs — the lane that wires the first call reconciles the two rows' "
        "attribution in the same PR. Estimate: $0.0154/night cached (~$0.46/mo)",
    ),
    "coach_vision": _row(
        owner="lambdas/coach/coach_vision.py",
        attribution=EXCLUSIVE,
        attribution_keys=("coach-vision",),
        founding_usd=0.00,
        monthly_budget_usd=1.00,
        note="#3759: the Monday coach-vision read over the progress photos — ONE Haiku vision call a week with up to "
        "six camera JPEGs, inside its own single-purpose Lambda (coach-vision), which makes no other Bedrock call. "
        "Did not exist in the founding window, so $0 stamped; the floor budget means growth past $1/mo gets a look "
        "at close. Re-measure from LifePlatform/AI::EstimatedCostUSD{LambdaFunction=coach-vision}",
    ),
    "coach_diary_reaction": _row(
        owner="lambdas/coach/coach_diary_reaction.py",
        attribution=SHARED,
        attribution_keys=("telegram-coach-worker",),
        note="telegram-coach-worker carries diary reactions, social reactions AND coach chat replies — "
        "one dimension value, several features; Aug combined $0.39",
    ),
    "coach_social_reaction": _row(
        owner="lambdas/coach/coach_diary_reaction.py",
        attribution=SHARED,
        attribution_keys=("telegram-coach-worker",),
        note="see coach_diary_reaction — same worker, same dimension value",
    ),
    "semantic_recall": _row(
        owner="lambdas/ai/semantic_recall.py",
        attribution=SHARED,
        attribution_keys=(),
        note="call sites spread across site-api-ai (ask retrieval), the recall indexer, reading "
        "resonance and recall-freshness QA — spend lands under several host keys each shared "
        "with other features",
    ),
    # ── ingest-path processing (#4643): hard-stop only, by declaration ───────
    # Founding values are the measured LifePlatform/AI::EstimatedCostUSD for FOUNDING_WINDOW
    # (2026-08), read 2026-10-10 alongside Sep and Oct-to-date so the note can say what the
    # founding month did not show.
    "journal_enrichment": _row(
        owner="lambdas/ingestion/journal_enrichment_lambda.py",
        attribution=SHARED,
        attribution_keys=("journal-enrichment",),
        note="the Notion-journal Haiku extraction; the journal-enrichment lambda also runs conversation_enrichment "
        "and coach_diary_reaction, so per-feature dollars are not separable. Lambda total Aug $0.011, Sep $0.010",
    ),
    "social_enrichment": _row(
        owner="lambdas/ingestion/social_enrichment_lambda.py",
        attribution=SHARED,
        attribution_keys=("social-enrichment",),
        note="the inbound-social Haiku extraction; the social-enrichment lambda also runs coach_social_reaction. "
        "$0.00 Aug, Sep and Oct-to-date — no live social source has a provisioned channel yet",
    ),
    "broadcast_sensitivity": _row(
        owner="lambdas/privacy/broadcast_sensitivity_gate.py",
        attribution=EXCLUSIVE,
        attribution_keys=("youtube-social-ingestion", "bluesky-social-ingestion"),
        founding_usd=0.00,
        monthly_budget_usd=1.00,
        note="the auto-publish gate's off-topic Haiku layer, the only AI either social ingestion lambda makes. "
        "$0.00 Aug, Sep and Oct-to-date (no channel provisioned); the floor budget means growth past $1/mo gets a look",
    ),
    "training_notes": _row(
        owner="lambdas/training/training_notes_llm.py",
        attribution=EXCLUSIVE,
        attribution_keys=("hevy-backfill",),
        founding_usd=0.00,
        monthly_budget_usd=1.00,
        note="the training-note extractor's Haiku tail — the only AI hevy-backfill makes. $0.00 in the founding "
        "window (the Bedrock grant was missing until #3768), Sep $0.035; worst case both cap lanes full is ~$0.61/mo "
        "(training_notes_llm.MONTHLY_CAP_DERIVATION). The bulk sweep run from a workstation lands under dev-session",
    ),
    # ── band 3: irreducible reader promises + CI gates ───────────────────────
    "reader_truth_qa": _row(
        owner="lambdas/operational/reader_truth_qa.py",
        attribution=EXCLUSIVE,
        attribution_keys=("reader-truth-qa", "life-platform-qa-smoke"),
        founding_usd=8.45,
        monthly_budget_usd=9.72,
        note="two copies of the SAME gate by design (#2888): the CI label reader-truth-qa + the "
        "nightly qa-smoke lambda, whose only AI is this gate",
    ),
    "visual_ai_qa": _row(
        owner="qa/visual_ai_qa.py",
        attribution=EXCLUSIVE,
        attribution_keys=("visual-ai-qa",),
        founding_usd=3.11,
        monthly_budget_usd=3.58,
        note="the Claude-vision CI judge; dedicated allowlisted CI label (#2888)",
    ),
    "website_ai": _row(
        owner="lambdas/web/site_api_ai_lambda.py",
        attribution=SHARED,
        attribution_keys=("life-platform-site-api-ai", "life-platform-ai-quality-canary"),
        note="life-platform-site-api-ai also carries semantic_recall's ask-retrieval spend — "
        "not separable per-feature; Aug combined $0.47",
    ),
    "daily_brief_ai": _row(
        owner="lambdas/emails/daily_brief_lambda.py",
        attribution=EXCLUSIVE,
        attribution_keys=("daily-brief",),
        founding_usd=19.29,
        monthly_budget_usd=22.18,
        note="the largest attributed line ($19.29 Aug) — 'protect longest' by design, but growth "
        "past +15% MoM is exactly what the close should see",
    ),
    # ── the residual bucket: DOWN-ONLY ───────────────────────────────────────
    UNKNOWN_KEY: _row(
        owner="lambdas/ai/bedrock_client.py::feature_name() residual",
        attribution=EXCLUSIVE,
        # #4589: `dev-session` is the SAME residual, now named — feature_name() books an unlabelled
        # WORKSTATION call there instead of `unknown`. Claimed here so the ratchet keeps grading the
        # dollars it always graded (continuous with the founding month) and the dimension is never
        # an unclaimed one at close. #5136: `fresh-eyes-discovery` likewise — the weekly CI survey
        # was the last caller still in `unknown` after #4589, now named under its own label.
        attribution_keys=("unknown", "dev-session", "fresh-eyes-discovery"),
        founding_usd=UNKNOWN_FOUNDING_USD,
        monthly_budget_usd=33.19,
        note="every call that reaches the chokepoint with no lambda name and no allowlisted CI label "
        "(`dev-session` when the caller class says workstation, #4589; `unknown` otherwise). "
        "DOWN-ONLY: shrinking is the proof attribution landed (ratchet the budget down when it does); "
        "growing past the committed value reds the close",
    ),
}


# ── derivation guard: the feature vocabulary comes from budget_guard, by AST ──
def budget_guard_features() -> frozenset:
    """The keys of ``_FEATURE_CUTOFF`` — lifted by AST, never hand-restated."""
    tree = ast.parse(BUDGET_GUARD_PATH.read_text(encoding="utf-8"), filename=str(BUDGET_GUARD_PATH))
    for node in ast.walk(tree):
        targets: list[str] = []
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        if "_FEATURE_CUTOFF" in targets and isinstance(getattr(node, "value", None), ast.Dict):
            keys = frozenset(k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str))
            if keys:
                return keys
    raise ValueError(f"_FEATURE_CUTOFF not found (or empty) in {BUDGET_GUARD_PATH} — the R3 derivation rotted")


def claimed_attribution_keys() -> frozenset:
    """Every ``LambdaFunction`` dimension value ANY row claims (EXCLUSIVE or
    SHARED — both name which dimension values carry their spend, even where
    SHARED means the per-feature split isn't separable). A live spend dimension
    outside this set and outside ``unknown`` is claimed by nothing (#3447 leg a)."""
    keys: set[str] = set()
    for row in LEDGER.values():
        keys.update(row["attribution_keys"])
    return frozenset(keys)


def expected_budget(founding_usd: float) -> float:
    """The stated budget rule — recomputed, so a stamped budget can't drift from it."""
    return round(max(BUDGET_FLOOR_USD, GROWTH_FACTOR * founding_usd), 2)


def validate() -> list[str]:
    """Structural failures in the committed ledger (no AWS). Empty list = sound."""
    failures: list[str] = []
    features = budget_guard_features()
    expected_keys = set(features) | {UNKNOWN_KEY}
    if set(LEDGER) != expected_keys:
        missing = sorted(expected_keys - set(LEDGER))
        extra = sorted(set(LEDGER) - expected_keys)
        if missing:
            failures.append(f"features with no ledger row (a new AI feature must declare its budget row): {missing}")
        if extra:
            failures.append(f"ledger rows for features budget_guard no longer declares: {extra}")

    for name, row in sorted(LEDGER.items()):
        if row["attribution"] not in ATTRIBUTION_KINDS:
            failures.append(f"{name}: unknown attribution kind {row['attribution']!r}")
        if row["attribution"] == EXCLUSIVE:
            if not row["attribution_keys"]:
                failures.append(f"{name}: EXCLUSIVE with no attribution_keys")
            if row["founding_usd"] is None or row["monthly_budget_usd"] is None:
                failures.append(f"{name}: EXCLUSIVE rows must carry founding_usd + monthly_budget_usd")
            elif name != UNKNOWN_KEY and abs(row["monthly_budget_usd"] - expected_budget(row["founding_usd"])) > 0.005:
                failures.append(
                    f"{name}: budget ${row['monthly_budget_usd']} does not follow the stated rule "
                    f"round(max({BUDGET_FLOOR_USD}, {GROWTH_FACTOR} x {row['founding_usd']}), 2) = "
                    f"${expected_budget(row['founding_usd'])}"
                )
        elif row["monthly_budget_usd"] is not None:
            failures.append(f"{name}: a {row['attribution']} row cannot carry a budget — per-feature dollars don't exist for it")

    # down-only unknown ratchet
    unknown = LEDGER.get(UNKNOWN_KEY)
    if unknown and unknown["monthly_budget_usd"] is not None and unknown["monthly_budget_usd"] > UNKNOWN_FOUNDING_USD:
        failures.append(
            f"unknown budget ${unknown['monthly_budget_usd']} exceeds the down-only founding value "
            f"${UNKNOWN_FOUNDING_USD} — unattributed spend may shrink, never grow (#3374 R3)"
        )

    # no attribution key may be claimed EXCLUSIVE-ly by two different rows
    claimed: dict[str, str] = {}
    for name, row in sorted(LEDGER.items()):
        if row["attribution"] != EXCLUSIVE:
            continue
        for key in row["attribution_keys"]:
            if key in claimed:
                failures.append(f"attribution key {key!r} claimed exclusively by both {claimed[key]} and {name}")
            claimed[key] = name
    return failures


def evaluate_close(attribution: dict) -> list[str]:
    """Close-time failures, given ``ai_spend_attribution.py --json`` output.

    Grades every budgeted (EXCLUSIVE) row's summed spend against its budget, and
    the ``unknown`` bucket against the down-only ratchet. Absence is failure,
    never success: an empty measurement or a missing ``unknown`` datapoint is
    indistinguishable from a broken query and reds the close.

    #3447 adds two more close-time invariants the founding ledger didn't have:
      (a) a named dimension with real spend, claimed by no row and not
          ``unknown``, is invisible to every check above — sum it and red
          above ``UNCLAIMED_DIMENSION_FLOOR_USD``;
      (c) a founding->=$1 EXCLUSIVE row reading exactly $0.00 is graded as a
          probable dead or renamed emitter, not a clean bill (``unknown`` is
          exempt — a $0.00 unknown means attribution reached 100%, the
          ratchet's own success state, not an absence)."""
    failures: list[str] = []
    rows = attribution.get("features") or []
    spend = {r["feature"]: float(r.get("cost_usd") or 0.0) for r in rows}
    if not spend or sum(spend.values()) <= 0:
        failures.append("attribution returned no stamped spend — indistinguishable from a broken query; close by hand")
        return failures
    if UNKNOWN_KEY not in spend:
        failures.append(
            "no `unknown` datapoint in the window — either the attribution query is broken, or attribution "
            "reached 100% (if so: ratchet the unknown budget toward $0 in scripts/ai_budget_ledger.py first)"
        )
    for name, row in sorted(LEDGER.items()):
        budget = row["monthly_budget_usd"]
        if budget is None:
            continue
        actual = sum(spend.get(k, 0.0) for k in row["attribution_keys"])
        if actual > budget + 0.005:
            over = "the down-only unknown ratchet" if name == UNKNOWN_KEY else "its budget"
            failures.append(
                f"{name}: ${actual:.2f} over {over} ${budget:.2f} "
                f"(keys {', '.join(row['attribution_keys'])}) — name the driver or raise the budget deliberately"
            )

    # (c) absent/renamed-emitter flag: a founding->=$1 EXCLUSIVE row reading
    # exactly $0.00 this window is graded as a probable dead or renamed emitter.
    for name, row in sorted(LEDGER.items()):
        if name == UNKNOWN_KEY or row["attribution"] != EXCLUSIVE:
            continue
        founding = row["founding_usd"]
        if founding is None or founding < ABSENT_EMITTER_FOUNDING_FLOOR_USD:
            continue
        actual = sum(spend.get(k, 0.0) for k in row["attribution_keys"])
        if actual <= 0.0:
            failures.append(
                f"{name}: founding ${founding:.2f} but $0.00 this window across keys "
                f"{', '.join(row['attribution_keys'])} — flagged as an absent or renamed emitter, not a pass "
                f"(#3447 leg c; a renamed lambda's dollars would surface as an unclaimed dimension below)"
            )

    # (a) unclaimed named dimensions: real spend under a LambdaFunction value no
    # row claims and that isn't `unknown` either — invisible to every check above.
    claimed = claimed_attribution_keys()
    unclaimed = {k: v for k, v in spend.items() if k != UNKNOWN_KEY and k not in claimed and v > 0}
    unclaimed_total = sum(unclaimed.values())
    if unclaimed and (
        unclaimed_total > UNCLAIMED_DIMENSION_FLOOR_USD or any(v > UNCLAIMED_DIMENSION_FLOOR_USD for v in unclaimed.values())
    ):
        named = ", ".join(f"{k} (${v:.2f})" for k, v in sorted(unclaimed.items(), key=lambda kv: -kv[1]))
        failures.append(
            f"unclaimed named dimension(s) outside every ledger row and outside `unknown`, total "
            f"${unclaimed_total:.2f}: {named} — declare a ledger row for each or fold it into an existing "
            f"row's attribution_keys (#3447 leg a)"
        )
    return failures


def _attribution_json(month: str) -> dict:
    script = ROOT / "scripts" / "ai_spend_attribution.py"
    r = subprocess.run(
        [sys.executable, str(script), "--month", month, "--json", "--no-authoritative"],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ai_spend_attribution.py exited {r.returncode}: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Per-feature AI budget ledger (#3374 R3).")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="structural validation only (no AWS)")
    g.add_argument("--month", help="grade a calendar month YYYY-MM against the ledger (read-only CloudWatch)")
    args = ap.parse_args(argv)

    failures = validate()
    for f in failures:
        print(f"STRUCTURAL FAIL: {f}")
    if args.check:
        if not failures:
            budgeted = sum(1 for r in LEDGER.values() if r["monthly_budget_usd"] is not None)
            print(
                f"ledger sound: {len(LEDGER)} rows ({budgeted} budgeted), unknown down-only at ${LEDGER[UNKNOWN_KEY]['monthly_budget_usd']}"
            )
        return 1 if failures else 0

    close_failures = evaluate_close(_attribution_json(args.month))
    for f in close_failures:
        print(f"CLOSE FAIL [{args.month}]: {f}")
    if not close_failures:
        print(f"close [{args.month}]: every budgeted feature within its ledger budget; unknown within the down-only ratchet")
    return 1 if (failures or close_failures) else 0


if __name__ == "__main__":
    raise SystemExit(main())
