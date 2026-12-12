"""tests/test_secret_grant_exact_6350.py — a secret grant reaches the secret it names, and no sibling.

THE CLASS (#6350, the 2026-11-29 secrets blast-radius review)

`_secret_arn(name)` writes `secret:{name}*`. The `*` is there for the six random characters
Secrets Manager appends to every secret ARN, but it is a prefix match, so it also covers
every secret whose name merely STARTS with `name`:

    life-platform/hevy*        also matched  life-platform/hevy-write        (the WRITE key)
    life-platform/eightsleep*  also matched  life-platform/eightsleep-client

Both overlaps were load-bearing, and nothing named either one. The Hevy ingestion role read
the write key every day (its template-index rebuild borrowed the write client), and the
Eight Sleep role read its client credential through the prefix AND held UpdateSecret on it.
A narrowing written from the issue title alone ("the role never uses the second secret")
would have broken both functions, and both fail soft: a caught AccessDenied, a log line,
no error metric.

So this file pins three things, in both directions:

  1. THE GRANT   each of the two roles allows exactly its named (action, secret) pairs —
                 evaluated the way IAM evaluates them, against full secret ARNs.
  2. THE CODE    each handler reads exactly the secrets its role names. The Eight Sleep
                 half is an AST scan because that handler's local `_cached_secret` wrapper
                 hides its ids from the fleet sweep (`_DYNAMIC_REFERENCES` in
                 tests/test_grant_enumeration_drift.py).
  3. THE SET     no role in the fleet holds a secret pattern that matches two declared
                 secrets, apart from two dated, deliberate exceptions. A new sibling secret
                 (`life-platform/strava-admin`) reds here on the day it is declared.

Secret NAMES only. No test here reads a secret value or reaches AWS.

Run:  python3 -m pytest tests/test_secret_grant_exact_6350.py -q
"""

from __future__ import annotations

import ast
import inspect
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import grant_enumeration as ge  # noqa: E402

# #416 / ADR-117: deploy-critical lane — an IAM narrowing that drifts from the code fails soft.
pytestmark = pytest.mark.deploy_critical

REPO = ge.REPO
ARN_PREFIX = "arn:aws:secretsmanager:us-west-2:"

READ = "secretsmanager:GetSecretValue"
WRITE = "secretsmanager:UpdateSecret"
#: Every Secrets Manager verb that reads or changes a secret's value or existence. A role
#: under test may hold only the pairs in `EXPECTED`; any other verb on any secret is a finding.
VALUE_VERBS = (
    READ,
    WRITE,
    "secretsmanager:PutSecretValue",
    "secretsmanager:DeleteSecret",
    "secretsmanager:RestoreSecret",
    "secretsmanager:RotateSecret",
    "secretsmanager:BatchGetSecretValue",
)

#: Six-character suffixes to stand in for the random one. `client` and `write1` are here on
#: purpose: `eightsleep-??????` matches the STRING `eightsleep-client`, which is harmless only
#: because IAM is never asked about a secret ARN without its suffix. The matrix below would red
#: if that reasoning were wrong for a real ARN.
SUFFIXES = ("AbCdEf", "000000", "client", "write1", "zZ9yY8")

#: policy function → the complete set of (action, secret name) pairs the role may hold.
#: Evidence for each pair is the handler code; `test_the_handlers_read_exactly_what_their_role_names`
#: checks that side, so this table and the code cannot drift apart silently.
EXPECTED = {
    "ingestion_hevy_backfill": {(READ, "life-platform/hevy")},
    "ingestion_eightsleep": {
        (READ, "life-platform/eightsleep"),
        (WRITE, "life-platform/eightsleep"),
        (READ, "life-platform/eightsleep-client"),
    },
    # #5513 (c): the internet-facing HAE webhook reads its own token and nothing else — in
    # particular not life-platform/ingestion-keys, the notion/todoist/habitify/dropbox bundle it
    # read until the cutover (#6098) soaked with no fallback read.
    "ingestion_hae": {(READ, "life-platform/hae-webhook")},
}

#: Patterns allowed to match more than one declared secret. Dated; each says why.
_MULTI_SECRET_PATTERNS = {
    (
        "pipeline_health_check",
        "life-platform/*",
    ): "2026-11-29: the health check verifies every declared secret EXISTS — its population is the estate",
}


