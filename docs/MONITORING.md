# Life Platform — Monitoring & Observability

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-10-17

**Last updated:** 2026-05-19 (v8.0.0)

What's monitored, what fires alarms, where to look when something's wrong.

---

## The 3-second answer: "Is anything broken right now?"

```bash
# Quick health check
aws cloudwatch describe-alarms --state-value ALARM --region us-west-2 \
  --query 'MetricAlarms[].AlarmName' --output table

# Or check the platform status endpoint
curl https://averagejoematt.com/api/status/summary
```

Empty list / `green` = nothing's currently firing.

---

## Alarm tiers (ADR-052)

**Two-tier alerting:** urgent vs digest. Goal: page loudly only for real emergencies.

| Tier | SNS Topic | Action | When |
|---|---|---|---|
| **Urgent** | `life-platform-alerts` | Remediation dispatcher in real time + the digest queue | Lambda outright failing, data loss risk, security incident |
| **Digest** | `life-platform-alerts-digest` | Batched daily via `alert-digest` Lambda | Warnings, slow trends, single-eval failures |
| **Paging** | `life-platform-paging` | Email (SNS subscription; the SMS one measured non-delivering 2026-12-13) | Dead pipeline, canary storage failure, budget tier 3, the alert email's own sender failing (ADR-143, amended 2026-12-13) |

**Who gets email (ADR-170, 2026-11-21):** neither topic emails the owner raw. The daily `alert-digest`
logs the full record (`digest_record`) for sessions and emails only the steps only the owner can take —
the registry `lambdas/operational/owner_actions.py` — with `Do: <action>` as the subject. Code and
config reds are a Claude session's (the SessionStart pre-flight lists every red).

