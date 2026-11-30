"""#6407 — the deterministic evidence package: five states, the materiality fix, as-of discipline.

Every value below is SYNTHETIC: a generated record on shifted dates (2031), with no reading, date or
event from the owner's data. The regression fixture reproduces only the SHAPE of the case the gate-3
study found: a recorded health event with a new medication on a day whose heart-rate metrics are
excluded and where nothing else crosses a cut-off.
"""

from __future__ import annotations

import datetime as dt
import json
import random
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from health import nutrition_logging
from ingestion.source_registry import APPLE_PACIFIC_STEPS_FIELD as APPLE_PACIFIC
from intelligence import evidence_claim_check as cc, evidence_core as core, evidence_package as ep, evidence_reads as er

PT = ZoneInfo("America/Los_Angeles")
UTC = dt.timezone.utc
START = dt.date(2031, 3, 2)  # synthetic cycle start
DAYS = 70
BAND = (1.0125, 2.0375)  # synthetic plan-band figures, chosen so their digits appear nowhere else
SECRET_REASON = "synthetic-free-text-reason"
SECRET_MED = "Synthetic-Medication-Name"


def _iso(day: dt.date, hour: int, minute: int = 0) -> str:
    return dt.datetime.combine(day, dt.time(hour, minute), UTC).isoformat()


def as_of_for(data_day: dt.date) -> dt.datetime:
    """10:00 Pacific on the morning after `data_day`."""
    return dt.datetime.combine(data_day + dt.timedelta(days=1), dt.time(10, 0), PT)


def make_rows(days: int = DAYS, seed: int = 7) -> dict:
    """A quiet synthetic record: `days` + 1 mornings of every source, small noise, a slow loss."""
    rnd = random.Random(seed)
    rows: dict[str, list] = {s: [] for s in ep.SOURCES}
    for i in range(days + 2):
        d = START + dt.timedelta(days=i)
        key = f"DATE#{d.isoformat()}"
        rows["whoop"].append(
            {
                "sk": key,
                "date": d.isoformat(),
                "recovery_score": 60 + rnd.uniform(-6, 6),
                "hrv": 50 + rnd.uniform(-4, 4),
                "resting_heart_rate": 55 + rnd.uniform(-1.5, 1.5),
                "sleep_duration_hours": 7.5 + rnd.uniform(-0.5, 0.5),
                "sleep_efficiency_percentage": 90 + rnd.uniform(-3, 3),
                "strain": 10 + rnd.uniform(-2, 2),
                "sleep_start": _iso(d, 6, 30),  # 22:30 or 23:30 Pacific the evening before
                "sleep_end": _iso(d, 14, 0),
                "ingested_at": _iso(d, 15, 0),
            }
        )
        rows["withings"].append(
            {
                "sk": key,
                "weight_lbs": 250 - 0.2 * i + rnd.uniform(-0.4, 0.4),
                "fat_free_mass_lbs": 160 - 0.02 * i + rnd.uniform(-0.3, 0.3),
                "measurement_time_utc": _iso(d, 14, 30),
                "ingested_at": _iso(d, 15, 0),
            }
        )
        nxt = d + dt.timedelta(days=1)
        apple_steps = 9000 + rnd.uniform(-900, 900)
        rows["apple_health"].append(
            {
                "sk": key,
                "steps": apple_steps,
                # #6432: from the switch Apple answers with its Pacific-day total; the fixture keeps both equal.
                APPLE_PACIFIC: apple_steps,
                "active_calories": 700,
                "basal_calories": 2100,
                "watch_last_reading_epoch_apple": 1,
                "webhook_ingested_at": _iso(nxt, 7, 0),
            }
        )
        rows["macrofactor"].append(
            {
                "sk": key,
                "source": "macrofactor",
                "entries_count": 6,
                "total_calories_kcal": 2100 + rnd.uniform(-150, 150),
                "total_protein_g": 160 + rnd.uniform(-10, 10),
                "total_sodium_mg": 2500 + rnd.uniform(-300, 300),
                "food_log": [
                    {"time": "08:00", "calories_kcal": 600},
                    {"time": "13:00", "calories_kcal": 700},
                    {"time": "19:30", "calories_kcal": 800},
                ],
                "ingested_at": _iso(nxt, 8, 0),  # exported after the day ended, before the morning send
            }
        )
        if i % 2 == 0:
            rows["hevy"].append(
                {
                    "sk": f"{key}#WORKOUT#w{i}",
                    "date": d.isoformat(),
                    "title": "Lower - A",
                    "total_volume_kg": 5000 + rnd.uniform(-200, 200),
                    "exercises": [{"name": "Squat (Barbell)", "sets": [{"type": "normal", "reps": 5, "weight_kg": 100.0 + 0.1 * i}] * 4}],
                    "end_time": _iso(d, 23, 0),
                    "ingested_at": _iso(nxt, 1, 0),
                }
            )
        rows["habitify"].append({"sk": key, "completion_pct": 0.8, "ingested_at": _iso(nxt, 8, 0)})
        rows["computed_metrics"].append(
            {"sk": key, "acwr": 1.0, "acwr_alert": False, "protein_g_floor": 150, "computed_at": _iso(nxt, 16, 30)}
        )
        rows["anomalies"].append({"sk": key, "severity": "none", "updated_at": _iso(nxt, 16, 0)})
    rows["nutrition_titration"].append(
        {
            "sk": "WEEK#2031-03-03",
            "kcal": 2000,
            "decided_on": START.isoformat(),
            "inputs": {"band": {"floor_lb_wk": BAND[0], "ceiling_lb_wk": BAND[1]}},
        }
    )
    for n, (weeks, rate) in enumerate(((6, 2.5), (9, 3.0), (11, 2.0), (14, 3.5), (20, 2.2), (30, 1.8))):
        end = dt.date(2025 + n % 3, 1 + n, 15)
        rows["weight_episodes"].append(
            {
                "sk": f"DATE#{end.isoformat()}",
                "type": "loss",
                "start_date": (end - dt.timedelta(weeks=weeks)).isoformat(),
                "end_date": end.isoformat(),
                "duration_wk": weeks,
                "rate_lb_wk": rate,
                "regain_180d_lb": 41.25,
                "outcome": "reversed-synthetic",
                "confidence": "low",
                "computed_at": _iso(START, 1, 0),
            }
        )
    return rows


def inputs_for(rows: dict, markers: tuple = (), said: tuple = (), **extra) -> ep.EvidenceInputs:
    return ep.EvidenceInputs(
        rows=rows, experiment_start=START.isoformat(), goal_weight_lbs=200, hr_markers=markers, said_before=said, **extra
    )


def build(rows: dict, data_day: dt.date, scope: str = "day", **kw) -> dict:
    return ep.build_package(inputs_for(rows, **kw), scope, as_of_for(data_day))


