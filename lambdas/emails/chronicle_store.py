"""lambdas/emails/chronicle_store.py — DynamoDB installment persistence, the
non-blocking "pending week" marker, and the FEAT-12 preview email, split out of
wednesday_chronicle_lambda.py (#1654). Facade state via the `_g` hand-off."""

import json
from datetime import datetime, timezone
from decimal import Decimal

from common.journal_silence import public_body  # #5131: the one public-surface guard
from common.pacific_time import pacific_today  # #2817: THE Pacific frame — DATE#/day keys name Pacific calendar days
from content import chronicle_preservation as _pres  # #6664: provenance + the prior edition kept before a replace
from content.chronicle_preservation import PreservationFailed

# #2254: the statuses a stored installment can be in that a regenerating run must
# NOT clobber. `draft` = awaiting Matthew's approval (its approval_token is live and
# already in his inbox); `published` = already on the site and mailed. `changes_requested`
# is deliberately absent — that status is the documented signal to re-run the generator
# (see chronicle_approve_lambda: "Re-run the wednesday-chronicle Lambda"), so a put over
# it must succeed.
# #6194: `retired` = a draft the OWNER decided will not be published (owner ruling 2026-11-22: "Preserve all original
# records and evidence"). A regenerating run must not clobber it either — and, unlike the other two, not even under
# {"force": true} (store_installment). Equal to content.autopublish_audit.RETIRED_STATUS (pinned by a test).
RETIRED_STATUS = "retired"
PROTECTED_STATUSES = ("draft", "published", RETIRED_STATUS)


def _is_conditional_check_failure(exc):
    """True when a boto3 put_item failed its ConditionExpression.

    Checked by name rather than by importing botocore: the DynamoDB *resource* API
    raises `ClientError` with Error.Code == "ConditionalCheckFailedException", while the
    generated client error factory raises a class of that name. This module has no boto3
    import (the facade owns the clients), so both shapes are matched textually.
    """
    code = ""
    try:
        code = (getattr(exc, "response", None) or {}).get("Error", {}).get("Code", "")
    except Exception:  # noqa: BLE001 — a non-dict response must not mask the real error
        code = ""
    return code == "ConditionalCheckFailedException" or type(exc).__name__ == "ConditionalCheckFailedException"


