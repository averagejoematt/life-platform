"""form_followup.py — the form follow-up email: the morning after a Hevy form note, once (#5573 R3; v2 #6497).

Owner, 2026-11-29 (on #6014, R3): "Email per note, next morning" — a named exception to ADR-170, whose inbox otherwise
carries only steps he must take (the amendment is in docs/DECISIONS.md under ADR-170). Owner feedback 2026-12-01 (#6497):
"could be aesthetically a lot better, more informative, and direct links rather than search queries". So, v2:

  * WHAT IT SAYS is `training.form_email`: the one-sentence ANSWER to his note first (`training.form_answers`, a fixed
    symptom -> fix table, no model; an honest "can't answer this one" where the table has no entry), then 2–3 cues, what
    he should feel, when to stop or go lighter, the cue his next Hevy note carries, and VERIFIED videos from the approved
    channels (`training.form_video_library`; a labelled channel search only where no video is verified). Phone-first HTML
    with a plain-text twin derived from it. Labelled GENERAL guidance, never an assessment of his form.
  * ONE EMAIL PER EXERCISE per morning (`GROUPING_SWITCH`, default "exercise"): every note on that lift due that morning
    is answered in the one email, each with its own answer sentence. "note" restores one email per note. Every note is
    still answered, the next morning, by email; only two notes on the same lift due the same morning share an envelope —
    flagged for the owner's OK on #6497, since R3's words were "one email per note".
  * A repeat call-out when this is a second or later form note on the exercise, which `note_requests` has also flagged
    for the next coach session.

ONCE, AND ONLY THE NEXT MORNING

  * Due = a form_guidance row with no `followup_email` yet, whose NOTE is dated before today (Pacific), on or after
    `FOLLOWUP_SINCE_DATE` and no more than `FOLLOWUP_MAX_AGE_DAYS` old. v1 keyed the cutoff on the row's `opened_at`, so
    the 11-27 calf note (raised 11-28, before the ruling) was skipped while the older 11-20 and 11-25 notes (raised by
    the 11-29 backfill) were mailed — the newest note lost to the oldest (#6474 ux-10). The cutoff is now the note's own
    day: the earliest note R3's first send covered (20 Nov), so every later note is mailed and nothing earlier is.
  * Each row is CLAIMED (conditional write: `followup_email` must not exist) before the send, so two runs can never both
    mail it. A failed send releases the claims, so the next morning retries; a crash between claim and send leaves them
    claimed — at most once, never twice.
  * When the email answered the note and the row was still open, the row moves to `answered`, channel `email`.
  * A dry run renders every due email and writes nothing.

Owner-only: the rows live in `training_constraints` (TIER_OWNER_ONLY) and the email goes to the owner's address only.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

FOLLOWUP_VERSION = "form-followup@2.0.0"  # 2.0.0 (#6497): answer-first HTML, per-exercise, verified links, note-day cutoff
# The note-day cutoff (#6497): the earliest note R3's first send covered (the 20 Nov calf note, mailed 30 Nov). Notes dated
# before it were answered in the coach packet / chat before the ruling and are never mailed retroactively.
FOLLOWUP_SINCE_DATE = "2026-11-20"
# A note older than this is not "next morning" any more (a late re-extraction, a long outage): it is left to the coach
# session rather than mailed weeks late. == note_requests.RAISE_LOOKBACK_DAYS, the window a row can be raised in.
FOLLOWUP_MAX_AGE_DAYS = 14
ALLOWLIST_KEY = "config/form_video_channel_allowlist.json"
MAX_LINKS = 3
# One email per exercise (default) or per note — read from the Lambda env; anything else reads as the default.
GROUPING_SWITCH = "FORM_FOLLOWUP_GROUPING"
GROUP_BY_EXERCISE, GROUP_BY_NOTE = "exercise", "note"
# The cue a form note puts on the lift's next Hevy note rides only while the note is this recent (`note_cues`).
FORM_CUE_WINDOW_DAYS = 28
_CLAIM, _SENT = "sending", "sent"


def _now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _short(day: str) -> str:
    from training.form_email import short_day

    return short_day(day)


# ── the allowlist ─────────────────────────────────────────────────────────────────────────────
def load_allowlist(s3=None, bucket: str | None = None) -> dict:
    """The channel allowlist: the S3 twin in a Lambda (config/ is not staged in the bundle), the repo file locally.
    {} when neither reads — the email then carries no links and says so, never a guessed one."""
    bucket = bucket or os.environ.get("S3_BUCKET")
    if s3 is not None and bucket:
        try:
            return json.loads(s3.get_object(Bucket=bucket, Key=ALLOWLIST_KEY)["Body"].read())
        except Exception as e:  # noqa: BLE001 — fall through to the local copy
            logger.warning("form_followup: allowlist S3 read failed: %s", type(e).__name__)
    try:
        from common.repo_config import config_path

        with open(config_path("form_video_channel_allowlist.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        logger.warning("form_followup: allowlist local read failed: %s", type(e).__name__)
    return {}


# ── the content (training.form_email) ──────────────────────────────────────────────────────────
def sheet_for(exercise: str) -> dict | None:
    """The movement's cue sheet: the form-guidance sheet, else the selection sheet, else None."""
    from training import form_cue_sheets, selection_cue_sheets

    return form_cue_sheets.sheet_for(exercise) or selection_cue_sheets.sheet_for(exercise)


