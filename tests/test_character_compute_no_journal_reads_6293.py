"""tests/test_character_compute_no_journal_reads_6293.py — #6293 owner decision 3 (2026-12-12): the character compute
reads no journal partition.

Since engine v1.10.0 no character score reads the day's journal entries, the 14-day journal count or the flourishing
row, yet the compute still fetched all three (the day's entries, 14 per-day existence probes, the flourishing row) and
the private receipt listed them as input rows. They are gone. Pinned here:

  1. THE SET. A full handler run over a table seeded with journal and flourishing rows for every day of the window
     reads no notion and no flourishing partition (every get_item and query is recorded, offenders reported together),
     and the stored receipt names none as an input row.
  2. THE SCORE. On a synthetic day, the record computed from the assembled data is byte-identical to the record
     computed from the same data with the four journal-side keys the removed fetches produced re-attached — the
     private record AND its public variant.
  3. THE MOOD (owner decision 4: left as is). The private mood's journal-presence read is the engagement_state record
     (adaptive-mode's presence, journal channel included); the compute still reads it, and a quiet journal still
     reaches the mood label.

Every fixture is synthetic. The engine runs under the repo config (the deployable twin of the S3 config).
"""

import copy
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("TABLE_NAME", "life-platform-test")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("S3_BUCKET", "test-bucket")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
sys.path.insert(0, os.path.join(_REPO, "lambdas", "compute"))
sys.path.insert(0, os.path.join(_REPO, "tests"))

import character_sheet_lambda as csl  # noqa: E402
import pytest  # noqa: E402
from common import constants  # noqa: E402
from content import site_writer  # noqa: E402
from experiment import effect_fitter  # noqa: E402
from health import character_engine, character_public, personal_baselines, sick_day_checker  # noqa: E402
from pacific_clock import freeze_pacific  # noqa: E402 — the PT clock the module actually calls

PREFIX = "USER#matthew#SOURCE#"
DATE = "2026-08-05"
_NOW = datetime(2026, 8, 6, 17, 35, tzinfo=timezone.utc)  # the cron slot, the day after
CONFIG = json.loads(open(os.path.join(_REPO, "config", "character_sheet.json"), encoding="utf-8").read())
JOURNAL_PARTITIONS = ("notion", "flourishing")  # the journal rows and the PERMA layer projected from them


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return _NOW if tz is not None else _NOW.replace(tzinfo=None)


@pytest.fixture
def frozen_clock(monkeypatch):
    monkeypatch.setattr(csl, "datetime", _FrozenDatetime)
    freeze_pacific(monkeypatch, csl, _FrozenDatetime)
    return _NOW


class _RecordingTable:
    """An in-memory table that honours pk + sk-range string key conditions and RECORDS the partition of every read."""

    def __init__(self, rows):
        self.store = {(r["pk"], r["sk"]): r for r in rows}
        self.reads = []  # (verb, partition)
        self.puts = []

    def _note(self, verb, pk):
        self.reads.append((verb, str(pk).split("#SOURCE#")[-1]))

    def get_item(self, Key=None, **_kw):  # noqa: N803 — boto3's keyword
        self._note("get_item", Key.get("pk"))
        item = self.store.get((Key.get("pk"), Key.get("sk")))
        return {"Item": copy.deepcopy(item)} if item is not None else {}

    def query(self, **kw):
        kce = kw.get("KeyConditionExpression")
        if kw.get("IndexName"):
            self._note("query", f"{kw['IndexName']}:index")
            return {"Items": []}
        if not isinstance(kce, str):  # a boto3 Key(...) condition: name its partition from the expression
            try:
                pk = kce.get_expression()["values"][0].get_expression()["values"][1]
            except Exception:  # noqa: BLE001 — an unparseable condition is still recorded
                pk = "unparsed"
            self._note("query", pk)
            return {"Items": []}
        eav = kw.get("ExpressionAttributeValues") or {}
        pk, lo, hi = eav.get(":pk"), eav.get(":s"), eav.get(":e")
        self._note("query", pk)
        items = [r for r in self.store.values() if r["pk"] == pk and (lo is None or lo <= r["sk"] <= hi)]
        items.sort(key=lambda r: r["sk"])
        if kw.get("Select") == "COUNT":
            return {"Count": len(items)}
        return {"Items": copy.deepcopy(items)}

    def put_item(self, Item=None, **_kw):  # noqa: N803
        self.puts.append(Item)
        self.store[(Item["pk"], Item["sk"])] = Item
        return {}

    def update_item(self, **_kw):
        return {}


