# Reserved Concurrency

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-10-17 (#1328)

## Current state

```
Account concurrency limit: 400     # verify: aws lambda get-account-settings
Reserved: site-api 20 · site-api-ai 2 · telegram-coach-worker 2 · mcp 10 · 4 OAuth ingesters × 1  (= 38)
Unreserved pool: 362               # live: UnreservedConcurrentExecutions, 2026-12-10
```

The account quota is a **maintained fact** — `account_concurrency_limit` in
`deploy/sync_doc_metadata.py::PLATFORM_FACTS`, policed on this page by
`scripts/check_doc_facts.py`. If AWS changes the quota, update the fact and this
page together (the gate reds otherwise). Refresh command:

```bash
aws lambda get-account-settings \
  --query 'AccountLimit.ConcurrentExecutions'   # → 400
```

## Where the reservations live

`add_property_override("ReservedConcurrentExecutions", …)` in two stacks. The two
public serving Lambdas (`cdk/stacks/serve_stack.py`) carry the traffic-sized caps:

| Function | Reserved | Rationale |
|----------|----------|-----------|
| `life-platform-site-api` | 20 | Public Function-URL origin. The old cap of 5 **bound daily** (ConcurrentExecutions Max = 5.0 every day 07-10..07-17, 627 synchronous 429s to readers over 30d, peak 110/day). 20 = 4× the measured saturation point. |
| `life-platform-site-api-ai` | 2 | AI ask endpoints; rate-limited 5/IP/hr — 2 is enough, and the cap is the blast-radius isolation (ADR-036). |

Other reservations (small, not traffic-sized; grep `ReservedConcurrentExecutions` in
`cdk/stacks/` for the live set):

| Function | Reserved | Why | Where |
|----------|----------|-----|-------|
| `telegram-coach-worker` | 2 | A chatty evening must not starve the site; sequential model calls, one user. | `serve_stack.py` |
| `life-platform-mcp` | 10 | ADR-010's abuse cap on the MCP Function URL (WAF cannot front a Function URL). Above the measured peak (ConcurrentExecutions daily Max 1–4, 14 days to 2026-11-08); `mcp-throttles` (≥5/15 min → digest) shows it binding. The warmer is not capped. **Declared in CDK by #5541; live only after `cdk deploy LifePlatformMcp`** — until then `get-function-concurrency` was empty. It was live by 2026-12-10 (reserved 10; unreserved pool 362 of 400). | `mcp_stack.py` |
| `whoop-data-ingestion`, `withings-data-ingestion`, `strava-data-ingestion`, `eightsleep-data-ingestion` | 1 each | OAuth race prevention — one concurrent invocation per OAuth Lambda (ADR-036). | `ingestion_stack.py` |

Live values confirmed read-only with `aws lambda get-function-concurrency` on all
the seven reserved functions (20 / 2 / 2 / 10 / 1 / 1 / 1 / 1) and `get-account-settings` (400 total, 362 unreserved), 2026-12-10.

## Sizing posture

Sized against **measured traffic, by choice — no load testing** at <0.1 rps
steady-state; revisit if sustained traffic approaches ~1 rps or the Throttles
alarms below fire on a normal day.

## Monitoring (the part that was missing)

`Throttles` alarms exist for **every serve-stack Lambda** (`site-api-throttles`,
`site-api-ai-throttles` — ≥5/15min → digest). Declared beside the functions in
`serve_stack.py`; `tests/test_serve_throttles_alarms.py` asserts one alarm per
serve-stack Lambda and that the cap clears the measured saturation point, so
neither can silently regress. A throttle on the public serving path is a
synchronous 429 to a real reader — it is never an unobserved event again.

## Rollback

```bash
aws lambda put-function-concurrency --function-name <name> --reserved-concurrent-executions 0
# or via CDK: lower/remove the property override + cdk deploy LifePlatformServe
```

## History

- 2026-05-16 (Phase 1.5): account limit was 10 — dangerously low; reserving at
  that quota would have collapsed the unreserved pool, so overrides were staged
  but disabled.
- 2026-05-19: AWS case 177921309700709 filed to raise 10 → 100.
- 2026-06-17: quota raise approved; site-api=5 / site-api-ai=2 enabled in
  `serve_stack.py`. (The broader 27-reservation plan across daily-brief/MCP/
  ingestion was **not** adopted — async paths retry via the ADR-116 DLQ posture
  and don't need reservations.)
- 2026-07-18 (#1328): site-api 5 → 20 after the cap measurably bound daily;
  Throttles alarms added (zero existed anywhere before this).
