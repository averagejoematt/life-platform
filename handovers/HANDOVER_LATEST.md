# Handover — 2026-12-13: backlog pay-down 66 → 3, IAM least-privilege finished, mobile MCP stays connected

## Driving instruction
On 2026-12-11 the owner set the goal "drive the open backlog from 66 toward 0". The approval scope was the same as the overnight run: merge on green; deploys, including the deploy-iam gate; closes with evidence; read-only proof checks; safe triggers. The at-rest model (ADR-175) still holds: no new programmes, epics or automation, and only material risks and decisions go to the owner.

The owner walked every contested item in plain-words sittings. The rulings are in memory: `feedback_backlog_rulings_2026_12_11.md`, which now includes the 12-13 additions. This handover is from one session, `drive-backlog-to-zero`. The two peer sessions were idle for 6 days and nothing of theirs is carried.

## READ FIRST — the next 72 hours (Pacific)
- **Mon 12-14 07:00 PT, the expert analyzer's Monday run.**
  - The experiment arc should publish unheld. #6520 is closed; a held arc reopens it.
  - The Coherence Sentinel's `facts_agreement` WARN (stale expert records from 11-23 and 12-07) should clear.
- **Mon 12-14, the public-brief cycle.**
  - The run stamp must brief `nutrition_coach`; the MacroFactor export was ingested 12-13.
  - Then `qa-smoke-warnings` should return to OK by about 12-16/17. **Close #6635 only when it does.** It was reopened because the citation gate requires an open owner for an alarm lit more than 14 days.