def _row(source, sk, **fields):
    return {"pk": PREFIX + source, "sk": sk, **fields}


def _days_back(n):
    d0 = datetime.strptime(DATE, "%Y-%m-%d")
    return [(d0 - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n)]


def _synthetic_rows(presence="present", channels_quiet=()):
    """A synthetic day plus a journal and a flourishing row on every one of the 30 days before it."""
    rows = [
        _row("whoop", f"DATE#{DATE}", date=DATE, recovery_score=Decimal("61"), sleep_duration_hours=Decimal("7.4")),
        _row("macrofactor", f"DATE#{DATE}", date=DATE, total_calories_kcal=Decimal("2100"), total_protein_g=Decimal("160")),
        _row("apple_health", f"DATE#{DATE}", date=DATE, steps=Decimal("9000"), som_avg_valence=Decimal("0.2")),
        _row("habit_scores", f"DATE#{DATE}", date=DATE, tier0_pct=Decimal("0.8"), tier1_pct=Decimal("0.5")),
        _row("engagement_state", f"DATE#{DATE}", presence_class=presence, gap_days=Decimal("0"), channels_quiet=list(channels_quiet)),
    ]
    for d in _days_back(30):
        rows.append(_row("notion", f"DATE#{d}#journal#morning", enriched_mood=Decimal("5"), enriched_themes=["synthetic theme"]))
        rows.append(_row("notion", f"DATE#{d}#journal#evening", enriched_social_quality="deep"))
        rows.append(_row("flourishing", f"DATE#{d}", values_lived_count=Decimal("3"), social_quality_score=Decimal("10")))
    return rows


def _journal_keys_as_the_removed_fetches_built_them(table):
    """The four data keys the removed reads produced for DATE: the day's entries, their merged view, the 14-day count
    and the flourishing row — reconstructed from the seeded rows, for the before/after comparison."""
    from common.digest_utils import d2f

    entries = [d2f(r) for (pk, sk), r in sorted(table.store.items()) if pk == PREFIX + "notion" and sk.startswith(f"DATE#{DATE}#journal#")]
    days = {sk.split("#")[1] for (pk, sk) in table.store if pk == PREFIX + "notion"}
    return {
        "journal_entries": entries,
        "journal": {"themes": ["synthetic theme"], "mood_avg": 10.0},
        "journal_14d_count": sum(1 for d in _days_back(14) if d in days),
        "flourishing": d2f(table.store[(PREFIX + "flourishing", f"DATE#{DATE}")]),
    }


def _wire_handler(monkeypatch, table):
    monkeypatch.setattr(csl, "table", table)
    monkeypatch.setattr(sick_day_checker, "check_sick_day", lambda t, u, d: None)
    monkeypatch.setattr(character_engine, "EXPERIMENT_START_DATE", "2026-08-03")
    monkeypatch.setattr(constants, "EXPERIMENT_START_DATE", "2026-08-03")
    monkeypatch.setattr(character_engine, "load_character_config", lambda s3, bucket: copy.deepcopy(CONFIG))
    monkeypatch.setattr(personal_baselines, "effective_character_config", lambda cfg, tbl, prefix: cfg)
    monkeypatch.setattr(effect_fitter, "load_latest_fit", lambda tbl, user: None)
    monkeypatch.setattr(site_writer, "write_character_stats", lambda **kwargs: True)


