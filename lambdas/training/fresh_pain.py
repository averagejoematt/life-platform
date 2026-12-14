"""fresh_pain.py — the live joint rule reads FRESH pain from the note layer's own records (#6467). LIVE only.

WHY IT EXISTS. Before #6467 the live engine's pain flags came only from the private exercise-library overlay
(`selection_engine.pain_exclusion` over the overlay's `pain_flag` tag), and the overlay is a snapshot a person writes by hand
(`deploy/write_exercise_library_overlay.py`, nothing schedules it). So a note logged yesterday — "knee 6/10, sharp" — changed
nothing in the engine's joint rule: only the stage-2 joints critic's per-template veto caught the one template, and the rest of
the knee's lifts loaded as usual. The fatigue model counted `pain_sessions` and nothing read the count.

THE READ (`read`), once per draft, in `live_session.pain_context` (the ONE context builder the engine draft and the chat's draft
share):
  * THE SET: every template he performed from LOOKBACK_DAYS before the session day through the session day (a note logged the
    evening of the pre-draft counts). LOOKBACK_DAYS is the stage-2 joints critic's own window
    (`mcp.plan_draft_evidence.PAIN_LOOKBACK_DAYS`; tests pin the two equal).
  * THE RECORDS: per template, the note layer's partition (`USER#<user>#SOURCE#training_notes#EXERCISE#<tid>`) — the records the
    joints critic reads — heads deduped and owner corrections applied as the MCP reader does, each classed by ONE classifier
    (`training_notes_pain.record_flag` -> `record_pain_class`; an owner correction that states `pain_flag` wins).
  * A NOTE THE LAYER HAS NOT CAUGHT UP WITH: a Hevy note in the window with no record on its day is classed from its own words
    by the same `record_pain_class` — a fresh note is never invisible because the extractor lags ingest.
  * THE OWNER'S DISMISSALS (`training_context_registry`, the per-site rule the tripwire and the joints critic apply): a dismissed
    (movement, site) instance is not a flag; a later note on the site re-arms it.

WHAT IT CHANGES. An open pain-class note makes the template pain-excluded for the live draft: `carry` stamps the open set on the
draft's copy of the overlay and every live pain exclusion — the session fit, the routes, the fills, the joint rule — reads it
through `exclusion` (beside the classed overlay's own tags); `live_program.joint_flags` reads the site and score from that note.

FAIL-SAFE (owner boundary on #6014: conservative where verified pain context is unavailable). A template whose partition read
raised is UNREAD: `hold_unread` holds that lift (load held, RPE <= PAIN_RULE pain_rpe, the stop line) and says "pain notes could
not be read for <lift>". A failed dismissal read keeps every flag open — no dismissal is honoured that could not be read. Outside
a Lambda with no reader injected nothing is read (`not_read`) — the laptop / test path, exactly like the private overlay's S3
read (`selection_engine.load_overlay_failsoft`). This is software safety behaviour, not a clinical conclusion.

NEVER SILENTLY UNRESTRICTED (owner ruling 2026-12-07 on #6467 / #5800). Four more ways the pain context can be missing, each of
which used to read as "no pain" and now takes the conservative path and says so:
  * A NOTE THE RULE CANNOT SETTLE (`training_notes_pain.safe_flag`'s review reason: the classifier raised on it, its stored
    class and today's read disagree, the model tail's own summary says pain where the deterministic rule finds no pain word) is
    not a pain flag — it trips nothing and argues no deload — and it is not clear either: the lift is HELD (`review`,
    `hold_unread`) until his correction or dismissal settles it or it leaves the window. Soreness, burn, tightness and a form /
    technique / set-up note are settled classes: they hold nothing.
  * A TEMPLATE WHOSE RECORDS COULD NOT BE PARSED OR CLASSED is unread exactly as a failed query is — never a raise that voids
    the whole live fit.
  * THE WHOLE READ FAILING (the window, the Hevy record's shape) is `read_failed` with `unread_all`: every lift in the draft
    is held.
  * THE PRIVATE OVERLAY FAILING TO LOAD inside a Lambda (`overlay_state`: an S3 error or a malformed object — not a missing
    one) loses the overlay's own pain tags, so no lift steps its load up in that draft (`OVERLAY_HOLD`).
"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable

logger = logging.getLogger(__name__)

ISSUE = "#6467"
LOOKBACK_DAYS = 28  # the stage-2 joints critic's window (mcp.plan_draft_evidence.PAIN_LOOKBACK_DAYS) — pinned equal by test
NOTES_SOURCE = "training_notes"
OVERLAY_KEY = "fresh_pain_open"
"""The key `carry` stamps on the live draft's COPY of the overlay: {template id: why}. Never written to the stored overlay."""
READ, PARTIAL, READ_FAILED, NOT_READ = "read", "partial", "read_failed", "not_read"
UNREAD_LINE = "pain notes could not be read for {title}"
REVIEW_LINE = "a note on {title} could not be settled as pain or not pain ({why}) — held for review, not treated as clear"
"""The words a lift held on a review note carries (`training_notes_pain.REVIEW_REASONS`). Software behaviour, not a diagnosis."""
OVERLAY_FAILED = "failed"
OVERLAY_HOLD = "the private exercise overlay could not be read, so its pain tags are unknown"
"""The words a held-because-unread lift carries (shared with #6466's tripwire wording: 'pain notes could not be read for …')."""

