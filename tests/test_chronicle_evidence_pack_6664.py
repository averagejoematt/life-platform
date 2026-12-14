"""#6664 (owner decision 2026-12-14, "Chronicle evidence packs: approved") — the writer's input is kept, once, beside the row.

The 2026-12-13 change stored a FINGERPRINT of what the writer saw. A fingerprint proves which input it was and cannot
give it back. The owner's decision: keep the input itself (about 21 KB for a desk week) with each installment, write-once
and versioned, as seen at generation time, never replaced by a regeneration, without unnecessary raw sensitive content,
inside the durable export. This file pins that:

  * the desk pack is the dossier in the canonical form the fingerprint hashes — its SHA-256 IS the row's
    ``source_fingerprint.sha256``; the legacy pack is the user message as sent — its SHA-256 IS ``prompts.user_message``;
  * it is one content-addressed ``EVIDENCE#`` record per (week, input), written under ``attribute_not_exists(sk)`` and
    read back; a regeneration from a changed input adds a second record and the first is byte-for-byte unchanged;
  * each edition points at its own pack — the kept prior edition at the old one, the new row at the new one;
  * a pack that cannot be kept NEVER costs the week: the row is written and says so;
  * a rehearsal and a refused write keep nothing;
  * it restores from the DynamoDB-JSON export form to the same hash;
  * it is private: registered internal, listed by no installment reader, named by no public reader, in no email or page.

Synthetic values only. No AWS.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from decimal import Decimal

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_REPO, "lambdas"), os.path.join(_REPO, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import test_chronicle_original_preservation_6664 as _t  # noqa: E402
import test_wednesday_chronicle_behavior as _wcb  # noqa: E402
from content import (  # noqa: E402
    chronicle_preservation as cp,  # noqa: E402
    story_desk,
    story_dossier,
    story_pipeline,
    story_writers,
)
from privacy import field_tiers  # noqa: E402
from test_chronicle_original_preservation_6664 import PK, SENTINEL, CondTable, _g, _row  # noqa: E402
from test_wednesday_chronicle_behavior import RAW_INSTALLMENT, TITLE, WEEK_END, m  # noqa: E402

frozen_clock = _wcb.frozen_clock  # `env` needs it; fixtures are registered here by module attribute
_wcb_env = _wcb.env
no_archive = _t.no_archive


@pytest.fixture
def chron_env(request):
    return request.getfixturevalue("_wcb_env")


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


DOSSIER = {
    "window": {"start": "2026-11-18", "end": "2026-11-24"},
    "weight": {"week_change_lbs": Decimal("-1.50"), "weigh_ins_in_window": 6},
    "training": {"sessions": [{"day": "2026-11-19", "minutes": 48}]},
    "export_watermarks": {"whoop": {"kind": "api", "last_covered_date": "2026-11-24"}},
}


def _pack(dossier=None):
    return cp.dossier_evidence(DOSSIER if dossier is None else dossier)


def _store(table, force=False, evidence=None, provenance=None):
    return m._store.store_installment(
        "2026-11-24", 12, "The Regenerated Title", "Day 78 to Day 84 · 299.0 lbs", "regenerated text", "<p>regenerated</p>", [],
        False, status="draft", approval_token="1" * 64, allow_overwrite=force, provenance=provenance, evidence=evidence, _g=_g(table),
    )  # fmt: skip


def _packs(table):
    return {sk: r for (_pk, sk), r in table.rows.items() if sk.startswith(cp.EVIDENCE_PREFIX)}


# ══ 1. the pack is the fingerprinted input ══════════════════════════════════════════════


def test_the_desk_pack_hashes_to_the_source_fingerprint_whatever_the_key_order_or_number_form():
    pack = _pack()
    assert pack["kind"] == cp.KIND_DESK and pack["encoding"] == cp.CANONICAL
    assert _sha(pack["text"]) == cp.fingerprint(DOSSIER) == cp.source_record(DOSSIER)["source_fingerprint"]["sha256"]
    reordered = {k: DOSSIER[k] for k in reversed(list(DOSSIER))}
    reordered["weight"] = {"weigh_ins_in_window": 6, "week_change_lbs": 1.5 * -1}
    assert cp.dossier_evidence(reordered)["text"] == pack["text"]
    assert json.loads(pack["text"])["weight"]["week_change_lbs"] == -1.5  # the pack gives the values back


def test_live_week_hands_back_the_dossier_its_writer_was_handed(monkeypatch):
    dossier = {
        "roster": [{"coach_id": "sleep_coach", "name": "S"}],
        "window": {"start": "2026-09-23", "end": "2026-09-29"},
        "weight": {"x": 1},
    }
    handed = {}
    monkeypatch.setattr(story_dossier, "week_dossier", lambda table, wk: (dossier, []))
    monkeypatch.setattr(story_desk, "run_desk", lambda d, ledger, week, log=None: {"featured_coaches": ["sleep_coach"]})

    def write_chronicle(d, budget, ledger, week, previous=None, **_):
        handed["dossier"] = json.loads(cp.canonical_json(d))
        return '"Title"\n\nBody.', "end_turn"

    monkeypatch.setattr(story_writers, "write_chronicle", write_chronicle)
    monkeypatch.setattr(story_writers, "write_episode", lambda *a, **k: ({"turns": []}, "end_turn"))
    for gate in ("post", "episode", "dek"):
        monkeypatch.setattr(story_pipeline._Gates, gate, lambda self, *a, **k: [])
    monkeypatch.setattr(story_pipeline.story_editor, "enabled", lambda: False)
    monkeypatch.setattr(story_pipeline.story_ledger, "latest_visible", lambda *a, **k: {})
    monkeypatch.setattr(story_pipeline, "_published_before", lambda *a, **k: {})
    monkeypatch.setattr(story_pipeline, "load_private_calls", lambda table: None)
    out = story_pipeline.live_week(_t._LedgerTable(), "2026-09-29", chronicle_pk=PK, log=lambda *_: None)
    assert json.loads(out["evidence"]["text"]) == handed["dossier"]
    assert _sha(out["evidence"]["text"]) == out["source_record"]["source_fingerprint"]["sha256"]


# ══ 2. both writer paths keep it, and the row points at it ═════════════════════════════


def _stored(e, prefix):
    return [p for p in e["table"].puts if p.get("pk") == PK and str(p.get("sk", "")).startswith(prefix)]


def test_a_desk_week_keeps_its_dossier_and_the_row_points_at_it(chron_env, monkeypatch):
    dossier = {"window": {"start": "2026-07-29", "end": WEEK_END}, "weight": {"latest": Decimal("1.5")}}
    desk = {
        "week": 5, "title": TITLE, "raw_installment": RAW_INSTALLMENT, "findings": {"post": [], "episode": []}, "craft_findings": [],
        "budget": {}, "episode": {}, "ledger": {}, "source_record": cp.source_record(dossier, window=dossier["window"]),
        "evidence": cp.dossier_evidence(dossier),
    }  # fmt: skip
    monkeypatch.setattr(story_pipeline, "live_week", lambda *a, **k: desk)
    monkeypatch.setattr(m, "_attach_desk_artifacts", lambda *a, **k: None)
    m.lambda_handler({}, None)
    (pack,) = _stored(chron_env, cp.EVIDENCE_PREFIX)
    (row,) = _stored(chron_env, "DATE#")
    fingerprint = json.loads(row[cp.PROVENANCE_ATTR])["source_fingerprint"]["sha256"]
    assert pack["sk"] == f"{cp.EVIDENCE_PREFIX}{WEEK_END}#{fingerprint[:16]}"
    assert pack["source"] == cp.EVIDENCE_SOURCE and pack["kind"] == cp.KIND_DESK and pack["evidence_of_sk"] == f"DATE#{WEEK_END}"
    assert pack["sha256"] == fingerprint == _sha(pack[cp.EVIDENCE_ATTR])
    assert json.loads(pack[cp.EVIDENCE_ATTR]) == {"window": dossier["window"], "weight": {"latest": 1.5}}
    assert row[cp.EVIDENCE_REF_ATTR] == {
        "stored": True, "kind": cp.KIND_DESK, "sha256": fingerprint, "bytes": len(pack[cp.EVIDENCE_ATTR].encode()), "sk": pack["sk"]
    }  # fmt: skip


def test_a_legacy_week_keeps_the_message_it_sent(chron_env):
    m.lambda_handler({}, None)
    (pack,) = _stored(chron_env, cp.EVIDENCE_PREFIX)
    (row,) = _stored(chron_env, "DATE#")
    sent = chron_env["calls"]["ai"][0]["user"]
    assert pack["kind"] == cp.KIND_LEGACY and pack[cp.EVIDENCE_ATTR] == sent
    assert pack["sha256"] == json.loads(row[cp.PROVENANCE_ATTR])["prompts"]["user_message"]
    assert row[cp.EVIDENCE_REF_ATTR]["stored"] is True and row[cp.EVIDENCE_REF_ATTR]["sk"] == pack["sk"]


def test_a_rehearsal_keeps_nothing(chron_env):
    m.lambda_handler({"dry_run": True}, None)
    assert chron_env["table"].puts == []


# ══ 3. write-once and versioned ═════════════════════════════════════════════════════════


def test_a_regeneration_from_a_changed_input_adds_a_pack_and_leaves_the_original_byte_for_byte(no_archive):
    t = CondTable()
    assert _store(t, evidence=_pack()) is True
    ((first_sk, first),) = _packs(t).items()
    original = json.dumps(first, sort_keys=True, default=str)
    changed = {**DOSSIER, "weight": {"week_change_lbs": Decimal("-2.1"), "weigh_ins_in_window": 7}}  # a late weigh-in landed
    t.rows[(PK, "DATE#2026-11-24")]["status"] = "changes_requested"
    assert _store(t, evidence=_pack(changed)) is True
    packs = _packs(t)
    assert len(packs) == 2 and json.dumps(packs[first_sk], sort_keys=True, default=str) == original
    new_row = t.rows[(PK, "DATE#2026-11-24")]
    second_sk = new_row[cp.EVIDENCE_REF_ATTR]["sk"]
    assert second_sk != first_sk and _sha(packs[second_sk][cp.EVIDENCE_ATTR]) == cp.fingerprint(changed)
    # each edition points at what IT saw: the kept original at the first pack, the new row at the second
    (kept,) = t.siblings().values()
    assert kept[cp.PRESERVED_ITEM_ATTR][cp.EVIDENCE_REF_ATTR]["sk"] == first_sk
    assert cp.EVIDENCE_REF_ATTR in new_row["revisions"][-1]["fields"]


def test_a_rerun_from_the_same_input_keeps_one_pack_and_never_rewrites_it(no_archive):
    t = CondTable()
    assert _store(t, evidence=_pack()) is True
    ((sk, first),) = _packs(t).items()
    kept_at = first["kept_at"]
    t.rows[(PK, "DATE#2026-11-24")]["status"] = "changes_requested"
    assert _store(t, evidence=_pack()) is True
    assert list(_packs(t)) == [sk] and _packs(t)[sk]["kept_at"] == kept_at
    assert sum(1 for p in t.puts if p["sk"] == sk) == 1  # the second put was refused by attribute_not_exists(sk)
    assert t.rows[(PK, "DATE#2026-11-24")][cp.EVIDENCE_REF_ATTR] == {
        "stored": True, "kind": cp.KIND_DESK, "sha256": first["sha256"], "bytes": first["bytes"], "sk": sk
    }  # fmt: skip


# ══ 4. never a held week ════════════════════════════════════════════════════════════════


class _CorruptingTable(CondTable):
    def get_item(self, Key, ConsistentRead=False, **_):
        out = super().get_item(Key, ConsistentRead=ConsistentRead)
        if Key["sk"].startswith(cp.EVIDENCE_PREFIX) and out.get("Item"):
            out["Item"][cp.EVIDENCE_ATTR] = out["Item"][cp.EVIDENCE_ATTR] + " "
        return out


@pytest.mark.parametrize("how", ["put fails", "reads back different", "too large", "malformed pack"])
def test_a_pack_that_cannot_be_kept_never_costs_the_week(no_archive, monkeypatch, how):
    t, pack = CondTable(), _pack()
    if how == "put fails":
        t.fail_put_prefix = cp.EVIDENCE_PREFIX
    elif how == "reads back different":
        t = _CorruptingTable()
    elif how == "too large":
        monkeypatch.setattr(cp, "MAX_EVIDENCE_BYTES", 10)
    else:
        pack = {"kind": cp.KIND_DESK}
    assert _store(t, evidence=pack) is True
    row = t.rows[(PK, "DATE#2026-11-24")]
    assert row["status"] == "draft" and row["content_markdown"] == "regenerated text"
    ref = row[cp.EVIDENCE_REF_ATTR]
    assert ref["stored"] is False and ref["reason"] and "sk" not in ref
    if how in ("put fails", "too large", "malformed pack"):
        assert _packs(t) == {}


def test_no_pack_at_all_writes_the_row_without_a_reference(no_archive):
    t = CondTable()
    assert _store(t) is True
    assert cp.EVIDENCE_REF_ATTR not in t.rows[(PK, "DATE#2026-11-24")] and _packs(t) == {}
    assert cp.evidence_pack(None, "", log=lambda *_: None) is None
    assert cp.evidence_pack({"title": "a desk result with no pack"}, "ignored", log=lambda *_: None) is None


def test_a_refused_write_keeps_no_pack(no_archive):
    for status, force in (("draft", False), ("published", False), ("retired", True)):
        t = CondTable([_row(status)])
        assert _store(t, force=force, evidence=_pack()) is False
        assert _packs(t) == {} and t.puts == []


def test_a_cached_text_week_says_its_message_was_rebuilt():
    assert cp.evidence_pack(None, "the message", reused_cache=True)["kind"] == cp.KIND_LEGACY_REBUILT
    assert cp.evidence_pack(None, "the message")["kind"] == cp.KIND_LEGACY


# ══ 5. it comes back out of an export ═══════════════════════════════════════════════════


def test_the_pack_restores_from_the_export_form_to_the_same_hash(no_archive):
    """The weekly table export writes each item as DynamoDB JSON. The pack is a plain string attribute, so a restore is:
    deserialise the item, take ``evidence_json``, hash it — and the row's reference and provenance both name that hash."""
    from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

    t = CondTable()
    prov = cp.build(writer="story_desk", sources=cp.source_record(DOSSIER), models={}, prompts={})
    assert _store(t, evidence=_pack(), provenance=prov) is True
    row = t.rows[(PK, "DATE#2026-11-24")]
    ((_sk, pack),) = _packs(t).items()
    exported = json.dumps({"Item": {k: TypeSerializer().serialize(v) for k, v in pack.items()}})  # one line of an export file
    restored = {k: TypeDeserializer().deserialize(v) for k, v in json.loads(exported)["Item"].items()}
    text = restored[cp.EVIDENCE_ATTR]
    assert _sha(text) == restored["sha256"] == row[cp.EVIDENCE_REF_ATTR]["sha256"]
    assert _sha(text) == json.loads(row[cp.PROVENANCE_ATTR])["source_fingerprint"]["sha256"]
    assert json.loads(text)["training"]["sessions"][0]["minutes"] == 48


