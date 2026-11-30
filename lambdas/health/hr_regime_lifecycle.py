"""hr_regime_lifecycle.py — when a heart-rate regime opens, extends and closes, and the baseline that follows (#6407).

Beside `health.hr_regime` (the registry of dated markers and the rules every heart-rate consumer already reads),
which this module reads and does not change: `is_rebaselining`, `baseline_window` and `baseline_values` behave
exactly as before. Read today only by the evidence package (`intelligence.evidence_package`), which is built dark.

Pure: no I/O, no clock. Every function takes the date it reasons about.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any

from health.hr_regime import HR_REGIME_MARKERS, _d

# ── the regime lifecycle: entry, extension, exit, and the baseline that follows (#6407) ─────────────────────────
#
# Owner ruling 2026-11-29: incompatible regime periods are excluded from a new baseline, under explicit rules, and a
# baseline is never suppressed indefinitely. Where a reliable comparison cannot be made the limitation is stated; it
# is never replaced by a reassuring reading.
#
# THE FIVE RULES
#   1. ENTRY. A regime opens on the date of an opening event: a marker in `HR_REGIME_MARKERS`, or a dated event the
#      caller supplies of a kind in `REGIME_EVENT_KINDS` (a medication start, stop or dose change that the OWNER
#      marked as bearing on heart rate — never inferred from a name). An undated event opens nothing.
#   2. EXTENSION. An opening event dated inside an open regime (entry..exit) joins it and moves the exit to that
#      event's date + its window (`REGIME_WINDOW_DAYS` unless the event carries `rebaseline_days`). The exit never
#      passes entry + `REGIME_MAX_DAYS`: at the cap the regime is `capped`. An event that would have extended it past
#      the cap is recorded on the regime as `events_after_cap` and does NOT open another regime while it falls within
#      one window of the capped exit or of the previous such event. The cap is an operational safeguard (owner ruling
#      2026-11-29), not a physiological one: reaching it never resumes a comparison by itself (rule 5).
#   3. EXIT. The regime ends on its exit date, or on the date the OWNER records it ended (an event or marker of kind
#      `REGIME_END_KIND`; never inferred). The first baseline day is the day after; for a capped regime the owner has
#      not ended, it is `clean_from` — the day after the last opening event's own window, so no opening event's window
#      lies inside the observations a baseline is built from.
#   4. MINIMUM OBSERVATIONS. The new baseline is reliable at `REGIME_MIN_BASELINE_N` observations from that first day.
#   5. IN BETWEEN. Under that count the baseline is `forming` ("n of N observations"). It is
#      `unresolved_owner_review` — insufficient evidence, comparison not resumed, needs the owner's review — when
#      (a) the regime reached the cap and the owner has not recorded its end, until the minimum observations exist
#      clear of every opening event's window; or (b) the count is still under the minimum `REGIME_FORMING_MAX_DAYS`
#      after the first baseline day (a stall). None of these is ever "no change", and none is resolved by the clock.
#
# ADR-105 provenance: `REGIME_WINDOW_DAYS = 14` owner (the marker's own `rebaseline_days`, brief 2026-10-18 §A1);
# `REGIME_MAX_DAYS = 42` hand-set (three windows); `REGIME_MIN_BASELINE_N = 14` hand-set (the evidence package's
# baseline minimum); `REGIME_FORMING_MAX_DAYS = 28` hand-set (twice the minimum, allowing one missed day in two).
REGIME_WINDOW_DAYS = 14
REGIME_MAX_DAYS = 42
REGIME_MIN_BASELINE_N = 14
REGIME_FORMING_MAX_DAYS = 28
REGIME_EVENT_KINDS: tuple[str, ...] = ("medication_start", "medication_stop", "medication_dose_change")
#: The owner's record that a regime has ended (rule 3). Only the owner writes it; nothing here infers it.
REGIME_END_KIND = "hr_regime_ended"

BASELINE_NO_REGIME = "no_regime"
BASELINE_IN_REGIME = "in_regime"
BASELINE_FORMING = "forming"
BASELINE_UNRESOLVED = "unresolved_owner_review"
BASELINE_RELIABLE = "reliable"


def regimes(
    as_of: str,
    markers: Iterable[Mapping[str, Any]] = HR_REGIME_MARKERS,
    events: Iterable[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Every regime opened on or before `as_of`, oldest first (rules 1-3).

    `events` are `{"date", "kind"}` (+ optional `rebaseline_days`); only kinds in `REGIME_EVENT_KINDS` open or
    extend. `REGIME_END_KIND` (in `markers` or `events`) is the owner's record that the regime then open, or a capped
    one not yet resolved, has ended; an end record for a regime already closed by its rules changes nothing. Each
    regime is `{entry, exit, events: [{date, kind}], capped, events_after_cap: [{date, kind}], clean_from,
    ended_by_owner}`.
    """
    day = str(as_of)[:10]
    marks, evs = list(markers), list(events)
    openers = [
        {
            "date": str(e["date"])[:10],
            "kind": str(e.get("kind") or "hr_regime_change"),
            "days": int(e.get("rebaseline_days") or REGIME_WINDOW_DAYS),
        }
        for e in [*marks, *(e for e in evs if e.get("kind") in REGIME_EVENT_KINDS)]
        if e.get("date") and e.get("kind") != REGIME_END_KIND
    ]
    ends = sorted({str(e["date"])[:10] for e in [*marks, *evs] if e.get("date") and e.get("kind") == REGIME_END_KIND})
    steps: list[tuple[str, int, dict[str, Any]]] = sorted(
        [(str(o["date"]), 0, o) for o in openers] + [(d, 1, {}) for d in ends], key=lambda t: (t[0], t[1], str(t[2]))
    )
    out: list[dict[str, Any]] = []
    for when, is_end, ev in steps:
        if when > day:
            break
        cur = out[-1] if out else None
        if is_end:
            if cur is not None and cur["ended_by_owner"] is None and (when <= cur["exit"] or cur["capped"]):
                cur["ended_by_owner"] = when
                cur["exit"] = min(cur["exit"], when)
                cur["clean_from"] = (_d(when) + timedelta(days=1)).isoformat()
            continue
        d = _d(when)
        tag = {"date": when, "kind": ev["kind"]}
        clear = (d + timedelta(days=ev["days"] + 1)).isoformat()
        if cur is not None and cur["ended_by_owner"] is None and when <= cur["exit"]:
            cap = _d(cur["entry"]) + timedelta(days=REGIME_MAX_DAYS)
            want = d + timedelta(days=ev["days"])
            cur["events"].append(tag)
            if want > cap:
                cur["capped"] = True
            cur["exit"] = max(cur["exit"], min(want, cap).isoformat())
            cur["clean_from"] = max(cur["clean_from"], clear)
            continue
        if cur is not None and cur["capped"] and cur["ended_by_owner"] is None:
            last = max([cur["exit"]] + [x["date"] for x in cur["events_after_cap"]])
            if d <= _d(last) + timedelta(days=ev["days"]):
                cur["events_after_cap"].append(tag)  # the chain goes on; the cap holds (rule 2)
                cur["clean_from"] = max(cur["clean_from"], clear)
                continue
        out.append(
            {
                "entry": when,
                "exit": (d + timedelta(days=ev["days"])).isoformat(),
                "events": [tag],
                "capped": False,
                "events_after_cap": [],
                "clean_from": clear,
                "ended_by_owner": None,
            }
        )
    return out


