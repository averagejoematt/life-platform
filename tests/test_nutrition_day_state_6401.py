"""#6401 — ONE definition of a complete, a partially imported and a missing nutrition day.

The definition is `health.nutrition_logging.day_state`. These tests pin:

  * each state and its boundary cases (pure, over one stored row);
  * THE DISAGREEMENT the issue was filed on, on synthetic values: for one week of rows the Sunday what-changed
    extractor said "food logged on 7 of 7 days" and stated a weekly mean that averaged a two-entry export-day row in as
    a day, while the Saturday Nutrition Review's rule called that row partial. Both now read one rule and one count;
  * the minimum: under `MIN_COMPLETE_DAYS_OF_7` complete days neither the Sunday email nor the Saturday review states
    a weekly mean, and nothing is compared;
  * confirmed vs inferred (`day_basis`): what a state is known from, and the wording that follows from it;
  * every stated weekly mean says "over N complete days", and a comparison prints only with both weeks' N;
  * the readers that grade ONE day (`intake_day`) and the coach's one window filter.

Every value below is synthetic (round numbers); no row is a real reading.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from coach import coach_input_facts  # noqa: E402
from emails import (  # noqa: E402
    nutrition_week,
    sunday_what_changed,
    weekly_digest_extractors as wde,  # noqa: E402
)
from health import nutrition_logging as nl  # noqa: E402

# ── synthetic rows ────────────────────────────────────────────────────────────────────────────────────────────────

WEEK = [f"2026-11-{d:02d}" for d in range(22, 29)]  # Sun 22 .. Sat 28
EXPORT_DAY = "2026-11-28"
#: 20:54Z on the export day is 12:54 Pacific — the import landed on the export's own day.
IMPORTED = "2026-11-28T20:54:39Z"


def diary(day, kcal=2000.0, protein=150.0, entries=9, imported=IMPORTED, **extra):
    """A MacroFactor diary row as `ingestion.macrofactor_lambda.build_day_items` stores one (synthetic totals)."""
    row = {
        "pk": "USER#matthew#SOURCE#macrofactor",
        "sk": f"DATE#{day}",
        "date": day,
        "source": "macrofactor",
        "entries_count": entries,
        "food_log": [{"food_name": f"synthetic item {i}", "time": "09:00"} for i in range(entries)],
        "total_calories_kcal": kcal,
        "total_protein_g": protein,
        "ingested_at": imported,
    }
    row.update(extra)
    return row


def stub(day):
    """A summary-only row: the vendor's per-day summary with no diary behind it (#5552)."""
    return {
        "sk": f"DATE#{day}",
        "date": day,
        "source": "macrofactor",
        "_format": "daily_summary",
        "entries_count": 0,
        "food_log": [],
        "total_calories_kcal": 80.0,
        "total_protein_g": 15.0,
        "ingested_at": "2026-12-05T05:00:00Z",
    }


def the_week():
    """The issue's week: six whole days and the export's own day, which holds a breakfast (two entries)."""
    rows = {d: diary(d) for d in WEEK[:-1]}
    rows[EXPORT_DAY] = diary(
        EXPORT_DAY, kcal=150.0, protein=10.0, entries=2, partial_at_export=True, export_created_at="2026-11-28T11:46:44"
    )
    return rows


# ── the three states ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_diary_row_imported_after_its_day_ended_is_complete():
    assert nl.day_state(diary("2026-11-24")) == nl.DAY_COMPLETE


def test_the_row_of_the_exports_own_day_is_partial_by_the_writers_flag():
    row = diary("2026-11-28", entries=2, kcal=150.0, partial_at_export=True, imported="2026-11-30T05:00:00Z")
    assert nl.day_state(row) == nl.DAY_PARTIAL  # the flag stands even when the file was uploaded days later


