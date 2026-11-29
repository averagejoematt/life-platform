"""tests/test_brief_needs_you_6394.py — the compact Morning Brief with what needs the owner (#6394).

What is pinned, by the owner's acceptance (2026-11-29):

  NEEDS YOU       at most three items in the main list, in ONE fixed order; every further item in the "Also open" tail,
                  never dropped; a queue that could not be read is named and the brief does not claim it is empty.
  QUIET           "Nothing needs you today." plus the numbers; no recommendation is invented.
  COUNTED         a standing food-export gap is one counted clause; the day-grade explanation is gone; missing data is
                  never worded as behaviour or as an outcome.
  TREND IN FULL   an open multi-week item is one complete sentence every time (direction, size, since when), with no
                  pointer to an earlier email and no band figure (#5074); the rate is not said twice.
  ANSWER LINK     absent while its intake is off; back, with its token, when the intake is live.
  BUDGET          the word ceiling through content.brief_budget; what yields to it, in order; what never does.
  SWITCH          a new exact word; `compact` byte for byte unchanged (golden); the live value is not written here.
  PRIVACY         no chapter title, no queued-write summary and no habit name reaches the document or a log.

Every fixture is synthetic and wire-shaped. No AWS: the handler runs inside test_daily_brief_behavior's fakes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from decimal import Decimal
from unittest.mock import MagicMock

import test_brief_compact_6240 as t  # the compact brief's own synthetic fixtures and handler harness
from coach import brief_recommendations as rr, pending_writes as pw
from content import brief_budget as bb, brief_compact as bc, brief_hybrid, brief_needs_you as ny, brief_trends as tr
from emails import brief_needs_you_trial as nt, brief_trial as bt

DAY, TODAY, SHORT, SITE, PERSONA = t.DAY, t.TODAY, t.SHORT, t.SITE, t.PERSONA  # data day Sunday 2026-11-08
SATURDAY, SAT_DAY, SAT_SHORT = "2026-11-14", "2026-11-13", "Sat Nov 14"
BAND = {"floor_lb_wk": 1.17, "ceiling_lb_wk": 2.63}  # a synthetic band: its figures must never be printed (#5074)
GOLDEN = os.path.join(os.path.dirname(__file__), "fixtures", "brief_compact_golden_6394.json")

handler_env, table, ses, frozen_clock = t.handler_env, t.table, t.ses, t.frozen_clock  # noqa: F841 — pytest fixtures
_every_day_is_a_narrative_day = t._every_day_is_a_narrative_day  # noqa: F841
env = t.env  # noqa: F841


def _gap_data(days_since_export, **over):
    """A data day whose newest food export landed `days_since_export` days before the brief's morning."""
    last = bt.shift_day_key(TODAY, -days_since_export)
    return t._data(brief_editorial={"nutrition": {"last_arrival_day": last, "last_intake_day": bt.shift_day_key(last, -1)}}, **over)


def _view(items=(), unread=(), data=None, status=None, guidance=(), trends=(), sends=(), alerts=None, prev_weight=(t.WEEK[-2][0], 291.9)):
    data = data or t._quiet_data()
    status = status or t._status(data)
    return nt.view_for(
        data=data,
        status=status,
        guidance_items=list(guidance),
        history={},
        alerts=bc.critical_alerts(data) if alerts is None else alerts,
        items=list(items),
        unread=list(unread),
        previous_weight=prev_weight,
        previous_acwr=1.02,
        site_url=SITE,
        persona=PERSONA,
        trends=list(trends),
        sends=list(sends),
    )


def _render(view, short=SHORT):
    return ny.render_html(view, short), ny.render_text(view, short)


def _codes(view, short=SHORT):
    return sorted({v.code for v in nt.render_checked(view, short, PERSONA)[2]})


def _hard(view, short=SHORT):
    return sorted({v.code for v in nt.render_checked(view, short, PERSONA)[2] if v.hard})


CHAPTER = ny.chapter_item([{"week": 41, "day": "2026-11-05"}], TODAY)
WRITES = ny.pending_writes_item(["2026-11-06", "2026-11-08"], TODAY)
HABITS = ny.habits_item([("2026-11-12", 3), ("2026-11-13", 2)], SATURDAY)


# ══════════════════════════════════════════════════════════════════════════════
# needs you: three in the main list, the rest in the tail, one fixed order
# ══════════════════════════════════════════════════════════════════════════════


