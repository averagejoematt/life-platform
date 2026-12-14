# Remediation Taxonomy — retired with the remediation agent

> **Status:** superseded — retired 2026-12-13 (#6654) with the agent · **Owner:** Matthew · **Verified:** 2026-12-13

This page was the rubric the self-healing remediation agent used to sort each signal into
four buckets (A safe-class template, B fix-via-PR, C needs-human, D stale). The agent, its
workflow and its urgent-alarm dispatcher were **retired on 2026-12-13** by owner direction
(ADR-129 amendment of that date, `docs/DECISIONS.md`); it had been OFF since 2026-10-11 and
no PR it wrote was ever merged. Important alarms now reach the owner through the daily alert
email and the paging alarms (`docs/MONITORING.md`). The bucket rubric is history: read it in
git (`git log -- docs/REMEDIATION_TAXONOMY.md`). Reviving any automatic triage, `shadow` mode
or automatic PR generation needs a new, explicit owner approval and a new ADR.

Two procedures that outlive the agent stay here, because a human (or a session) still follows
them.

---

## Infra drift signals — `orphan_functions` triage is REGION-AWARE (#1228)

The weekly **drift sentinel** (`deploy/drift_sentinel.py::check_orphan_functions`)
flags a Lambda as an orphan when it's live in `REGION` (us-west-2) but isn't a
`AWS::Lambda::Function` resource of any **region-local** CloudFormation stack — it
already scopes the comparison to one region on both sides (see the `STACKS`
mapping: every stack deploys to us-west-2 except `LifePlatformWeb`, which is
us-east-1 for CloudFront, and `LifePlatformBackup`, the raw/ replica in us-east-2
— the `STACKS` mapping is authoritative, not this list). The finding under `checks.orphan_functions` in `drift-log/latest.json`
is **already region-scoped** — it is a real live-in-us-west-2 orphan by construction.

**#1228 incident:** a us-west-2 orphan twin of `email-subscriber` (the managed copy
runs in **us-east-1**, defined in `web_stack.py` / `LifePlatformWeb`) was dismissed
as `"FALSE POSITIVE — defined in web_stack.py"` — true that the name is defined
there, but that stack deploys to a **different region** than where the sentinel
found the live orphan. The dismissal never checked which region the defining
stack targets, so the sentinel's one real catch was triaged away.

**Hard rule:** when a sentinel record's `checks.orphan_functions.orphans` names a
function, finding that name **anywhere** in `cdk/stacks/*.py` (e.g. via `grep`)
is NOT sufficient grounds to dismiss it as a false positive. Before
dismissing:
1. Identify which stack's `create_platform_lambda(...)` call defines that
   function name.
2. Look up that stack's deploy region in the `STACKS` mapping at the top of
   `deploy/drift_sentinel.py` (or the stack's own region config in `cdk/app.py`).
3. **Only if that region matches the orphan signal's region (us-west-2 for
   every `orphan_functions` signal today) is "defined in code" grounds to
   dismiss it.** A function defined in a stack that deploys to a **different
   region** is not evidence of anything — it means nothing governs the live
   orphan you found, and it stays a genuine drift instance.
4. If the defining stack's region doesn't match, or no stack (in ANY region)
   defines the function at all, it is a real finding for the owner — name the
   live region, the defining stack (if any) and ITS region, and recommend the
   deletion path (`docs/MANAGED_WHERE_LEDGER.md` recovery runbook style, or
   `deploy/cloudwatch_retire_orphans.sh` pattern for the paired alarm). **Never**
   dismiss on a cross-region "false positive" call — a stack existing
   somewhere in the repo is not the same claim as "this stack governs the
   live resource I found."

---

## Grade corrections — the correction ledger (#5533, owner requirement B 2026-10-31)

A coach prediction's grade is a published claim about a coach's record, so a change to the
grader's RULES that changes a grade is a remediation class of its own — never a template
shortcut, never a silent rewrite, never a hand edit of the row:

- **The fix lands in the grader** (`lambdas/coach/coach_prediction_evaluator.py` and its
  helpers — `grading_quality.py`, `prediction_point_grader.py`, `prediction_direction_window.py`)
  with a failing-then-passing test per rule. From that point every newly graded row carries
  `quality_flags` and `evaluator_version` (SCHEMA.md, PREDICTION# row).
- **Rows already graded under the old rule are re-graded by the fixed grader itself**, through
  `deploy/regrade_predictions.py` — dry-run by default; the dry-run table (per coach,
  before/after confirmed/refuted/pending/expired, headline K of N delta) is posted on the issue
  and read by the owner BEFORE `--apply`. `--apply` is a DynamoDB write — an owner/driver act.
- **Every changed grade keeps its history** (`lambdas/coach/grade_corrections.py`): a
  `CORRECTION#<prediction_id>#<ts>` ledger row written FIRST, then `corrections[]` appended and
  `original_grade` snapshotted once on the prediction row, and only then the corrected
  `status/outcome/outcome_date/outcome_notes` — conditional on the status the plan read. One
  `CORRECTION#SUMMARY#<ts>` row records the run's aggregate impact.
- **Aggregates read the corrected grade** — the K of N record (`coach_record`), the Brier pairs
  (`calibration_core`) and the "nothing changes" comparison (`coach_baseline`) all read
  `status`. Deliberately NOT rewritten: the `CONFIDENCE#` Beta posterior and the `LEARNING#`
  row the first grade wrote (the same residual #4617/#4618 carried); the served record is
  counted from `PREDICTION#` rows only (#4220).

The grader fix is a PR a human merges; the `--apply` is the operational
step after it, never run from a lane.