def topic(pkg: dict, tid: str) -> dict:
    return next(t for t in pkg["topics"] if t["id"] == tid)


def row_for(rows: dict, source: str, day: dt.date) -> dict:
    return next(r for r in rows[source] if r["sk"] == f"DATE#{day.isoformat()}")


LAST = START + dt.timedelta(days=DAYS)  # the default data day
ONSET = START + dt.timedelta(days=45)


@pytest.fixture()
def rows() -> dict:
    return make_rows()


def onset_fixture(rows: dict) -> tuple[dict, tuple]:
    """THE REGRESSION FIXTURE (synthetic values, the study's shape): a recorded health event with a
    new medication on ONSET. Three existing stores record it — a sick day, the clinical record (an
    event and a medication with a start date) and a heart-rate regime marker."""
    rows["sick_days"].append(
        {
            "sk": f"DATE#{ONSET.isoformat()}",
            "date": ONSET.isoformat(),
            "reason": SECRET_REASON,
            "logged_at": _iso(ONSET + dt.timedelta(days=1), 2, 0),
        }
    )
    stamp = _iso(ONSET + dt.timedelta(days=1), 3, 0)
    rows["clinical"].append(
        {
            "sk": f"EVENT#{ONSET.isoformat()}#synthetic",
            "date": ONSET.isoformat(),
            "type": "diagnosis",
            "title": SECRET_REASON,
            "status": "active",
            "updated_at": stamp,
        }
    )
    rows["clinical"].append(
        {"sk": "MED#synthetic", "name": SECRET_MED, "status": "active", "start_date": ONSET.isoformat(), "updated_at": stamp}
    )
    marker = ({"date": ONSET.isoformat(), "kind": "hr_regime_change", "rebaseline_days": 14, "memory_ref": "MEMORY#synthetic"},)
    return rows, marker


# ── the regression fixture ───────────────────────────────────────────────────────────────────────
def test_the_onset_day_is_a_material_contextual_event_and_never_nothing_changed(rows):
    rows, marker = onset_fixture(rows)
    pkg = build(rows, ONSET, markers=marker)
    assert pkg["verdict"]["state"] == "material_contextual_event"
    assert pkg["verdict"]["material"] is True and pkg["verdict"]["reassurance"] == "not_supported"
    # the heart-rate metrics are excluded, with the reason, and carry no baseline comparison
    for did, tid in (("D.recovery", "dev:rec"), ("D.hrv", "dev:hrv"), ("D.rhr", "dev:rhr")):
        t = topic(pkg, tid)
        assert t["state"] == "excluded_from_interpretation" and "recorded" in t["reason"]
        item = pkg["domains"][did]
        assert item["v"] is not None and "z" not in item and "med28" not in item and item["excluded_by"].startswith("C.event.")
    # the event scores in itself: the prototype scored this day 0
    m = pkg["materiality"]
    assert m["points"] == {"context:recorded_event": ep.CONTEXT_EVENT_POINTS} and m["score"] == ep.CONTEXT_EVENT_POINTS
    assert m["trigger"]["send_note"] is True and m["trigger"]["model_eligible"] is False
    kinds = {t["level"] for t in pkg["topics"] if t["state"] == "material_contextual_event"}
    assert kinds == {"sick_day", "clinical_event", "medication_start", "hr_regime_change"}
    # recorded context is stated; the stores' free text is not copied
    raw = ep.package_bytes(pkg).decode()
    assert SECRET_REASON not in raw and SECRET_MED not in raw
    # a model output that says nothing material changed fails the deterministic check
    out = cc.check_claims(pkg, [], says_nothing_material=True, material=False)
    assert {f["code"] for f in out["failures"]} == {"reassurance_not_supported", "material_mismatch"}


def test_without_the_recorded_event_the_same_day_is_quiet_so_the_event_is_what_scores(rows):
    pkg = build(rows, ONSET)
    assert pkg["verdict"]["state"] == "no_meaningful_change" and pkg["materiality"]["score"] == 0


def test_the_days_after_the_onset_are_excluded_not_reassuring(rows):
    rows, marker = onset_fixture(rows)
    first = build(rows, ONSET, markers=marker)
    memory = tuple(ep.said_now(first))
    assert any(m["id"].startswith("context:") for m in memory)
    for offset in (2, 5, 9):
        pkg = build(rows, ONSET + dt.timedelta(days=offset), markers=marker, said=memory)
        assert pkg["verdict"]["state"] == "excluded_from_interpretation", offset
        assert pkg["verdict"]["reassurance"] == "not_supported"
        assert {"D.recovery", "D.hrv", "D.rhr"} <= {n["domain"] for n in pkg["verdict"]["not_assessed"]}
        assert pkg["materiality"]["score"] == 0  # nothing new is claimed either
        assert not cc.check_claims(pkg, [], says_nothing_material=True)["ok"]


def test_after_the_window_the_baseline_restarts_and_is_insufficient_until_it_has_fourteen_mornings(rows):
    rows, marker = onset_fixture(make_rows(days=80))
    soon = build(rows, ONSET + dt.timedelta(days=20), markers=marker)
    assert topic(soon, "dev:rec")["state"] == "insufficient_evidence" and soon["domains"]["D.recovery"]["n"] < ep.MIN_BASE_N
    assert soon["verdict"]["state"] == "insufficient_evidence"  # a thin new baseline is not "nothing changed"
    later = build(rows, ONSET + dt.timedelta(days=30), markers=marker)
    rec = later["domains"]["D.recovery"]
    assert rec["state"] == "no_meaningful_change" and 14 <= rec["n"] <= 16  # only mornings after the window
    # relationships with a heart-rate side use post-window days only: too few yet, so none is emitted
    assert "R.sleep_rec" not in later["relationships"]["rows"]
    assert any(w["id"] == "R.sleep_rec" for w in later["relationships"]["not_emitted"])
    assert "R.steps_sleep1" in later["relationships"]["rows"]


# ── each of the five states ──────────────────────────────────────────────────────────────────────
def test_no_meaningful_change_names_what_it_did_not_assess(rows):
    pkg = build(rows, LAST)
    v = pkg["verdict"]
    assert v["state"] == "no_meaningful_change" and v["reassurance"] == "limited_to_assessed_domains"
    assert {"D.sleep", "D.recovery", "D.weight", "D.steps"} <= set(v["assessed"])
    assert {n["domain"] for n in v["not_assessed"]} == {"D.training", "D.habits"}  # carried, not judged
    assert pkg["materiality"]["trigger"]["send_note"] is False


