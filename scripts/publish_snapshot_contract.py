#!/usr/bin/env python3
"""scripts/publish_snapshot_contract.py — the publication snapshot's CONTRACT: the schema mirror
(pinned equal to www/src/content.config.ts), the envelope, validation, the public/held/private
partition, the dangling-edge check, the date-to-words rule, the prose sanitiser, the appendix and
the writer. Pure: no network, no clock. `scripts/publish_snapshot.py` (the live mappers and the
CLI) imports everything here and re-exports it, so `publish_snapshot.<name>` keeps working for
every caller and test. Split out of the exporter when it crossed the 1000-line module ceiling
(tests/test_module_size_guard.py) in the v9 Phase 1/2 build (#5535, #5536).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any

EXPORTER_VERSION = "0.1.0"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FIXTURES = os.path.join(REPO, "www", "content", "fixtures")
DEFAULT_BASE_URL = "https://averagejoematt.com"
ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_ISO_IN_TEXT = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
# Free-text fields a page prints verbatim. Dates on a reader surface are written in words
# (the kit's standing rule, held by tests/web_preview_gate.py), so an ISO date inside served
# prose is rewritten here — presentation only; ids, urls, formulas and the dated fields the
# templates format themselves are left exactly as served.
_WORDED_TEXT_KEYS = frozenset(
    {
        "title",
        "summary",
        "claim",
        "verdict_text",
        "reason",
        "short_bio",
        "comparison_text",
        "limitations",
        "window",
        "sentence",
        "instrument",
        "hypothesis",
        "topic",
        "claim_a",
        "claim_b",
        "verdict",
        "text",
        "how",
        "actual_text",
        "tolerance_text",
        "outcome_notes",
        "short",
        "aggregate_impact",
        "absent_text",
        "excerpt",
        "used_by",  # #6161: a method's "Used by" text, now printed as served (it was split into characters before)
        "label",
        "name",
        "outcome_notes",
        "how",
        "actual_text",
        "tolerance_text",
        "byline",
        "explanation",
    }
)


def day_in_words(iso: str) -> str:
    """'2026-10-31' -> '31 October 2026'; anything else is returned unchanged."""
    m = _ISO_IN_TEXT.fullmatch(iso or "")
    if not m:
        return iso
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not 1 <= mo <= 12:
        return iso
    return f"{d} {_MONTHS[mo - 1]} {y}"


def _words_in_text(value: str) -> str:
    return _ISO_IN_TEXT.sub(lambda m: day_in_words(m.group(0)), value)


# A coach's words, published exactly as served (owner ruling 2026-11-02: "Preserve the quotation and add a
# readable date alongside it"). These paths are NEVER rewritten here — an ISO date inside one is wrapped and
# glossed by the page (www/src/components/Quote.astro); the render gate exempts only that markup
# (scripts/www_verbatim.py). Keyed by (object type, path), not by key name: `text` is also authored copy elsewhere.
VERBATIM_PATHS = frozenset(
    {
        ("prediction", "claim"),
        ("prediction", "claim_with_note"),
        ("disagreement", "claim_a"),
        ("disagreement", "claim_b"),
        ("day", "coach_lines[].text"),
        ("day", "calls_settled[].claim_short"),
        ("day", "calls_open[].text"),
        ("edition", "blocks.coach_lines.data.lines[].text"),
    }
)


def word_dates(obj: Any, key: str | None = None, *, type_: str | None = None, path: str = "") -> Any:
    """Rewrite ISO dates to words inside the free-text keys, recursively (grading, simple_guess, instrument_absent) —
    except a VERBATIM_PATHS string, which is a quotation and stays exactly as served."""
    if isinstance(obj, dict):
        return {k: word_dates(v, k, type_=type_, path=f"{path}.{k}" if path else k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [word_dates(v, key, type_=type_, path=f"{path}[]") for v in obj]
    if isinstance(obj, str) and key in _WORDED_TEXT_KEYS and (type_, path) not in VERBATIM_PATHS:
        return _words_in_text(obj)
    return obj


OBJECT_TYPES = (
    "chapter",
    "episode",
    "essay",
    "metric",
    "insight",
    "experiment",
    "prediction",
    "disagreement",
    "coach",
    "source",
    "method",
    "edition",
    "day",
)
COLLECTION_OF = {
    "chapter": "chapters",
    "episode": "episodes",
    "essay": "essays",
    "metric": "metrics",
    "insight": "insights",
    "experiment": "experiments",
    "prediction": "predictions",
    "disagreement": "disagreements",
    "coach": "coaches",
    "source": "sources",
    "method": "methods",
    "edition": "editions",
    "day": "days",
}
VISIBILITIES = ("public", "held", "private")
# The one line each program week without a chapter shows (#6178). Never a title, a teaser or a reason a held draft carries.
WEEK_STATE_TEXT = {
    "held": "Drafted, not approved. No chapter for this week yet.",
    # #6194 (owner ruling 2026-11-22): the fact and nothing more — no reason, no blame, no description of the draft.
    "retired": "A draft was written for this week and did not meet the standard for publication. The days are still on the record.",
    "skipped": "No chapter was published for this week.",
    "pending": "No chapter yet for this week.",
}

# ── the schema mirror ────────────────────────────────────────────────────────────────────
# Each field: (kind, nullable). kinds: str (non-empty), text (may be empty), int, num, bool, day, id, list[str], list[id], list[obj],
# edges, approval, enum:<a|b|c>, obj (unchecked structure), list[obj].
ENVELOPE: dict[str, tuple[str, bool]] = {
    "id": ("id", False),
    "type": ("str", False),
    "visibility": ("enum:public|held|private", False),
    "as_of": ("day", False),
    "data_through": ("day", True),
    "source": ("list[str]", False),
    "state": ("enum:ok|stale|absent", False),
    "absent_text": ("str", True),
    "approved": ("approval", True),
    "method_ids": ("list[id]", False),
    "edges": ("edges", False),
    "sample": ("bool", False),
    "title": ("str", False),
    "summary": ("str", True),
}
SCHEMA: dict[str, dict[str, tuple[str, bool]]] = {
    "chapter": {
        "week": ("int", True),
        "week_label": ("str", False),
        "date": ("day", False),
        "status": ("enum:published|held|skipped|pending|retired", False),
        "week_start": ("day", True),
        "week_end": ("day", True),
        "published_at": ("day", True),
        "published_via": ("enum:approval|rule", True),  # #6177: how it was published (publish_snapshot_chapters.publication_via)
        "covers_start": ("day", True),
        "covers_end": ("day", True),
        "excerpt": ("str", True),
        "body_html": ("str", True),
        "word_count": ("int", True),
        "read_minutes": ("int", True),
        "url_legacy": ("str", True),
        "episode_id": ("id", True),
    },
    "episode": {
        "number": ("int", False),
        "date": ("day", False),
        "duration_sec": ("int", True),
        "audio_url": ("str", True),
        "transcript_url": ("str", True),
        "byline": ("str", True),
        "chapter_id": ("id", True),
        "transcript": ("list[obj]", True),
    },
    "essay": {"date": ("day", False), "body_html": ("str", True), "url_legacy": ("str", True)},
    "metric": {
        "label": ("str", False),
        "unit": ("text", False),
        "source_id": ("id", True),
        "decimals": ("int", False),
        "sentence": ("str", True),
        "instrument": ("str", True),
        "series_url": ("str", True),
    },
    "insight": {
        "date": ("day", False),
        "kind": ("enum:insight|hypothesis", False),
        "status": ("str", False),
        "text": ("str", False),
        "metric_id": ("id", True),
    },
    "experiment": {
        "name": ("str", False),
        "status": ("str", False),
        "hypothesis": ("str", True),
        "pillar": ("str", True),
        "start_date": ("day", True),
        "end_date": ("day", True),
        "pre_registered": ("bool", False),
        "metric_id": ("id", True),
    },
    "prediction": {
        "coach_id": ("id", False),
        "metric_id": ("id", True),
        "claim": ("str", False),
        "logged_date": ("day", False),
        "due_date": ("day", True),
        "settled_date": ("day", True),
        "kind": ("enum:number|direction|yes_no|sealed|interval|observation|unknown", False),
        "status": ("enum:pending|confirmed|refuted|expired|inconclusive|observation", False),
        "verdict_text": ("str", True),
        "grading": ("obj", True),
        "simple_guess": ("obj", True),
        "quality_flags": ("list[str]", False),
        "sealed": ("bool", False),
        "confidence": ("num", True),
        "coach_name": ("str", False),
        "retired": ("bool", False),
        "metric_key": ("str", True),
        "corrections": ("list[obj]", False),
        # `with_note` (owner ruling 2026-11-15, #6079): the call's words are published ONLY beside the platform's dated
        # note (`owner_note.required`). `claim` then carries the note's short form — so every surface that shows a held
        # call's line shows the note, never the bare words — and the words travel in `claim_with_note`, which the call's
        # own page alone renders, beside the note.
        "claim_withheld": ("enum:unsourced|no_words|with_note", True),
        "claim_with_note": ("str", True),
        # {kind, dated, required, text, short} as /api/ledger_export serves it (common.narrative_allowlist.owner_note)
        "owner_note": ("obj", True),
        # Owner rulings 2026-11-03: a settled verdict under classification review — `status` stays the stored
        # verdict; the page shows it disputed and no count treats it as verified. The reason is the API's public one.
        "classification_review": ("bool", False),
        "classification_review_reason": ("str", True),
    },
    "disagreement": {
        "topic": ("str", False),
        "coach_a": ("id", False),
        "coach_b": ("id", False),
        "claim_a": ("str", True),
        "claim_b": ("str", True),
        "status": ("enum:open|resolved|void", False),
        "resolved_date": ("day", True),
        "verdict": ("str", True),
        "metric_id": ("id", True),
    },
    "coach": {
        "name": ("str", False),
        "domain": ("str", False),
        "tier": ("enum:lead|staff", False),
        "retired": ("bool", False),
        "retired_date": ("day", True),
        "short_bio": ("str", True),
        "record": ("obj", True),
        "comparison_text": ("str", True),
        "versus_guess": ("obj", True),
        "quality": ("obj", True),
        "instrument_absent": ("obj", True),
    },
    "source": {
        "label": ("str", False),
        "category": ("str", True),
        "since": ("str", True),
        "latest": ("str", True),
        "status": ("enum:live|stale|paused|behavioral-stale|unknown", False),
        "stale_hours": ("int", True),
        "instrument_for": ("id", True),
        "behavioral": ("bool", False),
    },
    "method": {
        "name": ("str", False),
        "category": ("str", True),
        "formula": ("str", True),
        "window": ("str", True),
        "limitations": ("str", True),
        "min_n": ("int", True),
        "used_by": ("list[str]", False),
    },
    "edition": {
        "day_n": ("int", True),
        "start_date": ("day", True),
        "order": ("list[str]", False),
        "blocks": ("obj", False),
    },
    # One day since the start (#5585): the readings as served, their trailing normals computed at export
    # (scripts/publish_snapshot_day.py, which also checks the nested shapes), the week's chapter, the neighbours.
    "day": {
        "date": ("day", False),
        "day_number": ("int", False),
        "weekday": ("str", False),
        "readings": ("obj", False),
        "normals": ("obj", False),
        "chapter_id": ("id", True),
        "prev_id": ("id", True),
        "next_id": ("id", True),
        "has_weighin": ("bool", False),
        "in_window": ("obj", False),
        # M4 (#5586): the day's layers 2–3; nested shapes checked strictly by publish_snapshot_day.check_layers.
        "sleep_target_h": ("num", False),
        "workout": ("obj", True),
        "workout_state": ("enum:served|none logged|older than the served window|not served", False),
        "night": ("obj", True),
        "night_state": ("enum:served|none recorded|older than the served window|not served", False),
        "food": ("obj", True),
        "food_state": ("enum:served|not logged|pending|older than the served window|not served", False),
        "engine": ("obj", True),
        "coach_lines": ("list[obj]", False),
        "calls_settled": ("list[obj]", False),
        "calls_open": ("list[obj]", False),
        "calls_open_count": ("int", False),
    },
}
QUALITY_FLAGS = ("logging_gap", "low_power", "proxy_metric")

# ── one correction on a prediction (#5610, owner decision D 2026-11-02) ─────────────────────
# The served shape of `lambdas/web/correction_history.FIELDS` plus the exporter's `aggregate_impact`,
# pinned equal to the zod `correction` object in www/src/content.config.ts. Every date is the stored
# one or null — the original grading is a DAY (no writer recorded its time), `corrected_at` is the
# correction's recorded instant, `published_on` is null until a publication date is actually recorded.
CORRECTION_FIELDS: dict[str, tuple[str, bool]] = {
    "source": ("enum:corrections|verdict_correction|respecified", False),
    "kind": ("enum:regrade|restate|withdraw|respecify|revert", False),
    "rules": ("list[obj]", False),
    "explanation": ("str", False),
    "said_on": ("day", True),
    "original_status": ("str", True),
    "original_outcome_date": ("day", True),
    "original_outcome_notes": ("str", True),
    "corrected_status": ("str", True),
    "corrected_outcome_date": ("day", True),
    "corrected_outcome_notes": ("str", True),
    "target_before": ("day", True),
    "target_after": ("day", True),
    "corrected_at": ("str", True),
    "published_on": ("day", True),
    "reason": ("str", True),
    "evaluator_version": ("str", True),
    "aggregate_impact": ("str", True),
}


def validate_correction(c: Any, where: str) -> None:
    """One correction, strictly: exact keys, typed values, a rule id per rule, and an explanation — a
    correction whose rule has no reader words (``explanation`` null on the wire) FAILS the export."""
    if not isinstance(c, dict):
        raise SchemaError(f"{where}: expected object")
    unknown, missing = set(c) - set(CORRECTION_FIELDS), set(CORRECTION_FIELDS) - set(c)
    if unknown or missing:
        raise SchemaError(f"{where}: correction keys — unknown {sorted(unknown)}, missing {sorted(missing)}")
    if not isinstance(c.get("explanation"), str) or not c["explanation"].strip():
        rules = [r.get("id") for r in c.get("rules") or [] if isinstance(r, dict)]
        raise SchemaError(f"{where}: correction rule(s) {rules} have no reader explanation (lambdas/web/correction_rules.py)")
    for name, (kind, nullable) in CORRECTION_FIELDS.items():
        _check(kind, nullable, c[name], f"{where}.{name}")
    rules = c["rules"]
    if not rules or not all(isinstance(r, dict) and set(r) == {"id", "version"} and isinstance(r["id"], str) and r["id"] for r in rules):
        raise SchemaError(f"{where}.rules: expected a non-empty list of {{id, version}}")


class SchemaError(ValueError):
    pass


def _check(kind: str, nullable: bool, value: Any, where: str) -> None:
    if value is None:
        if nullable:
            return
        raise SchemaError(f"{where}: null not allowed")
    if kind.startswith("enum:"):
        allowed = kind[5:].split("|")
        if value not in allowed:
            raise SchemaError(f"{where}: {value!r} not in {allowed}")
        return
    if kind == "str":
        if not isinstance(value, str) or not value.strip():
            raise SchemaError(f"{where}: expected non-empty string, got {value!r}")
    elif kind == "text":
        if not isinstance(value, str):
            raise SchemaError(f"{where}: expected string, got {value!r}")
    elif kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SchemaError(f"{where}: expected int, got {value!r}")
    elif kind == "num":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SchemaError(f"{where}: expected number, got {value!r}")
    elif kind == "bool":
        if not isinstance(value, bool):
            raise SchemaError(f"{where}: expected bool, got {value!r}")
    elif kind == "day":
        if not isinstance(value, str) or not ISO_DAY.match(value):
            raise SchemaError(f"{where}: expected YYYY-MM-DD, got {value!r}")
    elif kind == "id":
        if not isinstance(value, str) or not ID_RE.match(value):
            raise SchemaError(f"{where}: bad id {value!r}")
    elif kind == "list[str]":
        if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
            raise SchemaError(f"{where}: expected list of non-empty strings")
    elif kind == "list[id]":
        if not isinstance(value, list) or not all(isinstance(x, str) and ID_RE.match(x) for x in value):
            raise SchemaError(f"{where}: expected list of ids")
    elif kind == "edges":
        if not isinstance(value, list):
            raise SchemaError(f"{where}: expected list")
        for i, e in enumerate(value):
            if not isinstance(e, dict) or e.get("type") not in OBJECT_TYPES or not isinstance(e.get("id"), str) or not ID_RE.match(e["id"]):
                raise SchemaError(f"{where}[{i}]: bad edge {e!r}")
            extra = set(e) - {"type", "id", "rel"}
            if extra:
                raise SchemaError(f"{where}[{i}]: unknown edge keys {sorted(extra)}")
    elif kind == "approval":
        if (
            not isinstance(value, dict)
            or set(value) != {"by", "at", "via"}
            or not all(isinstance(value[k], str) and value[k] for k in value)
        ):
            raise SchemaError(f"{where}: approval needs by/at/via strings")
    elif kind == "obj":
        if not isinstance(value, dict):
            raise SchemaError(f"{where}: expected object")
    elif kind == "list[obj]":
        if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
            raise SchemaError(f"{where}: expected list of objects")
    else:  # pragma: no cover — a typo in SCHEMA
        raise SchemaError(f"{where}: unknown kind {kind}")


def validate(obj: dict, type_: str) -> None:
    """Raise SchemaError unless ``obj`` is a well-formed object of ``type_`` (strict keys)."""
    if obj.get("type") != type_:
        raise SchemaError(f"{obj.get('id')}: type {obj.get('type')!r} != {type_!r}")
    fields = {**ENVELOPE, **SCHEMA[type_]}
    unknown = set(obj) - set(fields)
    if unknown:
        raise SchemaError(f"{type_} {obj.get('id')}: unknown field(s) {sorted(unknown)}")
    for name, (kind, nullable) in fields.items():
        if name not in obj:
            raise SchemaError(f"{type_} {obj.get('id')}: missing field {name}")
        _check(kind, nullable, obj[name], f"{type_} {obj.get('id')}.{name}")
    if type_ == "prediction":
        if obj["classification_review"] != bool(obj["classification_review_reason"]):
            raise SchemaError(f"prediction {obj['id']}: classification_review and its reason must come together")
        bad = [f for f in obj["quality_flags"] if f not in QUALITY_FLAGS]
        if bad:
            raise SchemaError(f"prediction {obj['id']}: unknown quality flag(s) {bad}")
        for i, c in enumerate(obj["corrections"]):
            validate_correction(c, f"prediction {obj['id']}.corrections[{i}]")
        validate_owner_note(obj)
    if "decimals" in obj and not 0 <= obj["decimals"] <= 3:
        raise SchemaError(f"metric {obj['id']}: decimals out of range")


#: The owner-ruled note's kinds and keys (owner ruling 2026-11-15, #6079; ``common.narrative_allowlist.NOTE_KINDS``).
OWNER_NOTE_KINDS = ("clarification", "grading_explanation", "scope")
OWNER_NOTE_FIELDS = ("kind", "dated", "required", "text", "short")


def owner_note_of(value: Any) -> dict | None:
    """The served note in the snapshot's shape, or None when the API served none or a malformed one (strict keys)."""
    if not isinstance(value, dict) or set(value) != set(OWNER_NOTE_FIELDS):
        return None
    if value["kind"] not in OWNER_NOTE_KINDS or not isinstance(value["dated"], str) or not ISO_DAY.match(value["dated"]):
        return None
    if not isinstance(value["required"], bool):
        return None
    if not all(isinstance(value[k], str) and value[k].strip() for k in ("text", "short")):
        return None
    return {k: value[k] for k in OWNER_NOTE_FIELDS}


