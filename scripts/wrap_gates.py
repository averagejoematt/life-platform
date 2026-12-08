#!/usr/bin/env python3
"""scripts/wrap_gates.py — the /wrap gate battery in ONE pass (#3007, asserting #3006).

THE PROBLEM
  /wrap ran ~12 gate scripts sequentially, each a separate round-trip, and its step
  ordering sent the session back to re-edit `handovers/HANDOVER_LATEST.md` ~10 times —
  once per gate's marker line. The cost was sequencing and attention, and the measured
  failure mode was whole-wrap collapse: 20 missing marker lines in a 25-handover window,
  all in 4 wraps.

WALL CLOCK (#4262 — replaces the old '~10s', which was a 12-gate battery on 2026-08-22)
  Measured on a Session BA lane tree, 2026-09-29, n=3 each, network-bound gates live:
    before #4262 (38 gate runs: doc leg in BOTH phases)  gather 47.3 / 57.0 / 26.6 s   verify 19.1 / 20.2 / 26.1 s
    after  #4262 (27 gate runs: doc leg in verify only)  gather 40.0 / 44.7 / 50.8 s   verify 21.0 / 19.4 / 25.7 s
  Both phases together: 53-77 s before, 61-77 s after — under two minutes, and NOT faster:
  the gather wall is set by the network-bound gates (backlog-hygiene 15-51 s, ci-warnings
  23-43 s, postflight 22-36 s, closure-dod 3-45 s), which ran in parallel with the doc leg.
  The dedup saves 11 gate runs of CPU and noise, not wall clock. Each gate now prints its
  own elapsed seconds and the run ends with a `WRAP-GATES-TIMING` line naming the slowest.
  Measured on real wraps since the 25-gate shape (#4262 box 4, main checkout, network-bound gates live):
    2026-10-13 (Session BR)  gather 19.2 s
    2026-10-14 (Session BS)  gather 15.2 s (7 gates, slowest hooks 15.2 s)
    2026-10-15 (Session BT)  gather 17.2 s (7 gates, slowest hooks 17.2 s)
  — three real wraps, every gather wall under 20 s: a whole wrap's gate battery is well under two minutes (#4262 box 4 closed on this third reading).
  Then 29 -> 25 gate runs (gather 11 -> 7): backlog-hygiene, unlinked-closures and
  merge-text-closures moved to the nightly workflow (NIGHTLY, below), and the a11y dead-man
  pytest left for the CI suite that already runs it on every push. backlog-hygiene was the
  slowest gather gate in two of the three runs above.

THE SHAPE (gather → write → verify → commit)
  --gather (default)  Run every gate that does NOT read the finished handover, in
                      parallel (they are independent; several are network-bound), report
                      ALL failures together, and print a draft marker-line block with
                      each script-determined outcome pre-filled. The session writes the
                      handover ONCE, pasting and correcting the draft.
  --verify            Run the gates that DO read the finished handover — the #3006 line
                      assertion (residual section only since #4262; markers are
                      prompts), the residual-queue gate, the proportionality-ledger
                      gate (advisory since #4262), the beat validators, the gitleaks scan of the
                      diff the wrap is about to commit (#5405; UNVERIFIED if the binary is
                      absent) — plus the Docs-CI leg, ONCE, after the
                      wrap has written the docs it judges (#4262). Must exit 0 before the
                      wrap commit (step (f)).

  Every gate's own semantics are preserved: this runner invokes the same scripts the
  lettered wrap steps document, with the same bare (blocking-default) invocations, and
  passes each script's exit code through unchanged into the combined verdict. Degrade
  behaviour (`UNVERIFIED`, fail-open on missing gh/AWS) belongs to the scripts and is
  SURFACED verbatim in this runner's per-gate output, never swallowed: a gate that
  fail-opens still prints its skip note here, and the draft line says `unverified`.

USAGE
  python3 scripts/wrap_gates.py            # gather phase (before writing the handover)
  python3 scripts/wrap_gates.py --verify   # verify phase (after writing it, before (f))
  python3 scripts/wrap_gates.py --list     # print the battery (and the NIGHTLY legs) and exit
Exit 0 iff every gate in the requested phase passed (by its own exit code).
"""

import argparse
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "deploy"))

import check_handover_lines  # noqa: E402  (same directory; the ONE marker derivation, #3006)
import check_main_green  # noqa: E402  (same directory; the ONE head-coverage state vocabulary, #3212)
import restart_verify_gates  # noqa: E402  (deploy/; the ONE docs-ci.yml derivation, #3477/#3531)