def test_insufficient_evidence_when_a_domain_that_normally_reports_has_no_reading(rows):
    rows["whoop"] = [r for r in rows["whoop"] if r["sk"] != f"DATE#{(LAST + dt.timedelta(days=1)).isoformat()}"]
    pkg = build(rows, LAST)
    assert topic(pkg, "dev:rec")["state"] == "insufficient_evidence"
    assert pkg["verdict"]["state"] == "insufficient_evidence" and pkg["verdict"]["reassurance"] == "not_supported"
    assert pkg["materiality"]["score"] == 0


def test_a_short_baseline_is_insufficient_not_normal(rows):
    pkg = build(make_rows(days=8), START + dt.timedelta(days=8))
    assert topic(pkg, "dev:sleep_h")["state"] == "insufficient_evidence"
    assert "minimum 14" in topic(pkg, "dev:sleep_h")["reason"]
    assert pkg["verdict"]["state"] != "no_meaningful_change"


def test_missing_food_is_insufficient_and_never_a_low_day(rows):
    rows["macrofactor"] = [r for r in rows["macrofactor"] if r["sk"] != f"DATE#{LAST.isoformat()}"]
    pkg = build(rows, LAST)
    t = topic(pkg, "dev:kcal")
    assert t["state"] == "insufficient_evidence" and "not evidence of what was eaten" in t["reason"]
    assert pkg["domains"]["D.nutrition"]["v"] is None and pkg["domains"]["D.nutrition"]["food_day_state"] == "missing"
    # food does not normally report by a morning send, so the day can still be quiet — and says so
    assert pkg["verdict"]["state"] == "no_meaningful_change"
    assert "D.nutrition" in {n["domain"] for n in pkg["verdict"]["not_assessed"]}
    assert "D.nutrition" not in pkg["verdict"]["assessed"]


def test_significant_change_needs_the_cut_off_and_the_absolute_floor(rows):
    morning = LAST + dt.timedelta(days=1)
    row_for(rows, "whoop", morning)["sleep_duration_hours"] = 4.0
    pkg = build(rows, LAST)
    t = topic(pkg, "dev:sleep_h")
    assert t["state"] == "significant_change" and t["points"] == ep.POINTS_DEVIATION_STRONG
    assert pkg["verdict"]["state"] == "significant_change" and pkg["materiality"]["trigger"]["send_note"]
    # a deviation that clears z but not the floor is not a change (resting heart rate + 2 bpm)
    quiet = make_rows()
    row_for(quiet, "whoop", morning)["resting_heart_rate"] = 57.9
    assert topic(build(quiet, LAST), "dev:rhr")["state"] == "no_meaningful_change"


def test_a_sick_day_excludes_every_domain_and_is_material(rows):
    rows["sick_days"].append(
        {"sk": f"DATE#{LAST.isoformat()}", "date": LAST.isoformat(), "reason": SECRET_REASON, "logged_at": _iso(LAST, 20, 0)}
    )
    row_for(rows, "apple_health", LAST).update({"steps": 500, APPLE_PACIFIC: 500})  # would be a large deviation on an ordinary day
    pkg = build(rows, LAST)
    assert pkg["verdict"]["state"] == "material_contextual_event"
    assert topic(pkg, "dev:steps")["state"] == "excluded_from_interpretation" and topic(pkg, "dev:steps")["points"] == 0
    assert pkg["materiality"]["points"] == {"context:recorded_event": ep.CONTEXT_EVENT_POINTS}


def test_a_cleared_sick_day_and_a_trip_are_read_from_their_own_stores(rows):
    rows["sick_days"].append(
        {"sk": f"DATE#{LAST.isoformat()}", "date": LAST.isoformat(), "logged_at": _iso(LAST, 20, 0), "cleared_at": _iso(LAST, 21, 0)}
    )
    assert build(rows, LAST)["verdict"]["state"] == "no_meaningful_change"
    rows["travel"].append(
        {
            "sk": "TRIP#synthetic",
            "start_date": (LAST - dt.timedelta(days=1)).isoformat(),
            "end_date": (LAST + dt.timedelta(days=3)).isoformat(),
            "created_at": _iso(LAST - dt.timedelta(days=5), 1, 0),
        }
    )
    pkg = build(rows, LAST)
    assert pkg["verdict"]["state"] == "excluded_from_interpretation"  # the trip began before this period: standing context
    assert any(c["kind"] == "travel" and not c["in_period"] for c in pkg["context"].values() if "kind" in c)


def test_every_state_is_one_of_the_five(rows):
    rows, marker = onset_fixture(rows)
    seen = set()
    for offset in range(-3, 22, 2):
        pkg = build(rows, ONSET + dt.timedelta(days=offset), markers=marker)
        seen |= {t["state"] for t in pkg["topics"]} | {pkg["verdict"]["state"]}
    assert seen <= {s.value for s in ep.EvidenceState}
    assert {"material_contextual_event", "excluded_from_interpretation", "no_meaningful_change"} <= seen


# ── invariants: cannot assess is not reassurance ─────────────────────────────────────────────────
def test_invariants_hold_on_every_day_and_week_of_the_record(rows):
    rows, marker = onset_fixture(rows)
    rows["macrofactor"] = [r for i, r in enumerate(rows["macrofactor"]) if i % 5]  # gaps in the food log
    rows["whoop"] = [r for i, r in enumerate(rows["whoop"]) if i % 11]
    for i in range(3, DAYS + 1, 2):
        day = START + dt.timedelta(days=i)
        for scope in ep.SCOPES:
            pkg = build(rows, day, scope, markers=marker)
            assert ep.check_invariants(pkg) == []
            v = pkg["verdict"]
            reporting = {d[0] for d in ep.DOMAINS if d[5] or scope == "week"}
            blocked = [
                t
                for t in pkg["topics"]
                if t.get("domain") in reporting and t["state"] in ("insufficient_evidence", "excluded_from_interpretation")
            ]
            new_event = [t for t in pkg["topics"] if t["state"] == "material_contextual_event" and t["new"]]
            if blocked or new_event:
                assert v["state"] != "no_meaningful_change", (day, scope)
            assert (v["reassurance"] == "limited_to_assessed_domains") == (v["state"] == "no_meaningful_change")


def test_the_invariant_check_can_fail(rows):
    rows, marker = onset_fixture(rows)
    pkg = build(rows, ONSET, markers=marker)
    forged = json.loads(ep.package_bytes(pkg))
    forged["verdict"].update(state="no_meaningful_change", reassurance="limited_to_assessed_domains")
    forged["materiality"]["score"] = 0
    forged["domains"]["D.recovery"]["z"] = -0.2
    bad = ep.check_invariants(forged)
    assert any("new contextual event" in b for b in bad) and any("cannot be assessed" in b for b in bad)
    assert any("did not score" in b for b in bad) and any("still carries a baseline comparison" in b for b in bad)


