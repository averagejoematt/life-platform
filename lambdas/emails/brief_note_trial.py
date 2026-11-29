"""brief_note_trial.py — the reads, the run row and the evidence capture behind the daily exception note (#6394).

`emails.brief_trial` calls `prepare` when the format switch reads exactly ``exception_note`` (DARK: nothing in the
repository writes that value; cut-over is the owner's own switch write). The note itself is
`intelligence.daily_note`: pure, deterministic, no model call.

THE RUN ROW. Every run of this variant, sent OR suppressed, writes the existing per-run measurement row
(`USER#…#SOURCE#brief_trial` / `SEND#<data day>`, owner-private) through `brief_trial.record`. A suppressed run
records `suppressed: true`, `outcome: "suppressed"`, its `reason_class`, the package verdict and score, and the
evidence hash. A sent run also records what it said, as ids and hashes only (`evidence_said`, `note_shown`,
`needs_shown`): tomorrow's repeat rule and escalation rule read those, so no new store exists.

POINT-IN-TIME EVIDENCE. The package the run was built from is persisted ON THAT SAME ROW at generation time:
`evidence_hash` (SHA-256 of the canonical bytes), `evidence_gz` (the canonical bytes, gzip, a Binary attribute),
`evidence_schema`, `render_version`, `evidence_as_of` and the names of the sources whose point-in-time state could
not be reconstructed. `load_snapshot` reads one back and verifies the hash. What is stored is the PACKAGE (derived
facts with n, window and confidence, about 15 to 20 KB raw and a few KB compressed), never raw source rows. It is
compressed because `brief_trial._recent_sends` reads forty days of these rows in one unpaginated query: forty raw
packages would approach the 1 MB page; forty compressed ones do not. `MAX_SNAPSHOT_BYTES` keeps one far under
DynamoDB's 400 KB item limit (past it, the hash is kept and the bytes are not, and the row says so).

RETENTION. `SNAPSHOT_RETENTION_DAYS` = 120: the four-week trial, its grading and one review cycle. Each run removes
the `evidence_gz` attribute from the rows 121 to 127 days before its data day (`prune_snapshots`: conditional, so a
row with no bytes is untouched and no row is created). The measurement row itself, with the hash, verdict and
score, is kept. The table's TTL deletes whole items, so it is not used here.

CAPTURE ONLY (DEFAULT OFF; turning it on is the owner's decision). A second exact word on the same partition,
`SWITCH#evidence_capture` = ``on``, makes a run of ANY OTHER variant build the package after its send and store the
same evidence fields on its `SEND#<data day>` row (`capture_only: true`), plus what the note WOULD have decided, in
`shadow_*` fields the live note never reads. It makes no model call, sends nothing and cannot change the email:
it runs after the send and after the measurement write, and any exception inside it is logged by class and
swallowed (`capture_after_send`).
"""

from __future__ import annotations

import gzip
import json
import time
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Mapping, Optional

from boto3.dynamodb.conditions import Key
from coach import brief_recommendations as rr
from common.pacific_time import PACIFIC, pacific_date_of, parse_day_key, shift_day_key
from content import brief_compact
from intelligence import daily_note as dn, evidence_package as ep, evidence_reads, evidence_render

from emails import brief_trial as bt

DRAFT_LOOKBACK_DAYS = 60  # the hybrid's own "waiting on you" window
CAPTURE_SK = "SWITCH#evidence_capture"
CAPTURE_ON = "on"
SNAPSHOT_RETENTION_DAYS = 120
PRUNE_SPAN_DAYS = 7  # a missed run's rows are still pruned by the next six
MAX_SNAPSHOT_BYTES = 300_000  # compressed; DynamoDB's item limit is 400 KB
SEND_HOUR_PACIFIC = 10  # the brief's schedule: a re-run on a later day rebuilds as of this instant, not as of now


# ── the evidence package for a run, and its snapshot ─────────────────────────────────────────────────────────────