TIMEOUT = 300  # seconds per gate; the measured battery is in the docstring's WALL CLOCK


class Gate:
    def __init__(self, name, step, cmd, marker=None, ok_when=None):
        self.name = name  # short id, e.g. "main-green"
        self.step = step  # wrap.md step letter, e.g. "e2" — the doc anchor
        self.cmd = cmd  # argv list, run from repo root
        self.marker = marker  # handover marker this gate's outcome feeds, or None
        self.ok_when = ok_when  # optional (returncode, stdout) -> bool override


def _stash_ok(rc, out):
    return rc == 0 and not out.strip()


def _hooks_ok(rc, out):
    # session_postflight prints a "hook freshness" line; 🔴 means stale/not installed.
    return rc == 0 and "🔴" not in out


# ── the doc leg: DERIVED from docs-ci.yml, never restated here (#3531) ───────────────
#
# THIS BATTERY USED TO HAND-LIST FOUR OF DOCS CI'S TWELVE doc gates — doc-links,
# doc-tombstones, doc-index (without `--strict`, while CI runs it WITH), adr-index. The
# wrap commit touches docs/**, CLAUDE.md and .claude/**, which is exactly Docs CI's push
# trigger, so the wrap battery could report GREEN over eight gates the very next push
# would fail on: sync_doc_metadata --check, check_doc_facts, incident_log_patterns
# --check, generate_mcp_tool_catalog --check, operating_calendar --check, skill_lint
# --offline, generate_platform_model --check. SKILL.md even described check_doc_facts as
# guarding the doc surface while the battery never ran it.
#
# "A check that executes a subset of another check can promise nothing about it" (#3479).
# So the list is now DERIVED from the same file Docs CI is defined in, through the same
# one function `deploy/restart_verify_gates.py` uses for the reset sweep. A thirteenth
# gate in docs-ci.yml joins this battery with no edit here.
#
# THE ONE DECLARED OMISSION, so a reader can see what is not covered rather than infer it
# from silence: `restart_verify_gates.MUTATING_GATES` — today just `skill_lint.py
# --self-test`. It edits a TRACKED SKILL.md in place and restores it in a `finally`. This
# battery runs its gates in PARALLEL and immediately before the wrap commit, so running it
# here would (a) let a sibling gate observe the corpus mid-mutation and (b) risk committing
# the planted defect if the 300s timeout SIGKILLs it past its restore. Its detection scope
# is covered here by `skill_lint --offline`, which is the same lint over the same corpus;
# what is NOT covered is the mutation proof itself, and that is the cost, stated.


def _gate_name(cmd) -> str:
    """A stable short id for a derived gate: `scripts/check_doc_links.py` -> `doc-links`.

    Keeps the four historical names (doc-links, doc-tombstones, doc-index, adr-index)
    stable across this change, and disambiguates two invocations of one script by flag.
    """
    stem = Path(cmd[1]).stem
    for prefix in ("check_", "generate_"):
        if stem.startswith(prefix):
            stem = stem[len(prefix) :]
            break
    name = stem.replace("_", "-")
    flags = [a for a in cmd[2:] if a.startswith("--") and a not in ("--check", "--strict")]
    return f"{name}{''.join(f' {f}' for f in flags)}" if flags else name


def derived_doc_gates() -> list:
    """Docs CI's python gates, minus the declared mutating ones, as Gate objects."""
    gates = []
    for cmd in restart_verify_gates.docs_ci_gate_commands():
        if " ".join(cmd[1:]) in restart_verify_gates.MUTATING_GATES:
            continue
        gates.append(Gate(_gate_name(cmd), "e", cmd))
    return gates


