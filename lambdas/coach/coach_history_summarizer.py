"""
coach_history_summarizer.py — Coach Intelligence: Weekly History Compressor

QUALITY-CRITICAL — Weekly Lambda that compresses each coach's output history
into a ~500-token compressed state. The compressed state must be sufficient
for the orchestrator to maintain continuity across weeks.

For each coach:
  1. Query all OUTPUT# records (most recent first, limit 20)
  2. Query all open THREAD# records (status=open)
  3. Query active PREDICTION# records (status in pending/confirming/confirmed)
  4. Read CONFIDENCE# records for all subdomains
  5. Read current RELATIONSHIP#state
  6. Read current VOICE#state
  7. Query newest INTERACTION# records (#531: board Q&A; #533: field-note pushback)
  8. Query newest resolved LEARNING# records (#533: prediction outcomes)
  9. Call Haiku to compress into ~500-token summary
  10. Write to COACH#{coach_id} / COMPRESSED#latest

DynamoDB patterns:
  PK=COACH#{coach_id}  SK=OUTPUT#*
  PK=COACH#{coach_id}  SK=THREAD#*
  PK=COACH#{coach_id}  SK=PREDICTION#*
  PK=COACH#{coach_id}  SK=CONFIDENCE#*
  PK=COACH#{coach_id}  SK=RELATIONSHIP#state
  PK=COACH#{coach_id}  SK=VOICE#state
  PK=COACH#{coach_id}  SK=INTERACTION#*  (#531: board Q&A; #533: field-note pushback, episodic)
  PK=COACH#{coach_id}  SK=LEARNING#*  (#533: resolved prediction outcomes, read-only fold-in)
  PK=COACH#{coach_id}  SK=COMPRESSED#latest  (output)

Schedule: Weekly (Sunday 6:00 AM PT / 14:00 UTC via EventBridge)

v1.0.0 — 2026-04-06 (Coach Intelligence)
"""

import json
import logging
import os
from datetime import datetime, timezone

import boto3
from experiment.phase_filter import singleton_visible, with_phase_filter  # ADR-058 / #946 / #1969

# Structured logger
try:
    from common.platform_logger import get_logger

    logger = get_logger("coach-history-summarizer")
except ImportError:
    logger = logging.getLogger("coach-history-summarizer")
    logger.setLevel(logging.INFO)

# ══════════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ══════════════════════════════════════════════════════════════════════════════

REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
S3_BUCKET = os.environ.get("S3_BUCKET", "matthew-life-platform")
# #2195: the USER# partition owner — same env-var idiom every other reader of the
# engagement_state singleton uses (daily_brief, daily_debrief, monday_compass, …).
USER_ID = os.environ.get("USER_ID", "matthew")
from ai.model_routing import model_for  # noqa: E402 — #4770: the one model registry (each route keeps its env override)

AI_MODEL_HAIKU = model_for("coach_narrative.history_summary")
# All coach IDs in the system — derived from the canonical persona registry,
# never re-typed (#2334). The #531 fix below replaced the hand-copied NAME dict
# after it drifted to the RETIRED cast, but this hand-typed id LIST survived it;
# tests/test_coach_roster_set_guard_2334.py now fails any module that grows its
# own copy.
from coach import (
    audience_guard,  # #4213: the stance read is a public-audience slot
    authoritative_grades,  # owner ruling 2026-11-03: LEARNING# read at each call's current grade
    coach_json_schemas as _schemas,  # #4276: structured-output schemas
    coach_presence_gate,  # #4217: the absent-coach gate's shared glue
    narrative_cadence,  # #6748: this job stands down with the narratives it compresses
)
from coach.persona_registry import OPERATIONAL_COACH_IDS
from coach.stance_lint import (  # noqa: F401 — #4217: the lint moved out (module at its size ceiling); _contains_raw_vitals is re-exported for tests/test_coach_stance_engine.py
    claims_change as _claims_change,
    contains_raw_vitals as _contains_raw_vitals,
    keep_plain as _keep_plain,
    keep_plain_aside as _keep_plain_aside,
    retry_is_better as _retry_is_better,
    self_correction as _self_correction,
    vital_hits as _vital_hits,
)

ALL_COACH_IDS = list(OPERATIONAL_COACH_IDS)

# #531: display names/domains come from the canonical persona registry
# (config/personas.json via persona_registry) — the hand-copied dict that used
# to live here had drifted to the RETIRED cast, so every COMPRESSED#/STANCE#
# record carried the wrong byline. One registry, no local copies.
try:
    from coach import persona_registry as _persona_registry
except ImportError:  # pragma: no cover — environment-dependent
    _persona_registry = None


def _coach_meta(coach_id):
    """{display_name, domain} for a coach from the canonical registry."""
    if _persona_registry is not None:
        try:
            p = _persona_registry.resolve(coach_id, s3, S3_BUCKET) or {}
            if p.get("name"):
                return {"display_name": p["name"], "domain": p.get("domain", "unknown")}
        except Exception as e:
            logger.warning("[persona] registry lookup failed for %s: %s", coach_id, e)
    return {"display_name": coach_id, "domain": "unknown"}


# Maximum OUTPUT# records to fetch per coach
MAX_OUTPUT_RECORDS = 20

# Prediction statuses considered "active"
ACTIVE_PREDICTION_STATUSES = {"pending", "confirming", "confirmed"}

# ── #410: bounded compression input ─────────────────────────────────────────
# The compressor used to read EVERY THREAD#/PREDICTION# record in the coach's
# partition and pour all open/active ones into one Haiku prompt — unbounded
# per-coach history flowing into a fixed-size context. It already failed once
# (a coach at 52 threads / 39 predictions truncated mid-compression and served
# a degraded context for weeks); the max_tokens bump to 4000 was the band-aid.
# These bounds supersede it: reads are page/limit-capped, the prompt carries
# the most-recent-N of each class plus an honest rollup line for the rest, and
# a deterministic char budget guards the whole message. Nothing is archived or
# deleted — older records stay in DynamoDB, queryable, and the public track
# record (which reads PREDICTION# independently) is untouched.
MAX_OPEN_THREADS_IN_PROMPT = 15  # most-recently-referenced first
MAX_ACTIVE_PREDICTIONS_IN_PROMPT = 15  # newest first (SK embeds the date)
MAX_PREDICTION_SCAN = 120  # newest PREDICTION# records scanned for active ones
MAX_QUERY_PAGES = 20  # hard stop on any partition pagination
MAX_COMPRESSION_INPUT_CHARS = 24_000  # ≈6k tokens — well inside Haiku's budget
MIN_WINDOW_FLOOR = 5  # the budget guard never shrinks a window below this
# #531: newest public-board Q&A records (INTERACTION#, written by site-api-ai)
# folded into the weekly compression so board answers enter the coach's memory.
# #533: the same SK also carries field-note pushback (broadcast by
# mcp/tools_lifestyle.tool_log_field_note_response) — one shared window covers both.
MAX_INTERACTIONS_IN_PROMPT = 10
# #533: newest resolved LEARNING# records (written by coach_prediction_evaluator)
# folded in read-only — no new write path, this just plumbs an existing record
# type into the compression the coach already sees, so it can reference specific
# calls it got right or wrong instead of only unresolved pending predictions.
MAX_LEARNING_IN_PROMPT = 10

# CloudWatch metrics
_cw = boto3.client("cloudwatch", region_name=REGION)
_LAMBDA_NAME = os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "coach-history-summarizer")
_CW_NAMESPACE = "LifePlatform/AI"

# Backoff delays between retry attempts (seconds)
_BACKOFF_DELAYS = [5, 15, 45]
_MAX_ATTEMPTS = len(_BACKOFF_DELAYS) + 1
_RETRYABLE_CODES = frozenset([429, 500, 502, 503, 504, 529])

# AWS clients
dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_NAME)
s3 = boto3.client("s3", region_name=REGION)
secrets = boto3.client("secretsmanager", region_name=REGION)


# ══════════════════════════════════════════════════════════════════════════════
# SECRET CACHING
# ══════════════════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════


from common.numeric import (
    decimals_to_float as _decimal_to_float,  # noqa: E402,F401
    floats_to_decimal,  # noqa: E402  # canonical float->Decimal (#1207)
)
from common.pacific_time import pacific_today  # #2811: THE Pacific day helper — DATE# keys are Pacific days

# Canonical emitter lives in the layer — local copy removed 2026-06-12.
from common.retry_utils import _emit_token_metrics  # noqa: E402,F401

# #2428: deterministic builders split out to pay the module-size ratchet when the
# compression path joined the ADR-104 gate — same behavior, one home.
from coach.coach_summarizer_support import build_fallback_compressed_state, summarize_track_record  # noqa: E402

# #534: the STANCE# writer joins ADR-104's grounded-generation gate (the named
# fast-follow from ADR-104's honest residual — "the STANCE# writer gate is a
# named fast-follow"). Fails open (gate becomes a no-op) if the shared module
# is somehow missing from the bundle/layer — never blocks stance generation.
try:
    from ai.grounded_generation import allowed_dates, allowed_numbers, grounding_findings, regen_once
    from ai.grounding_gate_params import cycle_gate_params  # #1967 — the cycle anchors, one provider
except ImportError:  # pragma: no cover — environment-dependent
    allowed_dates = allowed_numbers = grounding_findings = regen_once = None

    def cycle_gate_params(generation_date_iso=None):  # type: ignore[misc]
        return {}


