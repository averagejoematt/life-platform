# The Life Platform Engineering Wiki

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-10-17
> **Sources of truth:** this directory's files; counts auto-synced by `deploy/sync_doc_metadata.py`

This is the home page of the platform's documentation. Everything lives **in this repo**
(docs-as-code): every page is PR-reviewed, CI-gated against drift, and versioned with the
code it describes. If you're reading this on GitHub, you're reading the wiki.

The standard the wiki holds itself to: **if all AI assistants were powered down tomorrow, a
competent human engineer could operate and extend this platform from these pages alone.**

Canonical pages stay **flat in `docs/`** (many are referenced by path from
`deploy/sync_doc_metadata.py`, the restart pipeline, and `CLAUDE.md`) — this index, not a
folder hierarchy, is how you navigate. Every page carries a status header
(`canonical` / `generated` / `log` / `superseded`); anything dated or shipped lives in
`archive/` or `specs/`.

---

## Start here, by role

**"I'm a new engineer, day one"** — read in this order:
1. [CHARTER.md](CHARTER.md) — the architecture constitution: the five primitives, the paved roads, the standing rules (#2843)
2. [ONBOARDING.md](ONBOARDING.md) — the mental model (what this system is, in one page)
3. [REPO_STRUCTURE.md](REPO_STRUCTURE.md) — the repo map + "where does X go" rules
4. [AWS_ACCESS.md](AWS_ACCESS.md) — get AWS access (SSO — the one true auth procedure)
5. [QUICKSTART.md](QUICKSTART.md) — fresh laptop → first deploy (already have the toolchain + AWS access)
6. [NEW_MACHINE_BOOTSTRAP.md](NEW_MACHINE_BOOTSTRAP.md) — the layer below QUICKSTART: bare metal → operational (rebuild a lost/replacement Mac from zero)
7. [ARCHITECTURE.md](ARCHITECTURE.md) — the full system design
8. [CONVENTIONS.md](CONVENTIONS.md) — the load-bearing reflexes (read before your first deploy)
9. [OPERATING_DISCIPLINE.md](OPERATING_DISCIPLINE.md) — how work is adjudicated and a session is driven (read before your first PR); its §7 names what the repo still cannot tell you (#2848)

**"I'm operating the system today"** (on-call view):
[RUNBOOK.md](RUNBOOK.md) — daily ops + troubleshooting · [MONITORING.md](MONITORING.md) — what fires and why · [SLOs.md](SLOs.md) · [OPERATOR_GUIDE.md](OPERATOR_GUIDE.md) — the daily health check · [DISASTER_RECOVERY.md](DISASTER_RECOVERY.md) — backups + drilled restore procedures

**"I'm taking this platform over from the AI"** (successor view):
[OPERATING_DISCIPLINE.md](OPERATING_DISCIPLINE.md) — the operating reflexes that used to live only in the operator's private memory, and the honest list of what still does (#2848) · [OPERATING_KNOWLEDGE_LEDGER.md](OPERATING_KNOWLEDGE_LEDGER.md) — the maintained registry of which operator-memory rule lives where in this repo, and which deliberately do not (#2848) · [CONTINUITY.md](CONTINUITY.md) — the map of every state surface outside `docs/` (session handovers, platform memory, skills), the memory-export tooling, and the day-1 reading order · [NEW_MACHINE_BOOTSTRAP.md](NEW_MACHINE_BOOTSTRAP.md) — the from-zero rebuild runbook if the laptop is gone.

**"I'm changing the public website"**:
[PLATFORM_NORTH_STAR.md](PLATFORM_NORTH_STAR.md) — the durable why · [SITE_MAP_AND_INTENT.md](SITE_MAP_AND_INTENT.md) — what each page is for · [DESIGN_SYSTEM_V5.md](DESIGN_SYSTEM_V5.md) — the standards · [SITE_UPLEVEL_PLAYBOOK.md](SITE_UPLEVEL_PLAYBOOK.md) — how to change it well · [SITE_TRANSFORMATION_V6.md](SITE_TRANSFORMATION_V6.md) — the v6 plan: the reader's three questions first, the rulings, page by page (2026-09-26, #4182) · [SITE_TRANSFORMATION_V7.md](SITE_TRANSFORMATION_V7.md) — **the v7 concept: one investigation, nine pages, the coaches as witnesses with memory; the build plan and two prototypes in design/v7/ (2026-09-26, #4182)** · [design/v8/README.md](design/v8/README.md) — **the kit: the look the owner approved on 2026-10-03, one stylesheet and twelve components; the only way to build a reader page under epic #4580 (#4581)** · [design/v9/STAGE4_ENGINEERING_PLAN.md](design/v9/STAGE4_ENGINEERING_PLAN.md) — **the Stage 4 plan: the Stage 3 design (Claude Design, 2026-10-31) into production as one content model, one static build (`www/`, Astro) and one publication snapshot; approved by the owner 2026-10-31 with twelve decisions, Phase 0 authorised (#5530, epic #5529)** · [SITE_AUTHORING.md](SITE_AUTHORING.md) — add/change a page end-to-end

---

## Reference (look things up)

| Doc | What it answers |
|---|---|
| [SCHEMA.md](SCHEMA.md) | **Authoritative** DynamoDB reference — key-family catalog + per-source fields |
| [HAE_SETTINGS.md](HAE_SETTINGS.md) | The expected Health Auto Export phone configuration (11 automations) + the HTTP 413 failure mode |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Full system design (the 10 stacks, ingest→store→serve; counts auto-synced) |
| [INFRASTRUCTURE.md](INFRASTRUCTURE.md) | The AWS account by the numbers |
| [DEPENDENCY_GRAPH.md](DEPENDENCY_GRAPH.md) | What calls what; single points of failure |
| [MCP_TOOL_CATALOG.md](MCP_TOOL_CATALOG.md) | All 101 MCP tools by domain (generated — never hand-edit) |
| [MCP_TOOL_AUDIT.md](MCP_TOOL_AUDIT.md) | The tool-removal ledger (#395 prune ratchet) |
| [API.md](API.md) | Site-API endpoints |
| [engines/](engines/) | The algorithm pages: [SCORING](engines/SCORING.md) · [CHARACTER](engines/CHARACTER.md) · [READINESS](engines/READINESS.md) · [HYPOTHESIS](engines/HYPOTHESIS.md) · [COACH_STANCE](engines/COACH_STANCE.md) |
| [ACCOUNTS.md](ACCOUNTS.md) | Every external account a successor needs, and how to recover each |
| [SECRETS_MAP.md](SECRETS_MAP.md) · [SECRETS_ROTATION.md](SECRETS_ROTATION.md) | Credential inventory · rotation procedures |
| [TAG_CODES.md](TAG_CODES.md) | Decode the internal tag alphabet (PG/SIMP/IC/SEC/…) |
| [BOARDS.md](BOARDS.md) | The AI persona boards |
| [REPO_STRUCTURE.md](REPO_STRUCTURE.md) | Top-level layout + "where does X go" |

## How-to (get things done)

| Doc | |
|---|---|
| [NEW_MACHINE_BOOTSTRAP.md](NEW_MACHINE_BOOTSTRAP.md) | Bare metal → operational: rebuild a lost/replacement Mac from zero (the layer below QUICKSTART) |
| [QUICKSTART.md](QUICKSTART.md) | Cold start + "I edited X, what do I run?" decision tree |
| [AWS_ACCESS.md](AWS_ACCESS.md) | Get/verify AWS access (SSO primary, break-glass keys, CI's OIDC roles) |
| [RUNBOOK.md](RUNBOOK.md) | Operate + troubleshoot everything |
| [RUNBOOK_REENTRY.md](RUNBOOK_REENTRY.md) | OAuth re-auth / data-source re-entry |
| [RUNBOOK_SYNDICATION.md](RUNBOOK_SYNDICATION.md) | Syndication token rotation + post recall (ADR-140 precondition, written pre-first-post) |
| [SITE_AUTHORING.md](SITE_AUTHORING.md) | Add/change a public-site page end-to-end |
| [ADD_A_COACH.md](ADD_A_COACH.md) | The paved path for extending the coach roster (persona registry → engine ids → portrait/quality gates → deploy) |
| [TESTING.md](TESTING.md) | Test layers, run commands, golden harnesses, visual QA |
| [DISASTER_RECOVERY.md](DISASTER_RECOVERY.md) | Restore procedures (PITR + S3 — exercised 2026-07-10) |
| [REVIEW_METHODOLOGY.md](REVIEW_METHODOLOGY.md) · [SITE_REVIEW_METHODOLOGY.md](SITE_REVIEW_METHODOLOGY.md) | Run an architecture / site audit |
| [OPERATING_RHYTHM.md](OPERATING_RHYTHM.md) | **The owner's user-mode plan** (from the 2026-09-01 launch) — the daily loop, the weekly rhythm, Claude's bug-fix-only posture, and the dated 30/60/90-day checkpoints |
| [OPERATING_CALENDAR.md](OPERATING_CALENDAR.md) | The judgment-ritual cadences + dead-man (#2832) — GENERATED from `scripts/operating_calendar.py`, the one cadence truth |

## Explanation (understand why)

| Doc | |
|---|---|
| [PLATFORM_NORTH_STAR.md](PLATFORM_NORTH_STAR.md) | The durable why — purpose, thesis, audiences, success bar |
| [DECISIONS.md](DECISIONS.md) | **ADRs (001–176)** — every significant decision with rationale; index auto-generated |
| [CONVENTIONS.md](CONVENTIONS.md) | **The load-bearing reflexes** (one-bundle rule #781, deploy-from-main, squash-drift, CI gate ordering, asset-staging trap) + drift-discovery commands |
| [ENGINEERING_STANDARDS.md](ENGINEERING_STANDARDS.md) | **The "definition of an A" for craft** — the 10-dimension rubric + naming/size/gate standards `/review craft` grades against |
| [OPERATING_DISCIPLINE.md](OPERATING_DISCIPLINE.md) | **The work-adjudication + session reflexes** — verifying a finding, closing an issue, judging an epic, concurrent lanes, watchers; plus the dated memory-corpus audit and the residual gap list (#2848) |
| [OPERATING_KNOWLEDGE_LEDGER.md](OPERATING_KNOWLEDGE_LEDGER.md) | **Where every memory-corpus rule is homed** — one row per file in the operator's Claude-memory index: type, repo home (or the reason it has none), status; guarded by `tests/test_operating_knowledge_ledger_2848.py` (#2848) |
| [CONTINUITY.md](CONTINUITY.md) | What lives outside `docs/` and how a human reads/exports it |
| [PHASE_TAXONOMY.md](PHASE_TAXONOMY.md) | What resets vs. persists at experiment restart (ADR-077) |
| [IDEMPOTENCY.md](IDEMPOTENCY.md) | **The replay census** — every external side effect (every SES sender, the live webhook, site writes, write-MCP) × what happens if it runs twice; the three replay vectors and which guard covers which (DIL-025) |
| [OPERATOR_SUBSTRATE_SPIKE.md](OPERATOR_SUBSTRATE_SPIKE.md) | The resident-operator substrate decision (#2849): composite — cloud routines for scheduled judgment, Actions+Bedrock for repo work, AgentCore declined per ADR-103; rent per leg, Architect leg live |
| [NEW_SIGNAL_PLAYBOOK.md](NEW_SIGNAL_PLAYBOOK.md) | A new metric/device/source lands through one ordered checklist — absence semantics + privacy tier first (ADR-154, from the BodyScan 2 spike #2782) |
| [DATA_GOVERNANCE.md](DATA_GOVERNANCE.md) | PII classification + retention |
| [PREDICTIONS_METHOD_V2.md](PREDICTIONS_METHOD_V2.md) | **Approved by the owner 2026-12-11 (#6408)** — the written structured-prediction method v2: question registry, answer formats, frozen grading and void rules, references, evidence provenance, the v1 disclosures and the `RETIRED_ON` transition |
| [COACH_RECORD_INVENTORY.md](COACH_RECORD_INVENTORY.md) | Every coach stance / prompt / reasoning record type — where it lives, its public reader, exposable or private (#5611, decision E); no content |
| [PUBLICATION_REGISTRY.md](PUBLICATION_REGISTRY.md) | Proposed: one publication registry for every public surface, and the staged migration from today's privacy modules (owner ruling 2026-11-05) |
| [PERMANENCE_CONTRACT.md](PERMANENCE_CONTRACT.md) | **The written commitment** — nightly public archive, its admission gate, the continuity clock, and what none of it promises (#1400) |
| [FRONTIER.md](FRONTIER.md) | **The parked quantified-life register** — the folded Roadmap vision (#3943) plus the variant-slot (#4423) and conditioning-stage (#4424) training programs, scores and acceptance verbatim; one promotion per cycle (ADR-099 amendment 2026-08-22) |
| [PROPORTIONALITY.md](PROPORTIONALITY.md) | The complexity-posture ledger — posture, rent, demote trigger per subsystem (ADR-103/144) |
| [SECURITY.md](SECURITY.md) | Threat model, defense layers, accepted risks |
| [CI_CONTINUE_ON_ERROR_REGISTRY.md](CI_CONTINUE_ON_ERROR_REGISTRY.md) | **Every `continue-on-error` site in `.github/workflows/`, with a dated verdict** — covered / accepted / residual / resolved; a swallowed step reports `success`, which is how one build shipped with no SBOM while both steps read green (3848). Guarded by `tests/test_continue_on_error_registry_3848.py` |
| [LICENSES.md](LICENSES.md) | Third-party license inventory (3 binary layers · CDK · dev deps), the LGPL-LAME edge as a written non-issue, repo LICENSE posture + AI-content ownership stance (#1352) |
| [REMEDIATION_TAXONOMY.md](REMEDIATION_TAXONOMY.md) | The self-healing agent's classifier rubric |
| [MANAGED_WHERE_LEDGER.md](MANAGED_WHERE_LEDGER.md) | Out-of-IaC resources — what's managed where |
| [SITE_MAP_AND_INTENT.md](SITE_MAP_AND_INTENT.md) · [DESIGN_SYSTEM_V5.md](DESIGN_SYSTEM_V5.md) · [SITE_UPLEVEL_PLAYBOOK.md](SITE_UPLEVEL_PLAYBOOK.md) | The v5 site brief (intent · standards · change discipline) |
| [design/JOURNEYS.md](design/JOURNEYS.md) | The four audience journeys — map, exit-link audit, the `.loop-forward` close mechanism (#1468) |
| [design/PORTRAIT_RUNBOOK.md](design/PORTRAIT_RUNBOOK.md) | Coach-portrait style bible + commissioning gate (ADR-106) |
| [design/DESIGN_PARTNER_BRIEF.md](design/DESIGN_PARTNER_BRIEF.md) | The design-session contract + Slop Litmus v1 — synced into the v5 design project as BRIEF.md (#1464) |
| [design/COACH_INNER_LIFE_BOUNDARY.md](design/COACH_INNER_LIFE_BOUNDARY.md) | What a coach may say about its own life — bible-derived texture vs. invented events, and the rulings on tense, the grounding gate, and where the stance lives (#2538) |
| [COST_TRACKER.md](COST_TRACKER.md) | The $215 budget (surge $252 — ADR-133) + real run-rate |
| [AI_MODEL_STRATEGY.md](AI_MODEL_STRATEGY.md) | Which model each AI job runs on — frontier, Claude workhorse, open-weight trial, caching, batch (ADR-161, epic #4768) |
| [STACK_MANIFEST.md](STACK_MANIFEST.md) | `/data/stack.json` — the public "fork the architecture, not the data" instrument manifest: what it derives from, the privacy allowlists, the honest cost block (#1401) |
| [RESERVED_CONCURRENCY.md](RESERVED_CONCURRENCY.md) | Concurrency strategy |
| [A11Y_BASELINE.md](A11Y_BASELINE.md) | Accessibility baseline (pre-v4 audit) |

## Logs (append-only history)

| Doc | |
|---|---|
| [CHANGELOG.md](CHANGELOG.md) | What shipped, version by version |
| [MOBILITY.md](MOBILITY.md) | The private mobility planner: how a session is built, its safety and privacy rules, and the freeze to 2027-01-11 (ADR-176) |
| [INCIDENT_LOG.md](INCIDENT_LOG.md) | Incidents + inline RCAs (the current post-mortem home; `rca/` is the older standalone format) |
| [BACKLOG.md](BACKLOG.md) | **Frozen archive** (ADR-099 — the live backlog is GitHub Issues) |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Superseded pointer shell → CONVENTIONS + QUICKSTART + deploy/README |

## Subdirectories

| Dir | What's in it |
|---|---|
| `specs/` | Dated feature specs (shipped — historical record; includes the 2026-06-21 page-redesign series) |
| `archive/` | Superseded designs, plans, and launch artifacts (incl. the v4 design quartet, V2 audit) |
| `reviews/` | Dated board/consultancy reviews. **The external acquisition-diligence line (epic [#3042](https://github.com/averagejoematt/life-platform/issues/3042)) is the current one:** [DILIGENCE_2026-08-23_RESPONSE](reviews/DILIGENCE_2026-08-23_RESPONSE.md) is the per-finding register (52 findings → CONFIRMED / STALE / WRONG / PRICED, with live evidence per row); [REGRADE_BRIEF_2026-08-25](reviews/REGRADE_BRIEF_2026-08-25.md) is what an external assessor is handed to re-score it; `scripts/diligence_verify.py` is the acceptance instrument (the report's §15 playbooks, scripted against live state — three verdicts, `UNVERIFIED` never folded into `PASS`) and `reviews/evidence/` holds its dated bundles. Also: [R21](reviews/R21_BACKLOG.md), the 2026-07-06 definitive review; [FRONTIER_REVIEW_2026-07-18](reviews/FRONTIER_REVIEW_2026-07-18.md), the quantified-life strategy review → label `review:frontier-2026-07-18`. [PLATFORM_PRODUCT_REVIEW_2026-07](reviews/PLATFORM_PRODUCT_REVIEW_2026-07.md) also holds the **parked register** — the gated/won't-do/owner-capture items the ADR-099 backlog deliberately does not file as issues (ADR-101); pointer issue [#423](https://github.com/averagejoematt/life-platform/issues/423), never duplicated here |
| `design/` | Current design assets + the portrait runbook; `design/v7/` and `design/v8/` hold the prototypes and the v8 kit; `design/v9/` the Stage 4 engineering plan for the Stage 3 design and its render evidence |
| `engines/` | The algorithm pages (SCORING · CHARACTER · READINESS · HYPOTHESIS · COACH_STANCE), indexed in the Reference table |
| `integrations/` | Vendor-change reviews: what a third-party API or app changed and what it means for the platform. Currently [hevy-changes-2026-10.md](integrations/hevy-changes-2026-10.md): Hevy since July 2026, and why pinned exercise notes can't be read or written through the API (#5010); [gym-workflow-2026-10.md](integrations/gym-workflow-2026-10.md): the gym recording protocol and which reader counts each record of one visit (#5370); [strava-best-practices-2026-10.md](integrations/strava-best-practices-2026-10.md): which app uploads to Strava, the applied settings and the 7-day proof read (#5371) |
| `methods/` | Method notes behind public claims (currently [TIME_AFFLUENCE_PROXY.md](methods/TIME_AFFLUENCE_PROXY.md)) |
| `_lint/` | CI lint data — `tombstones.txt`, the retired-concept list `scripts/check_doc_tombstones.py` scans for |
| `design-review/` | The paste-ready design-review prompt kit (current tooling) |
| `coaching/` | Coaching *system* docs (deliberately public); owner-private coaching material lives at the S3 owner prefix — see [coaching/README.md](coaching/README.md) (#3043) |
| `content/` | Content-production checklists (build dispatches etc.) + [STORY_BIBLE.md](content/STORY_BIBLE.md) — the series' continuity guide (pointers only, #6155) + [REDDIT_PLAYBOOK.md](content/REDDIT_PLAYBOOK.md) — the manual Reddit operating procedure (**do-not-automate**, #1625) |
| `briefs/` | Dated feature briefs (historical) |
| `audits/` · `v2-audits/` · `rca/` | Dated audit + post-mortem records |
| `restart/` | **Machine-written** reset-pipeline run reports (the restart scripts write here — do not relocate) |
| `site-reviews/` | Dated site reviews. **Latest: [SITE_REVIEW_2026-10-18](site-reviews/SITE_REVIEW_2026-10-18.md)** — the twelve v8 kit pages graded by eight independent graders + two verifiers, fixed once (PR #4988), re-graded by a fresh pair; letters in [`site_grades_2026-10-18.json`](site-reviews/site_grades_2026-10-18.json). Prior: [SITE_REVIEW_2026-06-21](site-reviews/SITE_REVIEW_2026-06-21.md) (the v4 four-door full-site pass, superseded by the rebuild) |
| `qa/` | QA gate ledgers ([SURFACE_DRIFT_EXEMPTIONS.md](qa/SURFACE_DRIFT_EXEMPTIONS.md) — the #1454 surface-drift gate's dated exemption ledger) |

---

## How this wiki maintains itself

Four layers keep these pages true (full contract: [CONVENTIONS.md](CONVENTIONS.md) §7):

1. **Generated facts** — counts/versions are never hand-typed in canonical pages; `deploy/sync_doc_metadata.py` discovers them from source (AST) and `--check` fails CI when a literal drifts — including when a sync rule itself stops matching. `MCP_TOOL_CATALOG.md` and the ADR index are fully generated (`scripts/generate_mcp_tool_catalog.py`, `scripts/generate_adr_index.py`).
2. **Mechanical CI lint** — dead-link check, retired-concept (tombstone) scan, and index-coverage check run on every docs push (`docs-ci.yml`) and inside the main pipeline's lint job.
3. **Process gates** — the session-wrap skill has a **doc-impact sweep gate**: every shipped change either updates the affected pages or records an explicit "docs: none needed — <reason>"; silent omission is not an outcome. New pages follow the checklist in CONVENTIONS §7 (status header, index entry here, checkers green).
4. **Periodic verification** — each canonical page carries a `Verified:` date in its status header; the index checker reports pages unverified for >90 days (advisory) and fails a deploy-surface doc unverified for >180 days.

**Adding a page?** Flat in `docs/` if canonical, `specs/` if a dated spec, `archive/` if superseded. Give it the status header, add it to this index, run the three checkers. That's the whole process.