def test_a_full_compute_reads_no_journal_partition(monkeypatch, frozen_clock):
    """THE SET: every partition a full handler run reads, with journal + flourishing rows present on every day of the
    window. Every offending read is reported together, and the receipt names no journal input row."""
    table = _RecordingTable(_synthetic_rows())
    _wire_handler(monkeypatch, table)

    out = csl.lambda_handler({"date": DATE, "force": True}, None)

    assert out["statusCode"] == 200
    read_partitions = {p for _verb, p in table.reads}
    assert {"whoop", "habit_scores", "engagement_state"} <= read_partitions  # the recorder sees the compute's reads
    offenders = sorted({f"{verb} {p}" for verb, p in table.reads if p in JOURNAL_PARTITIONS or "journal" in p})
    assert offenders == [], f"the character compute read journal partitions: {offenders}"
    receipts = [p for p in table.puts if p["pk"] == PREFIX + "character_receipt"]
    assert receipts, "the compute stored no receipt"
    rows = json.dumps(receipts[-1].get("input_rows"), default=str)
    named = [p for p in JOURNAL_PARTITIONS if f"SOURCE#{p}" in rows] + (["#journal#"] if "#journal#" in rows else [])
    assert named == [], f"the private receipt names journal input rows: {named}"


def test_the_receipt_input_rows_never_name_a_journal_partition_even_if_handed_one():
    """``collect_input_rows`` no longer lists the journal keys even when a caller still carries them."""
    data = {
        "whoop": _row("whoop", f"DATE#{DATE}"),
        "journal_entries": [_row("notion", f"DATE#{DATE}#journal#morning")],
        "flourishing": _row("flourishing", f"DATE#{DATE}"),
    }
    assert csl.collect_input_rows(data, []) == [{"pk": PREFIX + "whoop", "sks": [f"DATE#{DATE}"]}]


def _canonical(rec):
    rec = copy.deepcopy(rec)
    rec.pop("computed_at", None)
    pub = rec.get(character_public.PUBLIC_KEY)
    if isinstance(pub, dict):
        pub.pop("computed_at", None)
    return json.dumps(rec, sort_keys=True, default=str)


def test_the_score_is_byte_identical_with_and_without_the_removed_reads(monkeypatch, frozen_clock):
    """THE SCORE: the data the compute now assembles, and the same data with the four keys the removed reads produced,
    give the same private record and the same public variant, byte for byte."""
    table = _RecordingTable(_synthetic_rows())
    monkeypatch.setattr(csl, "table", table)
    after = csl.assemble_data(DATE)
    assert not {"journal_entries", "journal", "journal_14d_count", "flourishing"} & set(after)
    before = dict(copy.deepcopy(after), **_journal_keys_as_the_removed_fetches_built_them(table))
    assert before["journal_14d_count"] == 14 and len(before["journal_entries"]) == 2  # the fixture exercises every key

    prev = None
    histories = {p: [] for p in csl.PILLAR_ORDER}
    recs = {}
    for name, data in (("before", before), ("after", after)):
        rec = character_engine.compute_character_sheet(copy.deepcopy(data), prev, copy.deepcopy(histories), copy.deepcopy(CONFIG))
        rec.pop("progression_transitions", None)
        reason = character_public.attach_public_variant(rec, data, None, [], copy.deepcopy(CONFIG))
        assert reason is None
        rec.pop("public_progression_transitions", None)
        recs[name] = _canonical(rec)
    assert recs["before"] == recs["after"]


def test_the_mood_still_reads_journal_presence(monkeypatch, frozen_clock):
    """Owner decision 4 (left as is): the private mood reads presence over every manual channel, journal included —
    the engagement_state record. The compute still reads it, and a quiet journal still reaches the mood label."""
    seen = {}
    for presence in ("quiet", "dark", "present"):
        table = _RecordingTable(_synthetic_rows(presence=presence, channels_quiet=("journal",) if presence != "present" else ()))
        monkeypatch.setattr(csl, "table", table)
        data = csl.assemble_data(DATE)
        assert ("get_item", "engagement_state") in table.reads or ("query", "engagement_state") in table.reads
        rec = character_engine.compute_character_sheet(data, None, {p: [] for p in csl.PILLAR_ORDER}, copy.deepcopy(CONFIG))
        assert rec["character_mood_inputs"]["presence_class"] == presence
        seen[presence] = rec["character_mood"]
    assert seen["quiet"] == seen["dark"] == character_engine.MOOD_UNAVAILABLE
    assert seen["present"] != character_engine.MOOD_UNAVAILABLE  # the label follows the presence read, not a constant
