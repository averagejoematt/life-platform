# Handover — 2026-12-14: at-rest stabilization nearly closed, Chronicle archival integrity, Eight Sleep Pod 6 (joint wrap)

## Driving instruction
Two sessions wrapped together at the owner's request; this session (`AverageJoeMatt At Rest`) was the one integrator. The Eight Sleep session's section is carried below from its wrap note.

This session worked under six written owner directions, 2026-12-13 → 12-14. The governing one is the last, "Final cleanup approval and stabilization closeout" (12-14): finish verification, do not expand scope, then **stop active development unless a material defect emerges**. The trackers are #6654 (at-rest stabilization) and #6664 (Chronicle archival integrity). The full rulings are in memory: `feedback_owner_direction_vision_and_spending_2026_12_14.md`, `project_at_rest_stabilization_pass_2026_12_13.md`, `feedback_chronicle_is_core_never_pause_for_cost_2026_12_13.md`.

**The pass is not finished.** Everything that remains waits on the owner, not on development. Do not start new work: no backlog sweep, no architecture review, no cost programme, no features.

## READ FIRST — the next days (Pacific)
- **Paging email: still unconfirmed.** The email subscription on `life-platform-paging` read `PendingConfirmation` at 20:30 PT on 12-14. The confirmation link lapses about 17:40 PT Tue 12-15. If it lapses, re-creating the subscription is an AWS write: ask first.
  - Nothing pages the owner until it is confirmed. The SMS row shows confirmed but has never delivered (SMS sandbox; no SMS service by owner decision).
  - Once confirmed: run the three end-to-end delivery tests and record real inbox receipt on #6654 — a critical page, the 8 AM email with "Still red", and the sender-failure escalation. Publication alone is not proof.
