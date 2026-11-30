"""tests/test_evidence_render_6394.py — ONE compact rendering serves both scopes and keeps what changes a reading.

`lambdas/intelligence/evidence_render.py` is the weekly lane's file (#6395), carried here BYTE FOR BYTE so both
lanes hold identical bytes and the weekly outputs stay reproducible under `evidence_render/2` (#6395 added the goals
section). The renderer takes
its scope from the package, so the daily lane's day rendering is the same module with no second variant.

Owner requirement (2026-11-29): the rendering "must preserve: material contextual events; relevant historical
context; data completeness; excluded domains and reasons for exclusion; conflicting evidence; measurement and
analytical uncertainty; applicable goals and constraints". Held here for BOTH scopes, each on a synthetic fixture
(shifted dates, `test_evidence_package_6407`'s record) that contains every category the scope can hold. At day
scope the historical context is the "what followed the last times" section (the loss-episode history is a
week-scope item), and a source conflict is computed at week scope only, so the day rendering says so in a line.
"""

from __future__ import annotations

import copy
import datetime as dt

import pytest
import test_evidence_package_6407 as ev
from intelligence import daily_note as dn, evidence_package as ep, evidence_render as er

EVENT_DAY = ev.LAST - dt.timedelta(days=2)


def _event_rows():
    rows = ev.make_rows()
    for r in rows["apple_health"]:
        r["active_calories"] = 2400  # the watch says far more is burned than intake and the scale imply: a conflict
    stamp = ev._iso(EVENT_DAY + dt.timedelta(days=1), 3, 0)
    rows["clinical"].append(
        {"sk": f"EVENT#{EVENT_DAY.isoformat()}#synthetic", "date": EVENT_DAY.isoformat(), "title": ev.SECRET_REASON, "updated_at": stamp}
    )
    marker = ({"date": EVENT_DAY.isoformat(), "kind": "hr_regime_change", "rebaseline_days": 14, "memory_ref": "MEMORY#synthetic"},)
    return rows, marker


def _week():
    rows, marker = _event_rows()
    return ev.build(rows, ev.LAST, "week", markers=marker)


def _day():
    rows, marker = _event_rows()
    ev.row_for(rows, "apple_health", EVENT_DAY)["steps"] = 19000  # a high-step day: a "what followed the last times" item
    rows["macrofactor"] = [r for r in rows["macrofactor"] if r["sk"] != f"DATE#{EVENT_DAY.isoformat()}"]
    return ev.build(rows, EVENT_DAY, markers=marker)


def _section(text: str, heading: str) -> list:
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(heading))
    out = []
    for ln in lines[start + 1 :]:
        if not ln.startswith("  "):
            break
        out.append(ln.strip())
    return out


def test_the_seven_categories_survive_the_one_rendering_at_both_scopes():
    for scope in ("week", "day"):
        _seven_categories(scope)