def test_four_open_items_are_three_in_the_main_list_and_one_in_the_tail_none_dropped():
    data = _gap_data(5)
    view = _view([HABITS, WRITES, CHAPTER], data=data)  # handed in out of order
    assert [i.key for i in view.main] == ["chapter_draft", "pending_writes", "habits_to_settle"]
    assert [i.key for i in view.also] == ["food_export"] and view.n_items == 4
    html, text = _render(view)
    assert html.count('data-need="main"') == 3 and html.count('data-need="also"') == 1 and 'data-needs-total="4"' in html
    assert html.index("The numbers") < html.index("Also open (1)"), "the tail sits below the numbers"
    assert "1. Chapter draft for week 41, waiting 4 days. Approve or ask for changes in its preview email." in text
    assert "2. 2 queued writes awaiting your yes or no, the oldest waiting 3 days. Approve or discard in a Claude session." in text
    assert "3. 5 habit entries to settle from 2 days, the oldest from Thursday. Mark each done or not done in Habitify." in text
    assert "Also open (1):\n• No food export for 5 days (last one November 4)." in text
    assert _hard(view) == []
    assert ny.subject(view, SHORT) == "Morning Brief | " + SHORT + " | 3 things need you · 1 more open"


def test_the_ranking_is_the_documented_class_order_whatever_order_the_queues_are_read_in():
    import itertools

    food = ny.food_item("2026-11-01", TODAY, True)
    items = [CHAPTER, WRITES, HABITS, food]
    for perm in itertools.permutations(items):
        assert [i.key for i in ny.rank(list(perm))] == list(ny.CLASS_ORDER)
    assert ny.CLASS_ORDER == ("chapter_draft", "pending_writes", "habits_to_settle", "food_export")
    # within one class the longer wait leads; an age never lifts a class above another
    a, b = ny.Item("food_export", "a", "x", 2), ny.Item("food_export", "b", "x", 9)
    young_draft = ny.chapter_item([{"week": 3, "day": TODAY}], TODAY)
    assert [i.what for i in ny.rank([a, b, young_draft])] == [young_draft.what, "b", "a"]
    assert ny.rank([None, ny.Item("not_a_class", "z", "x", 99)]) == [], "only a documented class is an item"


def test_each_item_says_what_it_is_how_long_it_waited_and_the_step_and_none_carries_an_invented_link():
    two = ny.chapter_item([{"week": 41, "day": "2026-11-05"}, {"week": 40, "day": "2026-10-29"}], TODAY)
    assert two.what == "2 chapter drafts (weeks 40 and 41), the oldest waiting 11 days" and two.waited_days == 11
    assert ny.chapter_item([{"week": None, "day": TODAY}], TODAY).what == "Chapter draft, new today"
    one = ny.pending_writes_item(["2026-11-08"], TODAY)
    assert one.what == "1 queued write awaiting your yes or no, waiting 1 day"
    assert ny.habits_item([("2026-11-13", 1)], SATURDAY).what == "1 habit entry to settle from 1 day, from Friday"
    for item in (CHAPTER, WRITES, HABITS, two, one):
        assert item.url is None and "http" not in item.line
    view = _view([CHAPTER])
    assert "data-need-link" not in ny.render_html(view, SHORT)


def test_the_habits_queue_keeps_its_weekly_day_and_nothing_is_an_item_without_a_stored_row():
    skips = [("2026-11-06", 2)]
    assert ny.habits_item(skips, TODAY) is None, "a Monday brief does not carry the weekly queue"
    assert ny.habits_item(skips, SATURDAY) is not None and ny.habits_item([], SATURDAY) is None
    assert ny.chapter_item([], TODAY) is None and ny.pending_writes_item([], TODAY) is None
    assert ny.habits_item([("2026-11-13", 0)], SATURDAY) is None


# ══════════════════════════════════════════════════════════════════════════════
# quiet: nothing is manufactured
# ══════════════════════════════════════════════════════════════════════════════


def test_a_quiet_day_says_nothing_needs_you_then_the_numbers_and_invents_no_recommendation():
    view = _view(guidance=t.GUIDANCE)  # the model offered four suggestions; no number crossed a threshold
    html, text = _render(view)
    assert view.quiet and view.recs == [] and view.recs_without_evidence >= 1
    assert text.splitlines()[2] == ny.QUIET and "Needs you:" not in text
    assert 'data-needs-quiet=""' in html and 'data-rec="' not in html and "Suggested today" not in html
    assert html.count('data-metric="') == 3 and "Also open" not in html
    assert ny.subject(view, SHORT) == "Morning Brief | " + SHORT + " | Nothing needs you"
    assert _codes(view) == []
    m = bb.measure(html, text)
    assert 50 <= m["words"] <= 120 and m["read_seconds_est"] <= 30, m


def test_a_recommendation_is_shown_only_when_its_metric_crossed_its_threshold_and_a_main_slot_is_free():
    low = t._data(
        whoop_today=t._whoop(TODAY, 31, hrv=Decimal("40.0")),
        brief_editorial={"nutrition": {"last_arrival_day": TODAY, "last_intake_day": DAY}},
        macrofactor={"total_calories_kcal": Decimal("2010")},
    )
    rest = ["🛌 Treat today as a recovery day and keep the evening quiet."]
    shown = _view(data=low, guidance=rest + t.GUIDANCE)
    assert [r.key for r in shown.recs] == ["recovery_day"] and len(shown.recs) <= ny.REC_CEILING
    html, text = _render(shown)
    assert "Suggested today: " in text and "Shown because: Recovery 31 is below the previous week's range" in text
    assert _hard(shown) == []
    # the same day with three things already needing him: the recommendation gives way, and is counted
    full = _view([CHAPTER, WRITES, HABITS], data=low, guidance=rest)
    assert full.recs == [] and full.recs_no_slot == 1
    # and the same suggestion on a day recovery sat inside its week: not shown
    assert _view(guidance=rest).recs == []


