"""tests/test_chronicle_original_preservation_6664.py — #6664: what the writer saw is kept, and no regeneration replaces
the only original (owner decisions 2026-12-13, "Original article preservation").

What is pinned here, end to end on fakes (no AWS, no Bedrock, no mail):

  * the source fingerprint is a hash of the CANONICAL input — the same dossier hashes alike whatever its key order and
    whether a number arrived as Decimal or float (the replay-plan-id incident: never hash stored key order);
  * both writer paths store the private provenance record on the row, in the same write: the Story Desk (fingerprint of
    the dossier its writer was handed, computed in ``story_pipeline.live_week``) and the legacy writer (fingerprint of the
    gathered data, the hashes of the exact system prompt and user message it sent, and the quality-check warnings that
    used to exist only in the logs);
  * a regeneration over an existing row first keeps the whole existing item as a write-once ``PRIOR_EDITION#`` record,
    proves it reads back equal, then writes — conditionally on the row still being the one it kept; the original is
    recoverable byte for byte with its own provenance;
  * a failed preservation blocks the write: the row is unchanged and the run reports ``preservation_failed``;
  * a re-run is idempotent (one copy per edition); a concurrent change is never lost; a failed read only creates;
  * none of it is public: the chapters route's allow-list is unchanged, no public reader names the fields, and a real
    generation run puts nothing private into the preview email, the stored public fields or any S3 object.

Fixtures are the live row SHAPE (attribute names and types read from the table 2026-12-13) with synthetic values.
"""

from __future__ import annotations

