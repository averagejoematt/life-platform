# Life Platform — AI Model Strategy

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-10-10

This page decides which model each AI job runs on: a frontier Claude model, a cheap Claude model, an open-weight model, a batch job or a cached prefix. It also records how a job moves from one to another. The decision itself is **ADR-161** (`docs/DECISIONS.md`). The work is epic **#4768**. Budget mechanics (ceiling, tiers, governor) stay in `docs/COST_TRACKER.md` and ADR-063/125/133.

## 1. Where the money goes

Cost Explorer, 2026-09-10 → 2026-10-10, measured 2026-10-10:

```bash
aws ce get-cost-and-usage --time-period Start=2026-09-10,End=2026-10-10 --granularity MONTHLY \
  --metrics UnblendedCost --group-by Type=DIMENSION,Key=SERVICE
# Bedrock by usage type: the same, filtered to the two Claude services, grouped by USAGE_TYPE
```

| Line | 30-day $ | Note |
|---|---|---|
| Claude Haiku 4.5 (Bedrock) | 57.40 | Structured and internal tier, CI judges, remediation |
| Claude Sonnet 4.6 (Bedrock) | 59.55 | Reader voice. Includes the Oct 1–2 Story Desk rebuild (~$45 over two days) |
| CloudWatch | 27.09 | Largest non-AI line |
| Secrets Manager | 12.10 | Credential churn, #4641 |
| Everything else | ~10 | |

The same Bedrock spend by usage type:

| Usage type | $ |
|---|---|
| Uncached input | 69.13 (59%) |
| Output | 36.12 |
| Cache write (5 min + 1 h) | 7.86 |
| Cache read | 3.84 |

Two consequences:

- **Sonnet's cache reads were $0.31 against $35.97 of uncached Sonnet input.**
- **Most Haiku `cache_control` markers do nothing.** Their prefixes are under Haiku 4.5's 4,096-token floor (`lambdas/ai/prompt_cache.py`). The daily brief's shared prefix (~784 tokens) is under Sonnet 4.6's 1,024 floor, and #2888 priced that whole prize at about $1/mo (`lambdas/ai/ai_calls.py:228`).

Steady state is about $1.5–3 a day of AI. The governor projected about $140 for October against the $215 ceiling.

## 2. What's on the shelf (us-west-2, checked 2026-10-10)

Commands: `aws bedrock list-inference-profiles --region us-west-2` and `aws bedrock list-foundation-models --region us-west-2`.

Prices are list prices per 1M tokens (input / output). **Unverified (†) until the epic's probes run.** The AWS pricing page did not render for the research, so † figures come from AWS docs fragments and third-party trackers.

| Model | Access | $ in / out | Cache floor | Notes |
|---|---|---|---|---|
| Claude Sonnet 4.6 | `us.` profile | 3.30 / 16.50 (`us.`) | 1,024 | Today's narrative tier |
| Claude Haiku 4.5 | `us.` profile | 1.10 / 5.50 (`us.`) | 4,096 | Today's structured tier |
| **Claude Haiku 5.5** | `us.` / `global.` | 0.10 / 0.50 † | 512 | Model card lists **no structured outputs, no Batch** †. Tokenizer ~30% more tokens † |
| **Claude Sonnet 5.5** | `us.` / `global.` | 2 / 10 † | 512 | |
| gpt-oss-120b | **in-region** | 0.15 / 0.60 † | — | Structured outputs, tools |
| gpt-oss-20b | **in-region** | 0.07 / 0.30 † | — | |
| gpt-oss-safeguard-20b / 120b | **in-region** | † | — | Classifies against a written policy |
| Qwen3-32B | **in-region** | ~0.15 / 0.60 † | — | |
| Nova Micro (not open-weight) | `us.` profile | 0.035 / 0.14 † | 1K | Caches |
| Llama 4 Maverick / Scout | `us.` profile | ~0.24 / 0.97 † | — | No structured outputs |

