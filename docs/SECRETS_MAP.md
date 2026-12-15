# Secrets Map — central reference for source → secret mapping

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-13
> **Dated publication note (2026-08-23, #3043 DIL-012):** this inventory of secret
> **names and locations** is published deliberately — names are references, not
> credentials; every value lives in AWS Secrets Manager behind IAM. The map is what
> lets a successor (and the drift gates) reason about credential coverage without
> access to any value. Rotation procedures: `docs/SECRETS_ROTATION.md`.
> **Sources of truth:** `aws secretsmanager list-secrets --region us-west-2` (inventory) · `grep -rln "life-platform/<name>" lambdas/ mcp/ cdk/` (consumers) · `cdk/stacks/role_policies*.py` (IAM grants — the facade plus its per-domain siblings, #2604)

**Reconciled against AWS Secrets Manager on 2026-08-02** (#1957 — re-read live via
`python3 deploy/sync_doc_metadata.py --refresh-secrets`, which also rewrites the
`secret_count` literal + its `live-verified` stamp; `scripts/check_doc_facts.py` reds CI
when that stamp passes 90 days).

**Current state (re-read live 2026-12-14, names only): 25 active secrets us-west-2 + 5 in their deletion window (`ai-keys`, `site-api-ai-key`, and — scheduled 2026-12-14, owner-approved on #6654, window to 2027-01-13 — `progress-token-secret`, `youtube`, `bluesky`) + 2 us-east-1 — see the us-east-1 section below.** (Prior read, 2026-10-17: 28 active us-west-2 + `garmin` in its window, #4640.) The platform-wide registry count is the `secrets` key of `model/platform_model.json` `cost_surface`; the synced `secret_count` literal in `deploy/sync_doc_metadata.py` is refreshed by `--refresh-secrets`, not by hand here.
The 2026-05-19 state (12 active + 3 pending deletion) is history: `dropbox` and
`anthropic-api-key` completed deletion; `notion` was kept (restored 2026-05-24, the
day its deletion was due — it exists live, last accessed 2026-03-09; ingestion reads
the bundle, so it's a retire-candidate, see Cleanup below); and the site tokens, Hevy
write key, TTS, Pexels, GitHub dispatch + billing PATs, the origin secret, YouTube,
Bluesky and the digest recipient list were added since — all rows below.

---

## Why this exists

TD-13 surfaced when the Todoist API key was discovered to live at `life-platform/ingestion-keys` instead of the expected `life-platform/todoist`. (As of PR 0 / 2026-05-03 the MCP write tools moved to a dedicated `life-platform/todoist` secret, but the ingestion Lambda still reads from the bundle.) This kind of inconsistency forces code archaeology to find credentials. This doc is the single source of truth.

Related: human AWS credentials are NOT in Secrets Manager and never will be — see
`docs/AWS_ACCESS.md`. The external accounts these secrets authenticate against are
inventoried in `docs/ACCOUNTS.md`.

---

## Verification command

```bash
# Active only
aws secretsmanager list-secrets --region us-west-2 \
  --query 'SecretList[?starts_with(Name, `life-platform`)].[Name,Description,LastChangedDate]' \
  --output table

# Include deletion-window
aws secretsmanager list-secrets --include-planned-deletion --region us-west-2 \
  --query 'SecretList[].{Name:Name,DeletedDate:DeletedDate}' --output table
```

Last reconciled: **2026-10-17**. 28 active us-west-2 + 2 us-east-1, 1 in deletion window (`garmin`), all under `life-platform/*`.

---

## Source → Secret map (data sources)

| Source | Secret name (AWS Secrets Manager) | Auth pattern | Re-auth cadence | Re-auth procedure | Verified |
|---|---|---|---|---|---|
| Garmin | `life-platform/garmin` | OAuth1 + OAuth2 | RETIRED 2026-10-11 (#4640) — no consumer; delete is owner-attended | n/a | n/a |
| Withings | `life-platform/withings` | OAuth2 | similar to Garmin (manual refresh on rate-limit) | `setup/fix_withings_oauth.py` | ✅ 2026-07-10 |
| Strava | `life-platform/strava` | OAuth2 | similar pattern | no script exists — by-hand OAuth re-mint, `docs/SECRETS_ROTATION.md` → "Manual OAuth re-auth procedures" → Strava | ✅ 2026-07-10 (procedure pointer corrected 2026-12-13, #6652) |
| Whoop | `life-platform/whoop` | OAuth2 | similar pattern | `python3 setup/setup_whoop_auth.py` (localhost:3000 callback server, mirrors `fix_withings_oauth.py`; moved from `deploy/` by #935) | ✅ 2026-07-11 |
| Eight Sleep | `life-platform/eightsleep` + `life-platform/eightsleep-client` | username/password + client credential | static | rotate manually if exposed | ✅ 2026-07-10 (two secrets — user creds + app client ID) |
| Habitify | `life-platform/habitify` | API key | static | rotate manually if exposed | ✅ 2026-07-10 (dedicated secret, ADR-014) |
| Hevy (read) | `life-platform/hevy` | API key | static | regenerate in Hevy app settings | ✅ 2026-07-10 — consumed by `lambdas/training/hevy_common.py` |
| Hevy (write — MCP routines) | `life-platform/hevy-write` | API key | static | regenerate in Hevy app settings | ✅ 2026-07-10 — `lambdas/training/hevy_write_client.py` + `mcp/tools_hevy_routine.py` |
| Todoist (ingestion) | `life-platform/ingestion-keys` (todoist field) | API key | static | rotate both Todoist secrets together — `docs/SECRETS_ROTATION.md` → `todoist` | ✅ 2026-07-10 — bundled with Notion / Dropbox keys (the bundle's HAE field is vestigial and unread, #6615) |
| Todoist (MCP write tools) | `life-platform/todoist` | API key | static | rotate both Todoist secrets together — `docs/SECRETS_ROTATION.md` → `todoist` | ✅ 2026-07-10 |
| Notion | `life-platform/ingestion-keys` (notion fields) — dedicated `life-platform/notion` also LIVE but idle (see Cleanup) | Integration token | static | rotate via Notion settings | ⚠️ Bundle path is authoritative for ingestion |
| Dropbox (MacroFactor poll) | `life-platform/ingestion-keys` (dropbox fields) — dedicated `life-platform/dropbox` **deleted** (window closed 2026-05) | OAuth2 | refresh on expiry | re-auth Dropbox if expired | ✅ 2026-07-10 bundle-only |
| Apple Health (HAE) webhook key | `life-platform/hae-webhook` (`health_auto_export_api_key`), #5513 (c) — owner-provisioned; the webhook's only secret (the bundle fallback and bundle grant were removed by the follow-up) | bearer | static | regenerate if exposed — write the new value to `life-platform/hae-webhook` only, then into the app | ✅ split (#5513 c) |
| Function Health | n/a | n/a | n/a | manual PDF acquisition + ingest script | ✅ no secret needed (PDF-driven, no API) |
| MacroFactor | n/a (uses Dropbox) | n/a | n/a | re-auth Dropbox if expired | ✅ no MacroFactor-side secret; flows via Dropbox |
| Weather | **none** — Open-Meteo is a free, keyless API (`lambdas/ingestion/weather_lambda.py`) | n/a | n/a | n/a | ✅ 2026-07-10 — the old "env var API key" claim was stale; no key exists in the Lambda |

## Platform / serving secrets (not data sources)

| Purpose | Secret name | Auth pattern | Verified |
|---|---|---|---|
| Anthropic — legacy main pool | `life-platform/ai-keys` | API key. **Retired (#6351): no reader, no grant** — inference is Bedrock/IAM (ADR-062). Retired: vendor key disabled 2026-12-13; secret in its deletion window, permanently removed 2027-01-01 | ✅ 2026-11-29 |
| Anthropic — site-api isolated | `life-platform/site-api-ai-key` | API key, isolated per R17-04. **Retired (#6351): no reader, no grant**; same: vendor key disabled 2026-12-13, secret in its deletion window, permanently removed 2027-01-01 | ✅ 2026-11-29 |
| MCP bearer token | `life-platform/mcp-api-key` | HMAC-derived bearer; 90-day auto-rotation via `life-platform-key-rotator` Lambda | ✅ 2026-07-10 |
| GitHub workflow dispatch | `life-platform/github-dispatch-token` | Repo-scoped GitHub PAT — lets `remediation_dispatcher_lambda` trigger GitHub Actions runs (ADR-064 self-healing loop) | ✅ 2026-07-10 |
| Subscriber link signing | `life-platform/subscriber-token-secret` | HMAC signing secret for subscriber tokens (`lambdas/web/site_api_social.py`, `site_api_ai_lambda.py`) | ✅ 2026-07-10 |
| Ritual check-in link signing | `life-platform/ritual-token-secret` | HMAC signing secret for evening-nudge ritual tokens (`lambdas/web/site_api_social.py`, `lambdas/emails/evening_nudge_lambda.py`) | ✅ 2026-07-10 |
| CloudFront → site-api origin verification | `life-platform/site-api-origin-secret` | Shared header secret so the site-api Function URL only serves CloudFront (`cdk/stacks/constants.py`; referenced by NAME — partial-ARN resolution breaks on `…-secret` suffixes) | ✅ 2026-07-10 |
| Google Cloud TTS (podcasts) | `life-platform/google-tts` | API key — Chirp/Gemini TTS (`lambdas/ai/google_tts.py`, `lambdas/ai/gemini_tts.py`, ADR-087) | ✅ 2026-07-10 |
| Pexels (editorial images) | `life-platform/pexels` | API key (`lambdas/content/editorial_image.py`) | ✅ 2026-07-10 |
| Reader IP-hash salt (#3620) | `life-platform/ip-hash-salt` | Salt for the reader `ip_hash` on the social-engage doors, fail-closed when absent (`lambdas/common/client_ip.py`, `lambdas/web/site_api_social_engage.py`; grant in `cdk/stacks/role_policies_serve.py`) | ✅ 2026-10-17 |
| Progress-photo viewer signing (#3760) | `life-platform/progress-photos-signing` | HMAC key: mints the one-time owner link and verifies it + the session cookie (`lambdas/privacy/progress_access.py`; secret name injected by `cdk/stacks/serve_stack.py` / `web_stack.py`) | ✅ 2026-10-17 |
| Progress-photo viewer — **orphan** | `life-platform/progress-token-secret` | Created 2026-09-13 with owner pre-approval for #3760; **no consumer anywhere in the tree** (the viewer reads `progress-photos-signing`) and `LastAccessedDate` is empty. **Deletion scheduled 2026-12-14** (owner-approved on #6654; recovery window to 2027-01-13) | ⚠️ 2026-12-14 |
| Telegram coach chat (#2363) | `life-platform/telegram` | per-bot tokens + chat-id allow-list + `webhook_secret` (`coach/telegram_worker_lambda.py`, `web/telegram_webhook_lambda.py`; owner-provisioned via `setup/setup_telegram_bots.py`) | ✅ 2026-08-09 |

---

## Naming convention

**Pattern:** all source-specific secrets follow `life-platform/<source-slug>`. Notable exceptions:

1. **`life-platform/ingestion-keys`** — bundled secret containing the Todoist / Notion / Dropbox keys (plus a vestigial, unread `health_auto_export_api_key` copy — the HAE webhook reads only `life-platform/hae-webhook`, #6615). Created 2026-03-08 in the P0 security split that retired the original `life-platform/api-keys`. Migration to per-source secrets has been deferred indefinitely; it requires a Lambda code change AND a secret rename in lock-step. Habitify (ADR-014), Todoist-for-MCP, and Hevy got dedicated secrets, but the **ingestion** path still reads from the bundle for Todoist/Notion/Dropbox.

2. **`life-platform/eightsleep` + `life-platform/eightsleep-client`** — Eight Sleep needs a separate client credential alongside the user credentials. Two secrets is the cleanest representation.

3. **The `*-token-secret` trio** (`subscriber-`, `ritual-`, `site-api-origin-`) — HMAC signing/verification secrets minted by the platform itself, not external-service credentials. Rotating one invalidates all tokens it signed.

---

## Re-auth cadence quick reference

| Source | Pattern | Mitigation if platform silent |
|---|---|---|
| Garmin | RETIRED (#4640) — secret in its deletion window since 2026-10-12 | n/a — restore with `restore-secret` only inside the window, if the source is ever revived |
| Withings | OAuth2 — rate-limit accumulation on cron retries during silence | Disable EventBridge rule before silence |
| Strava | similar to Withings | Disable rule |
| Whoop | OAuth2 — refresh tokens long-lived; less risky | Disable rule if silence > 30 days |
| Eight Sleep | static creds | n/a |
| Habitify | API key, no expiry | n/a |
| Hevy (both secrets) | API key, no expiry | n/a |
| Todoist (both secrets) | API key, no expiry | n/a |
| Notion | Integration token, no expiry | n/a |
| Dropbox | OAuth2; refresh tokens | Re-auth Dropbox if MacroFactor pull stops |
| HAE webhook | static URL + bearer | regenerate if exposed |
| Anthropic (legacy keys) | API key, no expiry | rotate manually periodically |
| MCP Bearer | auto-rotates every 90d | automated; `life-platform-key-rotator` Lambda |
| Token-signing trio | platform-minted HMAC | rotate = mass token invalidation; plan it |
| GitHub dispatch PAT | GitHub PAT — expires per its GitHub setting | regenerate in GitHub → update secret |

---

## Rotation ownership register (added 2026-08-23 — #2890 / DIL-016)

Every secret gets a **rotation owner** and an **expiry / next-action** entry. "Static —
on exposure" means the credential has no expiry and rotation is event-driven; that is a
recorded posture, not an omission. ⚠️ marks a fact that exists only outside this repo
(e.g. a PAT's expiry set in the GitHub UI) — loud gaps, same convention as
`docs/ACCOUNTS.md`. Blast radius = the consumer set in the table below; the per-family
split/merge decisions are priced in #2890.

| Family | Secrets | Rotation owner | Expiry / next action |
|---|---|---|---|
| OAuth data sources | `whoop` · `withings` · `strava` · `garmin` | Lambda auto-refresh; **Matthew** on refresh-token death (re-auth procedures above) | No fixed expiry; garmin retired (#4640), in its deletion window — no re-auth |
| Static source keys (dedicated) | `habitify` · `hevy` · `hevy-write` · `todoist` · `eightsleep` + `eightsleep-client` | **Matthew** | Static — on exposure |
| Bundled ingestion keys | `ingestion-keys` (todoist / notion / dropbox fields; the HAE field is a vestigial, unread copy) | **Matthew** (per-field, at the provider) | Static — on exposure; dropbox OAuth refresh in-Lambda. Widest blast radius: one secret → 3 providers × 5 consumer Lambdas (#2890 prices the split) |
| Anthropic direct-API (retired #6351) | `ai-keys` · `site-api-ai-key` | **Matthew** | Never rotated again — retired: vendor key disabled 2026-12-13 (#6351); secret in its deletion window, permanently removed 2027-01-01 (both); nothing reads them (inference is Bedrock/IAM, ADR-062) |
| Platform-minted HMAC | `subscriber-token-secret` · `ritual-token-secret` · `site-api-origin-secret` | **Matthew** (rotation = mass token invalidation — plan it) | Static — on exposure |
| Auto-rotating | `mcp-api-key` | **Automated** (`life-platform-key-rotator`, 90d) | Last rotated 2026-10-09; next ~2027-01-08 (live `describe`, 90-day schedule) |
| GitHub PATs | `github-dispatch-token` · `github-billing` | **Matthew** (regenerate in GitHub → update secret) | ⚠️ Expiry set in GitHub UI, unrecorded here — record on next regeneration |
| Content/publish keys | `google-tts` · `pexels` · `youtube` · `bluesky` (app password) · `telegram` (bot tokens) | **Matthew** (at each provider) | Static — on exposure; bluesky is a scoped app password, never the account password |
| Operator config (not credentials) | `digest` (recipient list) | **Matthew** | n/a — configuration kept out of git, no rotation concept |
| Retire-candidate | `notion` (dedicated) | **Matthew** | **Deletion batched to the owner 2026-08-23 (#2890)** — see Cleanup below; pre-check required (live LastAccessedDate 2026-07-25 says something still reads it) |

## us-east-1 secrets (region is structural, not drift — verified live 2026-10-17: `cf-auth` + `site-api-origin-secret` present, `buddy-auth` gone)

| Secret (us-east-1) | Why it exists there | Consumer |
|---|---|---|
| `life-platform/cf-auth` | Lambda@Edge functions MUST be deployed in us-east-1; this is the edge HTML-gate password (`cdk/stacks/constants.py` CF_AUTH_*) | `life-platform-cf-auth` Lambda@Edge (`lambdas/cf-auth/index.mjs`) |
| `life-platform/buddy-auth` | **Scheduled-deleted 2026-08-31 (#3377), gone 2026-09-30.** The prior row claimed cf-auth read it — false: `lambdas/cf-auth/index.mjs` hardcodes `life-platform/cf-auth`, and the buddy distribution has zero Lambda@Edge associations. Recreate (a page password) only if buddy auth is ever re-armed | none (was: nothing) |
| `life-platform/site-api-origin-secret` | Cross-region twin of the us-west-2 secret: CloudFormation secret dynamic references are region-local, so the us-east-1 stacks need a local copy | CDK-injected origin-header verification |

The #2890 "replicas unjustified" finding resolves to: **one** true twin
(`site-api-origin-secret`, justified above) and two edge-native secrets that were
missing from this map entirely (now rows here). Rotating the origin secret means
rotating BOTH regions in one operation.

---

## Where each secret is consumed

Use this section to answer "if I rotate secret X, which Lambdas need a redeploy or cache flush?"

Cache TTL note: COST-OPT-1 uses `secret_cache.py` (15-min in-memory TTL — a bundled shared module in every Lambda). On rotation, expect up to 15 min of stale reads from warm Lambda containers; cold-start clears it.

| Secret | Consumer Lambda(s) | Notes |
|---|---|---|
| `life-platform/whoop` | `whoop-data-ingestion`, `life-platform-freshness-checker`, `pipeline-health-check` | OAuth tokens — Whoop Lambda refreshes on expiry |
| `life-platform/withings` | `withings-data-ingestion`, `life-platform-freshness-checker`, `pipeline-health-check` | OAuth tokens |
| `life-platform/strava` | `strava-data-ingestion`, `life-platform-freshness-checker`, `pipeline-health-check` | OAuth tokens |
| `life-platform/garmin` | none — direct-API function retired (#4640); no checker names it since the #4640 follow-up; owner-attended delete pending | garth OAuth tokens (dormant) |
| `life-platform/eightsleep` + `life-platform/eightsleep-client` | `eightsleep-data-ingestion`, `life-platform-freshness-checker`, `pipeline-health-check` | creds + client ID |
| `life-platform/habitify` | `habitify-data-ingestion`, `pipeline-health-check`, `life-platform-mcp-warmer` (titration leg, `health/band_description`; the MCP server role no longer holds it, #6647) | API key |
| `life-platform/hevy` | `hevy-backfill` (via `hevy_common.py`), `pipeline-health-check` | read API key |
| `life-platform/hevy-write` | `life-platform-mcp` (`tools_hevy_routine.py` via `hevy_write_client.py`) | routine/rest-seconds writes |
| `life-platform/notion` | referenced by `life-platform-freshness-checker` + `pipeline-health-check` only; **last accessed 2026-03-09** | ingestion reads the bundle — retire-candidate (below) |
| `life-platform/todoist` | `life-platform-mcp` (via `mcp/tools_todoist.py`), `life-platform-freshness-checker`, `pipeline-health-check` | MCP write tools |
| `life-platform/ingestion-keys` | `todoist-data-ingestion`, `notion-journal-ingestion`, `dropbox-poll`, `life-platform-freshness-checker`, `pipeline-health-check` | bundled — multiple keys per source |
| `life-platform/hae-webhook` | `health-auto-export-webhook` (`ingestion/health_auto_export_auth.py`; grant `role_policies_ingestion.ingestion_hae`), `pipeline-health-check` | the webhook's own bearer token (#5513 c); owner-provisioned |
| `life-platform/ai-keys` | none since #6351 (was fetched, and discarded, by `ai-expert-analyzer`, `field-notes-generate` and `daily-insight-compute`) | retired; `tests/test_no_legacy_anthropic_key_path_6351.py` keeps it unread and ungranted |
| `life-platform/site-api-ai-key` | none since #6351 (was fetched, and discarded, by `life-platform-site-api-ai`) | retired; same guard |
| `life-platform/mcp-api-key` | `life-platform-mcp` (config; not the warmer, #5513 g), `life-platform-canary`, `life-platform-qa-smoke`, `life-platform-key-rotator` | HMAC bearer; auto-rotates 90d |
| `life-platform/ip-hash-salt` | `life-platform-site-api` social-engage doors (`site_api_social_engage.py`, `common/client_ip.py`; grant `role_policies_serve.py`) | salt, fail-closed when absent (#3620) |
| `life-platform/progress-photos-signing` | `telegram-coach-worker` (mints link), `progress-viewer` (verifies) — `lambdas/privacy/progress_access.py`; grants `role_policies_serve.py` | owner-only photo viewer (#3760) |
| `life-platform/progress-token-secret` | **none** — orphan, no reader in the tree, never accessed | deletion scheduled 2026-12-14 (window to 2027-01-13) |
| `life-platform/github-dispatch-token` | `life-platform-remediation-dispatcher` (`lambdas/operational/remediation_dispatcher_lambda.py`) | repo-scoped PAT |
| `life-platform/subscriber-token-secret` | `life-platform-site-api` (`site_api_social.py`), `life-platform-site-api-ai` | HMAC signing |
| `life-platform/ritual-token-secret` | `life-platform-site-api` (`site_api_social.py`), `evening-nudge` | HMAC signing |
| `life-platform/site-api-origin-secret` | CDK-injected (CloudFront custom origin header ↔ site-api verification; `cdk/stacks/constants.py`) + runtime read by `life-platform-ai-quality-canary` (#1589 — probes present the header) | reference by NAME, not partial ARN |
| `life-platform/google-tts` | podcast pipeline (`google_tts.py`, `gemini_tts.py`) | ADR-087 |
| `life-platform/pexels` | editorial image fetcher (`editorial_image.py`) | free-tier API key |
| `life-platform/telegram` | Telegram coach chat webhook + worker (#2364) | bot tokens (BotFather), chat ids, webhook secret |
| `life-platform/youtube` | `youtube-social-ingestion` (`lambdas/ingestion/youtube_lambda.py`) | owner-provisioned channel id; RSS pull needs no paid token. Deletion scheduled 2026-12-14 (window to 2027-01-13); source paused since 2026-10-17, the Lambda tolerates the missing secret, IAM grant retained |
| `life-platform/bluesky` | syndication (staged — `docs/RUNBOOK_SYNDICATION.md`) | handle + **scoped app password**, never the account password. Deletion scheduled 2026-12-14 (window to 2027-01-13); syndication was never activated, IAM grant retained |
| `life-platform/digest` | `milestone-digest` (`DIGEST_SECRET` env) | operator-configured recipient list, deliberately outside git |
| `life-platform/github-billing` | `deploy/sentinel_quota.py` (local/CI tooling, not a Lambda) | user-scoped PAT for the Actions-minutes quota probe |

---

## Cleanup state (2026-07-10 reconciliation)

0. 🗑️ **`life-platform/garmin`** — in its deletion window (DeletedDate 2026-10-12, #4640); restore within the window with the command below if ever needed.
1. ✅ **`life-platform/anthropic-api-key`** — deleted (window closed 2026-05). Gone from live inventory.
2. ✅ **`life-platform/dropbox`** — deleted (window closed 2026-05). Bundle path authoritative.
3. ⚠️ **`life-platform/notion`** — was scheduled for deletion 2026-05-24 but is LIVE (LastChangedDate = 2026-05-24, i.e. restored the day deletion was due). Ingestion reads the bundle. **Deletion is batched to the owner (2026-08-23, #2890 / DIL-016)** with a required pre-check: live `LastAccessedDate` is **2026-07-25** (not 2026-03-09 as previously recorded), so something DOES still call `GetSecretValue` on it — identify that reader (start with `life-platform-freshness-checker` / `pipeline-health-check`, whose references were assumed name-only) before scheduling deletion, or adopt it as the authoritative Notion path. Either way, resolve the split.
4. The 2026-05-19 audit's other actions (test-list drift, ARCHITECTURE count, role_policies comment) were closed in V2 — see git history.

If a deletion-window secret is ever needed back, restore within the window:
```bash
aws secretsmanager restore-secret --secret-id <name>
```

---

## Maintenance

This doc must be updated whenever:
- A new source is added to the platform → add row + run reconciliation command above
- A secret is rotated → no entry change needed (secret name persists; auth value rotates within)
- A secret is renamed → update the row + add a redirect note for searchability
- Re-auth procedure changes → update the procedure cell

If this doc drifts from reality, it becomes worse than nothing. Treat divergences from the AWS reality as the doc being broken, not AWS.

---

**Verified:** 2026-10-17 — secret NAMES, deletion-window state, rotation dates and every named consumer file reconciled against live `list-secrets` (both regions) and the tree. The per-row `✅ 2026-07-10` auth-pattern / re-auth-procedure cells were not re-exercised (that needs a provider-side login) and keep their original dates.