def as_of_for(data_day: str, now: Optional[datetime] = None) -> datetime:
    """The instant the package is built as of. A run on its own morning uses now; a run on any other day (a replay,
    a redrive) uses 10:00 Pacific on the morning after the data day, so it cannot read what arrived later."""
    now = now or datetime.now(timezone.utc)
    if (now.astimezone(PACIFIC).date() - timedelta(days=1)).isoformat() == data_day:
        return now
    day = parse_day_key(data_day)
    if day is None:
        raise ValueError(f"not a day key: {data_day!r}")
    return datetime.combine(day + timedelta(days=1), dtime(SEND_HOUR_PACIFIC, 0), PACIFIC)


def build_package(table, user_id: str, data_day: str, said_before: tuple = (), now: Optional[datetime] = None) -> dict:
    at = as_of_for(data_day, now)
    inputs = evidence_reads.read_inputs(at, table, user_id=user_id, said_before=said_before)
    return ep.build_package(inputs, ep.SCOPE_DAY, at)


def snapshot_fields(package: Mapping[str, Any]) -> dict:
    """The evidence attributes of a run row. The bytes are the module's canonical serialisation, so a read-back
    hashes to `evidence_hash` exactly (a DynamoDB map would turn floats into Decimals and change the bytes)."""
    raw = ep.package_bytes(package)
    packed = gzip.compress(raw, mtime=0)
    out = {
        "evidence_hash": ep.content_hash(package),
        "evidence_schema": str(package.get("schema")),
        "evidence_snapshot_schema": ep.SNAPSHOT_SCHEMA,
        "render_version": evidence_render.RENDER_VERSION,
        "evidence_scope": str(package.get("scope")),
        "evidence_as_of": str(package.get("as_of")),
        "evidence_bytes": len(raw),
        "evidence_gz_bytes": len(packed),
        "as_of_limited_sources": sorted(str(x.get("source")) for x in package.get("as_of_limitations") or []),
    }
    if len(packed) <= MAX_SNAPSHOT_BYTES:
        out["evidence_gz"] = packed
    else:
        out["evidence_not_stored"] = "too_large"
    return out


def load_snapshot(row: Mapping[str, Any]) -> Optional[dict]:
    """The `evidence_snapshot/1` artefact stored on a run row, or None (no bytes, pruned, or the hash no longer
    matches). The replay reads exactly what the run was given."""
    blob = row.get("evidence_gz")
    if blob is None:
        return None
    data = bytes(getattr(blob, "value", blob))
    package = json.loads(gzip.decompress(data).decode("utf-8"))
    snap = {"schema": ep.SNAPSHOT_SCHEMA, "content_hash": str(row.get("evidence_hash")), "package": package}
    return snap if ep.verify_snapshot(snap) else None


def prune_snapshots(table, pk: str, data_day: str, logger) -> int:
    """RETENTION: drop the stored bytes (never the row) from the rows just past `SNAPSHOT_RETENTION_DAYS`."""
    removed = 0
    for back in range(SNAPSHOT_RETENTION_DAYS + 1, SNAPSHOT_RETENTION_DAYS + 1 + PRUNE_SPAN_DAYS):
        try:
            table.update_item(
                Key={"pk": pk, "sk": "SEND#" + shift_day_key(data_day, -back)},
                UpdateExpression="REMOVE evidence_gz SET evidence_pruned = :d",
                ConditionExpression="attribute_exists(evidence_gz)",
                ExpressionAttributeValues={":d": data_day},
            )
            removed += 1
        except Exception as e:  # noqa: BLE001 — a row with no bytes fails the condition: that is the normal case
            if "ConditionalCheckFailed" not in type(e).__name__ and "ConditionalCheckFailed" not in str(e):
                logger.warning("exception note: snapshot prune failed for -%d d: %s", back, type(e).__name__)
    return removed


# ── memory, read from the run rows the brief already keeps ───────────────────────────────────────────────────────


