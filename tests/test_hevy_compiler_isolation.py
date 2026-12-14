"""tests/test_hevy_compiler_isolation.py — Hevy wire format must live in one file.

If a future agent inlines `exercise_template_id` somewhere else, a Hevy v2
spec change would require multi-file edits. This guard keeps Elena's
"API change touches one file" invariant honest.
"""

from __future__ import annotations

import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Modules permitted to know the Hevy wire schema. Everyone else is hands-off.
_ALLOWED_FILES = {
    os.path.join(ROOT, "lambdas", "training", "hevy_compiler.py"),
    os.path.join(ROOT, "lambdas", "training", "hevy_write_client.py"),
    # tests + the compiler-isolation test itself reference the key intentionally
    os.path.join(ROOT, "tests", "test_hevy_compiler.py"),
    os.path.join(ROOT, "tests", "test_hevy_compiler_isolation.py"),
    os.path.join(ROOT, "tests", "test_hevy_write_client.py"),
    # #3718 — exercises verify_commit_landed, which compares wire template ids.
    os.path.join(ROOT, "tests", "test_hevy_commit_readback_3718.py"),
    os.path.join(ROOT, "tests", "test_adherence_calc.py"),
    os.path.join(ROOT, "tests", "test_hevy_adherence_wiring.py"),
    # #5796 — replays real performed workouts through adherence_calc (the read side, as test_adherence_calc does).
    os.path.join(ROOT, "tests", "test_prescription_reconciliation_5796.py"),
    # #417 2b end-to-end restamp test asserts on the compiled wire body's
    # exercise_template_id to prove the recommended-branch push actually works.
    os.path.join(ROOT, "tests", "test_hevy_restamp.py"),
    os.path.join(ROOT, "tests", "test_tools_hevy_routine.py"),
    # #6371/#6386: the in-memory Hevy behind urlopen_with_retry stores and returns the wire shape.
    os.path.join(ROOT, "tests", "hevy_identity_fakes.py"),
    # adherence_calc reads template ids from Hevy responses — read-only, allowed.
    os.path.join(ROOT, "lambdas", "health", "adherence_calc.py"),
    # #3928 — the prescribed-vs-performed readback module. Same shape as adherence_calc: it READS
    # template ids off inbound Hevy workouts to pair performed sets with the routine
    # that prescribed them, and constructs no wire body. Deliberately the ONLY module
    # of that feature to touch the key — `training/stall_detector.py` is handed the
    # already-grouped {template_id: sets} mapping precisely so this rule keeps holding
    # ("an API change touches one file").
    os.path.join(ROOT, "mcp", "hevy_readback_report.py"),
    os.path.join(ROOT, "tests", "test_stall_detector_3928.py"),
    # MCP tool delegates to compiler; it only PASSES the IR through, doesn't
    # construct wire bodies. Still excluded from the scan because a key match
    # is acceptable in a docstring there.
    os.path.join(ROOT, "mcp", "tools_hevy_routine.py"),
    # Pre-existing read-side helper (SPEC_HEVY_AND_NUTRITION_BRIDGE 2026-05-25)
    # that normalizes inbound Hevy workout payloads — a different concern from
    # the routine-write schema this isolation rule guards. Grandfathered.
    os.path.join(ROOT, "lambdas", "training", "hevy_common.py"),
    os.path.join(ROOT, "tests", "test_hevy_common.py"),
    # #5801 — wire-shaped inbound Hevy workouts as fixtures for the read-only volume-response report.
    os.path.join(ROOT, "tests", "test_volume_response_5801.py"),
    # #5861 FIX4: asserts the sample wire carries real template ids (the nightly job's lookup), read-only
    os.path.join(ROOT, "tests", "test_programming_fix4_5861.py"),
    # #6382/#6379/#6383/#6384 — inbound Hevy workouts as wire-shaped fixtures for the read side (adherence, the stored
    # volume, the catalog's per-muscle credit), as test_adherence_calc does; none constructs a write body.
    os.path.join(ROOT, "tests", "test_adherence_pushed_and_lift_swap_6382_6379.py"),
    # #6422 — RAW Hevy workout fixtures for the time-aware Hevy-id resolver (the read side, as the #6382 suite above).
    os.path.join(ROOT, "tests", "test_adherence_time_aware_hevy_id_6422.py"),
    # #5505 — RAW Hevy cardio-swap workout fixtures graded by both readers (the read side, as the #6382 suite above).
    os.path.join(ROOT, "tests", "test_adherence_cardio_swap_one_predicate_5505.py"),
    # #6441 — the same RAW workout fixtures, read by the stall check's prescription lookup (read side; no write body).
    os.path.join(ROOT, "tests", "test_stall_reused_hevy_id_6441.py"),
    os.path.join(ROOT, "tests", "test_stored_total_volume_per_hand_6383.py"),
    os.path.join(ROOT, "tests", "test_catalog_library_muscles_6384.py"),
    # #6477 — RAW performed workouts graded by adherence_calc for the cardio effort evidence (read side; no write body).
    os.path.join(ROOT, "tests", "test_cardio_effort_evidence_6477.py"),
    # #6474 — the title-only archive: wire-shaped in-app routine edits in, and the title-only PUT body checked against the
    # spec's PUT schema (the body itself is built in hevy_compiler.py).
    os.path.join(ROOT, "tests", "test_title_only_archive_6474.py"),
}

_KEY = "exercise_template_id"

# ".claude" — concurrent-agent worktrees under .claude/worktrees/ are full repo
# checkouts whose lambdas/hevy_compiler.py copies are NOT in _ALLOWED_FILES (the
# set holds absolute main-tree paths), so a live worktree redded the suite on
# main in 2 of 4 sessions (#953). "cdk.out" — synth output can land at repo root.
_SKIP_DIRS = {".git", ".claude", "__pycache__", "cdk", "cdk.out", "deploy", "docs", "site", "node_modules"}


def _is_worktree_root(path: str) -> bool:
    """True if `path` is a git worktree checkout (it carries its own `.git`).

    #953 named ONE worktree location (`.claude/worktrees/`) and skipped it by name.
    That is an instance guard: a second in-repo worktree root (`.worktrees/`, which is
    gitignored and so invisible to `git ls-files`) reproduced the identical failure —
    ten offenders from `.worktrees/issue-3108-…` — while the by-name skip read as
    coverage. Structural test instead of a name list: any directory holding its own
    `.git` is somebody else's checkout, wherever it lives and whatever it is called.
    """
    return os.path.exists(os.path.join(path, ".git"))


def _iter_py_files():
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not _is_worktree_root(os.path.join(root, d))]
        for fn in files:
            if fn.endswith(".py"):
                yield os.path.join(root, fn)


def test_exercise_template_id_only_in_allowed_files():
    offenders: list[str] = []
    for path in _iter_py_files():
        if path in _ALLOWED_FILES:
            continue
        with open(path, encoding="utf-8") as f:
            src = f.read()
        if re.search(rf'["\']?{_KEY}["\']?', src):
            offenders.append(os.path.relpath(path, ROOT))
    assert not offenders, (
        f"{_KEY} found outside the compiler/client. "
        f"Move Hevy schema knowledge into hevy_compiler.py. "
        f"Offenders:\n  - " + "\n  - ".join(offenders)
    )


# premerge-gate: structural gate that sweeps the repo tree (#2372)