def test_a_diary_row_imported_on_its_own_pacific_day_is_partial_without_the_flag():
    """The rows written before the flag existed: imported the same Pacific day, so the file cannot have covered the
    day's end."""
    assert nl.day_state(diary("2026-06-24", imported="2026-06-24T23:10:00Z")) == nl.DAY_PARTIAL


def test_the_import_day_is_read_on_the_pacific_clock_not_utc():
    # 03:30Z on the 25th is the evening of the 24th in Pacific: still the row's own day -> partial
    assert nl.day_state(diary("2026-06-24", imported="2026-06-25T03:30:00Z")) == nl.DAY_PARTIAL
    # 09:00Z on the 25th is 01:00 or 02:00 Pacific on the 25th: the day had ended -> complete
    assert nl.day_state(diary("2026-06-24", imported="2026-06-25T09:00:00Z")) == nl.DAY_COMPLETE


@pytest.mark.parametrize("rec", [None, {}, "not a row"])
def test_no_row_is_missing(rec):
    assert nl.day_state(rec) == nl.DAY_MISSING


def test_a_summary_only_row_is_missing_whatever_totals_it_carries():
    assert nl.day_state(stub("2026-08-20")) == nl.DAY_MISSING


def test_an_emptied_day_is_missing():
    row = {"sk": "DATE#2026-11-10", "entries_count": 0, "food_log": [], "tombstone": True, "tombstoned_at": "2026-11-12T05:00:00Z"}
    assert nl.day_state(row) == nl.DAY_MISSING


def test_a_row_that_carries_no_total_and_no_entries_is_missing():
    """A projection merged onto a day (`summary_projected_*` only) is not a food log."""
    assert nl.day_state({"sk": "DATE#2026-11-30", "summary_projected_target_calories_kcal": 2100.0}) == nl.DAY_MISSING


def test_a_real_low_day_and_a_short_diary_stay_complete():
    """LIMIT, stated in the module: neither a calorie floor nor an entry floor is part of the rule, because a real
    low day and a real three-entry diary both occur. The rule does not guess from the size of the day."""
    assert nl.day_state(diary("2026-11-19", kcal=1100.0, protein=90.0, entries=3)) == nl.DAY_COMPLETE


def test_a_food_row_with_no_import_stamp_is_of_unknown_completeness():
    """Owner ruling 2026-11-29: "Classify food records without an import stamp as unknown completeness. Do not count
    them towards the minimum complete-day requirement without other reliable evidence." A hand-built or legacy row
    with a total and no stamp is `unknown`, not complete — with or without an entry count."""
    legacy = {"sk": "DATE#2026-01-05", "total_calories_kcal": 1900.0}
    bare_diary = diary("2026-11-24", imported="")
    for row in (legacy, bare_diary):
        assert nl.day_basis(row) == nl.BASIS_UNKNOWN
        assert nl.day_state(row) == nl.DAY_UNKNOWN
        assert nl.intake_day(row) is None
        assert nl.complete_logs([row]) == []
        assert nl.uncounted_words(row) == "completeness unknown"
        assert nl.log_fields(row)["log_state"] == nl.DAY_UNKNOWN
    assert nl.basis_words(nl.BASIS_UNKNOWN) == "completeness unknown"
    # a diary-shaped row is judged by the generic predicate too (the grader, the coach engine, every window judge)
    assert nl.is_incomplete(bare_diary) and nl.readable_rows([bare_diary]) == []
    assert nl.incomplete_in([bare_diary])(bare_diary)


def test_only_the_writers_flag_or_a_stamp_is_other_reliable_evidence():
    """No heuristic promotes an unstamped row: not a full diary, not a usual-sized total. The writer's flag decides
    partial; a stamp (import or export-created) decides the rest as before."""
    big = diary("2026-11-24", imported="", entries=12, kcal=2400.0)
    assert nl.day_state(big) == nl.DAY_UNKNOWN
    flagged = diary("2026-11-24", imported="", partial_at_export=True)
    assert nl.day_basis(flagged) == nl.BASIS_PARTIAL_CONFIRMED
    export_stamped = diary("2026-11-24", imported="", export_created_at="2026-11-26T08:00:00")
    assert nl.day_basis(export_stamped) == nl.BASIS_COMPLETE_CONFIRMED
    unreadable = diary("2026-11-24", imported="not a time")
    assert nl.day_basis(unreadable) == nl.BASIS_UNKNOWN


