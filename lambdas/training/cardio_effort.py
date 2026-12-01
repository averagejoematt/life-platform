"""training/cardio_effort.py — THE effort evidence for a served cardio block (owner ruling 5, 2026-11-30, #6477).

WHY THIS EXISTS

Until 2026-11-30 a cardio block's effort was evidenced only by an RPE he logged (the set row or his note): the 2026-11-11
ruling said heart rate is not effort evidence until a baseline exists. Owner ruling 5 (2026-11-30, recorded on epic
#6014) supersedes it: "heart rate over the block plus the machine settings he writes count as effort evidence; a note
RPE is optional and overrides. A fixed-workload 20-min treadmill test every 2–3 weeks builds the baseline."

ONE PREDICATE, TWO READERS (the #5809/#6447 one-rule pattern). `evidence()` is the only place a cardio effort is
judged. The week's conditioning count (`cardio_menu.swap_counts` -> `kind_of_performed` / `swap_state`) and the
session's adherence grade (`health.adherence_calc`) both call it; neither carries a rule of its own.

THE ORDER (owner ruling 5)

  1. duration first: a block shorter than the served minutes is `not_met`, whatever the effort;
  2. a logged RPE (the set row, else his note, `cardio_menu.logged_rpe`) — when present it OVERRIDES everything below;
  3. else heart rate over the block (the ride-scoped WHOOP join, `cardio_hr.ride_hr` — never a whole-session average)
     against the served kind's band (`hr_floor`);
  4. else the machine settings his note writes (level / speed / incline) against the served block's settings — `met`
     when the settings and the duration reach the served dose (`settings_reach`);
  5. no RPE, no heart rate, no settings: `done_effort_not_logged` — never met (it keeps its #5796 name and its own row).

THE HEART-RATE BAND IS A HEURISTIC UNTIL THE BASELINE EXISTS (labelled on every answer: `hr_label`). The charter's menu
names each kind by an RPE band (`cardio_menu.wire_band`). The band in beats is anchored on HIS heart rate at the easy
effort and steps `BPM_PER_RPE_STEP` per RPE point above it:

    floor(kind) = anchor_hr + (block_floor_rpe(kind) - anchor_rpe()) * BPM_PER_RPE_STEP

  * the anchor is per MODALITY (a ride sits well under an incline walk at the same RPE): for a walk, the latest
    fixed-workload treadmill test's minutes-10-to-20 mean (`final_window_hr`) — PERSONALISED once a test is on record
    (`hr_reference` source `baseline`); before it, and always for a ride, the median ride-scoped heart rate of his last
    flat easy blocks on that machine (source `heuristic_recent_easy`, at least `ANCHOR_MIN_WALKS`); with neither there is
    no band and heart rate decides nothing (it falls through to the settings);
  * the RPE the anchor stands for is the fixed test's own logged RPE when he logged one, else the incline walk's band
    midpoint (`anchor_rpe()`);
  * a block's floor is its menu band's floor, held the whole block (tempo); intervals average their hard and easy
    minutes (`interval_set`), hills their climb and their warm-up/descent — a block AVERAGE is what the join measures.

`BPM_PER_RPE_STEP`, `ANCHOR_MIN_WALKS`, `ANCHOR_WALKS` and the settings rule are PLATFORM-CHOSEN (ADR-105), not charter
values and not derived from his variance; they are re-derived once the baseline series is long enough to read.

Pure apart from `load_reference_sessions` (one fail-soft read of the Hevy partition, through `exercise_history`).
"""

from __future__ import annotations

import statistics
from typing import Any, Iterable, Mapping

CARDIO_EFFORT_VERSION = "cardio-effort@1.0.0"

MET, NO_EVIDENCE, NOT_MET = "met", "done_effort_not_logged", "not_met"
SOURCE_RPE, SOURCE_HR, SOURCE_SETTINGS = "rpe", "hr", "settings"

BPM_PER_RPE_STEP = 5
"""PLATFORM-CHOSEN heuristic: beats per RPE point above the easy anchor. Not his variance, not a population norm."""
ANCHOR_MIN_WALKS = 3
ANCHOR_WALKS = 5
ANCHOR_MIN_MINUTES = 15
REFERENCE_LOOKBACK_DAYS = 56
HEURISTIC = "heuristic until the fixed-workload baseline exists"
PERSONALISED = "personalised from the fixed-workload treadmill test"
LABELS = {
    "bpm_per_rpe_step": "platform-chosen",
    "anchor_min_walks": "platform-chosen",
    "anchor_walks": "platform-chosen",
    "settings_rule": "platform-chosen",
}


