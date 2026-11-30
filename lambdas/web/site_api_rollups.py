"""lambdas/web/site_api_rollups.py — windowed rollup + comparison surface split out of
site_api_data.py (#1654): tools_baseline / platform_stats / changes_since /
observatory_week / cycle_compare / survival. Reads facade state via `_g`."""

from datetime import datetime, timedelta, timezone

from common import (
    activity_publication as _activity_publication,  # owner ruling 2026-11-03
    stats_core,  # #3549: the ONE sanctioned interval for a served proportion (ADR-105)
)
from common.digest_utils import filter_day_rows
from health.nutrition_logging import MIN_COMPLETE_DAYS_OF_7 as _MIN_FOOD_DAYS, complete_logs  # #6401: THE food-day definition

from web.site_api_common import (
    EXPERIMENT_BASELINE_WEIGHT_LBS,
    PLATFORM_STATS,
    PT,
    _error,
    _get_profile,
    _is_blocked_vice,
    _latest_item,
    _ok,
    logger,
)

# Owner ruling 2026-11-03: engagement runs, survival odds and the cycle tables are computed over
# PUBLIC sources only (common.activity_publication) — a journal entry must not end or extend a run.
_ENGAGEMENT_SOURCES = tuple(_activity_publication.public_sources(("withings", "macrofactor", "notion")))


_COLLAPSE_GAP = 4


_SURVIVAL_HORIZON = 30


def _alive_days(collapse_day, window):
    """Days a prior cycle is KNOWN to have stayed engaged: a collapsed cycle died ON
    collapse_day (it lived collapse_day - 1 full days); a censored cycle (re-anchored
    while still engaged) is known alive only for its own window. Mirrors
    story_attempts.js aliveDays — one definition on both sides of the wire."""
    if collapse_day:
        return max(0, collapse_day - 1)
    return window or 0


def survival_odds(priors, horizon=_SURVIVAL_HORIZON):
    """The odds-of-reaching-the-horizon block for /api/survival (#3549) — pure.

    `priors` is a list of (collapse_day | None, window_days) for every CLOSED cycle.
    Every number served here is reproducible from the per-cycle log by the `method`
    string served beside it (ADR-105), and no string carries a literal the payload's
    numeric fields do not also carry.

    THE DEFECT THIS REPLACES: `survivors = cd is None or cd > horizon` counted a
    cycle re-anchored on day 1 while still engaged as having reached day 30 — seven
    censored 1–7-day cycles became seven "survivors" and the page served "47% odds of
    day 30" over a record in which no cycle had ever been observed at day 30.

    THE RULE: a prior cycle counts as reaching the horizon ONLY if it is known to
    have stayed engaged through day `horizon` (alive days >= horizon). A censored
    cycle shorter than the horizon stays in n and never counts as a survivor, so
    the Laplace estimate (reached+1)/(n+2) can only UNDERSTATE the odds, never
    inflate them — and it is served only once at least one cycle has actually been
    observed at the horizon. Until then `p_reach_pct` is None: the formula's residue
    at reached=0 is 1/(n+2), which is the prior talking, not the record, so it is
    served as `p_reach_ceiling_pct` and named as such.

    Returns a dict of numeric fields plus the derived `method` / `confidence` strings.
    """
    n = len(priors)
    reached = sum(1 for cd, w in priors if _alive_days(cd, w) >= horizon)
    collapsed_before = sum(1 for cd, w in priors if cd is not None and _alive_days(cd, w) < horizon)
    censored_before = n - reached - collapsed_before
    longest_run = max((_alive_days(cd, w) for cd, w in priors), default=0)

    treatment = (
        f"A prior cycle counts as reaching day {horizon} only if it stayed engaged through day {horizon}; "
        f"a cycle re-anchored before day {horizon} while still engaged (censored) stays in n and never counts "
        "as a survivor, so the estimate can only understate the odds, never inflate them."
    )
    p_pct = None
    ci95 = None
    ceiling_pct = None
    if n == 0:
        method = f"No prior cycles yet — there is nothing to handicap. {treatment}"
    elif reached == 0:
        ceiling_pct = round(100 / (n + 2))
        method = (
            f"No odds served: 0 of {n} prior cycles has been observed at day {horizon} "
            f"(longest run {longest_run} days; {collapsed_before} collapsed before day {horizon}, "
            f"{censored_before} re-anchored before it while still engaged). "
            f"The Laplace formula (reached+1)/(n+2) would print (0+1)/({n}+2) = {ceiling_pct}%, and that number is "
            "the prior's residue, not evidence — so it is served as a ceiling, never as odds. " + treatment
        )
    else:
        p_pct = round((reached + 1) / (n + 2) * 100)
        wilson = stats_core.wilson_interval(reached, n)
        if wilson is not None:
            ci95 = [round(100 * wilson[0]), round(100 * wilson[1])]
        method = (
            f"Laplace-smoothed over {n} prior cycles: (reached+1)/(n+2) = ({reached}+1)/({n}+2) = {p_pct}%; "
            f"95% Wilson interval on {reached}/{n}. " + treatment
        )
    confidence = f"n={n} prior cycles · {reached} reached day {horizon} · a mirror, not a forecast"
    return {
        "p_reach_pct": p_pct,
        "p_reach_ci95_pct": ci95,
        "p_reach_ceiling_pct": ceiling_pct,
        "n_prior_cycles": n,
        "reached_horizon_n": reached,
        "collapsed_before_horizon_n": collapsed_before,
        "censored_before_horizon_n": censored_before,
        "longest_run_days": longest_run,
        "method": method,
        "confidence": confidence,
    }