def memory(sends: list, data_day: str, shadow: bool = False) -> dict:
    """What earlier runs recorded: the package's said-before entries, the sentence ids sent inside the repeat window
    and the stage and day each needs-you part was last shown at. `shadow` also reads a capture-only run's `shadow_*` fields
    (what the note would have said), which the live note never does."""
    said: list = []
    shown: set = set()
    needs: dict = {}
    floor = shift_day_key(data_day, -dn.REPEAT_DAYS)
    for row in sorted((r for r in sends or [] if isinstance(r, Mapping)), key=lambda r: str(r.get("sk", ""))):
        day = str(row.get("sk", ""))[5:15]
        entries = list(row.get("evidence_said") or []) + (list(row.get("shadow_said") or []) if shadow else [])
        said = ep.merge_said(
            said, [{"id": str(e["id"]), "level": str(e.get("level", "")), "last_said": str(e["last_said"])} for e in entries]
        )
        if day >= floor:
            shown |= {str(x) for x in list(row.get("note_shown") or []) + (list(row.get("shadow_shown") or []) if shadow else [])}
        for part in row.get("needs_shown") or []:  # rows are read oldest first: the last write is the newest showing
            pid, stage = str(part.get("id")), int(part.get("stage") or 0)
            needs[pid] = {"stage": max(stage, (needs.get(pid) or {}).get("stage", -1)), "day": day}
    # consecutive earlier data days, ending yesterday, on which each topic scored (the persistence rule's read)
    by_day = {
        str(r.get("sk", ""))[5:15]: set(r.get("score_topics") or ()) | (set(r.get("shadow_score_topics") or ()) if shadow else set())
        for r in sends or []
        if isinstance(r, Mapping)
    }
    runs: dict = {}
    for tid in set().union(*by_day.values()) if by_day else ():
        n, d = 0, shift_day_key(data_day, -1)
        while tid in by_day.get(d, ()):
            n, d = n + 1, shift_day_key(d, -1)
        if n:
            runs[str(tid)] = n
    return {"said": tuple(said), "shown": shown, "needs": needs, "runs": runs}


# ── the queue reads (salvaged from #6397: read-only, each fail-soft on its own, nothing private leaves a read) ────


def chapter_drafts(table, user_prefix: str, today: str) -> list:
    """[{"week", "day"}] for each chronicle row awaiting approval; never a title or prose."""
    resp = table.query(
        KeyConditionExpression=Key("pk").eq(user_prefix + "chronicle")
        & Key("sk").between("DATE#" + shift_day_key(today, -DRAFT_LOOKBACK_DAYS), "DATE#" + today + "~"),
        ProjectionExpression="sk, #s, week_number, generated_at, tombstone, tombstoned_at",
        ExpressionAttributeNames={"#s": "status"},
    )
    out = []
    for row in resp.get("Items") or []:
        if row.get("status") != "draft" or row.get("tombstone") or row.get("tombstoned_at"):
            continue  # a wiped cycle's draft is not waiting on anyone
        day = pacific_date_of(str(row.get("generated_at") or "")) or str(row.get("sk", ""))[5:15]
        out.append({"week": row.get("week_number"), "day": min(day, today)})
    return out


def pending_write_days(table) -> list:
    """The Pacific day each OPEN queued write was enqueued (never its summary or arguments)."""
    from coach import pending_writes as pw

    return [d for d in (pacific_date_of(str(r.get("enqueued_at") or "")) for r in pw.open_items(table)) if d]


def habit_skips(table, today: str, user_id: str) -> list:
    """[(day, n)] for the seven closed days before `today`, on the queue's weekly day only. Counts, never names."""
    d = parse_day_key(today)
    if d is None or d.weekday() != dn.HABITS_WEEKDAY:
        return []
    from common import digest_utils

    from emails import habit_skip_review_lambda as hsr

    dates = hsr.window_dates(today)
    records = digest_utils.query_range(table, hsr.SOURCE, dates[0], dates[-1], user_id=user_id)
    return [(day, len(names)) for day, names in hsr.collect_skips(records, dates, hsr._load_registry(table))]


