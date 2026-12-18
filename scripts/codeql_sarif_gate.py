#!/usr/bin/env python3
"""scripts/codeql_sarif_gate.py — fail a CodeQL run on any finding missing from the reviewed baseline (#6705).

WHY THIS EXISTS
---------------
The repo went private on 2026-12-17. Code scanning on a private repository needs paid GitHub
Code Security, so the SARIF upload that used to carry CodeQL's verdict (the Security tab, its
alert list and the dismissals written there) is gone: every analyze step failed at the upload.
The owner ruling (2026-12-18) keeps CodeQL, the only dataflow SAST here (#1660), and does not
pay for code scanning. So `.github/workflows/codeql.yml` now analyzes with `upload: never`,
writes the SARIF to a local directory, and this script is the verdict:

  * every SARIF result whose (rule id, path) pair is in `.github/codeql/baseline.json` is
    accepted — each baseline entry is a reviewed finding with a one-line reason;
  * any other result fails the job and is printed (rule, path, line, message), so the run's
    log is the triage surface the Security tab used to be.

MATCHING
--------
On (rule id, path), never on line numbers: an unrelated edit above a baselined finding moves
its line, and a baseline that churned on every such edit would be rubber-stamped. The cost is
that a SECOND finding of the same rule in an already-baselined file is accepted too; a baseline
entry therefore accepts a rule in a file, and its reason has to hold for the whole file.

A baseline entry that matched nothing in this run (for this run's language) is printed as a
stale-entry notice, not a failure: query packs change between bundle versions, and a removed
finding is good news, not a red. Delete the entry when you see the notice.

The drift sentinel's `codeql_alerts` leg reads this workflow's newest completed run on main
(`deploy/drift_sentinel.py::check_codeql_alerts`), so a red here is a red there.

CLI
---
    python3 scripts/codeql_sarif_gate.py --sarif-dir <dir> [--baseline <file>] [--language python]

Exit 0 = every result is baselined. Exit 1 = at least one new finding, or the inputs are
unreadable (no SARIF file, malformed baseline): a gate that cannot read its input has not
passed.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ACCEPTED_FILE = os.path.join(_ROOT, ".github", "codeql", "baseline.json")

# The rule-id prefix CodeQL uses per analyzed language. A matrix leg only sees its own
# language's SARIF, so the stale-entry notice must only consider that language's entries.
LANGUAGE_RULE_PREFIX = {"python": "py/", "javascript-typescript": "js/", "javascript": "js/"}

REQUIRED_ENTRY_KEYS = ("rule", "path", "reason")


class GateInputError(Exception):
    """The gate could not read what it judges. Never a pass."""


def load_baseline(path):
    """Read and validate the baseline. Returns {(rule, path): reason}.

    Every entry must carry a rule, a path and a non-empty reason: an entry without a reason
    is an unreviewed dismissal, which is exactly what the baseline replaces."""
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise GateInputError(f"baseline {path} unreadable: {e}") from e
    entries = doc.get("accepted") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        raise GateInputError(f"baseline {path} has no `accepted` list")
    out = {}
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise GateInputError(f"baseline entry {i} is not an object")
        missing = [k for k in REQUIRED_ENTRY_KEYS if not str(e.get(k) or "").strip()]
        if missing:
            raise GateInputError(f"baseline entry {i} ({e.get('rule')} @ {e.get('path')}) is missing {missing}")
        key = (e["rule"].strip(), e["path"].strip())
        if key in out:
            raise GateInputError(f"baseline entry {i} duplicates {key}")
        out[key] = e["reason"].strip()
    return out


def _result_path(result):
    locs = result.get("locations") or []
    if not locs:
        return "", None
    phys = (locs[0] or {}).get("physicalLocation") or {}
    uri = ((phys.get("artifactLocation") or {}).get("uri")) or ""
    if uri.startswith("file://"):
        uri = uri[len("file://") :]
    line = (phys.get("region") or {}).get("startLine")
    return uri, line


def read_results(sarif_paths):
    """Every result in the SARIF files as dicts {rule, path, line, message}.

    A result with no ruleId of its own carries its rule as `rule.id` (SARIF 2.1.0 §3.27.7)."""
    if not sarif_paths:
        raise GateInputError("no SARIF file found — the analyze step wrote nothing to judge")
    results = []
    for p in sarif_paths:
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            raise GateInputError(f"SARIF {p} unreadable: {e}") from e
        runs = doc.get("runs")
        if not isinstance(runs, list):
            raise GateInputError(f"SARIF {p} has no `runs` list")
        for run in runs:
            for r in run.get("results") or []:
                rule = r.get("ruleId") or ((r.get("rule") or {}).get("id")) or ""
                path, line = _result_path(r)
                msg = ((r.get("message") or {}).get("text") or "").splitlines()
                results.append({"rule": rule, "path": path, "line": line, "message": msg[0] if msg else ""})
    return results


def judge(results, baseline, language=None):
    """→ (new_findings, stale_baseline_keys). Pure; no I/O."""
    new = [r for r in results if (r["rule"], r["path"]) not in baseline]
    seen = {(r["rule"], r["path"]) for r in results}
    prefix = LANGUAGE_RULE_PREFIX.get(language or "")
    stale = sorted(k for k in baseline if k not in seen and (prefix is None or k[0].startswith(prefix)))
    return new, stale


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sarif-dir", required=True, help="directory the analyze step wrote its *.sarif files to")
    ap.add_argument("--baseline", default=DEFAULT_ACCEPTED_FILE)
    ap.add_argument("--language", default=None, help="the matrix language; scopes the stale-entry notice")
    args = ap.parse_args(argv)

    try:
        baseline = load_baseline(args.baseline)
        results = read_results(sorted(glob.glob(os.path.join(args.sarif_dir, "*.sarif"))))
    except GateInputError as e:
        print(f"::error::CodeQL SARIF gate could not read its input: {e}")
        return 1

    new, stale = judge(results, baseline, args.language)
    print(f"CodeQL SARIF gate: {len(results)} result(s), {len(results) - len(new)} baselined, {len(new)} new")
    for key in stale:
        print(f"::notice::stale baseline entry (no longer reported): {key[0]} @ {key[1]} — delete it from the baseline")
    if not new:
        return 0
    for r in sorted(new, key=lambda r: (r["rule"], r["path"], r["line"] or 0)):
        print(f"::error file={r['path']},line={r['line'] or 1}::NEW CodeQL finding {r['rule']} @ {r['path']}:{r['line']} — {r['message']}")
    print(
        "Each new finding is fixed, or reviewed and added to .github/codeql/baseline.json with a reason. "
        "A genuine, reachable vulnerability is never baselined (#6705)."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
