"""#5505 — the session's adherence grade and the week's conditioning count read a cardio machine swap through ONE rule.

Owner rulings: 2026-11-08 on #5505 (a substituted block at the prescribed effort counts) and 2026-11-11 on #5796 (an
unlogged swap never counts as met; the effort is the RPE on the cardio set row, else the "RPE _" line of the cardio note).
Owner ruling 5 (2026-11-30, #6477) superseded "heart rate is not effort evidence": the block's ride-scoped heart rate (the
wearable join, `cardio_hr.ride_hr`) now is — `tests/test_cardio_effort_evidence_6477.py` covers it. A heart rate typed into
the note or carried on the set row is still not that measurement, so the case below stays no evidence. The rule is `cardio_menu.swap_counts`. Its two
readers are `health.adherence_calc` (`as_prescribed_by_kind.cardio`) and `cardio_menu.swap_state` / `kind_of_performed`
(the weekly count). Each case grades ONE synthetic swap session in BOTH readers and asserts they agree. The mutation
(`swap_counts` forced to `not_met`) moves both readers, which shows there is no second copy of the rule.

The regrade backfill's `#5796` step (`scripts/backfill_adherence_regrade_2026_11.py`) is driven on the same session through
`calculate_adherence` only, so nothing here reaches AWS.

Synthetic throughout: a 30-minute tempo served on the bike, done as a 45-minute treadmill block. No reading of his.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest
from health import adherence_calc
from health.adherence_calc import calculate_adherence
from training import cardio_menu
from training.routine_ir import ExerciseBlock, RoutineSpec, Set

SERVED_KIND = "tempo"
SERVED_MINUTES, SWAP_MINUTES = 30, 45
FLOOR = cardio_menu.wire_band(SERVED_KIND)[0]


def _tid(machine: str) -> str:
    return next(t for t, k in cardio_menu.machine_template_ids(adherence_calc._load_catalog()).items() if k == machine)


def _ir() -> RoutineSpec:
    return RoutineSpec(
        routine_id="r-5505-synthetic",
        target_date="2026-11-05",
        archetype="upper",
        exercises=[
            ExerciseBlock(
                movement_key="cycling",
                rationale_tag=f"cardio:cycling:menu:{SERVED_KIND}",
                notes="Recumbent · L12 · RPE 6–7 (short phrases)",
                sets=[Set(duration_seconds=SERVED_MINUTES * 60)],
            )
        ],
    )


def _swap(note: str, set_rpe: float | None = None, **set_extra) -> dict:
    st = {"type": "normal", "duration_seconds": SWAP_MINUTES * 60, "rpe": set_rpe, **set_extra}
    return {"exercises": [{"exercise_template_id": _tid("treadmill"), "title": "Treadmill", "notes": note, "sets": [st]}]}


def _adherence(performed: dict) -> dict:
    return calculate_adherence(_ir(), performed)["as_prescribed_by_kind"]["cardio"]


def _menu(note: str, set_rpe: float | None = None) -> tuple[str | None, bool]:
    """The weekly count's reading of the same session: its swap state, and whether it counts as the served hard kind."""
    session = {"date": "2026-11-05", "note": note, "set_rpe": set_rpe, "duration_sec": SWAP_MINUTES * 60, "served_swap_kind": SERVED_KIND}
    counted = cardio_menu.kind_of_performed("treadmill", note, swap_kind=SERVED_KIND, set_rpe=set_rpe) == SERVED_KIND
    return cardio_menu.swap_state("treadmill", session), counted


# name: (note, set-row RPE, extra set fields, adherence verdict, the rule's state, counted by the weekly count)
CASES = {
    "met on the note's RPE": (f"RPE {FLOOR}", None, {}, "yes", cardio_menu.SWAP_MET, True),
    "met on the set row's RPE": ("", float(FLOOR), {}, "yes", cardio_menu.SWAP_MET, True),
    "unlogged": ("3.1 mph / 5 incline", None, {}, cardio_menu.SWAP_EFFORT_NOT_LOGGED, cardio_menu.SWAP_EFFORT_NOT_LOGGED, False),
    "the unfilled prompt": ("RPE _", None, {}, cardio_menu.SWAP_EFFORT_NOT_LOGGED, cardio_menu.SWAP_EFFORT_NOT_LOGGED, False),
    # heart rate in the note AND on the set row: neither is the block's measured (ride-scoped) heart rate (#6477)
    "heart rate only": (
        "avg HR 150 bpm, zone 4",
        None,
        {"avg_heart_rate": 150, "heart_rate": 150},
        cardio_menu.SWAP_EFFORT_NOT_LOGGED,
        cardio_menu.SWAP_EFFORT_NOT_LOGGED,
        False,
    ),
    "logged under the floor": (f"RPE {FLOOR - 1}", None, {}, "no", cardio_menu.SWAP_NOT_MET, False),
}