def test_unknown_days_are_not_counted_toward_the_minimum_or_any_mean():
    """Four stamped whole days and three unstamped ones: the window has four complete days (the minimum is met only by
    the stamped days), the mean is over those four, and the three are named "completeness unknown"."""
    rows = {d: diary(d, kcal=2000.0) for d in WEEK[:4]}
    rows.update({d: diary(d, kcal=1000.0, imported="") for d in WEEK[4:]})
    rec = nl.window_record(list(rows.values()), WEEK)
    assert (rec["complete_days"], rec["unknown_days"], rec["partial_days"], rec["missing_days"]) == (4, 3, 0, 0)
    sunday = wde.ex_macrofactor(rows, {})
    assert (sunday["complete_days"], sunday["unknown_days"], sunday["calories_avg"]) == (4, 3, 2000.0)
    assert "3 completeness unknown" in wde.complete_days_rows(sunday, lambda k, v: f"{k}: {v}\n")
    assert "3 more have completeness unknown" in sunday_what_changed.food_log_note({"macrofactor": sunday})
    # three stamped days and four unstamped: under the minimum, so the weekly mean is withheld
    thin = {d: diary(d) for d in WEEK[:3]}
    thin.update({d: diary(d, imported="") for d in WEEK[3:]})
    assert wde.ex_macrofactor(thin, {})["averages_withheld"] is True
    assert nutrition_week.day_completeness(WEEK[6], thin[WEEK[6]], None) == nutrition_week.DAY_UNKNOWN
    assert nutrition_week.day_state_words({"completeness": "unknown", "completeness_basis": nl.BASIS_UNKNOWN}) == "completeness unknown"


def test_another_sources_unstamped_row_is_never_unknown():
    """The generic predicate judges a diary-shaped food row only: a projected series row of another source, with a
    total-like field and no stamp, passes through."""
    other = {"date": "2026-11-24", "total_minutes": 30.0}
    assert not nl.is_incomplete(other) and nl.readable_rows([other]) == [other]
    assert not nl.is_incomplete({"sk": "DATE#2026-11-24", "source": "habitify", "entries_count": 4, "total_done": 3.0})


def test_another_sources_row_written_on_its_own_day_is_never_called_partial():
    """`is_incomplete` is read by generic series code (the grader, the coach engine) over every source."""
    whoop = {"sk": "DATE#2026-11-24", "source": "whoop", "recovery_score": 61.0, "ingested_at": "2026-11-24T15:00:00Z"}
    assert not nl.is_incomplete(whoop)
    counted = {"sk": "DATE#2026-11-24", "source": "habitify", "entries_count": 4, "ingested_at": "2026-11-24T15:00:00Z"}
    assert not nl.is_incomplete(counted)


def test_the_existing_predicates_are_the_same_rule():
    """`complete_logs` (the public routes' filter since #5607/#5954) is exactly the rows `day_state` calls complete."""
    rows = list(the_week().values()) + [stub("2026-11-29"), diary("2026-06-24", imported="2026-06-24T23:10:00Z")]
    assert nl.complete_logs(rows) == [r for r in rows if nl.day_state(r) == nl.DAY_COMPLETE]
    assert nl.intake_day(rows[0]) is rows[0]
    assert nl.intake_day(the_week()[EXPORT_DAY]) is None and nl.intake_day(stub("2026-11-29")) is None and nl.intake_day(None) is None


