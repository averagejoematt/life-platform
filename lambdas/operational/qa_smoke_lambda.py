"""
qa_smoke_lambda.py — Life Platform QA Smoke Test

Runs daily at 18:30 UTC — 11:30 AM PDT / 10:30 AM PST (the cron is fixed UTC;
a single hand-typed "PT" label here was the #2818 drift class), after the
morning compute + brief pipeline completes. Checks data freshness, score
sanity, link integrity, and key output files. A clean run sends nothing; a
failing run is one line in the daily LP digest (content_truth since #5821,
deploy_health too since #6243) and emails only when that digest publish fails.

Trigger: EventBridge cron(30 18 ? * * *)
Handler: qa_smoke_lambda.lambda_handler
Runtime: python3.12, 256 MB, timeout 120s
Env vars: TABLE_NAME, S3_BUCKET, EMAIL_RECIPIENT, EMAIL_SENDER
"""

import functools
import hashlib
import hmac
import json
import logging
import os
import urllib.error
import urllib.request
from datetime import date, timedelta

import boto3
from boto3.dynamodb.conditions import Key
from common.mcp_url import resolve_mcp_url  # SEC-02 #780: discover the URL at runtime, not a committed env var
from common.ops_digest import enqueue_digest_line  # #5821: a content-truth-only failure is a digest line, not an email
from common.send_guard import guarded_send_email, is_dry_run  # #2222: SES send-suppressor gate

# OBS-1: Structured logger — JSON output for CloudWatch Logs Insights
try:
    from common.platform_logger import get_logger

    logger = get_logger("qa-smoke")
except ImportError:
    logger = logging.getLogger("qa-smoke")
    logger.setLevel(logging.INFO)

# Genesis-aware checks (2026-06-08): the day after a reset, the dashboard validates
# *yesterday* — pre-genesis, so a missing day-grade there is expected, not a fault.
try:
    from common.constants import EXPERIMENT_START_DATE
except ImportError:
    EXPERIMENT_START_DATE = None


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
# #1894/#1225: the weight-truth assessors live in their own module (the size gate
# asks for a cohesive split, not a grandfather entry). Re-exported so
# qa_smoke_lambda.assess_hero_weight stays a valid public entrypoint.
# #1949: the raw-archive liveness check (raw_layout facets must be live-true)
# lives in its own module, same size-split pattern — this file owns the AWS
# clients and the nightly wiring, raw_archive_qa owns the logic.
from operational import (
    acwr_liveness_qa,  # noqa: E402
    canary_precision_qa,  # noqa: E402  (#3485 size-split)
    chronicle_manifest_qa,  # noqa: E402  (#3485)
    chronicle_status_row_qa,  # noqa: E402  (#3563 dead-man)
    closure_probe_qa,  # noqa: E402  (#4022 close-on-first-live-output)
    coach_checkin_queue_qa,  # noqa: E402  (#5127: the check-in queue served past rotation / on a paused source)
    coach_read_freshness_qa,  # noqa: E402  (#5521: a present coach's read more than 7 days behind the board, unpaused)
    ensemble_digest_qa,  # noqa: E402  (#3829 dead-man)
    habit_cross_source_qa,  # noqa: E402  (#3666 cross-source contract)
    hae_additive_integrity_qa,  # noqa: E402  (#4628: a stored Apple Health day total below the delivered readings)
    hook_liveness_qa,  # noqa: E402  (#3615 box 1: the hook × artifact liveness matrix)
    nudge_ledger_qa,  # noqa: E402  (#3569 dead-man)
    pending_writes_qa,  # noqa: E402  (#4078 dead-man: queued chat writes left unresolved)
    phase_eval_qa,  # noqa: E402  (#5575 dead-man: the weekly phase evaluation row)
    planning_loop_qa,  # noqa: E402  (#5761 dead-man: every week's tracker row + panel grade)
    public_brief_qa,  # noqa: E402  (dead-man: the Monday public-safe coaching brief, 2026-11-12)
    qa_check_edge_429,  # noqa: E402
    qa_check_oauth_door,  # noqa: E402
    raw_archive_qa,  # noqa: E402
    recall_freshness_qa,  # noqa: E402
    story_season_qa,  # noqa: E402  (#4539 dead-men: episode-or-hold, ledger advanced, Monday questions)
    supplement_join_qa,  # noqa: E402  (#4245 dead-man: the supplement join going dark)
    week_agreement_qa,  # noqa: E402  (#3615 boxes 2+3: same-week fact + absence agreement)
    weight_truth_qa,  # noqa: E402
)
from operational.monitoring_audit_entry import audit_mode  # noqa: E402

# #1921: the result vocabulary (Check + its partitions) and the run's own EMF
# reporting live in operational/qa_check.py — one concern, lifted out when this
# module crossed the 1200-line ceiling. Re-exported so qa_smoke_lambda.Check,
# .emf_summary_line, .PARTITIONS et al. stay valid public entrypoints for the
# existing tests and callers.
from operational.qa_check import (  # noqa: E402,F401
    CONTENT_TRUTH,
    DEPLOY_HEALTH,
    PARTITIONS,
    PERSISTENT_WARN_DAYS,  # #5928
    QA_SMOKE_EMF_NAMESPACE,
    Check,
    cause_line,  # #3501: the machine-readable "which check ids is this run red on" line
    detail_log_lines,  # #2620: the overflow log lines for a check that had to truncate
    emf_summary_line,
    run_isolated,
    split_owner_engagement,  # #5928
    split_warns,
    store_warn_streaks,  # #5928
    summarize_findings,
)

# #1665: the AWS-surface sweeps (S3 freshness, score sanity, Lambda secrets,
# avatar sprites) live in operational/qa_check_outputs.py — extracted when this
# module crossed the 1200-line ceiling. Re-exported so qa_smoke_lambda.check_*
# stay valid entrypoints. (#2307 deleted the orphaned blog-links sweep there.)
from operational.qa_check_outputs import (  # noqa: E402,F401
    check_avatar_assets,
    check_chronicle_sk_date_invariant,
    check_lambda_secrets,
    check_s3_freshness,
    check_score_sanity,
)

# #2335: the email HTML renderer lives in its own module; imported into this
# namespace so the test seam (monkeypatch on qa.build_report_html) is unchanged.
from operational.qa_smoke_report import build_report_html  # noqa: E402
from operational.weight_truth_qa import WEIGHT_RECONCILE_TOL, assess_hero_weight, hero_weight_applicable  # noqa: E402,F401

S3_BUCKET = os.environ["S3_BUCKET"]
RECIPIENT = os.environ["EMAIL_RECIPIENT"]
SENDER = os.environ["EMAIL_SENDER"]
USER_PREFIX = "USER#matthew#SOURCE#"

dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_NAME)
s3 = boto3.client("s3", region_name=REGION)
ses = boto3.client("sesv2", region_name=REGION)
sns = boto3.client("sns", region_name=REGION)  # #5821: the daily LP digest's topic
MCP_SECRET_NAME = os.environ.get("MCP_SECRET_NAME", "life-platform/mcp-api-key")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def pt_now():
    from common.pacific_time import pacific_now  # #1964: the one Pacific frame (DST-aware)

    return pacific_now()


def yesterday_str():
    return (pt_now() - timedelta(days=1)).strftime("%Y-%m-%d")


# ── #3615: ONE read budget for both census legs, per invocation ──────────────
# The hook matrix and the week-agreement gate fetch several of the SAME urls
# (`/api/journey`, `/journal/posts.json`). A budget shared across both means each url
# costs one read per night and the two legs cannot collectively overrun the sweep's
# 240s Lambda ceiling — see census_probe.py for why a spent budget reports `deferred`
# (a warn) rather than passing.
#
# #4183: the budget's wall clock starts when it is CONSTRUCTED, so it is constructed by the
# first census leg that asks for it — never at handler start. Built at handler start, it
# spent its 60s on the ~40 checks that run BEFORE the census legs (the whole sweep takes
# 52-62s), so the legs reported NOT OBSERVED on any run longer than the budget: 6 alarmed
# warns on the 2026-10-01T03:00Z invoke (61.1s), none on the 52-60s runs either side of it,
# and qa-smoke-warnings could never settle OK.
_CENSUS_BUDGET: dict = {"budget": None}


def census_budget(reset: bool = False):
    """The invocation's shared census budget. `reset=True` DISARMS it (returns None): the next
    plain call — the first census leg — builds a fresh one, so its clock times census reads only."""
    from operational.census_probe import ProbeBudget

    if reset:
        _CENSUS_BUDGET["budget"] = None
        return None
    if _CENSUS_BUDGET["budget"] is None:
        _CENSUS_BUDGET["budget"] = ProbeBudget()
    return _CENSUS_BUDGET["budget"]


# ---------------------------------------------------------------------------
# CHECK 1 — DynamoDB data freshness
# ---------------------------------------------------------------------------


def check_ddb_freshness():
    yesterday = yesterday_str()
    checks = []

    # REQUIRED = sources that write a record EVERY day. A missing record here is
    # a real ingestion failure. 2026-05-28 recalibration: only genuinely-daily
    # sources stay required. macrofactor removed (MacroFactor Tier 1 torn down —
    # dead since 2026-04-11). withings (weigh-ins) and strava (workouts) demoted
    # to OPTIONAL: they're event-driven, so a missing day is normal, not a fault
    # (Garmin already covers daily steps/activity). This was the source of the
    # chronic "🔴 QA: 3 failures" emails.
    # #498 (X-10): the three tiers derive from the registry's qa_tier + paused
    # facets — this list previously drifted twice (strava sat mislabeled "paused
    # (API 402)" for two weeks; the phantom "journal" partition was checked
    # instead of notion). Tier semantics unchanged: REQUIRED missing = FAIL,
    # OPTIONAL missing = warn, PAUSED = ⏸ never a fault.
    from ingestion.source_registry import qa_optional, qa_paused, qa_required

    REQUIRED = qa_required()
    OPTIONAL = qa_optional()
    PAUSED = qa_paused()

    for source, label in REQUIRED:
        c = Check(f"DDB:{source}", "Data Freshness", CONTENT_TRUTH)
        try:
            resp = table.get_item(Key={"pk": USER_PREFIX + source, "sk": "DATE#" + yesterday})
            item = resp.get("Item")
            c.ok(f"{label} record found for {yesterday}") if item else c.fail(f"{label} — no record for {yesterday}")
        except Exception as e:
            c.fail(f"{label} — DDB error: {e}")
        checks.append(c)

    for source, label in OPTIONAL:
        c = Check(f"DDB:{source}", "Data Freshness", CONTENT_TRUTH)
        try:
            resp = table.get_item(Key={"pk": USER_PREFIX + source, "sk": "DATE#" + yesterday})
            item = resp.get("Item")
            # #1958: a missing day on an OPTIONAL (event-driven/manual) source is
            # the definition of the chronic timing class — it recurs on a healthy
            # platform, so it must not hold the qa-smoke-warnings alarm red.
            # `chronic` derives from the registry's qa_tier facet (this whole
            # branch only runs for qa_optional() sources), never a name list.
            # A DDB ERROR on the same source is NOT chronic: that's a real,
            # novel fault and stays on the alarmed side below.
            c.ok(f"{label} found") if item else c.warn(f"{label} — no record (optional)", chronic=True)
        except Exception as e:
            c.warn(f"{label} — error: {e}")
        checks.append(c)

    for source, note in PAUSED:
        checks.append(Check(f"DDB:{source}", "Data Freshness", CONTENT_TRUTH).pause(note))

    return checks


