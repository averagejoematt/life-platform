"""form_followup.py — one email per Hevy form note, the next morning (#5573, owner ruling R3 2026-11-29).

Owner, 2026-11-29 (on #6014, R3): "Email per note, next morning" — a named exception to ADR-170, whose inbox otherwise
carries only steps he must take (the amendment is in docs/DECISIONS.md under ADR-170). Every `form_guidance` request row
(`training.note_requests`) gets ONE plain-text email the morning after the note:

  * the exercise and his note, verbatim;
  * what he should feel, the common faults and 2–3 cues — the movement's cue sheet (`training.form_cue_sheets`, falling
    back to the selection sheets in `training.selection_cue_sheets`) plus the family cue his Hevy note already carries
    (`training.movement_cues`). With no sheet the email says so and leaves the movement to the next coach session;
  * video links ONLY from the channel allowlist (`config/form_video_channel_allowlist.json`): each a search of that
    channel's own page for the exercise name. Nothing is fetched, searched or invented at run time; a channel the owner
    strikes from the file is gone from the next email;
  * a repeat call-out when this is a second or later form note on the exercise ("This is the third form note on Seated
    Calf Raise since 13 Nov"), which `note_requests` has also flagged for the next coach session.

It is labelled GENERAL guidance, never an assessment of his form: nothing here has seen him lift.

ONCE, AND ONLY THE NEXT MORNING

  * Due = a form_guidance row, its note dated before today (Pacific), raised at or after `FOLLOWUP_SINCE` (the ruling —
    the rows from before it were answered in the packet and are not mailed retroactively), with no `followup_email` yet.
  * The row is CLAIMED (conditional write: `followup_email` must not exist) before the send, so two runs can never both
    mail it. A failed send releases the claim, so the next morning retries; a crash between claim and send leaves it
    claimed — at most once, never twice.
  * When the email carried a sheet and the row was still open, the row moves to `answered`, channel `email`.
  * A dry run renders every due email and writes nothing.

Owner-only: the rows live in `training_constraints` (TIER_OWNER_ONLY) and the email goes to the owner's address only.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

FOLLOWUP_VERSION = "form-followup@1.0.0"
FOLLOWUP_SINCE = "2026-11-29T00:00:00Z"  # owner ruling R3; rows raised before it are not mailed retroactively
ALLOWLIST_KEY = "config/form_video_channel_allowlist.json"
MAX_LINKS = 3
MAX_CUES = 3
_ORDINALS = {2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_CLAIM, _SENT = "sending", "sent"


def _now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _short(day: str) -> str:
    try:
        y, m, d = str(day)[:10].split("-")
        return f"{int(d)} {_MONTHS[int(m) - 1]}"
    except (ValueError, IndexError):
        return str(day)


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


def _channel_ok(url: str) -> bool:
    """A channel PAGE on YouTube and nothing else: https://www.youtube.com/@<handle>."""
    prefix = "https://www.youtube.com/@"
    return url.startswith(prefix) and "/" not in url[len(prefix) :] and len(url) > len(prefix)  # noqa: E203


def video_links(exercise: str, allowlist: dict) -> list[dict]:
    """Up to MAX_LINKS {channel, url}: each allow-listed channel's own search for the exercise name, in file order."""
    out = []
    query = quote(" ".join(str(exercise or "").split()))
    for c in (allowlist or {}).get("channels") or []:
        url = str((c or {}).get("url") or "")
        if not _channel_ok(url) or not query:
            continue
        out.append({"channel": str(c.get("name") or url), "url": f"{url}/search?query={query}"})
        if len(out) >= MAX_LINKS:
            break
    return out


# ── the content ───────────────────────────────────────────────────────────────────────────────
def sheet_for(exercise: str) -> dict | None:
    """The movement's cue sheet: the form-guidance sheet, else the selection sheet, else None."""
    from training import form_cue_sheets, selection_cue_sheets

    return form_cue_sheets.sheet_for(exercise) or selection_cue_sheets.sheet_for(exercise)


def _family_cue(exercise: str) -> str:
    from training import movement_cues

    return movement_cues.FAMILY_CUES.get(movement_cues.family_of("", {"title": exercise}) or "", "")


def repeat_line(row: dict, rows: list[dict]) -> str:
    """ "This is the third form note on <exercise> since 13 Nov (13 Nov, 20 Nov, 27 Nov)." or "" for a first note."""
    from training.note_requests import repeat_of

    rep = repeat_of(row, rows)
    if not rep:
        return ""
    nth = _ORDINALS.get(rep["count"], f"{rep['count']}th")
    when = ", ".join(_short(d) for d in rep["dates"])
    return f"This is the {nth} form note on {row.get('exercise_name')} since {_short(rep['since'])} ({when})."