def test_the_saturday_reviews_three_words_are_the_shared_states():
    rows = the_week()
    assert nutrition_week.day_completeness("2026-11-24", rows["2026-11-24"], None) == "complete"
    assert nutrition_week.day_completeness(EXPORT_DAY, rows[EXPORT_DAY], None) == "partial"
    assert nutrition_week.day_completeness("2026-11-29", stub("2026-11-29"), None) == "no_entries"  # the review's word for missing


def test_the_window_record_counts_each_state_once():
    rows = list(the_week().values())
    rec = nl.window_record(rows, WEEK)
    assert (rec["complete_days"], rec["partial_days"], rec["missing_days"], rec["window_days"]) == (6, 1, 0, 7)
    assert rec["enough"] is True
    sparse = nl.window_record(rows[:2] + [rows[-1]], WEEK)
    assert (sparse["complete_days"], sparse["partial_days"], sparse["missing_days"]) == (2, 1, 4)
    assert sparse["enough"] is False


def test_the_minimum_is_a_majority_of_the_window():
    assert nl.MIN_COMPLETE_DAYS_OF_7 == nl.min_complete_days(7) == 4
    assert (nl.min_complete_days(14), nl.min_complete_days(30)) == (8, 16)


# ── THE DISAGREEMENT (fails on main: the extractor counted 7 of 7 and averaged the breakfast in) ──────────────────


def _saturday_summary(rows):
    days = [
        {
            "date": d,
            "total_calories": r.get("total_calories_kcal"),
            "total_protein_g": r.get("total_protein_g"),
            "completeness": nutrition_week.day_completeness(d, r, None),
        }
        for d, r in sorted(rows.items())
    ]
    return nutrition_week.compute_weekly_summary(days)


def test_the_sunday_extractor_and_the_saturday_review_count_the_same_week_the_same_way():
    rows = the_week()
    sunday = wde.ex_macrofactor(rows, {})
    saturday = _saturday_summary(rows)

    # one count of complete days, and it is six — the export's own day is not a day of intake
    assert sunday["complete_days"] == saturday["complete_days"] == 6
    assert sunday["partial_days"] == 1
    # one mean, over the six whole days (2000), never (6 x 2000 + 150) / 7
    assert sunday["calories_avg"] == saturday["avg_calories"] == 2000.0
    assert sunday["protein_avg_g"] == saturday["avg_protein_g"] == 150.0
    # the hit rates state the same sample
    assert sunday["calorie_hit_n"] == sunday["protein_hit_n"] == 6

    note = sunday_what_changed.food_log_note({"macrofactor": sunday})
    assert note.startswith("Complete days of food data: 6 of 7.")
    assert "1 more was partly imported; not counted." in note  # the writer flagged it: confirmed by export metadata
    assert "7 of 7" not in note


def test_before_the_export_arrives_neither_email_states_an_intake():
    """Saturday morning's state of the same week: the only stored row is last Saturday's export-day breakfast."""
    rows = {"2026-11-21": diary("2026-11-21", kcal=120.0, protein=12.0, entries=1, partial_at_export=True, imported="2026-11-21T20:54:39Z")}
    sunday, saturday = wde.ex_macrofactor(rows, {}), _saturday_summary(rows)
    assert sunday["complete_days"] == saturday["complete_days"] == 0
    assert sunday["calories_avg"] is None and saturday["avg_calories"] is None
    assert sunday["calorie_hit_rate"] is None and sunday["protein_hit_rate"] is None


# ── the minimum: a mean of one to three days is not the week's intake ─────────────────────────────────────────────