def tools_baseline(*, _g) -> dict:
    """
    GET /api/tools_baseline
    Returns baseline (first week of experiment) and current values for the
    Tools page comparison badges: RHR, HRV, sleep quality, weight.
    Cache: 3600s — baseline is fixed, current shifts slowly.
    """
    # Facade state injected via `_g` (the delegator's globals()) — same module the test patched.
    EXPERIMENT_START = _g["EXPERIMENT_START"]
    _query_source = _g["_query_source"]
    today = datetime.now(PT).strftime("%Y-%m-%d")  # #2414: the reader's "today" is the Pacific day

    # Baseline: first 7 days of the experiment
    baseline_end = (datetime.strptime(EXPERIMENT_START, "%Y-%m-%d") + timedelta(days=7)).strftime("%Y-%m-%d")

    # Current: last 7 days
    # #4088: genesis DATE clamp — "current vs the experiment's first week" is this experiment's frame.
    d7 = max((datetime.now(PT) - timedelta(days=7)).strftime("%Y-%m-%d"), EXPERIMENT_START)

    baseline_whoop = _query_source("whoop", EXPERIMENT_START, baseline_end)
    current_whoop = _query_source("whoop", d7, today)

    def first_val(records, field):
        """First non-null value from sorted records."""
        for r in sorted(records, key=lambda x: x.get("sk", "")):
            if r.get(field) is not None:
                return round(float(r[field]), 1)
        return None

    def avg_val(records, field):
        """Average of non-null values."""
        vals = [float(r[field]) for r in records if r.get(field) is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    baseline = {
        "rhr_bpm": first_val(baseline_whoop, "resting_heart_rate"),
        "hrv_ms": first_val(baseline_whoop, "hrv"),
        "sleep_score": first_val(baseline_whoop, "sleep_quality_score"),
        "sleep_hours": first_val(baseline_whoop, "sleep_duration_hours"),
    }
    current = {
        "rhr_bpm": avg_val(current_whoop, "resting_heart_rate"),
        "hrv_ms": avg_val(current_whoop, "hrv"),
        "sleep_score": avg_val(current_whoop, "sleep_quality_score"),
        "sleep_hours": avg_val(current_whoop, "sleep_duration_hours"),
    }

    # Weight — baseline uses EXPERIMENT_BASELINE_WEIGHT_LBS (ADR-058: May 18 Withings reading)
    _p = _get_profile()
    baseline["weight_lbs"] = float(_p.get("journey_start_weight_lbs", EXPERIMENT_BASELINE_WEIGHT_LBS))

    latest_withings = _latest_item("withings", since=EXPERIMENT_START)  # #4088: genesis DATE clamp (vs the experiment baseline)
    current["weight_lbs"] = round(float(latest_withings["weight_lbs"])) if latest_withings and latest_withings.get("weight_lbs") else None

    return _ok(
        {
            "baseline": baseline,
            "baseline_date": EXPERIMENT_START,
            "current": current,
            "current_date": today,
        },
        cache_seconds=3600,
    )


# ── #5952: the public running cost = the last CLOSED month, read, never typed ──────────────
# `/api/platform_stats` served `monthly_cost: "~$100"` — a literal pinned to July 2026 under a
# comment that stated the rule ("the LAST CLOSED MONTH is the honest trailing run-rate") which
# the literal then broke for three months running: Cost Explorer billed 2026-08 $180.58,
# 2026-09 $137.15 and 2026-10 $218.99 while the cost page said ~$100. The rule was right; a
# hand-typed number cannot follow it. So the figure is now READ, at request time, from the
# governor's own running month-to-date total (LifePlatform/Budget::EstimatedMonthToDateSpend —
# the series /api/receipts already draws, under the read this role already holds): a closed
# month's total is that counter's highest reading inside the month.
#
# What the number is: the governor's buffered whole-bill estimate, not the invoice. Measured
# 2026-11-14 against Cost Explorer UnblendedCost it reads within ~2% (Aug 181.11 v 180.58,
# Sep 136.36 v 137.15, Oct 222.49 v 218.99), and the display rounds to $10, so the two agree
# on every closed month to date. A month whose last reading is not inside its final
# `_CLOSED_MONTH_TAIL_DAYS` is not a closed total (the governor stopped writing early) and is
# withheld rather than published short.
_CLOSED_MONTH_TAIL_DAYS = 2
_CLOSED_MONTH_ROUND_USD = 10


def _previous_month_bounds(now) -> tuple:
    """(start, end_exclusive) of the calendar month before `now`'s, as UTC midnights."""
    # utc-exempt(#2414): the AWS billing month is a UTC calendar month.
    this_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    prev_last_day = this_start - timedelta(days=1)
    return datetime(prev_last_day.year, prev_last_day.month, 1, tzinfo=timezone.utc), this_start


def last_closed_month_cost(cw, now):
    """The last closed calendar month's whole-platform bill, or None when there is no honest answer.

    Returns {"usd", "month", "display", "basis"} — `display` is the reader string ("~$220",
    rounded to the nearest $`_CLOSED_MONTH_ROUND_USD`), `usd` the unrounded reading it came
    from, `month` the YYYY-MM it describes. Never raises: any read failure is None, and None
    is published as a gap, never as a remembered figure.
    """
    start, end = _previous_month_bounds(now)
    try:
        r = cw.get_metric_statistics(
            Namespace="LifePlatform/Budget",
            MetricName="EstimatedMonthToDateSpend",
            StartTime=start,
            EndTime=end,
            Period=86400,
            Statistics=["Maximum"],
        )
    except Exception as e:  # noqa: BLE001 — a display figure, never a dependency of the page
        logger.warning(f"[platform_stats] last closed month cost unavailable: {e}")
        return None
    points = [
        (p["Timestamp"].astimezone(timezone.utc), float(p["Maximum"]))
        for p in (r or {}).get("Datapoints", [])
        if p.get("Maximum") is not None and p.get("Timestamp") is not None
    ]
    points = [(t, v) for t, v in points if start <= t < end]
    if not points:
        return None
    last_seen = max(t for t, _ in points)
    if last_seen < end - timedelta(days=_CLOSED_MONTH_TAIL_DAYS):
        return None
    usd = max(v for _, v in points)
    if usd <= 0:
        return None
    rounded = int(usd / _CLOSED_MONTH_ROUND_USD + 0.5) * _CLOSED_MONTH_ROUND_USD
    month = start.strftime("%Y-%m")
    return {
        "usd": round(usd, 2),
        "month": month,
        "display": f"~${rounded}",
        "basis": (
            f"The whole platform's bill for {start.strftime('%B %Y')}, the last closed month, read from "
            "the cost governor's running month-to-date total (AI and everything else), rounded to the "
            f"nearest ${_CLOSED_MONTH_ROUND_USD}. The governor's figure is a buffered estimate; the "
            "invoice can differ by a few dollars."
        ),
    }


# #5952: a closed month's bill never changes, so one read per month per warm container is
# enough. Keyed by the month it describes; a failed read is never memoised.
_CLOSED_MONTH_MEMO: dict = {}


def _monthly_cost_fields(at=None) -> dict:
    """The served running-cost fields, derived from the last closed month (#5952).

    `monthly_cost` is the reader string the cost page prints. When the governor's series
    cannot answer it is "" — the page's own ADR-104 path omits the figure and says the feed
    is not reporting — and NEVER the pinned PLATFORM_STATS literal: that literal is the stack
    manifest's copy, and a remembered number served as a live one is the defect this replaced.
    """
    import boto3

    # utc-exempt(#2414): the AWS billing month is a UTC calendar month, not the reader's Pacific day.
    at = at or datetime.now(timezone.utc)
    month = _previous_month_bounds(at)[0].strftime("%Y-%m")
    got = _CLOSED_MONTH_MEMO.get(month)
    if got is None:
        try:
            cw = boto3.client("cloudwatch", region_name="us-west-2")
        except Exception as e:  # noqa: BLE001 — display-only
            logger.warning(f"[platform_stats] cloudwatch client unavailable: {e}")
            cw = None
        got = last_closed_month_cost(cw, at) if cw is not None else None
        if got is not None:
            _CLOSED_MONTH_MEMO.clear()
            _CLOSED_MONTH_MEMO[month] = got
    if got is None:
        return {
            "monthly_cost": "",
            "monthly_cost_usd": None,
            "monthly_cost_month": None,
            "monthly_cost_basis": "The last closed month's bill could not be read from the cost governor just now.",
        }
    return {
        "monthly_cost": got["display"],
        "monthly_cost_usd": got["usd"],
        "monthly_cost_month": got["month"],
        "monthly_cost_basis": got["basis"],
    }


def platform_stats() -> dict:
    """GET /api/platform_stats — authoritative platform counts for all site pages."""
    return _ok({**PLATFORM_STATS, **_monthly_cost_fields()}, cache_seconds=3600)


def changes_since(qs: dict = None, *, _g) -> dict:
    """GET /api/changes-since?ts=EPOCH — Returns notable changes since timestamp."""
    # Facade state injected via `_g` (the delegator's globals()) — same module the test patched.
    _query_source = _g["_query_source"]
    qs = qs or {}
    ts_str = qs.get("ts", "")
    if not ts_str:
        return _error(400, "Missing ts parameter")

    try:
        since_ts = int(ts_str)
    except (ValueError, TypeError):
        return _error(400, "Invalid ts parameter")

    from datetime import datetime, timedelta, timezone

    # #2414: the window's date labels are reader-facing — render both ends in the
    # Pacific frame (the epoch instant itself is frame-free).
    #
    # fromtimestamp() must share the int()'s guard above, not sit outside it: an
    # in-range integer can still be out of range as an epoch (ts=99999999999999,
    # ts=-99999999999), which raises ValueError/OverflowError/OSError depending on
    # platform and returned an unauthenticated 502 rather than the 400 the ts=abc
    # path already returns.
    try:
        since_dt = datetime.fromtimestamp(since_ts, tz=timezone.utc).astimezone(PT)
    except (ValueError, OverflowError, OSError):
        return _error(400, "Invalid ts parameter")
    now = datetime.now(PT)
    days_ago = max(1, (now - since_dt).days)
    # Cap lookback to 30 days
    if days_ago > 30:
        since_dt = now - timedelta(days=30)
        days_ago = 30

    start_date = since_dt.strftime("%Y-%m-%d")
    end_date = now.strftime("%Y-%m-%d")

    # Fetch weight, HRV, sleep, character data
    deltas = {}
    try:
        whoop_items = _query_source("whoop", start_date, end_date)
        withings_items = _query_source("withings", start_date, end_date)

        # Weight delta
        weights = [
            float(i.get("weight_kg", 0)) * 2.20462 for i in withings_items if i.get("weight_kg") and float(i.get("weight_kg", 0)) > 0
        ]
        if len(weights) >= 2:
            spark = weights[-7:] if len(weights) > 7 else weights
            deltas["weight"] = {
                "from": round(weights[0], 1),
                "to": round(weights[-1], 1),
                "change": round(weights[-1] - weights[0], 1),
                "unit": "lbs",
                "sparkline": [round(w, 1) for w in spark],
            }

        # HRV delta
        hrvs = [float(i.get("hrv", 0)) for i in whoop_items if i.get("hrv") and float(i.get("hrv", 0)) > 0]
        if len(hrvs) >= 2:
            spark = hrvs[-7:] if len(hrvs) > 7 else hrvs
            trend = "climbing" if hrvs[-1] > hrvs[0] else "declining" if hrvs[-1] < hrvs[0] else "stable"
            deltas["hrv"] = {
                "from": round(hrvs[0]),
                "to": round(hrvs[-1]),
                "change": round(hrvs[-1] - hrvs[0]),
                "unit": "ms",
                "trend": trend,
                "sparkline": [round(h) for h in spark],
            }

        # Sleep delta
        sleeps = [
            float(i.get("sleep_duration_hours", 0))
            for i in whoop_items
            if i.get("sleep_duration_hours") and float(i.get("sleep_duration_hours", 0)) > 0
        ]
        if len(sleeps) >= 2:
            spark = sleeps[-7:] if len(sleeps) > 7 else sleeps
            trend = "improving" if sleeps[-1] > sleeps[0] else "declining"
            deltas["sleep"] = {
                "from": round(sleeps[0], 1),
                "to": round(sleeps[-1], 1),
                "change": round(sleeps[-1] - sleeps[0], 1),
                "unit": "hrs",
                "trend": trend,
                "sparkline": [round(s, 1) for s in spark],
            }
    except Exception as e:
        logger.warning(f"[changes-since] DynamoDB query failed: {e}")

    # Character delta
    try:
        char_items = _query_source("character_sheet", start_date, end_date)
        scores = [float(i.get("overall_score", 0)) for i in char_items if i.get("overall_score")]
        if len(scores) >= 2:
            deltas["character"] = {
                "from": round(scores[0]),
                "to": round(scores[-1]),
                "change": round(scores[-1] - scores[0]),
                "unit": "pts",
                "sparkline": [round(s) for s in (scores[-7:] if len(scores) > 7 else scores)],
            }
    except Exception:
        pass

    # Events (experiments completed, chronicles published)
    events_list = []
    try:
        exp_items = _query_source("experiments", start_date, end_date)
        for ev in exp_items:
            # #2240: the events feed publishes the experiment name as its title —
            # screen name AND id, matching the challenge-route pattern.
            if _is_blocked_vice(ev.get("name", "") or "") or _is_blocked_vice(ev.get("sk", "").replace("EXP#", "")):
                continue
            if ev.get("status") == "completed":
                events_list.append(
                    {
                        "type": "experiment_complete",
                        "title": ev.get("name", "Experiment"),
                        "link": "/experiments/",
                        "date": ev.get("sk", "").replace("DATE#", ""),
                    }
                )
    except Exception:
        pass

    return _ok(
        {
            "since": since_dt.isoformat(),
            "days_ago": days_ago,
            "deltas": deltas,
            "events": events_list[:5],
        },
        cache_seconds=300,
    )


def _mind_week(_query_source, start_date: str, end_date: str, ip: bool) -> tuple:
    """(summary, notable) for the mind domain's week.

    Owner ruling 2026-11-03: the week's journal entries and the journal's mood read are private
    activity, so while the journal source is not classified public this is the same empty shape every
    week and nothing is read."""
    if not _activity_publication.source_is_public("journal"):
        summary = {
            "primary": {"label": "Avg Mood", "value": None, "unit": "", "delta": 0, "delta_label": "", "trend": "flat", "sparkline": []},
            "highlight": {"label": "Journal", "value": "private", "detail": "not published"},
            "lowlight": {"label": "Energy", "value": "—", "detail": ""},
        }
        return summary, "The journal is private and is not summarised here."
    items = _query_source("journal", start_date, end_date, include_pilot=ip)
    moods = [float(i.get("mood_valence", 0)) for i in items if i.get("mood_valence") is not None]
    avg_mood = sum(moods) / len(moods) if moods else 0
    summary = {
        "primary": {
            "label": "Avg Mood",
            "value": round(avg_mood, 2),
            "unit": "",
            "delta": 0,
            "delta_label": "",
            "trend": "flat",
            "sparkline": [round(m, 2) for m in moods],
        },
        "highlight": {"label": "Journal Entries", "value": str(len(items)), "detail": "this week"},
        "lowlight": {"label": "Energy", "value": "—", "detail": ""},
    }
    return summary, f"{len(items)} journal entries this week"


def _food_highlight(avg_protein: float, n: int, enough: bool) -> dict:
    """The rollup's protein tile (#6401): a weekly mean is stated only "over N complete days", and only from the minimum."""
    if not enough:
        return {"label": "Avg Protein", "value": "not stated", "detail": f"a weekly average needs {_MIN_FOOD_DAYS} complete days"}
    return {"label": "Avg Protein", "value": f"{round(avg_protein)}g/day", "detail": f"over {n} complete days"}


def _food_notable(avg_protein: float, n: int, enough: bool) -> str:
    if not enough:
        return f"{n} complete day{'s' if n != 1 else ''} of food data this week; a weekly average needs {_MIN_FOOD_DAYS}"
    return f"Protein averaged {round(avg_protein)}g/day over {n} complete days this week"


def observatory_week(qs: dict = None, *, _g) -> dict:
    """GET /api/observatory_week?domain=sleep[&date=YYYY-MM-DD] — 7-day domain summary.

    With ?date= (Phase 4 historical window): the 7-day window AS OF that date — records
    served verbatim (gaps stay gaps, never interpolated), pilot/prior-cycle records
    included (history is explicitly cross-cycle, mirroring handle_character), a future
    date clamps to today, and the response caches a full day (the past is immutable).
    """
    # Facade state injected via `_g` (the delegator's globals()) — same module the test patched.
    EXPERIMENT_START = _g["EXPERIMENT_START"]
    _query_source = _g["_query_source"]
    pre_start_meta = _g["pre_start_meta"]
    qs = qs or {}
    domain = (qs.get("domain") or "sleep").lower().strip()
    # #2334 roster-copy waiver: a deliberate 6-domain SUBSET — rollups exist only
    # for these; labs/explorer have no rollup surface, so this must not track the roster.
    valid_domains = {"sleep", "glucose", "nutrition", "training", "mind", "physical"}
    if domain not in valid_domains:
        return _error(400, f"Invalid domain. Use: {', '.join(sorted(valid_domains))}")

    import re as _re

    date = (qs.get("date") or "").strip()
    if date and not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return _error(400, "date must be YYYY-MM-DD")
    ip = bool(date)  # ADR-058: include pilot/prior-cycle records only when time-travelling

    # #2392: anchor "today" in Pacific, like the cockpit. A UTC anchor stamped
    # tomorrow's as_of_date on the observatory every night 17:00–24:00 PT
    # (00:00–07:00 UTC), so the two doors disagreed what day it was. `datetime`
    # resolves at MODULE level (no in-function re-import) so tests can freeze it.
    now = datetime.now(PT)

    # PRE-START (#948, the #939 contract): with genesis staged in the FUTURE the 7-day
    # window inverts (start 2026-07-12 > end 2026-07-11) and every branch below emits
    # invented zero-comparisons against a week that doesn't exist (ADR-104). Honest
    # empty shape instead — null summary + the countdown fields — so the front-end's
    # existing "numbers aren't in yet" branches engage. Time-travel (?date=) still
    # serves real prior-cycle history. Inert (nothing changes) once genesis <= today.
    if not date:
        _pre = pre_start_meta()
        if _pre:
            return _ok(
                {
                    "domain": domain,
                    "period": None,
                    "summary": None,
                    "notable": None,
                    "last_updated": now.isoformat(),
                    "as_of_date": None,
                    "time_travel": False,
                    **_pre,
                },
                cache_seconds=900,
            )

    # Anchor the window to `date` (clamped to today so a future scrub shows the live week),
    # else to now. start/prev_* derive off the anchor — every domain branch below is unchanged.
    anchor = min(date, now.strftime("%Y-%m-%d")) if date else now.strftime("%Y-%m-%d")
    _anchor = datetime.strptime(anchor, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end_date = anchor
    start_date = max((_anchor - timedelta(days=7)).strftime("%Y-%m-%d"), EXPERIMENT_START)
    # #1977 (ADR-104): "last week" must be a real prior window INSIDE the cycle. The old
    # max(..., EXPERIMENT_START) clamp mapped a fully-pre-genesis prev window onto
    # [genesis, genesis] — inside the current week — so week 1 of every cycle compared
    # the week to itself ("declined 0.0h vs last week"). If the raw prev window ends
    # before genesis there IS no prior week: prev_* go None, the branches below skip
    # the prev query entirely, and the honest "no prior week yet" branch engages.
    # A partially-pre-genesis prev window still clamps its START to genesis (a real,
    # shorter prior window); whenever prev_end exists it is anchor-8d < start_date,
    # so the prev window can never intersect [start_date, end_date].
    _prev_end_raw = (_anchor - timedelta(days=8)).strftime("%Y-%m-%d")
    if _prev_end_raw < EXPERIMENT_START:
        prev_start = prev_end = None  # no completed prior day-range in this cycle
    else:
        prev_start = max((_anchor - timedelta(days=14)).strftime("%Y-%m-%d"), EXPERIMENT_START)
        prev_end = _prev_end_raw

    try:
        if domain == "sleep":
            items = _query_source("whoop", start_date, end_date, include_pilot=ip)
            prev_items = _query_source("whoop", prev_start, prev_end, include_pilot=ip) if prev_end else []

            durations = [float(i.get("sleep_duration_hours", 0)) for i in items if i.get("sleep_duration_hours")]
            prev_durations = [float(i.get("sleep_duration_hours", 0)) for i in prev_items if i.get("sleep_duration_hours")]
            avg_dur = sum(durations) / len(durations) if durations else 0
            prev_avg = sum(prev_durations) / len(prev_durations) if prev_durations else 0

            best: dict = max(items, key=lambda i: float(i.get("sleep_duration_hours", 0)), default={})
            worst: dict = min(items, key=lambda i: float(i.get("sleep_duration_hours", 99)), default={})

            eff_vals = [
                float(i.get("sleep_quality_score") or i.get("sleep_efficiency_pct") or 0)
                for i in items
                if i.get("sleep_quality_score") or i.get("sleep_efficiency_pct")
            ]
            best_eff = max(eff_vals) if eff_vals else None

            # ADR-104 (#948/#1977): a week-over-week claim needs BOTH weeks. In week 1
            # of a cycle there is no prior window (prev_items comes back [] above —
            # the window is never manufactured by clamping), so the delta goes null.
            # Trend follows the DISPLAYED (rounded) delta: a tie is 'flat', never 'down'.
            _has_wow = bool(durations and prev_durations)
            _delta = round(avg_dur - prev_avg, 1) if _has_wow else None
            summary = {
                "primary": {
                    "label": "Average Duration",
                    "value": round(avg_dur, 1) if durations else None,
                    "unit": "hrs",
                    "delta": _delta,
                    "delta_label": f"vs {round(prev_avg, 1)} last week" if _has_wow else "",
                    "trend": ("up" if _delta > 0 else "down" if _delta < 0 else "flat") if _has_wow else "flat",
                    "sparkline": [round(d, 1) for d in durations],
                },
                "highlight": {
                    "label": "Best Night",
                    "value": (
                        f"{best.get('sk', '').replace('DATE#', '')[5:]} · {round(float(best.get('sleep_duration_hours', 0)), 1)}h"
                        if best
                        else None
                    ),
                    "detail": f"Recovery {round(float(best.get('recovery_score', 0)))}%" if best else "",
                },
                "lowlight": {
                    "label": "Worst Night",
                    "value": (
                        f"{worst.get('sk', '').replace('DATE#', '')[5:]} · {round(float(worst.get('sleep_duration_hours', 0)), 1)}h"
                        if worst
                        else None
                    ),
                    "detail": "",
                },
                "best_efficiency": round(best_eff) if best_eff else None,
            }
            if _has_wow and _delta:
                notable = f"Avg sleep {'improved' if _delta > 0 else 'declined'} {abs(_delta)}h vs last week"
            elif _has_wow:
                notable = f"Avg sleep held steady at {round(avg_dur, 1)}h vs last week"
            elif durations:
                notable = f"Avg sleep {round(avg_dur, 1)}h this week (no completed prior week in this cycle to compare)"
            else:
                notable = "No sleep data in the window yet"

        elif domain == "nutrition":
            items = complete_logs(_query_source("macrofactor", start_date, end_date, include_pilot=ip))  # #6401: complete days only
            prev_items = complete_logs(_query_source("macrofactor", prev_start, prev_end, include_pilot=ip) if prev_end else [])

            cals = [
                float(i.get("total_calories_kcal") or i.get("calories") or 0)
                for i in items
                if i.get("total_calories_kcal") or i.get("calories")
            ]
            prev_cals = [
                float(i.get("total_calories_kcal") or i.get("calories") or 0)
                for i in prev_items
                if i.get("total_calories_kcal") or i.get("calories")
            ]
            avg_cal = sum(cals) / len(cals) if cals else 0
            prev_avg_cal = sum(prev_cals) / len(prev_cals) if prev_cals else 0
            proteins = [
                float(i.get("total_protein_g") or i.get("protein_g") or 0) for i in items if i.get("total_protein_g") or i.get("protein_g")
            ]
            avg_protein = sum(proteins) / len(proteins) if proteins else 0

            # Nutrition uploads at end of day, so today is structurally never logged yet.
            # Counting it in the denominator (the old "X/7") made perfect logging read as a
            # gap. Denominator = COMPLETE days in the window (through yesterday); today's
            # absence is expected, surfaced via current_day_pending — not a miss.
            try:
                _complete_days = max(1, (datetime.strptime(end_date, "%Y-%m-%d") - datetime.strptime(start_date, "%Y-%m-%d")).days)
            except Exception:
                _complete_days = 6
            # ADR-104 (#948/#1977): same week-over-week rule as sleep — no prior week in
            # the cycle, no comparison claim; a tied (rounded) delta is 'flat', not 'down'.
            _enough, _has_wow = len(cals) >= _MIN_FOOD_DAYS, min(len(cals), len(prev_cals)) >= _MIN_FOOD_DAYS  # #6401
            _delta = round(avg_cal - prev_avg_cal) if _has_wow else None
            summary = {
                "primary": {
                    "label": f"Avg calories over {len(cals)} complete days" if _enough else "Avg calories",
                    "value": round(avg_cal) if _enough else None,
                    "unit": "kcal",
                    "delta": _delta,
                    "delta_label": f"vs {round(prev_avg_cal)} over {len(prev_cals)} complete days last week" if _has_wow else "",
                    "trend": ("up" if _delta > 0 else "down" if _delta < 0 else "flat") if _has_wow else "flat",
                    "sparkline": [round(c) for c in cals],
                },
                "highlight": _food_highlight(avg_protein, len(proteins), _enough),
                "lowlight": {
                    "label": "Days logged",
                    "value": f"{len(cals)}/{_complete_days}",
                    "detail": "complete days · today uploads tonight",
                },
                "current_day_pending": True,
            }
            notable = _food_notable(avg_protein, len(cals), _enough)

        elif domain == "training":
            items = filter_day_rows(_query_source("whoop", start_date, end_date, include_pilot=ip))  # #3442: day strain only
            strains = [float(i.get("strain", 0)) for i in items if i.get("strain")]
            recoveries = [float(i.get("recovery_score", 0)) for i in items if i.get("recovery_score")]
            avg_strain = sum(strains) / len(strains) if strains else 0
            avg_recovery = sum(recoveries) / len(recoveries) if recoveries else 0

            summary = {
                "primary": {
                    "label": "Avg Strain",
                    "value": round(avg_strain, 1),
                    "unit": "",
                    "delta": 0,
                    "delta_label": "",
                    "trend": "flat",
                    "sparkline": [round(s, 1) for s in strains],
                },
                "highlight": {"label": "Avg Recovery", "value": f"{round(avg_recovery)}%", "detail": ""},
                "lowlight": {"label": "Active Days", "value": f"{len([s for s in strains if s > 5])}/7", "detail": ""},
            }
            notable = f"Average recovery {round(avg_recovery)}% this week"

        elif domain == "glucose":
            items = _query_source("apple_health", start_date, end_date, include_pilot=ip)
            tirs = [float(i.get("blood_glucose_time_in_range_pct", 0)) for i in items if i.get("blood_glucose_time_in_range_pct")]
            avg_tir = sum(tirs) / len(tirs) if tirs else 0
            avg_glucoses = [float(i.get("blood_glucose_avg", 0)) for i in items if i.get("blood_glucose_avg")]
            avg_glucose = sum(avg_glucoses) / len(avg_glucoses) if avg_glucoses else 0

            summary = {
                "primary": {
                    "label": "Avg TIR",
                    "value": round(avg_tir, 1),
                    "unit": "%",
                    "delta": 0,
                    "delta_label": "",
                    "trend": "flat",
                    "sparkline": [round(t, 1) for t in tirs],
                },
                "highlight": {
                    "label": "Best Day",
                    "value": f"{round(max(tirs))}% TIR" if tirs else "\u2014",
                    "detail": f"Avg glucose {round(avg_glucose)} mg/dL" if avg_glucose else "",
                },
                "lowlight": {"label": "Worst Day", "value": f"{round(min(tirs))}% TIR" if tirs else "\u2014", "detail": ""},
            }
            notable = f"Average time-in-range {round(avg_tir)}% this week"

        elif domain == "mind":
            summary, notable = _mind_week(_query_source, start_date, end_date, ip)

        elif domain == "physical":
            items = _query_source("withings", start_date, end_date, include_pilot=ip)
            weights = [float(i.get("weight_lbs", 0)) for i in items if i.get("weight_lbs")]
            if weights:
                start_w = weights[0]
                end_w = weights[-1]
                delta = round(end_w - start_w, 1)
                summary = {
                    "primary": {
                        "label": "Weight Change",
                        "value": round(end_w),
                        "unit": "lbs",
                        "delta": delta,
                        "delta_label": f"{delta:+.1f} lbs this week",
                        "trend": "down" if delta < 0 else "up" if delta > 0 else "flat",  # #1977: a tie is never a direction
                        "sparkline": [round(w) for w in weights],
                    },
                    "highlight": {"label": "Weigh-ins", "value": str(len(weights)), "detail": "this week"},
                    "lowlight": {"label": "Current", "value": f"{round(end_w)} lbs", "detail": ""},
                }
                notable = (
                    f"Weight {'dropped' if delta < 0 else 'gained'} {abs(delta)} lbs this week" if delta else "Weight held steady this week"
                )
            else:
                summary = {
                    "primary": {
                        "label": "Weight",
                        "value": None,
                        "unit": "lbs",
                        "delta": 0,
                        "delta_label": "",
                        "trend": "flat",
                        "sparkline": [],
                    },
                    "highlight": {"label": "Weigh-ins", "value": "0", "detail": "this week"},
                    "lowlight": {"label": "", "value": "", "detail": ""},
                }
                notable = "No weigh-ins recorded this week"

        else:
            return _error(400, "Unsupported domain")

        return _ok(
            {
                "domain": domain,
                "period": {"start": start_date, "end": end_date},
                "summary": summary,
                "notable": notable,
                "last_updated": now.isoformat(),
                "as_of_date": end_date,
                "time_travel": ip,
            },
            cache_seconds=86400 if ip else 900,  # the past is immutable
        )

    except Exception as e:
        logger.warning(f"[observatory_week] {domain} failed: {e}")
        return _error(503, f"Weekly {domain} data temporarily unavailable.")


def _engaged_dates(start: str, end: str, *, _g) -> set:
    # Facade state injected via `_g` (the delegator's globals()) — same module the test patched.
    _query_source = _g["_query_source"]
    days = set()
    for src in _ENGAGEMENT_SOURCES:
        for r in _query_source(src, start, end, include_pilot=True):
            days.add(str(r.get("sk", ""))[5:15])
    return days


def cycle_compare(*, _g) -> dict:
    """GET /api/cycle_compare — matched-window comparison across cycles.

    Window K = days elapsed in the CURRENT cycle (capped at 28), applied
    identically to every cycle so day-5 of cycle 3 is compared with day-5 of
    cycles 1 and 2 — never a 5-day run vs a 60-day run.
    """
    # Facade state injected via `_g` (the delegator's globals()) — same module the test patched.
    CYCLE_GENESES = _g["CYCLE_GENESES"]
    _query_source = _g["_query_source"]
    pre_start_meta = _g["pre_start_meta"]
    try:
        current = max(CYCLE_GENESES)

        # PRE-START (#948): the current cycle is staged but has 0 elapsed days — a
        # matched window of 0 days is not a comparison, and flooring it to 1 produced
        # the degenerate "the same first 1 days" pseudo-window. Say when the comparison
        # begins instead. Inert (normal path below) once genesis <= today.
        _pre = pre_start_meta()
        if _pre:
            return _ok(
                {
                    "window_days": 0,
                    "current_cycle": current,
                    "cycles": [],
                    "note": (
                        f"Cycle {current} begins {CYCLE_GENESES[current]}. The matched-window comparison "
                        "starts with Day 1 — no pseudo-window before then. Correlative, N=1."
                    ),
                    **_pre,
                },
                cache_seconds=3600,
            )

        today = datetime.now(PT).date()
        elapsed = (today - datetime.strptime(CYCLE_GENESES[current], "%Y-%m-%d").date()).days + 1
        window = max(1, min(elapsed, 28))

        cycles = []
        for n, genesis in sorted(CYCLE_GENESES.items()):
            g = datetime.strptime(genesis, "%Y-%m-%d").date()
            end = (g + timedelta(days=window - 1)).isoformat()
            wd = _query_source("withings", genesis, end, include_pilot=True)
            wh = _query_source("whoop", genesis, end, include_pilot=True)

            weights = [(r["sk"][5:], float(r["weight_lbs"])) for r in wd if r.get("weight_lbs")]
            weights.sort()
            rec = [float(r["recovery_score"]) for r in wh if r.get("recovery_score")]
            slp = [float(r["sleep_duration_hours"]) for r in wh if r.get("sleep_duration_hours")]

            cycles.append(
                {
                    "cycle": n,
                    "genesis": genesis,
                    "is_current": n == current,
                    "weight_start_lbs": round(weights[0][1], 1) if weights else None,
                    "weight_delta_lbs": round(weights[-1][1] - weights[0][1], 1) if len(weights) >= 2 else None,
                    "avg_recovery_pct": round(sum(rec) / len(rec), 1) if rec else None,
                    "avg_sleep_hours": round(sum(slp) / len(slp), 2) if slp else None,
                    # #2992: distinct DATES, not distinct SKs — whoop workout sub-rows
                    # (DATE#YYYY-MM-DD#WORKOUT#uuid) fall inside the between() range and
                    # inflated the count past the window (8 "days" in a 6-day cycle).
                    # Same [5:15] date-slice idiom as _engaged_dates above.
                    "days_with_data": len({str(r["sk"])[5:15] for r in wd} | {str(r["sk"])[5:15] for r in wh}),
                    # #2957: the live cycle's window is still filling. Without saying so,
                    # its column reads "Days with data: 7" beside "—" for start weight and
                    # avg recovery, and the reader-truth judge (correctly) called that a
                    # contradiction. It isn't one — "—" is PER-METRIC absence (no weigh-in
                    # in the window), not "no data" — but the surface has to carry the
                    # distinction rather than leave the reader to infer it.
                    "in_progress": n == current,
                    "days_elapsed": elapsed if n == current else window,
                }
            )

        return _ok(
            {
                "window_days": window,
                "current_cycle": current,
                "cycles": cycles,
                "note": (
                    # #948: "first 1 days" recurs on every genesis day of every cycle — pluralize.
                    f"Each cycle measured over its own first {window} day{'s' if window != 1 else ''} — matched windows, "
                    "never a short run vs a long one. Correlative, N=1. "
                    # #2957: name the two things a reader (and the reader-truth judge)
                    # otherwise has to guess — that the newest column is a cycle still
                    # running, and that a dash is one metric's absence, not the cycle's.
                    f"Cycle {current} is still running (day {elapsed} of its own window), so its column is a "
                    "partial read, not a closed result. A — means that metric has no reading inside the "
                    "window; it never means the cycle has no data."
                ),
            },
            cache_seconds=3600,
        )
    except Exception as e:
        logger.warning(f"[cycle_compare] failed: {e}")
        return _error(503, "Cycle comparison temporarily unavailable.")


def survival(*, _g) -> dict:
    """GET /api/survival — per-cycle engagement strips + a loudly-caveated
    probability that the current cycle reaches day 30."""
    # Facade state injected via `_g` (the delegator's globals()) — same module the test patched.
    CYCLE_GENESES = _g["CYCLE_GENESES"]
    try:
        today = datetime.now(PT).date()
        geneses = sorted(CYCLE_GENESES.items())
        cycles, priors = [], []
        for idx, (n, genesis) in enumerate(geneses):
            g = datetime.strptime(genesis, "%Y-%m-%d").date()
            next_g = datetime.strptime(geneses[idx + 1][1], "%Y-%m-%d").date() if idx + 1 < len(geneses) else None
            # #6224: no 70-day cap. Every closed cycle ended well short of it, so it only ever clipped the LIVE cycle —
            # /story/attempts/ read "live — day 70" and "still running (day 70)" from day 70 on (day 79 on 23 November).
            last = (next_g - timedelta(days=1)) if next_g else today
            window = (last - g).days + 1
            if window < 1:
                continue
            engaged = _engaged_dates(genesis, last.isoformat(), _g=_g)
            strip = [(g + timedelta(days=i)).isoformat() in engaged for i in range(window)]
            collapse_day = None
            for i in range(0, window - _COLLAPSE_GAP + 1):
                if not any(strip[i : i + _COLLAPSE_GAP]):
                    collapse_day = i + 1
                    break
            is_current = next_g is None
            ended_by_reset = next_g is not None and collapse_day is None
            cycles.append(
                {
                    "cycle": n,
                    "genesis": genesis,
                    "is_current": is_current,
                    "window_days": window,
                    "engaged_days": sum(strip),
                    "strip": "".join("█" if d else "·" for d in strip),
                    "collapse_day": collapse_day,
                    "censored": ended_by_reset,  # re-anchored while still engaged
                }
            )
            if not is_current:
                priors.append((collapse_day, window))

        # #3549: the odds block is pure and horizon-checked — see survival_odds.
        # (The old line here counted a cycle re-anchored on day 1 as a day-30
        # survivor and served "47%" over a record no cycle had reached.)
        odds = survival_odds(priors, _SURVIVAL_HORIZON)

        cur = next((c for c in cycles if c["is_current"]), None)
        cur_strip = str(cur["strip"]) if cur else ""
        silent_now = len(cur_strip) - len(cur_strip.rstrip("·")) if cur else 0

        # #2957/#2958: this same `cycles` list, filtered to closed cycles, is what
        # /method/postmortems/ renders — correctly excluding the live cycle (a
        # post-mortem needs a death) but on a page whose whole subject is "what
        # each DEAD cycle taught," silent exclusion reads as absence, not "still
        # alive." Compute the in-progress sentence once, here, off the same `cur`
        # this endpoint's own "day N · live" row already uses, so postmortems can
        # reuse the exact words instead of re-deriving them and risking drift.
        in_progress_note = (
            f"Cycle {cur['cycle']} is still running (day {cur['window_days']}) — its post-mortem is written once it closes, not before."
            if cur
            else None
        )

        return _ok(
            {
                "horizon_days": _SURVIVAL_HORIZON,
                # #3549: None until a prior cycle has actually been observed at the
                # horizon — a percentage here is never manufactured from censored cycles.
                "p_reach_30_pct": odds["p_reach_pct"],
                "p_reach_30_ci95_pct": odds["p_reach_ci95_pct"],
                "p_reach_30_ceiling_pct": odds["p_reach_ceiling_pct"],
                "n_prior_cycles": odds["n_prior_cycles"],
                "reached_horizon_n": odds["reached_horizon_n"],
                "collapsed_before_horizon_n": odds["collapsed_before_horizon_n"],
                "censored_before_horizon_n": odds["censored_before_horizon_n"],
                "longest_run_days": odds["longest_run_days"],
                "method": odds["method"],
                "current_silent_days": silent_now,
                "collapse_definition": f"{_COLLAPSE_GAP}+ consecutive days with no weigh-in or food log",
                "cycles": cycles,
                "in_progress_note": in_progress_note,
                # #3549: derived from the same counts served above — a literal
                # "n=2" outlived the two-prior era it was written in by 13 cycles.
                "confidence": odds["confidence"],
                "note": (
                    "The model handicapping its own human. Engagement counts only deliberate "
                    "acts — weigh-ins and food logs (the journal is private and is not counted) — never passive wearable data. "
                    "Treat the probability as a mirror, not a forecast."
                ),
            },
            cache_seconds=3600,
        )
    except Exception as e:
        logger.warning(f"[survival] failed: {e}")
        return _error(503, "Survival curve temporarily unavailable.")