def test_an_unread_queue_is_named_and_the_brief_never_claims_the_list_is_empty():
    view = _view(unread=["chapter_draft"])
    html, text = _render(view)
    assert not view.quiet and ny.QUIET not in text and "data-needs-quiet" not in html and 'data-needs-unread=""' in html
    assert "The chapter drafts list could not be read today." in text
    assert ny.subject(view, SHORT).endswith("| Some lists unread") and _hard(view) == []
    with_alert = _view(alerts=[bc.Alert("training_load", ["Training-load alert: synthetic."])])
    assert ny.QUIET not in _render(with_alert)[1] and ny.QUIET_AFTER_ALERT in _render(with_alert)[1]
    assert ny.subject(with_alert, SHORT).endswith("| 1 alert") and _hard(with_alert) == []


# ══════════════════════════════════════════════════════════════════════════════
# counted, not re-explained; absence is never behaviour or an outcome
# ══════════════════════════════════════════════════════════════════════════════


def test_a_standing_food_gap_is_one_counted_clause_and_the_old_paragraph_is_gone():
    view = _view(data=_gap_data(5))
    html, text = _render(view)
    assert [i.key for i in view.main] == ["food_export"] and view.main[0].waited_days == 5
    assert "1. No food export for 5 days (last one November 4). Export from MacroFactor when convenient." in text
    for gone in ("provisional", "day grade", "data on its way", "If you logged"):
        assert gone not in text and gone not in html, gone
    assert text.count("food export") == 1 and "Food for" not in text, "said once, as the item"
    assert view.pending_inputs == ["food"] and _hard(view) == []
    assert ny.subject(view, SHORT).endswith("| 1 thing needs you")


def test_below_the_standing_threshold_the_gap_is_one_short_line_not_an_item():
    for days in range(1, ny.FOOD_GAP_ITEM_DAYS):
        view = _view(data=_gap_data(days))
        assert view.main == [] and view.unknown[0] == "Food for " + bt.day_in_words(DAY) + ": the export has not arrived yet."
        assert ny.QUIET in _render(view)[1] and _hard(view) == []
    assert ny.food_item(bt.shift_day_key(TODAY, -ny.FOOD_GAP_ITEM_DAYS), TODAY, True) is not None
    assert ny.food_item("2026-11-01", TODAY, False) is None, "an export that has arrived is no gap"
    assert ny.food_item(None, TODAY, True) is None, "no arrival on record claims nothing"


def test_missing_data_is_never_worded_as_missed_behaviour_or_as_a_health_outcome():
    data = _gap_data(6, whoop_today={}, latest_weight=None, computed_metrics={})
    status = t._status(data, sessions=None)
    view = _view([CHAPTER], data=data, status=status)
    html, text = _render(view)
    assert len(view.unknown) >= 3
    assert not bc.MISSED_RE.search(text) and not bb.OUTCOME_RE.search("\n".join(view.unknown + [i.line for i in view.main + view.also]))
    assert _hard(view) == []
    # the mutation each rule exists for
    bad = html.replace("No food export for 6 days", "Nutrition is getting worse: no food export for 6 days")
    assert "absence_as_outcome" in {
        v.code for v in bb.check(bad, text, persona_names=PERSONA, needs_you=True, word_ceiling=ny.WORD_CEILING)
    }
    missed = text.replace("the export has not arrived yet", "you skipped logging")
    late = _view(data=_gap_data(1))
    h2, t2 = _render(late)
    codes = {
        v.code
        for v in bb.check(
            h2,
            t2.replace("the export has not arrived yet", "you skipped logging") + missed,
            persona_names=PERSONA,
            pending_inputs=("food",),
            needs_you=True,
        )
    }
    assert "missed_wording" in codes


# ══════════════════════════════════════════════════════════════════════════════
# an open trend, in full, every time
# ══════════════════════════════════════════════════════════════════════════════


def _trend_case(n_prior=3):
    data = t._quiet_data()
    status = t._status(data, weekly_rate_lbs=-3.3, rate_ci_low=-3.8, rate_ci_high=-2.8)
    item = tr.weight_rate_item(status, BAND, False)
    sends = [
        {"sk": "SEND#" + bt.shift_day_key(DAY, -k), "trend_notes": [{"key": "weight_rate", "sig": "faster:possible", "full": k == n_prior}]}
        for k in range(1, n_prior + 1)
    ] + [{"sk": "SEND#" + bt.shift_day_key(DAY, -(n_prior + 1)), "trend_notes": []}]
    return _view(data=data, status=status, trends=[item], sends=sends), sends


