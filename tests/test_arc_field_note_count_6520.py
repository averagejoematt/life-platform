"""#6520 — the experiment arc and the week list count the same weeks, by construction.

The coherence sentinel's `count_agreement` compares `EXPERT#experiment_arc.week_count` with the
entries `/api/field_notes` serves. Two causes could part them, and both are pinned here:

  * Count source. The arc and the list each carried their own copy of the field_notes query, with
    `Limit: 52` applied BEFORE the ADR-058 phase filter (DynamoDB evaluates Limit first), the arc
    oldest-first and the list newest-first, and only the arc scoped to `WEEK#`. Once the partition
    passes 52 rows the oldest-first read spends them on pilot notes the filter drops. Both now read
    through `experiment.field_note_weeks.current_week_notes` (all pages, no pre-filter cap).
  * A held arc. A held arc keeps serving the prior record, whose `week_count` then trails the list.
    It was held on 2026-10-31, 11-30 and 12-07, every residual a figure lifted from or rounded from a
    week note. The arc now reads the notes with their figures masked
    (`integrator_prompts.arc_week_prose`). The gate and the sentinel are unchanged.

All values are synthetic. The DynamoDB double below evaluates `Limit` before `FilterExpression` and
pages with `LastEvaluatedKey`, as the service does, so the old query shapes fail against it.
"""

import json

import pytest
import test_ai_expert_analyzer_behavior as base  # the analyzer's own DynamoDB double + frozen clock
from common import retry_utils
from common.constants import EXPERIMENT_PHASE_CURRENT
from experiment import field_note_weeks
from intelligence import integrator_prompts as ip
from pacific_clock import freeze_pacific
from web import site_api_thirdwall as tw

az, FakeModel = base.az, base.FakeModel
FN_PK = az.USER_PREFIX + "field_notes"
ARC_SK = (az.CACHE_PK, "EXPERT#experiment_arc")


@pytest.fixture(autouse=True)
def _frozen_and_hermetic(monkeypatch):
    monkeypatch.setattr(az, "datetime", base._FrozenDatetime)
    freeze_pacific(monkeypatch, az, base._FrozenDatetime)
    az._CANON_FACTS_CACHE.clear()
    monkeypatch.setattr(az, "_HAS_INTELLIGENCE_COMMON", False)
    monkeypatch.setattr(az, "_HAS_AI_VALIDATOR", False)
    monkeypatch.setattr(az, "_persona_core", None)
    monkeypatch.setattr(az, "_presence_block", lambda: "")
    monkeypatch.setattr(az, "_load_canonical_facts", dict)
    from intelligence import vendor_outage_breaker

    vendor_outage_breaker.begin_run()
    yield
    az._CANON_FACTS_CACHE.clear()


class DdbTable(base.FakeTable):
    """`base.FakeTable`, with the field_notes partition read the way DynamoDB reads it: rows in key
    order, at most `Limit` (and at most `page` per call) EVALUATED, then the phase filter, then a
    `LastEvaluatedKey` whenever evaluated rows remain."""

    def __init__(self, page=1000):
        super().__init__()
        self.page = page

    def query(self, **kw):
        terms = base._cond_terms(kw.get("KeyConditionExpression"))
        pk = next((t[2] for t in terms if t[1] == "pk"), None)
        if pk != FN_PK:
            return super().query(**kw)
        self.queries.append(kw)
        rows = sorted(
            (v for (p, _s), v in self.items.items() if p == pk), key=lambda r: r["sk"], reverse=not kw.get("ScanIndexForward", True)
        )
        for op, name, *vals in terms:
            if name == "sk" and op == "begins_with":
                rows = [r for r in rows if r["sk"].startswith(vals[0])]
        start = kw.get("ExclusiveStartKey")
        if start:
            rows = rows[[r["sk"] for r in rows].index(start["sk"]) + 1 :]
        n = min(self.page, int(kw["Limit"])) if kw.get("Limit") else self.page
        evaluated = rows[:n]
        items = evaluated
        if "FilterExpression" in kw:
            current = kw["ExpressionAttributeValues"][":phase_experiment"]
            items = [r for r in evaluated if r.get("phase", current) == current]
        out = {"Items": items}
        if len(rows) > len(evaluated):
            out["LastEvaluatedKey"] = {"pk": pk, "sk": evaluated[-1]["sk"]}
        return out


