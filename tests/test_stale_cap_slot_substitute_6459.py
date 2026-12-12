"""tests/test_stale_cap_slot_substitute_6459.py — the joints critic's stale-lift cap counts the substitute logged in the slot (#6459).

THE DEFECT (the 2026-12-12 03:00Z pre-draft, read from the routine store and the Hevy partition; counts only). The engine drafted
the machine lateral raise; stage 2's joints critic read its history alone (`plan_draft_evidence._exposure_history` over the one
template), found it last performed 37 days back, called the session "exposure 1 back after 37 days" and cut it 3 -> 2
(`critics_fatigue.stale_cap`). But the slot had been trained twice that week: he logged the dumbbell lateral raise in it, and the
stored adherence of both sessions links it (`substitutions` / `substituted_by`, #6379/#6402). The session fit already counted
it (`live_load.mark_novelty`: a familiar pattern). The other band member could not take the set, so the side/rear-delt band
ended one under its floor and the draft was refused by its own commit gate (WEEK_COMMITMENT). Owner ruling 2026-12-11, option
(a): the stale-lift check counts a same-purpose substitute logged in the slot.

THE FIX reuses two existing rules and adds no third notion of "same purpose": the adherence link names the substitute and its
slot, and THE equivalence rule (`library_integrity.substitution_problems`, #6019) judges it a stand-in for the drafted lift. Only a capped
lift reads the links. The commit gate, `slot_max_sets` and the band floors are untouched.

Every fixture is SYNTHETIC, shaped like the stored rows (a Hevy workout row with its `adherence` map); no reading of the
owner's data. The template ids are the catalog's own public Hevy ids.
"""

from __future__ import annotations

import os
import pathlib
import sys

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas"), str(REPO / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_critic_cut_keeps_band_6459 as band  # noqa: E402  (the synthetic week the band hold was proven on)
from coach import critics_fatigue  # noqa: E402
from common.pacific_time import shift_day_key  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402
from training.warmup_sets import working_set_count  # noqa: E402

from mcp import plan_draft_evidence  # noqa: E402

CAT = band.CAT  # the catalog the band test reads (`routine_generator._load_json`)
DAY = band.DAY
LAT, REAR, DB_LAT, FACE = band.LAT, band.REAR, "db_lateral_raise", "face_pull"


def _tid(key: str) -> str:
    return str(CAT[key]["hevy_template_id_hint"]).upper()


def _ago(days: int) -> str:
    return shift_day_key(DAY, -days)


def _workout(day: str, slot: str, sub_key: str | None, n: int) -> dict:
    """One stored Hevy workout row, shaped like the partition's: the performed exercise and the adherence computed at ingest,
    whose `substitutions` (and the slot's `substituted_by`) link `sub_key` into `slot` — `sub_key` None: no link."""
    link = (
        {
            "slot": slot,
            "template_id": _tid(sub_key),
            "movement_key": sub_key,
            "basis": {"primary_muscle": "shoulders", "movement_class": "accessory"},
        }
        if sub_key
        else None
    )
    return {
        "pk": "USER#matthew#SOURCE#hevy",
        "sk": f"DATE#{day}#WORKOUT#synthetic-{n}",
        "date": day,
        "exercises": [{"template_id": _tid(sub_key or LAT), "title": "synthetic", "sets": [{"type": "normal", "reps": 12}] * 3}],
        "adherence": {
            "movements": [{"movement_key": slot, "performed_sets": 3, **({"substituted_by": link} if link else {})}],
            "substitutions": [link] if link else [],
        },
    }


def _own(key: str, days_ago: int) -> list[dict]:
    """The drafted lift's own history, as `get_exercise_history` returns it (oldest first): weekly across the read window, the
    last one `days_ago` before the session — a current lift, or one back after a gap of `days_ago`."""
    days = sorted(range(days_ago, plan_draft_evidence.STALE_HISTORY_LOOKBACK_DAYS, 7), reverse=True)
    return [{"date": _ago(d), "exercise_name": CAT[key]["title"], "template_id": _tid(key), "best_weight": 20.0, "sets": []} for d in days]