# ── the gather battery: every gate that does not read the finished handover ──────────
GATHER = [
    Gate("main-green", "e2", ["python3", "scripts/check_main_green.py"], marker="Main"),
    Gate("stash", "e5", ["git", "stash", "list"], marker="Stash/hooks", ok_when=_stash_ok),
    Gate("hooks", "e5", ["python3", "deploy/session_postflight.py"], marker="Stash/hooks", ok_when=_hooks_ok),
    # #4259: the lane reaper — the one scheduled caller `scripts/worktree_reaper.py` has. It
    # removes every lane that is released (or lane-locked and idle 7 d, or lane-locked on a
    # branch whose PR GitHub MERGED covering the local tip — #5139), clean, and merged,
    # and prints every dirty tree by name without touching it. Every check fails closed and
    # the budget keeps what it did not reach, so a slow or offline run reaps LESS, never
    # more. Red only if the reaper itself errors; a dirty tree is a report, not a failure.
    Gate(
        "worktree-reap",
        "e5",
        [
            "python3",
            "scripts/worktree_reaper.py",
            "--apply",
            "--quiet",
            "--release-locks-older-than-days",
            "7",
            "--release-merged-locks",
            "--budget-seconds",
            "240",
        ],
    ),
    Gate("alarm-citations", "e10", ["python3", "scripts/check_alarm_citations.py"], marker="Alarms"),
    # #5143: the live alarm NAME set vs the model's alarms plane (both regions, read-only; fail-open UNVERIFIED offline).
    Gate("alarm-census", "e10", ["python3", "scripts/check_alarm_census.py"]),
    Gate("ci-warnings", "e11", ["python3", "scripts/check_ci_warnings.py"], marker="CI warnings"),
    # #5524: the pk-family census's cadence. It used to refresh only at a reset, and no reset will
    # come. No scan at all while the artifact is under 28 days old; past that, a read-only scan,
    # and the refresh is KEPT only if every test that reads the artifact still passes (else the old
    # bytes are restored and this reds, naming the new families). tests/test_schema_families_census.py
    # reds at 35 days. A kept refresh is staged by (f). Offline/no-creds = UNVERIFIED, exit 0.
    Gate("pk-census", "e", ["python3", "deploy/write_pk_family_census.py", "--refresh-if-older-than-days", "28"]),
    # (e7) backlog-hygiene, blocking by default since #1872. It left for the nightly workflow in #4262
    # and came back here on 2026-12-07 (owner, #6142/#6326): the scheduled leg was red for weeks on
    # real violations with no session in the room to fix them; the manual wrap is where they get fixed.
    Gate("backlog-hygiene", "e7", ["python3", "scripts/check_backlog_hygiene.py"]),
    # #4262: unlinked-closures and merge-text-closures are NOT here any
    # more — they run nightly in `.github/workflows/wrap-nightly.yml` (see NIGHTLY, below),
    # and a11y-shrink-deadman left for the CI suite it was already part of (see NIGHTLY's note).
    # #4262: the derived Docs-CI leg (#3531) is NOT here any more — it runs ONCE, in VERIFY.
    # A pre-write run judged docs the wrap was about to rewrite (the #3682 defect), so its
    # verdict was superseded by the verify run every time; the cost was ~11 duplicate gates.
    # #3318: detector A of the closure contract over THIS session's closures (closed since
    # today 00:00 UTC — the same window (e8) lists). In the gather phase every issue closed
    # today still lacks its (e8) verdict, so `no-outcome-verdict` here IS the (e8) to-do list;
    # the session re-runs `--session` after commenting and pastes the summary line.
    Gate("closure-dod", "e8", ["python3", "scripts/closure_sweep.py", "--session"], marker="Closures"),
]

