#!/usr/bin/env python3
"""scripts/platform_model_alarms.py — the system model's alarm plane (#2845 → #3314).

Split out of scripts/generate_platform_model.py behind the same entrypoint
(``extract_alarms``) when the generator crossed the 1200-line module ceiling (#1665);
nothing here is reachable except through the generator. The plane: every CDK-defined
alarm — the deploy/alarm_discovery.py NAME inventory (#795/#934) plus composite
alarms — with its SNS routing class traced through the stack, a local factory's body
under the call's own arguments, a helper the alarm variable is handed to, or the
paved-road constructor's ADR-050 call-site contract. See ``extract_alarms`` below.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


# ── #3423: the reader-audience facet ──────────────────────────────────────────
#
# `ai-canary-overall` went ALARM 2026-08-31 09:22 PT (the #3413 board-504 P1) and
# sat lit ~31h across launch day because it was under the citation gate's 72h bar
# and nothing routed it to a human sooner — "immediate detection, ~31h escalation.
# The canary worked; nothing read it." (docs/INCIDENT_LOG.md row). The fix is an
# audience-conditional bar in the check_alarm_citations.py / remediation/agent.py
# family (both readers of `model/platform_model.json`'s alarms plane): a
# reader-audience alarm escalates on FIRST red, everything else keeps the 72h bar.
#
# The facet is a CURATED registry, not a derivation from stack/routing/name —
# same shape as `docs/alarm_citations.json` ("hand-maintained the same way
# remediation/agent.py's MANUAL_ROTATION_SECRETS is — citations are asserted by
# an operator, not pattern-matched out of prose"). "Reader-audience" is a
# judgment about blast radius (does this alarm's failure reach a real reader of
# averagejoematt.com?), which a stack name or an SNS topic cannot answer on its
# own — `ai-canary-overall` itself is proof: it is declared in monitoring_stack,
# not serve_stack, and a stack-keyed derivation would have missed the very alarm
# that motivated this facet. Every entry below is asserted with its blast-radius
# reasoning, and the alarm NAME must round-trip through the real CDK-derived
# inventory (tests/test_reader_audience_alarms.py fails loudly on a typo/rename —
# the same discipline the citation registry enforces for `#N` references).
#
# Considered and DECLINED (documented so the omission is a ruling, not a gap):
#   * `email-subscriber-errors`, `life-platform-og-image-errors` (web_stack) — a
#     broken share-card or a failed subscribe email is reader-adjacent, but the
#     blast radius is one interaction at a time, not the live site; conservative
#     call, stays on the 72h bar.
#   * `life-platform-canary-ddb-failure` / `-mcp-failure` / `-s3-failure` /
#     `-anthropic-failure` / `-subscribe-residue` / `-subscribe-cleanup-failure`
#     (operational_stack, REL-4) — internal STORE/SERVE round-trip health (DDB,
#     S3, the MCP Function URL used by Claude Desktop/claude.ai, never a public
#     reader path); stays on the 72h bar.
#   * `site-api-p95-latency-high` (serve_stack) — UNTAGGED by #5821 (owner ruling
#     2026-11-11). A single 5-minute p95 >= 5 s on a low-traffic Lambda is mostly a few
#     cold loads (16 of 16 episodes in the week to 2026-11-11 cleared within one period);
#     ADR-052 puts latency on the digest. It stays as the digest-only early signal, and
#     the reader-facing claim moved to `site-api-p95-latency-sustained` (3 of 3 periods).
#
# Unlisted alarms default to no `audience` facet at all (absent, not
# `"internal"`) — the same "unlisted = default by omission" convention the
# privacy plane already uses (see generate_platform_model.py's module docstring,
# "privacy rows exist only where the registry declares a NON-default tier").
READER_AUDIENCE_ALARMS: dict[str, str] = {
    "ai-canary-overall": (
        "the public-AI quality canary (ai_quality_canary_lambda.py: 'standing eyes on "
        "the public AI') invokes site-api-ai directly with probes against /api/ask and "
        "/api/board_ask — the exact alarm that sat lit ~31h through the #3413 board-504 "
        "incident this facet exists to fix."
    ),
    "ai-canary-blind": (
        "same LifePlatform/AICanary probe family as ai-canary-overall — fires when the "
        "probe itself cannot reach the reader-facing /api/ask, /api/board_ask endpoints "
        "(distinguishes 'the watcher is broken' from 'the answers are bad', but both "
        "states mean the reader-facing AI surface is unwatched)."
    ),
    "ai-canary-heartbeat": (
        "dead-man's-switch on the same public-AI canary — a missed heartbeat means the "
        "reader-facing AI watch has gone dark, silently, exactly the failure mode #3413 "
        "hid inside."
    ),
    "site-api-errors": "serve_stack (CLAUDE.md: 'public serving path — site-api + site-api-ai, #793') — general error rate serving averagejoematt.com readers.",
    "site-api-handled-5xx": "serve_stack — 5xx served directly to a reader's browser/API client.",
    "site-api-ai-errors": "serve_stack — errors on the reader-facing AI endpoints (/api/ask, /api/board_ask).",
    "site-api-ai-throttles": "serve_stack — throttling a reader hits directly on the AI endpoints.",
    "site-api-content-filter-fallback": "serve_stack — the reader-facing AI content-filter fallback path.",
    "site-api-invocation-spike": "serve_stack — an invocation spike on the reader-facing API (capacity/DoS blast radius reaches readers).",
    "site-api-p95-latency-sustained": (
        "serve_stack — p95 latency a reader directly experiences loading the site, held for 15 minutes "
        "(3 of 3 five-minute periods, #5821); the single-period `site-api-p95-latency-high` is its digest-only "
        "early signal and carries no audience tag."
    ),
    "site-api-throttles": "serve_stack — throttling a reader hits directly on the public API.",
}

# ── #5821: the facet split into an ESCALATION tag and a ROUTING tag ───────────
#
# Until #5821 membership of READER_AUDIENCE_ALARMS meant two things at once: the first-red
# escalation bar (#3423 — the /wrap citation gate and remediation/agent.py's
# aged_alarm_escalations) AND a second SNS action on the urgent topic (#3499,
# cdk/stacks/reader_audience.py). docs/PROPORTIONALITY.md's #3499 row named the trigger for
# splitting them: "if `site-api-invocation-spike` sends more urgent mail in any 30-day window
# than the other ten members combined … split the facet into an escalation tag and a routing
# tag". It fired: 51 urgent emails in the 7 days to 2026-11-11 against 16 for every other
# member combined (describe-alarm-history), and the remediation dispatcher logged every one of
# them as "non-urgent alarm … daily sweep will handle" — the email was a duplicate of a digest
# line. Owner ruling 2026-11-11 (#5821): the spike alarm keeps its escalation tag and its
# digest action, and loses the urgent route.
#
# A name listed here MUST also be in READER_AUDIENCE_ALARMS (it keeps the escalation tag);
# being listed here only withholds the urgent SNS action. The value is the routing ruling.
READER_AUDIENCE_DIGEST_ONLY: dict[str, str] = {
    "site-api-invocation-spike": (
        "#5821 (owner ruling 2026-11-11) — a traffic counter, not a broken door: 200/5 min is about "
        "the p95 of ordinary 5-minute traffic, so it flapped 51 times in 7 days and every email "
        "duplicated a digest line. Escalation on first red is kept; the urgent email is not."
    ),
}


def urgent_routed_reader_alarms() -> frozenset[str]:
    """The facet members that ALSO publish to the urgent topic (#3499 minus #5821's split)."""
    return frozenset(READER_AUDIENCE_ALARMS) - frozenset(READER_AUDIENCE_DIGEST_ONLY)


def _resolve_str(node: ast.AST, consts: dict[str, str]) -> str | None:
    from generate_platform_model import _resolve_str as _impl

    return _impl(node, consts)


def _module_str_consts(tree: ast.Module) -> dict[str, str]:
    from generate_platform_model import _module_str_consts as _impl

    return _impl(tree)


def _topic_class(name: str) -> str:
    lowered = name.lower()
    if "paging" in lowered:
        return "paging"
    if "digest" in lowered:
        return "digest"
    return "urgent"


_ALARM_CONSTRUCTS = frozenset({"Alarm", "create_alarm", "CfnAlarm"})
# The paved-road constructor (#2846) also builds alarms, but its routing posture is the
# ADR-050 `digest=`/`alerts_topic=` call-site contract — resolved from the CALL below, not
# by symbolically executing the constructor body (cdk/stacks/lambda_enrollment.py's
# resolve_alarm_shape owns that two-hop proof).
_CONSTRUCTOR_NAME = "create_platform_lambda"


def _called_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return None


def _stack_trees() -> dict[str, ast.Module]:
    return {p.stem: ast.parse(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "cdk" / "stacks").glob("*.py"))}