def _known_secrets() -> list[str]:
    """`KNOWN_SECRETS` from the R8-8 linter, read by AST (importing a test module re-runs its stubs)."""
    path = os.path.join(REPO, "tests", "test_iam_secrets_consistency.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "KNOWN_SECRETS" for t in node.targets):
            names = [e.value for e in node.value.elts if isinstance(e, ast.Constant) and "/" in str(e.value)]
            assert len(names) >= 20, f"KNOWN_SECRETS shrank to {len(names)} — the sibling universe has gone blind"
            return names
    raise AssertionError("KNOWN_SECRETS not found in tests/test_iam_secrets_consistency.py")


def _iam_match(pattern: str, value: str) -> bool:
    """IAM resource matching: `*` is any run of characters, `?` exactly one, all else literal and case-sensitive."""
    rx = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    return re.fullmatch(rx, value, flags=re.S) is not None


def _action_match(granted: str, action: str) -> bool:
    return _iam_match(granted.lower(), action.lower())


def _secret_statements(fn_name: str) -> list[tuple[list[str], list[str]]]:
    fn = ge.resolve_policy_fn(fn_name)
    assert fn is not None, f"role policy function {fn_name}() not found — renamed? update EXPECTED"
    out = []
    for stmt in fn():
        actions = [str(a) for a in ge._statement_actions(stmt)]
        resources = [str(r) for r in getattr(stmt, "resources", [])]
        if any(a == "*" or a.lower().startswith("secretsmanager:") for a in actions):
            out.append((actions, resources))
    return out


def _allowed(statements, action: str, arn: str) -> bool:
    return any(
        any(_action_match(a, action) for a in actions) and any(_iam_match(r, arn) for r in resources) for actions, resources in statements
    )


def _arn(name: str, suffix: str) -> str:
    return f"{ARN_PREFIX}{ge._rp.ACCT}:secret:{name}-{suffix}"


def test_each_narrowed_role_allows_exactly_its_named_secret_actions():
    """THE GRANT. Every (verb, declared secret, suffix) is allowed iff `EXPECTED` names the pair."""
    universe = sorted(set(_known_secrets()) | {name for pairs in EXPECTED.values() for _, name in pairs})
    assert {"life-platform/hevy", "life-platform/hevy-write", "life-platform/eightsleep", "life-platform/eightsleep-client"} <= set(
        universe
    )

    findings = []
    for fn_name, expected in EXPECTED.items():
        statements = _secret_statements(fn_name)
        assert statements, f"{fn_name}(): no secretsmanager statement at all — the role lost its secret"
        for name in universe:
            for verb in VALUE_VERBS:
                want = (verb, name) in expected
                for suffix in SUFFIXES:
                    got = _allowed(statements, verb, _arn(name, suffix))
                    if got != want:
                        findings.append(
                            f"{fn_name}(): {verb} on {name}-{suffix} is {'ALLOWED' if got else 'DENIED'}, expected {'allowed' if want else 'denied'}"
                        )
    assert not findings, "Secret grants differ from the named set (#6350):\n  " + "\n  ".join(sorted(set(findings))[:40])

    # The acceptance line, stated once on its own so a failure reads as the sentence in the issue.
    backfill = _secret_statements("ingestion_hevy_backfill")
    assert not any(
        _allowed(backfill, v, _arn("life-platform/hevy-write", s)) for v in VALUE_VERBS for s in SUFFIXES
    ), "the Hevy backfill role can reach the WRITE key again"
    eightsleep = _secret_statements("ingestion_eightsleep")
    assert not any(
        _allowed(eightsleep, WRITE, _arn("life-platform/eightsleep-client", s)) for s in SUFFIXES
    ), "the Eight Sleep role can rewrite its client credential — only life-platform/eightsleep is written back"


def _secret_literals(path: str) -> set[str]:
    tree = ast.parse(open(path, encoding="utf-8").read())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return {
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and id(n) not in docstrings
        and re.fullmatch(r"life-platform/[a-z0-9-]+", n.value)
    }


def test_the_handlers_read_exactly_what_their_role_names():
    """THE CODE. Each handler's reachable secret ids equal the names its role is granted to read."""
    # Hevy: the fleet sweep's own call graph (handler → every module it can reach).
    hevy_path = os.path.join(REPO, "lambdas", "ingestion", "hevy_backfill_lambda.py")
    hevy_reads = set(ge.consumer_refs(hevy_path)["secret"])
    hevy_named = {name for verb, name in EXPECTED["ingestion_hevy_backfill"] if verb == READ}
    assert hevy_reads == hevy_named, (
        f"hevy-backfill reaches {sorted(hevy_reads)} but its role names {sorted(hevy_named)}. If the handler has "
        "started importing training.hevy_write_client again (it reads life-platform/hevy-write), move the call to "
        "the read key in training.hevy_common instead of widening the role (#6350)."
    )

    # Eight Sleep: its ids pass through a local `_cached_secret(client, secret_id)` wrapper the sweep
    # cannot follow, so read the literals. Every `life-platform/<name>` string in code position is an id.
    es_path = os.path.join(REPO, "lambdas", "ingestion", "eightsleep_lambda.py")
    es_reads = _secret_literals(es_path)
    es_named = {name for verb, name in EXPECTED["ingestion_eightsleep"] if verb == READ}
    assert es_reads == es_named, f"eightsleep_lambda.py names secrets {sorted(es_reads)} but its role reads {sorted(es_named)}"

    # The one write: update_secret targets SECRET_NAME, and SECRET_NAME is the secret the role may write.
    src = open(es_path, encoding="utf-8").read()
    tree = ast.parse(src)
    writes = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("update_secret", "put_secret_value"):
            target = next((kw.value for kw in node.keywords if kw.arg == "SecretId"), None)
            writes.append(ast.unparse(target) if target is not None else "<positional>")
    assert writes == [
        "SECRET_NAME"
    ], f"eightsleep_lambda.py writes secrets via {writes} — expected exactly one update_secret(SecretId=SECRET_NAME)"
    consts = {
        t.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for t in node.targets
        if isinstance(t, ast.Name)
    }
    written = {name for verb, name in EXPECTED["ingestion_eightsleep"] if verb == WRITE}
    assert {consts.get("SECRET_NAME")} == written

    # HAE webhook (#5513 c): the token lookup lives in the auth sibling; its only secret id is the
    # SECRET_NAME default, and the handler module itself names none (the bundle fallback is gone).
    hae_dir = os.path.join(REPO, "lambdas", "ingestion")
    hae_reads = _secret_literals(os.path.join(hae_dir, "health_auto_export_auth.py"))
    hae_reads |= _secret_literals(os.path.join(hae_dir, "health_auto_export_lambda.py"))
    hae_named = {name for verb, name in EXPECTED["ingestion_hae"] if verb == READ}
    assert hae_reads == hae_named, f"the HAE webhook code names secrets {sorted(hae_reads)} but its role reads {sorted(hae_named)}"


def test_no_role_holds_a_secret_pattern_that_matches_two_declared_secrets():
    """THE SET. The two roles above were the specimens; this is every role in every policy module."""
    known = _known_secrets()
    offenders, seen_allowed, patterns_checked = [], set(), 0
    for mod in ge.POLICY_MODULES:
        for fn_name, fn in inspect.getmembers(mod, inspect.isfunction):
            if fn_name.startswith("_") or inspect.signature(fn).parameters:
                continue
            try:
                statements = fn()
            except Exception:  # noqa: BLE001 — a helper that is not a policy builder
                continue
            if not isinstance(statements, list):
                continue
            for stmt in statements:
                for res in getattr(stmt, "resources", []):
                    res = str(res)
                    if ":secret:" not in res:
                        continue
                    patterns_checked += 1
                    pattern = res.split(":secret:", 1)[1]
                    hits = sorted(k for k in known if _iam_match(pattern, f"{k}-AbCdEf"))
                    if len(hits) > 1:
                        if (fn_name, pattern) in _MULTI_SECRET_PATTERNS:
                            seen_allowed.add((fn_name, pattern))
                        else:
                            offenders.append(f"{fn_name}(): `{pattern}` matches {hits}")
    assert patterns_checked >= 50, f"only {patterns_checked} secret patterns found — the sweep has gone blind"
    assert not offenders, (
        "A secret grant matches more than one declared secret. Name the one it means with "
        "`_secret_arn(name, exact=True)` (→ `name-??????`), after proving from the handler's code which "
        "secrets it reads on every path — the overlap may be load-bearing (#6350):\n  " + "\n  ".join(sorted(set(offenders)))
    )
    stale = set(_MULTI_SECRET_PATTERNS) - seen_allowed
    assert not stale, f"_MULTI_SECRET_PATTERNS entries no longer match two secrets — remove them: {sorted(stale)}"