def test_an_open_trend_is_one_full_sentence_with_direction_size_and_since_when_every_day_it_is_shown():
    view, sends = _trend_case()
    html, text = _render(view)
    sentence = view.trend_lines[0][1]
    assert sentence == (
        "Your weight trend has run faster than your plan's weekly band since November 6: "
        "down 3.3 lb a week over the past four weeks (likely 2.8 to 3.8)."
    )
    assert sentence in text and html.count('data-trend-mode="full"') == 1 and 'data-trend-mode="pointer"' not in html
    assert "said in full" not in text and "said in full" not in html
    # the next day, with this send on record: still the whole sentence, the same start date
    row = {"sk": "SEND#" + DAY, "trend_notes": tr.notes(view.trends)}
    assert row["trend_notes"] == [{"key": "weight_rate", "sig": "faster:firm", "kind": "trend", "full": True}]
    item = view.trends[0]
    assert ny.open_since(item, sends + [row], TODAY) == (bt.shift_day_key(DAY, -3), False)
    assert _hard(view) == []


def test_the_trend_never_prints_the_band_and_the_rate_is_said_once():
    view, _ = _trend_case()
    html, text = _render(view)
    for figure in ("1.17", "2.63", "1.2", "2.6"):
        assert figure not in text and figure not in html, "the plan's band is never printed (#5074)"
    assert text.count("3.3") == 1 and "Trend −" not in text, "the weight line does not repeat the trend's rate"
    weight = next(m for m in view.metrics if m.key == "weight")
    assert weight.text.startswith("Weight 291.4 lb on ") and "from Withings" in weight.text
    # with no open trend the weight line keeps its own trend clause, as the compact brief prints it
    plain = _view()
    assert "Trend −2.1 lb a week (likely −2.6 to −1.5)." in next(m for m in plain.metrics if m.key == "weight").text


def test_since_when_is_honest_about_what_the_send_history_can_show():
    view, _ = _trend_case(n_prior=0)
    assert view.trend_lines[0][1].startswith("Your weight trend has run faster than your plan's weekly band, first seen today: down 3.3")
    data = t._quiet_data()
    status = t._status(data, weekly_rate_lbs=-3.3, rate_ci_low=-3.8, rate_ci_high=-2.8)
    item = tr.weight_rate_item(status, BAND, False)
    every = [{"sk": "SEND#" + bt.shift_day_key(DAY, -k), "trend_notes": [{"key": "weight_rate", "sig": "faster:firm"}]} for k in (1, 2)]
    assert "since at least November 7:" in ny.trend_sentence(item, status, {}, every, DAY), "the run reaches the oldest row read"
    slower = [{"sk": "SEND#" + bt.shift_day_key(DAY, -1), "trend_notes": [{"key": "weight_rate", "sig": "slower:firm"}]}]
    assert ", first seen today:" in ny.trend_sentence(item, status, {}, slower, DAY), "the other direction is a different run"
    soft = t._status(data, weekly_rate_lbs=-2.8, rate_ci_low=-3.5, rate_ci_high=-2.1)
    assert "may be running faster than" in ny.trend_sentence(tr.weight_rate_item(soft, BAND, False), soft, {}, [], DAY)


def test_a_sustained_reading_and_an_unknown_are_each_one_sentence_complete_on_their_own():
    anomaly = {"sustained_metrics": [{"metric": "hrv", "label": "HRV", "streak_days": Decimal("4"), "direction": "low"}]}
    data = t._quiet_data(anomaly=anomaly)
    view = _view(data=data, trends=tr.sustained_items(anomaly, bc.ANOMALY_PHYSIOLOGICAL_FIELDS))
    assert view.trend_lines[0][1] == "HRV has been below its usual range for 4 days in a row, since November 5: a reading, not a diagnosis."
    assert _hard(view) == []
    prov = t._status(data, rate_provisional=True)
    item = tr.weight_rate_item(prov, BAND, False)
    assert ny.trend_sentence(item, prov, {}, [], DAY) == item.full and "said in full" not in item.full


# ══════════════════════════════════════════════════════════════════════════════
# the budget
# ══════════════════════════════════════════════════════════════════════════════


def test_the_word_ceiling_is_sixty_seconds_at_the_measured_reading_speed():
    assert ny.WORD_CEILING == bc.READING_WPM == 230 and ny.WORD_CEILING < bc.WORD_CEILING
    assert round(ny.WORD_CEILING * 60 / bc.READING_WPM) == 60 and ny.MAIN_CEILING == 3 and ny.REC_CEILING == 1


