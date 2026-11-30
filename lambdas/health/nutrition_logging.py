"""nutrition_logging.py — THE nutrition logging record (#4185).

One derivation of "how many days are logged, what was the last one, how far behind is
the log, has it stalled" — read by `/api/nutrition_overview`
(`web.site_api_nutrition.nutrition_overview`) AND by every coach input that talks about
the food log (`coach.coach_input_facts`). Before #4185 the site computed these inline
and the daily nutrition coach was handed no logging record at all: its only notion of
"when was the last log" was its own carried threads and commitments. On 2026-09-25 that
produced "The food log went dark after September 19th … Six days without logs" while
the served record held a row for every day 09-20 → 09-25 (`days_logged 20`,
`lag_days 0`, `stalled false`) — a self-perpetuating premise with no served fact in the
prompt to contradict it.

Pure: no AWS, no clock. The caller supplies the rows (a macrofactor DATE# window) and
the Pacific "today"; the window rule is `window_start` below.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

# The site's own window: `site_api_common._experiment_date(30)` — the INCLUSIVE start of
# a 30-day window ending today, floored at genesis (#2338 convention). `window_start`
# reproduces it for callers outside the web package; a parity test pins the two together.
WINDOW_DAYS = 30

# z for a two-sided 95% interval — the CI a cited protein figure is judged against.
_Z95 = 1.96


def _day(value: Any) -> Optional[date]:
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def window_start(today: str, experiment_start: str, days: int = WINDOW_DAYS) -> str:
    """Inclusive start of the `days`-day window ending `today`, never before genesis and
    never after today (the same rule as `site_api_common._experiment_date`)."""
    t = _day(today)
    if t is None:
        return str(today)[:10]
    raw = (t - timedelta(days=max(days - 1, 0))).isoformat()
    return min(max(raw, str(experiment_start)[:10]), t.isoformat())


def row_date(item: dict) -> str:
    """The row's own day — `date` if present, else the `DATE#` sort key."""
    return str(item.get("date") or str(item.get("sk", "")).replace("DATE#", ""))[:10]


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def protein_of(item: dict) -> Optional[float]:
    """Protein grams by PRESENCE (the `site_api_nutrition._mf(i, "protein_g")` order):
    the legacy short name first, then `total_protein_g`. A logged 0 is a value."""
    for name in ("protein_g", "total_protein_g"):
        v = _num(item.get(name))
        if v is not None:
            return v
    return None


def logging_record(items: Iterable[dict], today: str, stale_hours: Optional[float] = None) -> dict:
    """The record `/api/nutrition_overview.nutrition` serves for days_logged / latest_date
    / today_pending / lag_days / stalled — computed from the window's rows.

    `days_logged` is the row count (the endpoint has always published `len(items)`);
    `latest_date` is the newest row's day; `lag_days` counts whole days from it to
    `today` (1 is the by-design end-of-day upload lag, never a gap); `stalled` grades that
    lag against the macrofactor `stale_hours` facet in `ingestion.source_registry` — the
    one place staleness thresholds live. `stale_hours` may be passed to keep this pure in
    tests; absent, it is read from the registry (fail-soft: stalled stays False).
    """
    rows = sorted((i for i in items or () if isinstance(i, dict)), key=lambda i: str(i.get("sk", "")))
    latest_date = row_date(rows[-1]) if rows else None
    lag_days: Optional[int] = None
    stalled = False
    t, last = _day(today), _day(latest_date)
    if t is not None and last is not None:
        lag_days = max(0, (t - last).days)
        if stale_hours is None:
            try:
                from ingestion.source_registry import DEFAULT_STALE_HOURS, stale_hours_overrides

                stale_hours = stale_hours_overrides().get("macrofactor") or DEFAULT_STALE_HOURS
            except Exception:  # noqa: BLE001 — a registry miss must not invent a stall
                stale_hours = None
        if stale_hours is not None:
            stalled = lag_days * 24 > float(stale_hours)
    return {
        "days_logged": len(rows),
        "latest_date": latest_date,
        "today_pending": bool(latest_date and latest_date < str(today)[:10]),
        "lag_days": lag_days,
        "stalled": stalled,
    }


