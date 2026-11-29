"""#6407 — heart-rate regime rules, dated medication changes, and interpretive versus routine events.

Synthetic values on shifted dates throughout. No medication is named: fixtures use a placeholder that the tests then
assert never reaches a package.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import load_clinical_record as loader  # noqa: E402
from health import hr_regime, hr_regime_lifecycle as hr, medication_record as mr  # noqa: E402
from intelligence import evidence_package as ep  # noqa: E402
from privacy import field_tiers  # noqa: E402
from test_evidence_package_6407 import LAST, ONSET, SECRET_MED, START, _iso, build, make_rows, onset_fixture, topic  # noqa: E402

MARKER = ({"date": "2031-04-01", "kind": "hr_regime_change", "rebaseline_days": 14},)
PLACEHOLDER_DOSE = "synthetic dose text"


def day(s: str, n: int) -> str:
    return (dt.date.fromisoformat(s) + dt.timedelta(days=n)).isoformat()


# ── rule 1: entry ────────────────────────────────────────────────────────────────────────────────
def test_a_marker_or_an_owner_flagged_medication_event_opens_a_regime_and_nothing_else_does():
    assert hr.regimes("2031-03-31", MARKER) == []  # not before its own date
    (r,) = hr.regimes("2031-04-01", MARKER)
    assert (r["entry"], r["exit"], r["capped"]) == ("2031-04-01", "2031-04-15", False)
    (m,) = hr.regimes("2031-12-31", (), [{"date": "2031-06-01", "kind": "medication_start"}])
    assert (m["entry"], m["exit"]) == ("2031-06-01", day("2031-06-01", hr.REGIME_WINDOW_DAYS))
    ignored = [{"date": "2031-06-01", "kind": "sick_day"}, {"date": None, "kind": "medication_start"}, {"kind": "medication_stop"}]
    assert hr.regimes("2031-12-31", (), ignored) == []


# ── rule 2: extension, and the cap ───────────────────────────────────────────────────────────────
def test_an_event_inside_an_open_regime_extends_it_and_one_outside_opens_another():
    inside = [{"date": "2031-04-10", "kind": "medication_stop"}]
    (r,) = hr.regimes("2031-12-31", MARKER, inside)
    assert r["exit"] == "2031-04-24" and len(r["events"]) == 2 and not r["capped"]
    a, b = hr.regimes("2031-12-31", MARKER, [{"date": "2031-06-20", "kind": "medication_start"}])
    assert a["exit"] == "2031-04-15" and b["entry"] == "2031-06-20"
    earlier = [{"date": "2031-04-03", "kind": "medication_dose_change", "rebaseline_days": 5}]
    assert hr.regimes("2031-12-31", MARKER, earlier)[0]["exit"] == "2031-04-15"  # an extension never shortens a regime


def test_chained_events_cannot_hold_the_baseline_closed_past_the_cap():
    chain = [{"date": day("2031-04-01", 10 * i), "kind": "medication_dose_change"} for i in range(1, 12)]  # every 10 days for 110
    regs = hr.regimes("2031-12-31", MARKER, chain)
    assert len(regs) == 1
    r = regs[0]
    assert r["capped"] and r["exit"] == day("2031-04-01", hr.REGIME_MAX_DAYS) == "2031-05-13"
    assert len(r["events_after_cap"]) == 7 and hr.regime_on("2031-05-14", regs) is None  # the chain goes on; the regime does not
    # reaching the cap does not resume a comparison: the events are still chaining, so it waits on the owner
    state = hr.baseline_state("2031-06-10", 20, regs)
    assert state["state"] == hr.BASELINE_UNRESOLVED and state["cause"] == "cap" and state["spans_later_events"] == 7 and state["capped"]
    assert "needs your review" in state["wording"] and "comparison not resumed" in state["wording"]
    clear = day("2031-07-20", hr.REGIME_WINDOW_DAYS + 1)  # the day after the last event's own window
    assert r["clean_from"] == clear and hr.baseline_floor("2031-09-01", regs) == clear
    assert hr.baseline_state(day(clear, 5), 5, regs)["state"] == hr.BASELINE_UNRESOLVED  # clear of events, but too few yet
    assert hr.baseline_state(day(clear, 20), hr.REGIME_MIN_BASELINE_N, regs)["state"] == hr.BASELINE_RELIABLE
    # after a quiet stretch longer than one window a new event opens a fresh regime with a fresh cap
    later = hr.regimes("2031-12-31", MARKER, chain + [{"date": "2031-09-15", "kind": "medication_start"}])
    assert [x["entry"] for x in later] == ["2031-04-01", "2031-09-15"] and not later[1]["capped"]


def test_the_owners_record_that_a_capped_regime_ended_resumes_the_baseline_from_that_date():
    chain = [{"date": day("2031-04-01", 10 * i), "kind": "medication_dose_change"} for i in range(1, 12)]
    ended = {"date": "2031-07-25", "kind": hr.REGIME_END_KIND}
    (r,) = hr.regimes("2031-12-31", MARKER, chain + [ended])
    assert r["ended_by_owner"] == "2031-07-25" and r["clean_from"] == "2031-07-26" and r["capped"]
    assert hr.baseline_state("2031-07-30", 4, [r])["state"] == hr.BASELINE_FORMING  # resumed: forming, no longer review
    assert hr.baseline_state("2031-08-12", hr.REGIME_MIN_BASELINE_N, [r])["state"] == hr.BASELINE_RELIABLE
    assert hr.baseline_state("2031-08-12", hr.REGIME_MIN_BASELINE_N, [r])["ended_by_owner"] == "2031-07-25"
    # an end record for a regime its own rules already closed changes nothing; one inside an open regime closes it early
    (plain,) = hr.regimes("2031-12-31", MARKER, [{"date": "2031-06-01", "kind": hr.REGIME_END_KIND}])
    assert plain["ended_by_owner"] is None and plain["exit"] == "2031-04-15"
    (early,) = hr.regimes("2031-12-31", MARKER, [{"date": "2031-04-08", "kind": hr.REGIME_END_KIND}])
    assert (early["exit"], early["clean_from"]) == ("2031-04-08", "2031-04-09")
    # an end record is never an opening event
    assert hr.regimes("2031-12-31", (), [{"date": "2031-06-01", "kind": hr.REGIME_END_KIND}]) == []


# ── rules 3-5: exit, minimum observations, the states in between ─────────────────────────────────
def test_exit_floor_and_the_states_a_baseline_passes_through():
    regs = hr.regimes("2031-12-31", MARKER)
    assert hr.baseline_floor("2031-03-20", regs) is None and hr.baseline_state("2031-03-20", 30, regs)["state"] == hr.BASELINE_NO_REGIME
    assert hr.regime_on("2031-04-15", regs) and hr.regime_on("2031-04-16", regs) is None
    assert hr.baseline_floor("2031-04-30", regs) == "2031-04-16"
    assert hr.baseline_state("2031-04-10", 0, regs)["state"] == hr.BASELINE_IN_REGIME
    forming = hr.baseline_state("2031-04-22", 6, regs)
    assert (
        forming["state"] == hr.BASELINE_FORMING
        and "6 of 14 observations" in forming["wording"]
        and "no comparison can be made yet" in forming["wording"]
    )
    assert hr.baseline_state("2031-04-30", hr.REGIME_MIN_BASELINE_N, regs)["state"] == hr.BASELINE_RELIABLE
    assert hr.baseline_state(day("2031-04-15", hr.REGIME_FORMING_MAX_DAYS), 5, regs)["state"] == hr.BASELINE_FORMING
    stalled = hr.baseline_state(day("2031-04-15", hr.REGIME_FORMING_MAX_DAYS + 1), 5, regs)
    assert stalled["state"] == hr.BASELINE_UNRESOLVED and stalled["cause"] == "stalled" and "too few readings" in stalled["wording"]
    assert "needs your review" in stalled["wording"]
    # the clock never resolves a stall: a year on with the same five readings it still waits on the owner
    assert hr.baseline_state("2032-04-15", 5, regs)["state"] == hr.BASELINE_UNRESOLVED
    assert (hr.REGIME_WINDOW_DAYS, hr.REGIME_MAX_DAYS, hr.REGIME_MIN_BASELINE_N, hr.REGIME_FORMING_MAX_DAYS) == (14, 42, 14, 28)


def test_the_existing_marker_rules_are_unchanged():
    assert hr_regime.is_rebaselining("2031-04-15", MARKER) and not hr_regime.is_rebaselining("2031-04-16", MARKER)
    assert hr_regime.baseline_window("2031-03-01", "2031-04-20", MARKER)[0] == "2031-04-02"


# ── the evidence module reads the rules ──────────────────────────────────────────────────────────
def test_a_forming_baseline_is_insufficient_with_its_count_and_never_no_change():
    rows, marker = onset_fixture(make_rows(days=80))
    pkg = build(rows, ONSET + dt.timedelta(days=20), markers=marker)
    t = topic(pkg, "dev:rec")
    assert t["state"] == "insufficient_evidence" and "new baseline forming" in t["reason"] and "of 14 observations" in t["reason"]
    state = pkg["domains"]["D.recovery"]["baseline_state"]
    assert state["state"] == "forming" and state["n"] < 14 and state["regime_exit"] == (ONSET + dt.timedelta(days=14)).isoformat()
    assert pkg["verdict"]["state"] == "insufficient_evidence" and pkg["verdict"]["reassurance"] == "not_supported"
    week = build(rows, ONSET + dt.timedelta(days=24), "week", markers=marker)
    assert "new baseline forming" in topic(week, "dev:rec")["reason"]
    done = build(rows, ONSET + dt.timedelta(days=30), markers=marker)
    assert "baseline_state" not in done["domains"]["D.recovery"] and topic(done, "dev:rec")["state"] == "no_meaningful_change"


def test_a_stalled_baseline_says_too_few_readings():
    rows, marker = onset_fixture(make_rows(days=90))
    exit_day = ONSET + dt.timedelta(days=14)
    rows["whoop"] = [r for r in rows["whoop"] if not (exit_day < dt.date.fromisoformat(r["sk"][5:15]) < exit_day + dt.timedelta(days=26))]
    pkg = build(rows, exit_day + dt.timedelta(days=30), markers=marker)
    t = topic(pkg, "dev:rec")
    assert t["state"] == "insufficient_evidence" and "too few readings since the regime ended" in t["reason"]
    assert "needs your review" in t["reason"] and pkg["domains"]["D.recovery"]["baseline_state"]["state"] == hr.BASELINE_UNRESOLVED
    assert pkg["verdict"]["state"] != "no_meaningful_change"


def test_at_the_cap_with_events_still_chaining_the_package_waits_on_the_owner_and_never_compares():
    rows = make_rows(days=150)
    chain = tuple({"date": (ONSET + dt.timedelta(days=10 * i)).isoformat(), "kind": "hr_regime_change"} for i in range(0, 9))
    pkg = build(rows, ONSET + dt.timedelta(days=hr.REGIME_MAX_DAYS + 20), markers=chain)  # past the capped exit
    t = topic(pkg, "dev:rec")
    assert t["state"] == "insufficient_evidence" and "needs your review" in t["reason"] and "cap" in t["reason"]
    state = pkg["domains"]["D.recovery"]["baseline_state"]
    assert (state["state"], state["cause"]) == (hr.BASELINE_UNRESOLVED, "cap")
    assert pkg["verdict"]["state"] != "no_meaningful_change"
    week = build(rows, ONSET + dt.timedelta(days=hr.REGIME_MAX_DAYS + 27), "week", markers=chain)
    assert week["domains"]["D.recovery"]["baseline_state"]["state"] == hr.BASELINE_UNRESOLVED
    owner_end = chain + ({"date": (ONSET + dt.timedelta(days=81)).isoformat(), "kind": hr.REGIME_END_KIND},)
    later = build(rows, ONSET + dt.timedelta(days=81 + 20), markers=owner_end)  # the owner recorded the end; 19 clean days since
    assert "baseline_state" not in later["domains"]["D.recovery"] and topic(later, "dev:rec")["state"] != "insufficient_evidence"


def med(**fields) -> dict:
    return {"sk": "MED#synthetic", "name": SECRET_MED, "dose": PLACEHOLDER_DOSE, "status": "active", "updated_at": _iso(START, 1), **fields}


def test_an_owner_flagged_medication_stop_inside_the_window_extends_the_regime():
    rows, marker = onset_fixture(make_rows(days=80))
    stop = ONSET + dt.timedelta(days=10)
    rows["clinical"] = [r for r in rows["clinical"] if not r["sk"].startswith("MED#")]
    rows["clinical"].append(
        med(
            start_date=ONSET.isoformat(),
            end_date=stop.isoformat(),
            changes_hr_baseline=True,
            recorded_at=_iso(ONSET, 20),
            end_recorded_at=_iso(stop, 20),
        )
    )
    pkg = build(rows, ONSET + dt.timedelta(days=20), markers=marker)
    assert topic(pkg, "dev:rec")["state"] == "excluded_from_interpretation"  # day 20 is inside the extended regime (to day 24)
    regime = pkg["context"][f"C.event.hr_regime_change.{ONSET.isoformat()}"]["regime"]
    assert regime == {"entry": ONSET.isoformat(), "exit": (stop + dt.timedelta(days=14)).isoformat(), "events": 3, "capped": False}
    unflagged = [dict(r, changes_hr_baseline=False) if r["sk"].startswith("MED#") else r for r in rows["clinical"]]
    plain = build({**rows, "clinical": unflagged}, ONSET + dt.timedelta(days=20), markers=marker)
    assert topic(plain, "dev:rec")["state"] == "insufficient_evidence"  # never inferred from the record: the owner's flag decides


# ── medication temporal fields ───────────────────────────────────────────────────────────────────
def test_a_record_with_no_dates_reads_as_unknown_and_nothing_is_inferred():
    legacy = {
        "sk": "MED#synthetic",
        "name": SECRET_MED,
        "status": "active",
        "decision": "started 2031-04-01 per a note",
        "updated_at": _iso(START, 1),
    }
    assert mr.changes(legacy) == [] and not mr.is_dated(legacy) and mr.precision_of(legacy, False) == "unknown"
    assert mr.changes({**legacy, "start_date": "2031-04-01", "date_precision": "unknown"}) == []
    assert mr.validate(legacy) == []
    rows = make_rows()
    rows["clinical"].append(legacy)
    pkg = build(rows, LAST)
    meds = pkg["context"]["C.medications"]
    assert (
        meds["undated"] == 1
        and meds["dated"] == 0
        and "no known start date" in meds["undated_note"]
        and "no date is inferred" in meds["undated_note"]
    )
    assert not [c for c in pkg["context"].values() if str(c.get("kind", "")).startswith("medication")]
    assert pkg["verdict"]["state"] == "no_meaningful_change"  # undated context is not an event


def test_effective_date_and_recorded_date_are_different_things():
    row = med(start_date=(LAST - dt.timedelta(days=30)).isoformat(), recorded_at=_iso(LAST - dt.timedelta(days=2), 3))
    (c,) = mr.changes(row)
    assert c["kind"] == "medication_start" and c["effective_date"] != c["recorded_at"][:10] and c["date_precision"] == "exact"
    rows = make_rows()
    rows["clinical"].append(row)
    before = build(rows, LAST - dt.timedelta(days=10))  # it had taken effect, and was not yet recorded
    assert "C.medications" not in before["context"] and not [k for k in before["context"] if "medication" in k]
    after = build(rows, LAST, "week")  # recorded: now known, dated where it took effect — before this week
    assert after["context"]["C.medications"]["dated"] == 1
    assert not [k for k in after["context"] if k.startswith("C.event.medication")]
    on_day = build(rows, LAST - dt.timedelta(days=30) + dt.timedelta(days=28), "week")
    assert not [k for k in on_day["context"] if k.startswith("C.event.medication")]  # recorded later than that week's as_of


def test_a_dated_change_recorded_in_time_is_an_interpretive_event_with_its_precision():
    rows = make_rows()
    rows["clinical"].append(
        med(
            start_date=(LAST - dt.timedelta(days=20)).isoformat(),
            date_precision="approximate",
            dose_changes=[{"effective_date": LAST.isoformat(), "dose": PLACEHOLDER_DOSE, "recorded_at": _iso(LAST, 22)}],
            recorded_at=_iso(LAST - dt.timedelta(days=20), 5),
            provenance="synthetic-provenance-text",
        )
    )
    pkg = build(rows, LAST)
    ev = pkg["context"][f"C.event.medication_dose_change.{LAST.isoformat()}"]
    assert ev["interpretive"] is True and ev["recorded"] is True and ev["date_precision"] == "exact" and ev["privacy"] == "internal"
    assert pkg["verdict"]["state"] == "material_contextual_event" and pkg["materiality"]["score"] == ep.CONTEXT_EVENT_POINTS
    start = build(rows, LAST - dt.timedelta(days=20))["context"][f"C.event.medication_start.{(LAST - dt.timedelta(days=20)).isoformat()}"]
    assert start["date_precision"] == "approximate"
    raw = ep.package_bytes(pkg).decode()
    for secret in (SECRET_MED, PLACEHOLDER_DOSE, "synthetic-provenance-text"):
        assert secret not in raw


def test_an_end_date_learned_later_is_not_known_before_it_was_recorded():
    start, end = LAST - dt.timedelta(days=12), LAST - dt.timedelta(days=6)
    row = med(
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        recorded_at=_iso(start, 20),
        end_recorded_at=_iso(LAST - dt.timedelta(days=1), 3),
        updated_at=_iso(LAST - dt.timedelta(days=1), 3),
    )
    kinds = {c["kind"]: c["recorded_at"] for c in mr.changes(row)}
    assert kinds["medication_start"] < kinds["medication_stop"]
    assert mr.known_at(mr.changes(row)[0], dt.datetime.fromisoformat(_iso(end, 23))) and not mr.known_at(
        mr.changes(row)[1], dt.datetime.fromisoformat(_iso(end, 23))
    )
    assert not mr.known_at({"recorded_at": None}, dt.datetime.fromisoformat(_iso(LAST, 1)))


# ── privacy: a medication item is never public-eligible ──────────────────────────────────────────
def test_the_clinical_source_is_not_publishable_and_medication_items_never_enter_a_public_view(monkeypatch):
    assert field_tiers.source_tier_of("clinical") == field_tiers.TIER_INTERNAL and not field_tiers.is_publishable(field_tiers.TIER_INTERNAL)
    assert mr.PUBLIC_ELIGIBLE is False
    rows, marker = onset_fixture(make_rows())
    pkg = build(rows, ONSET, markers=marker)
    items = ep.items_of(pkg)
    clinical = {i for i, it in items.items() if "clinical" in it.get("sources", ())}
    assert {"C.medications", f"C.event.medication_start.{ONSET.isoformat()}", f"C.event.clinical_event.{ONSET.isoformat()}"} <= clinical
    public = ep.public_eligible_items(pkg)
    assert public and not (set(public) & clinical) and all(v["privacy"] in ("public", "owner_published") for v in public.values())
    assert "D.nutrition" not in public and "D.steps" in public
    # even if the registry were ever changed to publish the clinical source, the medication items stay out
    monkeypatch.setitem(field_tiers.SOURCE_TIERS, "clinical", field_tiers.TIER_PUBLIC)
    leaked = build(rows, ONSET, markers=marker)
    assert ep.items_of(leaked)["C.medications"]["privacy"] == "public"  # the tag follows the registry ...
    assert not (set(ep.public_eligible_items(leaked)) & clinical)  # ... and the seam still refuses
    assert pkg["privacy"]["publishable"] is False


# ── interpretive versus routine ──────────────────────────────────────────────────────────────────
def test_every_event_kind_is_classified_in_the_one_table_and_only_interpretive_recorded_events_are_material():
    rows, marker = onset_fixture(make_rows())
    rows["clinical"].append({"sk": f"APPT#{LAST.isoformat()}#synthetic", "date": LAST.isoformat(), "updated_at": _iso(LAST, 1)})
    pkg = build(rows, LAST)
    appt = pkg["context"][f"C.event.appointment.{LAST.isoformat()}"]
    assert appt["interpretive"] is False and appt["in_period"] is True
    assert pkg["verdict"]["state"] == "no_meaningful_change" and pkg["materiality"]["score"] == 0  # routine: carried, never material
    emitted = set()
    for offset in range(0, 20):
        p = build(rows, ONSET + dt.timedelta(days=offset), markers=marker)
        emitted |= {c["kind"] for c in p["context"].values() if "kind" in c}
        for c in p["context"].values():
            if "kind" in c:
                assert c["interpretive"] == ep.EVENT_KINDS[c["kind"]]["interpretive"]
    assert {"sick_day", "clinical_event", "medication_start", "hr_regime_change", "hr_regime_exit"} <= emitted <= set(ep.EVENT_KINDS)
    exit_pkg = build(rows, ONSET + dt.timedelta(days=15), markers=marker)  # the derived exit: stated, interpretive, not a recorded event
    ex = exit_pkg["context"][f"C.event.hr_regime_exit.{(ONSET + dt.timedelta(days=15)).isoformat()}"]
    assert ex["interpretive"] is True and ex["recorded"] is False and exit_pkg["materiality"]["score"] == 0
    assert {k for k, v in ep.EVENT_KINDS.items() if not v["interpretive"]} == {"appointment"}
    assert ep.event_class("something_new")["interpretive"] is True


def test_a_stepped_calorie_target_is_an_interpretive_nutrition_strategy_change():
    rows = make_rows()
    rows["nutrition_titration"].append(
        {"sk": "WEEK#2031-05-12", "kcal": 1900, "step_kcal": -100, "decided_on": LAST.isoformat(), "inputs": {}}
    )
    rows["nutrition_titration"].append(
        {"sk": "WEEK#2031-05-05", "kcal": 2000, "step_kcal": 0, "decided_on": (LAST - dt.timedelta(days=1)).isoformat(), "inputs": {}}
    )
    pkg = build(rows, LAST)
    assert [c["date"] for c in pkg["context"].values() if c.get("kind") == "nutrition_strategy_change"] == [LAST.isoformat()]
    assert pkg["verdict"]["state"] == "material_contextual_event"


# ── the loader: the owner's way to supply the dates ──────────────────────────────────────────────
def test_the_loader_checks_the_temporal_fields_and_fixes_recorded_at_at_first_sight():
    entry = {"name": SECRET_MED, "status": "active"}
    first = loader.build_items({"medications": [dict(entry)]}, now="2031-04-02T00:00:00+00:00")[0]
    assert (
        first["recorded_at"] == "2031-04-02T00:00:00+00:00" and "start_date" not in first and "date_precision" not in first
    )  # nothing invented
    stored = {first["sk"]: dict(first)}
    again = loader.build_items(
        {"medications": [dict(entry, start_date="2031-03-20", date_precision="approximate", end_date="2031-04-20")]},
        now="2031-05-01T00:00:00+00:00",
        existing=stored,
    )[0]
    assert again["recorded_at"] == "2031-04-02T00:00:00+00:00" and again["updated_at"] == "2031-05-01T00:00:00+00:00"
    assert again["end_recorded_at"] == "2031-05-01T00:00:00+00:00"  # the end date is new to the store on this load
    third = loader.build_items(
        {"medications": [dict(entry, start_date="2031-03-20", end_date="2031-04-20")]},
        now="2031-06-01T00:00:00+00:00",
        existing={again["sk"]: dict(again)},
    )[0]
    assert third["end_recorded_at"] == "2031-05-01T00:00:00+00:00"
    legacy_row = {"sk": first["sk"], "updated_at": "2031-01-05T00:00:00+00:00"}  # stored before the field existed
    assert (
        loader.build_items({"medications": [dict(entry)]}, now="2031-06-01T00:00:00+00:00", existing={first["sk"]: legacy_row})[0][
            "recorded_at"
        ]
        == "2031-01-05T00:00:00+00:00"
    )
    for bad, word in (
        ({"start_date": "April"}, "start_date"),
        ({"date_precision": "roughly"}, "date_precision"),
        ({"start_date": "2031-04-02", "end_date": "2031-04-01"}, "before"),
        ({"dose_changes": [{"effective_date": "soon"}]}, "dose_changes[0]"),
        ({"changes_hr_baseline": "yes"}, "changes_hr_baseline"),
    ):
        with pytest.raises(ValueError, match="MED#") as err:
            loader.build_items({"medications": [dict(entry, **bad)]})
        assert word in str(err.value) and SECRET_MED not in str(err.value)
    assert json.dumps(sorted(mr.TEMPORAL_FIELDS))  # the field list is the documented one