- **Mon 12-14 09:30 PT, the structured-prediction round 2** (#6395 go-live gate, condition 1: 4 Mondays filed).
- **Nightly 19:00 PT pre-draft.**
  - 12-14 (fitness-battery day) was redrafted on the fixed engine: committable unchanged, note lint clean. #6459 is closed; a `predraft-not-committable` ALARM reopens it.
  - Each night's warmer run is also the live check that the #6647 secret swap holds: 0 `AccessDenied`.
- **After the next performed workout's Hevy ingest:** `HEVY_AUTO_ARCHIVE` should archive on the FIRST pass and log `readback` `tolerated`/`unchecked` field names. This is the live proof for #6649's fix. Any `HEVY_WRITE_UNVERIFIED` reopens #6474.
- **OWNER — Todoist ingestion has been down since the 12-13 07:00 PT run.**
  - Todoist returns 401 for the stored token; the newest stored row is `DATE#2026-12-11`.
  - Alarms `ingest-auth-unhealthy-todoist` and `ingest-auth-unhealthy-24h` are lit.
  - Neither secret changed, so the token was invalidated at Todoist (inference).
  - **The token lives in TWO secrets:**
    - `life-platform/ingestion-keys`, field `todoist_api_token`, read by the ingestion Lambda;
    - `life-platform/todoist`, read by the MCP write tools, Monday Compass and the freshness checker.
  - The owner regenerates the token (Todoist → Settings → Integrations → Developer) and updates BOTH secrets, keeping each JSON field name. The driver never handles the value.
  - The gap-aware backfill then refills from 12-12.

## Shipped — merged, deployed, verified (12-11 → 12-13)
55 PRs merged (#6581 → #6649); 69 issues closed with evidence. The ones that matter next:
- **IAM least privilege, #5513 closed.** Live read-back and simulate-principal-policy after each change.
  - #6601: Panel reads only the live `posts.json`.
  - #6615: HAE webhook reads only its own secret.
  - #6647: the MCP warmer lost `mcp-api-key`, the MCP server lost `habitify`, and all four grants use exact `name-??????` ARNs. Owner ack after an independent red-team.
  - Account password policy set (14+ chars, mixed classes, reuse 5, no expiry).
  - (a) and (d) were already live since #5910 (11-15). The 12-13 ruling was made against stale text.
- **Mobile MCP stays connected, #6639 closed.** PR #6640 adds rotating OAuth refresh tokens. Live proof 21:03Z: the session was forced to expire and the phone refreshed without a code (old refresh token retired, new one issued in the same family).
- **Legacy Anthropic keys, #6351 closed.**
  - The org's only console key `mw-key` was disabled 12-13 12:58 PT; delete it 2027-01-13 (owner Todoist).
  - The two AWS secret copies are deleted permanently on 2027-01-01.
  - Nothing reads them; every path is Bedrock on IAM.
- **Training engine.**
  - Test-day protected slots kept (#6637); all five tests plus conditioning (#6638); longer test-day notes (#6641).
  - The chat-path 'If taken' check (#6642, #6019 closed).
  - Stale-lift substitute (#6613).
  - Set-raise on the recorded answer (#6611); one phase accessor (#6612).
  - Tape measurement via chat (#6610).
- **Hevy hygiene, #6474.**
  - Auto-archive of performed platform routines (#6620).
  - Form-check routing (#6622).
  - Title-only archive that keeps in-app edits (#6646), and a readback that no longer false-fails (#6649).
  - Five routines from 12-06 to 12-11 archived live 12-13.
- **Coherence and alarms.**
  - #6644: the arc gets a computed elapsed span; `coherence-overall` emitted 0 for the first time since 11-28.
  - #6636: S3 size alarm re-derived to 85 GiB.
  - Carriers #5526 and #6596 folded into #6595 (#6645).
- **Option D (weekly page).**
  - Stage 0 (#6634) and stage 1 (#6648) built dark; byte-identical while off.
  - #6408 folded into #6395: one go-live tracker, flip 2027-01-04.
  - Predictions method v2 approved (#6614, #6617).
- **Harness:** `deploy_fleet.sh` added to the ask list (#6643, #5515 closed).

## Owner decisions this session (verbatim where they bind)
- Proof acceleration approved: shortened windows, synthetic on-demand pre-drafts, forced OAuth refresh, provisional retro. Nothing that crosses consent (no Hevy commit, no publish).
- "Fold into one" for the carriers; count #6595 as a standing carrier, not work.
- Owner-process items go to Todoist, not issues: #4968 (Ultra 4/HAE setup), #5771 (gym audit) and the tape measure.
- #6474: "Go, rename them now". #6352: "Yes, I get them". #5515: "I approve you to do it".
- In-session IAM acks on #6601, #6615 and #6647. The driver applied `owner-required-ack` as his recorded decision; the label stays his alone to give.
- #6408 and #6395: "Fold into one, flip 4 Jan". Never fake prediction rounds.
- #6474 and #6635: "Close both today". #6635 was then reopened by the citation guard (see READ FIRST).

## Gotchas learned
- **An alarm citation's owner issue:** closing the issue a lit alarm cites reds `check_alarm_citations.py`. For alarms lit more than 14 days it needs an OPEN `#N`; prose doesn't release it. Grep `docs/alarm_citations.json` before closing (memory `reference_closing_an_alarm_owner_issue_breaks_citations.md`).
- **Hevy readback:** Hevy rewrites read-only routine fields (index, rpe and others) on a PUT. Compare only what the PUT carried.
- **`gh issue edit --remove-label`** matches case-insensitively, so removing `prio:p3` removed `prio:P3`.
- **CDK with no TTY:** `cdk_deploy.sh` needs `-- --require-approval never` for security changes. Main CI strands at Plan after an OWNER-REQUIRED merge, so deploy the stack locally and re-dispatch.
- **Secrets pending deletion** cannot be read (GetSecretValue refuses), so a vendor key can't be matched by hint. Match by created date.

## Residual / next picks
- #6395 — the single option-D go-live, 2027-01-04. Before the flip, the owner answers the five flip questions in PR #6648's body. Section 9's four conditions must hold. Then `PUBLIC_LIVE`, `RETIRED_ON`, the closer script (dry run, then `--apply`), and `deploy_fleet.sh` + `deploy_site_api.sh`.
- #6635 — close when `qa-smoke-warnings` is OK (about 12-16/17). Reopen trigger: the 12-14 brief holds nutrition.
- #6595 — the standing carrier: a11y review 2027-02-05, gate census 2027-03-05. Not work.
- not-work — OWNER: regenerate the Todoist API token and store it in BOTH secrets (READ FIRST). Ingestion has been down since the 12-13 07:00 PT run; incident row 2026-12-13.
- not-work — OWNER DECISION, not filed (at rest): the v9 homepage's 'latest weigh-in' line runs a day behind the API whenever the weigh-in lands after the 15:30Z static rebuild. Reader-truth fails it (fingerprint 539c6d; seen 12-02 and 12-13), and it self-clears the next day. It is cited in `docs/alarm_citations.json` (qa-smoke-failures). A ready-to-file draft is in PR #6650's lane report. File it only if the owner wants it fixed: a rebuild on ingest, 'as of' wording, or a client refresh.
- not-work — OWNER: delete `mw-key` on 2027-01-13 if nothing broke (Todoist task 6j9Fq8GqH6g3C7Pr).
- not-work — the 2027-01-01 permanent deletion of the two legacy secrets: confirm it happened, then nothing more.
- not-work — billing read #3 on 12-29 (cost programme calendar) re-runs `emf_series_census.py --strict`. If it's still over budget, reopen #5888.
- not-work — after 2027-01-04, a Strava alarm or a `STRAVA-NEW-BASE-FALLBACK` line reopens #6578.
- not-work — chronicle weeks 12–14 are held awaiting the owner's approval from the preview emails.
- not-work — the `Now` queue is below 3 by design: the at-rest model leaves no actionable stories. That's an owner hand-off, not a floor change (`NO REMEDY IN THE CORPUS`).

**Build beat:** none — an at-rest pay-down: closures, IAM tightening and engine fixes, with no reader-facing change worth a beat.
**Docs:** PR #6651, the doc-truth sweep for the day's changes across 10 docs (ARCHITECTURE, INFRASTRUCTURE, SECRETS_MAP, SECRETS_ROTATION, RUNBOOK, ACCOUNTS, DATA_GOVERNANCE, DISASTER_RECOVERY, SECURITY, SCHEMA). PR #6650 (`docs/alarm_citations.json`, 3 entries re-derived). This commit: `docs/OPERATING_DISCIPLINE.md` §3a.12, `docs/OPERATING_KNOWLEDGE_LEDGER.md` (+7 rows), `docs/INCIDENT_LOG.md` (+2 rows). Left for a later pass: SECRETS_MAP's ingestion-keys reader list names two DescribeSecret-only roles and omits qa-smoke, and SECURITY.md's janitor-PAT line still says 'owner revokes'.
**Decisions:** none needed — every ruling applied existing ADRs (ADR-099 closures, ADR-175 at rest, ADR-062 Bedrock); the rulings are recorded on their issues and in memory.
**Main:** green (45d7d6a8; the docs-only merges 81d4e2a3 and #6651 have runs in flight)
**Incidents:** 2 rows added: Todoist ingestion 401 data gap (open, owner token), and main stranded at Plan ~29 min after the #6601/#6615 OWNER-REQUIRED merges (recovered by local cdk_deploy + re-dispatch).
**Stash/hooks:** clean · worktree-reap removed 119 lanes. 4 dirty lanes, all from the 12-06 wrap, were left untouched because each holds owner-held prepared work: `issue-6349-retire-remediation-agent` (D6; patches also in the private cost workspace), `issue-6407-evidence-generator` (parked patches in `~/dev/ajm-backlog-review/parked-worktrees-2026-12-06/`), `issue-6519-recap-card-list-grant`, and `alarm-citation-macrofactor`. The main checkout's `tests/a11y_shrink_ledger.json` was already modified at session start (not this session's) and is left unstaged.
**Closures:** 69 closed 12-11 → 12-13, each with a Shipped/Outcome or Live-proof comment · DoD: scanned 28 (12-13), hits 0 after homing 4 residuals (#4968/#5771 owner Todoist, #5515 box 5 dropped by ruling, #6520 Monday run)
**Backlog:** Now 1 actionable; `NO REMEDY IN THE CORPUS` — at-rest by owner design, handed off, floor not lowered. Later: none open.
**Alarms:** all lit alarms cited (`check_alarm_citations.py` green on PR #6650's tree): `qa-smoke-warnings` → open #6635 (window to 12-17); `qa-smoke-failures` → the homepage weigh-in lag (self-clearing); `ingest-reconciliation-whoop` → a timing race that clears at the 12-14 reconcile; the Todoist auth pair → the incident row (owner token).
**CI warnings:** 8 — coverage high-water stale (91.11% vs 89.37%; bank it in the next test PR, no action now) · 6× Playwright SKIPPED in CI (deliberate, #3640) · `test_fix12_5861` floor-run test 102.6 s vs the 90 s per-test bar (one slow integration test, noted; no action at rest)
**Ledger:** none — no standing machinery shipped (the auto-archive rides the existing ingest trigger, and the refresh tokens ride the existing OAuth path)