def _write_keeping_prior(table, item, provenance, allow_overwrite, week_num, date_str, logger, evidence=None):
    """Write ``item``: True when written, False when a protected row (#2254, #6194) or a changed row refuses it.

    #6664: reads the row at this key consistently first. A failed read leaves it unknown, so the put may only CREATE;
    an existing row is copied whole to its write-once prior-edition record (content.chronicle_preservation, which raises
    PreservationFailed and so blocks the write) and the put is conditional on the row still being the one copied.
    ``provenance`` (what the writer saw, models, prompt hashes, quality findings) rides in the same put, private.
    ``evidence`` (owner decision 2026-12-14: the writer's input itself) is kept once in its own write-once record
    before the put, and the row carries where it is — or that it could not be kept, which never refuses the row."""
    item.update(_pres.row_attributes(provenance))
    if not allow_overwrite:
        # Allowed when: no row yet, the row carries no status at all, or the row is
        # in a status outside PROTECTED_STATUSES (changes_requested, a legacy row).
        names = ", ".join(f":s{i}" for i in range(len(PROTECTED_STATUSES)))
        policy = f"attribute_not_exists(sk) OR attribute_not_exists(#s) OR NOT #s IN ({names})"
        policy_values = {f":s{i}": v for i, v in enumerate(PROTECTED_STATUSES)}
    else:
        # #6194: even a deliberate {"force": true} regeneration never writes over a week the owner RETIRED — its
        # original text is the record he ruled kept. Un-retiring is a separate, owner-approved status write.
        policy = "attribute_not_exists(sk) OR attribute_not_exists(#s) OR #s <> :retired"
        policy_values = {":retired": RETIRED_STATUS}
    put_kwargs = {
        "Item": item,
        "ConditionExpression": policy,
        "ExpressionAttributeNames": {"#s": "status"},
        "ExpressionAttributeValues": policy_values,
    }
    # #6664: what stands at this key now. A failed read leaves `prior` unknown, so the write may only CREATE.
    prior, read_ok = None, False
    try:
        prior = table.get_item(Key={"pk": item["pk"], "sk": item["sk"]}, ConsistentRead=True).get("Item") or None
        read_ok = True
    except Exception as read_e:  # noqa: BLE001
        logger.warning(f"[#6664] existing-row read failed ({read_e}) — writing only if no row exists")
    prior_status = (prior or {}).get("status")
    refused = prior is not None and (prior_status == RETIRED_STATUS or (not allow_overwrite and prior_status in PROTECTED_STATUSES))
    if not refused:  # a week that will not be written keeps no pack
        ref = _pres.keep_evidence(table, item["pk"], date_str, evidence, week_number=week_num, log=logger.error)
        item.update(_pres.evidence_attributes(ref))
        if ref and ref.get("stored"):
            logger.info(f"[#6664] Week {week_num} ({date_str}): evidence pack kept at {ref['sk']} ({ref['bytes']} bytes)")
    if prior is None:
        put_kwargs["ConditionExpression"] = f"({policy}) AND attribute_not_exists(sk)"
        if read_ok is False:
            logger.info("[#6664] no consistent read: an existing row will refuse this write rather than be replaced unkept")
    else:
        if refused:
            logger.warning(
                f"[#2254] REFUSED to overwrite Week {week_num} ({date_str}) — a record already exists in a "
                f"protected status {PROTECTED_STATUSES}. Nothing was written; the existing draft/published/retired "
                "installment and its approval token are intact."
            )
            return False
        reason = "regeneration (force)" if allow_overwrite else f"regeneration over a {prior_status or 'status-less'} row"
        try:
            backup_sk, _digest = _pres.preserve_prior_edition(table, prior, reason=reason)
        except PreservationFailed as e:
            logger.error(f"[#6664] Week {week_num} ({date_str}) NOT written — the existing edition could not be kept: {e}")
            raise
        logger.info(f"[#6664] Week {week_num} ({date_str}): the existing edition is kept at {backup_sk}")
        put_kwargs["Item"] = _pres.with_revision(item, prior, _pres.revision_record(prior, item, backup_sk=backup_sk, reason=reason))
        same, same_names, same_values = _pres.unchanged_condition(prior)
        put_kwargs["ConditionExpression"] = f"({policy}) AND {same}"
        put_kwargs["ExpressionAttributeNames"] = {**put_kwargs["ExpressionAttributeNames"], **same_names}
        put_kwargs["ExpressionAttributeValues"] = {**policy_values, **same_values}
    try:
        table.put_item(**put_kwargs)
    except Exception as put_e:
        if _is_conditional_check_failure(put_e):
            logger.warning(
                f"[#2254] REFUSED to overwrite Week {week_num} ({date_str}) — a record already exists in a "
                f"protected status {PROTECTED_STATUSES}, or the row changed since it was read and kept. Nothing was "
                "written; the existing installment and its approval token are intact."
            )
            return False
        raise
    return True