# #2195: the #1699 ungrounded-behavioral class joins the stance gate. #2056's census
# left this surface as its ONE genuine residual — the stance pipeline reads only the
# COACH# partition (OUTPUT#/THREAD#/PREDICTION#/CONFIDENCE#/RELATIONSHIP#/VOICE#/
# INTERACTION#/LEARNING#), none of which is a behavior log, so there is nothing already
# in hand to derive a per-generation-date map from and arming it needs a real read.
# The measured cost of that read is ONE eventually-consistent GetItem PER INVOCATION —
# hoisted to the handler and shared by all 8 coaches, so it does not scale with the
# loop — on a weekly cron plus the ≤2/day platform-wide event-refresh cap. See
# `_presence_signal` for the ordering fact that makes it a real map, not a guess.
# Fails open exactly like the gate above: a missing module leaves the class unarmed.
try:
    from ai.behavior_logs import available_logs_from_presence
except ImportError:  # pragma: no cover — environment-dependent
    available_logs_from_presence = None


# R22-SEC-04 (#811): the compression prompt replays stored public-board reader
# questions (INTERACTION#) — delimit that untrusted text as data. Fail-soft to a
# local no-op if the shared module is somehow missing from the bundle.
try:
    from ai.ai_context import wrap_untrusted_reader_text
except ImportError:  # pragma: no cover — environment-dependent

    def wrap_untrusted_reader_text(text):
        return "" if text is None else str(text)


# ADR-141 §4 carve-out screen (#1789). BOTH prompts this module builds serve
# publicly downstream (COMPRESSED#latest feeds the stance; STANCE#latest prose is
# rendered by lambdas/web/site_api_coach.py), so a channel=conversation
# `takeaway` — LLM-authored from Matthew's verbatim answer — must clear the
# deterministic content-absolutes screen before it can enter either one.
# FAIL-CLOSED, unlike the fail-open grounding/untrusted-text shims above: if the
# screen is missing from the bundle we withhold the takeaway, we do not ship it
# unscreened. Privacy gates fail closed; quality gates fail open.
try:
    from coach.coach_calibration import TAKEAWAY_WITHHELD_MARKER, public_prompt_takeaway as _public_prompt_takeaway
except ImportError:  # pragma: no cover — environment-dependent; withhold, never pass through
    TAKEAWAY_WITHHELD_MARKER = "[takeaway withheld — ADR-141 §4 privacy screen]"
    _public_prompt_takeaway = None


def _screened_takeaway(rec):
    """The prompt-ready takeaway for one conversation LEARNING# row (ADR-141 §4).

    Returns the screened text, or the withheld marker when the screen refuses,
    the screen is unavailable, or anything at all goes wrong. Raw `takeaway`
    text has exactly one route into a publicly-served prompt: through here.
    """
    if _public_prompt_takeaway is None:
        return TAKEAWAY_WITHHELD_MARKER
    try:
        return _public_prompt_takeaway(rec)
    except Exception as e:  # noqa: BLE001 — a screen failure withholds, never passes through
        logger.warning("ADR-141 takeaway screen failed (%s) — withholding", e)
        return TAKEAWAY_WITHHELD_MARKER


def _emit_failure_metric():
    """Emit API failure metric to CloudWatch (non-fatal)."""
    try:
        _cw.put_metric_data(
            Namespace=_CW_NAMESPACE,
            MetricData=[
                {
                    "MetricName": "AnthropicAPIFailure",
                    "Dimensions": [{"Name": "LambdaFunction", "Value": _LAMBDA_NAME}],
                    "Value": 1,
                    "Unit": "Count",
                },
                {"MetricName": "AnthropicAPIFailure", "Value": 1, "Unit": "Count"},  # #3260: fleet-wide twin (see common/retry_utils)
            ],
        )
    except Exception as e:
        logger.warning("CloudWatch failure metric emit failed (non-fatal): %s", e)


# ══════════════════════════════════════════════════════════════════════════════
# ANTHROPIC API CALL
# ══════════════════════════════════════════════════════════════════════════════


