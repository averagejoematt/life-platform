"""tests/test_mcp_warmer_secret_swap_5513.py — #5513 (g): each MCP role holds exactly the secrets its code reads.

THE SPLIT (owner ruling 2026-12-13, after an independent red-team)

`life-platform-mcp` and `life-platform-mcp-warmer` run the SAME code under ONE policy function,
`role_policies_serve.mcp_server()`. Two secrets were read by only one of them:

  life-platform/mcp-api-key   the transport auth key. Read only by mcp/handler.py's request
                              auth (bridge x-api-key, static Bearer, /authorize passcode and the
                              remembered-browser cookie, the /token refresh-token HMAC). No warmer
                              job reaches any of them.
  life-platform/habitify      the Habitify v2 key. Read only by health/band_description.sync, which
                              only the nightly pre-draft's titration leg calls, and
                              mcp/invoke_gate.py refuses the pre-draft anywhere but the warmer.

So `mcp_server(serves_requests=...)`: the server (default True) keeps mcp-api-key and has no
habitify; the warmer (`serves_requests=False`) has habitify and no mcp-api-key. Both keep todoist
and hevy-write. Every grant is the exact form `name-??????` (#6350), never a `name*` prefix.

THE LEGS

  CALL SITE   (everywhere, no CDK) the two `create_platform_lambda` sites in cdk/stacks/mcp_stack.py,
              their `custom_policies=` call evaluated with its own literal keyword arguments.
  TEMPLATE    (wherever aws-cdk-lib imports) the synthesized LifePlatformMcp template: the secret
              resources on each function's role. Synthesised in a fresh interpreter with the MCP
              bundle staging replaced by an empty temp dir, so nothing is written in the checkout.
  CODE        the two usage assumptions the narrowing rests on, pinned so a new reader reds here
              instead of failing soft as a caught AccessDenied in production.

Mutations run at authoring time (each turned the CALL SITE and TEMPLATE legs red): the flag
inverted inside `mcp_server()`, and the warmer call-site argument dropped.

Secret NAMES only. Nothing here reads a secret value or reaches AWS.

Run:  python3 -m pytest tests/test_mcp_warmer_secret_swap_5513.py -q
"""

# premerge-gate: 5513: an IAM-vs-code ratchet — rglob sweep of mcp/ for any new reader of the mcp-api-key or habitify secret, plus the two MCP roles' secret sets; a narrowing that drifts from the code fails soft in production (a caught AccessDenied), so it must red before merge

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_role_family_write_scope as family  # noqa: E402 — the stubbed role_policies* import (#2604-safe)

# #416 / ADR-117: deploy-critical lane — an IAM narrowing that drifts from the code fails soft.
pytestmark = pytest.mark.deploy_critical

REPO = Path(__file__).resolve().parent.parent
MCP_STACK = REPO / "cdk" / "stacks" / "mcp_stack.py"
ARN_HEAD = "arn:aws:secretsmanager:us-west-2:205930651321:secret:"
EXACT = "-??????"

SERVER = "life-platform-mcp"
WARMER = "life-platform-mcp-warmer"

#: function → the complete set of secrets its role may read. Evidence: the CODE leg below.
EXPECTED = {
    SERVER: {"life-platform/mcp-api-key", "life-platform/todoist", "life-platform/hevy-write"},
    WARMER: {"life-platform/habitify", "life-platform/todoist", "life-platform/hevy-write"},
}

_SECRET_VERBS = ("secretsmanager:",)


def _secret_names(resources) -> set:
    """Secret names from grant resources; a non-exact (`name*`) or foreign resource is returned verbatim
    so the equality assertion names it."""
    out = set()
    for res in resources:
        res = str(res)
        if res.startswith(ARN_HEAD) and res.endswith(EXACT) and "*" not in res:
            out.add(res[len(ARN_HEAD) : -len(EXACT)])
        else:
            out.add(res)
    return out


def _statement_secrets(statements) -> set:
    out = set()
    for st in statements:
        if any(str(a).lower().startswith(_SECRET_VERBS) for a in getattr(st, "actions", [])):
            out |= _secret_names(getattr(st, "resources", []))
    return out


# ── CALL SITE ────────────────────────────────────────────────────────────────────────────


def _module_constants(tree: ast.Module) -> dict:
    consts = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if isinstance(node.value, ast.Constant):
                consts[node.targets[0].id] = node.value.value
    return consts