def _stack_functions(trees: dict[str, ast.Module]) -> dict[str, tuple[str, ast.FunctionDef]]:
    """Every function def across the stacks, NESTED ones included — monitoring_stack's
    `_alarm` / `_heartbeat_alarm` and operational_stack's `_canary_alarm` are closures
    inside `__init__`. name → (stack, def). Names are unique across the stacks today;
    tests/test_boot_contract_3314.py pins that, because a collision would silently
    route one stack's alarms by another stack's helper."""
    out: dict[str, tuple[str, ast.FunctionDef]] = {}
    for stack, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                out[node.name] = (stack, node)
    return out


def _is_alarm_factory(fn: ast.FunctionDef) -> bool:
    """A function that constructs a metric alarm itself (so a CALL to it declares one).
    Methods (`self` first) are excluded — a stack's `__init__` builds alarms but nobody
    calls it by name; treating it as a factory would let `super().__init__(...)` declare."""
    if fn.args.args and fn.args.args[0].arg == "self":
        return False
    return fn.name != _CONSTRUCTOR_NAME and any(isinstance(n, ast.Call) and _called_name(n) in _ALARM_CONSTRUCTS for n in ast.walk(fn))


def _bind_call(fn: ast.FunctionDef, call: ast.Call) -> dict[str, ast.AST | None]:
    """parameter → the expression bound at this call site (kwargs > positional > default)."""
    params = [a.arg for a in fn.args.args]
    defaults = dict(zip(params[len(params) - len(fn.args.defaults) :], fn.args.defaults))
    bound: dict[str, ast.AST | None] = {p: defaults.get(p) for p in params}
    for p, arg in zip(params, call.args):
        bound[p] = arg
    for kw in call.keywords:
        if kw.arg is not None:
            bound[kw.arg] = kw.value
    return bound