def _fullest_view():
    anomaly = {
        "sustained_metrics": [
            {"metric": "hrv", "label": "HRV", "streak_days": 4, "direction": "low"},
            {"metric": "resting_heart_rate", "label": "Resting heart rate", "streak_days": 5, "direction": "high"},
        ]
    }
    data = _gap_data(9, whoop_today={}, anomaly=anomaly)
    status = t._status(data, weekly_rate_lbs=-3.3, rate_ci_low=-3.8, rate_ci_high=-2.8)
    trends = [tr.weight_rate_item(status, BAND, False)] + tr.sustained_items(anomaly, bc.ANOMALY_PHYSIOLOGICAL_FIELDS)
    two = ny.chapter_item([{"week": 41, "day": "2026-11-05"}, {"week": 40, "day": "2026-10-29"}], SATURDAY)
    writes = ny.pending_writes_item(["2026-11-06", "2026-11-08"], SATURDAY)
    return _view([two, writes, HABITS], unread=[], data=data, status=status, trends=trends)


def test_the_fullest_day_fits_the_ceiling_by_yielding_in_order_and_never_an_item_or_a_trend():
    view = _fullest_view()
    html, text, violations = nt.render_checked(view, SHORT, PERSONA)
    steps = []
    while {v.code for v in violations if v.hard} and {v.code for v in violations if v.hard} <= nt.LENGTH_CODES:
        step = ny.fit_step(view)
        assert step, "ran out of things to yield: " + str(bb.measure(html, text)["words"]) + " words"
        steps.append(step)
        html, text, violations = nt.render_checked(view, SHORT, PERSONA)
    m = bb.measure(html, text)
    assert steps and steps == [s for s in ny.FIT_STEPS if s in steps], steps
    assert m["words"] <= ny.WORD_CEILING and m["text_words"] <= ny.WORD_CEILING and m["read_seconds_est"] <= 60
    assert html.count('data-need="main"') == 3 and html.count('data-need="also"') == 1 and html.count('data-trend="') == 3
    assert html.count('data-metric="') == 3 and html.count('data-unknown=""') == len(view.unknown) >= 1
    assert {v.code for v in violations if v.hard} == set()
    for m_el in view.metrics:  # the number, its day and its source survive the last step
        assert m_el.source.split(" and ")[0] in ny._metric_text(view, m_el)


def test_fit_steps_yield_the_recommendation_first_and_keep_a_real_change_sentence():
    view = _view()
    view.recs, view.has_change, view.changed = [bc.CompactRec("movement", "Walk.", "NEW", "r1")], True, "Recovery 31 is below."
    assert ny.fit_step(view) == "recommendation" and view.recs == [] and view.dropped_for_length == 1
    assert ny.fit_step(view) == "metric_detail", "a sentence that reports a real change is not what yields"
    assert "What changed: Recovery 31 is below." in ny.render_text(view, SHORT)
    assert ny.fit_step(view) is None


def test_the_checker_refuses_each_thing_this_variant_promises_not_to_do():
    view = _view([CHAPTER, WRITES, HABITS], data=_gap_data(5))
    html, text = _render(view)

    def codes(h, x=text):
        return {
            v.code for v in bb.check(h, x, persona_names=PERSONA, pending_inputs=("food",), word_ceiling=ny.WORD_CEILING, needs_you=True)
        }

    assert codes(html) <= {"height_est"}
    assert "needs_over" in codes(html.replace('data-need="also"', 'data-need="main"'))
    assert "needs_dropped" in codes(html.replace('data-needs-total="4"', 'data-needs-total="5"'))
    assert "needs_dropped" in codes(html.replace('data-need="main"', 'data-need="also"', 1))
    assert "needs_claim" in codes(html.replace("<p data-need=", '<p data-needs-quiet="">Nothing needs you today.</p><p data-need=', 1))
    assert "link_label" in codes(html.replace(ny.LINK_WORDS, "See the day in full: "))
    assert "earlier_email" in codes(html, text + "\nStill open, said in full November 6.")
    assert "words_over" in {v.code for v in bb.check(html, text, persona_names=PERSONA, word_ceiling=40, needs_you=True)}
    trend_view, _ = _trend_case()
    th, tx = _render(trend_view)
    pointer = th.replace('data-trend-mode="full"', 'data-trend-mode="pointer"')
    assert "trend_dismissed" in {v.code for v in bb.check(pointer, tx, persona_names=PERSONA, word_ceiling=ny.WORD_CEILING, needs_you=True)}
    proven = {"needs_over", "needs_dropped", "needs_claim", "link_label", "earlier_email", "absence_as_outcome"}  # the last: its own test
    assert proven == set(bb.NEEDS_YOU_HARD), "every needs-you hard rule carries a mutation proof"
    assert all(bb.Violation(code, "").hard for code in proven) and not (bb.NEEDS_YOU_HARD & bb.HARD)
    # the compact brief's own reading of these documents is untouched by the new flag's default
    assert "trend_dismissed" in {v.code for v in bb.check(th, tx, persona_names=PERSONA)}


def test_the_one_link_is_the_public_day_page_and_says_so():
    view = _view()
    html, text = _render(view)
    assert html.count("data-detail-link") == 1 and html.count("<a ") == 1
    assert 'href="' + SITE + "/data/day/" + DAY + '/"' in html
    assert ">The public day record for Sunday, November 8</a>" in html
    assert "The public day record for Sunday, November 8: " + SITE + "/data/day/" + DAY + "/" in text