def store_installment(
    date_str,
    week_num,
    title,
    stats_line,
    raw_markdown,
    body_html,
    themes,
    has_board,
    confidence_level="UNKNOWN",  # #2221: an unstated confidence is unmeasured, not middling
    confidence_badge_html="",  # BS-05
    status="published",
    approval_token=None,
    draft_journal_post_html=None,
    draft_journal_post_key=None,
    draft_journal_posts_json=None,
    draft_email_html=None,
    draft_recap_json=None,
    draft_share_kit_json=None,
    weekly_signal_data=None,
    weekly_signal_wins_losses=None,
    weekly_signal_board_quote=None,
    allow_overwrite=False,
    *,
    provenance=None,
    evidence=None,
    _g,
):
    """Store installment in DynamoDB for continuity and journal generation.

    FEAT-12: In preview mode, status="draft" with approval_token + pre-built HTML blobs stored
    so chronicle-approve Lambda can publish to S3 without re-generating content.

    #2254: the put is CONDITIONAL by default — it is refused if a record already exists
    for this week in one of PROTECTED_STATUSES. That is the last line of defence behind
    lambda_handler's early idempotency gate: a re-run (retry, manual re-invoke, at-least-
    once redelivery) must never overwrite an approved/published week's content or
    invalidate the approval_token already sitting in Matthew's inbox. Pass
    allow_overwrite=True for a deliberate regeneration.

    Returns True if the item was written, False if it was refused or the write failed —
    callers must not act as if a refused draft was stored (e.g. by mailing an approval
    link for a token that was never persisted).

    #6664 (owner decision 2026-12-13, original article preservation): `provenance` (what the writer saw, the models,
    the prompt hashes, the quality findings; content.chronicle_preservation) rides in the same put, private. And an
    existing row is never replaced unkept: it is read (consistently), copied whole to its write-once prior-edition
    record and read back, and only then overwritten, conditionally on still being the row that was copied. A failed
    copy raises PreservationFailed and nothing is written; a failed read writes only where no row exists.

    Owner decision 2026-12-14 (evidence packs): `evidence` is the writer's input itself (the desk dossier, or the legacy
    user message), kept once in a write-once sibling record beside the row; the row carries a reference to it. A pack
    that cannot be kept is logged and never refuses the installment.
    """
    table = _g["table"]
    USER_ID = _g["USER_ID"]
    logger = _g["logger"]
    try:
        # #4191: the envelope's bracketed machine header is the model's wire format, never
        # stored prose — the numbers travel as `stats_line` and the structured `stats` map.
        from content import chronicle_schema

        content_markdown = chronicle_schema.strip_stat_header(raw_markdown)
        stats = {
            k: (v if isinstance(v, int) else Decimal(v)) for k, v in chronicle_schema.stats_fields(stats_line).items()
        }  # Decimal from the digits as written: boto3 rejects float
        item = {
            "pk": f"USER#{USER_ID}#SOURCE#chronicle",
            "sk": f"DATE#{date_str}",
            "date": date_str,
            "source": "chronicle",
            "week_number": week_num,
            "title": title,
            "subtitle": f"Week {week_num} of The Measured Life",
            "stats_line": stats_line,
            "content_markdown": content_markdown,
            "content_html": body_html,
            "word_count": len(raw_markdown.split()),
            "has_board_interview": has_board,
            "series_title": "The Measured Life",
            "author": "Elena Voss",
            "_confidence_level": confidence_level,  # BS-05
            "_confidence_badge_html": confidence_badge_html,  # BS-05 — used by chronicle-email-sender
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": status,
        }
        if stats:
            item["stats"] = stats
        if approval_token:
            item["approval_token"] = approval_token
        if draft_journal_post_html:
            item["draft_journal_post_html"] = draft_journal_post_html
        if draft_journal_post_key:
            item["draft_journal_post_key"] = draft_journal_post_key
        if draft_journal_posts_json:
            item["draft_journal_posts_json"] = draft_journal_posts_json
        if draft_email_html:
            item["draft_email_html"] = draft_email_html
        # Phase 3: the "previously on" recap, built now but committed to RECAP#latest
        # only when this week is published (chronicle_approve._commit_recap).
        if draft_recap_json:
            item["draft_recap_json"] = draft_recap_json
        # #405: the share kit, built at draft time, written to S3 at approve/publish.
        if draft_share_kit_json:
            item["draft_share_kit_json"] = draft_share_kit_json
        if weekly_signal_data:
            item["weekly_signal_data"] = json.dumps(weekly_signal_data) if isinstance(weekly_signal_data, dict) else weekly_signal_data
        if weekly_signal_wins_losses:
            item["weekly_signal_wins_losses"] = (
                json.dumps(weekly_signal_wins_losses) if isinstance(weekly_signal_wins_losses, dict) else weekly_signal_wins_losses
            )
        if weekly_signal_board_quote:
            item["weekly_signal_board_quote"] = weekly_signal_board_quote
        # #3599/#6591: the class-gated write-time stamp, dated by the WRITE (not the sk): a forced
        # regeneration of a served lead-in whose sk predates genesis must not be stamped pilot and
        # hidden (the 2026-09-22 served-lead-in incident, phase_taxonomy v1.3.0). _commit_recap
        # inherits this phase/cycle, so the installment and its recap keep one provenance story.
        from experiment.phase_taxonomy import experiment_stamp_for

        item.update(experiment_stamp_for(item["pk"], item["sk"]))
        if not _write_keeping_prior(table, item, provenance, allow_overwrite, week_num, date_str, logger, evidence=evidence):
            return False
        logger.info(f"Installment stored: Week {week_num} (status={status})")
        # #1441: generation-time archive — the final installment markdown (both
        # the draft/preview and direct-publish paths land here) to
        # generated/qa_archive/. Fail-soft inside the module.
        try:
            from common import qa_archive

            qa_archive.archive_text(
                "chronicle",
                content_markdown,  # #4191: the archive holds what was stored, header dropped
                meta={"week_number": week_num, "title": title, "status": status, "date": date_str},
            )
        except Exception as qa_e:  # noqa: BLE001 — the archive is never load-bearing
            logger.warning(f"[chronicle] qa_archive failed (non-fatal): {qa_e}")
        return True
    except PreservationFailed:
        raise  # #6664: the existing edition could not be kept, so nothing was written — the handler reports it
    except Exception as e:
        logger.warning(f"Failed to store installment: {e}")
        return False


