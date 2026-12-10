"""public_brief_qa.py — the dead-man for the weekly public-safe coaching brief (owner approval 2026-11-12).

WHAT IT GUARDS. ``coach-history-summarizer`` runs ``{"mode": "public_brief"}`` every Monday at 09:00 Pacific
(config/schedules.json ``coach-history-summarizer#PublicBrief``). ``coach.public_brief.run`` never raises, so a run that
writes nothing (every coach held, a crash caught inside, a schedule that never fired) is silent to every error alarm.
The Lambda door (``public_brief.handle_event``) stamps ``COACH#public_brief / RUN#<cycle>`` with each coach's outcome on
every scheduled run; this check reads it on the nightly qa-smoke run (11:30 PT, so the Monday run is judged the same
day) and reds the ``qa-smoke-failures`` alarm.

THE VERDICT, for the newest DUE cycle (its Monday at 09:00 PT + ``GRACE_MINUTES``; never before ``FIRST_CYCLE``):
  * FAIL — no stamp (the run never happened or died before stamping); the run itself refused or errored; any brief
    coach (``public_brief.brief_coaches()``, the registry — guard the set) with no outcome, an ``error``, a ``refused``
    or a ``held`` for any reason other than its required inputs being absent; or an outcome of ``written``/``exists``
    with no ``PUBLIC_BRIEF#<cycle>`` row behind it.
  * WARN — the budget paused the run (a sanctioned tier state, ADR-125, but a missed week is never backfilled), or a
    coach was held because its required inputs were absent (e.g. no glucose readings) or stale (``inputs_stale``: no
    reading in the coach's freshness window, e.g. no MacroFactor export since mid-week), or had too few readings.
  * OK — every brief coach has its brief row for the cycle.
The stamp persists for the week, so a FAIL stays red until a re-run (``{"mode": "public_brief", "coach_ids": [...]}``)
writes the missing briefs and merges its outcomes into the stamp. A dry run never stamps and is never judged.

CONTENT_TRUTH, not DEPLOY_HEALTH: a weekly cron artifact is not evidence about the deploy in flight.
"""

from __future__ import annotations

from datetime import timedelta

# config/schedules.json coach-history-summarizer#PublicBrief: cron(0 9 ? * MON *) on the Pacific wall clock
# (tests/test_public_brief_deadman.py pins this hour against the schedule row).
DUE_HOUR_PT = 9
GRACE_MINUTES = 60  # the run makes one Haiku call per coach inside a 600 s Lambda ceiling; an hour is ample

SANCTIONED_WARN = ("insufficient_data",)  # statuses that are honest but publish nothing for the coach


def due_cycle(now_pt) -> str:
    """The newest cycle whose Monday run window has closed (a Pacific-aware datetime in, a cycle id out)."""
    from common import public_brief_policy as POL

    cycle = POL.cycle_of(now_pt.date())
    monday = now_pt.replace(hour=DUE_HOUR_PT, minute=0, second=0, microsecond=0) - timedelta(days=now_pt.weekday())
    if now_pt < monday + timedelta(minutes=GRACE_MINUTES):
        cycle = POL.cycle_of(now_pt.date() - timedelta(days=7))
    return cycle


