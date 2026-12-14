#!/usr/bin/env python3
"""tests/test_role_family_write_scope.py — IAM parity as a ROLE FAMILY (#3596).

THE CLASS (forensic RCA 2026-09-05, class 3 — the real-wire half)
  `tests/test_freshness_checker_iam_parity.py` asks the parity question for exactly ONE
  checker and ONE grant. Nothing at PR time asked "did this Lambda gain a verb, or a pk its
  role cannot reach". A `FakeDdbTable` cannot deny a `put_item`, so two writes were denied
  every run for weeks behind green tests (#3563):

    * G-3   `chronicle-email-sender` calls `_record_email_send` -> `table.put_item(...)` on
            `USER#matthew#SOURCE#email_log#wednesday_chronicle`; `email_chronicle_sender()`
            granted GetItem/Query/UpdateItem and no PutItem. 3 sends, 3 swallowed
            AccessDeniedExceptions, and `/api/status` read "44d ago" for four weeks.
    * INT-1 `life-platform-freshness-checker` calls `put_item` on
            `USER#matthew#SOURCE#notion`; the PutItem grant's `dynamodb:LeadingKeys`
            condition allowed `USER#matthew#SOURCE#apple_health` only. 155 denials in 14
            days, and the journal-dark dedup (#1480) had never once worked.

  Both writes are inside `try/except` blocks that log and continue, so the only symptom was
  silence. That is the whole point of this file: a denial that nothing can see.

WHAT IT DERIVES (nothing is hand-listed except the dated gap ledger)
  1. THE FAMILY. AST-read every `create_platform_lambda(...)` call in `cdk/stacks/*_stack.py`
     for its `function_name`, `source_file` and `custom_policies=rp.<name>()`. That is the
     role <-> module <-> live-function mapping, derived from the construction site.
  2. THE CODE SIDE. AST-read each owning module for DynamoDB write calls and, where the pk
     is statically resolvable (a literal, an f-string, or a local bound to one), the
     partition it writes.
  3. THE GRANT SIDE. Import `cdk/stacks/role_policies*.py` behind the same `aws_cdk` stub
     `test_freshness_checker_iam_parity.py` uses (no CDK install needed) and read each
     statement's actions and `dynamodb:LeadingKeys` values.
  4. THE ASSERTION. Every write verb is granted, and every resolvable pk is inside the
     allowlist of a statement that grants that verb. Gaps are compared to `KNOWN_GAPS` as a
     SET, in both directions.

WHY A DATED LEDGER AND NOT A RED SUITE
  This test was RED on main the day it landed — that was its positive control. A test that
  simply fails would red main for every other lane until an owner-run `cdk deploy` cleared
  it, so the live gaps were recorded BY NAME, dated, with the exact change that clears each.
  The ratchet runs both ways: an unledgered gap fails
  (`test_no_write_scope_gap_is_unledgered`), and a ledger line whose gap is GONE also fails
  (`test_the_gap_ledger_has_no_stale_line`) — so #3563's fix could not land without deleting
  its lines, which is how "green after the fix" is enforced rather than hoped for.

  #3563 LANDED 2026-09-06 and the ledger is now EMPTY (see `KNOWN_GAPS`): the sender got a
  LeadingKeys-scoped `DynamoDBWriteEmailLog` PutItem statement, the checker a second scoped
  `DynamoDBWriteNotionAlertState` PutItem statement, and food-delivery `BatchWriteItem`. Two
  things that were RE-POINTED rather than deleted in that PR, because both were controls on a
  state that can only exist once: `test_the_grant_side_reads_real_statements` now reads the
  REPAIRED statements by sid, and the incident pin now asserts neither gap RETURNS. The
  IAM-side repair is a repo change; the live proof is the deploy — which the `integration`
  leg at the bottom of this file is what measures.

STATED BLIND SPOTS (asserted below, not left to the reader)
  * Shared modules (`lambdas/common/rate_limiter.py`, `lambdas/coach/*`, ...) write through
    whichever role imports them; this file scopes to the entrypoint module a stack names.
    48 shared modules write DynamoDB and are deliberately out of scope.
  * A pk built from data (a loop variable, a dict lookup) is not statically resolvable; those
    sites are counted and reported, never silently treated as "covered".
  * The live leg (checked-in policy vs deployed policy) needs read-only AWS credentials. With
    none it SKIPS LOUDLY, naming what went unmeasured — it never passes quietly.

Run:  python3 -m pytest tests/test_role_family_write_scope.py -v
"""

from __future__ import annotations

import ast
import fnmatch
import functools
import glob
import os
import sys
import types
from dataclasses import dataclass

import pytest

# #416 / ADR-117: deploy-critical lane (IAM parity guard), same lane as its one-checker sibling.
pytestmark = pytest.mark.deploy_critical

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CDK_DIR = os.path.join(ROOT, "cdk")
CDK_STACKS = os.path.join(CDK_DIR, "stacks")

# The write verbs a role must name explicitly. `batch_writer()` issues BatchWriteItem, which
# PutItem does NOT imply — the distinction is exactly the kind a reviewer eyeballs past.
WRITE_CALLS = {
    "put_item": "dynamodb:PutItem",
    "update_item": "dynamodb:UpdateItem",
    "delete_item": "dynamodb:DeleteItem",
    "batch_writer": "dynamodb:BatchWriteItem",
}


# ── the grant side ───────────────────────────────────────────────────────────────────────
def _role_policies_module():
    """Import role_policies behind an `aws_cdk` stub — the pattern of
    tests/test_iam_secrets_consistency.py and tests/test_freshness_checker_iam_parity.py.

    ONE difference, and it is load-bearing: those siblings' stub `PolicyStatement` swallows
    `conditions` into `**kwargs` and drops it, because neither of them reads a condition. This
    file's whole INT-1 leg IS a condition (`dynamodb:LeadingKeys`), so if a sibling's stub is
    already installed when this module imports, every LeadingKeys scope reads empty and the pk
    leg passes vacuously — measured 2026-09-06 as five failures in the full suite that did not
    reproduce standalone. So the stub is FORCED (not setdefault) and any cached role_policies*
    module is purged so it re-executes against it. Safe in the other direction: this stub is a
    strict superset — it keeps `sid`, `actions`, `resources` AND `conditions`, so a sibling that
    imports afterwards reads everything it did before.
    """

    class _PolicyStatement:
        def __init__(self, sid="", actions=None, resources=None, conditions=None, **kwargs):
            self.sid = sid
            self.actions = list(actions or [])
            self.resources = list(resources or [])
            self.conditions = dict(conditions or {})

    class _Effect:
        ALLOW = "Allow"
        DENY = "Deny"

    iam_stub = types.ModuleType("aws_cdk.aws_iam")
    iam_stub.PolicyStatement = _PolicyStatement
    iam_stub.Effect = _Effect
    cdk_stub = types.ModuleType("aws_cdk")
    cdk_stub.aws_iam = iam_stub
    for p in (CDK_DIR, CDK_STACKS):
        if p not in sys.path:
            sys.path.insert(0, p)

    def _is_role_policy_module(name: str) -> bool:
        return name == "role_policies" or name.startswith(("role_policies_", "stacks.role_policies"))

    # Swap, import, RESTORE. The stub is installed only for the duration of this import, and
    # every module it displaces goes back exactly as it was — including the REAL `aws_cdk`, which
    # is installed in this environment and which a later test may legitimately want. The imported
    # modules keep working afterwards because their own `iam` global still points at the stub
    # module object; only the sys.modules registry is handed back.
    saved = {name: sys.modules.get(name) for name in ("aws_cdk", "aws_cdk.aws_iam")}
    saved.update({name: mod for name, mod in list(sys.modules.items()) if _is_role_policy_module(name)})
    for name in list(sys.modules):
        if _is_role_policy_module(name):
            del sys.modules[name]
    sys.modules["aws_cdk"] = cdk_stub
    sys.modules["aws_cdk.aws_iam"] = iam_stub
    try:
        import role_policies as rp

        siblings = []
        for path in sorted(glob.glob(os.path.join(CDK_STACKS, "role_policies_*.py"))):
            name = os.path.splitext(os.path.basename(path))[0]
            try:
                siblings.append(__import__(name))
            except ImportError:  # pragma: no cover - every sibling imports cleanly today
                continue
    finally:
        for name in list(sys.modules):
            if _is_role_policy_module(name):
                del sys.modules[name]
        for name, mod in saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    assert getattr(rp.operational_freshness_checker()[1], "conditions", None), (
        "the imported role_policies built its statements with a stub that drops `conditions` — "
        "the LeadingKeys leg would pass vacuously. Fix the stub, never the assertion."
    )
    return rp, [rp, *siblings]


