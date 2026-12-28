#!/usr/bin/env python3
"""
tests/test_mcp_registry.py — MCP registry integrity linter.

Prevents "registered but never implemented" bugs from reaching production.
Tonight's crash loop (2026-03-11) was caused by 4 such bugs stacked on top
of each other, each hidden behind the one before it.

Validates (all offline — no AWS credentials needed):
  R1  Every `from mcp.X import *` in registry.py resolves to a real file
  R2  Every "fn" value in TOOLS dict maps to a function defined in that module
  R3  Every tool has name, description, inputSchema in its schema
  R4  No duplicate tool names
  R5  Tool count in expected range (alerts on unexpected changes)

Run:  python3 -m pytest tests/test_mcp_registry.py -v
      python3 tests/test_mcp_registry.py  (standalone)

v1.0.0 — 2026-03-11 (born from the crash)
"""

import ast
import os
import re
import sys

import pytest
from mcp_registry_ast import registered_tool_names

# #416 / ADR-117: deploy-critical lane (MCP registry integrity — every tool wired).
pytestmark = pytest.mark.deploy_critical

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MCP_DIR = os.path.join(ROOT, "mcp")
REGISTRY_PATH = os.path.join(MCP_DIR, "registry.py")

# Expected tool count range — update when consolidating or adding tools
EXPECTED_MIN_TOOLS = 50  # #395 ER-04 prune (2026-07-08): registry cut 143 -> 60 against 30d usage telemetry
EXPECTED_MAX_TOOLS = (
    100  # #395 held 70; +2 Horizons (#1705); +1 log_coach_calibration (#1481); +1 mark_journal_quote (#1568);
    # +1 audit_coach_dossier (#1387); +1 manage_diary_claims (#1841) — deliberate additions.
    # +5 (#3668): describe_platform_surfaces + get_platform_surface (the index and the waiter — TWO tools
    # covering 59 unreachable owner-relevant endpoints, deliberately NOT 59 tools, because an oversized
    # list is the selection problem the #395 prune existed to solve) + the three hot-path named tools
    # get_experiment_cycle / get_habit_completion / get_platform_cost. See the AUDITED_AT row in
    # docs/MCP_TOOL_AUDIT.md.
    # +1 (#3766): get_exercise_history RESTORED. Pruned by #395 on telemetry from a build
    # period; three live surfaces kept citing it, and on 2026-09-13 the coach reported "no
    # history" for a lift with 12 logged sessions because the only exercise-level tool left
    # read a dark derived layer. See the 2026-09-13 AUDITED_AT row.
    # +1 (#3751): plan_next_session — the deterministic planning stage, so chat and Claude
    # Code author from the same computed constraint block instead of from whatever one
    # chat turn chose to call.
    # +1 (#3692): get_platform_state — the conversational half of /method/state/ (#3691),
    # reading the SAME published artifact the page renders so the spoken answer and the
    # page cannot drift. ONE tool with a `section` argument, deliberately not one tool per
    # joined source: an oversized list is the selection problem the #395 prune existed to
    # solve. Its lines were paid for by extracting the selection prose to
    # mcp/tools_descriptions.py, which dropped registry.py 2453 -> 2106 logical lines.
    # +1 (#4078): manage_pending_writes — chat said "queued pending approval" on four
    # sessions (09-08/18/20/21) and no queue existed, so the writes died with the chat.
    # ONE tool with four actions (enqueue/list/approve/discard), not four tools; its
    # registry lines were paid by moving log_coach_correction's parameter table out.
    # +1 (#4082): get_coach_session_packet — eight chat coaching sessions (09-14..22) each spent
    # 10+ calls re-verifying the same inputs. ONE read returning them together, every field from
    # its canonical function; a `view` on get_training / plan_next_session was ruled out (the
    # packet spans nutrition, recovery and the program, and plan_next_session is at its ceiling).
    # +1 (#4584): log_owner_note — the owner ruled 2026-10-04 that his own words reach the site by email
    # or from his Claude chat; ONE write tool into the store the email door also writes, no read twin.
    # +1 (#5073): get_may_tracker — the owner-only weekly May tracker; a `view` on a shared tool was ruled
    # out because the target date and band must never ride a tool a reader surface or narrative path calls.
    # +1 (#5612): log_advice_link — owner ruling F (2026-11-02): an evidence-only link between ONE logged
    # decision and ONE coach recommendation; the sole writer of the ADVICELINK# family, so it is a tool of
    # its own (the "only the owner write path sets a state" guard needs exactly one writer to name).
    # +1 (#5575): manage_training_phase — the computed phase's status plus the owner's veto and override (the #5574
    # ruling: a proposal takes effect at the next block start unless he vetoes, by an MCP write). Owner-only, so not a
    # `view` on get_training (analytics a narrative path reads); ONE tool with three actions, not three tools.
    # +1 (2026-11-11): get_advice_link_queue — the read-only queue of the coaches' recent asks beside what Matthew
    # recorded (owner-approved coach accountability, 2026-11-12). Not a `view` on get_decisions: it spans the coach
    # partitions, his notes and check-ins, and labelled activity context, and it must stay provably write-free.
    # +1 (#6087): log_challenge_checkin — owner ruling 2026-11-16: a public interaction must never overwrite his
    # challenge record, so the anonymous door lost its write on his row and his own check-in needed an
    # owner-authenticated door. An MCP tool rather than a Site API owner-token route, so the public role holds no
    # write grant on the partition at all.
    # +1 (#6158): manage_coach_recommendation — owner ruling 2026-11-22 §1: the ONE recommendation record
    # (recommendation -> his response -> follow-up -> outcome). Owner-only and the record's sole writer, so a tool of its
    # own; ONE tool with six actions (record / respond / follow_up / outcome / link_correction / list), not six tools.
    # +1 (#6177): manage_chapter_corrections — owner rulings 2026-11-22 §3/§7: a dated public correction to a published
    # chapter, signed by the platform, public only once his approval is recorded ON it. ONE tool, three actions
    # (list/propose/approve); the sole writer of the CHAPTER_CORRECTION# rows, and an MCP door because the approval
    # must be his (the Site API stays read-only for it).
    # +1 (#6208): manage_research_finding — owner rulings 2026-11-22 (epic #6206): the owner-only research findings store
    # (verified sources, dedupe, append-only history). The store's sole writer, so a tool of its own; ONE tool with seven
    # actions (record / add_source / set_state / link / decide / correct / list), not seven tools.
    # +1 (#6292): manage_personal_hypothesis — owner rulings 2026-11-26: revisable, evidence-linked hypotheses about him in
    # the findings partition. A tool of its own (not more actions on manage_research_finding) because EVERY write of it is
    # queue-only through the #6287 approval scope, while a finding is a direct owner write; ONE tool, nine actions.
    # +1 (#6294): get_development_profile — owner rulings 2026-11-26: a private per-domain development profile (status,
    # basis, evidence, not-observed, his last view, the disagreement call; no roll-up). A READ over stores other tools
    # already read; ONE tool, no actions, writes nothing.
    # +1 (#6484): manage_weekly_checkin — owner design approval 2026-11-30 (C1-C3): the Sunday check-in's read, its live
    # preview and his yes/no answer (a WRITE that binds a yes into next week). Owner-only and never published, so not a
    # `view` on get_may_tracker (a read verb); ONE tool with three actions, not three tools.
    # +1 (#6473): log_tape_measurement — the tape-day prompt said 'log it with your coach' and no chat door wrote the
    # measurements row (only the S3 CSV drop). No existing write tool owns that partition; ONE tool, no read twin.
    # +1 (2026-12-28): manage_mobility — owner-approved: plan / log / history /
    # profile over a private partition of its own, so no strength tool can carry it. ONE tool with four actions.
)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _parse_registry():
    """Parse registry.py and extract imports and TOOLS dict references."""
    src = _read(REGISTRY_PATH)
    tree = ast.parse(src, filename="registry.py")
    return src, tree


