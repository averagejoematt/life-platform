# Life Platform — Operator Guide

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-10-17

> Everything you need to run this platform. Read this on Day 1.
> For architectural decisions: ARCHITECTURE.md
> For emergency procedures: RUNBOOK.md
> For deployment steps: QUICKSTART.md
> Last updated: 2026-07-19 (#1348 — pipeline windows/crons re-derived from `cdk/stacks/`; secrets count live-checked)

---

## System in 60 Seconds

The Life Platform is a personal health intelligence system. It pulls data from ~20 sources (wearables, apps, food logs, labs), stores everything in DynamoDB single-table (`life-platform`, us-west-2), and makes it queryable by Claude through 100 MCP tools. **108 Lambdas** run the ingest → compute → email pipeline daily.

**Pipeline (UTC, ADR-052):**
- Ingestion: hourly at UTC hours 12–23 + 0–5 (`INGEST_HOURLY`, `ingestion_stack.py` — skips the overnight-PT hours). Exceptions: **Habitify all 24 hours** (`HABITIFY_HOURLY`, #3666 — the skipped UTC 6–11 is 23:00–04:00 PT, when evening habits are ticked), Weather 2x/day, Todoist 1x/day (14:00 UTC), **Hevy all 24 hours** (#3720 — a 5:30 PM PT lift landed after the old 16:00 PT cutoff and stayed invisible until 5 AM), Garmin RETIRED (#4640, 2026-10-11 — no function, no schedule; was paused under ADR-074)
- 15:05 UTC `anomaly-detector` → 16:30 `character-sheet-compute` → 16:35 `adaptive-mode-compute` → 16:40 `daily-metrics-compute` → 16:45 `daily-insight-compute` → 17:00 `daily-brief`
- 19:30 UTC (12:30 PM PDT) OG images

AWS run-rate: measured steady state **~$172/mo** (Cost Explorer unblended $5.74/day, sd $4.32, n=25 over 2026-08-01..08-25; 95% CI $121–223 — the derivation behind the ADR-133 2026-08-28 amendment, #2801) against a **$215/mo enforced ceiling** ($252 in reader-traffic surge mode; cost-governor degrades AI by tier). For August 2026 only, a dated window set that pair to $200/$235; it auto-reverts 2026-09-01 **upward** to the base, since the new base exceeds the window. Bedrock AI is the swing factor and is ~62% of spend: live governor breakdown 2026-08-28 reads AI $5.07/day vs non-AI $1.14/day, MTD $165.15, projected $176.34. <!-- drift-ok: $200/$235 above is the August window's own value, history from 2026-09-01; the current claim on this line is the $215/$252 base --> See `docs/COST_TRACKER.md`.

> The long-standing "~$25-40/mo" figure here was a 2026-06-08 CE sweep that went stale by ~3x — July 2026 closed at **$98.35**, the first month over the then-$85 base. Restated 2026-08-19 (#2838) from the live governor parameter, not from a re-stamped date.

All infrastructure is CDK-managed across 10 stacks (`cdk/stacks/`).

---

## Day 1 Onboarding Checklist

Before you can operate the platform, you need:

1. **AWS auth**: `aws configure list` should show the `205930651321` account, region `us-west-2`. (Use SSO or aws-vault — never long-lived keys for daily work. Setup procedure: `docs/AWS_ACCESS.md`.)
2. **Pager off**: disable AWS CLI pager so commands don't block scripts:
   ```bash
   aws configure set cli_pager ""
   ```
3. **Git clone**: `~/dev/life-platform/` is the canonical workdir.
4. **Read `docs/RUNBOOK.md`** end-to-end at least once.
5. **Bookmark these**:
   - https://averagejoematt.com/status/ — redirects to `/cockpit/` (`redirects.map`), the system-health page
   - https://averagejoematt.com/api/healthz — JSON health check
   - AWS Console → CloudWatch → Dashboards → `life-platform-ops`
   - AWS Console → SQS → `life-platform-ingestion-dlq`

---

## Daily Health Check (2 minutes)

1. **Visit** https://averagejoematt.com/status/ (lands on `/cockpit/`)
2. All sources should show **green**. Yellow = overdue. Red = broken.
3. Check inbox for any SNS alarm notifications from overnight (sent to `awsdev@mattsusername.com`).
4. Hit https://averagejoematt.com/api/healthz — should return `{"status": "ok"}`.
5. Verify daily-brief sent. Inbox check, or:
   ```bash
   aws logs tail /aws/lambda/daily-brief --since 24h | tail -50
   ```
6. If anything is red, follow "Responding to Failures" below.

---

## Weekly Operational Rhythm

| Day | Check |
|-----|-------|
| Monday | Monday Compass email sent? (`aws logs tail /aws/lambda/monday-compass --since 12h`) |
| Wednesday | Chronicle email sent? Both `wednesday-chronicle` (08:00 PT, compute) AND `chronicle-email-sender` (08:10 PT, email) Lambdas should have run. Re-enabled in V2 P3. |
| Friday | Weekly Plate email sent? (`weekly-plate`) |
| Saturday | Nutrition review email sent? (`nutrition-review`) |
| Sunday | Hypothesis engine ran + Weekly Digest sent? (`hypothesis-engine`, `weekly-digest`) |
| Any time | Glance at CloudWatch dashboard `life-platform-ops`. Investigate any alarms in ALARM state. |

### What the operator actually touches each week (measured, 2026-08)

The table above is the *email-chore* rhythm and reads as ~10–15 min/week. The incident log
(`docs/INCIDENT_LOG.md`, Patterns section — derived by `scripts/incident_log_patterns.py`,
119 rows in 2026-08) says the real weekly touch is dominated by unplanned interventions.
Named here so a successor budgets for them instead of discovering them (epic #2800, the
`weekly-owner-touch` item). Each row names the tool that makes it a 2-minute act rather
than a session.

| Recurring intervention | Rate (2026-08 corpus) | The act | Tool / rule |
|---|---|---|---|
| **Deploy-lease disposal** — a gated `production` run parked at the gate holds the deploy slot | every merge session; 6 leases disposed on 2026-08-31 alone | approve the main-tip run, REJECT every ancestor run; never leave one waiting | `deploy/approve_deployment.sh` · `deploy/reject_deployment.sh` · `docs/OPERATING_DISCIPLINE.md` §5 |
| **Deploy-plane wedge / strand / race** | 26 rows | read the deploy dead-man, dispose the zombie lease, re-run the tip | `scripts/check_deploy_deadman.py` · `docs/CONVENTIONS.md` §4d |
| **Swallowed push / zero-run mint** | recurring since #3219 (three rungs in one night, 2026-08-30) | wait 10–15 min (delay ≠ swallow), then close/reopen → re-mint push → supersede-PR → integration train | `scripts/check_main_green.py --classify-sha` · `/land` §2 |
| **QA-oracle false positive — deploy race** (#2978) | 36 rows; 1 per 1.5 days in Aug | ground-truth the artifact (`report.json`), never the truncated log line; re-land the wanted build if the rollback ate it | `aws s3 cp --recursive s3://matthew-life-platform/generated/qa_archive/screenshots/<date>/run-<run>/ .` (private archive; no public artifact since #6223) · `deploy/rollback_site.sh` is a FULL rerun, never `--failed` |
| **Rollback adjudication** — the site auto-rollback fired | subset of the row above | decide whether the trigger was reachable by `site/**` at all (`/api/*`-served defects are not) | #3268 / #3252 verdicts · `docs/INCIDENT_LOG.md` |
| **Doc-sync literal reconcile / census stack** | 51 stale-literal rows; every PR that adds a test or gate | run `sync_doc_metadata.py --apply` on main (the driver's job, never a lane's); stack census-bumping PRs in merge order | `docs/CONVENTIONS.md` §3 · `/reconcile-branch` · `deploy/merge_train.sh` |
| **IAM change** | was owner-only, unpriced (#2834) | **additive** grants now ship through CI behind `deploy/iam_additive_gate.py` (ALLOW-ADDITIVE / OWNER-REQUIRED); everything else stays an attended apply from `infra/iam/*.json` — never a shell twin (#3336) | `deploy/verify_oidc_iam.py --strict` after any apply |
| **Live re-probe after a fix** | every gate fix (#3277, #3325, #3337 this week) | verify by CONTENT — the deployed bundle or the served asset — never by sha or timestamp | `deploy/verify_deployed_symbol.sh` · `/version.json` + the asset itself |
| **Budget tier read** | every session boot; tier 2 on 2026-08-30 | read the governor's last cycle and `/life-platform/budget-tier`; the ceiling floats with the calendar (ADR-133) | `aws ssm get-parameter --name /life-platform/budget-tier` · `cost-governor` logs |

The ≤30-min target model is deliberately **not** written yet: it depends on the silent-failure
floor (epic #2799) landing, so that the rows above stop being surprises. Re-cut this section
when that epic closes; until then the honest number is "an hour or two per merge session,
mostly the first three rows."

---

## Responding to Failures

### A Lambda is erroring

1. Find the Lambda name from the alarm email or status page.
2. Read the most recent log:
   ```bash
   aws logs tail /aws/lambda/<function-name> --since 2h --follow
   ```
3. Common fixes:
   - `AccessDenied` → IAM role missing permission. Check `cdk/stacks/role_policies.py`, then `cd cdk && npx cdk diff && npx cdk deploy <stack>`.
   - `ResourceNotFoundException` on secret → secret deleted or in deletion window. Run `aws secretsmanager list-secrets --include-planned-deletion`.
   - `ImportModuleError` → stale code or wrong handler. Redeploy: `bash deploy/deploy_lambda.sh <function-name> <source-file>`.
   - `AttributeError` on a recently-added shared function → some functions missed the last fleet deploy (stale bundle). Fleet-redeploy: `bash deploy/deploy_fleet.sh` (or `cd cdk && npx cdk deploy --all`).
   - For MCP: `bash deploy/deploy_lambda.sh life-platform-mcp mcp_server.py` (since #781 it stages the mcp-shaped full bundle). Never hand-roll a partial zip — missing `lambdas/` tree = import failure at boot.

### A data source is stale

1. Identify the source from `https://averagejoematt.com/status/`.
2. Read the ingestion Lambda's logs.
3. Common causes:
   - OAuth token expired → re-run the auth setup (see `setup/` directory and `docs/SECRETS_ROTATION.md`). For Whoop: `python3 setup/setup_whoop_auth.py`. For Withings: `python3 setup/fix_withings_oauth.py`.
   - `auth_breaker` tripped → after re-auth, clear the marker (DynamoDB item `USER#matthew#SOURCE#<source>` / `AUTH_FAILURE`, 24h TTL — `lambdas/common/auth_breaker.py`; the RUNBOOK's "Garmin: 429 Too Many Requests" section is a retirement tombstone that keeps the same shape):
     ```bash
     aws dynamodb delete-item --table-name life-platform --region us-west-2 \
       --key '{"pk":{"S":"USER#matthew#SOURCE#<source>"},"sk":{"S":"AUTH_FAILURE"}}'
     ```
   - Upstream API outage → wait, retry.
   - Secret deleted or in deletion window → restore via Secrets Manager Console (the 7-day recovery window is your friend).

### DLQ has messages

The DLQ `life-platform-ingestion-dlq` is normally near-empty. If it isn't, investigate via the dlq-consumer Lambda:

```bash
aws sqs get-queue-attributes \
  --queue-url https://sqs.us-west-2.amazonaws.com/205930651321/life-platform-ingestion-dlq \
  --attribute-names ApproximateNumberOfMessages
aws logs tail /aws/lambda/life-platform-dlq-consumer --since 1d | tail -50
```

The `life-platform-dlq-consumer` runs every 6 hours, logs failure context, and re-drives where possible. If accumulation persists, identify the root-cause Lambda from the consumer's logs and fix that.

### Daily brief didn't send

1. Read CloudWatch logs:
   ```bash
   aws logs tail /aws/lambda/daily-brief --since 6h | tail -100
   ```
2. Verify all upstream compute Lambdas succeeded (their failure degrades but should not block the brief):
   ```bash
   for fn in character-sheet-compute adaptive-mode-compute daily-metrics-compute daily-insight-compute; do
     echo "== $fn =="
     aws logs tail /aws/lambda/$fn --since 6h | tail -5
   done
   ```
3. Common causes: Anthropic API timeout or quota exhausted (check `LifePlatform/AI::AnthropicAPIFailure` metric), SES `AccessDenied` (verify `ses:SendEmail` on identity AND configuration-set ARN), config drift.
4. Manual trigger:
   ```bash
   aws lambda invoke --function-name daily-brief --payload '{}' \
     --cli-binary-format raw-in-base64-out /tmp/brief.json && cat /tmp/brief.json
   ```

### Costs spiked

```bash
# MTD spend
aws ce get-cost-and-usage \
  --time-period Start=$(date -u +%Y-%m-01),End=$(date -u +%Y-%m-%d) \
  --granularity MONTHLY --metrics UnblendedCost --region us-east-1

# Group by service to find the spike
aws ce get-cost-and-usage \
  --time-period Start=$(date -u +%Y-%m-01),End=$(date -u +%Y-%m-%d) \
  --granularity MONTHLY --metrics UnblendedCost \
  --group-by Type=DIMENSION,Key=SERVICE --region us-east-1 \
  --query 'ResultsByTime[0].Groups[].{Service:Keys[0],Cost:Metrics.UnblendedCost.Amount}' --output table
```

If Anthropic is the cause, check the daily-brief AI token alarm `ai-tokens-daily-brief-runaway` and the `LifePlatform/AI` metrics.

### MCP Tool Usage Audit

```bash
# What tools are clients actually using? (CloudWatch namespace: LifePlatform/MCP)
aws cloudwatch list-metrics --namespace LifePlatform/MCP --metric-name ToolInvocations \
  --query 'Metrics[*].Dimensions[?Name==`ToolName`].Value' --output text
```

V2 P4.1 finding (2026-05, registry then at ~133 tools): only ~11 used in 30 days. Executed as the #395 prune (143→60, 2026-07-08) — ledger: `docs/MCP_TOOL_AUDIT.md`.

---

## Deployment Procedures

| Change | Command | Notes |
|--------|---------|-------|
| Single Lambda code | `bash deploy/deploy_lambda.sh <name> <source-file>` | Auto-reads handler config from AWS |
| Lambda code (the one path, #4255) | `bash deploy/deploy_fleet.sh` | What CI runs; every function gets the identical bundle |
| MCP server | `bash deploy/deploy_lambda.sh life-platform-mcp mcp_server.py` | Stages the mcp-shaped full bundle since #781; never hand-roll a partial zip |
| Website | `bash deploy/sync_site_to_s3.sh` | Uses `safe_sync.sh` wrapper; targets `s3://matthew-life-platform/site/` |
| Shared module (`lambdas/` root) | Merge to main (CI fleet-deploys) or `bash deploy/deploy_fleet.sh` | ONE bundle per function (#781) — no layer step |
| CDK stack | `cd cdk && npx cdk diff <Stack> && npx cdk deploy <Stack>` | Always diff first |
| Full CDK redeploy | `cd cdk && npx cdk deploy --all` | After layer bump or cross-stack changes |

**Rollback procedure:** see `docs/RUNBOOK.md` → "Rolling Back a Failed Lambda".

---

## Key URLs

| URL | Purpose |
|-----|---------|
| https://averagejoematt.com/ | Public site |
| https://averagejoematt.com/status/ | System health dashboard |
| https://averagejoematt.com/api/healthz | Health check endpoint (JSON) |
| AWS Console → CloudWatch → Dashboards → `life-platform-ops` | Ops metrics |
| AWS Console → SQS → `life-platform-ingestion-dlq` | Dead letter queue (retention 14d) |
| MCP Lambda URL | `<not committed — SEC-02 #780; read live: aws lambda get-function-url-config --function-name life-platform-mcp --region us-west-2>` |

---

## Secrets & Credentials

- **21 active secrets** in AWS Secrets Manager under `life-platform/` prefix (live-verified 2026-07-19; inventory: `docs/SECRETS_MAP.md`).
- **0 in deletion window** (live-verified 2026-07-10). Note: `notion` was RESTORED 2026-05-24 and is live-but-idle — flagged retire-candidate in `SECRETS_MAP.md` (owner decision pending).
- OAuth tokens (Whoop, Withings, Strava, Eight Sleep) auto-refresh on each successful API call.
- MCP API key auto-rotates every 90 days via `life-platform-key-rotator`.
- `pipeline-health-check` Lambda probes all secrets daily and emits CloudWatch metrics.
- **Never** store secrets in code, env vars, or documentation.
- See `docs/SECRETS_MAP.md` (inventory + consumer map) and `docs/SECRETS_ROTATION.md` (rotation procedures).

---

## Pipeline Ordering (Critical)

The pipeline runs in strict order (ADR-052). Changing schedules without maintaining this order produces stale results.

```
hourly, 12–23 + 0–5 UTC  →  Ingestion (the `ingestion_stack` functions in `model/platform_model.json`;
                            API sources hourly via INGEST_HOURLY; webhook/S3 sources land as they arrive)
15:05 UTC (8:05 AM PDT)  →  Anomaly detector
16:30 UTC          →  character-sheet-compute
16:35 UTC          →  adaptive-mode-compute
16:40 UTC          →  daily-metrics-compute
16:45 UTC          →  daily-insight-compute
17:00 UTC          →  daily-brief (4 AI calls → email + S3 files; async-invokes coach-quality-gate per coach)
19:30 UTC (12:30 PM PDT) →  OG image generator
```

All EventBridge crons are fixed UTC, except `daily-brief` (a zoned Scheduler schedule at 10:00 Pacific, #4284). PT references shift 1 hour at DST boundaries; UTC never does.

---

## Concurrency Limit (Active Constraint)

**Account-wide Lambda concurrency limit: 400** (raised from 10, then 100; verified live 2026-12-10 via `aws lambda get-account-settings`).

The 2026-05 raise request (Support case 177921309700709) was approved — the limit is 100 (AWS default for mature accounts is 1000; a further raise hasn't been needed). Operational habits that still apply:

- Avoid invoking high-fan-out workflows manually during the daily pipeline window (16:30-17:00 UTC).
- Reserved concurrency is **live** for the two reader-facing functions (`site-api` 20, `site-api-ai` 2, via `ReservedConcurrentExecutions` overrides in `cdk/stacks/serve_stack.py`); see `docs/RESERVED_CONCURRENCY.md`.
- Throttled invocations land in the DLQ — if you see DLQ growth during the compute window, suspect concurrency.

---

## Emergency Contacts

- Platform builder: Matthew
- AWS account: **205930651321** (us-west-2)
- Alert SNS topic: `life-platform-alerts` → email to `awsdev@mattsusername.com`
- CloudFront distribution: `E3S424OXQZ8NBE`
- The 2026-05-19 concurrency-raise Support case (177921309700709) was RESOLVED — the limit has since risen to 400 (live 2026-12-10)

---

**Verified:** 2026-07-19 (#1348 — pipeline/cron facts re-derived from `cdk/stacks/`; secrets count live-verified read-only)