N_PILOT, N_CURRENT = 50, 12


def _partition(table):
    """50 pilot notes from earlier cycles, then 12 current-cycle notes (half carry the current phase tag,
    half carry none, the live shape), plus one non-week row in the same partition."""
    for i in range(N_PILOT):
        year, wk = 2024 + i // 52, i % 52 + 1
        table.add_raw(FN_PK, f"WEEK#{year}-W{wk:02d}", week=f"{year}-W{wk:02d}", week_label="Week 1", ai_tone="mixed", phase="pilot")
    for i in range(N_CURRENT):
        extra = {"phase": EXPERIMENT_PHASE_CURRENT} if i % 2 else {}
        table.add_raw(
            FN_PK,
            f"WEEK#2026-W{36 + i:02d}",
            week=f"2026-W{36 + i:02d}",
            week_label=f"Week {i + 1}",
            ai_tone="steady",
            ai_present="The week held its shape.",
            **extra,
        )
    table.add_raw(FN_PK, "MARKER#synthetic", note="not a week")
    return table


def _arc(text="The run found its footing and kept it."):
    return json.dumps({"arc": text, "throughline": "Showing up held.", "chapters": [{"week_label": "Week 1", "headline": "A start"}]})


def _served_count(table):
    body = json.loads(tw.handle_field_notes({"queryStringParameters": None}, _g={"table": table})["body"])
    return len(body["entries"])


def _install(monkeypatch, *replies):
    m = FakeModel(*replies)
    monkeypatch.setattr(retry_utils, "call_anthropic_raw", m)
    return m


# ═════════════════════════════════════════════════════════════════════════════
# one count source
# ═════════════════════════════════════════════════════════════════════════════


class TestOneCountSource:
    def test_the_arc_writes_the_week_count_the_list_serves(self, monkeypatch):
        """Through the real generator and the real route, over a partition larger than the old cap, read in
        one page and in many. One test, every offender reported."""
        offenders = []
        for page in (1000, 5):
            table = _partition(DdbTable(page=page))
            monkeypatch.setattr(az, "table", table)
            _install(monkeypatch, _arc())
            az.generate_experiment_arc()
            written = (table.items.get(ARC_SK) or {}).get("week_count")
            served = _served_count(table)
            if (written, served) != (N_CURRENT, N_CURRENT):
                offenders.append(f"page={page}: arc week_count {written}, list {served}, current weeks {N_CURRENT}")
        assert offenders == [], offenders

    def test_both_surfaces_issue_the_one_query(self, monkeypatch):
        table = _partition(DdbTable())
        monkeypatch.setattr(az, "table", table)
        _install(monkeypatch, _arc())
        az.generate_experiment_arc()
        _served_count(table)
        fn = [q for q in table.queries if ("=", "pk", FN_PK) in base._cond_terms(q["KeyConditionExpression"])]
        shapes = [(str(base._cond_terms(q["KeyConditionExpression"])), q.get("FilterExpression"), q.get("Limit")) for q in fn]
        assert len(fn) == 2 and shapes[0] == shapes[1], shapes
        assert [q["ScanIndexForward"] for q in fn] == [True, False]

    def test_the_list_is_newest_first_and_carries_only_weeks(self, monkeypatch):
        table = _partition(DdbTable())
        body = json.loads(tw.handle_field_notes({"queryStringParameters": None}, _g={"table": table})["body"])
        weeks = [e["week"] for e in body["entries"]]
        assert weeks == sorted(weeks, reverse=True) and all(w.startswith("2026-W") for w in weeks)

    def test_the_double_reproduces_the_drift_of_the_pre_6520_queries(self):
        """Control: the two old query shapes, run against the same partition, disagree (the arc's 52
        oldest rows are 50 pilot notes and 2 current ones). The double can see the bug."""
        from boto3.dynamodb.conditions import Key
        from experiment.phase_filter import with_phase_filter

        table = _partition(DdbTable())
        old_arc = table.query(
            **with_phase_filter(
                {"KeyConditionExpression": Key("pk").eq(FN_PK) & Key("sk").begins_with("WEEK#"), "ScanIndexForward": True, "Limit": 52}
            )
        )
        old_list = table.query(**with_phase_filter({"KeyConditionExpression": Key("pk").eq(FN_PK), "ScanIndexForward": False, "Limit": 52}))
        assert len(old_arc["Items"]) == 2 and len(old_list["Items"]) == N_CURRENT
        assert len(field_note_weeks.current_week_notes(table, az.USER_PREFIX)) == N_CURRENT