def regime_on(day: str, regime_list: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The regime whose entry..exit (inclusive) contains `day`, else None."""
    d = str(day)[:10]
    return next((r for r in regime_list if r["entry"] <= d <= r["exit"]), None)


def last_regime(day: str, regime_list: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The newest regime entered on or before `day`, else None."""
    d = str(day)[:10]
    entered = [r for r in regime_list if r["entry"] <= d]
    return entered[-1] if entered else None


def baseline_floor(day: str, regime_list: Iterable[Mapping[str, Any]]) -> str | None:
    """The first day a baseline evaluated on `day` may use (rule 3), `clean_from` of the newest regime: the day after its
    exit; for a capped regime, the day after the last opening event's own window; once the owner records the end, the
    day after that record."""
    r = last_regime(day, regime_list)
    return r["clean_from"] if r else None


def baseline_state(day: str, n_observations: int, regime_list: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Where the baseline for `day` stands (rules 3-5): `{state, n, needed, regime_entry, regime_exit, wording}`.

    `n_observations` is the caller's count of usable observations from `baseline_floor` up to (not including) `day`.
    """
    regime_list = list(regime_list)
    r = last_regime(day, regime_list)
    if r is None:
        return {"state": BASELINE_NO_REGIME, "n": int(n_observations), "needed": REGIME_MIN_BASELINE_N}
    out: dict[str, Any] = {
        "n": int(n_observations),
        "needed": REGIME_MIN_BASELINE_N,
        "regime_entry": r["entry"],
        "regime_exit": r["exit"],
        "capped": bool(r["capped"]),
    }
    if r["events_after_cap"]:
        out["spans_later_events"] = len(r["events_after_cap"])
    if r["ended_by_owner"]:
        out["ended_by_owner"] = r["ended_by_owner"]
    d = str(day)[:10]
    n = int(n_observations)
    first = baseline_floor(d, [r]) or r["exit"]
    review = "comparison not resumed; needs your review"
    if regime_on(d, [r]) is not None:
        out.update(
            state=BASELINE_IN_REGIME,
            wording=f"inside the heart-rate regime entered {r['entry']} (through {r['exit']}): not comparable with any baseline",
        )
    elif n >= REGIME_MIN_BASELINE_N and d >= first:
        out.update(state=BASELINE_RELIABLE, wording=f"baseline of {n} observations from {first}, after the regime entered {r['entry']}")
    elif r["capped"] and not r["ended_by_owner"]:
        out.update(
            state=BASELINE_UNRESOLVED,
            cause="cap",
            wording=(
                f"the heart-rate regime entered {r['entry']} reached the {REGIME_MAX_DAYS}-day cap with opening events still "
                f"chaining; {n} of {REGIME_MIN_BASELINE_N} observations clear of them (from {first}); {review}"
            ),
        )
    elif (_d(d) - _d(first)).days >= REGIME_FORMING_MAX_DAYS:
        out.update(
            state=BASELINE_UNRESOLVED,
            cause="stalled",
            wording=(
                f"too few readings since the regime ended {r['exit']}: {n} of {REGIME_MIN_BASELINE_N} observations in "
                f"{(_d(d) - _d(first)).days + 1} days; {review}"
            ),
        )
    else:
        out.update(
            state=BASELINE_FORMING,
            wording=f"new baseline forming after the regime that ended {r['exit']}: {n} of {REGIME_MIN_BASELINE_N} observations; no comparison can be made yet",
        )
    return out