def noted_claim(row: dict, claim: str, withheld: str | None, no_words: str) -> dict:
    """A ledger row's words and the owner-ruled note beside them, as the prediction's title and four fields. A REQUIRED note's
    words move to `claim_with_note` and `claim` becomes the note's short form (`claim_withheld: "with_note"`), so no list
    surface can print them bare; a note this producer cannot read withholds the words (fail closed)."""
    served = row.get("owner_note")
    note = owner_note_of(served) if not withheld else None
    out = {"claim": claim, "claim_withheld": withheld, "claim_with_note": None, "owner_note": note}
    if served and not withheld and note is None:
        out.update(claim=no_words, claim_withheld="no_words")
    elif note and note["required"]:
        out.update(claim=note["short"], claim_withheld="with_note", claim_with_note=claim)
    return {"title": out["claim"][:120], **out}


def validate_owner_note(obj: dict) -> None:
    """A prediction's note is well formed, and the words of a call ruled "publish only with its note" travel only
    in `claim_with_note`, beside that note — never in `claim`, which every list surface prints."""
    note, where = obj.get("owner_note"), f"prediction {obj.get('id')}"
    if note is not None and owner_note_of(note) != note:
        raise SchemaError(f"{where}.owner_note: malformed {note!r}")
    with_note = obj.get("claim_withheld") == "with_note"
    if with_note != (obj.get("claim_with_note") is not None):
        raise SchemaError(f"{where}: claim_with_note and claim_withheld='with_note' must come together")
    if with_note and not (note and note["required"]):
        raise SchemaError(f"{where}: words held for a note, but no required note is served")
    if note and note["required"] and not with_note:
        raise SchemaError(f"{where}: a required note's words must travel in claim_with_note, not claim")
    if with_note and obj.get("claim") != note["short"]:
        raise SchemaError(f"{where}: a with_note call's claim is the note's short form")