# ── the verify battery: gates that read the finished handover (run after writing it) ──
#
# #4262: this is now the doc leg's ONLY run. Before that, #3682: Phase 1's derived doc leg
# (`derived_doc_gates()`, above) ran BEFORE Phase 2 writes docs/INCIDENT_LOG.md (e3), docs/alarm_citations.json (e10), docs/PROPORTIONALITY.md
# (e12), docs/** pages (e), and CLAUDE.md/handovers/HANDOVER_LATEST.md (a). A wrap that
# only gathers can therefore pass its own battery over a derived block Phase 2 is about to
# stale, and the very next push to main pays for it (PR #3680: the Incident-log Patterns
# section said 204/169 while the rows it was written against said 205/170). So the SAME
# derived leg — the one `docs_ci_gate_commands()` list, minus the declared
# `MUTATING_GATES` — runs again here, generically: a thirteenth Docs CI gate joins this
# re-run with no edit to this file, exactly as it already does for Phase 1. Never
# special-case `incident_log_patterns.py`; the fix is re-running the whole leg.
#
# `tests/test_wrap_verify_doc_leg_3682.py` enumerates the Phase-2 writers named in
# `.claude/skills/wrap/SKILL.md` against this leg and asserts every one is covered.
VERIFY = [
    Gate("handover-lines", "f", ["python3", "scripts/check_handover_lines.py"]),
    Gate("residual-queue", "e4", ["python3", "scripts/check_residual_queue.py"]),
    # #4262: a marker-line gate — it passes on a `**Ledger:**` sentence — so it is a PROMPT:
    # its verdict prints in full, it never fails the wrap. check_handover_lines likewise
    # blocks only on the residual section; every other marker line is a printed prompt.
    Gate("proportionality-ledger", "e12", ["python3", "scripts/check_proportionality_ledger.py"], ok_when=lambda rc, out: True),
    Gate("content-policy", "d", ["python3", "scripts/content_policy_scan.py"]),
    # #5405: gitleaks over the diff this wrap is about to commit (a throwaway index = the staged
    # diff `git add` is about to produce). The wrap commit goes to main with no PR, so CI's gitleaks
    # step otherwise sees it only after it lands (4907f0a5a: main red ~71 min on a handover line).
    # No binary => `UNVERIFIED`, exit 0, repeated in the closing UNVERIFIED LEGS line below.
    Gate("staged-secrets", "f", ["python3", "scripts/check_staged_secrets.py"]),
    Gate("beats-schema", "d", ["python3", "scripts/validate_beats.py"]),
    # #2848/#3682's sixth Set member: step (c) regenerates docs/OPERATING_KNOWLEDGE_LEDGER.md's
    # committed snapshot, but the ledger check is a pytest test, not a docs-ci.yml step, so
    # it is not reachable through `derived_doc_gates()`. Same time-axis defect as the other
    # five (Session AE, 2026-09-14: `--live` passing over a stale committed snapshot read as
    # complete and red-ed main on `tests/test_operating_knowledge_ledger_2848.py`) — hand
    # listed here for that reason, not derived, because its source is pytest, not the workflow.
    Gate(
        "operating-knowledge-ledger",
        "c",
        [sys.executable, "-m", "pytest", "tests/test_operating_knowledge_ledger_2848.py", "-q"],
    ),
    *derived_doc_gates(),  # #3531/#3682/#4262: the Docs-CI leg, derived, run ONCE — after Phase 2 writes
]


# ── the nightly battery: wrap-only checks that LEFT the interactive wrap (#4262) ──────
#
# Not run by this script. `.github/workflows/wrap-nightly.yml` runs each as one matrix leg
# every night and files/updates/auto-closes ONE `auto-filed` tracker per leg through the
# #1447 advisory-failure-issue action (a still-open tracker gets a comment, never a twin).
# They mean the same thing with no session in the room, so a session that forgot `/wrap`
# no longer means they did not run — and the wrap no longer pays their network wall
# (backlog-hygiene alone measured 15-51 s; it is back in GATHER since 2026-12-07). `tests/test_advisory_failure_issue.py` holds the
# workflow's legs and this list to the same commands, in BOTH directions.
#
# Removed outright, not moved: `a11y-shrink-deadman` (#3546). It is a pytest file, so the
# full suite already runs it on every PR and every push to main; a stale ledger row reds the
# next push, which (e2)'s blocking main-green gate then reads. The wrap ran it a second time.
#
# handover-lines and residual-queue are legs too, but STAY in VERIFY: at wrap time they
# judge the handover this session just wrote (the residual section is the one blocker), at
# night they judge the committed one.
NIGHTLY = [
    # #3812: detector C — a merged commit naming an open issue in its subject with no closing
    # keyword. Advisory by its closure_contract posture (`shipped-unlinked` = warn).
    Gate("unlinked-closures", "e7", ["python3", "scripts/check_unlinked_closures.py"]),
    # #3863: detector D — the squash text supplied at merge time, which detectors B and C never
    # see. Always exits 0 (posture `validated-merge-text` = warn); the leg is its nightly log.
    Gate("merge-text-closures", "e7", ["python3", "scripts/check_merge_commit_closures.py", "--days", "7"]),
    *[g for g in VERIFY if g.name in ("handover-lines", "residual-queue")],  # the same Gate objects, not a restatement
]

_ELAPSED: dict = {}  # gate name -> seconds, for the per-gate timing line (#4262 box 4)


