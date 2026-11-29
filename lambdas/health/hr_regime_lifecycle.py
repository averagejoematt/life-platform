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
#      passes entry + `REGIME_MAX_DAYS`: at the cap the regime closes. An event that would have extended it past the
#      cap is recorded on the regime as `events_after_cap` and does NOT open another regime while it falls within
#      one window of the capped exit or of the previous such event, so a chain of events cannot hold a baseline
#      closed for longer than the cap. A baseline formed across such events says so (`spans_later_events`).
#   3. EXIT. The regime ends on its exit date. The first baseline day is the day after.
#   4. MINIMUM OBSERVATIONS. The new baseline is reliable at `REGIME_MIN_BASELINE_N` observations after the exit.
#   5. IN BETWEEN. Under that count the baseline is `forming` ("n of N observations"); if it is still under it
#      `REGIME_FORMING_MAX_DAYS` after the exit it is `stalled` (too few readings, a data gap rather than the regime).
#      Both are insufficient evidence with that reason. Neither is ever "no change".
#
# ADR-105 provenance: `REGIME_WINDOW_DAYS = 14` owner (the marker's own `rebaseline_days`, brief 2026-10-18 §A1);
# `REGIME_MAX_DAYS = 42` hand-set (three windows); `REGIME_MIN_BASELINE_N = 14` hand-set (the evidence package's
# baseline minimum); `REGIME_FORMING_MAX_DAYS = 28` hand-set (twice the minimum, allowing one missed day in two).
REGIME_WINDOW_DAYS = 14
REGIME_MAX_DAYS = 42
REGIME_MIN_BASELINE_N = 14
REGIME_FORMING_MAX_DAYS = 28
REGIME_EVENT_KINDS: tuple[str, ...] = ("medication_start", "medication_stop", "medication_dose_change")

BASELINE_NO_REGIME = "no_regime"
BASELINE_IN_REGIME = "in_regime"
BASELINE_FORMING = "forming"
BASELINE_STALLED = "stalled"
BASELINE_RELIABLE = "reliable"


def regimes(
    as_of: str,
    markers: Iterable[Mapping[str, Any]] = HR_REGIME_MARKERS,
    events: Iterable[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Every regime opened on or before `as_of`, oldest first (rules 1-3).

    `events` are `{"date", "kind"}` (+ optional `rebaseline_days`); only kinds in `REGIME_EVENT_KINDS` open or
    extend. Each regime is `{entry, exit, events: [{date, kind}], capped, events_after_cap: [{date, kind}]}`.
    """
    day = str(as_of)[:10]
    openers = [
        {
            "date": str(m["date"])[:10],
            "kind": str(m.get("kind") or "hr_regime_change"),
            "days": int(m.get("rebaseline_days") or REGIME_WINDOW_DAYS),
        }
        for m in markers
    ]
    openers += [
        {"date": str(e["date"])[:10], "kind": str(e["kind"]), "days": int(e.get("rebaseline_days") or REGIME_WINDOW_DAYS)}
        for e in events
        if e.get("date") and e.get("kind") in REGIME_EVENT_KINDS
    ]
    out: list[dict[str, Any]] = []
    for ev in sorted((o for o in openers if o["date"] <= day), key=lambda o: (o["date"], o["kind"])):
        d = _d(ev["date"])
        cur = out[-1] if out else None
        tag = {"date": ev["date"], "kind": ev["kind"]}
        if cur is not None and ev["date"] <= cur["exit"]:
            cap = _d(cur["entry"]) + timedelta(days=REGIME_MAX_DAYS)
            want = d + timedelta(days=ev["days"])
            cur["events"].append(tag)
            if want > cap:
                cur["capped"] = True
            cur["exit"] = max(cur["exit"], min(want, cap).isoformat())
            continue
        if cur is not None and cur["capped"]:
            last = max([cur["exit"]] + [x["date"] for x in cur["events_after_cap"]])
            if d <= _d(last) + timedelta(days=ev["days"]):
                cur["events_after_cap"].append(tag)  # the chain goes on; the cap holds (rule 2)
                continue
        out.append(
            {
                "entry": ev["date"],
                "exit": (d + timedelta(days=ev["days"])).isoformat(),
                "events": [tag],
                "capped": False,
                "events_after_cap": [],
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
    """The first day a baseline evaluated on `day` may use: the day after the newest regime's exit (rule 3)."""
    r = last_regime(day, regime_list)
    return (_d(r["exit"]) + timedelta(days=1)).isoformat() if r else None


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
    d = str(day)[:10]
    if regime_on(d, [r]) is not None:
        out.update(
            state=BASELINE_IN_REGIME,
            wording=f"inside the heart-rate regime entered {r['entry']} (through {r['exit']}): not comparable with any baseline",
        )
    elif n_observations >= REGIME_MIN_BASELINE_N:
        out.update(state=BASELINE_RELIABLE, wording=f"baseline of {int(n_observations)} observations since the regime ended {r['exit']}")
    elif (_d(d) - _d(r["exit"])).days > REGIME_FORMING_MAX_DAYS:
        out.update(
            state=BASELINE_STALLED,
            wording=f"too few readings since the regime ended {r['exit']}: {int(n_observations)} of {REGIME_MIN_BASELINE_N} observations in {(_d(d) - _d(r['exit'])).days} days; no comparison can be made",
        )
    else:
        out.update(
            state=BASELINE_FORMING,
            wording=f"new baseline forming after the regime that ended {r['exit']}: {int(n_observations)} of {REGIME_MIN_BASELINE_N} observations; no comparison can be made yet",
        )
    return out