def envelope(**kw: Any) -> dict:
    """The publication envelope with Phase 0 defaults; callers override what they know."""
    base = {
        "visibility": "public",
        "data_through": None,
        "source": [],
        "state": "ok",
        "absent_text": None,
        "approved": None,
        "method_ids": [],
        "edges": [],
        "sample": False,
        "summary": None,
    }
    base.update(kw)
    return base


# ── fixture mode ─────────────────────────────────────────────────────────────────────────
def load_fixtures(fixtures_dir: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for type_, coll in COLLECTION_OF.items():
        path = os.path.join(fixtures_dir, f"{coll}.json")
        if not os.path.exists(path):
            out[type_] = []
            continue
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            raise SchemaError(f"{path}: expected a JSON array")
        out[type_] = data
    return out


_PROSE = re.compile(
    r'<article class="post-body">\s*<div class="prose">([\s\S]*?)</div>\s*(?:<div class="signature">[\s\S]*?</div>\s*)?</article>'
)
_SCRIPT = re.compile(r"<script\b[\s\S]*?</script\b[^>]*>|<script\b[^>]*/>", re.IGNORECASE)  # an end tag with whitespace or attributes too
_ON_ATTR = re.compile(r'\s+on[a-z]+\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', re.IGNORECASE)
_ROOT_LINK = re.compile(r'(href|src)="(/[^"]*)"')


def extract_prose(html: str, base_url: str) -> str | None:
    """The published body as published: the `.prose` block of a permalink page, with any script,
    inline handler or root-relative link made safe for a different host. None when the page has no
    prose block (the permalink changed shape) — the chapter then says the text lives on the site."""
    m = _PROSE.search(html or "")
    if not m:
        return None
    body = _SCRIPT.sub("", m.group(1))
    body = _ON_ATTR.sub("", body)
    body = _ROOT_LINK.sub(lambda mm: f'{mm.group(1)}="{base_url.rstrip("/")}{mm.group(2)}"', body)
    return body.strip() or None


# ── the appendix (the kept pages, from the page registry) ───────────────────────────────
KIT_LIVE = {"/", "/start/", "/story/", "/coaches/"}
UTILITY = {"/subscribe/", "/privacy/", "/404.html"}
GROUPS = [
    ("/cockpit/", "Today's slice"),
    ("/data/", "Detailed data pages"),
    ("/protocols/", "What he tries"),
    ("/coaching/", "The coaches, in detail"),
    ("/story/", "The story, in detail"),
    ("/journal/", "The story, in detail"),
    ("/method/", "How it's built, in detail"),
    ("/gear/", "How it's built, in detail"),
]


REFERENCE_GROUP = "Earlier front pages"
_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)