def protein_series(items: Iterable[dict]) -> list:
    """`[(day, grams)]`, oldest first, for every row that carries a protein figure."""
    rows = sorted((i for i in items or () if isinstance(i, dict)), key=lambda i: str(i.get("sk", "")))
    out = []
    for r in rows:
        g = protein_of(r)
        if g is not None:
            out.append((row_date(r), g))
    return out


def mean_ci(values: list) -> Optional[dict]:
    """`{mean, n, half_width, lo, hi}` — the 95% interval of the mean (normal
    approximation, sample SD). None for an empty set; `half_width` None for n < 2 (a
    single day has no spread to derive a tolerance from — the caller must skip, never
    invent one)."""
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    n = len(vals)
    mean = sum(vals) / n
    half = None
    if n >= 2:
        sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1))
        half = _Z95 * sd / math.sqrt(n)
    return {
        "mean": round(mean, 1),
        "n": n,
        "half_width": round(half, 1) if half is not None else None,
        "lo": round(mean - half, 1) if half is not None else None,
        "hi": round(mean + half, 1) if half is not None else None,
    }


def protein_window(series: list, last_n: Optional[int] = None) -> Optional[dict]:
    """The protein mean + CI over the last `last_n` logged days (all of them when None)."""
    vals = [g for _d, g in series]
    if last_n is not None and last_n > 0:
        vals = vals[-int(last_n) :]
    return mean_ci(vals)


def protein_intake(items: Iterable[dict], today: str, experiment_start: str) -> dict:
    """THE protein-intake average (#4343): the figure `/api/nutrition_overview` serves as
    `avg_protein_g`, with the window and the n that make it a claim.

    Rows outside the `window_start` window (genesis-floored, ending `today`), superseded
    (`tombstone`) rows and incomplete rows (stubs, partial exports — `is_incomplete`, #5954) are dropped, so a producer that fetched a wider range
    cannot publish a different number. `computed_metrics.protein_g_avg` is written from
    this — before #4343 it was a 30-calendar-day mean that crossed the genesis (122.7 g on
    2026-09-27 against the served 153.5 g over 21 logged days), and every coach was told
    the first while the served-fact check measured the second.
    """
    start = window_start(today, experiment_start)
    end = str(today)[:10]
    # #5954: stubs and partial exports are not a day's intake — the producer (computed_metrics) and the route
    # (which already reads `complete_logs`) drop them here, in the one derivation, so the two cannot differ.
    rows = [
        i for i in items or () if isinstance(i, dict) and not i.get("tombstone") and start <= row_date(i) <= end and not is_incomplete(i)
    ]
    win = protein_window(protein_series(rows))
    return {"avg_g": win["mean"] if win else None, "days": win["n"] if win else 0, "window_start": start}


def is_stub(rec) -> bool:
    """A summary-only MacroFactor row (no diary entries): a missing day, never intake. The ONE predicate is the
    grader's (``coach.grading_quality.is_zero_entry_day``, #5552); readers outside ``coach`` reach it here."""
    from coach.grading_quality import is_zero_entry_day  # noqa: PLC0415 — health must not import coach at module load

    return is_zero_entry_day(rec)


#: The diary row of a MacroFactor export's own creation day (#5519): the day was still being logged when the
#: file was made, so the row holds only what was eaten by then. Written by `ingestion.macrofactor_lambda`
#: (`PARTIAL_AT_EXPORT_FIELD`); a later export that covers the day replaces the row and drops the flag.
PARTIAL_AT_EXPORT_FIELD = "partial_at_export"


def is_partial_export(rec) -> bool:
    """A diary row exported while its day was still being logged (#5954): it holds part of a day, never a day's
    intake. On 2026-11-13 one such row (one entry, a breakfast's worth) was served as the latest complete day."""
    return isinstance(rec, dict) and bool(rec.get(PARTIAL_AT_EXPORT_FIELD))


def is_incomplete(rec) -> bool:
    """A row that is not a whole day's food log: a stub (#5607) or a partial export (#5954)."""
    return is_stub(rec) or is_partial_export(rec)


def complete_logs(items) -> list:
    """The rows that are a whole day's food log (#5607, #5954): every count, average and "latest" reads these;
    stubs and partial exports stay in a trend, flagged."""
    return [i for i in items or () if not is_incomplete(i)]