def queue_items(table, user_prefix: str, user_id: str, data_day: str, logger) -> tuple:
    """(items, unread keys). A failed read costs that queue's line, never the note; the class is logged, never a row."""
    today = shift_day_key(data_day, 1)
    reads = (
        ("chapter_draft", lambda: dn.chapter_item(chapter_drafts(table, user_prefix, today), today)),
        ("pending_writes", lambda: dn.pending_writes_item(pending_write_days(table), today)),
        ("habits_to_settle", lambda: dn.habits_item(habit_skips(table, today, user_id), today)),
    )
    items, unread = [], []
    for key, read in reads:
        try:
            item = read()
        except Exception as e:  # noqa: BLE001
            logger.warning("exception note: the %s queue could not be read: %s", key, type(e).__name__)
            unread.append(key)
            continue
        if item is not None:
            items.append(item)
    return items, unread


# ── the run ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _decision_fields(view: dn.View, package: Mapping[str, Any]) -> dict:
    mat = package["materiality"]
    return {
        "reason_class": view.decision.reason_class,
        "reasons": list(view.decision.reasons),
        "verdict": view.verdict,
        "score": int(mat["score"]),
        "score_topics": sorted(mat["points"]),
        "model_eligible": bool(mat["trigger"]["model_eligible"]),
        "shadow_eligible": dn.shadow_eligible(package),
        "repeats_suppressed": int(view.repeats_suppressed),
        "trigger_type": dn.trigger_type(view, package),
        "trigger_categories": list(view.categories),
        "single_source_apps": dn.single_source_apps(view),
    }


def prepare(trial, g: dict, v: dict, data: dict, alerts: list, site_url: str) -> None:
    """Fill `trial`: a document to send, or `suppressed` with its reason class; the run row either way. Raises when
    the package cannot be built or a hard check fails; `brief_trial.note_trial` turns that into the failure notice."""
    table, logger, user_prefix = g["table"], g["logger"], g["USER_PREFIX"]
    day, t0 = trial.data_day, time.time()
    try:
        sends = bt._recent_sends(table, user_prefix, day)
    except Exception as e:  # noqa: BLE001 — no memory: a standing topic reads as new, never as already said
        logger.warning("exception note: run history read failed: %s", type(e).__name__)
        sends = []
    mem = memory(sends, day)
    package = build_package(table, g.get("USER_ID") or "matthew", day, mem["said"])
    items, unread = queue_items(table, user_prefix, g.get("USER_ID") or "matthew", day, logger)
    rhythm = [a for a in alerts or [] if a.kind == "heart_rhythm"]  # load and anomaly verdicts are package topics
    view = dn.build(
        package=package,
        items=items,  # the food-gap item is derived inside `build`, from this package only
        last_shown=mem["needs"],
        recent_sentences=tuple(mem["shown"]),
        prior_runs=mem["runs"],
        alerts=rhythm,
        unread=unread,
        site_url=site_url,
    )
    today_short = v["today_short"] or ""
    trial.view = view
    trial.measurement = {
        "variant": trial.variant,
        "format_version": dn.FORMAT_VERSION,
        "outcome": "sent" if view.decision.send else "suppressed",
        "suppressed": not view.decision.send,
        **_decision_fields(view, package),
        **snapshot_fields(package),
        "queues_unread": list(unread),
        "needs_open": sorted(i.key for i in items),
        "build_ms": int((time.time() - t0) * 1000),
        "fallback": False,
        "response": rr.NOT_RECORDED,
    }
    if not view.decision.send:
        trial.suppressed, trial.suppress_reason = True, view.decision.reason_class
        return
    dn.fit(view, today_short)
    html, text = dn.render_html(view, today_short), dn.render_text(view, today_short)
    hard = dn.check(view, text, html, package)
    n_words = dn.words("\n".join(x for x in text.splitlines() if not x.startswith("ALERT ")))
    trial.measurement.update(
        {
            "words": n_words,
            "read_seconds_est": int(round(n_words * 60 / brief_compact.READING_WPM)),
            "over_word_target": n_words > dn.WORD_TARGET,
            "length_trims": list(view.length_trims),
            "lead_kind": view.lead_kind,
            "topics_shown": list(view.topics_shown),
            "topics_not_listed": int(view.more),
            "n_critical_alerts": len(view.alerts),
            "needs_keys": [i.key for i in view.needs],
            "needs_shown": [{"id": pid, "age": int(age), "stage": int(stage)} for i in view.needs for pid, age, stage in i.parts],
            "note_shown": list(view.shown_ids),
            "evidence_said": ep.said_now(package),
            "check_violations": list(hard),
        }
    )
    if hard:
        raise ValueError("check:" + ",".join(hard))
    trial.document, trial.document_text, trial.subject = html, text, dn.subject(view, today_short)