# ══════════════════════════════════════════════════════════════════════════════
# R1 — Every import resolves to a real file
# ══════════════════════════════════════════════════════════════════════════════


def _get_wildcard_imports(tree):
    """Extract all `from mcp.X import *` module names."""
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("mcp."):
            modules.append(node.module)
    return modules


def test_r1_all_imports_resolve():
    """R1: Every module imported in registry.py must exist as a .py file."""
    _, tree = _parse_registry()
    imports = _get_wildcard_imports(tree)
    missing = []
    for mod in imports:
        # mcp.tools_data → mcp/tools_data.py
        parts = mod.split(".")
        filepath = os.path.join(ROOT, *parts) + ".py"
        if not os.path.exists(filepath):
            missing.append(f"{mod} → {filepath}")
    assert not missing, (
        f"R1 FAIL: {len(missing)} imported module(s) don't exist:\n"
        + "\n".join(f"  - {m}" for m in missing)
        + "\n\nThis is exactly what caused the 2026-03-11 crash loop."
    )


# ══════════════════════════════════════════════════════════════════════════════
# R2 — Every "fn" value in TOOLS dict is a real function
# ══════════════════════════════════════════════════════════════════════════════


def _get_tool_fn_names(src):
    """Extract all function names referenced as 'fn' values in TOOLS dict."""
    # Pattern: "fn": function_name,
    return re.findall(r'"fn":\s*([a-zA-Z_][a-zA-Z0-9_]*)', src)