def _set_chronicle_pending(week_num, reason, display, *, _g):
    """Record a non-blocking 'pending installment' marker on generated/journal/posts.json
    so the Chronicle listing can say WHY no new week landed instead of just going stale
    (#803 — the same silent-skip fix already shipped for the Panel podcast, see
    coach_panel_podcast_lambda._set_pending, 2026-06-20). Called when a week's draft is
    generated and then withheld (budget guard, privacy gate) rather than published — the
    week number can legitimately advance past a held week, so the marker also tells a
    reader whose numbering was skipped and why, rather than leaving a silent gap.

    A successful publish rewrites posts.json via publish_to_journal() (which never writes
    a `pending` key), so the marker clears itself the next time a week actually ships.
    Fail-open: surfacing a pending state must never break the run."""
    s3 = _g["s3"]
    S3_BUCKET = _g["S3_BUCKET"]
    logger = _g["logger"]
    try:
        try:
            doc = json.loads(s3.get_object(Bucket=S3_BUCKET, Key="generated/journal/posts.json")["Body"].read())
        except Exception:
            doc = {"posts": []}
        doc["pending"] = {
            "week": week_num,
            "reason": reason,
            "display": display,
            "noted_at": datetime.now(timezone.utc).isoformat(),
        }
        s3.put_object(
            Bucket=S3_BUCKET,
            Key="generated/journal/posts.json",
            Body=public_body(json.dumps(doc, indent=2).encode("utf-8"), "application/json"),
            ContentType="application/json",
            CacheControl="max-age=300",
        )
        logger.info(f"[chronicle] pending marker set: week={week_num} reason={reason}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[chronicle] _set_chronicle_pending failed (non-fatal): {e}")


# #5520: the pending-marker reason a preview-routed draft writes.
AWAITING_APPROVAL = "awaiting_approval"


def mark_awaiting_approval(week_num, *, _g):
    """#5520: a preview-routed draft is a held week too. The preview route used to write no marker, so
    /api/edition served ``held: null`` and every door said "the next draft is due" over a draft that already
    existed (Week 8 sat 18 days that way). The approve path's publish rewrites posts.json without a ``pending``
    key, so the marker clears itself when the week ships. Non-content: the week number and a fixed sentence —
    never the draft's title, prose or a craft finding. Fail-open, like every marker write."""
    display = f"Week {week_num} is drafted and waiting for Matthew's approval before it publishes."
    _set_chronicle_pending(week_num, AWAITING_APPROVAL, display, _g=_g)
    _g["logger"].info(f"FEAT-12: Draft Week {week_num} stored — awaiting approval")


def held_week(week_num, reason, display, body, status_code=500, dry_run=False, *, _g):
    """#803/#2221: end a week WITHOUT publishing, but never silently.

    #803 gave the privacy hold a reader-facing marker so /story/chronicle/ could say
    why no new week landed instead of just going stale and renumbering. Every other
    non-publishing exit had been left silent — the gather failure, the data-packet
    failure, the AI failure, the #914 presence hold and the AI-3 safety block each
    returned a 500 and the week simply vanished from the listing. This is the one
    exit those routes share, so a new hold cannot forget the marker.

    The marker is fail-open (see chronicle_store._set_chronicle_pending) and clears
    itself the next time a week actually publishes, so a transient failure that a
    retry fixes leaves no residue.

    `dry_run` suppresses the marker: a rehearsal must not rewrite the reader-facing
    posts.json.
    """
    logger = _g["logger"]
    if dry_run:
        logger.info(f"[dry_run] would mark week {week_num} pending: reason={reason}")
    else:
        _set_chronicle_pending(week_num, reason, display, _g=_g)
    return {"statusCode": status_code, "body": body}


