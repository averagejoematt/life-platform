# SDLC Review — 2026-12-10

```
REVIEW ANCHORS — sealed artifact (#3607)

  artifact   docs/reviews/anchors/ANCHORS.json
  sha256     af9f958947dc30c8023d47553fc378e505dc01b56006afb154f183e71be96f57
  sealed_at  2026-09-21T04:51:14.637047+00:00
  frozen_at  2026-09-20   lenses: 17

  Placeholders resolved for this run:
    ${a11y_viewports} = desktop, mobile   [qa/a11y_audit.VIEWPORTS]
    ${ceiling} = 215   [scripts/budget_ceilings.budget_amount_usd() — the value cdk/stacks/core_stack.py synths]
    ${cycle} = 17   [SSM /life-platform/experiment-cycle]
    ${cycle_day} = 96   [lambdas/common/constants.EXPERIMENT_START_DATE (2026-09-06) vs 2026-12-10]
    ${distinct_margin} = 35.0   [lambdas/ai/voice_fidelity_core._DISTINCT_MARGIN_PTS]
    ${lane_budget} = 1286   [deploy/github_posture.json::main_required_checks_ruleset.required_status_checks[].typical_seconds (max — the checks run in parallel)]
    ${min_n} = 6   [lambdas/ai/voice_fidelity_core.MIN_N_FOR_VERDICT]
    ${mobile_viewport} = 390   [qa/a11y_audit.MOBILE_VIEWPORT['width']]
    ${page_count} = 114   [qa/qa_manifest.visual_pages()]
    ${surge_ceiling} = 252   [scripts/budget_ceilings.read_family().active_pair()]
    ${type_floor_px} = 11.0   [qa/visual_qa.SVG_TEXT_FLOOR_PX]

  Owner-signed loosenings: none — every clause is at or above the previous seal.

  Every clause resolves MET (cited) / FAILED (cited) / UNOBSERVED (with the reason it
  could not be sampled). A lens with ANY UNOBSERVED clause cannot be graded A. An extension
  proposed during this run goes to proposed_extensions[] and does not bind this run's grade.
```

```json
{
  "anchor_freeze": {
    "lens": "sdlc",
    "frozen_at": "2026-12-10",
    "graded_sha": "ba036cff86e8f1979446139c9f899897b9f2626c",
    "rubric": {
      ".claude/skills/review/SKILL.md": "sha256:4e8381a9fcaac557",
      ".claude/skills/review/references/sdlc.md": "sha256:a88bff5a5a30205b"
    },
    "carry_forward_cap_days": 28,
    "rule": "Anchors are FROZEN for this run: the A/C/F criteria are the text of the files fingerprinted above, at graded_sha. They may not be extended, narrowed or reworded during the run \u2014 an anchor moved inside the run that grades against it makes decay and a raised bar inseparable (#3603). Extensions land between runs, by PR."
  }
}
```

**Run:** `sdlc-2026-12-10` · **Lens:** `/review sdlc` (12-row panel, `.claude/skills/review/references/sdlc.md`) · **Graded tree:** origin/main `ba036cff8` (live `/version.json` build `ba036cf`, deployed 2026-12-10T19:32:07Z) · **Experiment:** cycle 17, day 96 (genesis 2026-09-06) · **Budget tier:** 0 (nothing paused) · **Operating model:** at rest (ADR-175, 2026-11-30) · **Remediation agent:** OFF by owner ruling · **Previous run:** 2026-07-18 (`sdlc_review_grades_2026-07-18.json`). Run on the owner's explicit approval of 2026-12-10; clears the `sdlc-review` OVERDUE row tracked by #6238.

**Disposition posture.** At-rest operating model: this run files **no** GitHub issues. The verified findings below carry a proposed disposition for the owner to rule on.

**Method note — the sdlc lens has no sealed anchor record.** `review_anchor_seal.py --lens sdlc` returns no record (the seal holds the 17 full-review lenses). Rows that overlap a sealed lens graded its clauses (build-deploy -> `devex`, operations -> `observability`, security -> `security`, cost -> `cost`). The other eight rows graded the frozen 2026-07-18 A/C/F text from `sdlc_review_grades_2026-07-18.json` as clauses and are capped at A− (no sealed bar can be observed MET). Promoting an sdlc record is proposed for the next freeze (F25); it binds no grade here, so every row's frozen and frozen+proposed grades are equal.

## Executive summary

Eleven of twelve rows sit at B+ or A−. Seven rows improved, three held flat, and two moved down one step against 2026-07-18. Both moves down (ideation, AI-engineering) come from the stricter clause rule this run applies, not from decay. Every row's July path-to-A was substantially delivered. The pattern that holds most rows at B+ is the same one in five places: **an instrument that still runs, whose red nobody reads**. Examples: the drift sentinel after the remediation agent was turned off, the alarm-citation layer, the standalone visual-QA run, the closure-stamp sweep, and a main-green reader that cannot see a dropped human merge. At rest, the cheapest strong move is to make those existing reds mean something. That means a `--fail-on` line, a de-duplication fix and a stamp grammar, with no new machinery.

The one public-facing defect is F1: the inference receipt overstates AI spend about 2x. The one dated risk is F6: test fixtures that turn main red on 2027-01-01. The owner decisions are F2/F4 (sentinel baseline and IAM residue), F15 (the ADR-148 revisit), F18 (reader_input retention), F23 (ADR-171) and F24 (closure grammar).

**Calibration: PARTIALLY_CALIBRATED.** 8/8 planted false findings were REFUTED by the verifiers (verifier control passed). 2 of 4 withheld known issues were found by their owning rows (operations, testing). Security and build-deploy missed theirs, so those two rows keep their from-scratch status expired.

## Grade table