# ── capture only: evidence for the shadow trial, inside a run of any other variant ───────────────────────────────


def capture_switch(table, user_prefix: str) -> bool:
    item = table.get_item(Key={"pk": rr.trial_pk(user_prefix), "sk": CAPTURE_SK}).get("Item") or {}
    return str(item.get("value") or "").strip().lower() == CAPTURE_ON


def capture(table, user_prefix: str, user_id: str, data_day: str, logger) -> dict:
    """Build the day's package and store its evidence fields on the run row (an upsert of those attributes only).
    Also records what the note would have decided, under `shadow_*` names. No model call, no send."""
    pk = rr.trial_pk(user_prefix)
    try:
        sends = bt._recent_sends(table, user_prefix, data_day)
    except Exception:  # noqa: BLE001
        sends = []
    mem = memory(sends, data_day, shadow=True)
    package = build_package(table, user_id, data_day, mem["said"])
    view = dn.build(package=package, recent_sentences=tuple(mem["shown"]), site_url="", prior_runs=mem["runs"])
    fields = {
        "capture_only": True,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "date": data_day,
        **snapshot_fields(package),
        **{"shadow_" + k: val for k, val in _decision_fields(view, package).items()},
        "shadow_would_send": bool(view.decision.send),
        "shadow_said": ep.said_now(package) if view.decision.send else [],
        "shadow_shown": list(view.shown_ids) if view.decision.send else [],
    }
    names = {"#f%d" % i: k for i, k in enumerate(sorted(fields))}
    values = {":v%d" % i: fields[k] for i, k in enumerate(sorted(fields))}
    table.update_item(
        Key={"pk": pk, "sk": "SEND#" + data_day},
        UpdateExpression="SET " + ", ".join("#f%d = :v%d" % (i, i) for i in range(len(names))),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=bt._ddb(values),
    )
    prune_snapshots(table, pk, data_day, logger)
    return fields


def capture_after_send(g: dict, trial, data_day: str, persist: bool) -> None:
    """The handler's one call, AFTER the send and the measurement write. Never raises. The note variant has already
    stored its evidence on its row, so it only prunes; any other variant captures when the capture switch is on."""
    logger = g["logger"]
    if not persist:
        return
    try:
        if trial is not None and trial.variant == bt.SWITCH_NOTE:
            prune_snapshots(g["table"], rr.trial_pk(g["USER_PREFIX"]), data_day, logger)
        elif capture_switch(g["table"], g["USER_PREFIX"]):
            got = capture(g["table"], g["USER_PREFIX"], g.get("USER_ID") or "matthew", data_day, logger)
            logger.info(
                "evidence capture: stored hash=%s bytes=%s for %s", got["evidence_hash"][:12], got.get("evidence_gz_bytes"), data_day
            )
    except Exception as e:  # noqa: BLE001 — capture can cost itself, never the brief
        logger.warning("evidence capture failed (the brief is unaffected): %s", type(e).__name__)