def check_public_brief_liveness(table, check_cls, partition, pt_now, *, coaches=None):
    from coach import public_brief as PB
    from common import public_brief_policy as POL

    c = check_cls("public_brief:cycle_liveness", "Data Freshness", partition)
    cycle = due_cycle(pt_now())
    if cycle < POL.FIRST_CYCLE:
        c.ok(f"public brief pending: the first cycle is {POL.FIRST_CYCLE}; none is due yet")
        return [c]
    expected = list(coaches) if coaches is not None else PB.brief_coaches(absent=PB.absent_brief_coaches(table))  # #6564
    try:
        stamp = table.get_item(Key={"pk": PB.RUN_PK, "sk": PB.run_sk(cycle)}).get("Item")
    except Exception as exc:  # noqa: BLE001
        c.fail(f"public brief run stamp - DDB error: {exc}")
        return [c]
    if not stamp:
        c.fail(
            f"public brief cycle {cycle}: no run stamp after Monday {DUE_HOUR_PT}:00 PT + {GRACE_MINUTES} min - the scheduled "
            'run never fired or died before stamping (coach-history-summarizer logs; re-run with {"mode": "public_brief"})'
        )
        return [c]
    status = str(stamp.get("status") or "")
    if status == "paused":
        c.warn(f"public brief cycle {cycle}: the budget paused the run ({stamp.get('feature') or 'coach_narrative'}); no brief this week")
        return [c]
    if status != "ok":
        c.fail(f"public brief cycle {cycle}: the run ended '{status}' ({stamp.get('reason') or stamp.get('error') or 'no reason'})")
        return [c]
    results = stamp.get("results") or {}
    bad, warn, written = [], [], []
    for cid in expected:
        r = results.get(cid) or {}
        st, why = str(r.get("status") or "no outcome"), str(r.get("reason") or "")
        if st in ("written", "exists"):
            try:
                row = table.get_item(Key={"pk": f"COACH#{cid}", "sk": POL.brief_sk(cycle)}).get("Item")
            except Exception as exc:  # noqa: BLE001
                bad.append(f"{cid}=brief row unreadable ({exc})")
                continue
            (written if row else bad).append(cid if row else f"{cid}={st} but no brief row")
        elif st == "held" and why == PB.HELD_FOR_INPUTS:
            warn.append(f"{cid}=held, required inputs absent: {', '.join(r.get('missing') or []) or 'unnamed'}")
        elif st == "held" and why == PB.HELD_STALE:
            stale = ", ".join(r.get("stale") or []) or "unnamed"
            warn.append(f"{cid}=held, inputs stale ({stale}: no reading on or after {r.get('fresh_from') or 'the floor'})")
        elif st in SANCTIONED_WARN:
            warn.append(f"{cid}={st}")
        else:
            bad.append(f"{cid}={st}" + (f" ({why})" if why else ""))
    if bad:
        c.fail(f"public brief cycle {cycle}: {len(bad)} of {len(expected)} coach(es) not briefed: " + "; ".join(bad))
    elif warn:
        c.warn(f"public brief cycle {cycle}: {len(written)} of {len(expected)} briefed; " + "; ".join(warn))
    else:
        c.ok(f"public brief cycle {cycle}: all {len(written)} coach(es) briefed")
    return [c]


# ── #6156: the platform's forecast rule rides the same Monday run ───────────────────────────────────
def check_public_forecast_liveness(table, check_cls, partition, pt_now, *, live=None):
    """The forecast stream's dead-man. Committed off (``public_forecast_policy.STREAM_LIVE``): nothing is due, OK.
    Live: the cycle's ``RUN#`` stamp must exist after the Monday deadline (FAIL when absent, errored, or a picked rule
    has no outcome, an unsanctioned hold, or a ``written``/``exists`` with no row behind it); the runtime kill switch
    being off, or a rule held for thin/stale public inputs, is a WARN."""
    from coach import public_forecast as F
    from common import public_forecast_policy as FP

    c = check_cls("public_forecast:cycle_liveness", "Data Freshness", partition)
    if not (FP.STREAM_LIVE if live is None else live):
        c.ok("public forecast stream is off by commit (STREAM_LIVE = False); no forecast is due")
        return [c]
    cycle = due_cycle(pt_now())
    try:
        stamp = table.get_item(Key={"pk": FP.FORECAST_PK, "sk": FP.run_sk(cycle)}).get("Item")
    except Exception as exc:  # noqa: BLE001
        c.fail(f"public forecast run stamp - DDB error: {exc}")
        return [c]
    if not stamp:
        c.fail(f"public forecast cycle {cycle}: no run stamp after Monday {DUE_HOUR_PT}:00 PT + {GRACE_MINUTES} min")
        return [c]
    status = str(stamp.get("status") or "")
    if status == "off":
        c.warn(f"public forecast cycle {cycle}: off ({stamp.get('reason') or 'no reason'}) - no forecast this week")
        return [c]
    if status != "ok":
        c.fail(f"public forecast cycle {cycle}: the run ended '{status}' ({stamp.get('reason') or stamp.get('error') or 'no reason'})")
        return [c]
    results, bad, warn = stamp.get("results") or {}, [], []
    for rule_id in F.picks(cycle):
        r = results.get(rule_id) or {}
        st, why = str(r.get("status") or "no outcome"), str(r.get("reason") or "")
        if st in F.SANCTIONED:
            sk = FP.SK_PREFIX + str(r.get("prediction_id") or "")
            try:
                ok = bool(table.get_item(Key={"pk": FP.FORECAST_PK, "sk": sk}).get("Item"))
            except Exception as exc:  # noqa: BLE001
                bad.append(f"{rule_id}=row unreadable ({exc})")
                continue
            if not ok:
                bad.append(f"{rule_id}={st} but no forecast row")
        elif st == "held" and why in F.SANCTIONED_HOLDS:
            warn.append(f"{rule_id}=held ({why})")
        else:
            bad.append(f"{rule_id}={st}" + (f" ({why})" if why else ""))
    if bad:
        c.fail(f"public forecast cycle {cycle}: " + "; ".join(bad))
    elif warn:
        c.warn(f"public forecast cycle {cycle}: " + "; ".join(warn))
    else:
        c.ok(f"public forecast cycle {cycle}: {len(F.picks(cycle))} forecast(s) filed")
    return [c]