`global.` Claude profiles are about 10% cheaper than `us.`, but they route requests outside the US. That needs an owner ruling (a row on #4768); this page assumes `us.`.

## 3. The policy

Ask in order. The first yes decides.

1. **Can code compute it?** Then use no model. ADR-104: numbers are computed, and the model only narrates them.
2. **Is it a safety or privacy gate** (the hazard gate, privacy filters, grounded generation)? It is never moved to a cheaper model. A cheaper model may only be **added** as an extra layer, after an eval on `fixtures/safety_eval/`.
3. **Is it reader-facing voice or narrative, or a multi-turn agent?** Use the **narrative tier**: Sonnet. It moves to Sonnet 5.5 only on a swap eval plus the owner's blind read (#4775). Opus and Fable are for dev sessions only, never runtime.
4. **Is it structured** (extract, classify, judge, tag, internal summary)? Use the **workhorse tier**: Haiku 5.5 (#4772). Where a strict schema is required and Haiku 5.5 can't do it, use Haiku 4.5, or gpt-oss-120b if the trial adopts it.
5. **Is it trivial** (liveness ping, one-label classification)? Use the **economy tier**: gpt-oss-20b or Nova Micro, only if the trial adopts one. Otherwise use workhorse.
6. **Overlays, applied after the tier is chosen:**
   - **Cache** when the shared prefix is at or above the running model's floor, it is byte-stable, and there are 2+ calls inside the TTL. This is the #3139 rule. Proof is `AnthropicCacheReadTokens` and `PromptCacheNoOp`, never the presence of a marker (#4778).
   - **Batch** when the job is deferrable and has ≥100 records for one model in one job. That means bulk rebuilds and backfills, not daily crons (#4777). Batch and caching don't combine.
7. **Swaps** are per feature, through the registry (#4770). Each lands only after the swap eval (#4771) shows non-inferior quality with n and an interval, and with every deterministic gate passing (ADR-104/105). A cheaper path skips no gate (ADR-132).

## 4. Open-weight models, honestly

Once the workhorse tier is on Haiku 5.5, it costs about $5 a month. Open-weight models can then save about **$1–3/mo**, so price is not their case. They are trialled (#4776) for four other reasons:

- **In-region processing.** gpt-oss and Qwen3 run in us-west-2 itself; Claude's `us.` profiles route across US regions.
- **Strict JSON**, where Haiku 5.5 lacks it.
- **A second provider** when Claude is throttled or down.
- **Guard classifiers built for the job** (gpt-oss-safeguard), as an extra layer only. This is a row on #4768.

| Model | Trial role |
|---|---|
| gpt-oss-120b | Workhorse challenger and outage fallback: coach quality gate, coach state updater, coherence sentinel |
| gpt-oss-20b | Economy tier |
| Qwen3-32B | Second-family challenger, so a result isn't one vendor's luck |
| Nova Micro | Economy challenger (not open-weight) |

**Not trialled:**

- Llama 4: no structured outputs.
- DeepSeek-R1: priced like a reasoning model and weak at tools.
- Mistral Large 3: costs more than Haiku 5.5.
- Gemma: weak tool use.
- Bedrock Intelligent Prompt Routing: it can't pair these with Claude 5.5.
- Distillation: serving the result is poor value at this volume.

**Kill criterion.** Adopt for a feature only if all of these hold. Otherwise the spike closes not-realized, with its table.

- Quality is non-inferior to the feature's current model — Haiku 4.5 on all three (owner ruling 2026-10-23 on #4776; it was Haiku 5.5, whose account access is still refused, #4772) — with n and an interval.
- Every gate passes.
- It is **either** ≥30% cheaper **or** it delivers a named non-price benefit.

### The trial table (#4776) — pre-filled, not run

The adapter, the price rows, the IAM rows and the replay harness for the three features landed with #4776, and the IAM rows are **live**. A read-only scan on 2026-10-23 found all five ARNs on every `BedrockInvoke` statement: 52 roles across Compute, Email, Ingestion, Mcp, Operational and Serve. The eval has **not run**. Its first baseline was Haiku 5.5, and this account's agreement for that model is still `NOT_AVAILABLE` (`get-foundation-model-availability`, 2026-10-23; #4772).

**Owner ruling 2026-10-23: test against current Haiku 4.5.** That is what all three features run on today (`model_routing.model_for` → `claude-haiku-4-5-20251001`), so the harness's default incumbent already is the baseline. Each cell below is filled in from `tests/model_swap_eval.py --feature <f> --incumbent claude-haiku-4-5-20251001 --candidate <c>`. Thresholds are the harness's own: `MARGIN` 0.10, so the Wilson 95% lower bound of the candidate's preference share must be ≥ 0.40, and a candidate gate failure blocks whatever the judge says. The price arm is arithmetic on the chokepoint's rows (`bedrock_client.PRICES`, every open-weight row **unverified †**) against `haiku` ($1.00 / $5.00). Against that baseline every candidate clears the ≥30% bar by a wide margin. So the price arm no longer filters anything here, and the verdict turns on quality and the gates. Against Haiku 5.5 ($0.10 / $0.50) gpt-oss-120b and Qwen3-32B would be dearer. A Haiku 4.5 adoption therefore does not carry over to a 5.5 workhorse; that comparison is re-run when #4772 lands.

| Feature (n) | Candidate | $ in / out vs Haiku 4.5 † | Price arm (≥30% cheaper) | Non-price benefit it must show | Quality: p, Wilson 95% ≥ 0.40 | Every gate | Verdict |
|---|---|---|---|---|---|---|---|
| coach_quality_gate (45) | gpt-oss-120b | 0.15 / 0.60 = −85% / −88% | yes | — | not run | not run | not run — owner-run, commands below |
| coach_quality_gate (45) | gpt-oss-20b | 0.07 / 0.30 = −93% / −94% | yes | — | not run | not run | not run — owner-run, commands below |
| coach_quality_gate (45) | Qwen3-32B | ~0.15 / 0.60 = −85% / −88% | yes | — | not run | not run | not run — owner-run, commands below |
| coach_quality_gate (45) | Nova Micro | 0.035 / 0.14 = −96% / −97% | yes | — | not run | not run | not run — owner-run, commands below |
| coach_state_update (30) | gpt-oss-120b | 0.15 / 0.60 = −85% / −88% | yes | — | not run | not run | not run — owner-run, commands below |
| coach_state_update (30) | gpt-oss-20b | 0.07 / 0.30 = −93% / −94% | yes | — | not run | not run | not run — owner-run, commands below |
| coach_state_update (30) | Qwen3-32B | ~0.15 / 0.60 = −85% / −88% | yes | — | not run | not run | not run — owner-run, commands below |
| coach_state_update (30) | Nova Micro | 0.035 / 0.14 = −96% / −97% | yes | — | not run | not run | not run — owner-run, commands below |
| coherence_semantic (22) | gpt-oss-120b | 0.15 / 0.60 = −85% / −88% | yes | — | not run | not run | not run — owner-run, commands below |
| coherence_semantic (22) | gpt-oss-20b | 0.07 / 0.30 = −93% / −94% | yes | — | not run | not run | not run — owner-run, commands below |
| coherence_semantic (22) | Qwen3-32B | ~0.15 / 0.60 = −85% / −88% | yes | — | not run | not run | not run — owner-run, commands below |
| coherence_semantic (22) | Nova Micro | 0.035 / 0.14 = −96% / −97% | yes | — | not run | not run | not run — owner-run, commands below |

The run is one feature × candidate per command, 12 runs in all. The 2026-10-23 dry runs priced each run's pre-flight ceiling at about $1.84 (`coach_quality_gate`), $1.69 (`coach_state_update`) and $0.30 (`coherence_semantic`). Every one is under the $5-per-run dev-session cap. The twelve ceilings sum to about $15, which is more than the $10-per-24-h laptop cap, so the loop may stop as INCOMPLETE partway. In that case run the last feature the next day, or set `DEV_AI_BUDGET_USD`. Since #5135 a named number caps the trailing-24-hour dev-session total rather than switching that check off, and the whole loop also sits inside the $60 calendar-month dev-session envelope, which no env var raises. The dry-run spend estimates leave out the Sonnet judge, which is stubbed in a dry run; real spend should sit well below the ceiling.

```bash
for f in coach_quality_gate coach_state_update coherence_semantic; do
  for c in gpt-oss-120b gpt-oss-20b qwen3-32b nova-micro; do
    python3 tests/model_swap_eval.py --feature "$f" --incumbent claude-haiku-4-5-20251001 --candidate "$c"
  done
done
```

Two things the table already says before a single call. First, against Haiku 4.5 all four candidates pass the price arm. Against a future Haiku 5.5 workhorse, gpt-oss-120b and Qwen3-32B would not, and their only route in would be a measured non-price benefit. The in-region claim would need a stated reason it matters; "strict JSON" would need the baseline to fail the schema gate where the candidate passes it. Second, the sample sizes are small — at an even split the harness needs about n=93 to clear the bar, so an INCONCLUSIVE verdict is the likely first reading and is reported as such, never rounded up. Reading the n: `coherence_semantic` has 22 inputs because only the briefs carrying `authoritative_facts` can be served as a facts line.

How the adapter sends a schema: Converse has no Anthropic `output_config`, so the JSON schema is rendered into a trailing system instruction and the reply is checked against the schema afterwards (`schema_conformance` is a gate). That is the honest shape of the "strict JSON" question — a model that cannot hold the shape fails the gate rather than being helped by the wire.

## 5. Architecture

```
caller ──feature key──▶ model_routing (feature → tier → model id, price row)      #4770
                              │
                              ▼
             bedrock_client.invoke()  — the one chokepoint (ADR-062)
   budget tier · dev cap · resolve · ┬─ Anthropic Messages body (Claude)
   usage metrics · PromptCacheNoOp   └─ Converse adapter (non-Anthropic)          #4776
                              │
                 bedrock_batch.run_or_fallback (bulk jobs ≥100 records)           #4777

model_swap_eval: replay frozen inputs → incumbent vs candidate → deterministic gates
                 → blind pairwise judge → win/tie/loss, n, Wilson interval        #4771
```

- **Registry.** It lives in code (`lambdas/ai/model_routing.py`), not `config/`. Feature keys are those of `budget_guard._FEATURE_CUTOFF` and `scripts/ai_budget_ledger.py`. Every routable model has a `PRICES` row, because an unpriced model is metered at the Fable fallback today (`bedrock_client._DEFAULT_PRICE`). A guard fails on a model literal outside it. The first instance of that bug class is #4769.
- **IAM.** It widens only to named model ARNs (`cdk/stacks/role_policies_base.py`), as an ask-first CDK deploy.
- **Proof surface.** The inference receipt (`/api/inference_receipt`, MCP `get_platform_cost`) carries per-feature and per-model dollars. It was failing on 2026-10-10 (#4774).

## 6. Session lanes

These costs are on the Claude plan, not AWS, so the governor does not see them.

| Work | Model |
|---|---|
| Mechanical subagents (`issue-filer`, `render-qa`, `story-auditor`) | Sonnet |
| `/review` and `/uplevel` panelists and surveyors | Sonnet |
| Verification (`finding-verifier`) and score steps | Strong model |
| `worktree-implementer` | The issue's `model:*` label |
| Owner conversations (interviews, debriefs, coach sessions) | Frontier, for voice |

**Label to tier.** A backlog issue's `model:*` label picks the tier its lane runs on. The DRIVER passes that model when it spawns the lane; the spawn's `model` argument overrides the agent's frontmatter, which is why `worktree-implementer.md` says `model: inherit` on purpose.

| Label | Lane model |
|---|---|
| `model:sonnet` | Sonnet |
| `model:opus` | Opus |
| `model:fable` | The frontier session model |

**Session-lane rule.** Implementation follows the label. Verification does not: `finding-verifier` is pinned to `opus` in its frontmatter (`.claude/agents/finding-verifier.md`) whatever tier produced the finding, because the first-pass false-positive failure is fixed by verification, not by model size. Mechanical subagents are pinned to `sonnet` in their own frontmatter.

**Measured effect (2026-10-11, #4773).** The 2026-10-11 zero-startable triage ran 88 Sonnet readers, one per open issue, and 27 of the A/E rows were adversarially verified by Opus. 7 of the 27 were refuted (26%) and moved to B, C or D; the other 20 stood, and every refuted row was caught before it reached a lane. For context only: the historical first-pass false-positive rate for agent findings was ~50% (`.claude/skills/review/SKILL.md` Phase 2), and the brief discipline then took first-pass survival to 67/70 on 2026-07-11, about 4% refuted (same file, Phase 1 brief). 7/27 is a triage-row number (an A/E bucket call on issue state), not a `/review` finding refutation rate, so it is not comparable to either figure and no conclusion about quality holding is drawn from it. This is one triage run, not a controlled before/after of a `/review` lens: no paired `/review` lens run was made, so finding counts per lens and verifier pass rate are not claimed here.

CI judges run Haiku on Bedrock through OIDC; their cost and cadence are #4652. The remediation agent (#4651) was retired 2026-12-13 (#6654).

## 7. Expected effect

These are estimates. Each story's closure carries the measured number.

| Lever | ≈ $/mo |
|---|---|
| Workhorse → Haiku 5.5 (#4772) | −35 to −45 |
| CI judges (#4652) | −15 to −25 |
| Remediation agent (#4651, retired 2026-12-13, #6654) | up to −30 |
| Narrative → Sonnet 5.5 (#4775, if ruled yes) | −10 to −15 |
| Batch for bulk rebuilds (#4777) | −50% of each rebuild spike |
| Caching re-decisions (#4778) | small (correctness) |
| Open-weight trial (#4776) | −1 to −3, plus non-price benefits |

Projected month: about $140 → **$70–90**.