def run_gate(gate: Gate):
    t0 = time.monotonic()
    try:
        p = subprocess.run(gate.cmd, cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT)
        out = (p.stdout or "") + (p.stderr or "")
        ok = gate.ok_when(p.returncode, out) if gate.ok_when else p.returncode == 0
        return gate, ok, p.returncode, out
    except (OSError, subprocess.SubprocessError) as e:
        return gate, False, None, f"(runner) could not execute {' '.join(gate.cmd)}: {e}"
    finally:
        _ELAPSED[gate.name] = time.monotonic() - t0


# #3212: check_main_green.py ends with one machine-readable line naming the state it
# concluded about main's HEAD — `HEAD-COVERAGE: <state> <sha8>`. Parsing that declared
# contract (and the state CONSTANTS behind it) is how this runner stays accurate without
# phrase-matching the gate's prose, which is the failure mode every suppressor in this
# repo has eventually hit.
_HEAD_COV_RE = re.compile(r"^" + re.escape(check_main_green.HEAD_COVERAGE_PREFIX) + r"\s+(\S+)(?:\s+([0-9a-f?]{1,40}))?\s*$", re.M)


def _head_coverage(out: str) -> tuple:
    """(state, sha8) from the gate's HEAD-COVERAGE line, or (None, "") if absent."""
    m = _HEAD_COV_RE.search(out or "")
    return (m.group(1), m.group(2) or "") if m else (None, "")


def unverified_legs(results) -> list:
    """Names of gates that PASSED while printing UNVERIFIED — the legs that did not actually judge (#5405).

    A fail-open leg exits 0 by design; without this its UNVERIFIED sits mid-output under a `[PASS]`
    header and the closing `VERIFY OK` line reads as a clean bill. Listed once, at the bottom.
    """
    return [g.name for g, ok, _rc, out in results if ok and "UNVERIFIED" in (out or "")]


def _last_line(out: str) -> str:
    lines = [ln.strip() for ln in out.strip().splitlines() if ln.strip()]
    # The HEAD-COVERAGE contract line is machine output, not the decode a human needs.
    lines = [ln for ln in lines if not ln.startswith(check_main_green.HEAD_COVERAGE_PREFIX)] or lines
    return lines[-1] if lines else ""


def _sha_from(out: str) -> str:
    m = re.search(r"\b([0-9a-f]{7,40})\b", out)
    return m.group(1)[:9] if m else "<sha>"