Query = Callable[[str, str, str], list]
Dismissals = Callable[[], list]


def _day(w: dict[str, Any]) -> str:
    return str(w.get("date") or str(w.get("sk") or "")[5:15])[:10]


def _performed(workouts: Any, start: str, end: str) -> dict[str, dict[str, Any]]:
    """{TID: {"tid": as logged, "name": the Hevy name, "notes": {day: [note text, ...]}}} for every template logged in [start, end]."""
    out: dict[str, dict[str, Any]] = {}
    for w in workouts or []:
        day = _day(w)
        if not (start <= day <= end):
            continue
        for x in w.get("exercises") or []:
            tid = str(x.get("template_id") or "").strip()
            if not tid:
                continue
            row = out.setdefault(tid.upper(), {"tid": tid, "name": None, "notes": {}})
            row["name"] = row["name"] or x.get("title") or x.get("name") or x.get("exercise_name")
            text = " ".join(str(x.get("notes") or "").split())
            if text:
                row["notes"].setdefault(day, []).append(text)
    return out


def _heads(rows: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """(head, its owner correction or None) per stored note — the MCP reader's own parse (`mcp.tools_training_notes._notes_timeline`:
    corrections win on read, the #3918 occurrence keys deduped, an archived prior never a head)."""
    from training.training_notes_keys import dedupe_head_rows, head_sk_base

    corrections = {str(r.get("sk") or "").replace("#CORRECTION", ""): r for r in rows if str(r.get("sk") or "").endswith("#CORRECTION")}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        grouped.setdefault(head_sk_base(r.get("sk", "")), []).append(r)
    out = []
    for base in sorted(grouped):
        for _occ, head in sorted(dedupe_head_rows(grouped[base]).items()):
            out.append((head, corrections.get(str(head.get("sk") or "")) or corrections.get(str(head.get("migrated_from_sk") or ""))))
    return out


def _classed(rows: list[dict[str, Any]], hevy_notes: dict[str, list[str]]) -> tuple[list[dict[str, Any]], dict[str, list], list]:
    """(the pain-class notes [{date, text}], {day: the records' signals}, the REVIEW notes [{date, text, why}]) for one
    template: its records through the one classifier (`training_notes_pain.safe_flag` — it never raises; a note it cannot
    settle is a review note, never a clear one), then any Hevy note on a day the layer holds no record for, classed from its
    own words."""
    from training.training_notes_pain import safe_flag

    pains: list[dict[str, Any]] = []
    review: list[dict[str, Any]] = []
    signals: dict[str, list] = {}
    covered: set[str] = set()

    def _take(record: dict[str, Any], ov: dict[str, Any] | None, sig: list, day: str, extra: dict[str, Any]) -> None:
        _cls, flag, why = safe_flag(record, ov, sig)
        if flag:
            pains.append({"date": day, "text": record.get("note_raw"), **extra})
        elif why:
            review.append({"date": day, "text": record.get("note_raw"), "why": why, **extra})

    for head, ov in _heads(rows):
        day = str(head.get("date") or "")[:10]
        sig = list((ov or {}).get("signals", head.get("signals")) or [])
        covered.add(day)
        signals.setdefault(day, []).extend(sig)
        _take(head, ov, sig, day, {})
    for day, texts in sorted(hevy_notes.items()):
        if day in covered:
            continue
        for text in texts:
            _take({"note_raw": text}, None, [], day, {"unextracted": True})
    return sorted(pains, key=lambda n: n["date"]), signals, sorted(review, key=lambda n: n["date"])


def _open(tid: str, row: dict[str, Any], pains: list[dict[str, Any]], dismissals: list | None, key: str | None) -> list[dict[str, Any]]:
    """The pain notes no owner dismissal covers (`training_context_registry`, per site; a later note re-arms)."""
    from training import training_context_registry as tcr

    if not pains or not dismissals:
        return pains
    inst = [{"movement": row.get("name") or tid, "exercise": row.get("name"), "movement_key": key, "notes": pains}]
    expanded = tcr.expand_instances(inst, dismissals)
    held = {(str(r["movement"]), r.get("instance_site")) for r in tcr.resolve_flags(expanded, dismissals) if r.get("dismissed")}
    days = {n["date"] for i in expanded if (str(i.get("movement")), i.get("site")) not in held for n in i.get("notes") or []}
    return [n for n in pains if n["date"] in days]


def read(
    workouts: Any,
    as_of: str,
    *,
    catalog: dict[str, Any] | None = None,
    query: Query | None = None,
    dismissals: Dismissals | None = None,
) -> dict[str, Any]:
    """The fresh pain read for a session on `as_of` (module doc). Never raises. `query(tid, start, end)` returns the template's
    stored note rows; `dismissals()` the owner's dismissal records — both default to `reader()` (DynamoDB inside a Lambda)."""
    from common.pacific_time import shift_day_key

    out: dict[str, Any] = {
        "state": NOT_READ,
        "open": {},
        "review": {},
        "unread": [],
        "unread_all": False,
        "signals": {},
        "dismissals": NOT_READ,
        "issue": ISSUE,
    }
    if query is None:
        query, dismissals = reader()
    if query is None or not as_of:
        return out
    try:
        as_of = str(as_of)[:10]
        start = shift_day_key(as_of, -LOOKBACK_DAYS)
        performed = _performed(workouts, start, as_of)
        keys = {str(v.get("hevy_template_id_hint") or "").upper(): k for k, v in (catalog or {}).items() if v.get("hevy_template_id_hint")}
    except Exception as e:  # noqa: BLE001 — the read could not even be set up: nothing is verified, so every lift is held
        logger.warning(f"fresh_pain: the read could not be set up ({type(e).__name__}) — every lift is held")
        return out | {"state": READ_FAILED, "unread_all": True, "error": type(e).__name__}
    try:
        recorded = list(dismissals() or []) if dismissals else []
        out["dismissals"] = READ
    except Exception as e:  # noqa: BLE001 — a dismissal that cannot be read is never honoured (the flag stays open)
        logger.warning(f"fresh_pain: the dismissal read failed ({type(e).__name__}) — every flag stays open")
        recorded, out["dismissals"] = [], READ_FAILED
    for tid, row in sorted(performed.items()):
        try:  # the query, the parse and the class: a template any of them failed on is UNREAD — held, never read as clear
            rows = list(query(row["tid"], start, as_of) or [])
            pains, signals, review = _classed(rows, row["notes"])
            live = _open(tid, row, pains, recorded, keys.get(tid))
            unsettled = _open(tid, row, review, recorded, keys.get(tid))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"fresh_pain: the note read failed for {tid} ({type(e).__name__})")
            out["unread"].append(tid)
            continue
        out["signals"].update({signal_key(tid, day): sig for day, sig in signals.items() if sig})
        if live:
            out["open"][tid] = {"date": live[-1]["date"], "text": str(live[-1].get("text") or ""), "dates": [n["date"] for n in live]}
        elif unsettled:  # an open pain flag already routes the lift; a review note alone holds it
            out["review"][tid] = {"date": unsettled[-1]["date"], "why": unsettled[-1]["why"], "dates": [n["date"] for n in unsettled]}
    out["state"] = READ if not out["unread"] else (PARTIAL if len(out["unread"]) < len(performed) else READ_FAILED)
    return out