**Amended 2026-12-13 (#6654, ADR-170/ADR-143 amendments):** the same 08:00 PT email also lists every
IMPORTANT alarm still in ALARM at send time — important = its alarm actions name `life-platform-alerts`
or `life-platform-paging` — with the condition, how long it has been red (since when, Pacific) and the
action (`owner_actions.ALARM_WORDS`). It is sent when an owner action is live or an important alarm is
standing red; a fire that recovered before the send is not listed, and digest-only reds are counted in
one line. The two alert-digest sender alarms page, so the email's own failure reaches the owner by a
path that does not run through it.

In code (CDK), alarm constructor chooses the topic via `digest=True/False` flag in `lambda_helpers.create_platform_lambda()`.

---

## Active alarms

The **canonical set is generated below straight from the CDK stacks** — it cannot drift
from `cdk/stacks/*.py` (that was the failure mode: this doc once named four alarms that
didn't exist, hand-fixed in #932; #934 machine-maintains it). Alarms route to one of two
SNS topics by tier (ADR-050/052): **urgent** (`life-platform-alerts`, real-time remediation dispatch, no raw email since ADR-170 —
e.g. `life-platform-daily-brief-errors`, `life-platform-canary-anthropic-failure`,
`life-platform-dlq-depth-warning`) or **digest** (`life-platform-alerts-digest`, batched
daily — e.g. `slo-source-freshness`, `ingest-consecutive-failures-*`). Which tier an alarm
uses is a CDK property (`digest=` / topic choice), not captured in the generated list —
read the stack for routing.

> ⚠️ There is **no fleet-wide ingestion-error alarm** by design — the per-Lambda
> `ingestion-error-*` alarms were consolidated 2026-05-29 (CloudWatch's ~10-metric-math
> cap prevents a 19-function aggregate that pages). Ingestion failure is caught downstream
> via `slo-source-freshness`, `ingest-consecutive-failures-*`, the DLQ-depth alarms, and
> the canary. Budget breaches page via an AWS Budget + cost-governor SSM tiers
> (`life-platform-monthly-75`, $215 ceiling, ADR-133), not a CloudWatch alarm.
> A second budget, `life-platform-account-spend-notices`, covers this account only and emails at two
> fixed actual-spend marks (`ACCOUNT_SPEND_NOTICES_USD`, `cdk/stacks/core_stack.py`). It is a notice, not a control.

**OAuth auth-death coverage (#1960).** `ingest-auth-unhealthy-24h` is the fleet-wide
aggregate (dimensionless `LifePlatform/OAuth IngestAuthHealthy`, Min<1 over a
`period=54000s` (15 h) window — #2976 re-cut it from 24h to 1h once every
authenticated-successful run emitted a 1, and #4641 widened it to 15 h because the sparse
sub-daily crons leave a 14 h gap a shorter window would flap across; a recovered fleet
therefore clears up to ~15 h after the last unhealthy datapoint; the name's `-24h` suffix
is historical). It
fires for ANY breaker source but by construction cannot name which one — so it is a
"something died" page, not a diagnosis. `lambdas/common/auth_breaker.py` therefore emits
the same 0/1 twice: dimensionless (feeding that aggregate, unchanged) and with
`Source=<name>`, which the per-source `ingest-auth-unhealthy-{src}` alarms read. Every
credentialed source now has per-source coverage — either an
`ingest-consecutive-failures-{src}` alarm (whoop, withings, strava, eightsleep, hevy) or
an `ingest-auth-unhealthy-{src}` one (todoist, habitify, dropbox urgent; whoop and notion
to digest — notion is `monitored: False`; garmin's alarms went with the source's retirement, #4640). The set is **derived, not hand-listed**: the `oauth` facet
in `lambdas/ingestion/source_registry.py` is the authority and
`tests/test_oauth_alarm_coverage.py` fails CI if a credentialed source has no alarm or is
routed to the wrong topic.

**Two more fleet aggregates read a dimensionless series, and until 2026-08-27 nothing wrote
it (#3260).** `slo-ai-coaching-success` (dimensionless `LifePlatform/AI AnthropicAPIFailure`,
`Sum >= 3` per 86400s) and `life-platform-ddb-item-size-warning` (dimensionless
`LifePlatform/DynamoDB ItemSizeBytes`, `Maximum >= 307200`) are both built with **no**
`dims=`, while every emitter attached a dimension (`{LambdaFunction=…}` for the seven AI
failure sites, `{Source=…}` for the single item-size site). CloudWatch does not roll a
custom metric up across dimension sets, so both alarms watched a series that was never
written — the AI one measurably: **0 datapoints in 180 days** against 329 real
`{LambdaFunction=daily-brief}` failures and a 191-failure day across five Lambdas, last
state change 2026-03-08 with `StateReason: "no datapoints were received"`. Fixed the
`auth_breaker` way — the emitters now write **both** datapoints in one `put_metric_data`
call. Both alarms stay dimensionless **deliberately**: they are fleet aggregates, and a
dimension would silently reinterpret `Sum >= 3` as a per-function threshold and `Maximum`
as a per-source one. `tests/test_alarm_emission_dimension_3260.py` sweeps `lambdas/` for
every emitter of those two metric names — a new emitter that forgets the dimensionless
twin reds CI — and pins the alarms' dimensionlessness.

<!-- BEGIN GENERATED: alarm-inventory — deploy/sync_doc_metadata.py (#934); do not hand-edit -->

_**153** CloudWatch alarms are defined in `cdk/stacks/*.py` and AST-discovered by `deploy/sync_doc_metadata.py::_auto_discover_alarm_names` (#795 counts them, #934 names them). Regenerated by `python3 deploy/sync_doc_metadata.py --apply` and gated by `--check`: add / rename / remove an alarm in CDK and this updates automatically; a name here that no stack defines reds CI._

**`compute_stack.py`** (3)

- `coach-vision-no-invocations-7d`
- `field-notes-missing`
- `ingestion-error-coach-recommendation-writer`

**`email_stack.py`** (2)

- `chronicle-delivery-heartbeat`
- `weekly-signal-delivery-heartbeat`

**`ingestion_stack.py`** (2)

- `hae-webhook-errors`
- `hevy-template-index-not-rebuilt-48h`

**`mcp_stack.py`** (13)

- `calibration-deadman`
- `fitness-battery-missed`
- `life-platform-recursive-loop`
- `mcp-server-duration-high`
- `mcp-throttles`
- `mcp-tool-duration-manage-hevy-routine`
- `mcp-tool-duration-plan-next-session`
- `mcp-warmer-error`
- `mcp-warmer-no-invocations-24h`
- `nightly-predraft-missing`
- `panel-weekly-grade-missing`
- `predraft-not-committable`
- `slo-mcp-availability`

**`monitoring_budget_alarms.py`** (1)

- `budget-tier-unreadable`

**`monitoring_compute_alarms.py`** (5)

- `character-public-inputs-degraded`
- `compute-outputs-heartbeat`
- `compute-outputs-missing`
- `compute-pipeline-stale`
- `compute-pipeline-stale-heartbeat`

**`monitoring_denial_alarms.py`** (1)

- `swallowed-permission-denial`

**`monitoring_prediction_alarms.py`** (4)

- `commitments-ungraded`
- `grading-stalled`
- `prediction-gradable-share-low`
- `prereg-overdue`

**`monitoring_recovery_alarms.py`** (1)

- `daily-brief-not-sent-24h`

**`monitoring_silence_alarms.py`** (9)

- `between-chronicle-scrub-failed-closed`
- `chronicle-autopublish-held`
- `chronicle-status-write-failed`
- `expert-gate-infra-hold`
- `freshness-sentinel-write-failed`
- `panelcast-autopublish-held`
- `recall-index-failed-chronicle-approve`
- `recall-index-failed-wednesday-chronicle`
- `telegram-coach-hold`

**`monitoring_stack.py`** (60)

- `ai-canary-blind`
- `ai-canary-heartbeat`
- `ai-canary-overall`
- `board-verdict-silence-7d`
- `budget-tier-hardstop`
- `budget-tier-sustained-7d`
- `cloudtrail-delivery-stale`
- `coherence-heartbeat`
- `coherence-overall`
- `cost-governor-heartbeat`
- `daily-brief-duration-high`
- `daily-brief-no-invocations-24h`
- `daily-debrief-no-invocations-24h`
- `freshness-interior-gap`
- `freshness-interior-gap-heartbeat`
- `hae-webhook-no-invocations-24h`
- `ingest-auth-unhealthy-24h`
- `ingest-auth-unhealthy-dropbox`
- `ingest-auth-unhealthy-habitify`
- `ingest-auth-unhealthy-notion`
- `ingest-auth-unhealthy-todoist`
- `ingest-auth-unhealthy-whoop`
- `ingest-consecutive-failures-eightsleep`
- `ingest-consecutive-failures-hevy`
- `ingest-consecutive-failures-strava`
- `ingest-consecutive-failures-whoop`
- `ingest-consecutive-failures-withings`
- `ingest-liveness-heartbeat`
- `ingest-liveness-unhealthy`
- `ingest-reconciliation-hevy`
- `ingest-reconciliation-hevy-heartbeat`
- `ingest-reconciliation-strava`
- `ingest-reconciliation-strava-heartbeat`
- `ingest-reconciliation-whoop`
- `ingest-reconciliation-whoop-heartbeat`
- `life-platform-alert-digest-errors`
- `life-platform-alert-digest-queue-age`
- `life-platform-between-chronicle-kill-switch-skip`
- `life-platform-budget-tier-escalation`
- `life-platform-chronicle-email-sender-kill-switch-skip`
- `life-platform-daily-brief-errors`
- `life-platform-daily-brief-memory-high`
- `life-platform-ddb-item-size-warning`
- `life-platform-ddb-throttled-requests`
- `life-platform-dlq-consumer-errors`
- `life-platform-ingestion-dlq-messages`
- `life-platform-remediation-dispatcher-errors`
- `life-platform-s3-bucket-size-high`
- `life-platform-weekly-signal-kill-switch-skip`
- `mcp-auth-failures`
- `paging-budget-tier-3`
- `paging-pipeline-dead`
- `qa-paused-by-budget`
- `qa-smoke-failures`
- `qa-smoke-heartbeat`
- `qa-smoke-warnings`
- `sensor-self-test-stale`
- `slo-ai-coaching-success`
- `slo-daily-brief-delivery`
- `slo-source-freshness`

**`monitoring_token_alarms.py`** (5)

- `ai-daily-spend-high`
- `ai-dev-session-month-high`
- `ai-tokens-daily-brief-runaway`
- `ai-tokens-platform-daily-total`
- `token-alarm-genesis-window-active`

**`operational_stack.py`** (29)

- `canary-no-invocations-1h`
- `cost-metric-drift-sustained`
- `freshness-checker-errors`
- `hevy-restamp-errors`
- `hevy-routine-cron-errors`
- `ingestion-error-inbound-auth-gate`
- `ingestion-error-insight-email-parser`
- `ingestion-error-og-image-generator`
- `ingestion-error-pipeline-health-check`
- `ingestion-error-reading-cover-pipeline`
- `ingestion-error-reading-recall-sweep`
- `ingestion-error-recap-card-generator`
- `key-rotator-errors`
- `life-platform-canary-anthropic-failure`
- `life-platform-canary-ddb-failure`
- `life-platform-canary-mcp-failure`
- `life-platform-canary-pitr-disabled`
- `life-platform-canary-s3-failure`
- `life-platform-canary-subscribe-cleanup-failure`
- `life-platform-canary-subscribe-residue`
- `life-platform-data-export-errors`
- `life-platform-delete-user-data-errors`
- `life-platform-dlq-depth-warning`
- `life-platform-freshness-checker-not-emitting`
- `life-platform-inbound-auth-gate-bypassed`
- `life-platform-insight-email-parser-parse-failure`
- `permanence-errors`
- `permanence-heartbeat`
- `recap-card-no-invocations-24h`

**`serve_stack.py`** (15)

- `reader-call-accepted-spike`
- `site-api-ai-errors`
- `site-api-ai-throttles`
- `site-api-content-filter-fallback`
- `site-api-errors`
- `site-api-handled-5xx`
- `site-api-invocation-spike`
- `site-api-p95-latency-high`
- `site-api-p95-latency-sustained`
- `site-api-throttles`
- `telegram-event-sweep-heartbeat`
- `telegram-webhook-errors`
- `telegram-webhook-throttles`
- `telegram-worker-errors`
- `telegram-worker-throttles`

**`web_stack.py`** (3)

- `email-subscriber-errors`
- `life-platform-og-image-errors`
- `progress-viewer-errors`

<!-- END GENERATED: alarm-inventory -->

---

## CloudWatch namespaces

**The inventory lives in `deploy/emf_namespace_ledger.py` — one row per namespace with its
owner, its consumer (alarm / dashboard / code reader / dated ritual) and a keep-or-retire
verdict (#2837).** Print it with `python3 deploy/emf_namespace_ledger.py --table`; the
producers and consumers in that table are derived from the tree by AST at print time, so
they cannot drift. Grade the live estate against it with
`python3 deploy/emf_series_census.py`, and see `docs/PROPORTIONALITY.md` for the monthly
census log and the cost framing.

A hand-maintained table used to sit here, and it is worth recording what it had become,
because it is the argument for deriving this one. It listed **8** of the platform's **31**
`LifePlatform/*` namespaces. It named `LifePlatform/SiteApi` — the casing twin #3002
removed — with three metrics (`RouteHits`/`RouteDuration`/`RouteErrors`) that have never
existed in the live estate. It gave `LifePlatform/Canary` the metrics `CanaryMCPFail` and
`CanaryAnthropicFail`; the live names are `CanaryMCPPass` and `CanaryAnthropicPass`, so
the polarity was inverted. `LifePlatform/MCP`'s `ToolError` is really `ToolErrors`. Every
one of those was wrong in a way that reads as authoritative, sitting directly below a
machine-maintained alarm inventory that had been correct the whole time.

AWS's own namespaces are unchanged and out of the ledger's scope (they are free and not
inventoried): `AWS/Lambda` (invocations, errors, duration, throttles), `AWS/DynamoDB`
(capacity, throttles), `AWS/CloudFront` (hits, error rates, cache hit ratio), `AWS/SES`
(send, delivery, open, click, bounce, complaint), `AWS/SQS` (queue depth, message age).

---

## Logs

### Log groups
Every Lambda has its own log group at `/aws/lambda/<function-name>`. CloudWatch Logs Insights queries:

```
filter @message like /ERROR/
| sort @timestamp desc
| limit 50
```

### Retention
- **Default:** 30 days (set via CDK `log_retention=ONE_MONTH`, V2 P2.3)
- **Critical Lambdas** (canary, key-rotator, dlq-consumer): consider 90d retention manually

### Structured logging
All Lambdas use `platform_logger.get_logger()` which emits JSON like:

```json
{
  "timestamp": "2026-05-19T15:00:00Z",
  "level": "INFO",
  "source": "daily-brief",
  "lambda": "daily-brief",
  "lambda_version": "$LATEST",
  "correlation_id": "daily-brief#2026-05-18",
  "message": "Date: 2026-05-18 | sources: whoop, sleep, ..."
}
```

This lets Logs Insights filter by source, correlation_id, etc.

**A bare `logging.getLogger(__name__)` in a bundled module can be dark on the wire** while a
`caplog` test on the same line passes: `get_logger()` attaches its own handler with
`propagate=False` and keeps its own singleton map, so a module logger's records never reach
the function's CloudWatch stream, and `logging.getLogger("daily-brief")` returns a
*different* object (#3283). Observability lines in `lambdas/` go through
`platform_logger.get_logger("<function>")`; to test them, attach a recording
`logging.Handler` to the instance `get_logger` returns — `caplog` structurally cannot capture
them. A "so a recurrence cannot be dark" acceptance box needs the line proven by an invoke,
not by a unit test.

---

## CloudWatch Logs Insights — useful queries

### Last 20 errors across all Lambdas (last 1h)
```
fields @timestamp, @log, @message
| filter @message like /ERROR/ or @message like /Traceback/
| sort @timestamp desc
| limit 20
```

(Run in CloudWatch Logs Insights with "All log groups" selected.)

### Daily-brief output verification
```
fields @timestamp, @message
| filter @log like /daily-brief/
| filter @message like /Sent:/
| sort @timestamp desc
| limit 10
```

### Slowest MCP tool calls last 24h
`mcp/handler.py::_emit_tool_metric` prints one EMF JSON line per call (`ToolName`, `ToolDuration` ms, `ToolErrors`), which Logs Insights auto-parses:
```
fields @timestamp, ToolName, ToolDuration
| filter ispresent(ToolDuration)
| sort ToolDuration desc
| limit 20
```

### Token telemetry — daily AI cost estimation
Spend is metered centrally in `bedrock_client.invoke()` (G1), not by per-Lambda log lines — there is no `Token usage` log line to query. Read the metrics instead (namespace `LifePlatform/AI`: `AnthropicInputTokens`, `AnthropicOutputTokens`, `AnthropicCacheReadTokens`, `AnthropicCacheWriteTokens`, `EstimatedCostUSD`, each per `LambdaFunction` plus a dimensionless twin):
```bash
aws cloudwatch get-metric-statistics --namespace LifePlatform/AI --metric-name EstimatedCostUSD \
  --start-time $(date -u -v-1d +%Y-%m-%dT%H:%M:%S) --end-time $(date -u +%Y-%m-%dT%H:%M:%S) \
  --period 3600 --statistics Sum --region us-west-2
```
Prices live in `lambdas/ai/bedrock_client.py` (per-model rows), not here.

---

## Dashboards (CloudWatch)

CDK-managed dashboards (`cdk/stacks/monitoring_dashboards.py`; names live-verified 2026-10-17):

- `life-platform-ops` — the headline ops view: ingestion health (a `SEARCH` over every ingestion Lambda's errors), the compute pipeline, alarm states
- `life-platform-site-api-dashboard` — site-api traffic and errors
- `life-platform-site-api-latency` — exists live but is **not defined anywhere in `cdk/`** (console-created; a retire-or-adopt owner call)

Anything else (AI spend, subscriber engagement, CloudFront) is read from the metrics directly: `LifePlatform/AI`, `AWS/SES`, `AWS/CloudFront`.

---

## On-call procedure

If you're paged (or notice red alarms during a routine check):

1. **Identify** — look at the alarm name + check `aws cloudwatch describe-alarms --alarm-names <name>` for details
2. **Triage** — is it real (user-impacting) or noisy (single-eval false positive)? Most alarms wait for 2+ evaluation periods before firing.
3. **Investigate** — pull the Lambda's logs from the time of failure
   ```bash
   aws logs filter-log-events --log-group-name /aws/lambda/<fn> \
     --region us-west-2 --start-time $(($(date +%s) - 3600))000 \
     --filter-pattern ERROR --max-items 10
   ```
4. **Mitigate** — common patterns:
   - Lambda erroring on every invoke → rollback (`bash deploy/rollback_lambda.sh <fn>`)
   - OAuth failure → check secret, re-auth source (e.g., `python3 setup/setup_whoop_auth.py`; procedures: `docs/SECRETS_ROTATION.md`)
   - Rate limit → wait or raise the rate limiter cap
   - Cost spike → identify spending Lambda; consider throttling
5. **Document** — add entry to `docs/INCIDENT_LOG.md` if user-impacting

---

## Metrics gaps + open items

The backlog is GitHub Issues (ADR-099; `docs/BACKLOG.md` is a frozen archive). Monitoring-relevant gaps:

- **Synthetic monitoring** for the public site is the qa-smoke Lambda (`qa-smoke-failures` / `qa-smoke-warnings` / `qa-smoke-heartbeat` alarms) plus the CloudWatch canary on MCP, DDB, S3 and Anthropic (`life-platform-canary-*-failure`)
- Positive daily-brief absence detection exists: `daily-brief-no-invocations-24h` (<1 invocation in 24h). (`life-platform-daily-brief-invocations` was REMOVED 2026-03-10 — don't cite it.) The old "infer from absence of errors" gap is closed
- **Token telemetry is central** — every Claude call goes through `bedrock_client.invoke()`, which emits tokens + `EstimatedCostUSD` (the old per-Lambda rollout gap is closed)
- **Cost anomaly detector** is on (Default-Services-Subscription, daily email)
- **Dashboard-as-code** is in use for `life-platform-ops` and the site-api dashboards (`cdk/stacks/monitoring_dashboards.py`)

---

## Cost of monitoring

| Item | Cost / month |
|---|---|
| CloudWatch alarms (103 × $0.10, first 10 free) | ~$9-10 |
| CloudWatch metrics (custom, ~50 metrics) | included in alarms |
| Logs storage (~1 GB across all Lambdas) | $0.50 |
| Logs ingestion (~5 GB/mo) | $2.50 |
| CloudTrail data events (raw/* + uploads/*) | ~$0.50 |
| SES tracking events | $0 |
| **TOTAL** | **~$19/month** |

Alarm count here is **live-measured, not estimated**: `aws cloudwatch describe-alarms`
returned **103** metric alarms in us-west-2 on 2026-08-19. Two traps in that measurement:

- The call **paginates**. `--query 'length(MetricAlarms)'` reports per-page and prints
  `50 / 50 / 3`, which reads as "~50" at a glance — plausibly how the retired estimate
  survived. Count the names, not the page length.
- It is **not** the same number as the generated inventory above, which says **104**
  alarms *defined in `cdk/stacks/*.py`*. CDK-defined and live-deployed are different
  measures and are expected to differ by small amounts; billing follows the live count.

The estate deliberately re-grew from ~41 after COST-A; #2891 tracks deduping it under
ADR-116's rule that silent-failure coverage is never traded for dollars.

Monitoring is no longer "roughly half" the bill — at a ~$124/mo measured steady state it is
closer to a sixth. Most issues still surface here before a reader notices, which is what the
line buys.

---

**Verified:** 2026-10-17