def draft_lines(results) -> list:
    """The draft marker-line block: script-determined outcomes pre-filled, the rest
    placeholders the session fills while writing the handover ONCE. Marker names come
    from the same wrap.md derivation check_handover_lines asserts with (#3006)."""
    by_name = {g.name: (ok, out) for g, ok, _, out in results}
    markers = check_handover_lines.derive_markers(check_handover_lines.DEFAULT_WRAP.read_text(encoding="utf-8"))

    def unverified(out):
        return "UNVERIFIED" in out

    filled = {}
    if "main-green" in by_name:
        ok, out = by_name["main-green"]
        cov_state, head8 = _head_coverage(out)
        if ok and cov_state in check_main_green.ZR_NOT_A_FAILURE:
            # #3212: green, but HEAD minted no CI/CD run of its own for a REASON the gate
            # proved benign. The marker must say so — the old draft line ("green (<sha>)")
            # silently attributed the verdict to a sha that is not HEAD.
            filled["Main"] = (
                f"green ({_sha_from(out)}) — HEAD {head8} minted no CI/CD run of its own: {cov_state} (expected, not a swallow)"
            )
        elif ok:
            filled["Main"] = f"green ({_sha_from(out)})"
        elif cov_state == check_main_green.ZR_INDETERMINATE:
            filled["Main"] = (
                f"<undetermined — HEAD {head8} has no CI/CD run and the swallow discriminator could not read: {_last_line(out)[:80]}>"
            )
        else:
            filled["Main"] = f"<red|stranded — decode: {_last_line(out)[:100]}>"
    if "stash" in by_name and "hooks" in by_name:
        s_ok, _ = by_name["stash"]
        h_ok, _ = by_name["hooks"]
        filled["Stash/hooks"] = "clean" if (s_ok and h_ok) else "<what was found + what you did about it>"
    if "alarm-citations" in by_name:
        ok, out = by_name["alarm-citations"]
        if unverified(out):
            filled["Alarms"] = "unverified — AWS unreachable"
        elif ok:
            filled["Alarms"] = f"<from batch output: {_last_line(out)[:100]}>"
        else:
            filled["Alarms"] = "<uncited — fix or cite, see batch output>"
    if "ci-warnings" in by_name:
        ok, out = by_name["ci-warnings"]
        if unverified(out):
            filled["CI warnings"] = "unverified — GitHub unreachable"
        elif ok:
            filled["CI warnings"] = f"<from batch output: {_last_line(out)[:100]}>"
        else:
            filled["CI warnings"] = "<N — one-line triage per warning>"
    if "closure-dod" in by_name:
        # #3318: the sweep's last line is its machine-readable contract
        # (`CLOSURE-SWEEP scanned=… hits=… dispositioned=…` or `CLOSURE-SWEEP UNVERIFIED — …`),
        # read as a declared line, never phrase-matched out of the prose above it.
        _ok, out = by_name["closure-dod"]
        summary = next((ln for ln in reversed(out.splitlines()) if ln.startswith("CLOSURE-SWEEP")), "")
        if "UNVERIFIED" in summary:
            dod = "DoD: unverified — GitHub unreachable"
        elif summary:
            dod = f"DoD: <re-run `scripts/closure_sweep.py --session` AFTER commenting; before: {summary[len('CLOSURE-SWEEP '):][:100]}>"
        else:
            dod = "DoD: <sweep printed no summary line — see batch output>"
        filled["Closures"] = f"<#N, #M commented | none — no issues closed this session> · {dod}"

    placeholders = {
        "Build beat": "<beat id | none — one-clause reason>",
        "Docs": "<pages updated | none needed — one-clause reason>",
        "Decisions": "<ADR-NNN filed | none needed — one-clause reason>",
        "Incidents": "<N row(s) added — one-clause list | none>",
        "Closures": "<#N, #M commented | none — no issues closed this session> · DoD: <scanned N, hits K — each hit dispositioned (carrier #N | fold #N | not-work — home)>",
        "Backlog": "<Now n actionable (promoted #N); Later sweep — calls made>",
        "Ledger": "<subsystem> row added | omitted — <reason> | none — no standing machinery shipped>",
    }
    lines = []
    for name in markers:
        value = filled.get(name, placeholders.get(name, "<outcome>"))
        lines.append(f"**{name}:** {value}")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verify", action="store_true", help="run the handover-reading gates (after the handover is written)")
    ap.add_argument("--list", action="store_true", help="print the battery and exit")
    args = ap.parse_args(argv)

    battery = VERIFY if args.verify else GATHER
    phase = "verify" if args.verify else "gather"
    if args.list:
        for g in GATHER:
            print(f"gather  ({g.step})  {g.name}: {' '.join(g.cmd)}")
        for g in VERIFY:
            print(f"verify  ({g.step})  {g.name}: {' '.join(g.cmd)}")
        for g in NIGHTLY:
            print(f"nightly ({g.step})  {g.name}: {' '.join(g.cmd)}  [a .github/workflows/wrap-nightly.yml leg]")
        return 0

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(battery)) as pool:
        results = list(pool.map(run_gate, battery))
    wall = time.monotonic() - t0

    failures = []
    for gate, ok, rc, out in results:
        verdict = "PASS" if ok else "FAIL"
        print(f"── [{verdict}] {gate.name} (step ({gate.step}), exit {rc}, {_ELAPSED.get(gate.name, 0.0):.1f}s) ──")
        body = out.strip()
        if body:
            print(body)
        if not ok:
            failures.append(gate)
        print()

    if phase == "gather":
        print("── draft marker lines — paste into handovers/HANDOVER_LATEST.md and CORRECT; ──")
        print("── placeholders in <> are the session's to fill (the draft is a start, not a record) ──")
        for line in draft_lines(results):
            print(line)
        print()

    slowest = max(results, key=lambda r: _ELAPSED.get(r[0].name, 0.0))[0].name if results else "-"
    print(f"WRAP-GATES-TIMING phase={phase} gates={len(results)} wall={wall:.1f}s slowest={slowest}")
    skipped = unverified_legs(results)
    if skipped:
        print(
            f"UNVERIFIED LEGS — {', '.join(skipped)} passed WITHOUT judging (see each leg's UNVERIFIED line above); say so in the handover."
        )
    if failures:
        print(f"{phase.upper()} FAIL — {len(failures)} gate(s) red: " + ", ".join(f"{g.name} (step ({g.step}))" for g in failures))
        print("Each step in .claude/skills/wrap/SKILL.md documents its own remediation; fix and re-run this batch.")
        return 1
    print(f"{phase.upper()} OK — all {len(results)} gates passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