def signal_key(tid: str, day: str) -> str:
    """The key of one template-day's stored signals in `read`'s `signals` (what `fatigue_model.movement_signals` joins on)."""
    return f"{str(tid).upper()}#{str(day)[:10]}"


# ── the default reader: DynamoDB inside a Lambda ─────────────────────────────────────────────────────────────────────────
def reader() -> tuple[Query | None, Dismissals | None]:
    """(query, dismissals) over DynamoDB inside a Lambda; (None, None) elsewhere (the laptop / test path reads nothing)."""
    if not os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return None, None
    return _ddb_notes, _ddb_dismissals


def _paged(kwargs: dict[str, Any]) -> list[dict[str, Any]]:
    from common.numeric import decimals_to_float

    from training import exercise_history

    items: list[dict[str, Any]] = []
    while True:
        resp = exercise_history._table().query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            return [decimals_to_float(i) for i in items]
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def _ddb_notes(tid: str, start: str, end: str) -> list[dict[str, Any]]:
    """One template's stored note rows dated [start, end] (the joints critic's partition). Raises on a failed read."""
    from boto3.dynamodb.conditions import Key

    from training.exercise_history import USER_ID

    pk = f"USER#{USER_ID}#SOURCE#{NOTES_SOURCE}#EXERCISE#{tid}"
    return _paged({"KeyConditionExpression": Key("pk").eq(pk) & Key("sk").between(f"DATE#{start}", f"DATE#{end}~")})