# ── the band ───────────────────────────────────────────────────────────────────────────
def anchor_rpe() -> float:
    """The RPE the anchor heart rate stands for: the incline walk's band midpoint (the fixed test is his steady walk)."""
    from training import cardio_menu

    lo, hi = cardio_menu.wire_band("incline_treadmill_walk") or (4, 5)
    return (lo + hi) / 2


def block_floor_rpe(kind: str | None) -> float | None:
    """The served kind's floor as a BLOCK AVERAGE (what an average heart rate measures): the menu band's floor held the
    whole block; intervals weight their hard floor and the easy floor by work/easy minutes; hills average the climb's floor
    and the easy floor (up, then down). None when the menu names no band for the kind."""
    from training import cardio_menu

    band = cardio_menu.wire_band(str(kind)) if kind in cardio_menu.KINDS else None
    if not band:
        return None
    easy = (cardio_menu.wire_band("easy") or band)[0]
    if kind == "intervals":
        _, work, rest = cardio_menu.interval_set()
        return (band[0] * work + easy * rest) / (work + rest) if work + rest else float(band[0])
    if kind == "hills":
        return (band[0] + easy) / 2
    return float(band[0])


def hr_floor(kind: str | None, reference: Mapping[str, Any] | None) -> float | None:
    """The block-average heart rate at or above which the served kind is met, or None (no anchor, or no band)."""
    floor = block_floor_rpe(kind)
    if floor is None or not reference or reference.get("anchor_hr") is None:
        return None
    at = reference.get("anchor_rpe")
    return round(float(reference["anchor_hr"]) + (floor - (float(at) if at is not None else anchor_rpe())) * BPM_PER_RPE_STEP, 1)


def is_baseline_test(session: Mapping[str, Any]) -> bool:
    """A performed fixed-workload treadmill test: its note opens with the test line for that test (§3.8)."""
    from training import cardio_baseline

    return cardio_baseline.is_baseline_note(session.get("note"))


EASY_KIND = {"walking": "incline_treadmill_walk", "cycling": "easy"}
"""The modality's own easy kind: heart rate at one effort differs by machine (a ride sits well under an incline walk at the
same RPE), so each modality is anchored on its OWN easy blocks — never a walk's anchor for a ride."""


def _easy_block(s: Mapping[str, Any], modality: str) -> bool:
    from training import cardio_note

    note = str(s.get("note") or "")
    kind = cardio_note.composed_kind(note)
    minutes = float(s.get("duration_sec") or 0) / 60
    return (
        s.get("modality") == modality
        and minutes >= ANCHOR_MIN_MINUTES
        and kind in (None, EASY_KIND[modality])
        and cardio_note.shape_of(note) == "flat"
        and not is_baseline_test(s)
    )


def hr_reference(
    sessions: Iterable[Mapping[str, Any]] | None, as_of: str | None, modality: str | None = "walking"
) -> dict[str, Any] | None:
    """The anchor heart rate the bands step from for one modality, read from cardio-index sessions dated before `as_of`.

    Walking: `baseline` (personalised) — the latest fixed-workload treadmill test with a joined minutes-10-to-20 mean.
    Else, for walking and cycling alike, `heuristic_recent_easy`: the median ride-scoped heart rate of his last
    `ANCHOR_WALKS` flat easy blocks on that modality (at least `ANCHOR_MIN_WALKS`). Else None — no band, heart rate decides
    nothing. Another modality (a rower, an elliptical: no join) is None."""
    if modality not in EASY_KIND:
        return None
    cut = str(as_of or "9999-12-31")[:10]
    rows = [s for s in sessions or [] if str(s.get("date") or "")[:10] < cut]
    tests = sorted(
        (str(s["date"])[:10], float(s["final_window_hr"]), s.get("note")) for s in rows if is_baseline_test(s) and s.get("final_window_hr")
    )
    if tests and modality == "walking":
        from training import cardio_menu

        d, hr, note = tests[-1]
        out = {"anchor_hr": hr, "source": "baseline", "modality": modality, "date": d, "n": len(tests), "label": PERSONALISED}
        # the test's own logged RPE is what its heart rate stands for; unlogged, the incline walk's band midpoint
        return {**out, "anchor_rpe": cardio_menu.logged_rpe(note)}
    easy = sorted(
        (str(s["date"])[:10], float(s["ride_hr"]["avg_hr"]))
        for s in rows
        if isinstance(s.get("ride_hr"), Mapping) and s["ride_hr"].get("avg_hr") is not None and _easy_block(s, modality)
    )[-ANCHOR_WALKS:]
    if len(easy) < ANCHOR_MIN_WALKS:
        return None
    return {
        "anchor_hr": float(statistics.median(hr for _, hr in easy)),
        "source": "heuristic_recent_easy",
        "modality": modality,
        "date": easy[-1][0],
        "n": len(easy),
        "label": HEURISTIC,
    }


