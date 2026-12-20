# Handover — 2026-12-19: repo privacy fallout — history rewrite, the Actions billing stop, the qa-smoke hang, the field-notes XSS

## Driving instruction
One session (`AverageJoeMatt At Rest`), 12-17 → 12-19.
- **The owner's own asks:** rewrite the git history's author emails to noreply and make the repo PRIVATE (12-17). Then "anything more you can be doing?" and "go with your recommendations", twice.
- **Mid-session event:** on 12-18 the private repo hit the Actions spending limit and every GitHub job stopped. The owner made the repo PUBLIC again on 12-19 to get the queue through, and plans to go private again around **2027-01-01**, when the allowance resets, without paying for overage.
- **Adopted from a peer:** #6711 (HAE heart stream), handed over by the now-closed `life-platform-3e` session.
- The at-rest model (ADR-175) still holds: material risks and owner decisions only.

## What shipped (all merged to main and deployed; verified by content)
- **History rewrite (12-17):** every author/committer identity → the noreply address. Every pre-12-17 sha changed (8814bb7de → ffaab66ec).
  - The sha map is in `~/dev/life-platform-rewrite.git`; the backup is `~/dev/life-platform-backup.git`.
  - PR refs still hold the old commits (GitHub keeps them). The memory file `project_history_rewrite_2026_12_17.md` has the detail.
- **#6700** (0d69da906): removed the dead "The code" links into the then-private repo. Live.
- **#6710** (68191c21d): the legacy field-notes `?week=` reflected DOM XSS, found by the CodeQL baseline review.
  - Live proof: headless Chromium on the live page, `pwned: False`. #6706 closed.
- **#6704** (323e9ef8a): qa-smoke logs each step's start and elapsed time. This found the hang.
- **#6719** (287ab4e39): the orphan-draft census reads only draft routines.
  - qa-smoke had timed out at 240 s since 12-17 (memory pressure: ~179 MB parsing 300 full routines in a 256 MB Lambda). That failed post-deploy smoke and rolled the fleet back on three deploys.
  - Live: the step takes 2.9 s, the run 70.6 s, peak 164 MB. qa-smoke-warnings cleared 16:06 PT after ~26 days. #6702 closed.
- **#6699** (10d321c5a): Withings also fetches by `lastupdate`. Deployed (symbol verified); #6695 is open for the first live run's proof.
- **#6707** (03dd345a6): CodeQL runs weekly + dispatch, `upload: never`, with a SARIF gate against the reviewed `.github/codeql/baseline.json`; ADR-148 amended.
  - First live run 50559705543: python 88/88 baselined, js 11/11, 0 new, nothing uploaded. #6705 closed; the sentinel-fallback residual is folded into #6701.
- **#6703** (7bf268935): the dead-man gets `actions: read`. Unprovable while public; #6701 holds the proof for the January flip.
- **#6713** (ff2154556): re-keyed the attribution-test allowlist to the post-rewrite shas. #6712 closed.
- **#6714** (9edc7e320): `watch_hrv` / `watch_resting_hr` get their own 2-day bars (status only, no paging), plus `docs/HAE_SETTINGS.md`. The registry symbol is verified on the freshness checker.
- **#6716** (c6c47ab66): dead-man `*/15` → hourly; site-deploy resume hourly → every 3 h. Projected private-month total at rest ~11,100 → ~8,500 min.
- **Closed unmerged:** PR #6709 (suite timeout 55 → 70). It tripped the #6585 high-water guard, and on public runners the suite is back to ~26 min.

## Owner decisions this session (verbatim where short)
- 12-17: rewrite all identities to noreply, flip the repo PRIVATE, "Don't rewrite file contents without asking".
- 12-19: "the plan is to eventually make repo private again, i just toggled it for now … maybe jan 1 once actions reset i'll flip to private and see how we do without having to pay for overage".
- 12-19, "go with your recommendations" (twice). This covered:
  - merge the queue;
  - keep CodeQL with no upload;
  - merge #6714;
  - leave the resting-HR drift as is (no code change; documented);
  - keep the HAE "Watch" automation and turn "Workouts" off (a phone action);
  - #6716 cadence cuts;
  - #6708 = SHED the suite (the #6585 route), no timeout raise.
- 12-19: Hevy Labs (the developer competition, deadline 2027-01-16): advised **not** to enter. An entry must be a multi-user OAuth app, and AJM is single-user at rest. No ruling recorded beyond that advice.