def test_under_the_minimum_the_sunday_email_withholds_the_mean_and_both_say_how_many_days_they_have():
    rows = {d: diary(d) for d in WEEK[:3]}
    sunday, saturday = wde.ex_macrofactor(rows, {}), _saturday_summary(rows)
    assert sunday["complete_days"] == saturday["complete_days"] == 3
    assert sunday["averages_withheld"] is True
    assert sunday["calories_avg"] is None
    assert sunday["protein_hit_rate"] is None and sunday["calorie_hit_rate"] is None

    cmp_ = sunday_what_changed.compare({"macrofactor": sunday}, {"macrofactor": wde.ex_macrofactor(the_week(), {})})
    food = [ln for ln in cmp_["unknown"] if ln.startswith("Food logged")]
    assert food == [
        "Food logged (daily mean): not stated this week "
        "(3 complete days of food data, under the 4 a weekly mean needs) (last week 2,000 kcal over 6 complete days)"
    ]
    assert not any("Food logged" in ln or "Protein logged" in ln for ln in cmp_["changed"] + cmp_["unchanged"])

    # the Saturday review applies the SAME minimum (owner ruling 2026-11-29)
    assert saturday["averages_withheld"] is True and saturday["avg_calories"] is None
    subject = nutrition_week.review_subject({"this_end": "2026-11-28"}, saturday)
    assert subject == "Nutrition Review - 2026-11-28 - 3 complete days of food data so far, no average stated"


def test_at_the_minimum_the_mean_is_stated_with_its_count():
    rows = {d: diary(d) for d in WEEK[:4]}
    sunday, saturday = wde.ex_macrofactor(rows, {}), _saturday_summary(rows)
    assert sunday["averages_withheld"] is False and saturday["averages_withheld"] is False
    assert sunday["calories_avg"] == saturday["avg_calories"] == 2000.0
    assert nutrition_week.review_subject({"this_end": "2026-11-28"}, saturday).endswith("(4 complete days)")


def test_a_week_is_not_compared_with_a_week_that_had_too_few_complete_days():
    this = {"macrofactor": wde.ex_macrofactor(the_week(), {})}
    prior = {"macrofactor": wde.ex_macrofactor({d: diary(d, kcal=1000.0) for d in WEEK[:2]}, {})}
    cmp_ = sunday_what_changed.compare(this, prior)
    assert not any("Food logged" in ln for ln in cmp_["changed"] + cmp_["unchanged"])
    assert any(ln.startswith("Food logged") and "no comparison" in ln and "2 complete days" in ln for ln in cmp_["unknown"])


# ── the coach's window and the one-day readers ────────────────────────────────────────────────────────────────────


def test_the_coach_inputs_one_filter_drops_the_partial_day_as_well_as_the_stub():
    rows = list(the_week().values()) + [stub("2026-11-29")]
    kept = coach_input_facts.logged_rows(rows)
    assert [r["date"] for r in kept] == WEEK[:-1]
    record = coach_input_facts.nutrition_record(rows, "2026-11-29")
    assert record["days_logged"] == 6 and record["latest_log_date"] == "2026-11-27"
    assert record["protein_avg_g"] == 150.0 and record["protein_avg_days"] == 6


def test_the_character_sheet_scores_a_partial_day_as_a_missing_day():
    from health import character_engine

    config = {"pillars": {"nutrition": {"components": {"calorie_adherence": {"weight": 1.0}, "protein_total": {"weight": 1.0}}}}}
    partial = the_week()[EXPORT_DAY]
    _, on_partial = character_engine.compute_nutrition_raw({"date": EXPORT_DAY, "macrofactor": partial}, config)
    _, on_missing = character_engine.compute_nutrition_raw({"date": EXPORT_DAY, "macrofactor": None}, config)
    assert on_partial == on_missing


# ── the training coach's inputs (MCP) ─────────────────────────────────────────────────────────────────────────────


def test_an_mcp_view_period_carries_the_complete_day_count_beside_its_row_count():
    rows = [{"date": d, "log_state": nl.day_state(r)} for d, r in sorted(the_week().items())]
    period = nl.period_fields(rows, WEEK[0], WEEK[-1])
    assert period["days_with_data"] == 7 and period["complete_days"] == 6
    assert period["partial_days"] == [EXPORT_DAY]
    assert period["averages_below_minimum"] is False
    assert nl.period_fields(rows[:2] + rows[-1:], WEEK[0], WEEK[-1])["averages_below_minimum"] is True