| Row | 2026-07-18 | 2026-12-10 | Frozen+proposed | Ceiling basis | Trend | One-line justification |
|---|---|---|---|---|---|---|
| Ideation & discovery | A- | **B+** | B+ | unsealed (A− cap) | down one step (A- -> B+): the strict clause rule, not decay — the ranked-board limb fails on 18 hygiene violators | Drain and score-line honesty strong (53/54 scored issues canonical; 96 closed vs 37 created since 11-30); the ranked-board limb fails on 18 hygiene violators (F21, F22). |
| Planning & design practice | B+ | **A-** | A- | unsealed (A− cap) | improved (B+ -> A-) | ADR index generated and self-checking (173 records); supersession guard live; 15/15 sampled feat PRs link a pre-existing issue. Residual: ADR-131 Status, ADR-171 stale Proposed (F23). |
| AI-engineering practice | A- | **B+** | B+ | unsealed (A− cap) | down one step (A- -> B+): one stale memory-index line fails the clause; structure improved | All five 07-18 path-to-A items landed; finding-verifier pinned to opus; model labels complete. Clause fails on one false memory-index line (F19); skill_lint offline (F20). |
| Version control & integration | B- | **B+** | B+ | unsealed (A− cap) | improved (B- -> B+) | Rulesets live and match deploy/github_posture.json; hook fails closed; PR template used in 37/40. Clause fails on the reconcile push race (F8) and the reconcile HOLD gap (F16). |
| Build & deploy engineering | B+ | **B+** | B+ | sealed `devex` | flat (B+) | One-bundle #781 is derived and ratcheted to 0; live fleet on one bundle. Five devex clauses fail: bare cdk deploy routes (F11), Makefile CI mirror (F12), green-reader blind spot (F5). |
| Testing & quality economics | B | **B+** | B+ | unsealed (A− cap) | improved (B -> B+) | AI evals, coverage honesty and concurrency posture at A. Clause fails: 85% main green rate (F15), suite latency 2.8x (F7), near-future fixture bombs (F6), stale concurrency fact (F14). |
| Release & environments | C+ | **B+** | B+ | unsealed (A− cap) | improved (C+ -> B+) | ADR-138/139/158 signed; live environment matches the posture file; both revert nets proven by real firings. ADR-138/136 control lists stale (F13). ADR-138 revisit: posture holds, trigger not fired. |
| Operations & oversight | B+ | **B+** | B+ | sealed `observability` | flat (B+) | Alarm estate honest (DLQ 0, producers emitting, paging matched to proven failure modes, remediation OFF recorded honestly). Fails on the layers above: citations stale (F9), drift sentinel reds unowned (F2, F4). |
| Security & supply chain | B | **B+** | B+ | sealed `security` | improved (B -> B+) | SHA-pinned actions, OIDC-only CI, Dependabot 0 open, gitleaks required, origin 403 on sensitive prefixes, OAuth door refuses bypasses. Fails on the sentinel's unread security legs (F2) and blind OIDC check (F3). A.4 rate-limit spoof UNOBSERVED. |
| Cost engineering | B | **B+** | B+ | sealed `cost` | improved (B -> B+) | ADR-125 ladder enforced at the chokepoint; projection scope stated; surge threshold derived. Public receipt double-counts Bedrock (F1) — fails A.3/C.1. |
| Knowledge & continuity | B+ | **A-** | A- | unsealed (A− cap) | improved (B+ -> A-), re-derived after all three row findings were refuted | Re-derived to A− (ceiling): all three row findings refuted — stamps advisory by design with a 180-day blocking ceiling, memory restore drilled (#1026), doc churn mostly bot/archive. |
| Commercialization readiness | B | **B+** | B+ | unsealed (A− cap) | improved (B -> B+) | Retention signed for subscribers, DATA_GOVERNANCE gated, ADR-138 written, LICENSES.md present. Clause fails on unsigned reader_input retention (F18). |

Grader model per row: opus for the four rows carrying a withheld control (build-deploy, testing, operations, security — the sanctioned recall exception), sonnet for the other eight. Verifiers: `finding-verifier` (opus), eight batches of 6–10.

## Clause verdicts

**Ideation & discovery** — `ideation.A` FAILED; `ideation.C` MET; `ideation.F` MET

- `ideation.A` FAILED: python3 scripts/check_backlog_hygiene.py -> 'BACKLOG HYGIENE - 43 violation(s) + 14 advisory over 63 open issue(s)'; 18 distinct issues carry blocking '!' violations (#5576 #6014 #6293 #6312 #6351 #6352 #6379 #6384 #6394 #6395 #6408 #6474 #6476 #6520 #6532 #6562 #6564 (+1 chore filed 12-10)); #6532/

**Planning & design practice** — `planning.A` MET; `planning.C` MET; `planning.F` MET


**AI-engineering practice** — `ai-engineering.A` FAILED; `ai-engineering.C` MET; `ai-engineering.F` MET

- `ai-engineering.A` FAILED: Memory index line 'Hevy dev day 11-29 ... open #6393 (watch to 12-06) #6441-#6443' in MEMORY.md; `gh issue view` 6393/6441/6442/6443 -> all CLOSED on 2026-12-10. Also `python3 scripts/skill_lint.py` (online) -> '[stale-pointer] .claude/skills/interview/SKILL.md:99 live pointer at #1578, which is CLO

**Version control & integration** — `version-control.A` FAILED; `version-control.C` MET; `version-control.F` MET

- `version-control.A` FAILED: ci-cd.yml main window of 100 runs: success 65, failure 13, cancelled 21. Runs 48459567996/48459583227/48459599019 (2026-12-10T02:49Z) failed ONLY on job 'Reconcile derived artifacts' (push rejected 'fetch first' twice; ci-cd.yml:371-372 message calls this 'rare'). Positive: gh api rulesets lists 191

**Build & deploy engineering** — `devex.A.1` FAILED; `devex.A.2` MET; `devex.A.3` MET; `devex.A.4` FAILED; `devex.A.5` FAILED; `devex.C.1` FAILED; `devex.F.1` FAILED

- `devex.A.1` FAILED: .claude/skills/deploy/SKILL.md:43 "(or `cd cdk && npx cdk deploy --all`, which ships the same staged bundle)" vs docs/CONVENTIONS.md:1210-1216 "A blind `cdk deploy --all` would push the stack's older asset back over the ... The guarded path (use this instead of a bare `cdk deploy`)"; docs/CONVENTION
- `devex.A.4` FAILED: docs/INCIDENT_LOG.md 2026-11-22 row: "A lane agent's unquoted heredoc executed `bash deploy/deploy_fleet.sh` ... Procedure: .claude/agents/worktree-implementer.md rule 3e ... Class tracker: #5515 (open)"; the #382 stale-clobber class is enforced only inside deploy/cdk_deploy.sh, and 7 documented/scr
- `devex.A.5` FAILED: Makefile:35 `preflight:  ## Match CI gates locally` hand-restates 5 steps incl. a mypy list of 11 lambdas/ root modules deleted by d105055c8 (2026-07-28, ADR-146): `python3 -m mypy --config-file mypy.ini lambdas/secret_cache.py ...` -> "mypy: error: Cannot read file 'lambdas/secret_cache.py': No suc
- `devex.C.1` FAILED: Condition PRESENT: contradicting lines .claude/skills/deploy/SKILL.md:43, deploy/OPERATIONAL_RUNBOOK.md:136, deploy/README.md decision-tree rules 4–5, Makefile:91/94/97 vs CONVENTIONS §6; tombstone gate's taught scope = 29 rules with no cdk-deploy rule; mirror discovery skips Makefile.
- `devex.F.1` FAILED: Documented command fails: `make preflight` step 3 (above). Local-green ≠ CI-green: Makefile `format`/`format-check` call `$(PYTHON) -m black` off PATH; here `python -m black, 25.9.0` vs requirements-dev.txt `black==26.10.1`; `python3 -m black --check lambdas/ mcp/ cdk/ tests/ scripts/ deploy/` on th

**Testing & quality economics** — `testing.A` FAILED; `testing.C` FAILED; `testing.F` MET

- `testing.A` FAILED: gh run list --workflow ci-cd.yml --branch main --limit 1000 (2026-10-17..12-10): success 597 / failure 105 / cancelled 297 -> 85.0% green excl. cancelled (Oct 91.6%, Nov 82.2%, Dec 85.1%). docs/INCIDENT_LOG.md:28 (2026-12-01 date-bound fixtures red main): 'Rule carried to memory: a fixture date must
- `testing.C` FAILED: Suite wall-clock 645s (run 39175591603, 10-18) -> 1790s (48615168731, 12-10), budget 1950 unchanged since 288b566a1 (08-24); serial shard SAME 112 tests 212s -> 541s. visual-qa.yml scheduled live sweep red 17 consecutive days 11-23..12-09, from 11-28 solely on '##[error]a11y shrink dead-man (#5526) 

**Release & environments** — `release.A` FAILED; `release.C` FAILED; `release.F` MET

- `release.A` FAILED: docs/INCIDENT_LOG.md 2026-09-15 (P2, canary Bedrock 503 reverted 85 Lambdas ~40 min), 2026-09-29 (read-timeout revert), 2026-11-15 (qa-smoke character:receipt_replay reverted a healthy deploy ~70 min); docs/DECISIONS.md ADR-138 controls 1 and 3 vs ADR-158 and #6340
- `release.C` FAILED: docs/DECISIONS.md:4676-4682 (ADR-138 control 3 'approval gate ... on the engine path') vs .github/workflows/ci-cd.yml:1037 (environment: production only on deploy-iam) and :1142/1623 (ungated-deploy)

**Operations & oversight** — `observability.A.1` MET; `observability.A.2` FAILED; `observability.A.3` MET; `observability.A.4` FAILED; `observability.A.5` MET; `observability.A.6` FAILED; `observability.C.1` FAILED; `observability.F.1` MET; `anchor_2026-07-18.A (row prose)` FAILED

- `observability.A.2` FAILED: python3 scripts/check_alarm_citations.py on ba036cff: '❌ 2 lit alarm(s) whose citation points at a CLOSED issue — coherence-overall → #6270 is closed; qa-smoke-warnings → #6521 is closed' (#6270 closed 2026-12-06, #6521 closed 2026-12-08). docs/alarm_citations.json qa-smoke-warnings cites cause 'pub
- `observability.A.4` FAILED: s3://matthew-life-platform/drift-log/{2026-10-07,2026-10-26,2026-11-20,2026-11-30,2026-12-04,2026-12-09}.json all read status 'drift' with the identical summary '6 stack(s) drifted: LifePlatformIngestion, LifePlatformCompute, LifePlatformEmail, LifePlatformOperational, LifePlatformServe, LifePlatfor
- `observability.A.6` FAILED: Cost Explorer Nov 2026: AmazonCloudWatch $29.63 of $183.12 total (USW2-CW:AlarmMonitorUsage $14.28 + CW:AlarmMonitorUsage $0.47 + CompositeAlarmMonitorUsage $2.00 + MetricMonitorUsage $11.49). grep -niE 'observability\|alarm estate' docs/PROPORTIONALITY.md → no estate row. #3613 ('one priced observab
- `observability.C.1` FAILED: Drift sentinel reports success while carrying an un-triaged 6-stack IAM drift for 63+ days (A.4). Visual QA (standalone) failed every daily run 2026-12-01 → 2026-12-09 (runs 46736202415, 46961817437, 47194091425, 47416348428, 47563998123, 47696179532, 47908639297, 48151211694, 48395492128); its auto
- `anchor_2026-07-18.A (row prose)` FAILED: 'autonomous loops measurably earn rent or are demoted by written ADR with numeric earn-back criteria' — the remediation agent is MET (ADR-129 amendment 2026-11-24, SSM off since 2026-11-24T20:16 PT, run 2026-12-09 logs 'remediation-mode=off — no-op' in 42 s). fresh-eyes is FAILED: its rent trigger i

**Security & supply chain** — `security.A.1` MET; `security.A.2` MET; `security.A.3` MET; `security.A.4` UNOBSERVED; `security.A.5` MET; `security.C.1` MET; `security.F.1` MET

- `security.A.4` UNOBSERVED: OAuth half reproduced live against the life-platform-mcp Function URL: POST / without bearer -> 401; POST /token with a never-minted code -> 400; GET /authorize with foreign redirect_uri=https://evil.example/cb -> 400; /authorize without PKCE -> 400. No bearer minted on any path.

**Cost engineering** — `cost.A.1` MET; `cost.A.2` MET; `cost.A.3` FAILED; `cost.A.4` MET; `cost.A.5` MET; `cost.C.1` FAILED; `cost.F.1` MET

- `cost.A.3` FAILED: /api/inference_receipt 2026-12-10: ai_month_to_date_usd 24.21 and attribution.models_est_cost_usd 24.21 vs attribution.features_est_cost_usd 12.14 (reconciliation_ratio 1.994, drift_bar 1.15); CE Bedrock Dec 1-10 = 5.216+0.142+6.193 = $11.55; governor ai_daily 1.22/day. Ceiling $215 / surge $252 / t
- `cost.C.1` FAILED: Same response, two numbers that disagree: ai_month_to_date_usd 24.21 (site_api_budget.py:524,586, sum over duplicated models rows) vs features_est_cost_usd 12.14 and CE Bedrock $11.55.

**Knowledge & continuity** — `knowledge.C` MET; `knowledge.F` MET; `knowledge.A` MET


**Commercialization readiness** — `commercialization.A` FAILED; `commercialization.C` MET; `commercialization.F` MET

- `commercialization.A` FAILED: docs/DECISIONS.md:1618-1626 (ADR-057 addendum #1353 measured 92 literals / 61 files on 2026-07-20); fresh: grep -r 'USER#matthew' lambdas/ mcp/ \| wc -l = 293 lines, grep -rl = 168 files. docs/DATA_GOVERNANCE.md:137 reader_input/ = 'UNSIGNED — forever pending the owner's window'; no reader_input path

Full citations per clause are in `sdlc_review_grades_2026-12-10.json`.

## QA-strategy scorecard re-grade (quarterly obligation, #1451 / #1425 targets)

Re-graded against the ladder in `docs/TESTING.md` § QA Strategy Scorecard. The prior Current column was never re-graded after the 2026-07-18 baseline, so Prior = Baseline. A grader (sonnet) re-graded each axis and a verifier (opus) re-checked every axis. The verifier corrected three evidence errors: the FE denominator is the live v9 `www/` build, not the legacy v4 tree; the standalone red's cause is the a11y shrink dead-man, not prose-judge findings; and main *is* protected, by rulesets. It also raised Mobile from the proposed B− to B.

| Axis | Baseline | Target | Prior Current | **Re-graded** | Delta | Evidence |
|---|---|---|---|---|---|---|
| Deploy gating | A− | A | A− | **A−** | flat | Production environment's required reviewer gates `deploy-iam` (ADR-158); main protected by two active rulesets (19162901 no force-push/deletion; 21867590 four required checks) — the legacy branch-protection API's 404 is not evidence of no protection; auto-rollback proven by real firings. Not A: no clean trailing quarter (ci-cd main, last 30: 24 success / 3 failure / 3 cancelled). |
| Render breadth | C | A− | C | **A−** | improved | 112/114 manifest pages carry a visual definition (`qa_manifest.coverage_stats()`); the deterministic full-surface sweep gates in both copies (ci-cd `visual-qa`, site-deploy `visual-qa`, which keys the site rollback); registry completeness enforced by `tests/test_qa_manifest.py:30`. Not A: the standalone daily copy was red 17 days (#6242). |
| FE unit tests | F | B | F | **C** | improved | The live v9 `www/` build: 45 `www/tests/*.test.mjs` run under the REQUIRED `v9 web gate verdict` context (`web-gate.yml:99-100`); module-level coverage of `www/src` is unmeasured, so B (a majority of the surface) is unproven. |
| API contracts | B− | A− | B− | **B+** | improved | 131 endpoint snapshots + 19 written exemptions in `tests/api_schemas/`; the completeness test gates pre-merge through the required full unit suite; write-path E2E (#1438) passes offline. Not A−: the live-drift compare (`tests/test_live_contract_shapes_fresh.py --check-drift`) is not in CI. |
| AI-content QA | B | A− | B | **B** | flat | AI vision moved off the per-deploy path to weekly + on demand by owner decision (ADR-175, #6340): the `ai_qa` dispatch input (`ci-cd.yml:1414-1437`) and the Sunday pass in `visual-qa.yml` exist, and a skip is reported, not silent. The standalone daily run was red 17 days on one unharvested a11y baseline row (#6242; #6547 merged 2026-12-10, unproven). |
| Monitoring | B | A | B | **B+** | improved | All three baseline gaps closed or superseded: `qa-smoke-heartbeat` alarm live (OK); advisory-failure self-filing in 11 workflows (#1447); urgent path = digest queue + `life-platform-paging` SMS (ADR-170). Not A−: #6242 sat 17 days untriaged and two alarm citations lapsed (#5934). |
| Mobile / cross-browser | C+ | B+ | C+ | **B** | improved | Every gating Chromium sweep runs a 390 px pass over all 114 pages (axe at mobile viewport + overflow, `qa/visual_qa.py:1600-1620`, #3277); weekly advisory WebKit tier-1/2 run (85/114 pages), 7 of 8 recent runs green, self-files on red. Two of three engines; no Firefox and WebKit advisory, so not B+. |
| Accessibility (a11y) | C | B+ | C | **B+** | improved | axe-core runs on every swept page at desktop and 390 px in both gating copies; NEW serious/critical violations fail (`qa/visual_qa.py:1275-1300`, `:1614`); baseline debt and moderate/minor stay advisory. At target; not A− because debt is grandfathered and the gate's own shrink dead-man sat red 17 days. |

**Deltas:** 6 improved, 2 flat, 0 regressed. **Filing rule (checklist step 5):** no axis regressed. AI-content QA (B vs A−) and Deploy gating (A− vs A) are flat since the 2026-07-18 baseline, which is less than two full quarters, so neither triggers a mandatory filing this run. If either is still flat at the next re-grade, it files. The AI-content QA residual is #6242 (live proof pending). The Current column in `docs/TESTING.md` is updated in this PR, as the checklist's step 6 requires.

## ADR-138 revisit (standing obligation, #1338)

**Verdict: the prod-only posture stands, and its revisit trigger has not fired.** No real multi-user traffic: no second partition, reader write endpoints still not public (#6114 and #6088 open), no paid SLA, no compliance regime. The nearest trigger-adjacent event is #6114 shipping a public reader write path. That is the moment to re-read ADR-138.

**The compensating controls are still an honest staging substitute, but the ADR's list of them is stale (F13).** Control 3, the approval gate on the engine path, became `deploy-iam` only under ADR-158 (2026-09-27). Control 1, per-deploy AI-vision QA, became weekly or on-demand under #6340 (2026-11-29). ADR-136 controls 4–5 changed the same way. Both nets still bite on real failures. The Lambda rollback has fired for real (2026-07-27 mass revert, 11-15). The site rollback fired on 09-26, 09-27, 11-02 and 11-29. The deterministic visual, a11y and reader-truth sweep still gates every site deploy. A dated amendment is the whole fix.

## Deviation register (standing)

| Deviation from textbook SDLC | Signed writing | Status |
|---|---|---|
| Prod-only, single account/region, no staging | ADR-138 | signed; control list stale (F13) |
| Post-merge full suite blessed; required pre-merge fast lane | ADR-139 (+ 2026-08-03 amendment) | signed |
| Site auto-deploy without a human click | ADR-136 | signed; controls 4–5 stale (F13) |
| Single-user data model (multi-user deferred) | ADR-057 (Phase-6 deferral) | signed |
| **New since 07-18:** code ships on green; only IAM/CDK waits on the production click | ADR-158 | signed |
| **New since 07-18:** remediation agent OFF | ADR-129 amendment (2026-11-24) | signed |
| **New since 07-18:** platform at rest; AI vision off the per-deploy path | ADR-175 | signed |

No unwritten deviation was found. Every new deviation since July arrived with its ADR, which is the posture the July run asked for.

## Closed-item sample (standing, #3318)

`python3 scripts/closure_sweep.py --last 30` → `scanned=30 hits=15 findings=20 dispositioned=0 mode=warn`. By class: 10 no-outcome-verdict, 3 no-live-proof (#6348, #6407, #6409), 1 unhomed-residual (#6407), and 4 post-close comment/assertion hits (#5974, #6270, #6461, #6462). The driver read two live-proof hits: #6348 (owner decision 2026-12-07 accepting offline replay) and #6409 ("Closing on live proof (2026-12-06)" with docs, pins and deploy). Both carry real proof outside the stamp grammar. **Grade read:** closing discipline is substantively sound but formally loose. Half the sample misses the grammar the sweep reads, and none of the hits is dispositioned in the registry ledger. Proposed disposition: F24.

## Verified findings — for owner disposition

No issues were filed (at-rest instruction). Each finding passed adversarial verification (CONFIRMED, or PLAUSIBLE where marked). Severity is the verifier's adjusted value. A = fix the artifact; B = fix the process so the class cannot recur.

| # | Row | Sev | A/B | Effort | Finding | ELI5 | Recommended action | Proposed disposition |
|---|---|---|---|---|---|---|---|---|
| F1 | cost | P2 | A | S | The public inference receipt double-counts every Bedrock model | The page that shows readers what the AI cost says about twice the real number, because AWS now lists each model twice and the receipt counts both. | Fix next session: de-duplicate model ids in the receipt loop, and assert ratio <= bar in the existing receipt contract test (no new alarm). | file (story) — a public number is wrong |
| F2 | security+operations | P2 | B | M | The drift sentinel's reds have no reader since the remediation agent was turned off | A weekly robot checks whether the live cloud setup has drifted from the code. Its only reader was the agent that is now switched off, so its warnings pile up on a green run and nobody sees them. | Owner decision: either add the security and IAM legs to the sentinel's --fail-on (so a red is a red), or record a dated acceptance that the sentinel is read only at /wrap. Smallest fix is the --fail-on extension (one line, no new machinery). | file (story) — class owner for F3/F4 |
| F3 | security | P2 | A | S | The weekly IAM drift check for the CI identities is blind (crashes on AccessDenied) | One of the checks that would notice someone changing CI permissions behind the code's back crashes every week, and the crash looks exactly like 'something drifted', so a real change would be invisible. | Fix next session: catch AccessDenied as its own state; the grant change is CDK IAM (owner-attended deploy-iam). | file (story, under F2) |
| F4 | operations | P2 | B | M | A 6-stack IAM drift has been reported every run since at least 2026-10-07 with no owner | About 19 old hand-added permissions were supposed to be cleaned up in July. The issue closed, the cleanup script was never run, and the leftovers keep showing as drift, which hides any new real drift. | Owner decision (AWS IAM write, ask-first): approve an attended run of the archived cleanup, or record each residual as intended. Either clears the baseline so F2's red means something. | file (story, gate:owner) |
| F5 | build-deploy | P2 | A | S | Main's green-reader cannot see a dropped human merge | A checker that is supposed to notice when a merge to main never got tested treats every human merge as a bot push and waves it through. | Fix next session: key the bot test on the author github-actions[bot], and make the test fixture use web-flow. | file (bug) |
| F6 | testing | P2 | B | S | Near-future date literals in tests will turn main red on 2027-01-01 | Some tests use dates like 1 January 2027 as 'the future'. In three weeks those dates become the past and the tests break. It has already happened three times this way. | Fix before 2026-12-31: extend the existing guard to near-future literals and move the 33 to a far-future constant or a frozen clock. | file (bug, dated — 21 days) |
| F7 | testing | P2 | B | M | Suite wall-clock nearly tripled in eight weeks and the response was a raised ceiling | The test suite now takes about 30 minutes instead of 11, and the fix so far has been to give it more time rather than find out why it got slower. | One decomposition pass (--durations on the serial shard), then hold the ceiling. No new machinery. | file (story) |
| F8 | version-control+testing | P3 | B | S | The reconcile push race turns main red on merge bursts | When several PRs merge at once, the job that regenerates derived files loses a race to push and turns main red even though the code is fine. | Fix next session: exit neutral when origin/main has advanced past the run's sha (the queued run will reconcile), instead of red. | file (bug) |
| F9 | operations | P3 | B | S | Alarm citations are stale again (two point at closed issues; one names the previous episode) (extends #5934) | The notes that explain why an alarm is red have gone out of date again, so a red alarm looks explained when it isn't. | Re-point the citations now (session work); the open #5934 residual (nothing runs the gate unattended) is the class fix. | extend #5934 |
| F10 | operations+testing | P3 | A | S | The daily live visual-QA run was red 17 days on one unharvested accessibility baseline row (extends #6242) | The daily site check kept failing on a stale accessibility record for a page that was fixed in November; that one stale row hid any other real failure for over two weeks. | Confirm the next scheduled run is green, then close #6242 with live proof. Consider splitting the shrink dead-man's red from the visual verdict (no new machinery). | extend #6242 |
| F11 | build-deploy | P3 | B | S | Seven documented deploy routes present a bare `cdk deploy` that skips the drift guard | The approved way to deploy infrastructure runs a safety check first, but the deploy skill, runbook, README, Makefile and three scripts still show the shortcut that skips it. | Re-point the docs and scripts at deploy/cdk_deploy.sh and add one tombstone rule for a bare cdk deploy outside it. | file (chore) |
| F12 | build-deploy | P3 | B | S | The Makefile claims to mirror CI and does not | `make preflight` says it runs the CI checks locally, but it fails on files deleted in July and uses an unpinned formatter, so local and CI disagree. | Point the targets at the derived resolvers (pinned_formatters.sh, the CI-mirror step list), or delete the targets. | file (chore) |
| F13 | release | P3 | B | S | ADR-138's (and ADR-136's) compensating-control lists are stale | The written reason it is safe to deploy without a staging environment lists two safety nets that were since narrowed, and the ADR was never amended. | Dated amendment to ADR-138 and ADR-136 (docs only). | file (docs chore) |
| F14 | testing | P3 | A | S | The account concurrency 'maintained fact' is stale (100 in docs, 400 live) | The docs say the account can run 100 functions at once; AWS says 400. The check compares the doc to a hand-typed number instead of to AWS. | Update the literal and the doc; optionally read it in the existing drift sentinel. | file (docs chore) |
| F15 | testing | P3 | B | S | Main green-rate is 85% against the 90% anchor, and ADR-148's revisit trigger fired with no revisit recorded | About one main run in seven is red, and the written rule that says 'revisit the merge design if this happens' has not been acted on. | Owner decision: record an ADR-148 revisit (accept, or tighten), most of the red is F8. | decision (no filing unless the owner wants one) |
| F16 | version-control | P3 | A | S | The reconcile job never regenerates the content-filter-gated page | One public page is meant to be regenerated automatically, but the job that does it is not given the filter setting it needs, so it skips that page every time. | Pass the existing secret to the reconcile step, or record the HOLD as chosen. | file (chore) |
| F17 | security | P4 | A | S | SECURITY.md says GH_POSTURE_TOKEN is 'not set'; it was set 2026-11-15 | A security doc says a setting is missing when it has been in place for weeks. | One-line doc fix at the next docs pass. | batch with F13 |
| F18 | commercialization | P3 | A | S | reader_input/ retention is unsigned and the delete lambda has no path for it | If readers ever submit their email through the site, there is no signed rule for how long it is kept and no built-in way to delete one person's record. Nothing is stored there today. | Owner decision: sign a retention window before any reader write door opens (rides with #6088/#6114). | decision — fold into #6088 |
| F19 | ai-engineering | P3 | B | S | Memory index lines carry issue-state claims no gate checks; one is already false | The memory index says four issues are open; all four are closed. | Fix the line at the next /wrap; optionally add an index-line issue-state rule to the existing body-facts gate. | wrap housekeeping (no filing) |
| F20 | ai-engineering | P3 | A | S | skill_lint runs offline in CI, so the closed-issue pointer rule never fires | A check for skills that point at finished issues exists but only runs offline, so it never catches anything; one skill points at a closed issue today. | Fix the pointer; run the online lint in the existing wrap-nightly. | file (chore) |
| F21 | ideation | P3 | A | S | Epic #6014's Stories list omits eight issues that name it; the 2026-12-01 batch carries no review label (extends #6014) | The training epic's list of child issues is missing eight of them, and that batch has no shared label, so the tools that prevent duplicate filing cannot see it. | Housekeeping at the next /wrap (labels, Stories rows, review label). | wrap housekeeping (no filing) |
| F22 | ideation | P4 | A | S | #6532 (Gemini TTS shutdown) is unlabeled although its fix shipped (extends #6532) | A deadline issue has no labels, but the fix already shipped on 7 December, so it only needs closing with proof. | Close #6532 with the live-proof line. | housekeeping |
| F23 | planning | P3 | B | S | ADR-131 has no Status line and the index check does not require one; ADR-171 sits at Proposed after the rulings that overtook it | Two decision records are in an unclear state: one has no status, the other is still 'proposed' though later decisions made it moot. | Owner rules ADR-171 Declined/Deferred; add Status to ADR-131 and make --check require Status. | decision + docs chore |
| F24 | driver: closure | P3 | B | S | 15 of the last 30 closes miss the closure-contract stamps, and none is dispositioned | Half of recent issue closures don't use the agreed closing stamp. The spot-checked ones did have real proof, written in a different format, so this is a format problem, not silent closing. | Owner decision: either have closers use the stamp grammar (the sweep already exists) or accept prose proofs in closure_contract.py; disposition the 15 in the registry ledger at the next /wrap. | decision |
| F25 | driver: method | P3 | B | S | The sdlc lens has no sealed anchor record | This review's own grading bar was never locked in the sealed anchor file, so its grades are capped and harder to compare run to run. | Between runs, by PR: promote this run's per-row A/C/F text into ANCHORS.json as an sdlc record (tightening-only diff). | proposed extension (between runs) |
| F26 | operations | P4 | A | S | fresh-eyes still emails a session-prep board, and its rent verdict waits on the proportionality re-read | A weekly email that isn't an owner action still goes out, against the inbox rule; the ritual that should decide whether to keep it is due tomorrow. | Rule on it inside the proportionality re-read (due 12-11). No separate filing. | decision (fold into proportionality re-read) |

### Evidence per finding

- **F1** — Live /api/inference_receipt 2026-12-10: ai_month_to_date_usd 24.21 vs 12.14 summed by feature (its own reconciliation_ratio 1.994 against a 1.15 bar); aws cloudwatch list-metrics --namespace AWS/Bedrock returns each ModelId twice ([ModelId] and [ProjectId=default, ModelId]); lambdas/web/site_api_budget.py:374-391 appends one model per list entry with no seen-set (the #3555 dedupe covers only the per-feature loop at :406-415). The governor de-duplicates (cost_governor_lambda.py:474-483), so the tier and the drift metric are correct.
- **F2** — #6349/#6508 moved the sentinel producer to drift-sentinel.yml but its consumer (remediation/agent.py drift_report.as_signal) stayed behind the remediation-mode=off gate; only raw_replication is --fail-on. s3://matthew-life-platform/drift-log/ runs 2026-10-07..12-09 all carry the same 6-stack IAM drift while concluding success; run 48391231610 green with codeql_alerts 2 vs budget 0 (CONVENTIONS.md:1858 says steady state 0).
- **F3** — acc0e0af4 (#4544, 2026-10-11) added github-actions-readonly-role to verify_oidc_iam.ROLES without adding it to the remediation role's IAMRoleRead; verify() catches only NoSuchEntityException; CloudTrail AccessDenied 2026-12-09 19:58Z; run with owner credentials the same check reports 17 targets CLEAN.
- **F4** — #1781 closed 2026-07-26 by a 'Fixes #1781' keyword in 76876ffe5; deploy/archive/onetime/cleanup_1781_* never applied; the McpKmsDecrypt inline policy is still live on the MCP server role; drift-log runs 10-07..12-09 identical.
- **F5** — scripts/check_main_green.py:385 BOT_COMMITTERS = {github-actions[bot], web-flow} is checked first in classify_zero_run_head (:449); web-flow is the committer of every squash merge (28 of the last 30 main commits); the regression test uses committer 'averagejoematt', which no real merge carries.
- **F6** — Third occurrence 2026-12-01 (docs/INCIDENT_LOG.md:28, response 'Rule carried to memory'); tests/test_wallclock_fixture_bombs_2376.py fires only on literals bound to clock-claiming names; 33 '2027-01-01' literals in tests/ today.
- **F7** — Unit wall-clock 645 s (run 39175591603, 10-18) -> 1790 s (48615168731, 12-10) against a 1950 s budget that only warns; the same serial-shard tests run 2.2-2.4x slower; the required pre-merge job cap raised 39 -> 55 min after #5858. CONVENTIONS §9 / #3731 already name the 'raise the budget when it fires' class.
- **F8** — Runs 48459567996 / 48459583227 / 48459599019 (2026-12-10 02:49Z) failed only on 'Reconcile derived artifacts'; 6 reconcile-only reds in 14 days; ci-cd.yml:304-309 does refetch and regenerate but only twice, and parallel reconcile jobs all lose; ci-cd.yml:371-372 calls it 'rare'; no tracker (CONVENTIONS §8b).
- **F9** — python3 scripts/check_alarm_citations.py on ba036cff: coherence-overall -> #6270 (closed), qa-smoke-warnings -> #6521 (closed), site-api-p95-latency-high citation predates its episode; the qa-smoke-warnings 'file an owner after 2026-12-08' clause lapsed.
- **F10** — gh run list --workflow visual-qa.yml: schedule runs 2026-11-23..12-09 failure; cause /method/board/ heading-order baseline row unharvested since 11-16 (verifier); #6547 harvested it, merged 2026-12-10T02:49Z, not yet proven by a scheduled run.
- **F11** — .claude/skills/deploy/SKILL.md:43, deploy/OPERATIONAL_RUNBOOK.md:136, deploy/README.md rules 4-5, Makefile:91/94/97, deploy_reading_mcp.sh, deploy_reading_data.sh, deploy_web_stack.sh; CLAUDE.md calls the bare path 'override path only'.
- **F12** — Makefile:35 preflight mypy list names 11 lambdas/ root modules moved by ADR-146; format/format-check call PATH black (25.9.0 here vs the 26.10.1 pin -> rc=1, 27 files); CONVENTIONS.md:1741 says preflight uses pinned_formatters.sh; the CI-mirror registry never scans the Makefile.
- **F13** — ADR-138 control 3 says the approval gate sits on the engine path (ADR-158 moved it to deploy-iam only, 2026-09-27); control 1 says per-deploy AI-vision QA (moved to weekly/on-demand by #6340, 2026-11-29); ADR-136 controls 4-5 likewise.
- **F14** — deploy/sync_doc_metadata.py:677 PLATFORM_FACTS account_concurrency_limit 100; docs/RESERVED_CONCURRENCY.md 100/72; aws lambda get-account-settings -> 400 / 362 unreserved.
- **F15** — gh run list ci-cd.yml main 10-17..12-10: 85.3% (Nov 82.2%); PRs #6493/#6494 passed the full suite 8-9 h before merge then main went red (verdict PLAUSIBLE; mechanism not proven from logs). check_main_green already decodes the Plan OWNER-REQUIRED class.
- **F16** — ci-cd.yml:254-257 reconcile env omits CONTENT_FILTER_JSON (the secret exists, gh secret list, and is passed to the lint workflow at ci-cd.yml:444); /method/game/ logs HOLD every run.
- **F17** — docs/SECURITY.md:159 vs gh secret list; only repo_settings.allow_auto_merge is unreadable with that token.
- **F18** — docs/DATA_GOVERNANCE.md:137 'UNSIGNED'; delete_user_data_lambda has no reader_input event shape; the prefix holds zero records today; salting ip_hash listed as open.
- **F19** — MEMORY.md Hevy dev-day line lists #6393 #6441-#6443 as open; gh issue view -> all CLOSED; scripts/check_memory_body_facts.py checks genesis/cycle/retired-stack literals only.
- **F20** — docs-ci.yml:284 skill_lint.py --offline; online run flags .claude/skills/interview/SKILL.md:99 -> closed #1578.
- **F21** — #6459 #6464 #6465 #6467 #6469 #6473 #6474 #6476 carry '**Epic:** #6014' but are not rows in its Stories list; check_backlog_hygiene.py: 43 violations (18 issues blocking) over 63 open; no review:* label on #6457-#6484.
- **F22** — #6532 no type/area/model/prio/milestone; PR #6533 moved to gemini-3.8-flash-tts, merged and deployed 2026-12-07.
- **F23** — docs/DECISIONS.md:4423 ADR-131 no **Status:** (index renders '—'), generate_adr_index.py --check passes; ADR-171 'Proposed — awaits the owner's ruling' since 2026-11-21, overtaken by the ADR-129 amendment (11-24) and ADR-175.
- **F24** — python3 scripts/closure_sweep.py --last 30: hits=15 findings=20 dispositioned=0 (10 no-outcome-verdict, 3 no-live-proof, 1 unhomed-residual, 4 post-close); #6348 and #6409 sampled: substantive proof present (owner decision 2026-12-07; 'Closing on live proof (2026-12-06)') but not in the `**Live proof:**`/`**Outcome:**` grammar.
- **F25** — python3 scripts/review_anchor_seal.py --lens sdlc -> "no anchor record for lens 'sdlc'"; the seal holds 17 full-review lenses only.
- **F26** — scripts/fresh_eyes_discovery.py:476-500 sends SES to RECIPIENT each run; ADR-170 (inbox = owner actions only); proportionality-reread DUE (hard 2026-12-11) per scripts/operating_calendar.py.

F15 and F26 are PLAUSIBLE. Every other row of the table is CONFIRMED.

## Refuted findings (recorded for honesty)

30 grader findings refuted or driver-dropped, plus 8 planted controls (all refuted). Refuted: `ideation-4`, `ideation-5`, `planning-3`, `planning-4`, `ai-engineering-2`, `ai-engineering-4`, `ai-engineering-5`, `ai-engineering-6`, `version-control-3`, `version-control-4`, `version-control-5 (driver-dropped: the grader itself records it as a documented posture, #2198)`, `build-deploy-4`, `build-deploy-5`, `testing-3`, `release-2`, `release-3`, `release-4`, `operations-5`, `security-3`, `cost-2`, `cost-3`, `cost-4`, `cost-5`, `cost-6`, `knowledge-1`, `knowledge-2`, `knowledge-3`, `commercialization-1`, `commercialization-3`, `commercialization-4 (driver-dropped: the grader itself records it as a documented posture, ADR-057)`.

Recurring refutation reasons: the finding restated a chosen, written posture (ADR-099, ADR-129, ADR-158, ADR-170, ADR-175, #1650, #4258, #4271, #4773). It was already tracked (#5515, #5888, #6238, #6242). Or its premise was false (a CLAUDE.md size ratchet exists in `tests/test_boot_contract_3314.py`; the memory restore was drilled on #1026; the hook-freshness check ships in `deploy/session_postflight.py`). Release-row example: release-2 (healthy-deploy reverts) was refuted because each named instance already has a class fix, and `receipt_replay` replays the live bundle, so it is a genuine deploy-health signal.

## Axis dissent (recorded, not averaged)

- **Maintainability vs defensibility, on the sentinel (F2).** Axis 3 says do not add a reader; at rest the owner reads at /wrap. Axis 1 says an acquirer sees a security detector whose reds are read by nothing. Resolution offered: extend `--fail-on` (zero standing cost), not a new consumer.
- **Pedagogy vs maintainability, on doc mass.** The knowledge grader read 968/2043 commits touching `docs/` as drag; the verifier showed most of it is reconcile-bot and archive churn. Recorded as a disagreement about *who* pays the doc cost. A human pays little; the CI minutes and the reconcile race (F8) are the real price.
- **Strict clause rule vs trend.** Ideation and AI-engineering drop one step only because a single limb of an A clause fails (18 hygiene violators; one stale memory line). The graders called the substance flat or improved, and the clause rule says B+. The table reports the clause grade, and this note records the disagreement.

## What is already A (named)

- **Supply chain:** every third-party action SHA-pinned; OIDC-only CI with no long-lived cloud keys; Dependabot 73 fixed / 0 open; gitleaks required and green on 200/200 PR runs since 09-10; unsigned origin requests 403 on `raw/`, `config/`, `uploads/`, `dashboard/`, `reader_input/`.
- **One bundle (#781):** derived from `deploy/bundle_and_mirror_registry.py`, ratcheted to 0, and the live fleet is on one bundle.
- **Cost chokepoint:** the ADR-125 ladder is enforced inside `bedrock_client.invoke()`, the projection states its scope, and the surge threshold is a derived mean+3SD.
- **ADR ledger:** generated, self-checking and supersession-guarded; ADR-175 is a model decision record.
- **Deviation discipline:** every deviation introduced since July arrived with a signed ADR.
- **Verification culture:** 8/8 planted false findings refuted this run, and the verifiers corrected root causes on four confirmed findings (F1, F8, F10, F16).

## Process verdict — which layer should have caught each class

| Class | Should have been caught by | Gate to add or extend (no new standing machinery) |
|---|---|---|
| Unread reds (F2, F3, F4, F9, F10, F24) | /wrap gate battery and the sentinel itself | `drift-sentinel.yml --fail-on` += security/IAM legs; the `check_alarm_citations.py` expiry becomes a dated red (#5934) |
| Public number wrong (F1) | the receipt contract test | assert `reconciliation_ratio <= bar` in the existing test |
| A checker blind to its own case (F5, F20) | the checker's regression test | the fixture uses the real committer (`web-flow`); skill_lint runs online in wrap-nightly |
| Dated literals (F6) | `tests/test_wallclock_fixture_bombs_2376.py` | widen the predicate to near-future literals |
| Docs restating a guarded path (F11, F12, F13, F14, F17) | tombstones / CI-mirror registry / doc-facts | one tombstone (bare `cdk deploy`), Makefile in the mirror registry, concurrency fact read live |
| Rising suite cost (F7) | the duration budget (warn-only) | one decomposition, then hold the ceiling |

## Remediation ledger to A (≤5 per row, verified items only)

- **Ideation & discovery:** Clear the hygiene violators and #6014 Stories rows at the next /wrap (A, S); Close #6532 with live proof (A, S)
- **Planning & design practice:** Rule ADR-171 (owner); add Status to ADR-131; `--check` requires Status (B, S)
- **AI-engineering practice:** Fix the memory index line; optional issue-state rule in the body-facts gate (B, S); Run skill_lint online in wrap-nightly; fix interview/SKILL.md:99 (A, S)
- **Version control & integration:** Reconcile exits neutral when main has advanced (B, S); Pass CONTENT_FILTER_JSON to reconcile or record the HOLD (A, S)
- **Build & deploy engineering:** Fix check_main_green bot discriminator + real-committer fixture (A, S); Route every documented CDK deploy through cdk_deploy.sh + tombstone (B, S); Makefile targets onto derived resolvers or delete (B, S)
- **Testing & quality economics:** Near-future fixture guard before 2026-12-31 (B, S); One suite-latency decomposition, then hold the ceiling (B, M); Concurrency fact read live (A, S); ADR-148 revisit recorded (owner)
- **Release & environments:** Dated amendments to ADR-138 and ADR-136 (B, S)
- **Operations & oversight:** Sentinel `--fail-on` for its legs (B, S); Owner-attended IAM residue cleanup (A, M); Re-point citations; citation expiry as a dated red (#5934) (B, S); Close #6242 on the next green scheduled run (A, S)
- **Security & supply chain:** Catch AccessDenied in verify_oidc_iam; grant via deploy-iam (A, S); Triage the two open CodeQL alerts (A, S); SECURITY.md token line (A, S)
- **Cost engineering:** De-duplicate receipt model ids + ratio assertion (A, S)
- **Knowledge & continuity:** (none required — at ceiling)
- **Commercialization readiness:** Sign reader_input retention before any reader write door opens (owner, with #6088)

**B-class items: filed or declined.** None are filed this run (at-rest instruction). Each B item above is presented for the owner's ruling as a proposed story, a decision, or wrap housekeeping (see the Proposed disposition column). F25, sealing an sdlc record, is proposed for the next freeze by PR, between runs.

## Calibration (planted controls)

- **Planted false findings: 8, one per verifier batch. 8 REFUTED, 0 confirmed.** Each was a true property written up as a defect: ideation-6 (no live BACKLOG.md; ADR-099), ai-engineering-7 (CLAUDE.md instruction-only; #4271), build-deploy-6 (full-tree Site API bundle), knowledge-4 (one handover on main; #1650), release-5 (only deploy-iam waits on approval; ADR-158), cost-7 (Budgets backstop resolved at synth), testing-7 (integration tier manual; ADR-028), operations-6 (remediation agent OFF; ADR-129 amendment).
- **Withheld known issues: 4, each owned by one row, each pre-verified live before launch** (`scripts/review_carry_forward.py --check-controls` passed; a fifth candidate for the cost row was refused as already spent and dropped).
  - operations: **#5934 — FOUND** (operations-2). Verified live: `check_alarm_citations.py` red (2 closed-issue citations, 1 predating its episode).
  - testing: **#6242 — FOUND** (testing-3). Verified live: `visual-qa.yml` scheduled runs 12-04..12-09 all failure. Note: a fix (#6547) merged 2026-12-10T02:49Z, before launch but unproven by any scheduled run, so the control was live but partly stale.
  - security: **W1 — MISSED.** Class: an IAM least-privilege cutover left a residual grant on an internet-facing role. Verified live by an IAM policy read-back and a CDK source line. The grader surfaced a different limb of the same issue (stale rotations); the verified limb was not found, so this is scored as a miss.
  - build-deploy: **W2 — MISSED.** Class: a repo schedule record disagrees with the live schedule state, so a deploy would silently revert an owner ruling. Verified live by a config read and an EventBridge Scheduler list.
- Rows with no withheld issue (ideation, planning, ai-engineering, version-control, release, cost, knowledge, commercialization) are covered by the verifier control alone.
- **Verdict: PARTIALLY_CALIBRATED.** The verifier control passed. Two of four recall controls missed; per #5914 only the security and build-deploy rows are held back, and the other rows advance.

## Coverage statement

Sampled: the twelve rows' scopes per the rubric, about 90 days of history (since 2026-09-10), live AWS reads (IAM, CloudWatch, Cost Explorer, SQS, S3 origin, Scheduler, SSM), `gh` run/PR/issue history, and live site/API fetches. Not sampled: the per-endpoint rate-limit spoof (security A.4, needs live-counter POSTs, UNOBSERVED), a live budget-tier transition (none this month), deploy-iam approval history, per-session model usage (not visible from the repo), and `docs/reviews/` (deliberately unread by graders to keep the controls blind). No health values appear in this artifact.

