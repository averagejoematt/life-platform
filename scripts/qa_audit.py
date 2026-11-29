#!/usr/bin/env python3
"""qa_audit.py — /qa audit (#1450): recompute the QA coverage map and report drift.

The 2026-07-18 QA review needed a three-agent survey to answer "what does QA
actually cover?" (site/ vs manifest vs each sweep vs alarms). This script makes
that a deterministic, repeatable ritual: everything derives at run time from
qa/qa_manifest.py (THE page registry, #1426) + the repo's own sweep/workflow/
CDK sources — no hand lists, no cached numbers.

What it computes
  registry   site/ files vs manifest: unregistered pages, ghost entries, the
             EXEMPT ledger (every exemption carries its reason)
  sweeps     per-layer page coverage, each derived from a manifest facet:
             smoke / structural / static-core / leak-scan / visual (Playwright)
             / AI-vision (deploy tier-1 + weekly full, #1428) / WebKit weekly
             (tier<=2, #1434)
  uncovered  surface with NO check: pages without a visual def, manifest-declared
             /api endpoints no smoke status-check covers — enumerated, not counted
  silent_skips  every state where a page is skipped without failing anything:
             weekly-only AI vision, leak-scan exclusions, policy exemptions,
             budget-tier pauses (#1440), the #1452 QA-depth dial
  consumers  the derive-don't-relist contract: each sweep consumer must
             reference qa_manifest (a hand list re-growing is drift)
  workflows  the QA workflow inventory: cron, gating vs advisory (computed from
             rollback steps / pull_request triggers, not a hand list), failure
             surface, #1452 dial sensitivity
  alarms     QA-relevant CloudWatch alarms declared in cdk/stacks/*.py (#1445)
  drift      the hard-failure rollup (non-zero exit): unregistered/ghost pages,
             a consumer that stopped deriving, zero QA alarms found

Usage
  python3 scripts/qa_audit.py            # human report; exits 1 on hard drift
  python3 scripts/qa_audit.py --json     # machine-readable audit dict
  python3 scripts/qa_audit.py --live     # + read-only AWS reads (qa-level dial,
                                         #   budget tier, live alarm states);
                                         #   skipped gracefully without creds

Offline by default (repo-only, runs in seconds — the #1450 "~10 minutes
standalone" bar with room to spare). No Playwright, no Bedrock, no writes ever.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
for _p in (_REPO, _HERE, os.path.join(_REPO, "lambdas"), os.path.join(_REPO, "deploy")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from qa import qa_manifest  # noqa: E402


def _skill_registry():
    """The ONE registry for Claude Code skills + agents (scripts/skill_registry.py)."""
    import importlib.util
    import os as _os

    _here = _os.path.dirname(_os.path.abspath(__file__))
    _cands = [_os.path.join(_here, "skill_registry.py"), _os.path.join(_here, "..", "scripts", "skill_registry.py")]
    for _p in _cands:
        if _os.path.isfile(_p):
            spec = importlib.util.spec_from_file_location("_skill_registry", _p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise FileNotFoundError("scripts/skill_registry.py not found")


QA_LEVEL_PARAM = "/life-platform/qa-level"
BUDGET_TIER_PARAM = "/life-platform/budget-tier"

# The derive-don't-relist contract (#1426): every sweep consumer must read the
# manifest, never re-list pages. file → marker that proves derivation.
CONSUMER_CONTRACT = {
    os.path.join(_REPO, "qa", "visual_qa.py"): "qa_manifest",
    os.path.join(_REPO, "deploy", "smoke_test_site.sh"): "qa_manifest",
    os.path.join(_REPO, "deploy", "restart_verify_rendered.py"): "qa_manifest",
    os.path.join(_REPO, "qa", "site_review_bindings.py"): "qa_manifest",
    str(_skill_registry().require_skill("qa")): "qa_manifest",
}

# QA workflow inventory surface (which files to characterize, not what they mean —
# gating/advisory/dial facts are computed from each file's own text below).
QA_WORKFLOWS = ["ci-cd.yml", "site-deploy.yml", "v4-gate.yml", "surface-drift.yml", "visual-qa.yml", "webkit-mobile-qa.yml"]

_QA_ALARM_TOKENS = ("qa", "smoke", "reader", "visual", "accuracy")


def budget_gate_bands():
    """[(gate, cutoff_tier)] for the CI gates budget can pause — DERIVED, never restated.

    #2650: read from `budget_guard`'s own `_FEATURE_CUTOFF`, the table `allow()` enforces
    at runtime, and over `CI_GATE_FEATURES`, the set budget_guard itself declares to be CI
    gates. Neither the gate names nor their bands are written here, so a gate that moves
    band — as both of these did in #1927 — moves in this report on the same commit.

    Returns None when budget_guard cannot be imported, so the caller can say "not derived"
    rather than printing a confident number from nothing. A missing import is exactly how
    a literal creeps back.
    """
    try:
        from ai.budget_guard import _FEATURE_CUTOFF, CI_GATE_FEATURES

        return [(g, _FEATURE_CUTOFF[g]) for g in CI_GATE_FEATURES if g in _FEATURE_CUTOFF]
    except Exception:  # noqa: BLE001 — an audit must not die because a table moved
        return None


def _budget_pause_detail(live=None):
    """The budget-pause line, with each CI gate's band read out of budget_guard."""
    live = live or {}
    bands = budget_gate_bands()
    if bands is None:
        return "budget bands NOT DERIVED — could not import lambdas/ai/budget_guard.py; treat any band claim here as unknown"

    # SSM returns the tier as a STRING. Comparing "1" to an int silently yields no verdict
    # at all, which would have made the live half of this fix quietly inert.
    try:
        tier = int(live["budget_tier"])
    except (KeyError, TypeError, ValueError):
        tier = None
    parts = []
    for gate, cutoff in bands:
        state = ""
        if tier is not None:
            state = " — PAUSED now" if tier >= cutoff else " — ACTIVE now"
        parts.append(f"{gate}: pauses at tier >= {cutoff}{state}")
    detail = (
        "CI gate bands, derived from budget_guard._FEATURE_CUTOFF (ADR-125; #1927 moved both out of band 1, "
        "where they were dark 26 of 30 days while still reporting green): " + "; ".join(parts)
    )
    detail += " — a paused gate renders SKIPPED-BY-BUDGET + the QAPausedByBudget metric; deterministic sweeps unaffected"
    if tier is not None:
        detail += f"; live tier now: {tier}"
    else:
        detail += "; live tier not read (offline — pass --live), so no ACTIVE/PAUSED verdict is claimed"
    return detail


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