def test_the_protein_gate_reads_a_partly_imported_day_as_unmeasured_never_as_a_day_under_the_floor(monkeypatch):
    """`plan_next_session`'s protein count: before #6401 the export day's breakfast (10 g) was a day below the floor."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for name, value in (
        ("S3_BUCKET", "test-bucket"),
        ("TABLE_NAME", "test-table"),
        ("USER_ID", "matthew"),
        ("AWS_DEFAULT_REGION", "us-west-2"),
    ):
        os.environ.setdefault(name, value)  # mcp.core binds these at import; the reads below are patched
    from training import owner_redlines

    from mcp import tools_nutrition, tools_plan

    floor = owner_redlines.REDLINES["protein_floor_g"]["value"]
    breakdown = [{"date": d, "protein_g": floor + 5, "log_state": "complete"} for d in WEEK[:-1]]
    breakdown.append({"date": EXPORT_DAY, "protein_g": 10.0, "log_state": "partial"})
    monkeypatch.setattr(tools_nutrition, "tool_get_nutrition", lambda args: {"daily_breakdown": breakdown})
    monkeypatch.setattr(tools_plan, "pacific_today", lambda: "2026-11-29")
    assert tools_plan._protein_days_7d("2026-11-29") == (0, 6)


# ── confirmed vs inferred (owner ruling 2026-11-29) ───────────────────────────────────────────────────────────────


def test_each_state_says_what_it_is_known_from():
    assert nl.day_basis(diary("2026-11-24")) == nl.BASIS_COMPLETE_CONFIRMED  # imported after the day ended
    assert nl.day_basis(diary("2026-11-24", imported="", export_created_at="2026-11-28T11:46:44")) == nl.BASIS_COMPLETE_CONFIRMED
    assert nl.day_basis(diary("2026-11-24", imported="")) == nl.BASIS_UNKNOWN  # no stamp: completeness unknown, not counted
    assert nl.day_basis({"sk": "DATE#2026-01-05", "total_calories_kcal": 1900.0}) == nl.BASIS_UNKNOWN
    assert nl.day_basis(the_week()[EXPORT_DAY]) == nl.BASIS_PARTIAL_CONFIRMED  # the writer's flag
    assert nl.day_basis(diary("2026-06-24", imported="2026-06-24T23:10:00Z")) == nl.BASIS_PARTIAL_INFERRED  # timing only
    assert nl.day_basis(None) == nl.BASIS_MISSING_NO_ROW and nl.day_basis(stub("2026-08-20")) == nl.BASIS_MISSING_NO_ENTRIES


def test_an_atypical_day_is_never_called_partial_by_its_size():
    """A very small, very short day imported after it ended is COMPLETE and confirmed: only export timing or the
    writer's flag can make a day partial, never how little it holds."""
    assert nl.day_basis(diary("2026-11-19", kcal=400.0, protein=20.0, entries=1)) == nl.BASIS_COMPLETE_CONFIRMED


def test_an_inferred_partial_day_is_worded_as_unconfirmed_never_as_a_fact_about_eating():
    assert nl.basis_words(nl.BASIS_PARTIAL_INFERRED) == "not yet confirmed complete"
    assert nl.basis_words(nl.BASIS_PARTIAL_CONFIRMED) == "partly imported"
    for words in nl.BASIS_WORDS.values():
        assert not any(w in words for w in ("incomplete", "ate", "eating", "missed", "skipped", "under-logged"))
    rows = {d: diary(d) for d in WEEK[:-1]}
    rows[EXPORT_DAY] = diary(EXPORT_DAY, kcal=900.0, entries=4, imported=IMPORTED)  # same-day import, NO writer flag
    week = wde.ex_macrofactor(rows, {})
    assert (week["complete_days"], week["partial_days"], week["partial_inferred_days"]) == (6, 1, 1)
    note = sunday_what_changed.food_log_note({"macrofactor": week})
    assert "1 more is not yet confirmed complete; not counted." in note and "partly imported" not in note
    fields = nl.log_fields(rows[EXPORT_DAY])
    assert fields["log_state"] == "partial" and fields["log_state_basis"] == nl.BASIS_PARTIAL_INFERRED
    assert "Not a statement about what was eaten" in fields["log_state_note"]
    assert "log_state_note" not in nl.log_fields(rows[WEEK[0]])