def _truthy(expr: ast.AST | None, bound: dict) -> bool | None:
    """Static truthiness under a call binding; None = undecidable at AST time."""
    if expr is None:
        return None
    if isinstance(expr, ast.Constant):
        return bool(expr.value)
    if isinstance(expr, ast.Name) and expr.id in bound:
        inner = bound[expr.id]
        return _truthy(inner, {}) if isinstance(inner, ast.Constant) else None
    # `<param> is not None` / `<param> is None` — decidable when the call binds the
    # parameter to a literal or to a caller variable (a construct handle is never None).
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], (ast.Is, ast.IsNot)):
        left, right = expr.left, expr.comparators[0]
        if isinstance(left, ast.Name) and left.id in bound and isinstance(right, ast.Constant) and right.value is None:
            inner = bound[left.id]
            if inner is None or (isinstance(inner, ast.Constant) and inner.value is None):
                is_none = True
            elif isinstance(inner, (ast.Name, ast.Attribute, ast.Call)):
                is_none = False
            else:
                return None
            return (not is_none) if isinstance(expr.ops[0], ast.IsNot) else is_none
    return None


def _topic_ids(tree: ast.Module) -> dict[str, str]:
    """local var → construct id for `<var> = sns.Topic.from_topic_arn(scope, "<Id>", …)`,
    so a helper's `topic` variable classifies by the id it was imported under."""
    ids: dict[str, str] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
            continue
        if isinstance(node.value, ast.Call) and _called_name(node.value) == "from_topic_arn":
            args = node.value.args
            if len(args) >= 2 and isinstance(args[1], ast.Constant) and isinstance(args[1].value, str):
                ids[node.targets[0].id] = args[1].value
    return ids


