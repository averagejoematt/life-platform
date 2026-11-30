"""emails/weekly_assessment_mail.py — the Sunday mail that carries the integrated weekly assessment (#6395).

LIVE ONLY BEHIND THE SWITCH ROW (`switch_mode`): absent or anything but "live" sends today's Sunday email unchanged.

OWNER-PRIVATE. One recipient, the owner. Nothing public is built here and nothing under `web/` or
`content/` may read the row this writes (`tests/test_weekly_assessment_6395.py`).

THE MAIL, top to bottom
  header       week and dates; the ONE deterministic objective line; "Needs you" only when something does.
  the rules    the rule-based weekly's lines (new this week, still open, sources in conflict, not
               assessed): always present, computed by fixed rules from the week's package.
  the reading  the assessment (`intelligence.weekly_assessment`), as written and checked: what the rules
               cannot say. When the model version is not available the mail stops after the rules and
               says plainly that it is the rule-based version, with the reason.
  tail         Reconsider and Confidence (model version), then one line saying what wrote it.
No coach sections, no coach names, no per-domain blocks. Length follows content: nothing is cut, and
the word count is recorded.

NEEDS YOU is a narrow seam: `build(..., needs_you=[...])` takes plain lines. Today the one source is
the Sunday email's own (`emails.advice_status`, the ask he marked "not yet decided"), through
`needs_you_from_advice`. The daily lane is reworking that list; when it lands, its lines are passed
here and this module does not change.

THE ONE ROW, written only after a real send (never on a dry run):
    USER#<user>#SOURCE#email_log#weekly_assessment / WEEK#<last day of the week>
It is the mail's own log line: which version went, why, the word count, the measured tokens and cost,
the package's schema and content hash, the rendering version, the package snapshot (so the evidence
is captured at generation time, not reconstructed), and `said` — the memory of what has now been
communicated, which is what makes the history item and standing topics suppress themselves. "Said" is
true only once a weekly was sent, so this is the only writer of it.
"""

from __future__ import annotations

import html as _html
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from common.pacific_time import PACIFIC, parse_day_key
from intelligence import weekly_assessment as wa

LOG_NAME = "weekly_assessment"
SK_PREFIX = "WEEK#"
#: The one switch row, in the same partition (see `switch_mode`). The only value that turns the weekly on.
SWITCH_SK = "SWITCH#mode"
LIVE = "live"
MESSAGE_TYPE = "weekly_assessment"
MAX_NEEDS_YOU = 5


def pk(user_id: str) -> str:
    return f"USER#{user_id}#SOURCE#email_log#{LOG_NAME}"


def _day(iso: Any) -> str:
    d = parse_day_key(str(iso or "")[:10])  # THE calendar-day parse (#3741)
    return f"{d.strftime('%b')} {d.day}" if d else str(iso or "?")


def needs_you_from_advice(advice: Optional[Mapping[str, Any]]) -> list[str]:
    """The Sunday email's one source of "needs you": the ask he marked 'not yet decided'. [] when there is none."""
    advice = advice or {}
    od = advice.get("open_decision") if advice.get("readable") else None
    if not od:
        return []
    return [f"You marked an ask ({od.get('ask_id')}) 'not yet decided' on {_day(od.get('since'))}. Decide: act on it or decline it."]


def as_of_for(now: datetime) -> datetime:
    """The instant the week's package is built as of: now on a Sunday, else the end of the last Sunday
    (a Monday redrive then still assesses the week that ended on Saturday)."""
    local = now.astimezone(PACIFIC)
    if local.weekday() == 6:
        return local
    last_sunday = (local - timedelta(days=(local.weekday() + 1) % 7)).replace(hour=23, minute=59, second=59, microsecond=0)
    return last_sunday


