"""evidence_render.py — the ONE compact text rendering of an evidence package for a model (#6395). OWNER-PRIVATE.

A package's canonical JSON runs to several thousand tokens, most of it bookkeeping a reader does not
need (privacy tiers, source lists, signatures). `render(package)` writes the same evidence as plain
lines, one citable item per line, each starting with its id exactly as `evidence_package.items_of`
keys it, so a model's citations stay machine-checkable against the package it was rendered from.

ONE renderer for both scopes: the weekly assessment reads the week rendering, the daily lane reads
the day rendering. `render(package)` takes the scope from the package; `scope=` is a guard for a
caller that expects one.

WHAT IS NEVER DROPPED (owner condition, 2026-11-29: "token reduction must not remove information that
materially changes interpretation"). `CATEGORIES` names the seven and
`tests/test_evidence_render_6395.py` holds each on a fixture that contains all of them:

  contextual_events   every recorded event item, its kind, dates and the domains it excludes;
  history             the loss-episode item with its limits and its question (or one line saying it
                      has been stated already and is not to be restated);
  completeness        n and window on every item, the food-day counts, the as-of limitations;
  exclusions          every domain that was not assessed, with the reason;
  conflicts           every conflict item, in full;
  uncertainty         confidence, intervals, relationship status and the as-of-uncertain mark;
  goals_constraints   the objective, the charter figures in force, the plan-band state, and the goal facts
                      (`G.` items: the calorie target with its effective period, intake against it, the
                      protein floor as a share of calories), each computed once by the package.

WHAT IS DROPPED, deliberately: privacy tiers and source lists (bookkeeping), the history item's
`signature` and its `regain_statistics` note (owner ruling 2026-11-29: no regain statistic is shown or
discussed, so the model is not handed the word), and the plan band's figures (never in a package).

VERSIONED. `RENDER_VERSION` names this format; a consumer stores it beside the package's `schema`
with whatever it generated, so an old output can be read against the format that produced it. Any
change to what a line says or which lines exist bumps it.

Pure: no AWS, no clock, no model.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional

from intelligence.evidence_package import SCOPES, EvidenceState, items_of

RENDER_VERSION = "evidence_render/2"  # /2: the goals section (the G. items) is rendered

#: The seven categories the rendering must preserve, each with the section headings that carry it.
CATEGORIES: dict[str, tuple[str, ...]] = {
    "contextual_events": ("RECORDED EVENTS",),
    "history": ("HISTORY",),
    "completeness": ("DATA COMPLETENESS",),
    "exclusions": ("NOT ASSESSED",),
    "conflicts": ("CONFLICTING SOURCES",),
    "uncertainty": ("RELATIONSHIPS", "DATA COMPLETENESS"),
    "goals_constraints": ("OBJECTIVE AND CONSTRAINTS", "GOALS AND THE ARITHMETIC BETWEEN THEM"),
}

#: Keys that are bookkeeping, or that a ruling keeps from a model.
_DROP = frozenset({"privacy", "sources", "signature", "regain_statistics", "communicate", "suppressed", "what", "kind"})
_HEAD = ("state", "status", "confidence", "n", "window")
HISTORY_ITEM = "H.loss_episodes"


def _num(v: Any) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return str(int(v)) if v == int(v) and abs(v) >= 1000 else f"{v:g}" if abs(v) < 1000 else str(round(v, 1))
    return str(v)


def _val(key: str, v: Any) -> str:
    if key == "blocks" and isinstance(v, list):  # [value, usable days, excluded days], oldest first
        return " ".join(("none" if b[0] is None else _num(b[0])) + f"/{b[1]}d" + (f"/{b[2]}x" if b[2] else "") for b in v)
    if key == "sessions" and isinstance(v, Mapping):
        return "; ".join(f"{lift}: " + " ".join(f"{d}={_num(x)}" for d, x in rows) for lift, rows in v.items())
    if isinstance(v, Mapping):
        return "{" + ", ".join(f"{k}={_val(k, x)}" for k, x in v.items()) + "}"
    if isinstance(v, (list, tuple)):
        if v and all(isinstance(x, Mapping) for x in v):
            return " | ".join(_val("", x)[1:-1] for x in v)
        if v and all(isinstance(x, str) for x in v) and any(" " in x for x in v):
            return " / ".join(v)
        return "[" + ", ".join(_val("", x) for x in v) + "]"
    return _num(v)


def item_line(item_id: str, item: Mapping[str, Any]) -> str:
    """One citable item as one line: `ID [state; confidence; n; window] what — key=value; ...`."""
    head = [f"{k}={_num(item[k])}" if k in ("n", "window") else _num(item[k]) for k in _HEAD if item.get(k) is not None]
    if item_id.startswith("C.event."):
        head.insert(0, f"kind={str(item.get('kind')).replace('_', ' ')}")
    if item.get("as_of_uncertain"):
        head.append("as-of uncertain")
    if item.get("judged") is False:
        head.append("value only, not judged")
    if item.get("not_a_prediction"):
        head.append("descriptive, not a prediction")
    if item.get("kind") == "associative":
        head.append("associative, not causal")
    skip = _DROP | set(_HEAD) | {"as_of_uncertain", "judged", "not_a_prediction", "why_not_judged"}
    body = "; ".join(f"{k}={_val(k, v)}" for k, v in item.items() if k not in skip and v is not None)
    what = str(item.get("what") or "")
    return f"{item_id} [{'; '.join(head)}] {what}" + (f" — {body}" if body else "")


def _section(title: str, lines: list[str]) -> list[str]:
    return [title] + [f"  {ln}" for ln in lines] if lines else []


def render(package: Mapping[str, Any], scope: Optional[str] = None) -> str:
    """The compact rendering of `package`. `scope`, when given, must be the package's own."""
    if package.get("scope") not in SCOPES:
        raise ValueError(f"not an evidence package: scope {package.get('scope')!r}")
    if scope is not None and scope != package["scope"]:
        raise ValueError(f"asked for a {scope} rendering of a {package['scope']} package")
    period, verdict = package["period"], package["verdict"]
    out = [
        f"EVIDENCE schema={package['schema']} render={RENDER_VERSION} scope={package['scope']} "
        f"period={period['start']}..{period['end']} week_no={period['week_no']} as_of={package['as_of']}",
        "Every line that starts with an id is one citable item. Cite ids exactly as written.",
    ]
    ctx = package.get("context") or {}
    events = {k: v for k, v in ctx.items() if k.startswith("C.event.")}
    out += _section("OBJECTIVE AND CONSTRAINTS", [item_line(k, v) for k, v in ctx.items() if k not in events])
    out += _section(
        "GOALS AND THE ARITHMETIC BETWEEN THEM (computed by rule; interpret them, never recompute them)",
        [item_line(k, v) for k, v in (package.get("goals") or {}).items()],
    )
    out += _section(
        "RECORDED EVENTS (the record says that each happened, never what it means)",
        [item_line(k, v) for k, v in events.items()] or ["none recorded in or standing over this period"],
    )
    out += _section("DOMAINS", [item_line(k, v) for k, v in (package.get("domains") or {}).items()])
    out += _section(
        "TRENDS (blocks are value/usable days, oldest first; /Nx = N excluded days)",
        [item_line(k, v) for k, v in (package.get("trends") or {}).items()],
    )
    out += _section("STREAKS AND WINDOWS", [item_line(k, v) for k, v in (package.get("streaks") or {}).items()])
    out += _section("WHAT FOLLOWED THE LAST TIMES", [item_line(k, v) for k, v in (package.get("analogues") or {}).items()])
    out += _section(
        "CONFLICTING SOURCES", [item_line(k, v) for k, v in (package.get("conflicts") or {}).items()] or ["none found at this scope"]
    )
    rel = package.get("relationships") or {}
    rows = rel.get("rows") or {}
    signed = [item_line(k, v) for k, v in rows.items() if v.get("sign")]
    unsigned = sorted(k for k, v in rows.items() if not v.get("sign"))
    rel_lines = signed + (["no direction may be stated for (not distinguishable from none): " + ", ".join(unsigned)] if unsigned else [])
    if rel.get("not_emitted"):
        rel_lines.append(
            "not tested (too few pairs): " + ", ".join(str(x.get("id")) if isinstance(x, Mapping) else str(x) for x in rel["not_emitted"])
        )
    out += _section(f"RELATIONSHIPS ({rel.get('rule', '')})", rel_lines)
    out += _section(
        "STORED COMPUTATION (written by other jobs, read as stored)", [item_line(k, v) for k, v in (package.get("stored") or {}).items()]
    )
    history = (package.get("history") or {}).get(HISTORY_ITEM)
    if history is not None:
        if history.get("communicate") is False:
            line = f"{HISTORY_ITEM}: {history.get('suppressed', 'already stated')}. Not citable in this period: do not restate or allude to it."
        else:
            line = item_line(HISTORY_ITEM, history)
        out += _section("HISTORY (descriptive only; never a prediction)", [line])
    out += _section(
        "NOT ASSESSED (cannot assess is not reassurance)",
        [f"{n['domain']}: {n['state']} — {n['reason']}" for n in verdict.get("not_assessed") or ()] or ["every judged domain was assessed"],
    )
    limits = [
        f"{row['source']}: {row['why']} (uncertain rows {row['rows_uncertain']}, dropped {row['rows_dropped']}; feeds {', '.join(row['items']) or 'no item'})"
        for row in package.get("as_of_limitations") or ()
    ]
    mins = ", ".join(f"{k} {v}" for k, v in (package.get("minimum_n") or {}).items())
    out += _section("DATA COMPLETENESS", [f"minimum n in force: {mins}"] + limits)
    out += _section(
        "RULE TOPICS (fixed rules over the items above; cite the items, not the topic)",
        [
            f"{t['id']} [{t['state']}; {'new' if t.get('new') else 'said before'}] {t['text']} (items: {', '.join(t.get('cites') or ())})"
            for t in package.get("topics") or ()
            if t["state"] != EvidenceState.NO_MEANINGFUL_CHANGE.value
        ]
        or ["no rule fired"],
    )
    out.append(
        f"VERDICT state={verdict['state']}; reassurance={verdict['reassurance']}; assessed: {', '.join(verdict.get('assessed') or ()) or 'none'}"
    )
    return "\n".join(out)


def citable_ids(package: Mapping[str, Any]) -> set[str]:
    """The ids a reader of `render(package)` may cite: every item, less a history item that is not to be restated."""
    ids = set(items_of(package))
    history = (package.get("history") or {}).get(HISTORY_ITEM) or {}
    if history.get("communicate") is False:
        ids.discard(HISTORY_ITEM)
    return ids


def estimated_tokens(text: str) -> int:
    """A size estimate at four characters a token (a heuristic, not a count)."""
    return len(text) // 4


def as_json(package: Mapping[str, Any]) -> str:
    """The canonical JSON, for a size comparison only."""
    return json.dumps(package, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