def test_the_saturday_review_names_a_day_by_its_basis():
    rows = the_week()
    rows["2026-11-27"] = diary("2026-11-27", imported="2026-11-27T22:00:00Z")  # inferred
    days = [
        {
            "date": d,
            "completeness": nutrition_week.day_completeness(d, r, None),
            "completeness_basis": nutrition_week.day_completeness_basis(d, r, None),
        }
        for d, r in sorted(rows.items())
    ]
    assert nutrition_week.day_state_words(days[-1]) == "partly imported"  # the flagged export day
    assert nutrition_week.day_state_words(days[-2]) == "not yet confirmed complete"
    assert nutrition_week.day_state_words({"completeness": "partial"}) == "partly imported"  # a day dict that predates the basis


# ── a stated mean is described as what it is: over N complete days ────────────────────────────────────────────────


def test_a_food_comparison_prints_both_weeks_complete_day_counts():
    this = {"macrofactor": wde.ex_macrofactor({d: diary(d, kcal=2200.0) for d in WEEK[:5]}, {})}
    prior = {"macrofactor": wde.ex_macrofactor(the_week(), {})}
    cmp_ = sunday_what_changed.compare(this, prior)
    assert "Food logged (daily mean): 2,000 kcal over 6 complete days → 2,200 kcal over 5 complete days (+200 kcal)" in cmp_["changed"]
    assert "Protein logged (daily mean): 150 g over 6 complete days → 150 g over 5 complete days (no change)" in cmp_["unchanged"]


def test_a_food_mean_without_a_count_behind_it_is_never_compared():
    """A week block that carries a mean and no `complete_days` (a caller that predates #6401) gets no comparison."""
    this = {"macrofactor": wde.ex_macrofactor(the_week(), {})}
    cmp_ = sunday_what_changed.compare(this, {"macrofactor": {"calories_avg": 1900.0, "protein_avg_g": 140.0}})
    assert not any("logged (daily mean)" in ln for ln in cmp_["changed"] + cmp_["unchanged"])
    assert any(ln.startswith("Food logged (daily mean): 2,000 kcal over 6 complete days this week;") for ln in cmp_["unknown"])


def test_the_saturday_week_line_under_the_minimum_states_no_average():
    from emails import nutrition_review_compact as compact

    days = [{"date": d, "completeness": "complete", "total_calories": 2000.0, "total_protein_g": 150.0} for d in WEEK[:3]]
    summary = nutrition_week.compute_weekly_summary(days)
    line = compact.week_line(days, summary, {"this_start": WEEK[0], "this_end": WEEK[2]}, nutrition_week.DAY_STATE_WORDS)
    assert line.startswith(
        "Only 3 complete days of food data so far this week (Sun Nov 22, Mon Nov 23, Tue Nov 24); a weekly average needs 4"
    )
    assert "kcal" not in line and "protein" not in line
    four = days + [{"date": WEEK[3], "completeness": "complete", "total_calories": 2000.0, "total_protein_g": 150.0}]
    stated = compact.week_line(
        four, nutrition_week.compute_weekly_summary(four), {"this_start": WEEK[0], "this_end": WEEK[3]}, nutrition_week.DAY_STATE_WORDS
    )
    assert stated.startswith("Logged intake over 4 complete days (Sun Nov 22 – Wed Nov 25): 2000 kcal and 150 g protein a day on average.")


def test_an_mcp_period_says_what_its_averages_are_over():
    rows = [{"date": d, **nl.log_fields(r)} for d, r in sorted(the_week().items())]
    assert nl.period_fields(rows, WEEK[0], WEEK[-1])["averages_over"] == "6 complete days of the 7 in the window"