def _ddb_dismissals() -> list[dict[str, Any]]:
    """Every owner dismissal on the record (`training_context_registry` names the store). Raises on a failed read."""
    from boto3.dynamodb.conditions import Key

    from training import training_context_registry as tcr

    return _paged({"KeyConditionExpression": Key("pk").eq(tcr.DISMISSAL_PK) & Key("sk").begins_with(tcr.DISMISSAL_SK_PREFIX)})


# ── what the live draft reads ────────────────────────────────────────────────────────────────────────────────────────────
def carry(overlay: Any, fresh: dict[str, Any] | None) -> Any:
    """The overlay the live draft reads: unchanged (the same object) with no open fresh pain; else a shallow COPY carrying the
    open set under OVERLAY_KEY, which `exclusion` reads beside the classed overlay's own tags."""
    opened = (fresh or {}).get("open") or {}
    if not opened:
        return overlay
    why = {tid: f"a pain-class note on {row['date']} (the note layer, last {LOOKBACK_DAYS} days, #6467)" for tid, row in opened.items()}
    return {**(overlay if isinstance(overlay, dict) else {}), OVERLAY_KEY: why}


def exclusion(entry: dict[str, Any], overlay: Any) -> str | None:
    """Why `entry` is pain-excluded in a live draft: an open fresh pain note (the set `carry` stamped on the draft's overlay
    copy), else the classed overlay's own pain tag (`selection_engine.pain_exclusion`). Every live pain exclusion reads this."""
    from training import selection_engine as se

    opened = (overlay.get(OVERLAY_KEY) or {}) if isinstance(overlay, dict) else {}
    return opened.get(str(entry.get("template_id") or "").upper()) or se.pain_exclusion(entry, overlay)


