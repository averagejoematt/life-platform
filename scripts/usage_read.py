#!/usr/bin/env python3
"""scripts/usage_read.py — the quarterly usage read (#6332), PRINT-ONLY.

Reproduces the 2026-12-10 90-day checkpoint's queries so the next read takes minutes, not a session:

  1. MCP tools        CloudWatch ``LifePlatform/MCP`` ``ToolInvocations`` (dimension ToolName) per registered tool.
  2. Scheduled jobs   Lambda ``AWS/Lambda`` ``Invocations`` for every registry ``probe_functions`` target and the
                      outbound-message functions below, beside the source's ``paused`` state.
  3. Outbound         invocation counts of the functions that email / text / podcast a person (OUTBOUND_FUNCTIONS).
  4. Site pages       unique visitor IPs per page from the CloudFront access logs (``--site``; slow, bot-filtered).

Output: three lists per section — USED, IGNORED (runs but ~unused), ZERO-INVOCATION — printed to stdout.

Read-only by construction: it calls only ``get_metric_data`` / ``list_objects_v2`` / ``get_object`` and writes NOTHING
(no AWS write, no file, no dashboard, no alarm). The operator pastes the output into a private working note and commits
only a NUMBER-FREE dated artifact ``docs/reviews/USAGE_READ_<YYYY-MM-DD>.md`` by hand; that file is what the
``usage-read`` ritual on ``scripts/operating_calendar.py`` reads. The repo is public: never commit the printed counts.

Charter primitives (docs/CHARTER.md): REGISTRY — the ritual is a row in the operating calendar and the job list is
derived from ``source_registry`` / the MCP ``TOOLS`` dict, only the outbound list is declared here. DEAD-MAN — the
calendar row, which reds when no dated artifact lands inside cadence+grace. N/A deliberately: derivation guard beyond the
tests/test_usage_read_6332.py shape check, ratchet (a report has no debt to count) and contract test (nothing consumes
its output programmatically). It adds no schedule, alarm, dashboard or write path (at-rest ruling 2026-11-30).

Usage:  python3 scripts/usage_read.py [--days 90] [--site] [--region us-west-2]
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, "lambdas"), os.path.join(REPO, "mcp"), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_DAYS = 90
#: A function with at most this many invocations in the window is IGNORED rather than USED (zero is its own list).
IGNORED_AT_OR_BELOW = 3
#: Functions that put a message in front of the owner or a reader (email, text, podcast). Declared here: no registry
#: owns "outbound" as a vocabulary yet.
OUTBOUND_FUNCTIONS = (
    "daily-brief",
    "daily-debrief",
    "wednesday-chronicle",
    "coach-panel-podcast",
    "coach-nudge",
    "telegram-coach-worker",
    "telegram-webhook",
)
CF_LOG_BUCKET = "matthew-life-platform-cf-logs"
CF_LOG_PREFIX = "cf/"
BOT_UA = re.compile(r"bot|crawl|spider|python|curl|playwright|headless|monitor|scan|http|wget|java|go-http", re.I)
CRAWLER_PAGES = 40  # an IP touching more distinct pages than this is a crawler or a QA sweep


def classify(counts: dict[str, int]) -> dict[str, list[str]]:
    """Split name -> invocation count into the three printed lists (pure; the unit test pins it)."""
    used = sorted((n for n, c in counts.items() if c > IGNORED_AT_OR_BELOW), key=lambda n: -counts[n])
    ignored = sorted((n for n, c in counts.items() if 0 < c <= IGNORED_AT_OR_BELOW), key=lambda n: -counts[n])
    zero = sorted(n for n, c in counts.items() if c <= 0)
    return {"used": used, "ignored": ignored, "zero": zero}


def _sum_metric(cw, namespace: str, metric: str, dim: str, names: list[str], start: datetime, end: datetime) -> dict[str, int]:
    out = {n: 0 for n in names}
    for i in range(0, len(names), 400):
        chunk = names[i : i + 400]
        queries = [
            {
                "Id": f"m{j}",
                "MetricStat": {
                    "Metric": {"Namespace": namespace, "MetricName": metric, "Dimensions": [{"Name": dim, "Value": n}]},
                    "Period": 86400,
                    "Stat": "Sum",
                },
                "ReturnData": True,
            }
            for j, n in enumerate(chunk)
        ]
        token = None
        while True:
            kw = {"MetricDataQueries": queries, "StartTime": start, "EndTime": end}
            if token:
                kw["NextToken"] = token
            resp = cw.get_metric_data(**kw)
            for r in resp["MetricDataResults"]:
                out[chunk[int(r["Id"][1:])]] += int(sum(r.get("Values", [])))
            token = resp.get("NextToken")
            if not token:
                break
    return out


def mcp_tool_names() -> list[str]:
    """Top-level keys of the TOOLS dict in mcp/registry.py — the same textual derivation as
    deploy/sync_doc_metadata.py::_auto_discover_tool_count (importing the package would read private config)."""
    src = open(os.path.join(REPO, "mcp", "registry.py"), encoding="utf-8").read()
    section = src[src.index("TOOLS = {") :]
    return sorted(set(re.findall(r'^    "([a-z0-9_]+)"\s*:\s*\{', section, re.MULTILINE)))


def job_functions() -> tuple[dict[str, str], set[str]]:
    """(function -> source key, paused source keys) from source_registry — derived, never hand-typed."""
    from ingestion.source_registry import SOURCE_REGISTRY  # type: ignore[import-not-found]

    fns: dict[str, str] = {}
    paused: set[str] = set()
    for key, e in SOURCE_REGISTRY.items():
        if e.get("paused"):
            paused.add(key)
        for fn, _label in e.get("probe_functions") or ():
            fns[fn] = key
    return fns, paused


def _print_lists(title: str, counts: dict[str, int], note=None) -> None:
    lists = classify(counts)
    print(f"\n== {title} ({len(counts)} total) ==")
    for label in ("used", "ignored", "zero"):
        names = lists[label]
        print(f"-- {label.upper() if label != 'zero' else 'ZERO-INVOCATION'} ({len(names)})")
        for n in names:
            print(f"   {n}: {counts[n]}" + (f"  {note(n)}" if note else ""))


def site_pages(s3, start: datetime, end: datetime) -> dict[str, int]:
    """page -> unique non-bot visitor IPs from CloudFront standard logs (GET, 2xx/3xx, crawler IPs removed)."""
    per_ip: dict[str, set[str]] = defaultdict(set)
    pager = s3.get_paginator("list_objects_v2")
    for page in pager.paginate(Bucket=CF_LOG_BUCKET, Prefix=CF_LOG_PREFIX):
        for obj in page.get("Contents", []):
            if not (start <= obj["LastModified"] <= end):
                continue
            body = gzip.decompress(s3.get_object(Bucket=CF_LOG_BUCKET, Key=obj["Key"])["Body"].read()).decode("utf-8", "replace")
            for line in body.splitlines():
                if line.startswith("#"):
                    continue
                f = line.split("\t")
                if len(f) < 11 or f[5] != "GET" or f[8][:1] not in ("2", "3") or BOT_UA.search(f[10].replace("%20", " ")):
                    continue
                per_ip[f[4]].add(f[7])
    pages: dict[str, set[str]] = defaultdict(set)
    for ip, seen in per_ip.items():
        if len(seen) > CRAWLER_PAGES:
            continue
        for p in seen:
            pages[p].add(ip)
    return {p: len(ips) for p, ips in pages.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS)
    ap.add_argument("--site", action="store_true", help="also read CloudFront logs for unique visitors per page (slow)")
    ap.add_argument("--region", default="us-west-2")
    args = ap.parse_args(argv)

    import boto3

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=args.days)
    cw = boto3.client("cloudwatch", region_name=args.region)
    print(f"usage read: {start:%Y-%m-%d} -> {end:%Y-%m-%d} ({args.days} d) — PRINT-ONLY, nothing is written. Do not commit these numbers.")

    tools = mcp_tool_names()
    _print_lists("MCP tools", _sum_metric(cw, "LifePlatform/MCP", "ToolInvocations", "ToolName", tools, start, end))
    print("   (note: qa-smoke and canary probe a few read tools on a clock — treat the top of USED with that in mind)")

    fns, paused = job_functions()
    names = sorted(set(fns) | set(OUTBOUND_FUNCTIONS))
    inv = _sum_metric(cw, "AWS/Lambda", "Invocations", "FunctionName", names, start, end)
    _print_lists(
        "Scheduled jobs (registry probe functions)",
        {n: inv[n] for n in sorted(fns)},
        note=lambda n: "[paused in registry]" if fns[n] in paused else "",
    )
    _print_lists("Outbound messages", {n: inv[n] for n in OUTBOUND_FUNCTIONS})

    if args.site:
        s3 = boto3.client("s3", region_name=args.region)
        _print_lists("Site pages (unique visitor IPs)", site_pages(s3, start, end))
    else:
        print("\n(site pages skipped — pass --site)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
