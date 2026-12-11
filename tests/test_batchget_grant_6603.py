"""#6603 — a Lambda whose code reaches `routine_repo.current_items` must hold `dynamodb:BatchGetItem` on the table.

PR #6602 (#5813) moved the routine-pointer reads from one GetItem apiece to one BatchGetItem per 100 ids
(`training.routine_repo.current_items`, reached through `list_by_date_range`, `stale_draft_census`, `off_script.load_failsoft`
...). IAM treats `BatchGetItem` as its own action, so every role that only held `GetItem` was denied the moment it
first ran the new read: qa-smoke and hevy-restamp on 2026-12-11, and the `swallowed-permission-denial` alarm with them.

This is the grant-lockstep shape (`tests/grant_enumeration.py`): the CONSUMERS are derived from the real code (an
import-scoped call graph from each wired entry module to `routine_repo.current_items`), the GRANTS from the real
`role_policies_*` statements, and the assertion is pairwise. A role built by `create_platform_lambda` with no
`custom_policies` gets BatchGetItem from the helper's baseline; a `custom_policies` role gets exactly what its policy
functions say, so every one of its table statements that grants GetItem must grant BatchGetItem too (same resource, same
conditions — the action is added to the statement, never a second wider one).
"""

# premerge-gate: #6603: reads cdk/stacks/role_policies_* and walks the lambdas/ call graph — the PR that adds a batch read (or a role) is the only moment the missing grant is a decision, after it the first live run is the AccessDenied

import glob
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import grant_enumeration as ge  # noqa: E402

BATCH = "dynamodb:BatchGetItem"
GET = "dynamodb:GetItem"
TARGET_FN = "current_items"
TARGET_MODULE = "routine_repo"

# What the incident named plus the roles the static trace found — a floor, so a derivation that silently found nothing
# cannot pass.
KNOWN_REACHERS = {
    "lambdas/operational/qa_smoke_lambda.py",
    "lambdas/operational/hevy_restamp_lambda.py",
    "lambdas/operational/hevy_routine_cron_lambda.py",
    "lambdas/ingestion/hevy_backfill_lambda.py",
    "mcp_server.py",
}


def _entry_path(source_file: str) -> str | None:
    for cand in (source_file, os.path.join("lambdas", source_file)):
        p = os.path.join(ge.REPO, cand)
        if os.path.exists(p):
            return p
    hits = glob.glob(os.path.join(ge.REPO, "lambdas", "**", os.path.basename(source_file)), recursive=True)
    return hits[0] if hits else None


def reaches_current_items(entry_path: str) -> bool:
    own = os.path.dirname(os.path.abspath(entry_path))
    roots = (own,) + tuple(ge.DEFAULT_ROOTS)
    module = ge._module_name(entry_path, roots)
    entry = ge.facts(module, roots)
    if entry is None:
        return False
    seen = {(module, s) for s in entry.scopes}
    stack = list(seen)
    while stack:
        mod, scope = stack.pop()
        mf = ge.facts(mod, roots)
        info = mf.scopes.get(scope) if mf else None
        if not info:
            continue
        for tmod, tfn in info["calls"]:
            if tfn == TARGET_FN and tmod.split(".")[-1] == TARGET_MODULE:
                return True
            for cand in ((tmod, tfn), (tmod, ge.MODULE_SCOPE)):
                if cand not in seen:
                    seen.add(cand)
                    stack.append(cand)
    return False


def reachers() -> dict:
    out = {}
    for source_file, wiring in sorted(ge.wired_lambdas().items()):
        path = _entry_path(source_file)
        if path and reaches_current_items(path):
            out[source_file] = wiring
    return out


def ddb_gaps(statements) -> list[str]:
    """Statements granting GetItem but not BatchGetItem, plus 'no BatchGetItem anywhere'. Pure: takes statements."""
    gaps, any_batch = [], False
    for stmt in statements:
        acts = {str(a) for a in ge._statement_actions(stmt)}
        any_batch |= BATCH in acts or "dynamodb:*" in acts
        if GET in acts and BATCH not in acts and "dynamodb:*" not in acts:
            gaps.append(f"sid={getattr(stmt, 'sid', None)!r} grants GetItem but not BatchGetItem")
    if not any_batch:
        gaps.append("no statement grants BatchGetItem")
    return gaps


def _statements(wiring) -> list:
    out = []
    for name in sorted(wiring.policy_fns):
        fn = ge.resolve_policy_fn(name)
        assert fn is not None, f"policy fn {name} not resolvable"
        out.extend(fn())
    return out


def test_every_role_reaching_the_batch_read_holds_batchgetitem():
    found = reachers()
    missing_floor = KNOWN_REACHERS - set(found)
    assert not missing_floor, f"the call-graph derivation no longer finds known batch readers: {sorted(missing_floor)}"
    problems = {}
    for source_file, wiring in found.items():
        if wiring.existing_role_arn or not wiring.custom_policies:
            continue  # a helper-built role carries BatchGetItem in create_platform_lambda's baseline (asserted below)
        gaps = ddb_gaps(_statements(wiring))
        if gaps:
            problems[f"{source_file} ({sorted(wiring.policy_fns)})"] = gaps
    assert not problems, (
        "these Lambdas reach routine_repo.current_items (one BatchGetItem per 100 routine pointers, #5813) but their role "
        "does not grant dynamodb:BatchGetItem — add the action to the same DynamoDB statement as GetItem:\n  "
        + "\n  ".join(f"{k}: {v}" for k, v in sorted(problems.items()))
    )


def test_helper_built_roles_carry_batchgetitem_in_both_variants():
    src = open(os.path.join(ge.REPO, "cdk", "stacks", "lambda_helpers.py"), encoding="utf-8").read()
    start = src.index("ddb_actions = (")
    block = src[start : src.index("role.add_to_policy", start)]
    assert block.count(BATCH) == 2, "both the write and the read-only create_platform_lambda DynamoDB action lists need BatchGetItem"


def test_gap_detector_fails_on_a_getitem_only_statement():
    class S:
        def __init__(self, sid, actions):
            self.sid, self.actions, self.resources = sid, actions, ["arn:table"]

    assert ddb_gaps([S("DynamoDB", [GET, "dynamodb:Query"])]) != []
    assert ddb_gaps([S("DynamoDB", [GET, BATCH])]) == []
    # a second GetItem statement (another partition's LeadingKeys carve-out) must be widened too
    assert ddb_gaps([S("A", [GET, BATCH]), S("B", [GET])]) == ["sid='B' grants GetItem but not BatchGetItem"]