def _label(result: Mapping[str, Any]) -> str:
    if result["mode"] == wa.MODE_NO_FOCUS:
        return (
            "These lines are computed by fixed rules from this week's evidence package. A model was asked for a reading of them "
            "and found nothing this week that the lines do not already say, so none is added."
        )
    if result["mode"] == wa.MODE_MODEL:
        return (
            f"The paragraphs above were written by a model ({result.get('model')}) from this week's evidence package and passed by fixed checks; "
            f"{result.get('words')} words. The listed lines before them are computed by fixed rules."
        )
    why = wa.FALLBACK_REASONS.get(str(result.get("fallback_reason")), "the model's assessment was not available")
    return f"This is the rule-based version: {why}. Every line is computed by fixed rules from this week's evidence package; no model wrote it."


def build(result: Mapping[str, Any], package: Mapping[str, Any], *, needs_you: Sequence[str] = ()) -> dict:
    """Pure: `{subject, text, html, words, mode}` from `weekly_assessment.run`'s result and its package."""
    period = package["period"]
    needs = [" ".join(str(x).split()) for x in needs_you if str(x or "").strip()]
    shown = needs[:MAX_NEEDS_YOU] + ([f"And {len(needs) - MAX_NEEDS_YOU} more."] if len(needs) > MAX_NEEDS_YOU else [])
    header = [f"Week {period['week_no']} · {_day(period['start'])} – {_day(period['end'])}", wa.objective_line(package)]
    header += [f"Needs you: {line}" for line in shown]
    rules = result["mode"] != wa.MODE_MODEL
    blocks: list[tuple[Optional[str], list[str]]] = []
    if rules:
        # the objective line is already in the header; the rule-based sections follow it
        blocks = [(title, list(lines)) for title, lines in result["fallback"].items() if title != "Objective"]
        tail: list[str] = []
    else:
        a = result["assessment"]
        # what the rules found, then the reading of it: the model is told he has these lines above its text
        blocks = [(title, list(lines)) for title, lines in result["fallback"].items() if title != "Objective"]
        blocks += [(None, [" ".join(s["text"] for s in para)]) for para in a["paragraphs"]]
        tail = [f"Reconsider: {a['reconsider']}", f"Confidence: {a['confidence']['level']} — {a['confidence']['reason']}"]
    label = _label(result)

    parts = header + [""]
    if rules:
        parts += [label, ""]
    for title, lines in blocks:
        if title:
            parts.append(f"{title}:")
            parts.extend(f"• {ln}" for ln in lines)
        else:
            parts.extend(lines)
        parts.append("")
    parts += tail + ([""] if tail else [])
    if not rules:
        parts += ["———", label]
    text = "\n".join(parts).rstrip() + "\n"

    week = f"Week {period['week_no']}"
    subject = f"{week}: your weekly assessment" + (" (rule-based version)" if result["mode"] == wa.MODE_RULES else "")
    if needs:
        subject += f"; {len(needs)} thing{'s' if len(needs) != 1 else ''} need{'' if len(needs) != 1 else 's'} you"

    esc = _html.escape
    p = 'style="margin:0 0 14px 0;color:#111827;font-size:15px;line-height:1.55;"'
    small = 'style="color:#6b7280;font-size:12px;margin:0 0 4px 0;"'
    body = [f"<p {small}>{esc(header[0])}</p>"] + [f"<p {p}>{esc(h)}</p>" for h in header[1:]]
    if rules:
        body.append(f'<p style="margin:0 0 14px 0;color:#374151;font-size:13px;">{esc(label)}</p>')
    for title, lines in blocks:
        if title:
            items = "".join(f'<li style="margin:0 0 6px 0;">{esc(ln)}</li>' for ln in lines)
            body.append(f'<p style="margin:16px 0 6px 0;color:#374151;font-size:13px;"><strong>{esc(title)}</strong></p>')
            body.append(f'<ul style="margin:0 0 8px 0;padding-left:18px;color:#111827;font-size:15px;line-height:1.5;">{items}</ul>')
        else:
            body.extend(f"<p {p}>{esc(ln)}</p>" for ln in lines)
    body.extend(f"<p {p}>{esc(t)}</p>" for t in tail)
    if not rules:
        body.append(
            f'<p style="color:#6b7280;font-size:12px;margin:24px 0 0 0;border-top:1px solid #e5e7eb;padding-top:12px;">{esc(label)}</p>'
        )
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="color-scheme" content="light"></head>'
        '<body style="margin:0;padding:24px;background:#ffffff;font-family:-apple-system,Arial,sans-serif;">'
        '<div style="max-width:640px;margin:0 auto;">' + "".join(body) + "</div></body></html>"
    )
    return {"subject": subject, "text": text, "html": html, "words": wa.words(text), "mode": result["mode"]}