# ══ 6. invisible and private ════════════════════════════════════════════════════════════


def test_packs_list_nowhere_an_installment_is_read():
    sk = cp.evidence_sk("2026-11-24", "a" * 64)
    assert not sk.startswith("DATE#") and sk > "DATE#~"  # past every DATE# range and prefix read
    from operational.recall_freshness_qa import published_installment_dates

    pack = {"pk": PK, "sk": sk, "source": cp.EVIDENCE_SOURCE, cp.EVIDENCE_ATTR: "{}", "week_end": "2026-11-24"}
    assert published_installment_dates([pack]) == []  # the one public reader that queries the partition unprefixed


def test_the_pack_fields_are_registered_internal_and_never_publishable():
    for attr in (cp.EVIDENCE_ATTR, cp.EVIDENCE_REF_ATTR):
        tier = field_tiers.tier_of("chronicle", attr)
        assert tier == field_tiers.TIER_INTERNAL and not field_tiers.is_publishable(tier)


# premerge-gate: sweeps every chronicle row reader, lambdas/web/, the site build and the emails for the pack's names
def test_no_public_reader_names_the_pack():
    import glob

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
    names = (cp.EVIDENCE_ATTR, cp.EVIDENCE_REF_ATTR, f'"{cp.EVIDENCE_PREFIX}', "chronicle_evidence")
    offenders = []
    for rel in sorted(paths):
        src = open(os.path.join(_REPO, rel), encoding="utf-8").read()
        offenders += [f"{rel}: {n}" for n in names if n in src]
    assert offenders == []