def _get_all_defined_functions():
    """Collect all function names defined in tool modules + registry itself."""
    defined = set()

    # Get all .py files in mcp/
    for filename in os.listdir(MCP_DIR):
        if not filename.endswith(".py"):
            continue
        filepath = os.path.join(MCP_DIR, filename)
        try:
            tree = ast.parse(_read(filepath), filename=filename)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    defined.add(node.name)
        except SyntaxError:
            pass  # Skip unparseable files; R1 or syntax check will catch them

    return defined


def test_r2_all_fn_references_exist():
    """R2: Every function referenced in TOOLS dict must be defined in a module."""
    src, _ = _parse_registry()
    fn_names = _get_tool_fn_names(src)
    defined = _get_all_defined_functions()

    missing = [fn for fn in fn_names if fn not in defined]
    assert not missing, (
        f"R2 FAIL: {len(missing)} function(s) referenced in TOOLS dict but never defined:\n"
        + "\n".join(f"  - {fn}" for fn in missing)
        + "\n\nEither implement the function or remove the tool registration."
    )


# ══════════════════════════════════════════════════════════════════════════════
# R3 — Every tool has valid schema structure
# ══════════════════════════════════════════════════════════════════════════════


def _get_tool_names(src):
    """Extract top-level tool names from the `TOOLS` dict.

    #3916: this used to regex-scan from the `TOOLS = {` text marker to EOF —
    a separate ad-hoc pass from test_mcp_orphan_tools.py's own whole-file
    regex, and the two could drift independently. Both now derive from the
    ONE AST-structural parse in `mcp_registry_ast.py`, scoped to the `TOOLS`
    dict literal itself (see #3891 for what a text-based pass can miss).
    """
    return registered_tool_names(src)


def test_r3_schema_structure():
    """R3: Every tool must have name, description, and inputSchema in its schema."""
    src, _ = _parse_registry()
    tool_names = _get_tool_names(src)
    # Spot-check: every tool name should appear as "name": "tool_name" in a schema
    missing_schema_names = []
    for name in tool_names:
        pattern = rf'"name":\s*"{name}"'
        if not re.search(pattern, src):
            missing_schema_names.append(name)
    assert not missing_schema_names, f"R3 FAIL: {len(missing_schema_names)} tool(s) missing schema name field:\n" + "\n".join(
        f"  - {n}" for n in missing_schema_names
    )


# ══════════════════════════════════════════════════════════════════════════════
# R4 — No duplicate tool names
# ══════════════════════════════════════════════════════════════════════════════


def test_r4_no_duplicate_tool_names():
    """R4: No tool name should appear more than once in TOOLS dict."""
    src, _ = _parse_registry()
    tool_names = _get_tool_names(src)
    seen = {}
    duplicates = []
    for name in tool_names:
        if name in seen:
            duplicates.append(name)
        seen[name] = True
    assert not duplicates, f"R4 FAIL: Duplicate tool names found: {duplicates}"


# ══════════════════════════════════════════════════════════════════════════════
# R5 — Tool count in expected range
# ══════════════════════════════════════════════════════════════════════════════


def test_r5_tool_count_in_range():
    """R5: Tool count should be within expected range.

    Alerts if tools were added or removed without updating this test.
    Update EXPECTED_MIN_TOOLS / EXPECTED_MAX_TOOLS when consolidating.
    """
    src, _ = _parse_registry()
    tool_names = _get_tool_names(src)
    count = len(tool_names)
    assert EXPECTED_MIN_TOOLS <= count <= EXPECTED_MAX_TOOLS, (
        f"R5 FAIL: Found {count} tools, expected {EXPECTED_MIN_TOOLS}-{EXPECTED_MAX_TOOLS}. "
        f"If you intentionally changed the tool count, update EXPECTED_MIN_TOOLS / "
        f"EXPECTED_MAX_TOOLS in this test."
    )


# ══════════════════════════════════════════════════════════════════════════════
# R6 — Registry file parses without syntax errors
# ══════════════════════════════════════════════════════════════════════════════


