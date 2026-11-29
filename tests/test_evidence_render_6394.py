"""tests/test_evidence_render_6394.py — the compact model-facing rendering keeps what changes an interpretation (#6394).

Owner requirement (2026-11-29): the compact rendering "must preserve: material contextual events; relevant historical
context; data completeness; excluded domains and reasons for exclusion; conflicting evidence; measurement and
analytical uncertainty; applicable goals and constraints", and the evidence schema and the rendering format are
versioned. One fixture holds all seven at once (synthetic values on shifted dates, `test_evidence_package_6407`'s
record with its recorded-event fixture); each category is asserted against the package, not against a literal.
"""

from __future__ import annotations

import copy
import datetime as dt

import pytest
import test_evidence_package_6407 as ev
from intelligence import evidence_package as ep, evidence_render as er

EVENT_DAY = ev.LAST - dt.timedelta(days=2)


def _week():
    """A week that holds a recorded clinical event, a medication record and a heart-rate regime marker (so the
    heart-rate domains are excluded) beside the default record's source conflict and loss-episode history."""
    rows = ev.make_rows()
    for r in rows["apple_health"]:
        r["active_calories"] = 2400  # the watch says far more is burned than intake and the scale imply: a conflict
    stamp = ev._iso(EVENT_DAY + dt.timedelta(days=1), 3, 0)
    rows["clinical"].append(
        {"sk": f"EVENT#{EVENT_DAY.isoformat()}#synthetic", "date": EVENT_DAY.isoformat(), "title": ev.SECRET_REASON, "updated_at": stamp}
    )
    rows["clinical"].append(
        {"sk": "MED#synthetic", "name": ev.SECRET_MED, "status": "active", "start_date": EVENT_DAY.isoformat(), "updated_at": stamp}
    )
    marker = ({"date": EVENT_DAY.isoformat(), "kind": "hr_regime_change", "rebaseline_days": 14, "memory_ref": "MEMORY#synthetic"},)
    return ev.build(rows, ev.LAST, "week", markers=marker)


def _day():
    rows, marker = ev.onset_fixture(ev.make_rows())
    rows["macrofactor"] = [r for r in rows["macrofactor"] if r["sk"] != f"DATE#{ev.ONSET.isoformat()}"]
    ev.row_for(rows, "apple_health", ev.ONSET)["steps"] = 19000
    rows["sick_days"].clear()
    return ev.build(rows, ev.ONSET, markers=marker)


def test_all_seven_categories_survive_the_rendering_of_a_package_that_holds_all_of_them():
    package = _week()
    text = er.render(package, "week")
    # the fixture really holds all seven (a vacuous pass is a failure)
    events = {k: v for k, v in package["context"].items() if k.startswith("C.event.")}
    conflict = package["conflicts"]["K.energy_balance"]
    history = package["history"]["H.loss_episodes"]
    excluded = [n for n in package["verdict"]["not_assessed"] if n["state"] == "excluded_from_interpretation"]
    assert len(events) >= 3 and conflict["in_conflict"] and history["n"] >= 5 and excluded and package["as_of_limitations"]
    # 1. material contextual events: kind, date, what each excludes, and whether it is interpretive
    for eid, e in events.items():
        line = next(x for x in text.splitlines() if x.startswith("- " + eid))
        assert (
            f"kind={e['kind']}" in line and f"date={e['date']}" in line and f"interpretive={'yes' if e['interpretive'] else 'no'}" in line
        )
        assert all(d in line for d in e["excludes"])
    assert "context:" in text and "material_contextual_event" in text
    # 2. relevant historical context
    assert "- H.loss_episodes" in text and f"n={history['n']}" in text and "not_a_prediction" in text
    # 3. data completeness
    intake = package["streaks"]["S.intake_14d"]
    assert f'"complete":{intake["food_days"]["complete"]}' in text and "POINT-IN-TIME LIMITS" in text
    for lim in package["as_of_limitations"]:
        assert f"- {lim['source']}: {lim['why']}" in text
    # 4. excluded domains and the reason for each
    for n in excluded:
        assert f"- NOT ASSESSED {n['domain']} (excluded_from_interpretation): {n['reason']}" in text
    assert "excluded_by=C.event." in text
    # 5. conflicting evidence, with which sources disagree
    line = next(x for x in text.splitlines() if x.startswith("- K.energy_balance"))
    assert "in_conflict=yes" in line and "resolvable_from_data=no" in line and "sources=" in line and "conflict:energy_balance" in text
    # 6. measurement and analytical uncertainty
    wr = package["trends"]["T.weight_rate"]
    assert (
        f"ci95=[{wr['ci95'][0]},{wr['ci95'][1]}]" in text
        and "confidence=" in text
        and "as_of_uncertain=yes" in text
        and "MINIMUM N:" in text
    )
    assert f"baseline={ep.MIN_BASE_N}" in text and "Relationships are associative, never causal." in text
    # 7. applicable goals and constraints (the band's STATE, never its figures)
    goal = package["context"]["C.goal"]
    assert f"goal_weight_lb={er._v(goal['goal_weight_lb'])}" in text and f"kcal_target={er._v(goal['kcal_target'])}" in text
    assert f"protein_floor_g={er._v(goal['protein_floor_g'])}" in text and f"vs_plan_band={wr['vs_plan_band']}" in text
    assert str(ev.BAND[0]) not in text and str(ev.BAND[1]) not in text
    # the free text of the stores is not in the package, so it cannot be in the rendering
    assert ev.SECRET_REASON not in text and ev.SECRET_MED not in text


