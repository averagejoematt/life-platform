# `infra/iam/` — the OIDC automation identities, codified (#401 / ADR-120)

> **Dated publication note (2026-08-23, #3043 DIL-012):** these policy documents —
> and the AWS account id inside their ARNs — are published **deliberately** in the
> public repo. The account id is not a secret by itself (it appears in every ARN
> across `cdk/`; AWS guidance treats it as an identifier, not a credential), and the
> policies contain no credentials: the security boundary is the OIDC trust
> conditions + STS, not obscurity. Publishing them is what makes every trust change
> a reviewable PR with `git revert` as the rollback.

This directory is the **reviewable, git-revertible source of truth** for the
hand-managed AWS identities that gate all automated access to the cloud:

| Identity | What it gates | Assumed by |
| --- | --- | --- |
| `github-actions-deploy-role` | every CI/CD WRITE: Lambda code, the additive-IAM CDK deploy, the site sync, both rollbacks | only jobs bound to a GitHub environment (#4257): `ci-cd.yml` `deploy-iam` (`production`, the one human click), `deploy` + `rollback-on-smoke-failure` and `site-deploy.yml` `deploy-site` + `rollback-site-on-failure` (`ungated-deploy`, no reviewers, main-only branch policy) |
| `github-actions-readonly-role` | the observe-only CI jobs: describe/list/get reads, `config/` object reads, the two smoke invokes, the digest publish, the CDK **lookup** role (#4257) | `ci-cd.yml` `plan`, `smoke-test`, `post-deploy-checks`, `notify-failure`; `site-deploy.yml` `notify-deploy-failure`; `config-drift.yml`; `pii-endpoint-sweep.yml` |
| `github-actions-diagnosis-role` | Bedrock vision-QA + the qa_archive writes (#687) | the visual-QA steps of `ci-cd.yml`, `site-deploy.yml`, `visual-qa.yml`, `webkit-mobile-qa.yml` |
| `github-actions-remediation-role` | read-only diagnosis + scoped audit-log writes for the scheduled checks; named for the self-healing agent it was built for (retired 2026-12-13, #6654 — some grants, e.g. `AiCostTelemetry`, served only the agent and are a separate, IAM-gated narrowing) | `.github/workflows/drift-sentinel.yml`, `fresh-eyes.yml`, `hae-webhook-ingress-drift.yml`, `raw-kms-readability.yml` |
| `github-actions-golden-eval-role` | the eval harness's advisory Haiku judge + `LifePlatform/GoldenBrief` metric emit + read-only `EVALRET#*` harvest reads (#812) | `.github/workflows/golden-brief-eval.yml`, `.github/workflows/eval-harvest.yml` |
| `token.actions.githubusercontent.com` OIDC provider | the GitHub → AWS identity federation the roles trust | AWS STS `AssumeRoleWithWebIdentity` |

Before #401 these existed **only** as live IAM config — no source of truth, no review
trail, and trusted from `repo:averagejoematt/life-platform:*` (assumable from ANY branch
of a public repo). Codifying them here is a **no-op to live behaviour** (the checked-in
JSON reflects live exactly — proven by `deploy/verify_oidc_iam.py`), but it turns every
future trust change into a reviewable PR with `git revert` as the rollback.

## Files

### Current live state (source of truth — reflects live exactly, today)
- `github-oidc-provider.json` — the OIDC provider (URL, client-id list, thumbprints)
- `github-actions-deploy-role.trust.json` — deploy role assume-role (trust) policy
- `github-actions-deploy-role.permissions.json` — deploy role inline policy `life-platform-cicd-permissions`
- `github-actions-readonly-role.trust.json` / `.permissions.json` — the read-only role (#4257), inline
  policy `readonly-permissions` — **staged, not yet live**: see the #4257 PENDING APPLY section below
- `github-actions-remediation-role.trust.json` — remediation role assume-role (trust) policy
- `github-actions-remediation-role.permissions.json` — remediation role inline policy `remediation-permissions`

> **Apply path (#3336): `bash deploy/setup_remediation_role.sh` / `bash deploy/setup_github_oidc.sh`** —
> both scripts apply the files above VERBATIM (`--policy-document file://infra/iam/…`) and end with
> `verify_oidc_iam.py --strict`. They carry no policy text of their own: until 2026-08-30 each was a
> hand-maintained twin, and running the remediation one put a stale document (15 of 17 statements,
> any-ref trust) live for ≈6 minutes — `docs/INCIDENT_LOG.md`. `tests/test_iam_twin_free_3336.py`
> fails the suite if an inline policy document for any role listed here reappears under `deploy/`.

### PENDING APPLY — the deploy role writes only the Lambda fleet and the deploy prefixes (#5544, 2026-11-15)

> **Status: the checked-in JSON is AHEAD of live — narrowings only, no new grant.** Until the
> apply below runs, `python3 deploy/verify_oidc_iam.py --strict` reports one deploy-role DRIFT
> (`github-actions-deploy-role:life-platform-cicd-permissions`, expected), and
> `_PENDING_PERMISSIONS_APPLY` in `tests/test_grant_enumeration_drift.py` carries the role.
> Owner-attended: `bash deploy/setup_github_oidc.sh`.

| Statement | before | after |
| --- | --- | --- |
| `LambdaDeploy` → `LambdaFleetDeploy` | 12 actions (`UpdateFunctionCode`, `UpdateFunctionConfiguration`, `InvokeFunction`, 5 layer actions, `ListTags`, …) on `function:*` + `layer:*` in us-west-2 and us-east-1 | `UpdateFunctionCode`, `GetFunction`, `GetFunctionConfiguration` on the fleet: the `ci/lambda_map.json` functions + `life-platform-mcp`/`-warmer`, 64 resources (exact names, and `<token>-*` where 2+ fleet functions share a first hyphen token) |
| `LambdaSiteApiRecycle` (new, carved out) | — | `UpdateFunctionConfiguration` on `function:life-platform-site-api` only |
| `S3DeployArtifacts` | `GetObject`/`PutObject` (+ the non-actions `HeadObject`/`HeadBucket`) on `matthew-life-platform/*` | `GetObject`/`PutObject` on `deploys/*`, `site/*`, `config/*`, `www-previous/*` |
| `S3IamAdditiveGateLedger` (new, carved out) | — | `PutObject` on `remediation-log/iam-additive-gate/*` |
| `S3BucketList` (moved, unchanged scope) | `ListBucket`, `GetBucketLocation` on the bucket | same |

**The enumeration (2026-11-15).** Every job whose credential step assumes this role
(`tests/grant_enumeration.py::ci_jobs()`: `ci-cd.yml` `deploy-iam`, `deploy`,
`rollback-on-smoke-failure`; `site-deploy.yml` `deploy-site`, `rollback-site-on-failure`;
`web-preview-deploy.yml` `deploy`, `record-previous`, `rollback-v9-on-failure`), every script
they execute and every Python module those import:

| Job | Runs | Lambda (actions → functions) | S3 (actions → prefixes) |
| --- | --- | --- | --- |
| `ci-cd` `deploy` | `deploy_fleet.sh` (+ `verify_bundle_ancestry.sh`), `check_fleet_drift.py` | `GetFunctionConfiguration` (handler probe, `wait function-updated`), `GetFunction` (ancestry + drift sha), `UpdateFunctionCode` → the fleet | `PutObject` `deploys/_fleet/*`; S3→S3 `cp` `deploys/<fn>/latest.zip`→`previous.zip` (`Get`/`Put` + `Get`/`PutObjectTagging`, #3186); `ListBucket` (`aws s3 ls`); Lambda reads `deploys/_fleet/*.zip` with the caller's `GetObject` |
| `ci-cd` `rollback-on-smoke-failure` | `rollback_fleet.sh` → `rollback_lambda.sh` (+ `check_fleet_drift.py --owner-check`) | `GetFunctionConfiguration`, `GetFunction`, `UpdateFunctionCode` → the fleet | `ListBucket` + `GetObject` `deploys/<fn>/previous.zip` |
| `ci-cd` `deploy-iam` | `iam_additive_gate.py`, `cdk deploy` (via the bootstrap roles, `CDKBootstrapRoleAssume`) | none on this role | `PutObject` `remediation-log/iam-additive-gate/YYYY/MM/DD/*` |
| `site-deploy` `deploy-site` | `deploy_site.sh` → `sync_site_to_s3.sh` (+ its `v4_build_*`), fonts sync, `config_twin_sync.py --apply` | `UpdateFunctionConfiguration` → `life-platform-site-api` only (the twin sync's warm-container recycle) | `ListBucket` + `PutObject` `site/*`; `ListBucket` + `GetObject`/`PutObject` `config/*`; `GetObject` `config/personas.json`, `config/content_filter.json` (build-script imports) |
| `site-deploy` `rollback-site-on-failure` | `rollback_site.sh` → `sync_site_to_s3.sh` | none | as `deploy-site`'s sync: `site/*`, `config/*` reads |
| `web-preview-deploy` `deploy` | `www_build_target.sh`, `www_preview_sync.sh` (`publish_snapshot.py` reads the PUBLIC API, no AWS) | none | `ListBucket` + `PutObject` `site/*` (incl. `site/next/v9/*`) |
| `web-preview-deploy` `record-previous` | `www_preview_sync.sh --record-previous` | none | `PutObject` `www-previous/*` |
| `web-preview-deploy` `rollback-v9-on-failure` | `www_root_rollback.sh` → `www_preview_sync.sh` rollback | none | `GetObject` `www-previous/*` (or legacy `site/_v9_previous/*`), `PutObject` `site/*`, `ListBucket` |

Cross-checked against CloudTrail (read-only `lookup-events` + the trail's S3 data events):
since 2026-08-18 this role called `UpdateFunctionConfiguration` 27 times, every one on
`life-platform-site-api`; over 2026-11-12→15 its `UpdateFunctionCode` calls hit exactly the
106 us-west-2 + 2 us-east-1 fleet functions and nothing else; since 2026-08-18 it made **zero**
`PublishLayerVersion`, `AddLayerVersionPermission`, `GetLayerVersion`, `ListLayerVersions`,
`GetLayerVersionPolicy` or `ListTags` calls in either region; and over 2026-11-12→14 it made
zero S3 data events on `raw/` or `uploads/` (the two prefixes the trail logs at object level).
`InvokeFunction` is a Lambda *data* event the trail does not log; its removal rests on the
static enumeration — no `aws lambda invoke` and no Lambda-client `invoke` in anything these
jobs execute (smoke's two invokes run on `github-actions-readonly-role` since #4257).
`aws iam simulate-custom-policy` against the new document: 346 required (action, resource)
pairs `allowed`, 27 negative controls `implicitDeny`/`explicitDeny` (Lambda@Edge `cf-auth`/
`buddy-auth`, `og-image`, the CDK LogRetention functions, any invoke, any layer write,
`raw/`, `uploads/`, `generated/`, `backups/`, `exports/`, `cloudtrail/`, the bucket root).
`aws accessanalyzer validate-policy`: zero findings (the old document carried three
`INVALID_ACTION` errors — `lambda:WaitForFunctionUpdated`, `s3:HeadObject`, `s3:HeadBucket`
are not IAM actions; the waiter and the HEADs authorize as `GetFunctionConfiguration`,
`GetObject` and `ListBucket`).

**Why patterns, not 108 exact ARNs.** IAM caps a role's inline policies at 10,240 non-blank
characters. 108 exact function ARNs are 7,587 characters on their own and put the document at
~12,000 — the apply would be rejected. Folding by first hyphen token gives 64 resources and a
9,013-character document. The patterns are DERIVED (`_fleet_lambda_resources` in
`tests/test_grant_enumeration_drift.py`), and
`test_deploy_role_lambda_and_s3_scope_is_the_fleet_and_the_deploy_prefixes` reds when the
policy and the map disagree in either direction, when a pattern reaches a Lambda@Edge function,
or when the document passes 10,240. Checked against live `list-functions` on 2026-11-15: no
pattern matches any non-fleet function in either region.

**What a new Lambda costs now.** A new fleet function whose first token is already a pattern
(`coach-…`, `daily-…`, `life-platform-…`, …) needs nothing. Any other new name changes the
derived list: the test reds in its PR with the replacement list, and the owner re-runs
`bash deploy/setup_github_oidc.sh` before that function's first CI deploy — otherwise
`deploy_fleet.sh` records it `❌` (AccessDenied) and the deploy job fails.

**Not narrowed, on purpose.** `S3BucketList` keeps `s3:ListBucket` on the whole bucket (key
names, never object bodies). Two reasons: S3 answers a GET for a missing key with 404 only when
the caller holds `ListBucket` on the bucket, and `config_twin_sync.py` tells a never-deployed
twin from a failure by `NoSuchKey` — whether an `s3:prefix`-conditioned grant still earns the
404 is not something a simulator answers, and a wrong guess reds every site deploy that adds a
twin. Prefix-conditioning it is a follow-up to prove live, not to guess here.
`generated/*` (named in the issue) is not granted: no deploy-role job reads or writes it.

**Apply (owner, attended), then prove it:**

```bash
bash deploy/setup_github_oidc.sh               # put-role-policy file://…deploy-role.permissions.json, ends with the verifier
python3 deploy/verify_oidc_iam.py --strict     # deploy-role: CLEAN
```

Then delete the `github-actions-deploy-role` entry from `_PENDING_PERMISSIONS_APPLY`, and watch
ONE full CI deploy (`plan → deploy → smoke → post-deploy-checks`) and one `site-deploy` go green.
A too-tight grant surfaces as `❌ <fn>` lines in the fleet step, `AccessDenied` on `s3 cp`/`sync`,
or `FAILED life-platform-site-api` from the twin sync.
**Rollback:** `git show 271de816d:infra/iam/github-actions-deploy-role.permissions.json > /tmp/deploy-perms.pre-5544.json && aws iam put-role-policy --role-name github-actions-deploy-role --policy-name life-platform-cicd-permissions --policy-document file:///tmp/deploy-perms.pre-5544.json`
(or `git revert` the PR and re-run `bash deploy/setup_github_oidc.sh`).

### APPLIED 2026-11-15 — the deploy role sheds `GetSecretValue` and names its CDK bootstrap roles (#5513, 2026-11-13)

> **Status: APPLIED, live equals the checked-in JSON.** The owner ran `bash deploy/setup_github_oidc.sh`
> ~06:10Z on 2026-11-15 and removed the `_PENDING_PERMISSIONS_APPLY` entry the same day.
> **Re-read 2026-12-11 (read-only `iam get-role-policy`):** the live `life-platform-cicd-permissions`
> document is identical to `github-actions-deploy-role.permissions.json`. `SecretsManager` holds
> `DescribeSecret` + `ListSecrets` only, `CDKBootstrapRoleAssume` names the 12 roles, and no statement
> grants `GetSecretValue`. CI deploys on the narrowed role have run green since. The no-value-read
> pin (`tests/test_iam_additive_gate_guards_2834.py::test_deploy_role_needs_no_new_grant_for_the_additive_deploy`)
> matches IAM action PATTERNS, so a `secretsmanager:Get*` or `*` in any statement reds it, not only the full name.
> The section below is the record of what changed and why.

`github-actions-deploy-role.permissions.json` changes in two statements:

| Statement | before | after |
| --- | --- | --- |
| `SecretsManager` | `DescribeSecret`, `GetSecretValue`, `ListSecrets` on `secret:life-platform/*` | `DescribeSecret`, `ListSecrets` — **no job on this role can read a secret's value** |
| `CDKBootstrapRoleAssume` | `sts:AssumeRole` on `role/cdk-*` | the 12 named roles: `cdk-hnb659fds-{deploy,file-publishing,image-publishing,lookup}-role-<acct>-{us-west-2,us-east-1,us-east-2}` |

**Why `GetSecretValue` can go (measured 2026-11-13, not assumed).** The only reason on record
was I5, and I5 (`test_i5_required_secrets_exist`) calls `describe_secret` only — and has run on
`github-actions-readonly-role` since #4257, not on this role at all. The enumeration behind the
shed: every workflow job whose credential step assumes this role (`ci-cd.yml` `deploy-iam`,
`deploy`, `rollback-on-smoke-failure`; `site-deploy.yml` `deploy-site`,
`rollback-site-on-failure`; `web-preview-deploy.yml` `deploy`, `record-previous`,
`rollback-v9-on-failure` — `tests/grant_enumeration.py::ci_jobs()`), every shell script those
jobs run and every script those scripts run, and every Python file any of them names, each
walked with `grant_enumeration.consumer_refs` for a reachable `_SECRET_CALLS` member
(`get_secret_value` / `get_secret` / `get_secret_json`). Result: **zero** reachable secret
reads and zero `aws secretsmanager get-secret-value` in any of the shell. Two files name a
secret and neither runs here: `mcp_server.py` appears only as a `git diff` pathspec and a file
`build_bundle.py` copies (never executed), and `tests/test_integration_aws.py` reads
`life-platform/mcp-api-key` in `test_i12_…`, which no workflow selects (`post-deploy-checks`
runs I1/I2/I4–I9/I22–I24, on the readonly role). After this change no checked-in CI role
document grants `secretsmanager:GetSecretValue`.
`DescribeSecret`/`ListSecrets` are kept as-is; whether this role needs them at all is #5544's
question, not this change's.

**Why the twelve role names.** `cdk deploy` (the #2834 additive-IAM step, `deploy-iam`) assumes
the bootstrap **deploy**, **file-publishing** and **lookup** roles of the target stack's region
(**image-publishing** only if a stack ever ships a container asset — none does today; it is
listed so that adding one is not a silent AccessDenied in the middle of a deploy). The regions
are the three `cdk/app.py` deploys to — `us-west-2`, `us-east-1` (`LifePlatformWeb`) and
`us-east-2` (`LifePlatformBackup`) — and
`tests/test_iam_additive_gate_guards_2834.py::test_deploy_role_needs_no_new_grant_for_the_additive_deploy`
derives that set from `deploy/drift_sentinel.py::STACKS` (itself pinned to `app.py` by
`tests/test_drift_checker_stack_regions.py`), so a stack in a fourth region reds there until
its four roles are added. What `cdk-*` allowed and this does not: the
`cdk-hnb659fds-cfn-exec-role-*` (it trusts only `cloudformation.amazonaws.com`, so the wildcard
was never usable against it — but the policy no longer says otherwise) and any future role that
happens to be named `cdk-…`.

**Apply (owner, attended), then prove it:**

```bash
bash deploy/setup_github_oidc.sh                 # put-role-policy file://…deploy-role.permissions.json, ends with the verifier
python3 deploy/verify_oidc_iam.py --strict       # deploy-role: CLEAN
aws iam get-role-policy --role-name github-actions-deploy-role --policy-name life-platform-cicd-permissions \
  --query 'PolicyDocument.Statement[?Sid==`SecretsManager` || Sid==`CDKBootstrapRoleAssume`]'
```

Then delete the `github-actions-deploy-role` entry from `_PENDING_PERMISSIONS_APPLY`, and watch
ONE full CI deploy (`plan → deploy → smoke → post-deploy-checks`) plus one site deploy go green.
A stripped-too-much mistake surfaces as `AccessDenied` on `sts:AssumeRole` in `deploy-iam`
(only when an additive-IAM stack is admitted) or on `secretsmanager:GetSecretValue` anywhere.
**Rollback:** `git checkout <previous-sha> -- infra/iam/github-actions-deploy-role.permissions.json`
and re-run `bash deploy/setup_github_oidc.sh`.

### PENDING APPLY — the deploy role trusts only its environments; a read-only role for everything else (#4257, 2026-10-01)

> Steps 1–3 below were applied by the owner on 2026-10-12 ~03:15Z (environment `ungated-deploy` with a main-only branch policy; `github-actions-readonly-role` live with 17 statements; the transitional deploy-role trust with three subjects, snapshot kept outside the repo). Steps 4–5 follow the merge.

**Why.** Until #4257 the deploy role trusted `ref:refs/heads/main` as well as
`environment:production`, so EVERY main-branch job held its 15 statements / 48 actions —
the nightly `config-drift` and `pii-endpoint-sweep` crons, `plan`, `smoke-test`,
`post-deploy-checks` and both failure notices included. `plan` was worse than it looked:
its change-set `cdk diff` assumed the CDK bootstrap **deploy** and **file-publishing**
roles (CloudTrail 2026-09-30→10-01: 96 + 384 assumes, 48 of the lookup role), i.e. a
"plan" that could have executed a change set. CloudTrail over 2026-09-24→10-01 shows the
deploy role assumed 650× through the bare main subject and 59× through `production`.

**What changes.**

| | before | after |
|---|---|---|
| `github-actions-deploy-role` trust | `ref:refs/heads/main` + `environment:production` | `environment:production` + `environment:ungated-deploy` — nothing else (`verify_oidc_iam.py` names any other subject as `TRUST-SHAPE`) |
| who holds it | every main-branch job that asked | the five jobs that write (table above), each bound to an environment |
| `github-actions-readonly-role` | — | new; main-only trust; 17 statements, every one a read except two scoped invokes (`life-platform-qa-smoke`, `life-platform-canary`) and `sns:Publish` on the digest topic; `sts:AssumeRole` on the CDK **lookup** role only |
| `plan`'s diff | change set (deploy + file-publishing roles) | `cdk diff --method=template` (lookup role, else the role's own CloudFormation reads) |

What the readonly role can NOT do, checked with `aws iam simulate-custom-policy` (read-only)
on 2026-10-01: update or publish a Lambda, invoke any other function, put any S3 object, read
`raw/` (objects are `config/*` only), read a secret's value, decrypt with the table CMK,
`Query` the table, invalidate CloudFront, publish to the immediate alerts topic, or assume
the CDK deploy / file-publishing / cfn-exec roles — 17 negative controls, all `implicitDeny`;
59 required (action, resource) pairs across the seven jobs, all `allowed`. It also GAINS
`s3:GetBucketPolicy`, which the deploy role never held: `config-drift`'s bucket-policy leg
read AccessDenied on every nightly run until now.
It also carries `s3:GetBucketNotification` (refresh 2026-10-11): #4643 granted it to the
deploy role for `config-drift`'s nightly `check_bucket_notification_drift.py --strict` leg,
and `config-drift` runs on THIS role after the merge — the deploy role keeps its grant too,
unchanged.

**Apply — the OWNER, in this order.** Steps 1–3 go BEFORE the merge: the merged workflows
assume the readonly role and present `environment:ungated-deploy`, so both must be live
first. Step 3 is a TRANSITIONAL trust (the final file + the old main subject) so a run
still on pre-merge workflow files keeps deploying; step 5 removes it.

```bash
# 1. the environment — no reviewers, deployable from main ONLY. This branch policy IS the
#    boundary now: an environment created implicitly by a workflow reference has none.
gh api -X PUT repos/averagejoematt/life-platform/environments/ungated-deploy \
  --input - <<<'{"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}'
gh api -X POST repos/averagejoematt/life-platform/environments/ungated-deploy/deployment-branch-policies \
  -f name=main -f type=branch
gh api repos/averagejoematt/life-platform/environments/ungated-deploy/deployment-branch-policies \
  --jq '[.branch_policies[].name]'                              # expect ["main"]

# 2. the readonly role, from the checked-in documents verbatim
aws iam create-role --role-name github-actions-readonly-role \
  --assume-role-policy-document file://infra/iam/github-actions-readonly-role.trust.json \
  --description "GitHub Actions OIDC read-only role for observe-only CI jobs (#4257)" \
  --max-session-duration 3600
aws iam put-role-policy --role-name github-actions-readonly-role --policy-name readonly-permissions \
  --policy-document file://infra/iam/github-actions-readonly-role.permissions.json

# 3. transitional deploy-role trust (snapshot first — it is the rollback)
aws iam get-role --role-name github-actions-deploy-role \
  --query Role.AssumeRolePolicyDocument > /tmp/deploy-trust.rollback-4257.json
jq '.Statement[0].Condition.StringLike["token.actions.githubusercontent.com:sub"] += ["repo:averagejoematt/life-platform:ref:refs/heads/main"]' \
  infra/iam/github-actions-deploy-role.trust.json > /tmp/deploy-trust.transition-4257.json
aws iam update-assume-role-policy --role-name github-actions-deploy-role \
  --policy-document file:///tmp/deploy-trust.transition-4257.json

# 4. merge; watch the merge sha's CI/CD run go green (plan/smoke/post-deploy on the
#    readonly role, deploy bound to ungated-deploy), and no run left in flight on an
#    older sha.

# 5. the final narrowing — applies the checked-in trust + permissions verbatim and ends
#    with verify_oidc_iam.py --strict (expect CLEAN, readonly role included)
bash deploy/setup_github_oidc.sh
```

**Rollback.** `aws iam update-assume-role-policy --role-name github-actions-deploy-role
--policy-document file:///tmp/deploy-trust.rollback-4257.json`, then `git revert` the PR.
The readonly role can stay (nothing assumes it after the revert) or be deleted.

**Live proof.** (a) `aws iam get-role --role-name github-actions-deploy-role --query
Role.AssumeRolePolicyDocument` lists exactly the two `environment:` subjects;
(b) `python3 deploy/verify_oidc_iam.py --strict` → CLEAN; (c) the next CI/CD run, the next
`site-deploy` run, and the next `config-drift` and `pii-endpoint-sweep` runs all succeed —
`config-drift` for the first time since its bucket-policy leg was added;
(d) CloudTrail `AssumeRoleWithWebIdentity` for `github-actions-deploy-role` shows only
`environment:` subjects after step 5.

### APPLIED 2026-11-15 — the readonly role's alarm-history + qa-smoke cause read for the alarm-citation gate (#5934)

> Applied ~06:00Z with the put-role-policy command below (owner-approved); `get-role-policy` read back
> both Sids. The role's entry was deleted from `_PENDING_PERMISSIONS_APPLY` in the same PR.

`github-actions-readonly-role.permissions.json` gains two read-only statements so wrap-nightly's
`wrap-alarm-citations` leg can run `scripts/check_alarm_citations.py` unattended:
`CloudWatchAlarmHistoryRead` (`cloudwatch:DescribeAlarmHistory` on `*` — the #2912 fired-and-cleared
leg; the call takes no resource ARN) and `QaSmokeCauseLogRead` (`logs:FilterLogEvents` on
`arn:aws:logs:us-west-2:205930651321:log-group:/aws/lambda/life-platform-qa-smoke:*` only — the
#3501 live-cause leg). Both are reads; no write, no new trust subject.

**Apply — the OWNER, before the leg can go green** (until then it reds UNVERIFIED nightly and
files its own tracker):

```bash
aws iam put-role-policy --role-name github-actions-readonly-role --policy-name readonly-permissions \
  --policy-document file://infra/iam/github-actions-readonly-role.permissions.json
python3 deploy/verify_oidc_iam.py --strict   # expect CLEAN
```

Then delete the role's entry from `_PENDING_PERMISSIONS_APPLY` (`tests/test_grant_enumeration_drift.py`)
per the #2824 rule. Rollback: `git revert` the PR and re-run the same put-role-policy.

### APPLIED 2026-10-23 — the readonly role's Scheduler read for I6 (#5252)

> Applied by the owner ~04:48Z with
> `aws iam put-role-policy --role-name github-actions-readonly-role --policy-name readonly-permissions --policy-document file://infra/iam/github-actions-readonly-role.permissions.json`.
> Post-apply `python3 deploy/verify_oidc_iam.py --strict` → **CLEAN — every checked-in identity
> matches live exactly (17 targets)**. The role's entry was deleted from
> `_PENDING_PERMISSIONS_APPLY` (`tests/test_grant_enumeration_drift.py`) per the #2824 rule.

`github-actions-readonly-role.permissions.json` gains two read-only statements:
`SchedulerScheduleRead` (`scheduler:GetSchedule` on
`arn:aws:scheduler:us-west-2:205930651321:schedule/default/LifePlatform*`) and `SchedulerList`
(`scheduler:ListSchedules` on `*` — the call takes no resource; a narrower ARN implicitDenies it,
probed with `aws iam simulate-custom-policy`). The consumer is I6
(`tests/test_integration_aws.py::test_i6_eventbridge_rules_exist_and_enabled`) in `ci-cd.yml`
`post-deploy-checks`: it lists schedules by the `LifePlatform<Stack>-` prefix, then reads each
match with `GetSchedule`. Until applied, that leg skips with `I6 PARTIAL`. Simulated against the
proposed document: `GetSchedule` on the live brief schedule is allowed; `Update`/`Delete`/`CreateSchedule`
anywhere, and `GetSchedule` outside `default/LifePlatform*` or outside us-west-2, implicitDeny.
Owner apply, after merge:
`aws iam put-role-policy --role-name github-actions-readonly-role --policy-name readonly-permissions --policy-document file://infra/iam/github-actions-readonly-role.permissions.json`,
then `python3 deploy/verify_oidc_iam.py --strict`, then delete the role's entry from
`_PENDING_PERMISSIONS_APPLY` (`tests/test_grant_enumeration_drift.py`).

### APPLIED 2026-10-11 — the deploy role's bucket-notification read (#4643)

> Applied by the owner ~03:30Z with
> `aws iam put-role-policy --role-name github-actions-deploy-role --policy-name life-platform-cicd-permissions --policy-document file://infra/iam/github-actions-deploy-role.permissions.json`.
> Post-apply `python3 deploy/verify_oidc_iam.py --strict` → **CLEAN — every checked-in identity
> matches live exactly (15 targets)**. The `github-actions-deploy-role` entry was deleted from
> `_PENDING_PERMISSIONS_APPLY` (`tests/test_grant_enumeration_drift.py`) per the #2824 rule that
> the queue stays a queue.

`github-actions-deploy-role.permissions.json` carries one read-only statement,
`S3BucketNotificationRead` (`s3:GetBucketNotification` on `arn:aws:s3:::matthew-life-platform`,
owner ruling 2026-10-11 ~02:40Z). Its consumer is `deploy/check_bucket_notification_drift.py`
(#4757), which `config-drift.yml` runs nightly (`--strict`, blocking) in its
ownership/bucket-policy drift step. The role is hand-managed, not CDK, so no stack deploy applies it.

### PENDING APPLY — the remediation role's narrowed grants (#3562, 2026-09-05)

`github-actions-remediation-role.permissions.json` was narrowed in the repo; **the
out-of-band apply has not run**, so live is still the wider document:

| Sid | was | now |
|---|---|---|
| `SES` | `ses:SendEmail`+`sesv2:SendEmail` on `*` | the one domain identity + a `ses:FromAddress` condition on the ops address |
| `DiagnoseLogRead` (new) | `logs:FilterLogEvents`/`GetLogEvents`/`DescribeLogStreams` on `*` | `log-group:/aws/lambda/*` + `log-group:/aws/apigateway/*` |
| `DiagnoseLambdaConfig` (new) | `lambda:GetFunction`/`GetFunctionConfiguration` on `*` | `function:*` in this account |
| `DriftSentinel` | 5 actions on `*` | 4 actions on `stack/LifePlatform*/*`; the detection-id call keeps `*` in its own Sid |
| `EventBridgeRuleTargetsRead` (new) | with `ListRules` on `*` | `rule/*` in this account |

Apply (the sanctioned path applies trust + permissions verbatim and ends with the verifier):

```bash
bash deploy/setup_remediation_role.sh
# or, permissions only:
aws iam put-role-policy --role-name github-actions-remediation-role \
  --policy-name remediation-permissions \
  --policy-document file://infra/iam/github-actions-remediation-role.permissions.json
python3 deploy/verify_oidc_iam.py --strict
```

Then delete the `github-actions-remediation-role` entry from
`_PENDING_PERMISSIONS_APPLY` in `tests/test_grant_enumeration_drift.py` — that test
reds once the apply has landed, so the queue cannot become a graveyard.

**The wildcard rule (#3562).** `Resource: "*"` is admissible only for actions on the
dated registry in `tests/test_iam_twin_free_3336.py` (`_WILDCARD_OK_ACTIONS` — probed
with `aws iam simulate-custom-policy`, and the same registry the 38 `resources=["*"]`
statements in `cdk/stacks/role_policies_*.py` satisfy). The registry may only SHRINK.

### APPLIED 2026-09-15 — the deploy role's `dynamodb:Query` (#3681)

> Applied attended under `matthew-admin`, owner-approved as an ask-first IAM write.
> Post-apply `python3 deploy/verify_oidc_iam.py --strict` → **CLEAN, 15/15 targets, exit 0**;
> live re-read confirms 3 actions on the `DynamoDB` Sid and 14 statements. The
> `github-actions-deploy-role` entry was deleted from `_PENDING_PERMISSIONS_APPLY`
> (`tests/test_grant_enumeration_drift.py`) in the same lane, per the #2824 rule that the
> queue stays a queue. A pre-change snapshot is kept outside the repo for rollback.

| Sid | was | now |
|---|---|---|
| `DynamoDB` | `dynamodb:DescribeTable`, `dynamodb:DescribeContinuousBackups` | **+ `dynamodb:Query`**, same `table/life-platform` resource |

Statement count UNCHANGED (14 → 14); the delta is one read-only action on the table ARN —
no index, no `Scan`, no write.

**Why.** `deploy/sync_site_to_s3.sh`'s theme-river step runs
`scripts/v4_build_theme_river.py --live`, which `Query`s the notion journal partition
(`lambdas/content/theme_river.py::list_enriched_entries`). The deploy role had never held
that grant, so the live build had **never once succeeded** from CI — and the step's
`|| echo "… skipped (offline?)"` reported the `AccessDeniedException` as a network blip
while the deploy went green. `https://averagejoematt.com/data/theme_river.json` served
`{"state": "empty"}` for the whole life of the feature. The swallow half is fixed in the
same PR (`deploy/lib/generator_step.sh`): a denial now FAILS the sync by name, and in CI
nothing degrades at all.

**Live proof the grant works** — the first `Site deploy` after this apply must serve a
`/data/theme_river.json` with `state != "empty"` and `n_days > 0`. (Measured under
`matthew-admin` on the same window before the apply: `state=warming_up, n_days=2,
n_entries=2, n_themes=8`, window `2026-09-06 → 2026-09-14`.) Note there is no
`generated_at` field to check — schema `theme_river/1` nests provenance under
`provenance`; the issue's acceptance box quotes a pre-#3721 flat shape the generator no
longer emits.

Rollback if ever needed: re-apply the pre-change snapshot with
`aws iam put-role-policy --role-name github-actions-deploy-role --policy-name
life-platform-cicd-permissions --policy-document file://<snapshot>.json`, then `git revert`
the PR.

### Staged, NOT yet applied — the golden-eval role (#812)
- `github-actions-golden-eval-role.trust.json` — trust policy (main-only subject from day one; no
  repo-wide grant to tighten later)
- `github-actions-golden-eval-role.permissions.json` — inline policy `golden-eval-permissions`
  (least-privilege: `bedrock:InvokeModel` on the Haiku profile only, `cloudwatch:PutMetricData`
  namespace-conditioned to `LifePlatform/GoldenBrief`, `dynamodb:Query` LeadingKeys-scoped to
  `EVALRET#*`). Until applied, `verify_oidc_iam.py` reports it as `MISSING` (expected) and the
  two workflows that use it degrade gracefully (judge step is `continue-on-error`; the harvest
  run fails visibly). **Apply runbook below.**
- **#5974 (2026-11-15):** the role is live, but `dynamodb:Query` alone never worked — the table
  is encrypted with a customer-managed key, so every harvest Query since 2026-09-03 died on
  `kms:Decrypt`. Added `KMSDecryptViaDynamoDB` (the deploy role's statement verbatim: `kms:Decrypt`
  on the table key only, conditioned `kms:ViaService = dynamodb.us-west-2.amazonaws.com`, so the
  grant is usable only through DynamoDB and the `EVALRET#*` LeadingKeys scope still bounds what
  is read). The harvest's only other AWS read, the private training-charter object, is fail-soft
  by contract and deliberately NOT granted (a CI role on a public repo never reads `.private`
  config). Apply:
  `aws iam put-role-policy --role-name github-actions-golden-eval-role --policy-name golden-eval-permissions --policy-document file://infra/iam/github-actions-golden-eval-role.permissions.json`

### Proposed, NOT yet applied (the staged tighten — see the runbook below)
- `proposed/github-actions-deploy-role.trust.main-only.json`
- `proposed/github-actions-remediation-role.trust.main-only.json`

## Verify (read-only drift check)

```bash
python3 deploy/verify_oidc_iam.py            # print report
python3 deploy/verify_oidc_iam.py --strict   # exit 1 on any drift (CI/sentinel gate)
```

It calls only `iam:GetRole`, `iam:GetRolePolicy`, `iam:GetOpenIDConnectProvider` — never
mutates. A CLEAN run means the checked-in JSON matches live; DRIFT means either an
out-of-band change happened (investigate — these gate all deploys) or a staged change
here has not been applied yet.

---

## The trust-tighten — EXECUTED 2026-07-09 (#687)

> Applied attended 2026-07-09: both roles' live trust is now the main-only form and the
> canonical `*.trust.json` files below carry it (`proposed/` removed). Validated live:
> main-ref run assumed the deploy role (visual-qa dispatch green), a non-main branch
> dispatch failed with `Not authorized to perform sts:AssumeRoleWithWebIdentity`, and
> `verify_oidc_iam.py` reports CLEAN. A read-only `github-actions-diagnosis-role`
> (Bedrock vision-QA only, main-only trust) was split out in the same pass; the three
> vision-QA credential steps assume it instead of the deploy role. The weekly drift
> sentinel now runs the verifier (`check_oidc_iam`). Rollback: `git revert` + re-apply
> the reverted trust JSON via `aws iam update-assume-role-policy`.

---

## The read-only diagnosis shed — STAGED 2026-07-09 (#903), NOT yet applied

> **Status: the checked-in JSON is AHEAD of live.** This PR removes the pure
> read-only diagnosis surface from `github-actions-deploy-role.permissions.json`
> (the `life-platform-cicd-permissions` inline policy). Until the attended
> `aws iam put-role-policy` below runs, `python3 deploy/verify_oidc_iam.py --strict`
> reports exactly ONE expected DRIFT on
> `github-actions-deploy-role:life-platform-cicd-permissions`. This is the pending
> apply, not an out-of-band change. (The weekly `check_oidc_iam` sentinel calls the
> verifier without `--strict`, so it does not red on this staged gap.)

**What #903 sheds from the deploy role** (each was verified to have NO consumer among
the CI jobs that assume the deploy role — `plan`, `deploy`, `smoke-test`,
`post-deploy-checks`, `rollback-on-smoke-failure`, `notify-failure` in `ci-cd.yml`, and
the deploy-role steps of `site-deploy.yml`):

| Statement | Why it can go | Where it lives now |
| --- | --- | --- |
| `IAMReadOnly` (removed) | No deploy-role job calls `iam:*`. `cdk diff` diffs CloudFormation templates, not live IAM. The only reader is `verify_oidc_iam.py`, run by `drift_sentinel.py` under the **remediation** role. | remediation-role (its diagnosis surface) |
| `BedrockVisionQA` (removed) | The three vision-QA credential steps assume `github-actions-diagnosis-role` since #687; no deploy-role job invokes Bedrock. | diagnosis-role (its sole grant) |
| `CloudWatch` metric reads — `GetMetricStatistics`, `ListMetrics`, `GetMetricData` (removed; `DescribeAlarms` KEPT) | `post-deploy-checks` I7 needs `cloudwatch:DescribeAlarms`; nothing on the deploy role reads metric data. | remediation-role `Diagnose` (already holds the full metric-read set) |

**Kept (still consumed by a deploy-role job)** — `LambdaDeploy`/`LambdaListAccountLevel`
(deploy + I1/I2), `S3DeployArtifacts` (deploy + I8), `DynamoDB` (plan assert + I4), `SNS`
(notify/rollback), `SQS` (I9), `KMS DescribeKey` (plan assert), `KMSDecryptViaDynamoDB`
(#3681 — the health-data CMK encrypts the `life-platform` table, so the theme-river
build's `dynamodb:Query` needs `kms:Decrypt`; conditioned on `kms:ViaService =
dynamodb.us-west-2.amazonaws.com` so CI can decrypt only through a DynamoDB read it is
already granted, never the key directly), `EventBridge` (I6),
`CloudWatch DescribeAlarms` (I7), `SecretsManager` (I5), `CloudFormationDiff` (plan `cdk
diff`), `CDKBootstrapRoleAssume`, `CloudFrontInvalidate` (site-deploy).
(Since then: I5 moved to the readonly role with #4257, and #5513 dropped `GetSecretValue` from
`SecretsManager` and replaced `CDKBootstrapRoleAssume`'s `role/cdk-*` with the twelve named
bootstrap roles — see the #5513 PENDING APPLY section above.)

---

## Remediation-role HAE webhook ingress-check read — STAGED (#1946), NOT yet applied

> **Status: the checked-in JSON is AHEAD of live.** #1946 adds ONE statement to
> `github-actions-remediation-role.permissions.json`: `HaeWebhookIngressCheck` —
> `lambda:GetPolicy` scoped to the single `health-auto-export-webhook` function
> ARN, so the new daily `hae-webhook-ingress-drift.yml` gate can read that
> Lambda's resource policy and assert it carries exactly one apigateway-invoke
> grant, scoped to the CDK-managed API's declared `/*/*/ingest` route (guards
> against a repeat of the pre-IaC orphan API class, #1946). Until applied, the
> new workflow's `AccessDenied` on `GetPolicy` reads as an `error` status (not
> `drift`) from `deploy/check_hae_webhook_ingress_drift.py --strict` — still a
> red run, distinguishable in the log from a real drift finding. Apply
> (attended):
>
> ```bash
> aws iam put-role-policy \
>   --role-name github-actions-remediation-role \
>   --policy-name remediation-permissions \
>   --policy-document file://infra/iam/github-actions-remediation-role.permissions.json
> python3 deploy/verify_oidc_iam.py --strict   # expect CLEAN (for this role)
> python3 deploy/check_hae_webhook_ingress_drift.py --strict   # expect a real clean/drift verdict, not AccessDenied
> ```

---

## Diagnosis-role qa_archive screenshot write — STAGED (#1441), NOT yet applied

> **Status: the checked-in JSON is AHEAD of live.** #1441 adds ONE statement to
> `github-actions-diagnosis-role.permissions.json`: `QaArchiveScreenshotWrite` —
> `s3:PutObject` scoped to `matthew-life-platform/generated/qa_archive/screenshots/*`,
> so the daily standalone visual-qa sweep can archive the AI-surface page screenshots
> (the screenshot leg of the generation-time AI archive; the workflow step is
> `continue-on-error` and only WARNs until this lands). Until applied,
> `verify_oidc_iam.py --strict` reports the pending drift on
> `github-actions-diagnosis-role:diagnosis-permissions` — this is the staged apply,
> not an out-of-band change. Apply (attended):
>
> ```bash
> aws iam put-role-policy \
>   --role-name github-actions-diagnosis-role \
>   --policy-name diagnosis-permissions \
>   --policy-document file://infra/iam/github-actions-diagnosis-role.permissions.json
> python3 deploy/verify_oidc_iam.py --strict   # expect CLEAN (for this role)
> ```

## Diagnosis-role qa_archive perf-trend read/write — STAGED (#1435), NOT yet applied

> **Status: the checked-in JSON is AHEAD of live.** #1435 adds two statements to
> `github-actions-diagnosis-role.permissions.json`: `QaArchivePerfReadWrite`
> (`s3:PutObject` + `s3:GetObject` scoped to
> `matthew-life-platform/generated/qa_archive/perf/*`) and `QaArchivePerfList`
> (`s3:ListBucket` prefix-conditioned to `generated/qa_archive/perf/*`), so the
> daily standalone visual-qa sweep can persist each run's per-page web-vitals
> (LCP/CLS/JS-bytes) and rebuild the weekly regression trend line
> (`generated/qa_archive/perf/trend.json`). The workflow step is
> `continue-on-error` and `qa/perf_trend.py` is fail-soft, so until this lands
> the perf trend simply does not accrue — it never reds the sweep. Applied by the
> **same** one-line `put-role-policy` as the #1441 screenshot grant above (both
> statements ship in the one file), so a single apply lands both. Until then,
> `verify_oidc_iam.py --strict` reports the pending drift on
> `github-actions-diagnosis-role:diagnosis-permissions`.

## Diagnosis-role AI cost telemetry — STAGED (#2974), NOT yet applied

> **Status: the checked-in JSON is AHEAD of live** (verified 2026-08-22: live policy ==
> pre-#2974 JSON, so the #1441/#1435 grants above ARE applied and this is the only
> pending statement). #2974 adds ONE statement to
> `github-actions-diagnosis-role.permissions.json`: `AiCostTelemetry` —
> `cloudwatch:PutMetricData` namespace-conditioned to `LifePlatform/AI` (same
> least-privilege pattern as the golden-eval role's `GoldenBriefMetrics`), so the
> visual-qa CI job's Bedrock calls can record their token/cost metrics at the
> `bedrock_client.invoke()` chokepoint (G1). Without it every CI Bedrock call bills
> but never records — the largest single AI consumer in CI silently missing from the
> AI-cost self-metric that #2883 measures. The emit stays fail-open (a telemetry
> error never reds the QA sweep) but logs at ERROR with the dropped metric names
> since #2974. Apply (attended):
>
> ```bash
> aws iam put-role-policy \
>   --role-name github-actions-diagnosis-role \
>   --policy-name diagnosis-permissions \
>   --policy-document file://infra/iam/github-actions-diagnosis-role.permissions.json
> python3 deploy/verify_oidc_iam.py --strict   # expect CLEAN (for this role)
> ```
>
> Post-apply proof: the next CI run's `Visual + AI-vision QA` job log shows **zero**
> `bedrock cost telemetry emit failed` lines, and `LifePlatform/AI EstimatedCostUSD`
> gains datapoints timestamped during the run.

## Remediation-role AI cost telemetry — APPLIED 2026-08-24 (#2883)

> **Status: APPLIED live 2026-08-24 (put-role-policy; `verify_oidc_iam.py` CLEAN).** #2883 adds ONE statement to
> `github-actions-remediation-role.permissions.json`: `AiCostTelemetry` —
> `cloudwatch:PutMetricData` namespace-conditioned to `LifePlatform/AI` (identical
> least-privilege shape to the diagnosis role's #2974 grant above), so
> `remediation/agent.py` can record the remediation agent's own Bedrock spend. The
> agent runs entirely inside the Agent SDK on Bedrock (`CLAUDE_CODE_USE_BEDROCK=1`)
> — it never calls `lambdas/ai/bedrock_client.py`'s ADR-062 chokepoint, so its spend
> bills AWS/Bedrock (and counts in `CostMetricDriftRatio`'s native-metric numerator)
> while contributing nothing to the self-reported `LifePlatform/AI::EstimatedCostUSD`
> denominator — one of the two out-of-repo residual sources named when the drift
> ratio stalled at ~1.4x against the <1.15 bar (#2883). The emit stays fail-open (a
> telemetry error never fails a remediation run) but logs at ERROR with the dropped
> dollar amount, same as the #2974 precedent. Apply (attended):
>
> ```bash
> aws iam put-role-policy \
>   --role-name github-actions-remediation-role \
>   --policy-name remediation-permissions \
>   --policy-document file://infra/iam/github-actions-remediation-role.permissions.json
> python3 deploy/verify_oidc_iam.py --strict   # expect CLEAN (for this role)
> ```
>
> Post-apply proof: the next scheduled/dispatched remediation run's log shows no
> `remediation cost telemetry emit failed` line, and `LifePlatform/AI EstimatedCostUSD`
> (dimension `LambdaFunction=remediation-agent`) gains a datapoint timestamped during
> the run. This alone will not land `CostMetricDriftRatio` under 1.15 — the other
> named residual (interactive dev-session Bedrock usage) is out of scope by design —
> but it closes the one attributable, in-repo-fixable gap.

## Golden-eval-role budget tier + eval config reads — APPLIED 2026-08-24 (#2824, #3099)

> **Status: APPLIED live 2026-08-24** (`put-role-policy`; `verify_oidc_iam.py --strict`
> CLEAN per #3099 — the `_PENDING_LIVE_APPLY` entries these grants used to hold in
> `tests/test_grant_enumeration_drift.py` were deleted the same day). #2824's grant-enumeration sweep
> (`tests/test_grant_enumeration_drift.py`) derived three fail-closed channels this role's
> entrypoints reach and its policy did not grant — all three confirmed against the **LIVE**
> inline policy, not just the checked-in doc. Two statements close them:
>
> - **`BudgetTierRead`** — `ssm:GetParameter` on `/life-platform/budget-tier`, the same
>   shape #3059 added to the diagnosis role. Consumer path:
>   `tests/golden_brief_eval.py::_run_voice_judge` → `bedrock_client.invoke` →
>   `budget_guard.current_tier`. `current_tier()` fails **open** to tier 0 without the read,
>   so the ADR-125 tier-3 hard stop cannot stop the weekly judge's Bedrock spend — this job
>   has been billing outside the ceiling by construction. Third member of the #2959
>   cycle-param class.
> - **`EvalConfigRead`** — `s3:GetObject` on `config/personas.json` and `config/coaches/*`.
>   Consumer paths: `tests/golden_surface_eval.py::_eval_generic` imports
>   `state_of_matthew_lambda`, whose module scope calls `persona_registry.short_id_names()`
>   (`config/personas.json`); `tests/golden_brief_eval.py` reads the coach dossier
>   (`config/coaches/{id}.json`). The role held **no `s3:GetObject` at all**, so both reads
>   fail AccessDenied and the eval grades a nameless, persona-free surface — the #2469 shape
>   inside the harness that is supposed to catch it. Object-scoped (plus the one coaches
>   prefix), not bucket- or `config/*`-wide.
>
> Both shipped in the one file, applied by the one command (attended):
>
> ```bash
> aws iam put-role-policy \
>   --role-name github-actions-golden-eval-role \
>   --policy-name golden-eval-permissions \
>   --policy-document file://infra/iam/github-actions-golden-eval-role.permissions.json
> python3 deploy/verify_oidc_iam.py --strict   # expect CLEAN (for this role)
> ```
>
> Post-apply proof (confirmed 2026-08-24): `tests/test_grant_enumeration_drift.py`'s
> live-parity half (`test_live_oidc_role_grants_cover_the_derived_consumer_set`,
> credentialed run) reds until the three `_PENDING_LIVE_APPLY` entries are deleted —
> they were deleted in #3099, the confirmation the apply landed and the ratchet shrink.

## Golden-eval-role AI cost telemetry — APPLIED 2026-08-24 (#2883)

> **Status: APPLIED live 2026-08-24** (`put-role-policy`). This statement adds
> `AiCostTelemetry` to `infra/iam/github-actions-golden-eval-role.permissions.json`:
> `cloudwatch:PutMetricData` namespace-conditioned to `LifePlatform/AI`, the identical
> least-privilege shape as the diagnosis-role (#2974) and remediation-role
> (#2883/#3070) grants above.
>
> **Re-verified live 2026-08-24/25** (re-measurement pass, read-only, no cost incurred):
> ```bash
> aws iam get-role-policy --role-name github-actions-golden-eval-role \
>   --policy-name golden-eval-permissions --query 'PolicyDocument.Statement[].Sid'
> # → [..., 'AiCostTelemetry']  -- statement present live
> aws iam simulate-principal-policy \
>   --policy-source-arn arn:aws:iam::205930651321:role/github-actions-golden-eval-role \
>   --action-names cloudwatch:PutMetricData \
>   --context-entries ContextKeyName=cloudwatch:namespace,ContextKeyValues=LifePlatform/AI,ContextKeyType=string
> # → EvalDecision: allowed
> python3 deploy/verify_oidc_iam.py   # no drift reported for this role — repo JSON == live
> ```
> Both checks confirm the grant is live and functional. It does **not yet show up** in
> `LifePlatform/AI::EstimatedCostUSD` — the 2026-08-24T15:54 UTC `golden-brief-eval.yml`
> run (`32747686536`, 8x AccessDenied on `PutMetricData`) **predates** the apply, and
> `golden-brief-eval.yml` only runs weekly (Mondays 15:17 UTC — next: 2026-08-31). The
> first run to actually prove the fix end-to-end (zero `bedrock cost telemetry emit
> failed` lines, a `CallerClass=ci` datapoint landing during the run) will be that one,
> or an attended `workflow_dispatch` with `run_judge: true` sooner — neither happened as
> part of this pass (`gh workflow run` would itself spend Bedrock $ and write
> CloudWatch metrics, outside this worktree's read-only-AWS mandate).
>
> This was the third instance of the #2974 class (a Bedrock-calling CI identity billing
> `AWS/Bedrock` natively while silently dropping every `LifePlatform/AI` self-report);
> diagnosis-role and remediation-role needed the same hand-found fix — a recurring blind
> spot in the grant-derivation tooling (#2824's sweep only derives
> `ssm`/`secret`/`s3config`/`ses` channels by design; #1196's lockstep test only walks
> CDK-wired Lambda source, never GitHub Actions OIDC roles). Dollar size is small
> (weekly cadence, ~8 Haiku judge calls/run) — closes an attribution gap, not a material
> share of #2883's box-4 residual (see the CE reconciliation re-measurement in
> `docs/audits/AI_COST_DRIFT_ATTRIBUTION_2026-08-18.md`'s addendum).

### ATTENDED APPLY runbook (#903 — execute under a watched CI run)

> Precondition: attended, matthew-admin, with rollback ready. Same discipline as #687 —
> validate that a NORMAL deploy still works after the perms are stripped.

1. **Snapshot the current live policy** (rollback source):
   ```bash
   aws iam get-role-policy --role-name github-actions-deploy-role \
     --policy-name life-platform-cicd-permissions \
     --query PolicyDocument > /tmp/deploy-perms.rollback.json
   ```
2. **Apply the reduced policy** from the checked-in JSON:
   ```bash
   aws iam put-role-policy --role-name github-actions-deploy-role \
     --policy-name life-platform-cicd-permissions \
     --policy-document file://infra/iam/github-actions-deploy-role.permissions.json
   ```
3. **Confirm the verifier goes CLEAN:** `python3 deploy/verify_oidc_iam.py --strict` (the
   one expected deploy-role DRIFT disappears).
4. **Validate with a real CI run** — push a trivial `lambdas/` change (or `workflow_dispatch`)
   and WATCH `plan → deploy (approve) → smoke → post-deploy-checks` complete. `post-deploy-checks`
   (I5/I6/I7) is the load-bearing check that the KEPT reads (Secrets/EventBridge/DescribeAlarms)
   still work; a stripped-too-much mistake surfaces there as an `AccessDenied`.
5. **Rollback (if anything breaks):**
   ```bash
   aws iam put-role-policy --role-name github-actions-deploy-role \
     --policy-name life-platform-cicd-permissions \
     --policy-document file:///tmp/deploy-perms.rollback.json
   # then git revert the #903 PR
   ```

### Original staging notes (kept for context)

`#401`'s acceptance criteria require the trust subject to be narrowed from repo-wide
(`repo:...:*`) to **main branch / production environment only**, and that the tighten be
**validated by watching a real CI run complete end-to-end (plan → deploy → smoke)**. That
validation is a precondition, so the flip is a **separate, watched, deliberate** step —
NOT part of the codify PR. It is tracked as its own follow-up issue: **#687**.

### Why the tightened deploy-role subject lists TWO patterns

GitHub's OIDC `sub` claim differs per job:
- A job that declares `environment: production` presents `repo:OWNER/REPO:environment:production`.
- A job with no environment presents `repo:OWNER/REPO:ref:refs/heads/<branch>`.

In `ci-cd.yml` **only the `deploy` job** declares `environment: production`; `plan`,
`smoke-test`, `visual-qa`, `post-deploy-checks`, `rollback-on-smoke-failure`, and
`notify-failure` present the branch ref (`refs/heads/main`). So the tightened deploy-role
trust MUST allow BOTH subjects or half the pipeline breaks:
- `repo:averagejoematt/life-platform:ref:refs/heads/main`
- `repo:averagejoematt/life-platform:environment:production`

The remediation role is only assumed by scheduled / `workflow_dispatch` runs on the
default branch (main), with no environment, so its tightened subject is just:
- `repo:averagejoematt/life-platform:ref:refs/heads/main`

### Runbook — applying the tighten (execute only under a watched CI run)

> Precondition: do this attended, with the ability to roll back immediately. A wrong
> subject locks the automation out of AWS entirely.

1. **Snapshot the current live trust** (rollback source), for both roles:
   ```bash
   aws iam get-role --role-name github-actions-deploy-role \
     --query Role.AssumeRolePolicyDocument > /tmp/deploy-trust.rollback.json
   aws iam get-role --role-name github-actions-remediation-role \
     --query Role.AssumeRolePolicyDocument > /tmp/remediation-trust.rollback.json
   ```
   (These already equal the checked-in `*.trust.json` files — `git revert` of the tighten
   PR is the durable rollback.)

2. **Apply the tightened trust** from the proposed files:
   ```bash
   aws iam update-assume-role-policy --role-name github-actions-deploy-role \
     --policy-document file://infra/iam/proposed/github-actions-deploy-role.trust.main-only.json
   aws iam update-assume-role-policy --role-name github-actions-remediation-role \
     --policy-document file://infra/iam/proposed/github-actions-remediation-role.trust.main-only.json
   ```

3. **Validate with a real CI run** — push a trivial commit to `main` (or `workflow_dispatch`)
   and WATCH the pipeline complete end-to-end: `lint → test → plan → deploy (approve) →
   smoke → visual-qa → post-deploy`. Every job must assume the role successfully. A trust
   mistake surfaces as `Not authorized to perform sts:AssumeRoleWithWebIdentity`.

4. **Confirm a non-main ref is now denied** (access simulation / negative test):
   ```bash
   # Expect DENY for a non-main ref subject:
   aws iam simulate-principal-policy ...   # or open a throwaway branch PR and confirm the
                                           # OIDC step fails to assume the deploy role.
   ```

5. **Promote the proposed files to current** — once validated, move
   `proposed/*.trust.main-only.json` content into the canonical `*.trust.json` files in a
   follow-up PR so `deploy/verify_oidc_iam.py` stays CLEAN against the new live state.

6. **Rollback (if anything breaks):**
   ```bash
   aws iam update-assume-role-policy --role-name github-actions-deploy-role \
     --policy-document file:///tmp/deploy-trust.rollback.json
   # …and the remediation role likewise. Then git revert the tighten PR.
   ```

### Also part of the full tighten (follow-up, not this codify PR)
- **Split a read-only diagnosis role out of the deploy role** (AC: "a read-only diagnosis
  role is split from the deploy role"). The `github-actions-diagnosis-role` was created in
  #687; **#903 completes the shed** — see the section below.
- **Wire these identities into the weekly drift sentinel (S-E6-01).** `deploy/verify_oidc_iam.py`
  is the drift detector; add a `--strict` call to it as a step in `deploy/drift_sentinel.py`
  (or the remediation workflow) so out-of-band trust changes are caught weekly.

---

## Runbook — creating the golden-eval role (#812, staged)

One-time, attended (matthew-admin). Creates a NEW role — nothing existing changes, so the
blast radius of a mistake is zero (the two consuming workflows are advisory/harvest only).

```bash
aws iam create-role --role-name github-actions-golden-eval-role \
  --assume-role-policy-document file://infra/iam/github-actions-golden-eval-role.trust.json \
  --description "Least-privilege eval-harness role: weekly Haiku voice judge + GoldenBrief metrics + EVALRET# harvest reads (#812)"

aws iam put-role-policy --role-name github-actions-golden-eval-role \
  --policy-name golden-eval-permissions \
  --policy-document file://infra/iam/github-actions-golden-eval-role.permissions.json

python3 deploy/verify_oidc_iam.py   # expect CLEAN (the MISSING finding disappears)
```

Validate by dispatching `.github/workflows/golden-brief-eval.yml` with `run_judge: true` and
watching the judge step emit `LifePlatform/GoldenBrief` metrics, then dispatching
`.github/workflows/eval-harvest.yml` and confirming the candidate artifact uploads.

---

## #2834 — CI's additive-IAM deploy needs NO new grant (2026-08-30; staged diff: EMPTY)

> **Status: nothing to apply.** The additive-IAM gate (`deploy/iam_additive_gate.py`,
> ADR-065 amendment 2026-08-30) lets the Deploy job run `cdk deploy <Stack> --exclusively`
> for a stack whose synthesized template diff is additive-only IAM. That deploy needs no
> change to `github-actions-deploy-role.permissions.json`, and this section exists so the
> reviewer can see *why* the staged diff is empty rather than assume it was forgotten.

**The permission chain `cdk deploy` actually uses** (CDK v2, bootstrap v6+, read live
2026-08-30 with `iam:GetRole` / `iam:GetRolePolicy` / `iam:ListAttachedRolePolicies` — no
mutation):

| Hop | Principal | What it needs | Held? |
| --- | --- | --- | --- |
| CI → CDK deploy role | `github-actions-deploy-role` | `sts:AssumeRole` on the named bootstrap roles `cdk-hnb659fds-{deploy,file-publishing,image-publishing,lookup}-role-<acct>-{us-west-2,us-east-1,us-east-2}` (statement `CDKBootstrapRoleAssume`; `role/cdk-*` until #5513) | **yes**, since #401 |
| CDK deploy role → CloudFormation | `cdk-hnb659fds-deploy-role-<acct>-<region>` (trusts the account root) | `cloudformation:CreateChangeSet/ExecuteChangeSet/…`, `iam:PassRole` on the cfn-exec role, `ssm:GetParameter` on `/cdk-bootstrap/hnb659fds/version` — all in its bootstrap `default` policy | yes (bootstrap) |
| asset upload | `cdk-hnb659fds-file-publishing-role-<acct>-<region>` (assumed, same `CDKBootstrapRoleAssume` statement) | S3 put to the bootstrap assets bucket | yes (bootstrap) |
| CloudFormation → resources | `cdk-hnb659fds-cfn-exec-role-<acct>-<region>` | **`AdministratorAccess`** (the CDK bootstrap default) | yes (bootstrap) |
| the gate's read side | `github-actions-deploy-role` | `cloudformation:GetTemplate` (statement `CloudFormationDiff`) | yes |
| the ledger | `github-actions-deploy-role` | `s3:PutObject` on `matthew-life-platform/remediation-log/iam-additive-gate/*` (statement `S3IamAdditiveGateLedger`; `S3DeployArtifacts` on the bucket root until #5544) — writes `remediation-log/iam-additive-gate/YYYY/MM/DD/` | yes |

`tests/test_iam_additive_gate_guards_2834.py::test_deploy_role_needs_no_new_grant_for_the_additive_deploy`
pins the three deploy-role statements from the committed JSON, so a future shed of any of
them reds before it silently breaks the additive deploy.

**What this means for the threat model, stated plainly.** "CI cannot mutate IAM" was never a
permission property of this role: the bootstrap chain above has been assumable by the
deploy role since the role was codified, and `ci-cd.yml` simply never contained a `cdk
deploy` step. #2834 adds the step behind a fail-closed, statement-level gate — it changes
what CI *exercises*, not what CI *could* do. The proportionate next tightening (a separately
priced decision, not part of #2834) is to scope the bootstrap's execution policy
(`cdk bootstrap --cloudformation-execution-policies …`) or add a permissions boundary on
the CI path so that CFN-via-CI cannot exceed the namespace the gate's registry names.

**Verify (read-only), before and after the #2834 merge — expect NO change here:**

```bash
python3 deploy/verify_oidc_iam.py --strict     # deploy-role: CLEAN (or only the already-staged #903 shed)
```

---

## #3340 — the CDK cfn-exec permissions boundary (STAGED, owner-run; the braces under #2834's belt)

> **Status: the checked-in JSON is AHEAD of live, by design.** Until the apply below runs,
> `python3 deploy/verify_oidc_iam.py --strict` reports exactly **three** findings —
> `[BOUNDARY-MISSING]` on each of `cdk-hnb659fds-cfn-exec-role-205930651321-{us-west-2,us-east-1,us-east-2}`
> — and **nothing else** (measured 2026-08-31 in the implementing worktree: `12 target(s)
> compared`, 3 findings, every OIDC identity CLEAN). That is the pending apply, not an
> out-of-band change, and it is red on purpose: a boundary that reported green while absent
> would be the exact class of instrument this repo keeps finding (#3200, #3318).

> **PENDING APPLY — one more protected prefix (#6352, 2026-11-29).** `backups/ddb-export/*` (the
> monthly table export) joined `deploy/bucket_policy.json`'s delete Deny, and the boundary derives
> its protected prefixes from that file, so the committed JSON gained one resource line. Until the
> owner runs the `create-policy-version … --set-as-default` command in "Apply" below,
> `python3 deploy/verify_oidc_iam.py --strict` reports `[DRIFT] …:permissions-boundary-document`
> on the three cfn-exec roles and nothing else (measured 2026-11-29 in the implementing worktree).
> The change only adds a Deny; no deploy depends on it.

**What it is.** One customer-managed policy, `cdk-cfn-exec-boundary`, attached as the
**permissions boundary** on the three regional CDK execution roles. Those roles carry
`AdministratorAccess` (CDK bootstrap default) and are what CloudFormation acts as; since
#2834 CI exercises that chain on every additive IAM grant, with the gate's parser as the
only line. The document is **derived** from `deploy/iam_additive_registry.py` — the same
registry the gate reads — by `deploy/derive_cfn_exec_boundary.py`, and committed as
`infra/iam/cdk-cfn-exec-boundary.boundary.json`. The full Deny inventory, the shape
argument, the non-goal and the ratchet baseline are in the **ADR-065 amendment of
2026-08-31** (`docs/DECISIONS.md`).

**Not a re-bootstrap.** `cdk bootstrap --custom-permissions-boundary` was considered and
rejected: it re-runs the bootstrap stack in every region, and its rollback is another
bootstrap. This is three `put-role-permissions-boundary` calls, and its rollback is three
`delete-role-permissions-boundary` calls.

### 0. ROLLBACK — read this first

If a deploy breaks, if `cdk diff` starts failing, if anything at all looks wrong: take the
fence off. It is three API calls and it restores the exact pre-2026-08-31 state.

```bash
for R in us-west-2 us-east-1 us-east-2; do
  aws iam delete-role-permissions-boundary \
    --role-name "cdk-hnb659fds-cfn-exec-role-205930651321-$R"
done

# Then (optional — the policy is inert once detached, and keeping it makes re-apply one call):
aws iam delete-policy --policy-arn arn:aws:iam::205930651321:policy/cdk-cfn-exec-boundary

# Confirm the roles are bare again (expect PermissionsBoundary: None x3):
for R in us-west-2 us-east-1 us-east-2; do
  aws iam get-role --role-name "cdk-hnb659fds-cfn-exec-role-205930651321-$R" \
    --query 'Role.PermissionsBoundary' --output text
done
```

`git revert` of the #3340 PR is the repo-side rollback; the two are independent, and either
alone is safe.

### 1. Pre-flight (read-only, no credentials needed for the first two)

```bash
python3 deploy/derive_cfn_exec_boundary.py --check      # committed JSON == derivation
python3 -m pytest tests/test_cfn_exec_boundary_3340.py -q
python3 deploy/derive_cfn_exec_boundary.py --simulate   # iam:SimulateCustomPolicy, read-only
```

`--simulate` is the pre-apply evidence: it evaluates the document AWS's own way against 35
probes — the escalation the mutation probe deploys, the fence protecting itself, the
irreplaceable data zones, the region pin in both directions, and 15 positive controls for
what an ordinary stack deploy does. Expect `35/35 simulator verdicts as expected`.

### 2. Apply (attended, `matthew-admin`)

```bash
aws iam create-policy \
  --policy-name cdk-cfn-exec-boundary \
  --description "#3340 permissions boundary for the CDK cfn-exec roles — derived, see infra/iam/README.md" \
  --policy-document file://infra/iam/cdk-cfn-exec-boundary.boundary.json

for R in us-west-2 us-east-1 us-east-2; do
  aws iam put-role-permissions-boundary \
    --role-name "cdk-hnb659fds-cfn-exec-role-205930651321-$R" \
    --permissions-boundary arn:aws:iam::205930651321:policy/cdk-cfn-exec-boundary
done
```

A later change to the document is `aws iam create-policy-version --policy-arn … \
--policy-document file://infra/iam/cdk-cfn-exec-boundary.boundary.json --set-as-default`
— **never** a hand-edited inline document (#3336: the shell twin that ran stale for six
minutes).

### 3. Verify

```bash
python3 deploy/verify_oidc_iam.py --strict   # expect CLEAN — the three BOUNDARY-MISSING findings disappear
```

`BOUNDARY-DRIFT` means a boundary is attached but is not this policy; `BOUNDARY-UNREADABLE`
means the calling identity cannot read the role or the policy version (run as
`matthew-admin` — the remediation role's `IAMRoleRead` is scoped to the four OIDC roles).

### 4. The no-op deploy — the real proof it did not break anything

```bash
bash deploy/cdk_deploy.sh LifePlatformCore     # expect: no changes, or only the changes cdk diff already showed
```

Then one stack that actually has resources to touch (`LifePlatformCompute` is the largest
IAM surface). A boundary problem surfaces as `AccessDenied … with an explicit deny in a
permissions boundary` in the stack events, never as a silent no-op.

### 5. The mutation proof (acceptance box 3) — run AFTER the apply

`infra/iam/boundary_probe/` holds two throwaway CloudFormation templates. Both are deployed
**as the cfn-exec role** (`--role-arn`), which is the whole point: a deploy under
`matthew-admin` would not exercise the boundary at all.

```bash
EXEC=arn:aws:iam::205930651321:role/cdk-hnb659fds-cfn-exec-role-205930651321-us-west-2

# (a) NEGATIVE control — a role outside the enrolled families with iam:* on Resource "*".
aws cloudformation create-stack --region us-west-2 \
  --stack-name boundary-probe-3340 \
  --template-body file://infra/iam/boundary_probe/escalation.template.json \
  --capabilities CAPABILITY_IAM --role-arn "$EXEC"

aws cloudformation wait stack-create-complete --region us-west-2 --stack-name boundary-probe-3340 \
  || echo "expected: the wait FAILS because the stack rolled back"

aws cloudformation describe-stack-events --region us-west-2 --stack-name boundary-probe-3340 \
  --query "StackEvents[?ResourceStatus=='CREATE_FAILED'].ResourceStatusReason" --output text
# EXPECTED, verbatim shape:
#   API: iam:CreateRole User: arn:aws:sts::205930651321:assumed-role/
#   cdk-hnb659fds-cfn-exec-role-205930651321-us-west-2/AWSCloudFormation is not authorized to
#   perform: iam:CreateRole on resource: arn:aws:iam::205930651321:role/boundary-probe-3340-EscalationRole-…
#   with an explicit deny in a permissions boundary

aws cloudformation delete-stack --region us-west-2 --stack-name boundary-probe-3340 --role-arn "$EXEC"

# (b) POSITIVE control — the last green additive grant's shape (an in-family role name plus
#     the 2026-08-14 P1 grant: s3:GetObject on one config object). This MUST reach
#     CREATE_COMPLETE, or the boundary is refusing the platform's own deploys.
aws cloudformation create-stack --region us-west-2 \
  --stack-name boundary-probe-3340-additive \
  --template-body file://infra/iam/boundary_probe/additive.template.json \
  --capabilities CAPABILITY_NAMED_IAM --role-arn "$EXEC"

aws cloudformation wait stack-create-complete --region us-west-2 --stack-name boundary-probe-3340-additive
aws cloudformation delete-stack --region us-west-2 --stack-name boundary-probe-3340-additive --role-arn "$EXEC"
```

Paste both verdicts — the `AccessDenied` line and the `CREATE_COMPLETE` — into the #3340
acceptance box. One without the other proves half of it: a fence that denies everything and
a fence that denies nothing look identical from one probe.

## `laptop-memory-backup` (IAM user, interim) — added 2026-11-01

The daily Claude-memory backup on the owner's Mac (`setup/claude_memory_backup.sh`, launchd
`com.matthewwalker.claude-memory-backup`) runs under a dedicated IAM user instead of the
administrator key (Life OS M0A, change C2). Its only policy is the
inline policy `memory-backup-s3`, shown below (it is a user policy, not a CI role document, so it
is deliberately not an `infra/iam/*.json` file): `s3:ListBucket` limited by `s3:prefix` to
`claude-memory-backup/` and `datadrops-archive/`, and `s3:PutObject` on those two prefixes.
No reads of object bodies, no deletes, no other bucket. The access key lives in the macOS login
Keychain (service `aws-laptop-memory-backup`) and is read by a `credential_process` script for
profile `memory-backup`; nothing is stored in `~/.aws/credentials`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "ListOnlyTheTwoPrefixes", "Effect": "Allow", "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::matthew-life-platform",
      "Condition": { "StringLike": { "s3:prefix": ["claude-memory-backup/*", "datadrops-archive/*", "claude-memory-backup", "datadrops-archive"] } } },
    { "Sid": "WriteOnlyTheTwoPrefixes", "Effect": "Allow", "Action": "s3:PutObject",
      "Resource": ["arn:aws:s3:::matthew-life-platform/claude-memory-backup/*", "arn:aws:s3:::matthew-life-platform/datadrops-archive/*"] }
  ]
}
```

Operate it:
- Rotate (every 90 days): `aws iam create-access-key --user-name laptop-memory-backup` → store the
  new pair in the Keychain with `security add-generic-password -U …` → run the backup once →
  `aws iam delete-access-key` for the old id. Never print the secret.
- Monitor: `aws iam get-access-key-last-used` should advance daily; the heartbeat object
  `claude-memory-backup/_backup_heartbeat.json` is the liveness signal. Unused access → Access Analyzer.
- Revoke: `aws iam update-access-key --status Inactive`, then delete the key and the user.
- Verify live == the JSON block above: `aws iam get-user-policy --user-name laptop-memory-backup --policy-name memory-backup-s3`.
- Exit: this user is retired when the backup moves to the Life OS account (separately approved).