def publish_holds(week_num, title, stats_line, raw_installment, desk, dry_run, preview_mode, *, _g, date_str=None):
    """The publish-path holds at the one point every writer passes: ``(held, preview, craft)``.

    Story door (#4538, fail-closed): the ONE shared reader-surface check -- no cycle/reset/attempt count in the title,
    the stat line or the body, no off-record specifics. The desk's writers already rewrite against it; this holds the
    week (``held`` is the handler's response) when a rewrite did not clear it, or when the writer was not the desk.
    Craft (#4545, owner ruling "b" 2026-10-17 -- hold on preview only): a desk installment that still carries a
    story_craft finding after its corrective rewrites is never auto-published and never writes a reader-facing marker.
    ``preview`` is forced true, so the week is stored as a draft and the preview email lists ``craft``; the draft row
    carries ``publish_hold = craft_hold`` (approval metadata), which the 48 h sweep refuses, so only the owner's approve
    click publishes it. A week with no residual craft finding returns ``(None, preview_mode, [])`` -- as on main.
    Legacy door (#6155): a draft the desk did not write (``desk`` is None and ``date_str`` names its week) runs the desk's
    quote and ledger checks (``story_pipeline.legacy_audit``); ``craft`` is then that never-empty hold list, ``preview``
    is forced true, and the handler stores the list on the row as the blocking audit the approve path reads."""
    from content import story_checks

    logger = _g["logger"]
    door = story_checks.reader_surface(f"{title}\n{stats_line}\n{raw_installment}")
    craft = list((desk or {}).get("craft_findings") or [])
    if desk is None and date_str and not door:
        from content import story_pipeline

        craft = story_pipeline.legacy_audit(_g["table"], date_str, f'"{title}"\n\n{raw_installment}')
        logger.warning(f"[legacy-door] week {week_num} held for the owner (#6155) — {craft}")
    if door:
        logger.error(f"[story-door] BLOCKED chronicle week {week_num} — {door}")
        display = (
            f"Week {week_num}'s installment was generated but withheld before publishing — it didn't clear "
            "the platform's automatic check on what the series puts on the record. No content was published "
            "or stored for this week."
        )
        body = json.dumps({"status": "story_door_hold", "week": week_num, "findings": door})
        return held_week(week_num, "story_door_hold", display, body, status_code=200, dry_run=dry_run, _g=_g), preview_mode, craft
    if craft:
        logger.warning(f"[craft] week {week_num} routed to the preview (owner approval; never auto-published) — {craft}")
    return None, bool(preview_mode or craft), craft


def _is_legacy_hold(craft) -> bool:
    """True when ``craft`` is the legacy door's hold list (#6155), whose first item is story_pipeline.LEGACY_NOTE."""
    from content import story_pipeline

    items = list(craft or [])
    return bool(items) and items[0] == story_pipeline.LEGACY_NOTE


def _is_legacy_checked(craft) -> bool:
    """True when ``craft`` is the legacy door's record with the desk's full post gate run on it (#6178, switch on)."""
    from content import autopublish_audit

    items = list(craft or [])
    return bool(items) and items[0] == autopublish_audit.LEGACY_CHECKED_NOTE