# ── registry: site/ vs manifest ──────────────────────────────────────────────
def registry_section():
    unregistered, ghosts = qa_manifest.self_check()
    return {
        "pages_total": len(qa_manifest.MANIFEST),
        "unregistered": sorted(unregistered),
        "ghosts": sorted(ghosts),
        "exempt": dict(qa_manifest.EXEMPT),
    }


# ── sweeps: per-layer coverage, straight from the manifest facets ────────────
def sweeps_section():
    m = qa_manifest.MANIFEST
    total = len(m)
    visual = [p for p in m if p.get("visual")]
    tier1_visual = [p for p in visual if p["tier"] == 1]
    webkit = qa_manifest.visual_pages()
    webkit_sel = [p for p in webkit if (p.get("tier") or 0) <= 2]

    def row(pages, runs_at, gating):
        return {"pages": len(pages), "of": total, "runs_at": runs_at, "gating": gating}

    return {
        "smoke": row(qa_manifest.smoke_rows(), "every deploy + nightly qa_smoke_lambda (its prose judge nightly only, #6340)", True),
        "structural": row(qa_manifest.structural_rows(), "every smoke run (#1429)", True),
        "static_core": row(qa_manifest.static_core_paths(), "every smoke run (#1395)", True),
        "leak_scan": row(qa_manifest.leak_scan_paths(), "restart_verify_rendered (reset verification)", False),
        "visual": row(visual, "every deploy (ci-cd/site-deploy, deterministic) + daily standalone (#749)", True),
        "ai_vision_deploy": row(tier1_visual, "on demand — an ai_qa=true deploy dispatch, --ai-qa-max-tier 1 (#1428/#6340)", True),
        "ai_vision_weekly": row(visual, "Sunday/manual standalone fire — full surface (#1428)", False),
        "webkit_weekly": row(webkit_sel, "Tuesdays 21:37 UTC — tier<=2, advisory (#1434)", False),
    }