# ── #6408: the weekly structured prediction round (method 2) rides Monday too ─────────────────────────
# The dead-man for the weekly structured prediction round (method 2, #6408).
#
# WHAT IT GUARDS. ``coach-history-summarizer`` runs ``{"mode": "structured_round"}`` every Monday at 09:30 Pacific
# (config/schedules.json ``coach-history-summarizer#StructuredRound``). ``structured_round.run`` never raises, so a round
# that files nothing is silent to every error alarm. The door (``coach.structured_round_door``) stamps
# ``RUN#<day>`` in the method's partition on every scheduled run; this check reads it on the nightly qa-smoke run
# (11:30 PT, so the Monday round is judged the same day) and reds the ``qa-smoke-failures`` alarm.
#
# THE VERDICT, for the newest DUE Monday (09:30 PT + ``ROUND_GRACE_MINUTES``; never before ``FIRST_ROUND_DAY``):
#   * OK — the committed switch is off (nothing is due), or the round is filed: a ``filed``/``exists`` stamp with a
#     ``ROUND#<day>`` row of status ``filed`` behind it;
#   * WARN — a sanctioned miss, recorded honestly and never filed later: the runtime switch was off, the budget's hard
#     stop or the monthly allowance refused the round (``missed``), or no question could be asked (``held``);
#   * FAIL — no stamp (the run never fired or died before stamping), a stamp of ``filed``/``exists`` with no filed
#     round row, two invalid replies (``not_filed``), a refusal, or an error.
# A missed round cannot be repaired (no round is filed late), so a FAIL is a report, not a to-do: it clears on the
# next Monday's round. CONTENT_TRUTH, not DEPLOY_HEALTH: a weekly cron artifact is not evidence about a deploy.


# config/schedules.json coach-history-summarizer#StructuredRound: cron(30 9 ? * MON *) on the Pacific wall clock
# (tests/test_structured_cutover_6408.py pins this against the schedule row).
ROUND_DUE_HOUR_PT = 9
ROUND_DUE_MINUTE_PT = 30
ROUND_GRACE_MINUTES = 60  # one model call (two at most) inside the summarizer's 600 s ceiling

ROUND_WARN_STATUSES = ("off", "missed", "held")
ROUND_FILED_STATUSES = ("filed", "exists")


def round_due_day(now_pt) -> str:
    """The newest Monday whose round window has closed (a Pacific-aware datetime in, a YYYY-MM-DD out)."""
    monday = (now_pt - timedelta(days=now_pt.weekday())).replace(
        hour=ROUND_DUE_HOUR_PT, minute=ROUND_DUE_MINUTE_PT, second=0, microsecond=0
    )
    if now_pt < monday + timedelta(minutes=ROUND_GRACE_MINUTES):
        monday -= timedelta(days=7)
    return monday.strftime("%Y-%m-%d")