# ═════════════════════════════════════════════════════════════════════════════
# the arc's input: the notes' figures are masked
# ═════════════════════════════════════════════════════════════════════════════

NOTE = (
    "You logged 6 nights averaging 6.1 hours, and HRV averaged 41.3 ms, up from 38.2 ms in W37. "
    "Recovery sat at 52% and training ran 312 minutes, steadier than Week 2 (2026-09-14)."
)
NOTE_FIGURES = ("6.1", "41.3", "38.2", "52%", "312")


class TestArcReadsTheNotesFiguresMasked:
    def test_figures_are_masked_and_week_and_date_references_kept(self):
        out = ip.arc_week_prose(NOTE)
        assert [f for f in NOTE_FIGURES if f in out] == []
        assert all(ref in out for ref in ("W37", "Week 2", "2026-09-14"))
        assert out.count(ip.ARC_FIGURE_MASK) == 6  # 6 nights, 6.1, 41.3, 38.2, 52, 312

    @pytest.fixture
    def two_weeks(self, monkeypatch):
        table = DdbTable()
        for i, wk in enumerate(("2026-W37", "2026-W38")):
            table.add_raw(
                FN_PK,
                f"WEEK#{wk}",
                week=wk,
                week_label=f"Week {i + 2}",
                ai_tone="steady",
                ai_present=NOTE,
                ai_affirming="Sleep reached 7.2 hours on 5 nights.",
                ai_cautionary="Protein fell to 96 g.",
            )
        monkeypatch.setattr(az, "table", table)
        return table

    def test_the_arc_prompt_carries_no_note_figure(self, monkeypatch, two_weeks):
        m = _install(monkeypatch, _arc())
        az.generate_experiment_arc()
        prompt = m.prompts[0]
        leaked = [f for f in NOTE_FIGURES + ("7.2", "96 g") if f in prompt]
        assert leaked == [], f"note figures reached the arc prompt: {leaked}"
        assert "[Week 2] tone=steady" in prompt and ip.ARC_FIGURE_MASK in prompt
        assert ip.ARC_FIGURE_GUIDANCE in prompt and ip.ROLLUP_FIGURE_GUIDANCE not in prompt

    def test_a_qualitative_arc_publishes_and_a_note_figure_still_holds(self, monkeypatch, two_weeks):
        """The gate is unchanged: the arc that tells the movement in words publishes; one that restates a
        note's figure, even named with its week, now cites a number its data does not carry and holds."""
        offenders = []
        for text, want in (
            ("In Week 2 his HRV rose and his sleep lengthened; Week 3 held the gain.", True),
            ("In Week 2 his HRV averaged 41.3 ms.", False),
            ("Training ran to nearly 300 minutes in Week 3.", False),
        ):
            two_weeks.items.pop(ARC_SK, None)
            _install(monkeypatch, _arc(text), _arc(text))
            az.generate_experiment_arc()
            if (two_weeks.items.get(ARC_SK) is not None) is not want:
                offenders.append(f"{'held' if want else 'published'}: {text}")
        assert offenders == [], offenders

    def test_an_arc_that_echoes_the_mask_is_held_never_published(self, monkeypatch, two_weeks):
        text = f"In Week 2 his HRV averaged {ip.ARC_FIGURE_MASK} ms and held."
        for field in ("arc", "throughline", "chapters"):
            two_weeks.items.pop(ARC_SK, None)
            rec = json.loads(_arc())
            rec[field] = [{"week_label": "Week 2", "headline": text}] if field == "chapters" else text
            _install(monkeypatch, json.dumps(rec))
            az.generate_experiment_arc()
            assert ARC_SK not in two_weeks.items, f"a mask echoed in {field} was published"