# ── uncovered surface ────────────────────────────────────────────────────────
def smoke_checked_endpoints():
    """The endpoints the smoke script actually checks: the named hand `check_status`
    calls (still parsed, so a removed one is still caught as drift) UNION — since
    #1586 — the full manifest-derived JSON-health sweep (deploy/smoke_test_site.sh's
    "Manifest api_deps" section, present iff the script sources qa_manifest's
    `--emit api_deps` emitter). That section checks the DISTINCT union of every
    manifest api_dep by construction, so once it's present the ratchet is
    self-maintaining — a newly-declared api_dep is swept the moment it lands in
    the manifest, with no separate list to keep in sync here."""
    text = _read(os.path.join(_REPO, "deploy", "smoke_test_site.sh"))
    checked = set(re.findall(r'check_status\s+"(/api/[^"|]+)"', text)) | set(
        re.findall(r'check_status\s+"[^"]*"\s+"\$BASE(/api/[^"]+)"', text)
    )
    if "--emit" in text and "api_deps" in text:
        checked |= set(qa_manifest.api_dep_endpoints())
    # #2652 box 3: the router-derived long-tail sweep counts iff the smoke actually
    # invokes it — same presence rule as the #1586 section above. A derivation failure
    # (a prefix route without a probe, a stale override, a broken route walk) degrades
    # to NOT-swept rather than crashing the audit: every sweep-tier route then reads
    # UNCOVERED in the ledger below — loud in the right direction — while the ratchet
    # itself is enforced where it can name the culprit (tests/test_api_sweep_2652.py,
    # and the smoke section failing when the checker cannot derive its rows).
    if "api_sweep_check.py" in text:
        try:
            checked |= set(qa_manifest.api_sweep_routes())
        except Exception:  # noqa: BLE001 — degrade to uncovered, never to a dead audit
            pass
    return sorted(checked)


# #2652: routes deliberately NOT swept, each with a written reason. The rule the issue sets
# is that the uncovered count is 0 OR every exception carries a reason — so an exception is
# DATA here, not a comment, and `live_api_coverage()` subtracts it.
#
# Only the mechanically defensible class is listed: a write door cannot be swept by a status
# probe, because a GET against it is a 405 and a POST against it would mutate Matthew's data
# on every deploy. Everything else stays in the residual on purpose — an exception nobody
# wrote a reason for is the grandfathering this issue is about.
OUT_OF_SCOPE_ROUTES = {
    "write_doors": (
        "POST-only write doors: a GET is a 405 and a POST would mutate real data on every deploy "
        "sweep. Their behaviour is covered by unit tests over the handler, not by a status probe. "
        "Derived from the router's own declared methods, never hand-listed."
    ),
}


def live_api_coverage():
    """Coverage against the LIVE ROUTE TABLE — the denominator this issue is about.

    #2652: `uncovered_section` measured manifest-declared api_deps against the smoke sweep,
    so its denominator was the REGISTRY. A route that was never registered could not appear
    as uncovered, and 82 pre-existing routes were invisible — `qa_audit` reported "0
    endpoints uncovered" while two live 502s (#2656, #2657) sat inside the uncovered set.
    The classic guard-the-instance error, in the instrument that reports coverage.

    `surface-drift.yml` blocks only NEW unregistered routes (it is diff-only), which is
    exactly why the 82 were grandfathered: nothing ever looked at the standing set.

    The denominator is `endpoint_registry.discover_endpoint_records()` — the same AST walk
    `sync_doc_metadata` uses for the published endpoint count, so the two cannot disagree.
    Returns None when that walk is unavailable, so the report can say "not derived" instead
    of printing a coverage percentage computed from nothing.
    """
    try:
        import endpoint_registry

        records = endpoint_registry.discover_endpoint_records()
    except Exception:  # noqa: BLE001 — an audit must not die because a helper moved
        return None
    if not records:
        return None

    live = {p: r for p, r in records.items() if p.startswith("/api/")}
    swept = set(smoke_checked_endpoints()) | set(qa_manifest.api_dep_endpoints())
    write_doors = sorted(p for p, r in live.items() if r.methods and set(r.methods) <= {"POST"})
    uncovered = sorted(p for p in live if p not in swept and p not in write_doors)
    return {
        "live_routes": len(live),
        "swept": sorted(p for p in live if p in swept),
        "out_of_scope": {"write_doors": write_doors, "reason": OUT_OF_SCOPE_ROUTES["write_doors"]},
        "uncovered": uncovered,
        "uncovered_count": len(uncovered),
        "note": (
            "denominator = the live site-api route table (endpoint_registry.discover_endpoint_records), "
            "NOT the manifest — a route that was never registered must still be able to read as uncovered "
            "(#2652). Since box 3 landed, every route is swept (a declared api_dep, a smoke hand check, or "
            "the router-derived api_sweep long tail) or carries the derived write-door reason — `uncovered` "
            "must stay EMPTY. A name appearing here is a route that fell out of every sweep (or a new "
            "unadjudicated mechanism) and is the queue to work, not an accepted state."
        ),
    }