def check_round_liveness(table, check_cls, partition, pt_now, *, live=None, first_day=None):
    from common import structured_prediction_policy as POL

    c = check_cls("structured_round:liveness", "Data Freshness", partition)
    if not (POL.ROUND_LIVE if live is None else live):
        c.ok("structured prediction round is off by commit (ROUND_LIVE = False); no round is due")
        return [c]
    first = POL.FIRST_ROUND_DAY if first_day is None else first_day
    day = round_due_day(pt_now())
    if not first or day < first:
        c.ok(f"structured prediction round pending: the first round day is {first or 'not committed'}; none is due yet")
        return [c]
    try:
        run = table.get_item(Key={"pk": POL.PARTITION_PK, "sk": POL.run_sk(day)}).get("Item")
    except Exception as exc:  # noqa: BLE001
        c.fail(f"structured round run stamp - DDB error: {type(exc).__name__}")
        return [c]
    if not run:
        c.fail(
            f"structured round {day}: no run stamp after Monday {ROUND_DUE_HOUR_PT}:{ROUND_DUE_MINUTE_PT:02d} PT + {ROUND_GRACE_MINUTES} min - "
            "the scheduled run never fired or died before stamping (coach-history-summarizer logs). A round is never filed late."
        )
        return [c]
    status, why = str(run.get("status") or ""), str(run.get("reason") or run.get("error") or "no reason")
    if status in ROUND_WARN_STATUSES:
        c.warn(f"structured round {day}: {status} ({why}) - recorded as a missed round; never filed later")
        return [c]
    if status not in ROUND_FILED_STATUSES:
        c.fail(f"structured round {day}: the run ended '{status}' ({why})")
        return [c]
    try:
        row = table.get_item(Key={"pk": POL.PARTITION_PK, "sk": POL.round_sk(day)}).get("Item") or {}
    except Exception as exc:  # noqa: BLE001
        c.fail(f"structured round {day}: round row unreadable ({type(exc).__name__})")
        return [c]
    if row.get("status") != "filed":
        c.fail(f"structured round {day}: run says {status} but the round row is {row.get('status') or 'absent'}")
        return [c]
    c.ok(f"structured round {day}: filed")
    return [c]


# ── the pre-run signal: MacroFactor's manual export, needed by the Monday brief ─────────────────────
#: MacroFactor arrives ONLY as a manual export landing in s3://<bucket>/uploads/macrofactor/ (the Dropbox poller or a
#: hand upload; ``ingestion.macrofactor_lambda`` writes the rows). Nothing else refreshes it, so a week without an
#: export holds the nutrition coach's brief (``inputs_stale`` / ``required_inputs_absent``) on Monday. This leg says so
#: from Saturday, while there is still time to upload one. Advisory: it WARNs, never FAILs.
EXPORT_WARN_DAYS = 3  # an export older than this from Saturday on is a WARN
EXPORT_SOURCE = "macrofactor"
UPLOAD_PREFIX = "uploads/macrofactor/"
LOOKBACK_DAYS = 21


def _watch_window(now_pt) -> bool:
    """Saturday, Sunday, and Monday until the run's deadline (09:00 PT + grace)."""
    if now_pt.weekday() in (5, 6):
        return True
    deadline = now_pt.replace(hour=DUE_HOUR_PT, minute=0, second=0, microsecond=0) + timedelta(minutes=GRACE_MINUTES)
    return now_pt.weekday() == 0 and now_pt < deadline


def _next_cycle(now_pt) -> str:
    """The cycle whose Monday run is next (today's, when it is Monday before the deadline)."""
    from common import public_brief_policy as POL

    if _watch_window(now_pt) and now_pt.weekday() == 0:
        return POL.cycle_of(now_pt.date())
    return POL.cycle_of(now_pt.date() + timedelta(days=7))


