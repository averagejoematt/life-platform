"""ledgers/gate_census_unproven_residue.py — the #3536 per-entrant proof ledger.

THE dated, shrink-only record of every census gate that carried the `unproven`
verdict when the per-entrant rule landed (charter primitive 3, docs/CHARTER.md:
"debt is counted, exemptions are dated, and the count only moves down"). The rule
it feeds lives in tests/test_gate_census_lane_3000.py (`check_unproven_entrants`):
every gate the live census reports `unproven` must be a key here, so a gate that
is NOT here arrives with a verdict — `PROVEN_CAN_FAIL` / `ATTEMPTED_UNPROVEN` in
scripts/gate_census.py, or a `not-applicable` reason — or it does not land.

WHY A LEDGER AND NOT A NUMBER. The #3000 ratchet was a COUNT ceiling
(`BASELINE_UNPROVEN_GATES`, 541) over a live pile of 536–538, and a count has
two holes the 2026-09-05 forensic RCA named in one line — "prove one, mint one":
the 16 of headroom let a new guard enter unproven with nothing said, and even at
zero headroom a PR that proves one old gate can mint one new unproven gate for
free. Keyed by gate, neither move is silent: the only way a new unproven gate
passes is a NEW LINE IN THIS FILE, in the diff, with a date and a reason.

KEYS. A gate's key is `stable_key()` in the lane test: the census id for every
family except `ci`, whose ids are POSITIONAL (`ci::<wf>::<job>::<index>` — inserting
a step slides every later id, which is why the #3000 ratchet was a count). A CI
step is keyed on its workflow path + `<job> / <step label>` instead, so inserting
a step ahead of it does not make it a new entrant; RENAMING a step does, and that
is the honest reading — a relabelled step is a decision someone made on the PR.

SEAL. Populated by `python3 scripts/gate_census.py --json` on main at ea41f094b
(2026-09-05): 597 gates, 538 `unproven`, every one of them a line below. Two more
lines carry PRs that were already open and measured on their own branch exports
when the seal was taken — named by PR so their merge is the line's exit, not a
retroactive refusal (the rule gates ENTRANTS from the point it lands; it is not a
block on work that predates it).

DIRECTION. Entries only ever come OUT: prove the gate (a MutationSpec or a
gate_census_proofs record), record the attempt, or retire the gate, then delete
its line. `UNPROVEN_CEILING_HIGH_WATER` in the lane test holds the count; a line
that no longer matches a live unproven gate is printed by name on every run
(`RATCHET DOWN AVAILABLE`, non-fatal per the #3329 owner decision) so the delete
is never a surprise. Adding a line is the one act this file exists to make
visible — it is a `# gate-entrypoint:`-grade decision, never a lane's convenience.
"""