def uncovered_section():
    no_visual = sorted(p["path"] for p in qa_manifest.MANIFEST if not p.get("visual") and not p.get("visual_variants"))
    # #1586: the declared universe is every api_dep the manifest names (not just
    # the /api/-prefixed subset) — the smoke JSON-health sweep checks all of them,
    # so the ratchet should too (a stale /journal/posts.json or /panelcast/
    # episodes.json dep is exactly as real a drift as a stale /api/ one).
    declared = sorted(qa_manifest.api_dep_endpoints())
    checked = set(smoke_checked_endpoints())
    return {
        "no_visual_def": no_visual,
        "api_deps_declared": len(declared),
        "api_deps_unchecked": [d for d in declared if d not in checked],
        "live_api_coverage": live_api_coverage(),
        "note": (
            "api_deps_unchecked = manifest-declared endpoints the smoke JSON-health sweep (#1586, deploy/"
            "smoke_test_site.sh's 'Manifest api_deps' section) does not cover — empty on a healthy repo; a "
            "non-empty result means that section stopped deriving from qa_manifest.api_dep_endpoints()"
        ),
    }


# ── silent skips ─────────────────────────────────────────────────────────────
def silent_skips_section(live=None):
    live = live or {}
    m = qa_manifest.MANIFEST
    weekly_only = [p["path"] for p in m if p.get("visual") and p["tier"] > 1]
    no_leak = [p["path"] for p in m if not p.get("leak_scan")]
    skips = [
        {
            "kind": "ai_vision_weekly_only",
            "detail": (
                f"{len(weekly_only)} tier>1 pages get AI-vision ONLY on the Sunday/manual standalone fire (#1428): "
                "deploy-time AI is tier-1 only"
            ),
            "pages": weekly_only,
        },
        {
            "kind": "leak_scan_excluded",
            "detail": f"{len(no_leak)} pages excluded from the reset leak scan (redirect stubs — targets are scanned)",
            "pages": no_leak,
        },
        {
            "kind": "exempt_by_policy",
            "detail": "; ".join(f"{k}: {v}" for k, v in qa_manifest.EXEMPT.items()),
            "pages": sorted(qa_manifest.EXEMPT),
        },
        {
            "kind": "budget_pause",
            # #2650: this used to assert, as a PROSE LITERAL, that band one paused the
            # AI-vision and reader-truth layers — and the file never imported
            # budget_guard. #1927 had already moved both gates from band 1 to band 3
            # (ADR-125 amendment 2026-08-03) — precisely because sitting in band 1 left
            # them dark 26 of 30 days while still reporting green. So at the live tier the
            # gates DO run and this audit said they do not, and `/qa` tells the operator to
            # read this FIRST. A drift-detection instrument that had itself drifted.
            #
            # The band is now derived per gate from budget_guard's own cutoff table — the
            # same table the runtime enforces — so the two cannot disagree again.
            "detail": _budget_pause_detail(live),
        },
        {
            "kind": "qa_level_dial",
            "detail": (
                f"SSM {QA_LEVEL_PARAM} (#1452): lean strips AI/reader-truth from the standalone sweeps, off skips them; "
                "deploy-gating QA is structurally exempt; unreadable = fail-open standard"
                + (f"; live value now: {live['qa_level']}" if "qa_level" in live else "; live value not read (offline — pass --live)")
            ),
        },
        {
            "kind": "webkit_tier_cap",
            "detail": "the weekly WebKit run sweeps tier<=2 only (#1434) — tier-3/4 pages never see the iOS-Safari engine",
        },
    ]
    return skips


# ── consumers: the derive-don't-relist contract ──────────────────────────────
def consumer_drift(contract=None):
    drift = []
    for path, marker in (contract or CONSUMER_CONTRACT).items():
        if not os.path.exists(path):
            drift.append(f"{path}: MISSING (sweep consumer gone?)")
        elif marker not in _read(path):
            drift.append(f"{path}: no longer references {marker} — a hand list has re-grown (#1426 drift)")
    return drift


