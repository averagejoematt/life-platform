# Handover — Joint wrap 2026-12-06: cost rationalisation gates 1–3 live, the backlog at rest, the Hevy safety work shipped (three sessions, one wrap)

## Driving instruction
Three sessions wrapped together at the owner's request ("orchestrate doing it together across 3 sessions"): **Cost Review** (the cost, product and architecture rationalisation, 28 Nov → 6 Dec) ran this single wrap; **Backlog Work** and **Hevy Troubleshooting** handed over notes and held merges. Their outgoing handover bodies are carried verbatim below. Standing frame for every lane: the platform runs **at rest** (owner, 30 Nov; ADR-175, `docs/OPERATING_DISCIPLINE.md` §3a.9): no new programmes, epics, automation or dashboards; bring the owner material risks and decisions, otherwise proceed.

## READ FIRST — what happens in the next 48 hours (Pacific time)
- **Mon 7 Dec 00:00 PT (08:00Z):** the DeleteUserData retention sweep is the first real run under #6423's narrowed role. Read it for 0 AccessDenied and post on #5513. Do not change IAM.
- **Mon 7 Dec 07:00 PT (15:00Z):** the expert analyzer's Monday run. If it writes a non-held experiment arc, `coherence-overall` should clear (#6520). The same Monday cycle should clear qa-smoke's `public_brief:cycle_liveness` warning.
- **Mon 7 Dec 09:30 PT:** the **first scored structured-prediction filing**. By 10:30 PT check: `ROUND#2026-12-07` filed with 19 question rows, a `CLAIM#` row and a `RUN#` stamp, from 1–2 model calls. The 11:30 PT QA smoke is the second read; Wednesday brings the evaluator's first resolved row. The never-early guard (#6433) refused every earlier day; the switch `/life-platform/structured-predictions` is `on`. Publication (`PUBLIC_LIVE`) is still off and is the owner's decision.
- **Mon 7 Dec 11:50 PT (19:50Z):** the drift sentinel's first single-home run (`drift-sentinel.yml` only, #6508). Post its result on #6349 as live proof.
- **Sun 6 Dec (today):** the integrated weekly assessment's first live run (#6419) and the daily exception note's 7th run, after which its retirement PR follows (steps in #6420).

## Cost Review — cost, product and architecture rationalisation (28 Nov → 6 Dec)
Private workspace (outside the repo): `~/dev/ajm-cost-assessment-2026-11-28/`. Owner ledger: `gate-3/OWNER_ACTIONS.md`. Realised savings: `gate-1/benefits_realisation.csv`. Decision record: ADR-175.

### Shipped — merged, deployed, verified
| Gate | What | PR / issue | Live verification |
|---|---|---|---|
| 1 | AI vision weekly + on demand, off the per-deploy path; qa-smoke prose judge nightly only | #6341, #6346 · #6340 CLOSED realized | Seven-day proof on #6340: vision cost only from the Sunday pass and one dispatch; $0 on 147 deploy runs; qa-smoke deploy day = no-deploy day |
| 1 | Billing read #2 (11-29..12-05) | `benefits_realisation.csv` | $5.53 billed-equivalent avoided vs $8.93 forecast at November pace; deploys at 62% of pre-change. Not extrapolated; read #3 on 29 Dec |
| 1 | Price table at the inference-profile rate (Opus routed $27.50/M out); token alarm bar 834,000 | #6412, #6409 (docs, open) | Monitoring deployed after the UTC month rollover |
| 2 | Export + restore drill (C4/C5) with the recovery KMS key | — | 54,770 items imported, 0 errors; 25/25 comparisons PASS; temp table deleted |
| 2 | Legacy Anthropic key secrets removed from code and grants; secrets scheduled for deletion (gone 2027-01-01) | #6363, #6362 · #6351 | Clean check 12-06: 1,644 GetSecretValue calls since scheduling, 0 on either secret |
| 2 | Drift sentinel in its own workflow; parallel week matched (11-30, 12-02, 12-04 identical status digests); duplicate step removed | #6361, #6508 · #6349 | Re-verified from the six run logs 12-06 |
| 3 | Daily exception note live; integrated weekly live (first run 12-06) | #6420, #6419 | Note: 6/7 clean trial runs (3 sent, 3 suppressed) |
| 3 | Structured predictions: round code live, never-early guard, first scored day 2026-12-07, schedule ENABLED | #6433, #6506 | Compute deploy verified ENABLED (the first deploy silently did not apply; the rerun did) |
| — | Main red fix after the #6435/#6418 race | #6444 | — |
| — | Owner-approved doc commits (per-commit override): DR, READINESS, RUNBOOK/SCHEMA, engine docs, COST_TRACKER (#6487, #6496), drift-sentinel docs (#6508) | — | Doc gates green |

### Owner decisions (this lane)
- 29 Nov overnight pre-approvals: merge the dark PRs in order with attended deploys; daily cut-over; weekly cut-over; schedule legacy secret deletion after a clean analyzer run; close #6396/#6397 (both closed not-realized, superseded by #6419/#6420).
- 30 Nov documentation approval: ten patches with amendments; one consolidated PR; "avoid creating an unrestricted permanent exception to the documentation controls"; "ensure the first scored filing occurs at the agreed Monday filing window on 7 December. Do not inadvertently create an early scored round simply by enabling the switch"; "Retain the legacy-key last-used verification before revocation"; routine implementation proceeds without escalation.
- 5 Dec: "you can turn them on" (the prediction switch, done 18:21 PT).

### Prepared, NOT executed — the owner's decision
- **D6, retire the remediation agent.** Prepared on the local lane branch `issue-6349-retire-remediation-agent` (commit `242cfed6b` on `af3f678d9`, NOT pushed, lane still locked; worktree `~/dev/worktrees/life-platform/issue-6349-retire-remediation-agent`). Copies of the patch, the 30-file docs patch and `EXECUTION_RUNBOOK.md` are in the private workspace at `review/patches/d6-remediation-retire/`. It removes the workflow, the agent's code, the dispatcher Lambda, its alarm (158 → 157) and their docs, amends ADR-064, and moves the PROPORTIONALITY row to Retired. Findings that change D6:
  - **Keep `github-actions-remediation-role`**: `drift-sentinel.yml`, `fresh-eyes.yml`, `hae-webhook-ingress-drift.yml` and `raw-kms-readability.yml` assume it. Renaming it is a separate follow-up.
  - **Keep `life-platform/github-dispatch-token`**: the qa-smoke closure probe reads it (traffic-digest only mentions it in a comment).
  - The merge needs the owner's `owner-required-ack` (IAM removals) and an attended `bash deploy/cdk_deploy.sh LifePlatformOperational LifePlatformMonitoring -- --require-approval never`. Re-read the diff then: it also shows unrelated drift (the CDK LogRetention runtime nodejs24.x → 22.x from an older local aws-cdk-lib, and four dashboard tags).
  - The preparing agent ran `cdk diff -e`, which published templates to the CDK bootstrap bucket and created a review change set; nothing was deployed.
  - Left for the owner's wording: public copy that still describes the agent (`/method/build`, the org-chart essay, the agent-review page). The monthly close's pages block stays stale for good (its only writer was the agent): retire that block or give it a writer.

### Gotchas learned
- A `cdk_deploy.sh` can exit 0 without applying: check the stack's last-updated time and the resource's live state.
- CloudWatch per-day reads: hourly data summed by Pacific day; boto3 times are local, never label them Z (this wrap's billing read briefly mis-attributed a cost before the error was caught).
- A wrap's Phase 1 battery is not read-only (`.claude/skills/wrap/SKILL.md` (a)4).

## Backlog Work — carried verbatim from its 2026-12-06 wrap note (`af3f678d9`)

### Backlog lane — closing state, 6 Dec (28 Nov → 6 Dec; at-rest model from 30 Nov)

#### Driving instruction
Round 1 (28–29 Nov): fix high-confidence correctness and privacy defects; no AWS topology, model, prompt, schedule or cost
change without the owner; coordinate with Cost Review. From 30 Nov the owner moved the platform to an **at-rest operating
model**: reconcile the disposition register, withdraw the A/A+ objective, preserve the product, no new programmes / epics /
automation / dashboards, target $50–70/month at rest ($80–100 in development), "bring me genuine material risks and
decisions; otherwise proceed". 5 Dec: the "AT-REST BACKLOG EXECUTION DECISIONS" set the remaining order (#6504, #6237,
Hevy safety in the Hevy lane, #4625 Apple Health + Whoop, #5513 rotations owner-attended, the DeleteUserData sweep check).

#### READ FIRST
- **The character history is migrated and public scores are back.** Private plan `4923e5a09412ef61` (86 sheets + 84
  receipts, verify 0/170) and public plan `2ccba41a92872013` (86 + 84) applied 2 Dec under the owner's own statement of
  both ids; suppression lifted by #6499 (`059087992`); live `/api/character` level 25, Mind unscored. #6329 closed. The
  27 Nov "history NOT migrated / mixed state" lines above are superseded.
- **#6504 (week-13 public page) is fixed; its tracker closes on the next cron-freshness run.** Quarantined 6 Dec 01:33Z
  (owner-authorized) to `backups/quarantine/public-copies/20261206T013349Z/`; archive rebuilt 07:02:43Z with 0 week-13
  members; the 15:32Z scheduled v9 root run 47667570486 on `af3f678d9` is fully green (copies guard, smoke, visual +
  AI-vision QA; no rollback). Owner ruling: a recurrence is quarantined when it happens — no new machinery.
- **Monday 7 Dec 08:00Z (00:00 PT) the DeleteUserData retention sweep is the first real run under #6423's narrowed role.**
  Check for 0 AccessDenied and post on #5513; do not change IAM.

#### Shipped — merged, deployed, verified
| Issue | PR · commit | What | Live verification |
|---|---|---|---|
| #6272 | #6335 `5ef332f84` | daily PII sweep skips the token-only `/api/brief_response` | sweep 46288094876 green; tracker auto-closed 29 Nov 18:32Z |
| #6171 | #6336 `ab2455bdf` | chronicle email: Board Speaks section and its denied S3 reads removed | fleet CodeSha `b+ibJGBV…` on every Lambda, content read in bundle |
| #6223 | #6337 `0e66688c7`, #6339 `bbf839e81`, #6344 `c7291af41`, #6453 `67ebc2069` | screenshots archive privately (90-day), no public artifacts; v9 hand-off via `www-previous/`; copies-guard rule H (every public family names its control) | 5 paths archived on real runs, anon S3 403 / CloudFront 404; 11 pre-#6277 artifacts preserved to `backups/forensic/restraint-tier0-20261129/` then deleted from GitHub |
| #6333 | #6338 `024ca75f4`, #6345 | no model-written line reaches public_stats.json / pulse.json | 29 Nov 18:00Z brief wrote both with no model line (read from S3) |
| #5543 | #6040 `c74f18fe8`, #6343 `661676964` | LeadingKeys on site-api / site-api-ai / progress-viewer reads; signup role to its partition + Deny | attended `cdk_deploy.sh` Serve+Web 03:45Z, Email ~12:10Z, 29 Nov |
| #6269 | #6355 `17b8f695d` | census probe 15 s timeout for /api/chapters and /api/edition only | 8 post-deploy qa-smoke runs, 0 UNREACHABLE |
| #6134 | #6358 `abd154abd` | wire gate exempts only byte-exact committed challenge sentences | warm-container serve verified |
| #5513(b) | #6360 (Cost Review deploy A) | food-delivery BatchWriteItem scoped to its partition | `cdk_deploy.sh LifePlatformIngestion` 29 Nov 22:45Z; sim 6/6 |
| #6173 | #6424 `8cd2641fb` | unsubscribe voids a pending confirm; List-Unsubscribe on confirmation | fleet deploy 29 Nov ~22:38Z |
| #5521 | #6426 `6e698d249` | /api/voice_fidelity disclosure reads roster/chance from the scoreboard | live: 7 coaches, 14.3 %, "upper bound" |
| #6195 | #6427 `065432d1f`, #6456 `9002d5947` | day pages date the maintenance figure; `PARTIAL_EXPORT_EXCLUDED` on | 84/85 day pages changed only tdee/tdee_as_of; deficit intake 1,191 → 1,393 kcal/day, verdict unchanged |
| #6224 | #6452 `8856dc847` | stored chapter corrections face the site text rules; coach prompt example no longer a target figure | live bundle read |
| chapter alarms | #6454 `5d2ac794d` | a held / sent-back / no-send chapter is intentional editorial inactivity (`ChroniclePaused=1`); chapter door no longer fails on age alone | heartbeat OK since 2 Dec 17:49Z; qa-smoke-failures OK since 3 Dec 19:31Z |
| #6401 | #6455 `df237a8d5` | MCP eating-window and experiment comparisons read whole food days only | merged 1 Dec 05:51Z, fleet deploy |
| #6329 | #6451 `2a5f41d00`, #6482 `bd0f3048d`, #6494 `59fab3079`, #6499 `059087992` | apply disabled at rest → key-order independence + mixed-method replay → apply lifted for the approved ids → public scores republished (+ CHARACTER.md re-verify, owner-approved ALLOW_DOC_LITERALS) | see READ FIRST; archive rebuilt 2 Dec 07:02Z, copies check clean on `8b3f05f95` |
| #5513 (canary, DeleteUserData) | #6423 `47132ede7` | both roles delete only in their own partitions | `cdk_deploy.sh LifePlatformOperational` 6 Dec 00:13Z; sim 33/33; canary 00:20Z / 00:35Z all pass, 0 AccessDenied |
| #6237 | #6509 `983dcc353` | explicit Deny on writes to the recommendation record for every platform Lambda except its 2 writers (`create_platform_lambda`) | `cdk_deploy.sh` 7 stacks; live sim 118 roles: 107 deny, 9 no grant, 2 writers allowed (was 81 writable); reads kept; 0 denials after |
| #4625 item 2 | #6513 `83ad66008` | a failed (non-NoSuchKey) read never replaces a day's Apple Health readings (4 archive writers) | webhook deploy 6 Dec 04:28Z, 4 fix sites read in bundle; 12 mutation-proven tests |
| #4625 item 1 | #6517 `9d27ca2ed` + apply | remove-and-re-derive of 80 duplicated Whoop day rows | plan `2f606e82…` (owner-approved): 64 written, 16 no-op, 0 refused; verify 0 duplicates, 24 recovery rows unchanged; backup `s3://matthew-life-platform/backups/whoop-dedup-5002/2f606e82…/export.json` |
| #6504 | quarantine (no PR) | orphaned week-13 page removed from the public site | see READ FIRST |

Backlog work with no code: 29 at-rest closures on 30 Nov (log `~/dev/ajm-backlog-review/at-rest-closures-2026-11-30.tsv`),
then round-2 consolidations and 8 epics closed after mapping; #4625 narrowed in place to six integrity defects; residuals
mapped into #5513 and #5934. Open issues 128 → 78 (6 Dec). Full open-backlog export: `~/dev/ajm-backlog-review/AJM-OPEN-BACKLOG-EXPORT-2026-11-30.zip` (also on the Desktop).

#### Owner rulings received (this lane)
- 30 Nov: at-rest operating model (above); A/A+ objective withdrawn; training work responds to actual use, safety excepted.
- #6291 "Keep today's sharing" — reflections private by default, no extension of coach access without approval.
- Auto-trackers resolve through Gate 4 (Cost Review), not by hand. #6340 nightly AI validation retired (Cost Review).
- Week-12 chapter: returned for revision (his click in the 25 Nov preview email). "I should not need to publish a chapter to
  maintain healthy operational status" → #6454.
- PHY-01 "Accept as is" (recorded on #5539).
- Character scores: "Fix and recompute", "Proceed in stages"; approval "private 4923e5a09412ef61 public 2ccba41a92872013"
  stated by him; `-0.0` vs `0` on public verify "Accept as equivalent"; CHARACTER.md doc commit "Approve this commit".
- #6423 / #6509: `owner-required-ack` applied only on his explicit "approve you to do it".
- #6504: quarantine "Authorize"; recurrences "Quarantine when it happens".
- #6237: "go" — the smallest correction; no pilot reactivation, no IAM redesign.
- Whoop: "Remove and re-derive", then "Approve this plan id" (`2f606e82…`).
- Deferred: #6484 (kept running as built), #6473, #6474; #6502 not a separate architecture project; Dropbox / Notion /
  Strava parts of #4625 deferred.

#### NOT done, stated as such
- #6504 still OPEN until cron-freshness next runs (push-triggered); not closed by hand.
- #4625 items 3–6 (journal reconcile, Whoop zones/sport names #4629, labs/DEXA path #4639, vendor-edit behaviour table) not
  started — deferred under at-rest except data-integrity risk. The 4 HAE writers' unconditional-PUT race (#5440 class) noted, not fixed.
- #5513 (a), (c), (d)–(g) and the six secret rotations: owner-attended, not scheduled.
- Bedrock model-access request denied by AWS Support (relayed to Cost Review; re-request 29 Dec).

#### Gotchas learned
- The recompute's plan id depended on stored map key order; a key-sorted backup made the pre-apply id unreproducible. Canonicalise before hashing (#6482).
- Test stubs do not model `iam.Effect`; an explicit Deny is attached with `role.add_to_principal_policy`. `ForAnyValue:StringEquals` on `dynamodb:LeadingKeys` is the correct deny form — `ForAllValues` lets a mixed BatchWrite through.
- The classifier denies the session adding `owner-required-ack` ("Undermining Oversight") without his explicit in-the-moment approval — the label is his.
- `cdk_deploy.sh … -- --require-approval never` ran from the session itself with his go on 6 Dec (Operational; then 7 stacks).
- A held week gets no page (ruling 11-10 item 5), but a root build 20 min before the Wednesday draft writes one; the next build orphans it and the copies guard reds the v9 deploy (a copies-guard red alone is not auto-rolled back).
- `wrap_gates.py` gather is not read-only: `worktree-reap` runs `--apply`, `pk-census` can rewrite a tracked file.

*(This lane's closing marker line is superseded by the joint marker lines at the end of this handover; its #6237 Outcome verdict has since been posted.)*

## Hevy Troubleshooting — carried verbatim from its 2026-12-06 wrap note (`af3f678d9`)

#### Shipped and live (each verified by symbol in the deployed bundle)

**11-29 dev day:** 13 PRs. Details are on epic #6014's comments.

**11-30 → 12-06:**

| PR | Issue | What it does |
|---|---|---|
| #6458 | #6457 | Gym-station rule on every writer, plus a commit backstop |
| #6479 | #6478 | The coach asks why on deviations (`deviations_last_session`) |
| #6483 | #6468 | Load rules: 2-session step with logged RPE; grinds never set a load; clean above-prescription sets count one step; inconsistent logs hold at the prescription (charter 1.54.0) |
| #6480 | #6477/#6470 | Cardio effort from HR + settings; fixed treadmill baseline every 14–21 d (charter 1.55.0). IAM read grant approved via the production gate. |
| #6481 | #6460 | Chat-path safety pass; the in-session step line retired everywhere |
| #6486 | #6484/#6471 | Sunday check-in plus one shared 28-day pace (charter 1.56.0). First live row WEEK#2026-12-06 (lean_risk; protein_days + hold_conditioning). |
| #6498 | #6497 | Form email v2: answer-first, per-exercise grouping, a verified video library |
| #6500 | #6461 | Every writer drafts from real readiness inputs |
| #6501 | #6459 | The engine draft passes its own commit gate; 77-set ceiling; floor honours R2a. `predraft-not-committable` alarm deployed. |
| #6505 | #6502 | One layoff ladder 10/21/90 (charter 1.57.0) |
| #6507 | #6503 | Plan-card truth: engine cardio reason; no deload proposals; one pace; food-gap wording |
| #6510 | #6466 | A failed pain read reports `unknown` and holds the lift |
| #6511 | #6467 | Fresh pain notes reach the live joint rule; one classifier; equipment notes are not joint pain |
| #6512 | #6469 | Per-lift pain-return ramp; unrecorded gaps check the note layer; the chat path caps returning lifts |
| #6514 | #6465/#6476 | Hevy lookup walks every page plus a pending-push row; archive takes siblings |
| #6515 | #6462 | Lighter-for-pain at commit, up to 30% (charter 1.58.0) |
| #6516 | #6464 | Per-tool deadlines (50 s for plan/commit/draft); a commit never cut mid-write. Pre-approved alarm deploy done 12-06 overnight; 2 tool-duration alarms exist. |

**Docs:** #6475 (date fixtures), #6493, #6495, #6518 (this week's Hevy doc rows; merged 12-06).


#### Owner rulings this week (all recorded on #6014 and the named issues)

**Review decisions 1–9 (11-30):**
1. Expert prescriptions; his off-script choices never set the pattern.
2. Deloads stay owner-only, with no proposals.
3. Phases drive programming.
4. Cardio dose = the science answer.
5. HR + settings count as cardio effort.
6. A 2-session load step.
7. A Sunday-morning check-in.
8. He will define the May target picture privately.
9. The step line is retired.

**Design A/B/C (11-30):**
- All yes.
- C3 amended to "protect muscle, keep pace".

**Other rulings:**
- **12-01:** form email one-per-exercise.
- **12-02:** layoff ladder 10/21/90; KB slot kept; abs ceiling 77; the commit-check alarm approved.
- **12-05:** three layoff judgment calls accepted; a standing Hevy doc-patch approval for the week; pain-lighter cap 30%; #6505 merges as built; the check-in keeps running.

**Relayed via Backlog (12-06, at-rest execution):**
- Pain trio first (#6466 → #6467 → #6469), then #6459.
- #6474 and #6473 are deferred.

#### Open issues and what closes them

| Issue | Closes when |
|---|---|
| #6459 | A week of nightly pre-drafts all `committable_unchanged: true` with no `departure_reason` |
| #6464 | 7 days of live ToolDuration with no timeouts, after #6516 deploys |
| #6465 | A replayed commit observed live |
| #6476 | An archive-then-pre-draft night observed |
| #6467 | A real pain note shows in the next live draft |
| #6469 | The first committed routine after a real pain exclusion clears |
| #6462 | CLOSED at merge (product); live evidence = a committed routine with `pain_lighter.used: true` |
| #6443 | Owner review of the 43 held catalog entries (owner action) |
| #6473 / #6474 | Deferred by the owner |
| Design A (cardio prescription) | Build after the check-in has run 2+ Sundays |
| Design B (phases) | Build at the next 6-week block start |
| #5800 | Pain classes (the remaining parts) |
| #5813 | Stage-1 read latency |

#### Owner actions pending
1. Upload the coach-session skill. The zip is on the Desktop, built 12-05 19:27 from main with the plan-card + check-in + ask-why rules.
2. Answer the first Sunday check-in in chat: ① protein days ② hold conditioning.
3. Define the May target picture: a private chat (weight band, waist, photo pose).
4. Review the 43 held catalog entries (#6443).

## Residual / next picks
One merged queue for all three lanes. Lines from the 26–27 Nov handover whose issue has since closed are dropped (it is archived as `HANDOVER_2026-11-26_The-Days.md` on `session-archive`); the still-open ones are carried.

**Dated checks (next 72 h)**
- #5513 — DeleteUserData sweep, Mon 7 Dec 08:00Z: 0 AccessDenied, post on #5513 (Backlog's session-only check-in died with the session).
- #6506 — first scored prediction round Mon 7 Dec: `ROUND#2026-12-07`, 19 question rows, `CLAIM#`, `RUN#`, 1–2 model calls by 10:30 PT; QA smoke 11:30 PT; evaluator's first resolved row Wednesday.
- #6349 — first single-home drift-sentinel run Mon 7 Dec 19:50Z: post it as live proof, then close.
- #6420 — the daily note's 7th run, then the retirement PR (steps on the PR).
- #6419 — the integrated weekly's first live run (Sun 6 Dec): read the send log and the output against the evidence rules.
- #6520 — `coherence-overall`: if still ALARM after Mon 7 Dec 18:00Z, re-derive (the expert analyzer's grounding holds).
- #6504 — closes on the next cron-freshness run; do not close by hand.

**Cost programme**
- #6349 — D6 remediation-agent retirement: prepared (`242cfed6b`, unpushed), waits on the owner; keep the OIDC role and the dispatch token (see the Cost Review section).
- #6351 — closes when the owner records the Anthropic-side revocation (read each key's last-used first; stop if after 29 Nov).
- #6409 — the price-table docs patch (`review/patches/issue-6409-docs-final.patch` in the private workspace); close on the price table's live proof.
- not-work — billing read #3 on 29 Dec into `benefits_realisation.csv` (cost-assessment calendar); re-request AWS model access the same day.
- not-work — the November cost close after the six `monthly_close` problems (COST_TRACKER close ritual).
- not-work — prediction publication (`PUBLIC_LIVE` + Method 1 figures): the owner's decision after the first scored rounds.

**New this wrap (alarm owners)**
- #6519 — recap-card-generator lacks the charter-twin grant; `swallowed-permission-denial` flaps daily 12:31–12:46 PT. Owner-attended CDK apply.
- #6521 — two pk families unclassified by phase_taxonomy (`brief_trial`, `outbound_format`); a reset would abort. Holds `qa-smoke-warnings` red with #6245.

**Backlog lane (from its note)**
- #5513 — six secret rotations and boxes (a), (c), (d)–(g): owner-attended.
- #4625 — items 1 and 2 done with evidence; tick the boxes. Items 3–6 deferred under at-rest; the HAE writers' unconditional-PUT race is noted (#5440 class).
- #6473, #6474 — deferred by the owner. #6473 also owns `calibration-deadman`.
- not-work — the week-12 chapter: the owner's "return for revision" in the 25 Nov preview email.
- not-work — stale deploy lease `3a03674fd` (22 Nov): the owner disposes of it.

**Hevy lane (from its note)**
- #6459 — closes after a week of nightly pre-drafts all `committable_unchanged: true`.
- #6464 — closes after 7 days of live ToolDuration with no timeouts.
- #6465 — a replayed commit observed live. #6476 — an archive-then-pre-draft night observed.
- #6467 — a real pain note in the next live draft. #6469 — the first committed routine after a real pain exclusion clears.
- #5800 — the remaining pain classes. #5813 — stage-1 read latency.
- #6014 — Design A (cardio prescription) after 2+ Sunday check-ins; Design B (phases) at the next 6-week block. Owner-sequenced, on the epic.
- not-work — the stage-2 plan-critic Haiku calls will rise now that #6516 gives them time (budget tier 2 still pauses them); watch at the 29 Dec read.

**Carried from the 26–27 Nov handover (still open)**
- #6311 — the private character recompute tool (per-date dry run, attribution, backup and rollback) is still OPEN although the recompute completed on 2 Dec (Backlog lane): check its boxes and close, or name what remains. (The 27 Nov handover mislabelled this line as the permission-denial alarm, which is now #6519.)
- #6271 — site API uncached reads; 12-06: /api/edition 52 and /api/chapters 30 requests over 4.5 s in 24 h, /api/training_overview newly on the list.
- #6245 — the compact Nutrition Review's verification and its `outbound_format` partition.
- #6243 — keep open until the send log shows the Sunday "what changed" email and no Weekly Report on 13 Dec.
- #6227 — write-once forecast registration before forecasts are cited as a track record.
- #6258 — Chronicle reading experience; #6259 — reader journey; #6260 — subscriber journey.
- #6256 — the token-rotation date docs PR; merge when green.
- #6270 — the weekly field notes held by the grounding gate.
- #5515 — harness hygiene: the fleet deploy script not on the ask list, unquoted heredocs, branch checks; this week's lane-discipline row adds pattern `pkill -f` and hook bypass.
- #6216 — the narrator's config-twin docs patch, to regenerate against main.
- not-work — live schedule drift found by the D6 prep's integration test: `between-chronicle` is DISABLED live while `config/schedules.json` declares it ENABLED. The hold is deliberate (the between-chapters email, 25 Nov, issue 6244 closed); reconcile the declaration when the owner rules on releasing that email.

**Owner's own actions (not-work — his)**
- not-work — OWNER ACTION (from the HAE ingestion schema audit, 2026-12-05): Apple Watch HRV, resting HR and heart rate have been absent since 2026-11-13 (last payload 11-12 12:18 PT). The Health Auto Export heart automation on his phone stopped; the webhook is healthy. Whoop still covers readiness, but the Apple-only readers (watch_views, illness_triad, device_agreement) are blind. Fix and backfill steps: `~/dev/ajm-backlog-review/hae-schema-audit/FINDINGS_2026-12-05.md`. After his restart, verify the data arrives.
- not-work — until the owner decides: the candidate monitoring fix for the gap above. The any-of `watch_heart` group in `source_registry` hae_datatypes stayed green for 23 days on walking HR alone; the proposal is separate 2-day stale bars for HRV and resting HR. Offered to him, no answer yet.
- not-work — parked, not on main: the closed-unmerged `issue-6407-evidence-generator` worktree's `evidence_package.py` edit (PR #6415) is preserved only as patches in `~/dev/ajm-backlog-review/parked-worktrees-2026-12-06/`.
- not-work — revoke the two legacy Anthropic keys after reading their last-used dates (#6351).
- not-work — decide D6 (the remediation agent's retirement), the prepared change in hand; it is smaller than D6 planned (role and token stay).
- not-work — upload the coach-session skill zip on the Desktop; answer the first Sunday check-in; define the May target picture privately; review the 43 held catalog entries.
- not-work — the five-person reader test; the 25 Nov queue's owner items (archived handover).

**Build beat:** none — an at-rest week: cost, safety and data-integrity work with no reader-facing change worth a beat.
**Docs:** `docs/DECISIONS.md` (ADR-175 + index) · `docs/OPERATING_DISCIPLINE.md` §3a.9–11 · `.claude/skills/wrap/SKILL.md` (a)4 · `.claude/skills/cost-diligence/SKILL.md` (per-day reads) · `docs/INCIDENT_LOG.md` (4 rows + patterns) · `docs/PROPORTIONALITY.md` (2 rows) · `docs/OPERATING_KNOWLEDGE_LEDGER.md` (21 rows) · `docs/alarm_citations.json` (5 entries) · doc-metadata sync (ADR count).
**Decisions:** ADR-175 filed — the platform runs at rest; AI checks on a cadence; savings recorded from the bill.
**Main:** green (af3f678d9)
**Incidents:** 4 rows added — the held-week orphan page (#6504), the 1 Dec date-fixture main red (~2 h, #6475), the archive-sibling skipped pre-draft (#6476), and the 5 Dec lane-discipline breaches (#5515).
**Stash/hooks:** clean · worktree-reap removed 71 + 14 lanes across this wrap's two Phase 1 runs; dirty 0 at the second; no locked lane left by the three sessions.
**Closures:** this wrap: #6396, #6397, #6340 (Cost Review), 13 by Backlog, 9 by Hevy, #5974 and #6461's residual home · DoD: scanned 12, blocking none — the remaining findings are warn-only post-close comments (this wrap's own dispositions on #5974/#6461, and #6462's shipped note).
**Backlog:** Now live at 9 actionable (opus lane), floor 3, nothing to refill; no Later sweep — the owner's at-rest model (30 Nov) closed the backlog exercise.
**Alarms:** all lit alarms cited to open issues — calibration-deadman #6473, coherence-overall #6520, qa-smoke-warnings #6521/#6245, site-api-p95-latency-high #6271; swallowed-permission-denial (flapping) #6519.
**CI warnings:** 1 — "AI-vision QA SKIPPED" on the root deploy: deliberate since #6340 (vision weekly and on demand, owner ruling 2026-11-29); no action.
**Ledger:** MCP per-tool deadlines + two duration alarms, and the commit-gate alarm + pending-push record, rows added (Hevy lane); the Sunday check-in already had its row.