# ── as-of discipline ─────────────────────────────────────────────────────────────────────────────
def test_a_row_that_arrived_after_as_of_is_not_read(rows):
    row_for(rows, "macrofactor", LAST)["ingested_at"] = _iso(LAST + dt.timedelta(days=3), 8, 0)  # re-imported later
    pkg = build(rows, LAST)
    assert pkg["domains"]["D.nutrition"]["food_day_state"] == "missing"
    assert pkg["as_of_discipline"]["dropped"]["macrofactor"] >= 1
    limit = next(x for x in pkg["as_of_limitations"] if x["source"] == "macrofactor")
    assert limit["rows_dropped"] >= 1 and "D.nutrition" in limit["items"] and "re-imported" in limit["why"]


def test_a_rewritten_row_with_an_earlier_measurement_time_is_kept_and_marked_uncertain(rows):
    morning = LAST + dt.timedelta(days=1)
    row_for(rows, "whoop", morning)["ingested_at"] = _iso(morning + dt.timedelta(days=2), 15, 0)
    pkg = build(rows, LAST)
    assert pkg["domains"]["D.recovery"]["v"] is not None and pkg["domains"]["D.recovery"]["as_of_uncertain"] is True
    assert next(x for x in pkg["as_of_limitations"] if x["source"] == "whoop")["rows_uncertain"] == 1
    # ... and dropped when the measurement itself came after as_of
    row_for(rows, "whoop", morning)["sleep_end"] = _iso(morning, 20, 0)
    assert topic(build(rows, LAST), "dev:rec")["state"] == "insufficient_evidence"


def test_a_row_with_no_arrival_stamp_is_uncertain_and_a_future_day_is_never_read(rows):
    for r in rows["withings"]:
        r.pop("ingested_at")
    pkg = build(rows, LAST)
    assert pkg["domains"]["D.weight"]["as_of_uncertain"] is True
    assert pkg["as_of_discipline"]["uncertain"]["withings"] >= DAYS
    early = build(rows, LAST - dt.timedelta(days=10))
    assert early["domains"]["D.weight"]["date"] <= (LAST - dt.timedelta(days=9)).isoformat()


def test_an_event_logged_after_as_of_is_not_known(rows):
    rows["sick_days"].append(
        {"sk": f"DATE#{LAST.isoformat()}", "date": LAST.isoformat(), "logged_at": _iso(LAST + dt.timedelta(days=4), 1, 0)}
    )
    assert build(rows, LAST)["verdict"]["state"] == "no_meaningful_change"
    assert build(rows, LAST)["as_of_discipline"]["dropped"]["sick_days"] == 1


def test_a_live_build_lists_only_the_stores_that_keep_no_arrival_time(rows):
    at = as_of_for(LAST)
    stamps = ("ingested_at", "webhook_ingested_at", "computed_at", "updated_at")
    live = {src: [r for r in rs if not any(f in r and dt.datetime.fromisoformat(r[f]) > at for f in stamps)] for src, rs in rows.items()}
    week = build(live, LAST, "week")
    assert [x["source"] for x in week["as_of_limitations"]] == ["weight_episodes"]
    assert build(live, LAST)["as_of_limitations"] == [] and build(live, LAST)["as_of_discipline"]["dropped"] == {}


# ── steps come through the one resolver ───────────────────────────────────────────────────────────
def test_the_step_count_is_the_resolvers_and_names_the_source_that_answered(rows):
    apple = row_for(rows, "apple_health", LAST)[APPLE_PACIFIC]
    before = build(rows, LAST)["domains"]["D.steps"]
    assert before["v"] == round(apple) and before["sources"] == ["apple_health"] and before["privacy"] == "public"
    # #6432: Apple's Pacific-day total is the truth source from the switch; a Whoop count does not displace it.
    row_for(rows, "whoop", LAST)["step_count"] = 12345
    assert build(rows, LAST)["domains"]["D.steps"]["v"] == round(apple)
    # Without Apple's Pacific-day total the registry's fallback, Whoop, answers.
    del row_for(rows, "apple_health", LAST)[APPLE_PACIFIC]
    after = build(rows, LAST)["domains"]["D.steps"]
    assert after["v"] == 12345 and "whoop" in after["sources"]
    assert set(er.WINDOWED) >= {"whoop", "apple_health", "garmin"} and not set(er.WINDOWED) & set(er.WHOLE)
    assert set(er.WINDOWED) | set(er.WHOLE) == set(ep.SOURCES)


# ── minimum n ────────────────────────────────────────────────────────────────────────────────────
def test_no_relationship_is_emitted_below_the_minimum_n():
    short = make_rows(days=20)
    pkg = build(short, START + dt.timedelta(days=20))
    assert pkg["relationships"]["rows"] == {} and len(pkg["relationships"]["not_emitted"]) == len(ep.RELATIONSHIPS)
    assert all("under the minimum" in w["why"] for w in pkg["relationships"]["not_emitted"])


def test_emitted_relationships_carry_n_window_family_and_are_associative(rows):
    for r in rows["macrofactor"]:  # a planted association: calories -> next-morning weight change
        day = dt.date.fromisoformat(r["sk"][5:])
        nxt = next((w for w in rows["withings"] if w["sk"] == f"DATE#{(day + dt.timedelta(days=1)).isoformat()}"), None)
        if nxt:
            nxt["weight_lbs"] += (r["total_calories_kcal"] - 2100) / 150.0
    pkg = build(rows, LAST)
    rel = pkg["relationships"]
    assert rel["family_size"] == 16 and "never causal" in rel["rule"]
    for rid, row in rel["rows"].items():
        assert row["n"] >= ep.MIN_N_PAIRS and row["n_eff"] >= ep.MIN_N_EFF and row["kind"] == "associative" and row["window"]
        assert row["sign"] in (-1, 0, 1) and (row["sign"] == 0) == (row["status"] == "not_distinguishable")
        assert ("rho" in row) == (row["status"] != "not_distinguishable"), rid
    assert rel["rows"]["R.kcal_dW1"]["status"] == "supported" and rel["rows"]["R.kcal_dW1"]["sign"] == 1
    assert rel["rows"]["R.kcal_dW1"]["supported_at_week_ends"].endswith("of 4")


def test_an_analogue_needs_five_earlier_occurrences(rows):
    row_for(rows, "apple_health", LAST).update({"steps": 20000, APPLE_PACIFIC: 20000})
    pkg = build(rows, LAST)
    a = pkg["analogues"]["A.high_steps"]
    assert a["kind"] == "descriptive" and a["n"] >= ep.MIN_ANALOGUES and a["followed_by"]["dW_next"]["n"] >= ep.MIN_ANALOGUES
    short = make_rows(days=36)
    row_for(short, "apple_health", START + dt.timedelta(days=36)).update({"steps": 20000, APPLE_PACIFIC: 20000})
    b = build(short, START + dt.timedelta(days=36))["analogues"]["A.high_steps"]
    assert b["confidence"] == "insufficient" and "followed_by" not in b