def _export_coaches(personas=None) -> list:
    """``(coach_id, fresh_within_days)`` for each brief coach with a required input read from MacroFactor — derived from
    the registry and the metric sources, never a hand list."""
    from coach import public_brief as PB
    from common import public_brief_policy as POL

    out = []
    for cid in PB.brief_coaches(personas):
        if any(EXPORT_SOURCE in (POL.metric_sources(m) or []) for m in PB.required_metrics(cid, personas)):
            out.append((cid, PB.fresh_within_days(cid, personas)))
    return out


def _export_rows(table, user_prefix, start, end):
    kwargs = {
        "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
        "ExpressionAttributeValues": {":pk": f"{user_prefix}{EXPORT_SOURCE}", ":s": "DATE#" + start, ":e": "DATE#" + end + "~"},
        "ProjectionExpression": "sk, #d, ingested_at, entries_count, food_log",
        "ExpressionAttributeNames": {"#d": "date"},
    }
    items = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def check_macrofactor_export_age(table, check_cls, partition, pt_now, *, user_prefix="USER#matthew#SOURCE#", bucket=None, personas=None):
    """MacroFactor export age, needed by the Monday brief: the newest upload (the rows' ``ingested_at``) and the newest
    LOGGED day (``coach.grading_quality.is_zero_entry_day``: a summary-only stub is not a logged day). From Saturday
    until Monday's run it WARNs when the export is older than ``EXPORT_WARN_DAYS``, or when the logged days end before
    the brief's freshness floor (so the coach would be held). Reports ages and days only — never an intake value."""
    from datetime import timezone

    from coach.grading_quality import is_zero_entry_day
    from common.pacific_time import parse_iso_utc

    c = check_cls("public_brief:macrofactor_export_age", "Data Freshness", partition)
    now_pt = pt_now()
    coaches = _export_coaches(personas)
    if not coaches:
        c.ok("no brief coach requires a MacroFactor input; the export is not watched")
        return [c]
    start = (now_pt.date() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    try:
        rows = _export_rows(table, user_prefix, start, now_pt.date().isoformat())
    except Exception as exc:  # noqa: BLE001
        c.warn(f"MacroFactor export age unreadable (DDB error: {exc}) - check {UPLOAD_PREFIX} by hand before Monday's brief")
        return [c]
    stamps = sorted(str(r.get("ingested_at")) for r in rows if r.get("ingested_at"))
    logged = sorted(str(r.get("date") or str(r.get("sk", ""))[5:15])[:10] for r in rows if not is_zero_entry_day(r))
    where = f"s3://{bucket}/{UPLOAD_PREFIX}" if bucket else UPLOAD_PREFIX
    cycle = _next_cycle(now_pt)
    names = ", ".join(cid for cid, _ in coaches)
    if not stamps:
        age_txt, age_days = f"no upload in the last {LOOKBACK_DAYS} days", None
    else:
        last = parse_iso_utc(stamps[-1])
        if last is None:
            age_txt, age_days = f"last upload stamp unreadable ({stamps[-1][:32]})", None
        else:
            age_days = (now_pt.astimezone(timezone.utc) - last).total_seconds() / 86400
            age_txt = f"export {age_days:.1f} d old (last upload {stamps[-1][:16]}Z)"
    through = logged[-1] if logged else None
    floors = [cycle_floor for cycle_floor in (_floor(cycle, d) for _cid, d in coaches) if cycle_floor]
    floor = max(floors) if floors else None
    head = f"MacroFactor {age_txt}, logged days through {through or 'none'}; needed by the {cycle} brief ({names})"
    if not _watch_window(now_pt):
        c.ok(head + " - watched from Saturday")
        return [c]
    problems = []
    if age_days is None or age_days > EXPORT_WARN_DAYS:
        problems.append(f"older than {EXPORT_WARN_DAYS} d")
    if floor and now_pt.weekday() != 5 and (through is None or through < floor):
        problems.append(f"no logged day on or after {floor}, so the coach would be held")
    if problems:
        c.warn(head + ": " + "; ".join(problems) + f" - upload a fresh MacroFactor export to {where} before Monday {DUE_HOUR_PT}:00 PT")
    else:
        c.ok(head)
    return [c]


def _floor(cycle, days):
    from coach import public_brief as PB

    return PB.fresh_floor(cycle, days) if days else None