## Verified live this session
- **CI/CD runs:**
  - 50555641217 (287ab4e39): deploy, smoke, visual QA and integration all success; auto-rollback skipped. The first clean fleet deploy since 12-16.
  - 50560664597 (#6714): success.
- **Site deploy** 50547139558 (68191c21d): publish, smoke and visual QA success; no rollback.
- **`verify_deployed_symbol.sh`:**
  - qa-smoke carries the census fix and the STEP timing;
  - withings-data-ingestion carries the lastupdate fix;
  - the freshness checker carries `watch_resting_hr`.
- **Main:** CI/CD green at c6c47ab6; head coverage OK.

## Gotchas learned
- **A private repo changes four things at once:**
  - the Actions-minutes allowance (3,000/month; this repo alone projects ~8,500 at rest even after #6716);
  - `actions: read` on any token that reads runs;
  - code scanning (unavailable without paid Code Security);
  - smaller runners (the full suite took ~2× longer and no longer fits 55 min).

  Every watcher runs on the plane that was refused, so a billing stop is SILENT (incident row 2026-12-18). Read a zero-step job failure's check-run annotations first.
- **A Lambda at its memory cap times out with no OOM line.** Measure the step with `tracemalloc` against live data. Memory: `reference_a_lambda_at_its_memory_cap_times_out_silently.md`.
- **A reconcile child can be the deploying run.** Here the parent run (ff2154556) was cancelled at Deploy, and the reconcile child (814e4bbdc) deployed itself. Verify by bundle content, never by run topology.
- **`qa-smoke-heartbeat` stayed OK through ~69 h** with no completed qa-smoke run (12-16 ~19:00 → 12-19 ~16:00 PT). Not yet explained. Also, `qa-smoke-failures` was already red for `DDB:apple_health`, so the hang changed no alarm state.

**Build beat:** none — incident recovery and privacy fallout; nothing reader-facing beyond a security fix to a legacy page.
**Docs:**
- this commit: `docs/INCIDENT_LOG.md` (+3 rows, patterns regenerated), `docs/alarm_citations.json` (6 entries re-cited at live causes), `docs/PROPORTIONALITY.md` (+CodeQL SARIF gate row), `docs/OPERATING_KNOWLEDGE_LEDGER.md` (+4 rows, snapshot and counters).
- through PRs: `docs/HAE_SETTINGS.md` (new, #6714), `docs/CONVENTIONS.md` cadence lines (#6716), ADR-148 amendment (#6707), `docs/SCHEMA.md` freshness row (#6714).
**Decisions:** none needed in this commit — ADR-148 was amended in #6707. The January private flip is a planned owner action recorded on #6701/#6708, not yet a decision in force.
**Main:** green (c6c47ab6)
**Incidents:** 3 rows added:
- Actions refused every job on billing (12-18 15:46 → 12-19 ~12:56 PT, SILENT);
- the qa-smoke hang (12-17 → 12-19 16:05 PT, three auto-rollbacks);
- the HAE data gap since 12-15 20:10 PT (open; owner phone action).
**Stash/hooks:** clean. worktree-reap removed 14 released, merged, clean lanes. The main checkout's `tests/a11y_shrink_ledger.json` was already modified before this session, belongs to no session's work, and is left unstaged as the owner asked.
**Closures:** #6706, #6712, #6702, #6705 commented with Shipped/Outcome and live proof. #6708 was closed not-required, then reopened on the owner's January plan. · DoD: scanned 2, hits 0
**Backlog:** Now 1 startable; `NO REMEDY IN THE CORPUS` — at rest by owner design, handed off, floor not lowered. Filing-contract fixes made on #6695, #6701, #6708, #6711, #6715 (labels, Outcome audience, Acceptance, Score, Epic, milestones). #6692's violations predate this session and are untouched. Later sweep: no stale issues.
**Alarms:** 6 lit alarms re-cited at their live causes, gate green:
- slo-source-freshness, freshness-interior-gap, qa-smoke-failures → #6711 (the HAE silence);
- qa-smoke `reader_truth:snapshot_age` → #6654, expiry 12-21. The 12-19 07:32 PT snapshot rebuild was refused by the billing stop; the next scheduled rebuild clears it;
- chronicle-delivery-heartbeat → #6664 (the week-15 story-door hold);
- both DLQ alarms → prose with expiry 12-22 (qa-smoke async failures from the hang; the queue is now 0).
**CI warnings:** 8 on c6c47ab6:
- coverage high-water stale (91.17% vs 89.37%) → #6720;
- per-test duration over the bar (`test_fix12_5861…` 100.7 s vs 90 s) → #6720;
- 6 × "SKIPPED in CI — no playwright/chromium" → no action, by design (#3640: those tests run on any chromium machine).
**Ledger:** CodeQL SARIF gate row added (`docs/PROPORTIONALITY.md`).

## Residual / next picks
- **Gating item for the January private flip:** shed the full pre-merge suite to fit 55 min on private runners (the #6585 route; ~50–54 min measured, ~80 projected uncapped) — #6708
- **First live proofs, each waiting on its own scheduled event:**
  - the next Withings run shows the `lastupdate` path — #6695
  - the next freshness-checker run stores `watch_hrv` / `watch_resting_hr` rows — #6711
  - the first runs at the new cron cadence + `check_cron_freshness.py` ok — #6715
- **On the January flip:**
  - the first green scheduled dead-man run, and the drift sentinel reporting `check_codeql_alerts` `source: workflow_run` — #6701
  - Actions usage will not fit 3,000 min/month even with every lever (~11 PRs/month max); the owner must choose a slower pace, a small paid overage, or keeping the repo public. Lever table on — #6715
- **Unexplained:** `qa-smoke-heartbeat` did not fire through ~69 h with no RunCompleted — `/prove-it` on the alarm; the incident row also suggests a Duration/Errors alarm on the function (owner's call under at-rest) — #6654
- **CI hygiene:** bank the coverage high-water and fix or justify the 100.7 s test — #6720
- **Owner phone actions:** open Health Auto Export (nothing since 12-15 20:10 PT) and turn off its "Workouts" automation; restore background runs if possible — #6711
- **Chronicle:** week 15 is held at the story door ("for the second time" attempt-count phrase), and the weeks 12–14 drafts are unapproved; needs a regeneration past the door or the owner's approval. The closest tracker is — #6664
- **Stale sources with no owner issue:** `measurements` (104 days) and `notion` (28 days) keep `StaleSourceCount` above zero after HAE recovers — not-work — owner-behavioural sources (he logs them or they stay stale), no code defect
- **Privacy, while the repo is public:** PR refs still hold pre-rewrite commits with the old personal email — not-work — the owner accepted this when he flipped the repo public to unblock Actions; only GitHub support can purge PR refs
- **Hevy Labs:** advised not to enter (multi-user OAuth app required) — not-work — owner's call, no ruling given
- **Dependabot:** 1 open medium alert (#83, semver) carried from before this session — not-work — triage at the next working session; at rest