# ── workflows: gating vs advisory, failure surface, dial sensitivity ─────────
def workflows_section():
    out = []
    for name in QA_WORKFLOWS:
        path = os.path.join(_REPO, ".github", "workflows", name)
        if not os.path.exists(path):
            out.append({"file": name, "missing": True, "gating": None, "dial_sensitive": None})
            continue
        text = _read(path)
        gating = bool(re.search(r"rollback_(site|lambda)\.sh|cdk deploy", text)) or "pull_request:" in text
        surfaces = [
            s for s, tok in (("sns", "sns publish"), ("advisory-issue", "advisory-failure-issue"), ("rollback", "rollback_")) if tok in text
        ]
        out.append(
            {
                "file": name,
                "crons": re.findall(r"cron:\s*'([^']+)'", text),
                "invokes_visual_qa": "qa/visual_qa.py" in text,
                "invokes_smoke": "smoke_test_site.sh" in text,
                "gating": gating,
                "failure_surface": surfaces,
                "dial_sensitive": QA_LEVEL_PARAM in text,
            }
        )
    return out


# ── alarms: QA-relevant CloudWatch alarms declared in CDK ────────────────────
def alarms_section():
    stacks_dir = os.path.join(_REPO, "cdk", "stacks")
    all_alarms = []
    for fn in sorted(os.listdir(stacks_dir)):
        if not fn.endswith(".py"):
            continue
        text = _read(os.path.join(stacks_dir, fn))
        names = set(re.findall(r'alarm_name\s*=\s*f?"([^"]+)"', text))
        # the monitoring stack's local helpers take (alarm_id, alarm_name, ...) positionally
        names |= set(re.findall(r'_alarm\(\s*"[^"]+",\s*"([^"{}]+)"', text))
        for name in sorted(names):
            all_alarms.append({"name": name, "stack": fn})
    qa_alarms = [a for a in all_alarms if any(tok in a["name"].lower() for tok in _QA_ALARM_TOKENS)]
    return {"declared_total": len(all_alarms), "qa_alarms": qa_alarms}


# ── optional read-only live reads (--live) ───────────────────────────────────
def live_reads():
    out = {}
    try:
        import boto3

        ssm = boto3.client("ssm", region_name="us-west-2")
        for key, param, default in (
            ("qa_level", QA_LEVEL_PARAM, "standard (param unset — fail-open default)"),
            ("budget_tier", BUDGET_TIER_PARAM, None),
        ):
            try:
                out[key] = ssm.get_parameter(Name=param)["Parameter"]["Value"]
            except Exception as e:
                if default is not None and "ParameterNotFound" in str(e):
                    out[key] = default
                else:
                    out[f"{key}_error"] = str(e)[:120]
        cw = boto3.client("cloudwatch", region_name="us-west-2")
        alarms = cw.describe_alarms(AlarmNamePrefix="qa-", MaxRecords=50, AlarmTypes=["MetricAlarm"]).get("MetricAlarms", [])
        out["qa_alarm_states"] = {a["AlarmName"]: a["StateValue"] for a in alarms}
    except Exception as e:
        out["error"] = f"live reads unavailable ({str(e)[:120]}) — offline audit is complete without them"
    return out


# ── rollup ───────────────────────────────────────────────────────────────────
def build_audit(live=False):
    live_data = live_reads() if live else {}
    reg = registry_section()
    consumers = consumer_drift()
    alarms = alarms_section()
    audit = {
        "pages": [{"path": p["path"], "tier": p["tier"], "content_class": p["content_class"]} for p in qa_manifest.MANIFEST],
        "registry": reg,
        "sweeps": sweeps_section(),
        "uncovered": uncovered_section(),
        "silent_skips": silent_skips_section(live_data),
        "consumers": {"contract": sorted(os.path.relpath(p, _REPO) for p in CONSUMER_CONTRACT), "drift": consumers},
        "workflows": workflows_section(),
        "alarms": alarms,
        "live": live_data,
    }
    audit["drift"] = hard_drift(audit)
    return audit


def hard_drift(audit):
    """The non-zero-exit class: real registry/derivation breaks, not judgement calls."""
    drift = []
    reg = audit["registry"]
    for p in reg["unregistered"]:
        drift.append(f"UNREGISTERED page under site/: {p} — add a qa_manifest entry or an EXEMPT reason")
    for p in reg["ghosts"]:
        drift.append(f"GHOST manifest entry (no file under site/): {p}")
    drift.extend(audit["consumers"]["drift"])
    if not audit["alarms"]["qa_alarms"]:
        drift.append("zero QA-relevant alarms declared in cdk/stacks/ — the #1445 qa-smoke alarms are gone")
    for w in audit["workflows"]:
        if w.get("missing"):
            drift.append(f"QA workflow missing: {w['file']}")
    return drift


