"""#5796 box (a)2 — a set raise changes the prescription ONLY on the owner's recorded word.

`self_added_volume.propose_set_raises` proposes; `training.set_raise_word` records his approve / decline
(`USER#matthew#SOURCE#training_constraints / SETRAISE#<movement_key>#<decided_on>`, the `deload_word` pattern) and is the
one place an approval reaches a prescription: the generator's session (`full_body_session._prescription`, after the live
fit) and stage 1's served session (`set_raise_word.attach`) run the same `apply`. A decline keeps the movement out of the
proposals for one block. Every number below is synthetic.

The rest of the issue's acceptance — the replayed swap days (`no` before, met with the effort logged), the shorter /
under-floor swap controls and the 2-week run that proposes nothing — is `tests/test_prescription_reconciliation_5796.py`.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from training import program_structure, self_added_volume, set_raise_word

# Mondays of three consecutive complete weeks; the plan day 2026-11-11 sits in the fourth, in progress
_WEEKS = ("2026-10-19", "2026-10-26", "2026-11-02")
_DAY = "2026-11-11"
_KEY = "db_lateral_raise"
_CATALOG = {"movements": {_KEY: {"title": "Lateral Raise (Dumbbell)", "primary_muscle": "side_delts"}}}


def _row(day: str, prescribed: int, performed: int, key: str = _KEY) -> dict:
    return {
        "date": day,
        "sk": f"DATE#{day}#WORKOUT#x",
        "adherence": {
            "status": "matched",
            "movements": [
                {"movement_key": key, "programmed_working_sets": prescribed, "performed_working_sets": performed, "intensity": {}}
            ],
            "extra": [],
        },
    }


def _block(rows=None) -> dict:
    rows = rows if rows is not None else [_row(d, 3, 4) for d in _WEEKS]
    return self_added_volume.set_raise_for_plan(_DAY, rows, "measured", _CATALOG["movements"])


def _proposal() -> dict:
    (p,) = _block()["proposals"]
    return p


def _word(decision: str, decided_on: str = "2026-11-10", **kw) -> dict:
    return set_raise_word.build_record(
        proposal=_proposal(), decision=decision, words=f"{decision} the lateral raise", decided_on=decided_on, recorded_at="t", **kw
    )


def _rx(role: str = "upper_heavy") -> dict:
    from training.routine_generator import _load_json

    return program_structure.session_prescription_for_role(role, catalog_movements=_load_json("movement_catalog.json")["movements"])


def _sets(rx: dict, key: str = _KEY) -> int:
    return next(len(e["sets"]) for e in rx["exposures"] if e["movement_key"] == key)


# ── the record ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_record_carries_his_words_and_the_proposals_own_numbers():
    rec = _word("approve")
    assert rec["sk"] == "SETRAISE#db_lateral_raise#2026-11-10" and rec["decision"] == "approved"
    assert (rec["from_sets"], rec["sets"], rec["proposed_sets"]) == (3, 4, 4) and rec["words"] == "approve the lateral raise"
    assert [w["performed"] for w in rec["weeks"]] == [[4], [4], [4]] and "holds_until" not in rec
    dec = _word("decline")
    assert dec["decision"] == "declined" and dec["holds_until"] == "2026-12-21"  # 6 weeks (one block) from 2026-11-10
    assert set_raise_word.decline_hold_weeks() == 6


def test_a_word_that_is_not_a_decision_on_this_proposal_is_refused():
    bads = ({"words": "  "}, {"decision": "maybe"}, {"decided_on": "next tuesday"}, {"sets": 3}, {"sets": 5})  # 3: no raise; 5: past him
    accepted = []
    for bad in bads:
        kw = {"proposal": _proposal(), "decision": "approve", "words": "yes", "decided_on": "2026-11-10", "recorded_at": "t", **bad}
        try:
            set_raise_word.build_record(**kw)
            accepted.append(bad)
        except ValueError:
            pass
    assert accepted == [], f"refusals that were accepted: {accepted}"


def test_an_approval_past_the_volume_ceiling_headroom_is_refused_and_a_decline_is_not():
    p = _proposal()
    tight = {**p, "volume_ceiling": {**p["volume_ceiling"], "headroom_sets": 0}}
    with pytest.raises(ValueError, match="volume ceiling"):
        set_raise_word.build_record(proposal=tight, decision="approve", words="yes", decided_on="2026-11-10", recorded_at="t")
    assert set_raise_word.build_record(proposal=tight, decision="decline", words="no", decided_on="2026-11-10", recorded_at="t")


# ── the proposals: a decline holds, an approval covers ──────────────────────────────────────────────────────────────────
def test_a_decline_suppresses_the_re_proposal_for_the_hold_and_only_for_it():
    block, dec = _block(), _word("decline")
    assert block["state"] == "proposed"
    out = set_raise_word.reconcile(block, [dec], _DAY, "measured")
    assert out["proposals"] == [] and out["state"] == "none"
    assert out["held_by_decline"][0]["movement_key"] == _KEY and out["held_by_decline"][0]["holds_until"] == "2026-12-21"
    # controls: the same decline recorded AFTER the plan day does not hold it; once the hold has run out the run is proposed again
    assert set_raise_word.reconcile(block, [_word("decline", decided_on="2026-11-12")], _DAY)["state"] == "proposed"
    assert set_raise_word.reconcile(block, [dec], "2026-12-22")["state"] == "proposed"
    assert set_raise_word.reconcile(block, [dec], "2026-12-21")["state"] == "none"


def test_a_later_approval_replaces_the_decline_and_covers_the_proposal():
    out = set_raise_word.reconcile(_block(), [_word("decline", "2026-11-09"), _word("approve", "2026-11-10")], _DAY, "measured")
    assert out["proposals"] == [] and out["held_by_decline"] == []
    assert out["covered_by_approval"][0]["sets"] == 4 and out["approved_in_force"][0]["movement_key"] == _KEY


def test_with_no_word_the_proposal_stands_and_an_unread_store_is_stated():
    assert set_raise_word.reconcile(_block(), [], _DAY, "absent")["state"] == "proposed"
    unread = set_raise_word.reconcile(_block(), None, _DAY, "read_failed")
    assert unread["state"] == "proposed" and unread["records_state"] == "read_failed" and "cannot be ruled out" in unread["records_note"]


# ── the prescription: only an approval changes it ───────────────────────────────────────────────────────────────────────
def test_only_an_approval_raises_the_prescribed_working_sets():
    rx = _rx()
    assert _sets(rx) == 3
    assert set_raise_word.apply(rx, [], _DAY) is None and _sets(rx) == 3  # control: no word, no change
    set_raise_word.apply(rx, [_word("decline")], _DAY)
    assert _sets(rx) == 3  # control: a decline changes nothing
    out = set_raise_word.apply(rx, [_word("approve")], _DAY, set_cap=20)
    assert _sets(rx) == 4 and out["applied"] == [{"movement_key": _KEY, "sets": 4, "decided_on": "2026-11-10", "from": 3}]
    ex = next(e for e in rx["exposures"] if e["movement_key"] == _KEY)
    assert ex["set_raise"]["to"] == 4 and all(s == {"kind": "working", "reps": ex["sets"][0]["reps"]} for s in ex["sets"])
    assert rx["total_sets"] == sum(len(e["sets"]) for e in rx["exposures"])
    assert any("db_lateral_raise 3 -> 4" in ln for ln in set_raise_word.rationale_lines(rx))
    before = set_raise_word.apply(_rx(), [_word("approve", decided_on="2026-11-12")], _DAY)
    assert before is None, "an approval applies from the day he gave it, never before"


def test_a_deload_a_trim_below_the_approved_base_and_the_set_ceiling_keep_the_plans_count():
    deload = {**_rx(), "deload": True}
    out = set_raise_word.apply(deload, [_word("approve")], _DAY)
    assert _sets(deload) == 3 and "deload" in out["not_applied"][0]["why"]
    trimmed = _rx()
    next(e for e in trimmed["exposures"] if e["movement_key"] == _KEY)["sets"].pop()
    out = set_raise_word.apply(trimmed, [_word("approve")], _DAY)
    assert _sets(trimmed) == 2 and "under the 3" in out["not_applied"][0]["why"]
    rx = _rx()
    full = sum(len(e["sets"]) for e in rx["exposures"])
    out = set_raise_word.apply(rx, [_word("approve")], _DAY, set_cap=full)
    assert _sets(rx) == 3 and "set ceiling" in out["not_applied"][0]["why"]
    absent = _rx("lower_heavy")
    assert set_raise_word.apply(absent, [_word("approve")], _DAY)["not_applied"][0]["why"] == "not in this session"


def test_the_generator_serves_the_approved_count_after_the_live_fit():
    """`full_body_session._prescription` — the generator's session as drafted (the live fit runs first, then the raise)."""
    from training import full_body_session as fbs
    from training.routine_generator import GeneratorInputs, _load_json

    catalog = _load_json("movement_catalog.json")
    entry = {"session_role": "upper_heavy", "archetype": program_structure.SESSION_TEMPLATES["upper_heavy"]["archetype"]}

    def draft(words):
        inputs = GeneratorInputs(target_date=_DAY, rotation_rows=[])
        inputs.set_raise_records = words
        return fbs._prescription(inputs, entry, catalog, [], False, 2, {"session_set_ceiling": 20})[2]

    base = _sets(draft([]))
    raised = draft([{**_word("approve"), "from_sets": base, "sets": base + 1}])
    assert _sets(raised) == base + 1 and raised["set_raises"]["applied"][0]["movement_key"] == _KEY
    # not injected: the generator makes the one fail-soft read itself
    with patch.object(set_raise_word, "load_records_failsoft", return_value=[]) as rd:
        inputs = GeneratorInputs(target_date=_DAY, rotation_rows=[])
        fbs._prescription(inputs, entry, catalog, [], False, 2, {"session_set_ceiling": 20})
    assert rd.called