# ── privacy ──────────────────────────────────────────────────────────────────────────────────────
def test_the_package_is_owner_private_and_every_item_carries_a_registry_tier(rows):
    rows, marker = onset_fixture(rows)
    for scope in ep.SCOPES:
        pkg = build(rows, ONSET + dt.timedelta(days=2), scope, markers=marker)
        assert pkg["privacy"]["artefact"] == "owner_private" and pkg["privacy"]["publishable"] is False
        items = ep.items_of(pkg)
        assert len(items) > 25
        for iid, item in items.items():
            assert item["privacy"] in ("public", "owner_published", "internal", "owner_only"), iid
            assert "n" in item and item["window"] and item["confidence"], iid
        assert items["D.nutrition"]["privacy"] == "owner_only" and items["D.steps"]["privacy"] == "public"
        assert items["D.weight"]["privacy"] == "owner_published"
        assert items["C.medications"]["privacy"] == "internal"
        assert (
            items[f"C.event.hr_regime_change.{ONSET.isoformat()}"]["privacy"] == "public"
            and items[f"C.event.hr_regime_change.{ONSET.isoformat()}"]["as_of_uncertain"]
        )
        assert sum(pkg["privacy"]["items_by_tier"].values()) == len(items)
    onset = ep.items_of(build(rows, ONSET, markers=marker))
    assert onset[f"C.event.sick_day.{ONSET.isoformat()}"]["privacy"] == "owner_only"
    assert onset[f"C.event.clinical_event.{ONSET.isoformat()}"]["privacy"] == "internal"


def test_the_plan_band_figures_are_never_emitted(rows):
    for scope in ep.SCOPES:
        pkg = build(rows, LAST, scope)
        raw = ep.package_bytes(pkg).decode()
        assert pkg["trends"]["T.weight_rate"]["vs_plan_band"] in ("faster_than_band", "slower_than_band", "within_band")
        for figure in ("1.0125", "2.0375", "floor_lb_wk", "ceiling_lb_wk"):
            assert figure not in raw


# ── determinism, snapshot, size ──────────────────────────────────────────────────────────────────
def test_the_same_inputs_give_identical_bytes_whatever_the_row_order(rows):
    rows, marker = onset_fixture(rows)
    day = ONSET + dt.timedelta(days=3)
    shuffled = {s: list(v) for s, v in rows.items()}
    for v in shuffled.values():
        random.Random(3).shuffle(v)
    for scope in ep.SCOPES:
        a = ep.package_bytes(build(rows, day, scope, markers=marker))
        assert a == ep.package_bytes(build(make_and_onset(), day, scope, markers=marker))
        assert a == ep.package_bytes(build(shuffled, day, scope, markers=marker))


def make_and_onset() -> dict:
    return onset_fixture(make_rows())[0]


def test_a_snapshot_round_trips_and_detects_a_change(rows):
    pkg = build(rows, LAST, "week")
    snap = ep.snapshot(pkg)
    stored = json.loads(json.dumps(snap))  # as a consumer would persist and read it back
    assert ep.verify_snapshot(stored) and stored["content_hash"] == ep.content_hash(pkg) and len(stored["content_hash"]) == 64
    stored["package"]["materiality"]["score"] = 99
    assert not ep.verify_snapshot(stored)


def test_the_package_stays_inside_its_size_budget(rows):
    rows, marker = onset_fixture(rows)
    sizes = [
        ep.estimated_tokens(build(rows, ONSET + dt.timedelta(days=i), scope, markers=marker)) for i in (0, 3, 20) for scope in ep.SCOPES
    ]
    assert max(sizes) <= 6000, sizes  # canonical JSON at 4 chars a token; the live record ran 3,700-4,700


# ── said-before memory and the history item ──────────────────────────────────────────────────────
def fast_loss_rows() -> dict:
    rows = make_rows()
    for i, r in enumerate(rows["withings"]):
        r["weight_lbs"] -= 0.35 * i  # about 3.8 lb a week: faster than the synthetic band
    return rows


def test_a_standing_topic_is_said_once_then_on_change_or_after_seven_days():
    rows = fast_loss_rows()
    first = build(rows, LAST)
    t = topic(first, "trend:weight_rate")
    assert t["state"] == "significant_change" and t["new"] and t["level"] == "faster_than_band"
    memory = tuple(ep.said_now(first))
    again = build(rows, LAST, said=memory)
    assert topic(again, "trend:weight_rate")["new"] is False and "trend:weight_rate" in again["verdict"]["standing_topics"]
    assert "trend:weight_rate" not in again["materiality"]["points"] and again["said_before"][0]["id"] == "trend:weight_rate"
    old = tuple({**m, "last_said": (LAST - dt.timedelta(days=7)).isoformat()} for m in memory)
    assert topic(build(rows, LAST, said=old), "trend:weight_rate")["new"] is True
    changed = tuple({**m, "level": "slower_than_band"} for m in memory)
    assert topic(build(rows, LAST, said=changed), "trend:weight_rate")["new"] is True
    assert ep.merge_said(memory, ep.said_now(again)) == ep.merge_said(memory, [])


def test_the_history_item_is_descriptive_asks_a_question_and_is_suppressed_once_stated(rows):
    pkg = build(rows, LAST, "week")
    h = pkg["history"]["H.loss_episodes"]
    assert h["kind"] == "descriptive" and h["not_a_prediction"] is True and h["confidence"] == "low" and h["n"] == 6
    assert h["question"].endswith("?") and h["communicate"] is True and len(h["limits"]) == 3
    assert h["this_cycle_week"] == 11 and h["earlier_episodes_still_running_at_this_week"] == 3
    # the regain figures of the stored rows are never emitted (the validation: true of every episode by construction)
    raw = ep.package_bytes(pkg).decode()
    assert "41.25" not in raw and "regain_180d" not in raw and "not emitted" in h["regain_statistics"]
    assert "reversed-synthetic" not in raw and "outcome" not in h and "placeholder" in h["limits"][0]
    assert not [k for k in h if "regain" in k and k != "regain_statistics"] and "episodes" not in h  # no per-episode rows
    memory = tuple(ep.said_now(pkg))
    assert {"id": "history:loss_episodes", "level": h["signature"], "last_said": LAST.isoformat()} in memory
    later = build(rows, LAST, "week", said=tuple({**m, "last_said": (LAST - dt.timedelta(days=14)).isoformat()} for m in memory))
    assert (
        later["history"]["H.loss_episodes"]["communicate"] is False
        and "already stated" in later["history"]["H.loss_episodes"]["suppressed"]
    )
    stale = tuple({**m, "last_said": (LAST - dt.timedelta(days=ep.HISTORY_RESTATE_DAYS)).isoformat()} for m in memory)
    assert build(rows, LAST, "week", said=stale)["history"]["H.loss_episodes"]["communicate"] is True
    moved = tuple({**m, "level": "5:within_median"} for m in memory)  # an episode was added to the stored set
    assert build(rows, LAST, "week", said=moved)["history"]["H.loss_episodes"]["communicate"] is True
    assert h["milestone"] == "within_median" and h["signature"] == "6:within_median"


