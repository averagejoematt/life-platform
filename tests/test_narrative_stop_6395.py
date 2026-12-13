"""tests/test_narrative_stop_6395.py — #6395 stage 1: the narratives' readers read the weekly public brief, BUILT DARK.

Owner rulings 2026-12-12 on stage 0 (PR #6634): after the stop every consumer that still reads the last per-coach
narrative reads the weekly public brief; the Panel reads it week-bounded; open coach asks are closed out with a note.

What is held here (every row synthetic; no test reads the live clock — every day is passed in or patched):

  * OFF (the committed state) every consumer reads the narrative exactly as before and never the brief;
  * ON, each consumer reads the coach's brief: /api/coach_analysis, the dashboard card, the recap card's coach line,
    the moves sheet's positions, the chronicle's coach entry and the Panel's co-host material;
  * ON, the week-bounded readers (recap, chronicle, Panel) never take a brief older than their week;
  * ON, only the brief's words cross: no call, observation, cost or model field, nothing from the narrative store,
    and a brief whose provenance is private is never served, through the site's chokepoint or a raw table;
  * the ask close-out refuses unless the switch is on and the narratives have stopped, closes only the asks with no
    machine check, with the note, never touches an answer, and a second run writes nothing.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform-test")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "FAKE")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "FAKE")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("EMAIL_RECIPIENT", "owner@example.invalid")
os.environ.setdefault("EMAIL_SENDER", "platform@example.invalid")

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "lambdas" / "web", ROOT / "tests", ROOT / "deploy"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ai import budget_guard  # noqa: E402
from boto3.dynamodb.conditions import ConditionBase  # noqa: E402
from coach import coach_moves_sheet, coach_presence_gate, narrative_cadence, narrative_stop  # noqa: E402
from common import outbound_trial as ot  # noqa: E402
from content import recap_data, story_dossier  # noqa: E402
from reading_fakes import _eval  # noqa: E402
from web import (  # noqa: E402
    narrative_publication,
    site_api_coach as api,
    site_api_lambda as L,
)

ITEM = ot.NARRATIVE_CONSUMERS_REPOINTED
COMMITTED = dict(ot.DARK)
PUBLIC_PROV = {"v": 1, "families": ["persona", "whoop"], "producer": "coach.public_brief", "stamped_at": "2026-12-07T17:00:00+00:00"}
PRIVATE_PROV = {"v": 1, "families": ["journal", "persona"], "producer": "coach.public_brief", "stamped_at": "2026-12-07T17:00:00+00:00"}

# Tokens that must never cross the new path: the brief's call, observation and cost fields; the narrative store.
CLAIM = "Synthetic claim token that resting heart rate will fall."
OBS_LABEL = "synthetic-observation-label"
NARRATIVE_TEXT = "He keeps a steady routine in the narrative row this week."
NARRATIVE_OWNER_TEXT = "Matthew, you should hold this synthetic owner-register line."
LEARNING_TEXT = "synthetic learning revision token"
NARRATIVE_ASK = "Hold the narrative's synthetic ask for the week."
LEAK_TOKENS = (
    CLAIM,
    OBS_LABEL,
    NARRATIVE_TEXT,
    NARRATIVE_OWNER_TEXT,
    NARRATIVE_ASK,
    LEARNING_TEXT,
    "cost_usd",
    "dropped_items",
    "input_tokens",
    "observations",
)

READ_NEW = "He is sleeping longer on most nights this week."
READ_OLD = "He went to bed later than usual across the earlier week."
REC_NEW = "Keep the same lights-out time through the weekend."
READ_PRIVATE = "Synthetic private brief reading that must stay withheld."


def _brief(coach_id, cycle, reading, *, prov=PUBLIC_PROV, rec=REC_NEW):
    return {
        "pk": f"COACH#{coach_id}",
        "sk": f"PUBLIC_BRIEF#{cycle}",
        "coach_id": coach_id,
        "brief_cycle": cycle,
        "cycle_end": "",
        "data_through": "2026-12-06" if cycle == "2026-12-07" else "2026-11-29",
        "phase": "experiment",
        "interpretations": [{"id": "i1", "text": reading, "cites": ["o1"]}],
        "recommendations": [{"id": "r1", "text": rec, "rationale": "synthetic", "check": None}],
        "predictions": [{"id": "p1", "prediction_id": "pred_synthetic_1", "claim": CLAIM, "metric": "resting_heart_rate"}],
        "observations": [{"id": "o1", "label": OBS_LABEL, "metric": "resting_heart_rate", "last7": 50.0}],
        "dropped_items": {"interpretations": 0},
        "model": "synthetic-model",
        "cost_usd": 0.01,
        "input_tokens": 10,
        "generated_at": f"{cycle}T17:00:00+00:00",
        "generated_on": cycle,
        "provenance": prov,
    }


def _narrative(coach_id, day):
    return {
        "pk": f"COACH#{coach_id}",
        "sk": f"OUTPUT#{day}#daily_brief",
        "public_summary": NARRATIVE_TEXT,
        "content": NARRATIVE_OWNER_TEXT,
        "key_recommendation": NARRATIVE_ASK,
        "created_at": f"{day}T17:00:00+00:00",
        "data_through": day,
        "phase": "experiment",
        "provenance": PUBLIC_PROV,
    }


def _rows(coach_id="sleep_coach"):
    return [
        _brief(coach_id, "2026-11-30", READ_OLD),
        _brief(coach_id, "2026-12-07", READ_NEW),
        {**_brief(coach_id, "2026-12-07", ""), "sk": "PUBLIC_BRIEF#2026-12-07#EVIDENCE#r1", "recommendation_id": "r1"},
        _narrative(coach_id, "2026-12-09"),
        {"pk": f"COACH#{coach_id}", "sk": "LEARNING#2026-12-09", "type": "position_revision", "revised_position": LEARNING_TEXT},
    ]


class Table:
    """A small query engine: string or boto3 key conditions, the phase filter, sort order, Limit, and SET updates."""

    def __init__(self, rows):
        self.store = {(r["pk"], r["sk"]): dict(r) for r in rows}
        self.queries: list = []
        self.updates: list = []

    def _match(self, kce, eav, item):
        if isinstance(kce, ConditionBase):
            return _eval(kce, item)
        m = re.search(r"pk = (:\w+)", kce)
        if not m or item["pk"] != eav[m.group(1)]:
            return False
        bw = re.search(r"begins_with\(sk, (:\w+)\)", kce)
        return not bw or item["sk"].startswith(eav[bw.group(1)])

    def query(self, **kw):
        self.queries.append(kw)
        eav = kw.get("ExpressionAttributeValues") or {}
        items = [dict(i) for i in self.store.values() if self._match(kw["KeyConditionExpression"], eav, i)]
        fe = kw.get("FilterExpression")
        if isinstance(fe, str) and "#phase" in fe:
            items = [i for i in items if i.get("phase") in (None, eav.get(":phase_experiment"))]
        items.sort(key=lambda i: i["sk"], reverse=kw.get("ScanIndexForward") is False)
        if kw.get("Limit"):
            items = items[: kw["Limit"]]
        return {"Items": items}

    def get_item(self, Key, **_kw):
        item = self.store.get((Key["pk"], Key["sk"]))
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item, **_kw):
        self.store[(Item["pk"], Item["sk"])] = dict(Item)

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, ExpressionAttributeNames=None, **_kw):
        self.updates.append(Key)
        names = ExpressionAttributeNames or {}
        row = self.store[(Key["pk"], Key["sk"])]
        for part in UpdateExpression.removeprefix("SET ").split(","):
            lhs, rhs = (s.strip() for s in part.split("="))
            row[names.get(lhs, lhs)] = ExpressionAttributeValues[rhs]

    def read_prefixes(self):
        out = []
        for q in self.queries:
            kce = q["KeyConditionExpression"]
            if isinstance(kce, ConditionBase):
                out.append(json.dumps(kce.get_expression(), default=str))
            else:
                out.append(json.dumps(q.get("ExpressionAttributeValues") or {}, default=str))
        return " ".join(out)


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setitem(ot.DARK, ITEM, True)


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setattr(budget_guard, "current_tier", lambda: 0)
    monkeypatch.setattr(api, "_integrator_digest", lambda: None)
    monkeypatch.setattr(api, "_latest_cycle_digest", lambda: None)
    monkeypatch.setattr(api, "EXPERIMENT_START", "2026-11-30")
    monkeypatch.setattr(coach_presence_gate, "coach_absence", lambda *a, **k: None)
    monkeypatch.setattr("common.pacific_time.pacific_today", lambda: "2026-12-10")


def _analysis(monkeypatch, rows):
    raw = Table(rows)
    monkeypatch.setattr(api, "table", narrative_publication.wrap(raw))
    resp = api.handle_coach_analysis({"queryStringParameters": {"domain": "sleep"}})
    assert resp["statusCode"] == 200, resp
    return json.loads(resp["body"]), raw


def _dashboard(monkeypatch, rows):
    from health import instrument_presence

    raw = Table(rows)
    monkeypatch.setattr(L, "table", narrative_publication.wrap(raw))
    monkeypatch.setattr(api, "table", narrative_publication.wrap(Table([])))
    monkeypatch.setattr(L, "_integrator_digest", lambda: None)
    monkeypatch.setattr(instrument_presence, "absent_coaches", lambda *a, **k: {})
    resp = L.lambda_handler({"rawPath": "/api/coaching-dashboard", "requestContext": {"http": {"method": "GET"}}}, None)
    assert resp["statusCode"] == 200, resp
    return json.loads(resp["body"]), raw


def _sleep_card(body):
    hits = [c for c in body["coaches"] if READ_NEW in str(c) or READ_OLD in str(c) or NARRATIVE_TEXT in str(c)]
    assert len(hits) == 1, [c.get("position_summary") for c in body["coaches"]]
    return hits[0]


def _no_leak(payload):
    text = json.dumps(payload, default=str)
    for tok in LEAK_TOKENS:
        assert tok not in text, f"{tok!r} crossed the new path"


# ── the switch ──────────────────────────────────────────────────────────────────────────────────
def test_stage_1_rides_the_stage_0_line_which_ships_dark_and_reads_only_an_exact_true(monkeypatch):
    """Mutation: ``repointed`` returning a truthy non-True (or ignoring the line) reds this."""
    assert COMMITTED[ITEM] is False and narrative_stop.repointed() is False
    for bad in (1, "true", "live", None):
        monkeypatch.setitem(ot.DARK, ITEM, bad)
        assert narrative_stop.repointed() is False
    monkeypatch.setitem(ot.DARK, ITEM, True)
    assert narrative_stop.repointed() is True


# ── OFF: every consumer reads the narrative, never the brief ────────────────────────────────────
def test_off_every_consumer_reads_the_narrative_and_never_the_brief(monkeypatch, site):
    body, raw = _analysis(monkeypatch, _rows())
    assert body["analysis"] == NARRATIVE_TEXT and "read_source" not in body
    assert "PUBLIC_BRIEF#" not in raw.read_prefixes()

    body, raw = _dashboard(monkeypatch, _rows())
    assert _sleep_card(body)["position_summary"] == NARRATIVE_TEXT
    assert "PUBLIC_BRIEF#" not in raw.read_prefixes()

    raw = Table([{**_narrative("physical_coach", "2026-12-09"), "public_summary": READ_NEW}])
    line, source, status = recap_data.coach_line(raw, "2026-12-09", "session", coach_order=("physical_coach",))
    assert (line, source, status) == (READ_NEW, "COACH#physical_coach|OUTPUT#2026-12-09#daily_brief", "ok")

    raw = Table(_rows())
    assert coach_moves_sheet._positions(raw, ["sleep_coach"])["sleep_coach"]["text"] == NARRATIVE_TEXT
    entries = story_dossier._coaches(raw, {"start": "2026-12-03", "end": "2026-12-09"}, {})
    assert [e["latest_public_summary"] for e in entries] == [NARRATIVE_TEXT]
    assert "PUBLIC_BRIEF#" not in raw.read_prefixes()


def test_off_the_panel_reads_the_narrative(monkeypatch):
    import coach_panel_podcast_lambda as panel

    raw = Table(_rows())
    monkeypatch.setattr(panel, "table", raw)
    out = panel._coach_latest("sleep_coach", "2026-12-15")
    assert out["summary"] == NARRATIVE_ASK  # coach_derived_prose.served_summary: the narrative's ask first
    assert "PUBLIC_BRIEF#" not in raw.read_prefixes()


# ── ON: each consumer reads the brief ───────────────────────────────────────────────────────────
def test_on_coach_analysis_serves_the_newest_brief_with_its_date_and_nothing_else(monkeypatch, site, live):
    body, raw = _analysis(monkeypatch, _rows())
    assert body["analysis"] == READ_NEW and body["public_read"] == READ_NEW
    assert body["key_recommendation"] == REC_NEW
    assert body["generated_at"] == "2026-12-07T17:00:00+00:00" and body["data_through"] == "2026-12-06"
    assert body["brief_cycle"] == "2026-12-07" and body["read_source"] == "weekly_public_brief"
    assert body["as_of_day_n"] == 8  # 2026-12-07 on a 2026-11-30 genesis — from the brief's own stamp
    assert body["summary_state"] == "current"
    _no_leak(body)
    reads = raw.read_prefixes()
    assert "OUTPUT#" not in reads and "LEARNING#" not in reads, "the narrative store is not read on the new path"


def test_on_the_dashboard_card_is_the_brief_with_no_calls_counted(monkeypatch, site, live):
    body, raw = _dashboard(monkeypatch, _rows())
    card = _sleep_card(body)
    assert card["position_summary"] == READ_NEW
    assert card["analysis_generated_at"] == "2026-12-07T17:00:00+00:00"
    assert card["analysis_data_through"] == "2026-12-06"
    assert card["prediction_count"] == 0 and card["summary_state"] == "current"
    _no_leak(body)
    assert "OUTPUT#" not in raw.read_prefixes()


def test_on_the_recap_line_is_a_sentence_of_the_brief_of_the_cards_own_week(live):
    raw = Table([_brief("physical_coach", "2026-11-30", READ_OLD), _brief("physical_coach", "2026-12-07", READ_NEW)])
    line, source, status = recap_data.coach_line(raw, "2026-12-09", "session", coach_order=("physical_coach",))
    assert (line, source, status) == (READ_NEW, "COACH#physical_coach|PUBLIC_BRIEF#2026-12-07", "ok")
    # Monday 2026-12-07 is the edge: its own brief, never the week before's.
    assert recap_data.coach_line(raw, "2026-12-06", "session", coach_order=("physical_coach",))[0] == READ_OLD
    # A card whose week has no brief draws no line — never an older brief.
    assert recap_data.coach_line(raw, "2026-12-15", "session", coach_order=("physical_coach",)) == (None, None, "absent")


def test_on_the_recap_line_says_unreadable_when_the_brief_read_fails(live):
    class Broken(Table):
        def query(self, **kw):
            raise RuntimeError("synthetic AccessDenied")

    assert recap_data.coach_line(Broken([]), "2026-12-09", "session", coach_order=("physical_coach",)) == (None, None, "unreadable")


def test_on_the_moves_sheet_position_is_the_brief_with_its_provenance(live):
    pos = coach_moves_sheet._positions(Table(_rows()), ["sleep_coach"])["sleep_coach"]
    assert pos == {"text": READ_NEW, "as_of": "2026-12-07", "provenance": PUBLIC_PROV}


def test_on_the_chronicle_entry_is_the_brief_written_in_its_week(live):
    wk = {"start": "2026-12-03", "end": "2026-12-09"}
    entries = story_dossier._coaches(Table(_rows()), wk, {"sleep_coach": "Synthetic Name"})
    assert len(entries) == 1
    e = entries[0]
    assert (e["coach_id"], e["latest_date"], e["latest_public_summary"], e["latest_key_recommendation"]) == (
        "sleep_coach",
        "2026-12-07",
        READ_NEW,
        REC_NEW,
    )
    _no_leak(entries)
    assert story_dossier._coaches(Table(_rows()), {"start": "2026-12-10", "end": "2026-12-16"}, {}) == []


def test_on_the_panel_reads_the_brief_of_the_episodes_week_and_never_an_older_one(monkeypatch, live):
    import coach_panel_podcast_lambda as panel

    raw = Table(_rows())
    monkeypatch.setattr(panel, "table", raw)
    assert panel._coach_latest("sleep_coach", "2026-12-08") == {"summary": READ_NEW, "themes": []}
    assert panel._coach_latest("sleep_coach", "2026-12-15") is None, "an episode's week with no brief gets no material"
    assert panel._coach_latest("sleep_coach", "2026-12-01") == {"summary": READ_OLD, "themes": []}
    monkeypatch.setattr(panel, "pacific_today", lambda: "2026-12-10")
    assert panel._coach_latest("sleep_coach") == {"summary": READ_NEW, "themes": []}, "no `until`: bounded at today's week"
    assert "OUTPUT#" not in raw.read_prefixes()


# ── privacy: a brief whose provenance is private never crosses ──────────────────────────────────
def test_on_a_private_brief_is_never_served_on_any_path(monkeypatch, site, live):
    rows = [_brief("sleep_coach", "2026-11-30", READ_OLD), _brief("sleep_coach", "2026-12-07", READ_PRIVATE, prov=PRIVATE_PROV)]
    body, _ = _analysis(monkeypatch, rows)
    assert body["analysis"] == READ_OLD and READ_PRIVATE not in json.dumps(body)
    body, _raw = _dashboard(monkeypatch, rows)
    assert READ_PRIVATE not in json.dumps(body)

    phys = [{**r, "pk": "COACH#physical_coach", "coach_id": "physical_coach"} for r in rows]
    assert recap_data.coach_line(Table(phys), "2026-12-09", "session", coach_order=("physical_coach",)) == (None, None, "absent")
    assert coach_moves_sheet._positions(Table(rows), ["sleep_coach"])["sleep_coach"]["text"] == READ_OLD
    assert story_dossier._coaches(Table(rows), {"start": "2026-12-03", "end": "2026-12-09"}, {}) == []
    assert narrative_stop.panel_read(Table(rows), "sleep_coach", "2026-12-08") is None
    unstamped = [{k: v for k, v in r.items() if k != "provenance"} for r in rows]
    assert narrative_stop.newest(Table(unstamped), "sleep_coach") is None, "a raw row with no stamp is not publishable"


def test_only_the_brief_row_itself_counts_never_its_evidence_revision_or_dispute_rows():
    """A newer cycle with only a dispute, revision or evidence row has no brief: the newest brief is the older one."""
    rows = [_brief("sleep_coach", "2026-11-30", READ_OLD)]
    for tag in ("#DISPUTE#sleep_coach-nutrition_coach#hrv", "#REVISION#2026-12-07T17:00:00+00:00#0", "#EVIDENCE#r1"):
        rows.append({**_brief("sleep_coach", "2026-12-07", READ_NEW), "sk": f"PUBLIC_BRIEF#2026-12-07{tag}"})
    assert narrative_stop.newest(Table(rows), "sleep_coach")["sk"] == "PUBLIC_BRIEF#2026-11-30"
    assert narrative_stop.latest_read(Table(rows), "sleep_coach")["public_summary"] == READ_OLD


def test_as_read_carries_only_the_briefs_words_and_dates():
    read = narrative_stop.as_read(_brief("sleep_coach", "2026-12-07", READ_NEW))
    assert set(read) == {
        "pk",
        "sk",
        "coach_id",
        "brief_cycle",
        "public_summary",
        "key_recommendation",
        "themes",
        "created_at",
        "generated_at",
        "data_through",
        "derived_from",
        "read_source",
        "provenance",
    }
    _no_leak(read)
    assert read["derived_from"] == {"as_of": "2026-12-07T17:00:00+00:00", "predictions": []}


# ── the ask close-out ───────────────────────────────────────────────────────────────────────────
def _asks():
    def ask(cid, slug, status="pending", check=None):
        return {
            "pk": f"COACH#{cid}",
            "sk": f"COMMITMENT#commit_20261201_{slug}",
            "commitment_id": f"commit_20261201_{slug}",
            "created_date": "2026-12-01",
            "window_days": 7,
            "status": status,
            "action_check": check,
        }

    return [
        ask("sleep_coach", "open_no_check"),
        ask("mind_coach", "open_no_check_two"),
        ask("physical_coach", "open_checked", check={"metric": "steps", "direction": "up"}),
        ask("sleep_coach", "already_kept", status="kept"),
        {
            "pk": "USER#matthew#SOURCE#decisions",
            "sk": "ASKRESPONSE#sleep_coach#commit_20261201_open_no_check#t",
            "state": "not_yet_decided",
        },
    ]


IDS = ["sleep_coach", "mind_coach", "physical_coach"]


@pytest.fixture
def stopped(monkeypatch):
    monkeypatch.setattr(narrative_cadence, "RETIRED_ON", "2026-12-14")


def test_the_closer_refuses_unless_the_switch_is_on_and_the_narratives_have_stopped(monkeypatch):
    t = Table(_asks())
    with pytest.raises(RuntimeError, match="NARRATIVE_CONSUMERS_REPOINTED"):
        narrative_stop.close_open_asks(t, IDS, "2026-12-14", apply=True, log=lambda s: None)
    monkeypatch.setitem(ot.DARK, ITEM, True)
    with pytest.raises(RuntimeError, match="not stopped"):
        narrative_stop.close_open_asks(t, IDS, "2026-12-14", apply=True, log=lambda s: None)
    monkeypatch.setattr(narrative_cadence, "RETIRED_ON", "2026-12-14")
    with pytest.raises(RuntimeError, match="not stopped"):
        narrative_stop.close_open_asks(t, IDS, "2026-12-13", apply=True, log=lambda s: None)
    assert t.queries == [] and t.updates == [], "a refusal reads and writes nothing"


def test_the_dry_run_writes_nothing(live, stopped):
    t = Table(_asks())
    out = narrative_stop.close_open_asks(t, IDS, "2026-12-14", apply=False, log=lambda s: None)
    assert out == {"to_close": 2, "left_to_grader": 1, "applied": False} and t.updates == []


def test_the_closer_closes_only_the_unchecked_open_asks_with_the_note_and_a_second_run_is_a_no_op(live, stopped):
    t = Table(_asks())
    before = {k: dict(v) for k, v in t.store.items()}
    out = narrative_stop.close_open_asks(t, IDS, "2026-12-14", apply=True, log=lambda s: None)
    assert out == {"closed": 2, "left_to_grader": 1, "applied": True}
    closed = {k for k, v in t.store.items() if v != before[k]}
    assert closed == {
        ("COACH#sleep_coach", "COMMITMENT#commit_20261201_open_no_check"),
        ("COACH#mind_coach", "COMMITMENT#commit_20261201_open_no_check_two"),
    }
    for key in closed:
        row = t.store[key]
        assert (row["status"], row["outcome"], row["outcome_date"]) == ("unresolved", "unresolved", "2026-12-14")
        assert json.loads(row["outcome_notes"]) == {"reason": "narratives retired", "algo_version": "narrative_stop/6395"}
    n = len(t.updates)
    again = narrative_stop.close_open_asks(t, IDS, "2026-12-15", apply=True, log=lambda s: None)
    assert again == {"closed": 0, "left_to_grader": 1, "applied": True} and len(t.updates) == n, "idempotent"
    assert (
        t.store[("USER#matthew#SOURCE#decisions", "ASKRESPONSE#sleep_coach#commit_20261201_open_no_check#t")]["state"] == "not_yet_decided"
    )


def test_the_driver_script_refuses_while_dark_and_closes_once_live(monkeypatch, stopped):
    import close_coach_asks_6395 as script

    t = Table(_asks())
    assert script.main([], table=t, today="2026-12-14") == 2 and t.queries == []
    monkeypatch.setitem(ot.DARK, ITEM, True)
    assert script.main([], table=t, today="2026-12-14") == 0 and t.updates == []
    assert script.main(["--apply"], table=t, today="2026-12-14") == 0 and len(t.updates) == 2
    assert script.main(["--apply"], table=t, today="2026-12-14") == 0 and len(t.updates) == 2
    assert set(script.coach_ids()) >= set(IDS)