# ── the settings ───────────────────────────────────────────────────────────────────────
def _walk_reach(served: Mapping[str, Any], note: str, kind: str) -> tuple[bool, str] | None:
    from training import wrist_clock

    walk = wrist_clock.parse_walk(note, treadmill=True)
    segs = [sg for sg in walk.get("segments") or [] if sg.get("speed_mph") is not None and sg.get("incline_pct") is not None]
    mph, inc = served.get("mph"), served.get("incline_pct")
    if walk["status"] == "none" or not segs or mph is None or inc is None:
        return None
    want = float(served["top"]) if kind == "hills" and served.get("top") is not None else float(inc)
    got_inc = max(sg["incline_pct"] for sg in segs) if kind == "hills" else min(sg["incline_pct"] for sg in segs)
    got_mph = min(sg["speed_mph"] for sg in segs)
    ok = got_inc >= want and got_mph >= float(mph) - 0.05
    return ok, f"his settings {got_mph:g} mph / {got_inc:g}% against the served {float(mph):g} mph / {want:g}%"


def _working_level(note: str, kind: str) -> tuple[float | None, float | None, str]:
    """(the level a steady block is read at, his peak level, the ride's shape) from his own note — one parser
    (`cardio_progression.structured_level`, the #6398/#6391 reader)."""
    from training import cardio_note
    from training.cardio_progression import structured_level

    lvl = structured_level(note)
    shape = cardio_note.shape_of(note)
    if lvl["status"] == "ok":
        return float(lvl["level"]), float(lvl["level"]), shape
    if lvl["status"] == "shaped_session":
        return lvl.get("mean_level"), lvl.get("top_level"), shape
    sh = lvl.get("shape") or {}
    if lvl["status"] == "multi_level_session" and sh:
        steady = sh.get("dominant_level") if sh.get("dominant_level") is not None else statistics.mean(sh["levels"])
        return float(steady), float(sh["max_level"]), shape
    return None, None, shape


def _level_reach(served: Mapping[str, Any], note: str, kind: str) -> tuple[bool, str] | None:
    level = served.get("top") if kind == "hills" and served.get("top") is not None else served.get("level")
    if level is None:
        return None
    steady, peak, shape = _working_level(note, kind)
    if steady is None:
        return None
    if kind == "intervals":
        ok = shape == "intervals" and peak is not None and peak >= float(level)
        return ok, f"his {shape} ride peaking at L{peak:g} against the served hard L{level}"
    if kind == "hills":
        ok = peak is not None and peak >= float(level)
        return ok, f"his ride peaking at L{peak:g} against the served top L{level}"
    return steady >= float(level), f"his ride at L{steady:g} against the served L{level}"


def settings_reach(
    served_settings: Mapping[str, Any] | None, note: str | None, machine_key: str | None, kind: str | None
) -> tuple[bool, str] | None:
    """(reached, why) when his note writes settings comparable with the served block's, else None. Only on the machine
    the block was served on (a swap's settings are another machine's dial: never compared)."""
    from training import cardio_menu

    if not served_settings or not note or not kind:
        return None
    if machine_key == cardio_menu.TREADMILL:
        return _walk_reach(served_settings, str(note), str(kind))
    return _level_reach(served_settings, str(note), str(kind))


# ── THE predicate ──────────────────────────────────────────────────────────────────────
def _rpe_arm(rpe: float | None, kind: str | None) -> tuple[str, str] | None:
    from training import cardio_menu

    if rpe is None:
        return None
    band = cardio_menu.wire_band(str(kind)) if kind in cardio_menu.KINDS else None
    if band is None:
        return NOT_MET, f"the served block names no kind with an RPE band ({kind!r})"
    if rpe < band[0]:
        return NOT_MET, f"logged RPE {rpe:g} is under the served {kind} band's floor {band[0]}"
    return MET, f"logged RPE {rpe:g} meets the served {kind} band (floor {band[0]})"


def _hr_arm(hr: Mapping[str, Any] | None, kind: str | None, reference: Mapping[str, Any] | None) -> tuple[str, str, float] | None:
    """(state, why, floor) from the block's ride-scoped heart rate, or None when it cannot decide (no ride-scoped join,
    no anchor, no band)."""
    avg = (hr or {}).get("avg_hr")
    if avg is None or (hr or {}).get("scope") not in (None, "ride"):
        return None
    floor = hr_floor(kind, reference)
    if floor is None:
        return None
    label = (reference or {}).get("label") or HEURISTIC
    if float(avg) < floor:
        return NOT_MET, f"heart rate over the block is under the served {kind} band ({label})", floor
    return MET, f"heart rate over the block reaches the served {kind} band ({label})", floor