def _call_site_roles() -> dict:
    """function name → (policy function name, literal kwargs) for every create_platform_lambda in mcp_stack.py."""
    tree = ast.parse(MCP_STACK.read_text(encoding="utf-8"))
    consts = _module_constants(tree)
    out = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "create_platform_lambda"):
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        fn_node = kw.get("function_name")
        name = consts.get(fn_node.id) if isinstance(fn_node, ast.Name) else getattr(fn_node, "value", None)
        call = kw.get("custom_policies")
        assert isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute), f"{name}: custom_policies is not a policy-function call"
        assert not call.args, f"{name}: positional args to {call.func.attr}() — the flag must be named"
        kwargs = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
        out[name] = (call.func.attr, kwargs)
    return out


def _call_site_secrets() -> dict:
    out = {}
    for name, (policy_fn, kwargs) in _call_site_roles().items():
        fn = next((getattr(m, policy_fn) for m in family.ROLE_POLICY_MODULES if callable(getattr(m, policy_fn, None))), None)
        assert fn is not None, f"{name}: {policy_fn}() is defined by no role_policies* module"
        out[name] = _statement_secrets(fn(**kwargs))
    return out


def test_each_mcp_role_holds_exactly_the_secrets_its_code_reads():
    sites = _call_site_roles()
    assert set(sites) == {SERVER, WARMER}, f"mcp_stack.py's create_platform_lambda sites changed: {sorted(sites)}"
    assert sites[SERVER] == ("mcp_server", {}), f"the server must use the default (request-serving) role: {sites[SERVER]}"
    assert sites[WARMER] == ("mcp_server", {"serves_requests": False}), f"the warmer must pass serves_requests=False: {sites[WARMER]}"
    got = _call_site_secrets()
    assert got == EXPECTED, f"MCP role secrets drifted from the code's readers (#5513 g):\n  got      {got}\n  expected {EXPECTED}"


# ── TEMPLATE ─────────────────────────────────────────────────────────────────────────────

_SYNTH = r"""
import json, os, sys
cdk_dir, out_dir, asset_dir = sys.argv[1:4]
sys.path.insert(0, cdk_dir)
sys.path.insert(0, os.path.join(os.path.dirname(cdk_dir), "deploy"))
import build_bundle
build_bundle.stage_mcp = lambda *a, **k: None  # never write cdk/_mcp_staging inside the checkout
import aws_cdk as cdk
from aws_cdk import aws_lambda
from aws_cdk.assertions import Template
_from_asset = aws_lambda.Code.from_asset
aws_lambda.Code.from_asset = staticmethod(lambda *a, **k: _from_asset(asset_dir))
from stacks.mcp_stack import McpStack
app = cdk.App(outdir=out_dir)
stack = McpStack(app, "LifePlatformMcp", env=cdk.Environment(account="205930651321", region="us-west-2"), table=None, bucket=None)
res = Template.from_stack(stack).to_json()["Resources"]

def _secret_resources(doc):
    out = []
    for st in doc.get("Statement", []):
        acts = st.get("Action", [])
        acts = [acts] if isinstance(acts, str) else acts
        if st.get("Effect") == "Allow" and any(a.startswith("secretsmanager:") for a in acts):
            r = st.get("Resource", [])
            out += [r] if isinstance(r, str) else r
    return out

by_role = {}
for lid, r in res.items():
    if r["Type"] == "AWS::IAM::Policy":
        for role in r["Properties"].get("Roles", []):
            by_role.setdefault(role["Ref"], []).extend(_secret_resources(r["Properties"]["PolicyDocument"]))
    elif r["Type"] == "AWS::IAM::Role":
        for p in r["Properties"].get("Policies", []) or []:
            by_role.setdefault(lid, []).extend(_secret_resources(p["PolicyDocument"]))
out = {}
for r in res.values():
    if r["Type"] == "AWS::Lambda::Function" and "FunctionName" in r["Properties"]:
        role = r["Properties"]["Role"]["Fn::GetAtt"][0]
        out[r["Properties"]["FunctionName"]] = sorted(by_role.get(role, []))
print(json.dumps(out))
"""


