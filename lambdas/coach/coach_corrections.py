"""coach_corrections.py — the durable ledger for Matthew's corrections to weekly
AI-review-pack items (#1689, foundation story for epic #1687 "The Coach Correction Loop").

The weekly AI-review-pack email (#1594) numbers + stack-ranks each generation and
tags it with a checkable claim (S1, #1688). When Matthew corrects an item, the
correction needs a durable home — tagged by **error-class** — so it can later feed
three downstream mechanisms (none of them built by this story):
  - prompt-memory: a per-coach "past corrections for you" few-shot block (S5, #1691+)
  - deterministic gates: recurring classes graduate to hard checks (ADR-104/105)
  - pattern-extraction: periodic clustering that proposes memory→gate promotions (S6)

This module is JUST the ledger: storage + a pure item-builder + a mockable
writer/reader. The feedback CHANNELS that call `write_correction()` — an MCP tool
(`log_coach_correction`) and an email-reply parser — are #1690, out of scope here.

Design (mirrors `lambdas/eval_retention.py`'s build/write/read split and
`lambdas/emails/ai_review_pack_lambda.py::record_email_send`'s mockable-table idiom):
- Records live at pk `USER#matthew#SOURCE#coach_corrections`,
  sk `CORRECTION#<YYYY-MM-DD>#<id8>` (id8 = the #3114 semantic digest; was uuid4().hex[:8]) — single-table
  convention, no new GSI (adding one requires an ADR; this module reads via a
  plain partition Query + client-side filter).
- Classified **CROSS_PHASE** in `lambdas/phase_taxonomy.py`: a correction Matthew
  makes about a coach's error stays true across experiment resets — it is not a
  property of the current run (same rationale as the CROSS_PHASE "calibration"
  and "EVALRET#" ledgers), so it is NEVER tagged, wiped, or phase-filtered.
- `build_correction_item()` is PURE (no AWS) — unit-testable in isolation.
- `write_correction()` / `list_corrections()` / `get_correction()` /
  `update_status()` all take a boto3 Table resource as their first argument
  (mockable with `tests/fakes.py::FakeDdbTable`), mirroring
  `ai_review_pack_lambda.record_email_send(table, ...)`.
- Decimal-before-write (ADR/CLAUDE.md convention): any float inside `item_ref`
  (e.g. a pack number) is cast to `Decimal` before the put via the shared
  `lambdas/numeric.py::floats_to_decimal` walker (#1207) — boto3 rejects a bare
  Python `float`, and this module deliberately does NOT fork its own copy (the
  D5 regression guard in `tests/test_ddb_patterns.py` enforces that).

v1.0.0 — 2026-07-22 (#1689)
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Optional

from common.numeric import floats_to_decimal
from common.pacific_time import PACIFIC  # #2811: THE Pacific day helper — DATE# keys are Pacific days

# `normalize_coach_id` is THE shared coach-id normalizer (#1786): the ledger's writers
# spell a coach id differently — the review-pack resolver stores the S3 archive `variant`
# (suffixed: "mind_coach"), the dossier channel stores f"{bare}_coach", and older rows
# carry the bare form ("mind") or no `coach` key at all — while
# `ai_calls._run_coach_v2_pipeline` READS with the suffixed id. Comparing the raw strings
# made the S5 injection a live no-op; both sides now normalize at the join
# (`_item_ref_matches`). Flat sibling imports, per #781 (every root module ships together).
from coach.coach_checkin import normalize_coach_id, read_cycle
from coach.persona_registry import absorbing_coach_id

PK = "USER#matthew#SOURCE#coach_corrections"
SK_PREFIX = "CORRECTION#"

# The error-class vocabulary locked by epic #1687 / story #1688 — the checkable-claim
# tags the review pack applies to each ranked item. Kept as a tuple so #1688 (the
# ranker/tagger) and #1690 (the feedback channels) import ONE source of truth rather
# than each hand-rolling the list. "other" is the deliberate free-form fallback: an
# unrecognized tag is never silently dropped (see `build_correction_item` below) — it
# is normalized to "other" with the original label preserved in `error_class_raw`.
ERROR_CLASSES = (
    "stale-baseline",  # reset-window contamination — frozen pre-genesis baselines cited as current
    "ungrounded-behavioral",  # a behavioral claim with no supporting log ("you maintained your window")
    "cross-coach-inconsistency",  # two coaches asserting conflicting numbers for the same target
    "framing",  # technically-true but misleadingly framed
    "checkable-metric",  # a specific numeric claim that is simply wrong
    "hedged-safe",  # correctly hedged / appropriately uncertain (a "no correction needed" tag)
    "defense-held",  # Matthew reviewed a flagged item and the generation's claim held up
    "other",  # free-form fallback — never silently drops an unrecognized class
)

# The lifecycle a correction moves through once #1690's channels + #1691's gate
# start consuming the ledger. "open" is the only state this story ever writes;
# the other two are downstream transitions via `update_status()`.
TRANSITION_STATUSES = ("open", "applied-to-prompt", "applied-to-gate")
# Owner ruling 2026-11-22 §11 (#6158): a correction that is demonstrably fixed, superseded or no longer
# applicable may be CLOSED, with an auditable disposition — never merely because it is old. `closed` is
# reachable ONLY through `close_correction` (and left only through `reopen_correction`), never `update_status`.
CLOSED = "closed"
STATUSES = TRANSITION_STATUSES + (CLOSED,)
DISPOSITIONS = ("fixed", "superseded", "no_longer_applicable")

_ID_LEN = 8


def derive_correction_id(item_ref: Optional[dict], correction_text: str, error_class: str) -> str:
    """The correction's SEMANTIC identity, as 8 hex — replacing `uuid4().hex[:8]` (#3114).

    A uuid4 suffix meant a replayed `log_coach_correction` / `audit_coach_dossier
    retract` minted a SECOND ledger row for the same correction: same subject, same
    words, same class, indistinguishable from Matthew having said it twice. Since the
    correction ledger is read by the prompt-memory injection (S5) and the promotion
    clustering (S6), a duplicate double-weights one piece of feedback.

    Derived from what makes a correction the same correction — WHAT was corrected
    (`item_ref`, canonicalised so key order cannot change the digest), WHAT was said
    (whitespace-normalised), and the class. Deliberately NOT the date: `write_correction`
    puts on `CORRECTION#{date}#{id}`, so the date is already in the key and including it
    twice would only re-open the duplicate on the stroke of UTC midnight.
    """
    canonical = json.dumps(item_ref or {}, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)
    text = " ".join((correction_text or "").split())
    return hashlib.sha256(f"{canonical}\x1f{text}\x1f{error_class or ''}".encode("utf-8")).hexdigest()[:_ID_LEN]


def build_correction_item(
    item_ref: Optional[dict],
    correction_text: str,
    error_class: str,
    *,
    now: Optional[datetime] = None,
    correction_id: Optional[str] = None,
    cycle: Optional[int] = None,
) -> dict:
    """Pure: build the DDB item for one correction. No AWS calls — unit-testable
    without a table (mirrors `eval_retention.build_record` / `ai_review_pack_lambda.build_html`).

    `item_ref` identifies what was corrected — the caller's convention (per #1687/#1688)
    is a dict with keys like `surface`, `coach`, `date`, `pack_number`/`pack_item_ref`,
    but this function does not require or validate a specific shape beyond making it
    Decimal-safe: it is stored as given (deep-copied + float-cast), so #1690's channels
    are free to pass whatever fields the S1 ranked pack exposes.

    An `error_class` outside `ERROR_CLASSES` is never dropped: it is normalized to
    "other" and the original value is preserved verbatim in `error_class_raw`.

    Float->Decimal conversion inside `item_ref` uses the shared `numeric.floats_to_decimal`
    walker (#1207) rather than a private copy — see the D5 regression guard in
    `tests/test_ddb_patterns.py`.

    `cycle` (#1791): the experiment cycle (SSM `/life-platform/experiment-cycle`) active
    when this correction was logged, same CHECKIN#-row convention as `coach_checkin.py`.
    Stored ONLY when the caller supplies one (this function stays pure/no-AWS — the
    caller reads it, typically via `coach_checkin.read_cycle()`, and passes it through
    `write_correction`). Absence is honest: a pre-#1791 row, or a write that couldn't
    reach SSM, is never guessed at.
    """
    now = now or datetime.now(timezone.utc)
    # #3114: was `uuid.uuid4().hex[:_ID_LEN]` — a fresh partition row per replay.
    correction_id = correction_id or derive_correction_id(item_ref, correction_text, error_class)
    # #2811: `now` stays the caller's instant (it is stored verbatim as `created_at`),
    # but the CORRECTION#{date} key names a PACIFIC calendar day like every other
    # day-keyed sk — an explicit .astimezone() so the frame choice is named, not implied.
    date_str = now.astimezone(PACIFIC).strftime("%Y-%m-%d")
    sk = f"{SK_PREFIX}{date_str}#{correction_id}"

    normalized_class = error_class if error_class in ERROR_CLASSES else "other"

    item: dict = {
        "pk": PK,
        "sk": sk,
        "correction_id": correction_id,
        "item_ref": floats_to_decimal(dict(item_ref or {})),
        "correction_text": correction_text,
        "error_class": normalized_class,
        "status": "open",
        "created_at": now.isoformat(),
    }
    if normalized_class != error_class:
        item["error_class_raw"] = error_class
    if cycle is not None:
        item["cycle"] = int(cycle)
    return item


def write_correction(
    table,
    item_ref: Optional[dict],
    correction_text: str,
    error_class: str,
    *,
    now: Optional[datetime] = None,
    correction_id: Optional[str] = None,
    cycle: Optional[int] = None,
) -> str:
    """Put one correction. Returns the `sk` (the record's id) so a caller (#1690's
    MCP tool / email parser) can echo or reference it. Raises on a DDB error — unlike
    `eval_retention.retain()`, a correction write is user-initiated feedback, not a
    best-effort side channel, so a silent failure would mean Matthew's correction is
    lost without him knowing.

    `cycle` (#1791): pass-through to `build_correction_item` — the caller's job to
    resolve (typically `coach_checkin.read_cycle()`, fail-soft None). This function
    does NOT default it itself: a DDB write already raises on failure per the
    docstring above, and a bonus SSM round-trip inside the one function every
    corrections-writing caller shares would make that raise attributable to the
    wrong dependency.
    """
    item = build_correction_item(item_ref, correction_text, error_class, now=now, correction_id=correction_id, cycle=cycle)
    # #3114: the sk is now deterministic, so an unconditional put would still be
    # replay-safe for the CONTENT — but it would also reset `status` from
    # `applied-to-prompt`/`applied-to-gate` back to `open`, silently undoing a
    # downstream consumption. Write once; a replay is a no-op that returns the same sk.
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    except Exception as e:  # noqa: BLE001 — only a conditional failure is a duplicate
        if "ConditionalCheckFailed" not in type(e).__name__ and "ConditionalCheckFailedException" not in str(e):
            raise
    return item["sk"]


def get_correction(table, sk: str) -> Optional[dict]:
    """Fetch one correction by its `sk`. Returns None if not found."""
    resp = table.get_item(Key={"pk": PK, "sk": sk})
    return resp.get("Item")


def list_corrections(
    table,
    *,
    status: Optional[str] = None,
    error_class: Optional[str] = None,
    limit: int = 100,
) -> list:
    """Query the corrections partition (newest first), optionally filtered by
    `status` and/or `error_class`. No GSI (adding one requires an ADR) — this is a
    single-partition Query with client-side filtering, which is the right tradeoff
    for a durable feedback ledger that is written at human speed, not high volume.

    Paginates via `LastEvaluatedKey` (#1796): a single Query response silently
    caps at DynamoDB's ~1MB-per-page limit, which used to mean that once the
    partition outgrew one page, the OLDEST corrections (queried newest-first)
    were simply never seen — including retractions, whose subjects would then
    reappear on the public dossier with no error and no signal. Pages are
    fetched newest-first until either the (post-filter) result reaches `limit`
    or the partition is exhausted, so the common small-ledger case still costs
    exactly one page.
    """
    from boto3.dynamodb.conditions import Key

    items: list = []
    kwargs = {"KeyConditionExpression": Key("pk").eq(PK), "ScanIndexForward": False}
    # Hard page bound: at ~1MB/page this is ~100MB of corrections — far beyond a
    # human-speed ledger. Guarantees termination even against a pathological table
    # (a blanket MagicMock's truthy LastEvaluatedKey looped this forever and OOM-killed
    # CI runners — #1847/#1849).
    for _ in range(100):
        resp = table.query(**kwargs)
        for i in resp.get("Items", []):
            if status is not None and i.get("status") != status:
                continue
            if error_class is not None and i.get("error_class") != error_class:
                continue
            items.append(i)
        last_key = resp.get("LastEvaluatedKey")
        if not last_key or len(items) >= limit:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items[:limit]


def update_status(table, sk: str, new_status: str) -> bool:
    """Transition one correction's status (open -> applied-to-prompt|applied-to-gate).

    Raises ValueError on an unknown status rather than writing a typo'd state.
    """
    if new_status not in TRANSITION_STATUSES:
        raise ValueError(
            f"unknown correction status {new_status!r} (expected one of {TRANSITION_STATUSES}; "
            "closing goes through close_correction, with a disposition and evidence)"
        )
    table.update_item(
        Key={"pk": PK, "sk": sk},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": new_status},
    )
    return True


# ── closing a correction (owner ruling 2026-11-22 §11, #6158) ─────────────────────────────────
# A close is a DISPOSITION, never an expiry: it names why (fixed / superseded / no longer applicable)
# and the evidence that shows it (an issue, a PR, an owner ruling), written by one conditional update
# that touches only the lifecycle fields. The original `correction_text`, `item_ref`, `error_class`,
# `created_at` and the sk date are never altered, and every close and reopen is appended to
# `status_history`, so the audit trail only grows. Prompt readers select `status == "open"`
# (`open_corrections_for`, `never_injected`), so a closed row leaves every prompt and every open count
# and stays readable as history (`get_correction`, `list_corrections(status="closed")`).

EVIDENCE_MAX = 300
#: Demonstrable means a pointer someone can check: an issue/PR number, a commit, or a dated owner ruling.
_EVIDENCE_REF = re.compile(
    r"#\d+|\bPR\s*#?\d+|\b[0-9a-f]{7,40}\b|\bruling\b.*\d{4}-\d{2}-\d{2}|\d{4}-\d{2}-\d{2}.*\bruling\b", re.IGNORECASE
)


class CorrectionCloseError(ValueError):
    """A close or reopen the ruling forbids — refused before any write."""


def _closing_instant(now: Optional[datetime]) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()


def close_correction(table, sk: str, *, disposition: str, evidence: str, closed_by: str, now: Optional[datetime] = None) -> dict:
    """Close ONE open correction with a disposition and public-safe evidence. Conditional: the row
    must exist and be open (`ConditionalCheckFailed` otherwise — re-read, never force). Nothing here
    looks at the row's age; age is not a disposition and cannot be evidence on its own."""
    if not str(sk or "").startswith(SK_PREFIX):
        raise CorrectionCloseError(f"sk must start with {SK_PREFIX}")
    if disposition not in DISPOSITIONS:
        raise CorrectionCloseError(f"disposition must be one of {list(DISPOSITIONS)}")
    ev = " ".join(str(evidence or "").split())
    if not ev or len(ev) > EVIDENCE_MAX:
        raise CorrectionCloseError(
            f"evidence is required, at most {EVIDENCE_MAX} characters, public-safe (issue/PR numbers, a ruling date)"
        )
    if not _EVIDENCE_REF.search(ev):
        raise CorrectionCloseError(
            "evidence must point at something checkable — an issue or PR number, a commit, or a dated owner ruling. "
            "A correction is never closed because it is old (owner ruling 2026-11-22 §11)."
        )
    if not str(closed_by or "").strip():
        raise CorrectionCloseError("closed_by is required")
    at = _closing_instant(now)
    entry = {"action": "close", "at": at, "by": str(closed_by).strip(), "disposition": disposition, "evidence": ev, "from_status": "open"}
    table.update_item(
        Key={"pk": PK, "sk": sk},
        UpdateExpression=(
            "SET #s = :closed, disposition = :d, disposition_evidence = :e, closed_at = :t, closed_by = :b, "
            "status_history = list_append(if_not_exists(status_history, :empty), :entry)"
        ),
        ConditionExpression="attribute_exists(sk) AND #s = :open",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":closed": CLOSED,
            ":open": "open",
            ":d": disposition,
            ":e": ev,
            ":t": at,
            ":b": entry["by"],
            ":empty": [],
            ":entry": [entry],
        },
    )
    return entry


def reopen_correction(table, sk: str, *, reason: str, reopened_by: str, now: Optional[datetime] = None) -> dict:
    """Reopen ONE closed correction, with a reason. The closure's fields move into `status_history`
    (already there from the close) and are cleared from the row so an open row never reads closed."""
    if not str(sk or "").startswith(SK_PREFIX):
        raise CorrectionCloseError(f"sk must start with {SK_PREFIX}")
    why = " ".join(str(reason or "").split())
    if not why or len(why) > EVIDENCE_MAX:
        raise CorrectionCloseError(f"reason is required, at most {EVIDENCE_MAX} characters")
    if not str(reopened_by or "").strip():
        raise CorrectionCloseError("reopened_by is required")
    at = _closing_instant(now)
    entry = {"action": "reopen", "at": at, "by": str(reopened_by).strip(), "reason": why, "from_status": CLOSED}
    table.update_item(
        Key={"pk": PK, "sk": sk},
        UpdateExpression=(
            "SET #s = :open, status_history = list_append(if_not_exists(status_history, :empty), :entry) "
            "REMOVE disposition, disposition_evidence, closed_at, closed_by"
        ),
        ConditionExpression="attribute_exists(sk) AND #s = :closed",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":open": "open", ":closed": CLOSED, ":empty": [], ":entry": [entry]},
    )
    return entry


# ==============================================================================
# S5 (#1697, epic #1687) — prompt-memory injection
# ------------------------------------------------------------------------------
# The first live CONSUMER of the ledger: each coach's generation prompt gains a
# compact "prior corrections — do not repeat" block, scoped to that coach/surface,
# so a correction stops its *class* of error from recurring (not just the one line
# it fixed). Wired into `lambdas/ai_calls._run_coach_v2_pipeline` (the per-coach
# coach_brief generator).
#
# TWO decisions baked in here (see the #1697 PR body for the full rationale):
#
#   1. Prompt-cache boundary (COST-OPT-2 / ADR-049). This block is DYNAMIC — it
#      changes as corrections are logged/resolved — so the caller injects it into
#      the coach's DYNAMIC user portion, OUTSIDE the cached system prefix. Putting
#      it inside the cached prefix would bust the 90% cache discount on every log.
#      This module only RENDERS text; the caller owns where it lands.
#
#   2. Status lifecycle = ROLLING BOUNDED WINDOW, not auto-transition. A correction
#      stays `status="open"` and keeps suppressing its error-class on EVERY
#      generation until it is genuinely resolved (by the S6 pattern-extraction /
#      S7 gate path, or a manual `update_status`) — NOT after a single injection.
#      The #1697 acceptance's "no unbounded re-injection" is satisfied by the BOUND
#      (`PROMPT_MEMORY_MAX_PER_COACH`, newest-first), deliberately NOT by an
#      `open -> applied-to-prompt` transition on read. A single-generation
#      transition would let a still-unfixed class recur the very next cycle.
# ==============================================================================

# The rolling-window bound: at most this many OPEN corrections are injected per
# coach/surface. Keeps the per-coach prompt cost bounded (ADR-063) and satisfies "no
# unbounded re-injection" without a status transition. WHICH rows fill it is
# `select_within_bound` (#6312 follow-up): one slot per seat the coach answers for, then rank order.
PROMPT_MEMORY_MAX_PER_COACH = 5

# #6149: the OWNER-FACING surfaces — a correction logged on any of these is about what a
# coach said to Matthew, so it follows that coach to every place it speaks to him (the
# daily brief, the Telegram chat, the Claude coach-session packet). Before #6149 the brief
# read `coach_brief` alone and the chat read nothing, so a correction given in conversation
# (`log_coach_correction`'s signal path defaults to `chat_coaching`) reached no coach.
# NOT here, by design: `plan_critics` (`critic_overrides.OVERRIDE_SURFACE` — an audit row
# for an override of the red team's veto, not a correction of a coach's words) and
# `coach_dossier` (`coach_dossier.CORRECTION_SURFACE` — a retraction of a public dossier
# record, which that module already applies on its own surface).
OWNER_FACING_SURFACES = ("coach_brief", "chat_coaching")


def _surface_scope(surface: Optional[str], surfaces) -> Optional[frozenset]:
    """The surface filter as a set, or None (wildcard). `surface=` (one) is the pre-#6149
    spelling and keeps working; `surfaces=` (several) is the #6149 one. Naming both is a
    caller bug — raised, never silently resolved in favour of either."""
    if surface is not None and surfaces is not None:
        raise ValueError("pass surface= or surfaces=, not both")
    if surfaces is not None:
        return frozenset(surfaces)
    return None if surface is None else frozenset((surface,))


def _coach_key(coach_id) -> str:
    """The comparison key for a coach id: normalized (#1786) AND resolved to the seat that
    absorbed it (#6312) — a correction logged to the retired "training" seat is the
    Performance coach's. Both sides of the match go through it; stored rows are untouched."""
    return normalize_coach_id(str(absorbing_coach_id(str(coach_id))))


def _item_ref_matches(item: dict, *, surface: Optional[str], coach: Optional[str], surfaces=None) -> bool:
    """True if `item`'s `item_ref` matches the requested coach/surface scope.

    A `None` filter is a wildcard for that axis. `surfaces=` (#6149) matches a row on ANY
    of the named surfaces — the owner-facing set the brief, chat and packet read. Scoping is what makes each coach
    see ONLY its own corrections (never the global list) — the core #1697 acceptance.

    TWO id-form rules, both from #1786 (the S5 injection was a live no-op because
    neither held — every open correction reached zero coaches):

      1. **Normalized comparison.** The ledger's writers spell the coach id
         differently (`coach_correction_resolver.build_item_ref` stores the archive
         `variant` — "mind_coach"; `tools_coach_intelligence` stores f"{bare}_coach";
         legacy rows carry the bare "mind") and the reader passes the suffixed
         pipeline id. Both sides go through `_coach_key` (normalize + absorbed seat, #6312), so "mind" and
         "mind_coach" are the SAME coach. Normalization is one-way (suffix stripped,
         never re-added), so a non-coach `variant` on another surface still compares
         as itself.
      2. **A row with no coach applies to EVERY coach on its surface.** A correction
         logged without a coach is a correction about that surface's output in
         general ("stop citing the pre-genesis baseline"); silently addressing it to
         nobody is the failure mode, not the safe default. Scoping is still real —
         a row that NAMES a coach reaches only that coach.
    """
    ref = item.get("item_ref") or {}
    scope = _surface_scope(surface, surfaces)
    if scope is not None and ref.get("surface") not in scope:
        return False
    if coach is not None:
        row_coach = ref.get("coach")
        if row_coach in (None, ""):
            return True  # surface-wide correction — applies to every coach on this surface
        if _coach_key(row_coach) != _coach_key(coach):
            return False
    return True


# #6149 (amendment): the SELECTION inside the bound. Before this, the bound was pure
# newest-first over every open row, so five cycle-9/10 seed rows (coach-less, stale-baseline)
# filled every coach's five slots and crowded out the owner's own recent corrections. Status
# is still never written here — closing a row stays the owner's decision; this only decides
# which open rows a prompt carries.
_RANK_NAMES_COACH, _RANK_CHAT_SURFACE_WIDE, _RANK_CURRENT_SURFACE_WIDE, _RANK_OLDER_CYCLE = range(4)
_BASELINE_CLASS = "stale-baseline"
_CYCLE_FROM_SSM = object()  # sentinel: "not supplied — read it"; None means "unreadable"


def _row_day(item: dict) -> str:
    """The row's Pacific logging day from its sk (`CORRECTION#<YYYY-MM-DD>#<id>`), else created_at."""
    parts = str(item.get("sk") or "").split("#")
    if len(parts) >= 2 and len(parts[1]) == 10:
        return parts[1]
    return str(item.get("created_at") or "")[:10]


def is_older_cycle(item: dict, *, current_cycle: int) -> bool:
    """True when the row was logged before the current experiment cycle: its stamped `cycle`
    is older, or (no stamp — the pre-#1791 seed rows) it was logged before the current
    genesis (`constants.EXPERIMENT_START_DATE`). An unstamped row dated on/after genesis is
    current — absence of a stamp is not staleness."""
    cyc = item.get("cycle")
    if cyc is not None:
        return int(cyc) < int(current_cycle)
    from common import constants  # read at call time so a re-anchor is never cached here

    day = _row_day(item)
    return bool(day) and day < str(constants.EXPERIMENT_START_DATE)


def injection_rank(item: dict, *, coach: Optional[str], current_cycle: int) -> Optional[int]:
    """The rank class of one in-scope open row, or None = NEVER injected.

    None: an older-cycle `stale-baseline` row — it corrects a baseline that no longer exists.
    (a) 0 rows naming this coach · (b) 1 coach-less `chat_coaching` rows (the owner in
    conversation) · (c) 2 other coach-less rows of the current cycle · (d) 3 older-cycle rows
    of any other class (still eligible, ranked last)."""
    if is_older_cycle(item, current_cycle=current_cycle):
        return None if item.get("error_class") == _BASELINE_CLASS else _RANK_OLDER_CYCLE
    ref = item.get("item_ref") or {}
    if ref.get("coach") not in (None, ""):
        return _RANK_NAMES_COACH
    return _RANK_CHAT_SURFACE_WIDE if ref.get("surface") == "chat_coaching" else _RANK_CURRENT_SURFACE_WIDE


def open_corrections_for(
    table,
    *,
    surface: Optional[str] = None,
    coach: Optional[str] = None,
    limit: int = PROMPT_MEMORY_MAX_PER_COACH,
    surfaces=None,
    current_cycle=_CYCLE_FROM_SSM,
) -> list:
    """The S5 read: OPEN corrections scoped to one coach/surface, bounded to `limit`
    (the rolling window).

    Status is NOT mutated here — a read never transitions a correction (see the
    module note: rolling window, not auto-transition). Newest-first is enforced by
    sorting on `sk` (`CORRECTION#<YYYY-MM-DD>#<id8>`) descending, so the bound is
    deterministic regardless of the table's native scan order.

    #6149: with the current cycle known (`current_cycle`, read via `read_cycle()` when not
    supplied), an older-cycle stale-baseline row is dropped and the rest are ranked by
    `injection_rank` (a → d), newest-first within a class, BEFORE the bound. Cycle
    unreadable (None) → the pre-#6149 pure newest-first order.

    #6312 follow-up: the bound is filled by `select_within_bound` — one reserved slot per seat
    the coach answers for (its own and any it absorbed), then the order above.
    """
    _surface_scope(surface, surfaces)  # raise on a both-named call before the read, not after
    opened = list_corrections(table, status="open", limit=10000)
    scoped = [i for i in opened if _item_ref_matches(i, surface=surface, coach=coach, surfaces=surfaces)]
    scoped.sort(key=lambda i: i.get("sk", ""), reverse=True)
    if current_cycle is _CYCLE_FROM_SSM:
        current_cycle = read_cycle() if scoped else None
    if current_cycle is not None:
        ranked: list[tuple[int, dict]] = []
        for i in scoped:
            r = injection_rank(i, coach=coach, current_cycle=current_cycle)
            if r is not None:
                ranked.append((r, i))
        ranked.sort(key=lambda p: p[0])  # stable: newest-first kept within a class
        scoped = [i for _, i in ranked]
        explicit = [r == _RANK_NAMES_COACH for r, _ in ranked]
    else:
        explicit = [_seat(i) != "" for i in scoped]
    return select_within_bound(scoped, explicit=explicit, coach=coach, limit=limit)


def _seat(item: dict) -> str:
    """The seat a row was LOGGED to, normalized but NOT absorbed: "training" and "physical" stay two seats
    although both now reach the physical coach (#6312). "" for a coach-less (surface-wide) row."""
    tag = (item.get("item_ref") or {}).get("coach")
    return "" if tag in (None, "") else normalize_coach_id(str(tag))


def select_within_bound(ranked: list, *, explicit: list, coach: Optional[str], limit: int) -> list:
    """#6312 follow-up: which of a coach's in-scope, RANKED open rows fill its bound — the ONE selection the
    brief (`ai_calls._coach_corrections_block`), the Telegram chat (`chat_corrections_block`) and the session
    packet (`tools_coach_packet._open_corrections`) all reach through `open_corrections_for`.

    Before: the first `limit` rows in rank order. Since `ABSORBED_BY` folded the retired "training" seat into the
    physical coach, nine newer `training` rows filled all five slots and the one `physical` row — the coach's
    own seat — reached nobody. Recency across seats is not relevance to the receiving coach.

    The rule, deterministic and pure:
      1. Seat guarantee. Among the EXPLICIT rows (`explicit[i]` — a row that names this coach and, with the
         cycle known, ranks (a) in `injection_rank`), each distinct seat (`_seat`) reserves its newest row.
         Seats are ordered the receiving coach's own seat first, then by their newest row's rank position;
         past `limit` seats, the later ones are not reserved.
      2. Fill. Remaining slots take the rest of `ranked` in order, unchanged (#6149's classes a -> d,
         newest-first within a class).
      3. Emit in `ranked` order, so the rendered block reads exactly as before.

    What it never does: widen scope (only rows `_item_ref_matches` already admitted are here, so no
    correction reaches a coach or surface it did not), exceed `limit`, or let an inferred (coach-less) row
    displace an explicit one — reserved rows are explicit and the fill walks rank order, in which every
    explicit row precedes every coach-less one. With the cycle unreadable, `ranked` is #6149's newest-first
    fail-soft order and `explicit` is "names a coach": the seats are still reserved, the fill stays
    newest-first. `coach=None` (wildcard read) has no receiving seat: plain rank order.
    """
    limit = max(0, int(limit))
    if coach is None:
        return ranked[:limit]
    own = normalize_coach_id(str(coach))
    first_of_seat: dict = {}
    for pos, (row, is_explicit) in enumerate(zip(ranked, explicit)):
        if is_explicit:
            first_of_seat.setdefault(_seat(row), pos)
    seats = sorted(first_of_seat, key=lambda seat: (seat != own, first_of_seat[seat]))
    chosen = {first_of_seat[seat] for seat in seats[:limit]}
    for pos in range(len(ranked)):
        if len(chosen) >= limit:
            break
        chosen.add(pos)
    return [row for pos, row in enumerate(ranked) if pos in chosen]


def never_injected(table, *, current_cycle: int) -> list:
    """#6149: the open rows NO prompt will ever carry at `current_cycle` — an older-cycle
    stale-baseline row, or a row on a surface outside `OWNER_FACING_SURFACES` (no prompt reads
    it). Read-only; the owner's candidate list for closing (never closed here). A row merely
    displaced by the bound today is NOT listed — it returns when a newer row is resolved."""
    rows = list_corrections(table, status="open", limit=10000)
    return [
        r
        for r in rows
        if (r.get("item_ref") or {}).get("surface") not in OWNER_FACING_SURFACES
        or injection_rank(r, coach=None, current_cycle=current_cycle) is None
    ]


def _provenance_stamp(item: dict, *, current_cycle: Optional[int]) -> str:
    """#1791: the "(logged YYYY-MM-DD, cycle N)" (or subset) rendered before a
    correction's text. Never fabricates a piece it doesn't have — a row with no
    `created_at` (a hand-built test/legacy shape) or no `cycle` (pre-#1791, or a
    write that couldn't reach SSM) just omits that piece, rather than guessing.

    When BOTH this row's `cycle` and `current_cycle` are known and they differ,
    appends an explicit PRIOR CYCLE flag: a reset has happened since this
    correction was logged, so any cycle-specific number it cites (a baseline
    weight, a genesis date) needs re-verifying rather than re-asserting forever
    as a standing fact (the core #1791 defect).
    """
    created_at = item.get("created_at")
    date_str = created_at[:10] if isinstance(created_at, str) and len(created_at) >= 10 else None
    cycle = item.get("cycle")

    parts = []
    if date_str:
        parts.append(f"logged {date_str}")
    if cycle is not None:
        parts.append(f"cycle {cycle}")
    if not parts:
        return ""

    stamp = "(" + ", ".join(parts) + ")"
    if cycle is not None and current_cycle is not None and int(cycle) != int(current_cycle):
        stamp += " [PRIOR CYCLE — a reset has happened since; re-verify any cited number before treating it as current]"
    return stamp


# #6149: the chat wording. The brief header speaks to a generation ("do not reproduce any of
# them in this generation"); a text conversation needs two more things said — he has ALREADY
# told the coach this, and reciting the correction back to him unprompted is its own failure
# (the same rule CONVERSATION RULES states for a correction made inside the thread).
CHAT_CORRECTIONS_HEADER = (
    "THINGS MATTHEW HAS ALREADY CORRECTED YOU ON (he told you these before, in a review or a conversation). "
    "Do not repeat any of these errors. Do not recite a correction back to him, thank him for it, or bring it "
    "up unprompted — just don't make the mistake again. A line flagged PRIOR CYCLE was logged before a fresh "
    "start, so a number it cites may no longer be current:"
)


def render_corrections_block(corrections: list, *, current_cycle: Optional[int] = None, header: Optional[str] = None) -> str:
    """Pure: render scoped, bounded, newest-first corrections into a compact
    "PRIOR CORRECTIONS — DO NOT REPEAT" prompt block.

    Empty input -> "" (no block, no padded placeholder — honest-when-empty, the
    same convention as the journal-signals / presence blocks). Each line carries
    the error-CLASS tag so the model suppresses the class, not just the one line,
    plus (#1791) a provenance stamp — WHEN it was logged and, if known, which
    experiment cycle — so a correction can no longer read as a fact that has
    always been true and always will be. `current_cycle` (typically
    `coach_checkin.read_cycle()`) lets a row from a superseded cycle carry an
    explicit re-verify flag instead of silently re-asserting forever.
    """
    if not corrections:
        return ""
    lines = [
        header
        or "PRIOR CORRECTIONS — DO NOT REPEAT (Matthew corrected these exact error classes in past reviews of YOUR"
        " output; do not reproduce any of them in this generation. Treat each as a standing constraint on the "
        "error PATTERN — but a line flagged PRIOR CYCLE was logged before a subsequent experiment reset, so "
        "verify any specific number it cites is still current before repeating it):",
    ]
    for c in corrections:
        cls = c.get("error_class", "other")
        txt = (c.get("correction_text") or "").strip()
        stamp = _provenance_stamp(c, current_cycle=current_cycle)
        prefix = f"- [{cls}] {stamp}".rstrip() if stamp else f"- [{cls}]"
        lines.append(f"{prefix} {txt}" if txt else prefix)
    return "\n".join(lines)


def corrections_prompt_block(
    table,
    *,
    surface: Optional[str] = None,
    coach: Optional[str] = None,
    limit: int = PROMPT_MEMORY_MAX_PER_COACH,
    current_cycle: Optional[int] = None,
    surfaces=None,
    header: Optional[str] = None,
) -> str:
    """Convenience: fetch (open, scoped, newest-first, bounded) + render in one
    call. Returns "" when there is nothing to inject for this coach/surface.

    `current_cycle` (#1791) defaults to `coach_checkin.read_cycle()` (cached per
    warm container, fail-soft None) so the rendered block can flag any open
    correction logged before the most recent experiment reset. Pass it explicitly
    to avoid the SSM read (e.g. from a caller that already resolved it).
    """
    cycle = _CYCLE_FROM_SSM if current_cycle is None else current_cycle
    opened = open_corrections_for(table, surface=surface, coach=coach, limit=limit, surfaces=surfaces, current_cycle=cycle)
    if not opened:
        return ""
    if current_cycle is None:
        current_cycle = read_cycle()  # cached after the selection's own read (coach_checkin caches a success)
    return render_corrections_block(opened, current_cycle=current_cycle, header=header)


def chat_corrections_block(table, coach: str) -> str:
    """#6149: the Telegram chat's block — this coach's open corrections from every
    owner-facing surface, bounded and newest-first exactly as the brief reads them, in the
    conversational wording. The worker appends it to the memory block, which rides the
    system prompt's DYNAMIC tail (`coach_chat._system_parts`), never the cached prefix.

    Fail-soft: any error -> "" (logged). A corrections read can never break a chat turn —
    the coach then speaks exactly as it did before #6149."""
    try:
        return corrections_prompt_block(table, coach=coach, surfaces=OWNER_FACING_SURFACES, header=CHAT_CORRECTIONS_HEADER)
    except Exception as e:  # noqa: BLE001 — prompt memory is never load-bearing
        print(f"[coach_corrections] chat corrections unavailable for {coach!r} (non-blocking): {type(e).__name__}: {e}")
        return ""


# ── #1791 — the review-on-reset primitive ─────────────────────────────────────
# The rendered PRIOR-CYCLE flag (above) keeps a stale number from silently
# re-asserting itself INSIDE a coach's prompt. This is the companion read for a
# human- or ops-facing surface (a future review-pack section, or an ad-hoc MCP
# query) to actually clear the backlog: which still-open corrections were logged
# before the current cycle and may need a manual `update_status` / re-date. Not
# wired into any scheduled job by this story — `correction_promotion.py` stays
# strictly read-only per its own docstring, and a write-side "supersede on
# reset" step is a bigger, separate change; this is the reusable building block.
def stale_cycle_corrections(corrections: list, *, current_cycle: Optional[int]) -> list:
    """Pure: the subset of (typically open, `list_corrections`-shaped) `corrections`
    stamped with a `cycle` strictly OLDER than `current_cycle` — i.e. logged before
    the most recent experiment reset.

    A correction with no `cycle` (pre-#1791, or a write that couldn't reach SSM) is
    NEVER flagged — absence of provenance is not evidence of staleness, it's just
    missing data. `current_cycle=None` -> [] (nothing can be judged stale without a
    reference point to compare against).
    """
    if current_cycle is None:
        return []
    out = []
    for c in corrections:
        cyc = c.get("cycle")
        if cyc is not None and int(cyc) < int(current_cycle):
            out.append(c)
    return out


# ══════════════════════════════════════════════════════════════════════════════
# #4083 — the false-positive ranking (epic #3742): which SIGNAL a coach got wrong most
# ══════════════════════════════════════════════════════════════════════════════
# The ledger has been unused since #1690 shipped it — five owner overrides in one
# fortnight all traced to fatigue proxies, and nothing counted that. A `signal` is the
# metric/flag id a correction was ABOUT: the stage-2 veto-override path
# (`coach.critic_overrides.override_item_ref`) already stamps `item_ref.signal` from the
# critic's own `metric`; the live-session override path (`mcp.tools_coach_corrections`,
# #4083) stamps the same key from the caller's `signal` arg. A weekly-pack correction
# (`coach_correction_resolver.build_item_ref`) carries no signal — nothing here invents
# one for it, so those rows are excluded rather than silently bucketed under None.
def false_positive_signal_ranking(corrections: list, *, limit: int = 20) -> list[dict]:
    """Pure: rank named SIGNALS by how many corrections were logged against them,
    descending count then alphabetical. Every row in `corrections` that carries no
    `item_ref.signal` is skipped — a false-positive rate about a signal nobody named is
    not computable, never assumed zero.

    Reads across whatever `corrections` the caller passed (typically ALL statuses, via
    `list_corrections(table)` — a signal's false-positive count does not reset once a
    row is applied-to-prompt/applied-to-gate; the correction still happened)."""
    counts: dict[str, int] = defaultdict(int)
    for c in corrections or []:
        signal = (c.get("item_ref") or {}).get("signal")
        if not signal:
            continue
        counts[str(signal)] += 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"signal": signal, "false_positive_count": n} for signal, n in ranked[: max(0, int(limit))]]