# ---------------------------------------------------------------------------
# CHECK 1b — HAE days-dark truth (#2001)
# ---------------------------------------------------------------------------
# The D-4/#468 honesty surface exists to say "dark N days" — but the liveness
# scan's newest-N window used to LOSE the number exactly when the lapse was
# longest (BP ~114d / SoM ~122d rendered unnumbered while in-window lapses
# carried numbers). The checker now deep-scans past its window; this guard
# asserts the contract holds: any dark datatype whose partition holds ANY
# historical record for its fields must carry a numeric age. Unnumbered dark is
# only honest when the partition truly has nothing inside the deep horizon.


def _hae_record_exists_within(fields, floor_date, max_pages=10):
    """True if any apple_health DATE# record in [floor_date, now] carries any of
    `fields` non-None. Bounded newest-first filtered pagination — read-only."""
    kwargs = {
        "KeyConditionExpression": "pk = :pk AND sk BETWEEN :lo AND :hi",
        "ExpressionAttributeValues": {":pk": USER_PREFIX + "apple_health", ":lo": f"DATE#{floor_date}", ":hi": "DATE#~"},
        "FilterExpression": " OR ".join(f"attribute_exists({f})" for f in fields),
        "ScanIndexForward": False,
        "ProjectionExpression": "sk, " + ", ".join(fields),
    }
    for _ in range(max_pages):
        resp = table.query(**kwargs)
        if any(any(it.get(f) is not None for f in fields) for it in resp.get("Items", [])):
            return True
        lek = resp.get("LastEvaluatedKey")
        if not lek:
            return False
        kwargs["ExclusiveStartKey"] = lek
    return False


def check_hae_liveness_truth():
    """#2001: a dark:true HAE datatype with days_dark null while its partition
    holds a findable historical record = the honesty surface lost its number."""
    c = Check("HAE:days-dark-truth", "Data Freshness", CONTENT_TRUTH)
    try:
        from emails.freshness_checker_lambda import HAE_LIVENESS_MAX_LOOKBACK_DAYS as _lookback
    except Exception:  # packaging drift — fall back to the checker's env-var default
        _lookback = int(os.environ.get("HAE_LIVENESS_MAX_LOOKBACK_DAYS", "400"))
    try:
        from ingestion.source_registry import hae_datatype_thresholds

        sent = table.get_item(Key={"pk": USER_PREFIX + "apple_health", "sk": "DATATYPE_LIVENESS"}).get("Item")
    except Exception as e:
        return [c.warn(f"HAE liveness sentinel read failed: {e}")]
    if not sent:
        return [c.warn("no DATATYPE_LIVENESS sentinel yet (freshness checker has not run)")]
    fields_by_key = {d["key"]: d["fields"] for d in hae_datatype_thresholds()}
    floor_date = (pt_now().date() - timedelta(days=_lookback)).isoformat()
    violations = []
    for d in sent.get("datatypes", []):
        if not d.get("dark") or d.get("age_days") is not None:
            continue  # numbered dark (or not dark) — honest
        fields = fields_by_key.get(str(d.get("key")), [])
        try:
            if fields and _hae_record_exists_within(fields, floor_date):
                violations.append(str(d.get("key")))
        except Exception as e:
            logger.warning("HAE days-dark truth probe failed for %s: %s", d.get("key"), e)
    if violations:
        return [
            c.fail(
                f"dark datatype(s) {', '.join(sorted(violations))} render days_dark:null while the partition holds a "
                f"findable record within {_lookback}d — the liveness scan lost the 'dark N days' number (#2001)"
            )
        ]
    return [c.ok("every dark HAE datatype carries a numeric days_dark (or truly has no record in the deep horizon)")]


# ---------------------------------------------------------------------------
# CHECK 7 — MCP integration: 2 tool calls + cache warm verification
# ---------------------------------------------------------------------------


def check_mcp_tool_calls():
    """
    Three sub-checks:
    a) get_sources        → ≥10 sources listed  (auth + DDB read path)
    b) get_task_load_summary → has active/overdue keys  (compute path)
    c) DDB cache warm     → CACHE#matthew has ≥10 TOOL# entries  (nightly warmer ran)
    """
    checks = []

    mcp_function_url = resolve_mcp_url()
    if not mcp_function_url:
        return [Check("mcp:config", "MCP Integration", DEPLOY_HEALTH).warn("MCP Function URL unresolved — skipping")]

    # Fetch MCP API key
    sm = boto3.client("secretsmanager", region_name=REGION)
    try:
        api_key = sm.get_secret_value(SecretId=MCP_SECRET_NAME)["SecretString"]
    except Exception as e:
        return [Check("mcp:auth", "MCP Integration", DEPLOY_HEALTH).fail(f"Cannot fetch MCP API key: {e}")]

    # 2026-05-03: MCP Function URL uses Bearer auth (HMAC-derived from api_key),
    # not x-api-key. Compute the deterministic Bearer token the same way the MCP
    # handler does — see mcp/handler.py::_get_bearer_token. Note `lp_` prefix.
    _sig = hmac.new(api_key.encode(), b"life-platform-bearer-v1", hashlib.sha256).hexdigest()
    bearer_token = f"lp_{_sig}"

    def _mcp_call(tool_name, arguments):
        """Single MCP tools/call. Returns (ok: bool, data_or_error_str)."""
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": f"qa-{tool_name}",
                "params": {"name": tool_name, "arguments": arguments},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            mcp_function_url,
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {bearer_token}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = json.loads(r.read().decode("utf-8"))
            if "error" in body:
                return False, f"RPC error: {body['error']}"
            content = (body.get("result") or {}).get("content") or []
            if not content:
                return False, "Empty result content"
            return True, json.loads(content[0].get("text", "{}"))
        except urllib.error.HTTPError as e:
            return False, f"HTTP {e.code}: {e.reason}"
        except Exception as e:
            return False, str(e)

    # a) get_sources
    c = Check("mcp:get_sources", "MCP Integration", DEPLOY_HEALTH)
    ok, data = _mcp_call("get_sources", {})
    if not ok:
        c.fail(f"get_sources failed: {data}")
    else:
        sources = data.get("sources", data) if isinstance(data, dict) else data
        n = len(sources) if isinstance(sources, (list, dict)) else 0
        if n >= 10:
            c.ok(f"{n} sources available")
        else:
            c.fail(f"Only {n} sources returned (expected ≥10) — DDB may be unreadable")
    checks.append(c)

    # b) get_todoist_snapshot (dispatcher) — verifies SIMP-1 dispatcher routing is live
    c = Check("mcp:get_todoist_snapshot", "MCP Integration", DEPLOY_HEALTH)
    ok, data = _mcp_call("get_todoist_snapshot", {"view": "load"})
    if not ok:
        c.fail(f"get_todoist_snapshot dispatcher failed: {data}")
    elif isinstance(data, dict) and ("active" in data or "active_count" in data or "error" not in data):
        active = data.get("active", data.get("active_count", "?"))
        overdue = data.get("overdue", data.get("overdue_count", "?"))
        c.ok(f"dispatcher routed ok — {active} active tasks, {overdue} overdue")
    else:
        c.warn(f"Unexpected dispatcher response: {str(data)[:120]}")
    checks.append(c)

    # c) Cache warm — query CACHE#matthew / TOOL#* entries
    c = Check("mcp:cache_warm", "MCP Integration", DEPLOY_HEALTH)
    try:
        resp = table.query(
            KeyConditionExpression=Key("pk").eq("CACHE#matthew") & Key("sk").begins_with("TOOL#"),
            Select="COUNT",
        )
        n = resp.get("Count", 0)
        if n >= 10:
            c.ok(f"Cache has {n} warm entries")
        elif n >= 1:
            # #1958: a partially-warm cache recurs by timing (the warmer's cadence
            # vs this 10:30 PT sweep) — chronic, kept out of the alarmed WarnCount.
            # A fully EMPTY cache stays a FAIL: that means the warmer never ran.
            c.warn(f"Cache has only {n} entries — warmer may have partially failed", chronic=True)
        else:
            c.fail("Cache empty — nightly warmer has not run or failed entirely")
    except Exception as e:
        c.fail(f"Cache query error: {e}")
    checks.append(c)

    return checks


# ---------------------------------------------------------------------------
# CHECK 8 — Reader Truth (#1096): phase-aware narrative-truth QA, nightly
# ---------------------------------------------------------------------------
# Extracted to operational/qa_check_reader_truth.py (#1665 module-size ceiling,
# crossed when #1922 added the deterministic phase-plausibility pass). Re-exported
# here so the handler below and every existing importer keep the same entrypoint.
from operational.qa_check_reader_truth import (  # noqa: F401,E402
    SITE_BASE_URL,  # used by four other checks in this module
    check_reader_truth,  # re-export: the handler's entrypoint
)