def _rows(monkeypatch, ir, own_days: dict[str, int], items: list[dict], recent: int = 3) -> list[dict]:
    """`_draft_exercise_rows` over stubbed reads: each lift's own history (`own_days` days back, else `recent`), clean notes,
    and `items` as the 400-day Hevy read — the one memoized read the substitute links come from."""
    from mcp import tools_strength, tools_training_notes

    monkeypatch.setattr(plan_draft_evidence, "_resolver", lambda: (lambda k: k[5:] if k.startswith("tmpl:") else _tid(k)))
    monkeypatch.setattr(plan_draft_evidence, "_core_anchor_identities", lambda: {})
    by_tid = {
        _tid(str(e.movement_key)): str(e.movement_key)
        for e in ir.exercises
        if CAT.get(str(e.movement_key), {}).get("hevy_template_id_hint")
    }
    reads: list[tuple[str, str]] = []

    def history(args):
        key = by_tid.get(str(args["template_id"]).upper())
        return {"sessions": _own(key, own_days.get(key, recent)) if key else []}

    def hevy(start, end):
        reads.append((start, end))
        return list(items), ["experiment"]

    monkeypatch.setattr(tools_strength, "tool_get_exercise_history", history)
    monkeypatch.setattr(tools_strength, "_read_hevy_all_phases", hevy)
    monkeypatch.setattr(
        tools_training_notes,
        "tool_get_exercise_notes",
        lambda a: {"pain_flag_any": False, "pain_dates": [], "timeline": [], "layer_status": "ok"},
    )
    rows = plan_draft_evidence._draft_exercise_rows(ir, DAY)
    window = (_ago(plan_draft_evidence.STALE_HISTORY_LOOKBACK_DAYS), DAY)
    assert set(reads) <= {window}, f"the links come from the SAME 400-day window get_exercise_history reads (memo key): {reads}"
    return rows


def _ir(keys: list[str]) -> RoutineSpec:
    return RoutineSpec(
        routine_id="synthetic-6459",
        target_date=DAY,
        archetype="upper",
        exercises=[ExerciseBlock(movement_key=k, rationale_tag=k, sets=[Set(weight_kg=9.0, reps=12) for _ in range(3)]) for k in keys],
    )


def _row(rows: list[dict], key: str) -> dict:
    return next(r for r in rows if r["movement_key"] == key)


# ── (1) a slot whose substitute was logged inside the window is not capped ─────────────────────────────────────────────
def test_a_lift_whose_slot_was_trained_by_a_linked_substitute_this_week_is_not_capped(monkeypatch):
    ir = _ir([LAT, REAR])
    slot = f"tmpl:{_tid(LAT)}"  # the stored slot key a pushed routine carries (ADR-069), as on the 12-06 and 12-09 rows
    items = [_workout(_ago(6), slot, DB_LAT, 1), _workout(_ago(3), slot, DB_LAT, 2)]
    lat = _row(_rows(monkeypatch, ir, {LAT: 37, REAR: 2}, items), LAT)
    assert critics_fatigue.stale_cap(lat["stale"]) is None, lat["stale"]
    assert (lat["stale"]["exposure"], lat["stale"]["gap_class"]) == (3, "short"), "two substitute exposures since the 31-day gap"
    assert [(s["date"], s["movement_key"]) for s in lat["stale"]["slot_substitutes"]] == [(_ago(6), DB_LAT), (_ago(3), DB_LAT)]
    assert lat["days_since"] == 37, "the lift's own history is unchanged — only the stale-lift exposure counts the slot"


def test_a_slot_stored_under_its_catalog_key_is_matched_the_same_way(monkeypatch):
    ir = _ir([LAT])
    items = [_workout(_ago(5), LAT, DB_LAT, 1), _workout(_ago(2), LAT, DB_LAT, 2)]
    lat = _row(_rows(monkeypatch, ir, {LAT: 37}, items), LAT)
    assert critics_fatigue.stale_cap(lat["stale"]) is None, lat["stale"]