# ══════════════════════════════════════════════════════════════════════════════
# the queue reads: what leaves each one
# ══════════════════════════════════════════════════════════════════════════════

P = "USER#matthew#SOURCE#"


def _chron(day, status, week, **kw):
    return {
        "pk": P + "chronicle",
        "sk": "DATE#" + day,
        "status": status,
        "week_number": Decimal(str(week)),
        "title": "SYNTHETIC-TITLE",
        **kw,
    }


def _queue_table():
    tbl = t._dbb.FakeTable(
        [
            _chron("2026-11-03", "draft", 41, generated_at="2026-11-04T17:10:00+00:00", content_markdown="SYNTHETIC-PROSE"),
            _chron("2026-10-27", "published", 11),
            _chron("2026-10-20", "retired", 10),
            _chron("2026-10-13", "changes_requested", 9),
            _chron("2026-10-06", "draft", 8, tombstoned_at="2026-10-08T00:00:00+00:00"),
            _chron("2026-08-01", "draft", 1),  # outside the window
            {
                "pk": pw.PK,
                "sk": pw.SK_PREFIX + "20261106T020000Z-aaaaaaaa",
                "status": pw.STATUS_PENDING,
                "enqueued_at": "2026-11-06T02:00:00+00:00",
                "summary": "SYNTHETIC-SUMMARY",
            },
            {
                "pk": pw.PK,
                "sk": pw.SK_PREFIX + "20261107T020000Z-bbbbbbbb",
                "status": pw.STATUS_APPROVED,
                "enqueued_at": "2026-11-07T02:00:00+00:00",
            },
            {
                "pk": pw.PK,
                "sk": pw.SK_PREFIX + "20261108T200000Z-cccccccc",
                "status": pw.STATUS_APPROVING,
                "enqueued_at": "2026-11-08T20:00:00+00:00",
            },
        ]
    )
    return tbl


def test_only_a_live_draft_is_waiting_and_only_its_week_and_day_leave_the_read():
    drafts = nt.chapter_drafts(_queue_table(), P, TODAY)
    assert drafts == [
        {"week": Decimal("41"), "day": "2026-11-04"}
    ], "published, retired, changes-requested and tombstoned rows are not waiting"
    assert nt.pending_write_days(_queue_table()) == ["2026-11-05", "2026-11-08"], "open rows only, by their Pacific day"


def test_the_queue_items_carry_counts_and_days_and_no_private_text(caplog):
    logger = logging.getLogger("needs-you-test")
    with caplog.at_level(logging.DEBUG):
        items, unread = nt.queue_items(_queue_table(), P, "matthew", DAY, logger)
    assert unread == [] and [i.key for i in items] == ["chapter_draft", "pending_writes"]
    assert items[0].what == "Chapter draft for week 41, waiting 5 days"
    assert items[1].what == "2 queued writes awaiting your yes or no, the oldest waiting 4 days"
    view = _view(items)
    out = "\n".join(_render(view)) + caplog.text
    for private in ("SYNTHETIC-TITLE", "SYNTHETIC-PROSE", "SYNTHETIC-SUMMARY"):
        assert private not in out


def test_the_saturday_habits_read_returns_counts_and_never_a_habit_name(monkeypatch):
    from emails import habit_skip_review_lambda as hsr

    def rec(day, **statuses):
        return {"date": day, "habit_statuses": {k: {"status": v, "periodicity": "daily"} for k, v in statuses.items()}}

    records = {
        "2026-11-12": rec(
            "2026-11-12", **{"SYNTHETIC-HABIT-A": "skipped", "SYNTHETIC-HABIT-B": "skipped", "SYNTHETIC-HABIT-C": "completed"}
        ),
        "2026-11-13": rec("2026-11-13", **{"SYNTHETIC-HABIT-A": "skipped"}),
    }
    monkeypatch.setattr("common.digest_utils.query_range", lambda table, source, a, b, user_id=None: records)
    monkeypatch.setattr(hsr, "_load_registry", lambda table: {})
    assert nt.habit_skips(MagicMock(), SATURDAY, "matthew") == [("2026-11-12", 2), ("2026-11-13", 1)]
    assert nt.habit_skips(MagicMock(), TODAY, "matthew") == [], "not read on any other day"
    items, unread = nt.queue_items(t._dbb.FakeTable(), P, "matthew", SAT_DAY, logging.getLogger("x"))
    assert unread == [] and [i.key for i in items] == ["habits_to_settle"]
    assert items[0].line == "3 habit entries to settle from 2 days, the oldest from Thursday. Mark each done or not done in Habitify."
    assert "SYNTHETIC-HABIT" not in items[0].line