- **Wed 12-16 after 08:00 PT, read-only:** the first weekly Chronicle run that stores its evidence pack (#6676).
  - Check which writer ran; that the row carries `generation_provenance_json` and `evidence_ref.stored = true`; that the `EVIDENCE#2026-12-15#<sha16>` record's SHA-256 equals the source fingerprint (desk) or the user message (legacy).
  - Check the week labels, that drafts 12–14 were used only as provisional context, that week 11 reads as no approved installment, and the `[missed-week] due-week check` line in `chronicle-email-sender`.
  - Record the result on #6664 with hashes and field names only (no article text, no titles), and tick its continuity box.
- **`qa-smoke-warnings` stays lit, on an owner decision.** The nutrition cause cleared on Monday's brief. From 12-15 the persistent cause is `story_season:episode_or_hold`: the week-10 Panel episode has been held since 2026-11-16, and a hold older than 28 days warns. It clears only on his ruling (release, retire the week by name, or re-record the hold). No code change is proposed. #6635 stays open until the alarm reads OK.
- **Sun 12-20:** confirm the evidence record is in that morning's table export under `melwood-export/` (#6664).
- **Do not merge PR #6663** (remediation-agent retirement) until the delivery tests pass and the owner acknowledges its IAM change. It needs a rebase first (count literals) and has an open CodeQL alert to read (see Gotchas).

## Awaiting the owner (asked 12-14, unanswered)
1. Confirm the paging email himself, or approve this session doing it from the link.
2. Whether a session may read his inbox to verify receipt of the three test emails.
3. The IAM acknowledgement for #6663 (his sentence is the recorded decision; the `owner-required-ack` label is his alone to give).
4. How to handle CodeQL alert #231 after the line is read.
5. #6395: dropped (close as rejected, with his ruling) or held (stays open).
6. The week-10 Panel hold: release, retire the week, or re-record with a new date.
7. A time for the attended backup sitting (Sun 12-20 or later, about an hour; needs 1Password, NAS sudo and a printer).
8. Whether to rewrite git history for the withdrawn photo. He has said not yet; the read-only assessment is in the private at-rest workspace.

## Shipped — merged, deployed, verified (12-13 evening → 12-14)
22 PRs merged since the last wrap: 16 from this session, 6 from the Eight Sleep session. 2 issues closed (#6652, #6670).

**At-rest stabilization (#6654)**
- **Alerts reach the owner by design (#6658).** Important alarms still red are listed in the 8 AM owner-action email under "Still red". Six critical alarms page by email. The 8 AM email's own sender pages through a path that does not depend on it. ADR-143 and ADR-170 amended. Deployed; **delivery not yet verified** (see READ FIRST).
- **Homepage truth (#6660).** The page shows when its snapshot was taken, a deterministic check fails when the daily rebuild is really stale, and the expected one-day lag is advisory. Verified live on 12-13 (age 0.46 h against a 26 h limit).
- **Withdrawn-asset guard (#6656).** The public-copies check fails on a served media file with no committed source. The withdrawn photo's objects were removed on 12-13 and a private copy kept.
- **Rituals retired, checks kept (#6655, #6662).** Review rituals nobody performs at rest and the dated development rituals through 2027-03-31 are retired; no data, security, freshness or deployment check was removed. ADR-175 amended twice.
- **Recovery docs and the owner's page (#6653, #6661).** Re-auth and recovery procedures match the live account. `docs/RUNBOOK.md` → "Running at rest" is the one page the owner needs; this wrap added its "Open at the last session" block and three dated lines.
- **#6395 launch plan corrected (#6657),** not activated. The coach-page switch is held by owner ruling.
- **No-regret clean-up (#6678),** owner-approved 12-14 with conditions, all verified live:
  - The duplicate alarm `slo-warmer-completeness` is gone; `mcp-warmer-error` and `mcp-warmer-no-invocations-24h` cover the same failure and read OK.
  - The canary no longer emits pass and latency series nobody reads; every check still runs and the failure counters and their alarms are unchanged (first run after deploy: all pass, zero datapoints on the retired series).
  - Three unused credentials are scheduled for deletion with the full 30-day window: `life-platform/progress-token-secret`, `life-platform/bluesky`, `life-platform/youtube` (permanent on 2027-01-13). `life-platform/cf-auth` was **kept**: it is the password for the dormant privacy-mode gate, not an orphan.
- **Documentation of the laptop memory-backup IAM user (#5550).**

**Chronicle archival integrity (#6664)**
- Week labels by each installment's own week; held drafts inform the writer only as marked provisional context; the editor flags unsupported causal and emotional claims (#6665).
- A hold explains only its own week; a missed week is recorded; the Chronicle runs to the hard-stop budget tier, not one tier before (#6668, ADR-133 amended).
- An original installment survives a regeneration (append-only editions; a failed preservation blocks the write), and the five historical originals are linked from their rows (#6667).
- The writer's input is kept beside each installment, write-once and private (#6676). First real pack: Wed 12-16.
- The week ending 2026-10-20 is a recorded missed week; nothing was written retrospectively (#6669).
- The disaster-recovery page says plainly that the NAS does not hold the table export yet (#6666).
- **Not done:** restoring a Chronicle installment from outside the primary account. The encrypted NAS procedure is prepared (private at-rest workspace, `chronicle-offaccount-backup/`) and not applied.

**Studies delivered, private, nothing implemented:** the clean-sheet review (recommendation: no rebuild, no migration) and the cost counterfactuals. The owner retained AWS, kept the reader features, signup and Telegram, and accepted a provisional monthly forecast with January's bill to confirm it. The figures are in the private cost workspace and memory, not in this repo.

## Owner decisions this session (verbatim where they bind)
- "Do not retire D6 until critical alarm delivery, daily digest delivery and independent sender-failure escalation are verified. No SMS service for now."
- "Do not rewrite Git history yet."
- "Hold the coach-page switch… January 5 is a checkpoint, not automatic permission to launch."
- "Do not simply re-date obligations to keep the calendar green."
- "Do not pause Chronicle generation to save approximately $4/month." · "Do not merge the Chronicle-pause PR."
- "Do not silently fabricate or retrospectively generate an installment and present it as contemporaneous."
- "Obtain my attended approval before applying IAM changes… Do not declare the Chronicle archival guarantees complete without the independent-backup test."
- "Do not replace D6 with another autonomous agent."
- "Do not pursue the further $12 scenario. No Secrets Manager migration that reduces deletion recovery, no slower critical failure paging, and no weakening of backup protection."
- Clean-up (12-14): "These are authorized no-regret simplifications, not permission for wider monitoring or security reductions."
- Reader interactions (12-14): "Retain the existing public Ask, explanations, signup, participation and feedback capabilities… Do not revisit this during stabilization."
- Closeout (12-14): "No additional backlog expansion, architecture review, cost-optimization programme or speculative features… Then stop active development unless a material defect emerges."

## Gotchas learned
- **A deletion strands main at Plan, like an IAM change.** A CDK diff that destroys a resource is owner-required. After the merge: `bash deploy/cdk_deploy.sh <Stack>` from main, then `gh run rerun <run> --failed`. The reconcile commit's own run plans seconds later and fails the same way; re-run it too.
- **`cdk_deploy.sh` exits 0 when nothing applied.** Verify with the stack's `LastUpdatedTime` and its events.
- **The secret count in `sync_doc_metadata.py` is a table-row count,** not a `list-secrets` count: rows inside a deletion window still count until the doc row is struck.
- **Secrets Manager's last-accessed date is a UTC date only** (midnight UTC of the day of the read). Shown in Pacific time it lands on the previous evening, so compare it as a UTC date.
- **A canary handler at the 150-line ceiling:** removing emits one by one tipped `lambda_handler` over the function-length guard. A small helper fixed it.
- **CodeQL alert #231** (clear-text logging, high) is on PR #6663's merge ref at `lambdas/emails/freshness_checker_lambda.py:1091`. Read the line before anything else: dismiss only if it logs a secret's name, never its value; otherwise fix the code.
- **The closure sweep reads a closing comment's wording.** A verdict of `partial` needs its residual homed (`#N` or `not-work —`), and the word "reopen" in a post-close comment is flagged as a contradiction.
- **The trackers' format:** the hygiene gate allows 3–5 boxes under `## Acceptance`. #6654 and #6664 now carry five summary boxes there and the per-priority evidence boxes under their own sub-heading.

## Eight Sleep Pod 6 session — carried from its 2026-12-14 wrap note
Source: the peer session's note at `~/dev/ajm-at-rest-pass-2026-12-13/wrap-notes/eightsleep-pod6.md` (private workspace). Its handover body is carried verbatim; the rest is summarised from the note, with device-comparison numbers left out of this public file.

### Its handover body (verbatim)
Eight Sleep fuller ingestion (#6670) shipped and CLOSED 12-14: the existing trends request now carries night-level session data; 26 owner-only fields are normalized (#6671/#6674), Pod 6's missing toss count is stored absent-with-reason (#6672), the Pod 3 -> Pod 6 device boundary at 2026-12-13 is recorded in the source registry (#6673), the year's rows were backfilled from a raw-archived fetch (#6675), and the owner can read them via MCP `get_daily_metrics(view="bed")` (#6677). Owner ruled no baseline split at the device boundary; re-check due 2026-12-27 (Todoist). Nothing public, email or Chronicle reads the new fields.

### What shipped and how it was proven
- #6671 (874845c85): fuller trends parameters on the existing request; no extra calls, no schedule.
- #6673 (fe7fb5b13): the registry's `device_boundaries` facet, Pod 3 → Pod 6 at 2026-12-13.
- #6674 (a384b2cd5): 26 night-level fields, all owner-only; SCHEMA and DATA_GOVERNANCE rows.
- #6672 (20f801d40): Pod 6's unreported toss count is stored as absent with a reason, not 0; the two affected rows were repaired and read back.
- #6675 (044984294): the backfill script, dry run by default; applied for 2026-01-01 → 12-14 (319 rows), raw fetch archived under `raw/matthew/eightsleep/backfill_6670/`; a re-run finds nothing new.
- #6677 (4026e893b): MCP `get_daily_metrics(view="bed")`, owner-only, each night labelled by Pod; a live call returned four nights labelled correctly.
- Live proof: the scheduled ingestion at 13:15 PT on 12-14 wrote that day's row with the fuller fields.

### Its owner decisions (verbatim, 2026-12-14)
- On the first three PRs, the field tier and peer coordination: "1. yes 2. owner only 3. you message it"
- On merging #6672 with the two-row repair, running the backfill and building the bed view: "Yes all approved as you see it"
- "I wanna do it all tonight"
- On recording "no split" at the device boundary, closing #6670 that night and a Todoist re-check on 12-27: "Yeah"
- Standing: the new fields are not surfaced publicly or in subscriber email, and the Chronicle writer's inputs are unchanged.

### Its closures, incidents and machinery
- #6670 closed with its Shipped / Live proof / Outcome: realized comment.
- Incidents: none. Standing machinery added: none (one view on an existing MCP tool; the tool count is unchanged).

## Residual / next picks
- #6654 — the at-rest tracker. Left: the three delivery tests with inbox receipt (after the owner confirms the paging email), then PR #6663 last (rebase, his IAM acknowledgement, deploy `LifePlatformMonitoring` then `LifePlatformOperational` from main, re-verify alert delivery), the permitted Dependabot PRs (#6492, #6490; #6491 closes with #6663), the final runbook update, then tick each box with evidence and close by hand.
- #6664 — the Chronicle tracker. Left: the Wed 12-16 continuity check (read-only), the Sun 12-20 export check, and the attended NAS restore. It stays open until an installment is restored from the NAS alone.
- #6635 — close when `qa-smoke-warnings` reads OK; that now needs the owner's ruling on the week-10 Panel hold.
- #6395 — held by owner ruling; open or closed on his one-line answer. 2027-01-05 is a checkpoint, nothing happens by itself.
- #6595 — the standing carrier: a11y review 2027-02-05, gate census 2027-03-05. Not work.
- not-work — OWNER: confirm the paging email (link lapses about 17:40 PT Tue 12-15), and the other answers listed under "Awaiting the owner".
- not-work — the Dependabot alert on `css-what` (medium, development-only, `www/package-lock.json`): no PR exists; take it with the permitted dependency changes under #6654, or leave it.
- not-work — 2026-12-27: the Eight Sleep Pod 6 re-check (owner Todoist); #6670 reopens only if the gap to the reference device moved beyond Pod 3's spread.
- not-work — 2026-12-29: billing read #3 (cost programme calendar).
- not-work — 2027-01-01: confirm the two legacy Anthropic key secrets were deleted permanently. 2027-01-13: the three unused credentials are deleted permanently; the owner deletes `mw-key` (Todoist).
- not-work — early February 2027: read January's bill against the provisional forecast.
- not-work — chronicle weeks 12–14 are held awaiting the owner's approval from the preview emails; held drafts are kept and stay private.
- not-work — prune `public_brief:cycle_liveness` from the `qa-smoke-warnings` citation at the first wrap after 2026-12-21, and the four cleared-episode citations 72 h after their clears.
- not-work — the `Now` queue is below 3 by design: the at-rest model leaves no startable stories (`NO REMEDY IN THE CORPUS`). An owner hand-off, not a floor change.
- not-work — the lane `issue-6654-chronicle-draft-pause-prepared` (one commit, PR #6659 closed as rejected) and the locked lane `issue-6654-retire-remediation-agent` (PR #6663) were kept on purpose.

**Build beat:** none — a stabilization pass: alert routing, archive integrity and clean-up, with one small reader-facing line (the homepage snapshot stamp) that does not make a beat.
**Docs:** this commit: `docs/RUNBOOK.md` (the at-rest page: a status line on the unconfirmed page email, an "Open at the last session" block, three dated lines), `docs/alarm_citations.json` (one re-cited, two added, two annotated), `docs/INCIDENT_LOG.md` (+2 rows), `docs/OPERATING_KNOWLEDGE_LEDGER.md` (+5 rows). Through the session's PRs: RUNBOOK, DISASTER_RECOVERY, SECRETS_MAP, SECRETS_ROTATION, ARCHITECTURE, INFRASTRUCTURE, MONITORING, SLOs, COST_TRACKER, SCHEMA, DATA_GOVERNANCE, DECISIONS. Still owed at the end of the pass: the final runbook update with the delivery-test results.
**Decisions:** none needed in this commit — the session's rulings are already amendments in `docs/DECISIONS.md` (ADR-133, ADR-143, ADR-170, ADR-175), landed with their PRs.
**Main:** green (339cecef)
**Incidents:** 2 rows added: main red about 82 min on the evening of 12-13 PT (an order-dependent test, then an acknowledged owner-required IAM merge stranded at Plan; test fixed in #6661), and main stranded at Plan about 23 min on the evening of 12-14 PT after #6678's approved alarm deletion (recovered by the stack deploy and a re-run). Nothing served was wrong in either; no rollback, no data loss.
**Stash/hooks:** clean · worktree-reap removed 17 merged, clean lanes after the peer stood down; 2 kept (named in the residual list). The main checkout's `tests/a11y_shrink_ledger.json` was already modified before either session (a date line only, belongs to neither) and is left unstaged.
**Closures:** #6652 commented (partial; residual homed), #6670 commented by the peer session · DoD: scanned 2, hits 0 after the #6652 comment
**Backlog:** Now 0 startable for this lane; `NO REMEDY IN THE CORPUS` — at rest by owner design, handed off, floor not lowered. Later sweep: no stale issues (#6595 is the standing carrier).
**Alarms:** 1 red >72h, cited: `qa-smoke-warnings` → open #6635, re-cited at its live cause (the week-10 owner hold). Two cleared flaps cited (`ingest-auth-unhealthy-24h`, `ingest-auth-unhealthy-todoist`: the 12-13 Todoist token episode). `qa-smoke-failures` and `ingest-reconciliation-whoop` returned to OK on 12-14.
**CI warnings:** none on the latest green main run (339cecef)
**Ledger:** omitted — nothing new stands in this commit. The session's changes extend existing machinery (the alert sender, the weekly Chronicle writer, the public-copies check); the ledger edits they needed landed with #6653, #6655, #6660 and #6662, and the clean-up removed machinery.