def attach_legacy_audit(date_str, findings, *, _g):
    """#6155: the legacy door's findings ride on the draft row as the audit the approve path reads
    (``desk_findings_json`` post half), with ``publish_hold = legacy_hold``. No desk budget, episode or ledger is
    written: the desk did not write the week.

    #6178: with the eligibility switch on, the record opens with ``LEGACY_CHECKED_NOTE`` (information, not blocking) and
    carries the desk's full post-gate findings; its ``craft:``/``repeat:`` notes also ride as ``desk_craft_json``, the
    residual the owner's click answers — exactly as on a desk row. Any other record opens with the blocking
    ``LEGACY_NOTE``: the hold is never an empty (passing) record."""
    from content import autopublish_audit, story_pipeline

    findings = list(findings or [])
    if story_pipeline.LEGACY_NOTE not in findings and not _is_legacy_checked(findings):
        findings.insert(0, story_pipeline.LEGACY_NOTE)
    craft = [f for f in findings if autopublish_audit.is_style_finding(f)] if _is_legacy_checked(findings) else []
    try:
        _g["table"].update_item(
            Key={"pk": f"USER#{_g['USER_ID']}#SOURCE#chronicle", "sk": f"DATE#{date_str}"},
            UpdateExpression="SET desk_findings_json = :f, desk_craft_json = :c, publish_hold = :h, #p = if_not_exists(#p, :ph)",
            ExpressionAttributeNames={"#p": "phase"},
            ExpressionAttributeValues={
                ":f": json.dumps({"post": list(findings), "episode": []}, default=str),
                ":c": json.dumps(craft, default=str),
                ":h": story_pipeline.LEGACY_HOLD,
                ":ph": "experiment",
            },
        )
    except Exception as e:  # noqa: BLE001 — the row without a record is still blocked ("no audit on record")
        _g["logger"].error(f"[#6155] could not attach the legacy audit to {date_str}: {e}")


def dry_run_response(week_num, date_str, title, stats_line, raw_markdown, conf_level, has_board, share_kit, recap, preview_mode, *, _g):
    """#2221: the {"dry_run": true} rehearsal's report.

    The handler reaches this instead of the store/publish branches, so nothing was
    written, published or mailed. Report what WOULD have happened so the run is
    inspectable without touching a reader, a mailbox or a stored row.
    """
    logger = _g["logger"]
    words = len(raw_markdown.split())
    logger.info(f"[dry_run] Week {week_num} built ({words} words) — nothing stored, published or mailed")
    return {
        "statusCode": 200,
        "body": json.dumps(
            {
                "status": "dry_run",
                "week": week_num,
                "date": date_str,
                "title": title,
                "stats_line": stats_line,
                "words": words,
                "confidence_level": conf_level,
                "has_board_interview": has_board,
                "share_kit": bool(share_kit),
                "recap_beats": len((recap or {}).get("recent_beats", [])),
                "would_have": "stored a draft + mailed the preview" if preview_mode else "published + mailed the installment",
            }
        ),
    }


