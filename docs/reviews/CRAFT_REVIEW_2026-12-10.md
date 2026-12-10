# Craft Review — 2026-12-10 (at rest; Sonnet panel + Opus Principal, Opus verification)

> **Status:** log · **Owner:** Matthew · **Run:** `craft-2026-12-10-at-rest` · **Grades:** [`craft_grades_2026-12-10.json`](craft_grades_2026-12-10.json) · **Previous:** [`CRAFT_REVIEW_2026-10-13.md`](CRAFT_REVIEW_2026-10-13.md) · Refs #6238

> **What these grades are (ER-05).** Internal self-assessment by AI personas against a rubric
> the platform authored (`docs/ENGINEERING_STANDARDS.md` D1–D10). It measures conformance to the
> platform's own stated values, not external quality. The only trustworthy A-grade arbiter is one
> real senior engineer reading the repo cold (`docs/REVIEW_METHODOLOGY.md`).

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
```

**The seal still has no `craft` record** (`python3 scripts/review_anchor_seal.py --lens craft` →
`no anchor record for lens 'craft'`). The clauses graded are the A cells of
`docs/ENGINEERING_STANDARDS.md` D1–D10 in the graded tree (file sha256
`653c66b1ad03f96574f76bb8c7ddba1f64c66bfbb23f04095a8e69eb85b79506`, last changed 2026-10-17). That
change added the function-length clause to D2, so D2 is graded against a stricter cell than on
10-13. The rubric prose is fingerprinted by `anchor_freeze`:

```json
{"anchor_freeze": {"lens": "craft", "frozen_at": "2026-12-10", "graded_sha": "458cfeeb0a439601e5f8f9820e189a77e08c5943",
  "rubric": {".claude/skills/review/SKILL.md": "sha256:4e8381a9fcaac557", ".claude/skills/review/references/craft.md": "sha256:ab5514b99aaf05c3"},
  "carry_forward_cap_days": 28}}