def _call_haiku(system, user_message, max_tokens=1500, temperature=0.2, schema=None):
    """Call Anthropic Haiku with exponential backoff + CloudWatch metrics.

    Returns parsed JSON dict if the response is valid JSON, otherwise raw text.
    Raises on final failure after all retry attempts.
    """
    body = {
        "model": AI_MODEL_HAIKU,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": [{"role": "user", "content": user_message}],
    }
    if system:
        body["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

    # ADR-062 (2026-05-27): route through retry_utils.call_anthropic_raw (Bedrock).
    from common.retry_utils import call_anthropic_raw

    def _send(b):
        # #6351: the Messages dict goes to the Bedrock transport as-is — no vendor-API Request wrapper.
        return call_anthropic_raw(b)

    # #4276: with `schema`, the reply is requested under `output_config.format` (structured
    # outputs); ai.structured_json.call_json re-sends without it if Bedrock refuses the schema,
    # and keeps the fence-tolerant parse as the fallback. The schemas: coach/coach_json_schemas.py.
    from ai.structured_json import call_json

    return call_json(_send, body, schema=schema, label="coach_history_summarizer")


# ══════════════════════════════════════════════════════════════════════════════
# DYNAMODB OPERATIONS
# ══════════════════════════════════════════════════════════════════════════════


def _get_item(pk, sk):
    """Get a single DynamoDB item. Returns None if not found, hidden, or on error.

    #1969 (#946 class): get_item bypasses the query-level phase filter, so a
    restart's tombstoned singletons (STANCE#latest, VOICE#state,
    RELATIONSHIP#state, COMPRESSED#latest) would keep seeding fresh-cycle
    summaries and stances with the wiped cycle's state. singleton_visible
    mirrors the filter (orchestrator pattern) so the honest fresh-start
    defaults engage instead; records with no phase attribute pass through."""
    try:
        resp = table.get_item(Key={"pk": pk, "sk": sk})
        item = resp.get("Item")
        if not singleton_visible(item):
            return None
        return _decimal_to_float(item)
    except Exception as e:
        logger.warning("get_item(%s, %s) failed: %s", pk, sk, e)
        return None


def _presence_signal():
    """The engagement_state STATE#current record — the #1699 availability map's source (#2195).

    ONE read per INVOCATION, hoisted above the 8-coach loop: the record is platform-wide,
    not per-coach, so the marginal cost of arming the behavioral class on every coach's
    stance is a single GetItem, not eight. Fail-soft to None (class stays unarmed).

    Read through `_get_item` deliberately, not a bare `table.get_item`: engagement_state
    is exactly the kind of singleton a restart wipes and TOMBSTONES (#1895), and
    `singleton_visible` is the #1969 filter that stops a tombstoned record seeding a
    fresh cycle. A stale map is worse than none here for the same reason a guessed one is.

    WHY THE MAP IS REAL ON THE WEEKLY PATH (the ordering fact, not an assumption):
    adaptive-mode writes this record at 16:35 UTC daily and the weekly compression runs
    at 17:00 UTC Sunday — 25 minutes later — so the signal's own `date` equals the
    stance's `as_of` and `available_logs_from_presence` can answer for the generation
    day. On the mid-week event-refresh path (invoked by coach-prediction-evaluator's
    16:00 UTC run, 35 minutes BEFORE adaptive-mode) the record still carries the previous
    day, the derivation answers `LogAvailability.none()`, and the class correctly stays
    dark rather than grading a same-day claim against yesterday's logs. That is the
    designed fail-soft, and `tests/test_stance_behavioral_gate_2195.py` pins both halves.
    """
    return _get_item(f"USER#{USER_ID}#SOURCE#engagement_state", "STATE#current")


def _put_item(item):
    """Write an item to DynamoDB with float-to-Decimal conversion.

    Write-time provenance (phase + cycle, #1233), fail-soft and cached; the item's own
    keys win, so it never breaks the write. #3514 (DA-6) gates it per ROW, not per
    partition — this helper takes an ARBITRARY item. See coach_state_updater._put_item.
    """
    from experiment.phase_taxonomy import experiment_stamp_for

    try:
        table.put_item(Item=floats_to_decimal({**experiment_stamp_for(item.get("pk", ""), item.get("sk", "")), **item}))
        return True
    except Exception as e:
        logger.error("put_item failed for %s/%s: %s", item.get("pk"), item.get("sk"), e)
        return False


def _query_begins_with(pk, sk_prefix, scan_forward=True, limit=None, include_pilot=False, max_pages=MAX_QUERY_PAGES):
    """Query DynamoDB for items with SK beginning with a prefix.

    ADR-058: applies the default-deny phase filter so tombstoned coach records
    (phase=pilot) are hidden. Pass include_pilot=True to see them.
    #410: pagination is hard-capped at max_pages so no partition read is ever
    unbounded — a coach partition growing for years can't balloon this scan.
    """
    from boto3.dynamodb.conditions import Key

    try:
        kwargs = with_phase_filter(
            {
                "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(sk_prefix),
                "ScanIndexForward": scan_forward,
            },
            include_pilot=include_pilot,
        )
        if limit:
            kwargs["Limit"] = limit

        items = []
        pages = 0
        while True:
            resp = table.query(**kwargs)
            items.extend(resp.get("Items", []))
            pages += 1
            # If we have a limit and have enough items, stop paginating
            if limit and len(items) >= limit:
                items = items[:limit]
                break
            if "LastEvaluatedKey" not in resp:
                break
            if max_pages and pages >= max_pages:
                logger.warning("query_begins_with(%s, %s): page cap %d hit — bounded read (#410)", pk, sk_prefix, max_pages)
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

        return _decimal_to_float(items)
    except Exception as e:
        logger.warning("query_begins_with(%s, %s) failed: %s", pk, sk_prefix, e)
        return []


# ══════════════════════════════════════════════════════════════════════════════
# DATA GATHERING
# ══════════════════════════════════════════════════════════════════════════════


def _gather_coach_state(coach_id):
    """Gather all state for a single coach from DynamoDB.

    Returns a dict with all the raw data needed for compression:
      - outputs: recent OUTPUT# records (most recent first, limit 20)
      - open_threads: THREAD# records with status=open
      - active_predictions: PREDICTION# with status in pending/confirming/confirmed
      - confidence_records: all CONFIDENCE# records
      - relationship_state: RELATIONSHIP#state
      - voice_state: VOICE#state
    """
    coach_pk = f"COACH#{coach_id}"

    # 1. Query OUTPUT# records — most recent first (ScanIndexForward=False)
    outputs = _query_begins_with(
        coach_pk,
        "OUTPUT#",
        scan_forward=False,
        limit=MAX_OUTPUT_RECORDS,
    )
    logger.info("Fetched %d OUTPUT# records for %s", len(outputs), coach_id)

    # 2. Query THREAD# records (page-capped), filter to status=open, then
    # window to the most-recently-referenced N (#410). Older open threads are
    # counted for the prompt's rollup line, never silently dropped.
    all_threads = _query_begins_with(coach_pk, "THREAD#")
    open_threads = [t for t in all_threads if t.get("status") == "open"]
    open_threads.sort(key=lambda t: str(t.get("last_referenced", "")), reverse=True)
    open_threads_total = len(open_threads)
    open_threads = open_threads[:MAX_OPEN_THREADS_IN_PROMPT]
    logger.info(
        "Fetched %d THREAD# records for %s (%d open, %d in prompt window)",
        len(all_threads),
        coach_id,
        open_threads_total,
        len(open_threads),
    )

    # 3. Query the NEWEST PREDICTION# records only (#410) — the SK embeds the
    # creation date (PREDICTION#pred_YYYYMMDD_slug) so a reverse bounded query
    # is a true recency window; decided/expired records age out of it naturally
    # while staying in DynamoDB for the track record. Active ones are windowed
    # to the newest N for the prompt.
    scanned_predictions = _query_begins_with(coach_pk, "PREDICTION#", scan_forward=False, limit=MAX_PREDICTION_SCAN)
    active_predictions = [p for p in scanned_predictions if p.get("status") in ACTIVE_PREDICTION_STATUSES]
    active_predictions_total = len(active_predictions)
    active_predictions = active_predictions[:MAX_ACTIVE_PREDICTIONS_IN_PROMPT]
    logger.info(
        "Scanned %d newest PREDICTION# records for %s (%d active, %d in prompt window)",
        len(scanned_predictions),
        coach_id,
        active_predictions_total,
        len(active_predictions),
    )

    # 4. Query all CONFIDENCE# records
    confidence_records = _query_begins_with(coach_pk, "CONFIDENCE#")
    logger.info("Fetched %d CONFIDENCE# records for %s", len(confidence_records), coach_id)

    # 5. Read RELATIONSHIP#state
    relationship_state = _get_item(coach_pk, "RELATIONSHIP#state")

    # 6. Read VOICE#state
    voice_state = _get_item(coach_pk, "VOICE#state")

    # 7. #531: newest public-board interactions (episodic Q&A written back by
    # site-api-ai) — the SK embeds the date, so a reverse bounded query is a
    # true recency window.
    interactions = _query_begins_with(coach_pk, "INTERACTION#", scan_forward=False, limit=MAX_INTERACTIONS_IN_PROMPT)
    logger.info("Fetched %d INTERACTION# records for %s (window %d)", len(interactions), coach_id, MAX_INTERACTIONS_IN_PROMPT)

    # 8. #533: newest resolved prediction outcomes (LEARNING#, written by
    # coach_prediction_evaluator) — read-only fold-in, no new write path. The SK
    # embeds the evaluation date, so a reverse bounded query is a true recency
    # window; the public track record (which reads LEARNING# independently) is
    # untouched.
    learning_outcomes = _gather_learning(coach_id, limit=MAX_LEARNING_IN_PROMPT)
    logger.info("Fetched %d LEARNING# records for %s (window %d)", len(learning_outcomes), coach_id, MAX_LEARNING_IN_PROMPT)

    return {
        "outputs": outputs,
        "open_threads": open_threads,
        "open_threads_total": open_threads_total,
        "active_predictions": active_predictions,
        "active_predictions_total": active_predictions_total,
        "confidence_records": confidence_records,
        "relationship_state": relationship_state,
        "voice_state": voice_state,
        "interactions": interactions,
        "learning_outcomes": learning_outcomes,
    }


# ══════════════════════════════════════════════════════════════════════════════
# COMPRESSION PROMPT
# ══════════════════════════════════════════════════════════════════════════════

COMPRESSION_SYSTEM_PROMPT = (
    "You are a compression engine for an AI coaching system. Your job is to "
    "compress a coach's entire history into a ~500-token summary that another "
    "LLM can use to generate output consistent with everything this coach has "
    "ever said.\n\n"
    "## What to PRESERVE (critical for continuity):\n"
    "- Key analytical positions the coach has taken\n"
    "- Active threads and their current status\n"
    "- Relationship evolution — how the coach relates to Matthew specifically\n"
    "- Recent themes from the last 3-5 outputs\n"
    "- Any corrections or revisions to prior thinking\n"
    "- Prediction track record (confirmed/refuted/pending counts)\n"
    "- Voice pattern observations (overused openings, signature patterns)\n"
    "- Standing recommendations that remain active\n"
    "- Key concerns the coach is currently monitoring\n"
    "- Notable public reader interactions (board Q&A) — positions the coach took "
    "publicly, so future outputs can reference and never contradict them\n"
    "- Matthew's own pushback on the weekly field notes (agreement/disagreement, disputes) — "
    "so future outputs can acknowledge where he pushed back\n"
    "- Resolved prediction outcomes — specific calls confirmed or refuted, so future outputs "
    "can say 'I was right about X' or 'I was wrong about Y' rather than only listing pending calls\n\n"
    "## What to NOT preserve (saves tokens):\n"
    "- Specific daily data values (e.g., 'HRV was 45 on Tuesday')\n"
    "- Full text of prior outputs\n"
    "- Implementation details of recommendations\n"
    "- Resolved threads or expired predictions\n"
    "- Redundant information already captured in structured fields\n\n"
    "## Output Format:\n"
    "Return ONLY valid JSON matching the schema below. No markdown, no "
    "explanation, no preamble.\n\n"
    "Schema:\n"
    "{\n"
    '  "coach_id": "string",\n'
    '  "display_name": "string",\n'
    '  "domain": "string",\n'
    '  "summary": "~500-token compressed narrative of history, positions, '
    'and relationship",\n'
    '  "key_concerns": ["current top concerns"],\n'
    '  "key_recommendations": ["standing recommendations"],\n'
    '  "active_threads": [{"id": "thread_id", "summary": "brief summary"}],\n'
    '  "active_predictions": [{"id": "pred_id", "claim": "claim text", '
    '"status": "pending|confirming|confirmed"}],\n'
    '  "confidence_state": {"subdomain": 0.5},\n'
    '  "recent_themes": ["themes from last 3-5 outputs"],\n'
    '  "positions_taken": ["key analytical positions"],\n'
    '  "corrections_made": ["any revisions to prior thinking"],\n'
    '  "relationship_notes": "how the coach relates to Matthew specifically",\n'
    '  "last_output_date": "YYYY-MM-DD",\n'
    '  "compressed_at": "ISO timestamp"\n'
    "}\n"
)


def _conversational_weight(conf_record):
    """#1787: the conversational pseudo-observation weight on one CONFIDENCE# row, via
    the ONE shared definition in `coach_calibration` (never a second copy of the ADR-141
    split rule). Fail-soft to 0.0 — a grounding string must never fail to render because
    a provenance field is missing or oddly typed."""
    try:
        from coach.coach_calibration import conversational_weight

        return conversational_weight((conf_record or {}).get("conversation_alpha"), (conf_record or {}).get("conversation_beta"))
    except Exception:  # noqa: BLE001 — provenance disclosure is additive, never load-bearing
        return 0.0


def _build_compression_message(coach_id, state):
    """Build the user message for the compression LLM call.

    Assembles all gathered state into a structured prompt that gives the
    LLM everything it needs to produce a high-quality compressed summary.
    """
    meta = _coach_meta(coach_id)
    parts = [
        f"## Coach: {coach_id}",
        f"## Display Name: {meta['display_name']}",
        f"## Domain: {meta['domain']}",
        "",
    ]

    # Output history — include themes, structural fingerprint, and key content signals
    outputs = state.get("outputs", [])
    if outputs:
        parts.append(f"## Recent Outputs ({len(outputs)} records, most recent first)")
        for i, output in enumerate(outputs):
            date = output.get("sk", "").replace("OUTPUT#", "").split("#")[0] if output.get("sk") else "unknown"
            themes = output.get("themes", [])
            threads_opened = output.get("threads_opened", [])
            threads_ref = output.get("threads_referenced", [])
            violations = output.get("anti_pattern_violations", [])
            decision_classes = output.get("decision_classes", [])
            word_count = output.get("word_count", 0)

            parts.append(f"\n### Output {i + 1} — {date}")
            parts.append(f"  Themes: {', '.join(themes) if themes else 'none'}")
            parts.append(f"  Decision classes: {', '.join(decision_classes) if decision_classes else 'none'}")
            parts.append(f"  Threads opened: {', '.join(threads_opened) if threads_opened else 'none'}")
            parts.append(f"  Threads referenced: {', '.join(threads_ref) if threads_ref else 'none'}")
            parts.append(f"  Word count: {word_count}")
            if violations:
                parts.append(f"  Anti-pattern violations: {', '.join(violations)}")

            # Include a truncated content preview for the most recent 5 outputs
            content = output.get("content", "")
            if i < 5 and content:
                preview = content[:300] + "..." if len(content) > 300 else content
                parts.append(f"  Content preview: {preview}")

            # Include structural fingerprint
            fingerprint = output.get("structural_fingerprint", {})
            if fingerprint:
                opening = fingerprint.get("opening_type", "unknown")
                analogy = fingerprint.get("uses_analogy", False)
                parts.append(f"  Opening type: {opening}, uses_analogy: {analogy}")

            # Include predictions made in this output
            predictions_in_output = output.get("predictions_made", [])
            if predictions_in_output:
                parts.append(f"  Predictions made: {json.dumps(predictions_in_output)}")
        parts.append("")
    else:
        parts.append("## Recent Outputs: NONE (new coach, no history)")
        parts.append("")

    # Open threads — windowed (#410): the rollup line keeps the omitted count
    # honest so the compressor knows the window isn't the whole history.
    open_threads = state.get("open_threads", [])
    open_total = state.get("open_threads_total", len(open_threads))
    if open_threads:
        if open_total > len(open_threads):
            parts.append(
                f"## Open Threads (showing the {len(open_threads)} most-recently-referenced "
                f"of {open_total} open; {open_total - len(open_threads)} older open threads "
                f"omitted from this compression — they remain stored and may resurface)"
            )
        else:
            parts.append(f"## Open Threads ({len(open_threads)})")
        for thread in open_threads:
            slug = thread.get("sk", "").replace("THREAD#", "")
            summary = thread.get("summary", "no summary")
            thread_type = thread.get("type", "observation")
            ref_count = thread.get("reference_count", 0)
            last_ref = thread.get("last_referenced", "unknown")
            parts.append(f"  - [{thread_type}] {slug}: {summary} " f"(refs={ref_count}, last_ref={last_ref})")
        parts.append("")
    else:
        parts.append("## Open Threads: NONE")
        parts.append("")

    # Active predictions — windowed (#410), newest first.
    active_preds = state.get("active_predictions", [])
    active_total = state.get("active_predictions_total", len(active_preds))
    if active_preds:
        if active_total > len(active_preds):
            parts.append(
                f"## Active Predictions (showing the {len(active_preds)} newest of "
                f"{active_total} active; {active_total - len(active_preds)} older active "
                f"predictions omitted from this compression — the evaluator still grades them)"
            )
        else:
            parts.append(f"## Active Predictions ({len(active_preds)})")
        for pred in active_preds:
            pred_id = pred.get("prediction_id", pred.get("sk", "").replace("PREDICTION#", ""))
            claim = pred.get("claim_natural", "no claim")
            status = pred.get("status", "pending")
            confidence = pred.get("confidence", 0.5)
            subdomain = pred.get("subdomain", "general")
            parts.append(f"  - [{status}] {pred_id}: {claim} " f"(confidence={confidence}, subdomain={subdomain})")
        parts.append("")
    else:
        parts.append("## Active Predictions: NONE")
        parts.append("")

    # Confidence state
    confidence_records = state.get("confidence_records", [])
    if confidence_records:
        parts.append("## Confidence State (Bayesian)")
        for conf in confidence_records:
            subdomain = conf.get("subdomain", conf.get("sk", "").replace("CONFIDENCE#", ""))
            mean = conf.get("mean_confidence", 0.5)
            sample_size = conf.get("sample_size", 0)
            # #1787 (ADR-105 / ADR-141 §3): `n` is GRADED predictions only, and any
            # conversational pseudo-observation weight folded into the same Beta is
            # DISCLOSED beside it rather than hidden inside it — the same
            # labeled-channel discipline this file already applies to LEARNING# records.
            # Data-only rows (no conversation provenance) render exactly as before.
            conv_w = _conversational_weight(conf)
            n_txt = f"n={sample_size}" + (f", +{conv_w:g} conversational" if conv_w > 0 else "")
            parts.append(f"  - {subdomain}: {mean:.3f} ({n_txt})")
        parts.append("")
    else:
        parts.append("## Confidence State: NONE (uninformed prior)")
        parts.append("")

    # Relationship state
    relationship = state.get("relationship_state")
    if relationship:
        parts.append("## Relationship State")
        # Remove pk/sk from display
        rel_display = {k: v for k, v in relationship.items() if k not in ("pk", "sk")}
        parts.append(f"  {json.dumps(rel_display, indent=2)}")
        parts.append("")
    else:
        parts.append("## Relationship State: NONE (new relationship)")
        parts.append("")

    # Voice state
    voice = state.get("voice_state")
    if voice:
        parts.append("## Voice State")
        recent_openings = voice.get("recent_openings", [])
        overused = voice.get("overused_patterns", [])
        signature = voice.get("signature_patterns_to_reinforce", [])
        anti_patterns = voice.get("anti_patterns", [])
        last_violations = voice.get("last_violations", [])
        parts.append(f"  Recent openings: {recent_openings}")
        if overused:
            parts.append(f"  Overused patterns: {overused}")
        if signature:
            parts.append(f"  Signature patterns: {signature}")
        if anti_patterns:
            parts.append(f"  Anti-patterns: {anti_patterns}")
        if last_violations:
            parts.append(f"  Last violations: {last_violations}")
        parts.append("")
    else:
        parts.append("## Voice State: NONE")
        parts.append("")

    # #531: public-board Q&A (episodic) — what the coach told READERS. Folding
    # these in means a board answer becomes part of the coach's one memory.
    # #533: the same SK/window also carries field-note pushback (Matthew's
    # agreement/disagreement with the weekly field notes, broadcast to every
    # coach since a field note isn't attributable to one domain) — branch on
    # interaction_type so each renders in its own voice.
    interactions = state.get("interactions", [])
    if interactions:
        parts.append(f"## Reader Interactions & Field-Note Pushback ({len(interactions)} newest)")
        for it in interactions:
            sk_parts = str(it.get("sk", "")).split("#")
            date = sk_parts[1] if len(sk_parts) > 1 else "unknown"
            itype = it.get("interaction_type", "board_qa")
            if itype == "field_note_pushback":
                agreement = it.get("agreement") or "unspecified"
                notes = str(it.get("notes", ""))[:300]
                disputed = it.get("disputed") or []
                parts.append(f"  - [{date}] Matthew's field-note response ({it.get('week', '?')}, agreement={agreement}): {notes}")
                if disputed:
                    parts.append(f"    Disputed: {'; '.join(str(d) for d in disputed[:3])}")
            else:
                q = str(it.get("question", ""))[:200]
                a = str(it.get("answer", ""))[:300]
                flag = "" if it.get("grounded", True) else " [answered with a grounding refusal]"
                # R22-SEC-04 (#811): stored reader question is untrusted — delimit as data.
                parts.append(f"  - [{date}]{flag} A reader asked: {wrap_untrusted_reader_text(q)}")
                parts.append(f"    You answered: {a}")
        parts.append("")
    else:
        parts.append("## Reader Interactions & Field-Note Pushback: NONE")
        parts.append("")

    # #533: resolved prediction outcomes (LEARNING# records) — so the coach can
    # reference a specific call it got right or wrong, not just list pending
    # predictions. Read-only fold-in of an already-written record type.
    # #1481: conversation-channel learnings (written by coach_calibration from
    # check-in answers, ADR-141) ride the same SK but render in their OWN
    # section — Matthew's own words are a different evidence class than a
    # graded prediction, and the compression must keep them distinguishable.
    learning_all = state.get("learning_outcomes", [])
    learning_outcomes = [r for r in learning_all if (r.get("channel") or "data") != "conversation"]
    conversation_learnings = [r for r in learning_all if (r.get("channel") or "data") == "conversation"]
    if learning_outcomes:
        parts.append(f"## Prediction Outcomes ({len(learning_outcomes)} newest resolved)")
        for rec in learning_outcomes:
            date = rec.get("date") or str(rec.get("sk", "")).replace("LEARNING#", "").split("#")[0]
            status = str(rec.get("status", "unknown")).upper()
            subdomain = rec.get("subdomain", "general")
            metric = rec.get("metric", "")
            reason = str(rec.get("reason", ""))[:200]
            metric_bit = f", {metric}" if metric else ""
            parts.append(f"  - [{date}] {status} ({subdomain}{metric_bit}): {reason}")
        parts.append("")
    else:
        parts.append("## Prediction Outcomes: NONE")
        parts.append("")

    # #1481: what the coach learned DIRECTLY FROM MATTHEW in check-in
    # conversations — qualitative, self-graded, channel=conversation. Distinct
    # from the data-derived verdicts above; never part of any hit rate.
    if conversation_learnings:
        parts.append(
            f"## Conversation Learnings ({len(conversation_learnings)} newest — from Matthew's own check-in answers, NOT data-derived)"
        )
        for rec in conversation_learnings:
            date = rec.get("date") or str(rec.get("sk", "")).replace("LEARNING#", "").split("#")[0]
            subdomain = rec.get("subdomain", "general")
            direction = rec.get("confidence_direction", "hold")
            # ADR-141 §4 (2026-07-26 hardening, corrected + completed by #1789):
            # this prompt's output (COMPRESSED#/STANCE#) feeds PUBLIC surfaces, so
            #   * `answer_quote` — Matthew's verbatim words — never enters the prompt
            #     at all. THAT leakage class is structurally impossible; the quote
            #     stays in the private LEARNING# row for Matthew's own audit.
            #   * `takeaway` — the coach's own synthesis — rides the §3 grounding
            #     carve-out, but only through the deterministic screen. The original
            #     hardening comment claimed "numeric-only gates" made the whole class
            #     safe; they inspect digits, not semantics, so the takeaway's only
            #     barrier was the generating model's discretion. Now it is code.
            takeaway = _screened_takeaway(rec)
            checkin_ref = rec.get("checkin_id", "")
            parts.append(f"  - [{date}] ({subdomain}, confidence {direction}) {takeaway} (checkin {checkin_ref})")
        parts.append("")

    parts.append(
        "Compress all the above into a ~500-token summary following the JSON "
        "schema exactly. The summary field should be a dense narrative that "
        "captures the coach's analytical identity, relationship with Matthew, "
        "and continuity-critical information. Return ONLY valid JSON."
    )

    return "\n".join(parts)


# ══════════════════════════════════════════════════════════════════════════════
# COMPRESSION LOGIC
# ══════════════════════════════════════════════════════════════════════════════


def _build_fallback_compressed_state(coach_id, state):
    """Thin binder — the structural fallback lives in coach_summarizer_support (#2428)."""
    return build_fallback_compressed_state(coach_id, _coach_meta(coach_id), state)


def _build_bounded_compression_message(coach_id, state):
    """#410: build the compression message inside MAX_COMPRESSION_INPUT_CHARS.

    The windows in _gather_coach_state already bound the normal case; this is
    the deterministic backstop for pathological record sizes (a thread with a
    huge summary, oversized voice state). If the message exceeds the budget,
    the thread/prediction windows are halved (never below MIN_WINDOW_FLOOR)
    and the message rebuilt — each shrink is logged, and the rollup lines keep
    the omitted counts honest. Guaranteed to terminate at the floors."""
    working = dict(state)
    message = _build_compression_message(coach_id, working)
    while len(message) > MAX_COMPRESSION_INPUT_CHARS:
        threads = working.get("open_threads", [])
        preds = working.get("active_predictions", [])
        if len(threads) <= MIN_WINDOW_FLOOR and len(preds) <= MIN_WINDOW_FLOOR:
            logger.warning(
                "compression input for %s still %d chars at window floor — sending as-is (output budget still holds)",
                coach_id,
                len(message),
            )
            break
        working["open_threads"] = threads[: max(MIN_WINDOW_FLOOR, len(threads) // 2)]
        working["active_predictions"] = preds[: max(MIN_WINDOW_FLOOR, len(preds) // 2)]
        logger.warning(
            "compression input for %s over budget (%d > %d chars) — shrinking windows to %d threads / %d predictions (#410)",
            coach_id,
            len(message),
            MAX_COMPRESSION_INPUT_CHARS,
            len(working["open_threads"]),
            len(working["active_predictions"]),
        )
        message = _build_compression_message(coach_id, working)
    return message


# #2428: prose-bearing fields the compression gate checks — the #534
# _STANCE_PROSE_FIELDS decision applied to the compression: bookkeeping
# (ids, timestamps, the derived confidence_state numbers) is excluded so a
# compressed_at timestamp can never read as a fabricated number.
_COMPRESSED_PROSE_FIELDS = (
    "summary",
    "key_concerns",
    "key_recommendations",
    "active_threads",
    "active_predictions",
    "recent_themes",
    "positions_taken",
    "corrections_made",
    "relationship_notes",
)


def _compressed_prose_blob(compressed):
    """JSON blob of only the compression's prose-bearing fields, for the ADR-104 gate."""
    return json.dumps({k: compressed.get(k) for k in _COMPRESSED_PROSE_FIELDS}, default=str)


def _finalize_compressed(result, coach_id, meta, state, now_iso):
    """Defaults + deterministic derivations on a raw LLM compression.

    Shared by the first-pass call and the #2428 gate's corrective regen, so a
    retry is finalized identically to the draft it replaces.
    """
    result.setdefault("coach_id", coach_id)
    result.setdefault("display_name", meta["display_name"])
    result.setdefault("domain", meta["domain"])
    result.setdefault("summary", "")
    result.setdefault("key_concerns", [])
    result.setdefault("key_recommendations", [])
    result.setdefault("active_threads", [])
    result.setdefault("active_predictions", [])
    result.setdefault("confidence_state", {})
    result.setdefault("recent_themes", [])
    result.setdefault("positions_taken", [])
    result.setdefault("corrections_made", [])
    result.setdefault("relationship_notes", "")
    result.setdefault("last_output_date", None)
    result["compressed_at"] = now_iso

    # If LLM didn't populate confidence_state, derive from records
    if not result["confidence_state"]:
        for conf in state.get("confidence_records", []):
            subdomain = conf.get("subdomain", conf.get("sk", "").replace("CONFIDENCE#", ""))
            mean = conf.get("mean_confidence", 0.5)
            result["confidence_state"][subdomain] = round(mean, 3)

    # If LLM didn't populate last_output_date, derive from outputs
    if not result["last_output_date"]:
        outputs = state.get("outputs", [])
        if outputs:
            sk = outputs[0].get("sk", "")
            if sk.startswith("OUTPUT#"):
                result["last_output_date"] = sk.replace("OUTPUT#", "").split("#")[0]
    return result


def _apply_compression_gate(coach_id, meta, state, user_message, result, presence_signal=None):
    """#2428: the ADR-104 grounded-generation gate joins the COMPRESSED#latest writer.

    The compression was this module's ungated half — the stance path is gated by
    _apply_grounding_gate below — while its output replays into board-answer
    prompt assembly (site_api_ai_lambda._coach_memory_bits): an internal input
    laundered into a reader surface. Same idiom as the stance gate, deliberately:
    the allow-list comes from the compression's OWN inputs (`user_message` —
    exactly what the model saw), the cycle anchors arm the phase-aware classes
    (#1691/#1897), the #2195 presence-derived availability map arms the #1699
    behavioral class, and there is ONE corrective regen via the shared regen_once
    harness. Findings that survive the regen are returned to the caller, which
    HOLDS: the previous COMPRESSED#latest is kept (write skipped), or the
    deterministic structural fallback stands in when there is no prior — a
    compression that still cites an untraceable number is never written.
    Fail-open when the shared module is unavailable, matching the stance gate.
    """
    if grounding_findings is None or regen_once is None or allowed_numbers is None:
        return result, []  # shared module unavailable — fail-open, matches its own design

    allowed = allowed_numbers(user_message)
    _dates = allowed_dates(user_message) if allowed_dates is not None else None
    # The compression's generation date is its own compressed_at — same weekly-run
    # ordering fact as the stance (`_presence_signal`), so the map is real here too.
    _logs = (
        available_logs_from_presence(presence_signal, str(result.get("compressed_at", ""))[:10])
        if (presence_signal and available_logs_from_presence is not None)
        else None
    )
    holder = {"latest": result}

    def _findings_fn(text):
        return grounding_findings(
            text,
            facts=None,
            allowed=allowed,
            allowed_dates=_dates,
            available_logs=_logs,
            **cycle_gate_params(),
        )

    def _regen_fn(correction):
        retry = _call_haiku(
            system=COMPRESSION_SYSTEM_PROMPT,
            schema=_schemas.COMPRESSION_OUTPUT_SCHEMA,
            user_message=user_message + "\n\n" + correction,
            max_tokens=4000,
            temperature=0.2,
        )
        if not isinstance(retry, dict):
            return ""
        holder["latest"] = _finalize_compressed(retry, coach_id, meta, state, result.get("compressed_at"))
        return _compressed_prose_blob(holder["latest"])

    _best_text, findings, corrected = regen_once(
        _compressed_prose_blob(result), _findings_fn, _regen_fn, surface=f"coach_history_compress:{coach_id}"
    )
    best = holder["latest"] if corrected else result
    return best, findings


def _compress_coach(coach_id, state, presence_signal=None):
    """Compress a single coach's history via Haiku LLM call.

    Returns the compressed state dict ready for DynamoDB write.
    Falls back to structural-only compression if the LLM call fails.

    #2428: the result passes the module's own ADR-104 gate before it can be
    written; on surviving findings the caller receives the PRIOR compressed
    state marked `_held` (write skipped) or, with no prior, the deterministic
    structural fallback. `presence_signal` arms the #1699 behavioral class,
    exactly as on the stance path (omitted => unarmed, unchanged).
    """
    meta = _coach_meta(coach_id)
    now_iso = datetime.now(timezone.utc).isoformat()

    # Build the compression prompt inside the deterministic input budget (#410)
    user_message = _build_bounded_compression_message(coach_id, state)

    try:
        result = _call_haiku(
            system=COMPRESSION_SYSTEM_PROMPT,
            schema=_schemas.COMPRESSION_OUTPUT_SCHEMA,
            user_message=user_message,
            # 2026-06-29: was 1500 — too small once threads/predictions accrued.
            # A rich coach (50+ threads, 40+ predictions) produces a compressed
            # JSON that exceeded 1500 tokens, truncated mid-object, never emitted
            # the closing ```json fence, failed to parse, and EVERY coach silently
            # fell back to a structural-only stub — degrading the orchestrator's
            # context AND blocking the stance engine (which won't ground on a
            # fallback). 4000 gives headroom; you only pay for tokens generated.
            # (Same failure mode + fix as the orchestrator's 2000→6000 bump.)
            # #410 superseded the growth side of this band-aid: the INPUT is now
            # bounded (windowed threads/predictions + the char budget above), so
            # the summary size no longer scales with experiment tenure.
            max_tokens=4000,
            temperature=0.2,
        )

        if not isinstance(result, dict):
            logger.warning("LLM returned non-dict for %s compression — using fallback", coach_id)
            return _build_fallback_compressed_state(coach_id, state)

        result = _finalize_compressed(result, coach_id, meta, state, now_iso)

        logger.info(
            "Compressed %s — summary=%d chars, concerns=%d, recs=%d, threads=%d, preds=%d",
            coach_id,
            len(result.get("summary", "")),
            len(result.get("key_concerns", [])),
            len(result.get("key_recommendations", [])),
            len(result.get("active_threads", [])),
            len(result.get("active_predictions", [])),
        )

        # #2428: the compression joins the module's ADR-104 gate before the
        # COMPRESSED#latest write — this output replays into board-answer prompts
        # (site_api_ai_lambda._coach_memory_bits), so it is a reader surface's input.
        result, findings = _apply_compression_gate(coach_id, meta, state, user_message, result, presence_signal=presence_signal)
        if findings:
            prior = _get_item(f"COACH#{coach_id}", "COMPRESSED#latest")
            logger.warning(
                "[compression] %s ADR-104 gate still failing after regen (%d finding(s)) — %s",
                coach_id,
                len(findings),
                "holding prior COMPRESSED#latest" if prior else "no prior to hold — structural fallback",
            )
            if prior:
                return {**prior, "_held": True}
            return _build_fallback_compressed_state(coach_id, state)
        result["grounding_gated"] = True
        return result

    except Exception as e:
        logger.error("LLM compression failed for %s: %s — using fallback", coach_id, e)
        return _build_fallback_compressed_state(coach_id, state)


def _write_compressed_state(coach_id, compressed):
    """Write the compressed state to DynamoDB at COMPRESSED#latest."""
    item = {
        "pk": f"COACH#{coach_id}",
        "sk": "COMPRESSED#latest",
        **compressed,
    }
    success = _put_item(item)
    if success:
        logger.info("Wrote COMPRESSED#latest for %s", coach_id)
    else:
        logger.error("Failed to write COMPRESSED#latest for %s", coach_id)
    return success


# ══════════════════════════════════════════════════════════════════════════════
# STANCE ENGINE — the coach-opinion: an evolving, evidence-derived read of Matthew
# ══════════════════════════════════════════════════════════════════════════════
#
# A stance is the coach's CURRENT read of Matthew in this coach's domain — what it
# is focused on now, what it has set aside, and how that read has CHANGED as
# evidence accrued. It is grounded ONLY in the coach's own already-validated
# artifacts (the compressed history's positions/corrections, the scored track
# record, the prior stance) — never in raw physiological values — so it sidesteps
# the daily-narrative fabrication frontier by construction. It REPLACES the
# hand-authored weight-band ladder as the public "read of him" (the ladder stays a
# silent fallback in site_api_coach._stance_block).

# Patterns the stance must NEVER fabricate — it speaks to *thinking*, not
# measurements. A hit drives a single strict regeneration; a residual hit sets a
# grounding flag the render/Sentinel can see.
STANCE_SYSTEM_PROMPT = (
    "You maintain the evolving STANCE of one AI health coach toward the person they coach "
    "(Matthew). A stance is the coach's current *read* of him IN THIS COACH'S DOMAIN — what the "
    "coach is focused on now, what it has set aside for now, where it thinks he is in this "
    "domain's progression, and HOW that read has changed as evidence accrued.\n\n"
    "## Ground truth (your stance must FOLLOW from these — provided in the user message):\n"
    "- The coach's compressed history: positions taken, key concerns, corrections made, "
    "relationship notes, recent themes.\n"
    "- The coach's scored track record: predictions confirmed/refuted, an overall hit-rate, "
    "per-subdomain confidence.\n"
    "- The coach's PREVIOUS stance (may be absent on the first run).\n\n"
    "## ABSOLUTE RULES:\n"
    "- Speak to the coach's THINKING — positions, focus, what changed and why. This is an "
    "OPINION, not a data readout.\n"
    "- NEVER invent or cite raw physiological numbers — no HRV in ms, no RHR/recovery/sleep "
    "values, no weights, no calorie counts, no percentages. Name the PATTERN or the PREDICTION, "
    "never a number.\n"
    "- This includes TARGETS and GAPS-TO-TARGET, even accurate ones: say 'running well short of the "
    "protein target I want to see', NOT '26% short of 190g'. Express every quantity as a qualitative "
    "pattern (short / on-track / climbing / stalled) — a stance is an opinion, never a readout.\n"
    "- 'how_my_read_changed' must describe a REAL change grounded in 'corrections_made' or a "
    "genuine shift versus the previous stance. If nothing genuinely changed — or there is no "
    "previous stance — return an empty string.\n"
    "- 'stage' is a domain-appropriate sense of where he is in THIS domain's progression, derived "
    "from your read — NOT from his bodyweight.\n"
    "- Write in the FIRST PERSON ('I'). You ARE this coach. This read is SERVED TO SITE VISITORS: refer to "
    "him in the THIRD person (Matthew / he / his), never 'you', never a name-as-salutation. Plain words (no "
    "EWMA, autocorrelation, etiology, gate). One paragraph; first sentence at most 25 words.\n"
    "- 'focused_on_now' and 'set_aside_for_now' are printed word for word for a GENERAL READER: a friend with no "
    "training in this field. Each item is ONE short phrase in everyday words, at most 12 words and 80 characters, "
    "with no specialist term and no long technical word. Say 'whether more protein helps his deep sleep', NOT "
    "'protein stabilization as a mechanistic lever for slow-wave architecture'; 'whether easy cardio shows up in "
    "his training log', NOT 'Zone 2 volume as the predictor of adenosine-driven change'. At most 4 items in each "
    "list. An item that is not plain is not shown at all.\n\n"
    "## Output — return ONLY valid JSON, no markdown, no preamble:\n"
    "{\n"
    '  "headline_read": "one tight paragraph: my current read of him, in my domain",\n'
    '  "focused_on_now": ["a short plain phrase: what I care most about right now (evidence-derived)"],\n'
    '  "set_aside_for_now": ["a short plain phrase: what I am deliberately not chasing yet"],\n'
    '  "stage": {"label": "short domain-appropriate stage name", "rationale": "why this stage, from my read"},\n'
    '  "how_my_read_changed": "the genuine evolution vs my prior stance, or \\"\\" if nothing changed",\n'
    '  "confidence_note": "how sure I am, grounded in my track record",\n'
    '  "evidence_basis": ["the positions/predictions/threads this read rests on"]\n'
    "}\n"
)

_STANCE_FIELDS = {
    "headline_read": "",
    "focused_on_now": [],
    "set_aside_for_now": [],
    "stage": {},
    "how_my_read_changed": "",
    "confidence_note": "",
    "evidence_basis": [],
}


def _gather_learning(coach_id, limit=40):
    """Most-recent resolved LEARNING# verdicts (the coach's scored track record).

    Shared by the stance engine's grounding (below) and, since #533, the main
    compression gather (_gather_coach_state) — same records, two callers.
    """
    raw = _query_begins_with(f"COACH#{coach_id}", "LEARNING#", scan_forward=False, limit=limit)
    return authoritative_grades.reconcile_from_table(table, coach_id, raw)[0]  # owner ruling 2026-11-03: CURRENT grades


def _summarize_track_record(learning, confidence_records):
    """Thin binder — the rollup lives in coach_summarizer_support (#2428 split).

    Keeps the module-local ADR-141 screen as the ONLY takeaway route: the support
    module receives `_screened_takeaway` as a callable, never raw takeaway text.
    """
    return summarize_track_record(learning, confidence_records, _screened_takeaway)


def _build_stance_message(coach_id, compressed, track, prior_stance):
    """Assemble the grounding the stance LLM call reasons from."""
    meta = _coach_meta(coach_id)
    grounding = {
        "coach": meta["display_name"],
        "domain": meta["domain"],
        "compressed_history": {
            "summary": compressed.get("summary", ""),
            "positions_taken": compressed.get("positions_taken", []),
            "key_concerns": compressed.get("key_concerns", []),
            "corrections_made": compressed.get("corrections_made", []),
            "relationship_notes": compressed.get("relationship_notes", ""),
            "recent_themes": compressed.get("recent_themes", []),
        },
        "track_record": track,
        "previous_stance": (
            {
                "headline_read": prior_stance.get("headline_read", ""),
                "stage": prior_stance.get("stage", {}),
                "focused_on_now": _keep_plain(prior_stance),  # #4649: an old jargon item must not anchor the new list
                "as_of": prior_stance.get("as_of"),
            }
            if prior_stance
            else None
        ),
    }
    conversation_note = ""
    if (track or {}).get("conversation_learnings", {}).get("count"):
        conversation_note = (
            "The track record's `conversation_learnings` are what you learned from Matthew's OWN WORDS in "
            "check-in conversations (channel=conversation, ADR-141) — treat them as qualitative evidence, "
            "distinct from your data-derived prediction verdicts, and never conflate the two.\n\n"
        )
    concession_note = ""
    if (track or {}).get("standing_concessions", {}).get("count"):
        concession_note = (
            "The track record's `standing_concessions` are docket disputes you LOST (#1386) — the "
            "resolution criterion you agreed to at open was graded by deterministic code against real "
            "data. If your stance touches one of those topics you MUST cite the concession (its date "
            "and what you conceded) rather than restating the losing position; concessions are on the "
            "record and are never relitigated.\n\n"
        )
    return (
        f"## Coach: {meta['display_name']} ({meta['domain']})\n\n"
        "Form your CURRENT stance toward Matthew from this grounding. If there is no previous "
        'stance, "how_my_read_changed" MUST be an empty string.\n\n'
        f"{conversation_note}"
        f"{concession_note}"
        f"{json.dumps(grounding, indent=2, default=str)}"
    )


def _sanitize_stance(stance, compressed, prior_stance):
    """Blank an ungrounded evolution claim. First run => no change is possible.

    A change claim is grounded only when the coach logged a correction or its stage
    actually shifted versus the prior stance — otherwise it's narrative invention.
    """
    if prior_stance is None:
        stance["how_my_read_changed"] = ""
        return stance
    changed = stance.get("how_my_read_changed") or ""
    if changed and _claims_change(changed):
        stage_now = (stance.get("stage") or {}).get("label")
        stage_prior = (prior_stance.get("stage") or {}).get("label")
        grounded = bool(compressed.get("corrections_made")) or (stage_now and stage_now != stage_prior)
        if not grounded:
            logger.info("[stance] dropping ungrounded change claim for %s", stance.get("coach_id"))
            stance["how_my_read_changed"] = ""
    return stance


# #534: prose-bearing fields the ADR-104 gate actually checks. Deliberately
# excludes as_of/generated_at/coach_id/display_name/domain — those are
# bookkeeping, not claims, and their timestamps (e.g. "12:34:56") would read as
# fabricated numbers to a naive whole-dict scan.
_STANCE_PROSE_FIELDS = tuple(_STANCE_FIELDS)  # every stance field is prose (same keys, same order)


def _stance_prose_blob(stance):
    """JSON blob of only the stance's prose-bearing fields, for the ADR-104 gate."""
    return json.dumps({k: stance.get(k) for k in _STANCE_PROSE_FIELDS}, default=str)


def _apply_grounding_gate(coach_id, meta, compressed, prior_stance, user_message, result, presence_signal=None):
    """#534: the ADR-104 grounded-generation gate joins the STANCE# writer.

    grounding_findings() runs the shared allow-list number check over the
    stance's PROSE fields only (never bookkeeping timestamps). One corrective
    regen via the shared regen_once harness — exactly the analyzer/field_notes
    pattern, reused rather than reinvented. Findings that survive the one
    regen are returned to the caller, which fail-keep-priors: a stance that
    still cites an ungrounded number is never written over a good one.

    #2195: the #1699 ungrounded-behavioral class arms here too. The stance is a
    second-person surface about Matthew BY PROMPT RULE (until #4213 moved it to the
    public third-person register — see the #1699 note in test_stance_behavioral_gate_2195), and the prompt asks for "what I care most about
    right now" — so a same-day completed-action claim ("you logged your meals today")
    is a shape this surface really can emit, and it is precisely the claim class no
    number or date gate can see. `presence_signal` is the engagement_state record the
    caller read once for the whole invocation; the map is keyed to the stance's own
    `as_of` (the generation date). Coverage is partial and DECLARED — food/training/
    journal are answerable from that record, steps and the eating window are not, and
    an unanswerable category stays UNKNOWN rather than being reported absent (ADR-104
    behavioral-absence semantics; a guessed map is worse than none). Omitted, or read
    back empty/tombstoned, the class stays unarmed exactly as before #2195.
    """
    if grounding_findings is None or regen_once is None or allowed_numbers is None:
        return result, []  # shared module unavailable — fail-open, matches its own design

    allowed = allowed_numbers(user_message)
    # #1967: the stance's allow-list source (`user_message`) is exactly what the model
    # saw, so the date gate is built from the same material; the cycle anchors arm the
    # phase-aware classes (#1691/#1897) — a stance that narrates a stale "Day N" or a
    # cycle-9 starting weight is the same failure class as a fabricated number.
    _dates = allowed_dates(user_message) if allowed_dates is not None else None
    # #2195: the availability map, derived once per stance from the record the handler
    # already read. `as_of` is the stance's own generation date, set before this call.
    _logs = (
        available_logs_from_presence(presence_signal, result.get("as_of"))
        if (presence_signal and available_logs_from_presence is not None)
        else None
    )
    holder = {"latest": result}

    def _findings_fn(text):
        return grounding_findings(
            text,
            facts=None,
            allowed=allowed,
            allowed_dates=_dates,
            available_logs=_logs,
            **cycle_gate_params(),
        )

    def _regen_fn(correction):
        strict_message = user_message + "\n\n" + correction
        retry = _call_haiku(
            system=STANCE_SYSTEM_PROMPT, user_message=strict_message, max_tokens=1400, temperature=0.2, schema=_schemas.STANCE_OUTPUT_SCHEMA
        )
        if not isinstance(retry, dict):
            return ""
        for field, default in _STANCE_FIELDS.items():
            retry.setdefault(field, default() if callable(default) else default)
        retry["coach_id"] = coach_id
        retry["display_name"] = meta["display_name"]
        retry["domain"] = meta["domain"]
        retry["as_of"] = result.get("as_of")
        retry["generated_at"] = result.get("generated_at")
        _sanitize_stance(retry, compressed, prior_stance)
        holder["latest"] = retry
        return _stance_prose_blob(retry)

    text = _stance_prose_blob(result)
    _best_text, findings, corrected = regen_once(text, _findings_fn, _regen_fn, surface=f"coach_stance:{coach_id}")
    best = holder["latest"] if corrected else result
    best["grounding_flag"] = _vital_hits(best) > 0
    return best, findings


def _generate_stance(coach_id, compressed, track, prior_stance, event_context=None, presence_signal=None):
    """Generate one coach's evolving stance via a grounded Haiku call.

    Self-corrects ONCE if raw vitals leak (mirrors ai_expert_analyzer), then
    runs the ADR-104 grounded-generation gate (#534). Returns the stance dict
    (which may carry residual "_adr104_findings" for the caller's fail-keep-
    prior decision), or None on a hard failure (caller treats a missing stance
    as fail-soft — the public render keeps the ladder fallback).

    event_context (#534, optional): {"type": ..., "detail": ...} — a
    deterministic, already-computed description of the significant event that
    triggered a mid-week refresh (never LLM-generated, never raw numbers) so
    the model has something concrete to react to without inventing anything.

    presence_signal (#2195, optional): the invocation-scoped engagement_state read
    that arms the #1699 ungrounded-behavioral class. Omitted ⇒ unarmed, unchanged.
    """
    meta = _coach_meta(coach_id)
    now_iso = datetime.now(timezone.utc).isoformat()
    today = pacific_today()

    user_message = _build_stance_message(coach_id, compressed, track, prior_stance)
    if event_context:
        user_message += (
            "\n\n## A significant event was just detected in your domain (deterministic, "
            f"not LLM-generated): {event_context.get('type', 'event')} — {event_context.get('detail', '')}\n"
            "Only reflect this in 'how_my_read_changed' if it genuinely shifts your read; "
            "otherwise proceed with your normal analysis."
        )
    result = _call_haiku(
        system=STANCE_SYSTEM_PROMPT, user_message=user_message, max_tokens=1400, temperature=0.3, schema=_schemas.STANCE_OUTPUT_SCHEMA
    )
    if not isinstance(result, dict):
        logger.warning("[stance] LLM returned non-dict for %s — skipping stance this run", coach_id)
        return None

    # Self-correct once if the read leaked raw numbers or wrote a watch item that is not plain (#4649).
    strict = _self_correction(result)
    if strict:
        strict = user_message + strict
        retry = _call_haiku(
            system=STANCE_SYSTEM_PROMPT, user_message=strict, max_tokens=1400, temperature=0.2, schema=_schemas.STANCE_OUTPUT_SCHEMA
        )
        if _retry_is_better(retry, result):
            result = retry

    for field, default in _STANCE_FIELDS.items():
        result.setdefault(field, default() if callable(default) else default)
    result["coach_id"] = coach_id
    result["display_name"] = meta["display_name"]
    result["domain"] = meta["domain"]
    result["as_of"] = today
    result["generated_at"] = now_iso

    _sanitize_stance(result, compressed, prior_stance)

    # #534: ADR-104 gate — one corrective regen, fail-keep-prior on the caller.
    result, adr104_findings = _apply_grounding_gate(
        coach_id, meta, compressed, prior_stance, user_message, result, presence_signal=presence_signal
    )
    result["_adr104_findings"] = adr104_findings
    if result.get("grounding_flag"):
        logger.warning("[stance] %s retains raw-vital citations after correction — flagged", coach_id)
    return result


def _write_stance(coach_id, stance):
    """Persist STANCE#{date} (immutable history) + STANCE#latest (the live pointer)."""
    # #4213: `headline_read` is served to site visitors on /coaching/by-coach/, so it is
    # persisted through the audience guard — an owner-directed read is held EMPTY. The
    # guard runs HERE, at write, not before the ADR-104 gate: the gate must grade what
    # the model actually wrote (the #1699 behavioral class reads second-person slips).
    stance = dict(stance, headline_read=audience_guard.reader_safe(stance.get("headline_read"), coach_id, logger) or "")
    # #4649: the watch list is printed word for word, so only its plain items are stored (coach.plain_words).
    aside = _keep_plain_aside(stance)  # #4714: the set-aside list is printed too
    stance["focused_on_now"], stance["set_aside_for_now"] = _keep_plain(stance, coach_id, logger), aside
    date = stance.get("as_of")
    ok_hist = _put_item({"pk": f"COACH#{coach_id}", "sk": f"STANCE#{date}", **stance})
    ok_latest = _put_item({"pk": f"COACH#{coach_id}", "sk": "STANCE#latest", **stance})
    if ok_hist and ok_latest:
        logger.info("Wrote STANCE#%s + STANCE#latest for %s", date, coach_id)
    return ok_hist and ok_latest


def _run_stance(coach_id, compressed, state, trigger="weekly", event_context=None, presence_signal=None):
    """Gather track record + prior stance, generate, and persist. Returns a result
    dict for the handler summary. Fail-soft — never raises into the compression loop.

    trigger (#534): "weekly" for the Sunday batch, "event:<type>" for a
    mid-week single-coach refresh — persisted on the STANCE# record so
    _event_refresh_count_today (coach_prediction_evaluator.py) can enforce the
    platform-wide daily cap without a new DDB item type.
    """
    if compressed.get("_fallback"):
        return {"written": False, "reason": "compression_fallback"}
    try:
        track = _summarize_track_record(_gather_learning(coach_id), state.get("confidence_records", []))
        prior_stance = _get_item(f"COACH#{coach_id}", "STANCE#latest")
        stance = _generate_stance(coach_id, compressed, track, prior_stance, event_context=event_context, presence_signal=presence_signal)
        if not stance:
            return {"written": False, "reason": "generation_failed"}

        adr104_findings = stance.pop("_adr104_findings", [])
        if adr104_findings:
            # Fail-keep-prior (#534/ADR-104): never overwrite a grounded stance
            # (or write a first-ever ungrounded one) with a draft that still
            # cites a number the platform can't trace to its own data.
            reason = "adr104_gate_failed_kept_prior" if prior_stance else "adr104_gate_failed_no_prior"
            logger.warning(
                "[stance] %s ADR-104 gate still failing after regen (%d finding(s)) — %s",
                coach_id,
                len(adr104_findings),
                "keeping prior stance" if prior_stance else "no prior to keep, skipping write",
            )
            return {"written": False, "reason": reason, "adr104_findings": len(adr104_findings)}

        stance["trigger"] = trigger
        written = _write_stance(coach_id, stance)
        return {
            "written": written,
            "stage": (stance.get("stage") or {}).get("label"),
            "evolved": bool(stance.get("how_my_read_changed")),
            "grounding_flag": stance.get("grounding_flag", False),
            "trigger": trigger,
        }
    except Exception as e:
        logger.error("[stance] generation failed for %s (non-fatal): %s", coach_id, e)
        return {"written": False, "error": str(e)}


# ══════════════════════════════════════════════════════════════════════════════
# HANDLER
# ══════════════════════════════════════════════════════════════════════════════


def _absent_coaches():
    """#4217: the coaches whose domain instrument is DARK (health.instrument_presence, the
    SAME derivation /api/source_freshness serves). Such a coach writes NO stance this run
    (weekly or event-triggered) — STANCE#latest stays; compression (his private memory)
    still runs. Read fail-open through coach_presence_gate.absent_or_empty."""
    from health import instrument_presence

    return instrument_presence.absent_coaches(table)


def _handle_event_stance_refresh(event):
    """#534: mid-week single-coach STANCE# refresh.

    Invoked ASYNC by coach-prediction-evaluator.py the moment it detects a
    significant, deterministic event (a refuted prediction, a sick-day onset,
    a vice relapse, or a weight-milestone crossing) in exactly one coach's
    domain. Never runs the expensive weekly compression — reads the existing
    COMPRESSED#latest baseline the Sunday batch already wrote, then runs the
    SAME _run_stance/_generate_stance path (and the same ADR-104 gate) as the
    weekly writer, just for the one affected coach.

    Expected event shape:
      {"mode": "event_stance_refresh", "coach_id": "...", "trigger_event": {"type": ..., "detail": ...}}
    """
    coach_id = event.get("coach_id")
    event_context = event.get("trigger_event") or {}

    if coach_id not in ALL_COACH_IDS:
        logger.warning("[event-stance] invalid coach_id: %s", coach_id)
        return {"statusCode": 400, "error": "invalid coach_id"}

    # Budget gate — defense in depth. The caller (coach_prediction_evaluator)
    # already checked before invoking, but this Lambda runs async and the
    # tier can move between that check and this run.
    try:
        from ai.budget_guard import allow as _budget_allow

        if not _budget_allow("coach_narrative"):
            logger.info("[event-stance] %s skipped — budget tier paused coach narratives", coach_id)
            return {"statusCode": 200, "coach_id": coach_id, "skipped": "budget_tier"}
    except Exception:
        pass  # fail-open — a budget_guard/SSM blip must not block a rare mid-week refresh

    _absent, _ = coach_presence_gate.absent_or_empty(_absent_coaches, logger, "[event-stance]")  # #4217
    if coach_id in _absent:
        logger.info("[event-stance] %s skipped — instrument dark: %s", coach_id, _absent[coach_id].get("reason"))
        return {"statusCode": 200, "coach_id": coach_id, "skipped": "instrument_dark", "reason": _absent[coach_id].get("reason")}

    compressed = _get_item(f"COACH#{coach_id}", "COMPRESSED#latest")
    if not compressed or compressed.get("_fallback"):
        logger.info("[event-stance] %s skipped — no usable COMPRESSED#latest baseline yet", coach_id)
        return {"statusCode": 200, "coach_id": coach_id, "skipped": "no_compressed_baseline"}

    # Cheap fresh reads only — no need for the full weekly _gather_coach_state
    # (outputs/threads/predictions haven't materially changed mid-week; the
    # compressed baseline already carries them).
    state = {"confidence_records": _query_begins_with(f"COACH#{coach_id}", "CONFIDENCE#")}

    event_type = event_context.get("type", "unknown")
    # #2195: the one presence read for this (single-coach) invocation. On this path it
    # usually predates the stance's own day — see `_presence_signal` — and the
    # derivation then answers nothing, which is the honest outcome, not a gap.
    result = _run_stance(
        coach_id,
        compressed,
        state,
        trigger=f"event:{event_type}",
        event_context=event_context,
        presence_signal=_presence_signal(),
    )
    logger.info("[event-stance] %s (%s) -> %s", coach_id, event_type, result)
    return {"statusCode": 200, "coach_id": coach_id, "event_type": event_type, "result": result}


def lambda_handler(event, context):
    """Weekly history compression for coach intelligence system.

    Optional event fields:
      - coach_ids: list[str] — specific coaches to compress (defaults to all 8)
      - mode: "event_stance_refresh" (#534) — routes to the mid-week single-
        coach stance-only refresh instead of the weekly compression batch;
        see _handle_event_stance_refresh for its own event shape.

    Returns a summary of compression results per coach.
    """
    if event.get("mode") == "public_brief":  # owner ruling 2026-11-09 (third, E): its own Monday schedule, its own inputs
        from coach import public_brief

        return public_brief.handle_event(table, event)  # today= only with dry_run; stamps the cycle's run for its dead-man
    if event.get("mode") == "structured_round":  # #6408: the weekly structured prediction round, its own Monday schedule
        from coach import structured_round_door

        return structured_round_door.handle_event(table, event)  # today= only with dry_run; stamps RUN#<day> for its dead-man

    # #6748: everything below compresses or restates the coach narratives. While they are paused the record it would read
    # is the one it read last time, so it stops here, before any read: COMPRESSED#latest and STANCE#latest stay as written.
    paused = narrative_cadence.skip_while_paused(pacific_today(), logger, "coach-history-summarizer")
    if paused:
        return paused
    if event.get("mode") == "event_stance_refresh":
        return _handle_event_stance_refresh(event)

    try:
        coach_ids = event.get("coach_ids", ALL_COACH_IDS)
        logger.info(
            "coach-history-summarizer START — compressing %d coaches: %s",
            len(coach_ids),
            coach_ids,
        )

        results = {}
        errors = []

        # #2195: ONE engagement_state read for the whole batch — the record is
        # platform-wide, so arming the #1699 behavioral class on all 8 stances costs a
        # single GetItem, not one per coach. Read before the loop so a mid-run write
        # cannot make two coaches see different availability for the same day.
        presence_signal = _presence_signal()
        absent, _ = coach_presence_gate.absent_or_empty(_absent_coaches, logger, "[stance]")  # #4217: ONE read per batch

        for coach_id in coach_ids:
            try:
                logger.info("Compressing coach: %s", coach_id)

                # Gather all state
                state = _gather_coach_state(coach_id)

                # Check if there's any data to compress
                total_records = (
                    len(state.get("outputs", [])) + len(state.get("open_threads", [])) + len(state.get("active_predictions", []))
                )
                if total_records == 0:
                    logger.info("No data for %s — skipping compression", coach_id)
                    results[coach_id] = {
                        "status": "skipped",
                        "reason": "no data",
                    }
                    continue

                # Compress via LLM (presence_signal also arms the compression
                # gate's behavioral class — #2428, same read as the stances)
                compressed = _compress_coach(coach_id, state, presence_signal=presence_signal)

                # Write to DynamoDB — unless the #2428 gate HELD, in which case the
                # prior COMPRESSED#latest row stays and this run writes nothing.
                held = compressed.pop("_held", False)
                success = held or _write_compressed_state(coach_id, compressed)

                results[coach_id] = {
                    "status": "held_kept_prior" if held else ("success" if success else "write_failed"),
                    "summary_length": len(compressed.get("summary", "")),
                    "key_concerns": len(compressed.get("key_concerns", [])),
                    "active_threads": len(compressed.get("active_threads", [])),
                    "active_predictions": len(compressed.get("active_predictions", [])),
                    "is_fallback": compressed.get("_fallback", False),
                }

                # Stance engine (coach-opinion) — evolving evidence-derived read of
                # Matthew. Fail-soft: a stance error never aborts the compression run.
                if coach_id in absent:  # #4217: a dark instrument holds the stance
                    logger.info("[stance] %s skipped — instrument dark: %s", coach_id, absent[coach_id].get("reason"))
                    results[coach_id]["stance"] = coach_presence_gate.skipped_stance(absent[coach_id])
                else:
                    results[coach_id]["stance"] = _run_stance(
                        coach_id, compressed, state, trigger="weekly", presence_signal=presence_signal
                    )

            except Exception as e:
                logger.error("Failed to compress %s: %s", coach_id, e, exc_info=True)
                errors.append({"coach_id": coach_id, "error": str(e)})
                results[coach_id] = {
                    "status": "error",
                    "error": str(e),
                }

        # Summary
        success_count = sum(1 for r in results.values() if r.get("status") == "success")
        skip_count = sum(1 for r in results.values() if r.get("status") == "skipped")
        error_count = len(errors)

        logger.info(
            "coach-history-summarizer COMPLETE: %d success, %d skipped, %d errors",
            success_count,
            skip_count,
            error_count,
        )

        return {
            "statusCode": 200,
            "coaches_processed": len(coach_ids),
            "success": success_count,
            "skipped": skip_count,
            "errors": error_count,
            "results": results,
            "error_details": errors if errors else None,
        }

    except Exception as e:
        logger.error("coach-history-summarizer FAILED: %s", e, exc_info=True)
        return {"statusCode": 500, "error": str(e)}