# ---------------------------------------------------------------------------
# CHECK 9 — Predict-the-week freshness (#1198)
# ---------------------------------------------------------------------------
# The cockpit's predict-the-week widget solicits votes on "this week." Its subject
# is a per-CYCLE S3 artifact (site/config/current_challenge.json) that the reader
# re-stamps with the current Pacific ISO week on every read (#2622) — so a passing
# Monday no longer darkens it, but a cycle reset that leaves the OUTGOING cycle's
# challenge live still must not take bets on a window that already closed (votes
# land in a bucket that can never be revealed). The site-api fails closed on that
# mismatch (_predict_subject_state), so /api/predict_week must
# report active:false the moment the subject goes stale. This nightly tripwire
# catches a REGRESSION of that guard: if the API ever returns active:true with a
# week_id that isn't the current PT ISO week, fail loudly — it fires the Monday a
# subject goes stale, before a reader can bet on a dead week.
#
# #1953: the INVERSE blind spot — active:false used to be unconditionally ok, so
# the widget being dark for 6 consecutive days of a fresh cycle produced 6 green
# nightlies (the third "off state printed as green" of the season, after
# reader_truth #1920/ADR-147 and the leak sweep #1931). The check now
# distinguishes three states:
#   (a) active on the current ISO week            -> ok
#   (b) fail-closed with NO live cycle running    -> ok (pre-genesis countdown —
#       dark is the honest state; live-cycle awareness derives from
#       EXPERIMENT_START_DATE, same as the genesis-grace checks above)
#   (c) DARK during a live-cycle week             -> WARN on the first dark day,
#       escalating to a content_truth FAIL at >= 2 consecutive dark days
# The consecutive-day streak persists in one DDB state row
# (SOURCE#qa_predict_dark / STATE#predict_dark — same single-row snapshot
# pattern as pipeline_health_check's ingest_liveness; SYSTEM_STATE in the phase
# taxonomy). Streak bookkeeping is fail-soft: a DDB blip degrades to the
# single-day WARN, never a crash, never a phantom FAIL — and never a green.

_PREDICT_DARK_SK = "STATE#predict_dark"
# Consecutive dark live-cycle days before the WARN escalates to a FAIL (#1953).
PREDICT_DARK_FAIL_DAYS = 2


def _live_cycle_today(today):
    """True when an experiment cycle is live on `today` (a PT date): genesis is
    known and has arrived. Pre-genesis (the countdown) or no genesis constant at
    all = no live cycle, so a dark predict widget is the honest fail-closed state."""
    if not EXPERIMENT_START_DATE:
        return False
    try:
        return today >= date.fromisoformat(EXPERIMENT_START_DATE)
    except ValueError:
        return False


def _advance_predict_dark_streak(today):
    """Read + advance the consecutive-dark-day counter for tonight's run.

    Idempotent per PT day (a same-day re-invoke keeps the stored streak), continues
    only from exactly yesterday (a live day in between restarts at 1), and is
    Decimal-safe: the streak round-trips as int (DDB Numbers read back as Decimal),
    never float. Fail-soft on any DDB error: returns 1 — tonight's observation
    alone — so a missing grant or table blip yields the WARN, not a crash.
    """
    today_s = today.strftime("%Y-%m-%d")
    yesterday_s = (today - timedelta(days=1)).strftime("%Y-%m-%d")
    streak = 1
    try:
        prev = table.get_item(Key={"pk": USER_PREFIX + "qa_predict_dark", "sk": _PREDICT_DARK_SK}).get("Item") or {}
        last_dark = str(prev.get("last_dark_date") or "")
        prev_streak = int(prev.get("streak") or 0)
        if last_dark == today_s:
            streak = max(prev_streak, 1)  # re-run tonight: don't double-count the day
        elif last_dark == yesterday_s:
            streak = prev_streak + 1
    except Exception as e:  # noqa: BLE001 — streak read must never break the sweep
        print(f"[QA] predict-dark streak read failed (fail-soft, counting tonight only): {str(e)[:120]}")
    try:
        table.put_item(
            Item={
                "pk": USER_PREFIX + "qa_predict_dark",
                "sk": _PREDICT_DARK_SK,
                "last_dark_date": today_s,
                "streak": streak,  # int — Decimal-safe for DDB (never float)
                "updated_at": pt_now().isoformat(),
            }
        )
    except Exception as e:  # noqa: BLE001 — streak write must never break the sweep
        print(f"[QA] predict-dark streak write failed (fail-soft): {str(e)[:120]}")
    return streak


def check_receipt_replay():
    """#1373: progression-receipt drift alarm.

    Replays the last 7 stored character_receipt records through the LIVE
    bundled engine + the LIVE S3 config:
      - a mismatch with UNCHANGED config hash + engine version = real
        nondeterminism → RED, stays alarmed (the fault this check exists to
        catch);
      - config/engine changed since a receipt was written → YELLOW, CHRONIC
        (#2670 — measurement + rationale in docs/alarm_citations.json and the
        PR); the mismatch branch above is untouched;
      - all digests reproduce → green.
    No receipts at all is YELLOW (alarmed — rare/first-run) until the first
    post-#1373 compute lands.
    """
    c = Check("character:receipt_replay", "Character Receipts", DEPLOY_HEALTH)
    try:
        from health import character_engine, progression_receipts as pr

        resp = table.query(
            KeyConditionExpression=Key("pk").eq(USER_PREFIX + "character_receipt") & Key("sk").begins_with("DATE#"),
            ScanIndexForward=False,
            Limit=7,
        )
        items = [it for it in resp.get("Items", []) if not it.get("tombstone")]
        if not items:
            c.warn("no progression receipts stored yet — the first one lands on the next character-sheet compute (#1373)")
            return [c]
        config = character_engine.load_character_config(s3, S3_BUCKET)
        if not config:
            c.warn("character config unavailable from S3 — replay skipped this run")
            return [c]
        # #1412: replay against the SAME effective config the nightly compute
        # hashed into the receipt (personal-variance targets overlaid) — the raw
        # S3 config alone would read as permanent unlabeled config drift.
        from health import personal_baselines

        config = personal_baselines.effective_character_config(config, table, USER_PREFIX)
        drifted, mismatched = [], []
        for it in items:
            date = str(it.get("date") or it.get("sk", "")).replace("DATE#", "")[:10]
            verdict = pr.replay(it, config, engine=character_engine)
            if verdict["verified"]:
                continue
            if verdict["config_drift"] or verdict["engine_drift"]:
                drifted.append(date)
            else:
                mismatched.append(date)
        if mismatched:
            c.fail(
                f"replay MISMATCH with unchanged config+engine on {mismatched} — deterministic replay no longer "
                f"reproduces the stored digest; the progression math cannot be trusted until this is explained (#1373)"
            )
        elif drifted:
            c.warn(
                f"config/engine changed since receipt(s) {drifted} were written — expected on a platform that "
                f"redeploys routinely; nightly computes re-baseline going forward (#2670: chronic, not a "
                f"one-time event)",
                chronic=True,
            )
        else:
            c.ok(f"{len(items)} receipt(s) replay clean against the live engine + config")
    except Exception as e:
        c.warn(f"receipt replay check errored: {e}")
    return [c]


def _iso_week_id(dt):
    iso = dt.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def check_predict_week_freshness():
    check = Check("predict_week:freshness", "Predict-the-Week Freshness", CONTENT_TRUTH)
    url = SITE_BASE_URL + "/api/predict_week"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "life-platform-qa-smoke"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        # Fail-soft: a fetch/parse blip must never red the nightly.
        return [check.warn(f"/api/predict_week fetch failed (fail-soft): {str(e)[:120]}")]
    if not data.get("active"):
        today = pt_now().date()
        if not _live_cycle_today(today):
            return [check.ok("no active prediction subject (fail-closed) — no live cycle running, no stale bets solicited")]
        # #1953: a cycle is LIVE, so a subject SHOULD exist — dark is a defect,
        # not the fail-closed happy path. WARN day 1, FAIL at >= 2 consecutive days.
        streak = _advance_predict_dark_streak(today)
        if streak >= PREDICT_DARK_FAIL_DAYS:
            return [
                check.fail(
                    f"predict-the-week is DARK during a live-cycle week: no active subject for {streak} consecutive "
                    f"days while cycle day {today.isoformat()} (genesis {EXPERIMENT_START_DATE}) is live — the primary "
                    "reader-participation hook is invisible (re-seed site/config/current_challenge.json; #1953)"
                )
            ]
        return [
            check.warn(
                f"predict-the-week is DARK during a live-cycle week (day {streak} of the dark streak) — no active "
                f"subject on {today.isoformat()} with genesis {EXPERIMENT_START_DATE} live; escalates to FAIL at "
                f"{PREDICT_DARK_FAIL_DAYS} consecutive dark days (re-seed site/config/current_challenge.json; #1953)"
            )
        ]
    week_id = (data.get("week_id") or "").strip()
    current = _iso_week_id(pt_now())
    if week_id != current:
        return [
            check.fail(
                f"predict-the-week is LIVE on a stale week: /api/predict_week week_id={week_id!r} "
                f"!= current ISO week {current!r} — readers are betting on a window that already "
                "closed (re-seed or clear current_challenge.json; #1198)"
            )
        ]
    return [check.ok(f"active subject on the current ISO week ({current})")]


# ---------------------------------------------------------------------------
# CHECK 10 — Hero weight arithmetic reconciliation (#1225)
# ---------------------------------------------------------------------------
# The home hero's first data claim must survive mental arithmetic: the displayed
# "now" weight minus the displayed "start" weight has to equal the displayed
# delta, on the SAME rounded values a reader sees. A prior bug rounded the shown
# weight to an int (316) while computing the delta off the raw 315.6, so the stat
# row read "316 at last weigh-in · start 314 · 1.6 up" and 316 − 314 = 2 ≠ 1.6.
# It also enforces the trend-honesty contract: an "in N days" trend claim (rendered
# by story.js) is only emitted with >= 2 weigh-ins, so /api/journey must carry a
# weighin_count and a single weigh-in must span 0 days (no multi-day trend off one
# reading — ADR-105). Pure assessor so it's unit-testable offline.

# assess_hero_weight + WEIGHT_RECONCILE_TOL now live in operational/weight_truth_qa
# (re-exported at import for the existing public surface).


def check_hero_weight_arithmetic():
    check = Check("hero_weight:arithmetic", "Reader Truth", CONTENT_TRUTH)
    url = SITE_BASE_URL + "/api/journey"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "life-platform-qa-smoke"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        # Fail-soft: a fetch/parse blip must never red the nightly.
        return [check.warn(f"/api/journey fetch failed (fail-soft): {str(e)[:120]}")]
    journey = data.get("journey", data) if isinstance(data, dict) else {}
    ok, msg = assess_hero_weight(journey)
    if ok and not hero_weight_applicable(journey):
        # #2640: nothing was reconciled, so this must not read as a reconciliation that
        # passed. `chronic` is the sanctioned class for exactly this — a recurring timing
        # condition on a HEALTHY platform (every genesis nulls the weight fields by
        # design, #931/#939, and the window re-opens whenever Matthew has not weighed in
        # yet). Fully visible in the email, the logs and ChronicWarnCount; it does not
        # increment the alarmed WarnCount, so a novel warn stays unmissable.
        return [check.warn(msg, chronic=True)]
    return [check.ok(msg) if ok else check.fail(msg)]