# The facade plus its siblings, globbed — never hand-listed (#2604's lesson: the next split must
# not make this go quietly blind). `operational_permanence()` lives in a sibling the facade does
# NOT re-export, and operational_stack.py imports it directly.
RP, ROLE_POLICY_MODULES = _role_policies_module()


#: #4633: a `create_platform_lambda(..., custom_policies=[])` site — a role that holds NO grants of its
#: own (the helper's least-privilege path: AWSLambdaBasicExecutionRole + the fleet baseline, nothing
#: else) — enrols under this name instead of a role_policies* function. The static IAM linter's R6
#: (tests/test_role_policies.py) reads an EMPTY policy function as a half-written one, so a zero-grant
#: role cannot have one; and a site this derivation cannot resolve is the #4439 failure mode (the
#: Lambda leaves every guard built on the family). The literal `[]` is statically unambiguous, so it
#: stays IN the family with zero statements: every write site in its source is then a gap, which is
#: exactly the guard a Lambda that must write nothing should sit under. Only the empty literal
#: qualifies — a non-empty literal list is still unresolvable and still reds by site.
ZERO_GRANTS = "custom_policies=[]"


def policy_statements(policy_fn: str):
    """The statements of one role, from whichever family member defines it."""
    if policy_fn == ZERO_GRANTS:
        return []
    for mod in ROLE_POLICY_MODULES:
        fn = getattr(mod, policy_fn, None)
        if callable(fn):
            return fn()
    raise AssertionError(f"rp.{policy_fn}() is defined by no member of the role_policies* family")


def policy_is_defined(policy_fn: str) -> bool:
    if policy_fn == ZERO_GRANTS:
        return True
    return any(callable(getattr(mod, policy_fn, None)) for mod in ROLE_POLICY_MODULES)


def granted_actions(statements) -> set:
    return {a for s in statements for a in getattr(s, "actions", [])}


def leading_keys_for(statements, action: str) -> list:
    """[[patterns], ...] — one list per statement granting `action`. An empty inner list means
    that statement grants the action with NO LeadingKeys condition, i.e. table-wide."""
    out = []
    for s in statements:
        if action not in getattr(s, "actions", []):
            continue
        keys: list = []
        for _op, kv in (getattr(s, "conditions", {}) or {}).items():
            for cond_key, cond_val in (kv or {}).items():
                if cond_key == "dynamodb:LeadingKeys":
                    keys.extend(cond_val if isinstance(cond_val, list) else [cond_val])
        out.append(keys)
    return out


# ── the family: the construction site is the mapping ─────────────────────────────────────
@dataclass(frozen=True)
class Enrolment:
    stack: str
    function_name: str
    source_file: str
    policy_fn: str


def _kw_str(keywords: dict, name: str, consts: dict | None = None):
    """A keyword's string value — a literal, or (#4439) a module-level `NAME = "..."` constant."""
    node = keywords.get(name)
    if isinstance(node, ast.Name) and consts:
        return consts.get(node.id)
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _module_str_consts(tree) -> dict:
    """{NAME: value} for every top-level `NAME = "literal"` in a stack module."""
    out = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = stmt.value.value
    return out


def derive_role_family(stack_glob: str | None = None, dropped: list | None = None) -> list:
    """Every `create_platform_lambda(...)` in the CDK stacks, as (function, module, policy).

    #4439: a site passing `custom_policies=` that cannot be resolved to all three fields is
    appended to `dropped` (stack:line) instead of vanishing. Before, `function_name=
    MCP_FUNCTION_NAME` (a module constant, not a literal) silently took both MCP Lambdas out
    of every guard built on this family — including #3563's invoke-implies-record parity,
    which is how the MCP role billed Bedrock with no cloudwatch:PutMetricData for weeks.
    """
    rows: list = []
    for path in sorted(glob.glob(stack_glob or os.path.join(CDK_STACKS, "*_stack.py"))):
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
        consts = _module_str_consts(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "create_platform_lambda"):
                continue
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            policy = kw.get("custom_policies")
            policy_fn = None
            if isinstance(policy, ast.List) and not policy.elts:
                policy_fn = ZERO_GRANTS  # #4633: a zero-grant role, resolved — not dropped
            elif isinstance(policy, ast.Call):
                f = policy.func
                policy_fn = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)
            fn, src = _kw_str(kw, "function_name", consts), _kw_str(kw, "source_file", consts)
            if fn and src and policy_fn:
                rows.append(Enrolment(os.path.basename(path), fn, src, policy_fn))
            elif policy is not None and dropped is not None:
                dropped.append(f"{os.path.basename(path)}:{node.lineno}")
    return rows


UNRESOLVED_SITES: list = []
ROLE_FAMILY = derive_role_family(dropped=UNRESOLVED_SITES)
ENROLLED_MODULES = {e.source_file for e in ROLE_FAMILY}


# ── the code side ────────────────────────────────────────────────────────────────────────
def _string_bindings(tree: ast.AST) -> dict:
    """{name: resolved string} for simple `NAME = "..."` / f-string assignments. A name bound
    twice to different values resolves to None — an ambiguous binding is not evidence."""
    bindings: dict = {}
    conflicting: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            value = resolve_string(node.value, bindings)
            if name in bindings and bindings[name] != value:
                conflicting.add(name)
            bindings[name] = value
    for name in conflicting:
        bindings[name] = None
    return bindings


def resolve_string(node, bindings: dict):
    """A literal, an f-string (unresolvable interpolations become `*`), a `+` of those, or a
    name bound to one. None when nothing can be said."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return bindings.get(node.id)
    if isinstance(node, ast.JoinedStr):
        out = ""
        for part in node.values:
            if isinstance(part, ast.Constant):
                out += str(part.value)
            elif isinstance(part, ast.FormattedValue):
                inner = resolve_string(part.value, bindings)
                out += inner if inner is not None else "*"
            else:
                out += "*"
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = resolve_string(node.left, bindings), resolve_string(node.right, bindings)
        return left + right if left is not None and right is not None else None
    return None


def _pk_of(call: ast.Call, bindings: dict):
    for kw in call.keywords:
        if kw.arg in ("Item", "Key") and isinstance(kw.value, ast.Dict):
            for key, value in zip(kw.value.keys, kw.value.values):
                if isinstance(key, ast.Constant) and key.value == "pk":
                    return resolve_string(value, bindings)
    return None


def write_sites(source: str) -> list:
    """[(verb, pk_or_None, lineno)] for every DynamoDB write call in a module."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    bindings = _string_bindings(tree)
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in WRITE_CALLS:
            sites.append((WRITE_CALLS[node.func.attr], _pk_of(node, bindings), node.lineno))
    return sorted(set(sites), key=lambda t: t[2])


def _pk_covered(pk: str, patterns: list) -> bool:
    """Both directions, because either side may carry the `*` an unresolved interpolation left:
    `USER#*#SOURCE#notion` vs `USER#matthew#SOURCE#apple_health` is a MISS in both."""
    return any(fnmatch.fnmatch(pk, p) or fnmatch.fnmatch(pk, p + "*") or fnmatch.fnmatch(p, pk) for p in patterns)


@dataclass(frozen=True)
class Gap:
    key: str
    function_name: str
    source_file: str
    policy_fn: str
    detail: str


def find_gaps(family=None) -> list:
    """Every write a role cannot make. Pure over the derived family."""
    gaps: list = []
    for e in family if family is not None else ROLE_FAMILY:
        path = os.path.join(ROOT, e.source_file)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as fh:
            sites = write_sites(fh.read())
        if not sites:
            continue
        statements = policy_statements(e.policy_fn)
        granted = granted_actions(statements)
        for verb, pk, lineno in sites:
            if verb not in granted and "dynamodb:*" not in granted:
                gaps.append(
                    Gap(
                        f"{e.function_name}::verb::{verb}",
                        e.function_name,
                        e.source_file,
                        e.policy_fn,
                        f"{e.source_file}:{lineno} calls {verb.split(':')[1]} and {e.policy_fn}() grants "
                        f"{sorted(a for a in granted if a.startswith('dynamodb:')) or 'no DynamoDB action'}",
                    )
                )
                continue
            if pk is None:
                continue
            scopes = leading_keys_for(statements, verb)
            if not scopes or not all(scopes):
                continue  # at least one granting statement is table-wide: the pk is reachable
            patterns = sorted({p for scope in scopes for p in scope})
            if not _pk_covered(pk, patterns):
                gaps.append(
                    Gap(
                        f"{e.function_name}::pk::{verb}::{pk}",
                        e.function_name,
                        e.source_file,
                        e.policy_fn,
                        f"{e.source_file}:{lineno} writes pk {pk!r} but {e.policy_fn}()'s {verb} grant is scoped by "
                        f"dynamodb:LeadingKeys to {patterns}",
                    )
                )
    return sorted(gaps, key=lambda g: g.key)