import copy
import glob
import json
import os
import re
import sys
from decimal import Decimal
from types import SimpleNamespace

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
sys.path.insert(0, os.path.join(_REPO, "lambdas", "emails"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# the behaviour suite's fakes and its `env` fixture: the handler runs exactly as it does there — frozen clock, fake AI,
# fake SES/S3, nothing reaches AWS. Its fixtures are registered here by module attribute (`env` needs `frozen_clock`).
import test_wednesday_chronicle_behavior as _wcb  # noqa: E402
from content import (  # noqa: E402
    chronicle_preservation as cp,
    chronicle_revision,
    story_desk,
    story_dossier,
    story_pipeline,
    story_writers,
)
from privacy import field_tiers  # noqa: E402
from test_wednesday_chronicle_behavior import RAW_INSTALLMENT, TITLE, WEEK_END, FakeTable, _data, m  # noqa: E402

frozen_clock = _wcb.frozen_clock
_wcb_env = _wcb.env


@pytest.fixture
def chron_env(request):
    return request.getfixturevalue("_wcb_env")


PK = "USER#matthew#SOURCE#chronicle"
SENTINEL = "PRIVATE-SENTINEL-6664"
PRIVATE_NAMES = (cp.PROVENANCE_ATTR, cp.PRESERVED_ITEM_ATTR, cp.PRIOR_EDITION_PREFIX)


class _CondFailed(Exception):
    pass


_CondFailed.__name__ = "ConditionalCheckFailedException"


# ── a DynamoDB condition evaluator for the expressions the store writes ─────────────────

_TOKEN = re.compile(r"\s*(\(|\)|,|<>|=|[#:]?[A-Za-z_][A-Za-z0-9_]*)")


def _tokens(expr):
    out, pos = [], 0
    while pos < len(expr):
        mt = _TOKEN.match(expr, pos)
        if not mt:
            if expr[pos:].strip() == "":
                break
            raise ValueError(f"cannot tokenise {expr[pos:]!r}")
        out.append(mt.group(1))
        pos = mt.end()
    return out


def evaluate(expr, item, names, values):
    """True when ``item`` (None = no item) satisfies ``expr``. Supports the grammar the store uses: OR/AND/NOT, parens,
    attribute_not_exists(), size(), =, <>, IN (...). Precedence NOT > AND > OR, as DynamoDB's."""
    toks, i = _tokens(expr), [0]
    item = item or {}

    def peek():
        return toks[i[0]] if i[0] < len(toks) else None

    def take(want=None):
        t = toks[i[0]]
        if want is not None and t != want:
            raise ValueError(f"expected {want!r}, got {t!r} in {expr!r}")
        i[0] += 1
        return t

    def name(t):
        return names[t] if t.startswith("#") else t

    def operand():
        t = take()
        if t == "size":
            take("(")
            a = name(take())
            take(")")
            v = item.get(a)
            return len(v) if v is not None else None
        if t.startswith(":"):
            return values[t]
        return item.get(name(t))

    def primary():
        t = peek()
        if t == "(":
            take("(")
            v = or_expr()
            take(")")
            return v
        if t in ("attribute_not_exists", "attribute_exists"):
            take()
            take("(")
            a = name(take())
            take(")")
            return (a not in item) if t == "attribute_not_exists" else (a in item)
        left = operand()
        op = take()
        if op == "IN":
            take("(")
            opts = [operand()]
            while peek() == ",":
                take(",")
                opts.append(operand())
            take(")")
            return left in opts
        right = operand()
        return (left == right) if op == "=" else (left != right)

    def unary():
        if peek() == "NOT":
            take()
            return not unary()
        return primary()

    def and_expr():
        v = unary()
        while peek() == "AND":
            take()
            v = unary() and v
        return v

    def or_expr():
        v = and_expr()
        while peek() == "OR":
            take()
            v = and_expr() or v
        return v

    out = or_expr()
    assert peek() is None, f"trailing tokens in {expr!r}"
    return out


class CondTable:
    """A one-partition table that ENFORCES condition expressions, records every write and can be told to fail."""

    def __init__(self, rows=()):
        self.rows = {(r["pk"], r["sk"]): copy.deepcopy(r) for r in rows}
        self.puts = []
        self.fail_put_prefix = None  # an sk prefix whose put raises (a preservation write that cannot land)
        self.corrupt_reads_prefix = None  # an sk prefix whose read-back returns a different copy
        self.fail_get = False
        self.before_put = None  # a hook run before each put (a concurrent writer)

    def get_item(self, Key, ConsistentRead=False, **_):
        if self.fail_get:
            raise RuntimeError("ProvisionedThroughputExceededException")
        row = self.rows.get((Key["pk"], Key["sk"]))
        if row is None:
            return {}
        row = copy.deepcopy(row)
        if self.corrupt_reads_prefix and Key["sk"].startswith(self.corrupt_reads_prefix):
            row[cp.PRESERVED_ITEM_ATTR]["content_markdown"] = "something else"
        return {"Item": row}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None):
        if self.before_put:
            self.before_put(self, Item)
        if self.fail_put_prefix and Item["sk"].startswith(self.fail_put_prefix):
            raise RuntimeError("AccessDeniedException")
        cur = self.rows.get((Item["pk"], Item["sk"]))
        if ConditionExpression and not evaluate(ConditionExpression, cur, ExpressionAttributeNames or {}, ExpressionAttributeValues or {}):
            raise _CondFailed("The conditional request failed")
        self.puts.append(copy.deepcopy(Item))
        self.rows[(Item["pk"], Item["sk"])] = copy.deepcopy(Item)
        return {}

    def siblings(self):
        return {sk: r for (_pk, sk), r in self.rows.items() if sk.startswith(cp.PRIOR_EDITION_PREFIX)}


# ── the live row shape, synthetic values ────────────────────────────────────────────────


def _row(status="changes_requested", **over):
    """Attribute names and types as on the live table (2026-12-13); every value synthetic."""
    r = {
        "pk": PK,
        "sk": "DATE#2026-11-24",
        "date": "2026-11-24",
        "source": "chronicle",
        "week_number": Decimal("12"),
        "title": "A Synthetic Title",
        "subtitle": "Week 12 of The Measured Life",
        "stats_line": "Day 78 to Day 84 · 300.0 lbs",
        "stats": {"weight_lbs": Decimal("300.0")},
        "content_markdown": '"A Synthetic Title"\n\nSynthetic body text for the original edition.',
        "content_html": "<p>Synthetic body text for the original edition.</p>",
        "word_count": Decimal("9"),
        "has_board_interview": False,
        "series_title": "The Measured Life",
        "author": "Elena Voss",
        "_confidence_level": "MEDIUM",
        "_confidence_badge_html": "",
        "generated_at": "2026-11-25T15:04:11.000000+00:00",
        "status": status,
        "approval_token": "0" * 64,
        "draft_journal_post_html": "<html>synthetic page</html>",
        "draft_journal_post_key": "generated/journal/posts/week-12/index.html",
        "draft_journal_posts_json": json.dumps({"posts": []}),
        "draft_email_html": "<html>synthetic email</html>",
        "draft_recap_json": json.dumps({"story_so_far": "synthetic"}),
        "draft_share_kit_json": json.dumps({"caption": "synthetic"}),
        "desk_budget_json": json.dumps({"lead": {"thread_id": "t"}}),
        "desk_episode_json": json.dumps({"turns": []}),
        "desk_ledger_json": json.dumps({"threads": []}),
        "desk_findings_json": json.dumps({"post": [], "episode": []}),
        "desk_craft_json": "[]",
        "publish_hold": "craft_hold",
        "phase": "experiment",
        "cycle": Decimal("17"),
        "themes": [],
        "revisions": [
            {"at": "2026-11-30T00:00:00+00:00", "reason": "synthetic", "backup_ref": "s3://b/backups/x.json", "fields": ["title"]}
        ],
        cp.PROVENANCE_ATTR: json.dumps({"schema": cp.SCHEMA, "writer": "story_desk", "models": {"writer": "synthetic-model"}}),
    }
    if status == "changes_requested":
        r.update(changes_requested_at="2026-11-26T08:00:00+00:00", changes_requested_reason="synthetic reason")
    r.update(over)
    return r


def _g(table):
    import logging

    return {"table": table, "USER_ID": "matthew", "logger": logging.getLogger("t6664")}


@pytest.fixture
def no_archive(monkeypatch):
    from common import qa_archive

    monkeypatch.setattr(qa_archive, "archive_text", lambda *a, **k: None)


def _store(table, force=False, provenance=None):
    return m._store.store_installment(
        "2026-11-24", 12, "The Regenerated Title", "Day 78 to Day 84 · 299.0 lbs", "regenerated text", "<p>regenerated</p>", [],
        False, status="draft", approval_token="1" * 64, allow_overwrite=force, provenance=provenance, _g=_g(table),
    )  # fmt: skip


# ══ 1. the fingerprint ══════════════════════════════════════════════════════════════════


def test_the_fingerprint_is_stable_across_key_order_and_number_forms():
    a = {"weight": {"latest": Decimal("300.50"), "days": [Decimal("1"), Decimal("2")]}, "window": {"start": "s", "end": "e"}, "n": 3}
    b = {"n": Decimal("3"), "window": {"end": "e", "start": "s"}, "weight": {"days": (1, 2.0), "latest": 300.5}}
    assert cp.fingerprint(a) == cp.fingerprint(b)
    assert cp.canonical_json(a) == cp.canonical_json(b)
    assert cp.fingerprint({"s": {3, 1, 2}}) == cp.fingerprint({"s": [1, 2, 3]})
    # a real change is a different fingerprint, and a string is not the number it spells
    assert cp.fingerprint(dict(a, n=4)) != cp.fingerprint(a)
    assert cp.fingerprint({"x": "1"}) != cp.fingerprint({"x": 1})
    assert cp.fingerprint({"x": True}) != cp.fingerprint({"x": 1})


def test_the_source_record_names_sections_and_watermarks_but_carries_no_reading():
    dossier = {
        "week": 12,
        "window": {"start": "2026-11-18", "end": "2026-11-24"},
        "weight": {"latest_lbs": Decimal("271.3"), "note": SENTINEL},
        "nutrition": {"days": [{"date": "2026-11-18", "kcal": 2111}]},
        "export_watermarks": {
            "macrofactor": {"kind": "daily", "last_covered_date": "2026-11-23", "last_batch_landed": "2026-11-24T06:00Z"}
        },
    }
    rec = cp.source_record(dossier, window=dossier["window"], extra={"ledger_read": {"threads": [SENTINEL]}})
    text = json.dumps(rec)
    assert SENTINEL not in text and "271.3" not in text and "2111" not in text
    assert rec["source_fingerprint"]["sha256"] == cp.fingerprint(dossier)
    assert set(rec["sections"]) == set(dossier)
    assert rec["sections"]["nutrition"]["records"] == 1
    assert rec["export_watermarks"]["macrofactor"]["last_covered_date"] == "2026-11-23"
    assert rec["window"] == {"start": "2026-11-18", "end": "2026-11-24"}
    # a backfill that changes one section moves that section's digest and the whole fingerprint, nothing else
    moved = cp.source_record(dict(dossier, nutrition={"days": [{"date": "2026-11-18", "kcal": 2112}]}), window=dossier["window"])
    assert moved["sections"]["nutrition"]["sha256"] != rec["sections"]["nutrition"]["sha256"]
    assert moved["sections"]["weight"] == rec["sections"]["weight"]
    assert moved["source_fingerprint"] != rec["source_fingerprint"]


# ══ 2. both writer paths record provenance ════════════════════════════════════════════


class _LedgerTable:
    """What live_week reads: the ledger (BETWEEN on LEDGER#) and the published rows — none here."""

    def query(self, **_):
        return {"Items": []}

    def get_item(self, **_):
        return {}


def test_live_week_carries_the_fingerprint_of_the_dossier_its_writer_was_handed(monkeypatch):
    dossier = {
        "roster": [{"coach_id": "sleep_coach", "name": "S"}],
        "window": {"start": "2026-09-23", "end": "2026-09-29"},
        "weight": {"x": 1},
    }
    handed = {}
    monkeypatch.setattr(story_dossier, "week_dossier", lambda table, wk: (dossier, []))
    monkeypatch.setattr(story_desk, "run_desk", lambda d, ledger, week, log=None: {"featured_coaches": ["sleep_coach"]})

    def write_chronicle(d, budget, ledger, week, previous=None, **_):
        handed["dossier"] = d
        return '"Title"\n\nBody.', "end_turn"

    monkeypatch.setattr(story_writers, "write_chronicle", write_chronicle)
    monkeypatch.setattr(story_writers, "write_episode", lambda *a, **k: ({"turns": []}, "end_turn"))
    for gate in ("post", "episode", "dek"):
        monkeypatch.setattr(story_pipeline._Gates, gate, lambda self, *a, **k: [])
    monkeypatch.setattr(story_pipeline.story_editor, "enabled", lambda: False)
    monkeypatch.setattr(story_pipeline.story_ledger, "latest_visible", lambda *a, **k: {})
    monkeypatch.setattr(story_pipeline, "_published_before", lambda *a, **k: {})
    monkeypatch.setattr(story_pipeline, "load_private_calls", lambda table: None)
    out = story_pipeline.live_week(_LedgerTable(), "2026-09-29", chronicle_pk=PK, log=lambda *_: None)
    assert out is not None
    assert out["source_record"]["source_fingerprint"]["sha256"] == cp.fingerprint(handed["dossier"])
    assert out["source_record"]["window"] == dossier["window"]


def _provenance(row):
    return json.loads(row[cp.PROVENANCE_ATTR])


def _stored_date_rows(e):
    return [p for p in e["table"].puts if p.get("pk") == PK and str(p.get("sk", "")).startswith("DATE#")]


def test_the_desk_path_stores_provenance_with_the_models_its_call_sites_pass(chron_env, monkeypatch):
    dossier = {"window": {"start": "2026-07-29", "end": WEEK_END}, "weight": {"latest": Decimal("1.5")}}
    src = cp.source_record(dossier, window=dossier["window"])

    def _desk(*a, **k):
        return {
            "week": 5, "title": TITLE, "raw_installment": RAW_INSTALLMENT, "findings": {"post": [], "episode": []},
            "craft_findings": [], "budget": {}, "episode": {}, "ledger": {}, "source_record": src,
        }  # fmt: skip

    monkeypatch.setattr(story_pipeline, "live_week", _desk)
    monkeypatch.setattr(m, "_attach_desk_artifacts", lambda *a, **k: None)
    m.lambda_handler({}, None)
    (row,) = _stored_date_rows(chron_env)
    prov = _provenance(row)
    assert prov["writer"] == "story_desk" and prov["schema"] == cp.SCHEMA
    assert prov["source_fingerprint"] == src["source_fingerprint"] and prov["sections"] == src["sections"]
    assert prov["models"] == {
        "desk": cp.resolved(story_desk.DESK_MODEL),
        "writer": cp.resolved(story_writers.WRITER_MODEL),
        "fact_read": cp.resolved(story_writers.FACT_MODEL),
        "editor": None,  # STORY_EDITOR off: no editor ran
    }
    assert prov["prompts"]["desk_rubric"] == cp.text_sha(story_desk.RUBRIC)
    assert prov["prompts"]["writer_voice"] == cp.text_sha(story_writers.ELENA_VOICE)
    assert "schema_errors" in prov["quality"]


def test_the_legacy_path_stores_what_it_sent_and_the_warnings_that_lived_only_in_the_logs(chron_env, monkeypatch):
    warning = "SYNTH: recovery 1 vs actual 2 (synthetic)"
    monkeypatch.setattr(m, "_HAS_AI_VALIDATOR", True)
    monkeypatch.setattr(
        m, "validate_ai_output", lambda *a, **k: SimpleNamespace(blocked=False, warnings=[warning], block_reason=None), raising=False
    )
    monkeypatch.setattr(m, "AIOutputType", SimpleNamespace(CHRONICLE="chronicle"), raising=False)
    m.lambda_handler({}, None)
    (row,) = _stored_date_rows(chron_env)
    prov = _provenance(row)
    sent = chron_env["calls"]["ai"][0]
    assert prov["writer"] == "legacy"
    assert prov["quality"]["ai3_warnings"] == [warning]
    assert prov["quality"]["grounding_residual"] == [] and prov["quality"]["grounding_corrected"] is False
    assert prov["prompts"]["system"] == cp.text_sha(sent["system"]) and prov["prompts"]["user_message"] == cp.text_sha(sent["user"])
    data = _data()
    assert prov["source_fingerprint"]["sha256"] == cp.fingerprint({k: v for k, v in data.items() if k != "dates"})
    assert prov["window"] == data["dates"]
    from common import retry_utils

    assert prov["models"] == {"writer": cp.resolved(retry_utils.AI_MODEL), "margaret_editor": cp.resolved(m.AI_MODEL_HAIKU)}


def test_a_provenance_failure_never_costs_the_week(chron_env, monkeypatch):
    monkeypatch.setattr(cp, "source_record", lambda *a, **k: 1 / 0)
    m.lambda_handler({}, None)
    (row,) = _stored_date_rows(chron_env)
    assert cp.PROVENANCE_ATTR not in row and row["status"] == "draft"


# ══ 3. append-only editions ══════════════════════════════════════════════════════════════


def test_a_regeneration_keeps_the_original_whole_and_it_restores_byte_for_byte(no_archive):
    original = _row("changes_requested")
    t = CondTable([original])
    assert _store(t, provenance={"writer": "legacy"}) is True
    (sk, kept), = t.siblings().items()  # fmt: skip
    assert sk.startswith(f"{cp.PRIOR_EDITION_PREFIX}2026-11-24#{original['generated_at']}#")
    assert kept[cp.PRESERVED_ITEM_ATTR] == original and kept["preserved_sha256"] == cp.fingerprint(original)
    # the original's own provenance stays with it: its generated_at, its provenance record, its approval decision
    assert kept[cp.PRESERVED_ITEM_ATTR]["generated_at"] == original["generated_at"]
    assert kept[cp.PRESERVED_ITEM_ATTR][cp.PROVENANCE_ATTR] == original[cp.PROVENANCE_ATTR]
    assert kept[cp.PRESERVED_ITEM_ATTR]["changes_requested_reason"] == "synthetic reason"
    new = t.rows[(PK, "DATE#2026-11-24")]
    assert new["content_markdown"] != original["content_markdown"]
    assert new["revisions"][:-1] == original["revisions"]  # append-only history
    rec = new["revisions"][-1]
    assert rec["backup_ref"] == f"ddb:{sk}" and rec["prior_status"] == "changes_requested"
    assert rec["prior_generated_at"] == original["generated_at"] and "content_markdown" in rec["fields"]
    assert json.loads(new[cp.PROVENANCE_ATTR]) == {"writer": "legacy"}
    # recovery: the preserved item IS the original row — put it back and nothing differs, byte for byte
    restored = CondTable([new])
    restored.put_item(Item=kept[cp.PRESERVED_ITEM_ATTR])
    assert cp.canonical_json(restored.rows[(PK, "DATE#2026-11-24")]) == cp.canonical_json(original)
    assert chronicle_revision.revision_id(restored.rows[(PK, "DATE#2026-11-24")]) == chronicle_revision.revision_id(original)


def test_a_forced_regeneration_over_a_draft_or_a_published_week_keeps_it_too(no_archive):
    for status in ("draft", "published"):
        original = _row(status)
        t = CondTable([original])
        assert _store(t, force=True) is True, status
        (kept,) = t.siblings().values()
        assert kept[cp.PRESERVED_ITEM_ATTR] == original, status
        assert t.rows[(PK, "DATE#2026-11-24")]["revisions"][-1]["reason"] == "regeneration (force)"


def test_a_first_write_keeps_nothing_and_creates_only(no_archive):
    t = CondTable()
    assert _store(t) is True
    assert t.siblings() == {} and "revisions" not in t.rows[(PK, "DATE#2026-11-24")]


def test_a_protected_row_is_still_refused_and_nothing_is_copied(no_archive):
    for status in ("draft", "published", "retired"):
        original = _row(status)
        t = CondTable([original])
        assert _store(t, force=(status == "retired")) is False, status
        assert t.puts == [] and t.rows[(PK, "DATE#2026-11-24")] == original, status


# ── the failure paths: the row is untouched ──


def test_a_failed_preservation_blocks_the_write_and_the_row_is_byte_for_byte_unchanged(no_archive):
    original = _row("changes_requested")
    before = cp.canonical_json(original)
    for mode in ("put", "readback"):
        t = CondTable([original])
        if mode == "put":
            t.fail_put_prefix = cp.PRIOR_EDITION_PREFIX
        else:
            t.corrupt_reads_prefix = cp.PRIOR_EDITION_PREFIX
        with pytest.raises(cp.PreservationFailed):
            _store(t)
        assert cp.canonical_json(t.rows[(PK, "DATE#2026-11-24")]) == before, mode
        assert not [p for p in t.puts if p["sk"].startswith("DATE#")], mode


def test_the_run_reports_preservation_failed_and_mails_nothing(chron_env):
    original = _row("changes_requested", sk=f"DATE#{WEEK_END}", date=WEEK_END)
    chron_env["table"].rows.append(copy.deepcopy(original))
    real_put = FakeTable.put_item

    def _put(Item=None, **kwargs):
        if str(Item.get("sk", "")).startswith(cp.PRIOR_EDITION_PREFIX):
            raise RuntimeError("AccessDeniedException")
        return real_put(chron_env["table"], Item=Item, **kwargs)

    chron_env["table"].put_item = _put
    resp = m.lambda_handler({}, None)
    assert resp["statusCode"] == 500 and json.loads(resp["body"])["status"] == "preservation_failed"
    assert chron_env["ses"].sent == []
    (row,) = [r for r in chron_env["table"].rows if r.get("sk") == f"DATE#{WEEK_END}"]
    assert cp.canonical_json(row) == cp.canonical_json(original)
    assert _stored_date_rows(chron_env) == []
    # #6668 interaction: the week is not missed — its earlier edition stands. The run writes no MISSED# record, and the
    # missed-week recorder (generator or delivery heartbeat) sees the visible row and declines.
    assert not [p for p in chron_env["table"].puts if str(p.get("sk", "")).startswith("MISSED#")]
    from emails import chronicle_heartbeat

    verdict = chronicle_heartbeat.record_missed(
        chron_env["table"], PK, WEEK_END, chronicle_heartbeat.GENERATION_FAILED, detected_by="test", log=lambda *_: None
    )
    assert verdict == "installment_exists"


def test_a_rerun_is_idempotent_one_copy_per_edition(no_archive):
    original = _row("changes_requested")
    t = CondTable([original])
    first = cp.preserve_prior_edition(t, original, reason="r")
    second = cp.preserve_prior_edition(t, original, reason="r")  # the write-once put refuses; the read-back proves it
    assert first == second and len(t.siblings()) == 1
    # a store whose DATE# write failed after the copy landed re-runs onto the same copy
    t.rows.pop((PK, "DATE#2026-11-24"))
    t.rows[(PK, "DATE#2026-11-24")] = copy.deepcopy(original)
    assert _store(t) is True and len(t.siblings()) == 1


def test_a_change_that_lands_after_the_copy_is_never_overwritten(no_archive):
    """A privacy revision (scripts/chronicle_revision_apply.py) lands between the copy and the write: same status, new
    text, one more revision record. The status guard alone would let the regeneration erase it; the row-unchanged
    condition refuses. The approve click (status -> published) is refused the same way."""
    for concurrent in ("revision", "approve"):
        original = _row("changes_requested")
        t = CondTable([original])

        def _hook(table, item, concurrent=concurrent):
            if item["sk"].startswith("DATE#"):
                row = table.rows[(PK, "DATE#2026-11-24")]
                if concurrent == "revision":
                    row["content_markdown"] = "privacy-revised text"
                    row["revisions"] = list(row["revisions"]) + [{"at": "x", "reason": "privacy", "backup_ref": "s3://b/k", "fields": []}]
                else:
                    row["status"] = "published"

        t.before_put = _hook
        assert _store(t) is False, concurrent
        row = t.rows[(PK, "DATE#2026-11-24")]
        assert row["content_markdown"] == ("privacy-revised text" if concurrent == "revision" else original["content_markdown"])
        assert row.get("approval_token") == original["approval_token"], concurrent


def test_a_failed_read_writes_only_where_no_row_exists(no_archive):
    original = _row("changes_requested")
    t = CondTable([original])
    t.fail_get = True
    assert _store(t) is False  # the create-only condition refuses: a row it could not keep is not replaced
    assert t.rows[(PK, "DATE#2026-11-24")] == original and t.siblings() == {}
    empty = CondTable()
    empty.fail_get = True
    assert _store(empty) is True


def test_the_prior_edition_sits_beside_the_row_and_the_row_carries_no_copy(no_archive):
    """Item size: a desk row measured ~120-128 KB live; a copy inside the row would cross 400 KB by the second
    regeneration. The copy is a sibling item; the row gains one short revision record and no text."""
    t = CondTable([_row("changes_requested", draft_journal_post_html="x" * 120_000)])
    assert _store(t) is True
    new = t.rows[(PK, "DATE#2026-11-24")]
    assert cp.PRESERVED_ITEM_ATTR not in new
    assert len(json.dumps(new["revisions"][-1])) < 1_000
    assert len(json.dumps(new, default=str)) < 10_000


# ══ 4. invisible and private ════════════════════════════════════════════════════════════


def test_prior_editions_list_nowhere_an_installment_is_read():
    sk = cp.prior_edition_sk(_row())
    assert not sk.startswith("DATE#")
    assert sk > "DATE#~"  # past every `sk BETWEEN DATE#<a> AND DATE#<b>` window and every begins_with(sk, "DATE#")
    from operational.recall_freshness_qa import published_installment_dates

    kept = {"pk": PK, "sk": sk, "source": cp.PRIOR_EDITION_SOURCE, cp.PRESERVED_ITEM_ATTR: _row("published")}
    assert published_installment_dates([kept]) == []  # the one public reader that queries the partition unprefixed


def test_the_private_fields_are_registered_internal_and_never_publishable():
    for attr in (cp.PROVENANCE_ATTR, cp.PRESERVED_ITEM_ATTR):
        tier = field_tiers.tier_of("chronicle", attr)
        assert tier == field_tiers.TIER_INTERNAL and not field_tiers.is_publishable(tier)


def test_the_chapters_route_allow_list_is_unchanged():
    from web import site_api_chapters

    assert site_api_chapters.ROW_PROJECTION == ("date", "week_number", "status", "generated_at", "approved_at")


# premerge-gate: sweeps lambdas/web/, the site build and snapshot scripts for any reader that names the private fields
def test_no_public_reader_names_the_private_fields():
    from test_chronicle_revision_apply import CHRONICLE_ROW_READERS

    paths = set(CHRONICLE_ROW_READERS)
    paths |= {os.path.relpath(p, _REPO) for p in glob.glob(os.path.join(_REPO, "lambdas", "web", "*.py"))}
    paths |= {os.path.relpath(p, _REPO) for p in glob.glob(os.path.join(_REPO, "scripts", "v4_build_*.py"))}
    paths |= {os.path.relpath(p, _REPO) for p in glob.glob(os.path.join(_REPO, "scripts", "publish_snapshot*.py"))}
    paths |= {
        "lambdas/emails/chronicle_email_sender_lambda.py",
        "lambdas/emails/chronicle_render.py",
        "lambdas/emails/chronicle_approve_lambda.py",
        "lambdas/emails/chronicle_podcast_lambda.py",
        "lambdas/emails/coach_panel_podcast_lambda.py",
        "lambdas/emails/panelcast_desk.py",
    }
    assert len(paths) > 40
    offenders = []
    for rel in sorted(paths):
        src = open(os.path.join(_REPO, rel), encoding="utf-8").read()
        offenders += [f"{rel}: {n}" for n in PRIVATE_NAMES if n in src]
    assert offenders == []


def test_a_generation_run_publishes_nothing_private(chron_env, monkeypatch):
    """End to end on the preview route, over an existing row that carries a provenance record: the preview email, every
    S3 object written and every publishable field of the stored row are free of the private record and its contents."""
    prior = _row("changes_requested", sk=f"DATE#{WEEK_END}", date=WEEK_END)
    prior[cp.PROVENANCE_ATTR] = json.dumps({"quality": {"ai3_warnings": [SENTINEL]}})
    chron_env["table"].rows.append(prior)
    monkeypatch.setattr(m, "_HAS_AI_VALIDATOR", True)
    monkeypatch.setattr(
        m, "validate_ai_output", lambda *a, **k: SimpleNamespace(blocked=False, warnings=[SENTINEL], block_reason=None), raising=False
    )
    monkeypatch.setattr(m, "AIOutputType", SimpleNamespace(CHRONICLE="chronicle"), raising=False)
    m.lambda_handler({}, None)
    (row,) = _stored_date_rows(chron_env)
    assert SENTINEL in row[cp.PROVENANCE_ATTR]  # mutation control: the sentinel really is on the private record
    public = [chron_env["ses"].sent[0]["Content"]["Simple"]["Body"]["Html"]["Data"]]
    public += [str(p.get("Body")) for p in chron_env["s3"].puts]
    public += [str(row.get(f) or "") for f in chronicle_revision.REVISION_FIELDS]
    for text in public:
        assert SENTINEL not in text and cp.PROVENANCE_ATTR not in text and cp.PRIOR_EDITION_PREFIX not in text


def test_the_subscriber_email_ignores_the_private_record():
    import importlib

    cel = importlib.import_module("chronicle_email_sender_lambda")
    row = _row("published", date="2026-11-24")
    row[cp.PROVENANCE_ATTR] = json.dumps({"quality": {"ai3_warnings": [SENTINEL]}})
    subject, html = cel._build_subscriber_email(row, {"email": "reader@example.invalid"})
    assert SENTINEL not in subject + html and cp.PROVENANCE_ATTR not in subject + html
    assert "Synthetic body text" in html  # mutation control: the row's public text did go into the email