def test_the_history_is_stated_once_while_the_weekly_count_drifts_and_again_at_a_milestone():
    rows = make_rows(days=90)
    for r, weeks in zip(rows["weight_episodes"], (8.5, 9.5, 10.5, 11.5, 20, 30)):  # median 11 weeks, longest 30
        r["duration_wk"] = weeks
    memory: tuple = ()
    seen = []
    for week in (8, 9, 10, 11, 12, 13):
        pkg = build(rows, START + dt.timedelta(days=7 * (week - 1)), "week", said=memory)
        h = pkg["history"]["H.loss_episodes"]
        assert h["this_cycle_week"] == week
        seen.append((h["earlier_episodes_still_running_at_this_week"], h["milestone"], h["communicate"]))
        memory = tuple(ep.merge_said(memory, ep.said_now(pkg)))
    assert [s[0] for s in seen] == [6, 5, 4, 3, 2, 2]  # the count changes week after week ...
    assert [s[2] for s in seen[:4]] == [True, False, False, False]  # ... and the history is stated once
    assert seen[4] == (2, "past_median", True)  # outlasting the median earlier episode reopens it, once
    assert seen[5] == (2, "past_median", False)
    assert build(rows, LAST)["history"] == {}  # a day package carries none


def test_too_few_stored_episodes_give_no_history_claim(rows):
    rows["weight_episodes"] = rows["weight_episodes"][:3]
    h = build(rows, LAST, "week")["history"]["H.loss_episodes"]
    assert h["confidence"] == "insufficient" and "question" not in h and "median_weeks" not in h


# ── week scope ───────────────────────────────────────────────────────────────────────────────────
def test_a_week_with_too_few_complete_food_days_is_insufficient(rows):
    week = {LAST - dt.timedelta(days=i) for i in range(5)}
    rows["macrofactor"] = [r for r in rows["macrofactor"] if dt.date.fromisoformat(r["sk"][5:]) not in week]
    pkg = build(rows, LAST, "week")
    assert topic(pkg, "dev:kcal")["state"] == "insufficient_evidence" and pkg["verdict"]["state"] == "insufficient_evidence"
    assert pkg["domains"]["D.nutrition"]["food_days"] == {"complete": 2, "partial": 0, "missing": 5}


def test_a_week_inside_an_event_window_is_excluded_and_the_week_of_the_event_is_material(rows):
    rows, marker = onset_fixture(rows)
    during = build(rows, ONSET + dt.timedelta(days=3), "week", markers=marker)
    assert during["verdict"]["state"] == "material_contextual_event" and during["materiality"]["score"] >= ep.CONTEXT_EVENT_POINTS
    after = build(rows, ONSET + dt.timedelta(days=12), "week", markers=marker)
    assert topic(after, "dev:rec")["state"] == "excluded_from_interpretation" and "week_mean" not in after["domains"]["D.recovery"]
    assert after["verdict"]["state"] == "excluded_from_interpretation"


def test_sources_that_disagree_are_a_conflict_the_data_cannot_resolve(rows):
    for r in rows["apple_health"]:
        r["active_calories"] = 2400  # the watch says far more is burned than intake and the scale imply
    k = build(rows, LAST, "week")
    eb = k["conflicts"]["K.energy_balance"]
    assert eb["in_conflict"] is True and eb["resolvable_from_data"] is False and eb["n"] >= 16
    assert topic(k, "conflict:energy_balance")["state"] == "significant_change"
    thin = make_rows()
    thin["macrofactor"] = thin["macrofactor"][:40]
    assert build(thin, LAST, "week")["conflicts"]["K.energy_balance"]["confidence"] == "insufficient"


# ── the calorie target and the arithmetic between the goals ──────────────────────────────────────
def goal_rows(kcal: float = 2300.0, floor: float = 150.0) -> dict:
    rows = make_rows()
    for r in rows["macrofactor"]:
        if dt.date.fromisoformat(r["sk"][5:]) > LAST - dt.timedelta(days=7):
            r["total_calories_kcal"] = kcal
    for r in rows["computed_metrics"]:
        r["protein_g_floor"] = floor
    return rows


def test_the_calorie_target_is_a_figure_with_its_source_period_and_what_it_is_compared_with():
    g = build(goal_rows(), LAST, "week")["goals"]
    t = g["G.calorie_target"]
    assert t["kcal_target"] == 2000 and t["provenance"] == "the weekly titration record WEEK#2031-03-03"
    # decided the day before the week it is for: the week key is its effective date, and the decision date is kept
    assert (t["decided_on"], t["effective_from"]) == (START.isoformat(), "2031-03-03")
    assert t["applies_from"] == "2031-03-03" and t["applies_through"] == LAST.isoformat()
    assert t["complete_food_days_compared"] == 7 and t["comparison_reliable"] is True and "limitation" not in t
    assert t["food_days"] == {"complete": 7, "partial": 0, "missing": 0} and "next_target" not in t
    assert build(goal_rows(), LAST)["goals"] == {}  # week scope only
    stepped = goal_rows()
    stepped["nutrition_titration"].append({"sk": "WEEK#2031-05-05", "kcal": 1900, "decided_on": "2031-05-02", "inputs": {}})
    s = build(stepped, LAST, "week")["goals"]["G.calorie_target"]
    assert (s["kcal_target"], s["decided_on"], s["effective_from"], s["provenance"]) == (
        1900,
        "2031-05-02",
        "2031-05-05",
        "the weekly titration record WEEK#2031-05-05",
    )
    ahead = goal_rows()  # decided by the data day for the NEXT week: not yet the target in force
    ahead["nutrition_titration"].append({"sk": "WEEK#2031-05-12", "kcal": 1900, "decided_on": LAST.isoformat(), "inputs": {}})
    a = build(ahead, LAST, "week")["goals"]["G.calorie_target"]
    assert a["kcal_target"] == 2000 and a["next_target"] == {"kcal": 1900, "decided_on": LAST.isoformat(), "effective_from": "2031-05-12"}