@functools.lru_cache(maxsize=None)
def _gaps() -> tuple:
    """`find_gaps()` once per process, on first use (#6585: it ran at import, so every xdist worker and the serial pass paid
    for it at COLLECTION whether or not they ran this file; seven sibling test modules import this one)."""
    return tuple(find_gaps())


# ══════════════════════════════════════════════════════════════════════════════════════════
# THE DATED GAP LEDGER (charter primitive 3). Shrink-only: a line comes OUT when its fix
# lands, and `test_the_gap_ledger_has_no_stale_line` is what forces the deletion.
# ══════════════════════════════════════════════════════════════════════════════════════════
KNOWN_GAPS: dict = {
    # EMPTY, and that is the RESULT of #3563 rather than a default — this file landed on
    # 2026-09-05 carrying three lines and all three came out in the fix PR, which is the
    # ratchet's shrink-only contract doing exactly what it was written for:
    #
    #   chronicle-email-sender::verb::dynamodb:PutItem   (G-3)   -> role_policies_email.py
    #       sid="DynamoDBWriteEmailLog", PutItem scoped by LeadingKeys to
    #       USER#matthew#SOURCE#email_log#wednesday_chronicle.
    #   life-platform-freshness-checker::pk::…::SOURCE#notion  (INT-1) ->
    #       role_policies_operational.py sid="DynamoDBWriteNotionAlertState", a SECOND
    #       PutItem statement scoped to USER#matthew#SOURCE#notion (a widened condition on
    #       the existing apple_health statement would read as a narrowing to #2834's gate).
    #   food-delivery-ingestion::verb::dynamodb:BatchWriteItem (#3596's derived lead) ->
    #       role_policies_serve.py sid="DynamoDB" gains BatchWriteItem. The CloudWatch
    #       verdict the ledger line asked for: NO live denial evidence exists and none can
    #       — the function's log group holds ONE stream (2026-03-28, events aged out of the
    #       30d retention) and AWS/Lambda Invocations has no datapoint in 90 days; that run
    #       predates the 2026-03-30 CDK adoption of the role. Fixed as a correctness matter
    #       with that caveat stated, not as a measured incident.
    #
    # A new entry is a dated line naming what clears it (asserted by
    # test_every_ledger_line_is_dated_and_says_what_clears_it), and it comes back out in
    # the PR that closes it — test_the_gap_ledger_has_no_stale_line is what forces that.
}


# ══════════════════════════════════════════════════════════════════════════════════════════
# 1. THE DERIVATION IS NON-VACUOUS (a guard that extracted nothing passes everything)
# ══════════════════════════════════════════════════════════════════════════════════════════


def test_the_role_family_is_derived_and_substantial():
    assert len(ROLE_FAMILY) >= 100, f"only {len(ROLE_FAMILY)} create_platform_lambda sites resolved — extraction is broken"
    assert {"life-platform-qa-smoke", "chronicle-email-sender", "life-platform-freshness-checker"} <= {e.function_name for e in ROLE_FAMILY}
    for e in ROLE_FAMILY:
        assert policy_is_defined(
            e.policy_fn
        ), f"{e.stack} wires {e.function_name} to {e.policy_fn}(), which no role_policies* member defines"


def test_no_custom_policies_site_is_silently_dropped():
    """#4439: every `create_platform_lambda(..., custom_policies=...)` enrols, or reds by site.

    A site the extractor cannot resolve used to vanish from the family, and with it from every
    guard derived from the family — the two MCP Lambdas did, for want of a literal name."""
    assert not UNRESOLVED_SITES, (
        "these create_platform_lambda sites pass custom_policies but did not resolve to a "
        "(function_name, source_file, policy fn) enrolment — extend _kw_str:\n  " + "\n  ".join(UNRESOLVED_SITES)
    )
    assert {"life-platform-mcp", "life-platform-mcp-warmer"} <= {e.function_name for e in ROLE_FAMILY}


def test_MUTATION_an_unresolvable_site_is_reported_not_dropped(tmp_path):
    """Positive control: a site whose name is not statically resolvable lands in `dropped`."""
    stack = tmp_path / "probe_stack.py"
    stack.write_text("create_platform_lambda(self, 'X', function_name=make_name(), source_file='a.py', custom_policies=rp.p())\n")
    dropped: list = []
    assert derive_role_family(str(tmp_path / "*_stack.py"), dropped=dropped) == []
    assert dropped == ["probe_stack.py:1"], dropped
    const = tmp_path / "const_stack.py"
    const.write_text("NAME = 'fn-x'\ncreate_platform_lambda(self, 'X', function_name=NAME, source_file='a.py', custom_policies=rp.p())\n")
    assert [e.function_name for e in derive_role_family(str(const))] == ["fn-x"]
    # #4633: the empty literal enrols as ZERO_GRANTS (zero statements, still in the family); a NON-empty
    # literal list is not a policy function and is still reported, not dropped.
    zero = tmp_path / "zero_stack.py"
    zero.write_text("create_platform_lambda(self, 'X', function_name='fn-z', source_file='a.py', custom_policies=[])\n")
    rows = derive_role_family(str(zero))
    assert [(e.function_name, e.policy_fn) for e in rows] == [("fn-z", ZERO_GRANTS)] and policy_statements(ZERO_GRANTS) == []
    full = tmp_path / "full_stack.py"
    full.write_text("create_platform_lambda(self, 'X', function_name='fn-f', source_file='a.py', custom_policies=[stmt])\n")
    dropped = []
    assert derive_role_family(str(full), dropped=dropped) == [] and dropped == ["full_stack.py:1"], dropped


def test_the_write_extractor_reads_the_two_incident_modules():
    """Non-vacuity where it counts: if these two extractions ever return nothing, every
    assertion below passes for free — the #2578 failure mode one level up."""
    with open(os.path.join(ROOT, "lambdas/emails/chronicle_email_sender_lambda.py"), encoding="utf-8") as fh:
        sender = write_sites(fh.read())
    assert any(verb == "dynamodb:PutItem" and (pk or "").endswith("email_log#wednesday_chronicle") for verb, pk, _ln in sender)
    with open(os.path.join(ROOT, "lambdas/emails/freshness_checker_lambda.py"), encoding="utf-8") as fh:
        checker = write_sites(fh.read())
    assert any(verb == "dynamodb:PutItem" and (pk or "").endswith("SOURCE#notion") for verb, pk, _ln in checker)


def test_the_grant_side_reads_real_statements():
    """Non-vacuity on the GRANT side, pinned to #3563's fix rather than to its bug.

    Until 2026-09-06 this asserted the BROKEN state (`PutItem not in sender`, the checker's
    PutItem scoped to apple_health alone) as the positive control that the reader really was
    reading live statements. That control could only be right once. It is now pinned to the
    repaired shape by SID, which is a stronger reading of the same thing: if the extractor
    went blind, `granted_actions` returns an empty set and `leading_keys_for` an empty list,
    and every assertion below fails.
    """
    sender = granted_actions(RP.email_chronicle_sender())
    assert {"dynamodb:UpdateItem", "dynamodb:PutItem"} <= sender, sorted(sender)
    sender_put = leading_keys_for(RP.email_chronicle_sender(), "dynamodb:PutItem")
    assert sender_put == [["USER#matthew#SOURCE#email_log#wednesday_chronicle"]], sender_put
    scopes = leading_keys_for(RP.operational_freshness_checker(), "dynamodb:PutItem")
    assert sorted(scopes) == [["USER#matthew#SOURCE#apple_health"], ["USER#matthew#SOURCE#notion"]], scopes
    assert "dynamodb:BatchWriteItem" in granted_actions(RP.food_delivery_ingestion())