# ---------------------------------------------------------------------------
# CHECK 10a2 — cross-surface as_of agreement (#2414 clock, #2379 served data)
# ---------------------------------------------------------------------------
# Two deterministic assertions over one fetched payload: the document day-stamp
# may never run AHEAD of the PT-expected day (#2414), and it may never run more
# than a week ahead of the newest day the same document actually serves (#2379).
# Lives in operational/qa_check_as_of.py (the module-size ceiling split idiom,
# #1665/#1944); re-exported here so qa_smoke_lambda.check_as_of_agreement stays
# a valid public entrypoint for tests and callers.
from operational.qa_check_as_of import check_as_of_agreement  # noqa: F401,E402
from operational.qa_check_coach_cards import check_coach_cards  # noqa: E402,F401 — CHECK 10g (#5434, see module)

# ---------------------------------------------------------------------------
# CHECK 10b — Coach labs truth (#1993)
# ---------------------------------------------------------------------------
# A served coach card must never narrate an empty labs store ("zero results …
# a total sync failure") while /api/labs serves real draws. Lives in
# operational/qa_check_coach_labs.py (the module-size ceiling split idiom,
# #1665/#1944); re-exported here so qa_smoke_lambda.check_coach_labs_truth and
# .assess_coach_labs_truth are valid public entrypoints for tests and callers.
from operational.qa_check_coach_labs import (  # noqa: F401,E402
    assess_coach_labs_truth,
    check_coach_labs_truth,
)

# ---------------------------------------------------------------------------
# CHECK 10c — Content cadence next-installment guard (#1972)
# ---------------------------------------------------------------------------
# The chronicle/podcast list pages must carry either a next-date line or an
# explicit honest-pending line — never neither. Purely deterministic (no
# LLM/Bedrock), so it never pauses under the budget ladder. Lives in
# operational/qa_check_content_cadence.py (the module-size ceiling split
# idiom, #1665/#1944/#1993); re-exported here so qa_smoke_lambda.check_content_cadence
# and .assess_content_cadence are valid public entrypoints for tests and callers.
from operational.qa_check_content_cadence import (  # noqa: F401,E402
    assess_content_cadence,
    check_content_cadence,
)
from operational.qa_check_permalink_blackhole import check_published_permalink_reachable  # noqa: E402 — CHECK 10f (#3284, see module)

# ---------------------------------------------------------------------------
# CHECK 10d — Podcast read-aloud orphan guard (#1243)
# ---------------------------------------------------------------------------
# The read_aloud.js join is honest-empty on a miss (#1121) — silence there is
# indistinguishable from an orphaned episode (a re-anchored article whose
# audio still carries the OLD publish date, the #1243 shape). This flags a
# same-title/mismatched-date pair between /journal/posts.json and
# /podcast/episodes.json at generation time. Purely deterministic (no
# LLM/Bedrock), so it never pauses under the budget ladder. Lives in
# operational/qa_check_podcast_parity.py (module-size ceiling split idiom,
# #1665/#1944/#1972/#1993); re-exported here so qa_smoke_lambda.check_podcast_parity
# and .assess_podcast_parity are valid public entrypoints for tests and callers.
from operational.qa_check_podcast_parity import (  # noqa: F401,E402
    assess_podcast_parity,
    check_podcast_parity,
)

# ---------------------------------------------------------------------------
# CHECK 10e — Subscriber promise <-> kill-switch agreement (#1951)
# ---------------------------------------------------------------------------
# /subscribe/ and the confirmation email promise a weekly send unconditionally;
# delivery is gated behind each subscriber-facing sender's EXTERNAL_EMAILS_ENABLED
# env var. FAILS when the page is live-soliciting AND confirmed subscribers > 0
# AND any subscriber-facing weekly sender is not enabled — the growth-1 class
# (docs/reviews/FULLREVIEW_2026-08-02_DELTA.md) where the switch was pinned off
# for ~3 months with nothing coupling it to the live promise. Lives in
# operational/qa_check_subscriber_promise.py (module-size ceiling split idiom,
# #1665/#1944/#1972/#1993); re-exported here so qa_smoke_lambda.check_subscriber_promise_truth
# and .assess_subscriber_promise_truth are valid public entrypoints for tests and callers.
from operational.qa_check_subscriber_promise import (  # noqa: F401,E402
    assess_promise_cadence_agreement,
    assess_subscriber_promise_truth,
    check_subscriber_promise_cadence,
    check_subscriber_promise_truth,
)

# ---------------------------------------------------------------------------
# CHECK 11 — Legacy redirect spot-check (#1430)
# ---------------------------------------------------------------------------
# 84 legacy pages 301 via the CloudFront v4-redirects function, generated 1:1
# from redirects.map — nothing continuously verified those redirects still
# resolve correctly, so a CloudFront function edit or a redirects.map drift
# could silently rot old-URL link equity and reader bookmarks. Sampling
# design (deterministic per-week bucket, full-map rotation, no-redirect-
# follow HTTP verification) lives in lambdas/redirect_spotcheck.py — pure and
# unit-tested offline; this Check just wires it to the WEEKLY cadence the
# issue asks for (a rotating ~1/N_BUCKETS slice every night would hammer the
# edge for no benefit — one pass a week, deterministically bucketed by ISO
# week number, still covers the whole map in ~N_BUCKETS weeks (~1 month)).
# On non-scheduled nights this reports an explicit paused line — visible,
# never silently skipped.

REDIRECT_SPOTCHECK_WEEKDAY = 0  # Monday (datetime.weekday(): Mon=0 .. Sun=6)


def check_redirect_spotcheck():
    check = Check("redirect_spotcheck:sample", "Legacy Redirects", CONTENT_TRUTH)
    now = pt_now()
    if now.weekday() != REDIRECT_SPOTCHECK_WEEKDAY:
        return [check.pause(f"redirect spot-check runs Mondays — skipped ({now.strftime('%A')} PT); rotates over ~1 month")]

    try:
        from operational import redirect_spotcheck

        iso_week = now.isocalendar()[1]
        result = redirect_spotcheck.run_spotcheck(SITE_BASE_URL, iso_week)
    except FileNotFoundError as e:
        # Bundle didn't stage redirects.map — a packaging regression, not a
        # redirect regression. Warn (visible in the digest) rather than fail.
        return [check.warn(f"redirects.map not found (fail-soft): {str(e)[:150]}")]
    except Exception as e:
        return [check.warn(f"redirect spot-check errored (fail-soft): {str(e)[:150]}")]

    checks = []
    for err in result["errors"]:
        checks.append(Check("redirect_spotcheck:fetch", "Legacy Redirects", CONTENT_TRUTH).warn(err))

    where = f"bucket {result['bucket']}/{result['n_buckets']}, ISO week {iso_week}, {result['n_sampled']}/{result['n_total']} sampled"
    if result["failures"]:
        checks.append(check.fail(f"{len(result['failures'])} broken redirect(s) ({where}): " + "; ".join(result["failures"][:5])))
    else:
        checks.append(check.ok(f"all sampled redirects resolve correctly ({where})"))
    return checks


# ---------------------------------------------------------------------------
# CHECK 12 — Notion Template schema drift (#1840)
# ---------------------------------------------------------------------------
# #1572/#1573 shipped Video Diary + Solo Recording template support in
# notion_lambda.py's TEMPLATE_SK, but the live Notion Journal database's
# `Template` select property never got the matching options added — the
# Notion API silently rejected any page carrying those values, so both
# channels were unreachable from the moment the code shipped, and NOTHING
# caught it: the "unknown template" fallback (notion_lambda.parse_page) only
# logs when a template string IS present-but-unrecognized; here the value
# could never be set on a page at all, so even that never fired. This check
# reads the LIVE Notion schema nightly and asserts every non-fallback
# TEMPLATE_SK entry is a real option on the live select property — the same
# class of drift can never again ship inert without a loud, red qa-smoke
# result the next morning.
#
# Fail-open, honestly: a Notion API problem (auth failure, outage, network)
# reports as a WARN ("skipped"), never a false green (.ok()) and never a
# .fail() that pages someone for an unrelated Notion outage. Only an actual
# schema/code mismatch — confirmed against a successfully-fetched live
# schema — is a .fail().

NOTION_SECRET_NAME = os.environ.get("NOTION_SECRET_NAME", "life-platform/ingestion-keys")
# Matches lambdas/ingestion/notion_lambda.py's pinned NOTION_VERSION — keep in sync;
# a version bump there should be mirrored here or this check reads a different API shape.
NOTION_API_VERSION = "2022-06-28"