def reference_copies(site: str = os.path.join(REPO, "site")) -> list[dict]:
    """The kept copies of replaced layouts under site/reference/<date>-<slug>/ (owner ruling 2026-10-18).

    Derived from the tree, never hand-listed: each copy is a served, noindex page whose head comment
    names the last live sha (scripts/v9_reference_copies.py writes them; the #4588 v5 copies are the
    precedent). They are EXEMPT from the page registry, so the appendix reads them here (#5534). The
    date in the name is rendered in words — the site never shows an ISO date (tests/web_preview_gate.py).
    """
    root = os.path.join(site, "reference")
    if not os.path.isdir(root):
        return []
    items = []
    for name in sorted(os.listdir(root)):
        index = os.path.join(root, name, "index.html")
        if not os.path.isfile(index):
            continue
        with open(index, encoding="utf-8") as fh:
            head = fh.read(8000)
        m = _TITLE_RE.search(head)
        title = re.sub(r"\s+", " ", m.group(1)).strip() if m else name
        items.append(
            {
                "path": f"/reference/{name}/",
                "name": f"{title} — as served until {day_in_words(name[:10])}",
                "group": REFERENCE_GROUP,
                "unlisted": True,
            }
        )
    return items


def build_appendix() -> dict:
    """Every registered page that keeps an earlier design, grouped — read from qa/qa_manifest.py,
    plus the reference copies of replaced layouts (from the site/reference/ tree, #5534)."""
    sys.path.insert(0, REPO)
    try:
        from qa.qa_manifest import MANIFEST  # type: ignore
    except Exception as exc:  # pragma: no cover — the registry is in the repo
        log(f"  qa_manifest unavailable ({exc}); appendix left empty")
        return {"items": []}
    items = []
    for m in MANIFEST:
        path = m.get("path")
        if not path or path in KIT_LIVE or path in UTILITY:
            continue
        if m.get("owner") == "www":
            continue  # #5534: a v9 page is the site, not something the site keeps from an earlier design
        group = next((g for prefix, g in GROUPS if path.startswith(prefix)), "Other pages")
        items.append({"path": path, "name": m.get("name") or path, "group": group, "unlisted": bool(m.get("unlisted"))})
    items.extend(reference_copies())
    items.sort(key=lambda it: (it["group"], it["path"]))
    return {"items": items}