def _settings_arm(
    served_settings: Mapping[str, Any] | None, note: str | None, machine_key: str | None, kind: str | None
) -> tuple[str, str] | None:
    reach = settings_reach(served_settings, note, machine_key, kind)
    if reach is None:
        return None
    ok, why = reach
    return (MET, f"{why}: the served dose reached") if ok else (NOT_MET, f"{why}: under the served dose")


def evidence(
    served_kind: str | None,
    *,
    note: str | None = None,
    set_rpe: float | None = None,
    hr: Mapping[str, Any] | None = None,
    reference: Mapping[str, Any] | None = None,
    performed_minutes: int | None = None,
    served_minutes: int | None = None,
    served_settings: Mapping[str, Any] | None = None,
    machine_key: str | None = None,
) -> dict[str, Any]:
    """THE effort evidence for one performed cardio block against the kind it was served (owner ruling 5).

    `{state, counts, source, logged_rpe, rpe_source, rpe_floor, hr_avg, hr_floor, hr_label, hr_reference, reason}`.
    `state` is `met`, `not_met` or `done_effort_not_logged` (no evidence of any kind); `counts` is True only on `met`.
    `hr` is the block's ride-scoped join (`cardio_hr.ride_hr`: `avg_hr`, `scope`), `reference` the anchor
    (`hr_reference`), `served_settings` the served block's line-1 facts (`cardio_note.read_line1`) when he did it on the
    machine it was served on. A reader with no served minutes reads the duration as complete."""
    from training import cardio_menu

    rpe = float(set_rpe) if set_rpe is not None else cardio_menu.logged_rpe(note)
    band = cardio_menu.wire_band(str(served_kind)) if served_kind in cardio_menu.KINDS else None
    out: dict[str, Any] = {
        "counts": False,
        "source": None,
        "logged_rpe": rpe,
        "rpe_source": "set_row" if set_rpe is not None else ("note" if rpe is not None else None),
        "rpe_floor": band[0] if band else None,
        "hr_avg": (hr or {}).get("avg_hr"),
        "hr_floor": None,
        "hr_label": None,
        "hr_reference": dict(reference) if reference else None,
        "version": CARDIO_EFFORT_VERSION,
    }
    if performed_minutes is not None and served_minutes is not None and performed_minutes < served_minutes:
        return {**out, "state": NOT_MET, "reason": f"{performed_minutes} min is shorter than the served {served_minutes} min"}
    arm = _rpe_arm(rpe, served_kind)
    if arm is not None:
        return {**out, "state": arm[0], "counts": arm[0] == MET, "source": SOURCE_RPE, "reason": arm[1]}
    hr_arm = _hr_arm(hr, served_kind, reference)
    if hr_arm is not None:
        label = (reference or {}).get("label") or HEURISTIC
        return {
            **out,
            "state": hr_arm[0],
            "counts": hr_arm[0] == MET,
            "source": SOURCE_HR,
            "hr_floor": hr_arm[2],
            "hr_label": label,
            "reason": hr_arm[1],
        }
    st = _settings_arm(served_settings, note, machine_key, served_kind)
    if st is not None:
        return {**out, "state": st[0], "counts": st[0] == MET, "source": SOURCE_SETTINGS, "reason": st[1]}
    return {
        **out,
        "state": NO_EVIDENCE,
        "reason": "duration complete, no effort evidence (no RPE, no ride-scoped heart rate, no settings) — never met",
    }


# ── the one read (adherence reads the reference from the same sessions the week's count does) ─────────────────────────
_SESSIONS_CACHE: dict[str, list[dict[str, Any]]] = {}


def load_reference_sessions(today: str | None = None) -> list[dict[str, Any]] | None:
    """Every cardio-index session of the last `REFERENCE_LOOKBACK_DAYS` (`exercise_history.load_history_indexes`, the
    same sessions the week's count reads), once per Pacific day per process. None when the read failed (fail-soft: the
    heart-rate arm then has no anchor and decides nothing)."""
    from common.pacific_time import pacific_today

    key = str(today or pacific_today())[:10]
    if key in _SESSIONS_CACHE:
        return _SESSIONS_CACHE[key]
    try:
        from datetime import date

        from training.exercise_history import load_history_indexes

        cardio = load_history_indexes(lookback_days=REFERENCE_LOOKBACK_DAYS, today=date.fromisoformat(key))[1]
    except Exception:  # noqa: BLE001 — a projection; the heart-rate arm degrades to no anchor
        return None
    out = [s for sessions in cardio.values() for s in sessions or []]
    _SESSIONS_CACHE.clear()
    _SESSIONS_CACHE[key] = out
    return out