def render(audit):
    L = []
    reg, sw, unc = audit["registry"], audit["sweeps"], audit["uncovered"]
    L.append("QA COVERAGE MAP — derived live from qa/qa_manifest.py + repo sources (#1450)")
    L.append(f"  pages registered: {reg['pages_total']} · unregistered: {len(reg['unregistered'])} · ghosts: {len(reg['ghosts'])}")
    for k, v in reg["exempt"].items():
        L.append(f"  exempt {k} — {v}")
    L.append("")
    L.append("  layer              pages   gating  runs at")
    for name, rowd in sw.items():
        L.append(f"  {name:<18} {rowd['pages']:>3}/{rowd['of']:<4} {'GATE  ' if rowd['gating'] else 'advis.'}  {rowd['runs_at']}")
    L.append("")
    L.append(f"UNCOVERED SURFACE (enumerated — {len(unc['no_visual_def'])} pages, {len(unc['api_deps_unchecked'])} endpoints)")
    for p in unc["no_visual_def"]:
        L.append(f"  no visual def: {p}")
    for d in unc["api_deps_unchecked"]:
        L.append(f"  api dep never status-checked by smoke: {d}")
    L.append(f"  ({unc['note']})")
    L.append("")
    # #2652: the denominator that matters. The block above measures manifest-declared deps
    # against the smoke sweep — a registry denominator, which cannot see a route that was
    # never registered. This one counts against the LIVE ROUTE TABLE.
    cov = unc.get("live_api_coverage")
    if cov is None:
        L.append("LIVE /api COVERAGE — NOT DERIVED (endpoint_registry unavailable); no coverage claim is made")
    else:
        L.append(
            f"LIVE /api COVERAGE — {len(cov['swept'])} swept · {len(cov['out_of_scope']['write_doors'])} out of scope "
            f"· {cov['uncovered_count']} UNCOVERED of {cov['live_routes']} live routes"
        )
        L.append(f"  out of scope — write doors: {cov['out_of_scope']['reason']}")
        for r in cov["out_of_scope"]["write_doors"]:
            L.append(f"    out of scope: {r}")
        for r in cov["uncovered"]:
            L.append(f"  UNCOVERED (no sweep, no written reason): {r}")
        L.append(f"  ({cov['note']})")
    L.append("")
    L.append("SILENT-SKIP STATES")
    for s in audit["silent_skips"]:
        L.append(f"  [{s['kind']}] {s['detail']}")
    L.append("")
    L.append("QA WORKFLOWS")
    for w in audit["workflows"]:
        if w.get("missing"):
            L.append(f"  {w['file']}: MISSING")
            continue
        L.append(
            f"  {w['file']:<22} {'GATING  ' if w['gating'] else 'advisory'} crons={w['crons'] or ['-']} "
            f"fail-surface={w['failure_surface'] or ['none']} dial={'yes' if w['dial_sensitive'] else 'exempt'}"
        )
    L.append("")
    cons = audit["consumers"]
    L.append("CONSUMER DERIVATION (#1426 — every sweep consumer must read the manifest)")
    for c in cons["contract"]:
        L.append(f"  {c}: {'DRIFT' if any(c in d for d in cons['drift']) else 'derives from qa_manifest'}")
    L.append("")
    al = audit["alarms"]
    L.append(f"ALARM COVERAGE — {len(al['qa_alarms'])} QA-relevant of {al['declared_total']} declared in cdk/stacks/")
    for a in al["qa_alarms"]:
        L.append(f"  {a['name']}  ({a['stack']})")
    if audit.get("live"):
        L.append("")
        L.append(f"LIVE READS: {json.dumps(audit['live'], default=str)}")
    L.append("")
    drift = audit["drift"]
    L.append(f"DRIFT: {len(drift)} hard finding(s)" if drift else "DRIFT: none — registry, consumers, and alarms all hold")
    for d in drift:
        L.append(f"  !! {d}")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="Recompute the QA coverage map + drift report (#1450)")
    ap.add_argument("--json", action="store_true", help="emit the audit dict as JSON")
    ap.add_argument("--live", action="store_true", help="add read-only AWS reads (dial, budget tier, alarm states)")
    args = ap.parse_args()
    audit = build_audit(live=args.live)
    print(json.dumps(audit, indent=2, default=str) if args.json else render(audit))
    sys.exit(1 if audit["drift"] else 0)


if __name__ == "__main__":
    main()
