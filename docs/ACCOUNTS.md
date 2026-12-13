# External Accounts Inventory — what a successor needs to keep the platform alive

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-13 (#4888 — the two estate rows filled from the owner's words, pointer-level; the UNDOCUMENTED pin in tests/test_reentry_hardening_check.py went 2 → 0. Prior verify 2026-08-23: #3043 DIL-012 — day-1 recovery ordering redacted to the estate kit, dated publication note added; the two ⚠️ estate rows below remain open, owner action)
> **Sources of truth:** `lambdas/ingestion/source_registry.py` (data sources) · `docs/SECRETS_MAP.md` (credential locations) · `aws route53 list-hosted-zones` + `whois averagejoematt.com` (domain facts) · `aws ses list-identities` (email identities)

Every external account/service the platform depends on, what it's for, where its
credential lives, and how to recover access. **No secret values and no account
emails appear here** — the repo is public (since 2026-07-20), and this discipline
stands regardless of visibility (secrets never belong in git). Dated publication
note (2026-08-23, #3043 DIL-012): this inventory is published deliberately —
service names, credential *locations*, and recovery *paths* only, never values or
account identities; the successor day-1 ordering and estate specifics are the parts
that stay out of the tree.
"Password manager" means Matthew's
password manager; a successor needs estate access to it first.

Credential-location pointers reference `docs/SECRETS_MAP.md` (service creds in
AWS Secrets Manager, `life-platform/` prefix) or "human login — password manager".
Human AWS access procedure: `docs/AWS_ACCESS.md`.

---

## The inventory

| Account / service | What it's for | Credential location | How to recover access |
|---|---|---|---|
| **AWS account 205930651321** | Everything — the platform runs here (us-west-2) | Human access: `docs/AWS_ACCESS.md` (Identity Center SSO; break-glass `matthew-admin` keys). Root email: see password manager — root is MFA-locked, billing only (`docs/SECURITY.md`) | Root account recovery via the root email + MFA device; then re-provision Identity Center per `docs/AWS_ACCESS.md` §2a |
| **GitHub** (`github.com/averagejoematt/life-platform`) | Repo + Actions CI/CD + the OIDC trust that lets CI assume AWS roles (`docs/AWS_ACCESS.md` §4) | Human login — password manager. CI needs no stored AWS keys (OIDC). A repo-scoped PAT lives at `life-platform/github-dispatch-token` (Secrets Manager) for the remediation dispatcher | GitHub account recovery (password manager + 2FA recovery codes). If the OIDC provider/roles are lost, recreate per the CI workflows' `role-to-assume` ARNs |
| **NameCheap** — registrar for `averagejoematt.com` | Domain registration. **Verified 2026-07-10 via `whois`: registrar is NameCheap, Inc. — NOT Route53.** Registration expires **2028-08-20** (whois 2026-12-10, renewed) | Human login — password manager | NameCheap account recovery. DNS itself is served by Route53 (hosted zone `Z063312432BPXQH9PVXAI` in the AWS account) — registrar only holds the NS delegation, so registrar recovery is only needed for renewal/transfer |
| **Whoop** (developer app) | Recovery/sleep/HRV ingestion (`whoop-data-ingestion`) | `life-platform/whoop` (OAuth tokens) — `docs/SECRETS_MAP.md` | Whoop account login (password manager) → re-auth via `setup/setup_whoop_auth.py` (redirect `localhost:3000/callback`) |
| **Withings** (developer app) | Weight/body-comp ingestion | `life-platform/withings` (OAuth) | Withings developer login (password manager) → `setup/fix_withings_oauth.py` |
| **Garmin Connect** (consumer account) | Steps/activity/sleep ingestion via `garth` | `life-platform/garmin` (OAuth1+2 tokens) | Garmin consumer login (password manager) → `setup/setup_garmin_browser_auth.py` (Playwright MFA flow); max 4x-daily pulls (rate limits) |
| **Hevy** (app account, API keys) | Workout ingestion + routine writes (MCP) | `life-platform/hevy` (read) + `life-platform/hevy-write` (write) | Hevy app login (password manager) → regenerate API keys in Hevy settings |
| **Todoist** | Task ingestion + MCP write tools | `life-platform/ingestion-keys` (todoist field, ingestion) + `life-platform/todoist` (MCP writes) | Todoist login (password manager) → regenerate API token in Todoist settings |
| **Health Auto Export** (iOS app) | Apple Health webhook push (CGM, water, BP, State of Mind) | Webhook bearer key: `life-platform/hae-webhook` (`health_auto_export_api_key`, #5513) — the only secret the webhook reads; the old copy in `life-platform/ingestion-keys` is no longer read and is removed by the owner after the #5513 (c) follow-up deploys | It's a paid iOS app on Matthew's phone (App Store account) — reconfigure the webhook URL + key in-app; regenerate key if exposed |
| **Strava** (developer app) | Activity ingestion | `life-platform/strava` (OAuth) | Strava login (password manager) → re-auth via the manual refresh script (`docs/SECRETS_MAP.md`) |
| **Eight Sleep** | Sleep/bed-temperature ingestion | `life-platform/eightsleep` (user creds) + `life-platform/eightsleep-client` (client credential) | Eight Sleep consumer login (password manager); rotate stored creds if exposed |
| **Habitify** | Habit ingestion | `life-platform/habitify` (API key, ADR-014) | Habitify login (password manager) → regenerate API key |
| **Notion** | Journal ingestion (integration token) | `life-platform/ingestion-keys` (notion fields) — a dedicated `life-platform/notion` also exists (see `docs/SECRETS_MAP.md` for its status) | Notion login (password manager) → Settings → Integrations → regenerate token |
| **Dropbox** (OAuth app) | MacroFactor nutrition export poll (`dropbox-poll`) | `life-platform/ingestion-keys` (dropbox fields) — the dedicated secret was deleted 2026-05 | Dropbox login (password manager) → re-auth the app if refresh token expires |
| **MacroFactor** (iOS app) | Nutrition logging — no API; data flows out via its Dropbox export | No credential platform-side (rides on Dropbox above) | App Store account on Matthew's phone; re-point its export at the Dropbox folder |
| **Anthropic** | **Runtime inference is AWS Bedrock via IAM (ADR-062) — no Anthropic account is needed to keep AI features alive.** Two legacy direct-API keys are retired (#6351 — no reader, no grant; vendor key disabled 2026-12-13, secrets in their deletion window, permanently removed 2027-01-01): `life-platform/ai-keys` + `life-platform/site-api-ai-key` | Secrets Manager (both) — `docs/SECRETS_MAP.md` | Anthropic Console login (password manager) — no longer needed for the legacy keys (already disabled) |
| **Google Cloud** | Text-to-speech for podcasts (Chirp + Gemini TTS, `lambdas/ai/google_tts.py` / `gemini_tts.py`) | `life-platform/google-tts` (API key) | GCP Console login (password manager) → regenerate the TTS API key in the project |
| **Email — AWS SES** | Daily brief + digests. Domain identities verified in SES us-west-2 (checked 2026-07-10): `mattsusername.com`, `aws.mattsusername.com` — note: **not** averagejoematt.com | No separate account — SES is IAM inside the AWS account. DNS records (DKIM etc.) live in the mattsusername.com zone — see `docs/MANAGED_WHERE_LEDGER.md` | Recover AWS (row 1). If identities are lost, re-verify the domain in SES + re-add DKIM records |
| **Pexels** | Stock editorial images (`lambdas/content/editorial_image.py`) | `life-platform/pexels` (API key) | Pexels account login (password manager) → regenerate API key (free tier) |
| **Open-Meteo** (weather) | Seattle daily weather ingestion (`lambdas/ingestion/weather_lambda.py`) | **None — free API, no key, no account** (verified in source 2026-07-10) | Nothing to recover |

Sources with **no external account at all** (for completeness, from
`lambdas/ingestion/source_registry.py`): Function Health labs (manual PDF ingest), DEXA /
genome / measurements / supplements / food-delivery (manual entry paths).

---

## Notes for a successor

- **Order of operations on day 1:** owner-private — the successor's day-1 recovery
  ordering was removed from this public file 2026-08-23 (#3043 DIL-012 recon-surface
  pass; it read as an operational attack recipe). It lives with the estate material
  in the owner's password-manager estate kit. Non-urgent sources can wait until an
  ingestion source goes stale (`get_freshness_status` via MCP, or
  `docs/RUNBOOK_REENTRY.md` for re-auth procedures).
- **The nearest hard deadline is the domain**: averagejoematt.com registration
  expires **2028-08-20** at NameCheap (as of the 2026-12-10 whois) — confirm
  auto-renew + a working payment method there.
- `mattsusername.com` (the SES sending domain) — registrar **NameCheap** (whois-verified 2026-07-10), same registrar account as averagejoematt.com. Check ITS expiry too when renewing.
- Rotation procedures live in `docs/SECRETS_ROTATION.md`; source re-auth walkthroughs
  in `docs/RUNBOOK_REENTRY.md`.

---

## Maintenance

Update this file whenever a new external service is added (new ingestion source,
new API dependency) or an account is retired. Re-verify the whois/SES/Route53
facts with the source-of-truth commands in the header — never from memory.


## The keyring itself — estate / break-glass (added 2026-07-10)

Every recovery path above terminates in "Matthew's password manager." That makes the
manager the **single root node of the entire access graph** (CTO-grader finding). What a
successor needs, recorded pointer-level only:

| Item | Status |
|---|---|
| Which password manager + where its emergency/estate access lives | **1Password.** Estate access: the printed 1Password Emergency Kit — one copy at home, one with his brother (owner's words, 2026-10-17, #4888). Pointer-level only; no vault names, codes or addresses in this repo. |
| MFA device + 2FA recovery-code locations (AWS root, GitHub, SSO) | **In the 1Password vault** — the 2FA recovery codes for AWS root, GitHub and SSO live beside their logins (owner's words, 2026-10-17, #4888); the MFA device itself is his phone, recoverable through the Emergency Kit above. Pointer-level only. |
| AWS root email | See password manager (deliberate — never in this repo). |

Both estate rows are filled (2026-10-17); the bus-factor leg that #1029 left open is closed, so long as the rest
of this wiki is. This section exists so the gap is loud, not silent.

**Live status check (#1029):** `python3 scripts/check_reentry_hardening.py` re-derives
this section's open/closed state (plus Identity Center, the break-glass key, FileVault,
the domain-renewal window, and repo visibility) read-only, on demand — so "still
UNDOCUMENTED" never has to be re-confirmed by eye or trusted from a stale handover.