@pytest.fixture(scope="module")
def synthesized_secrets(tmp_path_factory):
    # A fresh interpreter: under xdist another test may have stubbed `aws_cdk` in this one.
    probe = subprocess.run([sys.executable, "-c", "import aws_cdk"], capture_output=True, text=True, timeout=120)
    if probe.returncode != 0:
        pytest.skip("aws_cdk is not importable here; the CALL SITE leg is the gate, the CDK job synthesizes for real")
    tmp = tmp_path_factory.mktemp("synth5513")
    script = tmp / "synth_5513.py"
    script.write_text(_SYNTH, encoding="utf-8")
    asset = tmp / "asset"
    asset.mkdir()
    (asset / "mcp_server.py").write_text("def lambda_handler(event, context):\n    return None\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script), str(REPO / "cdk"), str(tmp / "out"), str(asset)],
        cwd=str(tmp),
        capture_output=True,
        text=True,
        timeout=600,
        env={**os.environ, "JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION": "1"},
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_the_synthesized_mcp_roles_hold_exactly_those_secrets(synthesized_secrets):
    got = {fn: _secret_names(res) for fn, res in synthesized_secrets.items() if fn in EXPECTED}
    assert set(got) == set(EXPECTED), f"synth did not produce both MCP functions: {sorted(synthesized_secrets)}"
    assert got == EXPECTED, f"synthesized MCP role secrets (#5513 g):\n  got      {got}\n  expected {EXPECTED}"


# ── CODE: the two usage assumptions ──────────────────────────────────────────────────────

_MCP_SOURCES = sorted((REPO / "mcp").rglob("*.py")) + [REPO / "mcp_server.py"]

#: The transport-auth functions of mcp/handler.py — the ONLY places the API key is read.
_API_KEY_READERS = {
    "_get_bearer_token",  # the static HMAC-derived Bearer
    "_get_authorize_passcode",  # /authorize passcode
    "_issue_approval_cookie",  # remembered-browser cookie (mint)
    "_approval_cookie_valid",  # remembered-browser cookie (check)
    "_token_api_key",  # /token: the refresh-token HMAC (refresh_token_digest, #6640)
    "handle_bridge_invoke",  # the bridge x-api-key
}


def _enclosing_functions(tree: ast.Module, names: set) -> list[tuple[str, int]]:
    """(enclosing function, line) for every Load of a name in `names` (bare or attribute)."""
    hits = []

    def visit(node, owner):
        for child in ast.iter_child_nodes(node):
            here = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner
            is_ref = (isinstance(child, ast.Name) and child.id in names and isinstance(child.ctx, ast.Load)) or (
                isinstance(child, ast.Attribute) and child.attr in names
            )
            if is_ref:
                hits.append((owner, child.lineno))
            visit(child, here)

    visit(tree, "<module>")
    return hits


def test_only_the_transport_auth_reads_the_mcp_api_key():
    offenders, seen = [], set()
    for path in _MCP_SOURCES:
        rel = path.relative_to(REPO).as_posix()
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        for owner, line in _enclosing_functions(tree, {"get_api_key", "API_SECRET_NAME", "_token_api_key"}):
            if rel == "mcp/core.py" and owner == "get_api_key":
                continue  # the accessor itself
            if rel == "mcp/handler.py" and owner in _API_KEY_READERS | {"_handle_token", "_handle_refresh_grant"}:
                seen.add(owner)
                continue
            offenders.append(f"{rel}:{line} in {owner}()")
        if "mcp-api-key" in text and rel != "mcp/config.py":
            offenders.append(f"{rel}: names the mcp-api-key secret directly")
    assert (
        not offenders
    ), "a new reader of life-platform/mcp-api-key outside the request transport (the warmer has no grant):\n  " + "\n  ".join(offenders)
    assert seen >= _API_KEY_READERS, f"the reader census went blind — expected every transport reader, saw {sorted(seen)}"


def test_only_the_warmer_only_titration_leg_reads_habitify():
    from_band, from_sync, from_leg, named = [], [], [], []
    for path in _MCP_SOURCES:
        rel = path.relative_to(REPO).as_posix()
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        if "life-platform/habitify" in text:
            named.append(rel)
        from_band += [(rel, o) for o, _ in _enclosing_functions(tree, {"band_description"})]
        from_sync += [(rel, o) for o, _ in _enclosing_functions(tree, {"_sync_band_description"})]
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "mcp.titration_leg":
                from_leg += [(rel, a.name) for a in node.names]
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "titration_leg"
                and node.attr in {"run", "nightly_leg", "_sync_band_description"}
            ):
                from_leg.append((rel, f"titration_leg.{node.attr}"))
    assert not named, f"an MCP module names the habitify secret directly (the server has no grant): {named}"
    assert from_band and set(from_band) == {("mcp/titration_leg.py", "_sync_band_description")}, from_band
    assert from_sync and set(from_sync) == {("mcp/titration_leg.py", "run")}, from_sync
    # titration_leg.run is reached only through nightly_leg, which only the nightly pre-draft imports.
    assert set(from_leg) == {("mcp/nightly_predraft.py", "nightly_leg")}, from_leg
    # The pre-draft is a privileged job: invoke_gate refuses it on any function but the warmer.
    gate = ast.parse((REPO / "mcp" / "invoke_gate.py").read_text(encoding="utf-8"))
    consts = {
        n.targets[0].id: ast.literal_eval(n.value)
        for n in gate.body
        if isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and isinstance(n.value, (ast.Constant, ast.Tuple))
    }
    assert "nightly_predraft" in consts["PRIVILEGED_JOBS"] and consts["WARMER_FUNCTION_NAME"] == WARMER