# ── one answer with or without the arrival day (prediction-lane finding, 2026-11-29) ──────────────────────────────


def _unreached_week():
    """Six whole days from an export made on the last day, and that last day's own row — imported on its own Pacific
    day, NOT flagged by the writer. No export has reached it since the day ended: partial, inferred."""
    rows = {d: diary(d) for d in WEEK[:-1]}
    rows[EXPORT_DAY] = diary(EXPORT_DAY, kcal=700.0, protein=40.0, entries=3)
    return rows


def test_a_day_no_later_export_has_reached_is_excluded_by_every_shared_read_without_the_arrival_day():
    """THE FINDING: a reader that passed the newest arrival day to `day_state` and one that used `complete_logs` could
    disagree. They cannot now: the row alone decides, in every read."""
    rows = _unreached_week()
    listed = list(rows.values())
    unreached = rows[EXPORT_DAY]
    assert nl.day_basis(unreached) == nl.BASIS_PARTIAL_INFERRED
    # the same answer whatever arrival day a caller passes, or none
    for arrival in (None, "2026-11-21", EXPORT_DAY, "2026-12-05"):
        assert nl.day_state(unreached, EXPORT_DAY, arrival) == nl.DAY_PARTIAL
        assert all(nl.day_state(rows[d], d, arrival) == nl.DAY_COMPLETE for d in WEEK[:-1])
    # every shared read, given only the rows
    assert [r["date"] for r in nl.complete_logs(listed)] == WEEK[:-1]
    assert [r["date"] for r in nl.readable_rows(listed)] == WEEK[:-1]
    assert nl.incomplete_days(listed) == [EXPORT_DAY] and nl.partial_days(listed) == [EXPORT_DAY]
    assert [nl.incomplete_in(listed)(r) for r in listed] == [False] * 6 + [True]
    assert nl.intake_day(unreached) is None and not nl.is_incomplete(listed[0])
    rec = nl.window_record(listed, WEEK)
    assert (rec["complete_days"], rec["partial_days"], rec["partial_inferred_days"]) == (6, 1, 1)
    # the consumers: the Sunday extractor, the Saturday review, the coach's one filter, the coach engine's series
    sunday = wde.ex_macrofactor(rows, {})
    assert (sunday["complete_days"], sunday["partial_inferred_days"], sunday["calories_avg"]) == (6, 1, 2000.0)
    assert (
        nutrition_week.day_completeness(EXPORT_DAY, unreached, None)
        == nutrition_week.day_completeness(EXPORT_DAY, unreached, EXPORT_DAY)
        == "partial"
    )
    assert [r["date"] for r in coach_input_facts.logged_rows(listed)] == WEEK[:-1]
    from coach import coach_computation_engine

    assert [d for d, _v in coach_computation_engine._extract_metric_series(listed, "total_calories_kcal")] == WEEK[:-1]


def test_the_arrival_day_never_changes_what_a_row_that_exists_is_called():
    """It cannot be reproduced by a reader that does not hold it, and it is unsound for the only rows it could decide
    (rows with no stamp of their own): another row's stamp cannot date an import that left none."""
    stamped, bare = diary("2026-11-24"), diary("2026-11-24", imported="")
    for arrival in (None, "2026-11-01", "2026-11-24", "2026-11-28"):
        assert nl.day_basis(stamped, "2026-11-24", arrival) == nl.BASIS_COMPLETE_CONFIRMED
        assert nl.day_basis(bare, "2026-11-24", arrival) == nl.BASIS_UNKNOWN  # owner ruling 2026-11-29: not counted
    # another source's rows, written on their own day, are never judged
    whoop = [{"sk": f"DATE#{d}", "source": "whoop", "recovery_score": 60.0, "ingested_at": f"{d}T15:00:00Z"} for d in WEEK]
    assert nl.readable_rows(whoop) == whoop