def test_a_failed_queue_read_costs_that_queue_only_and_logs_no_row(caplog):
    tbl = _queue_table()
    real = tbl.query

    def query(**kw):
        if isinstance(kw.get("KeyConditionExpression"), str):  # the pending-writes reader's own query form
            raise RuntimeError("SYNTHETIC-SUMMARY must not be logged")
        return real(**kw)

    tbl.query = query
    with caplog.at_level(logging.WARNING):
        items, unread = nt.queue_items(tbl, P, "matthew", DAY, logging.getLogger("needs-you-test"))
    assert unread == ["pending_writes"] and [i.key for i in items] == ["chapter_draft"]
    assert "RuntimeError" in caplog.text and "SYNTHETIC-SUMMARY" not in caplog.text


# ══════════════════════════════════════════════════════════════════════════════
# the switch, through the real handler (fakes only)
# ══════════════════════════════════════════════════════════════════════════════


def test_the_new_variant_is_its_own_exact_word_and_never_a_default():
    assert brief_hybrid.SWITCH_NEEDS_YOU == "compact_needs_you" and brief_hybrid.SWITCH_NEEDS_YOU in brief_hybrid.SWITCH_VALUES
    assert brief_hybrid.SWITCH_COMPACT == "compact"
    tbl = MagicMock()
    for raw, want in (("compact_needs_you", "compact_needs_you"), (" Compact_Needs_You ", "compact_needs_you"), ("compact", "compact")):
        tbl.get_item.return_value = {"Item": {"value": raw}}
        assert bt.read_switch(tbl, P) == want
    for raw in ("needs_you", "compact-needs-you", "compact needs you", "compact_needs_you2", None, ""):
        tbl.get_item.return_value = {"Item": {"value": raw}}
        assert bt.read_switch(tbl, P) == "off", raw


def test_nothing_in_the_new_path_writes_the_format_switch():
    root = os.path.join(os.path.dirname(__file__), "..", "lambdas")
    for rel in ("content/brief_needs_you.py", "emails/brief_needs_you_trial.py"):
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            src = fh.read()
        assert "put_item" not in src and "update_item" not in src and "SWITCH_SK" not in src, rel


def test_the_handler_sends_the_needs_you_document_only_on_its_own_word(env):
    store = env["table"].store
    p = t.brief.USER_PREFIX
    store[(p + "chronicle", "DATE#" + t._dbb.YESTERDAY)] = {
        "pk": p + "chronicle",
        "sk": "DATE#" + t._dbb.YESTERDAY,
        "status": "draft",
        "week_number": Decimal("7"),
        "title": "SYNTHETIC-TITLE",
    }
    compact_before = t._run(env, "compact")["Content"]["Simple"]
    sent = t._run(env, "compact_needs_you")["Content"]["Simple"]
    html, text = sent["Body"]["Html"]["Data"], sent["Body"]["Text"]["Data"]
    assert "THE BRIEF" not in html and "S:hybrid_brief" not in html and 'data-lead="' not in html
    assert 'data-need="main"' in html and "1. Chapter draft for week 7, waiting 1 day." in text and "SYNTHETIC-TITLE" not in html + text
    assert sent["Subject"]["Data"].startswith("Morning Brief | ") and sent["Subject"]["Data"].endswith("| 1 thing needs you")
    row = t._sends(env)[-1]
    assert row["variant"] == "compact_needs_you" and row["format_version"] == ny.FORMAT_VERSION and row["fallback"] is False
    assert row["n_needs_main"] == 1 and row["n_needs_also"] == 0 and row["needs_keys"] == ["chapter_draft"]
    assert row["needs_waited_days"] == {"chapter_draft": 1} and row["queues_unread"] == [] and row["lead_kind"] == "needs"
    assert not [v for v in row["budget_violations"] if bb.Violation(v, "").hard] and row["words"] <= ny.WORD_CEILING
    assert "SYNTHETIC-TITLE" not in json.dumps(row, default=str)
    # the compact brief is what it was, before and after: its document carries none of the new block
    compact_after = t._run(env, "compact")["Content"]["Simple"]
    assert compact_after["Body"] == compact_before["Body"] and compact_after["Subject"] == compact_before["Subject"]
    assert "data-need" not in compact_after["Body"]["Html"]["Data"] and 'data-lead="' in compact_after["Body"]["Html"]["Data"]
    assert store[t.SWITCH_KEY]["value"] == "compact", "the run reads the switch and never writes it"
    assert not [x for x in env["table"].puts if x.get("sk") == "SWITCH#format"]


def test_a_failure_in_the_new_variant_is_the_same_short_notice_and_is_recorded_under_its_own_word(env, monkeypatch):
    monkeypatch.setattr(ny, "render_html", lambda *a, **k: (_ for _ in ()).throw(KeyError("render")))
    sent = t._run(env, "compact_needs_you", expect_raise=True)["Content"]["Simple"]
    assert bc.FALLBACK_LEAD in sent["Body"]["Html"]["Data"] and "THE BRIEF" not in sent["Body"]["Html"]["Data"]
    row = t._sends(env)[-1]
    assert row["variant"] == "compact_needs_you" and row["fallback"] is True and row["fallback_reason"] == "render:KeyError"
    assert row["format_version"] == ny.FORMAT_VERSION