def repeat_line(row: dict, rows: list[dict]) -> str:
    from training.form_email import repeat_line as _repeat_line

    return _repeat_line(row, rows)


def render(group: dict | list[dict], rows: list[dict], allowlist: dict, library: dict | None = None, today: str = "") -> dict:
    """{subject, html, text, answered, note_cue, ...} for one row or one exercise's group of rows. Pure."""
    from training import form_email, form_video_library

    group = [group] if isinstance(group, dict) else list(group)
    lib = library if library is not None else form_video_library.load_library()
    return form_email.render_group(group, rows, allowlist, lib, today)


# ── due, grouped, the next-note cue ──────────────────────────────────────────────────────────
def _age(note_day: str, today: str) -> int | None:
    from training.note_requests import age_days

    return age_days(note_day, today)


def due(rows: list[dict], today: str) -> list[dict]:
    """The rows to mail this morning: form_guidance, not yet mailed, the NOTE dated before `today`, on or after
    FOLLOWUP_SINCE_DATE and at most FOLLOWUP_MAX_AGE_DAYS old (the note's day, never the row's `opened_at`)."""
    out = []
    for r in rows:
        day = str(r.get("date") or "")[:10]
        age = _age(day, today)
        if r.get("subtype") != "form_guidance" or r.get("followup_email") or age is None:
            continue
        if FOLLOWUP_SINCE_DATE <= day < today and age <= FOLLOWUP_MAX_AGE_DAYS:
            out.append(r)
    return out


def grouping_mode() -> str:
    return GROUP_BY_NOTE if os.environ.get(GROUPING_SWITCH, "").strip().lower() == GROUP_BY_NOTE else GROUP_BY_EXERCISE


def groups(rows: list[dict], mode: str | None = None) -> list[list[dict]]:
    """The due rows as one list per email: per exercise (Hevy template id, else the title) or one per note. Newest note
    first within a group; groups ordered by their newest note, newest first."""
    mode = mode or grouping_mode()
    by: dict[str, list[dict]] = {}
    for r in rows:
        k = str(r.get("sk")) if mode == GROUP_BY_NOTE else str(r.get("template_id") or r.get("exercise_name") or r.get("sk"))
        by.setdefault(k, []).append(r)

    def order(r: dict) -> tuple[str, str]:
        return (str(r.get("date") or ""), str(r.get("sk") or ""))

    out = [sorted(g, key=order, reverse=True) for g in by.values()]
    return sorted(out, key=lambda g: order(g[0]), reverse=True)


def note_cues(rows: list[dict], target_date: str) -> dict[str, dict[str, str]]:
    """{Hevy template id: {cue, date}} — the one cue the lift's NEXT Hevy note carries after a form note (#6497).

    The newest form_guidance note per template within FORM_CUE_WINDOW_DAYS before `target_date`, whose movement has a
    cue in the answer table (a pain note puts none). `lift_note.compose_blocks(form_cues=...)` writes it only when the
    lift's last session on file is on or before the note's day — the NEXT session after the note, not every one."""
    from training import form_answers

    out: dict[str, dict[str, str]] = {}
    for r in sorted(rows or [], key=lambda x: str(x.get("date") or "")):
        tid, day = str(r.get("template_id") or ""), str(r.get("date") or "")[:10]
        age = _age(day, target_date)
        if r.get("subtype") != "form_guidance" or not tid or age is None or not 0 < age <= FORM_CUE_WINDOW_DAYS:
            continue
        ans = form_answers.answer(str(r.get("exercise_name") or ""), str(r.get("note_raw") or ""))
        if ans["note_cue"]:
            out[tid] = {"cue": ans["note_cue"], "date": day}
    return out


def note_cues_failsoft(target_date: str, table: Any = None) -> dict[str, dict[str, str]]:
    """`note_cues` over the stored request rows; {} on any read failure (the note then carries no form cue, as before)."""
    try:
        from training import exercise_history
        from training.note_requests import read_rows

        return note_cues(read_rows(table if table is not None else exercise_history._table()), target_date)
    except Exception as e:  # noqa: BLE001
        logger.warning("form_followup: note-cue read failed: %s", type(e).__name__)
        return {}