def _sheet_lines(exercise: str) -> tuple[list[str], bool]:
    sheet = sheet_for(exercise)
    if sheet is None:
        return [
            f"There is no cue sheet for {exercise} yet, so this email has no cues for it. Your next coach session takes " "this note up.",
        ], False
    cues = list(sheet["cues"])[:MAX_CUES]
    family = _family_cue(exercise)
    lines = ["What you should feel:", f"  {sheet['feels_right']}", "", "Common faults:"]
    lines += [f"  - {f}" for f in [sheet["common_fault"], *(sheet.get("more_faults") or [])]]
    lines += ["", "Cues:"] + [f"  {i}. {c}" for i, c in enumerate(cues, 1)]
    if family:
        lines.append(f"  (The cue on your Hevy note: {family})")
    lines += ["", f"Setup: {sheet['setup']}"]
    return lines, True


def _link_lines(exercise: str, allowlist: dict) -> list[str]:
    links = video_links(exercise, allowlist)
    if not links:
        return ["Videos: none — the channel allowlist could not be read, and no link is ever guessed."]
    status = str((allowlist or {}).get("status") or "proposed")
    head = f"Videos (each a search of one channel on the allowlist, {status} list — strike any channel in {ALLOWLIST_KEY}):"
    return [head] + [f"  - {lk['channel']}: {lk['url']}" for lk in links]


def render(row: dict, rows: list[dict], allowlist: dict) -> dict:
    """{subject, text, has_sheet} for one form_guidance row. Pure: no I/O beyond the static sheet tables."""
    from training.note_requests import GENERAL_GUIDANCE_LABEL

    exercise = str(row.get("exercise_name") or row.get("template_id") or "this exercise")
    day = _short(str(row.get("date") or ""))
    sheet_lines, has_sheet = _sheet_lines(exercise)
    lines = [f"Form follow-up: {exercise}", "", f'Your note ({day}): "{str(row.get("note_raw") or "").strip()}"', ""]
    rep = repeat_line(row, rows)
    if rep:
        lines += [rep + " It is flagged for your next coach session.", ""]
    lines += [f"{GENERAL_GUIDANCE_LABEL} Nothing here has seen you lift.", ""]
    lines += sheet_lines + [""] + _link_lines(exercise, allowlist)
    lines += ["", "One email per form note, the morning after (your ruling, 2026-11-29). Reply in a coach session to go further."]
    return {"subject": f"Form follow-up: {exercise} (your {day} note)", "text": "\n".join(lines), "has_sheet": has_sheet}


# ── due, claim, send ──────────────────────────────────────────────────────────────────────────
def due(rows: list[dict], today: str) -> list[dict]:
    """The rows to mail this morning: form_guidance, note dated before `today`, raised since the ruling, not yet mailed."""
    return [
        r
        for r in rows
        if r.get("subtype") == "form_guidance"
        and not r.get("followup_email")
        and str(r.get("date") or "")[:10] < today
        and str(r.get("opened_at") or "") >= FOLLOWUP_SINCE
    ]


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
    if row.get("status") != nr.STATUS_OPEN or not mail["has_sheet"]:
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
) -> dict:
    """Mail every due form note once. Returns counts; per-row failures are counted, never raised."""
    from common.pacific_time import pacific_today
    from common.send_guard import guarded_send_email

    from training import note_requests as nr

    today, now_iso = today or pacific_today(), now_iso or _now_z()
    rows = nr.read_rows(table)
    allowlist = allowlist if allowlist is not None else load_allowlist()
    out: dict[str, Any] = {"due": 0, "sent": 0, "would_send": 0, "already_claimed": 0, "failed": 0, "subjects": []}
    for row in due(rows, today):
        out["due"] += 1
        mail = render(row, rows, allowlist)
        out["subjects"].append(mail["subject"])
        if dry_run:
            out["would_send"] += 1
            continue
        if not _claim(table, row, now_iso):
            out["already_claimed"] += 1
            continue
        try:
            resp = guarded_send_email(
                ses,
                False,
                FromEmailAddress=sender,
                Destination={"ToAddresses": [recipient]},
                Content={
                    "Simple": {
                        "Subject": {"Data": mail["subject"], "Charset": "UTF-8"},
                        "Body": {"Text": {"Data": mail["text"], "Charset": "UTF-8"}},
                    }
                },
            )
        except Exception as e:  # noqa: BLE001
            out["failed"] += 1
            logger.warning("form_followup: send failed for %s: %s", row["sk"], type(e).__name__)
            _release(table, row)
            continue
        _record_sent(table, row, mail, str((resp or {}).get("MessageId") or ""), now_iso)
        out["sent"] += 1
    return out
