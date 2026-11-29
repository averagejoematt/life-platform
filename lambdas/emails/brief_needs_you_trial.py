"""brief_needs_you_trial.py — the reads and the assembly behind the `compact_needs_you` Morning Brief (#6394).

`emails.brief_trial.compact_trial` calls `prepare` when the format switch reads exactly ``compact_needs_you``. It is
the compact path with three differences: the stored owner queues are read (below), the document is
`content.brief_needs_you`'s, and the optional-answer link is minted only while its intake is live.

THE QUEUE READS. Read-only, one query each, and each fail-soft ON ITS OWN: a queue that cannot be read is named in
the brief ("could not be read today") and the brief never then says nothing is waiting. Nothing private leaves the
read: a draft gives its week number and day, a queued write gives its day, a habit day gives a COUNT. No title, no
summary text and no habit name is returned, logged or stored.

  chapter_draft     the chronicle partition, status "draft" (the awaiting-approval state), tombstoned rows excluded
  pending_writes    `coach.pending_writes.open_items` (#4078), through that module's own reader
  habits_to_settle  `habit_skip_review_lambda.collect_skips` (#4622), read only on its weekly day

The food-export gap needs no read here: it is derived from the arrival state the brief already holds.

Everything else (send history, status inputs, trend items, the previous weigh-in, the failure notice, the SEND# row
and its write) is `emails.brief_trial`'s own, unchanged.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Key
from coach import brief_recommendations as rr
from common.pacific_time import pacific_date_of, parse_day_key, shift_day_key
from content import brief_budget, brief_hybrid, brief_needs_you as ny, brief_trends

from emails import brief_trial as bt

DRAFT_LOOKBACK_DAYS = 60  # the hybrid's own "waiting on you" window (brief_trial._WAITING_DAYS)
LENGTH_CODES = frozenset({"words_over", "text_words_over"})


# ── the queue reads ──────────────────────────────────────────────────────────────────────────────────────────────


def chapter_drafts(table, user_prefix: str, today: str) -> list:
    """[{"week", "day"}] for each chronicle row awaiting approval. `day` is the Pacific day it was generated (the row's
    own key day when no stamp is stored)."""
    resp = table.query(
        KeyConditionExpression=Key("pk").eq(user_prefix + "chronicle")
        & Key("sk").between("DATE#" + shift_day_key(today, -DRAFT_LOOKBACK_DAYS), "DATE#" + today + "~"),
        ProjectionExpression="sk, #s, week_number, generated_at, tombstone, tombstoned_at",
        ExpressionAttributeNames={"#s": "status"},
    )
    out = []
    for row in resp.get("Items") or []:
        if row.get("status") != "draft" or row.get("tombstone") or row.get("tombstoned_at"):
            continue  # a wiped cycle's draft is not waiting on anyone (chronicle_approve refuses it too)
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
    if d is None or d.weekday() != ny.HABITS_WEEKDAY:
        return []
    from common import digest_utils

    from emails import habit_skip_review_lambda as hsr

    dates = hsr.window_dates(today)
    records = digest_utils.query_range(table, hsr.SOURCE, dates[0], dates[-1], user_id=user_id)
    return [(day, len(names)) for day, names in hsr.collect_skips(records, dates, hsr._load_registry(table))]


def queue_items(table, user_prefix: str, user_id: str, data_day: str, logger) -> tuple:
    """(items, unread keys). Each queue is read on its own; a failed read costs that queue's line, never the brief."""
    today = shift_day_key(data_day, 1)
    reads = (
        ("chapter_draft", lambda: ny.chapter_item(chapter_drafts(table, user_prefix, today), today)),
        ("pending_writes", lambda: ny.pending_writes_item(pending_write_days(table), today)),
        ("habits_to_settle", lambda: ny.habits_item(habit_skips(table, today, user_id), today)),
    )
    items, unread = [], []
    for key, read in reads:
        try:
            item = read()
        except Exception as e:  # noqa: BLE001 — named in the brief; the class only, never the row
            logger.warning("needs-you brief: the %s queue could not be read: %s", key, type(e).__name__)
            unread.append(key)
            continue
        if item is not None:
            items.append(item)
    return items, unread


# ── the assembly ─────────────────────────────────────────────────────────────────────────────────────────────────


def view_for(
    *, data, status, guidance_items, history, alerts, items, unread, previous_weight, previous_acwr, site_url, persona, trends, sends
):
    """Pure: the hybrid's recommendation rules (as the compact path applies them), then `brief_needs_you.build`."""
    from content import brief_editorial

    day = data.get("date")
    arrival = brief_editorial.nutrition_arrival(data)
    no_intake = status.get("kcal") is None
    recs, _held = brief_hybrid.guidance_recs(guidance_items, day, arrival == "not_arrived" and no_intake)
    brief_hybrid.label_recs(recs, day, history)
    view = ny.build(
        data=data,
        status=status,
        recs=recs,
        alerts=alerts,
        queue_items=items,
        unread=unread,
        food_pending=arrival == "not_arrived" and no_intake,
        food_unknown=arrival is None and no_intake,
        previous_weight=previous_weight,
        previous_acwr=previous_acwr,
        site_url=site_url,
        persona=persona,
        trends=tuple(trends),
        prior_sends=tuple(sends),
    )
    origin = {r.rec_id: r for r in recs}
    for c in view.recs:
        c.origin = origin.get(c.rec_id)
    return view


def render_checked(view, today_short: str, persona: tuple) -> tuple:
    html, text = ny.render_html(view, today_short), ny.render_text(view, today_short)
    violations = brief_budget.check(
        html, text, persona_names=persona, pending_inputs=tuple(view.pending_inputs), word_ceiling=ny.WORD_CEILING, needs_you=True
    )
    return html, text, violations