def test_intake_is_judged_against_a_target_only_over_the_days_it_was_in_effect():
    rows = goal_rows(kcal=2300.0)
    for r in rows["macrofactor"]:  # the first three days of the week ran well under; the new target took effect after them
        if LAST - dt.timedelta(days=6) <= dt.date.fromisoformat(r["sk"][5:]) <= LAST - dt.timedelta(days=4):
            r["total_calories_kcal"] = 1500.0
    eff = (LAST - dt.timedelta(days=3)).isoformat()
    rows["nutrition_titration"].append({"sk": "TARGET#synthetic", "kcal": 2300, "decided_on": eff, "inputs": {}})
    g = build(rows, LAST, "week")["goals"]
    t, iv = g["G.calorie_target"], g["G.intake_vs_target"]
    assert (t["decided_on"], t["effective_from"], t["effective_period_in_week"]) == (eff, eff, f"{eff}..{LAST.isoformat()}")
    assert t["complete_food_days_compared"] == 4 and t["comparison_reliable"] is True
    assert (iv["relation"], iv["mean_intake_kcal"], iv["n"], iv["window"]) == ("at", 2300, 4, f"{eff}..{LAST.isoformat()}")


def test_each_goal_relationship_is_computed_once_and_stated():
    g = build(goal_rows(kcal=2300.0), LAST, "week")["goals"]
    assert (
        g["G.intake_vs_target"]["relation"] == "over"
        and g["G.intake_vs_target"]["difference_kcal"] == 300
        and g["G.intake_vs_target"]["difference_pct"] == 15
    )
    assert build(goal_rows(kcal=1700.0), LAST, "week")["goals"]["G.intake_vs_target"]["relation"] == "under"
    at = build(goal_rows(kcal=2040.0), LAST, "week")["goals"]["G.intake_vs_target"]
    assert at["relation"] == "at" and at["at_means_within_pct"] == core.INTAKE_AT_TARGET_PCT
    share = g["G.protein_floor_share"]
    assert (share["protein_floor_g"], share["kcal_per_g_protein"], share["protein_floor_kcal"]) == (150, 4.0, 600)
    assert share["share_of_target_pct"] == 30 and share["share_of_mean_intake_pct"] == 26 and share["mean_intake_kcal"] == 2300
    joint = g["G.floor_and_target"]
    assert (joint["protein_floor_kcal"], joint["floor_share_of_target_pct"], joint["floor_share_of_mean_intake_pct"]) == (600, 30, 26)
    assert joint["fits_within_target"] is True and joint["advisory_reference_pct"] == core.PROTEIN_SHARE_ADVISORY_REFERENCE_PCT == 35.0
    assert joint["at_target_vs_advisory_reference"] == "at or below the advisory reference of 35%"
    # above the advisory reference is a comparison, never infeasibility and never a health statement
    hard = build(goal_rows(floor=200.0), LAST, "week")["goals"]["G.floor_and_target"]
    assert hard["floor_share_of_target_pct"] == 40 and hard["fits_within_target"] is True
    assert hard["at_target_vs_advisory_reference"] == "above the advisory reference of 35%"
    words = json.dumps(hard).lower()
    assert not [w for w in ("cannot", "satisf", "would_meet", "risk", "unsafe", "kidney", "medical") if w in words]
    over = build(goal_rows(floor=600.0), LAST, "week")["goals"]["G.floor_and_target"]
    assert over["floor_share_of_target_pct"] == 120 and over["fits_within_target"] is False  # the floor alone exceeds the target
    moved = ep.build_package(inputs_for(goal_rows(floor=200.0), protein_share_advisory_pct=45.0), "week", as_of_for(LAST))
    assert moved["goals"]["G.floor_and_target"]["at_target_vs_advisory_reference"] == "at or below the advisory reference of 45%"
    for item in g.values():
        assert item["state"] == "no_meaningful_change" and item["privacy"] == "owner_only" and item["window"] and item["confidence"]


def test_the_loss_the_target_would_imply_sits_on_the_energy_cross_check_beside_the_observed_loss():
    eb = build(goal_rows(), LAST, "week")["conflicts"]["K.energy_balance"]
    assert eb["kcal_target"] == 2000 and eb["watch_expenditure_kcal"] == 2800
    assert eb["loss_at_target_vs_watch_expenditure_lb_wk"] == 1.6  # (2800 - 2000) * 7 / 3500
    implied = eb["scale_implied_expenditure_kcal"]
    assert eb["loss_at_target_vs_scale_implied_expenditure_lb_wk"] == round((implied - 2000) * 7 / 3500, 1)
    assert "loss_on_the_scale_lb_wk" in eb and "G.loss_implied" not in str(build(goal_rows(), LAST, "week")["goals"])


def test_a_goal_fact_without_its_inputs_is_insufficient_with_the_reason():
    thin = goal_rows()
    week = {LAST - dt.timedelta(days=i) for i in range(4)}
    thin["macrofactor"] = [r for r in thin["macrofactor"] if dt.date.fromisoformat(r["sk"][5:]) not in week]
    g = build(thin, LAST, "week")["goals"]
    assert (
        g["G.intake_vs_target"]["state"] == "insufficient_evidence"
        and "3 complete food day(s) of 7 in the target's effective period" in g["G.intake_vs_target"]["why"]
    )
    assert "mean_intake_kcal" not in g["G.intake_vs_target"]
    assert g["G.calorie_target"]["comparison_reliable"] is False and "not evidence of what was eaten" in g["G.calorie_target"]["limitation"]
    assert g["G.protein_floor_share"]["share_of_target_pct"] == 30 and g["G.protein_floor_share"]["share_of_mean_intake_pct"] is None
    assert g["G.floor_and_target"]["state"] == "no_meaningful_change"  # needs no food day: two recorded figures
    none = goal_rows()
    none["nutrition_titration"] = []
    n = build(none, LAST, "week")
    for gid in ("G.calorie_target", "G.intake_vs_target", "G.floor_and_target"):
        assert n["goals"][gid]["state"] == "insufficient_evidence" and n["goals"][gid]["why"], gid
    assert "kcal_target" not in n["conflicts"]["K.energy_balance"]
    assert cc.check_claims(n, [{"cites": ["G.intake_vs_target"]}])["failures"][0]["code"] == "cites_insufficient"


def test_goal_items_are_private_citable_and_carry_no_band_figure():
    pkg = build(goal_rows(), LAST, "week")
    assert not [i for i in ep.public_eligible_items(pkg) if i.startswith("G.")]
    assert cc.check_claims(pkg, [{"cites": ["G.protein_floor_share", "G.floor_and_target"], "numbers": [600, 30, 35]}])["ok"]
    assert not cc.check_claims(pkg, [{"cites": ["G.protein_floor_share"], "numbers": [52]}])["ok"]  # arithmetic the package did not do
    raw = ep.package_bytes(pkg).decode()
    assert "1.0125" not in raw and "2.0375" not in raw