def _guided(monkeypatch, guidance):
    from ai import budget_guard

    monkeypatch.setattr(budget_guard, "current_tier", lambda: 0)
    for name in ("call_board_of_directors", "call_journal_coach"):
        monkeypatch.setattr(t.brief.ai_calls, name, MagicMock(return_value="note"))
    monkeypatch.setattr(t.brief.ai_calls, "call_training_nutrition_coach", MagicMock(return_value={"training": "t", "nutrition": "n"}))
    monkeypatch.setattr(t.brief.ai_calls, "call_tldr_and_guidance", MagicMock(return_value={"tldr": "A day.", "guidance": guidance}))


def test_the_answer_link_is_absent_while_its_intake_is_off_and_returns_when_it_is_live(env, monkeypatch):
    p = t.brief.USER_PREFIX
    env["table"].store[(p + "whoop", "DATE#" + t._dbb.TODAY)]["recovery_score"] = Decimal("21")  # below the week's range
    _guided(monkeypatch, ["🛌 Treat today as a recovery day and keep the evening quiet."])
    assert rr.CANONICAL_INTAKE_LIVE is False
    sent = t._run(env, "compact_needs_you")["Content"]["Simple"]
    html, text = sent["Body"]["Html"]["Data"], sent["Body"]["Text"]["Data"]
    assert "Suggested today" in html and "data-respond" not in html and "Your answer" not in text and "/respond" not in html + text
    row = t._sends(env)[-1]
    assert row["n_recs"] == 1 and "respond_rec_id" not in row and row["response"] == rr.NOT_RECORDED
    assert not [
        x for x in env["table"].puts if str(x.get("sk", "")).startswith("TOKEN#")
    ], "no token is minted for a link that is not shown"
    # the compact brief still shows its link exactly as before (unchanged in this issue)
    assert "data-respond" in t._run(env, "compact")["Content"]["Simple"]["Body"]["Html"]["Data"]
    # intake live: the same code path mints the token and shows the link again
    monkeypatch.setattr(rr, "CANONICAL_INTAKE_LIVE", True)
    monkeypatch.setattr(bt, "_pilot_plan", lambda *a, **k: {"state": "record_unavailable"})
    live = t._run(env, "compact_needs_you")["Content"]["Simple"]["Body"]["Html"]["Data"]
    assert "data-respond" in live and "Answer (optional)" in live
    assert [x for x in env["table"].puts if str(x.get("sk", "")).startswith("TOKEN#")]


# ══════════════════════════════════════════════════════════════════════════════
# `compact` is byte for byte what it was (golden, rendered from main before this change)
# ══════════════════════════════════════════════════════════════════════════════


def _compact_cases():
    quiet = t._view(data=t._quiet_data(), guidance=[])
    busy = t._view()
    data = t._quiet_data()
    status = t._status(data, weekly_rate_lbs=-3.3, rate_ci_low=-3.8, rate_ci_high=-2.8)
    full = tr.weight_rate_item(status, BAND, False)
    pointer = tr.apply_cadence(
        [tr.weight_rate_item(status, BAND, False)],
        [{"sk": "SEND#" + bt.shift_day_key(DAY, -1), "trend_notes": [{"key": "weight_rate", "sig": "faster:firm", "full": True}]}],
        DAY,
    )

    def trend_view(items):
        return bt.compact_view(
            data=data,
            status=status,
            guidance_items=[],
            history={},
            alerts=[],
            previous_weight=("2026-11-07", 291.9),
            previous_acwr=1.02,
            site_url=SITE,
            persona=PERSONA,
            trends=tuple(items),
        )

    return {"quiet": quiet, "busy": busy, "trend_full": trend_view([full]), "trend_pointer": trend_view(pointer)}


def test_the_compact_variant_renders_byte_for_byte_what_main_rendered():
    with open(GOLDEN, encoding="utf-8") as fh:
        golden = json.load(fh)
    cases = _compact_cases()
    assert sorted(golden["cases"]) == sorted(cases)
    for name, view in cases.items():
        got = {"subject": bc.subject(view, SHORT), "text": bc.render_text(view, SHORT), "html": bc.render_html(view, SHORT)}
        want = golden["cases"][name]
        for part in ("subject", "text"):
            assert got[part] == want[part], name + " " + part
        assert hashlib.sha256(got["html"].encode("utf-8")).hexdigest() == want["html_sha256"], name + " html"
        assert len(got["html"]) == want["html_chars"]
        codes = sorted(
            {v.code for v in bb.check(got["html"], got["text"], persona_names=PERSONA, pending_inputs=tuple(view.pending_inputs))}
        )
        assert codes == want["budget_codes"], name + " budget reading"
    assert "said in full November 8" in golden["cases"]["trend_pointer"]["text"], "the compact brief keeps its pointer cadence"
    assert bc.WORD_CEILING == 250 and bc.FORMAT_VERSION == "compact-v1"