def _send_preview_email(
    title, week_num, date_str, approval_token, email_html, kit_block="", desk_fallback="", craft=(), revision=None, *, _g
):
    """Send preview email to RECIPIENT with Approve / Request Changes links.

    The approve link goes to APPROVE_LAMBDA_URL with ?date=, token=, action=approve.
    The request_changes link uses action=request_changes.

    #405: `kit_block` is the copy-paste share-kit HTML — surfaced right in this approval
    email so posting is a 60-second paste (or ignored). It's injected before </body>.

    #4914: `desk_fallback` is the Story Desk's error when it failed and the legacy writer wrote this draft. The
    subject then says so ("LEGACY WRITER") and the banner quotes the desk's findings, so a fallback draft is never
    approved as if the desk had written it. (The held-week path publishes no email, so the subject is the carrier.)

    #4545 (owner ruling "b"): `craft` is story_craft's residual verdict on the final desk texts. The banner lists every
    finding and the subject says CRAFT HOLD: the 48 h sweep will not publish this draft, only the approve link does.

    Owner ruling 2026-11-06: `revision` is the stored row's revision id (content.chronicle_revision). Both links carry it
    and chronicle-approve refuses a link whose id no longer matches the row, so a link approves only the text it showed.
    The preview is sent only after the draft row (and its desk artifacts) are stored, so by default the id is read from
    the row as stored; a failed read gives "" — a link the approve path refuses, never one that approves unseen text.
    """
    if revision is None:
        from content import chronicle_revision

        _row = existing_installment(date_str, _g=_g)
        revision = chronicle_revision.revision_id(_row) if _row else ""
    APPROVE_LAMBDA_URL = _g["APPROVE_LAMBDA_URL"]
    ses = _g["ses"]
    SENDER = _g["SENDER"]
    RECIPIENT = _g["RECIPIENT"]
    logger = _g["logger"]
    if not APPROVE_LAMBDA_URL:
        logger.warning("FEAT-12: APPROVE_LAMBDA_URL not set — preview email links will be dead")

    base_url = APPROVE_LAMBDA_URL.rstrip("/")
    approve_url = f"{base_url}?date={date_str}&token={approval_token}&action=approve&rev={revision}"
    changes_url = f"{base_url}?date={date_str}&token={approval_token}&action=request_changes&rev={revision}"

    fallback_html = ""
    if desk_fallback:
        import html as _html

        fallback_html = (
            '<p style="margin:0 0 16px;font-size:13px;color:#fca5a5;">The Story Desk failed this week, so this draft was written by the '
            f"LEGACY writer without the desk's scoreboard or craft gates. Desk findings: {_html.escape(str(desk_fallback)[:600])}</p>"
        )
    craft_html = ""
    if craft:
        import html as _html

        items = "".join(f"<li>{_html.escape(str(f)[:300])}</li>" for f in list(craft)[:20])
        lead = (
            "LEGACY HOLD (#6155): the legacy writer drafted this week; the desk's quote and ledger checks ran on it and the "
            "audit holds it. The approve link will refuse it until the items below are resolved."
            if _is_legacy_hold(craft)
            else (
                "LEGACY WRITER (#6178): the legacy writer drafted this week and the desk's source, privacy, quote, fact and "
                "craft checks ran on it. It publishes only on your approve click, and the link refuses it while any item below "
                "other than a craft note remains."
                if _is_legacy_checked(craft)
                else "CRAFT HOLD (#4545): the craft gate still found these after the rewrites, so this week will NOT publish "
                "itself after 48 h. Approve to publish it as is."
            )
        )
        craft_html = (
            f'<p style="margin:0 0 6px;font-size:13px;color:#fcd34d;">{lead}</p>'
            f'<ul style="margin:0 0 16px;font-size:13px;color:#fcd34d;">{items}</ul>'
        )
    preview_banner = f"""
<div style="background:#1a1a1a;color:#fff;padding:20px 32px;font-family:-apple-system,sans-serif;margin-bottom:0;border-bottom:3px solid #f59e0b;">
  <p style="margin:0 0 6px;font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#f59e0b;">PREVIEW — Not yet published</p>
  <p style="margin:0 0 16px;font-size:14px;color:#ccc;">Week {week_num}: &ldquo;{title}&rdquo; is ready for review.</p>
  {fallback_html}
  {craft_html}
  <a href="{approve_url}"
     style="display:inline-block;background:#16a34a;color:#fff;padding:12px 28px;border-radius:6px;text-decoration:none;font-size:14px;font-weight:600;margin-right:12px;">
    ✓ Approve &amp; Publish
  </a>
  <a href="{changes_url}"
     style="display:inline-block;background:#dc2626;color:#fff;padding:12px 28px;border-radius:6px;text-decoration:none;font-size:14px;font-weight:600;">
    ✗ Request Changes
  </a>
</div>
"""
    # Inject the preview banner at the top of the email body
    preview_email = email_html.replace("<body>", "<body>" + preview_banner, 1)
    if "<body>" not in email_html:
        preview_email = preview_banner + email_html
    # #405: surface the share kit near the end of the email (after the read).
    if kit_block:
        if "</body>" in preview_email:
            preview_email = preview_email.replace("</body>", kit_block + "</body>", 1)
        else:
            preview_email = preview_email + kit_block

    tag = (
        "[PREVIEW · LEGACY WRITER — desk failed]"
        if desk_fallback
        else (
            "[PREVIEW · LEGACY HOLD]"
            if _is_legacy_hold(craft)
            else ("[PREVIEW · LEGACY WRITER]" if _is_legacy_checked(craft) else ("[PREVIEW · CRAFT HOLD]" if craft else "[PREVIEW]"))
        )
    )
    subject = f'{tag} The Measured Life — Week {week_num}: "{title}"'
    try:
        ses.send_email(
            FromEmailAddress=SENDER,
            Destination={"ToAddresses": [RECIPIENT]},
            Content={
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Html": {"Data": preview_email, "Charset": "UTF-8"}},
                }
            },
        )
        logger.info(f"FEAT-12: Preview email sent for Week {week_num}")
    except Exception as e:
        logger.error(f"FEAT-12: Failed to send preview email: {e}")
        raise


