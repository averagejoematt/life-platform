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

#6401: it is also THE definition of a complete, a partially imported and a missing nutrition day (`day_state`,
below) — the one rule every reader of food days uses.

Pure: no AWS, no clock. The caller supplies the rows (a macrofactor DATE# window) and
the Pacific "today"; the window rule is `window_start` below.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from common.pacific_time import pacific_date_of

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
FOOD_SOURCE = "macrofactor"
#: The stored attributes the complete-day rule reads. A PROJECTED read of food rows must carry all of them, or it
#: cannot see what a whole-row read sees (the public narrow readers project `*RULE_FIELDS`).
RULE_FIELDS = ("entries_count", "food_log", "partial_at_export", "ingested_at", "export_created_at")
#: The UTC stamp of the import that last wrote a diary row (`ingestion.macrofactor_lambda.build_day_items`).
INGESTED_AT_FIELD = "ingested_at"


def imported_before_day_end(rec) -> bool:
    """A diary row whose last import landed on its own Pacific day (#6401): the file cannot have covered the day's
    end. (The writer stores no row for a day after the import, so "on its own day" is the only way a row can be
    written before its day is over; a stamp dated before the day is not a real import and claims nothing.) This is the `partial_at_export` fact read from the row's own stamp, for rows the flag does not
    mark — every diary row written before #5519 (no `export_created_at`), and an export whose filename carried no
    creation stamp. A row with no readable stamp claims nothing.

    Judged on a MacroFactor DIARY row only (`entries_count` present, `source` macrofactor or unstated): every other
    source's row is routinely written on its own day and that says nothing about it."""
    if not isinstance(rec, dict) or "entries_count" not in rec or is_stub(rec):
        return False
    if str(rec.get("source") or FOOD_SOURCE) != FOOD_SOURCE:
        return False
    day = row_date(rec)
    stamp = rec.get(INGESTED_AT_FIELD)
    if not stamp or _day(day) is None:
        return False
    landed = pacific_date_of(str(stamp))
    return landed == day


def is_partial_export(rec) -> bool:
    """A diary row imported while its day was still being logged (#5954, #6401): it holds part of a day, never a
    day's intake. Either the writer said so (`partial_at_export`: the export was created on the row's own day) or
    the row's own import stamp does (`imported_before_day_end`). On 2026-11-13 one such row (one entry, a
    breakfast's worth) was served as the latest complete day."""
    return isinstance(rec, dict) and (bool(rec.get(PARTIAL_AT_EXPORT_FIELD)) or imported_before_day_end(rec))


def is_incomplete(rec) -> bool:
    """A row that is not a whole day's food log: a stub (#5607) or a partial day (#5954, #6401). Judged from the row
    ALONE — the rule needs nothing but the row (see `day_basis`), so a one-row reader and a window reader agree. A
    diary-shaped row with no import stamp is of unknown completeness and is not a whole day's log either (owner
    ruling 2026-11-29, `completeness_unknown`)."""
    return is_stub(rec) or is_partial_export(rec) or completeness_unknown(rec)


def incomplete_in(rows):
    """The predicate for the rows of one window: `judge(rec)` is True for a food row that is not a whole day's log.
    Today it is `is_incomplete`; window readers call this so that, if the rule ever needs the window, they need not
    change. Safe on rows of any source."""
    return is_incomplete


def readable_rows(rows) -> list:
    """`rows` without the food days that yield no reading (`is_incomplete`) — the read for a generic metric series
    that may be handed any source's rows (the grader, the coach engine). Every other source passes through untouched."""
    return [r for r in rows or () if not is_incomplete(r)]


def complete_logs(items) -> list:
    """THE read of a window of FOOD rows (#5607, #5954, #6401): the rows that are a whole day's food log. Every
    count, average and "latest" reads these; stubs and partial days stay in a trend, flagged. It takes only the rows
    and agrees with `day_state(row)` for every row that carries a total, whatever arrival day a caller holds."""
    return [i for i in items or () if not is_incomplete(i) and not completeness_unknown(i, food_row=True)]


def partial_days(items) -> list:
    """The days whose row is a partial day (#5954, #6401), in row order."""
    return [row_date(i) for i in items or () if is_partial_export(i)]


def incomplete_days(items) -> list:
    """The days whose row is not a whole day's log — stubs and partial days — in row order (#5954)."""
    return [row_date(i) for i in items or () if is_incomplete(i)]


# ── #6401: THE definition of a complete, a partially imported and a missing nutrition day ────────────────────────
#
# One definition, read by every consumer that averages, counts or grades food days. Before #6401 the Saturday
# Nutrition Review classified a day three ways (`emails.nutrition_week.day_completeness`, #6245), the public routes
# dropped stubs and flagged partial exports (`complete_logs`, #5607/#5954), most coach inputs dropped stubs only, and
# the Sunday what-changed extractor, the monthly letter and the brief's one-day read counted every stored row. For
# the week 2026-11-22..28 that put "food logged on 7 of 7 days" and a weekly mean (one of the seven rows was a
# two-entry export-day row) beside a review that, a day earlier and before the export arrived, had found no
# complete day.
#
# EVIDENCE (the stored `macrofactor` partition, read 2026-11-29: 235 day rows, 2025-11-24 .. 2026-11-28):
#   * 208 diary rows (`entries_count` > 0) with no partial mark. Among the newest 65 days, whole days include short
#     diaries (a handful of entries) and days well under the usual total, so NEITHER a calorie floor NOR an
#     entry-count floor separates a partial import from a day he ate little, and THIS definition (`day_state`) uses
#     none. The #6430 partial-day rule below (`PARTIAL_DAY_RULE`) is a separate, labelled calorie HEURISTIC layered
#     on top in the plan, coach-packet, fuel-loop and critics reads: there a day is read only when it is complete
#     here AND the heuristic does not flag it, and each exclusion keeps its own label;
#   * 2 diary rows carry `partial_at_export` (the export was created on the row's own day, before noon): one or two
#     entries each — the breakfast of a day still being lived;
#   * 3 diary rows written before #5519 carry no flag but were imported on their own Pacific day
#     (`imported_before_day_end`) — the same event, unmarked;
#   * 25 summary-only rows (`entries_count` 0, `_format: daily_summary`): the vendor's per-day summary with no
#     diary behind it, which on an unlogged day is the app's pre-filled default (#5552);
#   * a day with no row at all: the export covering it has not been uploaded yet (an export is taken every three to
#     seven days, so the newest days of any week are routinely absent), or it has and the day was not logged.
#   A re-export that covers a day replaces its row (PutItem) and drops the partial mark, so a partial day becomes
#   complete by itself the next time he exports. Nothing stored is rewritten by this definition.
#
# LIMITS (stated, not hidden):
#   * A day he genuinely logged in part (skipped logging dinner) and exported the next morning is COMPLETE here: the
#     row cannot say what was eaten but not logged. Every reader keeps saying "logged", never "eaten".
#   * A day exported late in its own evening, after the last meal, is PARTIAL here until the next export replaces
#     it. Completeness is under-claimed on purpose: the cost is a day that waits for the next export.
#   * A summary-only row is MISSING even where the vendor's summary total is a real day's intake: the platform
#     cannot tell that total from the pre-filled default, so it is not read as intake (#5552, #5607).
#   * A food row with no import stamp (no `ingested_at`, no `export_created_at`) is of UNKNOWN completeness (owner
#     ruling 2026-11-29, reversing the earlier default that treated it as complete): it is NOT counted toward the
#     complete-day minimum, any mean or any adherence figure, and is worded "completeness unknown" where shown. Only
#     the writer's explicit flag (`partial_at_export`) or a stamp is "other reliable evidence"; no heuristic (entry
#     count, calorie total — the #6430 rule included, which only ever EXCLUDES a day) promotes it. Every stored row carries `ingested_at` (read 2026-11-29: 0 of 235 without
#     one), so this decides hand-built and legacy rows only.
#   * CONFIRMED vs INFERRED (`day_basis`, below): only export metadata confirms anything. The writer's flag confirms a
#     partial day; an export made after the day ended confirms the export saw the whole day. Everything else is an
#     inference from timing and is worded as "not yet confirmed complete" — never as a fact about his eating.

DAY_COMPLETE = "complete"
#: A diary row that holds part of its day: imported while the day was still being logged (`is_partial_export`) —
#: the writer's flag, or an import stamp on the row's own day, which is what "no export has landed since the day
#: ended" (#6245) looks like on a stored row.
DAY_PARTIAL = "partial"
#: No intake is known for the day: no row, a summary-only or emptied row (`is_stub`), or a row carrying no total.
DAY_MISSING = "missing"
#: A food row with intake on it but no import stamp (`completeness_unknown`): nothing says whether the export saw
#: the whole day. Not counted, not averaged, never a low day; worded "completeness unknown" (owner ruling 2026-11-29).
DAY_UNKNOWN = "unknown"
DAY_STATES = (DAY_COMPLETE, DAY_PARTIAL, DAY_MISSING, DAY_UNKNOWN)

#: The days of a week that must be COMPLETE before a weekly mean, hit rate or week-on-week move is stated: a
#: majority of the week. Below it the unobserved days outnumber the observed ones, and whole days differ enough from
#: one another (EVIDENCE) that the mean of one to three of them says more about WHICH days were exported than about
#: the week. The value is a judgement, not a derivation: no minimum makes a seven-day mean precise. The count is
#: carried beside every figure that IS stated, so a reader can still discount five days against seven.
MIN_COMPLETE_DAYS_OF_7 = 4


def min_complete_days(window_days: int = 7) -> int:
    """The complete days a `window_days` window needs before an average over it is stated: a majority of the
    window (7 -> `MIN_COMPLETE_DAYS_OF_7`, 14 -> 8, 30 -> 16)."""
    return max(1, int(window_days) // 2 + 1)


def _has_intake_total(rec: dict) -> bool:
    """Any stored day total (`total_*`, or the legacy short `calories` / `protein_g`). A projection merged onto a day
    carries `summary_projected_*` only and is not one."""
    return any(_num(v) is not None for k, v in rec.items() if str(k).startswith("total_") or k in ("calories", "protein_g"))


# ── #6401: what a state is KNOWN from — confirmed by export metadata, or inferred ────────────────────────────────
# Owner ruling 2026-11-29: "distinguish confirmed completeness from inferred completeness ... heuristics may identify
# likely incomplete records, but they cannot establish with certainty whether the owner has finished logging ...
# Where explicit completion or export metadata is available, prefer it." MacroFactor exports carry no "I have
# finished logging this day" mark, so the strongest evidence available is WHEN the export was made relative to the day.
#: An export that covers the day arrived after the day ended (the row's import stamp, or its export's creation stamp,
#: falls on a later Pacific day). The export saw the whole day; whether everything eaten was logged is still unknown.
BASIS_COMPLETE_CONFIRMED = "complete_confirmed"
#: A food row with no readable import stamp (a legacy or hand-built row), and no writer flag. Owner ruling 2026-11-29:
#: "Classify food records without an import stamp as unknown completeness. Do not count them towards the minimum
#: complete-day requirement without other reliable evidence." Other reliable evidence is the writer's flag or a stamp
#: only — no heuristic.
BASIS_UNKNOWN = "unknown"
#: The writer marked the row `partial_at_export`: the export was created on the row's own day (export metadata).
BASIS_PARTIAL_CONFIRMED = "partial_confirmed"
#: INFERRED from timing, with no writer mark: the row's last import landed on its own Pacific day, so no export has
#: reached it since the day ended. He may well have finished logging; the platform cannot yet know. This is "not yet confirmed
#: complete" — never "incomplete eating", and never a statement about what he ate.
BASIS_PARTIAL_INFERRED = "partial_inferred"
BASIS_MISSING_NO_ROW = "missing_no_row"
BASIS_MISSING_NO_ENTRIES = "missing_no_entries"

#: How a day that is not counted is NAMED wherever a reader sees it: the state of the LOG, never a behaviour.
BASIS_WORDS = {
    BASIS_PARTIAL_CONFIRMED: "partly imported",
    BASIS_PARTIAL_INFERRED: "not yet confirmed complete",
    BASIS_MISSING_NO_ENTRIES: "no entries",
    BASIS_MISSING_NO_ROW: "no food data",
    BASIS_UNKNOWN: "completeness unknown",
}


def _landed_after(rec: dict, day: str) -> bool:
    """Whether the row's own metadata shows an export made after `day` ended (import stamp or export-created stamp)."""
    landed = pacific_date_of(str(rec.get(INGESTED_AT_FIELD))) if rec.get(INGESTED_AT_FIELD) else None
    created = str(rec.get("export_created_at") or "")[:10]  # Pacific wall time, from the export's filename (#5519)
    return bool((landed and landed > day) or (_day(created) is not None and created > day))


def _has_stamp(rec: dict) -> bool:
    """Whether the row carries a readable import stamp (`ingested_at`) or export-creation stamp (`export_created_at`)."""
    stamp = rec.get(INGESTED_AT_FIELD)
    if stamp and pacific_date_of(str(stamp)):
        return True
    return _day(str(rec.get("export_created_at") or "")[:10]) is not None


def completeness_unknown(rec, food_row: bool = False) -> bool:
    """A food row with intake on it, no `partial_at_export` flag and no readable stamp (#6401, owner ruling 2026-11-29):
    whether it holds the whole day is UNKNOWN, so it is not counted as a complete day anywhere.

    `food_row=True` is for a caller that holds food rows only (`day_basis`, `complete_logs`): any MacroFactor-or-
    unstated row carrying a total is judged. Without it (a generic window that may hold any source's rows, e.g. a
    projected series read) only a row shaped as a diary row (`entries_count` or `food_log` present, or `source`
    macrofactor) is judged, so another source's unstamped row is never dropped."""
    if not isinstance(rec, dict) or not rec or rec.get("tombstone") or is_stub(rec) or rec.get(PARTIAL_AT_EXPORT_FIELD):
        return False
    source = rec.get("source")
    if str(source or FOOD_SOURCE) != FOOD_SOURCE:
        return False
    if not (food_row or source == FOOD_SOURCE or "entries_count" in rec or "food_log" in rec):
        return False
    if not (_has_intake_total(rec) or rec.get("food_log")):
        return False
    return not _has_stamp(rec)


def day_basis(rec, day: Any = None, last_arrival_day: Any = None) -> str:
    """One of the `BASIS_*` values: the state of one day's stored MacroFactor row AND what it is known from.

    Pure over the ROW ALONE. A day "no export has reached since it ended" is read from the row's own import stamp:
    an export that reached it later would have rewritten the row and its stamp, so a diary row still stamped on its
    own Pacific day is exactly that day (`imported_before_day_end`).

    `last_arrival_day` (the Pacific day the newest export landed, `common.food_log_state`) is accepted for callers
    that hold it and is NOT used to classify a row that exists (#6401, 2026-11-29). It used to turn a row partial
    when the newest arrival was not after the day, which no reader without the arrival day could reproduce — and
    which is unsound for the only rows it could decide, rows with no stamp of their own: another row's stamp cannot
    date an import that left none, and a later arrival does not show that the later export's range covered this day.
    The arrival day still decides what a day with NO row is called (pending or not logged), in `food_log_state`.
    """
    if not isinstance(rec, dict) or not rec:
        return BASIS_MISSING_NO_ROW
    if rec.get("tombstone") or is_stub(rec) or (not _has_intake_total(rec) and not rec.get("food_log")):
        return BASIS_MISSING_NO_ENTRIES
    if rec.get(PARTIAL_AT_EXPORT_FIELD):
        return BASIS_PARTIAL_CONFIRMED
    if imported_before_day_end(rec):
        return BASIS_PARTIAL_INFERRED
    if completeness_unknown(rec, food_row=True):
        return BASIS_UNKNOWN
    # A stamp is present and not on the row's own day. One dated BEFORE the day is not a real import (see
    # `imported_before_day_end`) and confirms nothing, so it is unknown too.
    return BASIS_COMPLETE_CONFIRMED if _landed_after(rec, str(day or row_date(rec))[:10]) else BASIS_UNKNOWN


_STATE_OF_BASIS = {
    BASIS_COMPLETE_CONFIRMED: DAY_COMPLETE,
    BASIS_UNKNOWN: DAY_UNKNOWN,
    BASIS_PARTIAL_CONFIRMED: DAY_PARTIAL,
    BASIS_PARTIAL_INFERRED: DAY_PARTIAL,
    BASIS_MISSING_NO_ROW: DAY_MISSING,
    BASIS_MISSING_NO_ENTRIES: DAY_MISSING,
}


def day_state(rec, day: Any = None, last_arrival_day: Any = None) -> str:
    """`DAY_COMPLETE`, `DAY_PARTIAL`, `DAY_MISSING` or `DAY_UNKNOWN` for one day's stored MacroFactor row (None = no row) — the
    include/exclude answer; `day_basis` says what it is known from."""
    return _STATE_OF_BASIS[day_basis(rec, day, last_arrival_day)]


def basis_words(basis: Any) -> str:
    """The reader-facing name of a day that is not counted (`BASIS_WORDS`); "not counted" for anything unnamed."""
    return BASIS_WORDS.get(str(basis), "not counted")


def intake_day(rec):
    """The row when it is a COMPLETE day's food log, else None — the read for every consumer that scores, grades or
    quotes ONE day's intake (the brief's "yesterday", the day grade, the character sheet). A partial, missing or
    unknown-completeness day is absent data to such a reader, never a low day."""
    return rec if day_state(rec) == DAY_COMPLETE else None


def window_record(
    rows: Iterable[dict], days: Optional[Iterable[str]] = None, last_arrival_day: Any = None, window_days: Optional[int] = None
) -> dict:
    """`{complete_days, partial_days, missing_days, unknown_days, window_days, enough, states}` for a window of food days.

    `rows` are the window's stored rows; `days` the calendar days the window covers. Without `days` only the rows'
    own days are classified (a day with no row cannot then be counted missing) and the caller states the window's
    length as `window_days`. `enough` is `complete_days >= min_complete_days(window_days)`.
    """
    by_day = {row_date(r): r for r in rows or () if isinstance(r, dict)}
    span = sorted(set(days)) if days is not None else sorted(by_day)
    bases = {d: day_basis(by_day.get(d), d, last_arrival_day) for d in span}
    states = {d: _STATE_OF_BASIS[b] for d, b in bases.items()}
    count = {s: sum(1 for v in states.values() if v == s) for s in DAY_STATES}
    length = int(window_days) if window_days else (len(span) if days is not None else 7)
    return {
        "complete_days": count[DAY_COMPLETE],
        "partial_days": count[DAY_PARTIAL],
        "missing_days": count[DAY_MISSING],
        "unknown_days": count[DAY_UNKNOWN],
        "window_days": length,
        "enough": count[DAY_COMPLETE] >= min_complete_days(length),
        "states": states,
        "bases": bases,
        "partial_inferred_days": sum(1 for b in bases.values() if b == BASIS_PARTIAL_INFERRED),
    }


def period_fields(daily_rows: Iterable[dict], start_date: Any, end_date: Any) -> dict:
    """The `period` bookkeeping an MCP nutrition view returns beside its averages (#6401): the row count as it always
    was (`days_with_data`), the COMPLETE days the averages cover, the partly imported days by date, and whether the
    complete days are under the window's minimum. `daily_rows` carry `date` and `log_state` (`day_state`)."""
    rows = list(daily_rows or ())
    whole = [r for r in rows if r.get("log_state") == DAY_COMPLETE]
    start, end = _day(start_date), _day(end_date)
    span = (end - start).days + 1 if start and end and end >= start else 7
    return {
        "days_with_data": len(rows),
        "complete_days": len(whole),
        "partial_days": [r.get("date") for r in rows if r.get("log_state") == DAY_PARTIAL],
        "unknown_days": [r.get("date") for r in rows if r.get("log_state") == DAY_UNKNOWN],
        # a mean of four or five days is described as such (owner ruling 2026-11-29): say this beside any average quoted
        "averages_over": f"{len(whole)} complete day{'s' if len(whole) != 1 else ''} of the {span} in the window",
        "averages_basis": (
            "complete days only (health.nutrition_logging.day_state); partial, missing and completeness-unknown rows are listed, "
            "not averaged"
        ),
        "averages_below_minimum": len(whole) < min_complete_days(span),
    }


#: What an MCP row says beside `log_state` when the state is not confirmed by export metadata.
_BASIS_NOTES = {
    BASIS_PARTIAL_INFERRED: "inferred from export timing: not yet confirmed complete. Not a statement about what was eaten",
    BASIS_UNKNOWN: "no import stamp on the row: completeness unknown, not counted as a complete day",
}


def log_fields(rec, day: Any = None, last_arrival_day: Any = None) -> dict:
    """`{log_state, log_state_basis[, log_state_note]}` for one row in an MCP view (#6401): the include/exclude state,
    what it is known from, and — for an inferred or unconfirmed state — the sentence that keeps a reader from stating
    it as a fact about his eating."""
    basis = day_basis(rec, day, last_arrival_day)
    out = {"log_state": _STATE_OF_BASIS[basis], "log_state_basis": basis}
    if basis in _BASIS_NOTES:
        out["log_state_note"] = _BASIS_NOTES[basis]
    return out


def uncounted_words(rec) -> str:
    """How a PRESENT row that a window read did not count is named (#6401): "no entries" for a stub, "partly
    imported" when the writer flagged it, "completeness unknown" for an unstamped row, otherwise "not yet confirmed
    complete" (inferred from export timing)."""
    if is_stub(rec):
        return BASIS_WORDS[BASIS_MISSING_NO_ENTRIES]
    if completeness_unknown(rec, food_row=True):
        return BASIS_WORDS[BASIS_UNKNOWN]
    confirmed = isinstance(rec, dict) and rec.get(PARTIAL_AT_EXPORT_FIELD)
    return BASIS_WORDS[BASIS_PARTIAL_CONFIRMED if confirmed else BASIS_PARTIAL_INFERRED]


# ── #6430: the partial-day rule — a labelled HEURISTIC over his own logged record ──────────────────────────────────
#: A logged day whose calories sit under `fraction_of_median` of his median logged day over the trailing
#: `reference_days` is an unfinished log, not a day eaten: it is left out of every floor count and every average the
#: plan and the critics read, and the output names it. The fraction is derived from his own MacroFactor record
#: (2026-08-20 .. 2026-11-28, read 2026-11-29): each logged day's calories over the trailing median fell into two
#: clusters far apart — the whole days, and the two partial exports in that span (#5954) — and 0.25 sits in the gap.
#: It is not a population number, and it is re-read from his record whenever the rule is revisited.
#: Composed with #6401 (`day_state`): the consumers hand it COMPLETE days only (`complete_logs` / `log_state`), so
#: its median is over whole days and it can only take a complete day OUT; a partial, missing or completeness-unknown
#: day is already excluded under #6401's own wording and is never relabelled by this heuristic.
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
