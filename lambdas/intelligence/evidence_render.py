"""evidence_render.py — the ONE compact, model-facing rendering of an evidence package (#6394 / #6407).

OWNER-PRIVATE, like the package it renders. Takes a package dict (day or week scope) and returns plain text for a
model to read. It reduces tokens by dropping what never changes an interpretation (the privacy tier and source
list of each item, the boilerplate rule strings, relationships that could not be told from zero) and by writing
each item on one line. It must NOT remove anything that does change one. Seven categories are preserved by
contract and held by `tests/test_evidence_render_6394.py` on a fixture that contains all of them:

  1. material contextual events        every context event: kind, date, through, what it excludes, and its class
                                       (interpretive, recorded) from `evidence_core.EVENT_KINDS`
  2. relevant historical context       analogues ("what followed the last times"), the loss-episode history, stored
                                       hypotheses and correlations, supported and weak relationships
  3. data completeness                 food-day states, the complete-day counts, every `as_of_limitations` entry
  4. excluded domains and the reason   each excluded or insufficient domain with its stated reason
  5. conflicting evidence              source conflicts, and an analogue this day ran against
  6. measurement and analytical        n, window, confidence, intervals, `as_of_uncertain`, `provisional`, minimum n
     uncertainty
  7. applicable goals and constraints  the goal item (target weight, calorie target, protein floor), the plan-band
                                       STATE (the package never carries the band's figures)

VERSIONS. `RENDER_VERSION` names this format; the package's own `schema` names its fields. Both are printed on the
first line of every rendering and are stored beside every persisted snapshot and every evaluation output, so an
output written under an older format stays readable for what it was. Change the text shape -> bump `RENDER_VERSION`.

Pure: no AWS, no clock, no import of the evidence modules (it reads the dict).
"""

from __future__ import annotations

import json
from typing import Any, Mapping

RENDER_VERSION = "evidence_render/1"

#: Per-item fields that never change an interpretation: the registry tier, the source list (kept on conflicts,
#: where WHICH sources disagree is the point) and the label printed first.
_DROP = frozenset({"privacy", "sources", "what"})
_SECTIONS = (
    ("context", "CONTEXT (goals, constraints, recorded events)"),
    ("domains", "DOMAINS"),
    ("trends", "TRENDS"),
    ("analogues", "WHAT FOLLOWED THE LAST TIMES (descriptive)"),
    ("streaks", "STREAKS AND COMPLETENESS"),
    ("conflicts", "SOURCE CONFLICTS"),
    ("history", "HISTORY"),
    ("stored", "STORED VERDICTS"),
)


def _v(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return "none"
    if isinstance(value, float):
        return str(int(value)) if value == int(value) else repr(value)  # 2000.0 -> 2000: the same number, fewer tokens
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return str(value)


def _item_line(iid: str, item: Mapping[str, Any], keep_sources: bool = False) -> str:
    drop = _DROP - ({"sources"} if keep_sources else set())
    fields = "; ".join(f"{k}={_v(v)}" for k, v in sorted(item.items()) if k not in drop)
    what = str(item.get("what") or item.get("condition") or "")
    return f"- {iid}" + (f" [{what}]" if what else "") + (": " + fields if fields else "")


def render(package: Mapping[str, Any], scope: str | None = None) -> str:
    """The compact text of `package`. `scope` ("day" | "week"), when given, must match the package's own."""
    own = str(package.get("scope"))
    if scope is not None and scope != own:
        raise ValueError(f"asked to render scope {scope!r} from a {own!r} package")
    period, verdict, mat = package["period"], package["verdict"], package["materiality"]
    out = [
        f"EVIDENCE PACKAGE schema={package.get('schema')} render={RENDER_VERSION} scope={own}",
        f"as_of={package.get('as_of')} period={period['start']}..{period['end']} send_day={period['send_day']} week_no={period['week_no']}",
        "Relationships are associative, never causal. A domain that is excluded or insufficient supports no conclusion.",
        "",
        "VERDICT",
        f"- state={verdict['state']}; material={_v(verdict['material'])}; reassurance={verdict['reassurance']}",
        "- assessed: " + (", ".join(verdict["assessed"]) or "none"),
    ]
    for na in verdict["not_assessed"]:
        out.append(f"- NOT ASSESSED {na['domain']} ({na['state']}): {na['reason']}")
    if verdict.get("standing_topics"):
        out.append("- already communicated and unchanged: " + ", ".join(verdict["standing_topics"]))
    trig = mat["trigger"]
    out += [
        "",
        "MATERIALITY",
        f"- score={mat['score']}; points={_v(mat['points'])}; thresholds={_v(mat['thresholds'])}",
        "- " + "; ".join(f"{k}={_v(v)}" for k, v in sorted(trig.items())),
        "",
        "TOPICS (new unless marked)",
    ]
    for t in package["topics"]:
        if t["state"] == "no_meaningful_change" and t.get("domain"):
            continue  # an assessed domain inside its range: it is in `assessed` above and in DOMAINS below
        mark = "" if t["new"] else " (said before)"
        out.append(
            f"- {t['id']} [{t['state']}{'/' + t['level'] if t['level'] else ''}]{mark}: {t['text']}; cites={','.join(t['cites']) or 'none'}"
        )
    for key, title in _SECTIONS:
        items = package.get(key) or {}
        if not items:
            continue
        out += ["", title]
        out += [_item_line(iid, item, keep_sources=key == "conflicts") for iid, item in sorted(items.items())]
    rel = package.get("relationships") or {}
    rows = rel.get("rows") or {}
    directed = {rid: r for rid, r in rows.items() if r.get("sign")}
    out += ["", f"RELATIONSHIPS (a pre-registered family of {rel.get('family_size')}; corrected across all of it)"]
    out += [_item_line(rid, r) for rid, r in sorted(directed.items())] or ["- none supported or weak"]
    out.append(
        f"- tested and not distinguishable from zero: {len(rows) - len(directed)}; not emitted for too few pairs: {len(rel.get('not_emitted') or [])}"
    )
    mn = package.get("minimum_n") or {}
    out += ["", "MINIMUM N: " + "; ".join(f"{k}={_v(v)}" for k, v in sorted(mn.items()))]
    limits = package.get("as_of_limitations") or []
    out += ["", "POINT-IN-TIME LIMITS (what could not be reconstructed as it stood at as_of)"]
    out += [
        f"- {lim['source']}: {lim['why']} (rows uncertain {lim['rows_uncertain']}, dropped {lim['rows_dropped']}; feeds {', '.join(lim['items']) or 'no item'})"
        for lim in limits
    ] or ["- none"]
    said = package.get("said_before") or []
    if said:
        out += ["", "SAID BEFORE: " + "; ".join(f"{s['id']} ({s['days_since']} d ago)" for s in said)]
    return "\n".join(out)
