# Secrets Rotation Procedures

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-13

Last updated: 2026-07-25 (#1630 — `life-platform/bluesky` app-password row + procedure, ADR-140 precondition; see `docs/RUNBOOK_SYNDICATION.md`. Prior: #1329 — manual-rotation staleness routed to the remediation agent's curated needs-human email instead of raw daily SNS; one-command `deploy/rotate_ai_keys.sh` prep; #935 — Whoop re-auth script moved to `setup/setup_whoop_auth.py`, callback-server flow)

Phase 2.6 (2026-05-16): single source of truth for how each Life Platform secret is rotated. Used by both the operator (manual rotations) and the freshness checker (staleness alerts).

**Update (2026-07-10):** the 2026-05 deletion-window era is over — 21 active secrets, 0 deleting (live-verified; inventory: `SECRETS_MAP.md`). `notion` was restored 2026-05-24 and sits live-but-idle (retire-candidate, owner decision pending); `dropbox` + `anthropic-api-key` completed deletion. The `ingestion-keys` bundle remains authoritative for its members.

## Summary table

| Secret | Type | Rotation | Cadence | Alert threshold |
|--------|------|----------|---------|-----------------|
| `life-platform/mcp-api-key` | Generated | **Auto via key-rotator Lambda** | 90 days | — (managed by Secrets Manager rotation) |
| `life-platform/whoop` | OAuth refresh token | **Auto on use** (per-invocation refresh) | Hourly | 60 days |
| `life-platform/withings` | OAuth refresh token | **Auto on use** | Hourly | 60 days |
| `life-platform/strava` | OAuth refresh token | **Auto on use** | Hourly | 60 days |
| ~~`life-platform/garmin`~~ | ~~OAuth refresh token (garth)~~ | **Retired 2026-10-11 (#4640)** — direct-API function retired, no consumer, no checker names it; owner-attended delete pending (`docs/SECRETS_MAP.md`). |
| `life-platform/eightsleep` | OAuth refresh token | **Auto on use** | Hourly | 60 days |
| `life-platform/ai-keys` | Anthropic API key | **Retired 2026-11-29 (#6351)** — no reader, no grant, no checker names it; vendor key disabled 2026-12-13, secret in its deletion window, permanently removed 2027-01-01 (see below). | — | — |
| `life-platform/site-api-ai-key` | Anthropic API key (isolated) | **Retired 2026-11-29 (#6351)** — same. | — | — |
| `life-platform/notion` | Notion integration token | **Retire-candidate, live but idle** — the deletion due 2026-05-24 was reversed (restored); the `ingestion-keys` bundle is authoritative for ingestion; still in the freshness checker's `MANUAL_ROTATION_SECRETS`; deletion is an owner decision (`docs/SECRETS_MAP.md` Cleanup, #2890). | — | 120 days |
| ~~`life-platform/dropbox`~~ | ~~Dropbox app key~~ | **Retired 2026-05-19, deleted (window closed 2026-05)** — the dropbox fields live in the `ingestion-keys` bundle. |
| `life-platform/todoist` | Todoist personal token | **Manual** | 365 days | 120 days |
| `life-platform/habitify` | API key | **Manual** | 180 days | 120 days |
| `life-platform/ingestion-keys` | Bundle (Notion + Habitify + Todoist + Dropbox; HAE field vestigial and unread, #6615) | **Manual** | follow individual | 120 days |
| `life-platform/eightsleep-client` | OAuth client credentials | **Manual** (rare) | 365 days | 120 days |
| `life-platform/bluesky` | Bluesky **scoped app password** (AT `createSession`; never the account password) | **Manual** — `docs/RUNBOOK_SYNDICATION.md` Runbook 1 | 180 days | — (not yet in the freshness checker's `MANUAL_ROTATION_SECRETS`; add in the #1629 PR when the poster consumer ships). **Deletion scheduled 2026-12-14** (window to 2027-01-13): syndication was never activated; re-provision per `docs/RUNBOOK_SYNDICATION.md` if it is ever started |

## Auto-rotation: `mcp-api-key`

Implemented by `lambdas/operational/key_rotator_lambda.py` (function `life-platform-key-rotator`). Secrets Manager triggers the Lambda on a 90-day schedule (`AutomaticallyAfterDays: 90`; live-verified 2026-10-17: rotation enabled, last rotated 2026-10-09). 4-step protocol: `createSecret → setSecret → testSecret → finishSecret`. The MCP Lambda picks up the new key within ~5 min via the Bearer cache TTL.

**What a rotation ends (#6639).** The remote OAuth path's refresh tokens are stored only as an HMAC under this key, so a rotation makes every outstanding refresh token unmatchable at once: each remote client (claude.ai, the mobile app) refreshes into `invalid_grant` and walks `/authorize` again (the access code, unless its browser still holds the approval cookie — which is also HMAC-bound to the key). Live `lps_` session bearers are not key-bound and run out their 24 h. To end every remote refresh family *without* a rotation, set `revoked=true` on the `OAUTH#matthew` / `RFAMILY#<id>` rows (`mcp/core.py` refresh section).

**No manual action needed.** Verify enablement:
```bash
aws secretsmanager describe-secret --secret-id life-platform/mcp-api-key \
  --query '{Enabled:RotationEnabled,LastRotated:LastRotatedDate,NextRotation:NextRotationDate}'
```

## Auto-on-use: OAuth secrets

Whoop/Withings/Strava/EightSleep ingestion Lambdas refresh tokens on every successful API call and write the new refresh token back via `save_secret()` (PR2 of the v7.0.0 alert work added writeback-safety so SM hiccups don't cascade into 401 spam).

**No manual action needed under normal operation.** If a source goes silent for >60 days (e.g., extended absence, source API change), the freshness checker fires an alert and the operator should re-auth manually.

### Manual OAuth re-auth procedures

**Whoop (dead refresh token — full re-auth):**
```bash
python3 setup/setup_whoop_auth.py
# Local callback server on http://localhost:3000/callback + browser OAuth consent
# (same shape as setup/fix_withings_oauth.py); exchanges the code, verifies the new
# token against /recovery, and updates life-platform/whoop in place, preserving
# client_id/client_secret. `--manual` = paste-the-URL fallback (headless / port busy);
# `--backfill` = also trigger whoop-data-ingestion after.
```
Tokens normally never die (auto-refresh + writeback every hourly run; a lost refresh
response = permanently dead token = the 2026-06 outage). Manual fallback if the
script can't run:
```bash
# 1. client_id/client_secret live in the secret:
aws secretsmanager get-secret-value --secret-id life-platform/whoop --query SecretString --output text
# 2. Authorize in a browser (redirect URI registered as http://localhost:3000/callback):
#    https://api.prod.whoop.com/oauth/oauth2/auth?client_id=<id>&redirect_uri=http://localhost:3000/callback&response_type=code&scope=read:recovery%20read:sleep%20read:workout%20read:profile%20read:body_measurement
# 3. Exchange the code at https://api.prod.whoop.com/oauth/oauth2/token (grant_type=authorization_code)
# 4. Write the updated JSON (with the new refresh_token) back:
aws secretsmanager put-secret-value --secret-id life-platform/whoop --secret-string '<updated JSON>'
```
(#935 closed the find-it trap: the script moved `deploy/` → `setup/setup_whoop_auth.py` so it sits with its siblings, and gained the withings-style local callback server.)

**Garmin: retired 2026-10-11 (#4640).** The direct-API ingestion function is gone and no checker names the secret, so there is no live re-auth procedure; the `setup/setup_garmin_*.py` scripts are dormant and apply only if the source is revived (`docs/SECRETS_MAP.md`).

**Withings:**
```bash
python3 setup/fix_withings_oauth.py
# Local callback server + browser OAuth consent + writes to life-platform/withings
```

Dropbox: `python3 setup/setup_dropbox_auth.py`. Eight Sleep: `python3 setup/setup_eightsleep_auth.py` (account login, not a browser consent).

The Whoop, Withings, Dropbox and Eight Sleep scripts clear the source's auth-breaker marker themselves once the new token verifies (`setup/oauth_reauth_common.py`, #2085).

**Strava — there is no re-auth script.** `setup/` holds none, and `setup/oauth_reauth_common.py` is only the breaker-clear helper the other scripts call, not a generic OAuth flow. `strava-data-ingestion` reads `life-platform/strava` and uses its `client_id`, `client_secret`, `refresh_token`, `access_token` and `expires_at` fields (`lambdas/ingestion/strava_lambda.py`). If the refresh token dies, re-mint it by hand:
1. Read `client_id` (and `client_secret`) from `life-platform/strava`.
2. In a browser, open Strava's authorize page — `https://www.strava.com/oauth/authorize?client_id=<id>&response_type=code&redirect_uri=http://localhost&approval_prompt=force&scope=activity:read_all` — approve, and copy the `code` parameter from the address the browser is sent to (the page itself will not load; that is expected).
3. Exchange the code at `https://www.strava.com/oauth/token` (`client_id`, `client_secret`, `code`, `grant_type=authorization_code`). The response carries `access_token`, `refresh_token` and `expires_at`.
4. Write those three fields back into `life-platform/strava`, keeping `client_id` and `client_secret` and every other field as they are (`put-secret-value` replaces the whole secret string, so put back the full JSON with only those three values changed). Do not leave the JSON in a file afterwards.
5. Nothing clears the breaker for you on this path: delete the `strava` marker (the command is in `docs/RUNBOOK.md` → Common Issues → the Garmin entry's Step 2, "the same shape clears any source"), then trigger one run of `strava-data-ingestion` (`docs/RUNBOOK.md` → "How to Manually Trigger a Lambda").

## Manual rotation: Anthropic + 3rd-party API keys

These services don't expose a rotation API. Procedure:

### `ai-keys` and `site-api-ai-key` (Anthropic) — retired, not rotated (#6351)

Neither secret is rotated any more. Inference is Bedrock/IAM (ADR-062, the one chokepoint
`lambdas/ai/bedrock_client.py`); since #6351 no code path reads either secret, no Lambda
environment names one, and no role is granted one
(`tests/test_no_legacy_anthropic_key_path_6351.py`). `deploy/rotate_ai_keys.sh` moved to
`deploy/archive/onetime/`.

What the dependency check found, for the record: there was no fallback that could reach the
vendor API — the transport kept only the request body. Four handlers still FETCHED a key before
every model call and discarded it (`ai-expert-analyzer`, `field-notes-generate`,
`daily-insight-compute` read `ai-keys`; `life-platform-site-api-ai` read `site-api-ai-key`), so
the grants could not be removed before that code was.

State (2026-12-13, #6351 closed): the vendor key was disabled by the owner on 2026-12-13, and
both secrets have been scheduled for deletion since 2026-12-02; Secrets Manager removes them
permanently on 2027-01-01. Nothing reads them. The one step left is the repo-side tidy once they
are gone: move both names to `DELETED_SECRETS` in `tests/test_iam_secrets_consistency.py` and
`tests/test_secret_references.py`, strike their rows in `docs/ARCHITECTURE.md`, and run
`python3 deploy/sync_doc_metadata.py --refresh-secrets`.

### `todoist` — two secrets, then the breaker, then one run

The Todoist token is stored twice, and both copies must carry the new value:

| Secret | Field | Read by |
|---|---|---|
| `life-platform/ingestion-keys` | `todoist_api_token` | `todoist-data-ingestion` (`lambdas/ingestion/todoist_lambda.py`) |
| `life-platform/todoist` | `todoist_api_token` (the readers also accept a `todoist` key — keep whichever key the secret already has) | the MCP Todoist tools (`mcp/tools_todoist.py`) and Monday Compass (`lambdas/emails/monday_compass_lambda.py`) |

1. At Todoist, Settings → Integrations → Developer, copy the new API token (replacing it there invalidates the old one).
2. Update `life-platform/ingestion-keys`: change **only** the `todoist_api_token` field. The secret is a bundle that also carries the Notion, Habitify and Dropbox keys, and `put-secret-value` replaces the whole string, so put back the full JSON with that one value changed — never `{"todoist_api_token": "…"}` alone (see the `ingestion-keys` procedure below).
3. Update `life-platform/todoist` the same way: read it, change the token value, put the full JSON back.
4. Clear the `todoist` auth-breaker marker. The delete command is in `docs/RUNBOOK.md` → Common Issues → the Garmin entry's Step 2 ("the same shape clears any source"); use `USER#matthew#SOURCE#todoist`. Why it matters: on a 401 `lambdas/common/auth_breaker.py` writes a marker that holds the source for 24 hours, and Todoist runs once a day, so the next scheduled run arrives while the marker is still fresh and is skipped too. A token fix without the clear costs another day.
5. Trigger one run of `todoist-data-ingestion` (`docs/RUNBOOK.md` → "How to Manually Trigger a Lambda"). The gap-aware backfill refills the missed days; check its log for `Ingestion complete` with `0 errors`.
6. The `ingest-auth-unhealthy-todoist` and `ingest-auth-unhealthy-24h` alarms clear on their own as their windows roll past the last failure.

Worked example: the 2026-12-13 row in `docs/INCIDENT_LOG.md` (a 401 stopped Todoist ingestion; the token was replaced in both secrets, the breaker cleared and one run backfilled the missed day).

### `habitify` (dedicated secret)

1. Log into the source provider's developer settings
2. Generate a new token/key
3. Update Secrets Manager:
   ```bash
   aws secretsmanager put-secret-value --secret-id life-platform/<name> \
     --secret-string '{"<field>": "<new_value>"}'
   ```
4. Verify next ingestion run succeeds (check CloudWatch logs of the corresponding ingestion Lambda)
5. Revoke the old token

### `bluesky` (syndication + inbound — app password)

Added 2026-07-25 (#1630, ADR-140 precondition — the rotation runbook exists BEFORE any
automated poster). Full procedure, including the **leaked-token emergency path** (revoke
at the source first — phone-operable) and the post-recall companion runbook:
**`docs/RUNBOOK_SYNDICATION.md`**. Summary: create new app password at Bluesky →
Settings → Privacy and Security → App Passwords, `put-secret-value` on
`life-platform/bluesky` (preserve the JSON shape), verify via `createSession`, then
revoke the old app password. 15-min `secret_cache.py` TTL applies.
_Note (2026-12-14, #6654): the secret is scheduled for deletion (recovery window to 2027-01-13) — syndication was never activated. If it is ever started, re-provision the secret per the runbook first._

### `notion`, `dropbox`, HAE webhook key (bundle path — V2 update)

These three keys now live inside `life-platform/ingestion-keys`. Rotate by editing the bundle (see `ingestion-keys` procedure below).

**HAE webhook key, #5513 (c):** the webhook reads only `life-platform/hae-webhook` (`health_auto_export_api_key`); the cutover's bundle fallback is gone. A rotation writes the new value to that secret, then into the Health Auto Export app; the webhook's value cache is 15 minutes, so expect up to 15 minutes of 403s between the two steps.

### `ingestion-keys` (bundled)

This is a single secret containing keys for multiple sources (Notion + Habitify + Todoist + Dropbox + HAE webhook). When rotating any one of them:

1. Fetch current bundle:
   ```bash
   aws secretsmanager get-secret-value --secret-id life-platform/ingestion-keys \
     --query SecretString --output text > /tmp/keys.json
   ```
2. Edit the relevant field
3. Put back:
   ```bash
   aws secretsmanager put-secret-value --secret-id life-platform/ingestion-keys \
     --secret-string file:///tmp/keys.json
   rm /tmp/keys.json
   ```

## Monitoring

The `life-platform-freshness-checker` Lambda (schedule: its `schedule=` in `cdk/stacks/operational_stack.py`) checks the `LastChangedDate` of every monitored secret:
- **OAuth secrets** stale >60 days → urgent alert (single email, unchanged)
- **Manual-rotation secrets** stale >120 days → **routed to the self-healing remediation
  agent (#1329, 2026-07-19), NOT raw SNS.** Before #1329, freshness-checker SNS-published
  this straight to the daily digest on every run once a secret crossed the threshold —
  `life-platform/ai-keys` crossed it ~2026-07-06 and re-fired for 12+ consecutive days
  with zero action, training the channel into noise. Now the checker only logs +
  emits the `ManualRotationStaleCount` metric; `remediation/agent.py::stale_secret_signals`
  reads the same `DescribeSecret` data (read-only, `secretsmanager:DescribeSecret` only —
  the agent never sees key material) and `stale_secret_escalations` surfaces any secret
  whose *active* staleness (days past the SLA) exceeds 7 days as a NAMED, persistent line
  in the agent's Mon/Wed/Fri curated needs-human email — zero new cadence, deterministic
  (independent of the LLM triage), and it keeps recurring every run until the secret is
  actually rotated (`LastChangedDate` advances). See `remediation/agent.py` §"Manual-
  rotation secret staleness escalation (#1329)".

Metrics emitted to CloudWatch namespace `LifePlatform/Freshness`:
- `OAuthTokenStaleCount` — count of OAuth secrets past threshold
- `ManualRotationStaleCount` — count of manual-rotation secrets past threshold

## Compromise procedure

If a secret is leaked:

1. **Immediately** revoke at the source provider (Anthropic console, Whoop OAuth app, etc.)
2. Generate a new token; update Secrets Manager via the procedures above
3. Audit CloudTrail for any unauthorized use:
   ```bash
   aws cloudtrail lookup-events --lookup-attributes \
     AttributeKey=ResourceName,AttributeValue=life-platform/<name> \
     --start-time $(date -u -v-30d +%Y-%m-%dT%H:%M:%S)
   ```
4. Force a Lambda code redeploy if needed to bust the in-Lambda secret cache (or wait the 15-min cache TTL).

---

**Verified:** 2026-11-29 (#6351 — the two legacy Anthropic key secrets retired: no reader, no grant, left both manual-rotation lists; `deploy/rotate_ai_keys.sh` archived. Prior: 2026-10-17 full re-check against the code; prior: 2026-07-19 #1329 — manual-rotation staleness routed to the remediation agent's curated email instead of raw SNS; `deploy/rotate_ai_keys.sh` one-command prep; prior: #935 Whoop re-auth procedure, full sweep 2026-05-19 V2 audit)
