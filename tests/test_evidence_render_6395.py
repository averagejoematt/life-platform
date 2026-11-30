"""tests/test_evidence_render_6395.py — the one compact rendering of an evidence package (#6395).

Owner condition (2026-11-29): the compact rendering "must preserve material contextual events; relevant
historical context; data completeness; excluded domains and reasons for exclusion; conflicting evidence;
measurement and analytical uncertainty; applicable goals and constraints", and the rendering format is
versioned beside the evidence schema. Held here on ONE synthetic fixture that contains all seven
(shifted dates, synthetic values; the row builders are the evidence package's own test helpers).
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "lambdas") not in sys.path:
    sys.path.insert(0, str(ROOT / "lambdas"))

from intelligence import evidence_package as ep, evidence_render as er  # noqa: E402


def _helpers():
    """The synthetic row builders of tests/test_evidence_package_6407.py, loaded by path (one copy of the fixture)."""
    name = "_evidence_fixture_6407"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / "tests" / "test_evidence_package_6407.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


T = _helpers()


def everything_rows() -> tuple:
    """A week holding all seven categories at once: a recorded event with a medication change and a heart-rate regime
    marker, a supported relationship, sources in conflict, a fast loss against the band, and the stored history."""
    rows = T.fast_loss_rows()
    for r in rows["macrofactor"]:
        day = dt.date.fromisoformat(r["sk"][5:])
        nxt = next((w for w in rows["withings"] if w["sk"] == f"DATE#{(day + dt.timedelta(days=1)).isoformat()}"), None)
        if nxt:
            nxt["weight_lbs"] += (r["total_calories_kcal"] - 2100) / 150.0
    for r in rows["apple_health"]:
        r["active_calories"] = 3200  # the watch says far more is burned than intake and the scale imply
    return T.onset_fixture(rows)


def everything_package() -> dict:
    rows, marker = everything_rows()
    return T.build(rows, T.ONSET + dt.timedelta(days=3), "week", markers=marker)


def test_the_rendering_is_versioned_beside_the_schema_and_is_much_smaller_than_the_json():
    pkg = everything_package()
    text = er.render(pkg)
    first = text.splitlines()[0]
    assert f"schema={ep.SCHEMA}" in first and f"render={er.RENDER_VERSION}" in first and "scope=week" in first
    assert er.RENDER_VERSION.startswith("evidence_render/")
    assert er.estimated_tokens(text) < 0.8 * ep.estimated_tokens(pkg), "the rendering is not compact"
    assert er.render(pkg) == text, "the rendering is not deterministic"
    with pytest.raises(ValueError):
        er.render(pkg, scope="day")
    assert er.render(T.build(everything_rows()[0], T.LAST)).splitlines()[0].count("scope=day") == 1  # one renderer, both scopes


def test_each_of_the_seven_categories_survives_rendering():
    pkg = everything_package()
    text = er.render(pkg)
    assert set(er.CATEGORIES) == {
        "contextual_events",
        "history",
        "completeness",
        "exclusions",
        "conflicts",
        "uncertainty",
        "goals_constraints",
    }
    missing = [f"{cat}: heading {h!r}" for cat, heads in er.CATEGORIES.items() for h in heads if h not in text]
    # 1. material contextual events: every recorded event, with its kind, its dates and what it excludes
    events = {k: v for k, v in pkg["context"].items() if k.startswith("C.event.")}
    assert len(events) >= 4
    for eid, e in events.items():
        line = next((ln for ln in text.splitlines() if ln.strip().startswith(eid + " ")), "")
        if not line or e["kind"].replace("_", " ") not in line or e["date"] not in line or e["through"] not in line:
            missing.append(f"contextual_events: {eid}")
        if e["excludes"] and not all(d in line for d in e["excludes"]):
            missing.append(f"contextual_events: what {eid} excludes")
    # 2. relevant historical context: the history item, its limits and its question
    h = pkg["history"]["H.loss_episodes"]
    if not all(
        str(x) in text for x in (h["question"], h["limits"][1], f"median_weeks={h['median_weeks']:g}", "descriptive, not a prediction")
    ):
        missing.append("history")
    # 3. data completeness: n and window on every item line, food-day counts, the as-of limitations
    for iid, item in ep.items_of(pkg).items():
        if item.get("sign") == 0:
            continue  # collapsed onto the one "no direction may be stated" line
        line = next((ln for ln in text.splitlines() if ln.strip().startswith(iid + " ")), "")
        if f"n={item['n']}" not in line.replace(".0;", ";") or "window=" not in line:
            missing.append(f"completeness: n/window of {iid}")
    if "food_days={complete=" not in text or not all(row["why"] in text for row in pkg["as_of_limitations"]):
        missing.append("completeness: food days or the as-of limitations")
    # 4. excluded domains and the reason for each
    blocked = [n for n in pkg["verdict"]["not_assessed"] if n["state"] == "excluded_from_interpretation"]
    assert blocked
    if not all(f"{n['domain']}: {n['state']} — {n['reason']}" in text for n in pkg["verdict"]["not_assessed"]):
        missing.append("exclusions")
    # 5. conflicting evidence, in full
    k = pkg["conflicts"]["K.energy_balance"]
    assert k["in_conflict"] is True
    if not all(
        s in text for s in ("in_conflict=yes", "resolvable_from_data=no", f"watch_expenditure_kcal={k['watch_expenditure_kcal']:g}")
    ):
        missing.append("conflicts")
    # 6. measurement and analytical uncertainty: confidence, the interval, relationship status, the as-of mark
    rate = pkg["trends"]["T.weight_rate"]
    rel = pkg["relationships"]["rows"]["R.kcal_dW1"]
    for needle in (
        f"ci95=[{rate['ci95'][0]:g}, {rate['ci95'][1]:g}]",
        f"[{rel['status']}; {rel['confidence']};",
        "as-of uncertain",
        "associative, not causal",
    ):
        if needle not in text:
            missing.append(f"uncertainty: {needle}")
    if "no direction may be stated for" not in text:
        missing.append("uncertainty: the relationships with no direction")
    # 7. applicable goals and constraints: the goal, the charter figures and the plan-band STATE
    goal = pkg["context"]["C.goal"]
    for needle in (
        f"goal_weight_lb={goal['goal_weight_lb']:g}",
        f"kcal_target={goal['kcal_target']:g}",
        f"protein_floor_g={goal['protein_floor_g']:g}",
        "vs_plan_band=faster_than_band",
        *(f"  {gid} [" for gid in pkg.get("goals") or {}),
    ):
        if needle not in text:
            missing.append(f"goals_constraints: {needle}")
    assert missing == [], missing


def test_what_a_ruling_keeps_from_a_model_is_not_rendered():
    pkg = everything_package()
    text = er.render(pkg)
    assert "regain" not in text.lower() and "signature" not in text, "the rendering hands the model the regain note"
    for figure in T.BAND:
        assert str(figure) not in text, "a plan-band figure reached the rendering"
    assert T.SECRET_REASON not in text and T.SECRET_MED not in text
    assert "privacy=" not in text and "sources=" not in text


def test_a_history_item_already_stated_is_rendered_as_not_citable():
    rows, marker = everything_rows()
    day = T.ONSET + dt.timedelta(days=3)
    first = T.build(rows, day, "week", markers=marker)
    assert "H.loss_episodes" in er.citable_ids(first)
    memory = tuple({**m, "last_said": (day - dt.timedelta(days=7)).isoformat()} for m in ep.said_now(first))
    later = T.build(rows, day, "week", markers=marker, said=memory)
    text = er.render(later)
    assert later["history"]["H.loss_episodes"]["communicate"] is False
    assert "H.loss_episodes" not in er.citable_ids(later)
    assert "Not citable in this period" in text and later["history"]["H.loss_episodes"]["question"] not in text