def _topic_of(expr: ast.AST, bound: dict, topic_ids: dict[str, str]) -> set[str]:
    """Routing classes of the topic expression inside `SnsAction(<expr>)`."""
    if isinstance(expr, ast.IfExp):
        t = _truthy(expr.test, bound)
        if t is None:
            return {"unresolved"}
        return _topic_of(expr.body if t else expr.orelse, bound, topic_ids)
    if isinstance(expr, ast.Name):
        inner = bound.get(expr.id)
        if isinstance(inner, (ast.Name, ast.Attribute)):
            return _topic_of(inner, {}, topic_ids)
        return {_topic_class(topic_ids.get(expr.id, expr.id))}
    if isinstance(expr, ast.Attribute):
        return {_topic_class(expr.attr)}
    return {"unresolved"}


def _routing_in(fn: ast.FunctionDef, bound: dict, receiver: str | None, topic_ids: dict[str, str]) -> set[str]:
    """Routing classes reached by `add_alarm_action` inside `fn` under `bound` — on the
    parameter `receiver` when given (a helper routing an alarm it was handed), else on
    any local (a factory routing the alarm it built). Honors top-level `if <param>:`
    guards: an undecidable guard reads `unresolved`, never a guess."""
    classes: set[str] = set()

    def visit(stmts: list, ok: bool | None) -> None:
        nonlocal classes
        for stmt in stmts:
            if isinstance(stmt, ast.If):
                t = _truthy(stmt.test, bound)
                visit(stmt.body, None if t is None else (t and ok is not False))
                visit(stmt.orelse, None if t is None else ((not t) and ok is not False))
                continue
            for sub in ast.walk(stmt):
                if not (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "add_alarm_action"):
                    continue
                if receiver is not None and not (isinstance(sub.func.value, ast.Name) and sub.func.value.id == receiver):
                    continue
                if ok is False:
                    continue
                if ok is None:
                    classes.add("unresolved")
                    continue
                if sub.args and isinstance(sub.args[0], ast.Call) and sub.args[0].args:
                    classes |= _topic_of(sub.args[0].args[0], bound, topic_ids)

    visit(fn.body, True)
    return classes


def _join_routing(classes: set[str]) -> str:
    return "+".join(sorted(classes)) if classes else "unresolved"