def test_the_day_rendering_keeps_analogues_food_state_and_every_unassessed_domain():
    package = _day()
    text = er.render(package)
    assert package["analogues"], "the fixture must hold a 'what followed the last times' item"
    for aid in package["analogues"]:
        assert "- " + aid in text
    assert f"food_day_state={package['domains']['D.nutrition']['food_day_state']}" in text
    for n in package["verdict"]["not_assessed"]:
        assert f"- NOT ASSESSED {n['domain']} ({n['state']}): {n['reason']}" in text
    for key, val in package["materiality"]["trigger"].items():
        assert f"{key}={'yes' if val else 'no'}" in text
    assert "shadow_eligible=yes" in text and "new_interpretive_event=yes" in text
    plain = ev.onset_fixture(ev.make_rows())
    trig = ev.build(plain[0], ev.ONSET, markers=plain[1])["materiality"]["trigger"]
    assert (
        trig["shadow_eligible"] is True and trig["model_eligible"] is False
    ), "an interpretive event is trial-eligible below the model score"


def test_both_versions_lead_every_rendering_and_the_rendering_is_smaller_and_deterministic():
    package = _week()
    text = er.render(package)
    assert text.splitlines()[0] == f"EVIDENCE PACKAGE schema={ep.SCHEMA} render={er.RENDER_VERSION} scope=week"
    assert er.RENDER_VERSION == "evidence_render/1" and ep.SCHEMA == "evidence_package/1"
    assert er.render(copy.deepcopy(package)) == text
    assert len(text.encode("utf-8")) < 0.8 * len(ep.package_bytes(package))
    assert "privacy=" not in text, "the registry tier never changes an interpretation and is not rendered"
    with pytest.raises(ValueError):
        er.render(package, "day")


def test_only_events_that_can_change_how_the_data_is_read_are_interpretive():
    rows, marker = ev.onset_fixture(ev.make_rows())
    rows["travel"].append(
        {"sk": "TRIP#synthetic", "start_date": ev.ONSET.isoformat(), "end_date": ev.ONSET.isoformat(), "created_at": ev._iso(ev.ONSET, 1)}
    )
    ctx = ev.build(rows, ev.ONSET, markers=marker)["context"]
    kinds = {v["kind"]: v["interpretive"] for k, v in ctx.items() if k.startswith("C.event.")}
    assert kinds == {"sick_day": True, "clinical_event": True, "medication_change": True, "hr_regime_change": True, "travel": False}
    assert ep.is_interpretive_event("experiment_cycle_start", "none") is False
    # a trip alone opens a note (it is recorded context) and is not eligible for the shadow evaluation by itself
    quiet = ev.make_rows()
    quiet["travel"].append(
        {"sk": "TRIP#synthetic", "start_date": ev.LAST.isoformat(), "end_date": ev.LAST.isoformat(), "created_at": ev._iso(ev.LAST, 1)}
    )
    trig = ev.build(quiet, ev.LAST)["materiality"]["trigger"]
    assert trig["send_note"] is True and trig["new_interpretive_event"] is False and trig["shadow_eligible"] is False
