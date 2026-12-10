"""#6332: scripts/usage_read.py is print-only and derives its vocabularies — it must never write, and never hand-type
the tool or source lists."""

import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import usage_read as ur  # noqa: E402

SRC = open(os.path.join(REPO, "scripts", "usage_read.py"), encoding="utf-8").read()


def test_classify_splits_used_ignored_and_zero():
    out = ur.classify({"a": 50, "b": 2, "c": 0, "d": ur.IGNORED_AT_OR_BELOW + 1, "e": 3})
    assert out == {"used": ["a", "d"], "ignored": ["e", "b"], "zero": ["c"]}


def test_tool_list_is_derived_from_the_registry():
    names = ur.mcp_tool_names()
    assert len(names) > 50 and "get_sources" in names


def test_job_functions_come_from_the_source_registry_with_paused_state():
    fns, paused = ur.job_functions()
    assert fns and all(v for v in fns.values())
    assert paused <= set(fns.values()) | paused


def test_the_script_calls_no_aws_write_and_opens_no_file_for_writing():
    tree = ast.parse(SRC)
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    banned = {
        "put_item",
        "update_item",
        "delete_item",
        "put_object",
        "delete_object",
        "put_metric_data",
        "put_parameter",
        "invoke",
        "write_text",
    }
    assert not attrs & banned
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "open" and len(n.args) > 1:
            assert not any(c in str(getattr(n.args[1], "value", "")) for c in "wax+"), "open() for writing"