def test_both_readers_grade_every_swap_the_same_way():
    """A swap counts as met in adherence exactly when the weekly count counts it; the unlogged and heart-rate-only swaps
    count in neither, and adherence reports them as `done_effort_not_logged`, never as `yes`."""
    offenders = []
    for name, (note, set_rpe, extra, verdict, state, counted) in CASES.items():
        c = _adherence(_swap(note, set_rpe, **extra))
        got_state = c["shape"]["treadmill"]["counting"]["state"]
        menu_state, menu_counted = _menu(note, set_rpe)
        if (c["verdict"], got_state, menu_state, menu_counted) != (verdict, state, state, counted):
            offenders.append(f"{name}: adherence {c['verdict']}/{got_state}, menu {menu_state}/{menu_counted}")
        if ("substituted_by" in c) is not counted:
            offenders.append(f"{name}: substituted_by named={'substituted_by' in c}, counted={counted}")
    assert not offenders, offenders


def test_one_predicate_the_mutation_moves_both_readers(monkeypatch):
    """Must-fail control: force the ONE rule to `not_met` and the met swap stops counting in BOTH readers. A second copy
    of the rule in either reader would leave that reader at `yes` / counted."""
    note = f"RPE {FLOOR}"
    assert _adherence(_swap(note))["verdict"] == "yes" and _menu(note) == (cardio_menu.SWAP_MET, True)
    real = cardio_menu.swap_counts

    def never(*a, **k):
        return {**real(*a, **k), "state": cardio_menu.SWAP_NOT_MET, "counts": False}

    monkeypatch.setattr(cardio_menu, "swap_counts", never)
    assert _adherence(_swap(note))["verdict"] == "no"
    assert _menu(note) == (cardio_menu.SWAP_NOT_MET, False)


def test_control_a_block_done_on_the_served_machine_never_reads_the_swap_rule(monkeypatch):
    """Control: the served bike block, ridden on the bike, grades the same with the swap rule broken. A non-swap does not
    pass through `swap_counts`."""
    ride = {
        "exercises": [
            {
                "exercise_template_id": _tid("cycling"),
                "title": "Cycling",
                "notes": f"RPE {FLOOR}",
                "sets": [{"type": "normal", "duration_seconds": SERVED_MINUTES * 60}],
            }
        ]
    }
    before = _adherence(ride)
    monkeypatch.setattr(cardio_menu, "swap_counts", lambda *a, **k: pytest.fail("a non-swap read the swap rule"))
    after = _adherence(ride)
    assert before["verdict"] == after["verdict"] == "yes"
    assert "substituted_by" not in after and "effort_not_logged" not in after


# ── the regrade backfill: the #5796 step is switchable, attributed, and the cardio verdict is compared ──────────────


def _regrade_script():
    path = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "backfill_adherence_regrade_2026_11.py"
    spec = importlib.util.spec_from_file_location("backfill_adherence_regrade_2026_11_5505", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_regrade_attributes_the_swap_regrade_to_the_5796_step_and_compares_the_cardio_verdict():
    script = _regrade_script()
    assert "#5796" in script.STEPS and "cardio_verdict" in script.COMPARED
    k = script.STEPS.index("#5796")  # #6477's step follows it; this fixture carries no heart rate, so it moves nothing
    for note, after in ((f"RPE {FLOOR}", "yes"), ("", cardio_menu.SWAP_EFFORT_NOT_LOGGED)):
        grades = []
        for on in range(len(script.STEPS) + 1):
            with script.fixes(on):
                grades.append({"as_prescribed_by_kind": {"cardio": _adherence(_swap(note))}})
        sums = [script.summary(g) for g in grades]
        assert [s["cardio_verdict"] for s in sums] == ["no"] * (k + 1) + [after] * (len(script.STEPS) - k), note
        assert script.attribute(sums) == ["#5796"], note
    assert adherence_calc._swap_credit.__name__ == "_swap_credit", "the step switch is restored"
    assert adherence_calc._cardio_sets_with_note_rpe.__name__ == "_cardio_sets_with_note_rpe"