def test_a_generation_run_publishes_nothing_from_the_pack(chron_env, monkeypatch):
    """End to end on the preview route with a desk pack carrying a sentinel: it is in the private record (mutation
    control) and in no email, no S3 object and no publishable field of the row."""
    from content import chronicle_revision

    dossier = {"window": {"start": "2026-07-29", "end": WEEK_END}, "owner_voice": {"answers": [SENTINEL]}}
    desk = {
        "week": 5, "title": TITLE, "raw_installment": RAW_INSTALLMENT, "findings": {"post": [], "episode": []}, "craft_findings": [],
        "budget": {}, "episode": {}, "ledger": {}, "source_record": cp.source_record(dossier, window=dossier["window"]),
        "evidence": cp.dossier_evidence(dossier),
    }  # fmt: skip
    monkeypatch.setattr(story_pipeline, "live_week", lambda *a, **k: desk)
    monkeypatch.setattr(m, "_attach_desk_artifacts", lambda *a, **k: None)
    m.lambda_handler({}, None)
    (pack,) = _stored(chron_env, cp.EVIDENCE_PREFIX)
    (row,) = _stored(chron_env, "DATE#")
    assert SENTINEL in pack[cp.EVIDENCE_ATTR]
    public = [chron_env["ses"].sent[0]["Content"]["Simple"]["Body"]["Html"]["Data"]]
    public += [str(p.get("Body")) for p in chron_env["s3"].puts]
    public += [str(row.get(f) or "") for f in chronicle_revision.REVISION_FIELDS]
    for text in public:
        assert SENTINEL not in text and cp.EVIDENCE_ATTR not in text and cp.EVIDENCE_PREFIX not in text