# ── stage 1 and the chat write ──────────────────────────────────────────────────────────────────────────────────────────
def test_stage_1_reads_his_words_and_holds_a_declined_proposal(monkeypatch):
    from tests import test_plan_input_read_state_4072 as h

    rows = [_row(d, 3, 4) for d in ("2026-09-01", "2026-09-08", "2026-09-15")]
    decline = {**_word("decline", "2026-09-21"), "pk": set_raise_word.PK, "holds_until": "2026-11-01"}
    h._wire(monkeypatch, [decline])
    out = h._stage1(**{"mcp.tools_plan._prescription_window": {"return_value": rows}})
    block = out["constraint_block"]["set_raise_proposal"]
    assert block["records_state"] == "measured" and block["proposals"] == [] and block["held_by_decline"][0]["movement_key"] == _KEY
    h._wire(monkeypatch, [])  # control: no word on file -> the proposal stands
    out = h._stage1(**{"mcp.tools_plan._prescription_window": {"return_value": rows}})
    assert out["constraint_block"]["set_raise_proposal"]["state"] == "proposed"
    assert out["constraint_block"]["set_raise_proposal"]["records_state"] == "absent"


def test_attach_applies_an_approval_to_the_served_session():
    block = {"date": _DAY, "set_raise_proposal": _block(), "session": {"prescription": _rx()}}
    set_raise_word.attach(block, [_word("approve")], "measured")
    assert _sets(block["session"]["prescription"]) == 4 and block["set_raise_proposal"]["state"] == "none"