# ══════════════════════════════════════════════════════════════════════════════════════════
# 2. THE ASSERTION, BOTH DIRECTIONS
# ══════════════════════════════════════════════════════════════════════════════════════════


def test_no_write_scope_gap_is_unledgered():
    """A Lambda that gains a DynamoDB verb, or a pk its role cannot reach, is red HERE — on the
    PR that adds it — instead of silently AccessDenied-ing behind a FakeDdbTable for a month."""
    unledgered = [g for g in _gaps() if g.key not in KNOWN_GAPS]
    assert not unledgered, (
        "IAM write-scope parity FAIL — this write will AccessDenied at runtime:\n"
        + "\n".join(f"  {g.key}\n      {g.detail}" for g in unledgered)
        + (
            "\n\nFix the GRANT in cdk/stacks/role_policies*.py (then the owner CDK-deploys the stack). "
            "If the write is genuinely unreachable, add a dated line to KNOWN_GAPS saying why and what clears it."
        )
    )


def test_the_gap_ledger_has_no_stale_line():
    """The ratchet. When #3563's grant lands, its gap disappears and this test names the line to
    delete — so 'green after the fix' is enforced, not hoped for."""
    live = {g.key for g in _gaps()}
    stale = sorted(k for k in KNOWN_GAPS if k not in live)
    assert not stale, "these KNOWN_GAPS lines no longer describe a live gap — delete them in the PR that fixed them:\n" + "\n".join(
        f"  {k}" for k in stale
    )


def test_the_two_incidents_3563_measured_are_closed_and_stay_closed():
    """The #3563 regression pin, on the real repo.

    Its ancestor asserted both findings were PRESENT — the positive control that made the
    derivation credible on the day it landed. Once the grants shipped that assertion had to
    invert, so what it guards now is the reverse: neither gap may come back, by key, and
    "it went away because the extractor went blind" is excluded by the two non-vacuity tests
    above (the write sites are still SEEN in both modules, the grants are still READ by sid).
    A regression here means someone removed a grant, or moved the write to a partition the
    role cannot reach — the exact edit that started this."""
    keys = {g.key for g in _gaps()}
    assert "chronicle-email-sender::verb::dynamodb:PutItem" not in keys, "G-3's PutItem grant regressed"
    assert "life-platform-freshness-checker::pk::dynamodb:PutItem::USER#*#SOURCE#notion" not in keys, "INT-1's notion scope regressed"
    assert "food-delivery-ingestion::verb::dynamodb:BatchWriteItem" not in keys, "the batch_writer grant regressed"


def test_every_ledger_line_is_dated_and_says_what_clears_it():
    for key, reason in {**KNOWN_GAPS, **KNOWN_LIVE_DRIFT}.items():
        assert reason.strip()[:4].isdigit() and reason.strip()[4] == "-", f"{key}: undated ledger line"
        assert len(reason) >= 120, f"{key}: a reason this short is a label, not a disposition"
        assert "CLEARS WHEN" in reason or "NOT field-verified" in reason, f"{key}: says nothing about what clears it"


# ══════════════════════════════════════════════════════════════════════════════════════════
# 3. ENROLMENT — a writing Lambda that no stack maps to a role
# ══════════════════════════════════════════════════════════════════════════════════════════

# The ONE module with a `lambda_handler` that writes DynamoDB and is not a stack's
# `source_file`. Each entry is a decision, not a silence.
UNENROLLED_WRITERS = {
    "lambdas/coach/coach_diary_reaction.py": (
        "not a deployed entrypoint despite defining lambda_handler — it is imported as a library by "
        "journal_enrichment_lambda.py and social_enrichment_lambda.py (`from coach.coach_diary_reaction import "
        "maybe_react`), so its writes run under those two roles and are covered by their rows above."
    ),
}


def _lambda_sources() -> list:
    """Every .py under lambdas/ ON DISK (os.walk, not the git index): an UNTRACKED module a
    branch is about to add is exactly the case this guard has to see before the merge."""
    found = []
    for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, "lambdas")):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in filenames:
            if name.endswith(".py"):
                found.append(os.path.join(dirpath, name))
    return sorted(found)


def _entrypoint_writers() -> list:
    out = []
    for path in _lambda_sources():
        rel = os.path.relpath(path, ROOT)
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        if not any(isinstance(n, ast.FunctionDef) and n.name == "lambda_handler" for n in tree.body):
            continue
        if write_sites(source):
            out.append(rel)
    return out


def test_every_ddb_writing_entrypoint_is_enrolled_in_the_family():
    writers = _entrypoint_writers()
    assert len(writers) >= 40, f"only {len(writers)} writing entrypoints found — the scan is broken"
    missing = sorted(set(writers) - ENROLLED_MODULES - set(UNENROLLED_WRITERS))
    assert not missing, (
        f"{missing} define lambda_handler and write DynamoDB but no cdk/stacks/*_stack.py "
        "create_platform_lambda call names them as `source_file` with `custom_policies=` — so no role's write "
        "scope covers them and this file cannot check them. Wire the stack, or add a reason to UNENROLLED_WRITERS."
    )


def test_the_shared_module_blind_spot_is_stated_and_measured():
    """48 shared modules write DynamoDB under whichever role imports them. Out of scope by
    design; recorded so the next reader knows this file's reach rather than assuming it."""
    shared = []
    for path in _lambda_sources():
        rel = os.path.relpath(path, ROOT)
        if rel in ENROLLED_MODULES:
            continue
        with open(path, encoding="utf-8") as fh:
            if write_sites(fh.read()):
                shared.append(rel)
    assert len(shared) > 20, "the shared-writer population vanished — re-derive this blind spot rather than deleting it"


# ══════════════════════════════════════════════════════════════════════════════════════════
# 4. MUTATION PROOFS — every leg made to fail on purpose, on synthetic input
# ══════════════════════════════════════════════════════════════════════════════════════════


class _Stmt:
    def __init__(self, sid, actions, conditions=None):
        self.sid = sid
        self.actions = list(actions)
        self.resources = ["arn:aws:dynamodb:::table/x"]
        self.conditions = conditions or {}