# ── the row: read before, written only after a real send ─────────────────────────────────────────
def read_previous(table: Any, user_id: str, before_week_end: str) -> Optional[dict]:
    """The newest stored row for a week that ended before `before_week_end`, or None (also on any read error)."""
    try:
        from boto3.dynamodb.conditions import Key  # noqa: PLC0415

        resp = table.query(  # WEEK# rows only: the switch row shares the partition and is never a "previous weekly"
            KeyConditionExpression=Key("pk").eq(pk(user_id)) & Key("sk").between(SK_PREFIX, SK_PREFIX + _day_before(before_week_end) + "~"),
            ScanIndexForward=False,
            Limit=1,
        )
        rows = resp.get("Items") or []
        return dict(rows[0]) if rows else None
    except Exception:  # noqa: BLE001 — no memory means the history item is stated again, which is the safe direction
        return None


def _day_before(iso: str) -> str:
    d = parse_day_key(str(iso)[:10])
    return (d - timedelta(days=1)).isoformat() if d else str(iso)


def memory_of(row: Optional[Mapping[str, Any]]) -> list[dict]:
    """The `said` memory a stored row carries, as `EvidenceInputs.said_before` takes it."""
    out = []
    row = row or {}
    for m in row.get("said") or ():
        if isinstance(m, Mapping) and m.get("id"):
            out.append({"id": str(m["id"]), "level": str(m.get("level", "")), "last_said": str(m.get("last_said", ""))})
    return out