def notes(fresh: dict[str, Any] | None) -> dict[str, str]:
    """{TID: the latest open pain note's text} — the words the joint rule reads the site, score and 'sharp' from."""
    return {tid: str(row.get("text") or "") for tid, row in ((fresh or {}).get("open") or {}).items()}


def mild_tids(fresh: dict[str, Any] | None) -> set[str]:
    """Open fresh pain whose latest pain note is at the mild line (`live_safety.mild`): kept lighter, never swapped."""
    from training import live_safety

    return {tid for tid, text in notes(fresh).items() if live_safety.mild(text)}


def hold_unread(rx: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    """IN PLACE: every exposure whose template's notes could not be read (`read`'s `unread`) and that no flag already holds or
    routes is HELD — load held, RPE <= PAIN_RULE pain_rpe, the stop line — and says so. Returns the rationale lines."""
    from training import live_safety
    from training.live_program import PAIN_RULE, _entry
    from training.training_notes_pain import REVIEW_REASONS

    fresh = ctx.get("fresh_pain") or {}
    unread, review, every = set(fresh.get("unread") or ()), dict(fresh.get("review") or {}), bool(fresh.get("unread_all"))
    overlay_failed = fresh.get("overlay") == OVERLAY_FAILED
    if not (unread or review or every or overlay_failed):
        return []
    rpe = int(PAIN_RULE["pain_rpe"]["value"])
    lines = []
    for e in rx.get("exposures") or []:
        entry = _entry(e.get("movement_key"), ctx) or {}
        tid = str(entry.get("template_id") or "").upper()
        name = entry.get("title") or e.get("movement_key")
        if e.get("live_stop") or e.get("intensity") == "carry":
            continue
        if every or tid in unread:
            why, said = "pain notes could not be read", UNREAD_LINE.format(title=name)
        elif tid in review:
            why = "a note could not be settled as pain or not pain"
            said = REVIEW_LINE.format(title=name, why=REVIEW_REASONS.get(review[tid].get("why"), "unsettled"))
        else:
            if overlay_failed and not (e.get("live_load") or {}).get("hold"):  # the overlay's own tags are unknown: no step up
                e["live_load"] = {**(e.get("live_load") or {}), "hold": True, "why": "the private overlay could not be read"}
            continue
        e["live_load"] = {**(e.get("live_load") or {}), "hold": True, "why": why}
        e["live_effort"] = min(rpe, int(e.get("live_effort") or 99))
        e["live_stop"] = live_safety.stop_line(None)
        lines.append(f"held (live): {name} — {said}: load held, RPE <= {rpe}, the stop line on")
    if overlay_failed:
        lines.append(f"held (live): no load steps up today — {OVERLAY_HOLD} ({ISSUE})")
    return lines


def overlay_state(load: Callable[[], Any]) -> tuple[Any, str]:
    """(the overlay `load()` returned, its read state): `read`, `not_read` (absent, or no real load ran — the laptop / test
    path) or OVERLAY_FAILED — a load that was attempted and FAILED (`exercise_library.OVERLAY_READ`: an S3 error or a
    malformed object, not a missing one). A failed overlay is unknown pain tags, never no pain tags."""
    from training import selection_engine as se  # the ONE sanctioned drafting-path reader of the library module (#5773)

    last = se.xl.OVERLAY_READ
    before = last["n"]
    overlay = load()
    if isinstance(overlay, dict):
        return overlay, READ
    return overlay, (OVERLAY_FAILED if last["n"] != before and last["state"] == OVERLAY_FAILED else NOT_READ)