# ── #2669: the generation cache — a timeout must not cost a second generation ──
# The 2026-08-05 issue was generated THREE times: the full model pipeline (Elena
# + the ADR-104 corrective pass + Margaret + presence-ack) completed inside the
# 120s timeout each time, the function died in the persist/render tail, and the
# retry started from zero. The cache row persists the FINAL gated text the moment
# the model pipeline completes, so a retry reuses it and pays $0 in Bedrock.
# Deliberately NOT an installment row: it carries no approval_token, no HTML, no
# status — it is a crash-recovery artifact with a TTL, invisible to the reader
# path and to the #2254 idempotency gate (which protects draft/published rows).

RAW_CACHE_TTL_DAYS = 7


def read_raw_cache(date_str, *, _g):
    """The cached final text for this week, or None. Never raises."""
    table = _g["table"]
    logger = _g["logger"]
    USER_ID = _g["USER_ID"]
    try:
        resp = table.get_item(Key={"pk": f"USER#{USER_ID}#SOURCE#chronicle", "sk": f"RAWCACHE#{date_str}"})
        item = resp.get("Item")
        if item and item.get("raw_text"):
            logger.info(f"[#2669] generation cache HIT for {date_str} (generated {item.get('generated_at')}) — no Bedrock spend")
            return str(item["raw_text"])
    except Exception as e:  # noqa: BLE001 — a cache read must never kill the run
        logger.warning(f"[#2669] generation cache read failed (non-fatal): {e}")
    return None


def write_raw_cache(date_str, week_num, raw_text, *, _g):
    """Persist the final gated generation. Failure is loud but non-fatal."""
    table = _g["table"]
    logger = _g["logger"]
    USER_ID = _g["USER_ID"]
    try:
        from experiment.phase_taxonomy import experiment_stamp_for

        now = datetime.now(timezone.utc)
        pk, sk = f"USER#{USER_ID}#SOURCE#chronicle", f"RAWCACHE#{date_str}"
        table.put_item(
            Item={
                "pk": pk,
                "sk": sk,
                "source": "chronicle",
                "week_number": week_num,
                "raw_text": raw_text,
                "generated_at": now.isoformat(),
                # TTL: crash-recovery artifact only — expires on its own.
                "ttl": int(now.timestamp()) + RAW_CACHE_TTL_DAYS * 86400,
                **experiment_stamp_for(pk, sk),  # #3599/#6591: the class-gated write-time stamp
            }
        )
        logger.info(f"[#2669] generation cached for {date_str} — a retry now reuses this text instead of regenerating")
    except Exception as e:  # noqa: BLE001
        logger.error(f"[#2669] generation cache write FAILED — a timeout retry will regenerate: {e}")


# ── #2669 size-ceiling extraction: two facade helpers, verbatim behavior ───────


def record_email_send(table, lambda_name, *, _g):
    """Write a completion record so the status page can track last send."""
    import time as _time

    USER_ID = _g["USER_ID"]
    logger = _g["logger"]
    today = pacific_today()
    try:
        table.put_item(
            Item={
                # #2221: derive the user from USER_ID like every other write in this
                # Lambda (the hard-coded 'matthew' bug class).
                "pk": f"USER#{USER_ID}#SOURCE#email_log#{lambda_name}",
                "sk": f"DATE#{today}",
                "sent_at": datetime.now(timezone.utc).isoformat(),
                "status": "success",
                "ttl": int(_time.time()) + 86400 * 90,
            }
        )
    except Exception as e:
        logger.info(f"[status-tracking] Non-fatal write failure: {e}")


def existing_installment(date_str, *, _g):
    """#2254: the already-stored installment for `date_str`, or None.

    Fail-OPEN by design: if the read fails we return None and the run proceeds —
    a DDB blip must not stop the week from being written; store_installment's
    conditional put is the fail-CLOSED backstop against clobbering.
    """
    table = _g["table"]
    USER_ID = _g["USER_ID"]
    logger = _g["logger"]
    if not date_str:
        return None
    try:
        resp = table.get_item(Key={"pk": f"USER#{USER_ID}#SOURCE#chronicle", "sk": f"DATE#{date_str}"})
        return resp.get("Item") or None
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[#2254] idempotency read failed (proceeding, conditional put still guards): {e}")
        return None