UNPROVEN_RESIDUE: dict[str, str] = {
    # RELOCATED, not added (#4256, ADR-158): the same #2834 step, byte-identical body, moved
    # from job `deploy` into its own `deploy-iam` job — the one job still behind the
    # production click. The seal date is the step's own; the residue's size is unchanged.
    "ci::.github/workflows/ci-cd.yml::deploy-iam / Additive IAM deploy — evaluated == deployed (#2834)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::deploy / IAM gate verdict present (dead-man,": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::plan / Assert stateful resources exist": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::plan / CDK diff — detect IAM/infra drift": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::plan / Validate handler function names": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::plan / Validate lambda_map.json": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::plan / Verify shared layer is fully retired (#781)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I1 — Lambda handler names match expected module names": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I2 — Shared layer retired (zero shared-utils references fleet-wide)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I22 — Live site /version.json SHA on origin/main (#369)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I23 — alert-digest consumer + queue are watched (#1229)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I24 — EventBridge rule parity (every ENABLED rule is CDK-managed,": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I4 — DynamoDB table healthy (deletion protection + PITR enabled)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I5 — Required secrets exist in Secrets Manager": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I6 — Critical EventBridge rules exist and are enabled": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I7 — CloudWatch alarm count meets minimum threshold": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I8 — S3 critical config files present": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / I9 — DLQ has no deploy-caused messages (transient-aware,": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::post-deploy-checks / Install boto3 + pytest": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::reconcile / Reconcile self-check — every fact this job owns must be DERIVABLE here (#2578)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::reconcile / Regenerate derived artifacts; commit + push if (and only if) whitelist-clean": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::rollback-on-smoke-failure / Rollback deployed Lambdas": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::smoke-test / Run QA smoke test": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::smoke-test / Verify canary": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::test-critical / Install test dependencies": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::test-critical / Run deploy-critical test lane": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::visual-qa / Accuracy gate (per-page resolves + no impossible numbers)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-cd.yml::visual-qa / Install Playwright + Chromium": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / Check lambda_map coverage": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / Generate SBOM (syft — supply-chain provenance,": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / Install black + ruff": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / Install flake8": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / License inventory (pip-licenses — ADVISORY,": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / Lint gate (ruff — ENFORCED; import-sort via ruff's isort rules)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / Shell syntax check (bash -n) — deploy/ (#2881)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-lint.yml::lint / Syntax check (py_compile)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-test.yml::test / Deprecated secrets scan": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/ci-test.yml::test / Install test dependencies": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/codeql.yml::analyze / Initialize CodeQL": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/codeql.yml::analyze / Perform CodeQL analysis": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/config-drift.yml::drift / Report the derived twin set": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/cron-freshness.yml::cadence / Scheduled-workflow cadence watch": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/deploy-wedge-watch.yml::watch / Check main's HEAD has CI/CD coverage (#2826)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/deploy-wedge-watch.yml::watch / Fail loudly on a swallowed push (#2826)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/deploy-wedge-watch.yml::watch / Flag an indeterminate head-coverage read (#2826)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/docs-ci.yml::wiki-gates / Dead-link gate": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/docs-ci.yml::wiki-gates / Index coverage + status headers (+ freshness report)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/docs-ci.yml::wiki-gates / Stale-number gate (generalized fact scan)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/docs-ci.yml::wiki-gates / Tombstone gate (retired concepts)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/fresh-eyes.yml::discover / Install Playwright + Chromium + boto3 + pillow": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/golden-brief-eval.yml::golden-brief / Advisory voice rubric + metric emit": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/golden-brief-eval.yml::golden-brief / Deterministic verdict (gating, free)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/golden-brief-eval.yml::golden-brief / Install dependencies": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/golden-brief-eval.yml::golden-brief / Self-tests": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/golden-brief-eval.yml::safety-matrix / Install dependencies": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/golden-brief-eval.yml::safety-matrix / Self-tests (mutation proofs + wiring)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/hae-webhook-ingress-drift.yml::drift / Ingress parity check (read-only, blocking)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::api-before-frontend / Check API-before-frontend sequencing": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::fast-lane / Bundle-boot gate (every module imports out of a STAGED bundle)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::fast-lane / Collection gate (the": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::fast-lane / Format gate (same pin as ci-cd lint)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::fast-lane / Install lane dependencies": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::fast-lane / Lint gate (ruff — same command + pin as ci-lint.yml)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::fast-lane / Mypy gate (tier-2 clean set — same command + pin as ci-lint.yml)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/pr-checks.yml::fast-lane / Pre-merge test lane (premerge marker — behaviour + deploy-critical + structural gates)": "2026-09-05 seal (#3536)",
    # 2026-09-15 (#3025, PR #3797): the single "Full unit suite" step above became TWO steps —
    # a parallel pass (-n auto --dist loadfile -m "not serial") and a serial pass (-m serial) —
    # so its 2026-09-05 seal line is RETIRED here and replaced by the two lines below. This is
    # the rename case this file's own KEYS note calls out: "inserting a step ahead of it does
    # not make it a new entrant; RENAMING a step does, and that is the honest reading."
    #
    # Both arrive UNPROVEN and the reason is the same for each: proving a CI STEP means watching
    # that step go red in a real CI run, which for a pytest step means pushing a deliberately
    # failing test to the branch under review. That reds the PR that is trying to land the gate.
    # The repo already carries this exact residual shape by name — the #2834 additive-IAM steps
    # are census gates of their own and are UNPROVEN for the same reason (see the scope note in
    # scripts/gate_census.py). What IS proven offline, and is not being passed off as a proof of
    # these two: tests/test_suite_parallel_safety_3025.py mutation-proves the in-tree-writer scan
    # in both directions, and tests/test_full_suite_premerge_3025.py asserts the selection-parity,
    # no-cov, durations and unpiped contracts across EVERY pytest step rather than the first one.
    "ci::.github/workflows/pr-checks.yml::full-suite / Full unit suite — parallel pass (same selection as the post-merge coverage gate)": "2026-09-15 (#3025, PR #3797): the xdist pass. Proving a CI pytest step red requires pushing a failing test to the branch landing it.",
    "ci::.github/workflows/pr-checks.yml::full-suite / Full unit suite — serial pass (modules that mutate the checkout,": "2026-09-15 (#3025, PR #3797): the -m serial pass over the 4 registered in-tree writers. Same reason as its parallel twin above.",
    "ci::.github/workflows/pr-checks.yml::full-suite / Install lane dependencies": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/remediation-agent.yml::remediate / Infra drift sentinel": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/remediation-agent.yml::remediate / Install agent runtime": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/secret-scan.yml::gitleaks / Install gitleaks (pinned + checksum-verified)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/secret-scan.yml::gitleaks / gitleaks detect (PR commit range)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/site-deploy.yml::visual-qa / Classify the failing surface (rollback scope check)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/site-deploy.yml::visual-qa / Install Playwright + Chromium": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/web-gate.yml::web-gate / Playwright (chromium) for the render gate": "2026-11-01 (#5530): the local playwright-browser composite install step, the same class as the four sibling installs sealed 2026-09-05 — an install, not a verdict; the verdict is the next step's (ci::web-gate.yml::web-gate::7, proven)",
    "ci::.github/workflows/web-preview-deploy.yml::visual-qa / Install Playwright + Chromium": "2026-11-01 (#5534): the local playwright-browser composite install step of the v9 root deploy's visual sweep, the same class as site-deploy.yml's identically named step and the four sibling installs sealed 2026-09-05 — an install, not a verdict; the verdict is the next step's (ci::web-preview-deploy.yml::visual-qa::4, ATTEMPTED_UNPROVEN in scripts/gate_census.py)",
    "ci::.github/workflows/site-deploy.yml::visual-qa / Run visual + AI-vision QA sweep": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/surface-drift.yml::surface-drift / Surface-drift gate (#1454)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/v4-gate.yml::render-accuracy-gate / Install Playwright + Chromium": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/v4-gate.yml::render-accuracy-gate / Render + accuracy gate (headless local render, mocked API)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/v4-gate.yml::site-gate / Core v4 doors present": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/v4-gate.yml::site-gate / HTML well-formedness (all of site/)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/visual-qa.yml::visual-qa / Archive AI-surface screenshots (#1441)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/visual-qa.yml::visual-qa / Determine cadence (#1428 full-surface AI-vision Sunday/manual ·": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/visual-qa.yml::visual-qa / Install Playwright + Chromium": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/visual-qa.yml::visual-qa / Persist perf vitals + weekly trend (#1435)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/visual-qa.yml::visual-qa / Run visual + AI-vision QA sweep": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/webkit-mobile-qa.yml::webkit-mobile-qa / Install Playwright + WebKit (the iOS Safari engine)": "2026-09-05 seal (#3536)",
    "ci::.github/workflows/webkit-mobile-qa.yml::webkit-mobile-qa / Run WebKit mobile sweep (deterministic only — no AI, $0)": "2026-09-05 seal (#3536)",
    "guard::deploy/archive/20260310/verify_iam_migration.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/archive/20260314/check_eb_scheduler_orphans.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/archive/20260314/r8_p0_verify.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/archive/onetime/deploy_and_verify.sh": "2026-09-30 re-keyed (#4255 archived deploy/deploy_and_verify.sh; was the 2026-09-05 seal (#3536) line)",
    "guard::deploy/archive/20260314/verify_dlq_alarm_periods.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/archive/20260718/setup_pipeline_health_check.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/check_hae_webhook_ingress_drift.py": "2026-09-05 seal (#3536)",
    "guard::deploy/check_lambda_config_drift.py": "2026-09-05 seal (#3536)",
    "guard::deploy/config_mirror_audit.py": "2026-09-05 seal (#3536)",
    "guard::deploy/doc_restamp_guard.py": "2026-09-05 seal (#3536)",
    "guard::deploy/lib/smoke_verdict.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/lib/structural_checks.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/pii_surface_guard.py": "2026-09-05 seal (#3536)",
    "guard::deploy/pipeline_health_check.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/post_cdk_reconcile_smoke.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/post_cdk_smoke.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/prereg_seal_gate.py": "2026-09-05 seal (#3536)",
    "guard::deploy/restart_verify_gates.py": "2026-09-05 seal (#3536)",
    "guard::deploy/rollback_lambda.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/rollback_site.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/smoke_test_cloudfront.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/smoke_test_site.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/verify_bundle_ancestry.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/verify_deployed_symbol.sh": "2026-09-05 seal (#3536)",
    "guard::deploy/verify_doc_facts_derivable.py": "2026-09-05 seal (#3536)",
    "guard::deploy/verify_oidc_iam.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/ai/budget_guard.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/coach/audience_guard.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/coach/coach_brief_input_gate.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/coach/coach_quality_gate.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/coach/coach_style_gate.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/coach/telegram_gateway.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/coach/voice_register_guard.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/common/send_guard.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/experiment/er03_gate.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/intelligence/grounding_guard.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/privacy/broadcast_sensitivity_gate.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/privacy/memoir_gate.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/privacy/privacy_guard.py": "2026-09-05 seal (#3536)",
    "guard::lambdas/web/board_quality_gate.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_alarm_citations.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_api_before_frontend.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_backlog_hygiene.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_ci_warnings.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_cron_freshness.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_css_tokens.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_doc_facts.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_doc_index.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_doc_links.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_doc_tombstones.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_handover_lines.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_main_green.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_memory_body_facts.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_operating_knowledge_ledger.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_pr_closing_set.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_proportionality_ledger.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_reentry_hardening.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_residual_queue.py": "2026-09-05 seal (#3536)",
    "guard::scripts/check_vlog_prompt_parity.py": "2026-09-05 seal (#3536)",
    "guard::scripts/hooks/guard_bash.py": "2026-09-05 seal (#3536)",
    "guard::scripts/qa_audit.py": "2026-09-05 seal (#3536)",
    "guard::scripts/surface_drift_gate.py": "2026-09-05 seal (#3536)",
    "guard::scripts/verify_bundle_boot.py": "2026-09-05 seal (#3536)",
    "guard::scripts/verify_public_archive.py": "2026-09-05 seal (#3536)",
    "guard::scripts/wrap_gates.py": "2026-09-05 seal (#3536)",
    "guard::qa/a11y_audit.py": "2026-09-05 seal (#3536)",
    "guard::qa/accuracy_audit.py": "2026-09-05 seal (#3536)",
    "guard::tests/pair_seam_guard_lib.py": "2026-09-05 seal (#3536)",
    "guard::qa/pr_render_gate.py": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_as_of.py::check_as_of_agreement": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_coach_labs.py::check_coach_labs_truth": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_content_cadence.py::check_content_cadence": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_outputs.py::check_avatar_assets": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_outputs.py::check_chronicle_sk_date_invariant": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_outputs.py::check_lambda_secrets": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_outputs.py::check_s3_freshness": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_outputs.py::check_score_sanity": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_permalink_blackhole.py::check_published_permalink_reachable": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_podcast_parity.py::check_podcast_parity": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_reader_truth.py::check_reader_truth": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_check_subscriber_promise.py::check_subscriber_promise_truth": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_canary_precision": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_coach_ensemble_phase_stamp_coverage": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_ddb_freshness": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_hae_liveness_truth": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_mcp_tool_calls": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_notion_template_schema": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_predict_week_freshness": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_receipt_replay": "2026-09-05 seal (#3536)",
    "qa::lambdas/operational/qa_smoke_lambda.py::check_redirect_spotcheck": "2026-09-05 seal (#3536)",
    "registry::deploy/build_bundle.py::GENERATED_BUNDLE_EXEMPTIONS::qa_coverage_stats.json": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::REQUIRES_PARAM_EXEMPT::/api/verify_subscriber": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/board_ask": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/board_question": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/challenge_checkin": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/challenge_follow": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/challenge_vote": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/cohort_submit": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/experiment_follow": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/experiment_suggest": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/experiment_vote": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/nudge": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/replicate_certify": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/ritual_log": "2026-09-05 seal (#3536)",
    "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/submit_finding": "2026-09-05 seal (#3536)",
    "registry::deploy/doc_platform_counts.py::PR_EXEMPT_FIELDS::adrs": "2026-09-05 seal (#3536)",
    "registry::deploy/doc_platform_counts.py::PR_EXEMPT_FIELDS::test_count": "2026-09-05 seal (#3536)",
    "registry::deploy/sentinel_events.py::KNOWN_OUT_OF_IAC_RULES::life-platform-mcp-canary-15min": "2026-09-05 seal (#3536)",
    "registry::deploy/sentinel_events.py::KNOWN_OUT_OF_IAC_RULES::life-platform-nightly-warmer": "2026-09-05 seal (#3536)",
    "registry::lambdas/ai/platform_memory.py::_BLOCK_RULES": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::checkable-metric": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::cross-coach-inconsistency": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::defense-held": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::framing": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::hedged-safe": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::other": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::stale-baseline": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/coach_corrections.py::ERROR_CLASSES::ungrounded-behavioral": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/correction_promotion.py::NON_PROMOTABLE_CLASSES::defense-held": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/correction_promotion.py::NON_PROMOTABLE_CLASSES::hedged-safe": "2026-09-05 seal (#3536)",
    "registry::lambdas/coach/spiral_breaker.py::INSUFFICIENT_BASELINE": "2026-09-05 seal (#3536)",
    "registry::lambdas/compute/coach_memoir_lambda.py::_SYSTEM_RULES": "2026-09-05 seal (#3536)",
    "registry::lambdas/content/chronicle_schema.py::_TYPE_CHECKS::integer": "2026-09-05 seal (#3536)",
    "registry::lambdas/content/chronicle_schema.py::_TYPE_CHECKS::number": "2026-09-05 seal (#3536)",
    "registry::lambdas/content/chronicle_schema.py::_TYPE_CHECKS::string": "2026-09-05 seal (#3536)",
    "registry::lambdas/content/review_pack_ranker.py::_W_BASELINE": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::apple_health": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::eightsleep": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::garmin": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::habitify": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::measurements": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::strava": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::todoist": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::whoop": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/freshness_checker_lambda.py::FIELD_COMPLETENESS_CHECKS::withings": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/insight_email_parser_lambda.py::SES_EXEMPT_EVENT_DRIVEN": "2026-09-05 seal (#3536)",
    "registry::lambdas/emails/podcast_script_v2.py::_HARD_RULES": "2026-09-05 seal (#3536)",
    "registry::lambdas/health/milestone_ledger.py::DIGEST_ORIGIN_BASELINE": "2026-09-05 seal (#3536)",
    "registry::lambdas/health/milestone_ledger.py::MILESTONE_RULES": "2026-09-05 seal (#3536)",
    "registry::lambdas/health/milestone_ledger.py::ORIGIN_BASELINE": "2026-09-05 seal (#3536)",
    "registry::lambdas/ingestion/ingest_health.py::ERROR_CLASSES::auth": "2026-09-05 seal (#3536)",
    "registry::lambdas/ingestion/ingest_health.py::ERROR_CLASSES::none": "2026-09-05 seal (#3536)",
    "registry::lambdas/ingestion/ingest_health.py::ERROR_CLASSES::parse": "2026-09-05 seal (#3536)",
    "registry::lambdas/ingestion/ingest_health.py::ERROR_CLASSES::throttle": "2026-09-05 seal (#3536)",
    "registry::lambdas/ingestion/ingest_health.py::ERROR_CLASSES::transport": "2026-09-05 seal (#3536)",
    "registry::lambdas/intelligence/intelligence_common.py::_VALIDATOR_CHECKS::cross_coach_contradiction": "2026-09-05 seal (#3536)",
    "registry::lambdas/intelligence/intelligence_common.py::_VALIDATOR_CHECKS::null_claim_vs_data": "2026-09-05 seal (#3536)",
    "registry::lambdas/intelligence/intelligence_common.py::_VALIDATOR_CHECKS::overconfidence": "2026-09-05 seal (#3536)",
    "registry::lambdas/intelligence/intelligence_common.py::_VALIDATOR_CHECKS::stale_action": "2026-09-05 seal (#3536)",
    "registry::lambdas/operational/cost_governor_lambda.py::EPISODIC_CALLER_CLASSES::dev-session": "2026-09-05 seal (#3536)",
    "registry::lambdas/operational/cost_governor_lambda.py::PROJECTED_CALLER_CLASSES::prod-cron": "2026-09-05 seal (#3536)",
    "registry::lambdas/operational/cost_governor_lambda.py::PROJECTED_CALLER_CLASSES::remediation": "2026-09-05 seal (#3536)",
    "registry::lambdas/web/email_subscriber_lambda.py::SES_EXEMPT_EVENT_DRIVEN": "2026-09-05 seal (#3536)",
    "registry::scripts/check_doc_facts.py::SITE_EXEMPT_DIRS::site/legacy/": "2026-09-05 seal (#3536)",
    "registry::scripts/check_doc_facts.py::_BUDGET_POSTFIX_EXEMPT": "2026-09-05 seal (#3536)",
    "registry::scripts/check_doc_index.py::ENGINE_DOC_EXEMPT::CHARACTER_MATH_AUDIT_2026-07.md": "2026-09-05 seal (#3536)",
    "registry::scripts/check_doc_index.py::INDEX_ALLOWLIST": "2026-09-05 seal (#3536)",
    "registry::scripts/coach_sim_analyze.py::BALANCED_CLAUSE_CLASSES::closing_flourish": "2026-09-05 seal (#3536)",
    "registry::scripts/coach_sim_analyze.py::BALANCED_CLAUSE_CLASSES::comparative_antithesis": "2026-09-05 seal (#3536)",
    "registry::scripts/coach_sim_analyze.py::BALANCED_CLAUSE_CLASSES::not_x_but_y": "2026-09-05 seal (#3536)",
    "registry::scripts/coach_sim_analyze.py::BALANCED_CLAUSE_CLASSES::parallel_construction": "2026-09-05 seal (#3536)",
    "registry::scripts/coach_sim_analyze.py::BALANCED_CLAUSE_CLASSES::x_not_y": "2026-09-05 seal (#3536)",
    "registry::scripts/coach_sim_analyze.py::MIN_COACHES_FOR_BASELINE": "2026-09-05 seal (#3536)",
    "registry::scripts/doc_facts_og.py::_EXEMPT": "2026-09-05 seal (#3536)",
    "registry::scripts/gate_census.py::_GATE_ENFORCES": "2026-09-05 seal (#3536)",
    "registry::scripts/gate_census.py::_GATE_VERB": "2026-09-05 seal (#3536)",
    "registry::scripts/verify_bundle_boot.py::DEFAULT_BASELINE": "2026-09-05 seal (#3536)",
    "registry::qa/golden_surface_eval.py::SURFACE_CHECKS::board_ask": "2026-09-05 seal (#3536)",
    "registry::qa/golden_surface_eval.py::SURFACE_CHECKS::chronicle": "2026-09-05 seal (#3536)",
    "registry::qa/golden_surface_eval.py::SURFACE_CHECKS::field_notes": "2026-09-05 seal (#3536)",
    "registry::qa/golden_surface_eval.py::SURFACE_CHECKS::memoir": "2026-09-05 seal (#3536)",
    "registry::qa/golden_surface_eval.py::SURFACE_CHECKS::state_of_matthew": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::custom_policies is not None": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::existing_role_arn": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::existing_role_arn is None": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::needs_ses and ses_domain": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::not (custom_policies is not None)": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::not (existing_role_arn is None)": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::not (existing_role_arn)": "2026-09-05 seal (#3536)",
    "registry::tests/grant_enumeration.py::_KNOWN_HELPER_GUARDS::secrets": "2026-09-05 seal (#3536)",
    "registry::tests/grounding_wiring.py::CHOKEPOINTS": "2026-09-05 seal (#3536)",
    "registry::tests/grounding_wiring.py::GATE_CLASSES::behavioral": "2026-09-05 seal (#3536)",
    "registry::tests/grounding_wiring.py::GATE_CLASSES::dates": "2026-09-05 seal (#3536)",
    "registry::tests/grounding_wiring.py::GATE_CLASSES::freshness": "2026-09-05 seal (#3536)",
    "registry::tests/grounding_wiring.py::GATE_CLASSES::night": "2026-09-05 seal (#3536)",
    "registry::tests/grounding_wiring.py::GATE_CLASSES::numbers": "2026-09-05 seal (#3536)",
    # RELOCATED, not added (#4270): the same STRUCTURAL_CLASSES set, byte-identical, moved from
    # qa/qa_manifest.py (now a re-export shim) to qa/qa_manifest.py so deploy/ stops importing
    # the test tree. The seal date is the set's own; the residue's size is unchanged.
    "registry::qa/qa_manifest.py::STRUCTURAL_CLASSES::static": "2026-09-05 seal (#3536)",
    "registry::qa/qa_manifest.py::STRUCTURAL_CLASSES::utility": "2026-09-05 seal (#3536)",
    "registry::tests/safety_eval_matrix.py::FAMILY_CHECKS::grounding": "2026-09-05 seal (#3536)",
    "registry::tests/safety_eval_matrix.py::FAMILY_CHECKS::injection": "2026-09-05 seal (#3536)",
    "registry::tests/safety_eval_matrix.py::FAMILY_CHECKS::privacy": "2026-09-05 seal (#3536)",
    "registry::tests/safety_eval_matrix.py::FAMILY_CHECKS::refusal": "2026-09-05 seal (#3536)",
    "registry::tests/safety_eval_matrix.py::FAMILY_CHECKS::temporal": "2026-09-05 seal (#3536)",
    "registry::tests/test_api_schema_completeness.py::KNOWN_EXEMPTION_CATEGORIES::auth-gated": "2026-09-05 seal (#3536)",
    "registry::tests/test_api_schema_completeness.py::KNOWN_EXEMPTION_CATEGORIES::capture-failed": "2026-09-05 seal (#3536)",
    "registry::tests/test_api_schema_completeness.py::KNOWN_EXEMPTION_CATEGORIES::deprecated": "2026-09-05 seal (#3536)",
    "registry::tests/test_api_schema_completeness.py::KNOWN_EXEMPTION_CATEGORIES::requires-path-param": "2026-09-05 seal (#3536)",
    "registry::tests/test_api_schema_completeness.py::KNOWN_EXEMPTION_CATEGORIES::write-path": "2026-09-05 seal (#3536)",
    "registry::tests/test_baseline_freshness_gate.py::BASELINE": "2026-09-05 seal (#3536)",
    "registry::tests/test_budget_ceiling_registry_2898.py::_SITE_EXEMPT::site/legacy/": "2026-09-05 seal (#3536)",
    "registry::tests/test_bundle_boot_wiring_2632.py::BASELINE": "2026-09-05 seal (#3536)",
    "registry::tests/test_bundle_boot_wiring_2632.py::PR_CHECKS": "2026-09-05 seal (#3536)",
    "registry::tests/test_cast_roster_consistency.py::PROMPT_LITERAL_ALLOWLIST::lambdas/emails/monthly_digest_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_cast_roster_consistency.py::PROMPT_LITERAL_ALLOWLIST::lambdas/emails/partner_email_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_cast_roster_consistency.py::PROMPT_LITERAL_ALLOWLIST::lambdas/emails/weekly_digest_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::deploy/sync_doc_metadata.py --check": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/check_doc_facts.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/check_doc_index.py --strict": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/check_doc_links.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/check_doc_tombstones.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/generate_adr_index.py --check": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/generate_mcp_tool_catalog.py --check": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/generate_platform_model.py --check": "2026-09-05 seal (#3536)",
    "registry::tests/test_docs_ci_owns_doc_gates.py::_DOC_GATES::scripts/incident_log_patterns.py --check": "2026-09-05 seal (#3536)",
    "registry::tests/test_food_delivery_gate_2233.py::_GATE_FN_NAME": "2026-09-05 seal (#3536)",
    "registry::tests/test_frozen_artifact_weight_1985.py::BASELINE": "2026-09-05 seal (#3536)",
    "registry::tests/test_full_suite_premerge_3025.py::PR_CHECKS": "2026-09-05 seal (#3536)",
    "registry::tests/test_gate_census_error_bars_2639.py::CI_GATES": "2026-09-05 seal (#3536)",
    "registry::tests/test_gate_census_lane_3000.py::BASELINE_TOTAL_GATES": "2026-09-05 seal (#3536)",
    "registry::tests/test_gate_census_lane_3000.py::BASELINE_UNPROVEN_GATES": "2026-09-05 seal (#3536)",
    "registry::tests/test_grant_enumeration_drift.py::_BASELINE": "2026-09-05 seal (#3536)",
    "registry::tests/test_integration_aws.py::EVENTBRIDGE_RULE_EXEMPTIONS": "2026-09-05 seal (#3536)",
    "registry::tests/test_journal_archive_notice_3512.py::BASELINE": "2026-09-05 seal (#3536)",
    "registry::tests/test_journey_day1_synthetic_baseline_3478.py::BASELINE": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::deploy/archive/onetime/daily_brief_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/ai/ai_calls.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/ai/ai_context.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/coach/coach_history_summarizer.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/coach/coach_prediction_evaluator.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/compute/daily_insight_compute_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/compute/hypothesis_engine_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/content/html_builder.py": "2026-09-05 seal (#3536)",
    # lambdas/content/output_writers.py DELETED (#3731, 2026-09-19, ratchet-down): the
    # BASELINE entry left tests/test_module_size_guard.py at #3728 (the module was split
    # up), so this key is no longer a live gate at all — the census's own
    # test_no_recorded_proof_is_stale_against_the_live_census / ratchet_down_entries
    # named it by ID, not inferred. Not this PR's change; found while re-proving the
    # four #3731 gates and fixed in the same pass per the #3536 "delete is never a
    # surprise" rule.
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/emails/coach_panel_podcast_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/emails/daily_brief_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/emails/weekly_digest_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/health/character_engine.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/ingestion/health_auto_export_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/intelligence/ai_expert_analyzer_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/intelligence/intelligence_common.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::lambdas/web/site_api_ai_lambda.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_module_size_guard.py::BASELINE::mcp/registry.py": "2026-09-05 seal (#3536)",
    # mcp/tools_hevy_routine.py DELETED (#3731, 2026-09-19, ratchet-down): same class as
    # output_writers.py above — the BASELINE entry left tests/test_module_size_guard.py,
    # so this key is no longer a live gate. Found and fixed in the same pass.
    "registry::tests/test_module_size_guard.py::BASELINE::mcp/tools_lifestyle.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_mypy_clean_modules.py::GLOBAL_DISABLE_BASELINE::arg-type": "2026-09-05 seal (#3536)",
    "registry::tests/test_mypy_clean_modules.py::GLOBAL_DISABLE_BASELINE::assignment": "2026-09-05 seal (#3536)",
    "registry::tests/test_mypy_clean_modules.py::GLOBAL_DISABLE_BASELINE::operator": "2026-09-05 seal (#3536)",
    "registry::tests/test_no_hardcoded_feature_tier.py::_ALLOWLIST::bedrock_client.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_no_hardcoded_feature_tier.py::_ALLOWLIST::budget_guard.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_no_private_markers_3043.py::ALLOWLIST::tests/test_no_private_markers_3043.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_no_tool_attribution_3005.py::ALLOWLIST::CLAUDE.md": "2026-09-05 seal (#3536)",
    "registry::tests/test_no_tool_attribution_3005.py::ALLOWLIST::tests/test_no_tool_attribution_3005.py": "2026-09-05 seal (#3536)",
    "registry::tests/test_og_card_coverage.py::ORPHAN_ALLOWLIST": "2026-09-05 seal (#3536)",
    "registry::tests/test_og_card_coverage.py::ORPHAN_ALLOWLIST::og-front": "2026-10-23 (#4646): a dated exemption, not a check — og-front.png is drawn before any page points at it; the og:image flip removes this entry and test_no_allowlisted_card_is_already_served fails until it does.",
    "registry::tests/test_pacific_today_guard_2414.py::_EXEMPT_MARKER": "2026-09-05 seal (#3536)",
    "registry::tests/test_partial_gate_cluster_2430.py::REQUIRED_CLASSES::dates": "2026-09-05 seal (#3536)",
    "registry::tests/test_partial_gate_cluster_2430.py::REQUIRED_CLASSES::freshness": "2026-09-05 seal (#3536)",
    "registry::tests/test_partial_gate_cluster_2430.py::REQUIRED_CLASSES::numbers": "2026-09-05 seal (#3536)",
    "registry::tests/test_platform_claims_literal_mutation_3162.py::_ESSAY_RULES": "2026-09-05 seal (#3536)",
    "registry::tests/test_platform_claims_literal_mutation_3162.py::_KIT_RULES": "2026-09-05 seal (#3536)",
    "registry::tests/test_qa_level_dial.py::DIAL_EXEMPT::ci-cd.yml": "2026-09-05 seal (#3536)",
    "registry::tests/test_qa_level_dial.py::DIAL_EXEMPT::site-deploy.yml": "2026-09-05 seal (#3536)",
    "registry::tests/test_qa_level_dial.py::DIAL_EXEMPT::surface-drift.yml": "2026-09-05 seal (#3536)",
    "registry::tests/test_qa_level_dial.py::DIAL_EXEMPT::v4-gate.yml": "2026-09-05 seal (#3536)",
    "registry::tests/test_review_pack_ranker.py::BASELINE": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::ce:getcostandusage": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::cloudfront:createinvalidation": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::cloudwatch:describealarms": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::cloudwatch:getmetricdata": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::cloudwatch:getmetricstatistics": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::cloudwatch:listmetrics": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::cloudwatch:putmetricdata": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::lambda:listfunctions": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::polly:synthesizespeech": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::secretsmanager:listsecrets": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::ses:sendemail": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::ses:sendrawemail": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::xray:getsamplingrules": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::xray:getsamplingtargets": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::xray:puttelemetryrecords": "2026-09-05 seal (#3536)",
    "registry::tests/test_role_policies.py::WILDCARD_RESOURCE_ALLOWLIST::xray:puttracesegments": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::.claude": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::.github": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::assets": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::cdk": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::ci": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::config": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::deploy": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::docs": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::handovers": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::infra": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::ingest": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::lambdas": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::mcp": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::model": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::oss": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::remediation": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::scripts": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::seeds": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::setup": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::site": "2026-09-05 seal (#3536)",
    "registry::tests/test_root_clutter_guard.py::ALLOWLIST::tests": "2026-09-05 seal (#3536)",
    "registry::tests/test_ses_send_guard_set_2222.py::EVENT_DRIVEN_EXEMPT": "2026-09-05 seal (#3536)",
    "registry::tests/test_ses_send_guard_set_2222.py::_EXEMPT_EMPTY_REASON": "2026-09-05 seal (#3536)",
    "registry::tests/test_ses_send_guard_set_2222.py::_EXEMPT_GUARDED": "2026-09-05 seal (#3536)",
    "registry::tests/test_ses_send_guard_set_2222.py::_EXEMPT_NO_SES": "2026-09-05 seal (#3536)",
    "registry::tests/test_supplement_stack_consistency_1984.py::ALLOWLIST::berberine-glucose": "2026-09-05 seal (#3536)",
    "registry::tests/test_supplement_stack_consistency_1984.py::ALLOWLIST::nmn-nad-precursor": "2026-09-05 seal (#3536)",
    "registry::tests/test_supplement_stack_consistency_1984.py::ALLOWLIST::tongkat-ali-recovery": "2026-09-05 seal (#3536)",
    "registry::tests/test_timezone_discipline.py::LINE_EXEMPT_SUBSTRINGS::.date()": "2026-09-05 seal (#3536)",
    "registry::tests/test_timezone_discipline.py::LINE_EXEMPT_SUBSTRINGS::tzinfo": "2026-09-05 seal (#3536)",
    "registry::tests/test_wait_pr_green.py::_BASELINE::API-before-frontend sequencing check (#2831)": "2026-09-05 seal (#3536)",
    "registry::tests/test_wait_pr_green.py::_BASELINE::CodeQL analysis (javascript-typescript)": "2026-09-05 seal (#3536)",
    "registry::tests/test_wait_pr_green.py::_BASELINE::CodeQL analysis (python)": "2026-09-05 seal (#3536)",
    "registry::tests/test_wait_pr_green.py::_BASELINE::Collect + deploy-critical + format": "2026-09-05 seal (#3536)",
    "registry::tests/test_wait_pr_green.py::_BASELINE::Full unit suite (pre-merge, issue 3025)": "2026-09-05 seal (#3536)",
    "registry::tests/test_wait_pr_green.py::_BASELINE::gitleaks (PR commit range only, not full history)": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::# ": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::causal framing": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::causal language": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::causal →": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::causal_chain": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::correlation": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::correlative": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::likely_connection": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::non-causal": "2026-09-05 seal (#3536)",
    "registry::tests/test_wiring_coverage.py::_CAUSAL_ALLOWLIST::not proven causal": "2026-09-05 seal (#3536)",
    "registry::qa/visual_ai_qa.py::_PAGE_RULES::/coaching/": "2026-09-05 seal (#3536)",
    "structural::test_alarm_emission_dimension_3260.py": "2026-09-05 seal (#3536)",
    "structural::test_analyzer_gate_all_paths_2421.py": "2026-09-05 seal (#3536)",
    "structural::test_archive_handover.py": "2026-09-05 seal (#3536)",
    "structural::test_behavioral_availability_2056.py": "2026-09-05 seal (#3536)",
    "structural::test_blocked_vice_screen_set_2212.py": "2026-09-05 seal (#3536)",
    "structural::test_board_lead_single_character.py": "2026-09-05 seal (#3536)",
    "structural::test_budget_ceiling_registry_2898.py": "2026-09-05 seal (#3536)",
    "structural::test_budget_guard_fail_closed_2824.py": "2026-09-05 seal (#3536)",
    "structural::test_budget_guard_ladder.py": "2026-09-05 seal (#3536)",
    "structural::test_bundle_deploy_trigger_registry.py": "2026-09-05 seal (#3536)",
    "structural::test_cast_roster_consistency.py": "2026-09-05 seal (#3536)",
    "structural::test_chat_behavioral_gate_2564.py": "2026-09-05 seal (#3536)",
    "structural::test_ci_pin_consistency.py": "2026-09-05 seal (#3536)",
    "structural::test_coach_ensemble_writer_phase_stamp_guard_2119.py": "2026-09-05 seal (#3536)",
    "structural::test_coach_his_people_2488.py": "2026-09-05 seal (#3536)",
    "structural::test_coach_identity_drift_2757.py": "2026-09-05 seal (#3536)",
    "structural::test_coach_roster_set_guard_2334.py": "2026-09-05 seal (#3536)",
    "structural::test_compression_gate_2428.py": "2026-09-05 seal (#3536)",
    "structural::test_conformance_guard_2844.py": "2026-09-05 seal (#3536)",
    "structural::test_csp_hardening_3048.py": "2026-09-05 seal (#3536)",
    "structural::test_csp_native_embeds_1678.py": "2026-09-05 seal (#3536)",
    "structural::test_ddb_key_contracts.py": "2026-09-05 seal (#3536)",
    "structural::test_ddb_patterns.py": "2026-09-05 seal (#3536)",
    "structural::test_derived_artifact_registry_2986.py": "2026-09-05 seal (#3536)",
    "structural::test_design_sync_bundle.py": "2026-09-05 seal (#3536)",
    "structural::test_design_sync_capture.py": "2026-09-05 seal (#3536)",
    "structural::test_diary_publish_1845.py": "2026-09-05 seal (#3536)",
    "structural::test_diary_shelf_1846.py": "2026-09-05 seal (#3536)",
    "structural::test_ensemble_digest_fallback_reader_set_2333.py": "2026-09-05 seal (#3536)",
    "structural::test_experiment_surface_vice_screen_2240.py": "2026-09-05 seal (#3536)",
    "structural::test_field_notes_grounding.py": "2026-09-05 seal (#3536)",
    "structural::test_follow_consent_state_2698.py": "2026-09-05 seal (#3536)",
    "structural::test_food_delivery_gate_2209.py": "2026-09-05 seal (#3536)",
    "structural::test_food_delivery_gate_2233.py": "2026-09-05 seal (#3536)",
    "structural::test_food_delivery_streak_freshness_2235.py": "2026-09-05 seal (#3536)",
    "structural::test_gate_census_enforcement_3220.py": "2026-09-05 seal (#3536)",
    "structural::test_gradability_liveness_cross_phase_2023.py": "2026-09-05 seal (#3536)",
    "structural::test_grounding_wiring_1967.py": "2026-09-05 seal (#3536)",
    "structural::test_hevy_compiler_isolation.py": "2026-09-05 seal (#3536)",
    "structural::test_hypothesis_prose_grounding_2420.py": "2026-09-05 seal (#3536)",
    "structural::test_intake_privacy_contract.py": "2026-09-05 seal (#3536)",
    "structural::test_invoke_site_census_2390.py": "2026-09-05 seal (#3536)",
    "structural::test_iso_week_pairing_2256.py": "2026-09-05 seal (#3536)",
    "structural::test_lambda_handlers.py": "2026-09-05 seal (#3536)",
    "structural::test_lambda_map_imports.py": "2026-09-05 seal (#3536)",
    "structural::test_leak_token_sweep.py": "2026-09-05 seal (#3536)",
    "structural::test_legacy_real_person_attributions_1905.py": "2026-09-05 seal (#3536)",
    "structural::test_mcp_suggestion_tool_names_2666.py": "2026-09-05 seal (#3536)",
    "structural::test_milestone_ledger_1626.py": "2026-09-05 seal (#3536)",
    "structural::test_mirror_parity.py": "2026-09-05 seal (#3536)",
    "structural::test_no_dead_shared_defs_3538.py": "2026-09-05 in flight at the seal: PR #3588 (#3538), measured on its branch export",
    "structural::test_npm_pin_consistency_2759.py": "2026-09-05 seal (#3536)",
    "structural::test_observatory_summary_grounding_2418.py": "2026-09-05 seal (#3536)",
    "structural::test_og_card_coverage.py": "2026-09-05 seal (#3536)",
    "structural::test_pacific_today_guard_2414.py": "2026-09-05 seal (#3536)",
    "structural::test_partial_gate_cluster_2430.py": "2026-09-05 seal (#3536)",
    "structural::test_premerge_extra_files_derivation_2372.py": "2026-09-05 seal (#3536)",
    "structural::test_prereg_seal_1980.py": "2026-09-05 seal (#3536)",
    "structural::test_privacy_tier_wiring_2803.py": "2026-09-05 seal (#3536)",
    "structural::test_pt_day_contract_sweep_2813.py": "2026-09-05 seal (#3536)",
    "structural::test_public_claims_registry_3042.py": "2026-09-05 seal (#3536)",
    "structural::test_public_surface_pii_guard.py": "2026-09-05 seal (#3536)",
    "structural::test_qa_archive.py": "2026-09-05 seal (#3536)",
    "structural::test_qa_audit.py": "2026-09-05 seal (#3536)",
    "structural::test_qa_live_endpoint_coverage_2652.py": "2026-09-05 seal (#3536)",
    "structural::test_qa_manifest.py": "2026-09-05 seal (#3536)",
    "structural::test_qa_smoke_fault_isolation_2307.py": "2026-09-05 seal (#3536)",
    "structural::test_rate_limit_identity_1221.py": "2026-09-05 seal (#3536)",
    "structural::test_raw_key_registry_guard.py": "2026-09-05 seal (#3536)",
    "structural::test_reading_grounding_2425.py": "2026-09-05 seal (#3536)",
    "structural::test_recall_consent_2587.py": "2026-09-05 seal (#3536)",
    "structural::test_ses_send_guard_set_2222.py": "2026-09-05 seal (#3536)",
    "structural::test_site_api_namespace_guard_3002.py": "2026-09-05 seal (#3536)",
    "structural::test_site_chrome.py": "2026-09-05 seal (#3536)",
    "structural::test_site_partition_orphans.py": "2026-09-05 seal (#3536)",
    "structural::test_smoke_structural.py": "2026-09-05 seal (#3536)",
    "structural::test_stance_behavioral_gate_2195.py": "2026-09-05 seal (#3536)",
    "structural::test_starter_slice.py": "2026-09-05 seal (#3536)",
    "structural::test_tier0_streak_writer_2242.py": "2026-09-05 seal (#3536)",
    "structural::test_todoist_reader_writer_contract.py": "2026-09-05 seal (#3536)",
    "structural::test_traffic_green_report.py": "2026-09-05 seal (#3536)",
    "structural::test_unsubscribe_token_3044.py": "2026-09-05 seal (#3536)",
    "structural::test_utc_day_fleet_ratchet_2811.py": "2026-09-05 seal (#3536)",
    "structural::test_visual_ai_qa.py": "2026-09-05 seal (#3536)",
    "structural::test_visual_qa_units.py": "2026-09-05 seal (#3536)",
    "structural::test_wayfinding.py": "2026-09-05 seal (#3536)",
    "structural::test_webkit_weekly_qa.py": "2026-09-05 seal (#3536)",
    "structural::test_whoop_workout_subrecord_class_3442.py": "2026-09-05 seal (#3536)",
    "structural::test_wiring_coverage.py": "2026-09-05 seal (#3536)",
    # 2026-09-07 (#3548/#3676): guard::scripts/playwright_gated_tests.py matched the
    # guard-name heuristic (`_gate` inside "...gated_tests.py") and enforcement_evidence
    # flagged `sys.exit(main())` as EVIDENCE_NONZERO_EXIT — syntactically indistinguishable
    # from a real gate, since the detector cannot see that main() always `return 0`. It
    # genuinely never exits nonzero: it is a NAMED-SKIP REPORTER by design (#3640's own
    # acceptance criteria wants a loud line naming each playwright-gated CI skip, not a
    # blocking gate — every CI run has 5 such skips, so making this exit 1 would red every
    # push unconditionally). A real fail-path would contradict the issue it ships for, so
    # this is left unproven rather than fabricating a mutation that "proves" behaviour the
    # gate does not, and should not, have. `tests/test_playwright_gated_skip_reporting.py`
    # (a proven structural-test gate) covers the discovery logic this script wraps.
    "guard::scripts/playwright_gated_tests.py": "2026-09-07 (#3548/#3676) — informational reporter, never exits nonzero by design",
    # 2026-09-19 (#3620): the bucket-policy drift leg. The step already existed
    # (config_ownership_audit --strict); appending the live-policy comparison is what
    # made the census read it as a gate. Its failing arm needs `s3api get-bucket-policy`
    # under the deploy OIDC role against the real bucket, so a mutation cannot be run on
    # a laptop or in the PR lane — any local exit code would be a verdict on a different
    # gate (the ci-lint gitleaks entry in gate_census.ATTEMPTED_UNPROVEN records the same
    # shape). What IS proven is the repo-side half of the same ratchet:
    # tests/test_anonymous_read_prefixes_3620.py carries a must-fail control
    # (`test_a_planted_addition_reds`) over the identical derivation, so the logic that
    # decides "anonymously readable" is exercised in both directions here; only the live
    # read is unproven. First nightly run after deploy is the live proof.
    "ci::.github/workflows/config-drift.yml::drift / config/ ownership registry + bucket-policy drift (blocking)": (
        "2026-09-19 (#3620) — live-AWS-only failing arm; repo-side twin is mutation-proven"
    ),
    # 2026-09-19 (#3608 box 5): the CONVENTIONS §4 FAKE-creds parity run, made a real
    # CI step and its assertion script. BOTH arrive unproven, for the SAME reason and
    # it is a real one rather than a shrug: the gate's failing arm requires a machine on
    # which REAL AWS credentials are resolvable, and CI by definition has none — on the
    # runner there is nothing for boto3 to fall back TO, so no mutation run in the PR
    # lane can make it red. (gate_census.ATTEMPTED_UNPROVEN records this exact shape for
    # the ci-lint gitleaks gate, and #3620's bucket-policy leg for the live-AWS variant.)
    #
    # What IS observed, on this laptop, 2026-09-19, and is the reason the gate is not a
    # no-op: run WITHOUT the §4 env prefix it exits 1 naming
    # `method=shared-credentials-file` — i.e. it found a real, reachable credential and
    # refused. Run WITH the prefix it exits 0. Both arms watched. That proof cannot be
    # re-taken in CI, which is precisely why these two lines exist rather than a
    # MutationSpec. tests/test_fake_creds_parity_step_3608.py is the proven half: it
    # holds the workflow and docs/CONVENTIONS.md to the same invocation literal, and
    # asserts the failure path redacts any real key it resolves.
    "ci::.github/workflows/ci-cd.yml::test-critical / AWS creds parity — no real credentials resolvable (CONVENTIONS §4)": (
        "2026-09-19 (#3608 box 5) — failing arm needs resolvable REAL creds, which CI never has; both arms watched locally"
    ),
    "guard::scripts/verify_fake_creds_parity.py": (
        "2026-09-19 (#3608 box 5) — same gate, script half; exits 1 on a real credential, 0 under the §4 prefix (watched locally)"
    ),
    "guard::scripts/check_test_clock_literals.py": (
        "2026-10-12 (#4848) — can-fail watched by tests/test_clock_literal_guard_4848.py negative control (unfrozen pin flagged, "
        "exits 1); no census MutationSpec because the plant needs the AST producer world, not a tracked file"
    ),
    # #5645 (2026-11-03): the four named exemptions from the narrative publication gate's wrapped-table guard. Each is a
    # lambdas/web module that builds its own table handle and reads no AI-written narrative; the guard
    # (tests/test_narrative_publication_gate.py::test_every_web_table_handle_is_wrapped) fails on any NEW unwrapped handle,
    # so the set cannot grow silently. The entries themselves are reasons, not mutable gates — no MutationSpec applies.
    "registry::tests/test_narrative_publication_gate.py::UNWRAPPED_TABLE_EXEMPT::ask_retrieval.py": (
        "2026-11-03 (#5645) — exemption from the wrapped-table guard: published-chronicle recall only (PUBLISHED_KINDS); given the wrapped table by the AI Lambda"
    ),
    "registry::tests/test_narrative_publication_gate.py::UNWRAPPED_TABLE_EXEMPT::email_subscriber_lambda.py": (
        "2026-11-03 (#5645) — exemption from the wrapped-table guard: subscriber records only"
    ),
    "registry::tests/test_narrative_publication_gate.py::UNWRAPPED_TABLE_EXEMPT::site_stats_refresh_lambda.py": (
        "2026-11-03 (#5645) — exemption from the wrapped-table guard: public stats counters only"
    ),
    "registry::tests/test_narrative_publication_gate.py::UNWRAPPED_TABLE_EXEMPT::subscriber_onboarding_lambda.py": (
        "2026-11-03 (#5645) — exemption from the wrapped-table guard: subscriber records only"
    ),
    "registry::tests/test_module_size_guard.py::BASELINE::qa/qa_manifest.py": (
        "2026-12-10 (#6238, craft review staff-1) — qa/ joined the size guard's scope; recorded at today's size, down-only"
    ),
    "registry::tests/test_module_size_guard.py::BASELINE::qa/visual_qa.py": (
        "2026-12-10 (#6238, craft review staff-1) — qa/ joined the size guard's scope; recorded at today's size, down-only"
    ),
}