def prepare(trial, g: dict, v: dict, data: dict, alerts: list, site_url: str, persona: tuple) -> None:
    """Fill `trial` (document, text, subject, measurement). Raises on a render failure or a HARD budget violation;
    `brief_trial.compact_trial` turns that into the short failure notice."""
    table, logger, fetch_range, user_prefix = g["table"], g["logger"], g["fetch_range"], g["USER_PREFIX"]
    day = trial.data_day
    try:
        sends = bt._recent_sends(table, user_prefix, day)
    except Exception as e:  # noqa: BLE001 — no history: a trend reads as first seen today, never as older than it is
        logger.warning("needs-you brief: send history read failed: %s", type(e).__name__)
        sends = []
    status = bt.status_inputs(
        data, data.get("computed_metrics"), v["component_details"], v["profile"], v["readiness_score"], v["readiness_colour"],
        v["mvp_streak"], v["day_grade_score"], v["grade"], [],
    )  # fmt: skip
    items, unread = queue_items(table, user_prefix, g.get("USER_ID") or "matthew", day, logger)
    trends = bt._trend_items(table, data, status, logger)  # every open item is stated in full: no cadence is applied
    wr = data.get("weight_recency") or {}
    view = view_for(
        data=data,
        status=status,
        guidance_items=list((v["tldr_guidance"] or {}).get("guidance") or []),
        history=rr.shown_history(fetch_range, sends, shift_day_key(day, -bt.HISTORY_DAYS), shift_day_key(day, -1)),
        alerts=alerts,
        items=items,
        unread=unread,
        previous_weight=bt._previous_weight(fetch_range, day, wr.get("current_weight_as_of")),
        previous_acwr=bt._previous_acwr(fetch_range, day),
        site_url=site_url,
        persona=persona,
        trends=trends,
        sends=sends,
    )
    trial.view = view
    respond = getattr(view.recs[0], "origin", None) if view.recs else None
    # #6394: the optional-answer link is shown only while its intake is live. With the intake off the answer went
    # nowhere, and a dead control is worse than none. The path below is the compact brief's, kept whole for that day.
    if rr.CANONICAL_INTAKE_LIVE:
        if respond is not None:
            trial.token = rr.new_token()
            trial.token_row = {
                "rec_id": respond.rec_id,
                "rec_key": respond.key,
                "send_day": day,
                "recipient_hash": rr.recipient_hash(g.get("RECIPIENT", "")),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "expires_at": int(time.time()) + rr.TOKEN_TTL_SECONDS,
            }
            view.respond_url, view.respond_rec = rr.response_url(site_url, trial.token), respond
        trial.pilot = bt._pilot_plan(table, user_prefix, trial, respond, site_url, g.get("RECIPIENT", ""), logger)
        if view.follow_up:  # a due follow-up takes the recommendation slot
            view.recs = []
    today_short = v["today_short"] or ""
    html, text, violations = render_checked(view, today_short, persona)
    # Past the word ceiling the document yields in `brief_needs_you.FIT_STEPS` order; items and alerts never do.
    while {x.code for x in violations if x.hard} and {x.code for x in violations if x.hard} <= LENGTH_CODES and ny.fit_step(view):
        if not view.recs:
            trial.token = trial.token_row = None
        html, text, violations = render_checked(view, today_short, persona)
    trial.measurement = {
        "variant": trial.variant,
        "format_version": ny.FORMAT_VERSION,
        **brief_budget.measure(html, text),
        **brief_budget.measure_needs_you(html),
        "lead_kind": "alert" if view.alerts else "needs" if view.main else "unread" if view.unread else "quiet",
        "needs_waited_days": {it.key: int(it.waited_days) for it in view.main + view.also},
        "queues_unread": list(view.unread),
        "recs": [{"id": r.rec_id, "key": r.key, "status": r.status, "changed_because": bool(r.changed_because)} for r in view.recs],
        "n_new": sum(1 for r in view.recs if r.status == "NEW"),
        "n_repeat": sum(1 for r in view.recs if r.status == "REPEAT"),
        "repeats_suppressed": view.repeats_suppressed,
        "recs_without_evidence": view.recs_without_evidence,
        "recs_no_slot": view.recs_no_slot,
        "dropped_voice": view.dropped_voice,
        "dropped_clearance": view.dropped_clearance,
        "dropped_for_length": view.dropped_for_length,
        "length_trims": list(view.length_trims),
        "held_recs": list(view.held_recs),  # original text on this private row only, as the compact path keeps it
        "n_held_medical": len(view.held_recs),
        "context_state": brief_trends.state(view.trends),
        "trend_notes": brief_trends.notes(view.trends),  # the next brief's "since" reads this (no new store)
        "pending_inputs": list(view.pending_inputs),
        "food_pending": "food" in view.pending_inputs,
        "grade_provisional": bool(status["grade_provisional"]),
        "budget_violations": sorted({x.code for x in violations}),
        "fallback": False,
        "respond_rec_id": trial.token_row["rec_id"] if trial.token_row else None,
        "response": rr.NOT_RECORDED,
    }
    if view.held_recs:
        classes = sorted({c for h in view.held_recs for c in h["classes"]})
        logger.info("needs-you brief: held %d high-stakes recommendation(s), classes=%s", len(view.held_recs), ",".join(classes))
    hard = sorted({x.code for x in violations if x.hard})
    if hard:
        raise ValueError("budget:" + ",".join(hard))
    trial.document, trial.document_text, trial.subject = html, text, ny.subject(view, today_short)