def test_r6_registry_syntax_valid():
    """R6: registry.py must be valid Python syntax."""
    src = _read(REGISTRY_PATH)
    try:
        ast.parse(src)
    except SyntaxError as e:
        pytest.fail(f"R6 FAIL: registry.py has syntax error: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# R7 — All tool module files parse without syntax errors
# ══════════════════════════════════════════════════════════════════════════════


def test_r7_all_tool_modules_parseable():
    """R7: Every tools_*.py file must be valid Python syntax."""
    errors = []
    for filename in sorted(os.listdir(MCP_DIR)):
        if not filename.startswith("tools_") or not filename.endswith(".py"):
            continue
        filepath = os.path.join(MCP_DIR, filename)
        try:
            ast.parse(_read(filepath))
        except SyntaxError as e:
            errors.append(f"{filename}: {e}")
    assert not errors, f"R7 FAIL: {len(errors)} tool module(s) have syntax errors:\n" + "\n".join(f"  - {e}" for e in errors)


# ══════════════════════════════════════════════════════════════════════════════
# R8 — Every tool carries MCP `annotations` (#4286)
# R9 — mutation control: an AST-provable DynamoDB writer is never readOnlyHint=True
# ══════════════════════════════════════════════════════════════════════════════

_REQUIRED_ANNOTATION_KEYS = {"readOnlyHint", "destructiveHint", "idempotentHint"}


def _live_tools():
    """Import the real TOOLS dict (post `annotate_tools()`), setting the same
    env-var defaults every other `from mcp... import` test file sets — importing
    `mcp.registry` pulls in `mcp.config`, which requires `S3_BUCKET`/`USER_ID`."""
    os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
    os.environ.setdefault("TABLE_NAME", "life-platform")
    os.environ.setdefault("USER_ID", "matthew")
    os.environ.setdefault("AWS_REGION", "us-west-2")
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
    from mcp.registry import TOOLS

    return TOOLS


def test_r8_every_tool_carries_annotations():
    """R8 (#4286): every tool's schema carries an `annotations` object with the
    three MCP-spec hint booleans, so a client sees write-vs-read before ever
    calling `tools/call`. `handle_tools_list` emits `schema` verbatim, so this
    is also what actually reaches the wire."""
    tools = _live_tools()
    missing = [
        name for name, entry in tools.items() if not (_REQUIRED_ANNOTATION_KEYS <= set(entry.get("schema", {}).get("annotations") or {}))
    ]
    assert not missing, f"R8 FAIL: {len(missing)} tool(s) missing one of {_REQUIRED_ANNOTATION_KEYS}: {missing}"


def test_r9_ddb_write_tools_are_never_readonly():
    """R9 (#4286) — mutation control. `tests/mcp_registry_ast.py::ddb_write_tool_names`
    structurally proves (via AST, following same-module dispatch targets) that a
    tool's implementing function reaches a DynamoDB put_item/update_item/
    delete_item/transact_write_items/batch_write_item call. None of those tools
    may ever advertise `readOnlyHint: true` — a client must never be told a
    write is safe to auto-approve. This is the guard against a fourth tool
    landing in the same shape as the three named in mcp/tool_annotations.py
    (#4401): a read-classified verb with a write hiding behind it."""
    from mcp_registry_ast import ddb_write_tool_names

    tools = _live_tools()
    writers = ddb_write_tool_names()
    assert writers, "R9 FAIL: the AST scan found zero DDB-writing tools — the scan itself is broken"
    mislabeled = [name for name in writers if (tools.get(name, {}).get("schema", {}).get("annotations") or {}).get("readOnlyHint") is True]
    assert not mislabeled, f"R9 FAIL: {mislabeled} reach a DynamoDB write (AST) but advertise readOnlyHint=True"


# ══════════════════════════════════════════════════════════════════════════════
# R10–R12 — `outputSchema` + `structuredContent` for the ten most-called tools (#4286 box 2)
# ══════════════════════════════════════════════════════════════════════════════
#
# The schemas live in mcp/tool_output_schemas.py. Whether each one matches what its handler
# ACTUALLY returns is pinned where the handler's fixtures already live: every behaviour module
# that drives one of the ten tools wraps it with `check_output_schema` (an autouse fixture), so
# every result any of those tests produces is validated — 230+ results across all return paths
# the suite exercises, not one hand-picked call per tool. get_todoist_snapshot had no fixture,
# so R12 below builds the smallest one for both of its views.

TYPED_TOOLS = (
    "get_weight_loss_progress",
    "get_sources",
    "get_todoist_snapshot",
    "manage_hevy_routine",
    "get_workout_detail",
    "plan_next_session",
    "get_workouts",
    "get_freshness_status",
    "get_date_range",
    "get_capture_queues",
)


def check_output_schema(monkeypatch, module, tool_name):
    """Wrap `module.tool_<tool_name>` so every non-error result it returns under this test is
    validated against the tool's declared outputSchema, through the handler's own JSON
    normalisation (`handler._json_safe`) — i.e. exactly what becomes `structuredContent`."""
    os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
    os.environ.setdefault("USER_ID", "matthew")
    from mcp.handler import _json_safe
    from mcp.tool_output_schemas import conformance_errors, is_error_payload, output_schema_for

    attr = f"tool_{tool_name}"
    schema = output_schema_for(tool_name)
    assert schema is not None, f"{tool_name} declares no outputSchema"
    real = getattr(module, attr)

    def checked(*args, **kwargs):
        result = real(*args, **kwargs)
        if not is_error_payload(result):
            problems = conformance_errors(_json_safe(result), schema)
            assert not problems, f"{tool_name} returned a result its outputSchema rejects: {problems[:5]}"
        return result

    checked.__wrapped__ = real  # an identity check (registry fn is the module function) can still see through
    monkeypatch.setattr(module, attr, checked)


def test_r10_exactly_the_ten_typed_tools_carry_an_object_output_schema():
    """R10: the ten tools (30-day ToolInvocations ranking, mcp/tool_output_schemas.py docstring)
    carry an `outputSchema` whose root is `type: object` (the MCP spec's requirement); the
    rest are counted, not silently skipped."""
    tools = _live_tools()
    typed = sorted(n for n, e in tools.items() if "outputSchema" in e["schema"])
    assert typed == sorted(TYPED_TOOLS)
    for n in typed:
        assert tools[n]["schema"]["outputSchema"].get("type") == "object", n
    untyped = len(tools) - len(typed)
    assert untyped == len(tools) - 10, "the untracked remainder moved without this test knowing"


def _call(name, result, monkeypatch):
    import mcp.handler as h

    monkeypatch.setitem(h.TOOLS[name], "fn", lambda _args: result)
    monkeypatch.setattr(h, "_emit_tool_metric", lambda *a, **k: None)
    return h.handle_tools_call({"name": name, "arguments": {}})


def test_r11_a_typed_tool_carries_structured_content_and_an_error_is_flagged(monkeypatch):
    """R11: success -> `structuredContent` (Decimals as numbers); the tool's own error dict ->
    `isError`, no structured content; a result the schema rejects -> text kept, `isError`,
    and the OutputSchemaMismatch count; an untyped tool -> unchanged text-only shape."""
    import json as _json
    from decimal import Decimal

    import mcp.handler as h

    _live_tools()
    good = {
        "count": 1,
        "total": Decimal("2"),
        "start_date": "2026-09-01",
        "end_date": "2026-09-28",
        "source_filter": None,
        "workouts": [{}],
    }
    out = _call("get_workouts", good, monkeypatch)
    assert out["structuredContent"]["total"] == 2 and "isError" not in out
    assert _json.loads(out["content"][0]["text"])["count"] == 1

    err = _call("get_workouts", {"error": "no such window"}, monkeypatch)
    assert err.get("isError") is True and "structuredContent" not in err

    seen = []
    monkeypatch.setattr(h, "_emit_output_schema_mismatch", seen.append)
    bad = _call("get_workouts", {**good, "workouts": "not a list"}, monkeypatch)
    assert bad.get("isError") is True and "structuredContent" not in bad and seen == ["get_workouts"]
    assert _json.loads(bad["content"][0]["text"])["workouts"] == "not a list", "the data must still reach the model"

    untyped = next(n for n in h.TOOLS if n not in TYPED_TOOLS)
    plain = _call(untyped, {"anything": 1}, monkeypatch)
    assert set(plain) == {"content"}


def test_r12_todoist_snapshot_both_views_conform(monkeypatch):
    """R12: get_todoist_snapshot had no fixture; the smallest one for its two views."""
    _live_tools()
    import mcp.tools_todoist as tt

    day = {
        "date": "2026-09-27",
        "completed_count": 3,
        "active_count": 40,
        "overdue_count": 7,
        "due_today_count": 2,
        "priority_breakdown": {"p1_urgent": 1},
        "completions_by_project": {"Inbox": 3},
        "completed_tasks": [{"content": "x"}],
        "tasks_due_today": [],
    }
    monkeypatch.setattr(tt, "query_source", lambda *a, **k: [day])
    check_output_schema(monkeypatch, tt, "get_todoist_snapshot")
    for view in ("load", "today"):
        out = tt.tool_get_todoist_snapshot({"view": view, "date": "2026-09-27"})
        assert "error" not in out, out


# ══════════════════════════════════════════════════════════════════════════════
# Standalone runner
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import subprocess

    result = subprocess.run(
        ["python3", "-m", "pytest", __file__, "-v", "--tb=short"],
        cwd=ROOT,
    )
    sys.exit(result.returncode)