def test_the_joints_critic_then_raises_no_cap_on_the_lift(monkeypatch):
    ir = _ir([LAT])
    slot = f"tmpl:{_tid(LAT)}"
    rows = _rows(monkeypatch, ir, {LAT: 37}, [_workout(_ago(6), slot, DB_LAT, 1), _workout(_ago(3), slot, DB_LAT, 2)])
    from coach import critics

    draft = critics.draft_summary(ir)
    packet = critics.build_joints_packet(
        draft,
        pain_by_idx={},
        days_since_by_idx={r["idx"]: r.get("days_since") for r in rows},
        loaded_lifting_streak=1,
        pain_layer_status="ok",
        stale_by_idx={r["idx"]: r["stale"] for r in rows if r.get("stale")},
        fatigue=None,
    )
    assert not [f for f in packet["flags"] if f.get("field") == "exercises[0].set_count"], packet["flags"]


# ── (2) negative controls: a genuinely unlogged lift is still capped ───────────────────────────────────────────────────
def test_control_a_lift_with_no_logged_substitute_is_still_capped(monkeypatch):
    """The other band member, back after 40 days with nothing linked into its slot, keeps the critic's cap; the lateral raise's
    links never credit it."""
    ir = _ir([LAT, REAR])
    slot = f"tmpl:{_tid(LAT)}"
    rows = _rows(monkeypatch, ir, {LAT: 37, REAR: 40}, [_workout(_ago(6), slot, DB_LAT, 1), _workout(_ago(3), slot, DB_LAT, 2)])
    rear = _row(rows, REAR)
    assert critics_fatigue.stale_cap(rear["stale"]) == 2 and rear["stale"]["exposure"] == 1, rear["stale"]
    assert "slot_substitutes" not in rear["stale"]


def test_control_no_adherence_link_no_credit(monkeypatch):
    """A session in the window with no link (the lift's slot not substituted) credits nothing: the cap stands."""
    ir = _ir([LAT])
    lat = _row(_rows(monkeypatch, ir, {LAT: 37}, [_workout(_ago(3), f"tmpl:{_tid(LAT)}", None, 1)]), LAT)
    assert critics_fatigue.stale_cap(lat["stale"]) == 2, lat["stale"]


def test_control_a_linked_exercise_the_equivalence_rule_rejects_is_not_credited(monkeypatch):
    """Adherence links by muscle and class (a face pull is a shoulders accessory too); THE equivalence rule is what says a
    face pull does not stand in for a lateral raise — so it never resets the lateral raise's re-entry."""
    ir = _ir([LAT])
    slot = f"tmpl:{_tid(LAT)}"
    lat = _row(_rows(monkeypatch, ir, {LAT: 37}, [_workout(_ago(6), slot, FACE, 1), _workout(_ago(3), slot, FACE, 2)]), LAT)
    assert critics_fatigue.stale_cap(lat["stale"]) == 2, lat["stale"]


def test_control_a_substitute_in_another_slot_is_not_credited(monkeypatch):
    ir = _ir([LAT])
    other = f"tmpl:{_tid(REAR)}"
    lat = _row(_rows(monkeypatch, ir, {LAT: 37}, [_workout(_ago(6), other, DB_LAT, 1), _workout(_ago(3), other, DB_LAT, 2)]), LAT)
    assert critics_fatigue.stale_cap(lat["stale"]) == 2, lat["stale"]


def test_a_substitute_before_the_gap_is_an_exposure_but_does_not_end_the_gap(monkeypatch):
    """A substitute logged in the slot 45 days back is the slot's last exposure (the gap is measured from it, not from the lift's
    own 60), but 45 days is still a gap: the lift is back after one and keeps its cap."""
    ir = _ir([LAT])
    slot = f"tmpl:{_tid(LAT)}"
    lat = _row(_rows(monkeypatch, ir, {LAT: 60}, [_workout(_ago(45), slot, DB_LAT, 1)]), LAT)
    assert critics_fatigue.stale_cap(lat["stale"]) == 2 and lat["stale"]["gap_days"] == 45, lat["stale"]


def test_control_a_failed_link_read_leaves_the_cap(monkeypatch):
    """The 400-day read raising is not a clean read: nothing is credited, the cap stands (unjudged is never credited)."""
    from mcp import tools_strength

    ir = _ir([LAT])
    rows = _rows(monkeypatch, ir, {LAT: 37}, [])

    def boom(start, end):
        raise RuntimeError("DDB down")

    monkeypatch.setattr(tools_strength, "_read_hevy_all_phases", boom)
    rows = plan_draft_evidence._draft_exercise_rows(ir, DAY)
    assert critics_fatigue.stale_cap(_row(rows, LAT)["stale"]) == 2