def _scoped(patterns):
    return {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": list(patterns)}}


def _synthetic(tmp_path, source: str, policy_name: str, statements):
    """A one-module family whose policy function is monkeypatched onto RP."""
    module = tmp_path / "probe_lambda.py"
    module.write_text(source, encoding="utf-8")
    rel = os.path.relpath(str(module), ROOT)
    setattr(RP, policy_name, lambda: statements)
    return [Enrolment("probe_stack.py", "probe-fn", rel, policy_name)]


def test_MUTATION_a_planted_ungranted_put_item_reds_by_name(tmp_path):
    fam = _synthetic(
        tmp_path,
        "def lambda_handler(e, c):\n    table.put_item(Item={'pk': 'USER#matthew#SOURCE#probe', 'sk': 'X'})\n",
        "_probe_verb_3596",
        [_Stmt("DynamoDB", ["dynamodb:GetItem", "dynamodb:Query"])],
    )
    (gap,) = find_gaps(fam)
    assert gap.key == "probe-fn::verb::dynamodb:PutItem"
    assert "probe-fn" in gap.function_name and "PutItem" in gap.detail
    fam2 = _synthetic(
        tmp_path,
        "def lambda_handler(e, c):\n    table.put_item(Item={'pk': 'USER#matthew#SOURCE#probe', 'sk': 'X'})\n",
        "_probe_verb_ok_3596",
        [_Stmt("DynamoDB", ["dynamodb:PutItem"])],
    )
    assert find_gaps(fam2) == [], "the same module with the grant present must be clean (negative control)"


def test_MUTATION_a_pk_outside_the_leadingkeys_allowlist_reds_and_names_the_pk(tmp_path):
    """The acceptance's own case: plant a write on a pk outside a role's allowlist."""
    source = "USER = 'matthew'\n_pk = f'USER#{USER}#SOURCE#planted'\n\ndef lambda_handler(e, c):\n    table.put_item(Item={'pk': _pk})\n"
    fam = _synthetic(tmp_path, source, "_probe_pk_3596", [_Stmt("W", ["dynamodb:PutItem"], _scoped(["USER#matthew#SOURCE#apple_health"]))])
    (gap,) = find_gaps(fam)
    assert gap.key.endswith("USER#matthew#SOURCE#planted"), gap.key
    assert "probe-fn" in gap.function_name and "LeadingKeys" in gap.detail
    fam_ok = _synthetic(tmp_path, source, "_probe_pk_ok_3596", [_Stmt("W", ["dynamodb:PutItem"], _scoped(["USER#matthew#SOURCE#planted"]))])
    assert find_gaps(fam_ok) == [], "the same write inside the allowlist must be clean (negative control)"


def test_MUTATION_a_table_wide_grant_is_not_a_pk_gap(tmp_path):
    """A second statement granting the same verb with no condition makes the pk reachable —
    a false red here would be an instrument nobody could keep green."""
    source = "def lambda_handler(e, c):\n    table.put_item(Item={'pk': 'ANY#thing'})\n"
    fam = _synthetic(
        tmp_path,
        source,
        "_probe_wide_3596",
        [_Stmt("Scoped", ["dynamodb:PutItem"], _scoped(["USER#matthew#SOURCE#x"])), _Stmt("Wide", ["dynamodb:PutItem"])],
    )
    assert find_gaps(fam) == []


def test_MUTATION_an_undecidable_pk_is_never_reported_as_covered_or_as_a_gap(tmp_path):
    source = "def lambda_handler(e, c):\n    for row in rows:\n        table.put_item(Item={'pk': row['pk']})\n"
    fam = _synthetic(tmp_path, source, "_probe_dyn_3596", [_Stmt("W", ["dynamodb:PutItem"], _scoped(["USER#matthew#SOURCE#x"]))])
    assert find_gaps(fam) == []
    with open(os.path.join(str(tmp_path), "probe_lambda.py"), encoding="utf-8") as fh:
        assert write_sites(fh.read()) == [("dynamodb:PutItem", None, 3)], "the site is still SEEN, with pk=None"


def test_MUTATION_the_ledger_legs_red_on_synthetic_sets():
    """Both directions of the ratchet, as pure set decisions — no repo state involved."""
    live = {"a::verb::dynamodb:PutItem"}
    ledger = {"b::verb::dynamodb:PutItem": "..."}
    assert sorted(live - set(ledger)) == ["a::verb::dynamodb:PutItem"], "an unledgered gap must be visible"
    assert sorted(set(ledger) - live) == ["b::verb::dynamodb:PutItem"], "a stale ledger line must be visible"


def test_MUTATION_the_enrolment_leg_reds_on_a_planted_unmapped_writer():
    planted = sorted({"lambdas/planted/probe_lambda.py"} - ENROLLED_MODULES - set(UNENROLLED_WRITERS))
    assert planted == ["lambdas/planted/probe_lambda.py"]


# ══════════════════════════════════════════════════════════════════════════════════════════
# 5. THE LIVE LEG — is the checked-in document the DEPLOYED one? (read-only, skips LOUDLY)
# ══════════════════════════════════════════════════════════════════════════════════════════

# The roles whose deployed state is in question right now. Scoped rather than family-wide:
# 103 roles would be ~400 IAM calls in a lane that is supposed to be fast, and the question
# "did the merge reach production" is only open where a policy recently changed.
# The dated ledger for the OTHER direction: a checked-in statement that is merged and NOT yet
# deployed. Same shrink-only shape as KNOWN_GAPS, and the same two-way ratchet — a line whose
# drift is gone reds and asks to be deleted, which is what makes the owner's deploy visible here
# instead of being assumed.
KNOWN_LIVE_DRIFT: dict = {
    # EMPTY, and that is a measurement rather than a default. It held exactly one line for a
    # few hours on 2026-09-06 and both directions of the ratchet fired in the field the same
    # day, which is this leg's own live proof:
    #
    #   OPENED  the leg's first run against merged main found `chronicle-email-sender::SES`
    #           behind the repo — #3568 moved `role_policies_base.SES_IDENTITY` to the
    #           site-domain identity so reader mail stops leaving the personal domain, and the
    #           deployed role still carried only the previous identity. A merge is not a deploy.
    #   CLOSED  ~3h later the LifePlatformEmail deploy landed and the SAME run went red the
    #           OTHER way — "these KNOWN_LIVE_DRIFT lines no longer describe live drift; delete
    #           them" — naming the line by key. Verified read-only before deleting it:
    #           `aws iam get-role-policy` on
    #           LifePlatformEmail-ChronicleEmailSenderRole5A0F7C29-BqQqb62zwbMX now lists
    #           arn:aws:ses:us-west-2:205930651321:identity/averagejoematt.com in sid=SES.
    #
    # A new entry is a dated line saying what clears it, exactly like KNOWN_GAPS above.
    #
    # #3563 (2026-09-06) DELIBERATELY DID NOT OPEN ONE for its own two statements
    # (DynamoDBWriteEmailLog, DynamoDBWriteNotionAlertState), and the reason is a design
    # choice worth stating rather than a slip. Ledgering them would make this leg GREEN in
    # the merge->deploy window (when a deploy is owed) and RED after the deploy (when only
    # bookkeeping is owed) — failure exactly where no action is required. Left unledgered it
    # is red for whoever runs it with credentials in the window, saying the true and
    # actionable thing ("merged, not deployed: run `bash deploy/cdk_deploy.sh
    # LifePlatformEmail LifePlatformOperational`"), and it self-clears on the deploy with no
    # follow-up commit. The #3568 line above was the other case — a lane DISCOVERING
    # pre-existing drift it could not itself clear — and that is what this ledger is for.
}

LIVE_PARITY_WATCH = (
    ("life-platform-qa-smoke", "operational_qa_smoke", "#3573 added ai-canary-log/* to the S3List prefix condition"),
    ("chronicle-email-sender", "email_chronicle_sender", "#3563's DynamoDBWriteEmailLog PutItem statement lands here"),
    ("life-platform-freshness-checker", "operational_freshness_checker", "#3563's DynamoDBWriteNotionAlertState lands here"),
)


def compare_to_live(statements, live_by_sid: dict, label: str = "") -> list:
    """Pure: which checked-in statements are NOT present on the deployed role, as
    [(sid, detail)] so a caller can key a dated ledger on the sid.

    Statements CDK adds on its own (logs, X-Ray, the DLQ) are out of scope — the question is
    whether every statement THIS REPO declares is deployed, not whether live is minimal."""
    drift = []
    for statement in statements:
        deployed = live_by_sid.get(statement.sid)
        if not deployed:
            drift.append((statement.sid, f"{label}sid {statement.sid!r} is in role_policies and NOT on the live role"))
            continue
        actions: set = set()
        resources: set = set()
        conditions: dict = {}
        for d in deployed:
            a, r = d.get("Action"), d.get("Resource")
            actions |= set(a if isinstance(a, list) else [a])
            resources |= set(r if isinstance(r, list) else [r])
            conditions.update(d.get("Condition") or {})
        missing_actions = sorted(set(statement.actions) - actions)
        missing_resources = sorted(set(statement.resources) - resources)
        if missing_actions or missing_resources or conditions != (statement.conditions or {}):
            drift.append(
                (
                    statement.sid,
                    f"{label}sid={statement.sid}: actions missing live={missing_actions} "
                    f"resources missing live={missing_resources} condition_live={conditions} condition_repo={statement.conditions}",
                )
            )
    return drift


def test_MUTATION_the_live_comparison_reds_on_a_planted_undeployed_grant():
    """The must-fail control for the live leg, with no network: take the REAL qa-smoke S3List
    statement, remove `ai-canary-log/*` from the deployed copy — the exact #3573 state before
    `cdk deploy LifePlatformOperational` — and the comparison must name it."""
    (s3list,) = [st for st in policy_statements("operational_qa_smoke") if st.sid == "S3List"]
    prefixes = s3list.conditions["StringLike"]["s3:prefix"]
    assert "ai-canary-log/*" in prefixes, "#3573's prefix left the checked-in document — re-derive this control"
    predeploy = {
        "S3List": [
            {
                "Sid": "S3List",
                "Action": list(s3list.actions),
                "Resource": list(s3list.resources),
                "Condition": {"StringLike": {"s3:prefix": [p for p in prefixes if p != "ai-canary-log/*"]}},
            }
        ]
    }
    ((sid, hit),) = compare_to_live([s3list], predeploy, "qa-smoke ")
    assert sid == "S3List" and "ai-canary-log/*" in hit and "condition_repo" in hit
    ok = {"S3List": [{"Sid": "S3List", "Action": list(s3list.actions), "Resource": list(s3list.resources), "Condition": s3list.conditions}]}
    assert compare_to_live([s3list], ok, "qa-smoke ") == [], "negative control: the deployed document must read clean"
    assert compare_to_live([s3list], {}, "qa-smoke ") == [("S3List", "qa-smoke sid 'S3List' is in role_policies and NOT on the live role")]


_UNMEASURED = (
    "LIVE IAM PARITY UNMEASURED — the checked-in policy documents were NOT compared to the deployed roles "
    f"{[w[0] for w in LIVE_PARITY_WATCH]}. This is a SKIP, never a pass: run it with read-only credentials via "
    "`python3 -m pytest tests/test_role_family_write_scope.py -m integration -q`."
)


def _loud_skip(reason: str):
    """A skip nobody has to go looking for: the reason is on stdout AND on the skip line."""
    print(f"{_UNMEASURED}\n  because: {reason}")
    pytest.skip(f"{_UNMEASURED} because: {reason}")


def _aws_or_skip():
    try:
        import boto3
        from botocore.session import get_session
    except ImportError:  # pragma: no cover - boto3 is a repo dependency
        _loud_skip("boto3 is not importable in this environment")
    if os.environ.get("AWS_ACCESS_KEY_ID") == "testing":
        # tests/conftest.py forces hermetic fake credentials at import time for the whole unit
        # suite; only the `integration` marker restores the real ones (its own fixture, #2370's
        # neighbour). Without that marker this leg CANNOT reach AWS, and saying so is the point.
        _loud_skip("tests/conftest.py's hermetic fake AWS credentials are in force (the unit-lane default)")
    if get_session().get_credentials() is None:
        _loud_skip("no AWS credentials are configured (CI's unit lane has none by design)")
    return boto3


def test_the_live_parity_leg_states_what_it_did_not_measure(capsys):
    """Always runs, in every lane. The live leg below is `@pytest.mark.integration` — the repo's
    own convention for a test that needs real AWS (pytest.ini; conftest restores the real
    credentials only for that marker) — so in the unit lane it is DESELECTED, which is quieter
    than a skip. This companion is what keeps the open question on the transcript."""
    assert LIVE_PARITY_WATCH, "the live watch list is empty — the leg would be vacuously green"
    for function_name, policy_fn, why in LIVE_PARITY_WATCH:
        assert policy_is_defined(policy_fn) and len(why) > 20
        assert any(e.function_name == function_name for e in ROLE_FAMILY), f"{function_name} is not in the derived family"
    print(_UNMEASURED)
    assert "UNMEASURED" in capsys.readouterr().out


@pytest.mark.integration
def test_live_role_policies_match_the_checked_in_documents():
    """Read-only: lambda:GetFunctionConfiguration -> iam:ListRolePolicies -> iam:GetRolePolicy.

    A merged policy edit is not a deployed one. #3573 merged `ai-canary-log/*` into the qa-smoke
    S3List condition and the grant only becomes real on `bash deploy/cdk_deploy.sh
    LifePlatformOperational`; this leg is what says which side of that the estate is on.
    The comparison itself is `compare_to_live` above, which is mutation-proved offline."""
    boto3 = _aws_or_skip()
    from botocore.exceptions import BotoCoreError, ClientError

    lam = boto3.client("lambda", region_name="us-west-2")
    iam = boto3.client("iam")
    drift: dict = {}
    for function_name, policy_fn, why in LIVE_PARITY_WATCH:
        try:
            role_arn = lam.get_function_configuration(FunctionName=function_name)["Role"]
            role_name = role_arn.rsplit("/", 1)[-1]
            policy_names = iam.list_role_policies(RoleName=role_name)["PolicyNames"]
            documents = [iam.get_role_policy(RoleName=role_name, PolicyName=n)["PolicyDocument"] for n in policy_names]
        except (ClientError, BotoCoreError) as exc:
            # An auth/permission failure is "could not look", which is never a pass and never a
            # drift claim either — the same fail-open-but-LOUD shape the closure sweep uses.
            _loud_skip(f"reading {function_name}'s role failed: {type(exc).__name__} {str(exc)[:160]}")
        live: dict = {}
        for document in documents:
            for statement in document.get("Statement", []):
                if statement.get("Sid"):
                    live.setdefault(statement["Sid"], []).append(statement)
        for sid, detail in compare_to_live(policy_statements(policy_fn), live, f"{function_name} "):
            drift[f"{function_name}::{sid}"] = f"{detail} ({why})"
    unledgered = {k: v for k, v in drift.items() if k not in KNOWN_LIVE_DRIFT}
    assert not unledgered, (
        "the deployed role does not carry the checked-in document — a merge is not a deploy:\n"
        + "\n".join(f"  {k}\n      {v}" for k, v in sorted(unledgered.items()))
        + ("\n\nEither the owner deploys the stack, or this is a dated line in KNOWN_LIVE_DRIFT saying what clears it.")
    )
    stale = sorted(k for k in KNOWN_LIVE_DRIFT if k not in drift)
    assert not stale, "these KNOWN_LIVE_DRIFT lines no longer describe live drift — the deploy landed; delete them:\n" + "\n".join(
        f"  {k}" for k in stale
    )


# ── #4449: the podcast's panelcast-holds/ verbs, derived from the code, granted by the role ──
# The DDB legs above cannot see S3. The SS-02 hold sweep put_object'd holds under a PutObject-only
# grant and then get_object'd them back: every read AccessDenied inside a fail-soft `except`, so a
# quality hold read as "no hold" and was never retried (live 2026-09-28, wk3). One prefix, derived
# both ways: the S3 verbs the module calls with a HOLD_PREFIX key, and the role that must grant them.
_S3_METHOD_ACTION = {
    "get_object": "s3:GetObject",
    "head_object": "s3:GetObject",
    "put_object": "s3:PutObject",
    "delete_object": "s3:DeleteObject",
}


def _hold_prefix_s3_actions(source: str) -> set:
    actions = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _S3_METHOD_ACTION:
            key = next((k.value for k in node.keywords if k.arg == "Key"), None)
            if key is not None and "HOLD_PREFIX" in ast.unparse(key):
                actions.add(_S3_METHOD_ACTION[node.func.attr])
    return actions


def _granted_on(statements, resource_suffix: str) -> set:
    return {a for s in statements for a in s.actions if any(r.endswith(resource_suffix) for r in s.resources)}


def test_the_podcast_role_grants_every_verb_its_hold_sweep_calls_on_panelcast_holds():
    with open(os.path.join(ROOT, "lambdas", "emails", "coach_panel_podcast_lambda.py"), encoding="utf-8") as fh:
        called = _hold_prefix_s3_actions(fh.read())
    assert called == {"s3:GetObject", "s3:PutObject", "s3:DeleteObject"}, called  # the extractor sees all three
    granted = _granted_on(policy_statements("email_coach_panel_podcast"), "/panelcast-holds/*")
    assert called <= granted, f"coach-panel-podcast calls {sorted(called - granted)} on panelcast-holds/* with no grant"


def test_MUTATION_a_put_only_grant_reds_on_the_hold_read():
    """The pre-#4449 role: S3Write PutObject on panelcast-holds/* and nothing else."""
    put_only = [types.SimpleNamespace(actions=["s3:PutObject"], resources=["arn:aws:s3:::b/panelcast-holds/*"])]
    called = {"s3:GetObject", "s3:PutObject", "s3:DeleteObject"}
    assert called - _granted_on(put_only, "/panelcast-holds/*") == {"s3:GetObject", "s3:DeleteObject"}
    assert _hold_prefix_s3_actions('s3.get_object(Bucket=B, Key=f"{HOLD_PREFIX}/wk1.json")\ns3.get_object(Key="other/x")') == {
        "s3:GetObject"
    }


# ══════════════════════════════════════════════════════════════════════════════════════════
# 6. #5513 — THE INGESTION ROLES' DeleteItem SCOPE, DERIVED THROUGH THE CALL GRAPH
# ══════════════════════════════════════════════════════════════════════════════════════════
# Until 2026-11-13 every `_ingestion_base` role carried `dynamodb:DeleteItem` on the whole
# table. #5513 (b) narrowed each to the partitions its code deletes from, and a WRONG narrowing
# is this file's own class exactly: every one of these deletes sits in a try/except that logs
# and continues, so a denial is silence. Sections 1-5 cannot hold that line, because the delete
# that matters most — the auth-breaker clear, on every clean run of every source — lives in
# SHARED modules (`common/auth_breaker.py`, `ingestion/ingestion_framework.py`), and this file
# scopes to the entrypoint a stack names (the blind spot stated in the header, and the one
# #3975 fell into on the compute side). So this leg walks the handler's import-scoped call
# graph (`tests/grant_enumeration.py`, the #2824 engine) for every reachable `delete_item`,
# resolves the partition each one deletes from, and compares to the role's LeadingKeys-scoped
# DeleteItem grant IN BOTH DIRECTIONS: a reached partition with no grant is a silent denial, and
# a granted partition nothing reaches is the over-grant #5513 was filed about.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grant_enumeration as _ge  # noqa: E402

INGESTION_STACK = "ingestion_stack.py"
_SOURCE_NAME = "\x00source_name\x00"

#: A `delete_item(Key=<data>)` whose pk is not an expression but a row read back from the
#: table. Each entry names the partition the keys can come from AND the source line that makes
#: that true — `test_data_keyed_deletes_still_read_the_partition_they_claim` re-reads the line,
#: so the claim cannot outlive the code. A site not listed here reds as undecidable.
DATA_KEYED_DELETES: dict = {
    ("lambdas/training/hevy_common.py", "delete_workout_records"): (
        "USER#*#SOURCE#hevy",
        "find_workout_record_keys",
        'pk = f"USER#{USER_ID}#SOURCE#{SOURCE}"',
    ),
}

#: Reached-but-ungranted deletes found by this leg and NOT fixed in the PR that found them.
#: Same shrink-only, dated contract as KNOWN_GAPS (both ratchet tests below enforce it).
KNOWN_DELETE_GAPS: dict = {
    "weather-data-ingestion::USER#*#SOURCE#weather": (
        "2026-11-13 (#5513): found by this leg on the day it landed, pre-existing and out of that PR's scope (a narrowing PR "
        "does not also widen). weather runs through run_ingestion, whose clean-run path calls auth_breaker.clear_failure -> "
        "delete_item on its own partition, and ingestion_weather() has never granted DeleteItem. The denial is swallowed "
        "(`auth_breaker_clear_failed`); the marker still expires by its 24h TTL, so the cost is a breaker that cannot clear "
        "early. CLEARS WHEN ingestion_weather() gains a LeadingKeys-scoped DeleteItem on USER#matthew#SOURCE#weather and "
        "the owner deploys LifePlatformIngestion — or the framework stops clearing a breaker for a source with no auth."
    ),
}


def _scope_nodes(mf, scope: str) -> list:
    """The AST bodies `grant_enumeration.ModuleFacts` files under one scope name."""
    out = []
    for node in mf.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == scope:
                out.append(node)
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if member.name == scope:
                        out.append(member)
                elif scope == _ge.MODULE_SCOPE:
                    out.append(member)
        elif scope == _ge.MODULE_SCOPE:
            out.append(node)
    return out


def _module_bindings(mf) -> dict:
    """Module string bindings, following ONE `from x import NAME` hop — hevy_backfill's
    `SOURCE` is `training.hevy_common.SOURCE`, and reading it as unresolved would turn the
    hevy partition into `USER#*#SOURCE#*`, which covers everything and proves nothing."""
    bindings = dict(_string_bindings(mf.tree))
    for node in ast.walk(mf.tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            origin = None
            for alias in node.names:
                name = alias.asname or alias.name
                if bindings.get(name) is not None:
                    continue
                origin = origin or _ge.facts(node.module)
                if origin is not None:
                    value = _string_bindings(origin.tree).get(alias.name)
                    if value is not None:
                        bindings[name] = value
    return bindings


def _pk_template(node, mf, bindings: dict):
    """A delete's pk as a pattern. A call to a module-local one-line helper returning an
    f-string (`_pk(source_name, user_id)`, `_auth_breaker_pk(...)`) is expanded, with its
    `source_name` parameter left as a placeholder for the handler's own value."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        for fn in mf.tree.body:
            if isinstance(fn, ast.FunctionDef) and fn.name == node.func.id and len(fn.body) == 1:
                ret = fn.body[0]
                if isinstance(ret, ast.Return) and isinstance(ret.value, ast.JoinedStr):
                    out = ""
                    for part in ret.value.values:
                        if isinstance(part, ast.Constant):
                            out += str(part.value)
                        elif isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Name) and part.value.id == "source_name":
                            out += _SOURCE_NAME
                        else:
                            out += "*"
                    return out
        return None
    return resolve_string(node, bindings)


def _handler_source_names(mf) -> set:
    """Every `source_name=<string>` the handler passes anywhere — to `IngestionConfig(...)`
    (the SIMP-2 path) or straight to `clear_failure(...)`. This is the value the auth breaker
    builds its pk from, which is why the grant must follow IT and not the role's label."""
    bindings = _module_bindings(mf)
    names = set()
    for node in ast.walk(mf.tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "source_name":
                    value = resolve_string(kw.value, bindings)
                    if value and "*" not in value:
                        names.add(value)
    return names


def reachable_deletes(source_file: str, roots=None) -> tuple:
    """(pks, undecidable) for every `delete_item` reachable from one handler.

    `pks` is {pattern: [site, ...]}; `undecidable` is the sites whose partition could not be
    named — never silently treated as covered."""
    roots = tuple(roots or _ge.DEFAULT_ROOTS)
    path = os.path.join(ROOT, source_file) if not os.path.isabs(source_file) else source_file
    own_dir = os.path.dirname(os.path.abspath(path))
    roots = roots if own_dir in roots else (own_dir,) + roots
    module = _ge._module_name(path, roots)
    entry = _ge.facts(module, roots)
    if entry is None:
        return {}, [f"{source_file}: entry module did not parse"]
    source_names = _handler_source_names(entry)
    pks: dict = {}
    undecidable: list = []
    seen = {(module, scope) for scope in entry.scopes}
    stack = list(seen)
    while stack:
        mod, scope = stack.pop()
        mf = _ge.facts(mod, roots)
        if mf is None or scope not in mf.scopes:
            continue
        rel = os.path.relpath(mf.path, ROOT)
        bindings = None
        for body in _scope_nodes(mf, scope):
            for node in ast.walk(body):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "delete_item"):
                    continue
                site = f"{rel}:{node.lineno} ({scope})"
                key = next((kw.value for kw in node.keywords if kw.arg == "Key"), None)
                pk_node = None
                if isinstance(key, ast.Dict):
                    pk_node = next((v for k, v in zip(key.keys, key.values) if isinstance(k, ast.Constant) and k.value == "pk"), None)
                if pk_node is None:
                    declared = DATA_KEYED_DELETES.get((rel, scope))
                    if declared:
                        pks.setdefault(declared[0], []).append(site)
                    else:
                        undecidable.append(f"{site}: Key is data, and the site is not in DATA_KEYED_DELETES")
                    continue
                bindings = bindings if bindings is not None else _module_bindings(mf)
                template = _pk_template(pk_node, mf, bindings)
                if template is None:
                    undecidable.append(f"{site}: pk expression {ast.unparse(pk_node)!r} did not resolve")
                elif _SOURCE_NAME in template:
                    if not source_names:
                        undecidable.append(f"{site}: pk is built from source_name and the handler passes no literal `source_name=`")
                    for name in sorted(source_names):
                        pks.setdefault(template.replace(_SOURCE_NAME, name), []).append(site)
                else:
                    pks.setdefault(template, []).append(site)
        for target_mod, target_fn in mf.scopes[scope]["calls"]:
            for candidate in ((target_mod, target_fn), (target_mod, _ge.MODULE_SCOPE)):
                if candidate not in seen:
                    seen.add(candidate)
                    stack.append(candidate)
    return pks, undecidable


def delete_scope_findings(function_name: str, pks: dict, undecidable: list, statements) -> dict:
    """Pure: {key: detail} for one role. Three kinds — `unscoped`, a reached pk with no grant
    (keyed `fn::<pk>`), and `overgrant::<pk>` for a granted partition nothing reaches."""
    out: dict = {}
    scopes = leading_keys_for(statements, "dynamodb:DeleteItem")
    if any(not scope for scope in scopes):
        out[f"{function_name}::unscoped"] = (
            "a statement grants dynamodb:DeleteItem with NO dynamodb:LeadingKeys condition (table-wide delete)"
        )
    for site in undecidable:
        out[f"{function_name}::undecidable::{site.split(':', 2)[0]}:{site.split(':', 2)[1].split(' ')[0]}"] = site
    granted = sorted({p for scope in scopes for p in scope})
    for pk, sites in sorted(pks.items()):
        if any(not scope for scope in scopes):
            continue  # table-wide: reachable, and already reported above
        if not _pk_covered(pk, granted):
            out[f"{function_name}::{pk}"] = f"deletes from {pk!r} at {sites} but DeleteItem is granted on {granted or 'nothing'}"
    for pattern in granted:
        if not any(_pk_covered(pk, [pattern]) for pk in pks):
            out[f"{function_name}::overgrant::{pattern}"] = f"DeleteItem is granted on {pattern!r} and no reachable delete_item uses it"
    return out


def _ingestion_delete_findings() -> dict:
    out: dict = {}
    for e in ROLE_FAMILY:
        if e.stack != INGESTION_STACK:
            continue
        pks, undecidable = reachable_deletes(e.source_file)
        out.update(delete_scope_findings(e.function_name, pks, undecidable, policy_statements(e.policy_fn)))
    return out


def test_ingestion_roles_delete_only_the_partitions_their_code_reaches():
    """#5513 (b), both directions, with the review's extra guard folded in: no ingestion role
    grants DeleteItem without a LeadingKeys condition; every partition a handler's reachable
    code deletes from is granted; and no granted partition is unreached."""
    ingestion = [e for e in ROLE_FAMILY if e.stack == INGESTION_STACK]
    assert len(ingestion) >= 15, f"only {len(ingestion)} ingestion-stack roles derived — the family scan broke"
    # Non-vacuity, on the three shapes the derivation has to see: a SHARED-module delete reached
    # through the framework, a second partition, and a data-keyed site resolved by declaration.
    assert set(reachable_deletes("lambdas/ingestion/whoop_lambda.py")[0]) == {"USER#*#SOURCE#whoop"}
    assert set(reachable_deletes("lambdas/ingestion/habitify_lambda.py")[0]) == {"USER#*#SOURCE#habitify", "USER#*#SOURCE#supplements"}
    hevy, hevy_undecidable = reachable_deletes("lambdas/ingestion/hevy_backfill_lambda.py")
    assert set(hevy) == {"USER#*#SOURCE#hevy", "USER#system"} and not hevy_undecidable, (hevy, hevy_undecidable)
    assert any("hevy_common.py" in site for site in hevy["USER#*#SOURCE#hevy"]), "the data-keyed workout delete left the walk"
    assert leading_keys_for(RP.ingestion_whoop(), "dynamodb:DeleteItem") == [["USER#matthew#SOURCE#whoop"]]
    assert "dynamodb:DeleteItem" not in granted_actions(RP.ingestion_macrofactor()), "macrofactor reaches no delete_item"

    findings = _ingestion_delete_findings()  # #6585: computed here, its one reader — it ran at import (the file's costliest walk)
    unledgered = {k: v for k, v in findings.items() if k not in KNOWN_DELETE_GAPS}
    assert not unledgered, (
        "ingestion-role DeleteItem scope != the partitions the code deletes from (#5513). A missing partition "
        "AccessDenies inside a try/except and nothing reports it; an extra one is the over-grant:\n"
        + "\n".join(f"  {k}\n      {v}" for k, v in sorted(unledgered.items()))
        + "\n\nFix `delete_pks=` on the role in cdk/stacks/role_policies_ingestion.py (then the owner deploys LifePlatformIngestion)."
    )
    stale = sorted(k for k in KNOWN_DELETE_GAPS if k not in findings)
    assert not stale, "these KNOWN_DELETE_GAPS lines no longer describe a live gap — delete them:\n" + "\n".join(f"  {k}" for k in stale)
    for key, reason in KNOWN_DELETE_GAPS.items():
        assert (
            reason[:4].isdigit() and reason[4] == "-" and "CLEARS WHEN" in reason and len(reason) >= 120
        ), f"{key}: undated or says nothing"

    # The claim behind each data-keyed site is re-read from the source it names.
    for (rel, _scope), (pattern, reader, line) in DATA_KEYED_DELETES.items():
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        (fn,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == reader]
        assert line in ast.unparse(fn).replace("'", '"'), f"{rel}::{reader} no longer reads {line!r} — re-derive {pattern!r}"

    # `ddb_actions` may not carry the verb back in table-wide.
    with pytest.raises(ValueError, match="delete_pks"):
        _ingestion_module()._ingestion_base("probe", ddb_actions=["dynamodb:GetItem", "dynamodb:DeleteItem"])


def _ingestion_module():
    (mod,) = [m for m in ROLE_POLICY_MODULES if m.__name__.endswith("role_policies_ingestion")]
    return mod


def test_MUTATION_the_delete_scope_leg_reds_each_way(tmp_path):
    """Every finding kind made to fire on purpose, plus the two real mutations the narrowing
    could get wrong: a role given the WRONG partition, and the delete left table-wide."""
    pks = {"USER#*#SOURCE#whoop": ["x.py:1 (f)"]}
    own = [_Stmt("D", ["dynamodb:DeleteItem"], _scoped(["USER#matthew#SOURCE#whoop"]))]
    assert delete_scope_findings("fn", pks, [], own) == {}, "negative control: the exact grant is clean"
    wide = delete_scope_findings("fn", pks, [], [_Stmt("DynamoDB", ["dynamodb:PutItem", "dynamodb:DeleteItem"])])
    assert list(wide) == ["fn::unscoped"], wide
    wrong = delete_scope_findings("fn", pks, [], [_Stmt("D", ["dynamodb:DeleteItem"], _scoped(["USER#matthew#SOURCE#strava"]))])
    assert sorted(wrong) == ["fn::USER#*#SOURCE#whoop", "fn::overgrant::USER#matthew#SOURCE#strava"], wrong
    assert list(delete_scope_findings("fn", pks, [], [])) == ["fn::USER#*#SOURCE#whoop"], "no DeleteItem at all is a silent denial"
    extra = own + [_Stmt("E", ["dynamodb:DeleteItem"], _scoped(["USER#system"]))]
    assert list(delete_scope_findings("fn", pks, [], extra)) == ["fn::overgrant::USER#system"]
    assert list(delete_scope_findings("fn", {}, ["a.py:9 (g): Key is data"], [])) == ["fn::undecidable::a.py:9"]

    # The walk itself, on a planted two-module tree: the delete is in a SHARED module the
    # handler only imports, behind a one-line pk helper — the auth-breaker shape exactly.
    (tmp_path / "shared_5513.py").write_text(
        "def _pk(source_name, user_id):\n    return f'USER#{user_id}#SOURCE#{source_name}'\n\n"
        "def clear(table, source_name, user_id):\n    table.delete_item(Key={'pk': _pk(source_name, user_id), 'sk': 'AUTH_FAILURE'})\n\n"
        "def purge(table, key):\n    table.delete_item(Key=key)\n",
        encoding="utf-8",
    )
    (tmp_path / "probe_5513_lambda.py").write_text(
        "from shared_5513 import clear\n\nSOURCE = 'planted'\n\ndef lambda_handler(e, c):\n    clear(table, source_name=SOURCE, user_id='u')\n",
        encoding="utf-8",
    )
    found, undecidable = reachable_deletes(str(tmp_path / "probe_5513_lambda.py"), roots=(str(tmp_path),))
    assert set(found) == {"USER#*#SOURCE#planted"} and not undecidable, (found, undecidable)
    (tmp_path / "probe2_5513_lambda.py").write_text(
        "from shared_5513 import purge\n\ndef lambda_handler(e, c):\n    purge(table, e['key'])\n", encoding="utf-8"
    )
    found, undecidable = reachable_deletes(str(tmp_path / "probe2_5513_lambda.py"), roots=(str(tmp_path),))
    assert not found and len(undecidable) == 1 and "DATA_KEYED_DELETES" in undecidable[0], (found, undecidable)


# premerge-gate: 3596: IAM write-scope parity as a ROLE FAMILY — every create_platform_lambda's module AST-read for DynamoDB write verbs and pk literals, checked against the role_policies* statement its stack wires to it. Pure repo shape (~3s, the live leg is @integration and deselected here). Pre-merge because the PR that ADDS the write is the only moment the grant is a decision: after it, a FakeDdbTable cannot d