```

The freeze tool printed the main checkout's SHA. The panel graded origin/main `ba036cff8`, two
training-engine commits later, and neither commit touches a rubric file.

## Why this run exists, and what is different

`craft-review` read OVERDUE on the operating calendar (last 2026-10-13, hard 2026-11-20). The owner
approved this run on 2026-12-10. The platform has run **at rest** since 2026-11-30 (ADR-175), so
three things differ from earlier runs:

- **Nothing is filed.** Every verified finding goes to the owner with a proposed disposition.
- **Persisting 10-13 findings are reported, not re-proposed.** The 10-13 run filed 20 issues. Seven
  were fixed. The other thirteen were folded into epic #4287 and then **withdrawn by the owner on
  2026-11-30** (#5907 closing comment). A withdrawn item that still reproduces is labelled that way below.
- **Path-to-A steps are shaped for at rest.** They are deletions and doc-truth edits. Anything that
  would add standing machinery is marked for the owner to decide.

**Ground truth (Phase 0).**
- Graded main: `ba036cff8`.
- `/version.json` build: `05c1fce`, an ancestor of main. The commits after it are Lambda fixes, not site changes.
- Repo: PUBLIC.
- Experiment: cycle 17, day 96.
- Budget tier: 0, so nothing is paused.
- Boot brief: model CONSISTENT; 108 lambdas, 99 MCP tools, 158 alarms.
- Anchors (`scripts/review_anchors.py`): `test_modules` 2168, `deploy_entrypoints` 210, `ci_workflows` 34, `lambda_modules` 980, `adr_records` 173.
- Gate census (`scripts/gate_census.py`): 895 gates, 370 proven can-fail.

## Calibration (planted controls, #3603) — CALIBRATED

- **Planted false findings: 6, one per verifier batch, all REFUTED.** None of the plants was reused from 10-13. Each is a true property written up as a defect:
  - `handovers/HANDOVER_LATEST.md` called "session exhaust". It is the sanctioned live pointer (#1650).
  - Stdlib `urllib` HTTP called "hand-rolled". This is the CLAUDE.md convention.
  - "No shared Lambda layer". This is ADR-131 / CONVENTIONS §1.
  - "Only two GSIs". This is ADR-097.
  - "Code ships with no human review". This is ADR-158.
  - "`branches/main/protection` 404 means main is unprotected". Protection is by rulesets, per ADR-148.
- **Withheld known issue: 1, FOUND.** #5515 was withheld from the Principal row and pre-verified live
  (`deploy_fleet.sh` is absent from the ask list while the tracked `settings.local.json` allows it).
  `review_carry_forward.py --check-controls` passed before launch. The Principal grader found it as
  `principal-1` ("extends #5515"), and the verifier rated it weak because it is already open, which
  is the control firing.
- The other five rows were covered by the verifier control alone. I checked every other open issue
  for a craft-ground candidate:
  - #5513, #5514 and #6351 no longer reproduce in the tree.
  - #5934 is the alarm estate, which is out of scope.
  - #6216 is about product voice.

## Grades

| Dim | Area | Grade | Frozen+proposed | Prior (10-13) | Trend | One line |
|---|---|---|---|---|---|---|
| D1 | First impression | **B+** | B+ | B | ↑ | The onboarding commands work now. The README site row (the repo's front page) and three ADR-030-deleted files keep it below A. |
| D2 | Structure | **B+** | B+ | B+ | → | Packaging is done and both ratchets are real. `qa/` sits outside both size guards and grew 18%. |
| D3 | Naming & aesthetics | **B** | B | B | → | The sampled files are clean. The withdrawn 10-13 residues persist (six `_safe_float` copies) and six dead import fallbacks are new. |
| D4 | Trustworthy gates | **B** | B | B | → | The gates block for real. mypy.ini's census is four months stale and cites a closed issue, and I5's continue-on-error has no live reason. |
| D5 | CI/CD | **B+** | B+ | B | ↑ | The workflow-size ratchet landed and all 79 action refs are SHA-pinned. `ci-cd.yml` is still 1730 lines. |
| D6 | Supply chain & security | **A-** | A- | A- | → | All instruments block or are documented as advisory. The ACCOUNTS/SECURITY rows contradict live state. |
| D7 | Team-readiness | **A-** | A- | A- | → | The rulesets match the posture file exactly. CONTRIBUTING still calls commit titles "mechanical". |
| D8 | Testing depth | **A-** | A- | B+ | ↑ | The pure-calculator registry and Hypothesis tier landed. TESTING.md omits them, and time-bomb brittleness is UNOBSERVED. |
| D9 | AI-era & proportionality | **B+** | B+ | A- | ↓ | The model-call census is strong. `.claude/README.md` and the ungated-reader table describe a state that no longer exists, and #5515 is still open. |
| D10 | Docs hygiene | **B** | B | B | → | The drift machinery runs, but it can't see stale prose. Most upheld findings are in this class. |

**Overall: B+ (borderline), up a notch from B.** Three dimensions are A-, four are B+ and three are B
(mean 3.33, against 3.27 on 10-13). Every proposed clause extension left its row's grade unchanged,
so the two grade columns agree on every row.

**Panel vs driver.** Two panel grades changed:
- **D1, C+ → B+.** Three of its findings were refuted as documented posture.
- **D9, B → B+.** The panel's strongest D9 finding was refuted: `tests/test_invoke_site_census_2390.py` already classifies every model-call seam, so D9.A.1 is MET, not UNOBSERVED.

**D7: panel B+ → driver A-.** The EM panelist's ownership-routing clause failure was refuted as ADR-148 posture.

## The through-line

This is the same through-line as 10-13, and it is sharper: **the machinery is stronger than its
self-description.** There are 18 upheld findings and 3 driver observations. Of those:

- **13 are a doc, a docstring or a config comment that describes a state that is no longer true.** Examples:
  - mypy.ini's census
  - two guard docstrings
  - `.claude/README.md`
  - SECURITY.md and ACCOUNTS.md rows
  - CONVENTIONS.md:1691 (says floor 53; the floor is 85)
  - PROPORTIONALITY.md:258
  - README.md:25
- **4 are records that point at a closed tracker:**
  - mypy.ini → #2638
  - the ungated-reader table → #4535
  - the `qa/` residual → #4270 / #4287
  - the withdrawn 10-13 rows

The doc gates check registered facts, not prose claims about live state, so they can see neither class.

## Verified findings, for owner disposition (nothing filed)

Severities are after verifier correction. "Withdrawn" means the owner withdrew the 10-13 row on
2026-11-30 and the defect still reproduces.

| # | ID | Dim | Sev | Finding | ELI5 | Proposed disposition |
|---|---|---|---|---|---|---|
| 1 | staff-1 | D2 | P2 | `qa/visual_qa.py` (1715 logical lines) and `qa/qa_manifest.py` (1284, was 1092) have no baseline. Three `qa/` functions are over 150 lines. `qa` is missing from both guards' `SCOPE_DIRS`. | Two test-tool files are far over the size limit, and the size check never looks in their folder. | Small PR: add `qa` to both scopes and baseline the files (down-only). |
| 2 | principal-2 | D4 | P3 | mypy.ini:44-50 census measured 2026-08-15 (415 errors); live count is 727 (`scripts/mypy_disable_cost.py`). :76 cites #2638, which is closed. | The type-checker config describes its known gaps with four-month-old numbers and points at a closed ticket. | Doc-truth: point to the script. Owner rules whether the 727-error residual is accepted. |
| 3 | principal-6 | D4 | P3 | The I5 secrets assert is continue-on-error. The reason given for it is disproved by IAM simulation, and the test swallows AccessDenied anyway. | A safety check is set never to fail the build, for a reason that is no longer true. | Remove continue-on-error and retire the registry row. |
| 4 | principal-7 | D9 | P3 | `.claude/README.md` describes the retired auto-merge gate as live, calls the force-push guard main-only, and says "no-GSI". | The page that shows how the repo is built with AI describes machinery that has since changed. | Fix three lines of the doc. |
| 5 | cio-1 | D6 | P3 | ACCOUNTS.md:63 gives the domain expiry as 2026-08-20; whois says 2028-08-20. The recovery check FLAGs on every run. | The successor's account guide says the domain lapsed in August. It was renewed to 2028, so the check raises a false alarm on every run. | Fix the date. |
| 6 | cio-2 | D6 | P3 | SECURITY.md:159 says GH_POSTURE_TOKEN is "not set" (it is set). The RECONCILE_PUSH_TOKEN date is stale, and so are the header dates. | The security page's token list doesn't match what is configured. | Refresh two rows and the header. |
| 7 | cio-4 | D6 | P3 | CodeQL drift (2 open alerts) is recorded by the drift sentinel, but its only consumer is the remediation agent, which is OFF. Both alerts look low-risk. | Security-scan warnings go to a log that nobody reads since the robot that read it was switched off. | **Owner decision:** dismiss or fix the alerts with reasons, then either make the sentinel fail on CodeQL drift or drop the budget. |
| 8 | staff-4 | D2 | P3 | Two guard docstrings quote limits of 800/1,200 (the constant is 1000) and say "owner direction pending" for a ruling made on 2026-10-17. | The size checks' own descriptions quote the wrong limits. | Fix the docstrings. |
| 9 | staff-5 | D5 | P3 | `ci-cd.yml` is 1730 lines and is held by the #4885 ratchet. | The main pipeline file is still long, but it can't grow. | No action; this is a grade input only. |
| 10 | em-4 | D8 | P3 | The property tier covers 5 modules. 135 modules declare "no I/O", and the registry has no completeness rule. | The extra-rigorous tests cover five calculators, and nothing notices new ones. | **Propose DECLINE** under at rest; narrow the docstring instead. |
| 11 | em-1 | D7 | P3 | CONTRIBUTING.md:17 calls commit titles "mechanical", but nothing checks squash titles on main. Withdrawn #4890. | The guide says commit titles are machine-checked; on main they are not. | Reword one line (owner's call). |
| 12 | em-5 | D8 | P3 | TESTING.md never mentions the Hypothesis tier or the registry. Withdrawn #4893. | The testing guide omits the strongest tests the repo has. | One paragraph (owner's call). |
| 13 | eng1-1 | D1 | P3 | README.md:25 still describes the v4 site with three doors, including `/evidence/`. v9 has been live since 2026-11-01. Withdrawn #4878. | The repo's front page describes the old website. | One-line fix. Recommended, because it is the first thing an outsider reads. |
| 14 | eng1-4 | D1 | P3 | Three calendar-sync files that ADR-030 records as deleted are still tracked, and two rebuild docs still say to install them. | Files a decision record says were deleted are still here, and the rebuild guide still points to them. | Delete the three files and the two doc lines. |
| 15 | senior-4 | D10 | P4 | `mcp/utils.py:12` cites superseded ADR-027 and "the Layer". Withdrawn #4895. | One comment cites a retired decision. | One line (owner's call). |
| 16 | senior-1 | D3 | P4 | Six same-contract `_safe_float` copies beside `digest_utils.safe_float`. Withdrawn #4881. | A small helper was copied instead of shared. | Leave withdrawn. |
| 17 | senior-6 | D3 | P4 | Six dead `from lambdas import X` fallbacks in mcp/ name moved modules. | Backup import lines point at paths that no longer exist. | Delete them. |
| 18 | principal-3 | D4 | P4 | ~7.1k inert noqa codes (BLE001 went from 659 to 1604). Withdrawn #4884. | Thousands of "ignore this warning" notes ignore warnings that nothing checks for. | Leave withdrawn, or run a one-time RUF100 fix (owner's call). |

**Driver observations** (found or reproduced by the driver; not counted in the pass rate):

| ID | Sev | Observation | Proposed disposition |
|---|---|---|---|
| D-1 | P3 | `tests/test_invoke_site_census_2390.py` UNGATED_READER_KNOWN rows say "tracked on #4535", which is closed. #2422, #2424 and #2430 are closed too. | Re-point the rows or mark them accepted. |
| D-2 | P3 | `docs/CONVENTIONS.md:1691` gives the coverage floor as 53; it is 85. | Fix one cell. |
| D-3 | P4 | `docs/PROPORTIONALITY.md:258` says remediation "still runs in shadow"; it is off. | Fix during the re-read due 2026-12-11. |
| D-4 | P3 | Still no sealed `craft` record (#4896, withdrawn). | Only matters if the clock is kept (D-6). |
| D-5 | P3 | `scripts/review_estate.py` ESTATE has a `principal` key, so this craft artifact's Principal row is checked for full-review estate sweeps and held. Measured: `advanced_lenses` → cio, em, eng1, senior, staff. | Scope review_estate to fullreview artifacts, or accept. |
| D-6 | decision | The owner's 2026-11-30 ruling withdrew "recurring reviews, scorecards", but `operating_calendar.py` still runs craft-review every 31 days. | **Owner decision:** keep the clock, lengthen it, or exempt it with a date. |

**Not upheld** (for the record):
- **REFUTED as documented posture:**
  - eng1-2 (docs/archive)
  - eng1-6 (site/legacy, ADR-071)
  - staff-2 (cdk out of function scope by owner ruling)
  - staff-3 (the down-only table is the contract)
  - em-2 (ADR-148 §4)
  - em-6 (coverage is graded post-merge by ADR-148 §2)
  - cio-5 (DR drills recorded)
- **REFUTED as modeling errors:**
  - eng1-5 (wrong base for the count)
  - senior-5 (the stamps came from seven content PRs)
  - staff-6 (pins come from one source)
  - principal-4 (the census exists)
- **REFUTED as owner-withdrawn:** cio-3 (SBOM scope).
- **Weak:**
  - eng1-3 (render PNGs)
  - senior-2 (naming unlinted; 1 live N802)
  - senior-7 (logger boilerplate, sanctioned)
  - principal-1 (= open #5515)
  - principal-5 (ledger size and vocabulary; the re-read is due)
  - em-3 (dead `/web/` CODEOWNERS row)
- **Duplicate:** senior-3 (= eng1-1).

**Panel stats.**
- 37 raw findings; 18 upheld (48.6%). The 10-13 run upheld 72.4%.
- The rate fell because more findings restated an ADR-chosen posture or miscounted. The verifiers were awake: 6 of 6 plants were refuted.
- Not like-for-like: the Principal row ran on opus, and the panel was given the 10-13 filings with their close reasons.

**B-class items.**
- cio-2: the doc refresh is proposed. Its posture-file half is declined under at rest.
- cio-4: owner decision.
- staff-5: declined, because it is already ratcheted.
- em-4: decline proposed.
- senior-1: declined; it was withdrawn and has no practical effect.

**Suggested bundling if the owner approves.**
- One doc-truth PR: items 2, 4, 5, 6, 8, 13, and D-2/D-3, plus 11, 12 and 15 if wanted.
- One small code PR: items 1, 3, 14 and 17.
- Owner rulings: 7, 10 and D-6.

## What is already A

- **The gates block for real:**
  - mypy runs over 1077 files with an empty denylist and a shrink-only disable list.
  - The coverage floor is combined across shards, and an enforcing high-water ratchet sits on top (91.02% measured).
  - Every continue-on-error is registered and has a mutation control.
- **The model-call census classifies every Bedrock seam in `lambdas/` and `mcp/`.** The panel's strongest finding was refuted by it.
- **Supply chain:**
  - All 79 action refs are SHA-pinned.
  - gitleaks is pinned by sha256 and is a required check.
  - pip-audit is ENFORCED on both the dev and the layer manifests.
  - The SBOM gates, and push protection is on.
  - There are no open secret-scanning or Dependabot alerts.
- **Two live rulesets protect main.** They match `deploy/github_posture.json` exactly, and ADR-148 explains every deliberate looseness.
- **Both 10-13 B-class fixes held:** the workflow-size ratchet (#4885) and the pure-calculator registry (#4892). The onboarding commands (#4877) and the ACCOUNTS estate rows (#4888) were also fixed.
- **Looseness is written down.** Seven of the twelve refutations came down to "an ADR or owner ruling already chose this", which is the posture the rubric rewards.

## Process verdict: which layer should have caught each class

- **Stale self-description (13).** Nothing re-reads prose claims against live state. Under at rest, the proportionate answer is one doc-truth pass, not a new gate.
- **Closed-tracker citations (4).** There is no shared rule that a cited tracker must be open. A standards line is proposed below.
- **Guard scope (staff-1).** `SCOPE_DIRS` is enumerated by hand, so a new first-party directory escapes silently.
- **A signal with no reader (cio-4).** When the remediation agent was turned off, its inputs were not re-homed.

## Standards-doc sync

There is no edit to `docs/ENGINEERING_STANDARDS.md` in this PR: the owner constrained the run to the
dated review artifacts. Two implied rules are proposed for an owner ruling:

1. "A record that names a tracker names an open one, or says *accepted*."
2. "Size and length guards cover every first-party Python dir unless a dated ruling excludes it."

The panel also proposed clause extensions; they are recorded in the grades JSON and do not bind this run:
- D2: guard scope.
- D3: a marker on any coercer re-defined locally.
- D7: any claim that a convention is "mechanical" must name a server-side check.
- D8: registry completeness.
- D9: the AI census keyed on model routes.

## Side observations (not graded)

- **Owner question (privacy).** `docs/restart/leadin_backups/` holds two committed pre-genesis
  chronicle items with prose fields, but `deploy/restart_leadin_repair.py:67` says originals are
  "never in-repo … (privacy)". A 2026-11-07 privacy fix has already edited these files. Please
  confirm they are cleared for a public repo, or remove them.
- **Verifier-reported, not re-verified by the driver:** ADR-148 §6 names an Integration as the
  ruleset bypass actor, but the live actor is a User (documented in `deploy/github_posture.json`, #2198).

## Coverage boundary

- **Graded:** the tree at `ba036cff8` and the live GitHub settings.
- **Not covered:**
  - JS idiom in `site/` and `www/`.
  - Time-bomb brittleness across 43 test files (D8.A.4 is UNOBSERVED).
  - Docs beyond the cited set.
- **Graded in `/review full` 2026-11-14, so out of scope here:** deploy integrity, product correctness and the alarm estate.