def test_control_the_library_comes_from_the_selection_engines_reader_and_none_credits_nothing(monkeypatch):
    """The Lambda bundle stages no config/: the library is read through `selection_engine.load_library_failsoft` (its S3
    twin), the one sanctioned drafting-path reader (#5769). That reader returning None credits nothing — the cap stands."""
    from training import selection_engine

    monkeypatch.setattr(selection_engine, "load_library_failsoft", lambda: None)
    ir = _ir([LAT])
    slot = f"tmpl:{_tid(LAT)}"
    lat = _row(_rows(monkeypatch, ir, {LAT: 37}, [_workout(_ago(6), slot, DB_LAT, 1), _workout(_ago(3), slot, DB_LAT, 2)]), LAT)
    assert critics_fatigue.stale_cap(lat["stale"]) == 2, lat["stale"]


def test_a_lift_that_is_not_capped_never_reads_the_links(monkeypatch):
    """Only a capped lift reads the adherence links: a current lift's evidence is exactly as before."""
    ir = _ir([LAT])
    reads: list = []
    rows = _rows(monkeypatch, ir, {}, [])
    from mcp import tools_strength

    monkeypatch.setattr(tools_strength, "_read_hevy_all_phases", lambda s, e: reads.append((s, e)) or ([], []))
    rows = plan_draft_evidence._draft_exercise_rows(ir, DAY)
    assert critics_fatigue.stale_cap(_row(rows, LAT)["stale"]) is None and reads == []


# ── (3) the replayed draft: the week check passes, [14] in band ────────────────────────────────────────────────────────
def _band_row(ir: RoutineSpec, routines: list) -> dict:
    from training import week_commitments as wc

    rec = wc.week_record(ir, routines, CAT)
    return next(r for r in rec["rows"] if r["id"] == "side_rear_delt_band")


def test_the_replayed_engine_draft_keeps_the_lateral_raise_and_commits_with_the_band_at_its_floor(monkeypatch):
    """12-12 replayed on the synthetic week the band hold was proven on (`test_critic_cut_keeps_band_6459`): the week sits
    exactly at the band floor with this upper-heavy draft as the generator left it; the lateral raise is back after 37 days
    on its own template, but its slot was trained twice this week by the linked dumbbell lateral raise; the other band member
    is genuinely back after 40 days, so it cannot carry a set (its own re-entry cap). Stage 2 runs the critics as the pre-draft
    runs them (model paused), over the evidence `_draft_exercise_rows` gathers. On main the critic cut the lateral raise to 2,
    nothing could carry the set and the commit gate refused the week (13 against the floor); fixed, nothing is cut and the
    draft commits unchanged with the band at 14."""
    routines = band._week()
    ir = band._engine_draft(routines)
    before = {e.movement_key: working_set_count(e.sets) for e in ir.exercises}
    slot = f"tmpl:{_tid(LAT)}"
    items = [_workout(_ago(6), slot, DB_LAT, 1), _workout(_ago(3), slot, DB_LAT, 2)]
    rows = _rows(monkeypatch, ir, {LAT: 37, REAR: 40}, items)
    stale = {r["movement_key"]: r["stale"] for r in rows if r.get("stale")}
    assert critics_fatigue.stale_cap(stale[REAR]) == 2, "the other member is still capped: it cannot take a set"
    rec = band._stage2(ir, stale)
    row = _band_row(ir, routines)
    assert band._refusal(ir, routines) is None, f"the week check passes: {row}"
    assert row["detail"].startswith("[14] sets a week") and not row["blocking"], row
    cut = [c for c in rec["changes"] if c.get("field") == f"exercises[{band._idx(ir, LAT)}].set_count"]
    assert not cut, f"no re-entry cut on a slot trained this week: {rec['changes']}"
    assert {e.movement_key: working_set_count(e.sets) for e in ir.exercises} == before, "the engine's draft is unchanged"