def partial_days(items) -> list:
    """The days whose row is a partial export (#5954), in row order."""
    return [row_date(i) for i in items or () if is_partial_export(i)]


def incomplete_days(items) -> list:
    """The days whose row is not a whole day's log — stubs and partial exports — in row order (#5954)."""
    return [row_date(i) for i in items or () if is_incomplete(i)]


# ── #6430: the partial-day rule — a labelled HEURISTIC over his own logged record ──────────────────────────────────
#: A logged day whose calories sit under `fraction_of_median` of his median logged day over the trailing
#: `reference_days` is an unfinished log, not a day eaten: it is left out of every floor count and every average the
#: plan and the critics read, and the output names it. The fraction is derived from his own MacroFactor record
#: (2026-08-20 .. 2026-11-28, read 2026-11-29): each logged day's calories over the trailing median fell into two
#: clusters far apart — the whole days, and the two partial exports in that span (#5954) — and 0.25 sits in the gap.
#: It is not a population number, and it is re-read from his record whenever the rule is revisited.
PARTIAL_DAY_RULE: dict[str, Any] = {
    "id": "partial_intake_day",
    "kind": "heuristic",
    "fraction_of_median": 0.25,
    "reference_days": 28,
    "min_reference_days": 7,
    "issue": "#6430",
}


def partial_day_label(rule: Optional[dict] = None) -> str:
    r = rule or PARTIAL_DAY_RULE
    return (
        f"heuristic ({r['issue']}): a logged day under {r['fraction_of_median'] * 100:g}% of his median logged calories over "
        f"the trailing {r['reference_days']} days reads as an unfinished log and is left out of the floors and averages — "
        "derived from his own record, not a population number"
    )


def partial_day_threshold(reference_kcal: Iterable[Any]) -> dict:
    """The rule's threshold from the reference window's logged calories (one value per logged day; None/0 = unlogged).

    `evaluated` False below `min_reference_days` logged days: no day is called partial on too thin a record (the
    days are counted as logged, exactly as before #6430, and the output says the rule did not run)."""
    vals = [v for v in (_num(x) for x in reference_kcal or ()) if v is not None and v > 0]
    out = {"evaluated": False, "n_reference": len(vals), "median_kcal": None, "threshold_kcal": None, "rule": partial_day_label()}
    if len(vals) < int(PARTIAL_DAY_RULE["min_reference_days"]):
        return out
    vals.sort()
    mid = len(vals) // 2
    median = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
    return {
        **out,
        "evaluated": True,
        "median_kcal": round(median),
        "threshold_kcal": round(median * PARTIAL_DAY_RULE["fraction_of_median"]),
    }


def is_partial_day(kcal: Any, threshold: Optional[dict]) -> bool:
    """True when a LOGGED day's calories sit under the evaluated threshold; an unlogged day is unmeasured, never partial."""
    k = _num(kcal)
    if not threshold or not threshold.get("evaluated") or k is None:
        return False
    return k < float(threshold["threshold_kcal"])


def partial_intake_days(kcal_by_day: dict, days: Iterable[str], threshold: Optional[dict] = None) -> dict:
    """`{days, threshold...}` — which of `days` the rule marks partial. `kcal_by_day` is the reference window
    (`{day: kcal}`, `reference_days` long, ending the last judged day); the threshold is read from it unless given."""
    th = threshold if threshold is not None else partial_day_threshold(kcal_by_day.values())
    return {**th, "days": [d for d in days if is_partial_day(kcal_by_day.get(d), th)]}


def drop_partial_days(rows: Optional[list], days: Iterable[str]) -> tuple:
    """(the MacroFactor rows less every partial day among `days`, the exclusion) — the rule over the rows' own logged
    calories (`total_calories_kcal`), so the caller fetches the reference window. A dropped day reads as unlogged in
    every series built from the rows: unmeasured, never a floor miss or a low mean. None rows -> (None, None)."""
    if rows is None:
        return None, None
    partial = partial_intake_days({row_date(r): r.get("total_calories_kcal") for r in rows if isinstance(r, dict)}, list(days))
    return [r for r in rows if not (isinstance(r, dict) and row_date(r) in partial["days"])], partial
