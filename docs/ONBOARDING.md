# Life Platform — Onboarding Guide

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-10-17

> First-day mental model. For commands (AWS auth, deploy, rollback), see `docs/QUICKSTART.md`.
> Last updated: 2026-10-17 (#1348 — re-verified against the tree: coach roster, ingestion census (Garmin direct function retired), shared-module paths, hand-typed cadences/counts replaced by pointers to `model/platform_model.json` and `source_registry.py`; KMS alias + CloudFront distributions live-checked read-only)
>
> **Resuming a Claude chat session?** Read `handovers/HANDOVER_LATEST.md` first — that's the canonical "what's the current state" doc. This file is the slower onboarding for a fresh contributor.

---

## What Is This Platform?

A personal health intelligence system built on AWS for a single user (Matthew). It pulls data from ~20 API/webhook/manual sources (wearables, apps, labs, manual uploads), stores everything in a single DynamoDB table, runs a deterministic computation pipeline + a coaching layer (the operational coaches in `lambdas/coach/persona_registry.py`, ADR-047/153), and exposes 100 MCP tools so Claude can answer natural-language health questions against real data.

The end result: ask Claude a question about your health, and it queries actual readings rather than relying on memory or estimates.

Public surface: `averagejoematt.com` — "The Measured Life" (ADR-071, v5 IA): Home + 5 doors over the engine — **the cockpit** (`/cockpit/`, live data), **the data** (`/data/`, the evidence archive), **the coaching**, **the protocols**, **the story** (`/story/`, the writing hub) — plus the home page at `/` (the doors and their intent: `docs/SITE_MAP_AND_INTENT.md`). The pre-v4 site is preserved verbatim at `/legacy` (private rollback, never linked from the UI). Served static from S3 + CloudFront; the engine is read-only from the front-end.

---

## High-Level Data Flow

```
~20 sources (API + webhook + manual)
    │
    ▼
ingestion Lambdas (the `ingestion_stack` set in `model/platform_model.json`; SIMP-2
  framework adopters + pattern-exempt ones — ADR-056/060)
  • EventBridge cron per source — the cadence is each source's facet in
    `lambdas/ingestion/source_registry.py` and its `schedule=` in `cdk/stacks/ingestion_stack.py`
    (`INGEST_HOURLY` = hourly at UTC 12–23 + 0–5, skipping the overnight-PT hours, for the
    sources that use it; Weather 2x/day, Todoist 1x/day, Hevy all 24 hours (#3720);
    Garmin's direct function is RETIRED — watch activities arrive through Strava, ADR-074 amendment #4640)
  • HAE webhook (CGM, BP, water, State of Mind — near real-time)
  • S3/poll triggers (macrofactor CSV via dropbox-poll, measurements)
    │
    ▼
Raw JSON in S3 (layouts VARY by source — read the `raw_layout` facet in
  `lambdas/ingestion/source_registry.py`; never construct raw/ keys by hand)
  + DynamoDB single-table (`life-platform`)
      PK = USER#matthew#SOURCE#{source}
      SK = DATE#YYYY-MM-DD
    │
    ▼
compute Lambdas (pre-compute; the full set is `compute_stack` in the model):
  character-sheet · adaptive-mode · daily-metrics-compute · daily-insight-compute
  (daily 16:30–16:45 UTC ≈ 9:30–9:45 AM PDT, all BEFORE the 17:00 UTC brief)
  · hypothesis-engine (weekly, Sun 12:00 PT)
    │
    ▼
Coach Intelligence pipeline (deterministic math → parallel LLM coach generations, one per
  operational coach in `persona_registry.OPERATIONAL_COACH_IDS`):
  coach-computation-engine → coach-narrative-orchestrator →
  coach generations → coach-quality-gate (BLOCKING, N-06 #390 — regenerate-or-
  hold, sync) → coach-state-updater → coach-ensemble-digest →
  coach-prediction-evaluator (9 AM PT, daily)
    │
    ▼
email Lambdas (`email_stack`: daily-brief at 17:00 UTC (10 AM PDT), weekly digests, chronicle, etc.)
  + og-image-generator (19:30 UTC = 12:30 PM PDT, 6 PNG share cards)
  + site-stats-refresh (refreshes the vitals in public_stats.json between briefs)
    │
    ▼
MCP Lambda (100 tools) ← Claude Desktop + claude.ai + mobile via remote MCP
site-api Lambda (~150 endpoints, primarily read-only — ADR-037) ← averagejoematt.com
```

~108 Lambdas (CDK-defined; includes 4 us-east-1 edge/auth functions). 10 CDK stacks. Run-rate against the $215 enforced ceiling (ADR-063/133): `docs/COST_TRACKER.md` (Monthly Actuals) — not restated here.

---

## Key Services You'll Interact With

| Service | Purpose | When you touch it |
|---------|---------|-------------------|
| **DynamoDB** (`life-platform`) | Single-table store for all source data, computed metrics, coach state | Read paths via MCP tools; writes via ingestion + compute Lambdas only |
| **S3** (`matthew-life-platform`) | Raw archives + Lambda-generated content + site assets | `raw/`, `generated/`, `site/`, `uploads/`, `config/`, `cloudtrail/` — see ADR-046 for prefix separation |
| **Lambda** (~108 CDK-defined) | All compute. Ingest, compute, coaches, email, MCP, site-api | Deploy with `deploy/deploy_lambda.sh` (single function), `deploy/deploy_fleet.sh` (shared-module change), or `cdk deploy <StackName>` (infra changes) |
| **EventBridge** | All cron schedules, fixed UTC (no DST drift) | CDK-managed only — never create rules via Console |
| **Secrets Manager** (`life-platform/*`) | All credentials | 29 active secrets. See `docs/SECRETS_MAP.md` |
| **CloudFront** (4 distributions) | CDN for `averagejoematt.com`, `dash`, `blog`, `buddy` | S3 website endpoint origins (ADR-053/054). Site syncs invalidate via CDK helpers |
| **MCP Lambda** | 100 tools across 49 domain modules in `mcp/` | The interface Claude uses to query data |
| **AWS Bedrock** (ADR-062) | All Claude inference (coach generation, daily brief sections) via `lambdas/ai/bedrock_client.py` `invoke()` — IAM auth, no API key | Prompt caching enabled (ADR-049); Haiku for structured, Sonnet for narrative; budget-tier gated (ADR-063/133) |

---

## Key Mental Models

### 1. Single-table DynamoDB (ADR-001)

Every data source writes to one table: `life-platform`.

```
PK: USER#matthew#SOURCE#<source>   (e.g. USER#matthew#SOURCE#whoop)
SK: DATE#YYYY-MM-DD
```

Coach state, ensemble digests, narrative arcs, predictions, and learning records live in dedicated PK prefixes (`COACH#`, `ENSEMBLE#`, `NARRATIVE#`, `PREDICTION#`, `LEARNING#`). Two sanctioned GSIs exist (GSI1 recall-due sparse index, GSI2 reading state/time — ADR-097, documented in `lambdas/reading/reading_keys.py`); all other access goes through the composite key, and adding another GSI requires an ADR. All partition writes use UTC midnight (ADR-050).

### 2. Ingest → Store → Compute → Serve, with strict ordering

EventBridge enforces the timing:

```
per-source cadence        Ingestion (cadence per source: `source_registry.py`; the `INGEST_HOURLY`
                          window is hourly 12–23 + 0–5 UTC; webhook/S3 sources land as they
                          arrive; gap-aware backfill)
15:05 UTC (8:05 AM PDT)   Anomaly detector
16:30–16:45 UTC           Compute (character-sheet 16:30 · adaptive-mode 16:35 ·
(9:30–9:45 AM PDT)        daily-metrics 16:40 · daily-insight 16:45) + coach pipeline
17:00 UTC (10:00 AM PDT)  Daily Brief email (reads pre-computed results)
19:30 UTC (12:30 PM PDT)  OG image cards (reads public_stats.json)
```

If compute runs before ingestion completes, it uses yesterday's data. If the brief runs before compute, it reads stale results. Compute Lambdas degrade gracefully — a missing section won't fail the brief.

### 3. MCP tools are primarily read-only

The MCP Lambda queries DynamoDB and returns results. Writes only happen via dedicated tools (`log_supplement`, `write_platform_memory`, `log_journal_entry`, etc.). Tools never write to source ingestion partitions.

### 4. CDK owns infrastructure

Never create Lambda roles, EventBridge rules, secrets, or alarms manually. Everything goes through `cdk/stacks/`. Run `cd cdk && npx cdk deploy <StackName>` after code changes affecting IAM or scheduling.

### 5. Secrets are in Secrets Manager only

No credentials in code or environment variables. All secrets live under prefix `life-platform/` in Secrets Manager. Auto-rotation for `mcp-api-key`; auto-refresh on use for OAuth tokens.

### 6. Coaches are stateful agents, not stateless prompts (ADR-047)

The coaches are persistent agents with episodic memory, voice differentiation, cross-coach awareness, and Bayesian prediction accountability. All math happens in the deterministic computation engine — the LLM never does math. The prediction loop is closed end-to-end as of ADR-055 (May 2026).

The roster is data, not prose: `config/personas.json` is the identity source and `lambdas/coach/persona_registry.py` derives the id lists from it — `OPERATIONAL_COACH_IDS` (`sleep_coach`, `nutrition_coach`, `mind_coach`, `physical_coach`, `glucose_coach`, `labs_coach`, `explorer_coach`), the consulting tier (`glucose_coach`, `labs_coach`), the chat tier (`pattern_coach`, `career_coach`, `eli_marsh`), the lead (`eli_marsh`) and the retired `training_coach` (coaching-team v2, ADR-153). To extend it, follow `docs/ADD_A_COACH.md`; `tests/test_persona_registry.py` is the contract.

These are the Coach Intelligence pipeline identities. The advisor *personas* used in emails/observatory are configured separately in `s3://matthew-life-platform/config/board_of_directors.json` (repo copy `config/board_of_directors.json`) and bound to data domains — see `docs/BOARDS.md`.

### 7. S3 prefix separation makes site deploys safe (ADR-046)

Lambda-generated files (`public_stats.json`, OG images, journal posts) live under `generated/`. Static HTML/CSS/JS live under `site/`. `aws s3 sync site/ --delete` physically cannot touch `generated/*` — they're disjoint prefixes. The bucket policy delete-protects `raw/*` (CLAUDE.md; the bucket policy is out-of-IaC — see `docs/MANAGED_WHERE_LEDGER.md`; the per-prefix deny list for `config/`, `uploads/` and `generated/` was not re-read in the 2026-10-17 pass).

### 8. Site-website CloudFront uses S3 website endpoints + AES256 (ADR-053/054)

Don't try to migrate to KMS default encryption — S3 website endpoints can't serve KMS-encrypted objects. The CMK (`alias/life-platform-s3`) that once covered explicit-KMS use cases was deleted on schedule in June 2026 — the alias no longer exists (live-verified 2026-07-19).

---

## Where Do I Look For X?

| If I want to find... | Look here |
|----------------------|-----------|
| Why a decision was made | `docs/DECISIONS.md` (the full ADR ledger) |
| How to deploy / roll back | `docs/QUICKSTART.md` + `docs/RUNBOOK.md` |
| What field a source writes to | `docs/SCHEMA.md` |
| Full system inventory (Lambdas, alarms, secrets, KMS) | `docs/ARCHITECTURE.md` |
| Cost guardrails + recent spend | `docs/COST_TRACKER.md` |
| How to run an audit / review | `docs/REVIEW_METHODOLOGY.md` |
| PII classification + retention | `docs/DATA_GOVERNANCE.md` |
| AI persona definitions | `docs/BOARDS.md` (3 boards: Personal, Technical, Product) + `docs/ADD_A_COACH.md` |
| MCP tool list | `docs/MCP_TOOL_CATALOG.md` |
| Latest session context | `handovers/HANDOVER_LATEST.md` |
| V2 audit findings + outcomes | `docs/archive/V2_AUDIT_PLAN.md` |
| Incident write-ups | `docs/INCIDENT_LOG.md` + `docs/rca/` |
| Operator-grade procedures (alarms, runbooks) | `docs/OPERATOR_GUIDE.md` + `docs/RUNBOOK.md` |
| Schema for a single S3 prefix or table partition | `docs/SCHEMA.md` |
| SLOs + error budgets | `docs/SLOs.md` |

---

## The Data Sources

| Category | Sources |
|----------|---------|
| Wearables | Whoop (recovery, HRV, sleep), Eight Sleep (bed environment), Withings (weight, body composition); Garmin-watch activities arrive through Strava (the direct Garmin function is retired, #4640) |
| Fitness | Strava (activities, training load) |
| Nutrition | MacroFactor (calories, macros, food log via Dropbox CSV) |
| Health tracking | Apple Health via Health Auto Export webhook (CGM, blood pressure, gait, steps, State of Mind) |
| Productivity | Todoist (tasks), Notion (journal) |
| Lifestyle | Habitify (habits), Weather (Open-Meteo) |
| Manual/periodic | Labs (blood work), DEXA (body comp scan), Genome (SNPs), Supplements, Measurements (S3 trigger), Food Delivery (quarterly CSV) |
| Derived | Day grade, Habit scores, Character sheet, Computed metrics |

Ingestion shape (ADR-056/060, as recorded then: 8 SIMP-2 framework adopters + 7 pattern-exempt): the SIMP-2 framework is `lambdas/ingestion/ingestion_framework.py` (`IngestionConfig` + `run_ingestion`); the pattern-exempt ones (`notion`, `macrofactor`, `dropbox-poll`, `food-delivery-ingestion`, `health-auto-export-webhook`, `measurements-ingestion`) keep their own handlers with documented per-source rationale. The census has grown since that ADR (the social-feed ingesters, enrichment Lambdas) and Garmin's direct function was retired (#4640) — the live set is the `ingestion_stack` entries in `model/platform_model.json`, the per-source cadence/paused state `source_registry.py`. Direct `apple_health` XML ingestion was retired (ADR-103/#474) — the HAE webhook is the Apple Health path now.

---

## Session Handover Protocol

Every development session ends with a handover written to `handovers/HANDOVER_LATEST.md`. Ask Claude:

> "Write a session handover"

The handover captures: version bump, what changed, what's pending, and context for the next session. This is how context is preserved across Claude's session limits. `handovers/HANDOVER_LATEST.md` is the only handover tracked on `main`; at the next wrap it is archived to the **`session-archive` branch** as `handovers/HANDOVER_<date>_<Slug>.md` and overwritten in place (#1650). Read the history with `git show origin/session-archive:handovers/<name>.md` — see `handovers/README.md`.

---

## Where Things Go Wrong

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| Withings data gap | OAuth token expired | `python3 setup/fix_withings_oauth.py` |
| Garmin gap | The direct Garmin function is RETIRED (#4640, ADR-074 amendment) — Garmin-watch activities arrive through Strava; the source reads `paused` in `source_registry.py` by design | Check Strava ingestion; reviving a direct Garmin path is a new ADR-074 decision, not a re-auth |
| Daily Brief missing sections | Compute Lambda failed upstream | CloudWatch logs for `daily-metrics-compute` |
| MacroFactor data stale | CSV not dropped to Dropbox folder | Export from MacroFactor → drop to Dropbox |
| MCP tool timeout | Query too broad or cold start | Narrow date range; wait for warm container |
| CDK deploy fails with IAM error | Policy change blocked by CI lint | Check `tests/test_iam_secrets_consistency.py` |
| Freshness checker alarm firing | Source hasn't updated in >48h | Check source Lambda logs; may need manual backfill |
| Site shows stale gauges | `public_stats.json` not refreshed | Check `daily-brief` + `site-stats-refresh` logs |
| Coach output looks degraded | `coach-quality-gate` flagged it | Check `COACH#<id>` `OUTPUT#` records for revision flags |

---

## Architecture Review Cadence

Reviews are run from `docs/REVIEW_METHODOLOGY.md`. The platform is at audit V2 (2026-05-17, 76 findings, ~33 shipped). V2 outcomes are captured in `docs/archive/V2_AUDIT_PLAN.md` and formally closed in **ADR-057**. Reviews stored in `docs/reviews/` and `docs/v2-audits/`. `python3 deploy/generate_review_bundle.py` produces the pre-compiled bundle Claude needs to conduct a fresh review.

---

## Glossary

| Term | Meaning |
|------|---------|
| **MCP** | Model Context Protocol — Claude's native tool interface. The MCP Lambda exposes 100 tools that Claude calls to query health data. |
| **IC** | Intelligence Capability — the platform's computed health features (IC-1 through IC-30). |
| **DLQ** | Dead Letter Queue — failed async Lambda invocations. Drained every 6 hours by `dlq-consumer`. |
| **SOT** | Source of Truth — which device/service owns each health domain (e.g., Whoop owns sleep). See `mcp/config.py`. |
| **PITR** | Point-in-Time Recovery — DynamoDB's 35-day rolling backup. |
| **CDK** | AWS Cloud Development Kit — Python IaC. 10 stacks in `cdk/stacks/`. |
| **P40** | Protocol 40 — the personal habit framework tracked via Habitify (registry read by `lambdas/ingestion/habitify_lambda.py`; groups with T0/T1/T2 tier weighting). |
| **Character Sheet** | Gamified scoring aggregating 7 health pillars into a level 1-100 with RPG tiers (Foundation → Elite). |
| **Board of Directors** | Three boards: Personal, Technical, Product (rosters and sizes: `docs/BOARDS.md`). Personal is configured in S3 (`config/board_of_directors.json`), Tech/Product in code. |
| **Day Grade** | Daily score 0-100, A-F letter, computed from sleep, nutrition, exercise, habits, hydration, glucose. |
| **Coach Intelligence** | Persistent AI coaching agents (the operational roster) with episodic memory, voice differentiation, cross-coach awareness, and Bayesian prediction accountability (ADR-047, ADR-055). |
| **COACH# partition** | DynamoDB partition (`COACH#<coach_id>`) storing each coach's outputs, voice state, learning log, and thread registry. |
| **ENSEMBLE# digest** | Cross-coach summary written after the operational coaches generate (`ENSEMBLE#YYYY-MM-DD`). |
| **NARRATIVE# arc** | Multi-day story arcs and thematic assignments managed by the narrative orchestrator. |
| **PREDICTION# / LEARNING#** | Outcome verdicts and audit records for coach predictions (closed loop per ADR-055). |
| **SIMP-2** | Shared ingestion framework (`lambdas/ingestion/ingestion_framework.py`) adopted by the framework-based ingestion Lambdas; the rest are pattern-exempt (ADR-056/060). |
| **Voice spec** | Structural definition of a coach's tone, vocabulary, sentence patterns. |
| **Computation engine** | Lambda (`coach-computation-engine`) that runs all deterministic math before coach generation. |
| **Narrative orchestrator** | Lambda (`coach-narrative-orchestrator`) — showrunner that assigns themes and sequences generation. |
| **Quality gate** | Lambda (`coach-quality-gate`) — invoked synchronously from `ai_calls._run_coach_v2_pipeline` after each COACH-V2 generation; blocking (regenerate-or-hold) as of N-06 (#390). |
| **Prediction evaluator** | Lambda (`coach-prediction-evaluator`) — scores past predictions against outcomes daily at 9 AM PT. |

---

## Key Architecture Assumptions (true but not obvious)

1. **Single-user platform.** All DynamoDB keys are `USER#matthew#...`. IAM roles, secrets, schedules — everything assumes one user. Do not generalize without reading ADR-001 + ADR-057 (the "Phase 6 multi-user" decision was formally deferred).
2. **Site-api is primarily read-only (ADR-037).** Limited writes for interactive features only (votes, follows, checkins, suggestions, user-submitted findings).
3. **`public_stats.json` is the website heartbeat.** Home, story, mission, observatory pages all read from this one S3 file, refreshed by daily-brief at 17:00 UTC (10 AM PDT) and `site-stats-refresh` (schedule: the model). A daily-brief failure = stale website data.
4. **All EventBridge crons are fixed UTC** (one exception: `daily-brief`, #4284, a zoned Scheduler schedule). Schedules don't drift with DST. PT times in docs are for humans only.
5. **Pipeline ordering is strict.** Ingestion → Anomaly → Compute → Brief → OG. Changing schedules without preserving order produces stale results.
6. **Budget is a $215/month enforced ceiling** (ADR-063 + the ADR-133 amendment; floats to $252 in reader-traffic surge mode). Measured run-rate: `docs/COST_TRACKER.md`; the cost-governor projects month-end spend every 8h and degrades AI features by budget tier (`lambdas/ai/budget_guard.py`). See `docs/COST_TRACKER.md`.
7. **Coaches are stateful entities with persistent memory and cross-coach awareness over 12 months.** All math happens in the deterministic computation engine — the LLM never does math.
8. **The KMS CMK (`alias/life-platform-s3`) was deleted on schedule in June 2026** — the alias no longer exists (live-verified 2026-07-19). The bucket stays AES256 (ADR-053/054); don't reintroduce default KMS.

---

## Cold Start — operating with no session memory

The section above onboards someone who wants to *understand* the platform. This one is
for someone — human or a fresh Claude session with no personal memory — who has to
**operate** it today: pick work, change it, land it, and know what they are not allowed
to do. Every artifact named here is in this repo. Read them in this order; each one
answers the question in the middle column and nothing else has to be remembered.

| Read | It answers | Notes |
|---|---|---|
| `CLAUDE.md` | What is this, what are the hard conventions, what did the last session do | The session-status block at the bottom is ephemeral — last session's summary, replaced each wrap |
| `handovers/HANDOVER_LATEST.md` | Where were we; what is in flight, deployed, or waiting on a human | The only handover on `main`; history is on the `session-archive` branch |
| `docs/CHARTER.md` | The five architecture primitives and the paved roads | Boot from this, not from re-reading prose docs |
| `docs/CONVENTIONS.md` | Deploy, CI gates, merge/git mechanics, doc-sync literals, rollback | Read before touching anything that deploys. §9 is the defect-class → owning-gate index |
| `docs/OPERATING_DISCIPLINE.md` | How work is adjudicated and a session is driven: verifying a finding, closing an issue, judging an epic, concurrency, watchers — **and §5, whether you may deploy at all** | Read §5 before approving any waiting production gate: a gated run is a lease on a sha, and approving a stale one can ship a tree older than what is live. §7 is the honest list of what this repo still cannot tell you |
| `docs/CONTINUITY.md` | Every state surface that is not in `docs/` — the session log, DynamoDB platform memory, the laptop-only assets, the S3 runtime config | Read this before assuming the repo is the whole system |
| `docs/OPERATING_KNOWLEDGE_LEDGER.md` | Which of the operator's private-memory rules are already in this repo, and where — and which deliberately are not | If a rule you expected is missing, this is where to learn whether it was ever written down |
| `scripts/backlog_next.py` | What to work on — the open corpus ranked by each issue's stored ADR-099 score | Run it; the backlog is GitHub Issues, not a file |
| `scripts/blast_radius.py` | What a change touches, and what feeds a module | Query it (`--touches` / `--feeds`) instead of re-deriving from prose |
| `docs/QUICKSTART.md` | AWS auth, running tests, deploying a Lambda, rolling back | Commands, not concepts |
| `CONTRIBUTING.md` | Hooks, branch/PR/commit conventions, the local check set | Run `bash scripts/install_hooks.sh` once after cloning |
| `deploy/agent_commit.sh` | How to commit without carrying generated doc-sync literals onto a branch | Name paths explicitly; read its output, never pipe it |
| `deploy/wait_pr_green.sh` | Whether a PR's checks are genuinely green | The only sanctioned watcher; it asserts the expected checks by name and never merges |
| `.claude/agents/finding-verifier.md` | How to second-pass a review finding before acting on it | ~50% of first-pass findings are false positives |
| `.claude/agents/worktree-implementer.md` | One issue → one worktree → one open PR, with the collision classes baked in | Worktrees live outside the repo checkout |
| `docs/DECISIONS.md` | Why anything is the way it is, and whether a decision was later amended | Always read to the end of an ADR, then look for a dated amendment |

One artifact a fresh session will look for and **not** find in the repo: a description of
the multi-lane concurrency *pattern* (how many lanes run, how a driver fans out and collects
them). It is named in `docs/OPERATING_DISCIPLINE.md` §7 as an open gap rather than quietly
assumed; who may run a production deploy, once on this list, is now that page's §5.

---

## Read These Next

1. `docs/QUICKSTART.md` — set up AWS, run tests, deploy a Lambda, check daily-brief output, roll back
2. `docs/ARCHITECTURE.md` — the full system catalog (every Lambda, alarm, secret, IAM role)
3. `docs/DECISIONS.md` — start with ADR-001, ADR-046, ADR-047, ADR-053, ADR-055, ADR-056, ADR-057
4. `docs/RUNBOOK.md` — daily operations + troubleshooting
5. `docs/SCHEMA.md` — DynamoDB field-by-field reference
6. `docs/BOARDS.md` — AI persona panels (Personal, Technical, Product)
7. `docs/DATA_GOVERNANCE.md` — PII tiers + retention
8. `docs/REVIEW_METHODOLOGY.md` — how to run an audit

---

**Verified:** 2026-10-17 (#1348 — coach roster, ingestion census, bedrock_client path, cadences re-derived from `config/personas.json`, `model/platform_model.json` and `source_registry.py`; KMS-alias absence + the four CloudFront distributions live-checked read-only)