def test_the_chat_writer_records_only_a_decision_on_a_proposal_the_plan_carries():
    from mcp import tools_training_notes as tn

    fake = MagicMock()
    with patch.object(tn, "table", fake), patch.object(tn, "_set_raise_proposals", return_value=_block()):
        none = tn.tool_get_exercise_notes({"action": "set_raise", "movement_key": "leg_press", "decision": "approve", "words": "yes"})
        blank = tn.tool_get_exercise_notes({"action": "set_raise", "movement_key": _KEY, "decision": "approve", "words": ""})
        assert none["wrote"] is False and none["proposals"] == [_KEY] and blank["wrote"] is False and not fake.put_item.called
        ok = tn.tool_get_exercise_notes(
            {"action": "set_raise", "movement_key": _KEY, "decision": "decline", "words": "not yet", "decided_on": "2026-11-10"}
        )
    assert ok["wrote"] is True and ok["sk"] == "SETRAISE#db_lateral_raise#2026-11-10" and "2026-12-21" in ok["next"]
    item = fake.put_item.call_args.kwargs["Item"]
    assert item["pk"] == set_raise_word.PK == "USER#matthew#SOURCE#training_constraints"
    assert item["words"] == "not yet" and item["decision"] == "declined"
    assert not set_raise_word.SK_PREFIX.startswith(("DELOAD", "DISMISSAL", "MODE", "REQUEST"))
