#!/usr/bin/env python3
"""No plain email address at the owner's domains in a tracked file or in build output.

This repository is public and the site is crawled, so a plain address in either is a free row in a
harvester's list. This gate refuses one unless ``ALLOWED`` names that exact address, in that exact file,
that exact number of times, with a reason.

  python3 scripts/check_contact_addresses.py            # every git-tracked file
  python3 scripts/check_contact_addresses.py --dist www/dist   # a build output directory (nothing is allowed)

Exit 0 clean, 1 violation, 2 the scan was blind (it read no files). Output masks the local part: a CI log is
public too.

What counts as plain: the address itself, and the encodings harvesters already undo (``%40``, HTML entities,
``\\u0040``, "[at]", "(at)"). An address assembled in script from separate parts is not plain, which is how the
privacy policy keeps a working contact route (``www/src/islands/contact.js``).

The allowlist only shrinks: a row whose address has gone, or whose count has dropped, fails as stale. The
addresses in it are written in two parts so that this file passes its own check.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOMAINS = ("averagejoematt.com", "mattsusername.com", "matthewianwalker.com")
SITE, PERSONAL, INBOUND = "averagejoematt.com", "mattsusername.com", "aws.mattsusername.com"

_AT = r"(?:@|%40|&#0*64;|&#x0*40;|&commat;|\\u0040|\s?[\[(]\s?at\s?[\])]\s?)"
# Two steps, for speed over the whole tree: find a domain, then read backwards from it for "local part, at sign".
_DOMAIN = re.compile("(?:" + "|".join(re.escape(d) for d in DOMAINS) + r")(?![A-Za-z0-9-])", re.IGNORECASE)
_BEFORE = re.compile(r"([A-Za-z0-9][A-Za-z0-9._%+-]{0,63})" + _AT + r"((?:[a-z0-9-]+\.)*)$", re.IGNORECASE)
_WINDOW = 160

_SENDS = "2026-12-31: live mail configuration; the code sends to or from this address"
_COMMENT = "2026-12-31: names the address in a comment beside live mail code; editing it would redeploy the fleet"

# (file, local part, domain, exact count, dated reason)
ALLOWED: tuple[tuple[str, str, str, int, str], ...] = (
    ("site/.well-known/security.txt", "security", PERSONAL, 1, "2026-12-31: RFC 9116 requires a public security contact"),
    (".github/workflows/remediation-agent.yml", "awsdev", PERSONAL, 1, "2026-12-31: the remediation agent's git identity"),
    ("cdk/cdk.json", "lifeplatform", PERSONAL, 2, _SENDS),
    ("cdk/stacks/core_stack.py", "awsdev", PERSONAL, 1, _SENDS),
    ("cdk/stacks/email_stack.py", "awsdev", PERSONAL, 1, _SENDS),
    ("cdk/stacks/lambda_helpers.py", "lifeplatform", PERSONAL, 2, _SENDS),
    ("cdk/stacks/operational_stack.py", "awsdev", PERSONAL, 9, _SENDS),
    ("cdk/stacks/operational_stack.py", "insight", INBOUND, 1, _SENDS),
    ("cdk/stacks/web_alarms.py", "awsdev", PERSONAL, 1, _COMMENT),
    ("deploy/send_prereg_lock_email.py", "lifeplatform", PERSONAL, 1, _SENDS),
    ("deploy/setup_email_subscriber.sh", "lifeplatform", PERSONAL, 1, _SENDS),
    ("infra/iam/github-actions-remediation-role.permissions.json", "awsdev", PERSONAL, 1, _SENDS),
    ("lambdas/common/email_identity.py", "elena", SITE, 1, _COMMENT),
    ("lambdas/content/story_questions.py", "insight", INBOUND, 1, _SENDS),
    ("lambdas/emails/ai_review_pack_lambda.py", "lifeplatform", PERSONAL, 2, _SENDS),
    ("lambdas/emails/anomaly_detector_lambda.py", "awsdev", PERSONAL, 2, _SENDS),
    ("lambdas/emails/coach_panel_podcast_lambda.py", "lifeplatform", PERSONAL, 1, _SENDS),
    ("lambdas/emails/insight_email_parser_lambda.py", "awsdev", PERSONAL, 1, _SENDS),
    ("lambdas/emails/insight_email_parser_lambda.py", "insight", INBOUND, 2, _COMMENT),
    ("lambdas/emails/partner_email_lambda.py", "awsdev", PERSONAL, 1, _SENDS),
    ("lambdas/operational/alert_digest_lambda.py", "awsdev", PERSONAL, 4, _SENDS),
    ("lambdas/operational/dlq_consumer_lambda.py", "awsdev", PERSONAL, 2, _SENDS),
    ("lambdas/operational/permanence_lambda.py", "awsdev", PERSONAL, 2, _SENDS),
    ("lambdas/operational/traffic_digest_lambda.py", "awsdev", PERSONAL, 2, _SENDS),
    ("remediation/agent.py", "awsdev", PERSONAL, 1, _SENDS),
)


def find(text: str) -> list[tuple[str, str, int]]:
    """Every plain address in ``text`` as (local part, domain, line number), lower-cased."""
    out = []
    for m in _DOMAIN.finditer(text):
        before = _BEFORE.search(text[max(0, m.start() - _WINDOW) : m.start()])
        if before:
            domain = (before.group(2) + m.group(0)).lower()
            out.append((before.group(1).lower(), domain, text.count("\n", 0, m.start()) + 1))
    return out


def mask(local: str, domain: str) -> str:
    return f"{local[:1]}***@{domain}"


def _read(path: str) -> str | None:
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8", errors="replace")
    except (FileNotFoundError, IsADirectoryError):  # deleted in the working tree, or a submodule entry
        return None


def tracked_files(root: str = ROOT) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True)  # nosec B603 B607 - fixed argv
    return [f for f in out.stdout.decode("utf-8").split("\0") if f]


def scan_files(files: list[str], root: str = ROOT, allowed=ALLOWED) -> tuple[list[str], int]:
    """(issues, files read). Counts are exact, so an extra copy in an allowed file fails and so does a stale row."""
    budget = {(p, local, dom): n for p, local, dom, n, _why in allowed}
    seen: Counter = Counter()
    lines: dict[tuple, list[int]] = {}
    read = 0
    for rel in files:
        text = _read(os.path.join(root, rel))
        if text is None:
            continue
        read += 1
        for local, dom, line in find(text):
            seen[(rel, local, dom)] += 1
            lines.setdefault((rel, local, dom), []).append(line)
    issues = []
    for key, n in sorted(seen.items()):
        rel, local, dom = key
        if n > budget.get(key, 0):
            where = ", ".join(str(x) for x in lines[key][:8])
            issues.append(f"{rel}: plain address {mask(local, dom)} x{n}, allowed {budget.get(key, 0)} (line {where})")
    for key, n in sorted(budget.items()):
        if seen[key] < n:
            issues.append(f"{key[0]}: stale allowlist row {mask(key[1], key[2])}: allows {n}, found {seen[key]}; lower or remove it")
    return issues, read


def dist_issues(dist: str) -> list[str]:
    """Issues in a build output directory. Built pages have no allowlist."""
    files = [os.path.relpath(os.path.join(d, n), dist) for d, _dirs, names in os.walk(dist) for n in names]
    issues, read = scan_files(sorted(files), root=dist, allowed=())
    return issues if read else [f"{dist}: no files to scan for contact addresses"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dist", help="scan this build output directory instead of the tracked tree")
    args = ap.parse_args(argv)
    if args.dist:
        issues, read = dist_issues(args.dist), 1
    else:
        issues, read = scan_files(tracked_files())
    if not read:
        print("contact addresses: BLIND, no files were read", file=sys.stderr)
        return 2
    for issue in issues:
        print(f"::error::{issue}")
    if issues:
        print("Use an example.invalid address in a test, a token such as SITE_CONTACT in a doc, or add a dated row to ALLOWED.")
        return 1
    print("contact addresses: clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