# ── the nutrition day-state seam (#6406) ─────────────────────────────────────────────────────────
def test_food_days_follow_the_shared_rule_and_pick_up_its_stricter_form_when_present(rows, monkeypatch):
    row_for(rows, "macrofactor", LAST)[nutrition_logging.PARTIAL_AT_EXPORT_FIELD] = True
    row_for(rows, "macrofactor", LAST - dt.timedelta(days=1)).update(entries_count=0, food_log=[])
    pkg = build(rows, LAST)
    assert pkg["domains"]["D.nutrition"]["food_day_state"] == "partial"
    assert pkg["streaks"]["S.intake_14d"]["food_days"] == {"complete": 12, "partial": 1, "missing": 1}
    calls = []

    def stricter(rec, day=None, last_arrival_day=None):
        calls.append((day, last_arrival_day))
        return "missing"

    monkeypatch.setattr(nutrition_logging, "day_state", stricter, raising=False)
    monkeypatch.setattr(nutrition_logging, "min_complete_days", lambda n=7: 6, raising=False)
    strict = build(rows, LAST)
    assert strict["streaks"]["S.intake_14d"]["food_days"]["complete"] == 0 and calls and calls[-1][1] is not None
    assert ep.min_complete_food_days(7) == 6


# ── the claim check ──────────────────────────────────────────────────────────────────────────────
def claim_package() -> dict:
    rows, marker = onset_fixture(make_rows())
    for r in rows["macrofactor"]:
        day = dt.date.fromisoformat(r["sk"][5:])
        nxt = next((w for w in rows["withings"] if w["sk"] == f"DATE#{(day + dt.timedelta(days=1)).isoformat()}"), None)
        if nxt:
            nxt["weight_lbs"] += (r["total_calories_kcal"] - 2100) / 150.0
    return build(rows, ONSET + dt.timedelta(days=3), markers=marker)


def test_supported_claims_pass_and_each_unsupported_kind_is_named():
    pkg = claim_package()
    rel = pkg["relationships"]["rows"]["R.kcal_dW1"]
    sleep = pkg["domains"]["D.sleep"]
    good = [
        {"cites": ["R.kcal_dW1"], "numbers": [rel["rho"], rel["n"]], "direction": {"R.kcal_dW1": "positive"}},
        {"cites": ["D.sleep"], "numbers": [sleep["v"], sleep["med28"]]},
    ]
    assert cc.check_claims(pkg, good) == {"ok": True, "failures": [], "checked": 2}
    undirected = next(k for k, r in pkg["relationships"]["rows"].items() if r["sign"] == 0)
    cases = {
        "unknown_id": {"cites": ["D.glucose"]},
        "number_not_in_package": {"cites": ["D.sleep"], "numbers": [sleep["v"] + 1.7]},
        "cites_excluded": {"cites": ["D.recovery"], "numbers": [pkg["domains"]["D.recovery"]["v"]]},
        "direction_mismatch": {"cites": ["R.kcal_dW1"], "direction": {"R.kcal_dW1": "negative"}},
        "direction_unsupported": {"cites": [undirected], "direction": {undirected: "positive"}},
        "causal_language": {"cites": ["R.kcal_dW1"], "causal": True},
    }
    for code, claim in cases.items():
        out = cc.check_claims(pkg, [claim])
        assert not out["ok"] and code in {f["code"] for f in out["failures"]}, code
    assert not cc.check_claims(pkg, [], says_nothing_material=True)["ok"]
    assert cc.check_claims(pkg, [], material=pkg["verdict"]["material"])["ok"]
    assert cc.check_claims(pkg, [{"numbers": [987654.3]}])["failures"][0]["code"] == "number_not_in_package"


def test_a_weak_or_insufficient_item_cannot_carry_a_claim():
    pkg = claim_package()
    forged = json.loads(ep.package_bytes(pkg))
    forged["relationships"]["rows"]["R.kcal_dW1"]["status"] = "weak_uncorrected"
    assert cc.check_claims(forged, [{"cites": ["R.kcal_dW1"]}])["failures"][0]["code"] == "cites_weak"
    assert cc.check_claims(forged, [{"cites": ["R.kcal_dW1"], "hedged": True}])["ok"]
    rows = make_rows()
    rows["macrofactor"] = [r for r in rows["macrofactor"] if r["sk"] != f"DATE#{LAST.isoformat()}"]
    out = cc.check_claims(build(rows, LAST), [{"cites": ["D.nutrition"]}])
    assert out["failures"][0]["code"] == "cites_insufficient"


def test_numbers_are_read_from_prose_and_matched_at_the_precision_stated():
    assert cc.numbers_in("lost 3.7 lb over 28 days, n 1,204, change −0.5") == [3.7, 28.0, 1204.0, -0.5]
    pkg = claim_package()
    v = pkg["domains"]["D.sleep"]["v"]
    assert cc.check_claims(pkg, [{"cites": ["D.sleep"], "numbers": [round(v)]}])["ok"]  # stated to the whole hour


# ── the entry point and the read layer (no AWS) ──────────────────────────────────────────────────
def test_build_evidence_never_reads_the_clock_and_takes_its_rows_from_the_reader(rows):
    with pytest.raises(ValueError, match="as_of is required"):
        ep.build_evidence("day")
    with pytest.raises(ValueError, match="timezone-aware"):
        ep.build_evidence("day", dt.datetime(2031, 5, 1, 10, 0), inputs=inputs_for(rows))
    with pytest.raises(ValueError, match="scope"):
        ep.build_evidence("month", as_of_for(LAST), inputs=inputs_for(rows))
    seen = []

    def reader(at):
        seen.append(at)
        return inputs_for(rows)

    pkg = ep.build_evidence("week", as_of_for(LAST).isoformat(), reader=reader)
    assert seen == [as_of_for(LAST)] and pkg["scope"] == "week" and pkg["as_of"].endswith("10:00 Pacific")
    assert pkg["period"] == {
        "start": (LAST - dt.timedelta(days=6)).isoformat(),
        "end": LAST.isoformat(),
        "send_day": (LAST + dt.timedelta(days=1)).isoformat(),
        "week_no": 11,
    }


class FakeTable:
    def __init__(self):
        self.calls = []

    def query(self, **kw):
        self.calls.append(kw)
        first = "ExclusiveStartKey" not in kw
        out = {"Items": [{"sk": "DATE#2031-03-02", "steps": Decimal("9000"), "weight_lbs": Decimal("250.5")}]}
        if first and len(self.calls) == 1:
            out["LastEvaluatedKey"] = {"sk": "x"}
        return out


def test_the_read_layer_only_queries_and_returns_plain_rows():
    table = FakeTable()
    inputs = er.read_inputs(as_of_for(LAST), table)
    assert set(inputs.rows) == set(ep.SOURCES) and len(table.calls) == len(ep.SOURCES) + 1  # one paginated
    assert inputs.rows["whoop"][0] == {"sk": "DATE#2031-03-02", "steps": 9000, "weight_lbs": 250.5} and len(inputs.rows["whoop"]) == 2
    assert not [m for m in dir(table) if m.startswith(("put", "update", "delete"))]
