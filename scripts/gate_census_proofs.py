"""scripts/gate_census_proofs.py — recorded can-it-fail verdicts that do not fit in
`scripts/gate_census.py`: census family 6, the drift-sentinel per-check gates
(#3129/#3160, epic #2578 slice 2), and `GUARD_PROOFS` at the foot of this file — family
2 (guard-script) records, added for the same size reason (#2834, 2026-08-30).

# module-size-exception: a PROOF REGISTRY — one data record per gate whose can-fail
# verdict was watched (command, mutation, observed, scope, proved_on). It grows by
# exactly one entry each time a gate EARNS a verdict, which is the ratchet working
# rather than drift; there is no logic here to factor smaller. Splitting it again would
# put proofs for one census in two files and hand the next author a choice about where a
# record goes, which is how a registry stops being one. Note this file already IS the
# extraction (below).

WHY ITS OWN MODULE
──────────────────
`scripts/gate_census.py` sits at 1,183 lines against the 1,200-line hard ceiling
(`tests/test_module_size_guard.py`, #1665) and was never baselined — #2610's policy is
extraction, never a new BASELINE entry. Fifteen `Proof` records do not fit. Same
one-way split shape as `gate_census_structural.py` / `gate_census_sentinel.py`: this
module has ZERO dependency on `gate_census`, so there is no import cycle even when
`gate_census.py` is executed directly as `__main__`. It exports plain dicts and
`gate_census` constructs its own `Proof` from them.

WHAT A RECORD HERE MEANS, AND WHAT IT DOES NOT
──────────────────────────────────────────────
The bar is `gate_census.PROVEN_CAN_FAIL`'s bar, unchanged: the defect the check exists
to detect was introduced on purpose and the check was WATCHED reporting it. For this
family the mutation lives in a test — the transports are monkeypatched, the condition
is planted on the real call shapes, and `observed` records the pytest outcome. That is
weaker than a live CI observation and stronger than reasoning; each record says which
it is.

Family 6 is held to a TWO-HALF bar that the other five families are not, because the
#3112 autopsy is what created it. `check_codeql_alerts` had a detect path that was
perfectly correct and had never once run — the API was unreadable on 3/3 recorded
sweeps, and `error` was not `drift`, so the finding reached nobody. So every record
below cites BOTH:

  (a) the planted condition the check exists to detect → reports `drift`;
  (b) the planted CANNOT-OBSERVE state → reports `error`/`degraded`/`unavailable`
      LOUDLY, and never `clean`.

`scope` carries what the green still excludes — most often the seam #3112 named: which
statuses reach `remediation/drift_report.as_signal`'s needs-human triage path, and
which only land in the record.

Re-run every record here with:
    python3 -m pytest tests/test_sentinel_canfail_2578.py tests/test_drift_sentinel.py \\
        tests/test_raw_replication_dil027.py -q
"""

from __future__ import annotations

from typing import Any

# The date family 6 became enumerable by the census (#3160 merged). Nothing here may
# predate it — a proof recorded against a gate the inventory cannot see is the #3129
# orphan-proof problem, and `tests/test_sentinel_canfail_2578.py` asserts the floor.
_PROVED_ON = "2026-08-25"

_CANFAIL_SUITE = "python3 -m pytest tests/test_sentinel_canfail_2578.py"
_DS_SUITE = "python3 -m pytest tests/test_drift_sentinel.py"
_REPL_SUITE = "python3 -m pytest tests/test_raw_replication_dil027.py"

# The as_signal seam, stated once and referenced by the scopes that share it. #3112's
# defect (c): `remediation/drift_report.as_signal` builds its needs-human `flagging`
# map from checks whose own status is exactly "drift". Everything else — error,
# degraded, unavailable — appears in the persisted record and the printed summary but
# spins up no triage run. Saying "this check can fail" without saying which of its
# failures reaches a human is the substitution this epic exists to catch.
_ERROR_IS_NOT_A_SIGNAL = (
    "The cannot-observe half reports `error`, which run_sweep aggregates to a sweep status of "
    "`degraded`. That prints loudly (print_summary emits the detail, _summary names it in its "
    "'check(s) could not run' line) but does NOT reach drift_report.as_signal's needs-human "
    "triage path, which only collects checks whose own status is `drift`. Only check_codeql_alerts "
    "(#3112) and check_sentinel_cadence (#3130) currently fail CLOSED into `drift` on unreadable. "
    "Green here therefore means 'observed clean'; degraded means 'nobody was paged'."
)

SENTINEL_PROOFS: dict[str, dict[str, Any]] = {
    # ── the ten defined in deploy/drift_sentinel.py ───────────────────────────
    "sentinel::deploy/drift_sentinel.py::check_cfn_drift": {
        "gate_name": "check_cfn_drift",
        "command": f"{_DS_SUITE} -k cfn_drift -q",
        "mutation": (
            "(a) a fake CloudFormation client returning StackDriftStatus=DRIFTED for LifePlatformServe with "
            "two resource drifts — one documented #1781 noise (a case-only Cors/AllowHeaders difference) and one "
            "real (/Policies/0 changed on SiteApiLambdaRole). (b) every stack's detect_stack_drift raising "
            "AccessDenied, and separately a non-AccessDenied Throttling error."
        ),
        "observed": (
            "(a) exit 0 with the assertion holding: status='drift', only SiteApiLambdaRole in `drifted`, the CORS "
            "resource moved to `filtered_noise` — a mutation that removed the real diff flips the same check to "
            "'clean', so the filter is not swallowing findings. (b) all-AccessDenied -> status='error' plus "
            "`dead_capability` (pre-#1227 this returned the soft 'degraded' and would have failed this assertion); "
            "Throttling -> status='degraded'. No case reports clean."
        ),
        "scope": (
            "Per-stack fail-soft: ONE stack erroring leaves the other nine reporting, and the sweep reads "
            "'degraded' — a drifted stack behind an AccessDenied on a different stack is still found. The "
            "escalation to `error` requires ALL stacks AccessDenied AND every detail containing that string, so a "
            "mixed authorization failure stays soft. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_postflight": {
        "gate_name": "check_postflight",
        "command": f"{_CANFAIL_SUITE} -k postflight -q",
        "mutation": (
            "(a) a fake session_postflight module on the real call shapes, one sub-check at a time: a function still "
            "referencing the retired life-platform-shared-utils layer (#781), a lambda whose live timeout differs "
            "from its CDK declaration, and a deployed zip missing a root module. (b) each sub-check raising "
            "AccessDenied in turn, and — the interesting one — `import session_postflight` itself raising ImportError."
        ),
        "observed": (
            "(a) exit 0 with each sub-check reporting status='drift' and naming the planted function; the same fakes "
            "returning empty report 'clean', so the drift is the plant and not a constant. (b) each raising sub-check "
            "-> status='error' carrying the planted reason. The import mutation FAILED against the pre-fix code: it "
            "raised ImportError out of check_postflight and therefore out of run_sweep(), which wraps nothing — under "
            "the remediation workflow's `continue-on-error: true` that meant no drift-log record, no red step and all "
            "fifteen checks dark. Fixed in the same change; the three sub-checks now report `error`."
        ),
        "scope": (
            "This was the ONE unguarded statement in the sweep and the reason its cannot-observe half matters more "
            "than most: a raise here is not a degraded check, it is a degraded SWEEP. "
            "test_a_crashed_postflight_would_have_taken_the_whole_sweep_with_it pins that run_sweep() still has no "
            "try of its own, so the per-check fail-soft stays load-bearing rather than stylistic. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_orphan_functions": {
        "gate_name": "check_orphan_functions",
        "command": f"{_CANFAIL_SUITE} -k orphan_functions -q",
        "mutation": (
            "(a) a live Lambda list containing 'console-made-hotfix' against a stack resource list that does not "
            "carry it. (b) BOTH vacuum directions: list_functions raising AccessDenied (live side unreadable) and "
            "list_stack_resources raising AccessDenied (IaC side unreadable)."
        ),
        "observed": (
            "(a) exit 0, status='drift', orphans==['console-made-hotfix']; the same fake with the function present in "
            "the stack list, and with the two allowlisted CDK-toolkit prefixes added, reports 'clean'. (b) live side "
            "-> status='error' naming list_functions; IaC side -> status='error' naming list_stack_resources, with no "
            "`orphans` key at all. Neither vacuum reports clean or publishes a list."
        ),
        "scope": (
            "The two failures are asymmetric and both are ruled out here: an empty LIVE set computes live-managed == "
            "empty and would have read clean (a silent pass), while an empty MANAGED set would have declared every "
            "live Lambda an orphan (a dozen false positives). Region-scoped to us-west-2 by design — a Lambda created "
            "out of band in another region is outside this check entirely. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_oidc_iam": {
        "gate_name": "check_oidc_iam",
        "command": f"{_DS_SUITE} -k oidc_iam -q  &&  {_CANFAIL_SUITE} -k oidc_iam -q",
        "mutation": (
            "(a) the delegated deploy/verify_oidc_iam.py comparator stubbed to exit 1 with two '[DRIFT]' stdout "
            "lines. (b) subprocess.run raising FileNotFoundError (the comparator missing / interpreter gone), and "
            "separately exit 1 with a traceback carrying no '[DRIFT]' lines at all."
        ),
        "observed": (
            "(a) exit 0 with status='drift' and the two mismatch lines harvested; exit 0 from the comparator reports "
            "'clean'. (b) the raise -> status='error' naming verify_oidc_iam; the traceback case -> status='drift' "
            "with an EMPTY mismatches list."
        ),
        "scope": (
            "IMPORTANT and recorded because the second observation is a mislabel, not a pass: the check maps ANY "
            "non-zero exit of the comparator to `drift` and only harvests '[DRIFT]'-prefixed lines for the detail. A "
            "comparator that dies of its own bug therefore reads as an IAM identity change with no mismatches listed. "
            "Loud, so not a dark gate — but 'drift' here must not be read as 'a specific identity differs'. The "
            "verdict is on this wrapper; the comparison itself is verify_oidc_iam.py's own gate."
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_bucket_policy": {
        "gate_name": "check_bucket_policy",
        "command": f"{_DS_SUITE} -k bucket_policy -q",
        "mutation": (
            "against the REAL deploy/bucket_policy.json as the expectation: (a) the live policy with the raw/* "
            "resource removed from the ProtectDataFromDeployScripts Deny, and separately with that whole statement "
            "deleted. (b) get_bucket_policy raising."
        ),
        "observed": (
            "exit 0 with: (a) status='drift' listing the dropped prefix, and status='drift' with the full expected "
            "prefix set reported missing when the statement is gone; the unmodified source policy reports 'clean' "
            "with missing_prefixes==[]. (b) status='error'. No mutation produced a clean verdict."
        ),
        "scope": (
            "Compares the Deny's RESOURCE set only. A statement whose Sid, Effect and s3:DeleteObject action all "
            "still match but whose Principal or Condition was loosened passes this check — the prefixes are intact, "
            "the protection may not be. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_s3_lifecycle": {
        "gate_name": "check_s3_lifecycle",
        "command": f"{_DS_SUITE} -k s3_lifecycle -q",
        "mutation": (
            "against the REAL deploy/s3_lifecycle.json: (a) a declared rule ID absent from the live configuration, a "
            "live rule whose NoncurrentVersionExpiration was weakened, and a live rule ID that is not declared at "
            "all. (b) get_bucket_lifecycle_configuration raising, and separately the declared JSON file unreadable."
        ),
        "observed": (
            "exit 0 with all three (a) shapes reporting status='drift' in the right bucket (missing_rule_ids / "
            "changed_rule_ids / extra_rule_ids) and a detail naming which; the untouched configuration reports "
            "'clean'. (b) both unreadable sides -> status='error' naming which read failed."
        ),
        "scope": (
            "Compares six fields per rule (Filter, Status, Expiration, NoncurrentVersionExpiration, Transitions, "
            "AbortIncompleteMultipartUpload). A live rule differing ONLY outside that set is invisible. Single-writer "
            "by construction — apply_s3_lifecycle.sh PUTs the same JSON verbatim — so there is no second expectation "
            "to drift against. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_dynamodb_ttl": {
        "gate_name": "check_dynamodb_ttl",
        "command": f"{_DS_SUITE} -k dynamodb_ttl -q",
        "mutation": (
            "NEW 2026-08-25 (#2799 residual table-config-noop-ttl, #951 recurrence): (a) a fake "
            "describe_time_to_live returning the #951 shape itself — TimeToLiveStatus=ENABLED but "
            "AttributeName='expires_at' against the declared 'ttl' (cdk/stacks/constants.py "
            "TABLE_TTL_ATTRIBUTE), and separately TimeToLiveStatus=DISABLED on the correct attribute. "
            "(b) describe_time_to_live raising."
        ),
        "observed": (
            "exit 0 with (a) both shapes reporting status='drift' — the attribute-mismatch case names "
            "both the live and declared attribute in `detail` and cites #951; the disabled case says "
            "'never reaped'. The matching ENABLED/'ttl' response reports 'clean'. (b) -> status='error' "
            "naming describe_time_to_live; never clean."
        ),
        "scope": (
            "Declared-vs-live on ONE table config leg (which attribute, and whether it's enabled) — same "
            "idiom as check_s3_lifecycle, one rule instead of several. It does NOT check that any "
            "individual item WRITER keys its expiry field to the declared attribute (the actual #951 "
            "defect was a writer using 'expires_at'); that would need a repo-wide writer sweep, which is "
            "out of scope for this check and not yet built. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_site_sha_ancestry": {
        "gate_name": "check_site_sha_ancestry",
        "command": f"{_DS_SUITE} -k site_sha_ancestry -q",
        "mutation": (
            "(a) a fake /version.json build SHA with `git merge-base --is-ancestor` stubbed to return 1 (exists but "
            "diverged) and separately 128 (unknown to git entirely). (b) the HTTPS GET raising, and separately a "
            "version.json whose `build` field is missing."
        ),
        "observed": (
            "exit 0 with (a) both returncodes reporting status='drift', each with a detail distinguishing 'not an "
            "ancestor of origin/main' from 'not found in git history at all'; returncode 0 reports 'clean'. (b) both "
            "-> status='error'. A failing `git fetch` is separately proved NON-fatal (falls back to the local ref) "
            "rather than silently clean."
        ),
        "scope": (
            "Compares against whatever origin/main the RUNNER has. A shallow or stale clone can make a legitimate "
            "SHA look unknown (returncode 128) and produce a false drift — which is why the fetch failure is proved "
            "non-fatal but visible. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_doc_literals": {
        "gate_name": "check_doc_literals",
        "command": f"{_CANFAIL_SUITE} -k doc_literals -q",
        "mutation": (
            "(a) a fake CloudWatch returning exactly the REAL documented alarm_count PLUS ONE (never a hand-typed "
            "number — the expectation is read live from sync_doc_metadata.PLATFORM_FACTS, since a hand-typed one is "
            "the very drift this check exists to catch). (b) describe_alarms raising AccessDenied, and separately "
            "`import sync_doc_metadata` raising ImportError."
        ),
        "observed": (
            "(a) exit 0, status='drift' with fact='alarm_count', documented==N, live==N+1 and a fix line naming "
            "sync_doc_metadata; feeding exactly N reports 'clean' with no mismatches. A two-page paginated response "
            "plus composite alarms is separately proved to SUM (a page-1-only read would under-count and false-red "
            "forever). (b) both -> status='error' naming which read failed; neither reports clean."
        ),
        "scope": (
            "alarm_count ONLY. PLATFORM_FACTS carries a dozen literals; the live comparison here covers one of them, "
            "and the lambda_count/test_count literals moved to the generated lambdas/web/platform_counts.py in #3101 "
            "with their own derivation. So this check's green means 'the alarm literal matches live', never 'the doc "
            "literals are in sync'. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/drift_sentinel.py::check_codeql_alerts": {
        "gate_name": "check_codeql_alerts",
        "command": f"{_DS_SUITE} -k codeql -q",
        "mutation": (
            "CITED, NOT RE-PROVED — #3112 (merged 2026-08-24) is the model this family is measured against. (a) an "
            "open alert planted in the code-scanning API response. (b) the alert list unreadable (auth/scope error), "
            "and separately a non-list body."
        ),
        "observed": (
            "exit 0 across both halves, and the assertion goes further than the record: each planted state is "
            "followed through drift_report.as_signal and asserted to land in its needs-human `flagging` map — "
            "surfacing that lands nowhere is the same as not firing. The pre-#3112 code FAILED the (b) half: an "
            "unreadable list returned status='error', which as_signal drops. Live evidence, not synthetic: 3/3 "
            "persisted drift-log records carried status='error' while 7 open alerts sat 13-14 days un-triaged."
        ),
        "scope": (
            "The exception in this family: BOTH halves fail CLOSED into `drift`, so both reach triage. Budget is a "
            "hard 0 open alerts, so a fix merged since CodeQL's last analysis of main shows as drift for one push "
            "cycle by design. Requires `security-events: read` in the calling workflow's permissions block — the "
            "absence of that grant is one of the three defects that kept this dark, and it is pinned by "
            "test_remediation_workflow_grants_security_events_read."
        ),
        "proved_on": "2026-08-24",
    },
    "sentinel::deploy/drift_sentinel.py::check_hae_webhook_ingress": {
        "gate_name": "check_hae_webhook_ingress",
        "command": f"{_DS_SUITE} -k hae_webhook -q",
        "mutation": (
            "(a) three shapes on the Lambda's live resource policy: a SECOND apigateway-invoke statement (the #1946 "
            "orphan console API), a single grant widened to the bare `/*/*` wildcard, and zero invoke statements. "
            "(b) the CDK API-id derivation returning zero or multiple ApiGatewayV2::Api resources, and get_policy "
            "raising."
        ),
        "observed": (
            "exit 0 with all three (a) shapes reporting status='drift' and a detail naming the excess/widened grant; "
            "exactly one grant scoped to the derived api id + '/*/*/ingest' reports 'clean', and a non-apigateway "
            "principal is proved not to be counted. (b) both -> status='error'."
        ),
        "scope": (
            "Guard-the-SET: the expected API id is derived live from LifePlatformIngestion's own resource list, so a "
            "stack replacement does not false-positive and a third console API is not missed. Scoped to the ONE "
            "function health-auto-export-webhook — an out-of-IaC grant on any other Lambda is outside this check. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    # ── the five in the #1665-extracted siblings ──────────────────────────────
    "sentinel::deploy/sentinel_github.py::check_github_config": {
        "gate_name": "check_github_config",
        "command": f"{_DS_SUITE} -k github_config -q",
        "mutation": (
            "against the checked-in deploy/github_posture.json: (a) a live `production` environment with no "
            "reviewers (the #1319 dead-approval-gate class), vulnerability alerts disabled, the main ruleset "
            "weakened, the ruleset deleted outright, a required-check context dropped, the bot bypass removed, and "
            "an out-of-band review rule added. (b) the admin-read surfaces returning a 403 scope error, and the "
            "bypass-actor user lookup unavailable. (c) #3207, in tests/test_posture_pending_marker.py: the SAME "
            "absent-ruleset / auto-merge-off live shape judged against `applied: true` vs `applied: false`, plus a "
            "surface that IS applied live while still marked `applied: false`, plus the spec renamed so the "
            "classification cannot be keyed on a name."
        ),
        "observed": (
            "exit 0 with every (a) shape reporting status='drift' on the specific surface; the posture file's own "
            "declared state reports 'clean'. (b) scope gap -> status='unavailable' with a needs_owner line naming "
            "the exact fine-grained-PAT permission ('Administration:read') and the secret ('GH_POSTURE_TOKEN'); the "
            "user-lookup gap -> degraded. (c) `applied: true` + absent -> 'drift' with the --apply fix intact; "
            "`applied: false` + absent -> the distinct status 'pending', naming blocked_on and carrying NO --apply "
            "recommendation; `applied: false` + applied-live -> 'drift' on the STALE MARKER, so the suppression "
            "cannot rot into a false green; the rename does not change any verdict. Never clean, never a silent pass."
        ),
        "scope": (
            "The cannot-observe verdict is the third status `unavailable`, and it aggregates as CLEAN at sweep level "
            "by deliberate #1320 design (a fork without the PAT must not red-wall). It is honest rather than the "
            "#3156 shape — the status is distinct, print_summary emits the needs-owner line, and nothing falls back "
            "to a remembered value while claiming it measured — but it means green on this check can mean 'four "
            "surfaces asserted' or 'two asserted, two unreadable'. Read the needs_owner line, not the colour. "
            "A FIFTH status exists since #3207: `pending`, for a posture entry marked `applied: false`. It "
            "aggregates below `unavailable` and above `clean`, never reaches the needs-human triage, and is always "
            "printed with its blocker — the suppression is scoped to the ABSENCE of a surface the posture itself "
            "declares unapplied, and the opposite arm (applied live, marker still false) is drift."
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/sentinel_github.py::check_github_push_runs": {
        "gate_name": "check_github_push_runs",
        "command": f"{_DS_SUITE} -k push_runs -q",
        "mutation": (
            "(a) a trigger-matching commit on main older than the grace window with no queued push-event run — the "
            "2026-07-19 six-merge ABSENT incident, replayed. (b) the /actions/runs surface returning a 403 scope "
            "error while /commits still answers."
        ),
        "observed": (
            "exit 0 with (a) status='drift' naming the stalled head; and the false-positive suppressions hold in the "
            "same run — the historical six-merge gap, an 18-commit batch push, a commit touching only non-trigger "
            "paths, a bot reconcile commit and anything inside the grace window all report 'clean'. (b) -> "
            "status='unavailable' with a needs_owner line naming 'Actions:read'."
        ),
        "scope": (
            "Same `unavailable`-aggregates-as-clean seam as check_github_config above. Path-filter aware, so a merge "
            "touching only handovers/ legitimately triggers nothing and is not drift — which also means a genuine "
            "trigger regression on a path OUTSIDE PUSH_TRIGGER_GLOBS is invisible here."
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/sentinel_quota.py::check_github_quota": {
        "gate_name": "check_github_quota",
        "command": f"{_DS_SUITE} -k github_quota -q",
        "mutation": (
            "(a) a billing-usage payload at 2,200 of 3,000 included minutes on a PRIVATE repo (73%, over the 70% "
            "warn), and separately a paid-overage netAmount. (b) the billing endpoint returning None — the real "
            "steady state, since the ambient GITHUB_TOKEN lacks the `user` scope the billing API needs."
        ),
        "observed": (
            "exit 0 with (a) status='drift' carrying the warn string, which run_sweep is separately proved to "
            "propagate into the sweep summary; 900 minutes (30%) reports 'clean', and the SAME 73% on a PUBLIC repo "
            "is proved to suppress the warn (public minutes are free). (b) -> status='unavailable' with "
            "billing_api.available False and a detail naming the missing `user` scope, plus the independent "
            "`gh run list` wall-clock proxy still populated."
        ),
        "scope": (
            "The load-bearing caveat: without GH_BILLING_TOKEN this check's STEADY STATE is `unavailable`, so its "
            "drift half — proved able to fire here — is rarely armed live. What remains armed without the PAT is the "
            "top-workflows wall-clock proxy, which is attributive, not a threshold. An unavailable quota check does "
            "not drag the sweep, so a quota problem during a PAT outage is simply not observed."
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/sentinel_replication.py::check_raw_replication": {
        "gate_name": "check_raw_replication",
        "command": f"{_REPL_SUITE} tests/test_replication_sentinel_alert_6352.py -q",
        "mutation": (
            "eight independent shapes on fakes built to the real call shapes: no replication configuration at all, a "
            "disabled rule, DeleteMarkerReplication turned on live, a redirected destination, a widened prefix, an "
            "unversioned destination bucket, a source object reporting COMPLETED whose replica does not exist, "
            "replication FAILED, an object stuck PENDING past the grace window, and the earliest object having no "
            "replica (the un-backfilled history). (b) every sampled object predating the configuration, and the "
            "source registry failing to import. (c, #6352, 2026-12-08) five plants in the real tracked files, ONE AT A "
            "TIME, each restored from a byte copy: M1 the staleness bound `if age_hours > MAX_SAMPLE_AGE_HOURS:` -> "
            "`if False:`; M2 the paused/behavioral filter in _select_daily_writers -> `if False:`; M3 drift_sentinel.main's "
            "`return 1 if findings else 0` -> `return 0`; M4 the recent-object requirement -> `if False:`; M5 "
            "`--fail-on raw_replication` dropped from .github/workflows/drift-sentinel.yml."
        ),
        "observed": (
            "exit 0 with each of the (a) shapes reporting status='drift' and a detail naming the specific breakage; "
            "the correct configuration with a confirmed replica reports 'clean', and a PENDING object INSIDE the "
            "grace window is proved not to red. (b) both vacuum shapes -> status='degraded' with 'NOT verified end "
            "to end' in the detail — explicitly never clean. (c) baseline 13 passed; M1 2 failed, M2 2 failed, M3 2 "
            "failed, M4 1 failed (each 13-test run), M5 2 failed across the #6352 and #6349 files; reverted 13 passed."
        ),
        "scope": (
            "The most complete pre-existing pair in this family, and the only one whose vacuous-pass guard was "
            "designed in rather than added later. Prefixes come from source_registry's raw_layout facets, not a hand "
            "list, so a plausible-but-dead key cannot make the probe silently sample nothing. Since #6352 the scheduled "
            "workflow runs with `--fail-on raw_replication`, so drift, degraded AND error each fail the run and GitHub's "
            "failed-run notice reaches a human (latency up to ~72 h, Fri -> Mon); as_signal's own path is unchanged. "
            "NOT SEEN: a live failing run on the scheduled runner. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": _PROVED_ON,
    },
    "sentinel::deploy/sentinel_cadence.py::check_sentinel_cadence": {
        "gate_name": "check_sentinel_cadence",
        "command": f"{_DS_SUITE} -k sentinel_cadence -q",
        "mutation": (
            "CITED, NOT RE-PROVED — #3130 arrived 2026-08-24 with nine mutation proofs. (a) a drift-log listing with "
            "an expected weekly date removed (the 2026-08-17 run that died before persist() and that nothing "
            "noticed), and separately a log whose newest record is stale with no named gap. (b) the log listing "
            "unreadable, and a truly empty log."
        ),
        "observed": (
            "exit 0 across all nine: (a) both gap shapes report status='drift' naming the missing/stale date, while "
            "a fully-populated fresh cadence reports 'clean'. (b) an unreadable log fails CLOSED to `drift`, not "
            "`error` — so it reaches triage — and an empty log is drift too. Pagination of list_objects_v2 is "
            "separately proved, and the expected weekdays are proved to be derived from the workflow cron rather "
            "than hand-typed."
        ),
        "scope": (
            "One of only two checks in this family that fail CLOSED on unreadable (the other is check_codeql_alerts) "
            "— deliberate, because a dead-man that cannot read its own evidence is exactly the failure it exists to "
            "catch. Detects a MISSED run one cadence late by construction: it is the next run that notices, so a "
            "sweep that dies is surfaced within a week, not immediately."
        ),
        "proved_on": "2026-08-24",
    },
    "sentinel::deploy/sentinel_events.py::check_eventbridge_rules": {
        "gate_name": "check_eventbridge_rules",
        "command": "python3 -m pytest tests/test_sentinel_events_3279.py -q",
        "mutation": (
            "(a) three planted shapes on fakes built to the real call shapes: an ENABLED rule with zero targets (the "
            "live life-platform-monthly-export condition, #3279), a live rule absent from every stack's resource list "
            "and from KNOWN_OUT_OF_IAC_RULES, and an ALLOWLISTED rule that is enabled-targetless (the allowlist must "
            "not suppress the dangling half). (b) list_rules raising, list_stack_resources raising (the vacuum that "
            "would red every rule as an orphan), and list_targets_by_rule raising."
        ),
        "observed": (
            "exit 0 with each (a) shape reporting status='drift' naming the exact rule, reaching "
            "drift_report.as_signal's flagging map through run_sweep; the all-managed all-targeted baseline reports "
            "'clean', and the CFN ARN-shaped PhysicalResourceId (10 of 93 live managed rules) is proved to match its "
            "live bare-name twin rather than false-positive. (b) all three cannot-observe shapes -> status='error' "
            "naming the failing call; the unread-IaC shape publishes NO orphan list."
        ),
        "scope": (
            "Default event bus, REGION only (mirrors check_orphan_functions; zero AWS::Events::Rule live in the "
            "us-east-1/us-east-2 stacks, measured 2026-08-29). A DISABLED targetless rule does not drift — disabled "
            "rules fire nothing. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": "2026-08-29",
    },
    "sentinel::deploy/sentinel_log_retention.py::check_log_retention": {
        "gate_name": "check_log_retention",
        "command": "python3 -m pytest tests/test_security_log_retention_3278.py -q",
        "mutation": (
            "(a) the 2026-08-30 live sweep planted verbatim on fakes built to the DescribeRegions/DescribeLogGroups call "
            "shapes (retentionInDays ABSENT for never-expire, prefix semantics on the read): 17 security-tier groups across "
            "7 regions, 10 NEVER_EXPIRE Lambda@Edge replicas + 7 at 30d against the declared 90d; plus a single 60d group "
            "among an otherwise-clean set; plus a longer-named sibling (`-canary-v2`) that a prefix read must not count. "
            "(b) describe_regions raising (the region set cannot be enumerated), one region's describe_log_groups raising "
            "with every other region clean, and a sweep that finds zero groups anywhere."
        ),
        "observed": (
            "exit 0 with (a) reporting status='drift' naming all 17 groups with region + live value, NEVER_EXPIRE spelled "
            "out and the apply command in the detail, reaching drift_report.as_signal's flagging map through run_sweep as "
            "needs-human; the all-at-90 baseline reports 'clean' and the -v2 sibling neither drifts nor substitutes. (b) "
            "all three -> status='error' (the region-set failure names ec2:DescribeRegions and the role file; the partial "
            "sweep says 'not clean'; the empty sweep says ZERO), never 'clean'. The doc-side guard in the same file reds on "
            "a planted 90->30 doc-down edit and on a function dropped from the row."
        ),
        "scope": (
            "Detection, not prevention: a Lambda@Edge replica group created by a newly-served region arrives at "
            "NEVER_EXPIRE and is caught by the NEXT weekly sweep (<=7 days), fixed by the attended apply script — CDK "
            "owns one region per stack and CloudWatch Logs has no account-level retention default. Live steady state "
            "until the driver runs the apply + LifePlatformOperational deploy is DRIFT (17 groups), by design. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": "2026-08-30",
    },
    "sentinel::deploy/sentinel_producer_census.py::check_producer_census": {
        "gate_name": "check_producer_census",
        "command": "python3 -m pytest tests/test_producer_census_4034.py -q",
        "mutation": (
            "(a) the REAL derived population (every Lambda whose handler import closure reaches a "
            "deploy/emf_namespace_ledger.py emitter, 95 on 2026-09-23) read through a GetMetricData fake built to the "
            "wire shape (Label == function, newest-first Timestamps/Values), with ONE member (daily-brief) given no "
            "datapoints; plus pure plants of a producer last seen past its window, a producer never seen in the "
            "lookback, and a FIRST_DUE member whose due date + window has passed. (b) get_metric_data raising "
            "AccessDenied, and a population with zero gradable members."
        ),
        "observed": (
            "exit 0 with (a) status='drift' naming exactly the planted silent member with its window, reaching "
            "drift_report.as_signal's flagging map; the all-invoked baseline over the same real population reports "
            "'clean' with >=70 graded. (b) both -> status='error' ('census measured NOTHING'), never 'clean'."
        ),
        "scope": (
            "Rides the drift sentinel's Mon/Wed/Fri run, so a producer is caught within one sentinel interval of "
            "crossing its window (2 periods + a daily bucket, floored at 48h) — a census, not a real-time alarm. "
            "ON_DEMAND members are reported unmeasured, never graded. " + _ERROR_IS_NOT_A_SIGNAL
        ),
        "proved_on": "2026-09-23",
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# GUARD_PROOFS — census family 2 (guard-script). Same `Proof` bar as
# `gate_census.PROVEN_CAN_FAIL`; here only because `gate_census.py` sits at ~1,175 of its
# 1,200-line ceiling (#1665) and the standing rule is extraction, never a baseline raise.
# ─────────────────────────────────────────────────────────────────────────────

GUARD_PROOFS: dict[str, dict[str, Any]] = {
    # #5534 — the v9 root deploy's auto-rollback decision + action (the #3352/#3395 scope check applied to the v9 paths).
    "guard::deploy/www_root_rollback.sh": {
        "gate_name": "deploy/www_root_rollback.sh",
        "command": (
            "SITE_REACHABLE=false QA_SURFACES=api QA_SUMMARY='api red' GITHUB_SHA=abc1234567 SNS_TOPIC_ARN= bash deploy/www_root_rollback.sh"
            "   # + python3 -m pytest tests/test_v9_cutover_5534.py -q (baseline 32 passed)"
        ),
        "mutation": (
            'M1 the decline branch disabled (`if [ "${SITE_REACHABLE:-}" = "false" ] || …` → `if false`), the one line that keeps an '
            "`api`/`deploy-script`/`ai-unevaluated` red from restoring the previous build over a defect a v9 revert cannot reach; "
            "restored from a byte copy."
        ),
        "observed": (
            "2026-11-01, this lane. BASELINE: `⛔ v9 ROLLBACK DECLINED — … visual-qa[api]`, `::warning title=v9 root rollback DECLINED`, "
            "declined=true, exit 0. M1: the same input went straight to `⚠️  … restoring the previous v9 build (never site/)` and into "
            "deploy/www_preview_sync.sh --restore-previous; tests/test_v9_cutover_5534.py 1 failed "
            "(test_root_rollback_script_declines_on_an_unreachable_surface_and_restores_otherwise). REVERTED 32 passed. The M1 run also "
            "exposed a second defect, fixed the same day: with no credentials `aws s3 ls` failed and the restore read that as 'no "
            "previous build' — the listing's error text and its empty-exit-1 absence are now two different answers (exit 2 vs exit 0)."
        ),
        "scope": (
            "The decision (an explicit `false` from either sweep's verdict declines; absent verdicts roll back), the GITHUB_OUTPUT lines, "
            "the SNS text, and the hand-off to `www_preview_sync.sh --restore-previous`. NOT SEEN: the S3→S3 restore itself and "
            "CloudFront (no credentials in a lane; the sync's command lines are rehearsed with --print), the live sweeps that feed it."
        ),
        "proved_on": "2026-11-01",
    },
    # #5530 — the v9 (www/) build gate: one entrypoint, two mutations by construction, a reproducibility check and a scan.
    "guard::scripts/check_www_build.py": {
        "gate_name": "scripts/check_www_build.py",
        "command": "python3 scripts/check_www_build.py   # after `npm ci` in www/; `--scan-only` is the deploy path's form",
        "mutation": (
            "Two plants the script makes itself on every run in the real www/content/snapshot — chapters[0].visibility → `held` "
            "(+ a POISON title) and predictions[0].edges += {metric, does_not_exist_anywhere} — each of which MUST fail `astro build` "
            "or the script exits 2 (BLIND). A third, hand plant on 2026-11-01: a sentinel paragraph and an inline <script> appended "
            "to www/dist/index.html, then `--scan-only`. #5534 adds the owned-paths check and two more hand plants: M4 a route "
            "removed from the committed www/owned_paths.json (drift against the fresh emit); M5 a kept page planted at "
            "site/system/index.html (a v9 route landing on a site/ page outside REPLACED_ROUTES)."
        ),
        "observed": (
            "2026-11-01, this lane, exit 0 in 5.6 s: `reproducible: 1e4a1118713ed28a… == 1e4a1118713ed28a…`; `held object refused by "
            "the build (exit 1, the schema named visibility)`; `dangling edge refused by the build (exit 1, named)`; `scan ✓ 38 pages: "
            "no sentinel, no inline script, noindex everywhere`. Hand plant: `--scan-only` exit 1 naming index.html ×3 (two sentinels, "
            "one inline script); REVERTED exit 0. #5534 (the same day, the cut-over lane): the full gate exit 0 with `owned paths ✓ "
            "owned_paths.json + reach.json match the build; no collision outside the replaced set`; M4 `--owned-paths` exit 1 "
            "`✗ www/owned_paths.json: DRIFT — the build emits a different file; commit the regenerated one`; M5 exit 1 `✗ collision — "
            "route /system/ — site/system/index.html is a kept page (not in REPLACED_ROUTES)`; REVERTED exit 0."
        ),
        "scope": (
            "The fixture snapshot and the preview-base build: byte-reproducibility, the schema's visibility literal, the edge index's "
            "dangling check, the output scan (sentinels, inline <script>, noindex), and (#5534) the committed route manifest + reach "
            "census against the fresh emit plus the collision rule. NOT SEEN: the exporter's own exclusion of held/private objects "
            "(tests/test_web_publication_snapshot_5530.py), page rendering (tests/web_preview_gate.py), live data (the live build's "
            "collision check is the deploy step's, ci::web-preview-deploy.yml::deploy::6)."
        ),
        "proved_on": "2026-11-01",
    },
    # #5530 — the v9 (www/) render gate: every built page at a phone and a laptop, with axe.
    "guard::tests/web_preview_gate.py": {
        "gate_name": "tests/web_preview_gate.py",
        "command": "python3 tests/web_preview_gate.py --dist www/dist --base /next/v9/   # after `npm ci && npm run build:preview` in www/",
        "mutation": (
            "Built in and run before every grade: a COPY of the build gets a 2000px-wide div, an inline <script> and a "
            "HELD-SENTINEL paragraph appended to index.html; the gate must report all three classes (overflow, inline script, "
            "sentinel) on that copy or it exits 2 (BLIND) without grading. A second, hand-planted check on 2026-11-01: the same "
            "three lines appended to the real www/dist/index.html and `python3 scripts/check_www_build.py --scan-only` run."
        ),
        "observed": (
            "2026-10-31 → 2026-11-01 on this lane. Control: `mutation control … ok (the gate can fail)` on every run. On the real "
            "fixture build the gate first REDDED four genuine defects, each fixed before it passed: axe serious color-contrast on "
            "`.refuted`, `.logging_gap` and the inverted table's `th`; `[object Object]` leaked on nine ledger pages (Astro "
            "reference() hands templates an object); horizontal overflow 394px on the three method pages and 403–451px on the "
            "row pages at 390px. After the fixes: `✅ GATE PASSED — 37 pages, 0 with issues`. Hand plant: `--scan-only` exit 1 "
            "naming index.html three times (two sentinels, one inline script); reverted exit 0."
        ),
        "scope": (
            "Every index.html under www/dist, served under its base path, at 390x844 and 1280x900, light theme: horizontal "
            "overflow, page errors, failed or non-2xx same-origin requests, axe serious/critical at phone width, forbidden "
            "strings ([object Object] anywhere; undefined/NaN/null in a VALUE position — alone in an element or beside a number, unit or "
            "separator, pinned by tests/test_web_preview_gate_rules_5530.py; an ISO date; the age; the fixture sentinels), inline <script>, the front "
            "page's six-screen budget. NOT SEEN: dark theme (light-only by owner decision 6), live data (the fixture snapshot "
            "pins it), desktop-width axe, anything outside www/dist."
        ),
        "proved_on": "2026-11-01",
    },
    # #4586 — the kit pages' pre-merge gate (height budget, overflow, axe).
    "guard::tests/kit_page_gate.py": {
        "gate_name": "tests/kit_page_gate.py",
        "command": "python3 tests/kit_page_gate.py",
        "mutation": "The front page's budget in KIT_PAGES lowered from 6 to 3 in tests/kit_page_gate.py — the same page against a budget it exceeds; one line, reverted by the inverse edit.",
        "observed": "2026-10-04. BASELINE `python3 tests/kit_page_gate.py` exit 0 (control line printed, four pages ok: 3.92 of 6, 3.62 of 4, 2.84 of 4, 3.96 of 4 screens, axe 0 serious/critical in light and dark). MUTATED exit 1: `FAIL /next/v8/  3.92 of 3 screens — 3.92 phone screens tall — the budget is 3 (3305px > 2532px)`. REVERTED exit 0. The in-run control is a second, standing proof: every run first renders a front page whose catch-up list is inflated to 60 chapters (8.28 screens) and exits 2 (`BLIND`) if the height check passes it.",
        "scope": "Height, sideways overflow, JS errors, the ready mark, axe serious/critical and three forbidden strings, for the pages listed in KIT_PAGES only, at 390x844, against the committed fixtures in tests/fixtures/kit_pages_4586/. NOT SEEN: a page that loads clean.css but is missing from KIT_PAGES; a height that only live data produces (a longer chapter title, a ninth coach) — by design, the fixtures pin the data and this never runs as a deploy rollback; desktop widths.",
        "proved_on": "2026-10-04",
    },
    "guard::deploy/config_ownership_audit.py": {
        "gate_name": "deploy/config_ownership_audit.py",
        "command": (
            "python3 deploy/config_ownership_audit.py --strict   # repo-side, NO AWS calls; plus the offline "
            "suite python3 -m pytest tests/test_config_ownership_3785.py -q (15 tests, baseline 15 passed)"
        ),
        "mutation": (
            "Four defects planted one at a time in the REAL tracked tree — not a copy — each one leg of the #3785 "
            "fix, and each plant's own md5 compared before/after so a no-op plant could not be read as a green. "
            "M1: the `stale-twin` branch in `findings()` disabled while the incident's own precondition was "
            "planted (the generated `config/hevy_template_index.json` written back into the real config/ tree). "
            "M2: `lambdas/training/hevy_template_index.py:INDEX_KEY` repointed at `config/hevy_template_index_M2.json` "
            "— a producer that stops writing the key its ruling names. M3: the ownership exclusion in "
            "`config_twin_registry.derive()` disabled, i.e. a generated key rejoining the deploy path. M4: the "
            "put_object-level refusal in `config_twin_sync.apply_sync()` disabled."
        ),
        "observed": (
            "2026-09-17. BASELINE `--strict` exit 0 and 15 passed on both sides of every plant, md5 restored each "
            "time. M1 RED (1 failed, 13 passed): test_MUTATION_restoring_the_committed_twin_reds_the_audit, on "
            "`Right contains one more item: 'config/hevy_template_index.json'` — the audit stayed silent over a "
            "restored twin. M2 `--strict` exit 1 with BOTH arms: `🔴 producer-stale: config/hevy_template_index.json` "
            "and `🔴 unruled-producer: config/hevy_template_index_M2.json`; RED (2 failed): "
            "test_the_real_tree_audit_is_clean, test_the_producer_scan_enrols_the_next_generated_artifact. "
            "M2 IS THE ONE WORTH READING: on its FIRST run the producer-identity leg was `key in src and const in "
            "src`, and it stayed GREEN — the module's own docstring names the key on line 5, so the text still "
            "matched after the code stopped writing it. That is #3856's enrolment-ratchet shape reappearing in a "
            "file written by someone who had just read that write-up; the leg reads the AST now (`_assigns_key`) and "
            "names the drift. Only the SET leg (`unruled-producer`) caught M2 in the meantime. "
            "M3 RED, and it moved with the tree: BEFORE the twin's deletion was committed, 3 tests red; AFTER the "
            "deletion — the steady state this PR ships — exactly 1, "
            "test_a_checkout_that_HAS_the_generated_twin_still_never_deploys_it, while the real-tree assertion "
            "test_the_twin_set_holds_out_every_not_uploadable_key stayed GREEN over an empty population. The "
            "fixture test exists for that reason and the re-run is what proved it necessary. "
            "M4 RED (2 failed): test_apply_sync_refuses_a_generated_key_even_when_handed_one and the mutation test."
        ),
        "scope": (
            "This grades the REPO — the rulings, the producer identities, and whether any generated artifact has a "
            "committed twin. It makes NO AWS call: whether the LIVE object is currently the producer's output is "
            "`deploy/config_provenance_audit.py`'s question, graded against the clock, and the two are kept separate "
            "so they cannot be wrong together. An `unknown` ruling is a WARN, not a fail — it is already fail-closed "
            "for uploads, and making it fatal would push the next author to guess a class instead of recording what "
            "they could not determine. Deleting the twin removes the AMMUNITION, not the capability: a human can "
            "still `aws s3 cp` any file over a generated key, and that revert is caught by the provenance dead-man "
            "on the next daily run rather than prevented."
        ),
        "proved_on": "2026-09-17",
    },
    "guard::deploy/config_provenance_audit.py": {
        "gate_name": "deploy/config_provenance_audit.py",
        "command": (
            "python3 deploy/config_provenance_audit.py --strict   # live, read-only, against "
            "s3://matthew-life-platform/config/; plus the offline suite "
            "python3 -m pytest tests/test_config_provenance_audit_3785.py -q (14 tests)"
        ),
        "mutation": (
            "Two defects planted one at a time in the REAL tracked tree — not a copy — each the plausible drift "
            "of one derivation leg, and each graded against the LIVE object. M1: "
            "`lambdas/training/hevy_template_index.py:INDEX_KEY` repointed at an object that does not exist "
            "(`config/hevy_template_index_M1.json`), i.e. a producer whose declared key no longer matches what it "
            "writes. M2: the EventBridge rule's description in `cdk/stacks/ingestion_stack.py` stopped naming the "
            "config key, i.e. the cadence derivation losing its only honest input. A THIRD mutation was run against "
            "the offline suite: the producer stops stamping `_built_at` at all (the self-erasure the enrolment "
            "ratchet exists for)."
        ),
        "observed": (
            "2026-09-16, watched in both directions against live S3. BASELINE exit 0, "
            "'every declared generated artifact carries a fresh provenance stamp'. "
            "M1 exit 1: `🔴 config/hevy_template_index_M1.json: live object absent or not JSON — nothing to grade`, "
            "AND — unplanned, and the better half of the result — the INVERSE arm simultaneously fired on the real "
            "object it had just stopped watching: `🟡 WARN config/hevy_template_index.json: carries _built_at but no "
            "producer under lambdas/mcp declares it — ageing unwatched`. "
            "M2 exit 1: `cadence UNDERIVABLE` in the header and "
            "`🔴 … stamped 8.4h ago but NO producer cadence is derivable … Name the key in the rule's description "
            "rather than picking a number here` — the refusal-to-guess arm, not a silent default. "
            "REVERTED (git diff --stat clean) exit 0. "
            "M3 (offline) RED 3 of 14: test_the_enrolment_is_DERIVED_and_finds_the_real_producer, "
            "test_THE_RATCHET_enrolment_can_only_grow, test_BOTH_legs_are_required_for_enrolment. "
            "M3 IS WORTH READING: on its FIRST run it PASSED. The enrolment stamp leg was "
            "`'\"_built_at\"' not in src` — a substring read over the whole file — and `_built_at` survived on a "
            "COMMENT line after the payload key was renamed away, so the ratchet passed over the exact removal it "
            "exists to catch. The leg now reads the AST (a `_built_at` key in a dict the module actually "
            "constructs) and the mutation reds by name."
        ),
        "scope": (
            "Covers the three per-artifact assertions (stamp present / stamp fresh / `_sha256` recomputes), the "
            "inverse arm (a stamped live object no producer declares), the vacuity guard (empty enrolment is an "
            "error, not a pass), and BOTH derivation legs. The no-stamp arm additionally carries a REPLAY rather "
            "than a synthetic case: the bytes live during the 2026-09-14 clobber "
            "(versionId JWxBiDofQ0vfxPzjoUj_ij5ZDZqQsVa_, ETag 8b2b0e11…, count 789, no `_built_at`) were fetched "
            "from S3 version history and run through `assess()` → FAIL [no-stamp]. "
            "NOT covered: whether an actual future clobber is caught within a day — that is a scheduled-run "
            "observation this offline+live-read proof cannot make, and #3785 keeps boxes 1 and 2 open regardless."
        ),
        "proved_on": "2026-09-16",
    },
    # #4643 box 5: the four S3 ingestion-trigger notifications live outside CDK; this compares them with a list.
    "guard::deploy/check_bucket_notification_drift.py": {
        "gate_name": "deploy/check_bucket_notification_drift.py",
        "command": (
            "python3 deploy/check_bucket_notification_drift.py --strict   # live, read-only (one GetBucketNotification); "
            "plus the offline suite python3 -m pytest tests/test_bucket_notification_drift_4643.py -q (6 tests, baseline 6 passed)"
        ),
        "mutation": (
            "Two defects planted one at a time in the real tracked tree. M1: in `compare()`, "
            "`missing = [exp_by_id[i] for i in exp_by_id if i not in live_by_id]` became `missing = []`, so a dropped "
            "notification is no longer reported. M2: the docs/RUNBOOK.md heading "
            "`## S3 bucket notifications (ingestion triggers outside CDK)` renamed to `## S3 bucket notes`, i.e. the "
            "entry the CDK comment and the script's FIX line point to going missing. M3a: the verdict "
            "`drift = bool(missing or unexpected or changed or non_lambda or duplicates)` lost `or duplicates`. M3b: "
            "`duplicates.append(entry['id'])` in the Id loop became `pass`."
        ),
        "observed": (
            "2026-10-10. BASELINE 6 passed; live `--strict` exit 0, `bucket notification drift: clean`, expected 4, live 4. "
            "M1 RED (2 failed, 4 passed): test_every_drift_kind_is_reported (the `missing` and `all dropped` cases) and "
            "test_cli_exit_codes (`--strict` returned 0 over a document with MeasurementsCSVIngest removed). "
            "M2 RED (1 failed): test_runbook_entry_the_cdk_comment_points_to_exists. "
            "M3a RED and M3b RED (1 failed each): test_every_drift_kind_is_reported, its `duplicate id` case (an exact "
            "second copy of InboundEmailInsightParser, so nothing is missing/unexpected/changed). Restored after each; 6 passed."
        ),
        "scope": (
            "Covers the comparison (missing, unexpected, changed function/events/prefix/suffix, non-Lambda "
            "configurations, duplicate Ids), the CLI exit codes, an unreadable document reading as error rather than "
            "clean, the live path making exactly one Get call, the expected set agreeing with the S3 invoke grants "
            "declared in cdk/stacks/ingestion_stack.py, and the runbook entry. The tests use the verbatim live document "
            "in tests/fixtures/bucket_notification_wire_4643.json. NOT covered: it does not run on a schedule yet. The CI "
            "roles in infra/iam/ hold no s3:GetBucketNotification, so it is on-demand until that grant is applied. It "
            "also does not check the functions' resource policies, so a removed S3 invoke grant is not caught here."
        ),
        "proved_on": "2026-10-10",
    },
    "guard::lambdas/content/recap_gate.py": {
        "gate_name": "lambdas/content/recap_gate.py",
        "command": "python3 -m pytest tests/test_recap_gate_3746.py -q   # 11 tests; baseline 11 passed",
        "mutation": (
            "Three defects planted one at a time in the real module, each the plausible 'simplification' of one "
            "numbered step in the gate's contract. M1: the step-1 fail-closed return replaced by "
            "`vocabulary = set()`, i.e. an unreachable vocabulary read as 'no blocked terms today'. M2: "
            "`screen_items(...)` replaced by `set()`, so a blocked exercise or habit label never costs its template. "
            "M3: the step-3 PrivacyViolation handler returning VERDICT_CLEARED instead of VERDICT_HELD, i.e. the "
            "whole-card screen still runs and its verdict is discarded."
        ),
        "observed": (
            "M1 RED (1 failed, 10 passed): test_an_unreadable_vocabulary_refuses_to_send. Worth recording exactly, "
            "because it did not fail the way the plant intended — with step 1's refusal gone, execution reaches step "
            "3, and `privacy_guard.assert_clean` independently calls `blocked_keywords(require=True)`, so "
            "ContentFilterUnavailable escapes `gate()` uncaught (it catches only PrivacyViolation). The defense is "
            "layered: deleting the explicit refusal does not produce a card, it produces a failed invocation. "
            "M2 RED (1 failed, 10 passed): test_a_blocked_item_alone_does_not_hold_the_whole_card. "
            "M3 RED (3 failed, 8 passed): test_banned_copy_holds_the_card, "
            "test_the_caption_is_screened_with_the_card_not_after_it, "
            "test_the_gate_record_never_carries_the_vocabulary. "
            "Restored between each; 11 passed again after the third."
        ),
        "scope": (
            "Covers the gate's own three steps and their ORDER, not the caller. That a renderer actually calls "
            "`gate()` before sending is held separately by tests/test_recap_campaign_3741.py (gate_strings covers "
            "every name a layout can draw) and by the render path's own tests. "
            "`broadcast_sensitivity_gate.classify_sensitivity` is deliberately NOT called in v1 and is therefore NOT "
            "covered by this verdict — the compensating control is the assertion that no card field is sourced from "
            "journal body text or food-item names, which stops being sufficient the day a coach line lands (#3749). "
            "Offline: the vocabulary and privacy_guard transports are monkeypatched, so this is the family-2 "
            "test-mutation bar, not a live CI observation."
        ),
        "proved_on": "2026-09-13",
    },
    # #4694: the deterministic audit an UNAPPROVED chronicle must pass before the stale-draft sweep publishes it.
    # The fixture is ABRIDGED from Week 5's `desk_findings_json` (the live row the 2026-10-09 sweep published with
    # those findings unresolved): every finding's prefix/wrapper is kept exact, the two dek fact explanations are
    # shortened and the row's 5th episode finding (a `fact: ... → N/A` non-finding) is omitted — see the test's
    # docstring. Not the wire verbatim.
    "guard::lambdas/content/autopublish_audit.py": {
        "gate_name": "lambdas/content/autopublish_audit.py",
        "command": "python3 -m pytest tests/test_chronicle_autopublish_audit_4694.py -q   # 14 tests; baseline 14 passed",
        "mutation": (
            "Four defects planted one at a time in the real tracked tree, each one way to lose the gate. M1: the "
            "sweep's call site `blocking = _audit_refusal(item)` became `blocking = []` in "
            "chronicle_approve_lambda.py, so the audit still exists and nothing reads it. M2: the Panel's "
            '`unsafe += [f"audit: {f}" ...]` line in panelcast_desk.py became `pass`. M3: '
            '`STYLE_PREFIXES = ("craft:", "repeat:")` became `("",)`, so every finding reads as a style note. M4: the '
            "`out += weekday_mismatches(...)` line in blocking_items was deleted, so the weekday check still exists "
            "and the audit never calls it. Each edit changes the file's length, so a stale __pycache__ entry cannot run the original code."
        ),
        "observed": (
            "2026-10-10. M1 RED, 5 failed / 8 passed: the Week 5 specimen held, the no-audit-on-record hold, the "
            "audit-cannot-run hold, a held week beside an audited one, and the dry-run hold. M2 RED, 1 failed / 12 "
            "passed: test_the_panel_holds_a_desk_episode_the_desk_left_unaudited. M3 RED, 5 failed / 8 passed, "
            "including test_style_notes_never_block_and_every_other_finding_does (M1-M3 observed on the 13-test file). "
            "M4 RED on 2026-10-10, 1 failed / 13 passed: test_a_wrong_dated_weekday_in_the_stored_text_blocks_the_sweep "
            "(before that test existed M4 left every test green). Restored after each; 14 passed."
        ),
        "scope": (
            "Covers the audit's verdict (desk findings minus craft:/repeat:, no desk record, the reader door re-run "
            "on the stored text, dated weekdays) and both call sites: the stale-draft sweep and the Panel's desk "
            "episode. Offline, with the publish side-effects mocked. NOT covered: whether the deployed sweep logs "
            "the token and whether the `chronicle-autopublish-held` alarm fires. That is the post-deploy proof "
            "#4694 closes on. Also not covered: the podcast's legacy (non-desk) writer path, which this gate never "
            "sees."
        ),
        "proved_on": "2026-10-10",
    },
    "guard::deploy/iam_additive_gate.py": {
        "gate_name": "deploy/iam_additive_gate.py",
        "command": (
            "python3 -m pytest tests/test_iam_additive_gate_2834.py -q   # 164 probes, each one a mutation of a "
            "REAL `cdk synth` slice run through the module or its CLI; plus the out-of-band CLI transcript in "
            "`observed`, re-runnable as: python3 deploy/iam_additive_gate.py --synth-dir <slice> --deployed-dir <slice>"
        ),
        "mutation": (
            "Six defects, one at a time, planted into a copy of the committed synth slice "
            "(tests/fixtures/iam_additive_gate/LifePlatformEmail.slice.template.json) with the deployed side held at "
            "the clean original: (A) a new Allow carrying `iam:PassRole` on the CDK cfn-exec role; (B) the review-R1 "
            "shape — a legitimate additive `s3:GetObject config/content_filter.json` grant riding with the function's "
            "`Code.S3Bucket` repointed at `attacker-public-bucket`; (C) the review-R2 shape — `s3:DeleteObject` on "
            "`raw/*`; (D) the review-R3 shape — `ssm:PutParameter` on `/life-platform/remediation-mode`, the "
            "remediation kill-switch; (E) the dead-man — the deployed-side template removed entirely; (F) the "
            "positive control — the 2026-08-14 P1 grant alone, which must still be admitted."
        ),
        "observed": (
            "2026-08-30, watched in both directions. BASELINE (synth == deployed) exit 0, NO-IAM-CHANGE. "
            "(A) exit 1, OWNER-REQUIRED, `forbidden-action:iam:PassRole (matches iam:*)` + "
            "`out-of-namespace-resource:arn:aws:iam::<acct>:role/cdk-hnb659fds-cfn-exec-role-...`. "
            "(B) exit 1, OWNER-REQUIRED, `rides-with-non-iam-change` naming "
            "\"Code.S3Bucket 'attacker-public-bucket' is not this environment's CDK asset bucket "
            "'cdk-hnb659fds-assets-<acct>-us-west-2'\" — this shape was ALLOW-ADDITIVE before review R1. "
            "(C) exit 1, `s3-protected-prefix: … bucket_policy.json Deny 'ProtectDataFromDeployScripts' protects raw/ "
            "against s3:deleteobject*` — ALLOW-ADDITIVE before review R2. "
            "(D) exit 1, `forbidden-action:ssm:PutParameter` — ALLOW-ADDITIVE before review R3. "
            "(E) exit 2, OWNER-REQUIRED, `UNEVALUABLE (fails closed)`. "
            "REVERTED exit 0, NO-IAM-CHANGE. (F) exit 0, ALLOW-ADDITIVE. "
            "The committed suite re-runs every one of these classes: 164 passed."
        ),
        "scope": (
            "This is a verdict on the DECISION, not on the deploy. The gate decides from two JSON templates; whether "
            "CI then applies what it admitted is the ci-cd.yml Deploy job's two #2834 steps, which are census gates of "
            "their own and are UNPROVEN — proving them means watching an approval-gated production deploy fail, which "
            "is not a local mutation. Also out of scope: the `--live` fetch path (an `aws cloudformation get-template` "
            "call; the proof above uses --deployed-dir, the same evaluate_all code path with the fetch stubbed by a "
            "file), and anything the SYNTH itself gets wrong — the gate reads cdk.out, so a defect CDK does not emit "
            "into the template is invisible to it by construction."
        ),
        "proved_on": "2026-08-30",
    },
    # #3515: the "as of" freshness guard sync_site_to_s3.sh runs right after the PII
    # guard. Not a synthetic plant — the mutation IS the real historical defect: a
    # `git archive origin/main@c0122242` snapshot taken before this fix still carried
    # v4_build_evidence.py's 33-day-stale bake (v4_build_evidence.py was never in the
    # deploy path's builder list). Watching the guard fire on the real specimen is a
    # stronger proof than a synthetic one — the exact defect it exists to catch.
    "guard::scripts/check_proof_freshness.py": {
        "gate_name": "scripts/check_proof_freshness.py",
        "command": "python3 scripts/check_proof_freshness.py --root <tree>   # tests/test_check_proof_freshness_3515.py covers it as pure logic",
        "mutation": (
            "a full snapshot of origin/main@c0122242 (git archive, before #3515's fix): "
            "site/data/index.html and site/protocols/index.html both still carry the baked "
            "'as of 2026-08-02' stamp because v4_build_evidence.py was never in "
            "deploy/sync_site_to_s3.sh's builder list."
        ),
        "observed": (
            "MUTATED (--root pointed at the origin/main@c0122242 snapshot): exit 1 — "
            "\"2 stale baked 'as of' stamp(s): site/data/index.html: 'as of 2026-08-02' is "
            "34d old (> 7d) — rebuild before publish; site/protocols/index.html: 'as of "
            "2026-08-02' is 34d old (> 7d) — rebuild before publish\". REVERTED (this "
            'branch, the fix applied): exit 0 — "all baked proof pages carry a fresh '
            "'as of' stamp\". Both watched 2026-09-06. Positive control also carried in "
            "tests/test_check_proof_freshness_3515.py "
            "(test_positive_control_stale_stamp_fails, "
            "test_main_exits_nonzero_on_stale_and_zero_when_clean, 7 cases total)."
        ),
        "scope": (
            "Watches only the six named proof pages' baked 'as of <date>' stamps against a "
            "fixed 7-day ceiling — a staleness class with no 'as of' literal at all (a wrong "
            "number stamped with a fresh date) is invisible to it by construction; that class "
            "is the doc-sync literal gate's job (sync_doc_metadata.py), not this one's."
        ),
        "proved_on": "2026-09-06",
    },
    # #3518: the plan-figure grounding class. Family 2 by NAME (`*_gate.py`) and by the
    # bool-verdict API the classifier saw (`plan_figure_findings` returns the findings the
    # caller HOLDS on). Not a synthetic plant — the mutation IS the live R4 specimen the
    # class exists to catch, and the widened-plan control is what turns the verdict OFF.
    "guard::lambdas/ai/plan_facts_gate.py": {
        "gate_name": "lambdas/ai/plan_facts_gate.py",
        "command": (
            "python3 -m pytest tests/test_plan_facts_gate_3518.py tests/test_grounding_corpus_3614.py -q   # 42 + 24 tests; "
            "the specimen row is tests/grounding_corpus/2026-09-04-physical-8000-steps-shelf-protocol.json"
        ),
        "mutation": (
            "The live 2026-09-04 physical position_summary, verbatim — 'Garmin step data isn't syncing to my dashboard "
            "yet, which blocks meaningful tracking of his 8,000+ steps/day protocol' — graded against the plan block "
            "derived from config/user_goals.json (daily_steps_range [6000, 7000]); then the same sentence pushed through "
            "the REAL coach_state_updater._gate_derived_prose with the regen returning the same condensation; then the "
            "control: the identical specimen against a plan whose range is widened to [6000, 9000]."
        ),
        "observed": (
            "RED: plan_figure_findings returns one `plan_figure_contradiction` (quantity steps, claimed 8000.0, plan "
            "[6000.0, 7000.0]); through _gate_derived_prose the derived set is HELD (derived_prose_held True, "
            "public_summary None) after the one regen fails to remove it. GREEN: the '6,000-step floor' control and the "
            "narrative's own 6,000-7,000 range return []; the widened plan returns [] for the specimen "
            "(test_a_specimen_that_stops_failing_is_visible), so the verdict is the plan's, not the sentence's. "
            "Both files pass on the merged tree: 42 passed + 24 passed."
        ),
        "scope": (
            "FRAMING-SCOPED: only a figure with plan framing (protocol/floor/target/goal/minimum/prescribed/...) in its "
            "own clause is graded, bound to the NEAREST number, so an observation ('walked 4,312 steps') is never a "
            "finding here — the numbers class owns it. The derived-prose seam grades steps and calories ONLY "
            "(DERIVED_PROSE_QUANTITIES): protein/fiber have a second configured source (the profile target the "
            "AUTHORITATIVE FACTS block hands every coach) that seam does not hold; a caller passing `observed` grades "
            "all four. DISARMED (returns [], one WARNING per container) when the plan cannot load from the repo file "
            "or S3 — never a guess. Armed on one surface (coach_state_updater), not registered as a GATE_CLASSES "
            "member in tests/grounding_wiring.py, so the other 31 surfaces are not covered by this verdict."
        ),
        "proved_on": "2026-09-06",
    },
    # #3570: same idiom as check_proof_freshness.py directly above — the mutation is
    # the REAL pre-fix registry (origin/main, before this PR's source_registry.py
    # additions), not a synthetic plant, watched against the actual live bucket.
    # #3830 box 3: retry-before-gate on the canary. The gate whose false NEGATIVE is a
    # fleet rollback, so both directions are proved on the real tree, not monkeypatched.
    "guard::deploy/lib/canary_gate_retry.py": {
        "gate_name": "deploy/lib/canary_gate_retry.py",
        "command": "python3 -m pytest tests/test_canary_gate_retry_3830.py -q   # 15 cases, fully offline (invoke is injected, no AWS)",
        "mutation": (
            "TWO real-tree mutations, each edited in place in the tracked file and then restored. "
            'M1 removed "FAIL" from GATING_VERDICTS in deploy/lib/canary_gate_retry.py — the realistic '
            "drift mode, since a retry wrapper that stops treating FAIL as gating is indistinguishable "
            'from a disabled gate at a glance. M2 reverted the ci-cd.yml "Verify canary" step to the '
            "pre-#3830 single un-retried `smoke_oracle_decision.py /tmp/canary.json` call — the other way "
            "this dies, by the wrapper staying in the tree while nothing calls it."
        ),
        "observed": (
            "M1 MUTATED: 7 failed, 8 passed — the must-fail control "
            "(test_MUST_FAIL_a_persistent_failure_across_every_attempt_STILL_GATES) reds, and so do the "
            "AccessDenied opposite-direction control, the [FAIL]-parametrized case, the stop-at-first-pass "
            "case and the CLI contract. REVERTED: 15 passed. M2 MUTATED: 1 failed "
            "(test_the_ci_workflow_gates_the_canary_THROUGH_this_wrapper, naming the seam), 14 passed. "
            "REVERTED: 15 passed, `git diff --stat` empty. Both watched 2026-09-16. The in-test "
            "monkeypatch control (test_MUTATION_treating_a_gating_verdict_as_non_gating...) is a THIRD, "
            "weaker proof kept because it proves the must-fail control is not passing for the wrong reason."
        ),
        "scope": (
            "It counts oracle verdicts and nothing else — it never reads a check name, a failure message "
            'or an exception class (a test asserts "AccessDenied" does not appear in the source), so the '
            "lane/failure classification stays in lambdas/operational/canary_lanes.py alone per #3830 box 4. "
            "It cannot distinguish a transient from a persistent fault on ONE observation and does not try: "
            "the permissive direction is bought with repetition, so a fault that survives the retry still "
            "gates. It therefore does not protect against a fault that is intermittent on the SAME timescale "
            "as the retry delay — a 50/50 flapping dependency can still pass on the second look. Its live "
            "path is exercised by a real deploy run; the canary was deliberately NOT invoked by hand to "
            "smoke it, because the canary writes a synthetic subscriber row and that residue is what caused "
            "the #2051 rollback."
        ),
        "proved_on": "2026-09-16",
    },
    # #3812: detector C of the closure contract. The mutation is NOT synthetic — it is a
    # LIVE STATE TRANSITION on real data, observed within the same session, which is the
    # strongest form available to a gate that reads git history and the issue tracker.
    "guard::scripts/check_unlinked_closures.py": {
        "gate_name": "scripts/check_unlinked_closures.py",
        "command": (
            "python3 scripts/check_unlinked_closures.py --since 2026-08-01   # live, read-only (git log + gh issue list); "
            "tests/test_unlinked_closures_3812.py covers the pure `evaluate`/`parse_refs` logic offline (20 cases)"
        ),
        "mutation": (
            "the natural experiment, not a plant: the run quoted verbatim in commit 255466389's own message (committed 2026-09-16T03:38:16Z) reported 14 findings "
            "INCLUDING `shipped-unlinked #3642` — commit cf281a65e names `#3642` in its subject with no "
            "closing keyword. #3642 was then verified and CLOSED at 03:42:00Z (GitHub closedAt). The commit, its subject, the "
            "window and the ref are all byte-identical across the two runs; the ONLY variable changed is the "
            "issue's open/closed state."
        ),
        "observed": (
            "BEFORE (03:36Z, #3642 open): `findings=14`, with the line "
            '"shipped-unlinked  #3642  2 merged commit(s) name #3642 in the subject with no closing '
            'keyword, and it is still open". AFTER (03:48:23Z, #3642 closed, same command, same ref '
            "20a597d07, same window): `UNLINKED-CLOSURE VERDICT NONGREEN mode=warn window=origin/main "
            "since 2026-08-01 commits=1694 findings=13 held=4` and `grep '#3642'` returns nothing. "
            "The gate therefore measures OPEN-ness against the merge record, not the presence of a subject "
            "ref — which is precisely the property a static reading of the source cannot establish. "
            "Both watched 2026-09-16. The must-fail control (a planted merge commit naming an open issue IS "
            "reported) and its matched positive control (the same commit with `Fixes #N` goes SILENT) are "
            "carried offline in tests/test_unlinked_closures_3812.py, 20 cases including a MUTATION of the "
            "DISPOSITIONED ledger that surfaces the issue it was hiding."
        ),
        "scope": (
            "Reads commit SUBJECTS only, so a fix whose issue is named solely in the body (`Refs #N`, "
            "`**Epic:** #N`) is invisible BY DESIGN — that is the precision trade recorded in the script "
            "header (43 raw mentions collapse to 20 subject-level ones). It answers 'does this commit claim "
            "to address an open issue', never 'does the defect still reproduce': the finding is a question "
            "for a human and the closure is always a separate, evidenced act. It also cannot see a fix that "
            "names its issue nowhere at all."
        ),
        "proved_on": "2026-09-16",
    },
    "guard::scripts/check_merge_commit_closures.py": {
        "gate_name": "scripts/check_merge_commit_closures.py",
        "command": (
            "python3 scripts/check_merge_commit_closures.py --sha d681aecc6   # live, read-only (git log + gh api); "
            "tests/test_merge_commit_closures_3863.py covers the pure `evaluate`/`closing_set` logic offline (15 cases)"
        ),
        "mutation": (
            "the natural experiment, not a plant — and the strongest available, because the defect this gate "
            "exists for is IN THE REPO'S OWN HISTORY. d681aecc6 is the 2026-09-17 merge that retired "
            "owner-gated issue 3715 from a `--body-file` squash message: its committed closing set is "
            "{3715,3861} while PR 3862's body and GitHub's computed set both read {3861}. No synthetic case "
            "was constructed; the gate was pointed at the real commit."
        ),
        "observed": (
            "ARMED 2026-09-17: the run FAILED that commit — `[FINDING] d681aecc6  PR #3862  "
            "committed={#3715,#3861} declared={#3861}` with `unvalidated-merge-closure: ... closed {#3715}, "
            "which the PR never declared`, and the measured effect line `#3715:closed-by-this-commit`. The "
            "matched NEGATIVE controls are live too: over the same 30-day window 94 of 100 merge commits "
            "carrying a closing set report `ok`, and the offline suite pins the benign cases that must not "
            "red (a declared ref, a merge closing nothing, and the squash `(#PR)` suffix — counting that "
            "last one would make every merge fail). The run also proved the gate's own first cut wrong "
            "twice, which is the control doing its job on its author: the obvious `body|commits|github` "
            "comparison returns ZERO findings on this very commit, and reading only the LAST close event "
            "reported `no-effect` on it because 3715 was reopened ninety seconds later."
        ),
        "scope": (
            "Post-merge and advisory by construction: it reads what landed, so there is nothing left to "
            "block — the blocking half is guard_bash.py refusing a supplied message pre-merge, which cannot "
            "see the web UI or another machine. `declared` is deliberately the PR BODY plus GitHub's "
            "computed set and NOT the branch commits; widening it to the union makes the gate agree with "
            "the 2026-09-17 mistake by construction, which is asserted in both directions offline. It "
            "resolves a commit's PR through GitHub's association rather than the subject's `(#N)`, because "
            "a supplied --subject can write an ISSUE number in that slot (d681aecc6 does). It cannot see a "
            "closure made by hand in the GitHub UI with no commit at all."
        ),
        "proved_on": "2026-09-17",
    },
    "guard::scripts/check_raw_zone_drift.py": {
        "gate_name": "scripts/check_raw_zone_drift.py",
        "command": "python3 scripts/check_raw_zone_drift.py   # live read-only S3 check; tests/test_raw_zone_drift_3570.py covers the pure logic (check_coverage/expand_prefix/prefix_root/known_prefix_roots) offline",
        "mutation": (
            "origin/main@4ba5c490d's lambdas/ingestion/source_registry.py (before this PR's "
            "additions), loaded via `git show` in place of the current module — no apple_health "
            "gz-export unmodeled_legacy, no NON_INGESTION_RAW_PREFIXES entries (labs/inbound_email/"
            "matthew-matthew), and none of the 9 X-9 no-user-segment predecessor generations "
            "(withings/strava/eightsleep/garmin/macrofactor/cgm_readings/state_of_mind/workouts/"
            "health_auto_export) this PR's #3570 fix documents."
        ),
        "observed": (
            "MUTATED (known_prefix_roots() built from the origin/main module, checked against the "
            "SAME live top-level prefix lists this script reads from S3): 14 uncovered — "
            "raw/apple_health, raw/cgm_readings, raw/eightsleep, raw/garmin, raw/health_auto_export, "
            "raw/inbound_email, raw/macrofactor, raw/state_of_mind, raw/strava, raw/workouts, "
            "raw/matthew/apple_health, raw/matthew/inbound_email, raw/matthew/labs, "
            "raw/matthew/matthew — exactly the #3570 finding's own live count (9,634-object "
            "raw/matthew/matthew/** plus the apple_health/labs/inbound_email gaps plus the 9 "
            "previously-undocumented X-9 legacy prefixes the drift check itself surfaced). "
            "REVERTED (this branch, `python3 scripts/check_raw_zone_drift.py`, live, read-only, "
            'against s3://matthew-life-platform): exit 0 — "CLEAN — 16 raw/ prefixes + 17 '
            'raw/matthew/ prefixes all covered." Both watched 2026-09-06.'
        ),
        "scope": (
            "A LIST-only read (ListObjectsV2, Delimiter='/', one level under raw/ and raw/matthew/) "
            "against facets a human still writes — it proves the registry and the bucket agree at "
            "the top level, not that a `raw_layout`'s deeper claim (scheme/filename) matches every "
            "object inside a covered prefix (DIL-028's job, tests/test_dil028_raw_layout_replay.py). "
            "Not wired into CI or the reset pipeline (see the script's own docstring) — an operator "
            "runs it periodically; a new undocumented prefix is caught at the NEXT run, not on write."
        ),
        "proved_on": "2026-09-06",
    },
    "guard::scripts/check_alarm_census.py": {
        "gate_name": "scripts/check_alarm_census.py",
        "command": "python3 scripts/check_alarm_census.py   # live read-only describe_alarms in every stack region; tests/test_alarm_census_5143.py covers the set comparison offline (10 passed)",
        "mutation": (
            "Two defects planted into the live read ONE RUN, in-process, by wrapping `live_alarms` — a never-modelled "
            "name `planted-extra-5143` added to the live set, and the modelled `ai-canary-overall` removed from it — "
            "then `main()` run against the real model and the real live estate."
        ),
        "observed": (
            "2026-10-25: MUTATED exit 1 — `only-live: planted-extra-5143` and `only-model: ai-canary-overall`, "
            "'alarm census: DIFFERENT'. UNMUTATED exit 0 — 'live=144 model=141 accepted-orphans=3 ... CLEAN' "
            "(144 = 141 modelled + the three #2961 console orphans in ACCEPTED_ORPHANS). Re-proved 2026-10-25 after the "
            "owner retired life-platform-cf-auth-errors (#5143): the same in-process mutation reds, and the unmutated run "
            "reads 'live=145 model=143 accepted-orphans=2 ... CLEAN' (145 = 143 modelled + the two remaining #2961 console orphans). The offline "
            "suite adds a same-count-different-names case (a count comparison passes it; the set comparison reds it)."
        ),
        "scope": (
            "Compares alarm NAMES (metric + composite) and their region; does not compare thresholds, actions or "
            "state. The model enumerates only literal-named CDK alarms (its scope_cuts) — a dynamically named alarm "
            "would read only-live. Fail-open UNVERIFIED when a region cannot be read. Wired into the wrap gather "
            "battery (scripts/wrap_gates.py), not CI."
        ),
        "proved_on": "2026-10-25",
    },
    "guard::scripts/check_staged_secrets.py": {
        "gate_name": "scripts/check_staged_secrets.py",
        "command": "python3 -m pytest tests/test_staged_secret_scan_5405.py -q   # gitleaks driven through the runner seam by a stand-in; the binary is not installed on the laptop",
        "mutation": (
            "Four defects planted one at a time into the real script: M1 the wrap's stage list dropped (`if present:` -> `if False:`, "
            "so an UNSTAGED handover edit never reaches the scanner); M2 the verdict ignores findings and the scanner's exit 1; "
            "M3 the absent-binary UNVERIFIED line deleted (the silent pass the issue forbids); M4 GIT_INDEX_FILE dropped so the "
            "leg stages into the REAL index."
        ),
        "observed": (
            "2026-10-26 BASELINE 19 passed. M1 5 failed / 14 passed. M2 2 failed / 17 passed. M3 3 failed / 16 passed. M4 1 failed / 18 passed. "
            "REVERTED (copied back from the pre-mutation backup): 19 passed."
        ),
        "scope": (
            "The tests prove the leg's plumbing (which diff reaches the scanner, the verdict mapping, the loud absent-binary path), "
            "NOT that gitleaks' own generic-api-key rule matches the 4907f0a5a shape: the scanner is a stand-in that reads the same "
            "diff and answers in gitleaks' report format, because the binary is not installed here and the gate may not fetch one. "
            "Absent binary is UNVERIFIED (exit 0) by default, so on a machine without gitleaks this gate judges nothing and says so; "
            "WRAP_REQUIRE_GITLEAKS=1 / --require makes it block. Wired into the wrap VERIFY battery (scripts/wrap_gates.py), not CI."
        ),
        "proved_on": "2026-10-26",
    },
    "guard::scripts/check_deploy_deadman.py": {
        "gate_name": "scripts/check_deploy_deadman.py",
        "command": "python3 -m pytest tests/test_head_coverage_scheduled_consumer_2826.py -k deadman -q   # + the live read-only run below",
        "mutation": (
            "verdict()'s alarm list replaced with `alarms = []` in the REAL tracked file (the "
            "dead-man that never alarms); separately, LIVE and read-only, FLEET_STEP_PREFIX set to a "
            "never-matching string so the fleet-deploy supersession line never stops the walk."
        ),
        "observed": (
            "BASELINE 10 passed. MUTATED (alarms = []): 3 failed / 7 passed — the undeployed-newer-than-"
            "fleet alarm, the unknown-age-is-never-fresh control and the three-way exit contract. "
            "RESTORED (copied back from the pre-mutation backup): 10 passed. LIVE mutation against the "
            "Actions API: exit 1, 10 alarmed rows reaching run 36360079014 (78a1c9c2f, Deploy "
            "cancelled); unmutated: exit 0, the walk stopping at b2f3fbb1b's fleet deploy. "
            "Watched 2026-09-28."
        ),
        "scope": (
            "Job/step conclusions on GitHub only — a deploy made outside CI is invisible to it; the "
            "`--alert` issue/dispatch half is best-effort and monkeypatch-tested only. The CI step that "
            "runs it is its own record, ci::deploy-wedge-watch.yml::watch::6 (step 9 until #4256 box 3 removed the three wedge steps above it)."
        ),
        "proved_on": "2026-09-28",
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# STRUCTURAL_HAND_PROOFS — census family 5 (structural-test) records that don't fit
# `gate_census_mutations.MUTATION_SPECS`' auto-rerunnable harness (which requires a
# brand-new, never-tracked plant file — #2999's `_dirty()` precondition): this gate's
# real assertions read a COMMITTED build artifact (site/sitemap.xml, site/subscribe.html)
# and the LIVE page registry, not "does any new file in the tree carry a defect". Same
# hand-performed-and-watched bar as gate_census.py's own structural PROVEN_CAN_FAIL
# records (e.g. test_fixture_frame_pairing_3222.py) — extracted here only because
# gate_census.py sits at its 1,200-line ceiling (#1665).
# ─────────────────────────────────────────────────────────────────────────────

STRUCTURAL_HAND_PROOFS: dict[str, dict[str, Any]] = {
    # The mobility timer page: unlisted, sends nothing, every cue exists, one wire format with Python (owner, 2026-12-28).
    "structural::test_mobility_timer_page.py": {
        "gate_name": "test_mobility_timer_page.py",
        "command": "python3 -m pytest tests/test_mobility_timer_page.py -q -p no:cacheprovider   # baseline 4 passed",
        "mutation": '`navigator.sendBeacon("/api/x");` appended to the real site/assets/js/mobility_ui.js, restored from a copy.',
        "observed": "MUTATED: 1 failed (test_the_page_sends_nothing_anywhere), 3 passed. REVERTED: 4 passed. Watched 2026-12-28.",
        "scope": (
            "The page's four scripts, its audio files and its QA-manifest exemption. NOT SEEN: a request made by a script "
            "the page does not name today, and what a real phone does with the sound."
        ),
        "proved_on": "2026-12-28",
    },
    # #3548: the a11y ledger's own guard — five source-level checks (the archi-
    # tecture SVG's <title>, cap-h/hb-group heading levels, /subscribe/confirm/'s
    # h1, the 18 tabs.js dx-read hosts, the cycle-comparison table's corner <th>)
    # plus a set-derivation floor. The must-fail proof is the ONE case that has a
    # real historical specimen to revert to: the retired <article data-dx-read>
    # tabpanel host, whose reintroduction is exactly the aria-allowed-role
    # regression the issue reported.
    "structural::test_platform_stats_honesty_3690.py": {
        "gate_name": "test_platform_stats_honesty_3690.py",
        "command": "python3 -m pytest tests/test_platform_stats_honesty_3690.py -q",
        "mutation": (
            "PLATFORM_STATS restored to the three values the site was ACTUALLY serving "
            'in production on 2026-09-07 — `review_grade: "A"`, `active_secrets: 21`, '
            "`site_pages: 77` — against a newest review (2026-09-05, 17 lenses) whose "
            "grades were B+ 9 / B 3 / B- 3 / C+ 2, a page registry of 93 and a model "
            "secrets count of 28. No synthetic fixture: the armed condition is the live "
            "defect this file was written to end."
        ),
        "observed": (
            "MUTATED: 4 of 6 FAILED — test_review_grade_is_the_modal_lens_grade_of_the_"
            "newest_review, test_review_grade_is_a_grade_the_review_actually_awarded "
            "(the blunt one: 'A' is a grade NO lens holds), "
            "test_site_pages_matches_the_single_page_registry, "
            "test_active_secrets_matches_the_system_model. "
            "REVERTED to the corrected values: 6 passed. Both watched 2026-09-07."
        ),
        "scope": (
            "A verdict on three of the six hand-maintained public stats — review_grade, "
            "site_pages, active_secrets — each against a real source (newest "
            "docs/reviews/*_grades_*.json, qa/qa_manifest.MANIFEST, "
            "model/platform_model.json cost_surface.secrets). review_count, "
            "board_technical and board_product are deliberately NOT covered: nothing in "
            "the repo enumerates reviews and the board rosters' live source is an S3 "
            "config, so a check over them would report green about a number it had not "
            "verified. That gap is named in the test module's own docstring and asserted "
            "by test_the_unchecked_fields_are_named_rather_than_forgotten, so it cannot "
            "be quietly forgotten. Says nothing about whether the deployed site-api has "
            "been redeployed with the corrected literals — that is a post-merge live check."
        ),
        "proved_on": "2026-09-07",
    },
    # #3784: the bundle-boot PIL baseline's derivation guard. Both mutations are the
    # REAL failure modes, one of which had already happened: M1 is the exact state of
    # main that blocked #3737's deploy, M2 is the dumping-ground the file's own note
    # forbids. No synthetic fixture in either.
    "structural::test_bundle_boot_pil_baseline_3784.py": {
        "gate_name": "test_bundle_boot_pil_baseline_3784.py",
        "command": (
            "python3 -m pytest tests/test_bundle_boot_pil_baseline_3784.py tests/test_bundle_boot_wiring_2632.py -q"
            "   # 15 tests; baseline 15 passed"
        ),
        "mutation": (
            "M1: `deploy/bundle_boot_baseline.json` reverted to its pre-#3780 four entries — the literal state of "
            "main on 2026-09-14, under which the fleet-deploy bundle probe reported three NEW import failures and "
            "FAILED the Deploy job for #3737, a PR that touched none of those files. "
            "M2: a fabricated entry for `web.site_api_lambda` — a module that imports cleanly without Pillow — "
            "parked in the file with the PIL error string. That is the dumping-ground the file's own `_note` "
            "forbids and the #2632 outage class: a real bundle-shape failure suppressed by name."
        ),
        "observed": (
            "M1 RED (1 failed, 14 passed): test_the_baseline_is_exactly_the_pil_closure, naming the three missing "
            "modules (web.recap_canvas, web.recap_charts, web.recap_layouts) in its message. Note what did NOT "
            "red: the four negative controls on the closure itself still pass, so the failure is located in the "
            "FILE rather than in the derivation. "
            "M2 RED (2 failed, 13 passed): the same test from the other direction (`extra`), plus "
            "test_bundle_boot_wiring_2632.py::test_baseline_holds_only_probe_environment_gaps — which is the "
            "anti-parking control that replaced that file's `len(entries) <= 6` cap, so M2 also proves the cap's "
            "removal did not cost the property the cap was there for. "
            "Restored between each; 15 passed again after the second. Both watched 2026-09-14."
        ),
        "scope": (
            "Covers the BASELINE's agreement with the source: every module-scope PIL importer is in the file and "
            "nothing else is. The closure carries its own three negative controls — the known direct importers "
            "are found, a first-party hop is followed (`recap_layouts` never says PIL, it says "
            "`from web import card_engine`), and a FUNCTION-LOCAL PIL import is NOT counted "
            "(`reading.cover_placeholder`), because a closure that over-reached would baseline a healthy module "
            "and hide its future failure. "
            "Does NOT cover the probe itself — that `verify_bundle_boot.py` actually imports every module out of "
            "a staged bundle is `tests/test_bundle_boot_wiring_2632.py`'s verdict and the deploy job's own "
            "Bundle-boot gate step. This file only asserts that the suppression list it is handed is honest. "
            "Offline: a pure AST walk over `lambdas/`, so it runs identically with or without Pillow installed — "
            "which matters, because the workstation HAS Pillow and the deploy runner does not."
        ),
        "proved_on": "2026-09-14",
    },
    # #3749: the coach line's guard. Both mutations are REAL historical defects from the
    # session that wrote it, not synthetic plants — M1 is the bug that shipped and was
    # caught by rendering against live data, M2 is the wrong read seam the plan itself
    # recommended before the audience registers were checked.
    # #3514: the write-time provenance gate. The mutation is not synthetic — it is the
    # EXACT code that was live on main, and the 22 rows it produced were measured on the
    # real table the same day (deploy/reconcile_provenance_2026_09.py --only 3514).
    "structural::test_phase_provenance_3514.py": {
        "gate_name": "test_phase_provenance_3514.py",
        "command": "python3 -m pytest tests/test_phase_provenance_3514.py -q   # 24 tests; baseline 24 passed",
        "mutation": (
            "`lambdas/coach/coach_state_updater._put_item` reverted to the shipped pre-#3514 line — "
            "`{**experiment_stamp(), **item}` with the matching import — i.e. the literal state of main at "
            "4b115435e, under which 7 COACH#*/RELATIONSHIP#state singletons and 15 CHAT# rows were carrying "
            "phase=experiment / cycle=17 on partitions ADR-153 makes CROSS_PHASE. Real tree, not a fixture; the "
            "file's md5 was read before (7e1384ca61d33ea858f0df402fea6021) and after "
            "(19451a964cc5d29e2a1ece8257f3302d) and asserted DIFFERENT before the verdict was read, because a "
            "macOS `sed -i ''` exits 0 on a no-match and a silently no-op control reports the guard working."
        ),
        "observed": (
            "MUTATED: 5 failed, 19 passed — and the two legs failed independently, which is the point. "
            "BEHAVIOURAL (3): test_the_real_writers_put_no_provenance_on_a_cross_phase_row reds once per "
            "CROSS_PHASE sk (RELATIONSHIP#state, CHAT#<date>#<id>, CHAT#summary#<date>), each driven end to end "
            "through the SHIPPED helper against a recording table, not a re-implementation of it. "
            "AST (2): test_every_ungated_stamp_call_is_a_registered_exemption names the reverted module as an "
            "unregistered direct caller, and test_the_ast_enumeration_is_not_vacuous reds on the Set drifting "
            "from its exemption registry. Restored (md5 back to 7e1384ca…); 24 passed. Watched 2026-09-18."
        ),
        "scope": (
            "Covers BOTH directions of the stamp decision, deliberately: that a CROSS_PHASE row gets no "
            "provenance, AND — test_an_experiment_scoped_row_STILL_gets_one — that an EXPERIMENT_SCOPED row "
            "still does. Without that second half a gate returning {} for everything would pass every "
            "assertion here while silently creating the #3513 defect, where an unstamped scoped row satisfies "
            "PHASE_FILTER_EXPRESSION forever and is served as current. "
            "Does NOT cover the LIVE rows: the 22 already-stamped rows are the reconcile's job "
            "(deploy/reconcile_provenance_2026_09.py --only 3514), and this file is why that reconcile holds — "
            "all 22 were classed `writer-restamped`, so a data fix without the writer fix reverts within a day. "
            "Does NOT cover the two registered exemptions' claim that SOURCE#achievements / "
            "SOURCE#milestone_ledger hold no CROSS_PHASE sk class; that is phase_taxonomy's classification and "
            "is graded by the totality census (experiment.pk_census), nightly and at every reset."
        ),
        "proved_on": "2026-09-18",
    },
    "structural::test_recap_coach_line_3749.py": {
        "gate_name": "test_recap_coach_line_3749.py",
        "command": "python3 -m pytest tests/test_recap_coach_line_3749.py -q   # 51 tests; baseline 51 passed",
        "mutation": (
            "M1: `_coach_line` moved back to its original position — called last in every layout, after the "
            "fact footer. It drops itself below FLOOR_Y rather than overprint the footer band, so on a dense "
            "day the quote is selected, screened, stored in the picker record, put in the caption and drawn "
            "NOWHERE. This is the defect as shipped; it was found by rendering a card against live DynamoDB, "
            "and the first version of this test passed against it. "
            "M2: the read seam swapped from `audience_guard.public_blurb` to "
            "`coach_derived_prose.served_summary`, whose preference list ends at the coach's full `content`. "
            "That is the owner's register — second person, written TO Matthew — on a public Instagram card, "
            "the #2972 defect. Not a hypothetical: `served_summary` is the helper the implementation plan "
            "named, and the swap is one identifier."
        ),
        "observed": (
            "M1 RED (1 failed, 50 passed): test_every_layout_DRAWS_the_line_on_a_real_day[dense-session] — and "
            "ONLY that case, which is the point. The three sparse-fixture parametrisations and the other three "
            "layouts still pass, because on those the quote does fit. A byte-comparison test passed on all "
            "eight; counting lit pixels against a fixture built from a real logged day is what separates 'the "
            "quote is on the card' from 'the quote was computed and silently dropped'. "
            "M2 RED (9 failed, 42 passed): test_a_public_summary_becomes_the_line_and_names_its_record, all "
            "three owner-register parametrisations (observatory_summary, key_recommendation, content), "
            "test_a_held_condensation_leaves_the_card_silent, test_one_broken_coach_does_not_hide_a_line_from_"
            "another, and the three beat-ordering cases. "
            "Restored between each; 51 passed again after the second. Both watched 2026-09-14."
        ),
        "scope": (
            "Covers SELECTION — that the line is a verbatim contiguous prefix of a coach's `public_summary`, "
            "that no owner-register field can ever substitute for it, that absence stays absent, that the "
            "record id travels, and that a failed READ is reported as `unreadable` rather than as a quiet day "
            "(the #3768 shape, asserted before it can bite: this queries COACH#* partitions the recap role can "
            "read only because its DynamoDB grant carries no LeadingKeys condition). "
            "Does NOT cover the privacy screening of the selected line — that is `recap_gate`'s step 4 and has "
            "its own verdict under guard::lambdas/content/recap_gate.py, whose M4/M5 are that step. The split "
            "is deliberate: this file would pass a well-formed sentence from the wrong audience exactly as "
            "cleanly as the right one if the seam were not asserted here, and the gate would screen it exactly "
            "as cleanly either way. "
            "Offline: DynamoDB is a hand-written FakeTable that reads the real boto3 condition objects, and "
            "the renders are real Pillow output — so this is the family-5 hand-performed bar, not a live CI "
            "observation."
        ),
        "proved_on": "2026-09-14",
    },
    "structural::test_a11y_ledger_3548.py": {
        "gate_name": "test_a11y_ledger_3548.py",
        "command": "python3 -m pytest tests/test_a11y_ledger_3548.py -q",
        "mutation": (
            'site/coaching/read/index.html\'s `<div class="dx-read" data-dx-read>` '
            'reverted in place to the pre-#3548 `<article class="dx-read" '
            'data-dx-read>` — the exact tag tabs.js::markActiveTab\'s role="tabpanel" '
            "override is illegal on (aria-allowed-role), and the shape all 18 "
            "dx-read hosts carried before this PR."
        ),
        "observed": (
            "MUTATED: 1 of 11 FAILED — test_no_dx_read_panel_is_an_article: "
            '"found <article data-dx-read> (should be <div>): '
            '[.../site/coaching/read/index.html]". REVERTED: 11 passed. '
            "Both watched 2026-09-07."
        ),
        "scope": (
            "Proves the os.walk sweep (test_no_dx_read_panel_is_an_article) and, by "
            "the same population, test_dx_read_div_count_matches_the_known_seventeen_"
            "plus_home's floor. The other four checks in this file (svg <title>, "
            "cap-h/hb-group heading level, /subscribe/confirm/'s h1, the empty "
            "corner <th>) are each pinned by their own negative-control test in the "
            "same file (see the test docstrings) but do not have a real pre-fix "
            "tree snapshot to revert to the way the dx-read/article shape does — "
            "this record proves the file CAN fail, not that every one of its five "
            "checks has been watched against history."
        ),
        "proved_on": "2026-09-07",
    },
    "structural::test_bundle_zip_reproducible_3625.py": {
        "gate_name": "test_bundle_zip_reproducible_3625.py",
        "command": "python3 -B -m pytest tests/test_bundle_zip_reproducible_3625.py -q -p no:cacheprovider",
        "mutation": (
            "in deploy/build_bundle.zip_dir, the fixed-timestamp ZipInfo/writestr path replaced by the "
            "pre-fix `zf.write(full, arcname)` (which stamps each entry with the file's mtime) — the "
            "exact code the fix removed, restored verbatim."
        ),
        "observed": (
            "MUTATED: 2 failed, 1 passed — test_the_same_tree_zips_to_identical_bytes reds (the "
            "mtime-shifted rebuild hashes differently) and test_entries_are_sorted_dated_1980_and_carry_no_bytecode "
            "reds on the entry date_time; the one-byte-change positive control still passes. RESTORED: 3 passed; "
            "deploy/build_bundle.py md5-identical to the pre-mutation copy."
        ),
        "scope": (
            "the reproducibility invariant of the ONE deploy bundle (#781): identical staged tree → identical "
            "zip bytes, so a post-deploy `cdk diff` on an unchanged tree shows zero Code.S3Key changes."
        ),
        "proved_on": "2026-09-20",
    },
    "structural::test_deploy_does_not_import_tests_4270.py": {
        "gate_name": "test_deploy_does_not_import_tests_4270.py",
        "command": "python3 -B -m pytest tests/test_deploy_does_not_import_tests_4270.py -q -p no:cacheprovider   # baseline 6 passed",
        "mutation": (
            "in _tracked(), the `git ls-files -z` enumeration replaced by a filesystem walk "
            "(`root.rglob('*')`) - the pre-#4846 shape that read gitignored cdk/cdk.out build output."
        ),
        "observed": (
            "MUTATED: 1 failed, 5 passed - test_guard_judges_tracked_tree_only_4846 reds (the planted "
            "cdk/cdk.out/bedrock_client.py naming the tests/visual_qa.py shim is reported as a hit). "
            "RESTORED: 6 passed."
        ),
        "scope": (
            "which files the #4270 import guard judges: tracked files only, so a local cdk synth/bundle "
            "cannot turn the guard red (#4846); the old glob and the new filter enumerate the same 692 files."
        ),
        "proved_on": "2026-10-12",
    },
    "qa::lambdas/operational/qa_smoke_lambda.py::check_orphan_routine_drafts": {
        "gate_name": "check_orphan_routine_drafts",
        "command": "python3 -B -m pytest tests/test_orphan_routine_drafts_3772.py -q -p no:cacheprovider",
        "mutation": (
            "in qa_smoke_lambda.check_orphan_routine_drafts, the `if stale:` branch inverted so a "
            "non-empty stale-draft list returns the ok line — the silent-pass shape."
        ),
        "observed": (
            "MUTATED: test_the_nightly_warns_by_name_and_is_ok_at_zero FAILED (passed is True where None/WARN "
            "was required, and the specimen id is absent from the message). RESTORED: 3 passed. The two "
            "positive controls (a planted 12-day-old draft → WARN naming it; an empty list → PASS) were both "
            "exercised in the same run."
        ),
        "scope": (
            "the nightly count of routine drafts older than 7 days (the #3765 soft-timeout orphans) — a "
            "bounded index Query over the routine date index, reported by id; the archive/commit is the owner's."
        ),
        "proved_on": "2026-09-20",
    },
    # #3621 box 5: the PROTOCOL# write contract. Three mutations, each a REAL state rather
    # than a synthetic plant — the softened predicate that was the obvious alternative
    # design, a catalogue entry without the field, and the pre-#3621 shell writer restored
    # verbatim from origin/main.
    "structural::test_protocol_lever_contract_3621.py": {
        "gate_name": "test_protocol_lever_contract_3621.py",
        "command": "python3 -B -m pytest tests/test_protocol_lever_contract_3621.py -q -p no:cacheprovider   # 27 tests, baseline 27 passed",
        "mutation": (
            "Three defects planted ONE AT A TIME in the real tracked files, each reverted with `git checkout --` "
            "and re-run green before the next (the pycache purged and `-B` used throughout, per the #3599 trap). "
            "M1 — `spawned_by_problem` softened to a truthiness check: the two shape clauses "
            "(`== PRE_PLATFORM` / `HYPOTHESIS_SK.match`) deleted so any non-empty string passes, which is exactly "
            "the design that would let `origin`'s prose citation stand in for a linkage. "
            "M2 — `spawned_by` removed from the FIRST entry of site/config/protocols.json, i.e. the catalogue door "
            "the /api/protocols S3 fallback serves. "
            "M3 — deploy/seed_protocols_to_dynamodb.sh restored byte-for-byte from origin/main "
            "(`git show origin/main:…`), which is the inline `python3 -c` heredoc with its own `table.put_item` — "
            "a second writer, and a real historical state rather than an invented one."
        ),
        "observed": (
            "2026-09-20, watched one at a time. BASELINE 27 passed, exit 0. "
            "M1 RED (4 failed, 23 passed) — test_every_unlinked_shape_is_refused[Published literature (Walker, 2017)], "
            "…[hypothesis-4], test_the_literature_label_is_accepted_at_its_exact_spelling_only, and the in-test "
            "control test_mutation_control_a_truthiness_check_admits_a_prose_citation. "
            "M2 RED (5 failed, 22 passed) — test_every_catalogue_lever_carries_a_valid_spawned_by, "
            "test_the_catalogue_and_the_writer_are_graded_by_the_same_predicate, "
            "test_the_catalogue_keeps_origin_as_its_own_field, the dry-run-over-the-real-catalogue leg of "
            "test_the_seeder_is_dry_run_by_default_and_never_imports_boto3_to_print (the seeder REFUSED the batch, "
            "which is the behaviour under test), and the in-test control for the catalogue leg. "
            "M3 RED (1 failed, 26 passed) — test_the_shell_entrypoint_delegates_rather_than_carrying_its_own_writer, "
            "and only that one, which is the right blast radius for a clause about the shell entrypoint. "
            "RESTORED after each: 27 passed, exit 0. "
            "RE-RUN in full after `is_valid_spawned_by` was deleted (#3538's every-bundle dead-def gate) and "
            "`audit_catalog` was wired into the seeder's `build_items` as the batch verdict: identical counts, "
            "4 / 5 / 1, baseline and restore 27 passed — so the record dates the code that ships, not an earlier revision."
        ),
        "scope": (
            "Covers the write path and the catalogue: no PROTOCOL# item can be built without an admissible "
            "`spawned_by`, the only two modules in lambdas/deploy/mcp that mention PROTOCOL# and call put_item are "
            "the chokepoint and its seeder, and every entry in site/config/protocols.json carries the field. What "
            "it does NOT prove: (a) that the LIVE partition satisfies it — the nine live PROTOCOL# rows are "
            "tombstone=true/cycle=5 archives of the 2026-07-13 reset and are deliberately NOT re-put, so the "
            "contract binds the next write and the first live proof is the next seed; (b) that `spawned_by` is "
            "RESOLVABLE — a `HYPOTHESIS#…` value is shape-checked, not looked up, because CI has no table (the "
            "sk's existence is a live check, named in the module docstring); (c) anything about a lever written "
            "by a future Lambda that bypasses the chokepoint at runtime — the sweep is repo-shape and sees source, "
            "not calls."
        ),
        "proved_on": "2026-09-20",
    },
    "structural::test_v4_build_sitemap_3567.py": {
        "gate_name": "test_v4_build_sitemap_3567.py",
        "command": "python3 -m pytest tests/test_v4_build_sitemap_3567.py -q -p no:cacheprovider",
        "mutation": (
            "the gate's own test file, copied into a `git archive origin/main@c0122242` "
            "snapshot (before #3567's fix) and run there against the OLD "
            "scripts/v4_build_sitemap.py + the OLD site/sitemap.xml + site/subscribe.html — "
            "the real pre-fix specimens, not a synthetic plant."
        ),
        "observed": (
            "MUTATED (origin/main@c0122242 snapshot): 5 of 6 FAILED. Two AttributeErrors "
            "(`module 'v4_build_sitemap' has no attribute 'registry_urls'` / "
            "`'file_for_path'` — the old module lacks the registry-derivation functions "
            "entirely) and, functionally, "
            "test_real_repo_sitemap_has_no_dead_fragment_or_duplicate_subscribe_url FAILED "
            "with 'the dead extensionless fragment URL is back' "
            "(https://averagejoematt.com/journal/essays/org-chart-of-one/body present in "
            "the OLD sitemap.xml), and "
            "test_real_repo_subscribe_html_stub_is_noindex_with_a_matching_canonical FAILED "
            "on the OLD subscribe.html (no noindex). REVERTED (this branch, the fix "
            "applied): 6 passed. Both watched 2026-09-06."
        ),
        "scope": (
            "Three of its six cases (the tmp_path-fixtured registry-derivation tests) are "
            "pure-logic and were unaffected by the tree snapshot either way; only the three "
            "real-repo cases are what this mutation proves. `test_every_indexable_registry_"
            "page_has_a_self_matching_canonical` reads the LIVE `qa_manifest.MANIFEST`, so it "
            "proves canonical presence/agreement only for pages the registry already knows "
            "about — a wholly new, unregistered page is outside its reach by the same "
            "registry-scoping #3567 itself argues for."
        ),
        "proved_on": "2026-09-06",
    },
    # #3528: the git-push-caller enumeration. Arrives proven by a real mutation of the one
    # live link it guards (agent_commit.sh -> direct_push_gate.py -> ci_gate_commands), plus
    # its own planted-pusher negative controls, which run on every invocation.
    "structural::test_ci_stand_ins_derive.py": {
        "gate_name": "test_ci_stand_ins_derive.py",
        "command": (
            "python3 -m pytest tests/test_ci_stand_ins_derive.py -q -p no:cacheprovider " "-k 'imports_ci_gate_commands or derives_through'"
        ),
        "mutation": (
            "deploy/direct_push_gate.py's `from ci_gate_commands import DOCS_CI_WORKFLOW, ci_gate_commands, "
            "glob_matches` rewritten to import only DOCS_CI_WORKFLOW + glob_matches (and bind "
            "`ci_gate_commands = None`), i.e. the direct-push stand-in stops deriving from the workflow — "
            "the exact shape of a pusher that hand-types its gate list."
        ),
        "observed": (
            "MUTATED: 2 failed — test_every_git_push_caller_imports_ci_gate_commands with "
            "\"['deploy/agent_commit.sh'] run `git push` without deriving a CI stand-in from "
            'ci_gate_commands(workflow) (#3528)", and test_agent_commit_derives_through_the_direct_push_gate '
            "(derives_its_stand_in(..., 'deploy/agent_commit.sh') is False). REVERTED: 2 passed. Both "
            "watched 2026-09-23. The file's two NEGATIVE_CONTROL tests (a planted .py and a planted .sh "
            "pusher with a hand-typed gate list, each named by undeclared_pushers) re-prove the "
            "detector on every run."
        ),
        "scope": (
            "Detection is textual/AST: a push reached indirectly (a shell variable holding `git`, "
            "`bash -c` strings, `gh api .../git/refs`, a composite action) is not seen, and only "
            "scripts/ + deploy/ are scanned (the ci-cd.yml reconcile job pushes from YAML). A .sh "
            "pusher counts as deriving when it references ANY .py that imports ci_gate_commands."
        ),
        "proved_on": "2026-09-23",
    },
    # #3528: the direct-push landing path. Its two modules and the enumeration test's exemption
    # registry entered the census once committed (they were untracked on the first census run, so
    # only the structural test showed then — the reset stand-in's own pytest leg, run in a throwaway
    # clone, is what surfaced these four). Each is proven by a watched mutation.
    "guard::deploy/direct_push_gate.py": {
        "gate_name": "deploy/direct_push_gate.py",
        "command": (
            "python3 -m pytest tests/test_agent_commit_push_3528.py tests/test_ci_stand_ins_derive.py -q "
            "-p no:cacheprovider -k 'refused_naming_the_path or test_classification'"
        ),
        "mutation": (
            "classify()'s `(docs if any(glob_matches(g, p) for g in DOCS_CLASS) else code).append(p)` replaced "
            "by `docs.append(p)` — every path ruled docs-class, i.e. the refusal can never fire."
        ),
        "observed": (
            "MUTATED: 9 failed, 5 passed — test_a_code_push_to_main_is_refused_naming_the_path (the real "
            "agent_commit.sh --push against a fixture repo + local bare origin) and the 8 code-class "
            "test_classification cases. REVERTED: 14 passed. Both watched 2026-09-23. Live, in a throwaway "
            "clone of this branch with a local bare origin: a one-line lambdas/common/constants.py change "
            "via `agent_commit.sh --push` on main exited 1 naming the path; the same change on a branch pushed."
        ),
        "scope": (
            "Client-side only: a bare `git push origin main` is not routed through it (ADR-148's bypass actor is "
            "the owner's account). The docs-only stand-in is a superset of Docs CI, not of CI/CD's Unit Tests."
        ),
        "proved_on": "2026-09-23",
    },
    "guard::scripts/ci_gate_commands.py": {
        "gate_name": "scripts/ci_gate_commands.py",
        "command": (
            "python3 -m pytest tests/test_ci_stand_ins_derive.py tests/test_restart_verify_gates_3477.py -q " "-p no:cacheprovider -k empty"
        ),
        "mutation": "ci_gate_commands()'s `if not cmds: raise RuntimeError(...ZERO gates...)` changed to `if False:`.",
        "observed": (
            "MUTATED: 2 failed, 3 passed — test_the_derivation_raises_on_an_empty_or_missing_workflow and "
            "test_restart_verify_gates_3477::test_an_empty_derivation_raises_rather_than_reporting_a_clean_sweep "
            "(the delegate inherits the dead-man). REVERTED: 5 passed. Both watched 2026-09-23."
        ),
        "scope": (
            "The line parser sees single-line `run: python3 …` steps only; `run: |` blocks are enumerated by "
            "multiline_python_steps() and must be declared by the consumer (MULTILINE_RUN_EXEMPT)."
        ),
        "proved_on": "2026-09-23",
    },
    "registry::tests/test_ci_stand_ins_derive.py::PUSHER_EXEMPT::deploy/merge_train.sh": {
        "gate_name": "PUSHER_EXEMPT[deploy/merge_train.sh]",
        "command": "python3 -m pytest tests/test_ci_stand_ins_derive.py -q -p no:cacheprovider -k imports_ci_gate_commands",
        "mutation": "the `deploy/merge_train.sh` entry deleted from PUSHER_EXEMPT (the leased PR-branch force-push).",
        "observed": (
            "MUTATED: 1 failed — test_every_git_push_caller_imports_ci_gate_commands: \"['deploy/merge_train.sh'] run `git push` "
            'without deriving a CI stand-in from ci_gate_commands(workflow) (#3528)". REVERTED: 30 passed. Both '
            "watched 2026-09-23. test_every_exemption_is_a_live_pusher_that_never_targets_main is the stale-entry "
            "direction (an exemption for a file that stopped pushing reds)."
        ),
        "scope": (
            "The never-main half is a textual check (no `refs/heads/main`, `:main` or `origin main` in the file); "
            "a push target assembled at runtime from a variable is not seen."
        ),
        "proved_on": "2026-09-23",
    },
    "registry::tests/test_ci_stand_ins_derive.py::PUSHER_EXEMPT::scripts/archive_handover.py": {
        "gate_name": "PUSHER_EXEMPT[scripts/archive_handover.py]",
        "command": "python3 -m pytest tests/test_ci_stand_ins_derive.py -q -p no:cacheprovider -k imports_ci_gate_commands",
        "mutation": "the `scripts/archive_handover.py` entry deleted from PUSHER_EXEMPT (the session-archive branch push).",
        "observed": (
            "MUTATED: 1 failed — test_every_git_push_caller_imports_ci_gate_commands: \"['scripts/archive_handover.py'] run `git push` "
            'without deriving a CI stand-in from ci_gate_commands(workflow) (#3528)". REVERTED: 30 passed. Both '
            "watched 2026-09-23. test_every_exemption_is_a_live_pusher_that_never_targets_main is the stale-entry "
            "direction (an exemption for a file that stopped pushing reds)."
        ),
        "scope": (
            "The never-main half is a textual check (no `refs/heads/main`, `:main` or `origin main` in the file); "
            "a push target assembled at runtime from a variable is not seen."
        ),
        "proved_on": "2026-09-23",
    },
    # #3804: the guard entered the census the moment it was committed (639 -> 640, both
    # `discover_gate_census_count()` and a bare `scripts/gate_census.py` run — confirmed
    # to be the SAME derivation, not two disagreeing ones; see the PR thread). The
    # mutation below is not synthetic decoration: it is the actual defect this guard's
    # own must-fail unit test models, run for real against the real doc it guards, and
    # it FOUND a real bug in the checker's first cut (a too-coarse paragraph split that
    # let one bullet's "never" satisfy a completely different bullet's missing
    # prohibition) before this proof could be honestly recorded.
    "guard::scripts/check_repo_level_git_ops.py": {
        "gate_name": "scripts/check_repo_level_git_ops.py",
        "command": "python3 -m pytest tests/test_repo_level_git_ops_3804.py -q   # 20 tests; baseline 20 passed",
        "mutation": (
            "The real prohibition sentence in .claude/agents/worktree-implementer.md's item "
            "3b was softened from 'Never run `git stash` (or `stash pop`/`stash apply`) in a "
            "lane.' to '`git stash` (or `stash pop`/`stash apply`) is handy for parking work "
            "in a lane.' — the reason sentence right after it (refs/stash is a "
            "repository-level ref...) was left untouched, which is the realistic drift mode: "
            "a later doc edit keeps the explanation and quietly drops the rule."
        ),
        "observed": (
            "PRE-FIX (the checker's first cut, paragraph = blank-line-delimited blocks only): "
            "GREEN — `python3 scripts/check_repo_level_git_ops.py` printed 'OK' and exit 0 "
            "even with the prohibition removed, because items 1-3b share one blank-line block "
            "with no separating blank lines, so item 1's unrelated 'Never `cd` into the main "
            "checkout' satisfied the prohibition-marker check for the stash item too — a real "
            "false negative, not a hypothetical one. Checker fixed same-session to also split "
            "on numbered-list-item boundaries (`_LIST_ITEM_START`). "
            "POST-FIX, MUTATED: `python3 -m pytest tests/test_repo_level_git_ops_3804.py -q` -> "
            "'2 failed, 18 passed' (test_live_lane_docs_pass_the_guard, "
            "test_main_exits_zero_against_real_docs); `python3 scripts/check_repo_level_git_ops.py` "
            "-> exit 1, 'check_repo_level_git_ops: FAIL - stash: .../worktree-implementer.md "
            "mentions git stash / stash pop / stash apply but no single paragraph states BOTH "
            "the prohibition ... AND the reason'. REVERTED (`git checkout -- "
            ".claude/agents/worktree-implementer.md`, diffed empty against the committed file "
            "first): `20 passed`; CLI -> exit 0, 'OK — 6 repository-level git operations "
            "enumerated'. Both watched 2026-09-14."
        ),
        "scope": (
            "Proximity is paragraph/list-item level, not sentence level: two unrelated rules "
            "sharing one numbered item would still cross-satisfy each other. Only the two lane "
            "docs named in LANE_DOC_PATHS are read — a THIRD place stating a rule (e.g. "
            "CLAUDE.md prose) is invisible to this guard by construction. `lane_worktree.py`'s "
            "creation-time PROHIBITION_BANNER is a separate surface, covered by its own test "
            "(tests/test_worktree_reaper.py), not by this guard."
        ),
        "proved_on": "2026-09-14",
    },
}

# ── #3529/#3534: the reset sweep's two declared-exemption registries ──────────────────
# Both entered the inventory 2026-09-05 with the one derivation that closed #3529/#3531/#3534,
# and both arrive with a verdict rather than joining the unproven pile: each is a DECLARED
# EXCEPTION to a rule, and an exception nobody has watched failing is indistinguishable from
# a rule that was never enforced.
GUARD_PROOFS.update(
    {
        "registry::deploy/restart_verify_gates.py::MULTILINE_RUN_EXEMPT::Install census dependency (PyYAML)": {
            "gate_name": "MULTILINE_RUN_EXEMPT[Install census dependency (PyYAML)]",
            "command": (
                "cp .github/workflows/docs-ci.yml /tmp/nc/docs-ci.yml; "
                "printf '      - name: A thirteenth gate hiding in a block scalar\\n        if: always()\\n"
                "        run: |\\n          python3 scripts/check_doc_links.py\\n' >> /tmp/nc/docs-ci.yml; "
                "python3 -c \"import sys,pathlib; sys.path.insert(0,'deploy'); import restart_verify_gates as r; "
                "r.WORKFLOW=pathlib.Path('/tmp/nc/docs-ci.yml'); sys.argv=['x','--skip-js','--skip-pytest']; "
                "print('EXIT', r.main())\""
            ),
            "mutation": (
                "appended a REAL gate (`python3 scripts/check_doc_links.py`) to a scratch copy of the live "
                "docs-ci.yml in `run: |` block-scalar form — the one shape the sweep's line parser cannot see, "
                "and therefore the one shape that would be derived silently as nothing."
            ),
            "observed": (
                "ARMED: exit 2, `UNEVALUABLE (not a pass): docs-ci.yml has \\`run: |\\` step(s) invoking python3 "
                "that this sweep cannot derive: · A thirteenth gate hiding in a block scalar`. Unmutated control "
                "on the same scratch copy: exit 0, the exempted PyYAML bootstrap NOT reported. Both directions "
                "watched 2026-09-05."
            ),
            "scope": (
                "Detection is textual: a python3 invocation reached indirectly (a shell variable, a `bash -c`, a "
                "composite action) is not seen. The exemption itself is name-keyed, so a step RENAME would strand "
                "it — `test_multiline_exemptions_still_name_live_workflow_steps` is the guard for that, and it is "
                "a static assertion, not a mutation proof."
            ),
            "proved_on": "2026-09-05",
        },
        "registry::deploy/restart_verify_gates.py::MUTATING_GATES::scripts/skill_lint.py --self-test": {
            "gate_name": "MUTATING_GATES[scripts/skill_lint.py --self-test]",
            "command": (
                "python3 -m pytest tests/test_restart_verify_gates_3477.py -q -k "
                "'read_only_by_effect or CAUGHT_by_effect or DOES_NOT_RESTORE'"
            ),
            "mutation": (
                "two, because the entry has two failure directions. (A) a fixture gate OUTSIDE the exemption that "
                "creates a file inside the repo — the read-only-by-EFFECT measurement must catch it. (B) a fixture "
                "gate INSIDE the exemption that writes and never restores — the exemption's own restoration "
                "assertion must catch that. (B) is the direction that matters: `skill_lint.py --self-test` restores "
                "its victim on a good day, so without (B) the entry would be a declaration with no teeth."
            ),
            "observed": (
                "ARMED (A): exit 1, `READ-ONLY VIOLATION` + `MUTATED the working tree`. ARMED (B): exit 1, "
                "`DID NOT RESTORE THE TREE`. CONTROL: the same sweep over a no-op fixture gate exits 0 with "
                "`git status --porcelain` byte-identical before and after. Live full sweep 2026-09-05 ran the real "
                "`scripts/skill_lint.py --self-test` LAST and reported no restoration failure."
            ),
            "scope": (
                "The measurement is `git status --porcelain` on the repo root, so a gate that writes OUTSIDE the "
                "repo, or writes and restores within one gate's own runtime, is invisible to it. It also does not "
                "cover the pytest or JS legs — only the derived docs-ci gates are measured, because those are the "
                "ones contracted to be `--check` forms."
            ),
            "proved_on": "2026-09-05",
        },
    }
)

GUARD_PROOFS.update(
    {
        # #3678: watched RED against the LIVE repo's own unmodified config before the fix landed in this same PR.
        "guard::scripts/check_job_timeout_headroom.py": {
            "gate_name": "scripts/check_job_timeout_headroom.py",
            "command": 'python3 scripts/check_job_timeout_headroom.py --job "Collect + deploy-critical + format" --window 30   # live, gh-backed; plus python3 -m pytest tests/test_check_job_timeout_headroom_3678.py -q for the offline synthetic must-fail/must-pass twin',  # noqa: E501
            "mutation": "No mutation needed — the LIVE repo WAS the armed condition: pr-checks.yml's fast-lane job carried the stale `timeout-minutes: 15` (#3678's own trigger) while this gate's code was written, run against that unmodified file BEFORE the ceiling was raised in this same PR. The offline twin (test_reds_on_todays_stale_15_minute_ceiling_positive_control) reproduces the identical shape with a synthetic fixture workflow + injected `gh` durations, so the proof survives the live measurement drifting further after this record is written.",  # noqa: E501
            "observed": '2026-09-07, watched in both directions, live against the real repo (trailing 30 completed runs, `gh`-backed): ARMED (ceiling still 15) — "timeout-minutes=15 vs. p95=14.87min x 1.2 = 17.84min required (n=21/28) — RED", exit 1. CLEAN (ceiling raised to 18, re-run minutes later against fresh live data) — "timeout-minutes=18 vs. p95=14.86min x 1.2 = 17.84min required (n=22/29) — OK", exit 0. The offline suite pins the identical shape deterministically (test_reds_on_todays_stale_15_minute_ceiling_positive_control RED@15min, test_ok_on_the_re_derived_18_minute_ceiling_negative_control OK@18min on the SAME samples, test_main_returns_1_and_prints_red_for_the_stale_config through `main()`) — 14 tests total in tests/test_check_job_timeout_headroom_3678.py, all passing.',  # noqa: E501
            "scope": "A verdict on the DERIVATION (p95 x headroom vs. the declared ceiling), not on GitHub Actions' own timeout enforcement, which is trusted, not re-verified. Excludes a templated job `name:` (e.g. codeql.yml's `${{ matrix.language }}`) — SKIPPED-TEMPLATED, never asserted; a job under MIN_GENUINE_SAMPLES (5) non-cancelled completions — INSUFFICIENT-DATA, never a false RED or a silent skip; and any `gh`/network failure — a named UNVERIFIED row, never a red or a manufactured green. Not wired into blocking CI in this PR — standalone/manual like check_main_green.py, so a job newly falling below its headroom is caught on the NEXT invocation, not automatically.",  # noqa: E501
            "proved_on": "2026-09-07",
        },
    }
)

GUARD_PROOFS.update(
    {
        # #3642: watched RED live against the REAL repo's own tracked files, two mutations,
        # each reverted and watched green again before this record was written.
        "guard::scripts/check_no_verify_sites.py": {
            "gate_name": "scripts/check_no_verify_sites.py",
            "command": "python3 scripts/check_no_verify_sites.py   # live, reads the real deploy/ scripts/ tree and .claude/settings.json directly; plus python3 -m pytest tests/test_no_verify_set_guard_3642.py -q for the offline synthetic must-fail/must-pass twin (21 tests)",  # noqa: E501
            "mutation": (
                "Two defects planted one at a time in the real, tracked files — not a copy. M1: in the live "
                ".claude/settings.json, moved `Bash(git commit --no-verify:*)` out of the `ask` list into `allow` "
                "(json.load/json.dump round-trip, whitespace preserved) — the actual posture escalation this "
                "guard's ASK_GATED_BYPASS bucket exists to catch. M2 (independent, tree restored to clean between "
                "the two): in deploy/agent_commit.sh, changed the live commit line from "
                '`git commit --no-verify -m "${MSG}" || refuse 1` to `git commit -m "${MSG}" || refuse 1` — the '
                "hook-bypass silently re-enabling itself."
            ),
            "observed": (
                "2026-09-14, watched in both directions, live against the real repo. BASELINE: "
                "`[check-no-verify-sites] OK — 18 site(s), all registered.`, exit 0. M1 ARMED: exit 1, printing "
                "both `expected at least 4 ask-gated bypass affordances in .claude/settings.json's 'ask' list, "
                "found 3` and `POSTURE ESCALATION: bypass affordance 'Bash(git commit --no-verify:*)' found in "
                ".claude/settings.json's 'allow' list, not 'ask'`. M1 REVERTED (settings.json restored byte-for-"
                "byte, confirmed via `git diff --stat` showing no change): OK, exit 0. M2 ARMED: exit 1, "
                "`expected exactly 1 EXECUTION site, found 0: []`. M2 REVERTED (agent_commit.sh restored, `git "
                "diff --stat` clean): OK, exit 0. The offline suite pins the identical shapes deterministically — "
                "TestMustFailCases::test_an_entry_escalated_to_allow_fails_by_name and "
                "::test_zero_execution_sites_fails — 21 tests total in tests/test_no_verify_set_guard_3642.py, "
                "all passing. RE-PROVEN 2026-11-14 after the owner ruled routine hook bypassing out and the rule "
                "inverted (the registered EXECUTION population is now ZERO; deploy/agent_commit.sh commits through "
                "the hooks). M2' in the real tracked file: the live commit line changed back to "
                '`git commit --no-verify -m "${MSG}" || refuse 1` — ARMED: exit 1, `EXECUTION site '
                "deploy/agent_commit.sh:<line> runs a hook-skipping commit — none is registered since 2026-11-14`; "
                "REVERTED from a byte copy: `OK — 19 site(s), all registered.`, exit 0. M1 (the settings escalation) "
                "is unchanged and stays pinned offline by ::test_an_entry_escalated_to_allow_fails_by_name; the old "
                "M2 shape (the line going away) is now the registered state, pinned by "
                "::test_zero_execution_sites_is_the_registered_state; 22 tests."
            ),
            "scope": (
                "A verdict on the CLASSIFIER (grep population + structural .claude/settings.json parse), not on "
                "Claude Code's own permission-prompt enforcement of the `ask` list, which is trusted, not "
                "re-verified — this guard can see an entry sitting in the wrong list, not confirm the runtime "
                "actually prompts before running it. Also out of scope: a wholly new bypass affordance phrased in "
                "neither `--no-verify`/`-n` nor `.git/hooks/pre-commit` form would not match "
                "`_ASK_GATED_BYPASS_RE` and would need the regex widened by hand, the same limit any "
                "pattern-based census carries."
            ),
            "proved_on": "2026-09-14",
        },
    }
)

GUARD_PROOFS.update(
    {
        # #3662: watched RED and restored to GREEN twice, live, against the real repo tree
        # (not a synthetic fixture) — once for the defect the guard exists to catch, once
        # for an exemption being load-bearing rather than decorative.
        "guard::scripts/check_ingestion_hardcoded_literals.py": {
            "gate_name": "scripts/check_ingestion_hardcoded_literals.py",
            "command": "python3 scripts/check_ingestion_hardcoded_literals.py   # plus python3 -m pytest tests/test_ingestion_hardcoded_literal_guard_3662.py -q for the offline must-fail/must-pass twin",  # noqa: E501
            "mutation": (
                "Two mutations, each planted directly in the real tracked file and reverted with "
                "`git checkout --` immediately after observing the result (never left uncommitted): "
                "(1) the #3662 defect itself — in the already-fixed "
                "lambdas/ingestion/measurements_ingestion_lambda.py, replaced the write "
                '`"measured_by": measured_by,` with the old unconditional literal '
                '`"measured_by": "partner",`, i.e. the pre-fix regression, with the CSV read left '
                "in place; (2) exemption load-bearingness — deleted the "
                '`EXEMPTIONS["habitify_lambda.py"]["source"]` entry (with its reason comment) from '
                "scripts/check_ingestion_hardcoded_literals.py itself, to confirm the finding it "
                "suppresses is real rather than something the detector never reaches."
            ),
            "observed": (
                "2026-09-14, watched in both directions, live against the real repo tree (no fixture): "
                "M1 ARMED — `measurements_ingestion_lambda.py: field 'measured_by' is hard-coded to "
                "'partner' but the file also reads a column named 'measured_by'`, exit 1. M1 "
                "RESTORED (`git checkout --`) — `check_ingestion_hardcoded_literals: clean — no "
                "un-exempted hard-coded literal fields`, exit 0. M2 ARMED (exemption removed) — "
                "`habitify_lambda.py: field 'source' is hard-coded to 'supplements' but the file "
                "also reads a column named 'source'`, exit 1 — confirming the exemption was actively "
                "suppressing a real (correctly-judged-safe) finding, not dead weight. M2 RESTORED — "
                "clean again, exit 0. The offline twin "
                "(tests/test_ingestion_hardcoded_literal_guard_3662.py::test_guard_would_catch_the_original_measured_by_bug) "
                "reproduces M1 deterministically against a tempfile copy; 3 tests, all passing."
            ),
            "scope": (
                "Syntactic, single-file AST scan — a 'read name' is any string literal passed to "
                "`.get(...)` or used as a Load-context subscript key ANYWHERE in the file, so a "
                "same-named read in an unrelated function of the same file can still suppress a "
                "genuine cross-payload finding (the M2 exemptions this PR registered are exactly "
                "that judgment call, made explicit and reasoned rather than silently absorbed). "
                "Detects only a plain-string-literal VALUE on a plain-string KEY inside a dict that "
                "looks like a DDB item (has pk/sk) or is passed as `Item=`/`put_item`/`update_item` — "
                "a hard-coded literal built from an f-string, a variable, or a nested structure is "
                "invisible to it. Not wired into blocking CI as its own job; runs via the pytest wrapper "
                "in the normal test suite."
            ),
            "proved_on": "2026-09-14",
        },
    }
)

GUARD_PROOFS.update(
    {
        # #3511: the pre-genesis prediction provenance contract. Four mutations planted
        # ONE AT A TIME in the real tracked module and reverted immediately after the
        # verdict was read — each the plausible "simplification" of one clause.
        "guard::deploy/prereg_provenance_gate.py": {
            "gate_name": "deploy/prereg_provenance_gate.py",
            "command": (
                "python3 -m pytest tests/test_prereg_pregenesis_contract_3511.py -q   # 20 tests, baseline 20 passed; "
                "plus the live read-only run python3 deploy/prereg_provenance_gate.py"
            ),
            "mutation": (
                "Four defects planted one at a time in the REAL tracked file (md5 asserted changed before each "
                "verdict was read, and byte-identical again after each revert): "
                "M1 — the write-instant clause disarmed (`if False and written is not None and written <= boundary`), "
                "i.e. the founding specimen's whole class stops being reported. "
                "M2 — `in_season()` requiring an explicit phase (`return phase == EXPERIMENT_PHASE_CURRENT`), i.e. an "
                "unstamped row treated as out-of-season when `attribute_not_exists(phase)` passes "
                "PHASE_FILTER_EXPRESSION forever and the row IS served. "
                "M3 — the vacuity guard softened: `frozen_prediction_ids()` returning `set()` on a shapeless "
                "artifact instead of raising, which inverts the gate (every pre-genesis row unsealed, every sealed "
                "row present). "
                "M4 — the mirror clause deleted (`for pid in sorted(set())`), i.e. a sealed bet stranded out of the "
                "season stops being reported at all."
            ),
            "observed": (
                "2026-09-17, watched one mutation at a time, each reverted before the next. BASELINE 20 passed, exit 0. "
                "M1 RED (6 failed, 14 passed, exit 1) — test_the_founding_specimen_is_reported, "
                "test_the_boundary_is_pacific_midnight_not_utc_midnight, test_an_unstamped_row_counts_as_in_season, "
                "test_the_committed_capture_reproduces_the_live_verdict, and BOTH in-test mutation controls. "
                "M2 RED (1 failed, 19 passed, exit 1) — test_an_unstamped_row_counts_as_in_season (and only that one, which is the right "
                "blast radius for a clause about unstamped rows). "
                "M3 RED (1 failed, 19 passed, exit 1) — test_a_shapeless_artifact_raises_rather_than_sealing_nothing. "
                "M4 RED (4 failed, 16 passed, exit 1) — test_missing_seal_is_only_blocking_from_genesis_onward, "
                "test_a_sealed_row_stranded_out_of_phase_is_reported_missing, "
                "test_the_committed_capture_reproduces_the_live_verdict, test_as_of_accepts_a_date_object_too. "
                "RESTORED: 20 passed, exit 0, `git diff --stat` empty — 0 failed. "
                "The gate was ALSO watched reporting a real live defect on its first run, which is the stronger "
                "half: against the live table on 2026-09-17 it returned "
                "`{PRE_GENESIS_WRITE: 10, BACKDATED_UNSEALED: 0, SEALED_ROW_MISSING: 16}`, 26 blocking — the 16 "
                "being every cycle-17 sealed bet, stranded at phase=pilot/cycle=16 by an attended seed that ran "
                "the evening before Day 1. It found that on the run that introduced it."
            ),
            "scope": (
                "The predicate is pure and is proved here against the frozen artifact plus a read-only capture of "
                "the live ledger (both private since 2026-11-11; the proof runs where tests/sealed_prereg.py finds them). What "
                "that does NOT prove: that the credentialed callers actually reach it in anger — "
                "restart_verify.py check 20 and genesis_prereg_stamp.py --apply are asserted only at the source "
                "level here, and the seal-publish refusal has not been watched aborting a real publish (the next "
                "attended seal is the first chance). Row COVERAGE is also bounded by "
                "season_partitions(): predictions living outside a COACH#* pk would not be read at all. "
                "BACKDATED_UNSEALED has no live specimen — zero rows in the corpus exercise it, so only the "
                "synthetic case has been watched."
            ),
            "proved_on": "2026-09-17",
        },
    }
)

GUARD_PROOFS.update(
    {
        # #3599 box 3: the pre-seal truth contract. Four mutations planted ONE AT A TIME
        # in the real tracked module and reverted immediately after each verdict was
        # read — each the plausible "simplification" of one clause.
        "guard::deploy/prereg_truth_gate.py": {
            "gate_name": "deploy/prereg_truth_gate.py",
            "command": (
                "python3 -m pytest tests/test_prereg_truth_gate_3599.py -q   # 39 tests, baseline 39 passed; "
                "plus the offline run python3 deploy/prereg_truth_gate.py (exit 1 on the live cycle-17 seal)"
            ),
            "mutation": (
                "Four defects planted one at a time in the REAL tracked file (md5 asserted changed, the mutated and "
                "original lines asserted present/absent on disk, and the bytecode cache purged, all before each "
                "verdict was read; byte-identical again after each revert): "
                "M1 — the coach-membership clause disarmed (`if False and coach_id not in coach_bylines`), i.e. a "
                "retired seat stops being reported at all. "
                "M2 — the byline pairing softened to a membership test (`name not in coach_bylines.values()`), which "
                "is the #3520 freeze check's own weaker predicate: two live coaches swapped between two live seats "
                "become invisible. "
                "M3 — the baseline prose scan made vacuous (`_WEIGHT_MIN_LBS 100.0 -> 400.0`), so no weight figure "
                "qualifies and the clause reports nothing over any artifact. "
                "M4 — derivation completeness decided by `f not in block` instead of a usability test, so a "
                "null `sd` in the derivation block passes as complete."
            ),
            "observed": (
                "2026-09-18, watched one mutation at a time, each reverted before the next. BASELINE 39 passed, exit 0. "
                "M1 RED (10 failed, 29 passed, exit 1) — the positive control, the finding-kind coverage assertion, "
                "the named-offender tests, the COACH_NOT_OPERATIONAL isolation case, the current-artifact ratchet and "
                "both in-test mutation controls. "
                "M2 RED (1 failed, 38 passed, exit 1) — test_a_seat_swap_of_two_live_bylines_is_caught_here_and_not_by_"
                "the_freeze_check, and only that one, which is the right blast radius for a clause about pairing. "
                "M3 RED (11 failed, 28 passed, exit 1) — including test_the_baseline_clause_is_not_vacuous_on_the_real_"
                "specimen, which exists precisely for this mutation. "
                "M4 RED (2 failed, 37 passed, exit 1) — both null-field cases of "
                "test_a_null_derivation_field_is_the_same_defect_as_an_absent_one. "
                "RESTORED after each: 39 passed, exit 0, `git status --porcelain` empty. "
                "M3's FIRST run reported GREEN and the harness was wrong, not the gate: an md5 on the source proves "
                "the FILE changed, never that the code under test did — `100.0` and `400.0` are the same byte length, "
                "so CPython's (mtime, size) pyc validation re-used deploy/__pycache__/prereg_truth_gate.*.pyc and ran "
                "the ORIGINAL module. The harness now purges the cache and runs `-B` before reading any verdict; the "
                "GENERAL form of that trap — necessary-but-not-sufficient md5 assertions on a hand-driven "
                "control — is written up for the next author in scripts/gate_census_mutations.py's docstring, "
                "because it is a defect in how a control is built rather than a quirk of this one. "
                "The gate was ALSO watched reporting a real defect on its first run, which is the stronger half: "
                "against the LIVE published cycle-17 seal (sha256 bd225d24…, curled from "
                "/experiments/prereg/genesis-2026-09-06.json) it returned "
                "{COACH_NOT_OPERATIONAL: 1, COACH_NAME_MISMATCH: 1, BASELINE_MISMATCH: 3, MIN_EFFECT_UNDERIVED: 2} "
                "— 7 blocking, every kind reached by one real artifact."
            ),
            "scope": (
                "The predicate is pure and is proved here against the sealed bytes (private since 2026-11-11, "
                "supplied through tests/sealed_prereg.py, hash-checked against the published seal). What that "
                "does NOT prove: that the seal chokepoint aborts a REAL attended seal — the write_stamp() refusal is "
                "exercised behaviourally against a tmp_path stamp here, and the next genesis freeze is the first live "
                "chance. The gate binds seals it MINTS only, so today's already-published cycle-17 seal passes "
                "through untouched (the CLI prints the standing verdict but does not block). Clause coverage is "
                "bounded by shape: an artifact carrying zero coaches and zero hypotheses produces zero findings, and "
                "the baseline clause is silent on an artifact whose prose asserts no start weight — "
                "asserted_baselines() is exported and its non-emptiness asserted against the real specimen for "
                "exactly that reason, but a FUTURE artifact that simply stops stating its baseline would not be "
                "caught here."
            ),
            "proved_on": "2026-09-18",
        },
    }
)

GUARD_PROOFS.update(
    {
        # #3971: the subtract-only refusal on the CHAT commit path. A `declared-entrypoint`
        # row (the `# gate-entrypoint:` marker is the first thing in the file): the verdict is
        # computed in this module and `tools_hevy_routine._action_commit` is what refuses, so
        # the mutations are planted in the MODULE and the verdict read through the tool.
        "guard::mcp/hevy_prescription_gate.py": {
            "gate_name": "mcp/hevy_prescription_gate.py",
            "command": "python3 -B -m pytest tests/test_subtract_only_commit_gate_behavior.py -p no:cacheprovider -q   # baseline 18 passed",
            "mutation": (
                "Three defects planted ONE AT A TIME in the real tracked module, each restored from a byte copy "
                "before the next, and every run under `-B` so no stale bytecode could answer for the original "
                "(the #3599 trap). M1 — the refusal deleted: `refusal_message`'s guard widened to `if True or ...`, "
                "so the gate computes its verdict and returns None, which is precisely the pre-#3971 state of this "
                "path. M2 — the exemption swallowing the real case: `NO_LOAD_VARIANTS` widened to include `ideal`, "
                "i.e. the floor/re_entry skip generalised to every routine. M3 — the floor arm blinded: "
                "`_template_id_for` returns None for every movement, so `prescription_floor` reports `no_template_id` "
                "and no load can ever be below a floor, leaving only the prose arm."
            ),
            "observed": (
                "2026-09-21, watched one mutation at a time, reverted before the next. BASELINE 18 passed in 0.33s. "
                "M1 RED (9 failed, 9 passed in 0.37s) — every refusal assertion plus the file's own mutation control "
                "test_mutation_removing_the_refusal_lets_the_specimen_through, whose second half asserts the "
                "UNMUTATED path still refuses and therefore cannot survive this plant. "
                "M2 RED (14 failed, 4 passed in 0.40s) — the blast radius is wide because the skip also suppresses "
                "the load_floors stamp, so the box-4 readback tests go with it; "
                "test_the_no_load_variants_skip_the_refusal_and_say_so still passes, which is right: the skip itself "
                "is not what broke. "
                "M3 RED (5 failed, 13 passed in 0.35s) — exactly the floor-arm tests "
                "(dry_run's two-violation-class assertion, the provenance refusal, the clean-prose below-floor "
                "refusal, the draft_custom below-floor case, and the stored-IR floor_kg), and NOT the conditional-up "
                "tests, which is the layered-defense reading: blinding the floors leaves the prose arm live. "
                "REVERTED 18 passed in 0.31s."
            ),
            "scope": (
                "Covers the module's own verdict and the commit path's obedience to it, driven through "
                "`tool_manage_hevy_routine` over the live 2026-09-19 ROUTINE# record and the live Hevy/Withings "
                "indexes (tests/fixtures/subtract_only_3927/, deserialized by the production routine_ir.deserialize). "
                "Offline: the two DynamoDB loaders are injected at `_load_indexes`, and the Hevy write client is "
                "stubbed — so this is the family-2 test-mutation bar, not a live observation. "
                "NOT covered: that a chat-authored routine actually lands in DynamoDB carrying "
                "`inputs_snapshot.load_floors.status == 'applied'` — the stamp is asserted on the in-memory IR here, "
                "and #3971's box 4 keeps the live readback open until the first chat-authored commit after deploy. "
                "Also not covered: the DETECTOR's own precision, which is proved separately and against the same "
                "specimens by tests/test_subtract_only_autoregulation_behavior.py (#3927)."
            ),
            "proved_on": "2026-09-21",
        },
    }
)

STRUCTURAL_HAND_PROOFS.update(
    {
        # #5534: the v9 cut-over's one-owner-per-path contract — the exclusion derivation on a planted copy of site/, the sync
        # and rollback scripts threading it, the live collision rule, the committed route manifest, the target resolution, the
        # registry's v9 rows in both switch states, the reference copies, the sitemap writer and the workflow's shape.
        "structural::test_v9_cutover_5534.py": {
            "gate_name": "test_v9_cutover_5534.py",
            "command": "python3 -m pytest tests/test_v9_cutover_5534.py -q -p no:randomly   # baseline 32 passed",
            "mutation": (
                "Four plants in the real tracked tree, ONE AT A TIME, each restored from a byte copy: M1 the HTML sync step in "
                "deploy/sync_site_to_s3.sh loses its `${WWW_EXCLUDES[@]…}` (the step that would put the v8 front page back); M2 "
                "site/reference/2026-11-01-story-v8/ deleted (a superseded page with no kept copy); M3 the cut-over switch flipped in "
                "the committed www/owned_paths.json (`scripts/www_cutover_switch.py --live`) with nothing else changed; M4 the live "
                "collision rule in deploy/www_owned_paths.py disarmed (`if False and route not in REPLACED_ROUTES`)."
            ),
            "observed": (
                "2026-11-01, this lane. BASELINE 32 passed. M1: 1 failed (test_sync_script_derives_its_excludes_from_the_reader_and_"
                "fails_closed — `a sync from / runs without the owned excludes`). M2: 3 failed (the copies' contract, the script's "
                "idempotence, the appendix group). M3: 5 failed (the committed switch, the target CLI's refusal, the root sync's "
                "refusal, the registry's no-v9-rows state, the sitemap writer's switch read). M4: 1 failed (the collision rule's "
                "control). REVERTED 32 passed each time. The exclusion derivation's own control is in-test (a route dropped from the "
                "owned set uncovers the planted path, test_exclusion_derivation_can_fail_control)."
            ),
            "scope": (
                "The repo-side contract only: the exclude set and its fnmatch semantics on a tmp copy of site/, the script text, "
                "the committed artifacts, the pure target rule, the registry derivation with the switch forced both ways, the six "
                "reference copies and the two twinless pages, robots.txt and both committed sitemaps, the workflow YAML. NOT SEEN: "
                "S3 (no credentials in a lane — `aws s3 sync --exclude` is exercised through `--print` command lines and fnmatch), the "
                "live sweeps after a root sync, CloudFront."
            ),
            "proved_on": "2026-11-01",
        },
        # Owner ruling 2026-11-14: no public output is a function of the owner's age. The Levine phenotypic age served by
        # /api/phenoage was the age to ~1.1 years (formula public and linear in age, the nine markers public).
        "structural::test_age_inversion.py": {
            "gate_name": "test_age_inversion.py",
            "command": "python3 -m pytest tests/test_age_inversion.py -q -p no:randomly   # baseline 16 passed (14 when proven; two TDEE tests added with the reference-age estimate)",
            "mutation": (
                "Three plants in the real tracked tree, ONE AT A TIME, each restored from a byte copy: M1 the public handler "
                "(lambdas/web/site_api_biomarkers.py::phenoage) reads the profile's birth date again and serves "
                "`round(_compute_phenoage(vals, age))` under `phenoage` (the pre-ruling shape); M2 a function reading "
                '`profile.get("date_of_birth")` appended to lambdas/web/site_api_physical.py (a public module off the allow-list); '
                "M3 scripts/publish_snapshot_journey.py::phenoage writes a `years` figure into journey.json's phenoage object."
            ),
            "observed": (
                "2026-11-14, this lane. BASELINE 14 passed. M1: 4 failed (the handler reads no profile and no clock; the response is "
                "the same bytes whatever the birth date; the snapshot refuses a figure of his own; no other public path reads the "
                "birth date). M2: 1 failed (test_no_other_public_path_reads_the_birth_date). M3: 1 failed (the snapshot test). "
                "REVERTED 14 passed each time. The instrument's own controls are in-test on synthetic ages: the old shape scores a "
                "window under 1.3 y, a five-year band 5–6 y narrowing with a second draw, a younger/older flag a one-sided bound."
            ),
            "scope": (
                "The handler through a fake S3 client and injected globals that raise on any access, the publication snapshot's "
                "producer and contract, and an AST sweep of lambdas/web, lambdas/coach, lambdas/content and lambdas/emails for a "
                "`date_of_birth` key read (allow-list EMPTY since the public Mifflin estimate moved to a reference age). Synthetic markers and ages only. NOT SEEN: the "
                "live response (qa/age_inversion_lib.py --live is the anonymous live attack; deploy/pii_surface_guard.py reds "
                "on a served phenotypic-age figure, offline over the committed shape snapshots and live over the payloads), any "
                "age-derived output computed outside those four packages, and what readers captured before the ruling."
            ),
            "proved_on": "2026-11-14",
        },
        # #4880: the function-length ratchet (D3) — the module-size guard's shape, one level down.
        "structural::test_function_length_guard_4880.py": {
            "gate_name": "test_function_length_guard_4880.py",
            "command": "python3 -m pytest tests/test_function_length_guard_4880.py -q -p no:randomly   # baseline 11 passed",
            "mutation": (
                "three plants in the real tracked tree, ONE AT A TIME, each restored from a byte copy, "
                "FUNCTION_LENGTH_COUNTS never edited: (a) a 151-logical-line `_tree_planted_4880` appended to "
                "lambdas/web/site_api_lambda.py (a scanned, non-generated module); (a') the same function at 150 "
                "lines, the boundary control; (b) one code line inserted into the recorded "
                "deploy/restart_leadin_pages.py::render_post_html (recorded 171); (c) a comment line plus a blank "
                "line inserted into the same function — the #3537 negative control."
            ),
            "observed": (
                "(a) exit 1, 1 failed / 10 passed — `test_no_new_overlong_function` "
                "('lambdas/web/site_api_lambda.py::_tree_planted_4880: 151 lines'). (a') 11 passed. "
                "(b) exit 1, 1 failed / 10 passed — `test_recorded_functions_do_not_grow` "
                "('render_post_html: 172 lines, recorded 171 (+1)'). (c) 11 passed. Reverted 11 passed."
            ),
            "scope": (
                "git-tracked *.py under lambdas/ mcp/ scripts/ deploy/ only (cdk/ and tests/ are out); the unit is "
                "the #3537 logical line, so comment/blank growth never reds; generated-header files and a def "
                "carrying `# function-length-exception: <reason>` on the line above are exempt; an unparseable "
                "file measures nothing (py_compile owns that). Lowering a recorded number after a shrink is "
                "allowed, not forced."
            ),
            "proved_on": "2026-10-12",
        },
        # #4632 (2026-10-17): every reader resolves a habit by vendor id — the AST sweep over
        # lambdas/ + mcp/ for a `habitify_reading` / `day_name_for` call that drops the day's
        # `habit_statuses` (the #4362 name-only path), plus the seven call sites' rename fixture.
        "structural::test_habit_identity_4632.py": {
            "gate_name": "test_habit_identity_4632.py",
            "command": "python3 -m pytest tests/test_habit_identity_4632.py -q -p no:cacheprovider   # baseline 18 passed",
            "mutation": (
                "six plants, ONE AT A TIME, each restored from an in-memory byte copy: M1 ai/ai_calls.py "
                "_missed_registry_habits drops `statuses` from its habitify_reading call; M2 ai/ai_context.py "
                "the 7-day trend's T0 call drops `statuses`; M3 ai/ai_context.py the pillar effort count back to "
                "the raw `habits_map.get(h)` name lookup; M4 content/html_builder.py _habits_deep_dive drops "
                "`h_statuses`; M5 scripts/check_habit_registry_drift.py `ids = ids or {}` -> `ids = {}`; M6 the "
                "sweep's offender append replaced by `pass`."
            ),
            "observed": (
                "M1 2 failed / 16 passed (the call-site test + the sweep). M2 2 failed / 16. M3 1 failed / 17 "
                "(the call-site test only — a raw .get is outside the sweep's pattern). M4 2 failed / 16. M5 1 "
                "failed / 17 (the drift rename test). M6 1 failed / 17 (the sweep's planted positive control). "
                "Restored 18 passed."
            ),
            "scope": (
                "The sweep matches only calls named habitify_reading / day_name_for (Name or Attribute) whose "
                "statuses argument is absent or the literal None; *args/**kwargs splats are trusted. A raw "
                "`habits.get(name)` lookup is NOT swept (the legacy mvp_habits lists are bare names with no vendor "
                "id, out of scope) — the call-site fixture test is what holds the seven sites."
            ),
            "proved_on": "2026-10-17",
        },
        # #4580 round 1, lane E — one quantity, one number, one unit, one sentence across the served routes.
        "structural::test_edition_one_number_4580.py": {
            "gate_name": "test_edition_one_number_4580.py",
            "command": "python3 -m pytest tests/test_edition_one_number_4580.py -q -p no:cacheprovider   # baseline 7 passed",
            "mutation": (
                "three plants, ONE AT A TIME, each restored from a byte copy: M1 web/site_api_edition.py _life_sleep reads "
                "sleep_detail's own total_sleep_hours again instead of the pulse row (the round-1 5.3 h vs 8.8 h defect); "
                "M2 _week's day detail is handed the training row of one fixed day for every date (a forward-fill); "
                "M3 web/edition_scorecard.py writes the AI row's 'do not beat a simple guess yet' as its own literal instead "
                "of importing record_words."
            ),
            "observed": (
                "M1 1 failed / 6 passed (the sleep-row contract). M2 1 failed / 6 (the per-date training contract; its "
                "own in-test mutation control also names exactly the mutated date). M3 1 failed / 6 (the written-once "
                "sweep). Restored 7 passed."
            ),
            "scope": (
                "Holds the edition composed from tests/fixtures/edition_wire_4582 and the calls route's committed output "
                "for tests/fixtures/calls_wire_4586; the written-once sweep reads lambdas/web/*.py for the two record "
                "sentences by regex. The deployed route's live capture is NOT compared here (its new fields arrive at the "
                "first recapture after the deploy)."
            ),
            "proved_on": "2026-10-18",
        },
    }
)

STRUCTURAL_HAND_PROOFS.update(
    {
        # #4630: one resolver for the day's steps — the registry facet, the resolver, and the reader guard.
        "structural::test_steps_truth_resolver_4630.py": {
            "gate_name": "test_steps_truth_resolver_4630.py",
            "command": "python3 -m pytest tests/test_steps_truth_resolver_4630.py -q -p no:randomly   # baseline 16 passed",
            "mutation": (
                "three plants in the real tracked tree, ONE AT A TIME, each restored from a byte copy "
                "(md5 3f2221362ede44580a77d14d7ac8e51b of lambdas/ingestion/source_registry.py before and after): "
                "(M1) METRIC_TRUTH['steps'] swapped to Apple first — truth_source 'apple_health', fallback_order "
                "('apple_health', 'whoop', 'garmin'); (M1b) fallback_order alone swapped; (M2) a new file "
                'lambdas/web/zz_planted_4630.py whose one function returns `_safe_float(apple, "steps")`.'
            ),
            "observed": (
                "2026-10-16. BASELINE 16 passed. M1: 8 failed / 8 passed (test_whoop_wins_when_both_devices_have_a_count, "
                "test_apple_health_when_whoop_has_no_count, test_unfetched_source_is_named_in_the_reason, "
                "test_a_zero_report_counts_only_when_no_source_has_a_positive_count, "
                "test_by_date_resolves_each_day_and_takes_the_per_source_max, "
                "test_resolver_reads_the_registry_facet_not_its_own_list, test_facet_refuses_a_malformed_truth, "
                "test_the_reproduce_command_names_the_winner_and_rebuilds_the_movement_score). "
                "M1b: collection error — ValueError 'fallback_order must start with truth_source' at import. "
                "M2: 1 failed / 15 passed (test_no_reader_reads_a_steps_field_directly names zz_planted_4630.py:2). "
                "RESTORED: 16 passed."
            ),
            "scope": (
                "The reader guard is a line-pattern sweep of lambdas/ and mcp/ (.get/subscript/helper-call/`in` reads of "
                "steps|step_count, (source, 'steps') metric tables, {'steps': source} maps); a read through a variable "
                "field name (`row.get(field)` with field='steps') is NOT caught — the metric tables that feed such reads "
                "are, which is how measurable_metrics/experiment_design/tools_lifestyle were found. A line carrying "
                "`# steps-truth: <reason>` is exempt by design; EXEMPT_FILES names the writers and per-source liveness checks."
            ),
            "proved_on": "2026-10-16",
        },
    }
)


# ─────────────────────────────────────────────────────────────────────────────
# QA_PROOFS — census family 3 (qa-smoke-check). Same `Proof` bar; here, like
# GUARD_PROOFS above, only because `gate_census.py` sits at its 1,200-line ceiling
# (#1665) and the standing rule is extraction, never a baseline raise.
# ─────────────────────────────────────────────────────────────────────────────

QA_PROOFS: dict[str, dict[str, Any]] = {
    "qa::lambdas/operational/qa_check_subscriber_promise.py::check_subscriber_promise_cadence": {
        "gate_name": "check_subscriber_promise_cadence",
        "command": (
            'cd lambdas && python3 -c "from operational import qa_check_subscriber_promise as q; '
            'print(q.check_subscriber_promise_cadence())"'
        ),
        "mutation": (
            "none needed — the defect was live. The check fetches the real /subscribe/ and compares "
            "it against the promise rendered from the senders' own crons "
            "(common/subscriber_cadence.promise_sentence). Production still serves the #3564 copy, so "
            "the first run of this gate was a real FAIL on a real defect rather than a synthetic one "
            "(the 'fail-closed paths need a live proof' bar)."
        ),
        "observed": (
            "ARMED 2026-09-05: passed=False, message 'the page states [one] emails a week instead' — it "
            "named the stale count AND the expected sentence. Positive control (a page carrying the "
            "derived sentence) returns ok, and a page carrying BOTH the new sentence and a leftover "
            "'One email a week' fails as a contradiction: tests/test_subscriber_cadence_promise_3564.py, "
            "3 assessor cases."
        ),
        "scope": (
            "Fail-soft on fetch errors by design (a transient blip must not red the nightly), so its green "
            "is only load-bearing while /subscribe/ is reachable. It reads the PAGE, not the senders' live "
            "schedules — the mirror-vs-CDK half is the pytest gate."
        ),
        "proved_on": "2026-09-05",
    },
    "qa::lambdas/operational/qa_smoke_lambda.py::check_pk_family_census": {
        "gate_name": "check_pk_family_census",
        "command": (
            "cd lambdas && S3_BUCKET=... TABLE_NAME=... EMAIL_RECIPIENT=... python3 -c "
            '"from operational import qa_smoke_lambda as q; q.table = FakeScanTable(pages); '
            'print(q.check_pk_family_census())"'
        ),
        "mutation": (
            "THREE arms against a paginated fake table, so the detect leg and the cannot-observe leg "
            "are both watched (the #3112 two-half bar): (A) two classified families as the NEGATIVE "
            "control; (B) the same two PLUS a planted USER#matthew#SOURCE#__planted_unclassified__ row "
            "— the exact shape of the #3860 defect, a live partition phase_taxonomy cannot classify; "
            "(C) a scan returning zero items, the vacuous-scan trap."
        ),
        "observed": (
            "ARMED 2026-09-17, watched as three arms. This is a nightly CHECK, not a nonzero-exit gate, so "
            "the recorded outcome is its Check verdict: `passed=True` is the pass and `passed=None` is the "
            "FAIL (a WARN finding). (A) NEGATIVE control, passed=True, 'all 2 live pk families classify "
            "under phase_taxonomy'. (B) FAILED as required: passed=None, naming the planted family BY NAME "
            "— '1 of 3 live pk family/families are UNCLASSIFIED ... "
            "family='SOURCE#__planted_unclassified__'' plus the classifier's own remediation line. "
            "(C) FAILED likewise: passed=None, 'the pk+sk scan returned ZERO pk families. Refusing to "
            "certify taxonomy totality on an empty census' — it does NOT fall through to the OK line. "
            "Also run once against the LIVE table: passed=True, 'all 100 live pk families classify'."
        ),
        "scope": (
            "Shares ONE derivation with the reset-time gate (experiment.pk_census.unresolved_families), so "
            "the nightly and restart_pipeline Step [0] cannot disagree about what is classified — asserted "
            "structurally in tests/test_pk_census_one_home_3860.py, which reds by name on a real-tree "
            "mutation that makes the check re-implement the loop instead of delegating. What the green does "
            "NOT cover: it needs dynamodb:Scan on the qa-smoke role (granted #3860, role_policies_operational "
            "sid=DynamoDB) — without it the scan AccessDenies into the errored branch, which WARNs rather "
            "than passing, but WARNs about the instrument rather than about the taxonomy."
        ),
        "proved_on": "2026-09-17",
    },
    "qa::lambdas/operational/qa_check_coach_cards.py::check_coach_cards": {
        "gate_name": "check_coach_cards",
        "command": "python3 -m pytest tests/test_portrait_bundle_5434.py -q",
        "mutation": (
            "web.portrait_bundle._read_export reverted to the pre-#5434 reader — json.loads of the text up to the "
            "FIRST ';' after the marker. That cut lands inside a string value of the real bundle (offset 165, the "
            "'Unterminated string starting at: line 1 column 55' specimen), so the assessor's bundle-parse leg and "
            "the shared reader both lose their ability to see a valid bundle."
        ),
        "observed": (
            "ARMED 2026-10-27: mutated run 5 failed, 11 passed (test_reader_parses_semicolons_in_strings_and_trailing_exports, "
            "test_real_generated_bundle_parses, the empty-payload malformed-bundle case, test_qa_ok_when_every_card_is_fresh, "
            "test_qa_warns_on_missing_and_stale_cards_naming_the_persona); reverted 16 passed. The fail leg (an unparseable "
            "bundle -> level 'fail', named) is test_qa_fails_on_an_unparseable_bundle; missing/stale cards -> 'warn' naming "
            "the persona; a fetch error fail-softs to a warn."
        ),
        "scope": (
            "Reads the PUBLIC site (the qa-smoke role has no S3 grant on site/* or generated/*), so its green needs the "
            "edge reachable. Missing/stale cards WARN rather than FAIL on purpose: the first nightly after the producer fix "
            "runs before the next og sweep has written the cards, and a FAIL is the CI-smoke rollback shape. What the green "
            "does NOT cover: that a card contains a drawn portrait (it checks the card exists and is fresh)."
        ),
        "proved_on": "2026-10-27",
    },
    "qa::lambdas/operational/qa_check_snapshot_age.py::check_snapshot_age": {
        "gate_name": "check_snapshot_age",
        "command": "python3 -m pytest tests/test_snapshot_age_6654.py -q",
        "mutation": (
            "M1: operational.snapshot_age.assess_snapshot_age's stale branch `age > SNAPSHOT_MAX_AGE` -> "
            "`age > SNAPSHOT_MAX_AGE * 100` (the rebuild can never be called missed). M3: the wrapper maps a 'fail' "
            "verdict to check.warn. (M2/M4, on the paired reader-truth ruling: drop its `snapshot_fresh is not True` "
            "guard; widen 'exactly one day' to 'any earlier day'.)"
        ),
        "observed": (
            "ARMED 2026-12-13: M1 4 failed, 28 passed (the 26 h + 1 s and 27 h verdicts, the wrapper's fail, the 12-07 "
            "rolled-back replay at 28.0 h); M3 1 failed (test_the_check_reads_the_stamp_the_fetch_recorded); M2 6 "
            "failed; M4 2 failed (the two-day gap and the repaired 12-07 note); each reverted 32 passed."
        ),
        "scope": (
            "Reads the `/` surface the Reader Truth fetch already made (the page's data-snapshot-at stamp; Last-Modified "
            "as a fallback capped at WARN because a rollback's S3 copy resets it). CONTENT_TRUTH: it can never revert a "
            "deploy. What the green does NOT cover: a rebuild that landed but published a wrong snapshot instant, and "
            "the window between a missed 15:30 UTC rebuild and the next nightly (the threshold is crossed by then)."
        ),
        "proved_on": "2026-12-13",
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# REGISTRY_PROOFS — census family "registry" (#3544). The eight entries of
# `tests/test_token_contrast.py::RECEDE_TEXT_RULES`: one per CSS rule in the site's
# "recede" state grammar, each measured as ink-token-over-background composited at the
# opacity PARSED from the live sheet, in all three palette blocks.
#
# The bar is `gate_census.PROVEN_CAN_FAIL`'s bar and it is met PER ENTRY, not once for
# the set: `test_recede_guard_reds_when_the_shipped_opacity_comes_back` is parametrised
# over all eight, and each parameter restores THAT rule's own pre-#3544 opacity into a
# copy of the live sheet and requires the evaluator to name that selector under-AA. A
# ninth entry added with no control row reds `test_every_measured_rule_has_a_negative_
# control`, so the set cannot grow unproven — which is the failure mode #3544 itself was
# (five dim-the-card rules accumulated to ~230 axe nodes with no composite guard at all).
# ─────────────────────────────────────────────────────────────────────────────

_RECEDE_COMMAND = (
    "python3 -m pytest tests/test_token_contrast.py -q   "
    "# 21 tests; the 8 parametrised cases of "
    "test_recede_guard_reds_when_the_shipped_opacity_comes_back are the per-entry controls"
)
_RECEDE_SCOPE = (
    "A verdict on the ARITHMETIC and on the CSS parse, offline — not on the rendered page. It composites "
    "each rule's ink tokens over --page and --surface at the opacity parsed from the sheet; it does not know "
    "which background a given instance actually lands on, does not see a wash/image ground (the .ch-state "
    "class, guarded separately by test_ch_state_grounds_on_a_ramp_step_not_an_accent_wash), and does not see "
    "inline styles or JS-set colours. The live arbiter stays qa/visual_qa.py's axe sweep. Also scoped: the "
    "companion set-completeness check test_every_opacity_declaration_is_classified sweeps evidence.css ONLY — "
    "tokens.css's ~40 further opacity declarations are deliberately unclassified rather than asserted "
    "text-free on inspection this change did not do."
)


def _recede_proof(selector: str, alpha: float, observed: str) -> dict:
    return {
        "gate_name": f"RECEDE_TEXT_RULES[{selector}]",
        "command": _RECEDE_COMMAND,
        "mutation": (
            f"Restored `{selector}`'s own pre-#3544 declaration — `opacity: {alpha}` — into a copy of the live "
            "sheet, leaving the other seven rules fixed, and re-ran the same _recede_failures() evaluator the "
            "shipping test calls."
        ),
        "observed": observed,
        "scope": _RECEDE_SCOPE,
        "proved_on": "2026-09-05",
    }


_RECEDE_OBSERVED = {
    # selector: (alpha, n failures produced, worst ratio per palette block)
    ".ch-rung.is-locked": (0.55, 16, "dark 2.56:1 / @media-light 2.16:1 / data-theme-light 2.16:1"),
    ".ch-fx": (0.75, 11, "dark 3.70:1 / @media-light 3.03:1 / data-theme-light 3.03:1"),
    ".ch-fx.is-inert": (0.55, 16, "dark 2.56:1 / @media-light 2.16:1 / data-theme-light 2.16:1"),
    ".ch-badge": (0.55, 10, "dark 2.56:1 / @media-light 2.16:1 / data-theme-light 2.16:1"),
    ".ch-tl li.ch-tl-muted": (0.75, 11, "dark 3.70:1 / @media-light 3.03:1 / data-theme-light 3.03:1"),
    # `.ev-intro__note` (0.8, 4 failures, light-only) left with its rule: #4182 retired the
    # /data/ first-run card, so the gate at its id no longer exists — the proof goes with it.
    ".rdg-abandoned .rdg-face": (0.72, 6, "dark 3.52:1 / @media-light 2.87:1 / data-theme-light 2.87:1"),
    ".vg-off": (0.55, 12, "dark 2.56:1 / @media-light 2.16:1 / data-theme-light 2.16:1"),
}

# #4217 (2026-09-26) — the absent-coach gate's glue. A `# gate-entrypoint:` module: nothing in
# it raises (fail-open by contract), the CALLERS block — so the proof plants the defect in the
# real tracked file and watches the callers' tests.
GUARD_PROOFS.update(
    {
        "guard::lambdas/coach/coach_presence_gate.py": {
            "gate_name": "lambdas/coach/coach_presence_gate.py",
            "command": (
                "env -u AWS_PROFILE -u AWS_SESSION_TOKEN AWS_ACCESS_KEY_ID=FAKEKEY AWS_SECRET_ACCESS_KEY=FAKESECRET "
                "AWS_DEFAULT_REGION=us-west-2 python3 -m pytest tests/test_ai_expert_analyzer_behavior.py "
                "tests/test_coach_public_register_by_coach.py -q -k '4217 or absent or dark or glucose'   # baseline 25 passed"
            ),
            "mutation": (
                "In the REAL tracked lambdas/coach/coach_presence_gate.py (md5 8b58fd7b4208f60bf897ddf855675fca before and "
                "after), `absent_or_empty()`'s `return read() or {}, None` replaced by `return {}, None` — the gate never "
                "names an absent coach, i.e. the exact pre-#4217 world in which the glucose coach with a CGM dark since "
                "2026-08-27 is still asked for a read and still writes a stance."
            ),
            "observed": (
                "2026-09-26. BASELINE 25 passed. MUTATED 5 failed / 20 passed: "
                "TestAbsentCoach4217::test_the_glucose_coach_is_not_asked_while_the_cgm_is_dark, "
                "::test_a_single_expert_request_for_an_absent_coach_is_also_skipped, "
                "::test_a_failed_presence_read_fails_open_and_says_so (the `_presence_check` failure report vanished with "
                "the gate), test_the_weekly_batch_writes_no_glucose_stance_while_the_cgm_is_dark, "
                "test_an_event_refresh_for_an_absent_coach_is_skipped. RESTORED (md5 identical) 25 passed."
            ),
            "scope": (
                "Proves the GLUE — that the analyzer and the stance writer act on what the gate names. Which coaches it "
                "names is health.instrument_presence's verdict, proved separately in PR #4305's mutation control "
                "(absent_coaches() returning {} -> 9 failed across the analyzer, by-coach, dashboard and docket suites). "
                "Docket admission calls instrument_presence directly (dispute_docket._absent_coaches) and is covered by "
                "that control, not this one."
            ),
            "proved_on": "2026-09-26",
        },
    }
)


REGISTRY_PROOFS: dict[str, dict[str, Any]] = {
    f"registry::tests/test_token_contrast.py::RECEDE_TEXT_RULES::{selector}": _recede_proof(
        selector,
        alpha,
        (
            f"2026-09-05, watched in both directions. CLEAN sheets: 0 failures, pytest exit 0 (21 passed). "
            f"MUTATED: {n} AA failures naming `{selector} @ opacity {alpha}` — worst per block {worst}. "
            "REVERTED: 0 failures, exit 0. The whole-file control run "
            "(`.ch-rung.is-locked` restored in the real working tree, not a copy) was watched separately "
            "at exit 1 with the same numbers, and `.ev-intro__note`'s light-only scope is asserted "
            "explicitly by the control rather than assumed."
        ),
    )
    for selector, (alpha, n, worst) in _RECEDE_OBSERVED.items()
}


# ── #3520: deploy/ joins the cast guard's scan set, with four declared exceptions ──────
#
# `tests/test_cast_roster_consistency.PROMPT_LITERAL_DIRS` grew `deploy/` because
# `deploy/seed_genesis_preregistration.py` hand-typed a coach roster naming a coach
# retired at the cycle-13 genesis, and that roster is the input to the content-hash
# SEALED pre-registration — the one reader-bound artifact that can never be corrected.
# Widening the set brought four files with legitimate real-expert mentions into scope,
# each of which gets an allowlist ENTRY, and each entry is a census gate of its own.
#
# An exception nobody has watched failing is indistinguishable from a rule that was never
# enforced, so each entry is proved in BOTH directions:
#   (a) LOAD-BEARING — delete the entry and the guard reds, naming that file. If it did
#       not, the entry would be decoration over a file that never had a finding.
#   (b) NOT A BLANKET EXEMPTION — plant an off-cast name the entry does NOT cover into
#       the same file and the guard still reds. This is the direction that matters: a
#       per-file allowlist that swallowed everything in its file would have re-opened
#       exactly the hole #2384 closed.
_CAST_ALLOWLIST_SUITE = (
    "python3 -m pytest tests/test_cast_roster_consistency.py -q -p no:cacheprovider -k prompt_literals_name_only_the_live_cast"
)

_CAST_ALLOWLIST_ENTRANTS = {
    "deploy/restart_leadin_repair.py": (
        "the privacy repair table's DEFECT strings — the pre-launch chronicle passage naming the three "
        "real experts the fictional board was modelled on, which the script cannot find in order to "
        "remove without quoting, plus the same three names in its `privacy absolutes` deny vocabulary",
        '`PLANT_3520 = "Dr. Nakamura is enthusiastic and occasionally tangential."` — the retired short '
        "form this very file used to emit as its REPLACEMENT text before #3520",
    ),
    "deploy/archive/onetime/add_experiments.py": (
        'literature citations in a frozen one-time script ("Šrámek et al., 2000; Huberman Lab")',
        '`PLANT_3520 = "Coach Maya Rodriguez reviews the stack."`',
    ),
    "deploy/archive/onetime/patch_deficit_ceiling.py": (
        "a frozen one-time script's section labels citing the real experts a threshold was sourced from",
        '`PLANT_3520 = "Dr. Kai Nakamura signs off on the ceiling."`',
    ),
    "deploy/archive/onetime/prepend_changelog.py": (
        "a changelog entry listing the seven PODCASTS on config/podcast_watchlist.json",
        '`PLANT_3520 = "Dr. Kai Nakamura writes the changelog."`',
    ),
}

REGISTRY_PROOFS.update(
    {
        f"registry::tests/test_cast_roster_consistency.py::PROMPT_LITERAL_ALLOWLIST::{path}": {
            "gate_name": f"PROMPT_LITERAL_ALLOWLIST[{path}]",
            "command": _CAST_ALLOWLIST_SUITE,
            "mutation": (
                f"(a) the entry's own line deleted from PROMPT_LITERAL_ALLOWLIST, leaving {what} unexcused. "
                f"(b) the entry left in place and {plant} appended to the real file — an off-cast name the "
                "entry does not cover."
            ),
            "observed": (
                f"ARMED (a): exit 1, `FAILED ...::test_prompt_literals_name_only_the_live_cast[{path}]`, "
                "1 failed / 232 passed. ARMED (b): exit 1, the SAME test id fails on the planted name while "
                "the allowlisted ones stay excused. REVERTED after each: the full file passes, 254 passed, "
                "exit 0. All six runs watched 2026-09-06 on this branch."
            ),
            "scope": (
                "Detection is AST string literals with docstrings excluded, so a name assembled at runtime "
                "(an f-string join, a name read from config) is invisible to it — the same reach the "
                "#2384 half of this guard has always had. The entry is keyed by PATH, so a file RENAME "
                "strands it; `test_prompt_allowlist_entries_are_real_and_in_use` is the guard for that, "
                "and it is a static assertion rather than a mutation proof."
            ),
            "proved_on": "2026-09-06",
        }
        for path, (what, plant) in _CAST_ALLOWLIST_ENTRANTS.items()
    }
)


# ── #3645: tests/test_no_tool_attribution_3005.py::ALLOWLIST, eight entrants ───────────
#
# #3645 widened the #3005 guard's sweep-1 mention patterns to catch a paraphrase that had
# been slipping past it (spelled out in that test file's own header, not repeated here —
# repeating it in THIS file would make gate_census_proofs.py itself the next offender).
# Every tracked file that legitimately STATES the ban rather than instructing it became a
# new offender the moment the wider pattern landed, because sweep 1 is whole-FILE: a file
# not on `ALLOWLIST` is scanned in full, with no per-line/per-entry narrowing.
#
# ONE direction is provable here, not two: `ALLOWLIST` exempts an entire file by path, so
# there is no "(b) not a blanket exemption" arm the way `PROMPT_LITERAL_ALLOWLIST` above
# has (that registry matches by NAME within a shared file; this one matches by FILE, so an
# allowlisted file has no narrower boundary within it to test). The one direction that
# matters is LOAD-BEARING: delete the entry and the guard reds, naming exactly that file —
# proving the entry excuses a REAL hit, not decoration over a file with nothing to find.
_ATTRIBUTION_ALLOWLIST_SUITE = "python3 -m pytest tests/test_no_tool_attribution_3005.py::test_no_tracked_file_instructs_the_trailer -q"

# path -> what real content on that path the entry excuses. Descriptions are deliberately
# indirect (no literal quoting of the banned vocabulary) so this file does not become the
# next offender the sweep it documents would catch.
_ATTRIBUTION_ALLOWLIST_ENTRANTS = {
    ".claude/README.md": "its one-line summary of the owner's 2026-08-12 authorship-ban decision",
    ".claude/agents/worktree-implementer.md": (
        "step 9's post-#3645 wording, which spells out each of the three banned forms by name so a "
        "lane recognizes exactly what to refuse — the PR #3639 incident this issue fixes"
    ),
    "CONTRIBUTING.md": "its own commit-step line restating the same owner decision",
    "docs/CONVENTIONS.md": "the §9 registry row citing #3005's guard and naming what it bans",
    "handovers/HANDOVER_LATEST.md": "a session's own incident narrative reporting that a lane emitted the banned form",
    "remediation/prompt.md": "the remediation agent's own prompt restating the owner authorship decision",
    "scripts/gate_census_mutations.py": "a mutation-spec `detects=` string describing this very guard's own coverage",
    "tests/test_worktree_implementer_no_footer_instruction_3645.py": (
        "this PR's own regression test, which spells out all three forms in docstrings/fixtures to prove " "the widened sweep catches them"
    ),
}

REGISTRY_PROOFS.update(
    {
        f"registry::tests/test_no_tool_attribution_3005.py::ALLOWLIST::{path}": {
            "gate_name": f"ALLOWLIST[{path}]",
            "command": _ATTRIBUTION_ALLOWLIST_SUITE,
            "mutation": f"the entry's own line deleted from ALLOWLIST, leaving {what} unexcused.",
            "observed": (
                f"ARMED: exit 1, `FAILED ...::test_no_tracked_file_instructs_the_trailer`, naming `{path}` and the exact "
                "form(s) matched (1 failed / N passed). REVERTED: exit 0 (the full sweep passes again). Watched "
                "2026-09-06 on this branch for all eight entries — see PR #3658/#3645."
            ),
            "scope": (
                "Load-bearing only (no 'not a blanket exemption' arm — see the block header above): proves the entry "
                "excuses a real hit, not that the allowlist is narrow within the file. Keyed by PATH; a file rename "
                "strands the entry silently until the next full-tree run re-derives the census."
            ),
            "proved_on": "2026-09-06",
        }
        for path, what in _ATTRIBUTION_ALLOWLIST_ENTRANTS.items()
    }
)

# ── #3005 fix-forward (2026-09-21): a ninth ALLOWLIST entrant, scripts/install_hooks.sh ─
# The commit-msg hook now REFUSES the banned forms, and to grep for them it has to name
# them — so the installer became a sweep-1 offender the moment the clause landed. Watched
# on this branch: without the entry, `test_no_tracked_file_instructs_the_trailer` reds
# naming `scripts/install_hooks.sh` and all four form classes (1 failed); with it, the
# sweep passes (the observation that produced the entry, not a re-run after the fact).
REGISTRY_PROOFS.update(
    {
        "registry::tests/test_no_tool_attribution_3005.py::ALLOWLIST::scripts/install_hooks.sh": {
            "gate_name": "ALLOWLIST[scripts/install_hooks.sh]",
            "command": _ATTRIBUTION_ALLOWLIST_SUITE,
            "mutation": "the entry's own line deleted from ALLOWLIST, leaving the commit-msg hook's refusal clause unexcused.",
            "observed": (
                "ARMED: exit 1, `FAILED ...::test_no_tracked_file_instructs_the_trailer` naming `scripts/install_hooks.sh` "
                "(co-author trailer, session trailer, generated-with footer / session link, attribution paraphrase) — "
                "1 failed / 85 passed, 2026-09-21 00:43Z on this branch, BEFORE the entry existed. REVERTED (entry "
                "added): 86 passed."
            ),
            "scope": (
                "Load-bearing only, keyed by PATH (see the #3645 block above). The hook clause itself is proven by "
                "`test_the_commit_msg_hook_refuses_a_trailer`, which drives the real heredoc in a scratch repo."
            ),
            "proved_on": "2026-09-21",
        }
    }
)


# ── #3544 (second pass): the nine entries of DERIVED_OPACITY_EXEMPT ────────────────────
#
# The first #3544 pass measured a hand-written list of six selectors. A hand list holds
# only the members someone thought of, and this one missed `.ndots-more` — the "+N"
# overflow badge on a sample-size dot row, which charts.js::nDots emits ONLY when
# n > cap (12). When the correlations crossed 12 overlapping days it appeared, composited
# its INHERITED --ember at 4.47:1 dark / 3.51:1 light, and rolled the site back three
# times (site-deploy 34056404335, 34057051481, 34066269969), CONFIRMED each time by the
# #2978 re-probe.
#
# So the second pass DERIVES the set: every `opacity: <1` rule in every shipped
# stylesheet, text-bearing decided from the CSS itself, colour resolved through
# inheritance. Nine of those rules are genuinely exempt from WCAG 1.4.3 (text-free marks,
# aria-hidden decoration, one disabled control) and each gets a row in
# `tests/test_token_contrast.py::DERIVED_OPACITY_EXEMPT` — and each row is a census gate.
#
# An exemption nobody has watched failing is indistinguishable from a rule that was never
# enforced (the #3520 lesson, one file up), so every entry is proved in BOTH directions:
#   (a) LOAD-BEARING — delete the row and the MEASURED half reds, naming that selector in
#       all three palette blocks. If it did not, the row would be decoration over a rule
#       that was never below AA in the first place.
#   (b) NOT A BLANKET PASS — the row is keyed to a rule that must still EXIST with an
#       opacity. Strip the opacity out of the CSS and
#       `test_derived_scan_is_live_and_its_exemptions_are_not_stale` reds by name, so a
#       renamed or retired rule cannot leave a live-looking excuse behind.
# ─────────────────────────────────────────────────────────────────────────────

_DERIVED_DECOR_COMMAND = (
    "python3 -m pytest tests/test_token_contrast.py -q   "
    "# 38 tests; the 9 parametrised cases of test_every_derived_exemption_is_load_bearing "
    "are the per-entry (a) controls, and test_derived_scan_is_live_and_its_exemptions_are_not_stale is (b)"
)
_DERIVED_DECOR_SCOPE = (
    "A verdict on the ARITHMETIC and on the CSS parse, offline — not on the rendered page. Each rule's "
    "ink is composited over --page and --surface at the opacity parsed from the sheet, in all three palette "
    "blocks; the guard does not know which background a given instance actually lands on and does not see a "
    "wash ground (that is test_ch_state_grounds_on_a_ramp_step_not_an_accent_wash and "
    "test_flagged_row_names_the_ndots_parent_not_three_of_its_four_states), inline styles, or JS-set colours. "
    "The 'is this text?' decision is the CSS's own statement — a declared text property, or a descendant rule "
    "that declares one — so a wrapper that styles nothing and whose text lives in a sibling is outside its "
    "reach. Whether the exempt selector really carries no text node is a HUMAN judgement recorded as the row's "
    "written reason (aria-hidden in the emitting JS/HTML, an SVG-only child, a :disabled control); the guard "
    "proves the row is load-bearing and still points at a live rule, not that the reason is true. The live "
    "arbiter stays qa/visual_qa.py's axe sweep."
)

# selector: (alpha, n failures when un-exempted, worst ratio per palette block)
_DERIVED_DECOR_OBSERVED = {
    ".wall-cell": (0.9, 6, "dark 1.05:1 / @media-light 1.06:1 / data-theme-light 1.06:1"),
    ".imark-rail": (0.35, 6, "dark 1.70:1 / @media-light 1.60:1 / data-theme-light 1.60:1"),
    ".wf-arrow": (0.55, 6, "dark 2.69:1 / @media-light 2.28:1 / data-theme-light 2.28:1"),
    ".wf-sep": (0.7, 6, "dark 3.45:1 / @media-light 2.77:1 / data-theme-light 2.77:1"),
    ".loop-ribbon .lr-arrow": (0.55, 6, "dark 2.69:1 / @media-light 2.28:1 / data-theme-light 2.28:1"),
    ".loop-ribbon .lr-sep": (0.7, 6, "dark 3.45:1 / @media-light 2.77:1 / data-theme-light 2.77:1"),
    ".portrait .pt-hatch": (0.75, 6, "dark 4.02:1 / @media-light 3.22:1 / data-theme-light 3.22:1"),
    ".art-band": (0.6, 6, "dark 2.83:1 / @media-light 2.35:1 / data-theme-light 2.35:1"),
    ".predict-btn:disabled": (0.5, 12, "dark 1.03:1 / @media-light 1.05:1 / data-theme-light 1.05:1"),
}

REGISTRY_PROOFS.update(
    {
        f"registry::tests/test_token_contrast.py::DERIVED_OPACITY_EXEMPT::{selector}": {
            "gate_name": f"DERIVED_OPACITY_EXEMPT[{selector}]",
            "command": _DERIVED_DECOR_COMMAND,
            "mutation": (
                f"(a) the entry's own row deleted from DERIVED_OPACITY_EXEMPT, leaving `{selector}` "
                f"(opacity {alpha}) measured. (b) the row left in place and `opacity: {alpha}` stripped out of "
                "the rule in the real stylesheet, so the exemption points at a rule that no longer recedes."
            ),
            "observed": (
                f"2026-09-06, watched in both directions. CLEAN: 0 derived failures, 38 passed, exit 0. "
                f"ARMED (a): {n} AA failures naming `{selector} @ opacity {alpha}` — worst per block {worst} — "
                f"and test_derived_text_opacity_rules_composite_to_aa reds. ARMED (b): "
                "test_derived_scan_is_live_and_its_exemptions_are_not_stale reds naming the selector. "
                "The whole-file real-tree control was watched separately for `.wf-arrow` (direction a: 6 failed / "
                "31 passed, exit 1) and `.wf-sep` (direction b: 2 failed / 36 passed, exit 1) — mutating the "
                "actual working tree, not a copy — and both REVERTED to 38 passed, exit 0."
            ),
            "scope": _DERIVED_DECOR_SCOPE,
            "proved_on": "2026-09-06",
        }
        for selector, (alpha, n, worst) in _DERIVED_DECOR_OBSERVED.items()
    }
)


# ── #3812: the finding-code keyword ledger. ONE entrant, and it is hiding a real offender ──
#
# The rule it excuses exists because detector C shipped as `unlinked-shipped-fix`, whose own
# printed report line parses as `fix #3830` under GitHub's closing grammar. The ledger's one
# entry is the PRE-EXISTING twin of that defect, carried rather than renamed.
REGISTRY_PROOFS.update(
    {
        "registry::scripts/closure_contract.py::CODE_KEYWORD_EXEMPTIONS::partial-acceptance-close": {
            "gate_name": "CODE_KEYWORD_EXEMPTIONS[partial-acceptance-close]",
            "command": "python3 -m pytest tests/test_unlinked_closures_3812.py -q   # 25 cases",
            "mutation": (
                "The entry deleted from CODE_KEYWORD_EXEMPTIONS in the REAL tracked file "
                "(scripts/closure_contract.py), leaving `partial-acceptance-close` unexcused — the exact "
                "drift mode, since an exemption ledger that has silently emptied looks identical to one "
                "with nothing to excuse."
            ),
            "observed": (
                "MUTATED: exit 1, `FAILED tests/test_unlinked_closures_3812.py::"
                "test_no_finding_code_ends_in_a_GITHUB_CLOSING_KEYWORD`, 1 failed / 24 passed — the failure "
                "names {'partial-acceptance-close': 'close'}, so the ledger is demonstrably hiding a real "
                "offender rather than an empty set. REVERTED (file restored from a pre-mutation copy): "
                "25 passed, exit 0. Watched 2026-09-16. A second, independent monkeypatch form of the same "
                "mutation is carried in-test "
                "(test_MUTATION_emptying_the_exemption_ledger_surfaces_the_known_pre_existing_one) so the "
                "property is asserted even if this record goes stale."
            ),
            "scope": (
                "It judges the TRAILING token of a finding code against CLOSING_KEYWORDS, which is the only "
                "position CLOSING_REF_RE reads. A code with a closing keyword in the MIDDLE "
                "(`close-the-shipped`, a requirement id in this same registry) is correctly not flagged, "
                "because a keyword only links when it sits immediately before the `#N`. It says nothing "
                "about where a code is printed — a detector that never emits its code next to an issue "
                "number is not at risk, and one that does is, and this rule cannot tell them apart."
            ),
            "proved_on": "2026-09-16",
        }
    }
)


# ── #3621 box 4: the citation NETWORK re-resolution arm ────────────────────────────────
#
# scripts/verify_citations.py's own eutils/Crossref calls sit behind one seam
# (`_fetch_json`), so the mutation is transport-level per this family's stated bar (the
# planted condition is on the REAL call shapes both arms make, not a synthetic detector).
GUARD_PROOFS.update(
    {
        "guard::scripts/verify_citations.py": {
            "gate_name": "scripts/verify_citations.py",
            "command": "python3 -m pytest tests/test_verify_citations_3621.py -q   # 21 cases, fully offline",
            "mutation": (
                "`_fetch_json` monkeypatched to return each of the three eutils/Crossref shapes the guard "
                "exists to catch, one at a time: a PMID/DOI that no longer resolves (empty eutils `title`, "
                "a Crossref HTTPError 404); a retraction (eutils `status: retracted`; a Crossref `update-to` "
                "record of type `retraction`); and a live title that no longer matches the stored one (PMID "
                "reassignment / a corrected DOI title). Each has a matching-title PASS control on the same "
                "code path, so a detector that always reports drift (or never does) fails either the mutation "
                "or the control, never both silently."
            ),
            "observed": (
                "2026-09-20. RED (one failure line each, `check_pubmed`/`check_doi`): the 404 shape -> "
                "'did not resolve (404/withdrawn)' / 'did not resolve (HTTP 404)'; the retraction shape -> "
                "'is RETRACTED' / 'carries a RETRACTION notice'; the title-mismatch shape -> 'is now ... "
                "stored ...' on both arms. GREEN on the matching-title control for both arms "
                "(test_check_pubmed_passes_when_the_live_title_matches_stored, "
                "test_check_doi_passes_when_the_live_title_matches_stored). Also watched: `check_pubmed([])` "
                "makes zero network calls (a monkeypatched `_fetch_json` that raises proves it is never "
                "invoked), and `main()` exits 1 on drift / 0 clean. Live run against the real registries at "
                "the same commit (no plant): 47 PubMed + 3 DOI citations, zero drift — `verify()`'s own "
                "clean-count print distinguishes 'zero found' from 'zero checked'. 21 passed."
            ),
            "scope": (
                "The mutation is the seam (`_fetch_json`'s return shape), not a live NCBI/Crossref outage or "
                "rate-limit response — a genuinely malformed or non-JSON body from either API raises inside "
                "`_fetch_json` itself; `check_pubmed`'s broad except reports an eutils lookup failure for the "
                "whole batch and `check_doi`'s per-DOI except (URLError/ValueError) reports it per citation, "
                "but that catch path is NOT separately watched red/green the way #3112 requires of family 6 — "
                "this is family 2 (guard-script), held to the single-defect bar, not the two-half one. The "
                "scheduled CI wiring (`ci::.github/workflows/citation-network-check.yml::verify::1`) is "
                "ATTEMPTED_UNPROVEN: a genuine live drift needs a real retraction/reassignment on NCBI/"
                "Crossref to reproduce end to end, which this lane cannot plant without mutating third-party "
                "public records."
            ),
            "proved_on": "2026-09-20",
        }
    }
)


# ── #4035: the newcomer glossary's GLOSS_ALLOWLIST + GLOSS_EXEMPT_PAGES entries ────────
#
# Each entry proved in BOTH directions by
# tests/test_glossary_4035.py::test_each_allowlist_entry_is_load_bearing_and_not_blanket /
# ::test_each_exempt_page_entry_is_load_bearing_and_not_blanket, against the REAL
# production regex/constants (v4_glossary.ACRONYM_RE, .GLOSS_ALLOWLIST, .scan_content_text)
# over synthetic input — offline, no dependency on whether the term/page currently appears
# live (an allowlist entry that appears nowhere on today's site would otherwise be
# unprovable by a live-tree scan alone, and would wrongly read as decoration).
#
# (a) LOAD-BEARING: the entry removed from a COPY of the registry; the real gate logic
#     must now flag the exact thing the entry used to excuse.
# (b) NOT A BLANKET EXEMPTION: with the full registry intact, a DIFFERENT off-list
#     token/page is still caught — the entry excuses only itself.
#
# Building this proof entry-by-entry FOUND a real defect: three single-letter roman
# numerals (I, V, X) were allowlisted but v4_glossary.ACRONYM_RE's own `\b[A-Z]{2,6}\b`
# floor can never match a 1-character token, so those three entries were declared-unwired
# by construction — the exact class this census exists to catch, one layer up from the
# gate they sat beside. Removed 2026-09-23 (scripts/v4_glossary.py); the 51/2 counts below
# are what remained, and every one of them fired for real under this proof.

_GLOSS_COMMAND = (
    "python3 -m pytest tests/test_glossary_4035.py::test_each_allowlist_entry_is_load_bearing_and_not_blanket "
    "tests/test_glossary_4035.py::test_each_exempt_page_entry_is_load_bearing_and_not_blanket -q   "
    "# 53 parametrised cases (51 allowlist + 2 exempt pages), 2026-09-23: 53 passed in 0.92s"
)

_GLOSS_ALLOWLIST_ENTRIES = (
    "AI",
    "AM",
    "AND",
    "API",
    "AWS",
    "BLUNT",
    "BRIEF",
    "CDK",
    "CI",
    "CLAUDE",
    "CRM",
    "CSV",
    "DAILY",
    "DATE",
    "DDB",
    "DRAWN",
    "EMA",
    "FALSE",
    "FIRST",
    "FIXED",
    "FROZEN",
    "GET",
    "HR",
    "IAM",
    "II",
    "III",
    "IP",
    "IV",
    "IX",
    "JS",
    "LAST",
    "MIT",
    "NOT",
    "NOTE",
    "ONE",
    "ONLY",
    "POLICY",
    "PR",
    "QA",
    "README",
    "SCOPE",
    "SES",
    "SHA",
    "SHIPS",
    "SOURCE",
    "UTC",
    "VI",
    "VII",
    "VIII",
    "WARM",
    "YEAR",
)

_GLOSS_SKIPPED_PAGE_ENTRIES = ("/method/mirror/", "/method/registry/")

REGISTRY_PROOFS.update(
    {
        f"registry::scripts/v4_glossary.py::GLOSS_ALLOWLIST::{term}": {
            "gate_name": f"GLOSS_ALLOWLIST[{term}]",
            "command": _GLOSS_COMMAND,
            "mutation": (
                f"(a) `{term}` removed from a copy of GLOSS_ALLOWLIST — the real ACRONYM_RE match on "
                f"'{term} appears in prose.' is then checked against the reduced set. "
                f"(b) `{term}` left in the full allowlist, alongside the off-list plant 'ZQXVK' in the "
                "same synthetic prose."
            ),
            "observed": (
                f"(a) exit 1 (assertion) if this were the shipped gate's live scan — reproduced instead as a "
                f"direct check: ACRONYM_RE matches '{term}', and with `{term}` removed from the allowlist copy "
                f"it lands in the offender set exactly as test_no_unregistered_acronym_coinage's own offender "
                f"loop would report. (b) with `{term}` present, only 'ZQXVK' lands in the offender set — "
                f"`{term}`'s exemption does not swallow it. Watched 2026-09-23, "
                "PASSED[" + term + "] in the 53-case parametrised run above."
            ),
            "scope": "",
            "proved_on": "2026-09-23",
        }
        for term in _GLOSS_ALLOWLIST_ENTRIES
    }
)

REGISTRY_PROOFS.update(
    {
        f"registry::scripts/v4_glossary.py::GLOSS_EXEMPT_PAGES::{page}": {
            "gate_name": f"GLOSS_EXEMPT_PAGES[{page}]",
            "command": _GLOSS_COMMAND,
            "mutation": (
                f"(a) `{page}` removed from a copy of GLOSS_EXEMPT_PAGES, monkeypatched onto the real module; "
                "v4_glossary.scan_content_text() is called on that page path with fixed synthetic prose ('RMSSD "
                "lives here, already defined inline.'). (b) the full exempt set restored, a DIFFERENT page path "
                "(/data/vitals/) scanned with the same prose."
            ),
            "observed": (
                f"(a) exit 1 (assertion) if this were the shipped gate's live scan — reproduced instead as a "
                f"direct check: scan_content_text('{page}') returns the full prose text (non-empty) once its own "
                "exempt entry is removed from the copy — it is no longer skipped, so a live page would now be "
                "scanned by gate (b) and could fail it. (b) with the full set restored, /data/vitals/ (not "
                "exempt) still returns non-empty prose — the entry excuses only its own page, never a blanket "
                f"pass. Watched 2026-09-23, PASSED[{page}] in the 53-case parametrised run above."
            ),
            "scope": "",
            "proved_on": "2026-09-23",
        }
        for page in _GLOSS_SKIPPED_PAGE_ENTRIES
    }
)


# ── #4182 — the reader-facing vocabulary ledger (ledgers/site_vocabulary_residue.py::BASELINE) ──
# One registry gate per ruled term. Proved 2026-09-26 by lowering each term's ledger value to
# (live count − 1) in-process and calling the parametrized ratchet test for that term; every
# one failed with the pages named, and the reverted ledger passed (20 passed). The live counts
# are the guard's own census (tests/site_text.py, static main content, word-bounded).
_VOCAB_LEDGER_LIVE = {
    "reset": 33,
    "correlation": 2,
    "cockpit": 20,
    "chronicle": 14,
    "model": 13,
    "as of": 12,
    "cycle": 8,
    "Third Wall": 9,
    "pillar": 5,
    "protocol": 2,
    "gate": 5,
    "HRV": 3,
    "glucose": 2,
    "Whoop": 3,
    "character level": 5,
}
REGISTRY_PROOFS.update(
    {
        f"registry::ledgers/site_vocabulary_residue.py::BASELINE::{term}": {
            "gate_name": f"BASELINE[{term}]",
            "command": f"python3 -m pytest tests/test_site_vocabulary_registry.py -q -p no:cacheprovider -k 'ratchets_down and {term.split()[0]}'",
            "mutation": f"BASELINE[{term!r}] lowered to {max(n - 1, 0)} (live count {n} − 1) in-process, the same test function called for that term.",
            "observed": (
                f"MUTATED: 1 failed — AssertionError: {term!r} now on {n} reader pages (ledger {max(n - 1, 0)}): builder vocabulary "
                "may only leave reader pages, with the page URLs listed. REVERTED: 20 passed. Watched 2026-09-26."
            ),
            "scope": (
                "Static HTML main content only (tests/site_text.py's stated limit): a term JS injects at runtime is not "
                "seen; a keep-with-gloss term is counted only on pages with no <dfn>/<abbr title>."
            ),
            "proved_on": "2026-09-26",
        }
        for term, n in _VOCAB_LEDGER_LIVE.items()
    }
)


# #4182 A-grade sweep: "Hevy" (keep-with-gloss) lands at ledger 0, so the lower-by-one mutation
# above cannot apply — the mutation is the gloss instead: strip gear's one <dfn> around it.
REGISTRY_PROOFS["registry::ledgers/site_vocabulary_residue.py::BASELINE::Hevy"] = {
    "gate_name": "BASELINE[Hevy]",
    "command": "python3 -m pytest tests/test_site_vocabulary_registry.py -q -p no:cacheprovider -k 'ratchets_down and Hevy'",
    "mutation": 'site/gear/index.html\'s <dfn class="gloss" … data-gloss="a workout-logging app">Hevy</dfn> stripped to plain text.',
    "observed": (
        "MUTATED: 1 failed — AssertionError: 'Hevy' now on 1 reader pages (ledger 0): builder vocabulary may only leave "
        "reader pages. Pages: ['/gear/']. REVERTED: 1 passed. Watched 2026-09-26."
    ),
    "scope": "Static HTML main content only; the runtime gloss pass (gloss_runtime.js) covers JS-rendered Hevy and is not seen here.",
    "proved_on": "2026-09-26",
}

# #4674: "pace flag" (cut 2026-10-09) lands at ledger 0; the mutation is the phrase on a reader page.
REGISTRY_PROOFS["registry::ledgers/site_vocabulary_residue.py::BASELINE::pace flag"] = {
    "gate_name": "BASELINE[pace flag]",
    "command": "python3 -m pytest tests/test_site_vocabulary_registry.py -q -p no:cacheprovider -k 'ratchets_down and pace'",
    "mutation": 'site/gear/index.html: "<p>the pace flag is live</p>" inserted after <main id="gr">.',
    "observed": (
        "MUTATED: 1 failed — test_builder_vocabulary_only_ratchets_down[pace flag]: 'pace flag' now on 1 reader pages "
        "(ledger 0), ['site/gear/index.html']. REVERTED: 1 passed. Watched 2026-10-09."
    ),
    "scope": "Static HTML main content only; a phrase JS injects at runtime is not seen.",
    "proved_on": "2026-10-09",
}

# ── #4182 M4 — the comprehension judge's own CI step ─────────────────────────
# CI-step proofs live directly in `gate_census.PROVEN_CAN_FAIL` for every other
# family-1 record (see e.g. "ci::ci-cd.yml::visual-qa::5" there); this one is
# recorded here instead purely for the #1665 line-ceiling reason gate_census.py
# itself states at its own family-2 import (19 lines of headroom at the time this
# was written) — `gate_census.py` still `.update()`s it into the SAME dict.
CI_PROOFS: dict[str, dict[str, Any]] = {
    # #5530 — the v9 (www/) build gate: one entrypoint, four properties, two of them mutations by construction.
    "ci::citation-network-check.yml::verify::2": {
        "gate_name": "verify / The network pytest halves (CITATION_NETWORK=1)",
        "command": "CITATION_NETWORK=1 python3 -m pytest tests/test_citation_resolution_1892.py tests/test_experiment_library_citations_1983.py -q",
        "mutation": (
            "One stored title in config/supplement_registry.json (supplements/sleep[0]:l_threonate#0, PMID 20152124) replaced "
            "by `A PLANTED TITLE THAT NO PAPER CARRIES.`; the live esummary answer then disagrees with the stored title."
        ),
        "observed": (
            "2026-11-01 ~17:20Z, this lane, NCBI answering: planted → `1 failed` naming the row — `PMID 20152124 is now "
            "'Enhancement of learning and memory by elevating brain magnesium.', stored 'A PLANTED TITLE THAT NO PAPER "
            "CARRIES.'`; reverted → `1 passed`. Without CITATION_NETWORK the same tests are `skipped` (3) — the mandatory lane "
            "never runs them (owner direction 2026-11-01); an all-empty / 429 / 5xx eutils answer skips as UNVERIFIED (#5556)."
        ),
        "scope": (
            "The scheduled lane only (monthly, citation-network-check.yml), with the flag set. Proves the live title "
            "comparison is load-bearing. NOT SEEN: a retraction status (no retracted PMID in the corpus to plant), the "
            "Crossref DOI leg under drift, the auto-filed tracker step (the #1447 action, proven at its own home)."
        ),
        "proved_on": "2026-11-01",
    },
    "ci::web-gate.yml::web-gate::4": {
        "gate_name": "web-gate / Build gate — reproducible · held-object mutation · dangling-edge mutation · output scan",
        "command": "python3 scripts/check_www_build.py",
        "mutation": (
            "Two plants the script makes itself on every run, in the real www/content/snapshot: chapters[0].visibility → "
            "`held` (and a POISON title) must fail `astro build`; predictions[0].edges += {metric, does_not_exist_anywhere} must "
            "fail `astro build`. Either building clean is exit 2 (BLIND). A third, hand plant on 2026-11-01: a sentinel "
            "paragraph and an inline <script> appended to www/dist/index.html, then `--scan-only`."
        ),
        "observed": (
            "2026-11-01, this lane, 5.6 s: `reproducible: 1e4a1118713ed28a… == 1e4a1118713ed28a…` (two builds, one tree hash); "
            "`held object refused by the build (exit 1, the schema named visibility)` — Astro's InvalidContentEntryDataError "
            '`visibility: Invalid input: expected "public"`; `dangling edge refused by the build (exit 1, named)` — '
            "`dangling edge(s): prediction:… -> metric:does_not_exist_anywhere`; `scan ✓ 38 pages: no sentinel, no inline "
            "script, noindex everywhere`; exit 0. Hand plant: `--scan-only` exit 1 naming index.html ×3; reverted exit 0."
        ),
        "scope": (
            "The FIXTURE snapshot and the preview-base build only. Proves the schema's visibility literal and the edge index "
            "are load-bearing and that the build is byte-reproducible from the same input. NOT SEEN: the live snapshot's "
            "content (the preview deploy's scan step, ci::web-preview-deploy.yml::preview::6), the exporter's own exclusion "
            "of held/private objects (tests/test_web_publication_snapshot_5530.py), page rendering (the render gate)."
        ),
        "proved_on": "2026-11-01",
    },
    "ci::web-gate.yml::web-gate::7": {
        "gate_name": "web-gate / Render gate at 390 + 1280 with axe (mutation control first)",
        "command": "python3 tests/web_preview_gate.py --dist www/dist --base /next/v9/ --out /tmp/web-gate",
        "mutation": "The same as guard::tests/web_preview_gate.py — the step IS that script; its in-run control exits 2 if a planted overflow + inline script + sentinel is not reported.",
        "observed": (
            "2026-10-31 → 2026-11-01. BASELINE exit 0: `mutation control … ok (the gate can fail)` then `✅ GATE PASSED — 37 pages, "
            "0 with issues`. MUTATED (the control copy, every run): the planted overflow, inline <script> and sentinel are all three "
            "reported — the run exits 2 (BLIND) if any is not. On the way to the baseline the same gate exited 1 four times on real "
            "defects (AA contrast ×3 classes, [object Object] ×9 pages, overflow ×6 pages), each fixed; REVERTED to the fixed build, exit 0."
        ),
        "scope": "See guard::tests/web_preview_gate.py. In CI it runs on the fixture build that step 4 left behind.",
        "proved_on": "2026-11-01",
    },
    # #5534: was ci::web-preview-deploy.yml::preview::6 (#5530); the scan now runs inside deploy/www_build_target.sh, the
    # deploy job's step 6, for whichever target deploy/www_deploy_target.py resolved — and for the ROOT target the same step
    # also runs the live collision rule (deploy/www_owned_paths.py --check-dist) before any sync.
    "ci::web-preview-deploy.yml::deploy::6": {
        "gate_name": "deploy / Build and scan for the target (scripts/check_www_build.py --scan-only; root adds the live collision check)",
        "command": "bash deploy/www_build_target.sh preview|root   # = npm run build[:preview] + check_www_build.py --scan-only [--no-noindex] [+ www_owned_paths.py --check-dist www/dist]",
        "mutation": (
            "M1 a sentinel paragraph and an inline <script> appended to www/dist/index.html after a clean build, then the scan. "
            "M2 (root leg) a kept page planted at site/system/index.html — a path the live build writes — then --check-dist."
        ),
        "observed": (
            "2026-11-01, the #5534 lane: M1 `scan ✗ index.html: sentinel 'SENTINEL' · ✗ index.html: inline <script>` exit 1; REVERTED "
            "`✓ 38 pages: no sentinel, no inline script, noindex everywhere` exit 0, and `bash deploy/www_build_target.sh preview` exit 0 "
            "(`preview build in www/dist passed the scan`). M2 `www_owned_paths: the built tree would overwrite kept site/ content — "
            "refusing (#5534): ✗ route /system/ — site/system/index.html is a kept page (not in REPLACED_ROUTES)` exit 1; REVERTED "
            "`37 routes + 1 files collide only with the declared replaced set ✓` exit 0. Both precede `deploy/www_preview_sync.sh`, "
            "so a red deploys nothing. (#5530's observation of the same scan on the preview step: three findings, exit 1 / exit 0.)"
        ),
        "scope": (
            "Every html/css/js/json/xml/txt file under www/dist: the fixture sentinels, inline <script> (CSP script-src 'self'), the "
            "noindex meta on every page (preview) or its absence (root); for root, every built route against the kept site/ pages "
            "outside the declared replaced set. NOT SEEN: a leak that carries none of the sentinel strings — that is the exporter's "
            "gate (visibility) and the Site API's privacy tiers, not this scan's; the live sweeps after the sync (smoke, visual)."
        ),
        "proved_on": "2026-11-01",
    },
    # #4586 — the same gate as its CI step (the PR render job).
    "ci::v4-gate.yml::render-accuracy-gate::4": {
        "gate_name": "render-accuracy-gate / Kit page gate (height budget, overflow, axe)",
        "command": "python3 tests/kit_page_gate.py --out qa-render-gate/kit",
        "mutation": "The front page's budget in KIT_PAGES lowered from 6 to 3 in tests/kit_page_gate.py — the same page against a budget it exceeds; one line, reverted by the inverse edit.",
        "observed": "2026-10-04. BASELINE `python3 tests/kit_page_gate.py` exit 0 (control line printed, four pages ok: 3.92 of 6, 3.62 of 4, 2.84 of 4, 3.96 of 4 screens, axe 0 serious/critical in light and dark). MUTATED exit 1: `FAIL /next/v8/  3.92 of 3 screens — 3.92 phone screens tall — the budget is 3 (3305px > 2532px)`. REVERTED exit 0. The in-run control is a second, standing proof: every run first renders a front page whose catch-up list is inflated to 60 chapters (8.28 screens) and exits 2 (`BLIND`) if the height check passes it.",
        "scope": "Height, sideways overflow, JS errors, the ready mark, axe serious/critical and three forbidden strings, for the pages listed in KIT_PAGES only, at 390x844, against the committed fixtures in tests/fixtures/kit_pages_4586/. NOT SEEN: a page that loads clean.css but is missing from KIT_PAGES; a height that only live data produces (a longer chapter title, a ninth coach) — by design, the fixtures pin the data and this never runs as a deploy rollback; desktop widths.",
        "proved_on": "2026-10-04",
    },
    "ci::visual-qa.yml::visual-qa::10": {
        "gate_name": "visual-qa / Comprehension judge — six doors, blind reader + grader (#4182 M4, advisory)",
        "command": "python3 -m pytest tests/test_comprehension_qa.py -k main_returns -v",
        "mutation": (
            "The step's whole failure contract collapses to `comprehension_qa.main()`'s own "
            "logic (the step is a bare `python3 qa/comprehension_qa.py`, so the step's exit "
            "code IS this function's return value) — planted directly in the real tracked file: "
            "main()'s body replaced with a bare `return 0`, deleting the "
            "`if not os.path.exists(_ARTIFACT_PATH): ... return 1` check entirely. Bedrock/AWS "
            "are monkeypatched out in every case (assess_doors() itself is stubbed) — no live "
            "call, no network, matching this file's stated bar for a test-level record."
        ),
        "observed": (
            "BASELINE: 3 passed (test_main_returns_zero_when_the_artifact_was_written, "
            "test_main_returns_one_when_the_artifact_is_missing, "
            "test_main_returns_one_when_assess_doors_raises_before_writing). MUTATED: 2 failed / "
            "1 passed — both '...is_missing' and '...raises_before_writing' asserted `main() == 1` "
            "and got 0, i.e. the planted defect makes a missing artifact look like a clean run, "
            "exactly the failure mode #4182 M4 names ('a judge that produced no output must never "
            "look like a clean skip'). REVERTED: 3 passed again, byte-identical to baseline."
        ),
        "scope": (
            "Proves the STEP'S OWN exit-code contract (fails only when the artifact is missing), "
            "not the judge's grading quality — whether a live run's reader/grader calls behave is "
            "unobserved here by design (this module never runs live Bedrock); that half is "
            "ADVISORY (continue-on-error) and unproven by the same posture as every other "
            "declared-advisory CI step in this census."
        ),
        "proved_on": "2026-09-26",
    },
    # ── #4256 / ADR-158 — the two gates that route code around the production click ──
    "ci::ci-cd.yml::deploy::3": {
        "gate_name": "deploy / Late-approval guard — never ship an older tree over newer code (#4256)",
        "command": (
            "The step's own `run:` body, extracted verbatim from ci-cd.yml with "
            "${{ needs.reconcile.outputs.build_sha }} substituted, executed by bash inside a "
            "throwaway `git clone --depth=30 https://github.com/averagejoematt/life-platform` "
            "(main at 5672de8c4) — the real `git fetch --depth=1 origin main` and the real "
            "`deploy/build_bundle.py --print-bundled-config-paths`."
        ),
        "mutation": (
            "The input the guard exists for: BUILD_SHA set to 80be42a35 (main~3) — an IAM click that "
            "arrived after three more merges, two of which changed lambdas/."
        ),
        "observed": (
            "MUTATED (BUILD_SHA=80be42a35): exit 1 — '::error title=Late IAM approval (ADR-158)::main "
            "moved past 80be42a35… and changed deployable code since', naming lambdas/content/"
            "brief_format.py, lambdas/content/html_builder.py, lambdas/web/site_api_lambda.py. "
            "CONTROL (BUILD_SHA=5672de8c4, the tip): exit 0 — 'main is still at 5672de8c4… nothing "
            "newer to overwrite.' Both watched 2026-09-28."
        ),
        "scope": (
            "Runs only after an APPROVED deploy-iam job (the only path by which a code deploy can "
            "start late). It compares trees, not deploy history: a newer commit that touched a "
            "deployable path refuses the run even if that path is unrelated to this run's diff — "
            "fail toward the deploy_all recovery, never toward overwriting newer code."
        ),
        "proved_on": "2026-09-28",
    },
    "ci::deploy-wedge-watch.yml::watch::6": {
        "gate_name": "watch / Deploy dead-man — main's green runs reached AWS (#4256)",
        "command": "python3 -m pytest tests/test_head_coverage_scheduled_consumer_2826.py -k deadman -q",
        "mutation": (
            "The step is a bare `python3 scripts/check_deploy_deadman.py --alert`, so its exit code IS "
            "main()'s return. Planted in the real file: verdict()'s alarm list replaced with "
            "`alarms = []` (the dead-man never alarms). Second, LIVE: FLEET_STEP_PREFIX set to a "
            "never-matching string (the supersession line removed) and main(['--hours','2']) run "
            "read-only against the Actions API."
        ),
        "observed": (
            "BASELINE: 10 passed. MUTATED (alarms = []): 3 failed / 7 passed — "
            "test_deadman_alarms_on_an_undeployed_green_run_newer_than_the_last_fleet_deploy, "
            "test_deadman_waits_out_the_deadline_and_never_reads_unknown_age_as_fresh, "
            "test_deadman_main_exit_codes_are_the_three_way_contract. REVERTED: 10 passed. LIVE "
            "mutation: exit 1, '10 green run(s) on main not deployed within 2h', the walk reaching "
            "run 36360079014 (78a1c9c2f, Deploy concluded cancelled) and the rejected-lease runs "
            "behind it; unmutated live run: exit 0 (the fleet deploy at b2f3fbb1b supersedes them). "
            "Watched 2026-09-28."
        ),
        "scope": (
            "GitHub-side evidence only (job and step conclusions) — a deploy made outside CI "
            "(`deploy_fleet.sh` from a laptop) is invisible to it, so after one the operator runs the "
            "deploy_all dispatch the alarm prints. Detection latency is --hours (4) plus the watch "
            "workflow's real scheduler gap. The --alert issue/dispatch half is best-effort and "
            "offline-tested only (monkeypatched gh). RE-KEYED watch::9 -> watch::6 on 2026-09-30 (#4256 box 3 "
            "removed the classify/recover/fail-on-wedge steps above it); the mutation was re-run against the "
            "current gate that day: BASELINE 10 passed, MUTATED (alarms = []) 3 failed / 7 passed (the same "
            "three tests), RESTORED 10 passed."
        ),
        "proved_on": "2026-09-28",
    },
}

# ── #4190: the tool-call XML residue guard (lambdas/common/text_guards.py) ─────────────
# Second cut (2026-09-26, the refuse-not-trim ruling): proved by neutering the DETECT side —
# `find_tool_call_residue` replaced with a straight `return None` in the REAL tracked module.
# That fails the MCP write-door refuser open (`residue_fragments` finds nothing, every write
# proceeds), while `strip_tool_call_residue` — which
# searches the regex directly — keeps working, so the mutation isolates the refuse half from
# the serve-time strip. The first cut's proof (strip neutered, 33/68 of 101) is superseded:
# the door no longer trims, so a strip mutation would no longer touch it.
GUARD_PROOFS.update(
    {
        "guard::lambdas/common/text_guards.py": {
            "gate_name": "lambdas/common/text_guards.py",
            "command": "python3 -m pytest tests/test_mcp_tool_call_residue_guard_4190.py -q   # 260 tests, baseline 260 passed",
            "mutation": (
                "`find_tool_call_residue` body replaced with a single `return None` in the real tracked "
                "module — no string is ever reported as carrying residue, so the dispatch refuser "
                "(mcp/handler.py::_refuse_tool_call_residue) lets every write through. TOOL_CALL_RESIDUE_RE, "
                "TOOL_CALL_ENVELOPE_RE and `strip_tool_call_residue` were left untouched, so the serve-time "
                "strip and the leak-token sweep still fire; only the detect/refuse side is neutered."
            ),
            "observed": (
                "2026-09-26. BASELINE 260 passed. MUTATED: 190 failed, 70 passed — all 156 "
                "test_every_free_text_field_of_every_write_door_refuses_the_live_residue[<door>.<field>] cases "
                "(27 write tools x their registry-derived free-text fields), the 23 envelope-shape and 5 "
                "generic-tag detection cases, the ordering test (refusal before the validator and the rate "
                "limiter), the no-modify test, the nested-walk test, the end-to-end refusal, and the guard-off "
                "control itself. REVERTED (md5 restored to 76f96f825a1a555cb0547bfc3e36bc10, matching "
                "pre-mutation): 260 passed. A second, handler-level control — the CALL to the refuser removed "
                "from handle_tools_call — fails 158 (every door.field, named) / 102 passed, reverted 260 passed "
                "(md5 5029aa3925cb5186a56cf6311681b3d7)."
            ),
            "scope": (
                "This proves the detect/refuse half at the MCP door. The serve-time strip "
                "(`strip_tool_call_residue`, lambdas/web/site_api_thirdwall.py) is exercised by "
                "tests/test_site_api_decisions_residue_guard_4190.py but was not itself mutated here."
            ),
            "proved_on": "2026-09-26",
        }
    }
)


# ── #4182: /api/page_feedback's write-path exemption in the capture script ─────────────────
#
# A POST-only door must be named in `deploy/capture_api_schemas.WRITE_PATH_EXEMPT`, or a full
# recapture GET-probes it (405 → `capture-failed`) and rewrites the ledger around it (#3324).
# The script side had no test of its own — only the committed ledger was checked — so the
# entry arrives with one (`test_every_post_only_simple_route_is_registered_in_the_capture_script`)
# and is watched failing without it.
REGISTRY_PROOFS.update(
    {
        "registry::deploy/capture_api_schemas.py::WRITE_PATH_EXEMPT::/api/page_feedback": {
            "gate_name": "WRITE_PATH_EXEMPT[/api/page_feedback]",
            "command": "python3 -m pytest tests/test_api_schema_completeness.py -q -p no:cacheprovider -k registered_in_the_capture_script",
            "mutation": (
                "The `/api/page_feedback` line deleted from WRITE_PATH_EXEMPT in the REAL tracked file "
                "(deploy/capture_api_schemas.py), restored from a pre-mutation copy afterwards."
            ),
            "observed": (
                "MUTATED: 1 failed — AssertionError: POST-only routes missing from deploy/capture_api_schemas.py "
                "WRITE_PATH_EXEMPT: ['/api/page_feedback']. REVERTED: 44 passed (the whole file). Watched 2026-09-26."
            ),
            "scope": (
                "Checks the POST-only routes `endpoint_registry.discover_endpoint_records()` derives from the router; "
                "a mixed-verb route (GET+POST) is not POST-only and is not held here."
            ),
            "proved_on": "2026-09-26",
        }
    }
)


# ── #6272: /api/brief_response's auth-gated exemption in the capture plan ─────────────────
#
# The token-only brief door had its auth-gated row in the committed ledger alone, so build_plan()
# still planned a live capture and the daily PII sweep went red on its by-design HTML 404. The
# entry arrives with two tests: the live arm skips the door (and still reds a seeded leak and an
# undeclared 404), and every auth-gated ledger row must equal a planner row.
REGISTRY_PROOFS.update(
    {
        "registry::deploy/capture_api_schemas.py::AUTH_GATED_EXEMPT::/api/brief_response": {
            "gate_name": "AUTH_GATED_EXEMPT[/api/brief_response]",
            "command": "python3 -m pytest tests/test_public_surface_pii_guard.py -q -p no:cacheprovider -k 'auth_gated or token_only'",
            "mutation": (
                "The `/api/brief_response` entry deleted from AUTH_GATED_EXEMPT in the REAL tracked file "
                "(deploy/capture_api_schemas.py), restored from a pre-mutation copy afterwards."
            ),
            "observed": (
                "MUTATED: 2 failed — AssertionError: a token-only door must never be probed; and the ledger/planner set "
                "assertion ({'/api/brief_response': ...} == {}). REVERTED: 31 passed, 2 skipped (the whole file). Watched 2026-11-29."
            ),
            "scope": (
                "Holds the auth-gated rows of tests/api_schemas/_exemptions.json equal to the planner's; the door's refusal "
                "itself (404 without a token) is held by the QA API sweep (qa_manifest), not here."
            ),
            "proved_on": "2026-11-29",
        }
    }
)


# ── #4185: the reader CHECK classes merged into the coach quality gate ──────────────────────
#
# `lambdas/coach/reader_checks._CHECKS` is the ONE registry of the eight deterministic reader
# classes (the narrative/slot selections are derived from it). Each entry is a gate: deleting it
# silently drops that class from `_invoke_quality_gate_sync`'s regenerate-or-hold path. Each was
# watched failing with its entry deleted from the REAL tracked file, against that class's own
# fixture-driven test file (whose contract asserts the live specimen fails the class).
_READER_CHECK_OBSERVED = {
    # class: (MUTATED pytest summary, REVERTED pytest summary)
    "audience_violation": ("2 failed, 1 passed", "3 passed"),
    "absence_premise": ("1 failed, 4 passed", "5 passed"),
    "unit_number_not_served": ("1 failed, 4 passed", "5 passed"),
    "unlabeled_window_figure": ("1 failed, 3 passed", "4 passed"),
    "raw_instant": ("1 failed, 4 passed", "5 passed"),
    "banned_term": ("1 failed, 3 passed", "4 passed"),
    "first_sentence": ("1 failed, 2 passed", "3 passed"),
    "ask_cardinality": ("2 failed, 1 passed", "3 passed"),
}
REGISTRY_PROOFS.update(
    {
        f"registry::lambdas/coach/reader_checks.py::_CHECKS::{name}": {
            "gate_name": f"_CHECKS[{name}]",
            "command": f"python3 -m pytest tests/test_reader_check_{name}_4185.py -q -p no:cacheprovider",
            "mutation": (
                f'The `"{name}": (...)` entry deleted from `_CHECKS` in the REAL tracked file '
                "(lambdas/coach/reader_checks.py), restored byte-identical (cmp) from a pre-mutation copy afterwards."
            ),
            "observed": f"MUTATED: {mutated} — the live-specimen contract test failed. REVERTED: {reverted}. Watched 2026-09-26.",
            "scope": (
                "Proves the entry is load-bearing against the frozen live specimens in tests/grounding_corpus/reader_checks/. "
                "It does not prove recall beyond those specimens, and absence_premise has no live input until the brief "
                "carries `served_facts` (the #4185 input-side work)."
            ),
            "proved_on": "2026-09-26",
        }
        for name, (mutated, reverted) in _READER_CHECK_OBSERVED.items()
    }
)


# ── #4170: the Telegram coach never claims a write it cannot make ────────────────────────
#
# `lambdas/coach/telegram_reply_gate.py` is a `# gate-entrypoint:` module: `enforce()` swaps a
# write-claiming reply ("Got it." to "remember this") for the honest routing line and the
# worker sends what comes back. Nothing in it raises (a failed gate must never cost the reply),
# so the census's exit/raise scan flags `swallowed-exit`; the proof below is what says it CAN fail.
GUARD_PROOFS.update(
    {
        "guard::lambdas/coach/telegram_reply_gate.py": {
            "gate_name": "lambdas/coach/telegram_reply_gate.py",
            "command": (
                "python3 -m pytest tests/test_telegram_transport.py -q -p no:cacheprovider -k 4170   "
                "# TestWriteClaimGate4170, 16 tests, baseline 16 passed"
            ),
            "mutation": (
                "`enforce()` neutered to a bare `return result` as its first statement in the REAL tracked module "
                "(the pre-#4170 worker: every reply passes through), md5 134bcb3e4eb5c90c60e0711cbd00dcd3 -> "
                "9a1ea6f925db412f36b6542ef9bc9bd9; restored from a pre-mutation copy and cmp'd byte-identical."
            ),
            "observed": (
                "2026-09-26. BASELINE 16 passed. MUTATED: 5 failed, 11 passed — "
                "test_the_worker_sends_the_routing_line_instead_of_the_false_ack[both turns of the 09-25 exchange] "
                "(the sent text was 'Got it.' / 'Noted.', not the routing line), test_the_stored_record_shows_the_refusal_not_a_gap, "
                "test_a_regenerated_reply_is_gated_too, test_the_refusal_names_the_claim_and_keeps_the_refused_text. "
                "The 11 that stayed green are the two-rule predicates, the pass-through controls and the mutation-control "
                "test itself (which asserts the false ack ships with the gate off — so it is green under this plant by design). "
                "REVERTED (md5 134bcb3e4eb5c90c60e0711cbd00dcd3): 16 passed."
            ),
            "scope": (
                "Proves the swap is load-bearing on the primary Telegram reply path against the 2026-09-25 exchange verbatim "
                "and against a synthetic regenerated-status reply. It does not prove recall of WRITE_REQUEST_RE / WRITE_CLAIM_RE "
                "beyond the fixtures (a phrasing neither rule anticipates passes through — the fail-open direction), and it "
                "does not cover the three unsolicited-outbound paths (referral/checkin/event), where no inbound request exists "
                "for the first rule to match."
            ),
            "proved_on": "2026-09-26",
        }
    }
)

# #4253: the deploy-path workflow ceilings + the one-OIDC-pin guard. Three REAL-tree
# mutations, one per assertion family; no synthetic fixture stands in for the armed state.
STRUCTURAL_HAND_PROOFS["structural::test_ci_job_timeouts_3678.py"] = {
    "gate_name": "test_ci_job_timeouts_3678.py",
    "command": "python3 -m pytest tests/test_ci_job_timeouts_3678.py -q   # 12 tests; baseline 12 passed",
    "mutation": (
        "Three plants in the REAL tracked files, each restored from a pre-mutation copy: "
        "M1 `timeout-minutes` deleted from ci-cd.yml's `plan` job; "
        "M2 .github/actions/setup-ci/action.yml's configure-aws-credentials pin reverted to "
        "517a711dbcd0e402f90c77e7e2f81e849156e31d # v6.2.2 (its pre-#4253 value); "
        "M3 ci-cd.yml's `Visual + AI-vision QA` ceiling set to 45 while site-deploy.yml's same-named job stays 50."
    ),
    "observed": (
        "2026-09-27. M1: 1 failed, 11 passed — \"jobs running on GitHub's 360-min default (#4253): "
        "[('ci-cd.yml', 'plan')]\". M2: 1 failed, 11 passed — \"configure-aws-credentials pinned at more than "
        "one SHA\" naming the composite's 517a711d against the three e1253824 call sites. M3: 1 failed, 11 passed — "
        "\"ci-cd.yml:visual-qa shares the name 'Visual + AI-vision QA' with another job at a different "
        'timeout-minutes". RESTORED: 12 passed.'
    ),
    "scope": (
        "Proves every runner job in ci-cd/ci-test/ci-lint/site-deploy declares a ceiling and that one "
        "configure-aws-credentials SHA exists across .github/. It does NOT prove the ceilings are sized right — "
        "that is scripts/check_job_timeout_headroom.py's job against live durations — and it does not check the "
        "other 22 workflows, several of which still run on the 360-minute default."
    ),
    "proved_on": "2026-09-27",
}

# #4270 slice 1: a new top-level root dir, `ledgers/` (the first residue ledger moved out
# of tests/), adds one new ALLOWLIST entrant to the D1 root-clutter ratchet.
REGISTRY_PROOFS.update(
    {
        "registry::tests/test_root_clutter_guard.py::ALLOWLIST::ledgers": {
            "gate_name": "ALLOWLIST[ledgers]",
            "command": "python3 -m pytest tests/test_root_clutter_guard.py -q   # 4 tests",
            "mutation": "the entry's own line deleted from ALLOWLIST, leaving the tracked `ledgers/` dir unlisted.",
            "observed": (
                "2026-09-27 on this branch: ARMED (entry removed) — 1 failed, 3 passed, "
                "`test_no_unlisted_top_level_dir` naming `['ledgers']` exactly. REVERTED (entry restored): "
                "4 passed."
            ),
            "scope": (
                "Proves the entry is load-bearing for the D1 ratchet given the real tracked `ledgers/` dir "
                "(ledgers/conformance_residue.py). It does not prove the reason text is accurate beyond matching "
                "docs/REPO_STRUCTURE.md's own row for the same directory."
            ),
            "proved_on": "2026-09-27",
        }
    }
)

REGISTRY_PROOFS["registry::tests/test_root_clutter_guard.py::ALLOWLIST::www"] = {
    "gate_name": "ALLOWLIST[www]",
    "command": "python3 -m pytest tests/test_root_clutter_guard.py -q   # 4 tests",
    "mutation": "the entry's own line deleted from ALLOWLIST, leaving the tracked `www/` dir (the v9 Astro build, #5530) unlisted.",
    "observed": (
        "2026-11-01 on this lane: ARMED (entry removed) — 1 failed, 3 passed, `test_no_unlisted_top_level_dir` asserting "
        "`not ['www']`. REVERTED (entry restored): 4 passed."
    ),
    "scope": (
        "Proves the entry is load-bearing for the D1 ratchet given the real tracked `www/` dir (package.json, src/, content/fixtures/, "
        "public/). It does not prove the reason text beyond matching docs/REPO_STRUCTURE.md's row for the same directory."
    ),
    "proved_on": "2026-11-01",
}

REGISTRY_PROOFS["registry::tests/test_root_clutter_guard.py::ALLOWLIST::qa"] = {
    "gate_name": "ALLOWLIST[qa]",
    "command": "python3 -m pytest tests/test_root_clutter_guard.py -q   # 4 tests",
    "mutation": "the entry's own line deleted from ALLOWLIST, leaving the tracked `qa/` dir unlisted.",
    "observed": (
        "2026-10-10 on this branch: ARMED (entry removed) — 1 failed, 3 passed, "
        "`test_no_unlisted_top_level_dir` naming `['qa']` exactly. REVERTED (entry restored): 4 passed."
    ),
    "scope": (
        "Proves the entry is load-bearing for the D1 ratchet given the real tracked `qa/` dir "
        "(qa/qa_manifest.py, qa/leak_token_sweep.py). It does not prove the reason text is accurate beyond matching "
        "docs/REPO_STRUCTURE.md's own row for the same directory."
    ),
    "proved_on": "2026-10-10",
}

# #4419: the strava read-seam SET guard (and the pair-rule fixture beside it) turned
# tests/test_shared_modules.py into a tree-sweeping structural test. Three REAL-tree
# mutations, each restored by copying the pre-mutation file back.
STRUCTURAL_HAND_PROOFS["structural::test_shared_modules.py"] = {
    "gate_name": "test_shared_modules.py",
    "command": "python3 -m pytest tests/test_shared_modules.py -q -p no:cacheprovider   # 74 tests; baseline 74 passed",
    "mutation": (
        "M1 lambdas/web/site_api_common.py `_query_source` returns `_decimal_to_float(items)` instead of "
        "`strava_read_seam(source, _decimal_to_float(items))` (a reader bypassing the seam); "
        "M2 lambdas/common/strava_read_seam.py `_dedup_plan`'s HR-graft condition replaced by `if False:` "
        "(the implausible 49 bpm Garmin copy keeps its HR); "
        "M3 the same module's `_same_session` containment branch returns False (the 15-minute start window alone)."
    ),
    "observed": (
        "2026-09-28. M1: 1 failed, 73 passed — test_every_strava_capable_reader_goes_through_the_read_seam names "
        "`lambdas/web/site_api_common.py:677 _query_source()`. M2: 3 failed, 71 passed — the 2024-10-01 walk pair, the "
        "2024-10-01 day row and the 2024-10-05 day each keep a <70 bpm walk average. M3: 1 failed, 73 passed — "
        "test_dedup_real_2024_containment_chunk_is_the_same_walk (the WHOOP 11:51 chunk survives). RESTORED: 74 passed."
    ),
    "scope": (
        "Proves the SET guard reds on a reader that skips the seam and that the pair rule's two #4419 changes are "
        "load-bearing on the real 2024 fixture. The guard's detection is syntactic: a reader whose key is built from a "
        "parameter not named source/src/partition/source_name, or from a pk handed in by its caller, is not seen; "
        "lambdas/ingestion/ (the writer) and scripts/ + deploy/ are out of scope. It does not prove the live partition "
        "holds only the duplicate shapes the fixture carries."
    ),
    "proved_on": "2026-09-28",
}

# #4377/#4378: test_singleton_tombstone_guards.py became a tree sweep (its two new reader-set
# guards walk lambdas/**.py + mcp/*.py), so it entered the structural family here. Two REAL-tree
# mutations, one per new guard, each md5-checked different before the verdict was read.
STRUCTURAL_HAND_PROOFS["structural::test_singleton_tombstone_guards.py"] = {
    "gate_name": "test_singleton_tombstone_guards.py",
    "command": "python3 -m pytest tests/test_singleton_tombstone_guards.py -q   # 96 tests; baseline 96 passed",
    "mutation": (
        "M1: lambdas/web/site_api_diary.py `_quotes_by_day`'s `if jq.is_revoked(item): continue` replaced by "
        "`if False:` (md5 86e4aa5e… -> 6843a734…) — a journal_quotes reader that serves/counts a revoked line. "
        "M2: mcp/tools_sick_days.py `_get_sick_days`'s `if not _sdc.is_cleared(i)` replaced by `if i` "
        "(md5 2af13149… -> c583746f…) — a direct SOURCE#sick_days reader that lists a cleared day as sick."
    ),
    "observed": (
        "2026-09-28. M1: 1 failed, 95 passed — test_issue_4377_every_journal_quote_reader_honours_the_revoke_"
        "tombstone names ['lambdas/web/site_api_diary.py']. M2: 1 failed, 95 passed — test_issue_4378_every_"
        "sick_day_reader_goes_through_the_cleared_predicate names ['mcp/tools_sick_days.py']. RESTORED (md5s "
        "back to 86e4aa5e… / 2af13149…): 96 passed."
    ),
    "scope": (
        "Proves the two #4377/#4378 reader-set sweeps can fail. The detection is TEXTUAL (a file that builds "
        "the partition key and queries must name `is_revoked(` / `is_cleared`), so a reader that mentions the "
        "predicate without applying it passes — the behavioural tests in test_journal_quotes_1568.py, "
        "test_diary_shelf_1846.py and test_platform_memory_block.py carry that half. The file's older #946 "
        "restart-tombstone tests were not re-mutated here; they were not a structural gate before this change."
    ),
    "proved_on": "2026-09-28",
}

# #4343 / #4185 box 4: the served-coach-facts probe — the script (family 2) and its nightly step (family 1).
GUARD_PROOFS["guard::scripts/check_served_coach_facts.py"] = {
    "gate_name": "scripts/check_served_coach_facts.py",
    "command": "python3 -m pytest tests/test_coach_input_premises_4185.py -k 4343 -q -p no:cacheprovider   # 4 tests; baseline 4 passed",
    "mutation": (
        "Three plants in the REAL tracked script (md5 46f834df… before and after): M1 main()'s `return 1 if hits else 0` -> "
        "`return 0`; M2 the fetch-failure branch's `return 2` -> `return 0`; M3 facts_from_served drops the served "
        "weekly_rate_lbs (the rate the fixture's live 4.4 lb/week text contradicts)."
    ),
    "observed": (
        "2026-09-29. M1: 1 failed / 2 passed (test_4343_served_probe_exit_codes). M2: 1 failed / 2 passed (same test — "
        "an unreachable site read as a clean corpus). M3: 2 failed / 1 passed (the path/figure test and the exit-code test). "
        "RESTORED: 3 passed, then the full module 55 passed. LIVE the same day: exit 1, 8 findings over 1,321 texts."
    ),
    "scope": (
        "Proves the probe reds on a served contradiction and on a failed look, and that the mutation control (facts built "
        "from the texts' own figures) goes green. The judgement itself is coach_input_facts.served_fact_findings, whose "
        "own tests carry its precision; a stored summary judged against today's facts reds even when it was true when written."
    ),
    "proved_on": "2026-09-29",
}
CI_PROOFS["ci::served-coach-facts.yml::probe::3"] = {
    "gate_name": "probe / Served coach facts probe (read-only, blocking)",
    "command": "python3 -m pytest tests/test_coach_input_premises_4185.py -k workflow_step -q -p no:cacheprovider",
    "mutation": (
        "The test executes the step's REAL `run:` text from .github/workflows/served-coach-facts.yml under `bash -eo pipefail` "
        'with the script swapped for a stand-in exiting 0/1/2. Planted: the step\'s final `exit "$rc"` -> `exit 0` '
        "(md5 72f0946f… before and after)."
    ),
    "observed": (
        "2026-09-29. MUTATED: 1 failed / 3 passed — test_4343_served_probe_workflow_step_keeps_the_scripts_exit_code "
        "(findings and UNEVALUABLE both read green). RESTORED: 4 passed."
    ),
    "scope": "Proves the step's exit contract only; the script's own can-fail proof is the guard record above.",
    "proved_on": "2026-09-29",
}
# #6705: the script the codeql.yml step runs — its own can-fail record (the step's record is below).
GUARD_PROOFS["guard::scripts/codeql_sarif_gate.py"] = {
    "gate_name": "scripts/codeql_sarif_gate.py",
    "command": (
        "python3 -m pytest tests/test_codeql_no_upload_6705.py -q -p no:cacheprovider; and "
        "python3 scripts/codeql_sarif_gate.py --sarif-dir <dir> --language <lang> over the REAL SARIF of a local CodeQL 2.27.4 run"
    ),
    "mutation": (
        "Planted in the real file: judge()'s new-findings list replaced by `new = []`. Restored by copying the " "pre-mutation file back."
    ),
    "observed": (
        "2026-12-18. UNMUTATED: real JS SARIF exit 1 (1 new, js/xss filed as #6706), real Python SARIF exit 0; "
        "unreadable input (no SARIF, missing baseline, an entry with no reason, malformed SARIF) exit 1. MUTATED: "
        "real JS SARIF exit 0, test_a_baselined_finding_passes_and_a_new_one_fails 1 failed / 9 passed. "
        "RESTORED: 10 passed, JS exit 1."
    ),
    "scope": "Matches on (rule id, path); a second finding of a baselined rule in a baselined file is accepted by design.",
    "proved_on": "2026-12-18",
}
# #6705: codeql.yml's SARIF-vs-baseline step — the CodeQL verdict since the private repo lost code scanning.
CI_PROOFS["ci::codeql.yml::analyze::3"] = {
    "gate_name": "analyze / SARIF vs. reviewed baseline",
    "command": (
        "python3 -m pytest tests/test_codeql_no_upload_6705.py -q -p no:cacheprovider; and the step's own command, "
        "python3 scripts/codeql_sarif_gate.py --sarif-dir <dir> --language <lang>, over the REAL SARIF of a local "
        "CodeQL 2.27.4 run (the bundle codeql-action v4.39.3 pins), one directory per matrix leg"
    ),
    "mutation": (
        "Planted in the real scripts/codeql_sarif_gate.py: judge()'s new-findings list replaced by `new = []` (every "
        "result reads as baselined). Restored by copying the pre-mutation file back."
    ),
    "observed": (
        "2026-12-18. UNMUTATED on the real SARIF: python leg exit 0 (88 results, 88 baselined); javascript-typescript "
        "leg exit 1 (12 results, 11 baselined, 1 new: js/xss @ site/legacy/field-notes/index.html, filed as #6706 and "
        "deliberately not baselined). MUTATED: the JS leg exits 0 (12 baselined, 0 new), and "
        "test_a_baselined_finding_passes_and_a_new_one_fails fails (1 failed / 9 passed). RESTORED: 10 passed, JS leg exit 1."
    ),
    "scope": (
        "Proves the step's verdict on a SARIF directory. Matching is on (rule id, path), so a second finding of an "
        "already-baselined rule in an already-baselined file is accepted by design. That CodeQL itself still finds what "
        "it found is not re-proved here; the workflow-shape test pins upload: never + the step reading analyze's output dir."
    ),
    "proved_on": "2026-12-18",
}
# #4262 box 2: wrap-nightly's run step — the matrix job's ONE CI-step gate (five legs share it).
CI_PROOFS["ci::wrap-nightly.yml::check::2"] = {
    "gate_name": "check / Run the wrap-only check (a degrade is a red)",
    "command": "python3 -m pytest tests/test_advisory_failure_issue.py -k wrap_nightly -q -p no:cacheprovider   # 3 tests; baseline 3 passed",
    "mutation": (
        "The tests run the step's own `run:` text from the REAL tracked .github/workflows/wrap-nightly.yml under "
        "`bash -eo pipefail`, with CHECK_CMD pointed at a stand-in script. M1: the UNVERIFIED / 'skipping (advisory)' "
        'grep block deleted from the workflow file. M2: the final `exit "$rc"` replaced by `exit 0`. Each restored '
        "by copying the pre-mutation file back (md5 65d73724… before and after)."
    ),
    "observed": (
        "2026-09-29. M1: 1 failed, 2 passed — test_wrap_nightly_step_reds_a_check_that_declined_to_look (both degrade "
        "shapes exit 0 and pass). M2: 1 failed, 2 passed — test_wrap_nightly_step_keeps_the_checks_own_exit_code (a "
        "check that exits 1 or 2 reads green). RESTORED: 3 passed."
    ),
    "scope": (
        "Proves the step's exit contract: the check's own rc is kept, and a check that declines to look is a red. It "
        "does not prove each leg's check can fail — those are the scripts' own census rows. unlinked-closures and "
        "merge-text-closures are advisory by their closure_contract posture and exit 0 on findings, so their legs can "
        "red only on a crash or a degrade line until that posture is re-armed."
    ),
    "proved_on": "2026-09-29",
}

# #4276 box 2: test_bedrock_client.py became a tree sweep (lambdas/**/*.py rglob) when the raw-model-text
# json.loads guard joined it. Re-proved 2026-10-02 when the detector grew rules (b)-(d) — model text returned
# by a text transport, a fence-handling helper, a {...}/[...] span grab — closing the gap the 09-29 record
# stated. Three REAL-tree plants, each restored by copying the pre-mutation file back.
STRUCTURAL_HAND_PROOFS["structural::test_bedrock_client.py"] = {
    "gate_name": "test_bedrock_client.py",
    "command": "python3 -m pytest tests/test_bedrock_client.py -q -p no:cacheprovider   # 49 tests; baseline 49 passed",
    "mutation": (
        "M1: a `_planted_parse(text)` appended to lambdas/reading/reading_recall.py — a fence strip on a PARAMETER, then "
        "`json.loads` (rule c; md5 ca4560ba… -> 3c6bb2b1…). M2: a `_planted_ic3(prompt)` appended to lambdas/ai/ai_calls.py — "
        "`json.loads` of `call_anthropic(...)`'s return (rule b; md5 ac3136b0… -> 367f7925…). M1+M2 planted together. "
        "M3: lenient_json's key-regex unescape `json.loads` removed from lambdas/intelligence/lenient_json.py "
        "(md5 7ec41f36… -> 1c8e439e…) — the ledger now over-counts."
    ),
    "observed": (
        "2026-10-02. M1+M2: 1 failed, 48 passed — test_no_module_hand_parses_raw_model_text_outside_structured_json names "
        "`lambdas/ai/ai_calls.py::_planted_ic3 (1 site(s))` and `lambdas/reading/reading_recall.py::_planted_parse (1 site(s))`. "
        "M3: 1 failed, 48 passed — the stale-ledger leg names `lambdas/intelligence/lenient_json.py::lenient_json`. "
        "RESTORED (md5s back): 49 passed. Control: origin/main's detector, run over the M1-planted tree, does NOT find "
        "_planted_parse (the stated gap this re-proof closes)."
    ),
    "scope": (
        "Proves the guard reds on a new hand parse of model text in each helper shape and on a ledger that out-counts the "
        "tree; scratch-module plants for all four rules (a)-(d) plus non-model controls (S3 body, Lambda payload, a plain "
        "slice, a docstring fence) are standing tests in the same file. Stated gap: a bare `json.loads(param)` with no "
        "fence and no span handling is indistinguishable from parsing a non-model body and is not counted; "
        "remediation/agent.py is outside lambdas/."
    ),
    "proved_on": "2026-10-02",
}

# #4220: test_coaches_api.py became a tree sweep (lambdas/web/** rglob) when the seven-surface record guard and its
# companion LEARNING#-tally sweep joined it. One REAL-tree plant, restored by copying the pre-mutation file back.
STRUCTURAL_HAND_PROOFS["structural::test_coaches_api.py"] = {
    "gate_name": "test_coaches_api.py",
    "command": "python3 -m pytest tests/test_coaches_api.py -q -p no:cacheprovider   # 50 tests; baseline 50 passed",
    "mutation": (
        "lambdas/web/site_api_coach_profile.py::_track_record re-grown ONE LEARNING# tally — `if st == 'confirmed': lc += 1 / "
        "elif st == 'refuted': lr += 1` over every LEARNING# row, and the report card's record replaced by {lc, lr, lc+lr} "
        "(md5 a83472a0… -> 36bbad46…)."
    ),
    "observed": (
        "2026-09-29. MUTATED: 3 failed / 47 passed — test_every_per_coach_record_surface_is_record_from_rows "
        "(`nutrition_coach: /api/coach/{id} .report_card.track_record.record serves {'confirmed': 21, 'refuted': 5, 'n': 26 …}, "
        "record_from_rows says {'confirmed': 0, 'refuted': 5, 'n': 5 …}` — Webb 26 vs 5: the twenty docket learnings plus the "
        "pre-genesis call), test_no_record_surface_tallies_learning_rows (names lambdas/web/site_api_coach_profile.py::_track_record), "
        "and the older test_4220_mutation_control_the_learning_count_fails_on_webb. RESTORED (md5 back): 50 passed."
    ),
    "scope": (
        "Proves the seven surfaces (four endpoints, the /api/coach report card, the MCP track record, the observatory card) are "
        "held to coach_record.record_from_rows over the wire's PREDICTION# rows, and that a LEARNING# status tally in "
        "lambdas/web/**, the observatory renderer or the MCP coach-intelligence module reds by function. The sweep is AST-textual: "
        "a tally keyed on a status read through a helper, or outside those files, is not seen."
    ),
    "proved_on": "2026-09-29",
}

# #4472: plan's change detector now reads the last-deployed sha through check_deploy_deadman.py --deploy-base,
# which makes the census see the step as a gate. What it can fail at is DROPPING a superseded run's merge.
CI_PROOFS["ci::ci-cd.yml::plan::7"] = {
    "gate_name": "plan / Resolve deploy base — the last successful Deploy on main (#4472)",
    "command": "python3 -m pytest tests/test_head_coverage_scheduled_consumer_2826.py -q -p no:cacheprovider   # baseline 44 passed",
    "mutation": (
        "M1: in the real tracked scripts/check_deploy_deadman.py, last_deployed_sha()'s "
        '`if classify_run(...)["state"] == DEPLOYED:` replaced by `if True:` (the base becomes the newest run, i.e. '
        "this push — the pre-#4472 behaviour). M2: in the real ci-cd.yml, the Detect step's diff base "
        '`"$DEPLOY_BASE"` put back to `"${GITHUB_SHA}~1"`. test_superseded_run_a_rolls_into_run_b_plan executes the '
        "workflow's own `CHANGED=$(git diff …)` command in a throwaway repo (base → A touches weekly_digest_lambda.py → B "
        "touches mcp/tools_health.py) with the base last_deployed_sha() resolves over A-cancelled / B-in-flight runs. "
        "Each restored by copying the file back (script md5 e9403d99… before and after)."
    ),
    "observed": (
        "2026-09-30. M1: 3 failed, 41 passed — test_last_deployed_sha_skips_cancelled_failed_and_in_flight_runs, "
        "test_deploy_base_mode_prints_only_the_sha_or_exits_indeterminate, test_superseded_run_a_rolls_into_run_b_plan. "
        "M2: 1 failed, 43 passed — superseded run A's merge is missing from B's plan: {'mcp/tools_health.py'}. "
        "RESTORED: 44 passed. LIVE read-only: --deploy-base printed ff6f20ceb… (exit 0). "
        "#4250 (2026-10-05), the reconcile-push exception in the same script, three mutations against the real file, "
        "baseline 50 passed: (a) reconcile_push_base() returning the parent whatever the parent run's state — 2 failed, "
        "48 passed (plan-red / deploy-cancelled / deploy-failed / nothing-owed all resolved the parent); (b) "
        "reconcile_push_parent()'s own-diff check replaced by `if False:` — 1 failed, 49 passed (a marker commit "
        "carrying a shared module, a bundled config or mcp/ resolved a parent); (c) main()'s `owner or` dropped — "
        "1 failed, 49 passed (the bot push re-planned the merge's module). RESTORED: 50 passed, script md5 cd4b4678… "
        "before and after. LIVE read-only against main's history and the Actions API: 11f525bdd -> parent 040638856, "
        "17172a064 -> parent 9ee097f5a; 6db5d7c59, whose parent run went red at Plan, -> no exception."
    ),
    "scope": (
        "The step's `|| true` is deliberate: an unresolved base is an empty output, and the Detect step then deploys "
        "everything under a ::warning — it never fails the plan on an API read. A deploy made outside CI "
        "(deploy_fleet.sh from a laptop) is not a recorded Deploy; the next plan re-ships those files, which is harmless."
    ),
    "proved_on": "2026-09-30",
}
# #4472 box 2: the nightly live-Lambda staleness advisory (config-drift.yml). The step is a bare
# `python3 scripts/check_deploy_deadman.py --stale-lambdas`, so its exit code IS main()'s return.
CI_PROOFS["ci::config-drift.yml::drift::7"] = {
    "gate_name": "drift / Live Lambda older than its source on main (#4472, read-only, advisory)",
    "command": "python3 -m pytest tests/test_head_coverage_scheduled_consumer_2826.py -q -p no:cacheprovider   # baseline 44 passed",
    "mutation": (
        "M1 (test): stale_functions()'s `elif live < owed_at:` replaced by `elif False:` in the real tracked "
        "scripts/check_deploy_deadman.py (md5 e9403d99… before and after, restored by copying the file back). "
        "M2 (LIVE, read-only): main(['--stale-lambdas']) against the real AWS list-functions read and this repo's git "
        "history, with collect_last_modified() wrapped to backdate weekly-digest's LastModified by two days."
    ),
    "observed": (
        "2026-09-30. M1: 1 failed, 43 passed — test_stale_functions_replays_the_weekly_digest_incident: "
        "assert ['gone'] == ['gone', 'weekly-digest']. RESTORED: 44 passed. M2: exit 1 — '1 live Lambda(s) older than "
        "their source on main', naming weekly-digest (live 2026-09-28T16:59Z, owes 2026-09-30T03:51Z). UNMUTATED live: "
        "exit 0 — 'none older than its source on main' (after the region-aware read found the two us-east-1 functions)."
    ),
    "scope": (
        "ADVISORY (continue-on-error): an exit 1 marks the step, not the nightly. Compares commit time to LastModified, so a "
        "laptop deploy made BEFORE its merge reads stale, and a merge inside the 2 h grace is not judged. life-platform-mcp "
        "(the `mcp` map) is not covered; lambdas/web/platform_counts.py is not counted as shared (#4250)."
    ),
    "proved_on": "2026-09-30",
}
# #4472 box 2, the sha basis (2026-10-02): the same step now judges each live bundle's build_info.git_sha by
# ancestry (deploy/bundle_ancestry.classify) and keeps LastModified only as the labelled fallback. Re-proved.
CI_PROOFS["ci::config-drift.yml::drift::7"]["mutation"] += (
    " SHA BASIS (2026-10-02): M3 (test) stale_by_build_sha()'s fresh set widened to include FAST_FORWARD (a live build "
    "behind the owed commit read as fresh); M4 (test) the ranged reader's tail request replaced by `bytes=0-`; M5 (test) "
    "the `judged:` coverage line renamed; each in the real tracked file (md5 f035b74c… before and after). M6 (LIVE, "
    "read-only): main(['--stale-lambdas']) with collect_deployed_shas() wrapped to replace weekly-digest's live sha by "
    "its owed commit's parent."
)
CI_PROOFS["ci::config-drift.yml::drift::7"]["observed"] += (
    " 2026-10-02, baseline 47 passed. M3: 2 failed (test_stale_by_build_sha_replays_a_superseded_runs_undeployed_merge, "
    "test_stale_lambdas_mode_reads_the_sha_basis_and_prints_its_coverage). M4: 1 failed "
    "(test_build_sha_is_read_from_the_live_bundle_over_ranged_gets). M5: 1 failed. RESTORED: 47 passed. M6 04:20Z: exit 1 "
    "naming weekly-digest — live 02:39Z, owes 02:19Z (LastModified alone reads it fresh), 'live build 8891569e does not "
    "contain 612fe47d (behind)'. UNMUTATED live 04:20Z: exit 0, git_sha basis for 104 of 104, judged 104 of 104."
)
CI_PROOFS["ci::config-drift.yml::drift::7"]["scope"] += (
    " Since 2026-10-02 the verdict is commit ancestry, not time: a late deploy of an older tree is caught, and a laptop "
    "deploy from a lane branch main has not absorbed reads stale (diverged); a bundle whose sha this checkout cannot "
    "resolve takes the LastModified basis, named in the log."
)
# #4652 (2026-10-04): `ci` moved from EPISODIC_CALLER_CLASSES to PROJECTED_CALLER_CLASSES — the #3554
# premise guard measured it billing 30 days in 30 — so the entrant below replaces the sealed-unproven
# `EPISODIC_CALLER_CLASSES::ci` line, which leaves ledgers/gate_census_unproven_residue.py in the same diff.
REGISTRY_PROOFS["registry::lambdas/operational/cost_governor_lambda.py::PROJECTED_CALLER_CLASSES::ci"] = {
    "gate_name": "PROJECTED_CALLER_CLASSES[ci]",
    "command": "python3 -m pytest tests/test_caller_class_attribution_2892.py -q -p no:cacheprovider",
    "mutation": (
        "`ci` moved back: PROJECTED_CALLER_CLASSES = ('prod-cron', 'remediation') and EPISODIC_CALLER_CLASSES = "
        "('ci', 'dev-session') in the real tracked lambdas/operational/cost_governor_lambda.py."
    ),
    "observed": (
        "MUTATED: 7 failed, 35 passed — test_partition_covers_the_whole_registry_and_does_not_overlap, "
        "test_ci_is_projected_so_its_run_rate_reaches_the_month_end_number, "
        "test_a_ci_that_bills_every_day_is_no_longer_a_standing_violation, test_share_splits_prod_from_dev_ci, "
        "test_the_premise_measurement_reaches_the_persisted_breakdown and two parameters of "
        "test_self_report_can_never_claim_the_projected_class. REVERTED: 42 passed. Both watched 2026-10-04."
    ),
    "scope": (
        "Proves the partition and the arithmetic on a recorded split (SSM budget-breakdown, 2026-10-05T00:00Z); the live "
        "effect on the published projection is read from the breakdown after the governor's next run, not from this suite."
    ),
    "proved_on": "2026-10-04",
}

# ── #4252 box 4: ci-test.yml's suite split into shard legs + one combining verdict job ──
# Two steps ENTER (the `shard` matrix job's install + coverage pass) and the combine step that
# replaced the old two-pass coverage gate is proved here too, so its residue line leaves.
CI_PROOFS["ci::ci-test.yml::shard::3"] = {
    "gate_name": "shard / Install test dependencies",
    "command": (
        "The step's own `run:` body, read from ci-test.yml by yaml.safe_load and executed by `bash -e -c` in the lane "
        "worktree with a scratch venv first on PATH (so `python3`/`pip` are the venv's)."
    ),
    "mutation": "`pillow` in the step's ci_pins.py list replaced by `pillow-not-pinned-4252` — a name requirements-dev.txt does not pin.",
    "observed": (
        "2026-10-09. BASELINE exit 0 in 4s (pins resolved, `Successfully installed boto3-1.43.108 … pillow-12.3.0`). "
        "MUTATED exit 2 in 0s: `ci_pins: not pinned in requirements-dev.txt: pillow-not-pinned-4252` — under bash -e the "
        "failed `PINS=$(…)` assignment ends the step before pip runs."
    ),
    "scope": "An unpinned or misspelt name and a pip resolution failure. A pin that installs but is the WRONG version is not seen here.",
    "proved_on": "2026-10-09",
}
CI_PROOFS["ci::ci-test.yml::shard::4"] = {
    "gate_name": "shard / Coverage pass — this leg's share of tests/",
    "command": (
        "The step's own `run:` body, read from ci-test.yml and executed by `bash -e -c` in the lane worktree with the "
        "step's env (COVERAGE_CORE=sysmon, CI_TEST_SHARD=2/2, LEG=parallel-2), the scratch venv first on PATH and AWS "
        "credentials disabled (as on the runner)."
    ),
    "mutation": (
        "A planted tests/test_zz_planted_red_4252.py (`assert False`), whose crc32 lands it in leg 2/2 — one failing test "
        "in the leg's share. Removed after the run."
    ),
    "observed": (
        "2026-10-10, on the final body (legs carry --cov-fail-under=0). BASELINE exit 0 in 165s — 16349 passed, 0 failed. "
        "MUTATED exit 1 in 199s — `FAILED tests/test_zz_planted_red_4252.py::test_planted_red_4252`, 1 failed, 16349 "
        "passed; under pipefail the step stops before `mv .coverage`, and `test`'s combine step then refuses on the red "
        "leg. Two earlier baselines were exit 1 and taught the body: once on the two census tests this very entry clears, "
        "and once with every test passing — pytest-cov had graded the half leg against pyproject's fail_under, which is "
        "why every leg now carries --cov-fail-under=0. END TO END the same day, all three legs' bodies then the combine "
        "and ratchet bodies: legs exit 0 (15337 / 16349 / 113 passed), combine exit 0 over 3 data files, measured 86.59% "
        "against the 86.30 high-water mark, OK."
    ),
    "scope": (
        "Any failing or erroring test in the leg's files, through the `| tail -60` pipe (pipefail). Which files a leg holds "
        "is tests/ci_shard.py's crc32 split, held exact by tests/test_ci_test_shards_4252.py; the serial leg runs the "
        "same body's other branch."
    ),
    "proved_on": "2026-10-10",
}
CI_PROOFS["ci::ci-test.yml::test::6"] = {
    "gate_name": "test / Test coverage gate (regression floor, ADR-080)",
    "command": "python3 -m pytest tests/test_ci_test_shards_4252.py -q -p no:cacheprovider   # baseline 13 passed (coverage installed)",
    "mutation": (
        "The test file EXECUTES the step's own `run:` body (bash -e, real `coverage combine/xml/report` over real per-leg "
        "data files). Mutated one at a time in the real ci-test.yml, restored byte-identical (md5 c5684e17 before and "
        "after): M1 the `SHARD_RESULT != success` refusal deleted; M2 the EXPECTED_LEGS data-file count deleted; M3 "
        "`--fail-under=82` dropped from the report."
    ),
    "observed": (
        "2026-10-09, re-run 2026-10-10 on the final file. M1: 1 failed — test_a_red_leg_reds_the_verdict_even_with_full_data. M2: 1 failed — "
        "test_a_missing_legs_data_reds_rather_than_grading_a_subset. M3: 2 failed — "
        "test_the_combine_step_expects_every_leg_and_carries_the_only_floor, test_combined_coverage_under_the_floor_reds. "
        "RESTORED: 13 passed."
    ),
    "scope": (
        "A red shard leg, a missing leg's data and combined line coverage under the floor. The live per-file numbers are "
        "the runner's; the high-water ratchet in the next step is a separate gate."
    ),
    "proved_on": "2026-10-09",
}
# ── #4770 (2026-10-10): the model-routing guard's dated exemption ─────────────────────────
# tests/test_model_routing_4770.py::_EXEMPT spares one file from the derivation guard (no model
# choice outside lambdas/ai/model_routing.py). The entry was deleted, alone, on the lane branch
# and the guard WATCHED naming that file; restoring it re-greened it. The two #4769 callers
# (horizons_retrospective, broadcast_sensitivity_gate) were exempt until #4784 gave them mapped
# names; on the restack onto it they moved onto their ROUTES rows and their exemptions left.
_MODEL_ROUTING_SUITE = "python3 -m pytest tests/test_model_routing_4770.py -q -p no:cacheprovider"
# #4778 (2026-10-10): prompt_cache.CACHING_DECISIONS now names each caller's ROUTES row and
# resolves its model through model_routing, so it spells no model and its exemption — and this
# proof row with it — left (the gate retired, it was not re-proved). Empty, shrink-only.
_MODEL_ROUTING_SPARED_FILES: dict[str, tuple[str, str]] = {}
REGISTRY_PROOFS.update(
    {
        f"registry::tests/test_model_routing_4770.py::_EXEMPT::{path}": {
            "gate_name": f"_EXEMPT[{path}]",
            "command": _MODEL_ROUTING_SUITE,
            "mutation": f"the `{path}` entry's own line(s) deleted from _EXEMPT, nothing else changed.",
            "observed": (
                f"MUTATED: 1 failed, 14 passed — test_no_runtime_module_chooses_a_model_outside_the_registry naming "
                f"{hit} {more}. REVERTED: 15 passed. Both watched 2026-10-10 on issue-4770-model-routing-registry."
            ),
            "scope": (
                "Keyed by PATH and spares the WHOLE file, not one line; the stale direction is "
                "test_every_exemption_is_dated_reasoned_and_still_needed (a file that is gone, or an exemption list "
                "that grows past one, reds)."
            ),
            "proved_on": "2026-10-10",
        }
        for path, (hit, more) in _MODEL_ROUTING_SPARED_FILES.items()
    }
)
# ── #4633 (2026-10-11): the inbound-email receipt gate ───────────────────────────────────
# `lambdas/emails/inbound_auth_gate_lambda.py` is a `# gate-entrypoint:` module: the SES
# receipt rule invokes it RequestResponse as its first action and acts on the disposition it
# returns — STOP_RULE_SET refuses the message before any byte is stored, CONTINUE lets the S3
# action (and so the parser) run. Nothing in it raises (an exception is itself a refusal), so
# the census's exit/raise scan finds no enforcement path; the proof below is what says it CAN fail.
GUARD_PROOFS.update(
    {
        "guard::lambdas/emails/inbound_auth_gate_lambda.py": {
            "gate_name": "lambdas/emails/inbound_auth_gate_lambda.py",
            "command": "python3 -m pytest tests/test_inbound_auth_gate_4633.py -q -p no:cacheprovider   # baseline 31 passed",
            "mutation": (
                "The DMARC refusal deleted from `receipt_verdict()` in the REAL tracked module — the two lines "
                '`if statuses["dmarcVerdict"] != "PASS": return False, f"dmarc_{...}", statuses` — so a receipt whose '
                "dmarcVerdict is FAIL, GRAY, PROCESSING_FAILED or absent reads as authenticated (the pre-#4633 world: the "
                "parser trusted the From header). md5 c465c7b3f6955ffed288ad3275de2c67 -> 72e5375265bb02c000d343fb5fae12ee; "
                "restored from a pre-mutation copy and cmp'd byte-identical (c465c7b3… again). Run twice on 2026-10-11 — first on the file as pushed (884455f0… -> fd83e3af…), then again on the final file after a docstring edit — same 8 failed / 23 passed both times."
            ),
            "observed": (
                "2026-10-11. BASELINE 31 passed. MUTATED: 8 failed, 23 passed — "
                "test_a_failing_or_missing_verdict_stops_the_rule_set[dmarc_fail | dmarc_gray | dmarc_processing_failed | "
                "dmarc_missing x2] (the forged receipt got CONTINUE, not STOP_RULE_SET), test_dkim_alone_is_not_enough_at_the_gate, "
                "test_one_refusal_refuses_a_whole_batch (the FAIL record in the batch no longer refused it), and "
                "test_an_ses_direct_record_is_refused_on_its_receipt_before_the_s3_read (the parser reuses receipt_verdict() "
                "on an SES-direct record: the dmarc=FAIL record read S3 and landed an insight). The 23 that stayed green are "
                "the spam/virus refusals, the allowlist/From refusals, the pass-through controls, the CDK/IaC structure "
                "checks and the parser's Authentication-Results-header route, none of which run through the deleted lines. "
                "RESTORED: 31 passed."
            ),
            "scope": (
                "Proves the DMARC verdict is load-bearing at the gate (lambda_handler disposition) and on the parser's "
                "SES-direct route. The spam/virus and allowlist branches are exercised by the same suite but were not "
                "separately mutated here; the live receipt-rule ORDER (gate before the S3 action) is IaC asserted by "
                "test_the_receipt_rule_is_defined_in_cdk_with_the_gate_as_its_only_action and watched live by the "
                "`inbound-auth-gate-bypassed` alarm, not by this proof."
            ),
            "proved_on": "2026-10-11",
        },
    }
)


# ── #4632 (2026-10-15): the habit-registry drift check ───────────────────────────────────
# `scripts/check_habit_registry_drift.py` (family 2, guard-script) reports, as counts only,
# the name-keyed habit structures a Habitify rename would orphan; its offline twin is
# fixture-driven and needs no creds. Three plants in the REAL tracked script, one at a time,
# restored from a pre-mutation copy and md5-verified byte-identical between each.
GUARD_PROOFS.update(
    {
        "guard::scripts/check_habit_registry_drift.py": {
            "gate_name": "scripts/check_habit_registry_drift.py",
            "command": "python3 -m pytest tests/test_habitify_rename_alias_merge_4655.py -q -p no:cacheprovider   # baseline 16 passed; the two drift tests are the fixture-driven twin",  # noqa: E501
            "mutation": (
                "M1: main()'s `return 1 if drifted else 0` -> `return 0` (the exit code stops carrying the verdict). "
                "M2: `_bridge_live()` -> `return True` (a SUPPLEMENT_MAP key that no live habit answers to reads as live). "
                'M3: the `not e.get("is_archived")` filter dropped from live_names() (an archived habit counts as live). '
                "md5 8df4b10acc1198bed5c2900d3ef440af before, after each restore, and at the end; tree clean afterwards."
            ),
            "observed": (
                "2026-10-15. BASELINE 16 passed. M1: 1 failed / 15 passed (test_the_drift_check_fails_on_each_kind_of_orphan — "
                "the orphaned fixtures exited 0). M2: 1 failed / 15 passed (the same test — bridge_without_live read 0 on the "
                "orphaned-bridge fixture). M3: 16 passed — SURVIVED: no fixture carries an archived journal entry, so the "
                "archived filter is not under test. RESTORED: 16 passed."
            ),
            "scope": (
                "Proves the exit code and the bridge-resolution count are load-bearing for the fixture twin. The archived "
                "filter (M3) is unproven by this record — a fixture with `is_archived: true` would close it. The `--live` path "
                "(Secrets Manager + vendor GET + one DynamoDB GetItem, read-only) is `# pragma: no cover` and not exercised "
                "here; the script is standalone/manual, not wired into blocking CI, so a rename is caught on the next "
                "invocation, not automatically."
            ),
            "proved_on": "2026-10-15",
        },
    }
)


# #4972 (2026-10-18): the owner-only heart-rhythm channel's privacy gate — the sweep + the
# route walk. Proved by hand on the lane against the REAL reader file, each plant restored
# from a byte copy.
STRUCTURAL_HAND_PROOFS["structural::test_rhythm_channel_privacy_4972.py"] = {
    "gate_name": "test_rhythm_channel_privacy_4972.py",
    "command": "python3 -m pytest tests/test_rhythm_channel_privacy_4972.py -q -p no:cacheprovider   # baseline 7 passed",
    "mutation": (
        "two plants in lambdas/web/site_api_vitals.py::handle_vitals, ONE AT A TIME: M1 the reader queries "
        "USER#matthew#SOURCE#clinical and serves the ECG classification field by name per row (names a "
        "channel field); M2 the reader queries the same partition and serves dict(r) per row (names NO channel token — "
        "the row-dump shape the sweep cannot see)."
    ),
    "observed": (
        "M1 3 failed / 4 passed (the allowlist sweep and the never-tree sweep name site_api_vitals.py; the "
        "planted-reader control also red because M1 raised NameError inside the walk). M2 1 failed / 6 passed "
        "(test_no_api_route_serves_a_channel_row: /api/vitals and /api/snapshot leak every channel field and "
        "sentinel value, bare and with source=clinical params). Restored 7 passed."
    ),
    "scope": (
        "The sweep reads lambdas/ mcp/ site/ scripts/ deploy/ cdk/ (deploy/generated skipped). The walk calls every "
        "site-API GET route (ROUTES + _SIMPLE_ROUTES + inline _dispatch_route branches) in a subprocess against a "
        "partition-aware fake table holding one channel row; S3/HTTP/Bedrock raise, so a route that serves only "
        "from S3 or a POST door is outside the walk (the sweep covers those by name)."
    ),
    "proved_on": "2026-10-18",
}


# #5059 (2026-10-19): the guidance-freshness flag's closed reader set (never a gate on intensity, never
# published). Proved by hand on the lane, each plant restored from a byte copy.
STRUCTURAL_HAND_PROOFS["structural::test_guidance_freshness_5059.py"] = {
    "gate_name": "test_guidance_freshness_5059.py",
    "command": "python3 -m pytest tests/test_guidance_freshness_5059.py -q -p no:cacheprovider   # baseline 15 passed (13 at lane open; +2 at the charter-w2 merge)",
    "mutation": (
        "three plants, ONE AT A TIME: M1 append `from health import guidance_freshness` to "
        "lambdas/web/site_api_vitals.py (a published module reaches the flag); M2 append a `# guidance_freshness` "
        "line to lambdas/coach/critics.py (a critic names the flag); M3 flip `latest > effective` to `>=` in "
        "lambdas/health/guidance_freshness.py (a same-day load reads stale). Added at the charter-w2 merge: M4 drop `published or` "
        "from coach_context._freshness_view (the flag reaches a published context)."
    ),
    "observed": (
        "M1 1 failed / 12 passed (test_the_flag_has_a_closed_reader_set_and_no_web_or_email_module_reaches_it names "
        "site_api_vitals.py). M2 1 failed (the same test names critics.py). M3 1 failed / 12 passed "
        "(test_fresh_when_the_record_is_on_or_after_the_latest_appointment). Restored 13 passed. M4 (on the merge, 15 tests) "
        "1 failed / 14 passed (test_the_coach_context_states_the_flag_on_the_owner_channel_and_omits_it_published); "
        "restored 15 passed."
    ),
    "scope": (
        "The sweep is a TEXT match for `guidance_freshness` over every .py under lambdas/ and mcp/ against a five-file "
        "allowlist (the three reference surfaces + #5071's plan_helpers/coach_context), plus a source check that tools_plan assigns the flag once and _run_stage_2 never names it. The "
        "identical-prescription test compares a constraint block and four deterministic critic verdicts with and "
        "without a stale flag; it is a contract, not a mutation-proved gate — the flag is attached after the engine, "
        "so the sweep is what stops a prescribing module from starting to read it."
    ),
    "proved_on": "2026-10-19",
}


# #5072 (2026-10-19): the panel rubric's regression gate over the golden plan cases. Proved on the lane
# against the REAL tracked files, one plant at a time, each restored from a byte copy (md5 checked).
GUARD_PROOFS.update(
    {
        "guard::scripts/panel_rubric_gate.py": {
            "gate_name": "scripts/panel_rubric_gate.py",
            "command": "python3 scripts/panel_rubric_gate.py --recorded ; python3 -m pytest tests/test_panel_rubric_5072.py -q -p no:cacheprovider   # baseline exit 0 (5 of 5 cases behaved); 11 passed",  # noqa: E501
            "mutation": (
                "M1 lambdas/training/panel_rubric.py check_cardio_dosed counts every cardio block as dosed (the check stops "
                "discriminating). M2 scripts/panel_rubric_gate.py run()'s `return (1 if failed else 0), lines` -> `return 0, lines`. "
                "M3 check_minutes_band's floor raised 10 min (`lo + 10 <= m`), which the good charter plan can no longer meet. "
                "md5 panel_rubric.py 9bf6ab224fd1df207535b58ab963b501 and panel_rubric_gate.py 741f422370ad5f9f77da16cd6f3d6f00 "
                "before and after each restore."
            ),
            "observed": (
                "2026-10-19. M1: exit 1 — `FAIL neg_cardio_no_dose ... galpin.cardio_dosed scored 10.0`. M2: 1 failed / 10 passed "
                "(test_the_gate_reds_when_a_check_stops_discriminating — the exit code stopped carrying the verdict). M3: exit 1 — "
                "`FAIL good_charter_plan ... seats below 9: ['hollywood_transformation_trainer']`. RESTORED: exit 0, 11 passed. "
                "RE-PROVED 2026-10-24 (#5318): owner ruling A4 dropped the charter's lifting-minute floor, so check_minutes_band "
                "became check_minutes_under_ceiling (no floor to raise). M3 now lowers its ceiling 15 min (`m <= cap - 15`): "
                "exit 1 — `FAIL good_charter_plan ... hollywood_transformation_trainer=8.0`, 7 of 8 cases behaved; lowered 10 "
                "min the good plan still passes (its sessions sit at or under 65 min), recorded rather than hidden. md5 "
                "panel_rubric.py 757f71f9c0fbb99f7144d66ffc7ad68c before and after; RESTORED: exit 0, 12 passed."
            ),
            "scope": (
                "Proves the recorded-mode gate reds on a control that slips a criterion it exists to fail, on a good plan that "
                "drops below the charter's panel_target, and that the exit code carries the verdict. The --live judge path "
                "(Bedrock, route charter.judge_gate) is not exercised here — the recorded replies stand in for it; its first live "
                "run is the driver's after the owner applies the workflow + the Sonnet grant."
            ),
            "proved_on": "2026-10-19",
        },
    }
)
CI_PROOFS["ci::panel-rubric-gate.yml::gate::3"] = {
    "gate_name": "gate / Recorded judge (gating, free)",
    "command": 'bash -eo pipefail -c "$(the step\'s run: text read from .github/workflows/panel-rubric-gate.yml)"   # = python3 scripts/panel_rubric_gate.py --recorded; baseline exit 0',  # noqa: E501
    "mutation": (
        "The step's REAL `run:` text (read from the workflow YAML, unpiped) executed under `bash -eo pipefail`, with the "
        "same plants as guard::scripts/panel_rubric_gate.py: M1 check_cardio_dosed counts every cardio block as dosed; M3 "
        "check_minutes_band's floor raised 10 min. md5 panel_rubric.py 9bf6ab224fd1df207535b58ab963b501 before and after. "
        "#5318 (2026-10-24): M3 is now check_minutes_under_ceiling's ceiling lowered 15 min (the floor is gone, owner ruling "
        "A4); md5 panel_rubric.py 757f71f9c0fbb99f7144d66ffc7ad68c before and after."
    ),
    "observed": (
        "2026-10-19. M1: step exit 1 (`FAIL neg_cardio_no_dose ... galpin.cardio_dosed scored 10.0`). M3: step exit 1 "
        "(`FAIL good_charter_plan ... seats below 9`). RESTORED: step exit 0. 2026-10-24 (#5318) M3 re-run: step exit 1, "
        "RESTORED: step exit 0."
    ),
    "scope": (
        "Proves the step carries the script's verdict (no pipe, no `|| true`). It does not prove the path filter fires on "
        "every #5072 Set member — that is a reading of the `paths:` list against the issue's enumeration, stated on the PR."
    ),
    "proved_on": "2026-10-19",
}


# #5086 (2026-10-19): the synced chat-skill drift check — the claude.ai account copy of coach-session (synced DOWN to
# this machine in two places) against its one repo source. Proved by hand on the lane, each plant restored from a byte copy.
GUARD_PROOFS["guard::scripts/check_synced_skill_drift.py"] = {
    "gate_name": "scripts/check_synced_skill_drift.py",
    "command": "python3 -m pytest tests/test_synced_skill_drift_5086.py -q -p no:cacheprovider   # baseline 12 passed",
    "mutation": (
        "two plants in scripts/check_synced_skill_drift.py, ONE AT A TIME: M1 `_same()` returns True (every copy compares "
        "in sync — the dark mode); M2 `run()` returns 0 when a copy drifted (drift reported but the exit code says clean)."
    ),
    "observed": (
        "M1 3 failed / 9 passed (a differing copy, a description-only change and a named stale copy each read in sync); the "
        "CLI against the REAL stale synced copies on this laptop printed `coach-session: 2 of 2 synced copies match the repo "
        "source`, exit 0 — the false green the test catches. M2 2 failed / 10 passed (the differing-copy and the env/explicit "
        "path tests). Restored 12 passed; the CLI back to `0 of 2 synced copies match`, exit 1."
    ),
    "scope": (
        "Compares name + description + the whitespace-normalised body only; another frontmatter key differing is NOT drift by "
        "design (the upload strips allowed-tools). Standalone/manual — not wired into blocking CI, and on CI it reports "
        "`skipped: no synced copy on this machine` (exit 0) because the synced copy exists only where the desktop app runs. "
        "It sees the two local copies the app writes, never the claude.ai account itself: a local copy lagging a fresh upload "
        "reads as drift until the app's next sync round."
    ),
    "proved_on": "2026-10-19",
}

STRUCTURAL_HAND_PROOFS["structural::test_block_retro_5079.py"] = {
    "gate_name": "test_block_retro_5079.py",
    "command": "python3 -m pytest tests/test_block_retro_5079.py -q -p no:cacheprovider   # baseline 13 passed",
    "mutation": (
        "two plants, ONE AT A TIME: M1 append `from training import block_retro  # noqa` to lambdas/web/site_api_vitals.py "
        "(a published module reaches the owner-only retro); M2 create lambdas/emails/_m5079/x.py holding `# block_retro` "
        "(a NESTED email module names it — the os.walk depth)."
    ),
    "observed": (
        "M1 1 failed / 12 passed (test_no_published_surface_imports_the_retro names site_api_vitals.py). M2 1 failed / 12 passed "
        "(the same test names lambdas/emails/_m5079/x.py). Restored 13 passed (re-run 2026-10-19 after the review fix round); site_api_vitals.py md5 9ce13aa40d614bc569fd9c3e23046dec "
        "before and after."
    ),
    "scope": (
        "The sweep is a TEXT match for `block_retro` over every .py under lambdas/web/ and lambdas/emails/ (os.walk, nested "
        "packages included). The rest of the file is contract tests of lambdas/training/block_retro.py on a fixture block "
        "(reproducibility, the combine rule, movers, fixes, the prediction graders, the RETRO# row, the skill's wiring) — "
        "contracts, not mutation-proved gates."
    ),
    "proved_on": "2026-10-19",
}


# #5221 (2026-10-20): the additive-IAM gate at PR time — the PR's synth against the base tip's synth, no AWS.
# Proved on the lane, each plant restored from a byte copy (md5 checked).
GUARD_PROOFS["guard::deploy/check_iam_additive_pr.py"] = {
    "gate_name": "deploy/check_iam_additive_pr.py",
    "command": "python3 -m pytest tests/test_iam_gate_pr_5221.py -q -p no:cacheprovider   # baseline 12 passed",
    "mutation": (
        "three plants in deploy/check_iam_additive_pr.py, ONE AT A TIME: M1 decide()'s unacknowledged OWNER-REQUIRED branch "
        "`return 1, lines` -> `return 0, lines` (the finding prints but the exit says clean); M2 `if ack:` -> `if True:` (every "
        "finding reads as acknowledged); M3 findings() `!= OWNER` -> `== OWNER` (the owner-required stacks are the ones skipped). "
        "md5 2d94abbfcf8977d571dad78d861f88be before and after each restore."
    ),
    "observed": (
        "2026-10-20. M1 3 failed / 9 passed (the EventBridge-rule negative control, the new-stack fail-closed case, decide()). "
        "M2 3 failed / 9 passed (the same three). M3 3 failed / 9 passed (the negative control, the ack warning naming the "
        "statement, the new-stack case). RESTORED 12 passed."
    ),
    "scope": (
        "Proves the driver carries the gate's OWNER-REQUIRED verdict to its exit code, names stack + statement, and lets the "
        "`owner-required-ack` label downgrade only an evaluated finding. The `cdk synth` + `git archive` legs are proved by the "
        "CI step's proof below (a real synth), not by this unit file."
    ),
    "proved_on": "2026-10-20",
}
CI_PROOFS["ci::iam-gate-pr.yml::gate::3"] = {
    "gate_name": "gate / IAM additive gate on the PR delta (red on OWNER-REQUIRED unless labelled owner-required-ack)",
    "command": 'BASE_SHA=$(git rev-parse HEAD) IAM_GATE_ACK=false bash -eo pipefail -c "$(the step\'s run: text read from .github/workflows/iam-gate-pr.yml)"   # baseline exit 0',  # noqa: E501
    "mutation": (
        "The step's REAL `run:` text (read from the workflow YAML, unpiped) under `bash -eo pipefail`, with real `cdk synth` of "
        "both sides. Plant: the incident itself — `git show 4a39ffc57 -- cdk/stacks/serve_stack.py config/schedules.json | git "
        "apply -R` puts PR #5217's evening check-in rule back in the working tree, so head = rule + its implicit "
        "Lambda::Permission and base = HEAD without it. Restored with `git checkout --` (md5 serve_stack.py "
        "e6b57a4f19f5690f331dbfef1950959f, schedules.json f1ce2eff80ca1b9abab0801b7733c192 before and after)."
    ),
    "observed": (
        "2026-10-20. Planted: step exit 1, `::error title=IAM gate OWNER-REQUIRED: LifePlatformServe::new-iam-resource "
        "TelegramEveningCheckinAllowEventRuleLifePlatformServeTelegramCoachWorker18474C2793320252: AWS::Lambda::Permission` — the "
        "line main's Plan printed with --live at 04:05Z. Planted with IAM_GATE_ACK=true: exit 0 (warning). RESTORED: exit 0."
    ),
    "scope": (
        "Proves the step reds on the incident shape with no AWS and that the label path is the only soft one. It does not prove "
        "the GitHub `paths:` filter fires — tests/test_iam_gate_pr_5221.py checks it through deploy/workflow_path_checks.py's "
        "derivation — and its first live run on a PR is the issue's live proof."
    ),
    "proved_on": "2026-10-20",
}

STRUCTURAL_HAND_PROOFS["structural::test_habit_tier_set_guard_5232.py"] = {
    "gate_name": "test_habit_tier_set_guard_5232.py",
    "command": "python3 -m pytest tests/test_habit_tier_set_guard_5232.py -q   # baseline 2 passed",
    "mutation": (
        'lambdas/ai/ai_context.py `habit_tier(meta) > 1` reverted to the shipped raw `meta.get("tier", 2) > 1` '
        "(the literal pre-#5232 compare on a registry meta); sed -i '' with the file diffed before the verdict was read."
    ),
    "observed": (
        "MUTATED: test_no_raw_registry_tier_compare_in_lambdas failed (names the reverted ai_context.py line) alongside "
        "test_outcome_context_and_streaks_read_string_tiers; the mutation was removed with git checkout and the guard "
        "returned to 2 passed. Watched 2026-10-20."
    ),
    "scope": (
        'An AST sweep of lambdas/ and mcp/ for a `.get("tier")` / `["tier"]` read compared with a numeric literal or an '
        "ordering operator. Does NOT see a registry tier copied into a local variable first and compared later, nor a "
        "compare spelled through a helper other than habit_tier; character/budget/evidence tiers are string- or int()-wrapped "
        "and never match."
    ),
    "proved_on": "2026-10-20",
}
# ── #4588 (2026-10-18): the cut-over's "every existing URL still resolves" gate ─────────────
# `tests/test_v4_redirects_function.py` became a structural gate when the cut-over rehearsal
# added `test_every_existing_url_still_resolves_4588` (an os.walk of site/). The mutations are
# the cut-over's own failure modes, each planted in the real tracked files and reverted.
GUARD_PROOFS["structural::test_v4_redirects_function.py"] = {
    "gate_name": "test_v4_redirects_function.py",
    "command": "python3 -m pytest tests/test_v4_redirects_function.py::test_every_existing_url_still_resolves_4588 -q   # baseline 1 passed",
    "mutation": (
        "M1: the `/start/` -> `/` 301 put back into deploy/generated/v4_redirects_function.js (the edge left "
        "unpublished after the cut-over). M2: site/coaches/index.html moved away (a cut-over page missing). "
        "M3: site/story/about/index.html deleted (an existing page dropped)."
    ),
    "observed": (
        "M1 1 failed: `pages under site/ that a 301 shadows at the edge: ['/start/']`. M2 1 failed: `URLs that no "
        "longer resolve to a file under site/: ['/coaches/']`. M3 1 failed: `URLs that no longer resolve to a file "
        "under site/: ['/about/', '/dispatches/about/', '/mission/', '/story/about/']`. REVERTED: 1 passed. "
        "Watched 2026-10-18 in the #4588 lane, re-run on the rebuilt rehearsal; re-run 2026-10-23 on the refresh onto ea6f23cb4."
    ),
    "scope": (
        "Offline only: a URL resolves when the edge function's hops end on a file under site/. The URL set is "
        "the site/ pages, the committed sitemap and every redirect source, so a page that is in none of those "
        "and is deleted is not seen (it leaves the set with its file). Says nothing about the live edge — the "
        "published CloudFront function can lag deploy/generated/ until the owner publishes it — nor about the "
        "generated-content origin (/journal/posts/week-*), which KNOWN_UNRESOLVED_4588 names."
    ),
    "proved_on": "2026-10-23",
}

STRUCTURAL_HAND_PROOFS["structural::test_journal_silence_public_surfaces_5131.py"] = {
    "gate_name": "test_journal_silence_public_surfaces_5131.py",
    "command": "python3 -m pytest tests/test_journal_silence_public_surfaces_5131.py -q   # baseline 9 passed",
    "mutation": (
        "Three, each applied by a scratch script and restored before the next: (a) lambdas/web/site_api_lambda.py's "
        "`return guard_api_response(result, logger)` reverted to `return result`; (b) the public_body() wrap removed from "
        "lambdas/compute/coach_memoir_lambda.py's put_object Body; (c) a new lambdas/web/planted_5131_probe.py writing "
        "`generated/planted.json` with put_object, then deleted."
    ),
    "observed": (
        "MUTATED: (a) test_every_site_api_route_serves_no_journal_silence failed naming 140 routes; (b) "
        "test_every_derived_surface_is_classified failed 'compute/coach_memoir_lambda.py is GUARDED but never calls'; (c) the "
        "same test failed 'NEW public writer web/planted_5131_probe.py is unclassified'. Restored: 9 passed. Watched 2026-10-23."
    ),
    "scope": (
        "Derives the reader-facing writer set by AST: Function-URL Lambdas in cdk/stacks, lambdas/ modules with an S3 write "
        "call plus a `generated/...` constant, and lambdas/ modules calling an SES send. Does NOT see a generated/ writer "
        "whose key is built only from a constant imported from another module, an S3 write through a non-boto helper, or a "
        "guarded module that calls the guard on one write and not another (the check is per module)."
    ),
    "proved_on": "2026-10-23",
}

# ── #5316: the fleet drift checks (a rollback overlapped a newer deploy and finished last) ──
CI_PROOFS["ci::ci-cd.yml::deploy::5"] = {
    "gate_name": "deploy / Fleet drift check (#5316)",
    "command": (
        "The step's own `run:` line with ${{ github.sha }} and ${{ needs.reconcile.outputs.build_sha }} substituted: "
        "`python3 deploy/check_fleet_drift.py --expect '<sha>,<sha>'`, run LIVE and read-only (lambda:GetFunction + a "
        "ranged GET of each presigned code URL) against the real fleet from the lane checkout."
    ),
    "mutation": (
        "The input the step exists for: the expected sha set to d944d9521 (CI's last deploy) while every function is "
        "live on 6984087e0 (the attended fleet redeploy of 2026-10-25) — a fleet that is not on the sha this run stamped. "
        "Unit level: tests/test_rollback_serialise_5316.py (the deploy-job mode holds the exact sha; a descendant is still a "
        "mismatch there)."
    ),
    "observed": (
        "2026-10-24 (lane). CONTROL (--expect 6984087e0…,6984087e0…): exit 0, 'live build shas: 6984087e0 x109', 'every "
        "function is on 6984087e0'. MUTATED (--expect d944d9521…): exit 1, '::error title=Fleet drift (#5316)::109 drifted, "
        "0 unverified, 0 on d944d9521'."
    ),
    "scope": (
        "ADVISORY (continue-on-error): an exit 1 marks the step, never the deploy job, so smoke-test and the rollback still "
        "key on the deploy. Reads build_info.json's git_sha, so a function whose bundle carries none, or whose read fails, is "
        "UNVERIFIED (exit 2), never on-sha. The fleet list is ci/lambda_map.json minus not_deployed plus both MCP functions."
    ),
    "proved_on": "2026-10-24",
}
CI_PROOFS["ci::ci-cd.yml::rollback-on-smoke-failure::3"] = {
    "gate_name": "rollback-on-smoke-failure / Post-rollback fleet drift",
    "command": (
        "The step's own `run:` line, `python3 deploy/check_fleet_drift.py --expect-deploy-base`, run LIVE and read-only from "
        "the lane checkout with GH_TOKEN set (the deploy base is check_deploy_deadman.last_deployed_sha, the base Plan diffs "
        "from)."
    ),
    "mutation": (
        "The 2026-10-24 incident shape, live: main(['--expect-deploy-base']) with collect_deployed_shas() wrapped to replace "
        "daily-brief's live build sha by 2f7595a3c (d944d9521~1) — one function left on code older than main's newest "
        "successful deploy, as the overlapping rollback left 62."
    ),
    "observed": (
        "2026-10-24 (lane). CONTROL: exit 0 — deploy base d944d952163f, 'AHEAD: 109 function(s) on a later deploy from main' "
        "(the attended 6984087e0 redeploy descends from it). MUTATED: exit 1 — 'DRIFT: 1 function(s) are NOT on main's "
        "expected deploy: daily-brief live 2f7595a3c', '1 drifted, 0 unverified, 0 on d944d9521, 108 ahead'."
    ),
    "scope": (
        "ADVISORY (continue-on-error), reporting into the rollback's SNS message. 'Ahead' needs git ancestry, so the job's "
        "checkout is fetch-depth 0; a sha git cannot place is drift, never ahead. Right after a rollback with no newer deploy "
        "the reverted functions read as drift against this run's own deploy — that IS the state to report (the fleet is behind "
        "main and nothing redeploys it until the next code push or a deploy_all)."
    ),
    "proved_on": "2026-10-24",
}
GUARD_PROOFS["guard::deploy/check_fleet_drift.py"] = {
    "gate_name": "deploy/check_fleet_drift.py",
    "command": (
        "python3 -m pytest tests/test_rollback_serialise_5316.py -q   # baseline 19 passed; plus the CLI live and read-only: "
        "python3 deploy/check_fleet_drift.py --expect <sha>"
    ),
    "mutation": (
        "M1: `same_commit()`'s `return any(...)` replaced by `return True or any(...)` in the real tracked file (md5 "
        "39fc31e7… before and after, restored by copying the file back) — every live sha reads as the expected deploy. "
        "LIVE input the script exists for (unmutated): --expect d944d9521… while no function is live on it."
    ),
    "observed": (
        "2026-10-25. BASELINE 19 passed. M1 RED: 7 failed, 12 passed (test_owner_check_is_pure_and_names_each_outcome, "
        "test_THE_INCIDENT_a_function_a_newer_deploy_owns_is_SKIPPED_NEWER_and_never_written, "
        "test_compare_buckets_every_function_and_drift_exits_1, test_deploy_base_mode_reads_a_later_main_deploy_as_ahead_and_the_"
        "incident_as_drift, …); M1 LIVE --expect d944d9521… exit 0 ('every function is on d944d9521' — blind). REVERTED 19 "
        "passed. UNMUTATED LIVE --expect d944d9521…: exit 1, '109 drifted, 0 unverified, 0 on d944d9521'. Control on "
        "2026-10-24 (lane): --expect 6984087e0… exit 0, 'live build shas: 6984087e0 x109'."
    ),
    "scope": (
        "Reads build_info.json git_sha per function over a ranged GET (check_deploy_deadman.read_build_sha); a function with "
        "no fingerprint or a failed read is UNVERIFIED (exit 2), never on-sha. Fleet = ci/lambda_map.json minus not_deployed "
        "plus both MCP functions. 'Ahead' (--expect-deploy-base) needs git ancestry; a sha git cannot place is drift. Wired "
        "advisory (continue-on-error) in ci-cd.yml and as rollback_lambda.sh's --owner-check."
    ),
    "proved_on": "2026-10-25",
}
GUARD_PROOFS["guard::deploy/rollback_fleet.sh"] = {
    "gate_name": "deploy/rollback_fleet.sh",
    "command": (
        "python3 -m pytest tests/test_rollback_serialise_5316.py -q   # baseline 19 passed; "
        "test_the_fleet_rollback_tallies_skipped_newer_and_does_not_fail_on_it runs the real script against a PATH-first "
        "fake `aws` serving a live bundle stamped by a NEWER run"
    ),
    "mutation": (
        "Two, each in the real tracked file (md5 2a2beade… before and after, restored by copying back). M2: the per-function "
        "call made `ROLLBACK_EXPECT_SHA= bash rollback_lambda.sh` — the sha check dropped, the 2026-10-24 sha-blind revert. "
        "M3: the `3)` SKIPPED_NEWER case relabelled `3000)` — a skipped function falls into the failed branch."
    ),
    "observed": (
        "2026-10-25. BASELINE 19 passed. M2 RED: 1 failed, 18 passed — the fleet run printed 'Rollback complete: 1 "
        "succeeded' per function (a newer deploy's function reverted) instead of '3 skipped-newer'. M3 RED: 1 failed, 18 "
        "passed — exit 1, '0 skipped-newer … 3 failed', '::error::3 Lambda(s) could not be rolled back'. REVERTED 19 passed."
    ),
    "scope": (
        "The fleet list is the jq over ci/lambda_map.json (minus not_deployed) plus both MCP functions, the set "
        "deploy_fleet.sh ships. Exit 1 only when a revert was attempted and broke; no-artifact (2) and skipped-newer (3) are "
        "reported, not failed. With ROLLBACK_EXPECT_SHA unset it reverts unconditionally (attended path) and warns."
    ),
    "proved_on": "2026-10-25",
}
GUARD_PROOFS["guard::scripts/reconcile_child_guard.py"] = {
    "gate_name": "scripts/reconcile_child_guard.py",
    "command": (
        "python3 -m pytest tests/test_reconcile_child_guard_5384.py -q   # baseline 11 passed; the end-to-end tests run the "
        "real deploy/reject_deployment.sh against a PATH-first stub `gh` and assert whether a rejecting POST was sent"
    ),
    "mutation": (
        "Three, each in the real tracked file (md5 9b9ab547… before and after, restored by copying back). M1: "
        '`if parents_of(run["head_sha"]) == [target_sha]:` replaced by `if True:` — any later reconcile-subject run protects. '
        "M2: the unreadable-verdict return changed from EXIT_INDETERMINATE to EXIT_CLEAR — a failed API read lets the reject through "
        "blind. M3: `is_reconcile_subject` made `return False` — the bot's commit is never recognised, so the 2026-10-26 incident "
        "shape is cleared."
    ),
    "observed": (
        "2026-10-26. BASELINE 11 passed. M1 RED: 2 failed, 9 passed (test_every_non_protecting_shape_is_clear, "
        "test_unreadable_verdict_refuses_rather_than_rejecting_blind). M2 RED: 1 failed, 10 passed "
        "(test_unreadable_verdict_refuses_rather_than_rejecting_blind). M3 RED: 5 failed, 6 passed (incl. "
        "test_script_refuses_to_reject_the_run_a_reconcile_child_defers_to). REVERTED 11 passed."
    ),
    "scope": (
        "Decides only whether a NEWER ci-cd.yml run on main is the bot's single-parent reconcile commit whose parent is the "
        "target run's head sha (the real parent list from the commits API, not the subject alone). It does not judge whether the "
        "child's Plan actually deferred (that is check_deploy_deadman --deploy-base); it refuses on the shape, and `--force-ancestor` "
        "on reject_deployment.sh overrides. Also carries stranded_reconcile_shape, the post-hoc detector check_main_green renders."
    ),
    "proved_on": "2026-10-26",
}

# #5473 (2026-10-28): the pinned binary-layer manifests are scanned in CI, and a scan that cannot
# run reds. One guard script (both pip-audit legs) + the layer workflow's step + ci-lint's
# re-plumbed blocking step. Every plant restored from a byte copy (md5 checked).
GUARD_PROOFS["guard::scripts/check_pip_audit.py"] = {
    "gate_name": "scripts/check_pip_audit.py",
    "command": "python3 -m pytest tests/test_check_pip_audit_5473.py -q -p no:cacheprovider   # baseline 14 passed",
    "mutation": (
        "Four plants in scripts/check_pip_audit.py, ONE AT A TIME (md5 9183f43a668c8a6ad226936c0d1bc316 before and after each "
        "restore): M1 classify()'s `if proc.returncode != 0:` -> `if False:` (a non-zero pip-audit exit with no finding reads "
        "clean); M2 the not-JSON branch returns CLEAN instead of ERROR (the Lambda's `No module named pip` shape reads as 0 "
        "vulnerabilities); M3 main()'s red set `(VULNERABLE, ERROR)` -> `(ERROR,)` (a finding no longer exits 1); M4 "
        "ignore_ids_for() ignores scope= (`e.applies_to(manifest)` -> `True`, the garth certifi waiver travels to every manifest)."
    ),
    "observed": (
        "2026-10-28. M1 1 failed / 13 passed (test_classify_every_red_shape_and_the_one_green_one). M2 2 failed / 12 passed "
        "(the classify test, test_the_scan_that_cannot_run_reds_and_never_reads_zero_vulnerabilities). M3 2 failed / 12 passed "
        "(test_NEGATIVE_CONTROL_a_vulnerable_pillow_pin_reds_the_layer_scan, the live-tree scope test). M4 3 failed / 11 passed "
        "(the parser test, test_real_allowlist_scopes_the_garth_certifi_waiver_to_garmin_only, the live-tree scope test). "
        "RESTORED 14 passed."
    ),
    "scope": (
        "pip-audit is a fake runner in the unit file; the real pip-audit legs are proved by the two CI-step records below. "
        "Exact-pin mode scans what the manifest says the layer holds (--disable-pip --no-deps); it cannot see a layer whose "
        "manifest is stale against the live zip — tests/test_layer_build_manifest.py and --check-manifest own that."
    ),
    "proved_on": "2026-10-28",
}
CI_PROOFS["ci::layer-pip-audit.yml::audit::2"] = {
    "gate_name": "audit / pip-audit every pinned layer manifest (blocking)",
    "command": (
        'bash -eo pipefail -c "$(the step\'s run: text read from .github/workflows/layer-pip-audit.yml)" in a fresh venv on '
        "PATH (the step's own `pip install` of the ci_pins pip-audit==2.10.1)   # baseline exit 0"
    ),
    "mutation": (
        "The step's REAL run: text, real pip-audit, real OSV/PyPI advisory lookups. Plant: lambdas/requirements/pillow.txt "
        "`pillow==13.0.0` -> `pillow==12.3.0` (the version the 41 Dependabot advisories were filed against), restored from a "
        "byte copy (md5 ff4f5ddbfa7251fdc80b3026cea30e4e before and after)."
    ),
    "observed": (
        "2026-10-28. BASELINE exit 0: SCANNED CLEAN garmin.txt packages=18 (allowlisted: GHSA-6q48-6c7w-9gw2), lameenc.txt "
        "packages=1, pillow.txt packages=1; '3 manifest(s) scanned (20 packages), 16 empty, 0 red'. PLANTED exit 1: 'SCANNED "
        "VULNERABLE lambdas/requirements/pillow.txt packages=1 pillow==12.3.0 PYSEC-2026-4327 …', '::error title=Dependency "
        "vulnerability (blocking)::lambdas/requirements/pillow.txt: VULNERABLE'. A direct run on a pillow==12.3.0 fixture "
        "reported 39 advisories. RESTORED exit 0."
    ),
    "scope": (
        "Proves the step reds on a vulnerable layer pin through the real tool. It does not prove the schedule fires (that is "
        "scripts/check_cron_freshness.py's watched row) or that the #1447 filer opens an issue on a scheduled red; the first "
        "live scheduled/dispatched run on main is #5473's closing proof."
    ),
    "proved_on": "2026-10-28",
}
CI_PROOFS["ci::ci-lint.yml::lint::9"] = {
    "gate_name": "lint / Dependency Security Scan (pip-audit — ENFORCED, allowlisted)",
    "command": (
        'bash -eo pipefail -c "$(the step\'s run: text read from .github/workflows/ci-lint.yml)" in a fresh venv on PATH   '
        "# baseline exit 0"
    ),
    "mutation": (
        "#5473 re-plumbed this step onto scripts/check_pip_audit.py --resolve. The step's REAL run: text, real pip-audit "
        "2.10.1 resolving both manifests. Plant: `pillow==12.3.0` appended to cdk/requirements.txt, restored from a byte copy "
        "(md5 56bd75d992072387b6c68ba5841b23be before and after)."
    ),
    "observed": (
        "2026-10-28. BASELINE exit 0: SCANNED CLEAN requirements-dev.txt packages=98, cdk/requirements.txt packages=14. "
        "PLANTED exit 1: 'SCANNED VULNERABLE cdk/requirements.txt packages=15 pillow==12.3.0 PYSEC-2026-4327 …', '::error "
        "title=Dependency vulnerability (blocking)::cdk/requirements.txt: VULNERABLE'. RESTORED exit 0."
    ),
    "scope": (
        "Resolve mode: the transitive set is whatever pip resolves on the runner, as before #5473; a dependency pip-audit "
        "skips is reported, not failed (the pre-#5473 semantics). This step runs on the push-to-main path only (ci-cd.yml "
        "calls ci-lint.yml), so a PR does not exercise it."
    ),
    "proved_on": "2026-10-28",
}

# ── ATTEMPTED and NOT proved, extracted from scripts/gate_census.py for its #1665 ceiling ──
# #4284 (ADR-165): the REQUIRED_EB_RULES entries re-pointed at the rules that stay fixed-UTC.
_EB_RULES_4284_REASON = (
    "#4284 (ADR-165) — NOT PROVED. A REQUIRED_EB_RULES entry is a live-AWS DescribeRule probe (tests/test_integration_aws.py "
    "I6, post-deploy only); proving it can fail means deleting or disabling the live rule, an AWS mutation no lane may make. "
    "The entry replaced the Whoop/Todoist/FreshnessChecker rules, which moved to EventBridge Scheduler with every other zoned "
    "row (checked in the same test by GetSchedule); what stays an Events rule is the fixed-UTC set: the utc_reason opt-outs "
    "and the rate rows."
)
ATTEMPTED_UNPROVEN_EXTRACTED: dict[str, str] = {
    f"registry::tests/test_integration_aws.py::REQUIRED_EB_RULES::{rule}": _EB_RULES_4284_REASON
    for rule in (
        "LifePlatformIngestion-HabitifyIngestionSchedule8F58-20xjBrPYKtC8",
        "LifePlatformIngestion-HevyBackfillSchedule97BF5DD5-bBl2eglWL6ag",
        "LifePlatformOperational-DlqConsumerScheduleEC15B7F4-jl4JyU2rFaNS",
    )
}

# #5534 — the v9 root deploy's live visual sweep (gate_census.py sits at its 1000-line ceiling, so the record lives here).
ATTEMPTED_UNPROVEN_EXTRACTED["ci::web-preview-deploy.yml::visual-qa::4"] = (
    "#5534 the v9 ROOT deploy's visual + AI-vision sweep — NOT PROVED from a lane. The step is site-deploy.yml's own sweep "
    "(`python3 qa/visual_qa.py --screenshot`, the same unproven step there, sealed 2026-09-05; since #6340 `--ai-qa "
    "--ai-qa-max-tier 1` only on an ai_qa=true dispatch, a reported `--ai-qa-skipped` otherwise) "
    "re-pointed at the live site after a root sync; it needs the live root, Playwright against averagejoematt.com and the "
    "diagnosis role for Bedrock, none of which a lane has, and the job itself is skipped until www/owned_paths.json says "
    "live_at_root. What IS proved offline: the sweep's page set — qa/qa_manifest.py derives the v9 rows from the committed "
    "route manifest with the switch forced on (tests/test_v9_cutover_5534.py::test_registry_derives_the_v9_rows_once_the_switch_"
    "is_on, mutation M3) — and the rollback the step feeds (deploy/www_root_rollback.sh: declined on an explicit `false`, "
    "restore otherwise). The live half is watched on the first root run after the owner's switch merge."
)

# #5612 (owner ruling F): the advice link — evidence-only, one writer, no backfill, partition isolation.
STRUCTURAL_HAND_PROOFS["structural::test_advice_links_5612.py"] = {
    "gate_name": "test_advice_links_5612.py",
    "command": "python3 -m pytest tests/test_advice_links_5612.py -q -p no:randomly   # baseline 19 passed",
    "mutation": (
        "Four plants in the real tracked tree, ONE AT A TIME, each restored from a byte copy: M1 a `_m()` appended to "
        "lambdas/coach/coach_nudge_engine.py importing coach.advice_links and calling build_link_record(state='acted_on') (a "
        "compute path deriving a state); M2 the evidence check in lambdas/coach/advice_links.py::_evidence disarmed "
        '(`if False:`); M3 `& Key("sk").begins_with("DECISION#")` removed from lambdas/web/site_api_thirdwall.py (a '
        "decisions reader that would count link rows); M4 the state enum in mcp/tools_advice_links.py cut to "
        "['acted_on', 'unknown'] (the copy drifting from the registry)."
    ),
    "observed": (
        "2026-11-02, this lane. BASELINE 19 passed. M1: 2 failed (the one-writer sweep and the no-backfill sweep). M2: 1 failed "
        "(test_every_evidence_requiring_state_is_refused_without_evidence). M3: 1 failed (test_every_decision_reader_of_the_shared_"
        "partition_narrows_on_its_prefix). M4: 1 failed (test_the_tool_schema_enums_equal_the_registry_both_ways). REVERTED 19 "
        "passed each time. The assignment detector's own control is in-test (test_the_state_sweep_can_fail)."
    ),
    "scope": (
        "Repo-side only: the write validator on the tool's real args path over a FakeDdbTable whose query hook evaluates the boto3 "
        "Key condition, the get_decisions read of the same stored rows, and AST sweeps of `git ls-files *.py` outside tests/. NOT "
        "SEEN: the live MCP Lambda and the live decisions partition (no link row exists until the owner writes the first one)."
    ),
    "proved_on": "2026-11-02",
}

STRUCTURAL_HAND_PROOFS["structural::test_filing_rules_5607.py"] = {
    "gate_name": "test_filing_rules_5607.py",
    "command": "python3 -m pytest tests/test_filing_rules_5607.py -q -p no:randomly   # baseline 30 passed",
    "mutation": (
        "Five plants in the real tree, ONE AT A TIME, each restored from a byte copy: M1 a new lambdas/coach module building a "
        "sort key with the PREDICTION# prefix (an unrouted writer); M2 an import of the filing-rules module appended to "
        "lambdas/coach/grade_corrections.py (a correction path that could re-specify a stored row); M3 the judgement check in "
        "coach/filing_rules.validate_filing disarmed (`if False:`); M4 the recorded-at-filing branch of "
        "coach/conditional_branches.antecedent_verdict disarmed (a known antecedent re-derived at grading); M5 the updater's "
        "`_validate_filing(` call renamed (the coach path skipping the rules)."
    ),
    "observed": (
        "2026-11-03, this lane. BASELINE 30 passed. M1: 1 failed (test_every_prediction_writer_is_routed_or_named). M2: 1 failed "
        "(test_only_filing_paths_import_the_rules). M3: 2 failed (the real misfiled wordings; the 15 October call). M4: 1 failed "
        "(test_a_verdict_recorded_at_filing_is_never_re_derived). M5: 1 failed (test_the_updater_files_through_the_rules). "
        "REVERTED 30 passed each time."
    ),
    "scope": (
        "Repo-side only: the pure validator over real cycle-17 wordings, the branched-conditional grader over stubbed readers, and "
        "os.walk sweeps of lambdas/ mcp/ scripts/ deploy/. NOT SEEN: a live coach run filing through the rules (the first "
        "post-deploy PREDICTION# row carrying filing_rules_version is that proof)."
    ),
    "proved_on": "2026-11-03",
}

# The web gate made REQUIRED (owner ruling: the site build check is required before further implementation
# merges). Three entrants, all from one router: scripts/check_web_gate_required.py + web-gate.yml's scope and
# verdict steps. Proved offline on the lane export; the LIVE proof is the deliberately failing PR (PROPOSAL §6).
GUARD_PROOFS["guard::scripts/check_web_gate_required.py"] = {
    "gate_name": "scripts/check_web_gate_required.py",
    "command": "python3 -m pytest tests/test_web_gate_required_check.py -q -p no:cacheprovider   # baseline 25 passed",
    "mutation": (
        "Six plants, ONE AT A TIME (md5 a3e609d8b668a976d6607a1040100652 before and after): M1 a cancelled build passes "
        "the verdict; M2 a failed/cancelled scope job is ignored; M3 an unreadable diff answers run=false; M4 SCOPE drops "
        "deploy/www_owned_paths.py; M5 `*` crosses `/`; M6 an unwritable $GITHUB_OUTPUT inside Actions reads as success."
    ),
    "observed": (
        "2026-11-02, lane export of fcc341845: each of M1-M6 → 1 failed / 24 passed (the verdict table, the scope fail-safe, "
        "the on.push.paths parity, the GitHub-glob routing, the silent-answer refusal); RESTORED 25 passed, byte-identical."
    ),
    "scope": (
        "Offline: the routing and the verdict table. NOT SEEN offline: GitHub's own job-result strings and the test-merge "
        "commit's first parent — those are the live demo PRs (a www PR with a planted sentinel, a docs-only PR)."
    ),
    "proved_on": "2026-11-02",
}
CI_PROOFS["ci::web-gate.yml::scope::1"] = {
    "gate_name": "scope / Route — in scope runs the build, out of scope skips it by design",
    "command": "python3 scripts/check_web_gate_required.py scope",
    "mutation": "The step's own run text with GITHUB_ACTIONS=true and $GITHUB_OUTPUT unset (the answer cannot be written).",
    "observed": (
        "2026-11-02, lane export: unset → exit 1 `FAIL — could not write the routing answer`; set → exit 0 `run=true`. On a "
        "scratch repo's --no-ff merge commits: a docs-only merge → `run=false`, a www merge → `run=true`, a parentless "
        "commit → `run=true` (fail-safe)."
    ),
    "scope": "Routing only; whether GitHub's merge ref has the expected first parent is the live non-www/www PR pair.",
    "proved_on": "2026-11-02",
}
CI_PROOFS["ci::web-gate.yml::web-gate-verdict::1"] = {
    "gate_name": "web-gate-verdict / Verdict — scope ok and (build green, or build skipped as out of scope)",
    "command": "SCOPE_RESULT=success IN_SCOPE=true BUILD_RESULT=failure python3 scripts/check_web_gate_required.py verdict",
    "mutation": "BUILD_RESULT=failure, then cancelled (supersession and timeout both render cancelled), against the two passing shapes.",
    "observed": (
        "2026-11-02, lane export: failure → exit 1; cancelled → exit 1; success/in-scope → exit 0; skipped/out-of-scope → exit 0."
    ),
    "scope": "The step text with injected results; the live proof is the planted-sentinel PR's verdict going red (PROPOSAL §6).",
    "proved_on": "2026-11-02",
}
REGISTRY_PROOFS["registry::tests/test_wait_pr_green.py::_BASELINE::v9 web gate verdict (www build, required)"] = {
    "gate_name": "_BASELINE[v9 web gate verdict (www build, required)]",
    "command": "python3 -m pytest tests/test_wait_pr_green.py -q -p no:cacheprovider   # baseline 44 passed",
    "mutation": "The entry deleted from _BASELINE while deploy/wait_pr_green.sh's BASELINE_CHECKS still carries it.",
    "observed": "2026-11-02, lane export: 6 failed / 38 passed (test_all_green_exits_zero and five more baseline-shape tests); restored 44 passed.",
    "scope": "Proves the test list and the watcher's baseline agree; the watcher's live behaviour on the new check is the demo PR pair.",
    "proved_on": "2026-11-02",
}
GUARD_PROOFS["guard::scripts/check_coach_verdict_agreement.py"] = {
    "gate_name": "scripts/check_coach_verdict_agreement.py",
    "command": (
        "python3 -m pytest tests/test_narratives_follow_authoritative_grades.py -q -p no:cacheprovider -k 'agreement or memoir'"
        "   # baseline 2 passed; live: python3 scripts/check_coach_verdict_agreement.py (read-only)"
    ),
    "mutation": (
        "Two plants, ONE AT A TIME (md5 3def9bce0d066bcda0addf0d6591effa before and after): M1 a Day-page quotation is "
        'always read as annotated (`"annotated": True`) — an unannotated contradiction would pass; M2 the memoir branch '
        "is disabled (`if False and _REVIEW_PATH.search(path)`) — a quarterly memoir would pass instead of being flagged."
    ),
    "observed": (
        "2026-11-03, branch fix/narratives-follow-authoritative-grades: M1 → 1 failed / 1 passed "
        "(test_the_agreement_check_flags_an_unannotated_quote_and_passes_an_annotated_one); M2 → 1 failed / 1 passed "
        "(test_the_memoir_is_flagged_for_review_never_passed); RESTORED 2 passed, byte-identical."
    ),
    "scope": (
        "Lexical: a verdict sentence matched to a call by shared content words. NOT SEEN: a verdict stated without a "
        "call-noun subject, or a call named only by paraphrase; a negatively framed claim (a docket position) can "
        "invert the match — its findings are candidates for review, and a memoir is never certified (flagged_for_review)."
    ),
    "proved_on": "2026-11-03",
}


# Owner ruling 2026-11-09: calibration-v2 adopted; no reader surface shows a calibration-v1 label.
STRUCTURAL_HAND_PROOFS["structural::test_calibration_v1_labels_retired.py"] = {
    "gate_name": "test_calibration_v1_labels_retired.py",
    "command": "python3 -m pytest tests/test_calibration_v1_labels_retired.py -q -p no:randomly   # baseline 7 passed",
    "mutation": (
        'Six plants in the real tree, ONE AT A TIME, each restored from a byte copy: M1 a `"Well Calibrated"` string appended '
        "to site/assets/js/evidence_intelligence.js; M2 a read of `s.calibration` appended to grade_your_coach.js; M3 a read of "
        "`c.calibration` appended to evidence_intelligence.js; M4 `score` dropped from site_api_calibration_v2.DEPRECATED_V1_FIELDS; "
        "M5 calibration_v2's non-rejection wording replaced by `Well calibrated`; M6 a `not yet skillful` comment appended to "
        "www/src/room/calibration.astro."
    ),
    "observed": (
        "2026-11-09, this lane. BASELINE 7 passed. M1: 1 failed (test_no_v1_label_in_served_pages_or_scripts). M2: 1 failed "
        "(test_grade_your_coach_never_reads_the_v1_fields). M3: 1 failed (test_the_legacy_calibration_page_reads_only_v2_for_its_verdict). "
        "M4: 1 failed (test_the_api_keeps_v1_fields_only_as_deprecated). M5: 1 failed (test_v2_words_never_praise). M6: 1 failed "
        "(test_no_v1_label_in_served_pages_or_scripts). REVERTED 7 passed each time."
    ),
    "scope": (
        "Repo-side only: the committed site/ tree (HTML, JS, JSON; /legacy and /next archives excepted) and www/src sources, two "
        "renderer sources read as text, the served method block, and calibration_v2 words over 300 synthetic ledgers. NOT SEEN: "
        "HTML a page builds at runtime from a live payload (tests/js/calibration_v2_reader_surfaces.test.mjs renders that with a "
        "sentinel) and the live pages themselves (the post-deploy curl is that proof)."
    ),
    "proved_on": "2026-11-09",
}


# Owner ruling 2026-11-09 (D): the CR2 historical-words allowlist — dark (switch off, no route in the scope), fail closed.
STRUCTURAL_HAND_PROOFS["structural::test_narrative_allowlist_cr2.py"] = {
    "gate_name": "test_narrative_allowlist_cr2.py",
    "command": "python3 -m pytest tests/test_narrative_allowlist_cr2.py -q -p no:randomly   # baseline 23 passed",
    "mutation": (
        "Three plants in the real tree, ONE AT A TIME, each restored from a byte copy: M1 narrative_allowlist.record_for stops "
        "refusing a row that carries its own provenance record; M2 narrative_publication.gate_item ignores the allowlist "
        "(`approved = None`); M3 narrative_allowlist.active() drops the CR2 scope check (the switch alone would publish on "
        "every live route)."
    ),
    "observed": (
        "2026-11-09, this lane. BASELINE 23 passed. M1: 6 failed (the private / unrecorded / malformed / empty record cases "
        "and the missing-record case). M2: 2 failed (the in-scope serve tests). M3: 4 failed (switch-on-outside-the-scope, "
        "only-the-cr2-scope and the out-of-scope halves). REVERTED 23 passed each time (also observed identically at the 19-test stage)."
    ),
    "scope": (
        "Repo-side: the allowlist module, the gate's read and wire halves, the frozen pre-registration artifact and the call "
        "registry. NOT SEEN: the stored rows themselves (their words are private until CR2 ships; the record-level check that "
        "pinned each hash is the owner's private provenance_v2_cr2 record) and the live API (the post-deploy sweep is that proof)."
    ),
    "proved_on": "2026-11-09",
}

# #5573 — Hevy notes that ask the platform for something: the owner_request class, the write-once REQUEST# row,
# the once-only resolution and the owner-only surface. ONE structural entrant (the file carries a premerge-gate sweep
# of lambdas/web/), proved by five plants in the real tree, one at a time, each restored from a byte copy.
STRUCTURAL_HAND_PROOFS["structural::test_note_requests_5573.py"] = {
    "gate_name": "test_note_requests_5573.py",
    "command": "python3 -m pytest tests/test_note_requests_5573.py -q -p no:randomly   # baseline 23 passed",
    "mutation": (
        "M1 a planted lambdas/web/ module importing training.note_requests (a reader surface); M2 `owner_request` removed "
        "from training_notes.TAXONOMY (merge_signals drops every request signal); M3 raise_requests' attribute_not_exists "
        "condition replaced by None (a re-run rewrites the row); M4 resolve()'s `status = open` store condition removed (a "
        "racing second answer lands); M5 the overdue test `age > OVERDUE_DAYS` made `>=`."
    ),
    "observed": (
        "2026-11-08, this lane. BASELINE 23 passed. M1: 1 failed (test_no_reader_surface_reads_the_requests_and_the_requests_"
        "read_no_private_source). M2: 14 failed (the taxonomy pin, the three live fixtures, every raise/resolve/view test). "
        "M3: 1 failed (test_a_request_is_raised_once_and_never_rewritten). M4: 1 failed (test_the_store_refuses_a_racing_"
        "second_answer). M5: 1 failed (test_view_counts_open_requests_past_seven_days_as_overdue). REVERTED 23 passed."
    ),
    "scope": (
        "Repo-side only: the extractor over the field-projected live Hevy rows, a FakeTable that evaluates the two real "
        "condition shapes, the MCP packet/capture/action seams, and the hevy_backfill on-ingest hook. NOT SEEN: a live "
        "REQUEST# row (the first one, on the next owner request in a Hevy note, is the issue's live proof)."
    ),
    "proved_on": "2026-11-08",
}


# #5540: the MCP function's privileged (no-request) branches — the two constant-input jobs and the scheduled
# cache warmer — run only on the warmer, and a scheduled event must name one of the MCP stack's schedules.
GUARD_PROOFS["guard::mcp/invoke_gate.py"] = {
    "gate_name": "mcp/invoke_gate.py",
    "command": "python3 -m pytest tests/test_mcp_invoke_gate_5540.py -q -p no:cacheprovider   # baseline 9 passed",
    "mutation": (
        "Four plants, ONE AT A TIME (md5 a39ebf6acf761e31f4287dc88f0d3f68 before and after): M1 is_warmer returns True "
        "for any function; M2 the scheduled-event `resources` check disarmed (`if False and kind == SCHEDULED ...`); M3 "
        "the LifePlatformMcp- name-prefix check dropped (any stack's schedule accepted); M4 panel_weekly_grade dropped "
        "from PRIVILEGED_JOBS. Plus the whole fix reverted (mcp/handler.py from origin/main) → 7 failed / 2 passed."
    ),
    "observed": (
        "2026-11-08, branch issue-5540-mcp-auth-before-jobs: M1 → 1 failed / 8 passed "
        "(test_no_privileged_payload_reaches_a_job_path_off_the_warmer); M2 → 1 failed / 8 passed "
        "(test_scheduled_event_on_the_warmer_needs_a_known_schedule); M3 → 1 failed / 8 passed (same); M4 → 3 failed / "
        "6 passed (the unauthenticated sweep, the live-payloads test, the handler job-set contract); RESTORED 9 passed."
    ),
    "scope": (
        "In-process, through the real lambda_handler with a fake Lambda context. NOT a cryptographic boundary: a caller "
        "holding lambda:InvokeFunction on the warmer can forge the envelope (IAM is the boundary). The job events carry "
        "no `resources` yet, so they are gated on the function name only (the #5540 residual)."
    ),
    "proved_on": "2026-11-08",
}


# #5769 — the exercise library v0.1: schema, coverage, verified-citation tiers, the public-file privacy scan, gate
# coverage, ranked fallbacks, home_gym availability, the fail-closed private join and the approval path. ONE structural
# entrant (the file carries a premerge-gate sweep of lambdas/ + mcp/), proved by six plants in the real tree, one at a
# time, each restored from a byte copy (config/exercise_library.json md5 3cbe7a71ddc0774fb7aee8d00e6eaf8c before/after).
STRUCTURAL_HAND_PROOFS["structural::test_exercise_library_5769.py"] = {
    "gate_name": "test_exercise_library_5769.py",
    "command": "python3 -m pytest tests/test_exercise_library_5769.py -q -p no:cacheprovider   # baseline 48 passed",
    "mutation": (
        "M1 a planted lambdas/training/ module importing training.exercise_library (the drafting path reads the proposed "
        "library); M2 a `top_weight_kg` number written into a movement's history block; M3 seated_leg_curl's tier-A row "
        "stripped of its citations; M4 `bw_pull` removed from pull_up's gates; M5 pull_up's fallbacks emptied; M6 the seeded "
        "preacher_machine state flipped to available."
    ),
    "observed": (
        "2026-11-11, this lane. BASELINE 48 passed. M1: 1 failed (test_nothing_in_the_drafting_path_imports_the_library). "
        "M2: 1 failed (test_no_private_numbers_in_the_committed_library). M3: 3 failed (schema valid, tier A/B cites a "
        "DOI/PMID, approval refuses). M4: 4 failed (schema valid, every movement that needs a gate has one, named gate "
        "chains, approval refuses). M5: 4 failed (schema valid, ranked fallback matches the rule, first fallback avoids "
        "the primary's equipment, approval refuses). M6: 1 failed (test_availability_follows_the_owner_rule). "
        "REVERTED 48 passed."
    ),
    "scope": (
        "Repo-side only: the committed public library, the curation, the pure classifiers and a fixture overlay. NOT SEEN: "
        "the live owner-private overlay (the driver runs scripts/check_library_gates_private.py against it) and any "
        "selection-time read (#5771/#5773)."
    ),
    "proved_on": "2026-11-11",
}

# #5769 — the private-side gate completeness check (owner requirement 2026-11-11): every public gate resolves to a
# complete private overlay row; ids and field names only in its output.
GUARD_PROOFS["guard::scripts/check_library_gates_private.py"] = {
    "gate_name": "scripts/check_library_gates_private.py",
    "command": (
        "python3 -m pytest tests/test_exercise_library_5769.py -q -p no:cacheprovider -k 'private_check or approval'   "
        "# baseline 9 passed; plus the script against the lane's dry-run overlay (exit 1: 6 bodyweight values unset)"
    ),
    "mutation": (
        "G1 private_gate_gaps never appends a finding (`if False and missing:`); G2 the script's run() returns 0 "
        "regardless of findings. One at a time; lambdas/training/exercise_library.py restored from a byte copy, the "
        "script from the index."
    ),
    "observed": (
        "2026-11-11, this lane. G1: 7 failed / 2 passed (all five must-fail shapes, prints-no-values, approval refuses) and "
        "the script exits 0 on the incomplete dry-run overlay. G2: 2 failed / 7 passed (prints-no-values, approval "
        "refuses). RESTORED 9 passed; the script exits 1 again."
    ),
    "scope": (
        "Against fixture overlays and the lane's dry-run overlay file. NOT SEEN: the S3 overlay (not written yet — the "
        "driver runs --apply after review, then this check without --overlay)."
    ),
    "proved_on": "2026-11-11",
}

# #5772 — the exercise library's weekly gate evaluation. Both modules match the census's `*_gate` guard-name rule and
# genuinely gate (they lock a movement), so each carries the mutations actually run on 2026-11-11 in this lane: one
# plant at a time in the real file, restored from a byte copy, against tests/test_exercise_gates_5772.py.
GUARD_PROOFS["guard::lambdas/training/exercise_gates.py"] = {
    "gate_name": "lambdas/training/exercise_gates.py",
    "command": "python3 -m pytest tests/test_exercise_gates_5772.py -q -x -p no:cacheprovider   # baseline 25 passed",
    "mutation": (
        "E1 `_unknown` returns UNLOCKED (an unknown input opens the gate); E2 the owner-unset branch returns UNLOCKED "
        "(a null threshold opens it); E3 the chain step-open check disabled (`if False:`); E4 the clinical-cue branch keyed "
        "on the `locks` flag instead of the kind; E5 `log_view` includes `value_seen` (a body number in the log line); "
        "K1 the `template_match` title rule disabled; K2 `sessions_min` read as a minimum of 1 (one KB-deadlift session "
        "opens the swing); K3 any #5800 note class (discomfort included) flags pain; C1 `confirmation_verdict` ignores the "
        "overlay's technique_confirmations; C2 a confirmation also opens chain gates."
    ),
    "observed": (
        "2026-11-11, this lane. E1: 1 failed (test_every_unknown_input_reads_locked_and_says_so). E2: 1 failed "
        "(test_a_null_owner_threshold_locks_with_its_reason). E3: 1 failed (test_chain_order_a_later_step_alone_opens_nothing). "
        "E4: 1 failed (test_a_clinical_cue_never_locks_even_with_every_input_unknown). E5: 1 failed "
        "(test_the_leg_summary_and_log_carry_no_body_number). K1, K2: 1 failed each "
        "(test_kb_swing_opens_on_two_kb_deadlift_sessions_and_not_one). K3: 1 failed "
        "(test_only_a_pain_class_note_locks_a_movement). C1, C2: 1 failed each "
        "(test_the_owners_clean_confirmation_meets_its_gate_and_nothing_else). RESTORED 25 passed."
    ),
    "scope": (
        "The pure evaluator over a synthetic library and the committed library. NOT SEEN: a live weekly run (the first "
        "EXGATE#EVAL row after deploy) and the owner-private overlay on S3 (not written yet)."
    ),
    "proved_on": "2026-11-11",
}
GUARD_PROOFS["guard::mcp/exercise_gates_leg.py"] = {
    "gate_name": "mcp/exercise_gates_leg.py",
    "command": "python3 -m pytest tests/test_exercise_gates_5772.py -q -x -p no:cacheprovider   # baseline 25 passed",
    "mutation": "L1 `claim` returns True on ConditionalCheckFailedException (a lost claim still announces — twice).",
    "observed": (
        "2026-11-11, this lane. L1: 1 failed (test_announce_once_control_a_racing_second_claim_loses). RESTORED 25 passed. "
        "The proposed-library hold and the first-run baseline are pinned by test_a_proposed_library_announces_nothing and "
        "test_a_newly_unlocked_movement_is_announced_exactly_once."
    ),
    "scope": "Against an in-memory DynamoDB fake with conditional put/update. NOT SEEN: the live table and the Monday run.",
    "proved_on": "2026-11-11",
}

# #5817 — the four anchor cue sheets (owner ruling 2026-11-11, #5779 D8): the still-visible / not-visible split, no sheet
# reviewed by code (a premerge-gate sweep of lambdas/ and mcp/ for a `reviewed` write), and the anchors' one sheet cue on
# the rendered Hevy note beside the family breathing cue, lint-clean. ONE structural entrant, proved by five plants in the
# real tree, one at a time, each restored from a byte copy (md5 identical before and after).
STRUCTURAL_HAND_PROOFS["structural::test_anchor_cue_sheets_5817.py"] = {
    "gate_name": "test_anchor_cue_sheets_5817.py",
    "command": "python3 -m pytest tests/test_anchor_cue_sheets_5817.py -q -p no:cacheprovider -p no:randomly   # baseline 14 passed",
    "mutation": (
        "M1 lift_note's sheet cue switched off (`sheet_cue = \"\"`); M2 a module-level `_ANCHOR_SHEETS[...]['reviewed'] = True` "
        "planted at the foot of form_cue_sheets.py; M3 the squat sheet's not_visible emptied; M4 the family cue dropped from "
        "the sheet cue line (`tries = [prefix + sheet, sheet, with_prep]`); M5 session_block._fit's sheet-cue drop disarmed "
        "(`sheet = ()`)."
    ),
    "observed": (
        "2026-11-11, this lane. BASELINE 14 passed. M1: 4 failed (the rendered anchor day, the anchor-after-its-family, the "
        "non-anchor on/off comparison, the off-lint control). M2: 2 failed (test_no_sheet_is_reviewed_and_no_code_marks_one, "
        "test_no_module_writes_a_sheets_reviewed_flag). M3: 1 failed (test_every_anchor_sheet_splits_still_visible_from_not_"
        "visible). M4: 2 failed (the rendered anchor day, the tight-budget order). M5: 1 failed (the tight-budget order). "
        "REVERTED 14 passed."
    ),
    "scope": (
        "Repo-side only: the lift-note composer, the session block's overflow fitter and the wire linter over synthetic "
        "routines and the real catalog keys. NOT SEEN: a live drafted routine carrying an anchor sheet cue (the next nightly "
        "predraft with a bench, squat, deadlift or one-arm DB row is the issue's live proof)."
    ),
    "proved_on": "2026-11-11",
}

STRUCTURAL_HAND_PROOFS["structural::test_rate_policy_5861.py"] = {
    "gate_name": "test_rate_policy_5861.py",
    "command": "python3 -m pytest tests/test_rate_policy_5861.py -q -p no:warnings   # baseline 11 passed",
    "mutation": (
        "M1 the strength signal never slows (`slow = False`); M2 adherence never slows (state 'ok' when a reason exists); "
        "M3 an observed rate below the band lifts the band one rung; M4 a `time.time()` stamp in the proposal; M5 the "
        "strength threshold restated as `5.0` instead of read from owner_redlines; M6 a `# from health import rate_policy` "
        "line appended to lambdas/health/calorie_target.py (the no-live-reader sweep)."
    ),
    "observed": (
        "2026-11-12, this lane. BASELINE 11 passed. M1: 4 failed. M2: 1 failed. M3: 2 failed (the below-band control and the "
        "full signal grid). M4: 1 failed (test_deterministic). M5: 1 failed (test_strength_threshold_is_the_tripwires_own). "
        "M6: 1 failed (test_no_live_path_reads_the_proposal). REVERTED 11 passed."
    ),
    "scope": (
        "Repo-side only, synthetic profiles: the pure proposal and the import sweep of lambdas/ + mcp/. NOT SEEN: any live "
        "output — nothing reads the proposal until the owner rules to wire it at health.titration.band_for."
    ),
    "proved_on": "2026-11-12",
}


STRUCTURAL_HAND_PROOFS["structural::test_putmetricdata_namespace_condition_5545.py"] = {
    "gate_name": "test_putmetricdata_namespace_condition_5545.py",
    "command": "python3 -m pytest tests/test_putmetricdata_namespace_condition_5545.py -q -p no:warnings   # baseline 17 passed (#5906)",
    "mutation": (
        "M1 `_put_metric_data_statement` drops its `cloudwatch:namespace` condition (rule 1); M2 a hand-spelled "
        "`cloudwatch:PutMetricData` PolicyStatement in role_policies_operational.py (rule 2); M3 the whoop role loses "
        "LifePlatform/IngestReconciliation its _reconcile emits (rule 3, coverage); M4 daily-brief gains LifePlatform/Budget "
        "no code it reaches emits (rule 4, justification). #5906 (rule 5, grantless roles): M5 weather-data-ingestion "
        "loses its CloudWatchMetrics grant; M6 the life-platform-site-api CALLED_BUT_UNREACHABLE row is renamed away; "
        "M7 daily-metrics-compute loses its SharedModuleMetrics grant."
    ),
    "observed": (
        "2026-11-15, #5545 lane. BASELINE 11 passed. M1: 3 failed. M2: 1 failed. M3: 1 failed. M4: 1 failed. "
        "REVERTED 11 passed. "
        "2026-11-16, #5906 lane. BASELINE 17 passed. M5: 1 failed (weather-data-ingestion: [DynamoDB, OAuth]). M6: 1 failed "
        "(life-platform-site-api: [Compute]). M7: 1 failed (daily-metrics-compute: [Compute]). REVERTED 17 passed."
    ),
    "scope": (
        "Repo-side only: the CDK role builders and the static import closure of each handler in the one bundle. NOT SEEN: "
        "the deployed roles until the owner runs the six OWNER-REQUIRED stacks (tests/test_role_family_write_scope.py's "
        "live leg reads them after deploy)."
    ),
    "proved_on": "2026-11-15",
}

STRUCTURAL_HAND_PROOFS["structural::test_core_alias_6090.py"] = {
    "gate_name": "test_core_alias_6090.py",
    "command": (
        "CONTENT_FILTER_JSON=<the real channel object plus a private_identifiers list, in-process only> "
        "python3 -m pytest tests/test_core_alias_6090.py -q -p no:warnings   # baseline 12 passed (armed); unarmed 11 passed 1 skipped"
    ),
    "mutation": (
        "Two plants in the real tracked tree, ONE AT A TIME, each restored from a byte copy: M1 config/training_charter.json "
        "restored to origin/main (the core id that spells a private habit, before the neutral alias); M2 "
        "tests/test_core_habits_5124.py restored to origin/main (its fixtures carried the same id)."
    ),
    "observed": "2026-11-16, #6090 lane. BASELINE 12 passed (armed). M1: 1 failed, 11 passed. M2: 1 failed, 11 passed. REVERTED 12 passed.",
    "scope": (
        "Every git-tracked text file against the off-repo private_identifiers list of the content-filter channel. NOT SEEN: "
        "a run with no channel source carrying the list (the test skips visibly), so CI is armed only once the owner adds "
        "the list to the CONTENT_FILTER_JSON secret; git history (no rewrite, owner ruling 2026-11-16)."
    ),
    "proved_on": "2026-11-16",
}

# #6083 — the public-copies guard, as its v9 deploy step (both targets, after the sync).
CI_PROOFS["ci::drift-sentinel.yml::sentinel::2"] = {
    "gate_name": "sentinel / Install sentinel dependencies",
    "command": (
        "bash -e <the step's run: text read from .github/workflows/drift-sentinel.yml> in a fresh venv first on PATH, then "
        "python3 -c 'import sentinel_producer_census as pc; pc.scheduled_cadences()' with deploy/ and tests/ on sys.path   "
        "# baseline: step exit 0, 80 cadences"
    ),
    "mutation": (
        "Two plants in a COPY of the step's run text (the workflow file itself untouched), each in its own fresh venv: M1 "
        "one extra pin name requirements-dev.txt does not carry (`no-such-pin-6349`) added to the ci_pins.py call; M2 "
        "`pytest` dropped from the ci_pins.py call."
    ),
    "observed": (
        "2026-11-29. BASELINE step exit 0; the producer census's cadence read returned 80 functions. M1 step exit 2: "
        "'ci_pins: not pinned in requirements-dev.txt: no-such-pin-6349', nothing installed. M2 step exit 0 and the cadence "
        "read raised ModuleNotFoundError: No module named 'pytest' (tests/test_heartbeat_completeness.py imports it at "
        "module level) — the producer_census leg would report `error` in the standalone run only."
    ),
    "scope": (
        "The step is an install, counted here because its pin list names pytest. M1 proves it can exit non-zero; M2 is "
        "recorded because it is the failure the step exists to prevent and the step does NOT red on it — the guard for M2 is "
        "tests/test_drift_sentinel_standalone_6349.py::test_the_install_step_covers_the_sentinels_real_imports (during the "
        "parallel week the comparison also showed it as a differing verdict; that comparison was retired at the cut-over). Not proved: that the scheduled run fires "
        "(scripts/check_cron_freshness.py's watched row) or that the sentinel step itself reds on a crash on the runner."
    ),
    "proved_on": "2026-11-29",
}
CI_PROOFS["ci::web-preview-deploy.yml::public-copies::2"] = {
    "gate_name": "public-copies / Check every public copy of the site (read-only; a violation is reported, never repaired here)",
    "command": (
        "python3 scripts/check_public_copies.py --check   # exit 1 on any violation; fixtures: "
        "python3 -m pytest tests/test_check_public_copies_6083.py -q   # baseline 17 passed"
    ),
    "mutation": (
        "LIVE: the step's own command, read-only, against production as it stood (no plant — the estate carried real "
        "violations). FIXTURES, five plants in the real tracked scripts/check_public_copies.py, ONE AT A TIME, each restored "
        "from a byte copy (md5 d23e2f80… before and after; M4's re-run against ef8cfa17…, before black): M1 the orphan test `o['LastModified'] < marker - SYNC_WINDOW` → "
        "`False`; M2 withheld_words' words test → `False`; M3 the stale-preview lag test → `False`; M4 derived_issues' "
        "`if not found:` → `if False:` (re-run after the test was tightened to name the branch); M5 archive_admission's "
        "refusal → `if False:`."
    ),
    "observed": (
        "2026-11-16. LIVE `--check` exit 1: three rule-A orphans at the root (pages under the /story/*/ route family the "
        "newest root build did not write). LIVE `--remediation` exit 1: the same three, the archive built before the newest "
        "root build (rule B), and — with site/next/** excluded from admission — 642 archive members the registry now "
        "refuses (rule A). FIXTURES: M1 3 failed / 14 passed; M2 1 failed / 16; M3 1 failed / 16; M4 1 failed / 16; M5 1 "
        "failed / 16. RESTORED 17 passed, including the clean estate (no violation) and the red→green orphan mutation."
    ),
    "scope": (
        "Every document a reader can fetch under site/ (the v9 root, the preview, the legacy pages, the retired "
        "/_v9_previous/) and the downloaded /archive/latest.tar.gz (web/ and api/), against a fresh live snapshot: orphans "
        "(rule A), stale copies (B), the build scan's publication members + the age-inversion attack + archived words the "
        "live route withholds (C), sitemap/feed URLs (D), and undeclared locations. NOT SEEN: image content (share cards, "
        "covers); a record dropped whole from a live route (only a record served WITHOUT words is compared); objects under "
        "generated/ other than the archive (Lambda artefacts, classified not-a-copy in PUBLIC_RESOURCES)."
    ),
    "proved_on": "2026-11-16",
}

# #6083 — the guard module itself (its CI step is ci::web-preview-deploy.yml::public-copies::2 above; the same plants).
GUARD_PROOFS["guard::scripts/check_public_copies.py"] = {
    "gate_name": "scripts/check_public_copies.py",
    "command": "python3 -m pytest tests/test_check_public_copies_6083.py -q -p no:warnings   # baseline 17 passed",
    "mutation": (
        "Five plants in the real tracked file, ONE AT A TIME, each restored from a byte copy (md5 identical before and "
        "after): M1 the orphan test → False; M2 the withheld-words test → False; M3 the stale-preview lag test → False; "
        "M4 derived_issues' `if not found:` → `if False:`; M5 archive_admission's refusal → `if False:`. Plus the two "
        "inventory pins, both directions: `generated/covers/*` dropped from PUBLIC_RESOURCES, and a `/extra` origin added "
        "to ORIGIN_PATHS — each 1 failed."
    ),
    "observed": (
        "2026-11-16, this lane. M1 3 failed / 14 passed; M2-M5 1 failed / 16 passed each; the two pins 1 failed each. "
        "RESTORED 17 passed. LIVE read-only `--check` against production: exit 1 on three real rule-A orphans."
    ),
    "scope": (
        "See ci::web-preview-deploy.yml::public-copies::2. Fixtures are synthetic; the live run is read-only. #6148 added "
        "rule E (a retired legacy chronicle installment larger than the stub, served, archived or committed): M6 every "
        "rule-E size test `> limit:` → `> limit and False:` in the real tracked file, restored from a byte copy (md5 "
        "2f262a63… before and after) — tests/test_retired_legacy_installments_6148.py + tests/test_check_public_copies_6083.py "
        "4 failed / 23 passed; restored 27 passed (6083 file now 18). M7 filler appended to the committed "
        "site/legacy/chronicle/posts/week-04/index.html — the repo test 2 failed / 5 passed; restored 7 passed. #6193 added "
        "rule G (a chapter serving an edition whose legacy page, posts.json excerpt, share kit or archived page still "
        "carries the first edition): LIVE read-only `--check` with a copied live snapshot whose chapter_editions.json "
        "names week-12 as served — exit 1, four rule-G violations (page, posts.json, kit, archive); the unmodified snapshot "
        "exit 0. FIXTURES: rule G's page test → `if False:` 2 failed / 22 passed; the guard's copy_issues call fed an "
        "empty plan 1 failed / 23 passed; restored 24 passed (tests/test_legacy_chapter_addresses_6193.py). #6223 "
        "(2026-11-23) taught rule C's words comparison one declared exception — VOLATILE_FIELDS, a field of an "
        "OPERATIONAL_ROUTES route served as JSON null (the /api/status component comment) — after it failed every root "
        "build of the day on status sentences that had simply cleared. Five plants in the real tracked file, ONE AT A "
        "TIME, restored from a byte copy (md5 c4793532… before and after), tests/test_check_public_copies_6083.py: the "
        "exemption → `if False:` 1 failed / 23 passed (the cleared comment reds again); the `live is None and` test "
        'dropped 1 failed / 23 (a string the gate emptied to "" would pass); volatile_fields\' OPERATIONAL_ROUTES '
        "check dropped 1 failed / 23 (a planted /api/ledger_export entry is honoured); the field-shape match → "
        "`volatile` alone 1 failed / 23 (the whole route excused); the words test → False 4 failed / 20. Restored 24 "
        "passed. LIVE read-only `--check` after the change: see the PR. #6654 (2026-12-13) added rule I (a served legacy "
        "media object with no committed file under site/ and no declared generated family — a withdrawn asset still "
        "public). Four plants in the real tracked file, ONE AT A TIME, restored from a byte copy (md5 658c9ee6… before "
        "and after), `-k 6654` (6 rule-I tests): MEDIA_SUFFIXES emptied 4 failed / 2 passed; the committed-file check → "
        "`if False:` 5 failed / 1; evaluate's rule-I line → `pass` 4 failed / 2; quarantine_keys without the withdrawn "
        "keys 1 failed / 5. Restored 34 passed. LIVE read-only `--check`: exit 0, 194 legacy media, 0 rule-I keys."
    ),
    "proved_on": "2026-11-16",
}

# #6112 — the owner hold on a Panel week: qa-smoke's delivered/held/missing verdict, the publishers' fail-closed refusal
# and the set-level sweep that no Panel publisher bypasses it.
STRUCTURAL_HAND_PROOFS["structural::test_panel_owner_hold_6112.py"] = {
    "gate_name": "test_panel_owner_hold_6112.py",
    "command": "python3 -m pytest tests/test_panel_owner_hold_6112.py -q -p no:warnings   # baseline 53 passed",
    "mutation": (
        "Seven plants, ONE AT A TIME, each restored from a byte copy: M1 story_season_qa's `if wk in owner:` → `if False:` "
        "(a valid owner hold ignored); M2 owner_holds' `if problems:` → `if False:` (a malformed held line accepted); M3 "
        "_publish_episode_audio's refusal → `pass`; M4 _published_skip's owner-hold check → `None`; M5 a new untracked "
        "scripts/ file that writes week 10's audio under the Panel's public prefix (an unregistered publisher); M6 owner_held_weeks' "
        "HoldStateUnreadable → `return {}` (fail open); M7 panelcast_retire.index_doc's held list → `[]`."
    ),
    "observed": (
        "2026-11-16, #6112 lane. BASELINE 53 passed. M1 5 failed; M2 5 failed; M3 4 failed; M4 9 failed; M5 1 failed; "
        "M6 4 failed; M7 1 failed. REVERTED 53 passed."
    ),
    "scope": (
        "The Panel's publish chokepoints (_publish_episode_audio, _write_indexes), the weekly run's pre-generation skip, "
        "season_promote's owner_hold_gate, the qa-smoke episode verdict, and every first-party file under lambdas/ "
        "scripts/ deploy/ mcp/ that writes near the Panel's public prefix. NOT SEEN: a writer that builds the "
        "Panel's key from parts the sweep's tokens do not name; an out-of-repo writer (the AWS console, a "
        "hand-run `aws s3 cp`)."
    ),
    "proved_on": "2026-11-16",
}

# #6116 — a test run cannot perform a real production write: the set of writing deploy scripts carries the guard, and
# the incident command is refused before its first aws call.
STRUCTURAL_HAND_PROOFS["structural::test_prod_write_guard_6116.py"] = {
    "gate_name": "test_prod_write_guard_6116.py",
    "command": "python3 -m pytest tests/test_prod_write_guard_6116.py -q -p no:cacheprovider   # baseline 9 passed",
    "mutation": (
        "Four plants in the real tracked tree, ONE AT A TIME, each restored from a byte copy: M1 the `source …/lib/"
        "prod_write_guard.sh` line removed from deploy/www_preview_sync.sh; M2 `return 1` as the first line of "
        "lp_pwg_test_context in deploy/lib/prod_write_guard.sh (the guard never arms); M3 the install_prod_write_guard "
        "lines removed from deploy/restart_pipeline.py; M4 the `_patch_botocore(reason)` call removed from "
        "deploy/lib/prod_write_guard.py. Plus the in-file must-fail control test_the_set_scan_is_not_blind (seven planted "
        "unguarded writers named, five clean files not)."
    ),
    "observed": (
        "2026-11-16, #6116 lane. BASELINE 9 passed. M1: 2 failed (the set test names www_preview_sync.sh; the incident "
        "control sees the stub called), 7 passed. M2: 2 failed (incident control; the session shim test), 7 passed. M3: 1 "
        "failed (the set test), 8 passed. M4: 1 failed (the Python twin test), 8 passed. REVERTED 9 passed."
    ),
    "scope": (
        "Every git-tracked deploy/**/*.sh and deploy/**/*.py whose text performs an AWS write (shell: `aws <svc> <verb>` "
        "with a non-read verb, an s3 cp/sync whose destination is not provably local, `cdk deploy`; Python: a boto3 write "
        "method, an aws/cdk argv, an aws command-line string). NOT SEEN: deploy/archive/ (excluded by name); scripts/ and "
        "qa/ writers (43, owner-run; covered only by the conftest session layer); an `aws` invoked by absolute path; a "
        "write built from a computed verb string."
    ),
    "proved_on": "2026-11-16",
}

# #6116 — the two guard modules themselves (their set + incident controls are structural::test_prod_write_guard_6116.py).
GUARD_PROOFS["guard::deploy/lib/prod_write_guard.sh"] = {
    "gate_name": "deploy/lib/prod_write_guard.sh",
    "command": (
        "python3 -m pytest tests/test_prod_write_guard_6116.py -q -p no:cacheprovider   # baseline 9 passed; the incident "
        "control runs the REAL deploy/www_preview_sync.sh --target root --restore-previous against a recording stub aws"
    ),
    "mutation": (
        "In the real tracked file, restored from a byte copy (cmp identical): M2 `return 1` as the first line of "
        "lp_pwg_test_context — the guard never arms under a test runner."
    ),
    "observed": (
        "2026-11-16, #6116 lane. BASELINE 9 passed. M2 RED: 2 failed, 7 passed — the restore reached the stub in the "
        "careless, markers-stripped and env -i environments (calls recorded, exit 0), and the session's `aws` shim passed "
        "an `s3 rm` through to the stub. REVERTED 9 passed. During development the same control caught a refusal inside "
        "`$(aws … || true)` being read as 'nothing to restore' (exit 0) — fixed by signalling the main shell."
    ),
    "scope": (
        "Every `aws` and every mutating `cdk`/`npx cdk` call from a script that sources it, and from any child resolving "
        "them by name through PATH (the deploy/lib/prod_write_guard_bin shims). Inert outside a test runner (proved by "
        "test_outside_a_test_runner_the_guard_changes_nothing). NOT SEEN: an absolute-path aws; a host without `ps` (the "
        "ancestry signal; the two env signals remain)."
    ),
    "proved_on": "2026-11-16",
}

GUARD_PROOFS["guard::deploy/lib/prod_write_guard.py"] = {
    "gate_name": "deploy/lib/prod_write_guard.py",
    "command": (
        "python3 -m pytest tests/test_prod_write_guard_6116.py -q -p no:cacheprovider   # baseline 9 passed; the twin test "
        "runs a subprocess that installs the guard and calls s3 PutObject (boto3 imported lazily, then at module level)"
    ),
    "mutation": (
        "Two, ONE AT A TIME, each restored from a byte copy: M4 the `_guard_botocore(reason)` call removed from "
        "install_prod_write_guard; M5 `return None` after the in-process check (the twin never arms)."
    ),
    "observed": (
        "2026-11-16, #6116 lane. BASELINE 9 passed. M4 RED: 1 failed, 8 passed (the PutObject reached the network). M5 RED: "
        "1 failed, 8 passed. REVERTED 9 passed."
    ),
    "scope": (
        "Every non-read botocore operation in a Python deploy entry point whose __main__ block installs it (the set is "
        "held by structural::test_prod_write_guard_6116.py), plus `aws`/`npx cdk deploy` via subprocess through the PATH "
        "shims. NOT SEEN: the pytest process itself (deliberately inert there — conftest's hermetic credentials govern); a "
        "botocore client class other than BaseClient."
    ),
    "proved_on": "2026-11-16",
}

# #6155 — one Elena: no prompt states the owner's age or job title, no narrator prompt states a relationship detail or a
# real person, the legacy writer's team is the operational roster, the old Elena contradictions cannot return, and the
# story bible points only at objects that exist.
STRUCTURAL_HAND_PROOFS["structural::test_elena_canon_6155.py"] = {
    "gate_name": "test_elena_canon_6155.py",
    "command": "python3 -m pytest tests/test_elena_canon_6155.py -q -p no:warnings   # baseline 17 passed",
    "mutation": (
        "Five plants, ONE AT A TIME, each restored with `git checkout --`: M1 hypothesis_engine_lambda's 'Adult male' "
        "context line → '36-year-old male' (a literal age in a prompt); M2 a 'Don't break the fourth wall about being an AI' "
        "bullet added back to chronicle_prompt.LEGACY_PROMPT_TEMPLATE; M3 two board-only persona ids appended to "
        "chronicle_prompt.operational_team's roster loop (a real person and an off-roster coach as interviewees); M4 a "
        "STORY_BIBLE.md pointer renamed to a file that does not exist; M5 (behaviour twin, "
        "tests/test_wednesday_chronicle_behavior.py) chronicle_store.publish_holds' legacy audit replaced by `craft = []`."
    ),
    "observed": (
        "2026-11-21, #6155 lane. BASELINE 17 passed. M1 1 failed (the lambdas/+mcp/ sweep); M2 1 failed; M3 2 failed "
        "(roster subset + real-name check); M4 1 failed; M5 1 failed (the legacy draft published immediately). "
        "REVERTED 17 passed."
    ),
    "scope": (
        "Every string literal in every .py under lambdas/ and mcp/ (age, job-title class); the rendered narrator prompts "
        "(canon, desk writer + Panel script, legacy writer + fallback, recap, Episode 0's host line) for relationship "
        "details, real names (privacy_guard's list) and the resolved contradictions; the legacy team against "
        "persona_registry.OPERATIONAL_COACH_IDS; docs/content/STORY_BIBLE.md's path pointers. NOT SEEN: an age or title "
        "assembled at runtime from parts; prompt text read from S3 config (the board and bible objects themselves); "
        "a real person outside privacy_guard's list."
    ),
    "proved_on": "2026-11-21",
}

# #6158 — the recommendation record and the coach-context pilot (owner ruling 2026-11-22 §1, §11): one writer, the
# publication boundary, the admission rule, owner-only answers, the dark switch, the de-duplication cap, and the
# correction close that never closes on age.
STRUCTURAL_HAND_PROOFS["structural::test_recommendation_record_6158.py"] = {
    "gate_name": "test_recommendation_record_6158.py",
    "command": "python3 -m pytest tests/test_recommendation_record_6158.py -q -p no:warnings   # baseline 53 passed",
    "mutation": (
        "Six plants, ONE AT A TIME, each restored from a copy: M1 coach_context_pilot.LIVE = True; M2 "
        "`from coach import recommendation_record` appended to lambdas/web/site_api_status.py; M3 MAX_PER_THEME 2 -> 7; "
        "M4 coach_corrections.close_correction's checkable-evidence check disabled; M5 recommendation_record.fold's "
        "recorded_by == owner condition removed; M6 the admission rule's directive check disabled. Follow-up (round-3 context fixes, notes never edited): N1 a dated note line dropped in build_turn_context; N2 the thread cap keeping the OLDEST repeats; N3 the data-honesty line reworded; N4 the notes-order line removed."
    ),
    "observed": (
        "2026-11-22, #6158 lane. BASELINE 49 passed. M1 2 failed (switch ships off; dark worker turn); M2 2 failed "
        "(publication boundary closure + the naming allowlist); M3 1 failed (dominant theme); M4 3 failed (age alone "
        "cannot close, x3); M5 1 failed (only owner events count); M6 3 failed (encouragement / no-directive refused). "
        "REVERTED 49 passed. 2026-11-22 follow-up lane (issue-6158-context-fixes): BASELINE 53 passed; N1-N4 each 1 failed; REVERTED 53 passed. M3 retired with the notes de-duplication it mutated (the thread cap is covered by N2)."
    ),
    "scope": (
        "Every tracked .py outside tests/ for record constructors and modules naming the record; the static import graph "
        "(module-level and lazy) of lambdas/web, lambdas/content and lambdas/emails, with the Telegram worker's one lazy "
        "edge cut and proven never loaded at import; the admission rule, fold, close/reopen and the pilot context on "
        "fixtures. NOT SEEN: a dynamic import by string; a public reader that queries the partition by a pk it builds "
        "without naming the source."
    ),
    "proved_on": "2026-11-22",
}

# #6208 — the research findings store (owner rulings 2026-11-22, epic #6206): verified sources only, strong evidence
# needs a full text, a live dedupe key blocks a second finding, a tier-5 finding never reaches approved_for_experiment,
# simulated rows stay out of the default list, a personal result never moves evidence_strength, one writer and no
# public or coach reader.
STRUCTURAL_HAND_PROOFS["structural::test_research_findings_6208.py"] = {
    "gate_name": "test_research_findings_6208.py",
    "command": "python3 -m pytest tests/test_research_findings_6208.py -q -p no:randomly -p no:warnings   # baseline 148 passed",
    "mutation": (
        "Seven plants, ONE AT A TIME, each restored from a copy: M1 research.findings.check_rules' strong-needs-full_text "
        "condition made False; M2 refuse_live_duplicate's match made False; M3 the tier-5 approved_for_experiment refusal "
        "made False; M4 list_view's simulated exclusion made False; M5 validate_source's resolved_title/verified_on check "
        "made False; M6 the personal_result evidence_strength refusal made False; M7 `from research import findings` "
        "appended to lambdas/web/site_api_status.py. Audit addition: M8 the verification stamp recomputation dropped; M9 "
        "the verifier's subject-overlap tripwire made False (after the coordinator's correction the overlap check is ADVISORY: M9 "
        "is now its low-overlap warning made False); M10 publishable()'s retrospective branch made False; M11 "
        "claim_supported_by's requirement made False. Review follow-up: M12 the lifecycle TRANSITIONS check made False; M13 "
        "the correction tighten-only check removed; M14 fold applying stored rows without replaying them; M15 the verifier's "
        "redirect refusal made False; M16 the observation_planned guard made False; M17 the tier-5 link_experiment refusal "
        "made False; M18 the risk tripwire's refusal made False. Finish line: M19 the observation invariant on correction off; "
        "M20 the tier-5 evaluation refusal off; M21 clinician_hold back to experiment states only; M22 evaluation-equals-verdict "
        "off; M23 results/decisions from before the current state counted; M24 duplicate touches allowed."
    ),
    "observed": (
        "2026-11-22, #6208 lane. BASELINE 73 passed. M1 2 failed (strong refused on abstracts; the correction path); M2 1 "
        "failed (live dedupe named); M3 1 failed (tier 5 to the clinician); M4 1 failed (simulated out of every default "
        "list); M5 2 failed (unverified source, x2); M6 2 failed (tool + pure builder); M7 2 failed (naming allowlist + "
        "the public/coach import closure). REVERTED 73 passed. Re-run after the audit addition: BASELINE 88 passed; M1-M7 "
        "as before; M8 2 failed (edited title refused; verifier stamp); M9 1 failed (unrelated paper refused; re-run on the advisory version, the warning disabled: 1 failed, 88 passed, "
        "the advisory test; BASELINE 89 passed); M10 2 failed "
        "(publishable pure + via his decision); M11 2 failed (support asserted by a reader). REVERTED 88 passed. Review follow-up (2026-11-22): BASELINE 134 passed; M12 6 "
        "failed (the probe's transition bypasses); M13 2 failed (tighten-only, the tier-5 -> tier-1 walk); M14 1 failed (forged "
        "rows skipped); M15 1 failed (redirect off the list); M16 5 failed (observation guards); M17 1 failed (tier 5 never "
        "reaches an experiment); M18 18 failed (the wider tripwire). REVERTED 134 passed. Finish line (2026-11-23): BASELINE "
        "148 passed; M19 2 failed; M20 1 failed; M21 2 failed; M22 3 failed; M23 2 failed; M24 1 failed. REVERTED 148 passed. "
        "(M5/M8/M11 now plant in lambdas/research/finding_sources.py, where validate_source moved.)"
    ),
    "scope": (
        "Every tracked .py outside tests/ for finding constructors and runtime modules naming the store; the static import "
        "graph (module-level and lazy) of lambdas/web, content, emails, coach, ai, intelligence and compute; the six rules, "
        "the fold and the list view on fixtures through the real tool; the laptop verifier with stubbed resolvers. NOT "
        "SEEN: a dynamic import by string; a reader that queries the partition by a pk it builds without naming the source."
    ),
    "proved_on": "2026-11-22",
}

# #6216 — two guards that covered the listed sources, not the set: every story_checks.all_findings caller passes
# owner_lines (the fallback writer's gate skipped the attribution check), and no prompt source under lambdas/ or scripts/
# states the narrator with a retired phrase (the identity renders from content/elena_canon.py).
STRUCTURAL_HAND_PROOFS["structural::test_narrator_gate_and_identity_sets_6216.py"] = {
    "gate_name": "test_narrator_gate_and_identity_sets_6216.py",
    "command": "python3 -m pytest tests/test_narrator_gate_and_identity_sets_6216.py tests/test_story_checks_regressions_6199.py -q -p no:warnings   # baseline 19 passed",
    "mutation": (
        "Four plants, ONE AT A TIME, each restored from a copy: M1 story_pipeline's fallback call passes owner_lines=None; "
        "M3 elena_state_updater's system prompt restated as 'Elena Voss, a veteran reporter who'; M4 attribution_findings "
        "clears an attribution whenever ANY owner line exists; M5 attribution_findings returns [] for owner_lines=None "
        "(silence instead of the distinguishable finding)."
    ),
    "observed": "2026-11-22, #6216 lane. BASELINE 19 passed. M1 3 failed; M3 1 failed; M4 1 failed; M5 2 failed. REVERTED 19 passed.",
    "scope": (
        "Every .py under lambdas/, mcp/ and scripts/ parsed for all_findings call sites (a literal owner_lines=None counts as "
        "missing; **kwargs passes); every non-docstring string or f-string under lambdas/ and scripts/ that states who Elena is "
        "must render the canon (elena_canon names inside the f-string) or sit on a reasoned allowlist that still discloses AI "
        "and asserts no human career; three human-career phrases denied. NOT SEEN: a prompt built from a file read at run "
        "time; an identity stated without the name 'Elena'; config/ and the S3 board config (test_elena_config_twins_6196)."
    ),
    "proved_on": "2026-11-22",
}

# #6178 — the narrator named on every byline: the chapter page, the home card and the story index read one definition
# (www/src/lib/narrator.js), the RSS channel and the subscribe page carry it verbatim, the owner's first-person lines
# stay byte-identical, and no rendered byline under www/src still says "the platform's narrator".
STRUCTURAL_HAND_PROOFS["structural::test_narrator_byline_6178.py"] = {
    "gate_name": "test_narrator_byline_6178.py",
    "command": "python3 -m pytest tests/test_narrator_byline_6178.py -q -p no:warnings   # baseline 5 passed",
    "mutation": (
        "Three plants, ONE AT A TIME, each restored from a copy: M1 www/src/pages/story/[id].astro's {CHAPTER_BYLINE} "
        "span put back to the old 'Written by the platform's narrator…' sentence; M2 one word of the owner's approved "
        "home-card sentence changed ('The figures' → 'All the figures'); M3 site/subscribe/index.html's disclosure put "
        "back to 'Elena Voss, the site's AI journalist'."
    ),
    "observed": "2026-11-21, #6178 lane. BASELINE 5 passed. M1 2 failed; M2 1 failed; M3 1 failed. REVERTED 5 passed.",
    "scope": (
        "www/src/**/*.astro|js|ts (the unnamed-narrator sweep, comments excluded); the three v9 byline call sites; "
        "scripts/v4_build_rss.py DESC (imported) and the committed site/rss.xml + site/feed.xml; site/subscribe/index.html. "
        "NOT SEEN: the built dist (the Python suite cannot run astro build; www/tests/week_states_6178.test.mjs pins the "
        "strings); legacy /legacy/ pages; the podcast feed's own channel text."
    ),
    "proved_on": "2026-11-21",
}

# #6176 — the owner's outbound trial: only the owner-facing senders read the switchboard (no subscriber sender, Morning
# Brief or chronicle preview), and each held send is a recognised state. #6243 — the consolidation is STANDING: every
# item ON, no end date, every fail-safe resolves to consolidated, rollback is per item; plus the urgent-escalation set.
STRUCTURAL_HAND_PROOFS["structural::test_outbound_trial_6176.py"] = {
    "gate_name": "test_outbound_trial_6176.py",
    "command": "python3 -m pytest tests/test_outbound_trial_6176.py -q -p no:cacheprovider   # baseline 57 passed",
    "mutation": (
        "#6176 (2026-11-21), ONE AT A TIME, each restored from a scratch copy: M1 monday_compass_lambda's trial gate → "
        "`if False:`; M2 story_season_qa's pause branch → `if False:`; M3 `from common import outbound_trial` appended to "
        "lambdas/compute/weekly_signal_lambda.py; M4 evening_nudge_lambda's quiet-rule gate → `if False:`; M5 "
        "outbound_trial.TRIAL[OPS_MONDAY_PACK] shipped flipped. #6243 (2026-11-23), run with "
        "tests/test_qa_smoke_partition.py + tests/test_evening_ritual_nudge_links.py: M6 is_on → "
        "`return bool(TRIAL.get(item, False))` (the old fail-open direction); M7 a 2026-12-07 pacific_today() lapse "
        "re-added inside is_on; M8 TRIAL[SUNDAY_WHAT_CHANGED] committed False; M9 evening_checkin passes `day` to is_on."
    ),
    "observed": (
        "2026-11-21: BASELINE 34 passed; M1-M5 each 1-2 failed; REVERTED 34 passed. 2026-11-23 (#6243 lane, the three "
        "files together, BASELINE 81 passed): M6 9 failed; M7 3 failed; M8 10 failed; M9 2 failed; REVERTED 81 passed."
    ),
    "scope": (
        "Every .py under lambdas/ that imports common.outbound_trial (AST) and every outbound_trial.is_on(...) call site "
        "(AST: one known item constant, nothing else), the committed TRIAL values, the fail-safe reads (dropped line, "
        "non-False values, empty switchboard, later days), per-item rollback, the Weekly Report's slot under each of "
        "those, the ADR-143 paged set and ADR-170 owner actions, and each gated sender's on/off path through fakes. NOT "
        "SEEN: a sender that reads the switchboard by another import spelling (importlib, a re-export); the deployed "
        "fleet's code version."
    ),
    "proved_on": "2026-11-23",
}

# #6177 — dated public chapter corrections: the platform signs (never a persona), nothing is public before the owner's
# recorded approval, supersession keeps the replaced record, and no source writes a new persona-signed note.
STRUCTURAL_HAND_PROOFS["structural::test_chapter_corrections_6177.py"] = {
    "gate_name": "test_chapter_corrections_6177.py",
    "command": "python3 -m pytest tests/test_chapter_corrections_6177.py -q -p no:warnings   # baseline 18 passed",
    "mutation": (
        "Four plants, ONE AT A TIME, each restored with `git checkout --`: M1 margaret_editor_pass.splice_editors_note's "
        "block signed '— Margaret Calloway:' again; M2 chapter_corrections.validate's 'no approval recorded' check deleted; "
        "M3 chapter_corrections.signature() signs with LEGACY_SIGNER instead of PLATFORM_SIGNATURE; M4 the MCP tool's "
        "'already approved' pre-check replaced by `if False:`."
    ),
    "observed": (
        "2026-11-22, #6177 lane. BASELINE 18 passed. M1 2 failed (the lambdas/mcp/deploy/scripts sweep + the legacy-writer "
        "check); M2 1 failed; M3 8 failed; M4 18 passed — SURVIVED by design: the conditional update "
        "(size(approvals) = 0) still refuses the second approval, so behaviour is unchanged; the pre-check is a friendlier "
        "message, not the guard. REVERTED 18 passed."
    ),
    "scope": (
        "The record's rules (content/chapter_corrections.py), the MCP writer against a fake table, the /api/chapters field "
        "builder, the snapshot module and the feed builder; every .py under lambdas/, mcp/, deploy/, scripts/ (archive "
        "excluded) for a persona-signed note literal. NOT SEEN: a persona name assembled at runtime from parts; the "
        "built pages (held by check_www_build's corrections mutation and www/tests/chapter_corrections.test.mjs)."
    ),
    "proved_on": "2026-11-22",
}

# #6195 — the target-neutral nutrition consistency switchboard: every item ships OFF, OFF renders every touched surface
# byte-for-byte as origin/main did, no switch moves a target value, and the retired clearance wording is gone.
STRUCTURAL_HAND_PROOFS["structural::test_nutrition_consistency_6195.py"] = {
    "gate_name": "test_nutrition_consistency_6195.py",
    "command": "python3 -m pytest tests/test_nutrition_consistency_6195.py -q -p no:cacheprovider   # baseline 28 passed",
    "mutation": (
        "Six plants, ONE AT A TIME, each restored from a scratch copy: M1 the OFF public verdict literal loses a comma; "
        "M2 nutrition_consistency.SWITCHES[PUBLIC_VERDICT_NOT_CLEARANCE] shipped True; M3 nutrition_critics._energy sets "
        "step_kcal 200 when OVERSHOOT_OPTION_LAYERS is on; M4 config/challenges_catalog.json says 'At a 1500 kcal deficit' "
        "again; M5 `from common import nutrition_consistency` added to lambdas/health/protein_floor.py; M6 "
        "html_builder._cal_tile_label ignores its switch."
    ),
    "observed": (
        "2026-11-22, #6195 lane. BASELINE 28 passed. M1 1 failed (OFF golden); M2 1 failed (every item ships off); M3 1 "
        "failed (no target moves); M4 1 failed (config wording sweep); M5 1 failed (reader set); M6 2 failed (OFF golden + "
        "ownership). REVERTED 28 passed."
    ),
    "scope": (
        "Every surface the switchboard reaches, rendered from synthetic fixtures and compared with a golden written by the "
        "same harness from origin/main; resolved calorie/protein/rate/titration/redline values with all items on vs off; "
        "public site-API modules, site JS and config JSON for the retired wording; every .py under lambdas/, mcp/, scripts/ "
        "that names the switchboard. NOT SEEN: live data, the deployed flag state, the Astro-built day pages (www/tests "
        "day_food_6195.test.mjs holds the row text)."
    ),
    "proved_on": "2026-11-22",
}

STRUCTURAL_HAND_PROOFS["structural::test_chapter_reads_withdrawn_6199.py"] = {
    "gate_name": "test_chapter_reads_withdrawn_6199.py",
    "command": "python3 -m pytest tests/test_chapter_reads_withdrawn_6199.py -q -p no:warnings   # baseline 13 passed",
    "mutation": (
        "Four plants, ONE AT A TIME, each restored with `git checkout --` (M3 by deleting the planted file): M1 "
        "chronicle_recap._published_installments' chapter_reads.writer_may_read call reverted to the pre-#6199 "
        "status/unlisted check; M2 whole_life_context.fetch_full_installment_archive reads resp Items unfiltered; M3 a new "
        "module lambdas/emails/zz_new_reader_6199_mutation.py that returns a chapter row's text field with no predicate; "
        "M4 panelcast_desk.season_ledger returns the raw ledger instead of story_ledger.public_view(...); M5 (after #6193 landed) "
        "site_api_chapters.editions_field calls chapter_editions.public_view without private_calls=; M6 the MCP edition gate "
        "passes chapter_editions.PRIVATE_CALLS_NOT_WIRED (both re-run on the final injected-callable shape)."
    ),
    "observed": (
        "2026-11-22, #6199 lane. BASELINE 12 passed (M1-M4), 13 after the edition section (M5-M6). M1 2 failed (the set sweep + the recap reader); M2 2 failed (the "
        "set sweep + the archive reader); M3 1 failed (the set sweep names the new module); M4 1 failed (the ledger-door "
        "sweep); M5 1 failed and M6 1 failed (the edition publish-path sweep names the call site). REVERTED 13 passed."
    ),
    "scope": (
        "Every .py under lambdas/ and scripts/ (archive/ and __pycache__ excluded) that mentions the chapter text field must call "
        "content.chapter_reads (writer_may_read / readable / is_withdrawn) or be registered in NOT_A_WRITER_READ with a "
        "reason; every module that mentions ledger_json must call story_ledger.public_view or be registered in "
        "LEDGER_NOT_A_WRITER_READ; every call of chapter_editions.gate_findings/public_view under lambdas/, mcp/, scripts/ passes "
        "private_calls= and only the registered rendering/fixture callers pass NOT_WIRED. NOT SEEN: deploy/ one-off scripts; a "
        "reader that reaches the text under another key name; an edition gate called through another alias."
    ),
    "proved_on": "2026-11-22",
}

# #6193 §4 (owner ruling 2026-11-22, final edition rehearsal): the read-only verifier that a chapter's legacy address
# follows its served edition — every hop to /story/<id>/, no loop, canonical/og, the other legacy copies, feeds, archive.
GUARD_PROOFS["guard::scripts/verify_legacy_chapter_redirects.py"] = {
    "gate_name": "scripts/verify_legacy_chapter_redirects.py",
    "command": "python3 -m pytest tests/test_legacy_chapter_addresses_6193.py -q -p no:warnings   # baseline 26 passed",
    "mutation": (
        "Three plants in the real tracked file, ONE AT A TIME, each restored from a byte copy (md5 885560cb… before and "
        "after): V1 walk()'s loop test `if url in seen:` → `if False:`; V2 the direct check's final FAIL → PASS; V3 the "
        "share-kit check `ok = …` → `ok = True or …`."
    ),
    "observed": (
        "2026-11-23, this lane. V1 1 failed / 25 passed; V2 1 failed / 25 passed; V3 1 failed / 25 passed. RESTORED 26 "
        "passed. LIVE read-only run against production: no chapter serves an edition yet — 'nothing to verify', exit 0."
    ),
    "scope": (
        "Per chapter the live snapshot serves an edition of: /story/<id>/ shows it; three legacy URL forms walked hop by "
        "hop (loop, >5 hops, wrong end); canonical, og:url, og:description; the bucket URL of the page and the old site/ "
        "copies of the same page id; posts.json and the share kit; both feeds' item (guid once, link) and, with a baseline, "
        "every item's guid/title/pubDate; the archive member; optional rollback copies and an off-repo term scan. NOT SEEN: "
        "image content (share cards), third-party caches (search engines, feed readers' stored copies)."
    ),
    "proved_on": "2026-11-23",
}

# #6223 — the /next/ preview pages (nine v7, twelve v8) are retired: nothing committed under site/next/, the two
# generators that wrote there removed, every retired address a one-hop 301 to a page the site serves, the public-copies
# guard holding the prefix RETIRED (the v9 rehearsal preview carved out), and the post-deploy smoke reading the map.
STRUCTURAL_HAND_PROOFS["structural::test_next_previews_retired_6223.py"] = {
    "gate_name": "test_next_previews_retired_6223.py",
    "command": "python3 -m pytest tests/test_next_previews_retired_6223.py tests/test_check_public_copies_6083.py -q -p no:warnings   # baseline 29 passed",
    "mutation": (
        "Three plants, ONE AT A TIME, each reverted: M1 a page re-committed at site/next/v8/index.html; M2 the "
        "/next/v8/day/ line removed from redirects.map; M3 the `site/next/` entry removed from "
        "scripts/check_public_copies.py RETIRED_PREFIXES."
    ),
    "observed": (
        "2026-11-23, #6223 lane. BASELINE 29 passed. M1 1 failed "
        "(test_nothing_is_committed_under_the_preview_prefix_and_its_generators_are_gone; the same plant also reds "
        "test_v4_redirects_function.py::test_every_existing_url_still_resolves_4588 — a page behind a 301 — and "
        "test_site_nav_reach_ratchet.py::test_reach_census_is_not_vacuous). M2 1 failed "
        "(test_every_retired_address_redirects_in_one_hop_to_a_page_the_site_serves). M3 2 failed "
        "(test_the_guard_and_the_smoke_both_know_the_retirement, and "
        "test_check_public_copies_6083.py::test_a_retired_preview_page_that_reappears_is_caught_6223). REVERTED 29 passed."
    ),
    "scope": (
        "The repo tree under site/next/; the four retired generator paths; redirects.map and the generated edge function "
        "against the generator's table and the 21 retired addresses; each destination against site/ and the v9 build's "
        "static routes; the guard's classification on a synthetic listing; the smoke script's text. NOT SEEN: the live "
        "bucket (the 21 served objects stay until a human runs deploy/quarantine_public_copy.sh — rule B of the live "
        "guard reports them), whether the owner has published the edge function (the smoke WARNs until /next/v8/ "
        "answers 301), and a redirect's query string (the function matches the path only)."
    ),
    "proved_on": "2026-11-23",
}

# #6258 — the editorial release (owner authorisation, review 14, 2026-11-24): the feature's approved bytes bound to one
# SHA-256, the owner's first-person homepage words pinned, ONE RSS item for the feature with every existing item
# unchanged, and no subscriber sender reading the features. The deploy-time checks themselves (feature fingerprint,
# first-person pin, progress agreement) also self-test inside check_www_build.py before every scan.
STRUCTURAL_HAND_PROOFS["structural::test_editorial_release_6258.py"] = {
    "gate_name": "test_editorial_release_6258.py",
    "command": "python3 -m pytest tests/test_editorial_release_6258.py -q -p no:warnings   # baseline 8 passed",
    "mutation": (
        "Four plants, ONE AT A TIME, each reverted: M1 a module lambdas/emails/zz_plant_6258.py naming '/story/features/'; "
        "M2 features.json's sha256 f550bac9… → f550bac8… (the pin then in force; since 68406186…, owner decision 1A on PR #6263); M3 www_editorial_checks.FIRST_PERSON_SHA256['opening'] "
        "af2d603b… → af2d603c…; M4 v4_build_rss.main adding the feature posts twice."
    ),
    "observed": (
        "2026-11-25, #6258 lane. BASELINE 8 passed. M1 1 failed (test_no_subscriber_sender_reads_the_features). M2 3 failed "
        "(test_the_feature_text_is_the_approved_bytes_and_one_pin_binds_it, test_the_feed_gains_exactly_one_item_and_no_"
        "existing_item_changes, test_a_built_dist_passes_the_editorial_checks). M3 2 failed (test_the_first_person_pins_"
        "are_the_authorised_words, test_a_built_dist_passes_the_editorial_checks). M4 1 failed (test_the_feed_gains_"
        "exactly_one_item_and_no_existing_item_changes). REVERTED 8 passed."
    ),
    "scope": (
        "The committed feature text and its pin, the homepage source's two static first-person strings and their pins, the "
        "RSS builder over a mocked feed, every .py under lambdas/, and a built www/dist when one exists (skipped "
        "otherwise; the web gate builds one and runs the same checks through check_www_build.scan). NOT SEEN: the deployed "
        "site and the deployed feed — those are the post-merge live checks named in the PR."
    ),
    "proved_on": "2026-11-25",
}

# #6333 — the journal / public boundary (owner ruling 2026-11-29, strict separation): a model-written line reaches
# public_stats.json or pulse.json only with an eligible narrative_provenance record; every publisher goes through
# content.public_claim_screen.screen_public_lines and none asserts a record it lacks.
STRUCTURAL_HAND_PROOFS["structural::test_journal_public_boundary_6333.py"] = {
    "gate_name": "test_journal_public_boundary_6333.py",
    "command": "python3 -m pytest tests/test_journal_public_boundary_6333.py -q -p no:cacheprovider   # baseline 19 passed (18 + the code-authored provenance guard, 2026-11-29)",
    "mutation": (
        "Three plants in the REAL tracked files, ONE AT A TIME, each restored from a pre-mutation copy: M1 "
        "lambdas/content/public_claim_screen.py's source rule disabled (`if False and not NP.is_publishable(...)`); M2 "
        'lambdas/web/site_stats_refresh_lambda.py passes `provenance=payload.get("ai_line_provenance")`; M3 '
        "lambdas/content/site_writer.py's write_public_stats hands the screen a hard-coded public record."
    ),
    "observed": (
        "2026-11-29, #6333 lane. BASELINE 18 passed. M1 13 failed (every no-record / private-family case). M2 1 failed "
        "(test_every_publisher_..._none_asserts_provenance_it_lacks). M3 2 failed (test_public_stats_carries_no_model_line_"
        "without_provenance, the publisher set test). REVERTED 18 passed."
    ),
    "scope": (
        "The three publishers of the daily brief's model-written public lines (public_stats.json, pulse.json, the stats "
        "refresh) and the narrative_provenance registry's journal-grade families. The source half (the brief builds no "
        "public field from its journal-carrying TL;DR) is held end to end by tests/test_daily_brief_behavior.py::"
        "TestJournalPublicBoundary6333. NOT SEEN: a future publisher of a new public file that never names these fields."
    ),
    "proved_on": "2026-11-29",
}

# #6286 — model-inferred psychological labels (defense / avoidance / cognitive-distortion families) never reach a
# prompt: outside lambdas/common/inferred_fields.py and the two producers, no source under lambdas/ or mcp/ names one.
STRUCTURAL_HAND_PROOFS["structural::test_inferred_psych_fields_guard_6286.py"] = {
    "gate_name": "test_inferred_psych_fields_guard_6286.py",
    "command": "python3 -m pytest tests/test_inferred_psych_fields_guard_6286.py -q -p no:warnings   # baseline 2 passed",
    "mutation": (
        "Two plants, ONE AT A TIME, each reverted: M1 lambdas/emails/daily_brief_signals.py gains "
        '`_planted = entry.get("enriched_defense_patterns")` inside extract_journal_signals; M2 a new module '
        'mcp/zz_plant_6286.py returning `e.get("avoidance_flags")` (the bare re-keyed name).'
    ),
    "observed": (
        "2026-11-26, #6286 lane. BASELINE 2 passed. M1 1 failed (test_no_consumer_reads_a_model_inferred_psych_label, "
        "offender lambdas/emails/daily_brief_signals.py:71 'enriched_defense_patterns'). M2 1 failed (same test, offender "
        "mcp/zz_plant_6286.py:2 'avoidance_flags'). REVERTED 2 passed."
    ),
    "scope": (
        "Every .py under lambdas/ and mcp/, string constants compared EXACTLY against INFERRED_PSYCH_LABEL_FIELDS and their "
        'bare keys. NOT SEEN: a name built at runtime ("enriched_" + family), and a generic whole-row dump that never names '
        "the field (mcp.tools_data's dumpers relabel through inferred_fields.relabel_row; other whole-row paths are not swept)."
    ),
    "proved_on": "2026-11-26",
}

# #6212 / #6291 — grounded nutrition and body-composition facts (the #6215 module, wired by #6291 through ONE importer)
STRUCTURAL_HAND_PROOFS["structural::test_grounded_intake_facts_6212.py"] = {
    "gate_name": "test_grounded_intake_facts_6212.py",
    "command": "python3 -m pytest tests/test_grounded_intake_facts_6212.py -q -p no:cacheprovider   # baseline 20 passed",
    "mutation": (
        "Two plants, ONE AT A TIME, each removed before the next: M1 a new lambdas/health/zz_mut_6291.py containing "
        "`from health import grounded_intake_facts` (a second importer beside coach/personal_context.py); M2 the "
        "consistent-verdict statement prefixed with 'The log is accurate. '."
    ),
    "observed": (
        "2026-11-26, #6291 lane. BASELINE 20 passed. M1 1 failed (the one-importer guard names the second importer); "
        "M2 2 failed (verbatim approved sentence + forbidden phrase). REVERTED 20 passed."
    ),
    "scope": (
        "The module's three facts on synthetic series; every .py under lambdas/ and mcp/ for the module name (text match, "
        "so a dynamic import by a computed string is NOT seen); numeric and string literals of the module source only. "
        "NOT SEEN: live data (the #6291 private dry render reads it), the coach-context sections that render the facts "
        "(tests/test_personal_context_cases_6291.py)."
    ),
    "proved_on": "2026-11-26",
}

# #6292 — revisable, evidence-linked hypotheses about the person (owner rulings 2026-11-26, epic #6284): every write
# queue-only through the #6287 approval scope, his rejection final until he reopens, never re-proposed, an
# interpretation never a diagnosis, at most 7 open, retirement proposed (never performed), no coach/web reader, the
# prompt seam off and uncalled.
STRUCTURAL_HAND_PROOFS["structural::test_personal_hypotheses_6292.py"] = {
    "gate_name": "test_personal_hypotheses_6292.py",
    "command": "python3 -m pytest tests/test_personal_hypotheses_6292.py -q -p no:randomly -p no:warnings   # baseline 41 passed",
    "mutation": (
        "Twelve plants, ONE AT A TIME, each restored from a copy: M1 the tool's approval check satisfied without a scope; "
        "M2 build_event's owner-closure refusal made False; M3 refuse_reproposal returns at once; M4 the diagnostic "
        "tripwire's search made None; M5 the open cap made False; M6 retirement_proposed made False; M7 fold accepts a "
        "head without its approval stamp; M8 `from research import hypotheses` appended to lambdas/web/site_api_status.py; "
        "M9 a call to the off prompt seam added to the tool's list; M10 a rejection accepts owner_adopted_text; M11 the "
        "enqueue precheck hook in mcp/tools_pending_writes.py returns None; M12 supported/contradicted need no evidence."
    ),
    "observed": (
        "2026-11-26, #6292 lane. BASELINE 41 passed. M1 3 failed; M2 4 failed; M3 3 failed; M4 4 failed; M5 1 failed; "
        "M6 1 failed; M7 1 failed; M8 2 failed; M9 1 failed; M10 1 failed; M11 25 failed; M12 1 failed. REVERTED 41 passed."
    ),
    "scope": (
        "The real tool and the real manage_pending_writes enqueue/approve/discard over an in-memory table; the fold; the "
        "static import graph (module-level and lazy) of lambdas/web, content, emails, coach, ai, intelligence and compute; "
        "every lambdas/, mcp/ and scripts/ module for a call to the off seam; lambdas/web for a module naming the kind. "
        "NOT SEEN: a dynamic import by string; a reader that queries the partition by a pk and sk prefix it builds "
        "without naming the kind; wording that diagnoses without a listed term (the tripwire reads words, not meaning)."
    ),
    "proved_on": "2026-11-26",
}

# #6294 — the private personal-development profile (owner rulings 2026-11-26, epic #6284): per-domain status with its
# evidence and evidence kind, no roll-up, absence never reads harder, interpretations never evidence, own ratings only
# (never the model's), sick/travel days excluded, the life-domain tags queue-only and closed, the tool read-only, no
# coach/web reader.
STRUCTURAL_HAND_PROOFS["structural::test_development_profile_6294.py"] = {
    "gate_name": "test_development_profile_6294.py",
    "command": "python3 -m pytest tests/test_development_profile_6294.py -q -p no:randomly -p no:warnings   # baseline 39 passed",
    "mutation": (
        "Nineteen plants, ONE AT A TIME, each restored from a copy: M1 combine() reads an insufficient indicator as worse; "
        "M2 a lower recent count returns worse; M3 _statements drops the evidence-kind filter; M4 _self_rating falls back "
        "to the enriched_<metric> model score; M5 an overall_score key added; M6 sick/travel days no longer excluded; "
        "M7 the tool performs a put_item; M8 platform_memory lets an interpretation kind carry life_domains; M9 a failed "
        "read becomes an empty list; M10 records without owner_reviewed_at count; M11 a planted lambdas/coach module "
        "imports health.development_profile; M12 zone 2 volume counts as capacity; M13 training days count as consistency; "
        "M14 a sick week is read as a week of misses; M15 an open domain correction is ignored; M16 a closed correction "
        "still disputes; M17 profile corrections count toward gate proposals (correction_promotion); M18 the assembly "
        "drops the profile-disputes section; M19 the not-enough wording loses the records-not-his-life sentence."
    ),
    "observed": (
        "2026-11-27, #6294 lane (owner corrections on #6317). BASELINE 39 passed. M1 20 failed; M2 1; M3 2; M4 4; M5 1; "
        "M6 1; M7 1; M8 1; M9 1; M10 1; M11 1; M12 6; M13 2; M14 1; M15 1; M16 1; M17 1; M18 1; M19 1 failed. "
        "REVERTED 39 passed."
    ),
    "scope": (
        "The pure assembly and its measured indicators over synthetic inputs; his corrections' effect on the reading; the "
        "real tool against a table that refuses every write, with the shared readers stubbed; the real write_platform_memory "
        "+ manage_pending_writes enqueue/approve over an in-memory table; correction_promotion's proposal filter; the static "
        "import graph of lambdas/web, content, emails, coach, ai, intelligence and compute; lambdas/web for a module naming "
        "the profile. NOT SEEN: the live readers' row shapes (exercised by the private dry render, not here); a dynamic "
        "import by string; the assembly's rendering of a dispute (that is tests/test_personal_context_cases_6291.py case 9)."
    ),
    "proved_on": "2026-11-27",
}

# #6224 — the public method v3 contract file, a structural gate since it sweeps site/method/**, site/assets/js and www/
# (src, content, public) for a private rest classification (owner ruling 2026-11-27: "Planned rest remains private-only.
# Correct the public methodology wording without ... exposing private rest classifications").
STRUCTURAL_HAND_PROOFS["structural::test_public_method_v3_6224.py"] = {
    "gate_name": "test_public_method_v3_6224.py",
    "command": "python3 -m pytest tests/test_public_method_v3_6224.py -q -p no:cacheprovider   # baseline 13 passed",
    "mutation": (
        "Two plants in the REAL committed site/method/game/index.html, one at a time, each reverted with git checkout and the "
        "file's md5 read before (1ab95fd5…), during (68fca6f8… for M1) and after (1ab95fd5…, byte-identical): M1 the old "
        "sentence '<li><strong>Planned rest is not inactivity.</strong> A day recorded as a sick day or a travel day leaves "
        "Movement's weekly windows.</li>' inserted before the dark section's closing </ul>; M2 'with no adjustment for rest' "
        "changed to 'with no adjustment for xx'."
    ),
    "observed": (
        "2026-11-27, #6319 lane. BASELINE 13 passed. M1 1 failed (test_no_public_method_page_or_script_names_a_private_rest_"
        "classification, hits on site/method/game/index.html: planned rest, sick day, travel day). M2 1 failed (the same "
        "test, the public rule's sentence missing). REVERTED 13 passed."
    ),
    "scope": (
        "Every .html/.js/.mjs/.astro/.md/.mdx/.json/.ts file under site/method, site/assets/js and www/src, www/content, "
        "www/public (node_modules, dist and .astro skipped), case-insensitive. NOT SEEN: a built www/dist and the deployed "
        "pages — the web gate builds and the post-deploy route checks read those."
    ),
    "proved_on": "2026-11-27",
}

# #6407 — the stored loss-episode regain / outcome / confidence fields restate the segmentation (owner ruling
# 2026-11-29): no reader names the regain fields outside the writer and health.weight_episode_fields, and the one
# reader (get_benchmark view=episodes) shows rows through for_display with the qualifier.
STRUCTURAL_HAND_PROOFS["structural::test_weight_episode_fields_6407.py"] = {
    "gate_name": "test_weight_episode_fields_6407.py",
    "command": "python3 -m pytest tests/test_weight_episode_fields_6407.py -q -p no:cacheprovider   # baseline 5 passed",
    "mutation": (
        "Two plants in the REAL mcp/tools_benchmark.py, ONE AT A TIME, each restored from a pre-mutation copy: M1 a "
        'function appended that reads `row["regain_180d_lb"]` directly; M2 the episodes view hands out the stored rows '
        '(`"episodes": episodes`) instead of `for_display(e)`.'
    ),
    "observed": (
        "2026-11-29, #6407 lane. BASELINE 5 passed. M1 1 failed (test_only_the_writer_and_the_display_rule_name_the_"
        "regain_fields). M2 1 failed (test_the_episodes_view_presents_no_unqualified_outcome). REVERTED 5 passed."
    ),
    "scope": (
        "Python under lambdas/ and mcp/ that names the stored regain field or its correctly named alias, and the "
        "get_benchmark episodes view's output. NOT SEEN: a reader that copies whole stored rows without naming a field "
        "(a generic row dumper), front-end code, and prose that restates the old statistic from memory."
    ),
    "proved_on": "2026-11-29",
}

# #6351 — no code path, Lambda environment or role reaches a legacy Anthropic API key. A structural gate by its sweeps of
# lambdas/, mcp/, cdk/stacks/, deploy/, scripts/, .github/ and infra/iam/, plus every role-policy builder called for its
# resources (owner approval 2026-11-29, rationalisation review gate 2, "protect before pruning").
STRUCTURAL_HAND_PROOFS["structural::test_no_legacy_anthropic_key_path_6351.py"] = {
    "gate_name": "test_no_legacy_anthropic_key_path_6351.py",
    "command": "python3 -m pytest tests/test_no_legacy_anthropic_key_path_6351.py -q -p no:cacheprovider   # baseline 6 passed",
    "mutation": (
        "Four plants in REAL committed files, one at a time, each restored from the in-memory original and the whole "
        "working-tree diff compared byte-for-byte against a pre-mutation copy afterwards (identical): M1 a `_secret_arn(...)` "
        "for the legacy main key secret appended to the canary role's Secrets resources in "
        "cdk/stacks/role_policies_operational.py; M2 an entry keyed by the old site-api key env-var name added to a site-api "
        "environment in cdk/stacks/serve_stack.py; M3 a `URL = ...` assignment of the vendor Messages endpoint added inside "
        "lambdas/emails/weekly_digest_lambda.py's model call; M4 one DescribeSecret resource in "
        "infra/iam/github-actions-remediation-role.permissions.json renamed to the site-api key secret. (The planted "
        "literals are described, not quoted: this file is inside the gate's own scan surface.)"
    ),
    "observed": (
        "2026-11-29, #6351 lane. BASELINE 6 passed. M1 test_no_role_policy_grants_a_legacy_anthropic_key_secret failed, "
        "naming role_policies_operational.operational_canary and the action. M2 "
        "test_no_cdk_stack_source_names_a_legacy_secret_or_its_env_var failed. M3 "
        "test_no_runtime_module_reaches_the_vendor_api_or_names_a_legacy_key failed. M4 "
        "test_no_script_workflow_or_iam_document_names_a_legacy_secret failed. REVERTED 6 passed."
    ),
    "scope": (
        "Role policies: every argument-free public builder in cdk/stacks/role_policies*.py, called. CDK sources and runtime "
        "modules (lambdas/, mcp/, mcp_server.py, mcp_bridge.py, remediation/, deploy/, scripts/, qa/): non-docstring string "
        "constants, f-string fragments included. Text: deploy *.sh/*.json, scripts *.sh/*.command, .github *.yml, infra "
        "*.json. NOT SEEN: comments and docstrings (history is allowed there); deploy/archive and the cdk staging copies; "
        "tests/ and docs/ (KNOWN_SECRETS still lists both secrets until the owner deletes them); a name assembled at run "
        "time from parts; the synthesized templates themselves (cdk synth restages the bundle in-tree, #3025) and the "
        "LIVE role policies, which are deploy-iam's and the post-deploy access check's to show."
    ),
    "proved_on": "2026-11-29",
}

# #6352 — backup recoverability: a structural gate since it walks lambdas/, mcp/, deploy/, scripts/ and setup/ for a
# delete call that names an object version (the delete Deny now covers versions for the two admin principals; the
# sweep is the evidence that nothing in the repo relied on the gap).
STRUCTURAL_HAND_PROOFS["structural::test_backup_recoverability_6352.py"] = {
    "gate_name": "test_backup_recoverability_6352.py",
    "command": "python3 -m pytest tests/test_backup_recoverability_6352.py -q -p no:cacheprovider   # baseline 11 passed",
    "mutation": (
        "Eleven mutations of REAL committed files, one at a time, each reverted from a scratch copy: M1 's3:DeleteObjectVersion' "
        "removed from deploy/bucket_policy.json's ProtectDataFromDeployScripts Action list; M2 a new scripts/ module planted "
        "whose one function calls s3.delete_object(Bucket=..., Key='raw/x', VersionId='v'); M3 the ddb-export-expire-400d "
        "rule's Expiration changed from 400 to 4000 days in deploy/s3_lifecycle.json; M4 BRIEF_SENT_LOG_TERMS in "
        "cdk/stacks/monitoring_recovery_alarms.py changed to the single lower-case term ('sent: ',), which a dry run's "
        "'would have sent:' line satisfies; M5 the backups/ddb-export/* resource removed from the Deny statement in "
        "deploy/bucket_policy.json; M6 's3:PutObjectAcl' added back to the export role's S3 statement in "
        "cdk/stacks/role_policies_operational.py; M7 'kms:PutKeyPolicy' added to the recovery key's Deny in "
        "cdk/stacks/recovery_export_key.py (the lock-out shape); M8 that key's removal policy changed to DESTROY; M9 the "
        "export's EXPORT_KMS_KEY_ARN pointed back at the table key in cdk/stacks/operational_stack.py; M10 the "
        "one-export-a-month check in lambdas/operational/recovery_posture.py disabled (`if not force:` -> `if False:`); M11 a forced run given the "
        "ordinary month token (`client_token(month, None)`)."
    ),
    "observed": (
        "2026-11-29, #6352 lane. BASELINE 9 passed (8 before the key test was added, for M1-M6). M1 1 failed (test_delete_deny_covers_versions_for_the_same_principals_"
        "and_nothing_else_changed). M2 1 failed (test_no_code_path_deletes_an_object_version, naming the planted file and "
        "line). M3 1 failed (test_export_prefix_agrees_across_code_role_and_lifecycle_and_is_neither_public_nor_replicated). "
        "M4 1 failed (test_the_two_alarms_each_carry_a_response_action_and_read_a_real_signal). M5 1 failed (the M1 test). M6 1 "
        "failed (the M3 test). M7 and M8 1 failed each (test_recovery_key_is_retained_rotated_and_guarded_like_the_bucket). "
        "M9 1 failed (test_schedule_row_handler_branch_and_canary_wiring). M10 1 failed "
        "(test_one_export_a_month_however_the_runs_are_spaced). M11 1 failed (test_concurrent_invocations_collapse_into_one_export). "
        "REVERTED 11 passed (the baseline grew 8 -> 11 as the key, month and concurrency tests were added)."
    ),
    "scope": (
        "The committed bucket policy, lifecycle and replication JSON; the export call's arguments and the previous-export and "
        "PITR checks against a fake client on boto3's call shapes; the schedule row, handler branch and canary wiring as "
        "source text; the two alarms' descriptions and signal names by AST. NOT SEEN: the live bucket policy, lifecycle and "
        "replication configuration (config-drift and the drift sentinel read those); whether the export role's KMS and S3 "
        "grants are sufficient (only the first real export proves that); whether CloudFormation can create the key under the cfn-exec boundary; the synthesized CloudFormation template; a version "
        "delete made by hand with the CLI."
    ),
    "proved_on": "2026-11-29",
}

# #6407 — the deterministic evidence package is an owner-private artefact built dark: no module under lambdas/ or mcp/
# imports it without being listed as a reader, and no public-pipeline module can reach it through any import chain.
STRUCTURAL_HAND_PROOFS["structural::test_evidence_package_boundary_6407.py"] = {
    "gate_name": "test_evidence_package_boundary_6407.py",
    "command": "python3 -m pytest tests/test_evidence_package_boundary_6407.py -q -p no:cacheprovider   # baseline 2 passed",
    "mutation": (
        "Two plants in REAL tracked files, ONE AT A TIME, each restored from a pre-mutation copy: a function appended that "
        "lazily imports `intelligence.evidence_package` — M1 in lambdas/web/site_api_data.py (a public-pipeline module), M2 in "
        "lambdas/emails/brief_trial.py (a module not listed as a reader)."
    ),
    "observed": (
        "2026-11-29, #6407 lane. BASELINE 2 passed. M1 2 failed (the sweep names ['web.site_api_data']; the planted-graph test "
        "sees the extra importer). M2 2 failed (names ['emails.brief_trial']). REVERTED 2 passed, tree clean."
    ),
    "scope": (
        "Static imports (module-level and in-function) of the five evidence modules across lambdas/ and mcp/, and their "
        "transitive closure from every web.* and content.* module. NOT SEEN: a dynamic import (importlib, __import__), a "
        "reader outside lambdas/ and mcp/ (scripts/, deploy/), and a consumer that is handed a built package as data."
    ),
    "proved_on": "2026-11-29",
}

# #6395 — the ONE integrated weekly assessment behind its switch row: nothing public reads its row or its modules, its
# checks refuse what they say they refuse, the switch fails off, one send a week, and "said" is written only after a send.
STRUCTURAL_HAND_PROOFS["structural::test_weekly_assessment_6395.py"] = {
    "gate_name": "test_weekly_assessment_6395.py",
    "command": (
        "python3 -m pytest tests/test_weekly_assessment_6395.py tests/test_evidence_render_6395.py -q -p no:cacheprovider -n 4"
        "   # baseline 25 passed"
    ),
    "mutation": (
        "Twelve changes in REAL tracked files, ONE AT A TIME, each restored from an in-memory copy. M1 a constant naming the "
        "row's partition appended to lambdas/web/site_api_data.py. M2 `_pair_sign` in intelligence/weekly_assessment.py "
        "returning 0 (a spelled-out direction never read). M3 `weekly_assessment_mail.switch_mode` reading any non-empty value "
        "as live. M4 the call loop allowed a third call. M5 `weekly_what_changed_send.switch_live` returning True. M6 "
        "evidence_render.citable_ids keeping a history item that is not to be restated. M8 the row written inside `prepare`, "
        "before the send. M9 the rendering's conflicts section emptied. M11 the send's ledger write skipped (a crash after the "
        "send would then send again). M12 the rendering's goals section emptied. M13 the food-export limit removed from the "
        "prompt. M14 the calorie target's effective date dropped from the target line."
    ),
    "observed": (
        "2026-11-29, #6395 lane, final tree (shadow trial removed, switch row, goal facts wired). BASELINE 25 passed. M1 1 "
        "failed (the public sweep). M2 2 failed. M3 2 failed (a non-'live' value turned the weekly on). M4 2 failed. M5 2 failed "
        "(the golden Sunday digests). M6 3 failed. M8 1 failed. M9 1 failed. M11 2 failed (the retry sent the weekly again). "
        "M12 2 failed. M13 1 failed. M14 1 failed. REVERTED 25 passed, tree as before. (An earlier record on this branch "
        "proved fifteen mutations of the built-dark and shadow versions; both were removed by owner ruling the same day.)"
    ),
    "scope": (
        "The deterministic checks on synthetic packages, the two-call bound, each fallback trigger, the switch row (absent, "
        "unreadable or any value but 'live' is off), the switch-off Sunday email by digest, one send a week across a crash "
        "and retry, the one row and when it is written, the goal facts and the target's effective period in the prompt, the "
        "two interpretive limits, and a text sweep of lambdas/web, lambdas/content, mcp, www/src and site for the row's name "
        "or the two module names. NOT SEEN: a statement that cites the right items with the right numbers and reasons badly "
        "between them; a public reader that builds the partition name at run time; the mail as SES delivers it."
    ),
    "proved_on": "2026-11-29",
}

STRUCTURAL_HAND_PROOFS["structural::test_nutrition_day_state_one_source_6401.py"] = {
    "gate_name": "test_nutrition_day_state_one_source_6401.py",
    "command": "python3 -m pytest tests/test_nutrition_day_state_one_source_6401.py -q -p no:cacheprovider   # baseline 2 passed",
    "mutation": (
        "Three plants in REAL committed modules, one at a time, each reverted with git checkout and the three files' md5 read "
        "before and after (e3bae85a…, 3f87d034…, b888b8e4…, byte-identical): M1 a bare intake read appended to "
        'lambdas/emails/sunday_what_changed.py (`_M1 = {"k": "total_calories_kcal"}`), a module that does not name the '
        "shared definition; M2 a private completeness rule appended to lambdas/emails/monthly_digest_render.py (a function "
        'returning `r.get("partial_at_export")`); M3 lambdas/emails/monthly_digest_lambda.py made to drop the shared rule '
        "(`nutrition_logging.complete_logs` -> `list`, `nutrition_logging.min_complete_days(...)` -> `16`, the import line "
        "deleted) while it still reads both totals. M4, the control: both field names appended to "
        "lambdas/emails/sunday_what_changed.py in a COMMENT only."
    ),
    "observed": (
        "2026-11-29, #6401 lane. BASELINE 2 passed. M1 1 failed (test_every_food_day_reader_goes_through_the_one_definition, "
        "naming lambdas/emails/sunday_what_changed.py: reads ['total_calories_kcal'] without health.nutrition_logging). M2 1 "
        "failed (the same test, naming lambdas/emails/monthly_digest_render.py: reads a raw completeness mark "
        "['partial_at_export']). M3 1 failed (the same test, naming lambdas/emails/monthly_digest_lambda.py: reads both totals "
        "without health.nutrition_logging). M4 2 passed, as designed (a comment is not a read). REVERTED 2 passed. A first, "
        "weaker form of M3 SURVIVED and is recorded: renaming only the module alias (`nutrition_logging` -> `nl_removed`) left "
        "a call spelled `.complete_logs(` in the file, and the guard reads that name as use of the shared rule."
    ),
    "scope": (
        "Every .py file under lambdas/ and mcp/, read as tokens: the exact string literals 'partial_at_export', "
        "'entries_count', 'total_calories_kcal', 'total_protein_g' and the identifier names. NOT SEEN: a module that names "
        "the shared definition and ignores it; a function merely NAMED like one of the shared functions (the recorded "
        "survivor); a completeness rule written in numbers on values another module handed over; a field name that arrives "
        "as data (generic metric series); anything outside lambdas/ and mcp/."
    ),
    "proved_on": "2026-11-29",
}

# #6408 — structured predictions, method 2, built dark: the switch is off and nothing schedules the round; a filed row
# and a resolved row cannot be overwritten; a reply is filed whole or not at all; method 1 grading is unchanged and
# never reads the method 2 partition; an open blinded row reaches the owner only through owner_view.
STRUCTURAL_HAND_PROOFS["structural::test_structured_predictions_6408.py"] = {
    "gate_name": "test_structured_predictions_6408.py",
    "command": "python3 -m pytest tests/test_structured_predictions_6408.py -q -p no:cacheprovider   # baseline 52 passed, 1 skipped",
    "mutation": (
        "Thirty-four plants in the REAL tracked files, ONE AT A TIME, each restored from a pre-mutation copy. M1 a line "
        "naming the method 2 partition appended to mcp/tools_coach_intelligence.py; M2 ROUND_LIVE = True; M3 the partition "
        "added to coach_prediction_evaluator._fetch_predictions' list; M4 structured_round.put_new's ConditionExpression "
        "removed; M5 structured_resolver.write_resolution's `#s = :open` condition removed; M6 the weight question's "
        "`blinded` set False; M7 owner_view made to return every row unchanged; M8 _evaluate_all forced to "
        "beats_null=True; M9 validate_answers' 'not answered' findings removed; M10 resolve_row's wait-until-void_from "
        "branch disabled; M11 the partition branch removed from PublicationTable.query; M12 `answer` added to "
        "PUBLIC_SEALED_FIELDS; M13 the resolver's nutrition wait removed; M14 the nonce and commitment removed from "
        "question_row; M15 the daily questions re-classed `none`; M16 PUBLIC_LIVE = True; M17 build_questions' nutrition "
        "readiness check removed; M18 a line naming the partition appended to operational/public_archive.py; M19 the "
        "owner_rows branch removed from mcp/tools_data._get_latest; M20 MIN_ROUNDS_FOR_REPORT = 1; M21 is_sealed "
        "weakened to `blinded and status == open`; M22 the resolver's source-availability branch removed; M23 "
        "complete_food_days made to keep partial days; M24 build_questions made to require only the designated "
        "reference; M25 scored_rows' shakedown test removed; M26 family_pairs' segment test removed; M27 skill's "
        "zero-loss floor weakened to `ref < 0`; M28 allowance_spent made to return False; M29 partition_classified made "
        "to accept any class; M30 site_api_structured._view made to return a stored row raw; M31 the structured term "
        "removed from emit_grading_liveness's reset; M32 zero_change's centring removed; M33 the commitment's "
        "four-decimal number form removed; M34 source_reporting made to accept any recorded success."
    ),
    "observed": (
        "2026-11-29, #6408 lane, third pass (after the owner's second review). BASELINE 49 passed. Failed tests per plant: "
        "M1 1, M2 2, M3 1, M4 1, M5 1, M6 5, M7 4, M8 1 (the method 1 golden), M9 2, M10 3, M11 1, M12 5, M13 1, M14 6, "
        "M15 1, M16 3, M17 1, M18 2, M19 1, M20 1, M21 1, M22 1, M23 1, M24 1, M25 2, M26 1, M27 2, M28 1, M29 1, M30 2, "
        "M31 1, M32 1, M33 1, M34 1. Every plant redded the suite. REVERTED 49 passed. Earlier passes the same day: "
        "eleven plants (ten redded; one SURVIVED, a redundant `d <= as_of` filter in structured_references.usable, "
        "recorded and still redundant), then twenty (all redded). Second pass the same day, after the owner's three "
        "observations (the file then 52 passed, 1 skipped): M35 the create-only round claim before the model call "
        "disabled in structured_round.run -> 1 failed (the interleaved second run called the model); M36 "
        "structured_resolver.source_reporting compares the UTC date of last_success_ts again -> 1 failed (03:00 UTC is "
        "the window's last Pacific evening); M37 structured_scoring.resample_rounds no longer truncates the final block "
        "-> 1 failed (an odd sample resampled one round too many); M38 the stampless-row probe removed from "
        "structured_round.nutrition_ready -> 1 failed. Each restored; REVERTED 52 passed, 1 skipped."
    ),
    "scope": (
        "The method 2 modules under lambdas/coach/structured_*.py, lambdas/common/structured_prediction_policy.py and "
        "lambdas/web/site_api_structured.py, the evaluator's hand-off and gauge, the Site API's read door, "
        "mcp/tools_data.get_latest, and the set of files under lambdas/, mcp/, scripts/, deploy/, qa/, www/, site/, "
        ".github/, cdk/ and config/ that name the partition. NOT SEEN: a reader that builds the partition key from "
        "runtime values without naming the source (only get_latest is known to), the two owner-only whole-table exports "
        "(not gated, by the owner's decision), the real nutrition complete-day rule (PR #6406 is not on this base: a "
        "stand-in complete_logs is used here; once it is, the readiness test asserts the real rule excludes a stampless row), and the live table (nothing is filed while the switch is off)."
    ),
    "proved_on": "2026-11-29",
}

# #6497 — the form-video library verifier: the only way a URL enters config/form_video_library.json (YouTube oEmbed: the
# video exists, its channel is on the approved allowlist, its title contains the entry's title_match; exit 1 on any miss).
GUARD_PROOFS["guard::scripts/verify_form_video_library.py"] = {
    "gate_name": "scripts/verify_form_video_library.py",
    "command": "python3 -m pytest tests/test_form_email_v2_6497.py -q -k verifier -p no:warnings   # baseline 2 passed",
    "mutation": (
        "Four plants in the real tracked file, ONE AT A TIME, each restored from a byte copy (md5 9f7e726e… before and "
        "after): V1 the author_url (channel) check → `if False and …`; V2 the title_match check → `if False and …`; V3 the "
        "allowlist check → `if False and …`; V4 main's `return 1 if bad else 0` → `return 0`."
    ),
    "observed": (
        "2026-12-01, the #6497 lane. V1 1 failed / 1 passed; V2 1 failed / 1 passed; V3 1 failed / 1 passed; V4 1 failed / "
        "1 passed. RESTORED 2 passed. LIVE read-only run against YouTube oEmbed: 45 PASS, 0 failure(s)."
    ),
    "scope": (
        "Each library video's oEmbed record against its stored channel_url (on the allowlist) and title_match, and the exit "
        "code. NOT SEEN: whether the video's content is good coaching (a human chose each entry), and videos that change "
        "after verified_on (re-run the script to re-check)."
    ),
    "proved_on": "2026-12-01",
}

# #6395 — section 9 condition 3 verified before PUBLIC_LIVE: the read-only pre-publication check of the sealed answers.
GUARD_PROOFS["guard::scripts/verify_structured_prepublication.py"] = {
    "gate_name": "scripts/verify_structured_prepublication.py",
    "command": "python3 -m pytest tests/test_structured_prepublication_6395.py -q -p no:warnings   # baseline 5 passed",
    "mutation": (
        "Five plants in the real tracked file, ONE AT A TIME, each restored from a byte copy (md5 d7b9b346… before and "
        "after): V1 the sealed-leak check -> `if k in view and False`; V2 `verify_commitment` skipped -> `if False and …`; "
        "V3 the switch not restored after the call (`POL.PUBLIC_LIVE = was` -> `pass`); V4 the capture comparison -> "
        '`if False:`; V5 main\'s violation exit (`if res["violations"]:` -> `if False:`).'
    ),
    "observed": (
        "2026-12-13, the #6395 launch-plan lane. V1-V4 each 1 failed / 4 passed; V5 1 failed / 4 passed after the "
        "exit-code assert was added (it first survived, 5 passed, which is why that assert exists). RESTORED 5 passed. LIVE "
        "read-only run: questions stored 19, sealed 3, released 0, violations 0, exit 0; --require-release exit 3."
    ),
    "scope": (
        "The method 2 public payload built in-process with PUBLIC_LIVE on, through the Site API's calibration route and the "
        "static exporter's reader, against the stored rows: sealed answers absent with their filed commitment, released "
        "answers reproducing their commitment and equal to the stored answer and to an earlier capture. NOT SEEN: the "
        "deployed bundle, the deployed role's read, CloudFront's copy and the built pages (only the real flip shows those)."
    ),
    "proved_on": "2026-12-13",
}

# #6484 — the Sunday check-in: the owner-only import sweep of lambdas/web + lambdas/emails, the first-match rules, the
# C3 pace guard, the two-Sunday 'behind', the two-lever cap and the dead-man's place in the calibration block.
STRUCTURAL_HAND_PROOFS["structural::test_weekly_checkin_6484.py"] = {
    "gate_name": "test_weekly_checkin_6484.py",
    "command": "python3 -m pytest tests/test_weekly_checkin_6484.py -q -p no:cacheprovider   # baseline 65 passed",
    "mutation": (
        "Six plants, ONE AT A TIME, each restored from a pre-mutation copy with its md5 read before and after "
        "(lambdas/training/weekly_checkin.py 0fbd56d3…, lambdas/training/calibration_cadence.py 78dbc218…, byte-identical): "
        "M1 an untracked lambdas/emails/_census_probe_6484.py carrying `from training import weekly_checkin`; M2 the C3 "
        "pace guard removed in weekly_checkin.lean_levers (`elif effect > excess:` -> `elif False:`); M3 'behind' on one "
        "Sunday (`below_before + 1 >= need` -> `>= 1`); M4 the lever cap removed from ladder_levers and from evaluate; M5 "
        "the weekly_checkin dead-man row dropped from calibration_cadence.read; M6 eat-to-the-floor bound to every day "
        '(`"days": "lifting"` -> `"all"`).'
    ),
    "observed": (
        "2026-11-30, #6484 lane. BASELINE 65 passed. M1 1 failed (test_no_published_surface_imports_the_check_in). M2 3 "
        "failed (the withheld-guard test, the guard-boundary test, the anchors-at-an-in-band-pace test). M3 1 failed "
        "(test_behind_needs_two_consecutive_sundays). M4 3 failed (the ladder test, the <= 2 levers sweep, the answer test). "
        "M5 1 failed (test_the_dead_man_rides_the_calibration_block_and_the_alert_path). M6 1 failed (the lifting-days "
        "eat-to-floor test). REVERTED 65 passed."
    ),
    "scope": (
        "lambdas/web/ and lambdas/emails/ on disk (os.walk, every .py): a line-anchored import of weekly_checkin, "
        "weekly_checkin_store, weekly_checkin_leg or tools_weekly_checkin; the pure rules over fixtures; the store over a fake "
        "table; the calibration block's source. NOT SEEN: a published module handed a check-in row as an argument by an "
        "unswept caller (the coach-context assembly is a sanctioned owner-only reader), a dynamic import by string, a "
        "variable-built pk, the live table, and whether the Saturday run actually fires (the dead-man's job)."
    ),
    "proved_on": "2026-11-30",
}

# #6532 — the podcast TTS migration off the Gemini 2.5 Flash TTS preview (Google shuts it down 2026-12-18). A structural gate
# by its os.walk sweeps of lambdas/, config/, deploy/, scripts/, cdk/, mcp/, qa/ and .github/ for the retiring model id and
# for any second module reaching the Gemini API (owner ruling 2026-12-10: migrate, not retire).
STRUCTURAL_HAND_PROOFS["structural::test_gemini_tts_38_request_6532.py"] = {
    "gate_name": "test_gemini_tts_38_request_6532.py",
    "command": "python3 -m pytest tests/test_gemini_tts_38_request_6532.py -q -p no:cacheprovider   # baseline 6 passed",
    "mutation": (
        "Four plants, ONE AT A TIME, each restored from a scratch copy with its md5 read before and after (byte-identical; "
        "`git status` showed only the test file modified afterwards): M1 the MODEL default in lambdas/ai/gemini_tts.py set "
        "back to the retiring preview id; M2 a module-level dict carrying GEMINI_TTS_MODEL set to the retiring id appended to "
        "cdk/stacks/email_stack.py (the env-override shape); M3 a `URL = ...` assignment of a Gemini generateContent endpoint "
        "appended to scripts/panel_recut.py (a second call site bypassing the module); M4 the sweep root 'lambdas' misspelt "
        "in the test's own _SWEEP_ROOTS (the blind-sweep shape)."
    ),
    "observed": (
        "2026-12-10, #6532 lane. BASELINE 6 passed. M1 2 failed (test_the_default_model_is_not_a_retiring_preview, "
        "test_no_call_site_names_the_retiring_tts_model). M2 1 failed (test_no_call_site_names_the_retiring_tts_model). M3 1 "
        "failed (test_gemini_tts_is_the_one_module_that_reaches_the_gemini_api). M4 2 failed (the population-floor test and "
        "the one-module test). REVERTED 6 passed."
    ),
    "scope": (
        "Text of every .py/.json/.sh/.yml/.yaml/.ts/.js/.toml/.txt/.cfg/.ini/.command/.map file under the eight roots, "
        "comments included, skipping cdk synth staging, node_modules and caches. NOT SEEN: a model id assembled at run time "
        "from parts; a GEMINI_TTS_MODEL set on a live function outside CDK (console or CLI); docs/ and tests/ (history and "
        "this file's own literal); whether the new model renders a production episode (the issue's live proof)."
    ),
    "proved_on": "2026-12-10",
}

# #5576 — the hand-edited config/training_phases.json retired; the training phase has ONE source (the weekly evaluator's
# PHASE#STATE row) and ONE read (routine_title.read_phase_state_row behind current_phase). A structural gate by its
# os.walk sweeps of lambdas/, mcp/, deploy/, scripts/, cdk/, qa/, www/src/ and site/assets/.
STRUCTURAL_HAND_PROOFS["structural::test_training_phases_retired_5576.py"] = {
    "gate_name": "test_training_phases_retired_5576.py",
    "command": "python3 -m pytest tests/test_training_phases_retired_5576.py -q -p no:cacheprovider   # baseline 5 passed",
    "mutation": (
        "Four plants, ONE AT A TIME, each restored from a scratch copy with its md5 read before and after (byte-identical): "
        "M1 the retired phase file re-committed under config/ from origin/main; M2 a module-level string naming "
        "the retired file's config/ key appended to lambdas/web/site_api_data.py; M3 a `_K = pe.SK_STATE` line appended to "
        "mcp/phase_evaluator_leg.py (a second STATE read outside the one accessor); M4 a comment naming "
        "the retired file's config/ key appended to www/src/lib/day.js."
    ),
    "observed": (
        "2026-12-11, #5576 lane. BASELINE 5 passed. M1 1 failed (test_the_repo_copy_is_gone). M2 1 failed "
        "(test_no_shipped_code_reads_the_retired_file). M3 1 failed (test_the_state_key_is_read_in_one_place). M4 1 failed "
        "(test_no_shipped_code_reads_the_retired_file). REVERTED 5 passed."
    ),
    "scope": (
        "Every .py under lambdas/ mcp/ deploy/ scripts/ cdk/ qa/ (AST: non-docstring string literals naming the file; "
        "SK_STATE names and the exact 'PHASE#STATE' literal outside the evaluator and routine_title, lambdas/ and mcp/ "
        "only); the text of .js/.mjs/.ts/.astro/.html/.json under www/src/ and site/assets/; config/ on disk. NOT SEEN: "
        "the S3 object itself (delete-denied, kept, unread); a key assembled at run time from parts; docs/ and tests/ "
        "(history, and the tombstone scanner's job); a reader outside this repo."
    ),
    "proved_on": "2026-12-11",
}

# #5513 (g) — the MCP warmer and server roles each hold exactly the secrets their code reads (owner ruling 2026-12-13):
# the warmer has no mcp-api-key, the server has no habitify. A structural gate by its rglob sweep of mcp/ for readers.
STRUCTURAL_HAND_PROOFS["structural::test_mcp_warmer_secret_swap_5513.py"] = {
    "gate_name": "test_mcp_warmer_secret_swap_5513.py",
    "command": "python3 -m pytest tests/test_mcp_warmer_secret_swap_5513.py -q -p no:cacheprovider   # baseline 4 passed",
    "mutation": (
        "Seven plants, ONE AT A TIME on the committed lane tree, each restored with git checkout (md5 read before and after): "
        "M1 the flag inverted inside role_policies_serve.mcp_server() (both conditions `if not serves_requests`); M2 the "
        "warmer call site's `serves_requests=False` dropped in cdk/stacks/mcp_stack.py; M3 the two call sites swapped; M4 "
        "the todoist grant back to the `name*` prefix form; M5 a function calling mcp.core.get_api_key appended to "
        "mcp/warmer.py; M6 a function calling titration_leg.run appended to mcp/tools_weekly_checkin.py; M7 a module "
        "constant naming the habitify secret appended to mcp/tools_habits.py."
    ),
    "observed": (
        "2026-12-13, #5513 (g) lane. BASELINE 4 passed. M1 2 failed (the CALL SITE leg and the synthesized TEMPLATE leg). "
        "M2 2 failed (same two). M3 2 failed (same two). M4 2 failed (same two). M5 1 failed "
        "(test_only_the_transport_auth_reads_the_mcp_api_key). M6 1 failed and M7 1 failed "
        "(test_only_the_warmer_only_titration_leg_reads_habitify). REVERTED 4 passed."
    ),
    "scope": (
        "The two create_platform_lambda sites in cdk/stacks/mcp_stack.py and the policy function they call; the "
        "synthesized LifePlatformMcp template where aws-cdk-lib imports (skips, loudly, where it does not — the CALL SITE "
        "leg is then the gate); every .py under mcp/ plus mcp_server.py (AST). NOT SEEN: a key or secret id assembled "
        "at run time from parts; a reader under lambdas/ reached through a path this AST walk does not follow; the live "
        "role (the deploy read-back with simulate-principal-policy is the issue's live proof)."
    ),
    "proved_on": "2026-12-13",
}

# #6747 — the consolidated monitoring audit (report-only) and its monitoring profile. Every plant below was made ONE AT A TIME in the
# real file, its command run, and the file restored from memory with its md5 checked against the pre-mutation value.
GUARD_PROOFS["guard::lambdas/operational/monitoring_audit.py"] = {
    "gate_name": "lambdas/operational/monitoring_audit.py",
    "command": (
        "python3 -m pytest tests/test_monitoring_audit_6747.py tests/test_monitoring_audit_heartbeat_6747.py "
        "tests/test_monitoring_audit_compare_6747.py tests/test_monitoring_audit_windows_6747.py -q -p no:cacheprovider   # baseline 95 passed"
    ),
    "mutation": (
        "M1 a condition with no datapoint reads `pass`; M2 a PartialData series accepted; M3 `paused` no longer outranks a breaching "
        "series; M4 a synthetic request naming an unaudited condition accepted; M5 a synthetic run writes the heartbeat metric; M6 the "
        "heartbeat metric printed before the audit does its work; M7 only the window ending at the run is evaluated; M8 percentiles and "
        "expressions read at one phase; M9 no reach back; M11 RunCompleted is 1 whatever was unreadable; M12 a standing critical "
        "failure counts as new; M13 an unreadable earlier report is taken for a first run; M14 reach back joins two stretches; M15 a stretch "
        "older than the previous run is dropped although that run did not list it; M16 a condition unreadable twice in a row stays "
        "inside the allowance."
    ),
    "observed": (
        "2027-01-01. M1, M2, M4, M13, M16 1 failed each; M3, M5, M15 2 each; M6, M9, M11 3 each; M8 5; M12, M14 6 each; M7 18. M12 and "
        "M14 include test_every_real_transition_is_announced_exactly_once. M9, M12, M14-M16 were run without the heartbeat file, the "
        "others before the last rule change. RESTORED 95 passed."
    ),
    "scope": (
        "The rule, pause, no-data and report code over fake AWS clients, and a model of CloudWatch's alarm arithmetic replayed over the "
        "metrics the real entry point prints. NOT SEEN: CloudWatch itself; agreement with the live alarms is what the daily comparison measures."
    ),
    "proved_on": "2027-01-01",
}
GUARD_PROOFS["guard::lambdas/operational/monitoring_audit_registry.py"] = {
    "gate_name": "lambdas/operational/monitoring_audit_registry.py",
    "command": "python3 -m pytest tests/test_monitoring_audit_registry_6747.py -q -p no:cacheprovider   # baseline 24 passed",
    "mutation": (
        "M1 validate_profile() accepts an unknown profile; M2 omitted_alarms() omits under `full`; M3 one urgent-routed alarm marked "
        "ROUTINE; M4 one REPLACED row deleted; M5 deploy/alarm_discovery.py keeps an unbuilt alarm in the inventory; M6 it leaves one out "
        "although its context setting is on."
    ),
    "observed": "2027-01-01. M1-M6 1 failed each, each in the test named for that rule. RESTORED, all passed.",
    "scope": "The registry against the alarms the stacks declare (AST), the model's routing and the generated conditions file; not the live alarms.",
    "proved_on": "2027-01-01",
}
GUARD_PROOFS["guard::deploy/check_monitoring_profile.py"] = {
    "gate_name": "deploy/check_monitoring_profile.py",
    "command": "python3 -m pytest tests/test_monitoring_profile_synth_6747.py -q -p no:cacheprovider   # baseline 18 passed",
    "mutation": (
        "M1 changed_alarms() skips every alarm; M2 dangling_references() records nothing for a resource; M3 removed_resources() always "
        "empty; M4 an unresolvable metric dimension is stringified instead of refused."
    ),
    "observed": "2027-01-01. M1 3 failed, M2 1 failed, M3 3 failed, M4 1 failed. RESTORED 18 passed.",
    "scope": "The pure comparison functions on fixture templates. The real synthesized trees are the CI step's proof below.",
    "proved_on": "2027-01-01",
}
CI_PROOFS["ci::monitoring-profile.yml::profile::3"] = {
    "gate_name": "profile / Monitoring profile synth contract",
    "command": "python3 deploy/check_monitoring_profile.py   # the step's own run line, unpiped; real aws-cdk-lib synths; baseline exit 0",
    "mutation": (
        "M1 an audited alarm's threshold changed in cdk/stacks/monitoring_stack.py (life-platform-dlq-consumer-errors 1 -> 2); M2 the "
        "heartbeat in cdk/stacks/monitoring_profile.py pointed at the function's native Invocations; M3 apply_monitoring_profile() drops "
        "one alarm under `full`; M4 the `audit` profile allowed without the audit being built."
    ),
    "observed": (
        "2027-01-01. Exit 1 each. M1, M2: `monitoring_audit_specs.json is stale against the synthesized templates`. M3: `shadow+full: "
        "existing alarm hevy-restamp-errors: absent`. M4: `audit alone: synthesized`. RESTORED exit 0."
    ),
    "scope": (
        "NOT SEEN: a NEW alarm added to a stack (it is a kept alarm by default, and a plant of one exits 0 by design); the live account. "
        "The workflow's path filter is held by tests/test_monitoring_profile_synth_6747.py."
    ),
    "proved_on": "2027-01-01",
}

# #6683 — the apple_health percent-scale contract: `deploy/normalise_apple_health_pct_6683.SCALE_RULES` names how each
# `*_pct` field's fraction-scaled rows are recognised. Each entry is a gate: deleting it leaves the field unclassified,
# which the writer pin (every `*_pct` field the HAE webhook can write needs a rule) and/or the plan/check tests catch.
# Each entry's line was deleted ONE AT A TIME from the REAL tracked file, the test file run, and the file restored from a
# pre-mutation copy (`git diff --stat` empty afterwards). Baseline and REVERTED: 27 passed.
_SCALE_RULES_6683_OBSERVED = {
    "spo2_pct": "7 failed (test_plan_row, test_ambiguous_values_are_reported_never_written, test_check_fails_before_and_passes_after, ...)",
    "spo2_pct_apple": "6 failed (test_hae_stores_percent_quantities_unscaled, test_every_pct_field_the_webhook_writes_has_a_scale_rule, ...)",
    "body_fat_pct": "5 failed (test_plan_row, test_check_fails_before_and_passes_after, test_dry_run_writes_nothing_and_reports_counts, ...)",
    "walking_steadiness_pct": "6 failed (test_hae_stores_percent_quantities_unscaled, test_every_pct_field_the_webhook_writes_has_a_scale_rule, ...)",
    "walking_double_support_pct": "9 failed (test_hae_stores_percent_quantities_unscaled, test_every_pct_field_the_webhook_writes_has_a_scale_rule, ...)",
    "walking_asymmetry_pct": "7 failed (test_hae_stores_percent_quantities_unscaled, test_every_pct_field_the_webhook_writes_has_a_scale_rule, ...)",
    "blood_glucose_time_in_range_pct": "4 failed (test_every_pct_field_the_webhook_writes_has_a_scale_rule, test_check_mode_exit_codes, ...)",
    "blood_glucose_time_in_optimal_pct": "1 failed (test_every_pct_field_the_webhook_writes_has_a_scale_rule)",
    "blood_glucose_time_below_70_pct": "1 failed (test_every_pct_field_the_webhook_writes_has_a_scale_rule)",
    "blood_glucose_time_above_140_pct": "4 failed (test_every_pct_field_the_webhook_writes_has_a_scale_rule, test_check_mode_exit_codes, ...)",
}
REGISTRY_PROOFS.update(
    {
        f"registry::deploy/normalise_apple_health_pct_6683.py::SCALE_RULES::{field}": {
            "gate_name": f"SCALE_RULES[{field}]",
            "command": "python3 -m pytest tests/test_apple_health_pct_scale_6683.py -q -p no:cacheprovider   # baseline 27 passed",
            "mutation": (
                f"The `{field}` line deleted from SCALE_RULES in the REAL tracked file (deploy/normalise_apple_health_pct_6683.py), "
                "restored from a pre-mutation copy afterwards."
            ),
            "observed": f"MUTATED: {observed}. REVERTED: 27 passed. Watched 2026-12-15.",
            "scope": (
                "The webhook leg sees every `*_pct` field HAE's METRIC_MAP targets plus the CGM day's computed fields; the plan "
                "and check legs see synthetic rows. NOT SEEN: a `*_pct` field a future non-HAE writer adds to the partition "
                "(the script's --check names it as unclassified, but only when someone runs it); the live partition itself."
            ),
            "proved_on": "2026-12-15",
        }
        for field, observed in _SCALE_RULES_6683_OBSERVED.items()
    }
)

# #6748 — Core never reads the operating profile: only listed files (and the handlers of catalogued AI jobs) import the
# reader or name its parameter, Core paths never do, and a Core handler with no model call has no call path into it.
STRUCTURAL_HAND_PROOFS["structural::test_core_profile_independence.py"] = {
    "gate_name": "test_core_profile_independence.py",
    "command": "python3 -m pytest tests/test_core_profile_independence.py -q -p no:cacheprovider   # baseline 5 passed",
    "mutation": (
        "Two plants in REAL tracked files, ONE AT A TIME, each restored from a pre-mutation copy: a function appended that "
        "lazily imports `ai.operating_profile` and calls `allowed` — M1 in lambdas/ingestion/whoop_lambda.py (a Core "
        "ingestion handler), M2 in lambdas/emails/evening_nudge_lambda.py (a module that is neither Core nor a listed reader)."
    ),
    "observed": (
        "2027-01-01, #6748 lane. BASELINE 4 passed (5 after the planted-tree case was added). M1 2 failed (the sweep names "
        "['lambdas/ingestion/whoop_lambda.py'] as a Core reader; the call-graph rule names whoop-data-ingestion). M2 1 failed "
        "(names ['lambdas/emails/evening_nudge_lambda.py'] as an unlisted reader). REVERTED passed, tree clean. The call-path "
        "rule was NOT reached on its own in the real tree: two further plants, a reader call inside "
        "coach.narrative_cadence.is_narrative_day and at ai.budget_guard module scope (both listed readers), left the file "
        "green because no Core handler without a model call reaches either. That rule alone is proven on a planted tree "
        "inside the test file."
    ),
    "scope": (
        "Static imports of the reader (module-level, in-function, relative, and a literal importlib name) and string "
        "constants naming the parameter, across lambdas/ mcp/ scripts/ deploy/ qa/ cdk/; call paths from every deployed Core "
        "handler on the import-scoped call graph. NOT SEEN: an import through a computed name, a read of the parameter by a "
        "name assembled at runtime, a reader outside those six roots, and a Core module handed a resolved mode as data."
    ),
    "proved_on": "2027-01-01",
}

# #6748 — a coach-narrative mode is reversible: no mode arms the one-way stop, and nothing deployed imports its close-out.
STRUCTURAL_HAND_PROOFS["structural::test_operating_profile_never_retires.py"] = {
    "gate_name": "test_operating_profile_never_retires.py",
    "command": "python3 -m pytest tests/test_operating_profile_never_retires.py -q -p no:cacheprovider   # baseline 2 passed",
    "mutation": (
        "Two plants in REAL tracked files, ONE AT A TIME, each restored from a pre-mutation copy: M1 a function appended to "
        "lambdas/emails/evening_nudge_lambda.py that lazily imports `close_coach_asks_6395`; M2 "
        "`coach.narrative_stop.repointed` also answering True on a day the operating profile pauses."
    ),
    "observed": (
        "2027-01-01, #6748 lane. BASELINE 2 passed. M1 1 failed, 1 passed (names ['lambdas/emails/evening_nudge_lambda.py']). "
        "M2 1 failed, 1 passed (repointed() True under a paused mode). REVERTED 2 passed."
    ),
    "scope": (
        "Static imports of the close-out in lambdas/ mcp/ scripts/, in any import form; the three predicates and the "
        "close-out's own refusal under every mode, the scheduled master off and all AI off. NOT SEEN: an import through a "
        "computed name, a subprocess call of the script, and deploy/, where the script itself lives."
    ),
    "proved_on": "2027-01-01",
}