# ── claim, send ──────────────────────────────────────────────────────────────────────────────
def _attr():
    from boto3.dynamodb.conditions import Attr

    return Attr


def _key(row: dict) -> dict:
    return {"pk": row["pk"], "sk": row["sk"]}


def _claim(table, row: dict, now_iso: str) -> bool:
    try:
        table.update_item(
            Key=_key(row),
            UpdateExpression="SET followup_email = :c",
            ExpressionAttributeValues={":c": {"status": _CLAIM, "claimed_at": now_iso, "version": FOLLOWUP_VERSION}},
            ConditionExpression=_attr()("followup_email").not_exists(),
        )
        return True
    except Exception as e:  # noqa: BLE001
        if "ConditionalCheckFailed" in type(e).__name__ or "ConditionalCheckFailed" in str(e):
            return False  # another run claimed it first
        raise


def _record_sent(table, row: dict, mail: dict, message_id: str, now_iso: str) -> None:
    from training import note_requests as nr

    table.update_item(
        Key=_key(row),
        UpdateExpression="SET followup_email = :s",
        ExpressionAttributeValues={":s": {"status": _SENT, "sent_at": now_iso, "message_id": message_id, "version": FOLLOWUP_VERSION}},
    )
    if row.get("status") != nr.STATUS_OPEN or not mail["answered"]:
        return
    try:
        table.update_item(
            Key=_key(row),
            UpdateExpression="SET #s = :a, channel = :ch, answered_at = :t, reply = :r REMOVE reply_pending",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":a": nr.STATUS_ANSWERED,
                ":ch": nr.CHANNEL_EMAIL,
                ":t": now_iso,
                ":r": {"kind": "form_followup_email", "label": nr.GENERAL_GUIDANCE_LABEL, "text": mail["text"][:1600]},
            },
            ConditionExpression=_attr()("status").eq(nr.STATUS_OPEN),
        )
    except Exception as e:  # noqa: BLE001 — a coach answered it in between: the email still went, the row keeps his answer
        logger.info("form_followup: row %s was resolved elsewhere first (%s)", row["sk"], type(e).__name__)


def _release(table, row: dict) -> None:
    try:
        table.update_item(Key=_key(row), UpdateExpression="REMOVE followup_email")
    except Exception as e:  # noqa: BLE001 — left claimed: at most once wins over a retry
        logger.warning("form_followup: claim release failed for %s: %s", row["sk"], type(e).__name__)


def _send(ses, sender: str, recipient: str, mail: dict) -> dict:
    from common.send_guard import guarded_send_email

    return guarded_send_email(
        ses,
        False,
        FromEmailAddress=sender,
        Destination={"ToAddresses": [recipient]},
        Content={
            "Simple": {
                "Subject": {"Data": mail["subject"], "Charset": "UTF-8"},
                "Body": {"Html": {"Data": mail["html"], "Charset": "UTF-8"}, "Text": {"Data": mail["text"], "Charset": "UTF-8"}},
            }
        },
    )


def send_due(
    table,
    ses,
    *,
    sender: str,
    recipient: str,
    dry_run: bool,
    today: str | None = None,
    now_iso: str | None = None,
    allowlist: dict | None = None,
    library: dict | None = None,
    mode: str | None = None,
) -> dict:
    """Mail every due form note once, one email per exercise (or per note, `mode`). Returns counts; per-email failures
    are counted, never raised. `due` counts notes; `sent` / `would_send` / `failed` count emails."""
    from common.pacific_time import pacific_today

    from training import form_video_library, note_requests as nr

    today, now_iso = today or pacific_today(), now_iso or _now_z()
    rows = nr.read_rows(table)
    allowlist = allowlist if allowlist is not None else load_allowlist()
    library = library if library is not None else form_video_library.load_library()
    out: dict[str, Any] = {"due": 0, "sent": 0, "would_send": 0, "already_claimed": 0, "failed": 0, "subjects": []}
    for group in groups(due(rows, today), mode):
        out["due"] += len(group)
        if dry_run:
            mail = render(group, rows, allowlist, library, today)
            out["subjects"].append(mail["subject"])
            out["would_send"] += 1
            continue
        claimed = [r for r in group if _claim(table, r, now_iso)]
        out["already_claimed"] += len(group) - len(claimed)
        if not claimed:
            continue
        mail = render(claimed, rows, allowlist, library, today)
        out["subjects"].append(mail["subject"])
        try:
            resp = _send(ses, sender, recipient, mail)
        except Exception as e:  # noqa: BLE001
            out["failed"] += 1
            logger.warning("form_followup: send failed for %s: %s", claimed[0]["sk"], type(e).__name__)
            for r in claimed:
                _release(table, r)
            continue
        for r in claimed:
            _record_sent(table, r, mail, str((resp or {}).get("MessageId") or ""), now_iso)
        out["sent"] += 1
    return out