def check_notion_template_schema():
    check = Check("notion:template_schema", "Notion Schema", DEPLOY_HEALTH)

    try:
        from ingestion.notion_lambda import TEMPLATE_SK
    except ImportError as e:
        return [check.warn(f"Cannot import TEMPLATE_SK from notion_lambda — skipping: {e}")]

    expected = set(TEMPLATE_SK) - {"journal"}  # "journal" is the synthetic fallback, not a real select option

    sm = boto3.client("secretsmanager", region_name=REGION)
    try:
        try:
            from common.secret_cache import get_secret_json

            secret = get_secret_json(NOTION_SECRET_NAME, sm)
        except ImportError:
            secret = json.loads(sm.get_secret_value(SecretId=NOTION_SECRET_NAME)["SecretString"])
    except Exception as e:
        return [check.warn(f"Cannot fetch Notion secret {NOTION_SECRET_NAME} — skipping: {e}")]

    api_key = secret.get("notion_api_key") or secret.get("api_key")
    database_id = secret.get("notion_database_id") or secret.get("database_id")
    if not api_key or not database_id:
        return [check.warn("Notion secret missing api_key/database_id — skipping")]

    req = urllib.request.Request(
        f"https://api.notion.com/v1/databases/{database_id}",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Notion-Version": NOTION_API_VERSION,
            "User-Agent": "life-platform-qa-smoke",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            db = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return [check.warn(f"Notion API {e.code} fetching database schema — skipping (fail-open): {e.reason}")]
    except Exception as e:
        return [check.warn(f"Notion API unreachable — skipping (fail-open): {e}")]

    template_prop = (db.get("properties") or {}).get("Template") or {}
    live_options = {opt.get("name") for opt in template_prop.get("select", {}).get("options", []) if opt.get("name")}

    if not live_options:
        return [check.warn("Live Notion database has no 'Template' select property (or no options) — skipping")]

    missing = expected - live_options
    if missing:
        check.fail(
            f"Live Notion 'Template' select is missing option(s) the code depends on: {sorted(missing)} "
            f"— TEMPLATE_SK/code shipped ahead of the live Notion schema (see #1840). Live options: {sorted(live_options)}"
        )
    else:
        check.ok(f"all {len(expected)} non-fallback TEMPLATE_SK option(s) present in the live Notion schema")
    return [check]


# ---------------------------------------------------------------------------
# Report builder
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# #1956 — AI-canary grounded-check precision (extracted to canary_precision_qa,
# #3485 size-split: this file owns the AWS clients and the nightly wiring)
# ---------------------------------------------------------------------------

CANARY_LOG_PREFIX = canary_precision_qa.CANARY_LOG_PREFIX
CANARY_PRECISION_WINDOW_DAYS = canary_precision_qa.CANARY_PRECISION_WINDOW_DAYS
CANARY_PRECISION_WARN_RATE = canary_precision_qa.CANARY_PRECISION_WARN_RATE
CANARY_PRECISION_MIN_RUNS = canary_precision_qa.CANARY_PRECISION_MIN_RUNS


def check_canary_precision():
    return canary_precision_qa.check_canary_precision(s3, S3_BUCKET, Check, CONTENT_TRUTH, pt_now)


# ---------------------------------------------------------------------------
# CHECK — #1970/#3599 phase-stamp coverage over every EXPERIMENT_SCOPED row family
# ---------------------------------------------------------------------------

# The INVERSE leg's Set (a CROSS_PHASE row carrying provenance its class forbids) and the
# visible-exclusion count stay on the COACH#/ENSEMBLE# partitions this check has always
# audited — see `pk_census.scoped_stamp_audit` for why that alarmed leg is not widened
# here. ENSEMBLE#influence_graph is deliberately absent — SYSTEM_STATE static config
# (phase_taxonomy._PK_RULES), never an EXPERIMENT_SCOPED write, never phase-stamped.
_PHASE_STAMP_ENSEMBLE_PKS = ("ENSEMBLE#digest", "ENSEMBLE#disagreements", "ENSEMBLE#dispute", "ENSEMBLE#docket")


def check_coach_ensemble_phase_stamp_coverage():
    """#1970 → #3599 box 2: every EXPERIMENT_SCOPED row, on EVERY family, must carry a
    write-time `phase` attribute. Its id is unchanged (docs/alarm_citations.json cites it),
    its scope is not: it used to walk a hand list of COACH#*/ENSEMBLE#* pks — the
    tagger-blind partitions, where restart_phase_tag.py never reaches — and so could not
    see `USER#matthew#SOURCE#insights`, which sat at 109 unstamped rows (#3513) while this
    check reported the coach partitions clean.

    WHY ROWS AND NOT WRITERS: the AST guard over `put_item` call sites
    (tests/test_coach_ensemble_writer_phase_stamp_guard_2119.py) sees 7 of 154 writers,
    because a pk built at runtime is invisible to it. The row is not. Every family comes
    from `experiment.pk_census` (one full scan, pk+sk+provenance; ~$0.001/run, the same
    RCU as the totality census above) and every class from `phase_taxonomy.classify()`, so
    a new scoped family — or a new writer to an old one — is audited the night it appears.
    An unstamped scoped row is served as CURRENT by PHASE_FILTER_EXPRESSION
    (`attribute_not_exists(phase)`) until it is stamped; on a tagger-blind partition that
    is forever, on a tagger-reachable one it is until the next reset, and a pre-genesis
    row in the countdown window is served as this cycle's either way (#3598/#3513).

    #2520: the derivation is should_phase_stamp() via classify(), so an unstamped
    CROSS_PHASE / SYSTEM_STATE row (the ADR-153 conversation history, DEDUPE#) is the
    CORRECT state and never a finding; on the COACH#/ENSEMBLE# set those are counted and
    named as excluded rather than silently dropped.

    #4040 (the standing home named in phase_taxonomy.py's v1.3.0 ruling): under the
    no-further-resets amendment (ADR-077, PR #4037) the tagger that used to fix a
    PRE-GENESIS scoped row's `phase` at every restart never runs again. `mis_stamped`
    names any such row — stamped, but not `pilot` — that a served chronicle lead-in
    doesn't explain (`chronicle_manifest_qa.served_chronicle_keys`, #4040's own incident:
    a reset-re-dated lead-in's `sk` can predate genesis while the live manifest still
    serves it). This is a DIFFERENT axis from `unstamped` above (no phase at all) and is
    reported first when both fire, because it is the one the reset used to silently cure.

    Read-only. WARN, not FAIL — the missing-stamp leg is chronic (#2378: a known gap with
    its own dry-run-by-default operator tool); the inverse leg and the errored branch
    (including an EMPTY scan — the vacuous-scan trap) stay on the alarmed side."""
    from coach.persona_registry import OPERATIONAL_COACH_IDS
    from experiment.phase_taxonomy import PROVENANCE_ATTRS
    from experiment.pk_census import format_inverse_census, scan_provenance_pages, scoped_stamp_audit

    c = Check("data:coach_ensemble_phase_stamp_coverage", "Phase Stamping", CONTENT_TRUTH)
    inverse_pks = [f"COACH#{cid}" for cid in OPERATIONAL_COACH_IDS] + ["COACH#computation"] + list(_PHASE_STAMP_ENSEMBLE_PKS)
    try:
        exempt_keys = chronicle_manifest_qa.served_chronicle_keys(table, s3, S3_BUCKET)
    except Exception:  # noqa: BLE001 — #4040: an unreadable manifest exempts nothing; stays conservative
        exempt_keys = set()
    try:
        audit = scoped_stamp_audit(scan_provenance_pages(table), inverse_pks=inverse_pks, exempt_keys=exempt_keys)
    except Exception as e:
        return [c.warn(f"phase-stamp coverage check errored: {e}")]

    # #3915 box 4: the inverse census, rendered every night regardless of which branch
    # below fires — the four families are enumerated by THIS check, never invisible to it.
    census_note = format_inverse_census(audit)

    by_design = audit["by_design"]
    n_families = len(audit["families_audited"])
    protected = f" {by_design} cross-phase/system-state row(s) are correctly unstamped and excluded." if by_design else ""
    deferred = audit["deferred"]
    n_deferred = sum(len(v) for v in deferred.values())
    tagger = (
        f" {n_deferred} in-cycle row(s) on {len(deferred)} tagger-reachable SOURCE# families carry no write-time stamp "
        "and will be stamped by the next reset's tagger (#3877 split: not a finding, reported so it is visible)."
        if n_deferred
        else ""
    )
    unresolved = f" {audit['unclassified']} row(s) unclassifiable — the pk-family census rules on those." if audit["unclassified"] else ""
    wrongly_stamped = audit["wrongly_stamped"]
    if wrongly_stamped:
        # The INVERSE defect (#3514 DA-6), reported FIRST because it is the damaging one:
        # an unstamped scoped row is invisible-as-current, a stamped CROSS_PHASE row is
        # Matthew's coach conversation history marked as belonging to one cycle. No --apply
        # line here either — the remediation is deploy/reconcile_provenance_2026_09.py
        # --only 3514, which is dry-run by default and lists every row before it writes.
        sample = ", ".join(wrongly_stamped[:5])
        more = f" (+{len(wrongly_stamped) - 5} more)" if len(wrongly_stamped) > 5 else ""
        return [
            c.warn(
                f"{len(wrongly_stamped)} CROSS_PHASE row(s) on COACH#/ENSEMBLE# partitions carry provenance their "
                f"class forbids ({'/'.join(PROVENANCE_ATTRS)}): {sample}{more}. A cross-phase row is never tagged, "
                "never wiped and never phase-filtered — a stamp on one marks durable relationship state as "
                "belonging to a single cycle. Remediate with deploy/reconcile_provenance_2026_09.py --only 3514."
                f"{census_note}"
            )
        ]
    mis_stamped = audit.get("mis_stamped") or {}
    if mis_stamped:
        # #4040: the no-reset-world gap the tagger used to close at every restart — a
        # pre-genesis EXPERIMENT_SCOPED row that DOES carry a `phase`, just not `pilot`.
        # Reported explicitly and by name so a recurrence is a WARN with rows, never
        # silence (the acceptance criterion this leg exists to satisfy). A served
        # chronicle lead-in is excluded before it ever reaches here
        # (chronicle_manifest_qa.served_chronicle_keys) — everything named below is real.
        total_ms = sum(len(v) for v in mis_stamped.values())
        by_size_ms = sorted(mis_stamped.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        fam_summary_ms = ", ".join(f"{fam} {len(rows)}" for fam, rows in by_size_ms[:6])
        fam_more_ms = f" (+{len(by_size_ms) - 6} more families)" if len(by_size_ms) > 6 else ""
        flat_ms = [r for _, rows in by_size_ms for r in rows]
        sample_ms = ", ".join(flat_ms[:5])
        more_ms = f" (+{len(flat_ms) - 5} more)" if len(flat_ms) > 5 else ""
        return [
            c.warn(
                f"#4040: {total_ms} pre-genesis EXPERIMENT_SCOPED row(s) across {len(mis_stamped)} of {n_families} "
                f"families carry a phase attribute that is not pilot despite a date before genesis — the reset "
                f"tagger used to correct this at every restart, and no reset runs anymore: {fam_summary_ms}{fam_more_ms}; "
                f"e.g. {sample_ms}{more_ms}. A row the live journal manifest still serves is exempted by construction. "
                "Repair with python3 deploy/phase_stamp_sweep.py --apply (dry-run first)."
                f"{census_note}",
                chronic=True,
            )
        ]
    unstamped = audit["unstamped"]
    if unstamped:
        total = sum(len(v) for v in unstamped.values())
        by_size = sorted(unstamped.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        fam_summary = ", ".join(f"{fam} {len(rows)}" for fam, rows in by_size[:6])
        fam_more = f" (+{len(by_size) - 6} more families)" if len(by_size) > 6 else ""
        flat = [r for _, rows in by_size for r in rows]
        sample = ", ".join(flat[:5])
        more = f" (+{len(flat) - 5} more)" if len(flat) > 5 else ""
        # #2378: chronic — a known gap with its own operator tool; errored branch above stays ALARMED.
        # The --apply line is emitted ONLY here, where every listed row is safe to stamp.
        return [
            c.warn(
                f"{total} row(s) across {len(unstamped)} of {n_families} EXPERIMENT_SCOPED pk families are "
                f"experiment-scoped but carry no phase attribute the reset tagger can cure (#1970/#3599) — tagger-blind, "
                f"or tagger-reachable and dated before genesis — served as current by PHASE_FILTER_EXPRESSION until "
                f"stamped: {fam_summary}{fam_more}; e.g. {sample}{more}. "
                "Run deploy/backfill_coach_ensemble_phase_stamps.py --apply for the COACH#/ENSEMBLE#/SOURCE#insights "
                f"families it covers; any other family named here is a writer with no write-time stamp."
                f"{protected}{tagger}{unresolved}{census_note}",
                chronic=True,
            )
        ]
    return [
        c.ok(
            f"all stampable rows across {n_families} EXPERIMENT_SCOPED pk families ({audit['rows']} rows scanned) "
            f"carry a phase stamp.{protected}{tagger}{unresolved}{census_note}"
        )
    ]


# ---------------------------------------------------------------------------
# The nightly run list
# ---------------------------------------------------------------------------


def _blog_links_retired():
    return [Check("blog:links", "Blog Links", CONTENT_TRUTH).pause("Blog — paused (chronicle now lives at /story/); returns if revived")]


SWEEP_LAG_DAYS = 1  # the nightly pre-draft sweep (19:00 PT) runs between a draft turning ORPHAN_DRAFT_DAYS and this leg


def check_orphan_routine_drafts():
    """#3772: routines still `draft` more than `ORPHAN_DRAFT_DAYS` (14, #4732: the sweep's own age) days after creation. The #3765 soft-timeout
    lands the draft and tells the client it timed out, so nothing ever lists it — one sat
    from 2026-09-08 with nobody knowing. A count here is a WARN naming them (the owner
    archives or commits); zero is the ok line. Read-only: one bounded index Query.

    #4183: the census is partitioned by the GENESIS. The leg's first night (2026-09-20)
    reported 22, not the one soft-timeout orphan its citation described — eighteen were June
    2026 drafts from the cycle the 2026-09-06 reset closed, and they kept `qa-smoke-warnings`
    lit for six days behind an expired citation. A draft targeting a day before the genesis
    is history, not an orphan: the ROUTINE# partition is SYSTEM_STATE by ruling (the reset
    never tombstones a prescription), so the check reads the genesis itself. Both verdict
    lines NAME the window and the excluded count, so a widened census is visible, never
    silent (acceptance box 2)."""
    from training.routine_repo import ORPHAN_DRAFT_DAYS, stale_draft_census

    c = Check("data:orphan_routine_drafts", "Orphaned routine drafts", CONTENT_TRUTH)
    # The sweep archives at ORPHAN_DRAFT_DAYS at 19:00 PT; this leg runs at 11:30 PT, so a draft turning 14 that day was
    # read here hours before its sweep ran — one false WARN per draft (2026-11-13 triage). Judging one day later gives
    # the sweep its run first; a draft the sweep failed to archive still warns the next morning.
    days = ORPHAN_DRAFT_DAYS + SWEEP_LAG_DAYS
    try:
        census = stale_draft_census(older_than_days=days)
    except Exception as e:  # noqa: BLE001
        return [c.warn(f"orphan-draft census errored (no verdict was reached): {e}")]
    live, history, w = census["live"], census["pre_genesis"], census["window"]
    window = (
        f"census window {w['start']}..{w['end']} (created on/before {w['cutoff']}), genesis {w['genesis'] or 'UNRESOLVED'}: "
        f"{len(history)} pre-genesis draft(s) excluded as history"
    )
    if live:
        names = ", ".join(f"{ir.routine_id[:8]}… ({ir.target_date}, created {str(ir.created_at)[:10]})" for ir in live[:5])
        more = f" (+{len(live) - 5} more)" if len(live) > 5 else ""
        return [
            c.warn(
                f"{len(live)} live-cycle routine draft(s) older than {days} days never committed or archived: {names}{more} — "
                f"`manage_hevy_routine list start_date={w['genesis'] or w['start']} end_date={w['end']} status=draft older_than_days={days}` "
                f"lists them (#3772); {window} (#4183)"
            )
        ]
    return [c.ok(f"no live-cycle routine draft older than {days} days is left uncommitted (#3772); {window} (#4183).")]


def check_pk_family_census():
    """#3860: every live pk family must classify() under phase_taxonomy — checked NIGHTLY,
    not only when someone types a reset.

    THE DEFECT THIS EXISTS FOR, stated because it is the whole justification: the ADR-077
    totality guard was real and correct, but it ran in exactly one place —
    `deploy/restart_pipeline.py` Step [0]. `USER#matthew#SOURCE#recap_cards` was created
    2026-09-06 and stayed unclassified for TEN DAYS with nothing reporting it; it surfaced
    only when a reset was attempted on 2026-09-16 and aborted (exit 4). An unclassified
    family is a latent reset-blocker AND a latent silent-survivor, and the operator met it
    as the first error of an operation they needed to succeed.

    SAME DERIVATION AS THE RESET GATE, different verdict. This calls
    `experiment.pk_census.unresolved_families()` — the identical function
    `run_census_preflight()` raises from — so the nightly and the reset can never disagree
    about what is classified. The reset ABORTS; this WARNs, because an unclassified family
    does not break anything serving today, it blocks the next reset.

    The empty-census (vacuous-scan) case deliberately does NOT pass: a scan returning zero
    families raises, and lands in the errored branch below. A nightly check that reports
    "all clear" on a broken scan is worse than no check at all.

    Read-only: one paginated pk+sk Scan. Measured 2026-09-17 at 44,397 items / 65 MB =>
    ~7,982 eventually-consistent RRU => ~$0.001/run, ~$0.03/month nightly."""
    from experiment.pk_census import format_unresolved, unresolved_families

    c = Check("data:pk_family_census", "Taxonomy Totality", CONTENT_TRUTH)
    try:
        unresolved, family_count = unresolved_families(table)
    except Exception as e:
        return [c.warn(f"pk-family census errored (no totality verdict was reached): {e}")]

    if unresolved:
        names = ", ".join(f for f, _p, _s, _m in unresolved[:5])
        more = f" (+{len(unresolved) - 5} more)" if len(unresolved) > 5 else ""
        return [
            c.warn(
                f"{len(unresolved)} of {family_count} live pk family/families are UNCLASSIFIED by "
                f"phase_taxonomy ({names}{more}) — the next experiment reset will ABORT at Step [0] "
                "until each is added to SOURCE_CLASS or _PK_RULES AND to the wipe's PARTITIONS. "
                "Detail:\n" + format_unresolved(unresolved)
            )
        ]
    return [c.ok(f"all {family_count} live pk families classify under phase_taxonomy (ADR-077 totality holds).")]


def check_steps():
    """The sweep's ordered run list: ``(label, zero-arg callable)`` pairs.

    THE one place a check is wired into the nightly, and a function rather than a
    constant so each entry resolves its callable at CALL time — monkeypatching
    ``qa_smoke_lambda.check_<x>`` is therefore seen here, which is what lets
    tests/test_qa_smoke_fault_isolation_2307.py derive the real set and make each
    member raise (#1917: derive the set, never enumerate it). Every step runs
    through ``run_isolated`` (#2307): one raising check costs ONE red.
    """
    return [
        ("ddb_freshness", check_ddb_freshness),
        ("acwr_liveness", lambda: acwr_liveness_qa.check_acwr_liveness(table, USER_PREFIX, Check, CONTENT_TRUTH, pt_now)),  # #3443 dead-man
        # #3569 dead-man: a nudge reservation must reach a terminal status and every terminal row must have its NUDGE# record
        ("nudge_ledger_liveness", lambda: nudge_ledger_qa.check_nudge_ledger_liveness(table, Check, CONTENT_TRUTH, pt_now)),
        ("steps_nudge_liveness", lambda: nudge_ledger_qa.check_steps_nudge_liveness(table, Check, CONTENT_TRUTH, pt_now)),
        ("protein_nudge_liveness", lambda: nudge_ledger_qa.check_protein_nudge_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #5098
        ("evening_checkin_liveness", lambda: nudge_ledger_qa.check_evening_checkin_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #5106
        ("checkin_pair_liveness", lambda: nudge_ledger_qa.check_checkin_pair_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #5211
        ("morning_checkin_liveness", lambda: nudge_ledger_qa.check_morning_checkin_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #5132
        ("coach_checkin_queue_age", lambda: coach_checkin_queue_qa.check_queue_age(table, Check, CONTENT_TRUTH)),  # #5127
        ("phase_eval_liveness", lambda: phase_eval_qa.check_phase_eval_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #5575 dead-man
        ("planning_loop_liveness", lambda: planning_loop_qa.check_planning_loop_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #5761
        ("public_brief_liveness", lambda: public_brief_qa.check_public_brief_liveness(table, Check, CONTENT_TRUTH, pt_now)),
        ("public_forecast_liveness", lambda: public_brief_qa.check_public_forecast_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #6156
        ("prediction_round_liveness", lambda: public_brief_qa.check_round_liveness(table, Check, CONTENT_TRUTH, pt_now)),  # #6408
        # the Monday brief's one manual input: MacroFactor's export age, WARN from Saturday while an upload can still land
        (
            "macrofactor_export_age",
            lambda: public_brief_qa.check_macrofactor_export_age(
                table, Check, CONTENT_TRUTH, pt_now, user_prefix=USER_PREFIX, bucket=S3_BUCKET
            ),
        ),
        # #3829 dead-man: coach-ensemble-digest writes exactly one ENSEMBLE#digest row per cycle on EVERY
        # non-crashing path (including the budget-tier pause), so a missing CYCLE# row is unambiguous. Two of
        # four cycles were missing for eight days with nothing reporting it but a DLQ alarm a human read at wrap.
        (
            "ensemble_digest_liveness",
            lambda: ensemble_digest_qa.check_ensemble_digest_liveness(table, Check, CONTENT_TRUTH, pt_now),
        ),
        # #3666: a habit may not read `failed` on a Pacific day an independent instrument
        # measured the same behaviour on (Weigh In vs Withings, Food Journal vs MacroFactor)
        (
            "habit_cross_source",
            lambda: habit_cross_source_qa.check_habit_cross_source(table, USER_PREFIX, Check, CONTENT_TRUTH, pt_now),
        ),
        # #4245 dead-man: a ticked supplement must reach the supplements row, and a content-bearing row must be counted
        (
            "supplement_join_liveness",
            lambda: supplement_join_qa.check_supplement_join_liveness(table, USER_PREFIX, Check, CONTENT_TRUTH, pt_now),
        ),
        ("hae_liveness_truth", check_hae_liveness_truth),  # #2001: dark HAE datatypes carry a numeric days_dark when findable
        ("s3_freshness", check_s3_freshness),
        # #1949: raw_layout facets must be live-true (DDB-fresh/raw-dead reds a check)
        ("raw_archive_liveness", lambda: raw_archive_qa.check_raw_archive_liveness(table, s3, S3_BUCKET, Check, CONTENT_TRUTH, pt_now)),
        # #4628: no stored Apple Health additive day total may sit below that day's archived readings
        (
            "hae_additive_integrity",
            lambda: hae_additive_integrity_qa.check_hae_additive_integrity(table, s3, S3_BUCKET, Check, CONTENT_TRUTH),
        ),
        ("score_sanity", check_score_sanity),
        ("lambda_secrets", check_lambda_secrets),
        ("avatar_assets", check_avatar_assets),  # character avatar visuals — kept (real check)
        ("coach_cards", check_coach_cards),  # #5434: the og sweep can parse the portrait bundle and refreshes every coach card
        ("mcp_tool_calls", check_mcp_tool_calls),
        ("reader_truth", check_reader_truth),  # #1096: phase-aware narrative truth (Haiku, budget-aware, fail-soft)
        ("predict_week_freshness", check_predict_week_freshness),  # #1198: predict-the-week never live on a stale ISO week
        ("hero_weight_arithmetic", check_hero_weight_arithmetic),  # #1225: home hero stat row reconciles + trend-honest
        # #2414: no reader day-stamp runs AHEAD of the PT-expected day. #2379: and none runs ahead of the data it serves.
        ("as_of_agreement", check_as_of_agreement),
        ("coach_labs_truth", check_coach_labs_truth),  # #1993: no served coach text may narrate an empty labs store
        # #1972: chronicle/podcast lists must carry a next-date OR an honest-pending line, never neither
        ("content_cadence", check_content_cadence),
        # #1951: the /subscribe/ weekly-send promise must agree with each sender's live kill switch
        ("subscriber_promise_truth", check_subscriber_promise_truth),
        # #3564: and the promise must state the cadence the senders actually deliver
        ("subscriber_promise_cadence", check_subscriber_promise_cadence),
        ("podcast_parity", check_podcast_parity),
        # #3563 dead-man: a chronicle DELIVERY with no email_log status row within 60s. Three sends
        # in Aug 2026 delivered and had their status write denied-and-swallowed; /api/status read RED
        # for 44 days while the delivery heartbeat was correctly silent, because delivery worked.
        (
            "chronicle_status_row",
            lambda: chronicle_status_row_qa.check_chronicle_status_row_liveness(table, USER_PREFIX, Check, CONTENT_TRUTH, pt_now),
        ),
        # #4539 dead-men: a published week with no Panel episode or hold in 48h, a hold past 7 days,
        # a week with no LEDGER# row, a Monday questions send that never went out.
        (
            "story_season",
            lambda: story_season_qa.check_story_season(
                table, USER_PREFIX, Check, CONTENT_TRUTH, pt_now, site_base_url=SITE_BASE_URL, budget=census_budget()
            ),
        ),
        # #5520: every elapsed program week is served with a state, and the newest chapter is under 10 days old
        (
            "chapter_door",
            lambda: story_season_qa.check_chapter_door(Check, CONTENT_TRUTH, pt_now, site_base_url=SITE_BASE_URL, budget=census_budget()),
        ),
        # #3485: the served journal manifest never carries a tombstoned / previous-cycle post
        (
            "chronicle_manifest_provenance",
            lambda: chronicle_manifest_qa.check_chronicle_manifest_provenance(table, s3, S3_BUCKET, Check, CONTENT_TRUTH),
        ),  # #1243: a same-title podcast episode must date-match its journal article
        ("published_permalink_reachable", check_published_permalink_reachable),  # #3284: no published post url may be a redirect source
        ("weight_truth", lambda: weight_truth_qa.checks(Check, SITE_BASE_URL, CONTENT_TRUTH, table=table)),  # #1894/#4025
        ("coach_read_freshness", lambda: coach_read_freshness_qa.checks(Check, SITE_BASE_URL, CONTENT_TRUTH)),  # #5521
        ("receipt_replay", check_receipt_replay),  # #1373: progression-receipt drift alarm (deterministic replay)
        ("redirect_spotcheck", check_redirect_spotcheck),  # #1430: weekly legacy-redirect sample, rotates over redirects.map
        ("notion_template_schema", check_notion_template_schema),  # #1840: code TEMPLATE_SK vs live Notion schema drift gate
        ("canary_precision", check_canary_precision),  # #1956: AI-canary grounded false-positive-rate (sensor on the sensor)
        ("edge_429_enforcement", qa_check_edge_429.checks),  # #2828: nightly real-edge 429 observation (the 08-14 class)
        ("oauth_door", qa_check_oauth_door.checks),  # #3620: nightly MCP OAuth consent/PKCE/open-redirect/bearer observation
        ("phase_stamp_coverage", check_coach_ensemble_phase_stamp_coverage),  # #1970: tagger-blind COACH#/ENSEMBLE# gap
        # #3860: an unclassified pk family blocks the NEXT reset — report it the day it appears, not at reset time
        ("pk_family_census", check_pk_family_census),
        ("orphan_routine_drafts", check_orphan_routine_drafts),  # #3772: drafts the soft-timeout left behind
        ("pending_writes_age", lambda: pending_writes_qa.check_pending_writes_age(table, Check, CONTENT_TRUTH)),  # #4078 dead-man
        # #3615 box 1: every reader hook × its downstream artifacts, walked nightly and
        # stamped with the cycle day — a MISSING cell is a red, an honestly-absent one is
        # a DECLARED, dated contract. Before this, check_predict_week_freshness above was
        # the platform's only per-hook probe.
        (
            "hook_liveness_matrix",
            lambda: hook_liveness_qa.check_hook_liveness(
                table, s3, S3_BUCKET, Check, CONTENT_TRUTH, pt_now, site_base_url=SITE_BASE_URL, budget=census_budget()
            ),
        ),
        # #3615 boxes 2+3: no page may contradict another page's account of the same week,
        # every surface narrating a paused/lagging source tells ONE absence story, and a
        # rendered rate carries its n and provisional flag (ADR-105).
        (
            "week_narration_agreement",
            lambda: week_agreement_qa.checks(Check, CONTENT_TRUTH, pt_now, site_base_url=SITE_BASE_URL, budget=census_budget()),
        ),
        ("recall_freshness", lambda: recall_freshness_qa.checks(table, f"{USER_PREFIX}chronicle", Check, CONTENT_TRUTH)),  # #1384
        # #2367: sk is identity, `date` is display — mismatch legal only with the carry-forward marker
        ("chronicle_sk_invariant", lambda: check_chronicle_sk_date_invariant(table, Check, CONTENT_TRUTH)),
        # Blog moved to /story/ in v4: retired, not broken, so it reports PAUSED —
        # visible, never a fault. (#2307 deleted the orphaned check_blog_links
        # implementation this hand-built Check had already replaced.)
        ("blog_links", _blog_links_retired),
    ]


# ---------------------------------------------------------------------------
# Lambda handler
# ---------------------------------------------------------------------------


@audit_mode  # #6747: a `mode: monitoring_audit` event runs only the report-only audit; every other event is unchanged
def lambda_handler(event, context):
    dry_run = is_dry_run(event)
    try:
        run_time = pt_now()
        run_time_str = run_time.strftime("%A, %b %-d at %-I:%M %p PT")
        print(f"[QA] Smoke test starting — {run_time_str}")
        census_budget(reset=True)  # #3615/#4183: disarm; the first census leg builds this invocation's budget

        # #2307: fault-isolated accumulation. A raise inside any one step is
        # reported as a red `sweep:<label>` check; it can no longer cancel the
        # steps after it (16 of 21 sat downstream of check_score_sanity).
        all_checks = []
        # #6340: a deploy-triggered invoke sends {"skip_ai": true} — the reader-truth PROSE JUDGE (the one
        # Bedrock caller in this sweep) reports ⏸ instead of running; every deterministic check, including
        # reader_truth's own two, runs as always. The scheduled nightly carries no flag and runs the judge.
        skip_ai = isinstance(event, dict) and event.get("skip_ai") is True
        for _label, _fn in check_steps():
            if skip_ai and _label == "reader_truth":
                _fn = functools.partial(check_reader_truth, skip_ai=True)
            all_checks += run_isolated(_label, _fn)
        # #4022: close-on-first-live-output — LAST, so a `qa_check` probe reads THIS run's results
        all_checks += run_isolated(
            "closure_proof_probes",
            lambda: closure_probe_qa.check_closure_proof_probes(
                all_checks, table, s3, S3_BUCKET, Check, CONTENT_TRUTH, site_base_url=SITE_BASE_URL, event=event, dry_run=dry_run
            ),
        )

        # #1345 DR-drill hook: an explicit {"synthetic_fail": true} invoke payload
        # injects ONE clearly-labeled synthetic FAIL so the CI smoke→rollback path can
        # be proven by an actual firing in a controlled window (ci-cd.yml passes it
        # only on a `drill_smoke=true` workflow_dispatch). Scheduled/normal invokes
        # carry no flag = zero effect. Self-cleaning: the rollback the drill triggers
        # reverts qa-smoke to its previous zip.
        if isinstance(event, dict) and event.get("synthetic_fail") is True:
            all_checks.append(
                Check("drill:synthetic", "DR Drill", DEPLOY_HEALTH).fail(
                    "SYNTHETIC failure (synthetic_fail invoke flag) — #1345 rollback drill, NOT a real defect"
                )
            )

        html = build_report_html(all_checks, run_time_str)

        fails = [c for c in all_checks if c.passed is False]
        warns = [c for c in all_checks if c.passed is None]
        paused = [c for c in all_checks if c.paused]
        passes = [c for c in all_checks if c.passed is True and not c.paused]

        # #1921: split the failures by partition. Only deploy_health failures are
        # evidence about the deploy in flight, so only they may gate ci-cd's
        # smoke-test job (deploy/lib/smoke_oracle_decision.py reads
        # failed_deploy_health). content_truth failures are NOT muted — they still
        # send the same red email, still land in the log above, still count in the
        # EMF FailCount that monitoring_stack alarms on, and still make the
        # scheduled nightly a failed run. They simply stop reverting code that
        # cannot have caused them and that reverting cannot fix.
        fails_deploy = [c for c in fails if c.partition == DEPLOY_HEALTH]
        fails_content = [c for c in fails if c.partition == CONTENT_TRUTH]

        # #1958: split the warns the same way — through qa_check.split_warns, the
        # one chokepoint both check modules share. Alarmed (novel) warns are what
        # qa-smoke-warnings fires on; chronic warns (the enumerated recurring
        # timing set) stay fully visible here, in the email, and in their own
        # ChronicWarnCount metric, but can no longer hold the alarm red.
        warns_alarmed, warns_chronic = split_warns(all_checks)
        # #5928: persistence. Owner-engagement warnings leave the platform side; the rest advance their streaks.
        warns_platform, warns_engagement = split_owner_engagement(warns_alarmed)
        persistent_ids = store_warn_streaks(
            table, USER_PREFIX + "qa_predict_dark", run_time, {c.name for c in warns_platform}, persist=not dry_run
        )

        # #1610: itemize every fail/warn to the LOG, not just the failure email.
        # The specific failing check used to appear ONLY in the emailed report, so a
        # latched daily FailCount alarm was undiagnosable from CloudWatch without inbox
        # access. Now the check category/name/message rides stdout on any non-clean run
        # (queryable via Logs Insights), matching the existing `[QA]` print convention.
        # Messages carry only freshness/sanity metadata, secret NAMES (already in-repo),
        # and public-dashboard values — no sensitive values.
        # #1921: the partition rides every FAIL line. Which side a failure landed
        # on is the whole question when a rollback did (or did not) fire, and
        # reconstructing it later from the check name is guesswork.
        # #2620: a check whose summary had to CUT text prints that text here, one
        # full line each, immediately beneath its own summary line. The summary
        # stays as scannable as it is today; the detail sits under it, tagged
        # `[QA] DETAIL` so Logs Insights can filter it in or out. Notes are capped
        # at 300 chars upstream and the per-check line count at qa_check's
        # DETAIL_LINE_CAP, so a night WITH findings costs ~10 KB of ingest at
        # worst and a clean night — the overwhelming majority — costs nothing.
        # Not in the email: the failure mail stays a summary, deliberately.
        for c in fails:
            print(f"[QA] FAIL [{c.partition}] {c.category} / {c.name}: {c.message}")
            for line in detail_log_lines(c):
                print(line)
        for c in warns:
            # #1958: the chronic tag rides every WARN line so Logs Insights can
            # tell a recurring timing warn from a novel one without the metric.
            print(f"[QA] WARN [{c.partition}]{' [chronic]' if c.chronic else ''} {c.category} / {c.name}: {c.message}")
            for line in detail_log_lines(c):
                print(line)

        # #1920: a POSITIVE EXECUTION RECEIPT. Check.pause() sets passed=True and
        # printed nothing, so a paused check and a passing one were byte-identical
        # in every recorded signal — that is how `reader_truth` sat budget-paused
        # for 26 consecutive days (2026-07-06 → 08-01) while reporting green, and
        # why its precision could not be measured after the fact. A skipped check
        # and a passing check must never look alike again.
        for c in paused:
            print(f"[QA] PAUSE [{c.partition}] {c.category} / {c.name}: {c.message}")

        # #3501: CAUSE IDENTITY, on every run including a clean one. FailCount is a
        # COUNT, so an alarm on it cannot transition when the cause CHANGES: qa-smoke-
        # failures was lit 09-03 on `cross_surface:weight` and from 09-04 on
        # `reader_truth:frozen_artifacts` in one unbroken episode, and its citation went
        # on saying "CURED and PROVEN LIVE" about the first while the /wrap gate matched
        # by alarm NAME and passed. These two lines are what
        # scripts/check_alarm_citations.py compares a citation's `cause` field against.
        # Emitted for BOTH sides (failures and the alarmed warns) because both have an
        # alarm; chronic warns are excluded for the same reason they are excluded from
        # WarnCount (#1958) — nothing alarms on them.
        print(cause_line("fail", fails))
        print(cause_line("warn", warns_alarmed))
        # #5928: what the alarm now fires on, by id — `-` when nothing has persisted.
        print(f"[QA] PERSISTENT warn {PERSISTENT_WARN_DAYS}d {','.join(persistent_ids) if persistent_ids else '-'}")

        # #1445: emit the EMF summary on EVERY run — including all-green — so
        # the nightly QA layer has a heartbeat and its warnings/failures are
        # queryable metrics, not just the inside of an email nobody reads
        # until it's a failure. See emf_summary_line()'s docstring above.
        print(
            emf_summary_line(
                passed=len(passes),
                warned=len(warns_alarmed),  # #1958: WarnCount = alarmed warns only
                failed=len(fails),
                paused=len(paused),
                timestamp_ms=int(run_time.timestamp() * 1000),
                failed_deploy_health=len(fails_deploy),
                failed_content_truth=len(fails_content),
                warned_chronic=len(warns_chronic),
                warned_persistent=len(persistent_ids),
                warned_owner_engagement=len(warns_engagement),
            )
        )

        # 2026-05-28: only email on real FAILURES. Warnings (sporadic optional
        # sources with no record yesterday) are normal and were firing a yellow
        # email almost every day — pure noise. They remain visible in logs and
        # in the failure email's body when a failure does occur.
        # #1921: `failed` stays the TOTAL — it is the nightly's own verdict and
        # every existing consumer (alarms, the remediation agent, tests) reads it
        # unchanged. The two partitioned counts are ADDITIVE, and only
        # failed_deploy_health gates the pipeline. `paused` names ride along as
        # the #1920 execution receipt, so a caller can tell a green run from a
        # run where the check never executed.
        def _body(emailed, digested=False):
            return json.dumps(
                {
                    "failed": len(fails),
                    "failed_deploy_health": len(fails_deploy),
                    "failed_content_truth": len(fails_content),
                    # `warned` stays the TOTAL (the run's own verdict, unchanged
                    # for existing consumers); `warned_chronic` is ADDITIVE and
                    # names how many of them are the recurring timing class (#1958).
                    "warned": len(warns),
                    "warned_chronic": len(warns_chronic),
                    "paused": sorted(c.name for c in paused),
                    "emailed": emailed,
                    # #5821: ADDITIVE — True when the failures went to the daily digest instead.
                    "digested": digested,
                }
            )

        if not fails:
            print(
                f"[QA] {len(warns)} warning(s) ({len(warns_alarmed)} alarmed, {len(warns_chronic)} chronic), "
                "0 failures — no email (warnings not emailed standalone)"
            )
            return {"statusCode": 200, "body": _body(False)}

        # #5821 (owner ruling 2026-11-15) + #6243 (owner ruling 2026-11-23, "route routine QA and deploy-health
        # information into the existing daily operational digest"): EVERY failing run is one digest line, named by
        # its worst partition so the digest groups the two apart. Nothing about the failure is hidden or softened:
        #   * the rollback is not this email — ci-cd's smoke job reads `failed_deploy_health` from the response body
        #     below (deploy/lib/smoke_oracle_decision.py), unchanged;
        #   * FailCount / DeployHealthFailCount still ride the EMF line above, so qa-smoke-failures still goes red and
        #     the session pre-flight (scripts/boot_brief.py, describe_alarms ALARM) still shows it;
        #   * every [QA] FAIL line is still in /aws/lambda/life-platform-qa-smoke.
        # Immediate escalation for a production outage is the ADR-143 paging set (canary DDB/S3 legs, pipeline dead,
        # tier 3) and the urgent topic's real-time dispatcher — neither reads this email. No qa-smoke check is a
        # security, privacy or publication incident (every DEPLOY_HEALTH check is an MCP / receipt / schema /
        # secret-reference / sweep-integrity probe).
        # If the digest publish fails, the email goes out as before (fail towards delivery).
        ids = ", ".join(f"{c.category}/{c.name}" for c in (fails_deploy + fails_content))
        if fails_deploy:
            digest_name = "qa-smoke: deploy-health failures"
            digest_reason = (
                f"{len(fails_deploy)} deploy-health + {len(fails_content)} content-truth failure(s) "
                f"{run_time.strftime('%b %-d')}: {ids}. Per-check detail: the [QA] FAIL lines in /aws/lambda/life-platform-qa-smoke."
            )
        else:
            digest_name = "qa-smoke: content-truth failures"
            digest_reason = (
                f"{len(fails_content)} content-truth failure(s) {run_time.strftime('%b %-d')}: {ids}. "
                "Per-check detail: the [QA] FAIL lines in /aws/lambda/life-platform-qa-smoke."
            )
        digested = enqueue_digest_line(sns, digest_name, digest_reason, state="FAIL", dry_run=dry_run)
        if digested:
            print(
                f"[QA] Done — {len(fails)} failures ({len(fails_deploy)} deploy_health, {len(fails_content)} content_truth), "
                f"{len(warns)} warnings, digest line queued (no email, #5821/#6243)"
            )
            return {"statusCode": 200, "body": _body(False, digested=True)}

        subject = (
            f"🔴 QA: {len(fails)} failure{'s' if len(fails) > 1 else ''} "
            f"({len(fails_deploy)} deploy-health, {len(fails_content)} content-truth) — {run_time.strftime('%b %-d')}"
        )

        guarded_send_email(
            ses,
            dry_run,
            FromEmailAddress=SENDER,
            Destination={"ToAddresses": [RECIPIENT]},
            Content={
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Html": {"Data": html, "Charset": "UTF-8"}},
                }
            },
        )

        print(
            f"[QA] Done — {len(fails)} failures "
            f"({len(fails_deploy)} deploy_health, {len(fails_content)} content_truth), "
            f"{len(warns)} warnings, email sent"
        )
        return {"statusCode": 200, "body": _body(True)}
    except Exception as e:
        logger.error("lambda_handler failed: %s", e, exc_info=True)
        raise