# ── the gate: validate · partition · dangling edges · write ─────────────────────────────
def partition(objs: dict[str, list[dict]]) -> tuple[dict[str, list[dict]], dict[str, int]]:
    public: dict[str, list[dict]] = {t: [] for t in OBJECT_TYPES}
    excluded = {"held": 0, "private": 0}
    for type_, items in objs.items():
        for o in items:
            vis = o.get("visibility")
            if vis not in VISIBILITIES:
                raise SchemaError(f"{type_} {o.get('id')}: visibility {vis!r} is not one of {VISIBILITIES}")
            if vis == "public":
                o = word_dates(o, type_=type_)
                validate(o, type_)
                public[type_].append(o)
            else:
                excluded[vis] += 1
    for type_, items in public.items():
        ids = [o["id"] for o in items]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise SchemaError(f"{type_}: duplicate id(s) {dupes}")
        items.sort(key=lambda o: o["id"])
    return public, excluded


def dangling_edges(public: dict[str, list[dict]]) -> list[str]:
    known = {(t, o["id"]) for t, items in public.items() for o in items}
    bad = []
    for t, items in public.items():
        for o in items:
            for e in o["edges"]:
                if (e["type"], e["id"]) not in known:
                    bad.append(f"{t}:{o['id']} -> {e['type']}:{e['id']}")
            for mid in o["method_ids"]:
                if ("method", mid) not in known:
                    bad.append(f"{t}:{o['id']} -> method:{mid} (method_ids)")
            for ref in ("coach_id", "coach_a", "coach_b"):
                if ref in o and ("coach", o[ref]) not in known:
                    bad.append(f"{t}:{o['id']} -> coach:{o[ref]} ({ref})")
    return bad