def _seven_categories(scope):
    package = _week() if scope == "week" else _day()
    text = er.render(package, scope)
    assert set(er.CATEGORIES) == {
        "contextual_events",
        "history",
        "completeness",
        "exclusions",
        "conflicts",
        "uncertainty",
        "goals_constraints",
    }
    # 1. material contextual events: every event item, its kind, its date and the domains it excludes
    events = {k: v for k, v in package["context"].items() if k.startswith("C.event.")}
    assert len(events) >= 2, "the fixture must hold recorded events"
    lines = _section(text, "RECORDED EVENTS")
    for eid, e in events.items():
        line = next(x for x in lines if x.startswith(eid + " "))
        assert (
            f"kind={e['kind'].replace('_', ' ')}" in line
            and f"date={e['date']}" in line
            and f"interpretive={'yes' if e['interpretive'] else 'no'}" in line
        )
        assert all(d in line for d in e["excludes"])
    # 2. relevant historical context
    if scope == "week":
        history = package["history"][er.HISTORY_ITEM]
        assert history["n"] >= 5 and any(x.startswith(er.HISTORY_ITEM) and f"n={history['n']}" in x for x in _section(text, "HISTORY"))
    else:
        assert package["analogues"], "the day fixture must hold a 'what followed the last times' item"
        followed = _section(text, "WHAT FOLLOWED THE LAST TIMES")
        assert all(any(x.startswith(aid + " ") for x in followed) for aid in package["analogues"])
    # 3. data completeness: n and window on items, the food-day state, every point-in-time limit
    done = _section(text, "DATA COMPLETENESS")
    assert done[0].startswith("minimum n in force:") and f"baseline {ep.MIN_BASE_N}" in done[0]
    assert package["as_of_limitations"] and all(
        any(x.startswith(f"{lim['source']}: {lim['why']}") for x in done) for lim in package["as_of_limitations"]
    )
    assert any(x.startswith("S.intake_14d ") and "food_days=" in x for x in _section(text, "STREAKS AND WINDOWS"))
    # 4. excluded domains and the reason for each
    excluded = [n for n in package["verdict"]["not_assessed"] if n["state"] == "excluded_from_interpretation"]
    assert excluded, "the fixture must hold an excluded domain"
    na = _section(text, "NOT ASSESSED")
    assert all(f"{n['domain']}: {n['state']} — {n['reason']}" in na for n in package["verdict"]["not_assessed"])
    # 5. conflicting evidence
    conflicts = _section(text, "CONFLICTING SOURCES")
    if scope == "week":
        assert package["conflicts"]["K.energy_balance"]["in_conflict"] is True
        assert any(x.startswith("K.energy_balance ") and "in_conflict=yes" in x and "resolvable_from_data=no" in x for x in conflicts)
    else:
        assert conflicts == ["none found at this scope"], "a day package computes no conflict, and the rendering says so"
    # 6. measurement and analytical uncertainty
    wr = package["trends"]["T.weight_rate"]
    rate = next(x for x in _section(text, "TRENDS") if x.startswith("T.weight_rate "))
    assert f"ci95=[{er._num(wr['ci95'][0])}, {er._num(wr['ci95'][1])}]" in rate and wr["confidence"] in rate and f"n={wr['n']}" in rate
    assert "as-of uncertain" in text and "associative" in text
    # 7. applicable goals and constraints: the band's STATE, never its figures
    goal = next(x for x in _section(text, "OBJECTIVE AND CONSTRAINTS") if x.startswith("C.goal "))
    assert (
        f"goal_weight_lb={er._num(package['context']['C.goal']['goal_weight_lb'])}" in goal
        and "kcal_target=" in goal
        and "protein_floor_g=" in goal
    )
    assert f"vs_plan_band={wr['vs_plan_band']}" in rate and str(ev.BAND[0]) not in text and str(ev.BAND[1]) not in text
    # the stores' free text is not in the package, so it cannot be in the rendering
    assert ev.SECRET_REASON not in text and ev.SECRET_MED not in text


def test_both_versions_lead_every_rendering_and_one_module_serves_both_scopes():
    week, day = _week(), _day()
    for package, scope in ((week, "week"), (day, "day")):
        text = er.render(package)
        assert text.splitlines()[0].startswith(f"EVIDENCE schema={ep.SCHEMA} render={er.RENDER_VERSION} scope={scope} ")
        assert er.render(copy.deepcopy(package)) == text and len(text) < 0.8 * len(ep.package_bytes(package))
        assert "privacy=" not in text
    assert er.RENDER_VERSION == "evidence_render/2" and ep.SCHEMA == "evidence_package/1"
    with pytest.raises(ValueError):
        er.render(week, "day")


def test_an_interpretive_event_opens_the_note_below_the_model_score_and_a_routine_kind_raises_no_topic():
    rows, marker = ev.onset_fixture(ev.make_rows())
    onset = ev.build(rows, ev.ONSET, markers=marker)
    events = [t for t in onset["topics"] if t["new"] and t["state"] == "material_contextual_event"]
    assert onset["materiality"]["trigger"]["model_eligible"] is False and any(dn.event_opens(onset, t) for t in events)
    # the class of every kind comes from the evidence module's one table; a routine kind raises no topic at all
    assert ep.EVENT_KINDS["appointment"]["interpretive"] is False and ep.EVENT_KINDS["medication_start"]["interpretive"] is True
    assert {c["kind"] for k, c in onset["context"].items() if k.startswith("C.event.")} <= set(ep.EVENT_KINDS)
    assert set(dn._EVENT_WORDS) == set(ep.EVENT_KINDS), "every classed kind has plain words, and no kind is worded that is not classed"
