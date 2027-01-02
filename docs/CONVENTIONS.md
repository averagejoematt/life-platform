# CONVENTIONS — the load-bearing reflexes

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-08-21

The single canonical home for the hard-won operational reflexes that keep a deploy
from silently regressing production. Each one was learned from a real incident. When
a rule here changes, it changes **here** — the project brief (`CLAUDE.md`) and the
memory index point at this page rather than restating it, so a rule can't rot in one
copy while another stays stale (the failure mode that motivated this page: a durable
fact — the version of the since-retired shared layer — drifted because it was
hand-written in prose in two places instead of read from one source).

**Scope.** This page owns the **deploy / CI / git** reflexes. The reflexes for *running
the work* — verifying a finding, closing an issue, judging an epic, driving concurrent
lanes, reading a record — are `docs/OPERATING_DISCIPLINE.md` (#2848). The architecture
primitives are `docs/CHARTER.md`. One rule, one page.

**The meta-rule:** a fact that drifts (a version, a count) never appears here as a
hand-typed literal — only as the command that discovers it, or a value a tool keeps in
sync. See [Facts that drift](#facts-that-drift-run-the-command-never-quote-a-number).

---

## 1. The ONE code bundle — no shared layer (#781)

The shared layer (`life-platform-shared-utils`) was **retired 2026-07-06** (#781,
ended at v118). Shared modules ship **inside every function's code bundle**, staged
by the single implementation `deploy/build_bundle.py` (the whole `lambdas/` tree +
`config/food_vocabulary.json`; MCP additionally gets `mcp_server.py` + `mcp/`).
Every deploy path uses it — CDK (`lambda_helpers.staged_tree_asset()`),
`deploy_lambda.sh`, `deploy_fleet.sh`, `deploy_site_api.sh` — so what any path
ships is byte-identical by construction.

- **THE Lambda code deploy path is `bash deploy/deploy_fleet.sh`** (#4255): one
  bundle → S3 → every mapped function + both MCP functions, each
  `deploys/<fn>/previous.zip` re-seeded for `rollback_lambda.sh`. CI's deploy job
  runs it for EVERY code change — the per-function matrix and the inline MCP step
  are gone, and the retired `deploy_and_verify.sh` / `deploy_mcp_split.sh` sit under
  `deploy/archive/onetime/`. `deploy_lambda.sh` stays only as the laptop hot-fix
  path; `deploy/bundle_and_mirror_registry.py` names every `update-function-code`
  site and `tests/test_bundle_and_mirror_registry_3608.py` reds on a new one.
- **The invariant** (enforced by CI's plan job + `test_i2_shared_layer_retired` +
  `session_postflight`): **zero** functions reference `life-platform-shared-utils`.
  A function referencing it predates the collapse (redeploy its stack) or a
  regression re-attached it.
- Dependency layers with real third-party packages (**garth**, **pillow**) are
  NOT the shared layer — they stay.
- The retired incident classes this replaces (stale-layer P2, #697
  missing-from-allowlist, single-file-deploy-strips-siblings, MCP zip missing
  `reading/`): see git history of this section + `docs/DECISIONS.md`.

### 1a. Every bundle carries its commit — and deploys refuse to go backwards (#2377)

`build_bundle.py` stages **`build_info.json`** (`{git_sha, git_short_sha, built_at,
dirty, builder}`) at the root of every bundle, both shapes, every path. The sha
resolves `BUNDLE_GIT_SHA` → `GITHUB_SHA` → `git rev-parse HEAD`, and is `null`
(honest) rather than absent when there is no checkout.

Why: a `LastModified` timestamp only proves *a* deploy happened. On 2026-08-08 an
older CI run deployed **after** a newer merge, and nothing refused or even detected
it — `verify_deployed_symbol.sh` could only answer "is this symbol live?", which
requires already knowing which symbol to look for.

- **The gate:** `bash deploy/verify_bundle_ancestry.sh <fn> [preflight|postflight]`
  pulls the live bundle, reads its `build_info.json`, and classifies via
  `deploy/bundle_ancestry.py`: `same` / `fast_forward` → OK; **`stale`** (the tree
  you are shipping is an *ancestor* of what is live — the 08-08 race) and
  **`diverged`** → **exit 2, deploy refused**; `unknown` (no fingerprint on one
  side, or git can't resolve a sha) → loud warning, allowed.
- **Wired into** `deploy_lambda.sh` (preflight + postflight), `deploy_fleet.sh`
  (one probe preflight before the first update — the fleet ships one identical
  bundle, so one probe answers for all of them — plus a postflight) and
  `deploy_site_api.sh`.
- **Postflight is stricter than preflight:** what is live afterwards must *be* the
  sha you shipped, not merely a descendant. A descendant means someone else's
  deploy landed on top of yours.
- **Escape hatches:** `ALLOW_NON_FAST_FORWARD=1` (deliberate rollback — shipping
  older code on purpose), `SKIP_ANCESTRY_CHECK=1` (break-glass). AWS/network
  failure is fail-soft: it prints an unverified line and allows.
- **Cost:** the sha is in the bundle, so the **CDK asset hash now changes per
  commit** — a `cdk deploy` re-uploads code even when `lambdas/` is untouched.
  Deliberate: §2's "unexpected 0-diff" tell is replaced by a stronger one, an
  explicit sha comparison the deploy path performs for you.

**The bundle is byte-reproducible (#3625, 2026-09-20):** `build_bundle.zip_dir` writes a sorted walk with a fixed entry timestamp (1980-01-01) and mode, and no `__pycache__`/`.pyc` — the same staged tree zips to the same SHA-256, so a post-deploy `cdk diff` on an unchanged tree shows zero `Code.S3Key` changes. `tests/test_bundle_zip_reproducible_3625.py` builds twice and asserts identical bytes, with a one-byte-change positive control. **And the CDK asset is content-addressed because `build_info.json`'s `built_at` is the COMMIT's timestamp, not the clock's** (`built_at_source: commit`; the wall clock only on a dirty local tree, labelled `clock`) — CDK hashes the staged *directory*, and a per-synth timestamp in one file minted a new asset hash every synth (32 `S3Key` lines on an unchanged tree, measured 2026-09-20) which made the zip invariant inert on the CDK path. `tests/test_bundle_fingerprint_2377.py` pins two fingerprints of one commit byte-equal.

### 1b. Schedules follow ONE platform timezone (#4284, ADR-165)

Every schedule is a row of **`config/schedules.json`, the one schedule table** (#4284): function name (or
`<function>#<ConstructId>` for a schedule built beside the factory) → expression, the reader/internal split, a
one-line purpose and the stack. `create_platform_lambda` reads its function's row by `function_name`; a schedule
beside the factory is `add_table_schedule(..., schedule=table_schedule("<key>"))`; no stack carries a
`cron(`/`rate(` literal (`tests/test_schedule_table_4284.py`).

**The zone is a system-level parameter** (owner ruling on #4284, 2026-10-27, "B" — reverses the fixed-UTC rule):
the table's top-level `platform_timezone` (`America/Los_Angeles`) is the zone EVERY row follows. A `cron(...)`
expression is **Pacific wall-clock time**, carried by an EventBridge **Scheduler** schedule
(`AWS::Scheduler::Schedule`, `ScheduleExpressionTimezone` = the platform zone) on the stack's ONE invoke-only
scheduler role (`PlatformSchedulerRole`), so a 09:40 job is 09:40 PT in July and in December. Write new rows in
Pacific time. A zoned schedule with no constant input delivers EventBridge's scheduled-event envelope
(`source: aws.events`, `detail-type: Scheduled Event`, the function ARN in `resources`), so handlers that branch
on the rule's shape keep working.

- **Opting out to UTC** needs `"timezone": "UTC"` AND a non-empty `"utc_reason"` (the loader fails the synth
  otherwise, `tests/test_platform_timezone_4284.py`); the row stays a fixed-UTC `events.Rule`. Today: the two
  every-hour cadences (`habitify-data-ingestion`, `hevy-backfill`) — a zoned schedule runs once in the repeated
  fall-back hour and not at all in the skipped spring-forward hour.
- **A `rate(...)` row** has no wall clock and stays an `events.Rule`; it may carry no zone.
- **DST, per the AWS Scheduler docs:** spring-forward skips an invocation whose local time does not exist
  (02:00–02:59 on the March change day); fall-back runs a schedule in the repeated hour ONCE. No row sits in
  02:00–02:59; the 01:00 rows (`life-platform-cost-governor`, `personal-baselines-compute` on the 1st, the Monday
  `SubscriberRetentionSweep`) run once on the fall-back night.
- **Order is wall-clock order.** Producers the brief reads run 09:30–09:58 PT, the brief at 10:00 PT, followers at
  12:00 PT or later — all shift together, so the order holds in both halves of the year. A job that must key a
  day reads the Pacific day (`common.pacific_time`), never `utcnow().date()`: a 16:xx PT run is the same UTC date
  in PDT and the NEXT UTC date in PST.
- The model (`generate_platform_model.py`), the boot brief's next-runs and `docs/DEPENDENCY_GRAPH.md` render a zoned
  row as local time with its zone, never as UTC.

## 2. Deploy from `main`, not the worktree branch

> **Authority, not mechanics:** who may run a production deploy, what a standing grant is,
> and what approving or rejecting a waiting gate actually does live in
> `docs/OPERATING_DISCIPLINE.md` §5 (#3264) — deliberately not restated here, per the
> one-place rule. This section and the rest of §2–§6 are the mechanics only.

`cdk deploy` and the `deploy/*.sh` scripts package the **current working tree**, not
`origin/main`. In the worktree each PR is built on its own branch forked off main
*before* its siblings merged — so that branch's tree is missing every other PR's
changes.

- **The tell:** `cdk diff` shows **0 differences** (or a diff that doesn't mention the
  change you shipped) when you expected one → you're deploying the wrong tree.
- **The fix:** before deploying merged work,
  ```bash
  git fetch && git checkout origin/main   # detached HEAD is fine for deploying
  ```
  so the tree == what's on main, re-verify each fix is present (`grep` / `test -f`),
  then deploy.

Same reflex as §3: **read the diff; if it doesn't show what you shipped, stop.**
Source: 2026-06-30 audit Tier-0 (`reference_deploy_from_main_not_worktree_branch`).

**This reflex is now enforced, not just documented** — §6 automates exactly this
check (plus its mirror-image: live code that outran the last `cdk deploy`).

**The public site is now structurally exempt from this failure mode (#750):** a push
to `main` touching `site/**` deploys the MERGED main tree automatically via
`.github/workflows/site-deploy.yml` (OIDC deploy role → `deploy/deploy_site.sh` →
`sync_site_to_s3.sh` + the explicit fonts sync), then gates it with
`smoke_test_site.sh` + the visual/AI-QA sweep and auto-rolls-back via
`deploy/rollback_site.sh HEAD~1` on a red — with SNS alerts either way. There is
deliberately NO production-approval gate on that workflow (merged-but-not-deployed
was the drift class itself). Manual `sync_site_to_s3.sh` remains sanctioned for
attended work (its clobber guard still protects a stale checkout), but merge-to-main
is the default ship path for the site.

**One owner per S3 path (#5534).** Two workflows write `s3://matthew-life-platform/site/` —
`site-deploy.yml` (the `site/` tree) and `web-preview-deploy.yml` (the v9 build, `www/dist`) — and
neither may write the other's keys: the build's paths are the committed `www/owned_paths.json`,
`sync_site_to_s3.sh`/`rollback_site.sh` exclude exactly them (`deploy/www_owned_paths.py`,
fail-closed), and the v9 workflow rolls its paths back from its own previous build, never from
`site/`. A new path gets one owner before it gets a second writer.

**A red site-deploy is silent (#3878, #4703).** The workflow has no production gate and
nothing pages on its failure, so merged `site/**` work can publish-and-revert, or never
publish, for days — 3 d in 2026-09 (two sub-floor labels), 23 h in 2026-10 (a stale
`as of` stamp under the #3515 proof-freshness guard; `docs/INCIDENT_LOG.md` row
2026-10-14). The reflex: **read the newest `site-deploy.yml` run's conclusion at boot
(the SessionStart pre-flight prints it) and before merging anything under `site/**` or
a `scripts/v4_build_*.py` generator** — a `failure` there means the merge will deploy and
vanish; fix the gate-failing surface first. The workflow's `paths` exclude `scripts/`,
so a generator fix needs `gh workflow run site-deploy.yml`, and its conclusion is read
too. Verify a site change by the live page's content, never by the merge.

## 3. Squash-merge drops unpushed commits — verify before merge, `cdk diff` before deploy

A squash captures whatever is on the **remote PR branch** at merge time, not the local
worktree HEAD. Unpushed local commits vanish from history even though their built
output may already be live — leaving `main` both behind production and red.

- **Before squash-merging** a long-running branch (especially after deploying from the
  worktree): `git log --oneline origin/<branch>..HEAD` must be empty (nothing local
  unpushed). After merge, spot-check `git cat-file -e origin/main:<a-late-file>`.
- **`cdk diff` before EVERY deploy, and READ it.** A `[-]` / `destroy` of a resource
  you didn't touch means **main is behind live** — deploying would silently revert a
  working feature (this is how the dropped `ChronicleApproveSchedule` rule was caught,
  2026-06-29).
- **Never trust "main == live"** after a squash-heavy session. Verify the dangerous
  part: `git diff --stat origin/main..<live-branch> -- lambdas/ cdk/` (site/docs drift
  is cosmetic; lambda/cdk drift regresses on deploy).
- **Reconcile without replaying commits:**
  `git reset --hard origin/main && git checkout <localtip> -- . && git commit` (the net
  working-tree delta as one commit).

- **Doc-sync literals are not part of this reconciliation.** `/reconcile-branch` cites this
  section, but since #3101 the discovered counters live in ONE generated file
  (`lambdas/web/platform_counts.py`) that no branch may carry — so a merge-order conflict on
  a counter should no longer exist. If you hit one, the branch is carrying a file it should
  not be: `git checkout origin/main -- lambdas/web/platform_counts.py`, then let the bot
  regenerate on `main`. Policy lives in §4a1/§4c; the read-it command is in the "Facts that
  drift" table.

- **The bot-owned invariant (#3984).** `lambdas/web/platform_counts.py`,
  `model/platform_model.json` and `docs/DEPENDENCY_GRAPH.md` have ONE writer: the reconcile
  job on `main`. No gate reds a branch for `~` (bot-owned) drift in them — `sync_doc_metadata.py
  --check` and `generate_platform_model.py --check` exit 0 with a `pending-reconcile` notice
  off main (`deploy/doc_drift_verdict.bot_owns_pending_drift_here`), the stats/model
  byte-equality tests skip visibly off main naming both values, and the pre-commit hook
  restores the counter to HEAD off main instead of staging it. `!` (human) drift — a rule
  that matched nothing, a missing marker pair — still reds everywhere. The strict exit 3
  survives in exactly one place: `main` with no bot following (a laptop on main, a
  `workflow_dispatch`). **If you find a counter in a branch's diff, the guard that let it
  through is the bug** — fix the guard, not the branch. Session AN resolved this conflict
  by hand eight times in one night; 33 non-bot commits touched the counter in the ten days
  before the fix.

Source: #216, then the 2026-06-29 recurrence (`feedback_squash_merge_drops_unpushed_commits`).

**A docs-only push could red every PR while main's badge stayed green (#2899 class) — CURED 2026-09-01 by #3378.** ci-cd.yml's push-to-main `paths:` filter used to decline a docs/CLAUDE.md-only commit, so a tree-evaluated gate that the commit tripped (the as-of-future-date budget scan, any doc-facts assertion) never ran on main — it ran on every PR's merge ref instead, as one identical red across unrelated PRs. **There is no longer a `paths:` filter on that trigger: every push to main mints a real verdict** (see §4a0). Three consequences worth keeping: (a) the wrap's `pytest tests/test_doc_facts_budget_2899.py -q` on the FINAL tree is now belt-and-braces rather than the only defence — keep running it, because catching a red before pushing still beats catching it after; (b) at boot, several PRs sharing ONE failing test still means suspect main's tail first, though it is now a genuinely red main rather than an untested one; (c) `check_main_green`'s `path-filter-skip` state is **unreachable for ci-cd on main**, so a zero-run HEAD there is unambiguously a swallow — the classifier still implements the state for other workflows and for the recorded incidents its tests replay.

## 4. CI gate ordering — one job, independently-reporting gates

CI's `Lint + Syntax Check` job runs its gates in order —
`flake8 (enforced subset) → black → ruff → mypy → py_compile → lambda_map coverage →
content-policy` — but since #749 every gate after flake8 carries
`if: always()`, so **each gate runs and reports even when an earlier one is red**: one
push surfaces ALL violations at once. (Before #749 the steps were strictly sequential —
the first red stopped the job and MASKED every later gate, so debt surfaced in layers,
one push per layer. That masked-gate class bit twice on 2026-07-08 alone.) Gating is
unchanged: any red gate still fails the Lint job, and `plan` (→ `deploy`) `needs` Lint
as well as `test-critical`, so a **red Lint still blocks the deploy chain** — it just no
longer hides the other gates' findings. NB: `always()` steps also run after a
cancellation. Since #4252, Lint, `test-critical` and `test` all start once `reconcile`
is done and run side by side. Nothing waits on Lint except `plan` and `notify-failure`.
A red Lint therefore no longer skips the two test jobs, but it still holds `plan`.

**A `cancelled` CI/CD rollup is NOT a superseded push — read the JOBS (#3530).** This
paragraph used to say a cancel "only happens on a manual cancel" under
`cancel-in-progress: false`. That was false, and both green-readers believed it. Since
#2009 the **workflow**-level concurrency group carries `${{ github.run_id }}`
(`ci-cd.yml:129`), so it is unique per run and nothing supersedes a CI/CD run at all. The
one canceller left is the `deploy` job's own group `ci-cd-deploy-${{ github.ref }}`
(`ci-cd.yml:861-862`): GitHub allows exactly one *pending* entry per group, so a newer
run's Deploy **evicts** the older run's still-pending Deploy, that job concludes
`cancelled`, and the whole run rolls up `cancelled` — no matter what the validation jobs
above it already concluded. Two merges inside one deploy-lease window is every merge-train
session. Live 2026-09-04, three runs in one night: `33843452894` and `33843742114` both
rolled up `cancelled` with `test / Unit Tests` FAILED and were invisible to
`check_main_green.py` / `check_ci_warnings.py`; `33844077590` was the same red but its
Deploy concluded `failure`, so only that one was seen. **The verdict is the run's job list,
never the rollup** — `scripts/ci_run_verdicts.py` owns that predicate and both readers
import it. Reading one by hand is the same move:
`gh run view <id> --json jobs --jq '.jobs[] | "\(.conclusion)\t\(.name)"'`. (Distinct from,
and additional to, the `timeout-minutes` kill GitHub *also* renders as `cancelled`, whose
tell is the job annotation — `reference_job_timeout_renders_as_cancelled`. #3678 gave that
tell a `CANCELLED_TIMEOUT` verdict of its own in the same module — `job_hit_its_own_timeout`
compares a job's own duration to its declared ceiling from `ci_job_timeouts.py` — wired into
both `classify_cancelled_run` (fed with `timeouts_by_job_name`) and, for the PR-checks lane
which never carries a `jobs` array, the check-level `classify_cancelled_check`/
`deploy/wait_pr_green.sh`'s `CANCEL-DIAGNOSIS` line. Re-derive the `timeout-minutes` ceiling
itself with `python3 scripts/check_job_timeout_headroom.py` — it reds when any job's cap
sits below its own measured p95 x headroom.)

**The doc/wiki gates are NOT in this job — they live in `Docs CI` (#1908).**
`sync_doc_metadata --check`, `check_doc_links`, `check_doc_tombstones`, `check_doc_facts`,
`check_doc_index --strict` and `generate_adr_index --check` used to run here *as well as*
in `docs-ci.yml`. That duplication was one-way-broken: a gate could fail inside CI/CD, but
the fix for any of them is a **docs edit**, and `docs/**` is not in `ci-cd.yml`'s path
filter — so the fix could not re-run the workflow it fixed. `check_main_green.py` reads the
**CI/CD workflow only**, so main kept reporting the stale failure until someone ran a manual
`workflow_dispatch`, which also runs Plan → Deploy and therefore charged a *documentation*
fix a production approval. It fired three times in three days (#1900, #1906, #1914).
`docs-ci.yml` now owns them outright and triggers on **both** halves of the doc↔source
coupling (`docs/**` plus `lambdas/** mcp/** config/** cdk/** tests/**`), so code-push
coverage is unchanged — the gate simply lives where its fix can clear it. Two traps to
respect there: `docs-ci.yml` must keep **`fetch-depth: 0`** (on a shallow clone
`check_doc_index.py` *silently skips* the #973 engine-doc drift gate and reports a green it
did not earn — that was live until #1908), and its `push`/`pull_request` path lists are
duplicated by hand because GitHub Actions has no YAML anchors.
`tests/test_docs_ci_owns_doc_gates.py` enforces all of it.

**Run the exact gates before pushing** (over `lambdas/ mcp/ cdk/ tests/ scripts/ deploy/`):
```bash
black --check .
python3 -m ruff check .
python3 -m pytest tests/test_mypy_clean_modules.py     # the mypy-clean module set
```
CI pins specific tool versions. **Since #2609 there is exactly ONE place they are
written down — `requirements-dev.txt`** — so read them from there and never quote a
number here: `grep -E 'black==|ruff==|mypy==' requirements-dev.txt`. The workflows no
longer carry a second copy; each install step names the packages it needs and resolves
the versions at run time:

```yaml
- name: Install lane dependencies
  run: |
    PINS=$(python3 scripts/ci_pins.py pytest boto3 botocore black hypothesis pyyaml mypy ruff)
    pip install $PINS
```

To see which lane installs what: `grep -rn 'ci_pins.py' .github/workflows/`.
An unknown package name is a hard error from `scripts/ci_pins.py`, never a silently
unpinned install. **This is what makes a Dependabot dev-tooling bump land green with
no hand-edit** — before #2609 the bot changed `requirements-dev.txt` and the CQ-01
guard correctly failed until a human hand-edited 28 literal declarations across 8
workflow files, so bumps got deferred and the pins rotted. The prior advice here
("grep the whole workflows directory; match the *CI* version when they disagree") was
right for a two-copy world and is now obsolete: two copies cannot disagree when there
is one copy. `tests/test_ci_pin_consistency.py` runs the command above verbatim from
this page, fails if any workflow re-introduces a literal pin, and fails if a workflow
asks the resolver for a package `requirements-dev.txt` does not pin. **Bumping an
action SHA (`uses: owner/action@<sha>`) is a separate problem** — different Dependabot
ecosystem, different pin syntax, no second copy — and is untouched by this.

**The CDK toolchain is pinned both directions too (#814, R22-MOD-01).** Before this
fix, `ci-cd.yml`'s `npm install -g aws-cdk` had no version (always latest CLI) and
`cdk/requirements.txt` was floor-only (`aws-cdk-lib>=X`), so a fresh CI install could
silently pick up an untested CDK release and red a routine push. Both are exact pins,
and since #2760 the CLI's version of record is `cdk/package.json` (`aws-cdk`
devDependency): `ci-cd.yml` resolves it at install time and Dependabot's npm
ecosystem bumps it — one copy, no hand-bump (the old "bump the `ci-cd.yml` literal by
hand" step let the pin sit months stale, the #2468 incident). Discover them all —
`grep -E 'aws-cdk|constructs==' cdk/package.json cdk/requirements.txt
requirements-dev.txt .github/workflows/ci-cd.yml`. Dependabot proposes both halves
(`chore(deps-cdk)`); land lib and CLI bumps as deliberate PRs. **No
`cdk/package-lock.json`, on purpose (#5514):** `cdk/package.json` is a
version-of-record only — no workflow runs `npm install`/`npm ci` in `cdk/`, they run
`npm install -g "aws-cdk@${CDK_CLI_VERSION}"`, and the CLI ships with no
dependencies (`npm view aws-cdk@<v> dependencies optionalDependencies
bundleDependencies` → `{}`, checked 2026-11-10 on 2.1146.1). A lockfile would be read by
no install path and pin nothing. Revisit if a workflow ever installs FROM `cdk/` or the
CLI grows a dependency.

**CI-parity test runs need FAKE creds, not absent ones.** CI's runner has no valid AWS
credentials, but `env -u` alone lets boto3 fall back to the `[default]` profile and
silently query prod. Present-but-invalid beats absent:
```bash
env -u AWS_PROFILE -u AWS_SESSION_TOKEN AWS_ACCESS_KEY_ID=FAKEKEY AWS_SECRET_ACCESS_KEY=FAKESECRET \
  python3 -m pytest tests/ -q --ignore=tests/test_integration_aws.py
```
(Never set `AWS_PROFILE=` empty — boto3 raises `ProfileNotFound`; always `env -u`.)
Source: `reference_ci_masking_and_creds`.

**This now RUNS in CI, it is not only written here (#3608 box 5).** `ci-cd.yml`'s
`test-critical` job executes the deploy-critical lane under that exact invocation and
adds a step, *AWS creds parity — no real credentials resolvable*, which runs
`scripts/verify_fake_creds_parity.py`: it fails if boto3 resolves anything but the fake
pair, if `AWS_PROFILE`/`AWS_SESSION_TOKEN` survived the `env -u`, or if the keys are
absent entirely (absent is the state this convention rejects, not a safe one). It makes
no AWS call and redacts any real key it finds. `tests/test_fake_creds_parity_step_3608.py`
holds this paragraph and the workflow to the same literal, so editing one alone reds.

### 4a0. What gates the MERGE (#1662, ADR-148)

Distinct from §4a (which gates the *deploy*, on push to `main`). Four check-runs are
**required** on every PR to `main` by the `main-required-fast-lane` ruleset:
`Collect + deploy-critical + format` and `Full unit suite (pre-merge, issue 3025)`
(both `pr-checks.yml`), `gitleaks (PR commit range only, not full history)`
(`secret-scan.yml`), and `v9 web gate verdict (www build, required)` (`web-gate.yml`).
These are PR gates with no `paths:` filter and no job-level `if:` other than the web
gate verdict's `always()`, so they report on every PR class including docs-only. The web
gate decides IN-RUN whether the PR touches the www build inputs: out of scope, its build
job is skipped by design and the verdict passes in seconds; in scope, the verdict is the
build's result (failed, cancelled or timed-out = red). Everything else (post-merge
`Unit Tests`, `Lint + Syntax Check`, CodeQL, visual QA, the API-before-frontend check
and the path-filtered gates) stays **advisory / post-merge**. Auto-merge is on: arm the
PR once, GitHub lands it when those four go green.

**What the required fast lane runs (#4251):** collection + `deploy_critical` under xdist
+ mypy/black/ruff + bundle-boot. The wider `premerge` selection (behaviour suite +
structural gates) runs on the same PR in `Full unit suite (pre-merge, issue 3025)`.
**Owner ruling 2026-09-29 (#4251, PR #4441, option (a)): that context is REQUIRED.**
Without it, auto-merge could land a PR whose behaviour tests are red once the fast
lane stopped carrying them. The cost is the required wall-clock: the full suite's p95
is ~19 min (`typical_seconds` in `deploy/github_posture.json`, written by
`deploy/write_lane_posture.py --measure`), against the fast lane's ~7.5 min. The two
jobs run in parallel, so a PR waits for the slower one. The ruleset change is applied
by `python3 scripts/apply_branch_protection.py --apply` after this lands (driver-run).

The trap to know: a required check matches by check-run *name*, and "never reported"
is not distinguishable from "failed". Adding a `paths:` filter to either workflow,
`if:`-gating its job, or renaming the job leaves PRs stuck on "Expected — Waiting for
status to be reported". `tests/test_branch_protection_spec.py` reds on exactly that.
Desired state: `deploy/github_posture.json`. Writer: `scripts/apply_branch_protection.py`
(`--check` to verify, `--apply` to fix). Never edit the ruleset in the GitHub UI.

**On `main` itself, ci-cd.yml has NO push `paths:` filter (#3378, 2026-09-01).** Every
push to `main` runs the pipeline, so every tip earns its own verdict instead of inheriting
the last one. Do not re-add a filter: `tests/test_ci_main_push_coverage.py` reds on it, and
the reason is that every previous version of that list was wrong in the same direction —
DEVOPS-01 (2026-06-30) added `cdk/ci/config/workflows` after IAM and alarm changes reached
main with no pipeline; #2881 (2026-08-18) added `deploy/` after the file that gates every
site deploy earned exactly one run; `scripts/**` was never on it at all, though the lint job
black-checks that directory. **The list was the defect.**

What it costs, measured rather than assumed (run `33459108973`): ~39 min wall on the
critical path and **$0** — the repo is public on `ubuntu-latest`, where standard runners
bill no minutes. It adds **no deploy and no AI spend**: `plan`'s deploy matrix diffs only
`lambdas/ mcp/ mcp_server.py`, so `has_deploys` is false for a docs-only push and the
`deploy` job's `if:` is false; `visual-qa` carries `needs: [reconcile, deploy]` with no
`always()`, so a skipped dependency skips it and the Bedrock vision gate never fires.

Two consequences to expect. A `site/**`-only push now runs the `reconcile` job (§4c), which
dispatches `site-deploy.yml` if the generators dirty `site/**` — wanted, terminates via the
`[skip-reconcile]` guard, and only fires when the pushed tree was already stale. And the
`Unit Tests` job now runs on every push, which raises total runner time and the queueing
term the duration budget is mostly made of (#3403).

### 4a0b. The direct push — docs only; code lands through the premerge lane (#3528)

The ruleset in §4a0 binds PRs, and its only bypass actor is the owner's account
(`bypass_mode: always`), so an owner-authenticated direct push to `main` meets no required
check at all. The forensic RCA of 2026-09-05 (class 1) measured the cost: 302 of 613 commits
since 08-22 were direct pushes that met only a formatter, and 26 of 29 red Unit-Test runs on
`main` were direct pushes. The fix is a refusal, not a second test gate:

- **`bash deploy/agent_commit.sh --push "<msg>" <paths>`** commits, then pushes the current
  branch to its own name. On a lane branch that is all it does.
- **On `main`** it first runs `deploy/direct_push_gate.py` over everything the push carries
  (`origin/main..HEAD` + the index). Any path outside `DOCS_CLASS` (docs/**, README.md,
  CLAUDE.md, .claude/README.md, .claude/skills/**, .claude/agents/**, and the generated
  `lambdas/web/platform_counts.py`) is **refused by name** — open a PR. A docs-only push runs
  the Docs-CI gates **derived** from `docs-ci.yml` by `scripts/ci_gate_commands.py`, in
  parallel, and is refused on any red.
- **`RESTART_PIPELINE=1`** is the reset pipeline's one sanctioned code push: the same gates
  plus #3529's derived artifact-reader pytest leg (and `node --test`). An empty derivation is
  `UNEVALUABLE` (exit 2), never a pass.

`ci_gate_commands(workflow)` is the one workflow→argv derivation; `restart_verify_gates.py`,
`wrap_gates.py` and `direct_push_gate.py` all read it, and
`tests/test_ci_stand_ins_derive.py` enumerates every `scripts/`/`deploy/` module that runs
`git push` and reds on one that does not derive (or is not a declared never-`main` exemption).
The honest bounds: this is client-side — a bare `git push origin main` is not stopped here —
and the docs stand-in is a superset of Docs CI, not of CI/CD's Unit Tests, which also run on a
docs push.

**What a push to `main` does NOT re-run (#4252).** A push to main re-proves only what no
required PR check already proved. The decisions:

- **black / ruff / mypy in `ci-lint.yml` are CONDITIONAL, not removed.** They are skipped
  only when the push is exactly one GitHub squash merge of a PR: a push event, the pushed
  sha is the tree under test (no reconcile commit on top), one commit with one parent
  whose parent is `github.event.before`, committed by `noreply@github.com`, and a subject
  ending `(#N)`. The `Install black + ruff` step decides and prints its reason; a step
  that cannot decide leaves the gates on. Every other push runs them: the reconcile
  bot, the reset pipeline, a direct docs push, a dispatch. Residue, stated: the
  ruleset's owner bypass can merge past a red required check, and a mypy break that
  exists only in the union of two PRs (strict status checks are off) is not re-checked
  on main. It reds the next PR's fast lane, which type-checks the merged tree.
  The decision is folded into an existing step on purpose: a new step would slide every
  positional `ci::ci-lint.yml::lint::N` census id after it.
- **gitleaks in `ci-lint.yml` stays unconditional.** `secret-scan.yml` is
  `pull_request`-only, so this is the one scan of a direct push, and it costs about 3s.
- **The deploy-critical lane (`test-critical`) stays unconditional.** The required fast lane
  ran the same `deploy_critical` selection on the PR, but on the PR's merge ref. That ref is
  the pushed tree only when the PR head already contained main. In the 20 squash merges
  `ad9d77fff..3772618e8`, 5 landed a tree equal to their PR head's. The other 15 landed on a
  moved base, and a moved-base union is what this deploy gate exists to catch (#4304 +
  #4317). What changed instead is the ordering: `test-critical` and `test` no longer
  `needs` Lint. They run beside it, and `plan` still needs both Lint and `test-critical` (above).
- **`ci-test.yml`'s eleven single-file pytest steps are gone.** Every one of those files
  also ran in the coverage passes. The labels survive as named sections that
  `scripts/ci_test_sections.py` prints from the passes' JUnit XML, with a failure
  annotated by its old step name.
- **`dependabot-validate.yml` is gone.** `dependabot-automerge.yml` fires on a completed
  `PR checks` run. It merges only when that run concluded `success`, which needs every
  pr-checks job including the full suite. It also checks that the PR head is still the
  sha that went green and that the required contexts plus `Full unit suite (pre-merge,
  issue 3025)` are `success` on it. The full suite is now a required context too
  (§4a0, #4251); the explicit check is kept because automerge must never outrun a
  ruleset apply that has not happened yet.

### 4a. The deploy-critical test lane — what gates the deploy (#416, ADR-117)

Since ADR-117, `plan` (and therefore `deploy` + the reader-facing visual-QA gate)
depends on the **`test-critical`** job — a fast, fully-offline pytest subset — **not**
the exhaustive `test` suite. The full suite still runs on every push (job `test`,
parallel), still reds main, and still fires `notify-failure`; it just no longer skips
the deploy chain. The subset is selected by the **`deploy_critical`** pytest marker
(registered in `pytest.ini`) and run as `pytest -m "deploy_critical and not integration"`.

**Inclusion criterion (apply it deliberately — don't let the lane rot):** a test is
`deploy_critical` **iff its failure means the deploy artifact or its wiring is broken,
or a core honesty/safety contract the running system depends on is violated** — i.e. it
validates the *deploy contract*, not product/data correctness or AI narrative quality.

**In the lane** (module-level `pytestmark = pytest.mark.deploy_critical`):

| File | What it guards |
|------|----------------|
| `test_wiring_coverage.py` | every Lambda wires the required safety modules; every MCP tool registered |
| `test_mcp_registry.py` | MCP registry integrity |
| `test_role_policies.py` | static IAM policy correctness (KMS/secret scoping, no wildcards) |
| `test_iam_secrets_consistency.py` | IAM secret ARNs ↔ known-secrets list |
| `test_secret_references.py` | Lambda secret-name literals (Todoist-style outage guard) |
| `test_cdk_handler_consistency.py` | CDK handler names match source modules |
| `test_cdk_s3_paths.py` | CDK S3 path correctness |
| `test_ddb_patterns.py` | DynamoDB single-table access-pattern rules |
| `test_lambda_handlers.py` | handler existence / syntax / signature (I1–I6) |
| `test_lambda_map_imports.py` | mapped handlers' imports resolve inside the real build_bundle.py bundle; `cdk_only` annotations correlate with a genuine sibling dependency (I7–I8, #799) |
| `test_ai_output_faithfulness.py` | deterministic AI-output honesty gate (anti-fabrication / er03_gate wiring) |

**Deliberately excluded** (still run in the full suite, still red main, must **not** gate
deploy): statistical-rigor tests, narrative/AI-quality judgement, doc-drift, and
content/data-correctness. Adding a file to the lane = add `pytestmark =
pytest.mark.deploy_critical` **and** a row here; keep the two in sync. Confirm the lane
after any change: `python3 -m pytest tests/ -m "deploy_critical and not integration" -q`.

### 4a1. What to run BEFORE opening a PR — and what it does not tell you (#2924)

**The command:**

```bash
python3 -m pytest tests/ -m "premerge and not integration" -q
```

That is the *merge-relevant* selection: since #4251 it is split across `pr-checks.yml`'s
two jobs. The **required** `Collect + deploy-critical + format` runs only its
`deploy_critical` part (`-m "deploy_critical and not integration and not serial" -n auto
--dist loadfile`, then the `serial` complement in one process — empty today, so that pass
exits 5 and the step forgives exactly that code). The rest of `premerge` runs in the same
PR's `Full unit suite` job, which runs the whole tree and is **not** required (§4a0).
Before #4251 the fast lane ran all ~12.5k premerge tests and the full-suite job ran them
again; the fast lane took 12–13 min for it (`gh run view <id> --json jobs`).
`tests/test_premerge_lane.py` holds both halves: the fast lane's partition over
`serial`, and the full-suite passes selecting every premerge test.

Membership is **derived**, not listed: `tests/conftest.py` applies `premerge` to every
`tests/*_behavior.py` file, to everything `deploy_critical`, and to the structural gates
in `_PREMERGE_EXTRA_FILES`. The marker stays: `deploy/merge_train.sh`, the reset
pipeline and `docs-ci.yml` still name it. To reproduce only the required check locally:
`python3 -m pytest tests/ -m "deploy_critical and not integration" -n auto --dist loadfile -q`.

**What it does NOT do: predict main.** It covers the *merge* gate. The lane that reds
`main` is the full `Unit Tests` job — ~1,320s (#2692) — and no cheap local subset honestly
predicts it. A green run here means "the required check should pass," never "main will
stay green."

**Retired here: the five-file "168-test structural set."** Until 2026-08-21 every agent
brief and session plan told the implementer to run five hand-listed paths
(`test_drift_sentinel`, `test_gate_registry_1349`, `test_gate_census_2578`,
`test_module_size_guard`, `test_conformance_guard_2844`) and treated `168 passed` as
licence to merge. That set was written down nowhere in the repo — oral tradition with a
number attached — and was **not derived from anything**, so it could not notice a sixth
gating test appearing. It went green through four consecutive main-reds in two sessions:

| date | what the 168 missed |
|---|---|
| 2026-08-19 | a test `import`ing `aws_cdk`; CI does not install it, so the job died at *collection* |
| 2026-08-20 | `alarm_count` drifted past `test_platform_stats_truth.py`'s ±5 tolerance |
| 2026-08-20 | stale `docs/DEPENDENCY_GRAPH.md` (`test_platform_model_drift`) |
| 2026-08-20 | `test_check_alarm_citations.py`'s three-name pin, redded by a *correct* registry prune |

Four for four the failing test was outside the five, and the misses cluster on counts,
derived artifacts and registries — exactly what a "structural set" *sounds* like it
covers, which is why the green read as reassuring. Use the `premerge` marker instead; it
is a strict superset of all five.

**The blind spot that widened the derivation (#2924).** `_PREMERGE_EXTRA_FILES` is
guarded by a derivation (`tests/premerge_derivation.py`, #2372) that flags any
non-behaviour `test_*.py` file sweeping the tree. It read only each test file's **own**
source text — so a guard that factors its sweep into a sibling helper module was
invisible, containing no sweep idiom, only an import. `test_conformance_guard_2844.py`
— the charter conformance guard, the fleet-wide derivation-guard primitive
`docs/CHARTER.md` names — is that shape, landed 2026-08-17, was classified nowhere, and
**ran post-merge-only while sitting inside the command everyone called a pre-merge
check.** The detector now also follows imports into sweeping `tests/` helpers; that
found 22 unclassified files (20 added to the lane, 2 excluded with reasons).

**Owner:** whoever changes the pre-merge lane owns this section. Adding a structural gate
= add a `# premerge-gate: <reason>` line (line start) to the test file **in the same PR** (#4270: `_PREMERGE_EXTRA_FILES` is derived from that marker, not hand-listed) (a guard whose verdict depends only
on the repo tree has no business running after the merge). If you find yourself hand-listing
test paths in a brief again, that is the defect this section exists to stop.

**What a test-adding branch owes — nothing (#2982).** It used to owe a `test_count` stamp
it was forbidden to make. `docs-ci.yml`'s `pull_request` filter carried a blanket
`tests/**`, so *any* PR that added a test ran `Wiki drift gates`, which reds when
`test_count` (then in `docs/TESTING.md` + `lambdas/web/site_api_common.py`) is stale — while
`deploy/agent_commit.sh` **deliberately refuses** to stamp that literal on a branch,
because a global counter in a feature PR is a guaranteed conflict against every concurrent
PR that also added a test (§4c; #2372 lost five PRs to it on 2026-08-08). The command
above cannot see the failure either: the gate lives in a workflow the `premerge` marker
does not cover. Three PRs paid a full CI round-trip to it in one session.

Resolved by dropping `tests/**` from that **`pull_request`** filter only, and listing the
two files a doc gate genuinely reads as fact sources (`qa/qa_manifest.py` → `PAGES`,
`qa/leak_token_sweep.py` → `JSON_ENDPOINTS`) plus `tests/test_platform_stats_truth.py`.
The **`push`** trigger keeps `tests/**` unchanged, so main is still fully gated and the
reconcile bot still owns the counter — which is §4c's division of labour, not an exception
to it. `tests/test_docs_ci_owns_doc_gates.py` pins both halves: the asymmetry is the only
one permitted, and every `tests/<file>.py` a gate script reads must be on the PR trigger,
*derived from the gate scripts* so a new coupling fails instead of silently losing its gate.

Editing a doc still owes the stamp: a PR touching `docs/**` runs these gates on its own
merits. Run `python3 deploy/sync_doc_metadata.py --apply` once, immediately before pushing.

**And where the counter lives is the other half (#3101).** #2982 stopped the *trigger*
from firing; the *collision* survived it, because the counter was still a committed line
inside two files branches edit for real reasons — `PLATFORM_STATS` in
`lambdas/web/site_api_common.py` (a hot shared module 134 endpoints import) and
`docs/TESTING.md`. So a PR that legitimately touched either — and every substantive PR
touches `docs/**`, which per the paragraph above *owes the stamp* — carried a global
counter it could not separate from its own diff. Measured on the 2026-08-23/24 merge
train: ~3–4h of serial reconcile rounds across 15 PRs, two of them needing 2–3 rounds
each.

The counter now has **exactly one committed home**: `DISCOVERED_COUNTS` in
`lambdas/web/platform_counts.py`, a generated module that exists for no other purpose and
is spliced into `PLATFORM_STATS` at import. `docs/TESTING.md` states the count as derived
and names where it comes from instead of quoting a number (since #4250: the bundle stamp,
§4c). So running
`sync --apply` before pushing a docs PR now produces a counter diff that is *separable* —
in a file the branch has no reason to commit, and which `agent_commit.sh` refuses and
restores. **A test-adding PR touches zero lines any sibling PR touches.** Everything
downstream is unchanged: `--check` still reds on a wrong count, `test_platform_stats_truth`
still pins the served dict, and the reconcile bot is still the single writer on `main`.
`tests/test_doc_literal_conflict_surface_3101.py` holds the invariant — a counter growing
a second committed home fails, rather than quietly reopening the surface.

### 4a2. The closure contract — what a valid issue close requires (#3318)

The backlog's opening side has had a contract since ADR-099 (filer, score line, body
shape, liveness floors — `scripts/check_backlog_hygiene.py`). The closing side had none,
and Session K's audit (2026-08-30, every closure since 08-16) found 5 escapes in ~60
closes: a stray `Fixes` that closed #2848 while its author wrote "stays OPEN" *after*
`closedAt`; a scope assertion posted hours after #2670 closed; and three closing comments
naming a residual in prose with no carrier (#2938, #2921, #3208 — the #2845 shape that left
the week plan's core work with no open issue). The handover's residual queue, which HAS
the `not-work — <home>` rule (#1340, wrap (e4)), audited clean the same night.

The rules below are **rendered from the registry** (`python3 scripts/closure_contract.py
--render`); `tests/test_closure_contract_3318.py` holds this block byte-equal to the
render, so the doc cannot drift from what the detectors enforce. Two detectors make it
fail: `scripts/closure_sweep.py` (the close, audited — session-scoped at wrap (e8), a
30-item sample in `/sdlc-review`) and `scripts/check_pr_closing_set.py` (the PR's closing
set, asserted on `deploy/wait_pr_green.sh`'s merge-eligible verdict — the last read of
the body before `gh pr merge`, which is why the seam is the watcher and not
`pr-checks.yml`, which does not fire on a body edit). **Posture: advisory** — every
finding prints, nothing exits non-zero — until the flip bar in the registry docstring is
met on real wraps and real merges (the ADR-108 / #1872 discipline: flip on a measurement,
re-measured at flip time, never on the calendar).

<!-- BEGIN GENERATED: closure-contract — scripts/closure_contract.py --render (#3318); do not hand-edit -->

A close is valid when ALL of these hold (registry: `scripts/closure_contract.py`; posture: **warn** — see the flip bar in the registry docstring — except `no-live-proof`, `unhomed-residual`, armed **block** whatever the posture and not disarmable by the env override):

1. **`outcome-verdict`** — Every close carries the ADR-099 closing comment — `**Shipped:** …` + `**Outcome:** <realized|partial|not-realized> — …` — written by the session that merged (wrap step (e8)). A close with no verdict is a silent close. EXEMPT: an instrument's own ledger row (`is_instrument_ledger`) — a bot filed it, no human ever commented, and it carries no `type:` taxonomy, so there is no human closure for a verdict to describe. *Detector:* `scripts/closure_sweep.py` → `no-outcome-verdict`.
2. **`residual-homed`** — A closing comment that names a residual disposes it to EXACTLY one home: a carrier issue `#N`, a fold onto a named open issue `#N`, or an explicit `not-work — <home>`. This is the handover's residual-queue rule (#1340, wrap (e4)) applied symmetrically to the close — a `partial`/`not-realized` verdict with no home is the #2845/#3208 shape. *Detector:* `scripts/closure_sweep.py` → `unhomed-residual`.
3. **`no-post-close-assertion`** — Nothing substantive is said on an issue after it closes. A non-bot comment later than `closedAt` + the grace window that is not the closing verdict is a structural event — the issue was still being worked, or the close was wrong (#2848, #2670). A post-close comment saying the issue stays open / must reopen / is not met is a contradiction on record. *Detector:* `scripts/closure_sweep.py` → `post-close-comment`, `post-close-assertion`.
4. **`epic-after-children`** — An epic closes only after its child set is reconciled — no open issue still declares `**Epic:** #N` — and is judged by its Outcome sentence, never by child count (`docs/OPERATING_DISCIPLINE.md` §2.2). *Detector:* `scripts/closure_sweep.py` → `epic-children-open`.
5. **`closing-set-declared`** — A PR's closing set — every `Fixes/Closes/Resolves #N` in the body AND in every commit message — equals the lane's declared target (the `issue-N-*` branch, or `--target`), the body and the commits agree, GitHub's own linked set agrees with the parse, and no member is a `type:epic`. The stray-`Fixes` class: #3222 (PR #3226), #2848 (PR #3253). *Detector:* `scripts/check_pr_closing_set.py` → `declared-target-mismatch`, `body-commits-disagree`, `github-parse-disagree`, `epic-in-closing-set`.
6. **`live-proof-before-close`** — An INSTRUMENT — an alarm, gate, sweep, judge, ledger, scheduled job or fail-soft write — closes on its first non-degraded LIVE output, never on the merge. Its PR carries `Refs #N`, not `Fixes #N`, and names the output it will be closed on; the closing comment carries `**Live proof:** <UTC instant> — <where>` (or the same proof in specific prose: a dated instant and where it was seen, owner ruling 2026-12-10). `Fixes #N` is for product/config/doc fixes a live curl can prove after deploy. Class 3 of the 2026-09-05 forensic RCA: INT-1 (49 days), G-3 (28), OBS-1 (30+), CPO-2 (21 runs) all read CLOSED while non-functional. *Detector:* `scripts/closure_sweep.py` + `scripts/check_pr_closing_set.py` → `no-live-proof`.
7. **`close-the-shipped`** — A merged commit that names an open issue in its SUBJECT has either closed it or said why not. Detector B catches a PR closing too MUCH; this is the other direction — the fix ships, the keyword is forgotten, and the issue sits open until a human re-reads it. Session AF swept 40 open issues by hand and found 11 already fixed by a merged PR (open 7-17 days); TEN named the issue in the merge subject with no closing keyword (#3812). An instrument held for its live proof (`closure:live-proof`, or `**Closure class:** instrument`) and a `type:epic` are correctly unlinked and are NOT findings. A finding is a question for a human, never a closure. *Detector:* `scripts/check_unlinked_closures.py` → `shipped-unlinked`.
8. **`partial-is-not-a-close`** — A PR body that still carries an unchecked acceptance box (`- [ ]`) does not carry a closing keyword; and a closing keyword closes regardless of negation or tense (`docs/OPERATING_DISCIPLINE.md` §2.1, §2.5 — #2921 closed itself twice by writing "does NOT close #2921"). *Detector:* `scripts/check_pr_closing_set.py` → `partial-acceptance-close`, `negated-closing-keyword`.
9. **`validated-merge-text`** — The closing set of the text that is ACTUALLY COMMITTED is validated, not only the PR body and branch commits. Detector B's three texts are all pre-merge; `gh pr merge --squash --body-file` (or `--subject`, or the web UI's editable squash box) supplies a fourth that no pre-merge guard has seen. On 2026-09-17 that path retired an owner-gated issue because the custom body's note explaining a removed closing phrase QUOTED the phrase. Two legs: guard_bash.py refuses a supplied message on the sanctioned path, and detector D compares the merge commit's closing set against the PR BODY plus GitHub's computed set — deliberately NOT the branch commits, since a commit-only ref disagreeing with the body is the exact warn that was reasoned past. Each finding carries its MEASURED effect (did this commit actually retire that issue), so a keyword written at an already-closed issue is visibly not the same event as a live retirement. *Detector:* `scripts/check_merge_commit_closures.py` + `scripts/hooks/guard_bash.py` → `unvalidated-merge-closure`.

Structural window: a non-verdict comment more than **10 min** after `closedAt` is a finding; the verdict comment is recognised by its `**Outcome:**` marker, never by timing. Dispositioned escapes are the dated ledger `DISPOSITIONED_ESCAPES` (7 entries) — an entry needs a date and a reason, and comes OUT when the issue is properly re-closed.

The instrument class is derived STRUCTURALLY, never from a title phrase: a `**Closure class:** instrument|product — <reason>` line in the PR body, or the `closure:live-proof` label on the issue (both decisive → block), or AST instrument sites in the PR's changed files — a fail-soft write, an EMF emitter, a CloudWatch alarm, a scheduled job, a `chronic=True` check result — which advise only. Live-proof obligations are going-forward-only from **2026-09-06**, the ADR-099 CONTRACT_SINCE shape.

<!-- END GENERATED: closure-contract -->

### 4b. Visual-QA fires independently of the pipeline (#749)

The reader-facing regression net (Playwright sweep + Bedrock vision QA + the accuracy
gate) exists in **three** places, and the deterministic sweep always covers the full
page set in all three — only the AI-vision layer is tiered (#1428, see below):

- **Pipeline copy** (`ci-cd.yml` job `visual-qa`, `needs: deploy`) — GATES the pipeline
  post-deploy for lambda/CDK deploys.
- **Site-deploy copy** (`site-deploy.yml` job `visual-qa`, `needs: deploy-site`) — GATES
  the auto-deploy-on-merge path for `site/**` changes; the site auto-rollback keys off
  either gating copy's failure.
- **Standalone copy** (`.github/workflows/visual-qa.yml`) — `workflow_dispatch` + daily
  20:07 UTC cron against the LIVE site. Gates nothing, rolls back nothing; a failure
  reds the run + posts to the SNS digest. This is what keeps the net firing when a
  gating copy is skipped (red upstream job, or a push with nothing to deploy).

**Tiered AI-vision cadence (#1428, cost control):** the Claude/Bedrock vision pass is
the expensive part (Haiku, ~$0.001/image); the deterministic Playwright checks are free
(CI minutes only) and are NEVER restricted by this.
- The gating copies (and `web-preview-deploy.yml`'s root sweep) run AI-vision **only on an
  `ai_qa=true` dispatch** since #6340 (owner ruling 2026-11-29) — tier-1 flagship doors
  (`--ai-qa-max-tier 1`, `qa/qa_manifest.py`). Every push and scheduled run passes
  `--ai-qa-skipped "<reason>"`, so the non-run is reported (#4652), never a silent pass.
- The standalone copy's full, untiered AI-vision pass (`--ai-qa`, no tier filter) fires
  only on the Sunday occurrence of its existing daily cron, or on any manual
  `workflow_dispatch` — no second cron was added; the flag is computed at runtime from
  UTC day-of-week (see the workflow's "Determine cadence" step). Non-Sunday daily fires
  still run the deterministic sweep + `--reader-truth` (both full surface, unaffected).
- Budget-tier pauses on the AI-vision pass (`budget_guard` feature `"visual_ai_qa"`,
  internal-QA band, cutoff tier 1) render as an explicit SKIPPED-BY-BUDGET line + the
  `QAPausedByBudget` CloudWatch metric — never a silent skip (D1, mirrors #1440's
  `reader_truth_qa` pattern).

**The QA-depth dial (#1452):** SSM `/life-platform/qa-level` (`full|standard|lean|off`)
scales the NON-gating copies only — the standalone daily run and the weekly WebKit
advisory read it (fail-open to `standard` when unreadable, stated in the run log). The
gating copies (and the PR gates `v4-gate.yml`/`surface-drift.yml`) are **structurally
exempt**: they must never reference the parameter, so the deploy gate can never be
disabled by the dial (`tests/test_qa_level_dial.py` enforces both sides). Dial state
surfaces in the Monday green report and in `/qa` + `scripts/qa_audit.py --live`.
Full semantics: `docs/RUNBOOK.md` § QA Depth Dial.

All three step lists must stay in sync — change one, change all three. Run it on demand:
`gh workflow run visual-qa.yml` (or locally `python3 qa/visual_qa.py --screenshot --ai-qa`,
add `--ai-qa-max-tier 1` to reproduce what an `ai_qa=true` deploy dispatch runs).

**What the site auto-rollback can and cannot reach (2026-08-27).** `deploy/rollback_site.sh`
restores `site/` plus bucket-root `config/` (#3654 — see below); it still touches no
Lambda and no DynamoDB row. The gate that fires it judges `/api/*`
content too, so for any failure sourced from DynamoDB the rollback reverts good static
content, reports success on every step and leaves the defect live (it did exactly that to a
wanted build beat). Since #3352/#3395/#3652 the rollback asks
`qa/visual_qa_verdict.py` first and DECLINES by name on an `api`, `deploy-script` or
`ai-unevaluated` verdict — `ai-unevaluated` being "the AI oracle never returned a
judgement for this page", which reverted every `site/**` merge for a day when it read as
an ordinary rendering defect. Two reflexes: when a gating copy reds, ask **which storage layer
produced the failing content** before trusting the remediation — an `/api/`-sourced truth
finding is a hold-and-page, not a `site/` revert; and after any auto-rollback, **rerun the
FULL workflow**, never the failed jobs only — a failed-jobs rerun greens against the
rolled-back content and ships nothing.

**The rollback's restore set is derived from the deploy's write set (#3654).**
`site-deploy.yml` writes **two** S3 prefixes on every run: `site/` (the canonical
`deploy_site.sh` → `sync_site_to_s3.sh` build, plus the explicit fonts sync) and
bucket-root `config/` (the "Sync bucket-root config/ twins (#2019)" step,
`config_twin_sync.py --apply --strict`). `rollback_site.sh` restores **both** — it
`git checkout <ref> --`s `site/` *and* `config/`, then re-runs `config_twin_sync.py
--apply --strict` against the restored `config/` tree so any twin still on the bad
deploy's bytes is pushed back. `tests/test_rollback_site_coverage_3654.py` pins this as
a set relationship, not a hand-kept pair: it parses `site-deploy.yml`'s literal `aws s3
sync`/`cp` destinations plus its `on.push.paths` trigger list for the write set, and
`rollback_site.sh`'s `git checkout "$REF" -- <path>` restores for the restore set, and
reds if a future new write prefix joins the workflow without a matching restore (or an
explicit LEFT LIVE declaration) — so the two lists cannot drift apart silently again
(the shape that made this invisible for 10 days, #3654's own filing). One case the
restore can never fully close: a `config/` twin the bad deploy **added** (no bytes at
the restored ref to push back) can be re-uploaded once new bytes exist but never
*deleted* — `config/*` is DELETE-protected for `matthew-admin` by bucket policy
(ADR-032/033/046) — so `rollback_site.sh` names any such key explicitly in the run log
("LEFT LIVE") rather than silently leaving it live. This used to point at #2799, which
CLOSED 2026-08-31 as the completed silent-failure-floor epic; a live rule pointing at a
closed issue is a rule with no owner, and #3652 found it that way.

**The v9 deploy waits for the Site API it reads (2026-11-12, run 43124939822).** The v9
build exports its snapshot from, and its smoke judges, the LIVE Site API — whose code ships
only through CI's fleet deploy or `deploy/deploy_site_api.sh`. A merge that changed both
(#5827: a flag flip on an already-registered route) smoke-failed against the old API while
CI sat behind an owner-required IAM diff; the rollback was correctly declined (`api:1`), the
run stayed red. `web-preview-deploy.yml`'s `api-readiness` job now compares the live
bundle's `build_info.json` commit with the commit the Site API owes (the stale-Lambda
dead-man's own derivation) and, when behind, **defers** — nothing synced, nothing rolled
back — instead of waiting. `web-deploy-resume.yml` (every CI/CD completion + every 3 h, #6715) and the
laptop deploy scripts re-dispatch the deferred deploy once the API lands; a deferral older
than 8 h reds the resume run. Break-glass: dispatch with `api_readiness=skip`. Logic and
tests: `deploy/www_api_readiness.py`, `tests/test_www_api_readiness.py`.

**A failed deploy is terminal for the resume loop (#6348).** The resume dispatches a deferred
deploy **once**. If that run fails, nothing re-dispatches it: the resume run names the failed
run, its failed job, its URL and the retry command (a warning and its step summary) and stays
green, because the failed deploy run is the red. The loop moves again on a new deferral, a push
that deploys, or the one deliberate retry — `gh workflow run web-deploy-resume.yml --ref main
-f retry_failed=true` (laptop: `python3 deploy/www_api_readiness.py resume --retry-failed`).
Before this, a failed dispatch was not decisive and the same failure was re-dispatched 22 times
in 15 hours (2026-11-26).

**The legacy `site/**` deploy carries the same gate (2026-11-12 follow-up).** `site-deploy.yml`
(`/coaching/` and every kept shell) reads the same live Site API, so it runs the same
`www_api_readiness.py check` in an `api-readiness` job; not ready → its own `deferred` job
(nothing synced, so `rollback-site-on-failure` cannot fire — rollback still keys on a real
smoke/visual red after a real deploy). `web-deploy-resume.yml` resumes **both** workflows
(`TARGETS` in the module; one API read, one dispatch per deferred target) and the stale alarm
times from the **first** deferral of a streak, so frequent `site/**` merges cannot keep
resetting it. Break-glass: `gh workflow run site-deploy.yml --ref main -f api_readiness=skip`.
`deploy/api_deploy_sequencing.json` is **kept as the secondary line**, not retired: it is
still the PR-time advisory (`scripts/check_api_before_frontend.py`) and the smoke/visual 404
downgrade for what the commit gate cannot see — an UNVERIFIED or break-glass run, and a cached
edge 404 outliving the Lambda deploy. Entries should be rare and short-lived; the stale
`/api/pairs` entry was re-armed with this change.

### 4c. Merge-day derived-artifact drift auto-reconciles on main (#1173)

Concurrent PRs each commit **generator output** (doc-sync literals in
`lambdas/web/platform_counts.py` + doc headers, `site/method/game/index.html`,
`site/assets/js/portrait_data.js`, `site/data/data_sources.json`, the ADR index in
`docs/DECISIONS.md`, the shared chrome block). A PR branched before a sibling's merge
regenerated one of those asserts staleness *after its own squash-merge* — that was the
last recurring red class on merge-queue days. Since #1173, `ci-cd.yml`'s **`reconcile`
job** (Job 0, main pushes only) reruns the enumerated generators on the merged tree
and, when dirty, pushes a `chore(reconcile): … [skip-reconcile]` bot commit; the whole
run then lints/tests/deploys that reconciled sha (`needs.reconcile.outputs.build_sha`).
Only the generator-output **whitelist** may be auto-committed — any other dirty path
fails the job with no commit. The manual `/reconcile-branch` merge-queue ritual is
still valid; the bot is the net under it, not a replacement for pre-merge hygiene.

**A number that moves on nearly every merge is not committed at all (#4250).** The
reconcile bot is for artifacts that change *occasionally*. `test_count` changed on nearly
every merge (7 d to 2026-09-27: 120 of 125 `chore(reconcile)` commits touched it, 70
changed nothing else), and every such push cost a second full CI/CD run and a gated fleet
deploy for one integer. It is now **stamped into the bundle at build time**
(`deploy/build_bundle.py::stage_bundle_counts` → `bundle_counts.json` at the bundle root,
read by `lambdas/web/bundle_counts.py`); in a checkout the reader counts `tests/` live. The
served number is therefore exactly as fresh as the last deploy of the bundle — which is
what `/api/platform_stats` describes. The rule for the next such counter: if a generator's
output would move on most merges, stamp it where the artifact is built, never commit it.

**What still produces a reconcile commit, and what does not (measured 2026-10-01, #4250 box 2).**
A merge whose derived artifacts already match the generators produces no commit: the job prints
`nothing to reconcile` and passes the merge sha through as `build_sha`. #4512 (`a02956e71`) added
tests, and the next commit on main was the next PR, with one `ci-cd.yml` run on that sha.
There were 19 bot commits from #4364 to 2026-10-01. Each one carried the merged commit's own
change to a value that, under #3984, a branch never carries:
- the system model, `model/platform_model.json` + `docs/DEPENDENCY_GRAPH.md` (a new DynamoDB read or write site);
- the gate census count in `docs/PROPORTIONALITY.md` (a gate added or removed);
- the MCP module count in `docs/ARCHITECTURE.md`/`RUNBOOK.md`;
- the ADR count.

None of them was a no-op. None bumped `test_count`; `78a1c9c2f` deleted the leftover literal, once. Each change is occasional (about 1 merge in 6), which
is the bot's intended job. The commit body names the sha it reconciled and the paths it moved, so
the share by cause can be re-measured from `git log --grep='chore(reconcile)'`.

**A bot commit's own run never ships the merge a second time (#4250 box 3, 2026-10-04).**
The bot pushes with a PAT, so its commit gets its own CI/CD run about 40 s after the run that
pushed it. Both runs check out the same reconciled tree. Since #4472 both also read the same
last-deployed base before either has deployed, so both planned the merge's files and both ran
the fleet deploy: four pairs on 2026-10-04 (`9ee097f5a`/`17172a064`, `040638856`/`11f525bdd`,
`968deb0fd`/`5272712f0`, `b1e73c342`/`355289363`), 10–13 min each, the second for a bot commit
that moved one docs line. `check_deploy_deadman.py --deploy-base` now returns the bot commit's
**parent** when that push is a reconcile commit that moves no deployable path itself and the
run at the parent sha is in flight or deployed. That run built this tree and ships it, and the
bot's run plans nothing. If the parent run is red, dropped, missing or unreadable, the ordinary
base applies and the bot's run deploys as before, so it still retries a merge whose own run
failed (`928f4b977`/`6db5d7c59`, 2026-10-05). One gap is accepted: a parent run that was alive
when the bot's run planned and failed afterwards leaves the merge undeployed. That run is red,
the deploy dead-man names it, and the next push's plan carries its files (#4472).

**Re-measured 2026-10-05 03:30Z (`git log origin/main --first-parent`).** 7 days: 22 bot commits
of 164 (13.4 %), none touching `test_count`. Since #4364 (`ccd091c2c`, 2026-09-27): 25 of 186
(13.4 %); one touched `test_count`, the one-time deletion. Since #4498 (`07bc75d17`): 8 of 82
(9.8 %). The trailing 30 days still read 262 of 908 (28.9 %) because 22 of those days predate
#4364; the 30-day figure the issue asks for is first clean on 2026-10-27. By path since #4364:
`docs/PROPORTIONALITY.md` 11, `model/platform_model.json` 9, `docs/DEPENDENCY_GRAPH.md` 8,
`docs/ARCHITECTURE.md` 7, `lambdas/web/platform_counts.py` 6 (`adrs`, `lambdas`, `mcp_tools`).

**When the reconcile job itself reds, check in this order:**
1. **Non-whitelisted dirty path** — a generator wrote outside its declared output.
   Do NOT widen the whitelist reflexively; inspect the generator diff, fix main
   manually (`git pull` → run the generator → review → push).
2. **Push rejected** — as of 2026-07-13 (#1173) "Require a pull request before
   merging" was turned OFF on `main` entirely
   (`gh api -X DELETE repos/<owner>/<repo>/branches/main/protection/required_pull_request_reviews`),
   and classic branch protection on `main` is now **absent** —
   `gh api repos/<owner>/<repo>/branches/main/protection` returns 404
   "Branch not protected" (verified live, not residual). The only control on
   `main` is via **rulesets**, and there are two — check both before assuming a
   PR-gate problem:
   - `main-block-force-push-and-deletion` (id `19162901`, added 2026-07-18,
     #1325) blocks **non-fast-forward pushes and branch deletion only**: no
     required checks, no PR rule, `enforcement: active`, `bypass_actors: []`. A
     normal (fast-forward, non-deleting) push from `github-actions[bot]` —
     including the reconcile bot's commit and a squash-merge — is unaffected.
   - `main-required-fast-lane` (#1662, **ADR-148**, mechanism amended #2198)
     carries one `required_status_checks` rule scoped to the fast lane. A
     required-checks rule blocks **any** ref update whose head has no passing
     checks, including the reconcile bot's DIRECT push — which is why that
     ruleset carries a `bypass_actors` entry. **That entry is a `User` (the
     repo owner), not an `Integration`** — measured 2026-08-07 under two
     separate auths, a `github-actions` Integration bypass actor 422s on this
     personal-account-owned repo ("must be part of the ruleset source or owner
     organization"; `OrganizationAdmin` is documented as N/A off an org too). A
     `User` bypass only covers a push authenticated as that account, so
     `ci-cd.yml`'s reconcile job pushes with the `RECONCILE_PUSH_TOKEN` repo
     secret (a fine-grained PAT owned by the account, `Contents:
     read-and-write` on this repo only), falling back to `GITHUB_TOKEN` until
     that secret is provisioned. **If the reconcile push is rejected, check
     both first**: `gh api repos/<owner>/<repo>/rulesets --jq '.[] | {id,name}'`
     then read the full record for `bypass_actors`, and confirm
     `RECONCILE_PUSH_TOKEN` exists (`gh secret list`). Desired state is
     `deploy/github_posture.json`; re-assert with `python3
     scripts/apply_branch_protection.py --check` (and `--apply` to fix — it
     refuses to run until the secret is provisioned, so a stranding apply is
     structurally prevented). Full comparison of the rejected alternatives
     (classic protection, a fast-lane-PR reconcile) is in `docs/DECISIONS.md`'s
     ADR-148 amendment.
   Otherwise a rejected push means someone force-pushed.
3. **A generator crashed** — same failure the test suite would have shown; fix the
   generator like any red test. Reproduce locally: run the generators from repo root
   on a clean main checkout; `git status` must end clean (they are idempotent).

Two gotchas the design already absorbs — don't "fix" them back in: GITHUB_TOKEN pushes
never retrigger `push` workflows (that's the loop protection), so the job explicitly
dispatches `site-deploy.yml` when the reconcile commit touches `site/**` (otherwise the
regenerated page would be merged-but-not-deployed); and `plan` diffs from
`${GITHUB_SHA}~1` to the reconciled HEAD, so the merged PR's own changes stay in the
deploy plan even with a reconcile commit stacked on top.

**The merge commit's own gate is `pending-reconcile`, not `failure` (#3646).** The
ordering on a push to main is **regenerate → gate → the bot commits**, and the gate
runs on the *pre*-reconcile tree — so between the merge and the bot's commit the
literals are stale by construction. Since #3533 keyed the push concurrency group on the
commit sha, that run is no longer cancelled mid-flight, and every merge concluded an
honest `failure` naming the bot's own future commit (specimens 2026-09-06: merge
`6fedae2dd` → reconcile `5d9173f9e`, `1efec2f99` → `b99394e3e`, `d20a0e959` →
`689c07d56`). `deploy/sync_doc_metadata.py --check` now partitions its drift by owner
and exits **3** (`VERDICT: pending-reconcile`) when every stale record is one `--apply`
regenerates — the `  ~` rewrites. A record `--apply` cannot repair (`  !` a rule
matched nothing, a marker pair missing, a named doc gone) is **human-owned** and still
exits 1: the bot's commit would not clear it, so tolerating it would mint a gate that
can never red. The partition is *not* "is the rule in `RULES`" — a `!` comes from a
rule in `RULES` too. The tolerance is **event-scoped and applied by the script**: only a
push to `refs/heads/main` — where the `reconcile` job is literally the next thing to run
— turns the verdict into a `::warning::` + exit 0. A pull_request, a branch push, a
`workflow_dispatch`, `wrap_gates`, the reset sweep and a laptop all still get the
distinct non-zero **3** and red, so a branch carries its own regenerated literals exactly
as before. The branch lives in the script and **not** in a `run: |` block in
`docs-ci.yml` because `deploy/restart_verify_gates.py` derives that workflow's doc-gate
list by parsing single-line `run: python3 …` steps (#3477/#3534) — a block scalar would
silently delete the literal gate from the reset pipeline's and the wrap battery's lists.
Classify on the exit code, never on the step's stdout: `--check` prints the drifted doc
text verbatim, so a grep over it is a text matcher reading content it does not own.

**One unit-test verdict per sha — the run whose own head it is (#4252).** Because
`reconcile` checks out the branch TIP, every run in a merge train converges on the same
`build_sha`; each used to re-run the ~33-minute coverage pass on it (2026-09-27: 45
`test / Unit Tests` jobs covered 21 distinct shas). The `test-owner` job
(`scripts/find_test_verdict_owner.py`) now skips a run's unit-test pass only when
`build_sha` is NOT the run's own head AND a push run of ci-cd.yml exists whose head IS
`build_sha` — that run tests the same sha. No owner run (a GITHUB_TOKEN push mints none:
440eabc46, the #4350 Dependabot merge) → the run tests it, exactly as before. Lint,
deploy-critical, Plan and Deploy are untouched. A PR-merge-ref dedup ("the PR already
tested this tree") was measured and rejected: the squash landed on the base the PR
tested in 5 of the last 42 merges, and a moved base is what the post-merge pass exists
for. What a skipping run's green no longer carries: the full suite on its build_sha —
read the owner run (named in its step summary) for that.

### 4d. Stranded deploy states — the approval gate, the R8-ST6 Plan-red, the phantom wedge (#1901/#2052/#2590)

**Since ADR-158 (#4256) code ships on green.** The `deploy` job carries no
`environment:`; the only job behind the `production` click is `deploy-iam` ("Deploy IAM
(production gate)"), the #2834 additive-IAM `cdk deploy`, offered only on the push that
changed `cdk/` or `infra/`, and it owns NO concurrency group — so a gate park can no longer
hold the deploy slot, and states 1 and 3 below are history for code deploys (kept for the
record and for any run minted before the change). Nothing auto-approves:
`deploy/watch_deploy_gate.sh` is deleted, and the lease-steward paragraph at the end of this
section no longer applies. **The one check is the deploy dead-man**
(`scripts/check_deploy_deadman.py`, the last step of `deploy-wedge-watch.yml`): a green run
on main whose deploy failed, was cancelled (a newer run's Deploy evicting a pending one — see
§4's `cancelled` paragraph), was skipped behind a failed/rejected IAM gate, or is still
running/parked more than 4 h after Plan, and not superseded by a later fleet deploy, alarms
once per episode. Recovery for every such row: `gh workflow run ci-cd.yml --ref main -f
deploy_all=true`. An IAM run parked at the gate is the owner's click — approve or reject it
in Actions; never script it.

Three pipeline states leave main's deploy path wedged while nothing looks obviously
broken. `scripts/check_main_green.py` (the /wrap gate) classifies all three explicitly —
never re-diagnose them as ordinary red/green. States 4 and 5 are not wedges: they are the
two ways the *cure* for state 1 gets misread (#2590), and they belong here because that is
where an operator will be standing when they hit them.

1. **Stranded production approval.** A run that reaches the `production` approval gate
   and is never actioned sits at `status=waiting` indefinitely; because `ci-cd.yml`
   sets `concurrency: cancel-in-progress: false` (correct — a mid-flight deploy must
   complete), **every later run queues behind it** as `pending` with **0 jobs**. That
   presentation is byte-identical at a glance to the phantom-concurrency class
   (`reference_push_ci_silent_death`) — which has the OPPOSITE fix. **The
   distinguishing tell: phantom = 0 jobs AND no other run in the group; stranded
   gate = 0-job runs queued BEHIND an older run in `waiting`.** Check
   `gh run list --branch main` for a `waiting` run FIRST. Recovery splits on the
   holder's AGE (#2467): a **fresh** run (younger than ~24h — the retired wedge
   classifier's `STALE_GATE_REJECT_HOURS`) — action the gate,
   `bash deploy/approve_deployment.sh` (approve or reject, on Matthew's say-so). A
   **stale** one — **REJECT it immediately**: `bash deploy/reject_deployment.sh
   <run_id>` (`POST …/actions/runs/<id>/pending_deployments` with
   `state=rejected` — the run dies, nothing stale deploys, the slot frees). Never
   approve a stale run (it deploys the old sha it was minted from) and never leave
   one waiting: a Deploy parked at the gate OCCUPIES the job-level
   `ci-cd-deploy-<ref>` slot, so leave-waiting holds the whole fleet hostage (the
   2026-08-09 all-day wedge — and "GitHub expires them at 30d" was false at day 8).
   (`deploy/watch_deploy_gate.sh` enforced this posture automatically until ADR-158
   retired it — nothing is left to auto-approve.) Do
   NOT cancel the waiting run: a cancelled run strands its deploy → recover with a
   `deploy_all=true` workflow_dispatch of `ci-cd.yml`. (Observed 2026-07-28: run
   30324990970 held the gate ~15h; the #1653 merge queued behind it and never
   started; the mis-diagnosis as phantom cost a wrongly-cancelled run.)

2. **Stranded Plan — the R8-ST6 shape.** The run FAILS, but the only red job is
   `Plan deployments` (the IAM-review gate) with `Deploy` **skipped** and lint/tests
   green. This is by design after an IAM-touching merge: nothing deploys until the
   pending CDK change goes out from main (`bash deploy/cdk_deploy.sh <Stack>` — the
   classifier clears it only on Matthew's in-the-moment ask). Until then **every**
   subsequent merge's deploy strands too; after the CDK deploy, recover the stranded
   fleet half with a `deploy_all=true` dispatch. A run where any OTHER job also
   failed (e.g. Unit Tests) is an ordinary red — it owes a code fix; the CDK deploy
   alone will not clear it.

   **Since #2834 (2026-08-30, ADR-065 amendment) the gate is structural, not a grep.**
   `deploy/iam_additive_gate.py` reads the TEMPLATE diff (`cdk.out` vs each stack's live
   `Original` template, read-only) and returns per stack `NO-IAM-CHANGE` (Plan proceeds;
   non-IAM CDK drift is a `::warning` naming the stack, never a strand — the old grep's
   CloudFront-"Policy" false positive is gone), `ALLOW-ADDITIVE` (new `Allow` statements on
   life-platform-namespace resources only, nothing else riding along — the Deploy job
   re-evaluates at apply time, runs `cdk deploy <Stack> --app cdk.out --exclusively` from
   the evaluated assembly, proves convergence, and writes
   `s3://matthew-life-platform/remediation-log/iam-additive-gate/YYYY/MM/DD/`), or
   `OWNER-REQUIRED` (THIS stranded shape, now naming every offending statement; input the
   gate cannot parse or fetch is OWNER-REQUIRED too — exit 2, fail closed). So the strand
   only fires on the shapes the owner still deploys by hand: any `Deny` change, a
   trust-policy edit, a new/removed/changed role, a managed-policy attachment or
   permissions boundary, a resource-based policy (Lambda::Permission, bucket/queue/topic
   policy, KMS key policy), a wildcard or out-of-namespace grant, or additive IAM sharing
   its stack with Lambda-config/alarm/queue changes. The registry of the allowed shape is
   data in `deploy/iam_additive_registry.py`, ratcheted against the fenced
   ```json iam-additive-gate-baseline``` block in the ADR-065 amendment
   (`tests/test_iam_additive_gate_guards_2834.py`) — a widening lands where the owner reads.

   **The PR-time check (#5221):** `.github/workflows/iam-gate-pr.yml`, check `IAM additive
   gate (PR delta vs base synth)`, runs on any PR into main touching `cdk/**`,
   `config/schedules.json`, `ci/lambda_map.json`, `scripts/budget_ceilings.py` or the gate
   itself. `deploy/check_iam_additive_pr.py` synthesizes the PR and the base tip (`git
   archive`) and runs this same gate with the base synth as `--deployed-dir` — the PR's own
   delta, no AWS, so no OIDC trust change is needed and a fork/Dependabot PR is covered too.
   It is RED on OWNER-REQUIRED, every stack + statement named as `::error`; an INTENDED
   owner change (a held owner PR) carries the label `owner-required-ack`, which prints the
   same lines as `::warning` and passes. A synth or gate breakage is red whatever the label
   says. What it cannot see: drift between main and what is deployed (main's Plan still
   reports that), and a template moved only by a `lambdas/` import (not in the filter).

   **Until that check's first live verdict on a PR, also run the gate BEFORE merging any PR
   that touches `cdk/` or `config/schedules.json`** (2026-10-20 incident): before #5221, PR
   checks did not include Plan, so an OWNER-REQUIRED change was invisible until it had
   already stranded main. From a checkout of the PR head:
   `cd cdk && npx cdk synth -q && cd .. && python3 deploy/iam_additive_gate.py --synth-dir cdk/cdk.out --live`
   (read-only). Any stack reading `OWNER-REQUIRED` moves out of the PR into an owner PR
   applied with `cdk_deploy.sh`. Remember the IMPLICIT resource policies: an EventBridge
   rule (or SNS subscription, S3 notification) that TARGETS a Lambda creates an
   `AWS::Lambda::Permission` — a new schedule row is owner-required CDK, not a config edit.

3. **Phantom deploy wedge — the #2052 shape.** The run's `Deploy` job is blocked in the
   `ci-cd-deploy-<ref>` concurrency group by an entry that corresponds to **no real
   run**. Since #2009 moved that group from the workflow onto the `deploy` job, this no
   longer presents as `0 jobs`: the run shows **five green jobs** and sits `pending`,
   which reads as "waiting for approval". It is not. `pending_deployments` is empty and
   **stays** empty, because GitHub evaluates a job's `concurrency` **before** its
   environment protection rule — the deploy never reaches the gate, so the gate never
   opens and there is nothing to approve. Waiting for it is waiting forever.

   **Every tell written for the older phantom class keys on "0 jobs" and is now blind**
   (`reference_push_ci_silent_death`, and state 1 above). Worse, state 1 and state 3 are
   **byte-identical when you look at one run**:

   | state | `run.status` | `Deploy` job `.status` | `pending_deployments` |
   |---|---|---|---|
   | awaiting/stranded approval | `waiting` | `waiting` | **non-empty** |
   | queued behind a real holder | `pending` | `pending` | `[]` |
   | **phantom wedge** | `pending` | `pending` | `[]` |

   The last two rows cannot be told apart from a single run — the discriminator is
   necessarily fleet-level and is exactly one question: **does any other in-flight run
   on this ref actually HOLD the deploy group?** (i.e. has a `Deploy` job that is
   `in_progress` or `waiting` — a job parked at the gate still occupies the slot). No
   holder + blocked past the threshold = phantom.

   **Since #4256 box 3 the retired classifier (`check_deploy_wedge.py`) no longer
   answers this** — it went with the lease janitor: ADR-158 took the gate off the code `deploy` job, and
   the deploy dead-man (`scripts/check_deploy_deadman.py`, the last step of
   `deploy-wedge-watch.yml`) alarms on any green run on main that has not deployed within
   its deadline — a wedged Deploy included. Recovery is the one command its alarm prints:
   cancel the stuck run, then `gh workflow run ci-cd.yml --ref main -f deploy_all=true`
   (a dispatch has no push diff, so change detection would otherwise deploy nothing).
   **Do NOT salt the concurrency group** — see the ledger below.

   **Last-mile alerting (#2149; history — the dead-man's `--alert` carries it since #4256).** #2052 proved detection but a red scheduled workflow
   is a passive channel — the 2026-08-05 stranded-approval recurrence (#5 in the
   session-status block, distinct from this ledger's #5) went red 6× over ~9h with no
   human paged until a manual run. `deploy-wedge-watch.yml`'s classify step now runs
   `--alert`: on a CONFIRMED wedge/stranded-approval it fires the same
   `repository_dispatch` `urgent_alarm` event `remediation_dispatcher_lambda.py`
   already fires for urgent CloudWatch alarms, so `remediation-agent.yml`'s existing
   curated-email path pages the operator — no new channel. Throttled to one alert per
   episode via a GitHub issue marker (label `deploy-wedge-alert`), not an AWS-written
   marker — this workflow holds no AWS credentials and gains none for this. Throttle/
   payload logic: `alert_candidate`/`should_fire_alert`/`build_dispatch_payload`/
   `maybe_alert` in the retired `check_deploy_wedge.py`, tested in `tests/test_deploy_wedge_alert_2149.py`.

4. **Rejected-and-superseded — the #2590 shape (NOT a state to fix; a state to read
   correctly).** Rejecting a gated run is the *prescribed* action of state 1, and it
   lands the run as **`conclusion: failure` with `Deploy` as its sole red job** — the
   job never executed, so `gh run view <id> --log-failed` says "log not found". Read
   literally that is a red main, so for a while **obeying #2467 made the wrap's own
   (e2) green-main gate report a falsehood** (five times on 2026-08-11/12:
   `32734614d`, `b177805f6`, `aad9ae137`, `c78c93369`, `c16c75783`). It self-heals
   the moment a later run succeeds, so the false-red window is exactly the gap
   between the rejection and the next successful deploy — in a session that rejects
   a run per merge and defers the deploy to the end, that is the whole session.
   Nothing needs cleaning up afterwards; a later success at a newer sha supersedes it.

   `scripts/check_main_green.py` now skips these the way it already skips `cancelled`,
   but **reports** each one with its sha and the rejecting operator's own reason, so
   "the lease was actioned" never looks like "the gate is blind". **Derive it from the
   run's own approval record, never from the job shape**:

   ```bash
   gh api repos/averagejoematt/life-platform/actions/runs/<run_id>/approvals \
     --jq '.[] | {state, comment, envs: [.environments[].name]}'
   # → {"state":"rejected","comment":"Superseded: …","envs":["production"]}
   ```

   (`…/actions/runs/<id>/deployments` **404s** on this repo — `approvals` is the
   run-scoped source of truth and is the only thing that carries the reason.) The
   check is a **conjunction**: rejected AND `Deploy` is the sole failing job. A
   genuinely broken `Deploy` job has the identical job shape and must still read RED —
   and two of the five runs above were rejected *and* had a real `test / Unit Tests`
   failure, so keying on the rejection alone would have declared main green over a
   real red. Fixtures + both mutation directions: `tests/test_rejected_deployment_2590.py`.

5. **The empty `pending_deployments` ambiguity (#2590).** When a gate action finds
   nothing to action, that means one of two opposite things and **the run cannot tell
   you which**: the gate has not opened for it, or an *older* run owns the production
   lease and is silently queueing it behind (state 1's mechanism, seen from the
   *victim's* side). Live 2026-08-11: run `31528727429` sat `waiting` while the newer
   `31529270801` showed `Deploy: pending` with an empty `pending_deployments` — it read
   as "the gate never opened"; rejecting the holder released it instantly. Both
   `deploy/approve_deployment.sh` and `deploy/reject_deployment.sh` now call
   `surface_gate_lease_holder` (`deploy/lib/deploy_gate_lease.sh`) on that branch: it
   enumerates every `waiting` run with no recency bound and names the holder, or says
   plainly that nothing holds the lease and points at the deploy dead-man.

**A dark-flag waiver's reason rots when the reach GROWS (#3315/#3361, 2026-08-31).** A lane that makes a new import reachable from a CI-invoked script must grep `scripts/ci_dark_flag_sweep.py`'s `ALLOWED_ABSENT` entries for that dist and delete or re-scope the waiver in the same PR — the liveness test proves waivers dead (reach gone or dist installed), never reasons true, so a stale reason ships a fallback that prints 'unavailable' on the wire while every run stays green. The sweep's `N stale waiver(s)` line is a finding, not noise.

**[Superseded by ADR-158 — no code deploy parks at the gate, so no session runs a steward.]** **One lease steward per session, and it must OUTLIVE the tip (#2467 recurrence, 2026-08-31).** A gate watcher that exits after actioning the current tip leaves the NEXT merge's lease unwatched — measured: 4.9h stranded, caught by deploy-wedge-watch dispatching the remediation agent, not by the operator. Run ONE persistent steward for the whole session (reject any waiting run whose sha is a proper ancestor of origin/main, with a decode; approve the run AT the tip; print anything else as UNKNOWN), and stop it only at wrap after the last lease is disposed. `watch_deploy_gate.sh` (deleted by ADR-158) was not this — it approved by age and would have approved an ancestor after the tip.

#### The recurrence ledger — five wedges, four fixes, what each one bought

Kept here so the sixth is diagnosed in minutes instead of re-derived from scratch. Every
fix before #2052 was shipped **blind**: nothing measured the wedge while it was happening.

| # | Date | Presentation | Fix shipped | Outcome |
|---|---|---|---|---|
| 1 | 2026-07-24 | run `pending`, 0 jobs, workflow-level group | salt `-v2` | recurred in 3 days |
| 2 | 2026-07-27 | same, after 2 supersede-cancellations | salt `-v3` | recurred in 6 days |
| 3 | 2026-08-02 | same, group otherwise EMPTY | salt `-v4` | recurred same day |
| 4 | 2026-08-02 | same, sole member of its group | **#2009 redesign** — workflow group per-`run_id`; the real invariant moved to a job-level group on `deploy` | moved the wedge, did not remove it |
| 5 | 2026-08-02 | **5 green jobs**, `Deploy` blocked, gate never opens | **#2052** — detection + escape hatch (`check_deploy_wedge.py`, retired by #4256; `deploy-wedge-watch.yml`) | measured for the first time |
| 6 | 2026-08-09 | all-day wedge; THREE `deploy_all` dispatches blocked in sequence; `--recover` looped | **root cause finally measured (#2467): not phantom** — two 8-day-old gated runs (08-01/02) sat `waiting` with Deploy parked at the gate, silently holding the job-level slot; the script's recent-run window couldn't see them, so it read "no holder = phantom". Cure: **REJECT the zombies' pending_deployments** (state=rejected — run dies, nothing stale ships, slot frees). The "pin-exclude and leave waiting" zombie posture is retired — leave-waiting = hold-the-fleet-hostage; and "GitHub expires them at 30d" was false at day 8. **Fix shipped (#2467): the holder scan enumerates ALL non-completed runs (paginated, no recency bound); stale gate holders get reject guidance (`deploy/reject_deployment.sh`), and `watch_deploy_gate.sh` auto-rejects them** | the sixth entry closes the ledger's question: entries 1–5's "phantom" may have been unseen gate-parked holders all along |

Two things the ledger settles. **Salting never worked** — three attempts, three
recurrences, median 3 days; a `-v5` is not a fix. And **#2009's consolation was wrong**:
it predicted a narrower phantom that would "at least be legible", but a wedged deploy
reading as "waiting for approval" is *less* legible than the old `0 jobs`, which at
least announced itself. #2009 was still right on the merits — validation jobs have no
business queueing — it just moved the blast radius rather than shrinking it.

**Why #2052 did not replace the concurrency group with an SSM/DDB lock** (issue #2052's
first acceptance bullet, deliberately deferred): `cancel-in-progress: false` on the
deploy group *is* the no-two-concurrent-deploys invariant, and the observed failure is a
GitHub-side queue-entry leak, not a consequence of those semantics. A self-managed lock
trades an opaque leak for one we can inspect — but introduces a strictly worse failure
mode: a deploy job cancelled mid-flight (which is exactly what happens in the
supersede-burst that triggers every one of these) leaves the lock **held**, and clearing
it then needs an AWS write from a runner that holds deploy credentials. Five recurrences
were "fixed" blind; the next structural change should be made against measurements from
the detector, not ahead of them.

All of these are surfaced at wrap time by `check_main_green.py` (a `waiting` run
older than ~2h is reported loudly with its run id + sha; younger ones ride along as a
notice; a phantom wedge outranks everything, including a green completed run — while it
holds, "main GREEN" is a stale fact; a rejected-and-superseded run is skipped as a
verdict but named with its sha and the operator's own reason). Fixture-pinned in
`tests/test_stranded_deploy_1901.py`, `tests/test_deploy_wedge_2052.py` (real captured
API payloads for all three live wedge states) and `tests/test_rejected_deployment_2590.py`.

## 5. The CDK asset-staging trap — a 200 invoke is not proof of a good deploy

A `cdk deploy` can publish a `Code.from_asset` Lambda zip that is **missing every
root-level `lambdas/*.py` module** (only subdirectory modules make it in). The function
then dies at cold start with `Runtime.ImportModuleError`, but **the invoke still returns
StatusCode 200** (a `FunctionError` payload with `errorMessage`, no `body`) — so it
looks healthy from the outside and can run "green" off a stale S3 artifact.

- **Tells:** invoke returns 200 but the payload has `errorMessage`/`errorType`, not
  `body`; the persisted artifact's S3 `LastModified` stops advancing; `unzip -l` of the
  downloaded `Code.Location` shows root `*.py` missing (a broken zip is ~7 KB / 2
  entries vs ~1.2 MB full).
- **It is reproducible.** The mechanism: CDK skips re-uploading an asset whose
  content-hash already exists in the assets bucket, so a corrupt `<hash>.zip` poisons
  every lambda referencing that hash. `cdk deploy` says "(no changes)"; `--force`
  doesn't fix it; `rm -rf cdk.out` alone may re-synth the same hash.
- **What fixes it:** overwrite the S3 object with a correct build, then point the
  function at it —
  `aws lambda update-function-code --function-name <fn> --s3-bucket cdk-hnb659fds-assets-<acct>-<region> --s3-key <hash>.zip`
  (bucket/key are in `cdk.out/<Stack>.assets.json`).
- **Detection is automated:** `deploy/session_postflight.py::check_asset_completeness()`
  downloads each bundled-asset canary's deployed zip and asserts its root modules import.

Source: 2026-06-28 Coherence-Sentinel breakage (`reference_cdk_asset_staging_glitch`).

## 6. Guard the dual deployment planes — checkout freshness + live-code drift (#382)

Some function code intentionally ships via `deploy/deploy_lambda.sh` (a direct
`update-function-code` push — see §5's "for speed" narrative-lambda note in
`docs/SITE_UPLEVEL_PLAYBOOK.md`), while the CDK stacks in `cdk/stacks/` still own
those same functions' full definition. That split bites in **both** directions:

- **Stale checkout (§2/§3's failure mode, now enforced):** deploying a stack from a
  checkout that's missing `lambdas/`/`cdk/`/`mcp/` commits already on `origin/main`
  reasserts OLD code over a live fix.
- **Live code drift (the mirror image):** a function was updated directly via
  `deploy_lambda.sh` (or a console edit) since the LAST `cdk deploy` of its owning
  stack. A blind `cdk deploy --all` would push the stack's older asset back over the
  newer, directly-pushed code.

**The guarded path (use this instead of a bare `cdk deploy`):**
```bash
bash deploy/cdk_deploy.sh <StackName> [<StackName> ...] [-- <extra cdk args>]
```
The wrapper passes `--exclusively` (#4849): stack dependencies (Monitoring depends on the stacks owning a filtered Lambda log group) order a deploy but never widen it, because the drift guard only checks the stacks you name. Name every stack you mean to deploy (a paired first apply names both).

This runs `deploy/check_deploy_drift.py` first — a git-only checkout-freshness check
(mirrors `sync_site_to_s3.sh`'s clobber guard exactly: `git rev-list --count
HEAD..origin/main -- lambdas/ cdk/ mcp/`) plus, when stack names are given, a
read-only `detect_stack_drift` scoped to those stacks that flags any
`AWS::Lambda::Function` whose live `Code` property has diverged from the template —
then execs the real `npx cdk deploy`. Either check can be overridden for an
intentional case (same UX as `ALLOW_STALE_SITE=1`): `ALLOW_STALE_DEPLOY_CHECKOUT=1`
/ `ALLOW_LIVE_LAMBDA_DRIFT=1`, or `--allow-stale-checkout` / `--allow-live-drift`.

Run the guard standalone (no deploy) with `python3 deploy/check_deploy_drift.py
[StackName ...]`; omit stack names to run the checkout check only (git, offline,
no AWS creds needed). Both checks are fail-soft on transient errors (offline fetch,
a `DETECTION_FAILED` drift poll) — they report `unknown`/`error`, never crash or
false-block on infra flakiness. Tests (a real ephemeral git repo for the checkout
check, a fake CFN client for the drift check): `tests/test_check_deploy_drift.py`.

Source: #382 (epic #342, "live infra matches code").

**Parity is not capability (2026-07-12, #1166).** A repo==live check can codify a *broken*
live state: the drift sentinel's IAM statements were added to the setup script but never
applied, the permissions file was then snapshotted **from live**, and the parity check
reported clean for weeks while the capability was dead behind a `continue-on-error` job.
When codifying live infra into IaC, first prove the live state delivers its intended
capability — exercise it, or `aws iam simulate-principal-policy` per action **with the real
`--resource-arns`** (resource-scoped statements read `implicitDeny` without them) — and when
a scheduled job is supposed to write an artifact, check the artifact exists: an empty output
prefix is the loudest failure signal there is.

**Moving a function between stacks — `cdk refactor` (#793, 2026-07-08).**
`npx cdk refactor --unstable=refactor <Src> <Dst>` moves resources as pure moves: physical
names and Function URLs survive (delete-and-recreate would mint a new URL subdomain and sever
the site). The recipe that worked live: `cdk diff` on the source must be clean first (a stale
bundle hash reads as a forbidden property change); move the construct code verbatim with the
same construct ids; `--dry-run` and expect *only* moves; execute with `--force`; `cdk diff`
both stacks to nothing. Four gotchas block it: `Custom::LogRetention` cannot cross stacks
(strip it from the source first, let a normal deploy recreate it in the destination); the
LogRetention singleton still sneaks into the destination template and must be removed or the
refactor rejects it as non-pure; the refactor cannot *create* the destination — deploy an
empty shell first; and the bootstrap deploy role may lack a read permission the import step
needs (`lambda:GetFunctionUrlConfig`) — it rolls back cleanly; attach a temporary scoped
policy and retry. Scope the command to the two stacks (unscoped, it compares every
environment), then sweep the stack↔lambda maps (`drift_sentinel.STACKS`, the AST tests on
the old stack file, the `cdk_stacks` doc fact) so nothing keeps deploying the old stack for
a grant that moved.

---

## 7. Hard-won repo gotchas (each one is a past incident)

- **Lambda Function URLs are payload format 2.0** — request cookies arrive in
  `event["cookies"]` (a top-level array), not in headers; responses set cookies via a
  top-level `cookies` array, not a `Set-Cookie` header.
- **`mcp/core.py`: the name `secrets` is a boto3 Secrets Manager client**, NOT the
  stdlib module — use `uuid.uuid4().hex` (the repo's opaque-token idiom) for token
  generation there.
- **ruff bandit S105 fires on token-prefix string constants** (a label, not a secret) —
  use a surgical `# noqa: S105` in `mcp/core.py`; `mcp/handler.py` is already exempt
  via pyproject config.
- **Never run `black` on `.json` files** — it "formats" valid JSON into a Python dict
  with trailing commas (= invalid JSON). Re-run tests after ANY post-test formatting.
- **A golden-test fixture date used in now-minus-date math is a time bomb** — it flips
  red as wall-clock time passes (the daily-brief golden flipped at n=30); pin fixture
  dates far in the past.
- **macOS paths are case-insensitive** — a lowercase path twin
  (`/Users/…/documents/claude/…`) can silently leak a parallel agent's edits into the
  shared main tree; always operate through the canonical-case worktree path.
- **`git stash` is ONE stack shared across all worktrees** — parallel agents have raced
  stash/pop and swapped each other's trees; never stash in concurrent sessions
  (recovery: the dropped-stash SHA).
- **There are THREE S3 deploy prefixes, not two (#2019)** — `site/` (sync_site_to_s3.sh)
  and `generated/` (Lambda-written, ADR-046) were known; **bucket-root `config/`** is the
  third and had NO deploy path until #2019. A merged change to a repo `config/` twin
  reached the CloudFront-served `site/config/` mirror but never the object the site-api
  Lambda actually reads, and three layers hid it: no sync step, a no-TTL warm-container
  cache, and a 3600s CloudFront TTL on `/api/*`. Measured 2026-08-02: `/api/supplements`
  served withdrawn citations for ~13h after the withdrawal merged, every gate green.
  The path is now `deploy/config_twin_sync.py`, run by `site-deploy.yml` on merge:
  - the twin set is **derived** (`deploy/config_twin_registry.py`), never enumerated — a
    new repo `config/` file joins the deploy path on its own;
  - it uploads **explicit files only** — never `aws s3 sync`, never `--delete`, never a
    prefix operation. Root `config/` also holds Lambda-written runtime state
    (`config/hevy_template_cache.json`), out-of-band objects (`config/requirements/*`)
    and an auth session pickle that a prefix sync would clobber or strip;
  - runtime-written keys are excluded by an AST scan, and a `config/` write whose key
    can't be resolved statically **reds a test** rather than being silently guessed at;
  - `.github/workflows/config-drift.yml` runs the read-only check daily, so
    "merged but not serving" alarms instead of printing green.
  Read-only check any time: `python3 deploy/config_twin_sync.py` (dry-run is the
  default; `--apply` is explicit).
- **A repo twin can be read from a SECOND key — check the alias, not just the path
  (#2057).** The twin map is `S3 key = repo path`, so any consumer that reads the same
  content through a different key is invisible to the drift check *by construction*.
  Three do: `character_engine`, `site_api_vitals` and `board_loader` read
  `config/{user}/character_sheet.json` and `config/{user}/board_of_directors.json`,
  which are byte-identical to the repo files at bucket root. That is not cosmetic —
  `restart_pipeline` rewrites `config/character_sheet.json` on **every experiment
  reset** and the merge syncs bucket-root only, so the serving path would have kept
  reading the outgoing cycle's baseline. Alias *patterns* are now derived from the
  reader AST and expanded to concrete keys against the live namespace, so both a new
  aliased read and a new user segment join the checked set on their own.
- **The twin check asks "does S3 match the repo?" — something must ask the inverse
  (#2057).** Walking repo files can only ever see objects the repo authors; a
  runtime-written or out-of-band `config/` object is not *clean* in that check, it is
  *absent from it*. `deploy/config_mirror_audit.py` walks **live S3** instead and
  requires every object a deployed module reads to have an owner — `repo_twin`,
  `alias`, `repo_source` (a repo file outside `config/`, hand-copied in once), or
  `writer` (AST-derived). Two rules worth keeping:
  - a writer-owned object's max-age is read from **the writer's own declared TTL
    constant**, never a number chosen in the checker (a freshness window encodes the
    *writer's* cadence). Undeclared ⇒ no freshness assertion, rather than a guess;
  - what gates is the **serving path, not the schedule**. A stale mirror is only a lie
    to readers when `lambdas/web/` reads it, which is why
    `config/hevy_template_cache.json` — a demand-driven cache legitimately weeks past
    its 24h TTL — warns instead of redding the build every day.
- **A registry published through two prefixes needs the two repo copies tied together
  (#2084).** Several catalogs ship twice: `config/x.json` is what the site-api Lambda
  reads from S3, `site/config/x.json` is the static asset the site sync publishes. Two
  deploy paths, and nothing structurally connects them. That is how `/api/challenges`
  and `/api/challenge_catalog` came to serve the *same* 82 challenges under two
  different casts for three weeks — the #1904 roster fix reached only the `site/` copy,
  and neither the twin check (which had no bucket-root repo file to compare) nor the
  cast guard (which only knew the `site/` path) could see it. `tests/
  test_config_site_mirror_parity.py` now asserts byte equality across **every** basename
  present in both trees, derived from the trees. **Never introduce a JSON registry a
  Lambda reads via a hand `aws s3 cp` from outside `config/`** — put it in `config/` and
  it joins the derived twin set with a real byte assertion. `seeds/` is generators only.
- **`DATE#` keys and every reader-facing date name a PACIFIC calendar day.** Guarded by
  `tests/test_pacific_today_guard_2414.py` and `tests/test_utc_day_fleet_ratchet_2811.py` —
  and both bottom out in "is there a clock in this subtree?", so **`strptime` is invisible
  to them by construction** (it is the inverse of a clock: a date string in, a time out).
  `datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)` on a `DATE#` day
  anchors it 7–8h before the day began and overstated a source's staleness by exactly the
  offset — a live alert on a healthy source (#2817). A sweep that moves one operand of a
  comparison to Pacific must rule on the other; a matcher's clean certification is a
  statement about the matcher, not about the code.
- **A per-request rate limit on an endpoint that fans out meters nothing.** `board_ask`'s
  limit of 5/hour permitted **35** Bedrock calls/hour because one request fanned out to N
  caller-chosen personas. Charge the fan-out, not the request: 1 up front, `N-1` once the
  list resolves, and never before it does.
- **An LLM JSON call whose `max_tokens` truncates the response before its closing fence
  falls back silently** — the parser sees malformed JSON and the caller takes the fallback
  branch with no error. Size the cap from the *accrued* input (it grows as the platform's
  context grows) and treat a missing closing fence as a failure to log, never as "no result".
- **Reordering a multi-step S3 sync changes which step OWNS a file, not just when it runs.**
  `aws s3 sync` is idempotent on content: whichever step uploads a changed file first stamps
  its Content-Type, and later steps skip it. On 2026-08-31 the assets-first reorder of
  `deploy/sync_site_to_s3.sh` (#3349) put the "Data JSON" sync ahead of the HTML sync; that
  step also covered `site/data/**/index.html`, so the whole `/data/*` door served
  `application/json` for ~22 min — and the auto-rollback re-ran the same script and re-broke
  it (INCIDENT_LOG 2026-08-31 P1; fix PR #3351). Before reordering, assert every step's
  include set is disjoint over the real build tree (`aws s3 sync --dryrun` per step), or
  make them disjoint with explicit excludes; a metadata-only defect is fixed live with an
  in-place `aws s3 cp --metadata-directive REPLACE`, not a redeploy.
- **A local axe run reports 0 color-contrast violations on `color-mix()` / oklch-alpha
  backgrounds that CI's Chromium fails.** The local Chromium hands axe an `oklch(… / 0.09)`
  it cannot blend and the node is skipped; CI's serialises the same wash to sRGB and computes
  the real ratio (#3325: 16 nodes on `/method/intelligence/`, 0 locally). Prove contrast on a
  wash by WCAG luminance arithmetic on the blended colours, and read CI's `report.json`
  artifact for which nodes failed — a local 0 on a wash background measured nothing.
- **Several PRs that each bump `BASELINE_TOTAL_GATES` collide on the same line — stack them.**
  Rebase each onto the previous PR's tip in merge order (+1 each, verified by
  `scripts/gate_census.py --json` id-set diff against the PREVIOUS PR's tree), push all, let
  CI run concurrently, merge lowest first; after EACH squash the next PR needs a clean
  `git rebase --onto origin/main <previous PR's old tip>` and one more CI cycle (the ruleset is
  non-strict, but GitHub still reports the stacked branch CONFLICTING after the squash).
  `deploy/merge_train.sh` cannot resolve the baseline file; the stack resolves each hunk once.

- **A filed issue's stated MECHANISM is a hypothesis — reproduce it before implementing its
  fix.** `feedback_verify_agent_findings` covers subagent output; the same holds for an
  issue a previous session filed while something was on fire, because its Fix-shape section
  inherits whatever was wrong with its Problem section. Measured 2026-09-01: #3396 asserted
  that `restart_pipeline`'s `cdk deploy --all` "does not ship site-api CODE". It does —
  `serve_stack.py` passes no `code=` override and `lambda_helpers.py:309` resolves that to
  `staged_tree_asset()`. **The decisive instrument is `aws cloudformation
  describe-stack-events`** scoped to the deploy window (`SiteApiLambdaA5C2FE08
  UPDATE_COMPLETE` at 20:13:43Z, inside the reset's own deploy); a Lambda's `LastModified`
  shows only the most recent touch and answers nothing about an earlier one. Three more
  hypotheses died the same way (the staged bundle on disk carried the NEW genesis;
  `stage_tree()` `rmtree`s so the asset hash always moves; `/api/source_freshness` is
  `no-cache, no-store` so the CDN was never holding it). **When the mechanism disproves but
  the symptom is real:** ship the check that catches the symptom cause-agnostically, say
  plainly that the root cause is not established, close on a corrected Outcome with each
  disproven box recorded — and file no speculative carrier, because an unexplained event
  that now has a detector on it does not need a second owner.

- **A staged FUTURE genesis breaks genesis-anchored RUNTIME rules, not just tests.** Session
  O fixed five time-anchored *test* families on the cycle-15 eve; #3401 is the same class on
  the operational plane. `phase_plausibility`'s R7 night floor was `genesis - 1`
  unconditionally, so on the day before Day 1 it named *tonight* — a night nobody had slept
  — and raised a `high` against a payload satisfying the platform's own
  `night_of + 1 == as_of_date` convention, holding `qa-smoke-failures` in ALARM through
  launch eve. **After any future-genesis reset, grep for bounds derived from
  `EXPERIMENT_START` / `start_date` / `genesis` and ask of each: can this bound name a
  moment that has not happened yet?** The fix shape is **bound, don't skip** —
  `min(genesis - 1, today - 1)`. A pre-start skip is the tempting cure and the wrong one:
  R6/R7 run outside the pre-start guard precisely because a staged genesis is when a stale
  prior-cycle row is most likely to leak. Post-start the term is inert, so assert both
  halves — the fix is only worth having if the leak it was built for still reds. Degrade to
  the OLD bound without a clock, and pin the production call site in a test (#3337: a
  today-aware rule silently running without a clock is its own defect).

- **A config the runtime reads from S3 is NOT fixed by editing the repo copy (#3671, 2026-09-07).**
  `deploy/build_bundle.py` stages a short, explicit list into `config/` at the bundle root —
  `food_vocabulary.json`, `personas.json`, `config/coaches/*` (see `bundled_extra_paths()`).
  Anything else that a Lambda loads "from `config/`" resolves the S3 fallback instead. Measured:
  a PR hand re-anchored `config/training_phases.json`'s `reset_epoch_date` (the file was later retired, #5576) and merged; the S3
  object still held the old value and the live counter never moved. **Before believing a config
  change landed, read the live object** (`aws s3 cp s3://matthew-life-platform/config/<file> -`).
  And prefer **deleting the second copy to synchronising it**: `reset_epoch_date` had drifted
  through eleven resets because ADR-077's phase taxonomy classifies DynamoDB *partitions* and has
  no jurisdiction over config *files*, so the registry that exists to stop scoped state surviving
  a reset could not see it. Deriving from `EXPERIMENT_START_DATE` — regenerated by every reset,
  shipped in every bundle (#781) — removes the drift rather than scheduling a fix for it.

- **A red `lint` on main is a hold on the whole verification chain, not a style complaint
  (#3679, 2026-09-07).** CI/CD's `test`, `Plan deployments`, `Deploy` and every post-deploy gate
  are SKIPPED behind a failing `lint`, so **a skipped `test` job is not a passing one** — read
  `gh run view <id> --json jobs` and look at the conclusions, not the rollup. Two corollaries
  measured the same day: (a) when two workflows go red together, look for **one** cause before
  assuming two — `deploy/pii_surface_guard.py --tracked` runs in *both* `CI · Lint` and
  `sync_site_to_s3.sh`, so a single tracked-JSON violation reads as two independent failures;
  (b) the session boot brief prints main's CI state on its first line — **read it at session
  start**, not at the wrap, or a 12-hour red goes unnoticed while further PRs merge into an
  untested, undeployed main.

- **A verification sweep that ends in `git checkout -- <dir>` destroys your own uncommitted
  work in that directory (2026-09-13, #3721).** The loop shape "run the generator, check the
  gate, restore the tree" is a correct sweep and a data-loss bug at once: `git checkout --`
  does not restore *what the loop wrote*, it restores the WHOLE directory to HEAD. A sweep
  over `scripts/v4_build_*.py` ending in `git checkout -- site/` silently reverted that
  session's own uncommitted `site/assets/css/tokens.css` and `site/assets/js/evidence_body.js`
  **twice**; the loop prints the same thing either way, so nothing reports the loss. **Commit
  before sweeping** — a commit leaves the working tree unchanged, so a concurrent test run is
  unaffected and the restore becomes a no-op on your own work — or scope the restore to the
  paths the loop actually writes (`git checkout -- site/**/index.html`), never the directory
  that also holds your edits.

- **A PR showing no checks is a merge conflict until `mergeable` says otherwise
  (2026-09-13, third occurrence).** Before the swallowed-push ladder, before an outage
  hypothesis, before an empty commit, before close/reopen: `gh pr view N --json
  mergeable,mergeStateStatus`. A CONFLICTING PR has no merge ref to build checks against, so
  every rung of that ladder "confirms" the swallow — and an empty-commit supersede is actively
  misleading, because it changes the sha and the by-head_sha query keeps returning 0. See
  §3's doc-sync literal collisions for the usual cause.

- **`pytest --timeout` is not installed here — the flag errors and a pipe still reports exit 0
  (2026-09-07).** `python3 -m pytest tests/ -q --timeout=900` exits with
  `error: unrecognized arguments` before collecting anything; piped through `tail`, the shell
  reports success and the visible output is just pytest's `rootdir:` banner. **Read the
  `N passed` / `N failed` summary line, never the exit code**, whenever the command is piped.
  Same shape as §9's "a gate that cannot fail", pointed at your own verification: a green claim
  in a PR body displaces the check rather than leaving a gap someone notices.

- **A site PR that reads a route added in the same merge rolls back on its first site deploy
  (2026-10-04).** `site-deploy.yml` finishes before the code deploy does; its convergence gate
  refuses to measure pages whose route is not live, and the auto-rollback restores the old
  pages. It is the gate working, not a broken deploy: wait until `curl /api/<route>` returns
  200, then `gh run rerun <the site-deploy run>`. Two neighbours from the same day: lanes that
  each add a page to `tests/kit_page_gate.py` conflict one after another, so merge each lane's
  branch into the next and land ONE integration PR; and CI's render gate measures a kit page
  slightly taller than a Mac does, so leave a tenth of a phone screen under a page's budget.

---

## 8. The wiki stays true — the four-layer contract

The engineering wiki is `docs/` (home: `docs/README.md`). Its accuracy is machinery,
not diligence. The bar: **a human team could run the platform from these pages with the
AI powered down.** Four layers, each with a named owner-mechanism:

1. **Generated facts.** Counts/versions are never hand-typed in canonical pages —
   `deploy/sync_doc_metadata.py` AST-discovers them and `--check` fails CI on drift,
   including when a sync RULE itself stops matching (the silent-no-op class that let
   "133 tools" outlive the #395 prune). Fully generated pages: `MCP_TOOL_CATALOG.md`
   (`scripts/generate_mcp_tool_catalog.py`) and the ADR index in `DECISIONS.md`
   (`scripts/generate_adr_index.py --apply` after every new ADR).
2. **Mechanical CI lint** — `docs-ci.yml` on every docs push + the same gates in
   ci-cd.yml's Lint job for code pushes:
   - `scripts/check_doc_links.py` — every relative link/anchor resolves;
   - `scripts/check_doc_tombstones.py` + `docs/_lint/tombstones.txt` — no live page
     **or `lambdas/`+`mcp/` docstring** references a retired concept. **Retiring
     something = adding its tombstone rule in the same PR** (that's the generalized #781
     lesson — the source scan was added 2026-07-13 because #781 retired the layer yet
     left 35+ stale "part of the ... layer" claims in code the docs-only scan never opened);
   - `scripts/check_doc_facts.py` — the **generalized stale-number net**: it knows the
     ground-truth counts (imported from `sync_doc_metadata`'s discoverers) and fails on a
     stale count/budget stated in ANY phrasing, not just the exact ones the sync RULES
     target. This is what catches the un-ruled-phrasing class (`**Tools:** 127` drifting
     while the ruled header said 64). Precision-first: a false-positive gate gets disabled,
     so it is deliberately narrow (forward-only, glue-guarded, ledgers exempt).
     `scripts/doc_facts_ops.py` is its **operational-claim** half (#1957 — the classes a
     number/cron scan structurally cannot see, each ground-truthed by AST/source parse):
     the budget-tier ladder vs `budget_guard._FEATURE_CUTOFF`, every Lambda named in a
     doc table vs the CDK `function_name=` set, the alarm inventory, and the secret
     inventory (stamped count == live table rows · nothing documented as deleted while an
     IAM role is granted it · the `live-verified` stamp under 90d, refreshed read-only via
     `python3 deploy/sync_doc_metadata.py --refresh-secrets`). Adding a rule there means
     adding its planted-violation test in `tests/test_doc_facts_ops_1957.py`;
   - `scripts/check_doc_index.py` — every page is indexed from the wiki home, carries
     the status header, the >90d advisory freshness report, a **blocking 180d ceiling**
     (a canonical page unverified that long fails CI), and the #973 engine-doc
     source-drift gate — **strict by default** (#1965): the bare command fails exactly
     where Docs CI's `--strict` run fails, so a locally-green tree cannot red CI on
     drift (the 2026-07-27 double-red). `--advisory` demotes drift to a loud
     "would RED CI under --strict" report; on a shallow clone the drift half skips
     with a note (run it from a full clone for CI parity — Docs CI uses fetch-depth: 0).
     **Two things #2619 changed about that gate.** (i) *No exemption by omission* — an
     engine doc missing the `**Sources of truth:**` line or the `**Verified:**` stamp is
     invisible to the drift gate, and that used to be a silent skip, so being incomplete
     was the cheapest way out. It now FAILS unless the filename is in `ENGINE_DOC_EXEMPT`
     (top of `check_doc_index.py`) with a written reason, which is printed on every run.
     One entry today: `CHARACTER_MATH_AUDIT_2026-07.md`, a frozen point-in-time audit
     record. (ii) *The failure says how to clear it* — the strict failure now prints the
     re-verification procedure (read the diff → decide material or not → re-derive the
     line citations → bump the stamp WITH a note). **The stamp is a claim that the doc
     matches live source on that date, not a date field: never bump it alone.** Every run
     also prints a headroom report — the gated docs whose Verified date equals their
     newest source's commit date, so the next commit to that source reds the gate. That
     is accepted and visible by decision, not a bug to pre-empt by stamping docs you have
     not read (the #2610 shape in a different gate).
3. **Process gates.** The wrap skill's step (e) is a hard gate — every session ends
   with `**Docs:** <pages>` or `**Docs:** none needed — <reason>` in the handover,
   checkers green. The deploy skill prompts the same at deploy time. (A PR-time
   "Docs impact" checklist asking the same thing had lived in the retired PR
   template — 0/20 recent merged PRs used it, #1324 — but the wrap-skill gate above
   was already the mechanism actually enforcing this.)
4. **Periodic verification.** Each canonical page's `> **Status:** … · **Verified:**`
   header records when a human/agent last verified its content against reality; the
   freshness report is the re-verification worklist. `/review accuracy` is the deep pass.
5. **The re-stamp rule — the machine is held to it too (#2986, folding #2838).** *A
   sync/apply run may only advance a freshness date on content it actually regenerated or
   verified.* The human rule above ("never bump the stamp alone") had no machine
   counterpart, so `deploy/sync_doc_metadata.py --apply` re-stamped every doc it opened —
   which is how `docs/MCP_TOOL_CATALOG.md` read `Total tools: 76` two lines above
   `## All 72 Tools` for a month, wearing a timestamp the reconcile bot refreshed daily.
   The rule now lives in `deploy/doc_restamp_guard.py`: a date-only rewrite is HELD unless
   (a) the same run rewrote a non-date literal in that doc, or (b) the doc's date-masked
   bytes already differ from `HEAD` (a generator or a human rewrote the body first). Every
   comparison masks `YYYY-MM-DD` first, so staling a stamp cannot launder itself as
   regeneration; if git cannot answer, the stamp is held (fail-closed). **A held stamp is
   never a red** — `--check` has ignored date-only diffs since #2649. The guarded surface
   is derived from `RULES` itself (every template containing `{date}`), so a new stamped
   literal is covered by existing; `tests/test_doc_restamp_rule_2986.py` mutation-proves
   both directions and reds if a new template's date change stops being recognisable.

**Adding a page:** flat in `docs/` if canonical (`specs/` dated spec, `archive/`
superseded) → status header → one line in `docs/README.md` → checkers green. That is
the entire process; anything more wouldn't get followed.

### 8a. Eradicating a wrong fact — the corpus-wide ritual (#1347)

**The failure mode:** #1254 (2026-07-18) fixed the claim that the cost-governor "runs
hourly" <!-- drift-ok: quoting the #1254 incident this ritual generalizes from, not a live claim --> (true cadence: every 8h) on the 3 files its author happened to grep,
guarded by a test that hardcoded those 3 literal paths. The same wrong fact was live
in 2 more files (`docs/RUNBOOK.md`, `docs/ARCHITECTURE.md`) *the same day the fix
merged* — the enumerated-file test structurally cannot see a copy it didn't
enumerate, so "fixed" was true only at the 3 spots someone happened to look. #781 hit
the identical shape a month earlier: the retired shared layer's old name survived as
"shared-layer" (hyphen) and "Shared-layer" (capitalized, retired-concept name
unchanged) — spellings the fix's own regex never tried.

**The ritual, every time a wrong fact needs killing:**

1. **Grep every phrasing before you fix anything** — `docs/` + `site/` + `lambdas/` +
   `mcp/`, not just the file(s) where you first spotted it. Try the hyphen, the
   underscore, the space, and the capitalized-sentence-initial form; a compound term
   is not one string, it's a small family of strings. `grep -rniE` across all four
   trees, read every hit, decide fix-vs-legitimately-historical for each.
2. **Add (or harden) a GATE rule that matches the *pattern*, not the literal
   locations** — `docs/_lint/tombstones.txt` for a retired-concept claim,
   `scripts/check_doc_facts.py`'s proximity-scan shape (name-token + wrong-value-token
   co-occurring on one line, ground-truthed from the same discoverer the rest of the
   file uses, HISTORICAL-exempt) for a stale number/cadence/claim. **Never write a
   test that hardcodes the N files you found** — enumeration is exactly the shape that
   fails silently one file over. A rule earns its keep only by proof of two things:
   it FLAGS a planted instance of the wrong phrasing (the #1189 non-vacuous-scan
   lesson) and it stays QUIET on legitimate history (HISTORICAL framing, ledgers,
   archives) — every scan in `check_doc_facts.py` and `check_doc_tombstones.py`
   carries a paired `_is_not_vacuous` test proving both.
3. **Fix every real hit the hardened rule surfaces**, not just the ones you already
   knew about — the whole point is that the corpus-wide grep in step 1 and the
   generalized rule in step 2 usually find MORE than the triggering report did.
4. **Run the hardened gate on the pre-fix tree and show it RED** before committing
   the fix — that's the proof the rule would have caught the original defect, not
   just a plausible-looking regex.

---

### 8b. A class with a live residual keeps an OPEN tracker (#2841)

Closing the last per-symptom issue is not closing the class. Between 2026-08-01 and
2026-08-18, **eight** incidents recorded a QA oracle red-flagging or rolling back a
**healthy** deploy — and every named structural issue for that class was `CLOSED`
(#1526, #1931, #1917, #2051, #1911). #1526 in particular closed COMPLETED on 07-19 and
the same race recurred on 08-04 and again on 08-16. A sweep of every open issue found
**nothing** covering the class. Each closure was individually defensible; their sum was a
live, recurring, unowned defect that read as solved.

**The rule:** when a defect class has a *live residual* — the symptom recurs after its
fix, or the fix addressed one trigger of several — the class keeps an **open** tracker
even when every per-symptom issue closes. Close the symptom; do not let the symptom's
closure stand in for the class. If you judge the residual acceptable, that is fine — but
it must be a **dated acceptance with the measured rate and its rent**, not silence.
Silence is what makes a closed tracker read as a solved class.

Corollary for `/wrap` and any review sweep: before closing the last open issue in a
recurring class, check the incident log for post-fix recurrences
(`python3 scripts/incident_log_patterns.py` prints the per-class counts).

## 9. Gate registry — defect class → owning gate (#1349)

The standing gates (wrap-time, CI, pre-commit) have grown one incident at a time —
each section above narrates its own origin story, but nothing answered "which gate
would catch THIS class of defect?" in one glance. This table is a routing index, not a
restatement: each row is a one-line pointer to the section/file that owns the rule —
read that section for the incident narrative and the exact mechanics.

**Wrap gates** (session-close, `.claude/skills/wrap/SKILL.md` — run every `/wrap`; since
#3007 the battery runs as ONE batched pass — `scripts/wrap_gates.py` gathers the
non-handover-reading gates in parallel before the handover is written, and
`scripts/wrap_gates.py --verify` runs the handover-reading gates before the wrap
commit — the step letters below stay the per-gate contract anchors):

| Defect class | Owning gate | Where |
|---|---|---|
| Session shipped+deployed work with no public dispatch | Build-beat gate (#736), step (d) | `.claude/skills/wrap/SKILL.md` step (d) |
| A shipped change invalidated a wiki page and nobody updated it | Doc-impact sweep, step (e) | `.claude/skills/wrap/SKILL.md` step (e); mechanics in §8 above |
| A governance-consequential decision landed with no ADR | Decisions gate (#1343), step (e) | `.claude/skills/wrap/SKILL.md` step (e) |
| A status block claims "main GREEN" without reading the badge | Green-main gate (#1327), step (e2) | `scripts/check_main_green.py` |
| A deploy parks forever behind a phantom concurrency entry while its run reads "waiting for approval" | Deploy dead-man (#4256, ADR-158 — it absorbed the #2052 wedge detector) | `scripts/check_deploy_deadman.py`; §4d above |
| An incident-class event (rollback, main red >1h, data gap, budget-tier event) went unlogged | Incident gate (#1332), step (e3) | `docs/INCIDENT_LOG.md` + `.claude/skills/wrap/SKILL.md` step (e3) |
| A handover residual/next-picks bullet names real work with no issue number | Residual-queue gate (#1340), step (e4) | `scripts/check_residual_queue.py` |
| A stale `git stash` entry or a dead pre-commit hook survives across sessions | Stash + hook hygiene gate (#1326), step (e5) | `deploy/session_postflight.py` |
| A filed issue skips the ADR-099 contract (no milestone, score line, `## Outcome`, acceptance boxes, epic link, or a `model:*`/`type:*`/`area:*`/`prio:*` label) | Filing-contract linter (#1867/#1870), step (e7) — blocking by default since #1872, which absorbed and deleted the older #1349 `model:*`-only gate; runs nightly in `wrap-nightly.yml` (one auto-filed tracker), not in the wrap battery, since #4262 | `scripts/check_backlog_hygiene.py` |
| An issue closed this session leaves no outcome verdict (53 of the last 60 closures had zero comments) | Closure-comment gate (#1870), step (e8) | `.claude/skills/wrap/SKILL.md` step (e8); contract in ADR-099's amendment ¶3 |
| A close that the (e8) comment cannot vouch for: the issue kept being worked AFTER `closedAt` (a comment past the grace window — #2848's "stays OPEN" at +15m, #2670's scope assertion at +2.5h), the closing comment named a residual and disposed it nowhere (#2938/#2921/#3208 — the #2845 shape), or an epic closed over an open child | Closure-DoD sweep (#3318), folded into step (e8) — ADVISORY until the registry's flip bar is met, EXCEPT `no-live-proof` (#3595), armed block from day one: an instrument (`closure:live-proof`) closed with no `**Live proof:** <instant> — <where>` comment exits 1 whatever the posture — and `unhomed-residual` (#3597, armed 2026-09-23): a closing comment naming a residual or an obligation (`revisit`, `fast-follow`, `owner decides`) with no `#N` / `not-work —` home exits 1 too; the structural leg is a timestamp comparison, the residual leg is the (e4) `not-work — <home>` rule applied to the close | `scripts/closure_sweep.py --session`; registry `scripts/closure_contract.py`; §4a2 above |
| A waiver, citation, exemption, deferral or residue ledger outlives its condition — an ADR's "revisit when …", a PROPORTIONALITY demote trigger that fired unnoticed for a month, a `*_RESIDUE` ledger with no expiry, a closing comment's bare "fast-follow" (the forensic RCA's class 7) | Carrier-expiry rule (#3597): an obligation on a governed surface needs a `#N`, a `not-work —` tag or a calendar-probed date (≤90d); every residue ledger is registered with carrier + condition + expiry + shrink consumer, discovered structurally so a new one cannot hide; every Load-bearing row carries `demote_by:` / `demote_when:`; the daily calendar exits 5 on a lapse. Pre-existing debt is pinned shrink-only (drain: #4122) | `scripts/obligation_carriers.py`; `tests/test_obligation_carriers_3597.py`; `scripts/operating_calendar.py --due` |
| `Now` sits at zero actionable stories, or a `Later` issue ages past 60d with nobody calling promote-or-close | Now-refill + `Later` sweep (#1870), step (e9) | `scripts/backlog_next.py`; `.claude/skills/wrap/SKILL.md` step (e9) |
| The blocking `now_liveness` finding fires with no reachable remedy — the refill walked `Next` only while ADR-099 ¶3's `Roadmap` path named no actor; and a milestone-only promotion just swapped it for a blocking `score_line_canonical` | Derived Now-refill plan (#3254), embedded in the (e7) finding and run at (e9) | `backlog_next.plan_now_refill` / `--refill-now`; `tests/test_now_refill_remedy_3254.py` |
| `Now` is at the liveness floor by COUNT while a whole `model:*` lane has zero startable stories — the refill is dischargeable with work the running session cannot begin | `now_lane_coverage` (#3254, ADVISORY) + the `--lane` scoping on the (e7) gate and the plan | `scripts/check_backlog_hygiene.py --lane`; `scripts/backlog_next.py --refill-now --lane` |
| A memory topic file exists un-indexed from `MEMORY.md`/`project_shipped_archive.md` | Orphan/broken-link gate (#1259), step (c) | inline bash loop, `.claude/skills/wrap/SKILL.md` step (c) |
| A `MEMORY.md` index correction didn't carry through to the topic file's body | Body-follows-index gate (#1342), step (c) | `scripts/check_memory_body_facts.py` |
| A CloudWatch alarm sits in ALARM >72h with no citation, normalizing among the chronic reds | Alarm-citation gate (#1959), step (e10) | `scripts/check_alarm_citations.py`; `docs/alarm_citations.json` |
| A CloudWatch alarm fires and clears between wraps — invisible to current-state duration by construction (a 24h-window alarm can flap with 1–3 min dwells; measured 35 cycles off one planted datapoint) | Fired-and-cleared flap detector folded into the alarm-citation gate (#2912), step (e10) — reads `describe-alarm-history` transitions over the same 72h window; a transition count is the honest signal, current-state duration is not (ADR-104) | `scripts/check_alarm_citations.py::flapped_uncited`; `docs/alarm_citations.json` |
| An alarm red >72h is "cited" by an entry nobody has re-checked since it went red — a citation written the morning of the transition about the previous cause reads identical to one written after | Citation AGE predicate (#4034), folded into the alarm-citation gate, step (e10): the citation's `cause_observed`/`added` stamp must POST-DATE the StateTransitionedTimestamp (a bare date must be a later day) | `scripts/alarm_citation_age.py`; hook in `scripts/check_alarm_citations.py::main` |
| A suppressor (an alarm whose ALARM state gates a composite) stuck red withholds its composite's page forever while every sweep excludes it as "red by design" | Suppressor registry (#4034): type + window + end condition + consumed composites (contract-tested against the alarm_rule AST, and every NOT() term must be registered); sweeps exclude via `suppression_holds()` only inside the window, and escalate it past | `cdk/stacks/constants.SUPPRESSOR_REGISTRY`; `tests/test_suppressor_registry_4034.py` |
| A `::warning::` annotation on green main (e.g. the duration-budget warner below) goes untriaged | Standing-warning triage gate (#1966), step (e11) | `scripts/check_ci_warnings.py` |
| A session ships standing machinery (gate/writer/watcher) and `docs/PROPORTIONALITY.md` never hears about it | Proportionality-ledger gate (#2380/#2761), step (e12) | `scripts/check_proportionality_ledger.py`; `docs/PROPORTIONALITY.md` |
| A truncated wrap drops gate marker lines while the handover reads complete (measured: 20 missing lines in a 25-handover window, ALL in 4 wraps — whole-wrap collapse) | Handover line assertion (#3006), wrap Phase 3 (before the (f) commit) | `scripts/check_handover_lines.py` — markers derived from `wrap.md`'s own step contracts, never hand-listed |
| A wrap gate is skipped because running 12 sequential checks and re-editing the handover per gate invites truncation | Batched gate runner (#3007) — Phase 1 gather (parallel, all failures reported together, draft marker block pre-filled) + Phase 3 verify | `scripts/wrap_gates.py` |
| The table has no copy older than PITR's 35 days; an admin credential can still destroy a version under a protected prefix; recovery switched off or an unsent daily brief raises nothing | Backup recoverability (#6352): the monthly `ExportTableToPointInTime` to `backups/ddb-export/` (one prefix shared by code, role grant, lifecycle rule and the delete Deny; never public, never replicated; encrypted under its own retained key), `s3:DeleteObjectVersion` in the `ProtectDataFromDeployScripts` Deny for the same two principals, and the alarms `life-platform-canary-pitr-disabled` and `daily-brief-not-sent-24h`, each carrying its response action | `tests/test_backup_recoverability_6352.py`, `deploy/drift_sentinel.py` |
| The account's CloudTrail trail stops delivering — a `put-bucket-policy` from one of two twin documents drops the `cloudtrail.amazonaws.com` statements; the trail lives outside CDK, so no drift check sees it (115 silent days, 2026-07-08 → 10-31) | CloudTrail delivery dead-man (#5512): `deploy/bucket_policy.json` is the ONE bucket-policy document (both halves pinned exactly, no inline twin in the setup script), and the daily `{check_ingest_liveness}` run emits `CloudTrailDeliveryStale` for the `cloudtrail-delivery-stale` alarm — stale on an old delivery, a delivery error, logging off, OR an unreadable status | `tests/test_cloudtrail_delivery_deadman_5512.py` (probe: `pipeline_health_check_lambda._check_cloudtrail_delivery`) |

**CI gates** (`.github/workflows/ci-cd.yml` unless noted — every push to `main` or a PR):

| Defect class | Owning gate | Where |
|---|---|---|
| Unformatted/unsorted Python, a stale-typed module, a syntax error | Lint job (`black`/`ruff`/`mypy`/`py_compile`) | §4 above |
| A function grows past 150 logical lines, or one already over it grows further — a module-size ceiling cannot see a long function inside a mid-sized module (craft review 2026-10-13 finding 5: no gate bounded function length) | Function-length ratchet (#4880, D3): AST + #3537 logical-line measure over git-tracked `lambdas/ mcp/ scripts/ deploy/`; a new over-ceiling function reds, a recorded one may not grow past its number, an entry that dropped under or vanished must be pruned; the debt is pinned in the down-only `FUNCTION_LENGTH_COUNTS` (`python3 tests/test_function_length_guard_4880.py` prints the live table). Whether it becomes a written `docs/ENGINEERING_STANDARDS.md` rule awaits an owner direction | `tests/test_function_length_guard_4880.py`; module-size sibling `tests/test_module_size_guard.py` |
| The inbound-email door loses its authentication verdict: a fallback address returns to the parser's allowlist, a record-writing call moves above the sender verdict, the SES receipt rule's gate action stops being the rule's first and only RequestResponse action, or the gate's role grows a grant (#4633 — the 2026-10-04 sweep's top security finding) | Inbound auth verdict pins: the gate's disposition on real receipt shapes, the parser's refusal on every route, the no-fallback AST check, the write-site inventory below the verdict, the CDK rule's static shape | `tests/test_inbound_auth_gate_4633.py` · `cdk/stacks/operational_stack.py` §9a |
| A reader page's static main content gains a builder term the vocabulary registry ruled cut/renamed, or an unglossed keep-with-gloss term (#4182 ruling vii) | Vocabulary registry guard + shrink-only ledger | `site/data/glossary.json` (registry) · `tests/test_site_vocabulary_registry.py` · `ledgers/site_vocabulary_residue.py` |
| A new page joins the nav-reachable set from `/` without the reach ceiling being lowered first (#4182 ruling vi — 39 at landing, the owner's cap set by lowering the number) | Static-reach ratchet | `tests/test_site_nav_reach_ratchet.py` · `tests/site_text.py` (the census) |
| A `deploy/**`-only push (e.g. `smoke_test_site.sh`, the script that can auto-rollback the public site) reaches main with ZERO CI runs — a legitimate `paths:` skip indistinguishable from a swallowed push (#2881, DEVOPS-01 class) | `deploy/**` added to `ci-cd.yml`'s push `paths:`; a new `bash -n` syntax-check step in `ci-lint.yml` closes the gap black/ruff/py_compile never covered (shell scripts) | `ci-lint.yml` step "Shell syntax check (bash -n)" (#2881); the `paths:` half is history — see §4a0 (#3378) |
| A Lambda/CDK deploy artifact or its wiring is broken (IAM, handler names, DDB patterns, MCP registry) | `test-critical` deploy-critical lane (ADR-117) | §4a above |
| A merged IAM grant sits undeployed because its only path is an owner-run `cdk deploy` — OR an IAM change ships through CI without a human reading it (the two failure modes the R8-ST6 grep traded between; INCIDENT_LOG 2026-08-14 P1 / 2026-08-15 P3) | Additive-IAM gate (#2834, ADR-065 amendment 2026-08-30): statement-level TEMPLATE diff — `ALLOW-ADDITIVE` deploys through CI (re-evaluated at apply time, `--exclusively`, convergence-proved, ledgered to `remediation-log/iam-additive-gate/`), `OWNER-REQUIRED` strands Plan by name, unparseable fails closed (exit 2); the allowed shape is a dated, ratcheted registry; the Deploy job reds if the verdict output is ABSENT | `deploy/iam_additive_gate.py` (+ `_registry`); `tests/test_iam_additive_gate{,_guards}_2834.py`; §4d(2) |
| CloudFormation-via-CI grants or destroys outside the platform's namespace because the additive-IAM gate's parser was wrong, was skipped, or never saw the template — the residual the #2834 amendment named in writing (the cfn-exec role is `AdministratorAccess` with no boundary) | CDK cfn-exec permissions boundary (#3340, ADR-065 amendment 2026-08-31): one derived managed policy attached to all three regional exec roles — Allow broad, then 16 explicit Denies IAM enforces regardless of what the gate parses (protected S3 prefixes + the DIL-027 replica, IAM writes outside the enrolled name families, the fence removing itself, the account/audit/key/secret/data control planes, a region pin). The gate is the belt; this is the braces. Derived by `deploy/derive_cfn_exec_boundary.py`, asserted by `deploy/verify_oidc_iam.py --strict` (`BOUNDARY-MISSING`/`-DRIFT`/`-UNREADABLE` are all red), mutation-probed by `infra/iam/boundary_probe/` | `infra/iam/cdk-cfn-exec-boundary.boundary.json`; `tests/test_cfn_exec_boundary_3340.py`; `infra/iam/README.md` |
| A PR reds only tests the `premerge` marker deselects — 7/7 green pre-merge, red main on landing (≥4 in 5 days) | Pre-merge full unit suite (#3025): same selection as the post-merge coverage gate, no instrumentation; parity + unpiped rules contract-tested | `pr-checks.yml` job `full-suite`; `tests/test_full_suite_premerge_3025.py` |
| One pathological test regresses badly but hides inside the aggregate wall-clock budget (the 180.85s case) | Per-test duration warner (#3025, folding #2692): `::warning` above 90s in every lane, triaged by the wrap's e11 gate | `tests/conftest.py::slow_test_warning_lines` |
| A dependency/CDK toolchain version silently floats | Pinned-both-directions check | §4 above ("CDK toolchain is pinned both directions") |
| A deprecated secret name still referenced | "Deprecated secrets scan" step | `.github/workflows/ci-cd.yml`, job `test` |
| An upstream vendor API payload shape drifted | `test_upstream_contracts.py` (ER-02) | `.github/workflows/ci-cd.yml`, job `test` |
| Line coverage regresses below the enforced floor | Coverage gate (`fail_under` in `pyproject.toml` `[tool.coverage.report]` — the canonical floor, an up-only ratchet; read it there, ADR-080) | `.github/workflows/ci-test.yml`, job `test` |
| The coverage floor silently lags measured coverage | Coverage-gap drift warning (#1206) | `scripts/coverage_gap_warn.py` |
| Real coverage is deleted down into the floor's anti-flap headroom — every gate still green | Measured-coverage high-water ratchet, ENFORCING (#1658) | `scripts/coverage_gap_warn.py --high-water`; `RATCHET_HIGH_WATER` in `tests/test_coverage_floor_ratchet.py` |
| The Unit Tests job's own wall-clock silently climbs (157s→294s→688s→830s→1507s→1994s; budget raised 480→900→1200→1500→1950s by #1966/#2152/#3025/#3106) | Suite-duration budget warning (#1349/#1966/#2152/#3025/#3106) | `scripts/coverage_gap_warn.py --duration-seconds`; ratchet in `tests/test_duration_budget_ratchet.py` |
| **The budget is raised every time it fires, so the fifth raise guarantees a sixth breach** — the class's own response was the defect (#3224). Measured 2026-08-27: the suite grew 5.3% in tests but 32.9% in wall clock, i.e. mean cost per test rose 26.2%; the dominant term is N tests each shelling out to the same whole-repo scanner, not test count | Hard ceiling the budget may not be raised past, pinned to `pr-checks.yml` `full-suite`'s own timeout (#3224) | `HARD_CEILING_SECONDS` + the full class record in `tests/test_duration_budget_ratchet.py` |
| The same whole-repo scan is spawned once per test that asserts it — cost = (callers) × (scan cost), and both grow with the repo (three tests each paid ~27.5s for a byte-identical `check_doc_facts.py` on the 1994s run) | Per-process memoized repo scan; call sites guarded structurally so a revert to a bare `subprocess.run` cannot go quiet (#3224) | `tests/repo_scan_cache.py`; `tests/test_repo_scan_cache_3224.py` |
| A visible page/component regresses (layout break, blank data-bind, JS error) | Visual-QA (Playwright + Bedrock vision) | §4b above |
| A door a first-time reader can't say the purpose of, or wouldn't know what to click | Comprehension judge — ADVISORY until 2026-10-10 (#4182 M4) | `qa/comprehension_qa.py`; `visual-qa.yml` step |
| A merged repo `config/` change never reaches the S3 object the API reads ("merged but not serving") | Config-twin sync on merge + daily drift check (#2019) | `deploy/config_twin_sync.py`; `.github/workflows/config-drift.yml`; §7 above |
| A live `config/` object a Lambda reads is stale or unowned — a writer class the repo-twin check cannot see | Config mirror ownership + freshness audit (#2057) | `deploy/config_mirror_audit.py`; `.github/workflows/config-drift.yml`; §7 above |
| A registry published through two prefixes drifts between its copies — two endpoints, two answers | `config/` ↔ `site/config/` byte parity (#2084) | `tests/test_config_site_mirror_parity.py`; §7 above |
| A consumer hand-types a copy of registry vocabulary (source ids, persona ids, lambda names, alarm names) — the missed-consumer class (#2842 WS-A) | Kernel conformance guard (#2844): AST sweep + shrink-only dated exemption ledger; editing an exempted list re-reds it by content-keying | `tests/test_conformance_guard_2844.py`; ledger `ledgers/conformance_residue.py`; charter standing rule 1 |
| A training target (the step floor/target, the rate band, the lifting-minute budget, the 6-week / 3-week cadences, the session sequence names, a scheduled deload week, a movement gate weight, a weekly volume band, an RPE effort ceiling) is hand-typed into the engine, a critic, an MCP tool, the nutrition API, a second config or a coaching skill instead of read from `config/training_charter.json` — the scattered-literal class the 2026-10-18 training-panel review named (#5068, ADR-164); and the public/private leg: a published surface (lambdas/web, lambdas/emails) reads the merged charter — the May target, or the owner twin's body/appearance targets — instead of the whitelisted `public_view()` (#5087, owner ruling 2026-10-18: no May countdown or target on the site) | Charter derivation guard: a code-line sweep (comments/docstrings stripped) of lambdas/training, `lambdas/coach/critics*.py`, four MCP tool modules, `site_api_nutrition.py`, `config/user_goals.json` and the coaching skills (`COACH_SESSION.md` included), its eleven patterns' numbers DERIVED from the charter, every pre-existing copy pinned in a shrink-only ledger whose row count may only fall; plus the privacy sweep — the tracked files carry no private key or value, the whitelist names no `governing_goal.*`/private path, and an AST walk of the published trees allows `public_view` only | `tests/test_training_charter_{derivation_5068,privacy_5087}.py`; ledger `ledgers/training_charter_residue.py` |
| The system model or its rendering goes stale or gets hand-edited — the dependency picture lies again (#2839's false-edges class) | System-model drift gate (#2845): CI regenerates `model/platform_model.json` + `docs/DEPENDENCY_GRAPH.md` from source and diffs byte-for-byte; known-true-edge pins catch extractor regressions | `tests/test_platform_model_drift.py`; generator `scripts/generate_platform_model.py`; queries `scripts/blast_radius.py` |
| A producer and a consumer each pass their OWN tests against their OWN idea of a shape while the WIRE disagrees — the fixture-not-the-wire class (§9a). Measured instances: `site_stats_refresh_lambda` reads `tier0_streak` off `habit_scores` (which writes `t0_perfect_streak`); `coach_observatory_renderer` reads `journaling_prompt` off `OUTPUT#` rows (which no writer emits) — both green in every existing test | Producer/consumer contract sweep (#2847, charter primitive 4 generalised from #2813): the REAL producer's output round-trips through the REAL consumer, then a disagreement is injected into BOTH sides — PRODUCER SIDE reds when the mutated path is absent from what the producer emits, CONSUMER SIDE reds when the consumer's answer does not move. Coverage is a floor + ratchet (named pairs · enrolled count · pinned writer set per contracted partition); the candidate universe is derived live from the #2845 model's edge plane | `tests/test_pair_contract_sweep_2847.py`; registry `tests/pair_contract_registry.py`; model plane `contracts` |
| A change makes a module a NEW participant in a shape another module already depends on, and nobody decides whether the two must agree — the pair is born untested (#2847 box 4; charter standing rule 3, "a contract test AT BIRTH"). This is the birth event behind both measured §9a instances: #2804's dead-zone read and #2214's dual writer each began as a second party joining a live shape | Must-agree seam guard (#2847 box 4): derives the seam census `(partition, module, direction)` from the #2845 model's edge plane, **built live from source** (the committed model regenerates in batches, so a committed-file read would be dark on exactly the PR that adds the seam), subtracts the seams covered by an enrolled `PairContract`, and reds on anything not in the dated shrink-only ledger. Enrolling a contract takes its rows OUT — the ratchet's downward gear. Baseline frozen at its seed date so it cannot be grown as an escape hatch; new seams need a 40-char argued exemption. Peer of #2844 (rule 1) and #2846, **not** a row inside #2844's vocabulary sweep — "these two must agree about a shape" has no token to match (the category mismatch PR #3169 named, resolved by siting rather than by distorting that guard). Blind spot pinned: the model resolves 72% of edge sites; a seam behind a dynamic helper read is invisible and a resolution drop reds | `tests/test_pair_seam_conformance_2847.py`; `tests/pair_seam_guard_lib.py`; `ledgers/pair_seam_residue.py` |
| A reader page shows the coaches' count of right calls with nothing to compare it to — a hit rate that reads as skill when a guess that nothing changes would have scored the same (epic #4580 rule 3) | Coach-count comparison guard (#4585): every site module and inline page script that reads a coach-record field or prints the record's words must render `coachComparison`/`comparisonText` (the `comparison.sentence` the API serves beside every count, `coach/coach_baseline.py`); importers of a formatter's count export are held too; baked-in "K of N checked calls" text is caught by a static sweep. Mutation control strips the comparison from every live member and requires each to red | `tests/test_coach_count_comparison_guard_4585.py`; server side `tests/test_coach_baseline_4585.py` |
| A judgment ritual (review cadence) silently stops running — the filing rate drops to zero for that lens while every deterministic gate stays green (#2832's measured state: 4 of 5 review families dark) | Operating-calendar dead-man (#2832): daily scheduled sweep of artifact-dated probes; OVERDUE reds the run → remediation triage. The registry/doc-drift half (`--check`) gates in docs-ci; the SET guard + mutation proofs live in the pre-merge lane | `scripts/operating_calendar.py --due`; workflow + tests in `docs/OPERATING_CALENDAR.md`'s header |
| A skill or subagent prompt carries a dead reference, a stale conditional pointer, or no frontmatter at all — silent, because a wrong instruction misleads the next session instead of raising | Skill-corpus contract (`skill_lint`): frontmatter well-formedness, `allowed-tools`/`tools` presence, every backticked repo path resolves (including `path:LINE` citations and `::symbol` anchors), conditional pointers at CLOSED issues, and a dated down-only ratchet for skills with no contract test. Runs offline with no third-party import, so no missing package can make it dark (#3234). Mutation proof is its own CI step | `scripts/skill_lint.py` (`--offline`, proof `--self-test`); `tests/test_skill_contract.py` |
| A scheduled workflow silently STOPS FIRING — the advisory auto-filer (#1447) is armed on a run's *result* and its close policy is "auto-closes on the next green run", so a cron that never fires never files, never re-comments, and the surface is unwatched while its tracker issue reads healthy (#3213's measured case: `Visual QA (standalone)` had no run at all on 2026-08-26, ~1.5h past due, and nothing anywhere said so). Distinct from "fired and failed", which #1447 already owns — the classifier here is not passed a `conclusion` and structurally cannot express an opinion about one | Scheduled-workflow cadence watch (#3213, epic #2799): every `cron:` in `.github/workflows/` carries a watched/unwatched ruling; cadence is DERIVED from the workflow's own cron (worst legitimate gap, so Mon/Wed/Fri is 72h not 48h), grace is declared with a measured basis. Reports `stale` vs `never-fired` vs `unverified`, and exits **2** when it could verify nothing — "I could not look" is never a pass. Runs on `push: main` + `workflow_dispatch`, **never on `schedule`**: GitHub silences cron as a class (dropped under load; auto-disabled after 60 days of repo inactivity), so a watcher on that trigger cannot detect its own absence | `scripts/check_cron_freshness.py`; registry `scripts/scheduled_workflow_registry.py` |
| A generator-owned artifact (doc-sync literals, ADR index, chrome block) goes stale across a merge queue | Merge-day reconcile job | §4c above |
| A doc claims a stale count/version/cadence in any phrasing | `check_doc_facts.py` | §8 above |
| A page references a retired concept | `check_doc_tombstones.py` + `docs/_lint/tombstones.txt` | §8 above |
| A relative doc link/anchor is broken | `check_doc_links.py` | §8 above |
| A canonical page is unindexed or unverified >180d | `check_doc_index.py` | §8 above |
| A doc-sync literal (test/alarm/lambda count) drifts from ground truth | `deploy/sync_doc_metadata.py --check` | §8 above; literals excluded from this table's edits (see CLAUDE.md) |
| `health-auto-export-webhook` gains a second ingress (an out-of-IaC API Gateway) or a wider-than-declared invoke grant | HAE webhook single-ingress parity (#1946) | `deploy/check_hae_webhook_ingress_drift.py --strict` + its daily blocking workflow |
| A security-tier Lambda log group (canary, key-rotator, dlq-consumer, cf-auth, buddy-auth) retains for other than the `docs/DATA_GOVERNANCE.md` 90 days in ANY region — including a Lambda@Edge replica group a newly-served region just created at NEVER_EXPIRE (#3278: five regions sat that way, unpoliced) | Security log-retention declared-vs-live sweep (#3278): declared once in `cdk/stacks/constants.py`, derived by CDK for the regional functions, asserted weekly across every enabled region; the doc row is asserted against the same constant offline | `deploy/sentinel_log_retention.py`; `deploy/apply_log_retention.py --apply`; `tests/test_security_log_retention_3278.py` |
| A producer Lambda silently stops running while its exemption (or the absence of any schedule) means nothing measures it — the heartbeat ledger accepted 51 such deaths | Producer census (#4034), drift-sentinel leg: every Lambda that can write a `deploy/emf_namespace_ledger.py` namespace graded on AWS/Lambda Invocations against its cadence | `deploy/sentinel_producer_census.py`; `tests/test_producer_census_4034.py` |
| A deploy renames a metric, disables an alarm's actions or deletes a heartbeat alarm, and the ledger (which checks NAMES in source) stays green over a blind sensor | Post-deploy sensor self-tests (#4034): the set derived from the heartbeat COVERAGE registry, each doing its real read + a scratch write. It runs as the LAST step of every `deploy/cdk_deploy.sh` (#5522; also `deploy/post_cdk_smoke.sh`) and a degraded verdict exits 1 there; its own silence is the `sensor-self-test-stale` alarm (no `SelfTestWrite` in 35 days, via pipeline-health-check's `SensorSelfTestStale` gauge). CI's own `cdk deploy` path does not run it | `deploy/sensor_self_test.py`; `tests/test_sensor_self_test_4034.py`; `tests/test_sensor_self_test_caller_5522.py` |
| A deploy gate carves out a legitimately-absent value with a **day-number proxy** instead of the real predicate — the proxy expires while the condition still holds, so every subsequent `site/**` merge deploys, fails smoke, and auto-rolls-back (the 2026-08-18 `/api/vitals` class: `day_n <= 1` vs. "has a weigh-in happened") | Weigh-in-keyed vitals carve-out (#2878): the predicate is read from `/api/source_freshness` — a different lambda module and an un-genesis-clamped query — so the two sources must agree, and a dropped in-cycle weigh-in still FAILs. Unreadable freshness fails closed | `deploy/smoke_test_site.sh` § "API data quality" |
| A public route serves **handled** 5xx indefinitely at AWS/Lambda `Errors` = 0 — the top-level `except` returns `_error(500, …)` instead of re-raising, so every existing alarm stays OK (the 2026-07-19 `/api/fulfillment_ritual` ~4h class) | Handled-5xx EMF metric + `site-api-handled-5xx` alarm (#2819), emitted from the error **envelope** — not the route log, which the early-returning routes never reach | `tests/test_handled_5xx_metric_2819.py`; `site_api_common::emit_handled_5xx`; `serve_stack.py` |
| A tracked file instructs — or a commit on `main` carries — a Claude tool-attribution trailer, against the owner's 2026-08-12 authorship decision (CLAUDE.md "Authorship"); four instruction files drifted, one driving the unattended remediation agent (#3005) | No-tool-attribution guard (#3005): tracked-file instruction scan (allowlist = only the files that state the ban) + reachable-history trailer scan since the ban date; predicates mutation-proved both directions | `tests/test_no_tool_attribution_3005.py` |
| A published chronicle week has no Panel episode and no named dated hold after 48 h (episodes 1 and 2 went ungenerated for three weeks, #4365), a hold sits past 7 days (wk3, held 2026-09-25), a published week leaves no `LEDGER#` row, or the Monday `StoryQuestionsMonday` send never goes out — every one a run that happened and left nothing, invisible to a function-name heartbeat | Story Desk season dead-men (#4539) — nightly, not a CI gate: three checks on the `life-platform-qa-smoke` invoke, red through `qa-smoke-failures` | `lambdas/operational/story_season_qa.py`; enrolled in `tests/test_heartbeat_completeness.py` |
| A coach's honest recovery/HRV TREND sentence (an EWMA / rolling / N-day-average / "climbed from X to Y") is read as a claim about the current reading and reddens `cross_surface:vitals` against the cockpit (the 2026-09-25 `qa-smoke-failures` specimen) | Trend/aggregate classifier (#4180): `classify_claims` splits every cited figure into `current` / `trend_end` / `trend_start`; only `current` is compared with the cockpit, a trend's END is compared against a served `{metric}_ewma` field if one exists (else skipped), and a trend's START is always skipped — every skip named in the check's detail line | `lambdas/operational/weight_truth_qa.py`; `tests/test_cross_surface_vitals_trend_classifier_4180.py` |
| Two coach texts served on one page state the same quantity (protein/rate/vitals/days-logged) with different values, or a coach figure contradicts the engine's own served fact for the window it names, with nothing comparing them (the 2026-09-25 corpus: protein 106.9g/141g/154g and rate 3.7/−4.4 lb/wk, `cross_surface:*` green throughout) | `cross_surface:coach_consistency` + `cross_surface:coach_vs_engine` legs (#4186), sharing #4180's classifier so a trend/dated figure is never mis-compared; the corpus is every served coach text — `coaches[]` AND the page-level `weekly_priority`/`lead_daily` lead reads (`served_coach_texts`; reading `coaches[]` alone extracted 0 claims live on 2026-09-27 while the 106.9g sentence was still served); both emit a claim count (extracted/compared/skipped) every run, printed as a `[QA] COUNT` log line green or red | `lambdas/operational/weight_truth_qa.py`; `tests/test_cross_surface_coach_agreement_4186.py` |
| A story installment (chronicle post or Panel script) ships cut off — the writer stopped at `max_tokens` and nothing read `stop_reason`, the last sentence or the footer (wk3 published, wk4 drafted, 2026-09) | Story completeness gate (#4535) | `lambdas/content/story_checks.py::completeness`; fixture + mutation control `tests/test_story_desk.py` |
| A reader surface on the story door carries a cycle/reset/attempt count, ordinal or cardinal, in a title or a body (owner ruling 2026-09-26, ADR-157 point 5; a published title did), carries off-record specifics (a family member or partner, his employer or colleagues), names the machinery ("the desk flagged"), or narrates an export lag as a behaviour — and the check ran only inside the desk's writers, so the legacy chronicle writer, a reused generation cache, the "previously on" recap, the Panel's legacy writer and a desk episode's title never met it | Story-door gate (#4538): ONE shared check, `story_checks.reader_surface`, called at each path's own chokepoint — the chronicle handler holds the week (`story_door_hold`), the recap is dropped, the Panel holds on a counted line or desk title (`story-door`) and a legacy title/excerpt falls back to the bare episode number. The journal-derived input carries the one off-record label (`OFF_RECORD_JOURNAL_HEADER`). Mutation evidence (2026-10-03, each run red then restored green): `if _door:`→`if False:` in the handler; `if door:`→`if False:` in the recap; the desk title gate's result discarded; the shared check dropped from `_safety_gate`; the count patterns and the off-record patterns each skipped; the numbered-label lookbehind removed (the false-positive control — "Day 3 starts" must pass). **The count rule is a structure, not a phrase (2026-10-04):** a number beside the restart vocabulary in five shapes — ordinal + noun, cardinal + nouns, noun + number ("attempt 17", the owner's own 2026-09-19 words, passed the first version), a count of times, a tally ("16 lost · 0 kept") — with a date, a year, a clock time, a barbell and a sleep-stage count let through, because the chronicle chokepoint holds the week on a finding. The recap CARDS are on it too (#4538 follow-up): `content/recap_gate.gate` runs `reader_surface(..., constructed=True)` over the whole card blob (captions, labels, coach line) and holds with hit kind `story-door`; the parity test `test_the_shared_check_blocks_everything_the_recap_card_rule_blocks` proved the swap loses nothing, and `tests/test_recap_story_door_4538.py` holds the card fixtures with a mutation control (shared check neutered -> the counted caption publishes). Mutation evidence (2026-10-04, each red then restored green): `_count_findings` returning nothing; the bare noun+number pattern unmatched (red on the chronicle, recap and Panel fixtures at once); the tally verbs unmatched; `_is_a_legitimate_number` always False and the ordinal pattern allowed a plural noun (the two false-positive controls — "October 4 starts cold" must pass); `constructed` mode disabled | `lambdas/content/story_checks.py::reader_surface`; `tests/test_story_desk.py`, `tests/test_story_desk_wiring.py` |
| A served static page, a sitemap entry or a posts-feed chapter title presents a count of earlier starts, attempts, cycles or resets (owner ruling 2026-09-26) — the #4538 check ran only at the story door's chokepoints, so whole pages built around a cross-start comparison stayed served AND advertised in `sitemap.xml` with no `noindex` (#4604: nine pages, plus a chapter title baked into `/story/` and `/story/chronicle/`) | Reader-surface set sweep (#4604): the SAME `story_checks.reader_surface` over every `site/**/*.html` but `site/legacy/` (visible text + head/unfurl copy, prose mode), every sitemap `<loc>` read as words (constructed mode) and the chapter titles in the committed feeds (`scripts/proof_snapshot.json`, `tests/fixtures/kit_pages_4586/posts.json`, `site/journal/blog.json`; constructed mode). The pages awaiting the owner's per-page ruling are a shrink-only ledger, `scripts/v4_chrome.py::HELD_UNTIL_RULED` (each names #4604; the test freezes the filed set): skipped by the count sweep but each must carry `noindex` (emitted by its generator via `v4_chrome.robots_meta`) and is excluded by `v4_build_sitemap.registry_urls` even if the tag goes missing; a retired held page reds the stale ledger. Mutation evidence (2026-10-12, each red then restored green): `reader_surface`'s count half returning nothing (the page, head-copy and chapter-title controls red); the noindex line removed from a real held page (the guard red); against `origin/main`'s tree the sweep returns 20 findings (nine sitemap entries, nine missing noindex, the chapter title on two pages). Blind spot pinned in the docstring: a count the page renders from the API at runtime is invisible to a static sweep | `tests/test_reader_surface_sweep_4604.py`; ledger `scripts/v4_chrome.py::HELD_UNTIL_RULED` |
| A story figure is not in the week's window-bounded dossier — a computed difference, an estimate, or a wrong target (the profile's 1,800/190 against the plan's 1,500/170) | Story dossier grounding (#4532, ADR-104) | `lambdas/content/story_checks.py::ungrounded_numbers` over `content/story_dossier.py`; `tests/test_story_desk.py` |
| The season loses its memory — a thread leads a third week running, a promised payoff never returns, a tombstoned prior-cycle row becomes last week's bet | Season-ledger continuity (#4533) | `lambdas/content/story_ledger.py::continuity_findings` + `latest_visible`; `tests/test_story_desk.py` |
| A change to the training charter, the engine templates, the planning skills or the coach prompts quietly makes the plan worse — or the rubric that grades it stops telling a good plan from a bad one (the 2026-10-18 panel review had no baseline) | Panel rubric regression gate (#5072): the golden plan cases graded by `config/panel_rubric.json` — the code pre-score (ADR-105) plus the blinded judge — fail when the good charter plan drops below the charter's `panel_target` (overall letter, every seat's floor) or a negative control (frozen accessories + no progression, a scheduled deload, a 2.5 h session, cardio with no dose) passes a criterion it exists to fail. `--recorded` (replayed judge, offline) runs in the unit suite on every PR; `--live` (route `charter.judge_gate`, a band-3 CI feature in `budget_guard.CI_GATE_FEATURES`) is the path-filtered `panel-rubric-gate.yml` job (owner-approved workflow). Mutation evidence 2026-10-19 (each restored, md5 checked): the dose check made to pass everything (exit 1, the no-dose control named), the gate's exit forced to 0 (the mutation test red), the session-band floor raised 10 min (exit 1, the good plan named) | `scripts/panel_rubric_gate.py`; `tests/test_panel_rubric_5072.py`; fixtures `tests/fixtures/panel_golden_5072/` |
| A grading code path rewrites a settled `PREDICTION#` grade (`status`/`outcome`/`outcome_notes`) without the correction ledger, stamps an `evaluator_version` beside grade text another version wrote, or a rule bump re-selects an already-corrected (owner-ruled) row | Settled-grade invariants (#5613, owner integrity item 7): a settled grade changes only through `grade_corrections.apply_correction` (original kept; `corrected_at`, `reason`, `evaluator_version`, `basis` recorded); the scheduled grader's write refuses a settled row; a verdict that stands is a `restate` correction, never a bare stamp; re-grade selection keys on `has_correction_history`, never on a reason prefix. An AST sweep of `lambdas/`, `deploy/`, `scripts/`, `mcp/` fails on any other writer | `lambdas/coach/grade_corrections.py`; `tests/test_settled_grade_writers_5613.py` |
| A public payload names a restraint habit outside the two categories `docs/DATA_GOVERNANCE.md` allows to be named (alcohol, food delivery) — by label, slug or tracker id — because a new route, a new field or a renamed habit reached the wire without asking the policy; or the rule is "fixed" in a renderer while the payload still carries the label (#5948: one renderer on one page was fixed on 2026-06-23 and five payloads served the labels for 144 more days) | Restraint-label wire gate: both issue endpoints at handler level on fixture rows holding nameable and non-nameable habits, and a fresh-interpreter walk of EVERY public GET route (the set is read from the router) against a table planted with synthetic restraint names, each marked a restraint by a different signal (tracker group, stored streak key, registry flag). Must-fail controls: a label let back through the policy reds the handler assertions, and the `--ungated` walk must find the canaries on exactly the routes the policy governs. The governance sentence and the module's two categories are held equal | `tests/test_restraint_labels_5948.py`; `tests/restraint_route_walk.py`; `lambdas/common/restraint_publication.py` |
| A deployed function or a scheduled workflow gains a model call and nothing names the operating-profile key that governs it, so switching scheduled AI off would leave it running; or a catalogue row outlives the function, schedule row or workflow it names | Operating-profile coverage guard (#6748): the model-calling functions are derived by call graph from every handler, the scheduled workflows by import closure, and both are held against `AI_JOBS` in both directions; every model route and budget feature needs a row; a scheduled job can never carry no key; the excused list is empty and stays empty | `tests/test_operating_profile_coverage.py` · `tests/operating_profile_reach.py` |
| Ingestion, deterministic compute, the shared `common/` modules, the evidence package or an MCP data tool starts reading the operating-profile parameter, so a mode change could alter Core output | Core independence guard (#6748): only the listed readers and the handlers of catalogued jobs may import `ai.operating_profile` or name the parameter, Core paths never may, and a Core handler with no model call has no call path into the reader | `tests/test_core_profile_independence.py` |

**Pre-commit hook** (`scripts/install_hooks.sh`, installed once per clone — runs on every local commit):

| Defect class | Owning gate | Where |
|---|---|---|
| A staged Python file isn't `black`/`ruff` clean | Format gate (#785/CLAUDE-02) | `scripts/install_hooks.sh` |
| The hook's `black`/`ruff` is a *different version* than CI pins — it blocks correct commits, and obeying it reds CI | Pinned-formatter resolution (#2570) | `deploy/lib/pinned_formatters.sh`, shared by the hook + `deploy/agent_commit.sh` + `make preflight` |
| A doc-sync literal is stale at commit time | `sync_doc_metadata.py --apply`, auto-staged | `scripts/install_hooks.sh` |
| A PR's check rollup is EMPTY, or non-empty but missing a required check, and ad-hoc `gh pr checks \| grep -c` tooling reads it as green (#2830) | PR-green rollup assertion — `total>0` AND `0` not-green AND every expected check present; parses both the `statusCheckRollup` and `gh pr checks --json bucket` dialects | `scripts/assert_pr_green.py`; expected set derived from `deploy/github_posture.json` |
| A push to `main` mints ZERO workflow runs (the swallowed push) and no session is watching (#2826) | `head_coverage()` on `deploy-wedge-watch.yml`'s hourly cron (#6715); three-way exit (0 ok / 1 confirmed swallow / 2 indeterminate) so it cannot fail dark. Distinguishes a genuine swallow from a path-filter skip and from a `GITHUB_TOKEN` bot push, which never dispatches. Since #3378 removed ci-cd.yml's push filter, the path-filter-skip state is unreachable for ci-cd on main — a zero-run HEAD there is a swallow or a bot push, nothing else | `scripts/check_main_green.py --head-coverage-check` |
| A `gh run rerun --failed` after a main-side fix re-tests the STALE merge commit — the merge ref is snapshotted into the run at creation, so a rerun can never pick up the fix (verified live 2026-08-31: the rerun checked out `Merge <pr> into <pre-fix main>` and failed identically). Recovery: fix main, then mint FRESH runs per PR with `gh pr update-branch <n>` (or any branch push), and swallow-check each new head | procedure, not a gate — the reflex lives here; the wrapping session's memory carries the incident | (no script — a rerun-shaped fix is the defect) |
| A PR's push is swallowed and the watcher polls `0/N green` for the full 30-minute timeout without ever saying so — twice in one session, ~10 min of dead polling each (#3219) | After `--zero-check-grace` (default 120s) with ZERO checks attached, `wait_pr_green.sh` classifies the FULL 40-char head sha and names the state. `swallowed` → **exit 5** (distinct from 1 = red/timeout) plus the recovery ladder; path-filter-skip / bot-push / indeterminate are named and polling continues. The classification is NOT reimplemented in bash — it shells out to `classify_zero_run_head` via the adapter below, because a second copy is how #3212 happened. Progress output distinguishes "no checks attached yet" from "N of M green" | `deploy/wait_pr_green.sh`; `scripts/check_main_green.py --classify-sha <FULL-40-CHAR-SHA>` |
| A file that ships in every Lambda bundle changes, but the deploy plan does not notice — the run goes green with `Deploy: skipped` and production keeps the old value (#2920) | Bundled-config deploy triggers **derived** from what `build_bundle.py` stages, not hand-typed. The old `food_vocabulary.json`-only special case is exactly how `config/personas.json` (and 14 `config/coaches/*.json`) went untriggered | `deploy/build_bundle.py --print-bundled-config-paths`; guard `tests/test_bundle_deploy_trigger_registry.py` |
| A PR lands a new API route and the page consuming it together, so the auto-deploying `site/**` ships before site-api's approval-gated deploy (#2831, fired >=5x) | API-before-frontend pre-merge check (advisory) — AST-diffs `site_api_lambda.py`'s route tables; declare in the registry to clear it | `scripts/check_api_before_frontend.py`; registry `deploy/api_deploy_sequencing.json` |
| A PR's `Fixes` set closes an issue whose work is not in the PR — two lanes publishing each other's `pr_body.md` (#3222 via PR #3226), a body carrying `Fixes #N` beside an unchecked acceptance box (#2848 via PR #3253), a negated or past-tense keyword that still closes (#2921, twice) | Closing-set assertion (#3318, ADVISORY except the #3595 `no-live-proof` code, which blocks a closing keyword aimed at a declared-or-labelled INSTRUMENT — those PRs carry `Refs #N` and close by hand on the first live output): body + every commit message + the `issue-N-*` branch's declared target + GitHub's own `closingIssuesReferences`, asserted to agree, with epics and unchecked boxes named; runs on `wait_pr_green.sh`'s merge-eligible verdict (the last read of the body before the merge) and on `assert_pr_green.py`'s green | `scripts/check_pr_closing_set.py`; `deploy/wait_pr_green.sh::_closing_set_check`; §4a2 above |
| An upstream is added to `/api/edition`'s `SOURCES` and the front page's one request gets slower with nobody deciding it should — the route went from 9 upstreams to 18 across two PRs and from well under a second to ~4.8 s uncached, tripping `site-api-p95-latency-high` on every cold load (#4607) | Edition latency budget: every `SOURCES` key carries a reviewed in-Lambda cost in `SOURCE_COST_MS`, and their sum must stay under `SOURCE_COST_CEILING_MS`, which is pinned a second time in the test — so a new upstream is red until its cost is stated and, if it does not fit, the ceiling is changed in both places in the same PR. Mutation-proved 2026-10-04 (an upstream added with no cost; the ceiling raised in the module only). The same file holds the route's execution invariants: the reads overlap (in-flight count, no clock), a raising or hung upstream blanks only its own block, and the narrow record reader returns the two whole routes' record | `tests/test_edition_latency_4607.py`; tables in `lambdas/web/site_api_edition.py` |
| A change to an alarm, or to the monitoring profile switch, alters what the default profile builds, leaves the `audit` profile with a dangling reference, or leaves the consolidated audit evaluating a condition the stack no longer declares (#6747) | Monitoring profile synth contract: the app is synthesized under the default, `shadow`+`full` and `shadow`+`audit`; every existing alarm must be byte-identical under `full`, `audit` must omit exactly the registry's replaced set, and the generated conditions file must equal the templates | `deploy/check_monitoring_profile.py`; `.github/workflows/monitoring-profile.yml` |

**The format gate resolves the pin, and fails closed (#2570).** It reads the version from
`requirements-dev.txt` (the CQ-01 source of truth, the file Dependabot bumps) and probes each
candidate — `.venv-black`/`.venv` in the worktree *and* in the primary clone via
`git rev-parse --git-common-dir` — accepting one **only at the exact pinned version**. It is
version-verified, not location-trusted. No match refuses the commit rather than falling back to
`PATH`; the measured incident was a `PATH` black 25.9.0 against CI's 26.3.1, which disagreed on a
real file in both directions. Two consequences worth knowing: **every clone must re-run
`bash scripts/install_hooks.sh`** (the hook is generated and untracked, so an old one keeps
resolving off `PATH` until it is regenerated — `deploy/session_postflight.py` reports it STALE),
and the pinned venv needs *both* tools installed
(`.venv-black/bin/pip install -q $(grep -E '^(black|ruff)==' requirements-dev.txt)`) or the
resolver falls through to whatever `PATH` happens to carry.

### 9a. A gate that can fail is not yet a gate that guards — the fixture must be the wire (#1221, 2026-08-14)

#2578 set the bar "prove every armed gate can fail." That bar is necessary and **not
sufficient**, and the counter-example is measured, not hypothetical.

`tests/test_client_ip_extraction.py` guards the rate-limit identity for every IP-gated
write on the site API. It is green (10/10). It is **non-vacuous** — its author wrote
`test_non_vacuity_old_leftmost_logic_would_have_failed` specifically to prove the old
leftmost-hop logic fails it. It passes #2578's bar honestly. And it guards nothing: its
fixture hand-builds `X-Forwarded-For: "evil-spoof, 203.0.113.9"`, encoding the assumption
that CloudFront appends a trustworthy last hop. On this distribution `/api/*` carries
`OriginRequestPolicyId: null`, so the last hop is **the client's value**. #1221 was filed,
"fixed" by flipping first-hop→last-hop, closed, and guarded by a test that verifies the
function does what its author intended in a universe the wire does not share. The defect
its own title describes never went away.

**The rule.** For any gate whose subject is a request, a response, an event envelope, or
anything else that crosses a network or service boundary:

- **Mutation-proving is necessary, not sufficient.** Ask the second question: *is the
  fixture the wire?* A synthetic envelope you wrote yourself proves the parser, never the
  contract.
- **Assert against a captured real envelope** (or an integration probe against the live
  edge) wherever the input's shape is decided by infrastructure you do not control in the
  test. Where that is impractical, the fixture carries a comment naming the assumption it
  encodes and what would invalidate it.
- **A closed security issue whose guard is a unit test on a synthetic input is not
  closed** — it is deferred until something exercises the wire.

Related classes already in this file: §4d (a green badge over a run that never deployed),
§6 (checkout freshness vs live-code drift). Same family: the instrument agreed with itself.

**Resolution (2026-08-14).** `tests/test_client_ip_extraction.py` was retired rather than
repaired — 6 of its 10 tests asserted the false contract directly, so there was nothing
to keep. Its replacement, `tests/test_rate_limit_identity_1221.py`, states the contract
the way this section demands: it asserts that `X-Forwarded-For` **cannot move the
answer in any position**, rather than asserting a hop index, and it records the live
measurement that establishes why (three runs against `/api/submit_finding`, in the
file's docstring). An index assertion is a claim about infrastructure; an invariant
over adversarial inputs is a claim about the code, and only the second is a thing a
unit test is entitled to make. The `sourceIp` half of the same lesson is guarded
set-wise by an AST walk, so the next handler that derives its own identity fails on
the day it lands instead of a month later.

**Two recurrences on one day (2026-11-23), both on our OWN wire.** (1) A route reading
DynamoDB was tested with plain numbers; the table returns `Decimal`, and `json.dumps` of
the first live row made `/api/platform_forecasts` answer 500 for ~2.5 h (#6239; the
class's open tracker is #5524, no Decimal-coercion gate). (2) The edition verifier's
rehearsal ran on the exporter's null-tolerant snapshot, not the live response; the first
live run crashed on a week whose served `url` is null (#6236 now runs the rehearsal on
the live response and pins the live shape). So: **a handler that serialises DynamoDB
items is tested with `Decimal` values, and a rehearsal runs the instrument on the same
response the real run will read** — a fixture shaped by the producer's own exporter is
the author's assumption, not the wire.

---

## 10. Filing discipline — file into the class, not the symptom (2026-08-23)

Measured 2026-08-23 (backlog campaign, session 1): **312 issues filed / 311 closed
in 14 days** (~22/day each way) while the open debt corpus held ~50 — the board
churns, it does not grow or drain. Per-symptom filings are the churn engine, and
they can mask a worsening class: #2978 exists because 5 closed per-symptom issues
read as class closure while the deploy-race false-positive rate worsened to 1 per
1.5 days.

The rule, binding on every filer — sessions, review fan-outs, and the
`issue-filer` agent:

- **Before filing, look for the open class owner** — an epic or umbrella whose
  class the finding instantiates (`gh issue list --label type:epic --state open`,
  plus open UMBRELLA-titled stories). An instance of an open class becomes a
  checkbox or comment on the owner, never a standalone issue.
- **A standalone filing requires a novel class** (no open owner) **with verified
  evidence** — or a P1/P2 whose fix genuinely shares no lane with any owner's.
- **A fold must move the work whole**: the surviving issue's acceptance gains the
  instance verbatim. Folded findings are invisible to `#NNNN`-greps (the #2797
  lesson), so the owner's own acceptance list is the only honest closure test —
  a fold that drops detail is a deletion wearing a fold's name.

---

## Facts that drift: run the command, never quote a number

These values change and must **never** be hand-written in docs or memory. Read them:

| Fact | Source of truth (run this) |
|---|---|
| Layer-retirement invariant (#781) | `aws lambda list-functions --region us-west-2 --query "Functions[?Layers[?contains(Arn, 'life-platform-shared-utils')]].FunctionName"` → must be `[]` (the layer is retired; there is no version to quote) |
| Lambda count | `python3 deploy/sync_doc_metadata.py` (AST-discovers; syncs `PLATFORM_STATS` + doc headers) |
| MCP tool count | `deploy/sync_doc_metadata.py::_auto_discover_tool_count` — the top-level keys in `TOOLS` in `mcp/registry.py`. **Do not** `grep -c '"name":'` — it over-counts nested schema fields |
| Test count | `python3 -c "import sys; sys.path.insert(0,'lambdas'); from web.bundle_counts import load_bundle_counts; print(load_bundle_counts())"` (writes nothing). **Not committed anywhere** since #4250: `deploy/build_bundle.py` stamps it into every bundle (`bundle_counts.json`), `lambdas/web/bundle_counts.py` reads it, and it is spliced into `PLATFORM_STATS` after `DISCOVERED_COUNTS`; `PLATFORM_STATS["test_count"]` is the value served at `/api/platform_stats`, as fresh as the last deploy (§4c) |
| Live site build | `curl -s https://averagejoematt.com/version.json` → compare `build` to `git rev-parse --short HEAD`; a mismatch means the viewer's device is stale |
| CodeQL verdict on main | Since #6705 (private repo, 2026-12-18) code scanning is off, so the alerts API answers 403 "Code scanning is not enabled". The verdict is `codeql.yml`'s newest completed run on main: `gh run list --workflow codeql.yml --branch main --status completed -L 1` → `success` within 8 days. A run fails on any SARIF result whose (rule id, path) is not in `.github/codeql/baseline.json`; its log names each new finding — fix it, or review it into the baseline with a reason (a reachable vulnerability is never baselined). `drift_sentinel.check_codeql_alerts` reads the same run (a failure, or no run in 8 days, is drift) |
| `main` classic branch protection | `gh api repos/<owner>/<repo>/branches/main/protection` → must 404 "Branch not protected" (removed 2026-07-13, #1173; a 200 here means protection was re-added out of band — reconcile the doc, don't assume this table is wrong) |
| `main` ruleset posture | `gh api repos/<owner>/<repo>/rulesets` → must show `main-block-force-push-and-deletion` (id `19162901`) with `rules: [deletion, non_fast_forward]` only, `enforcement: active`, no `pull_request`/`required_status_checks` rule (#1325), **and** `main-required-fast-lane` (#1662, ADR-148). Full record: `gh api repos/<owner>/<repo>/rulesets/<id>` |
| `main` required status checks + auto-merge | `python3 scripts/apply_branch_protection.py --check` → exit 0 and "clean" when live matches `deploy/github_posture.json` (ADR-148). It prints the required contexts, the `User` bypass actor (the repo owner, #2198) the reconcile bot depends on, and `allow_auto_merge`. Never hand-edit the ruleset in the GitHub UI — `--apply` is the only sanctioned writer, and the weekly drift sentinel reports any out-of-band edit |

The pre-commit hook (`scripts/install_hooks.sh` — run once after cloning) runs
`deploy/sync_doc_metadata.py --apply` directly and auto-stages every target file it
touches (`docs/`, `CLAUDE.md`, `.claude/README.md`, and — **on `main` only, #3984** —
`lambdas/web/platform_counts.py`; off main the hook restores the counter to HEAD and stages
only the docs). If you run the script by hand outside a commit
(or add a new doc to its `RULES` table that falls outside that stage glob), fold
the changes into the commit yourself (`git add … && LP_AGENT_COMMIT=1 git commit --amend --no-edit` —
hooks intact, the sweep left out so it does not run a second time) or `test_platform_stats_truth.py` reds CI.

**No routine hook bypass (owner ruling 2026-11-14).** Nothing in this repository commits with a hook-skipping flag:
`deploy/agent_commit.sh` commits through the hooks and asks the pre-commit hook, by name (`LP_AGENT_COMMIT=1`), to
leave out only its doc-sync sweep. `scripts/check_no_verify_sites.py` holds the set of execution sites at zero. A
genuine emergency bypass is the owner's call each time: the four hook-bypass affordances stay in the `ask` list, and
the commit message must say why.

**On a branch, none of that applies — the counters are not yours to carry (#3101).**
`deploy/agent_commit.sh` refuses `lambdas/web/platform_counts.py` outright (no
`ALLOW_DOC_LITERALS` escape) and silently restores it if the hook already swept it,
because the file is 100% regenerable and so has no authored content to lose. The
reconcile bot on `main` is its only writer (§4c).

**The restore source is the MERGE-BASE, never `origin/main` and never `HEAD` (#3221).**
`origin/main` MOVES mid-session — on #3202 a sibling merge bumped `test_count`
17436 → 17452 between the branch point and the restore, so restoring from the tip
would have carried another PR's literal onto the branch: silent, plausible-looking,
and wrong in exactly the way this whole guard exists to prevent. `HEAD` is not the
answer either: if an earlier bypass already committed a swept literal onto the
branch, `HEAD` *is* the swept value and restoring from it reports success while
changing nothing. The script computes `git merge-base HEAD origin/main` (override
with `AGENT_COMMIT_BASE_REF`; falls back to `HEAD` and says so when there is no
`origin/main`). Verify a suspect branch with
`git diff $(git merge-base HEAD origin/main) HEAD -- lambdas/web/platform_counts.py`
— it must be empty. The same commit also fixed a latent no-op: the restore used to
diff the INDEX against the worktree, and the hook's sweep ends in `git add`, so on
its one real input it saw nothing to restore.

### 12b. Deletions and renames go through `agent_commit.sh` too (#3221)

`agent_commit.sh` used to `git reset` the index and then refuse any argument absent
from disk, so **a deletion had no way through it** and a rename — deletion plus add
— had none either. The only remaining route was a bare `git rm` + `git commit`
outside the script, and on #3202 that bypass immediately produced the failure the
script exists to prevent: the pre-commit hook ran `sync_doc_metadata.py --apply` and
swept `lambdas/web/platform_counts.py` into the commit. A guard unavailable on the
one operation whose hook behaviour is least predictable has a hole exactly where an
implementer stands.

The reflex now:

- **A deleted or renamed file is named like any other path.** `bash
  deploy/agent_commit.sh "refactor: rename x -> y" path/to/old.py path/to/new.py`
  stages the removal and the addition in one guarded commit; git records the rename.
  Every doc-literal refusal and restore applies identically on that commit.
- **Still never pass a bare directory when you mean specific files.** A directory
  that EXISTS covers its files (that is #2897's own fix — it used to `git checkout
  HEAD` them and exit 0 claiming success, destroying 13 files of authored prose).
  A directory that is **gone from disk** is refused outright and the refusal
  enumerates the tracked files under it: one argument must not stand in for an
  unenumerated set of removals, on the operation where a mistake is least
  recoverable.
- **A path that is neither on disk nor tracked at HEAD is still a refusal** — a typo
  must not be absorbed as "a deletion of something that never existed". Every
  refusal still exits nonzero through the single `refuse()` funnel with the terminal
  `✋ REFUSED` line (#2464).

`tests/test_agent_commit_deletion_3221.py` holds all of it, including a merge-base
test that hands the three candidate refs three different literal values so a pass
can only mean the merge-base.

---

*This page is the canonical home for these reflexes. If you find a rule stated
differently anywhere else, that copy is stale — fix it to a one-line pointer here.
The originating memory files (`reference_*` / `feedback_*`) carry the full incident
narrative; this page carries the rule.*