def _load_alarm_discovery():
    """deploy/alarm_discovery.py by path — the #795/#934 alarm-NAME inventory (loop-multiplied
    f-string names, the paved-road constructor's conditional per-Lambda alarms, the
    `shared = dict(...)` kwargs-spread resolver). One enumeration authority, not two: the
    model seeds its alarm plane from it and ADDS routing; the contract test pins the union."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("_alarm_discovery_for_model", ROOT / "deploy" / "alarm_discovery.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _expand_template(template: str, node: ast.AST, parents: dict) -> list[str]:
    """Resolve `{var}` placeholders against enclosing `for var in (<literals>)` loops
    (monitoring_stack's ingest-auth / consecutive-failures / kill-switch loops). A
    placeholder with no literal loop stays unresolved — returned as no names, never a guess."""
    names = [template]
    cur = node
    while "{" in "".join(names) and cur is not None:
        cur = parents.get(id(cur))
        if isinstance(cur, ast.For) and isinstance(cur.target, ast.Name):
            var = "{" + cur.target.id + "}"
            if any(var in n for n in names) and isinstance(cur.iter, (ast.Tuple, ast.List, ast.Set)):
                elts = [e.value for e in cur.iter.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                if len(elts) == len(cur.iter.elts):
                    names = [n.replace(var, e) for n in names for e in elts]
    return [] if any("{" in n for n in names) else names


def _alarm_names_of(expr: ast.AST | None, consts: dict[str, str], node: ast.AST, parents: dict) -> list[str]:
    """The literal alarm name(s) an expression declares at this call site."""
    if expr is None:
        return []
    resolved = _resolve_str(expr, consts)
    if resolved is None:
        return []
    return _expand_template(resolved, node, parents) if "{" in resolved else [resolved]


def _factory_alarm_names(fn: ast.FunctionDef, bound: dict, consts: dict[str, str], node: ast.AST, parents: dict) -> list[str]:
    """The alarm name(s) a factory call declares: its `alarm_name`/`aname` parameter, else
    the first literal positional that looks like an alarm name (has a dash) — the same
    heuristic lambda_enrollment.alarm_coverage uses. Loop-templated names expand."""
    for param in ("alarm_name", "aname"):
        if param in bound and bound[param] is not None:
            return _alarm_names_of(bound[param], consts, node, parents)
    for val in bound.values():
        if isinstance(val, ast.Constant) and isinstance(val.value, str) and "-" in val.value:
            return [val.value]
    return []


def extract_alarms(include_unbuilt: bool = False) -> dict[str, dict]:
    """The alarm plane: every CDK-defined alarm with its routing class (#3314).

    The NAME inventory is deploy/alarm_discovery.py's (#795/#934 — the same count
    `check_doc_facts` holds every doc to): direct declarations, positional local-factory
    calls (`_alarm`/`_heartbeat_alarm`/`_canary_alarm`, including the `for _src in (…)`
    loops whose names are f-strings over a literal iterable), and the paved-road
    constructor's per-Lambda error alarm where it is actually created. This extractor
    adds what the inventory does not carry: `composite_alarm_name=` declarations (kind
    `composite`, members traced through `AlarmRule.from_alarm(<var>)`) and the SNS
    ROUTING class of each alarm — traced through `<var>.add_alarm_action(SnsAction(…))`
    in the stack, through a factory body under that call's own arguments (`to_digest=`,
    `page=`, the def's defaults), through a helper the alarm variable is handed to
    (`add_web_alarms(self, a, b)`), or through the constructor's ADR-050 call-site
    contract (`digest=True` + a `digest_topic` → digest, else the alerts topic).
    `via-composite` = the member routes nowhere itself; its composite does. A name the
    inventory holds that no trace reached is kept with routing `unresolved` — stated,
    never guessed. An alarm behind a CDK context setting that is off (`ALARMS_BUILT_WHEN`,
    #6747) is not live, so it is left out unless `include_unbuilt`. The first slice (#2845) modeled 50 of these; the operator boots on
    all of them.
    """
    ad = _load_alarm_discovery()
    inventory = ad._auto_discover_alarm_names_by_stack() or {}
    trees = _stack_trees()
    functions = _stack_functions(trees)
    factories = {name for name, (_, fn) in functions.items() if _is_alarm_factory(fn)}
    topic_ids_by_stack = {stack: _topic_ids(tree) for stack, tree in trees.items()}
    alarms: dict[str, dict] = {}
    for stack, tree in trees.items():
        consts = _module_str_consts(tree)
        topic_ids = topic_ids_by_stack[stack]
        parents = {id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        dict_assignments = ad._collect_dict_assignments(tree)
        here: dict[str, dict] = {}
        var_to_alarms: dict[str, list[str]] = {}  # a loop-bound variable names several alarms
        rule_vars: dict[str, set[str]] = {}

        def _members(expr: ast.AST) -> list[str]:
            found: set[str] = set()
            for sub in ast.walk(expr):
                if isinstance(sub, ast.Name):
                    found.update(var_to_alarms.get(sub.id, []))
                    found |= rule_vars.get(sub.id, set())
            return sorted(found)

        # Pass 1 — declarations (all idioms) + the variable each is bound to.
        for node in ast.walk(tree):
            assigned = None
            call = node
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Call)
            ):
                assigned, call = node.targets[0].id, node.value
            if not isinstance(call, ast.Call):
                continue
            kwargs = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            called = _called_name(call)
            names: list[str] = []
            rec: dict | None = None
            if "composite_alarm_name" in kwargs:
                names = _alarm_names_of(kwargs["composite_alarm_name"], consts, call, parents)
                rec = {"stack": stack, "kind": "composite", "routing": "unresolved", "via": "declaration", "members": []}
                if kwargs.get("alarm_rule") is not None:
                    rec["members"] = _members(kwargs["alarm_rule"])
            elif called == _CONSTRUCTOR_NAME:
                if ad._create_platform_lambda_makes_alarm(call, dict_assignments):
                    resolved = ad._resolve_platform_lambda_alarm_name(call, dict_assignments)
                    names = [resolved] if resolved else []
                    dg = ad._resolve_kwarg_value(call, "digest", dict_assignments)
                    dt = ad._resolve_kwarg_value(call, "digest_topic", dict_assignments)
                    to_digest = isinstance(dg, ast.Constant) and dg.value is True and dt is not None and not ad._is_none_literal(dt)
                    rec = {
                        "stack": stack,
                        "kind": "metric",
                        "routing": "digest" if to_digest else "urgent",
                        "via": f"constructor:{_CONSTRUCTOR_NAME}",
                    }
            elif called in factories:
                fstack, fn = functions[called]
                bound = _bind_call(fn, call)
                names = _factory_alarm_names(fn, bound, consts, call, parents)
                rec = {
                    "stack": stack,
                    "kind": "metric",
                    "routing": _join_routing(_routing_in(fn, bound, None, topic_ids_by_stack[fstack])),
                    "via": f"factory:{called}",
                }
            elif "alarm_name" in kwargs:
                names = _alarm_names_of(kwargs["alarm_name"], consts, call, parents)
                # ADR-050 call-site contract on a non-constructor helper: an explicit
                # digest= flag routes to the digest (True) or urgent (False) topic.
                routing = "unresolved"
                dg = kwargs.get("digest")
                if isinstance(dg, ast.Constant) and isinstance(dg.value, bool):
                    routing = "digest" if dg.value else "urgent"
                rec = {"stack": stack, "kind": "metric", "routing": routing, "via": "declaration"}
            if names and rec is not None:
                for name in names:
                    here[name] = dict(rec)
                if assigned:
                    var_to_alarms[assigned] = list(names)
            elif assigned and called == "from_alarm" and call.args and isinstance(call.args[0], ast.Name):
                members = var_to_alarms.get(call.args[0].id)
                if members:
                    rule_vars[assigned] = set(members)
        # Composite members are only resolvable once every variable is known.
        for name, rec in here.items():
            if rec["kind"] == "composite" and not rec["members"]:
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    kwargs = {kw.arg: kw.value for kw in node.keywords if kw.arg}
                    if "composite_alarm_name" in kwargs and _resolve_str(kwargs["composite_alarm_name"], consts) == name:
                        if kwargs.get("alarm_rule") is not None:
                            rec["members"] = _members(kwargs["alarm_rule"])
        # Pass 2 — routing traced through the stack's own add_alarm_action calls.
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_alarm_action"):
                continue
            if not (isinstance(node.func.value, ast.Name) and node.func.value.id in var_to_alarms):
                continue
            for alarm_name in var_to_alarms[node.func.value.id]:
                if alarm_name in here and node.args and isinstance(node.args[0], ast.Call) and node.args[0].args:
                    classes = _topic_of(node.args[0].args[0], {}, topic_ids)
                    prior = set() if here[alarm_name]["routing"] == "unresolved" else set(here[alarm_name]["routing"].split("+"))
                    here[alarm_name]["routing"] = _join_routing(prior | classes)
        # Pass 3 — routing through a helper the alarm VARIABLE is handed to
        # (web_stack → web_alarms.add_web_alarms(self, subscriber_alarm, og_alarm)).
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _called_name(node) not in functions or _called_name(node) in factories:
                continue
            hstack, helper = functions[_called_name(node)]
            bound = _bind_call(helper, node)
            for param, val in bound.items():
                if not (isinstance(val, ast.Name) and val.id in var_to_alarms):
                    continue
                classes = _routing_in(helper, bound, param, topic_ids_by_stack[hstack])
                for alarm_name in var_to_alarms[val.id]:
                    if alarm_name in here and classes:
                        here[alarm_name]["routing"] = _join_routing(classes)
                        here[alarm_name]["via"] = f"helper:{helper.name}"
        # Members of a composite that route nowhere themselves route via the composite.
        for name, rec in here.items():
            if rec["kind"] == "composite":
                for member in rec["members"]:
                    if member in here and here[member]["routing"] == "unresolved":
                        here[member]["routing"] = "via-composite"
                    if member in here:
                        here[member].setdefault("composites", []).append(name)
        # The inventory is the floor: a name it holds that no trace reached is kept, unresolved.
        for name in inventory.get(stack, []):
            here.setdefault(name, {"stack": stack, "kind": "metric", "routing": "unresolved", "via": "alarm_discovery-only (untraced)"})
        if not include_unbuilt:
            for name in ad._unbuilt_alarm_names(tree):
                here.pop(name, None)
        alarms.update(here)
    _attach_reader_audience(alarms)
    return alarms


def _attach_reader_audience(alarms: dict[str, dict]) -> None:
    """#3423/#3499/#5821: overlay the curated reader-audience facet onto the traced alarms (mutates)."""
    # #3423: attach the curated reader-audience facet — a name the registry holds
    # that no CDK-derived alarm matches is a typo/rename and must not be dropped
    # silently (tests/test_reader_audience_alarms.py pins the same invariant against
    # the real inventory; this assertion catches it at generation time too, the same
    # "stated, never guessed" posture as the rest of this module).
    stray = sorted(set(READER_AUDIENCE_DIGEST_ONLY) - set(READER_AUDIENCE_ALARMS))
    assert (
        not stray
    ), f"READER_AUDIENCE_DIGEST_ONLY names {stray}, which carry no READER_AUDIENCE_ALARMS tag — the split only withholds a route"
    for name, ruling in READER_AUDIENCE_ALARMS.items():
        assert name in alarms, f"READER_AUDIENCE_ALARMS names {name!r}, which is not a CDK-declared alarm — typo or rename?"
        alarms[name]["audience"] = "reader"
        alarms[name]["audience_ruling"] = ruling
        # #3499: the facet is now a ROUTING rule as well as an escalation-bar rule.
        # cdk/stacks/reader_audience.py::route_reader_audience gives every member the
        # urgent SNS action on top of whatever ADR-052 class its declaration asks for, and
        # cdk/app.py fails the synth if one is missed. That action is attached by a shared
        # helper — called from inside monitoring_stack's `_alarm` factory body and from a
        # (name, construct) loop in serve_stack — which none of the three AST passes above
        # can trace to a literal alarm name. Traced HERE instead, from the registry that
        # decides it. A routing plane that reported these as digest-only would understate
        # the very escalation path #3499 landed, which is the class of quiet wrongness
        # this whole plane exists to prevent. Held against the REAL synthesized template
        # by tests/test_reader_audience_urgent_routing_3499.py, so this can never become a
        # claim the CDK does not honour.
        # #5821: an escalate-only member (READER_AUDIENCE_DIGEST_ONLY) keeps the tag but not
        # the urgent route, so its declared routing stands and the ruling is carried along.
        if name in READER_AUDIENCE_DIGEST_ONLY:
            alarms[name]["audience_routing_ruling"] = READER_AUDIENCE_DIGEST_ONLY[name]
            continue
        prior = set() if alarms[name]["routing"] == "unresolved" else set(alarms[name]["routing"].split("+"))
        alarms[name]["routing"] = _join_routing(prior | {"urgent"})