def _dump(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def _write_data_files(out_dir: str, data_files: dict, files: dict) -> None:
    """series/<metric>.json and pairs.json — data files beside the collections, hashed into the manifest."""
    series_dir = os.path.join(out_dir, "series")
    os.makedirs(series_dir, exist_ok=True)
    for old in os.listdir(series_dir):
        os.remove(os.path.join(series_dir, old))
    for key, payload in sorted((data_files.get("series") or {}).items()):
        text = _dump(payload)
        with open(os.path.join(series_dir, f"{key}.json"), "w", encoding="utf-8") as fh:
            fh.write(text)
        files[f"series/{key}.json"] = {"count": len(payload.get("days", [])), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    pairs = data_files.get("pairs") or {
        "as_of": None,
        "lags": [],
        "min_n": None,
        "window": None,
        "family": None,
        "lag_meaning": None,
        "method_ids": [],
        "pairs": [],
    }
    text = _dump(pairs)
    with open(os.path.join(out_dir, "pairs.json"), "w", encoding="utf-8") as fh:
        fh.write(text)
    files["pairs.json"] = {"count": len(pairs.get("pairs", [])), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    # journey.json (#5579, the Journey at /data/journey/): the weight story's published figures — the
    # platform's own rate, interval and projection (/api/journey), its short forecasts and their coverage
    # (/api/forecast), the ten-pound rungs derived from the weight series at export. Absent when the
    # API did not serve it: the page then says so and draws nothing in its place.
    journey = data_files.get("journey") or ABSENT_JOURNEY
    text = _dump(journey)
    with open(os.path.join(out_dir, "journey.json"), "w", encoding="utf-8") as fh:
        fh.write(text)
    files["journey.json"] = {"count": len(journey.get("rungs") or []), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    # own_words.json — the owner's approved first-person lines as /api/journal_quotes serves them (the day and the words
    # only; scripts/publish_snapshot_own_words.py). Always written: absent when the route did not answer.
    own_words = data_files.get("own_words") or {
        "state": "absent",
        "source": ["/api/journal_quotes"],
        "absent_text": "The platform did not serve the owner's approved lines for this snapshot.",
        "quotes": [],
    }
    text = _dump(own_words)
    with open(os.path.join(out_dir, "own_words.json"), "w", encoding="utf-8") as fh:
        fh.write(text)
    files["own_words.json"] = {"count": len(own_words.get("quotes") or []), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    # chapter_corrections.json (#6177) — the approved, platform-signed corrections /api/chapters serves
    # (scripts/publish_snapshot_chapter_corrections.py). Always written: absent when the route does not serve the field.
    chapter_corrections = data_files.get("chapter_corrections") or {
        "state": "absent",
        "source": ["/api/chapters"],
        "absent_text": "The platform did not serve chapter corrections for this snapshot.",
        "corrections": [],
    }
    text = _dump(chapter_corrections)
    with open(os.path.join(out_dir, "chapter_corrections.json"), "w", encoding="utf-8") as fh:
        fh.write(text)
    files["chapter_corrections.json"] = {
        "count": len(chapter_corrections.get("corrections") or []),
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    # chapter_editions.json (#6193) — approved second editions, written ONLY when the switch is on (an absent key writes
    # nothing, so a switch-off snapshot is unchanged; scripts/publish_snapshot_chapter_editions.py).
    editions_path = os.path.join(out_dir, "chapter_editions.json")
    if data_files.get("chapter_editions") is not None:
        text = _dump(data_files["chapter_editions"])
        with open(editions_path, "w", encoding="utf-8") as fh:
            fh.write(text)
        files["chapter_editions.json"] = {
            "count": len(data_files["chapter_editions"].get("editions") or []),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    elif os.path.exists(editions_path):
        os.remove(editions_path)  # a switch-off export over an editions export's directory leaves no edition behind
    # calibration.json — the Coaching Room's data file, present ONLY on a WEB_ROOM=1 export (CR1, built dark;
    # scripts/publish_snapshot_calibration.py). Absent key = nothing written, so a flag-off snapshot is unchanged.
    cal_path = os.path.join(out_dir, "calibration.json")
    calibration = data_files.get("calibration")
    if calibration is not None:
        text = _dump(calibration)
        with open(cal_path, "w", encoding="utf-8") as fh:
            fh.write(text)
        n_coaches = len((calibration.get("calibration") or {}).get("coaches") or [])
        files["calibration.json"] = {"count": n_coaches, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    elif os.path.exists(cal_path):
        os.remove(cal_path)  # a flag-off export over a room export's directory leaves no room file behind
    # coach_room.json — CR2's coach profiles, the same rule (scripts/publish_snapshot_coach_room.py).
    room_path = os.path.join(out_dir, "coach_room.json")
    coach_room = data_files.get("coach_room")
    if coach_room is not None:
        text = _dump(coach_room)
        with open(room_path, "w", encoding="utf-8") as fh:
            fh.write(text)
        files["coach_room.json"] = {
            "count": len(coach_room.get("coaches") or {}),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    elif os.path.exists(room_path):
        os.remove(room_path)
    # lab.json — the Laboratory's data file, present ONLY on a WEB_LAB=1 export (L1, built dark;
    # scripts/publish_snapshot_lab.py). Absent key = nothing written, so a flag-off snapshot is unchanged.
    lab_path = os.path.join(out_dir, "lab.json")
    lab = data_files.get("lab")
    if lab is not None:
        text = _dump(lab)
        with open(lab_path, "w", encoding="utf-8") as fh:
            fh.write(text)
        files["lab.json"] = {"count": len(lab.get("lab_experiments") or []), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    elif os.path.exists(lab_path):
        os.remove(lab_path)  # a flag-off export over a Lab export's directory leaves no Lab file behind
    # story.json — the Human Story's data file, present ONLY on a WEB_STORY=1 export (HS1, built dark;
    # scripts/publish_snapshot_story.py). Absent key = nothing written, so a flag-off snapshot is unchanged.
    story_path = os.path.join(out_dir, "story.json")
    story = data_files.get("story")
    if story is not None:
        text = _dump(story)
        with open(story_path, "w", encoding="utf-8") as fh:
            fh.write(text)
        files["story.json"] = {
            "count": len(story.get("installments_index") or []),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    elif os.path.exists(story_path):
        os.remove(story_path)  # a flag-off export over a story export's directory leaves no story file behind
    # forecasts.json — the rules-based platform forecasts (#6170; scripts/publish_snapshot_forecasts.py), present ONLY when
    # the public route served one (none while the stream is dark) or on a WEB_FORECAST=1 fixture export.
    fc_path = os.path.join(out_dir, "forecasts.json")
    forecasts = data_files.get("forecasts")
    if forecasts is not None:
        text = _dump(forecasts)
        with open(fc_path, "w", encoding="utf-8") as fh:
            fh.write(text)
        files["forecasts.json"] = {
            "count": len(forecasts.get("forecasts") or []),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    elif os.path.exists(fc_path):
        os.remove(fc_path)  # an export with no forecast over a directory that had one leaves no forecast file behind
    __import__("publish_snapshot_structured").write(out_dir, data_files, files, _dump)  # #6408: only while method 2 is public


ABSENT_JOURNEY = {
    "state": "absent",
    "absent_text": "The platform did not serve the journey figures for this snapshot.",
    "as_of": None,
    "data_through": None,
    "sample": False,
    "source": ["/api/journey", "/api/forecast", "/api/series"],
    "method_ids": [],
    "metric_id": "weight_lbs",
    "unit": "lb",
    "rungs": [],
    "forecasts": [],
    "markers": [],
    "composition": None,
    "phenoage": None,
    "bp": None,
    "tape_date": None,
}

JOURNEY_NUMBERS = (
    "start_weight_lbs",
    "goal_weight_lbs",
    "current_weight_lbs",
    "lost_lbs",
    "remaining_lbs",
    "progress_pct",
    "weighin_count",
    "weekly_rate_lbs",
    "weekly_rate_ci_low",
    "weekly_rate_ci_high",
    "weighin_span_days",
    "days_to_goal",
    "day_n",
    "silent_days",
)
# The body beside the weight (#5583): every field nullable, every number a number when present.
JOURNEY_COMPOSITION_NUMBERS = (
    "days_before_start",
    "total_mass_lb",
    "body_fat_pct",
    "lean_mass_lb",
    "fat_mass_lb",
    "visceral_fat_lb",
    "visceral_fat_g",
    "android_fat_pct",
    "gynoid_fat_pct",
    "ag_ratio",
    "almi_kg_m2",
    "almi_percentile",
    "visceral_target_lb",
    "days_since",
)
# Owner ruling 2026-11-14: a figure of HIS phenotypic age is never written — at any precision it is his age to about
# a year (the formula is linear in age, the markers are public). What is written is the markers-only reference line.
PHENOAGE_KEYS = {"as_of", "drivers", "reference"}
PHENOAGE_REFERENCE_KEYS = {"points", "offset_low", "offset_high", "slope"}
PHENOAGE_POINT_KEYS = {"at_years", "reads_years", "offset_years"}
PHENOAGE_DRIVER_KEYS = {"name", "value", "unit", "direction", "derived"}
# No chronological age, birth date or age gap is ever written beside it; inside the `phenoage` object the key sets are
# exact at every level (validate_journey_body), so a band, a direction or a figure cannot ride along under any name.
_AGE_KEY = re.compile(r"(^|_)(age|birth|dob|chronological)", re.IGNORECASE)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _age_keys(o: Any, path: str = "journey") -> list[str]:
    if isinstance(o, dict):
        out = [f"{path}.{k}" for k in o if _AGE_KEY.search(str(k)) and k != "phenoage"]
        for k, v in o.items():
            out += _age_keys(v, f"{path}.{k}")
        return out
    if isinstance(o, list):
        return [x for i, v in enumerate(o) for x in _age_keys(v, f"{path}[{i}]")]
    return []


def validate_journey_body(journey: dict) -> None:
    """The layer-3 fields of journey.json (#5583): nullable, typed when present, and no age beside PhenoAge."""
    bad = _age_keys(journey)
    if bad:
        raise SchemaError(f"journey.json: an age or birth field is never published beside PhenoAge: {bad[:3]}")
    comp = journey.get("composition")
    if comp is not None:
        if not isinstance(comp, dict) or not ISO_DAY.match(str(comp.get("scan_date") or "")):
            raise SchemaError("journey.json: composition.scan_date must be a day")
        for k in JOURNEY_COMPOSITION_NUMBERS:
            if comp.get(k) is not None and not _is_num(comp.get(k)):
                raise SchemaError(f"journey.json: composition.{k} must be a number or null")
        if comp.get("next_recommended") is not None and not ISO_DAY.match(str(comp["next_recommended"])):
            raise SchemaError("journey.json: composition.next_recommended must be a day or null")
    pa = journey.get("phenoage")
    if pa is not None:
        if not isinstance(pa, dict) or set(pa) != PHENOAGE_KEYS or not ISO_DAY.match(str(pa.get("as_of") or "")):
            raise SchemaError("journey.json: phenoage must be exactly {as_of, drivers, reference} — never a figure of his own")
        ref = pa.get("reference")
        if (
            not isinstance(ref, dict)
            or set(ref) != PHENOAGE_REFERENCE_KEYS
            or not all(_is_num(ref[k]) for k in ("offset_low", "offset_high", "slope"))
        ):
            raise SchemaError("journey.json: phenoage.reference must be exactly {points, offset_low, offset_high, slope}")
        pts = ref.get("points")
        if (
            not isinstance(pts, list)
            or len(pts) < 2
            or any(not isinstance(pt, dict) or set(pt) != PHENOAGE_POINT_KEYS or not all(_is_num(v) for v in pt.values()) for pt in pts)
        ):
            raise SchemaError("journey.json: phenoage.reference.points must be {at_years, reads_years, offset_years} numbers")
        for d in pa.get("drivers") or []:
            if not isinstance(d, dict) or not set(d) <= PHENOAGE_DRIVER_KEYS or not d.get("name"):
                raise SchemaError(f"journey.json: bad phenoage driver {d!r}")
    bp = journey.get("bp")
    if bp is not None:
        if (
            not isinstance(bp, dict)
            or not _is_num(bp.get("systolic"))
            or not _is_num(bp.get("diastolic"))
            or not ISO_DAY.match(str(bp.get("date") or ""))
        ):
            raise SchemaError("journey.json: bp needs systolic, diastolic and a day")
    # heart_series (#5598): fixture-only. The fixture build carries the Journey's HRV here so CI renders its chart
    # without registering an `hrv` metric Start would link; the live export never writes it (it serves series/<metric>).
    for key, payload in (journey.get("heart_series") or {}).items():
        days = payload.get("days") if isinstance(payload, dict) else None
        if not isinstance(days, list) or not days or not all(isinstance(d, dict) and ISO_DAY.match(str(d.get("date") or "")) for d in days):
            raise SchemaError(f"journey.json: heart_series.{key} needs a list of dated days")
    if journey.get("tape_date") is not None and not ISO_DAY.match(str(journey["tape_date"])):
        raise SchemaError("journey.json: tape_date must be a day or null")


JOURNEY_DAYS = ("start_date", "last_weighin_date", "projected_goal_date", "projected_goal_date_earliest", "projected_goal_date_latest")


def journey_rungs(days: list[dict], start_weight: float, goal_weight: float, start_date: str) -> list[dict]:
    """Ten-pound rungs from the start down to the goal, each with the first weigh-in at or under it and
    the days since the previous rung (the first: since the start). Derived from the published series —
    a pure function so the fixture and the live export agree (tests/test_web_publication_snapshot_5530.py)."""
    import datetime as _dt

    def _d(iso: str) -> _dt.date:
        return _dt.date.fromisoformat(iso)

    readings = [(d["date"], d["value"]) for d in days if isinstance(d.get("value"), (int, float)) and not isinstance(d.get("value"), bool)]
    out: list[dict] = []
    prev = start_date
    rung = (int(start_weight) // 10) * 10
    if rung >= start_weight:
        rung -= 10
    while rung >= goal_weight and rung > 0:
        hit = next((dt for dt, v in readings if v <= rung), None)
        if hit and prev:
            out.append({"lb": rung, "date": hit, "days": (_d(hit) - _d(prev)).days})
            prev = hit
        else:
            out.append({"lb": rung, "date": None, "days": None})
            prev = None
        rung -= 10
    return out


# #6654: the homepage prints the snapshot's `generated_at` (its "Snapshot taken …" stamp), so a fixture export carries a
# FIXED, synthetic instant — the fixture build then renders the same page on every run and every day. A live export keeps
# the wall clock: there it is the truth the stamp and the nightly snapshot-age check read.
FIXTURE_GENERATED_AT = "2026-11-01T15:34:00+00:00"


def write_snapshot(
    out_dir: str,
    public: dict[str, list[dict]],
    excluded: dict[str, int],
    mode: str,
    base_url: str | None,
    appendix: dict,
    data_files: dict | None = None,
) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    data_files = data_files or {}
    files: dict[str, dict] = {}
    for type_, coll in COLLECTION_OF.items():
        text = _dump(public[type_])
        path = os.path.join(out_dir, f"{coll}.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        files[f"{coll}.json"] = {"count": len(public[type_]), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    text = _dump(appendix)
    with open(os.path.join(out_dir, "appendix.json"), "w", encoding="utf-8") as fh:
        fh.write(text)
    files["appendix.json"] = {"count": len(appendix.get("items", [])), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    _write_data_files(out_dir, data_files, files)
    as_of = max((o["as_of"] for items in public.values() for o in items), default=None)
    manifest = {
        "exporter_version": EXPORTER_VERSION,
        "mode": mode,
        "base_url": base_url if mode == "live" else None,
        "as_of": as_of,
        "generated_at": FIXTURE_GENERATED_AT if mode == "fixture" else datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files,
        "excluded": excluded,
        "note": "Only visibility=public objects are written. held/private are counted here and never serialised.",
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        fh.write(_dump(manifest))
    return manifest


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def attach_own_words_and_forecasts(data_files: dict, mode: str, fixtures_dir: str, get) -> None:
    """Data files from public routes (out of publish_snapshot.py's size ceiling): ``own_words`` (always written, absent
    when the route did not answer), ``forecasts`` (#6170) and ``structured`` (#6408, method 2) — each of the last two
    only when there is one to show (none while dark; WEB_FORECAST=1 / WEB_STRUCTURED=1 fixtures). Malformed: schema error."""
    from publish_snapshot_forecasts import resolve
    from publish_snapshot_own_words import resolve as resolve_own_words
    from publish_snapshot_structured import attach as attach_structured

    data_files["own_words"] = resolve_own_words(mode, fixtures_dir, get, log)
    try:
        forecasts = resolve(mode, fixtures_dir, get, log)
        attach_structured(data_files, mode, fixtures_dir, get, log)
    except ValueError as exc:
        raise SchemaError(str(exc)) from exc
    if forecasts is not None:
        data_files["forecasts"] = forecasts


def load_fixture_data_files(fixtures_dir: str) -> dict:
    """The series/ files and pairs.json beside the fixture collections."""
    out: dict = {"series": {}, "pairs": None}
    sdir = os.path.join(fixtures_dir, "series")
    if os.path.isdir(sdir):
        for name in sorted(os.listdir(sdir)):
            if name.endswith(".json"):
                with open(os.path.join(sdir, name), encoding="utf-8") as fh:
                    out["series"][name[:-5]] = json.load(fh)
    ppath = os.path.join(fixtures_dir, "pairs.json")
    if os.path.exists(ppath):
        with open(ppath, encoding="utf-8") as fh:
            out["pairs"] = json.load(fh)
    jpath = os.path.join(fixtures_dir, "journey.json")
    out["journey"] = None
    if os.path.exists(jpath):
        with open(jpath, encoding="utf-8") as fh:
            out["journey"] = json.load(fh)
    return out


def validate_data_files(data_files: dict, public: dict[str, list[dict]]) -> None:
    """Series and pairs are data files, not collections — a light shape check, plus every metric
    they name must be a public Metric (the derivation guard for the data room)."""
    metrics = {o["id"] for o in public["metric"]}
    for key, payload in (data_files.get("series") or {}).items():
        if key not in metrics:
            raise LookupError(f"series/{key}.json names a metric that is not public")
        days = payload.get("days")
        if not isinstance(days, list) or not days:
            raise SchemaError(f"series/{key}.json: days must be a non-empty list")
        for d in days:
            ok = (
                isinstance(d, dict)
                and ISO_DAY.match(str(d.get("date") or ""))
                and isinstance(d.get("present"), bool)
                and isinstance(d.get("gap"), bool)
            )
            if not ok:
                raise SchemaError(f"series/{key}.json: bad day row {d!r}")
            v = d.get("value")
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
                raise SchemaError(f"series/{key}.json: value must be a number or null")
    pairs = data_files.get("pairs") or {}
    for r in pairs.get("pairs") or []:
        for side in ("a", "b"):
            if r.get(side) not in metrics:
                raise LookupError(f"pairs.json names a metric that is not public: {r.get(side)}")
        if "significant" in json.dumps(r).lower():
            raise SchemaError("pairs.json: the word 'significant' is not served")
    journey = data_files.get("journey")
    if journey is not None:
        if journey.get("metric_id") not in metrics:
            raise LookupError(f"journey.json names a metric that is not public: {journey.get('metric_id')}")
        if journey.get("state") not in ("ok", "stale", "absent"):
            raise SchemaError("journey.json: state must be ok, stale or absent")
        if journey.get("state") != "absent":
            for k in JOURNEY_NUMBERS:
                v = journey.get(k)
                if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise SchemaError(f"journey.json: {k} must be a number")
            for k in JOURNEY_DAYS:
                if not ISO_DAY.match(str(journey.get(k) or "")):
                    raise SchemaError(f"journey.json: {k} must be a day")
            for r in journey.get("rungs") or []:
                if not isinstance(r.get("lb"), (int, float)) or (r.get("date") is not None and not ISO_DAY.match(str(r["date"]))):
                    raise SchemaError(f"journey.json: bad rung {r!r}")
            for f in journey.get("forecasts") or []:
                if not all(isinstance(f.get(k), (int, float)) and not isinstance(f.get(k), bool) for k in ("point", "lo", "hi")):
                    raise SchemaError(f"journey.json: bad forecast {f!r}")
        validate_journey_body(journey)