def previous_of(row: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """What the previous weekly concluded, for continuity in the next prompt."""
    if not row:
        return None
    return {
        "week_no": row.get("week_no"),
        "mode": row.get("mode"),
        "conclusion": row.get("conclusion"),
        "reconsider": row.get("reconsider"),
    }


def said_after(package: Mapping[str, Any], result: Mapping[str, Any], memory: Sequence[Mapping[str, Any]]) -> list[dict]:
    """The memory after THIS weekly is sent: what the package says is now communicated, merged over the old.

    The history item counts as said only when it actually reached him: the model version must have cited
    it; the rule-based version prints it whenever the package says to."""
    from intelligence import evidence_package as ep  # noqa: PLC0415

    entries = ep.said_now(package)
    if result["mode"] == wa.MODE_MODEL:
        cited = {c for s in wa.claims_of(result["assessment"]) for c in s["cites"]}
        if "H.loss_episodes" not in cited:
            entries = [e for e in entries if e["id"] != ep.HISTORY_ID]
    return ep.merge_said(memory, entries)


def row_for(
    user_id: str,
    package: Mapping[str, Any],
    result: Mapping[str, Any],
    mail: Mapping[str, Any],
    memory: Sequence[Mapping[str, Any]],
) -> dict:
    from experiment.phase_taxonomy import experiment_stamp_for  # noqa: PLC0415
    from intelligence import evidence_package as ep  # noqa: PLC0415

    period = package["period"]
    a = result.get("assessment") or {}
    key = {"pk": pk(user_id), "sk": SK_PREFIX + period["end"]}
    row = {
        **key,
        "week_no": period["week_no"],
        "week_start": period["start"],
        "week_end": period["end"],
        "sent_at": datetime.now(timezone.utc).isoformat(),
        "schema": result["schema"],
        "package_schema": result["package_schema"],
        "render_version": result["render_version"],
        "prompt_version": result.get("prompt_version") or "",
        "content_hash": result["content_hash"],
        "mode": result["mode"],
        "fallback_reason": result.get("fallback_reason") or "",
        "model": result.get("model") or "",
        "calls": int(result.get("calls") or 0),
        "input_tokens": int(result.get("input_tokens") or 0),
        "output_tokens": int(result.get("output_tokens") or 0),
        "cost_usd": str(result.get("cost_usd") or 0),
        "words": int(mail.get("words") or 0),
        "assessment_words": int(result.get("words") or 0),
        "check_failures": [[f["code"] for f in at.get("failures") or ()] for at in result.get("attempts") or ()],
        "conclusion": a.get("conclusion") or "",
        "reconsider": a.get("reconsider") or "",
        "confidence": (a.get("confidence") or {}).get("level") or "",
        "said": said_after(package, result, memory),
        "evidence_snapshot": json.dumps(ep.snapshot(package), sort_keys=True, separators=(",", ":"), ensure_ascii=False),
    }
    row.update(experiment_stamp_for(key["pk"], key["sk"]))
    return row


# ── the switch (owner, 2026-11-29: production cut-over is a runtime switch, no deploy) ───────────
def switch_mode(table: Any, user_id: str) -> dict:
    """`{live, value, reason}` from the ONE switch row in this partition, written by the owner by hand:
        pk  USER#<user>#SOURCE#email_log#weekly_assessment     sk  SWITCH#mode     value "live" | "off"
    Live ONLY on the exact value "live". Absent, unreadable or any other value is OFF, and OFF is today's Sunday
    "what changed" email byte-for-byte. Rollback is the same row with "off": no deploy, effective on the next run."""
    try:
        from boto3.dynamodb.conditions import Key  # noqa: PLC0415

        rows = table.query(KeyConditionExpression=Key("pk").eq(pk(user_id)) & Key("sk").eq(SWITCH_SK), Limit=1).get("Items") or []
    except Exception as e:  # noqa: BLE001 — an unreadable switch is OFF
        return {"live": False, "value": None, "reason": f"switch unreadable ({type(e).__name__})"}
    value = (rows[0] if rows else {}).get("value")
    if value == LIVE:
        return {"live": True, "value": value, "reason": "switch is live"}
    return {"live": False, "value": value, "reason": "no switch row" if not rows else f"switch is {value!r}, not {LIVE!r}"}


def prepare(
    *,
    table: Any,
    user_id: str,
    now: datetime,
    needs_you: Sequence[str] = (),
    deadline: Optional[float] = None,
    reader: Optional[Callable[..., Any]] = None,
    run: Optional[Callable[..., dict]] = None,
) -> tuple[dict, Callable[[], None]]:
    """(the mail, a recorder to call after a real send). Reads the memory, builds the week's package,
    runs the assessment (or its rule-based fallback) and renders the mail. Raises only when the package
    itself cannot be built; the sender then falls back to the previous Sunday format and says so."""
    from intelligence import evidence_package as ep, evidence_reads  # noqa: PLC0415

    as_of = as_of_for(now)
    week_end = (as_of.date() - timedelta(days=1)).isoformat()
    prior = read_previous(table, user_id, week_end)
    memory = memory_of(prior)
    inputs = (reader or evidence_reads.read_inputs)(as_of, table, user_id=user_id, said_before=tuple(memory))
    package = ep.build_package(inputs, ep.SCOPE_WEEK, as_of)
    result = (run or wa.run)(package, memory=memory, previous=previous_of(prior), deadline=deadline)
    mail = build(result, package, needs_you=needs_you)
    mail["result"] = {k: result.get(k) for k in ("mode", "fallback_reason", "calls", "input_tokens", "output_tokens", "cost_usd", "words")}

    def record() -> None:
        from common.numeric import floats_to_decimal  # noqa: PLC0415

        table.put_item(Item=floats_to_decimal(row_for(user_id, package, result, mail, memory)))

    return mail, record
