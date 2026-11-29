"""tests/test_daily_note_6394.py — the deterministic daily exception note (#6394, owner decision 2026-11-29, option D).

Every value is SYNTHETIC: the evidence fixtures are `test_evidence_package_6407`'s generated record on shifted dates
(2031), and the handler runs inside `test_daily_brief_behavior`'s fakes. No AWS, no model, no clock in any literal.

What is pinned:

  THE FIVE FIXTURES   the onset day of a recorded health event (a note IS sent, the event is acknowledged, heart
                      metrics are "not compared", nothing says or implies nothing changed); a quiet day (no email,
                      marker, row); an administrative day; an insufficient-data day (suppressed under its OWN reason
                      class); a significant cross-domain day.
  THE DECISION RULE   send classes, suppress classes, the repeat rule; determinism.
  NEEDS YOU           the ranking, the escalation ages, never a daily repeat, at most three; a chapter draft never
                      opens a note (owner decision 11, 2026-11-29) and rides along at most weekly.
  THE RUN             the three marker lines; the suppressed-run row; the snapshot round trip and its retention;
                      no other variant builds the package or writes evidence; the format switch is not written.
  COMPACT             byte for byte what main rendered (golden).
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import logging
import os
from unittest.mock import MagicMock

import pytest
import test_brief_compact_6240 as t  # the compact brief's synthetic fixtures and the handler harness
import test_evidence_package_6407 as ev  # the synthetic evidence record
from content import brief_budget as bb, brief_compact as bc, brief_hybrid, brief_trends as tr
from emails import brief_note_trial as nt, brief_trial as bt
from intelligence import daily_note as dn, evidence_package as ep, evidence_render

handler_env, ses, table, frozen_clock = t.handler_env, t.ses, t.table, t.frozen_clock
_every_day_is_a_narrative_day = t._every_day_is_a_narrative_day

SHORT = "Mon May 12"
SITE = "https://averagejoematt.com"
GOLDEN = os.path.join(os.path.dirname(__file__), "fixtures", "brief_compact_golden_6394.json")
BAND_DIGITS = ("1.0125", "2.0375", "1.01", "2.04")  # the synthetic plan band: never printed, in any rounding
DAY = ev.LAST
TODAY = (DAY + dt.timedelta(days=1)).isoformat()


def _note(package, **kw):
    view = dn.fit(dn.build(package=package, site_url=SITE, **kw), SHORT)
    text, html = dn.render_text(view, SHORT), dn.render_html(view, SHORT)
    return view, text, html


def _quiet():
    return ev.build(ev.make_rows(), DAY)


def _onset(sick=True):
    rows, marker = ev.onset_fixture(ev.make_rows())
    if not sick:
        rows["sick_days"].clear()
    return ev.build(rows, ev.ONSET, markers=marker), rows, marker


def _cross_domain():
    rows = ev.make_rows()
    morning = ev.row_for(rows, "whoop", DAY + dt.timedelta(days=1))
    morning.update(sleep_duration_hours=4.0, recovery_score=22.0)
    return ev.build(rows, DAY)


def _insufficient(food_gap=0):
    rows = ev.make_rows()
    rows["whoop"] = [r for r in rows["whoop"] if r["sk"] != f"DATE#{(DAY + dt.timedelta(days=1)).isoformat()}"]
    keep_until = (DAY - dt.timedelta(days=food_gap)).isoformat()
    rows["macrofactor"] = [r for r in rows["macrofactor"] if r["sk"][5:] <= keep_until]
    return ev.build(rows, DAY)


CHAPTER = dn.chapter_item([{"week": 41, "day": TODAY}], TODAY)  # never opens a note: it rides along in one
WRITE = dn.pending_writes_item([TODAY], TODAY)  # a new queued write: an item that opens a note on its own


# ══════════════════════════════════════════════════════════════════════════════
# the five fixtures
# ══════════════════════════════════════════════════════════════════════════════


def test_the_onset_day_sends_a_note_that_acknowledges_the_event_and_never_reassures():
    package, _rows, _marker = _onset(sick=False)
    assert package["verdict"]["state"] == "material_contextual_event" and package["materiality"]["score"] == ep.CONTEXT_EVENT_POINTS
    view, text, html = _note(package)
    assert view.decision == dn.Decision(True, "contextual_event", ("contextual_event",)) and view.lead_kind == "event"
    day_words = ev.ONSET.strftime("%A, %B ") + str(ev.ONSET.day)
    assert f"Recorded for {day_words}: a heart-rate regime change, a clinical event and a medication start." in text
    assert "recovery, HRV and resting heart rate are not compared with your baseline for now, and nothing is concluded from them." in text
    assert dn.ACK_CLOSE in text
    assert "Not assessed today: recovery, HRV and resting heart rate (not compared, as above)." in text
    # no sentence says or implies that nothing changed, and nothing reads as a conclusion or advice
    assert not dn.REASSURANCE_RE.search(text) and not dn.MEDICAL_RE.search(text.replace(bc.NOT_MEDICAL, ""))
    assert dn.ADMIN_ASSESSED not in text and dn.check(view, text, html, package) == []
    # the stores' free text never reaches the note
    assert ev.SECRET_REASON not in text + html and ev.SECRET_MED not in text + html
    assert dn.words(text) <= dn.WORD_TARGET


def test_the_note_says_only_what_the_package_actually_set_aside_for_each_event():
    """A sick day excludes the DAY's own numbers. A reading taken the next morning may still have been compared, so
    the note never claims that every number was set aside when the package compared some."""
    package, _rows, _marker = _onset(sick=True)
    view, text, html = _note(package)
    by_sick = {d for d, i in package["domains"].items() if str(i.get("excluded_by", "")).startswith("C.event.sick_day")}
    assert by_sick == {"D.steps", "D.nutrition", "D.training", "D.habits"} and not package["domains"]["D.sleep"].get("excluded_by")
    assert "Because of a sick day, steps is not compared with your baseline, and nothing is concluded from it." in text
    assert (
        "recovery, HRV and resting heart rate are not compared with your baseline for now" in text
        and "none of the day's numbers" not in text
    )
    assert text.count(dn.ACK_WORDS) == 1 and text.count(dn.NOT_ASSESSED_WORDS) == 1 and dn.check(view, text, html, package) == []


def test_the_days_after_the_onset_are_silent_under_their_own_reason_class_never_no_change():
    package, rows, marker = _onset(sick=False)
    said = tuple(ep.said_now(package))
    after = ev.build(rows, ev.ONSET + dt.timedelta(days=3), markers=marker, said=said)
    view = dn.build(package=after, site_url=SITE)
    assert view.decision == dn.Decision(False, "excluded_from_interpretation")
    # when a needs-you item does open a note in the window, the exclusion is stated with its recorded context
    view, text, html = _note(after, items=[dn.pending_writes_item([after["period"]["send_day"]], after["period"]["send_day"])])
    when = ev.ONSET.strftime("%B ") + str(ev.ONSET.day)
    assert f"(not compared this week because of a heart-rate regime change recorded {when})" in text
    assert dn.ADMIN_ASSESSED not in text and not dn.REASSURANCE_RE.search(text) and dn.check(view, text, html, after) == []


def test_after_the_window_a_forming_baseline_is_said_as_forming_with_its_count_and_never_compared():
    rows, marker = ev.onset_fixture(ev.make_rows(days=80))
    rows["sick_days"].clear()
    soon = ev.build(rows, ev.ONSET + dt.timedelta(days=20), markers=marker)
    state = soon["domains"]["D.recovery"]["baseline_state"]
    assert soon["verdict"]["state"] == "insufficient_evidence" and state["n"] < state["needed"]
    assert dn.build(package=soon, site_url=SITE).decision == dn.Decision(False, "insufficient_evidence")
    send_day = soon["period"]["send_day"]
    view, text, html = _note(soon, items=[dn.pending_writes_item([send_day], send_day)])
    want = f"recovery, HRV and resting heart rate (a new baseline is forming: {state['n']} of {state['needed']} mornings, so no comparison yet)"
    assert want in text and dn.ADMIN_ASSESSED not in text and dn.check(view, text, html, soon) == []


def test_a_quiet_day_is_suppressed_as_no_meaningful_change():
    package = _quiet()
    assert package["verdict"]["state"] == "no_meaningful_change"
    view = dn.build(package=package, site_url=SITE)
    assert view.decision == dn.Decision(False, "no_meaningful_change") and not view.needs and not view.lines


def test_an_administrative_day_sends_a_short_note_that_claims_no_health_topic():
    package = _quiet()
    view, text, html = _note(package, items=[WRITE])
    assert view.decision == dn.Decision(True, "needs_you", ("needs_you",)) and view.lead_kind == "admin"
    assert text.splitlines()[2] == dn.ADMIN_LEAD + " " + dn.ADMIN_ASSESSED
    assert "Needs you:\n1. 1 queued write awaiting your yes or no, new today. Approve or discard in a Claude session." in text
    assert "Also today" not in text and dn.NOT_ASSESSED_WORDS not in text and dn.check(view, text, html, package) == []
    assert dn.words(text) < 80 and dn.subject(view, SHORT) == "Morning Brief | Mon May 12 | 1 thing needs you"


def test_an_insufficient_day_is_suppressed_as_insufficient_evidence_not_as_no_change():
    package = _insufficient()
    assert package["verdict"]["state"] == "insufficient_evidence"
    view = dn.build(package=package, items=[dn.food_item(package)], site_url=SITE)
    assert view.decision == dn.Decision(False, "insufficient_evidence")
    assert view.decision.reason_class != "no_meaningful_change"


def test_consecutive_insufficient_days_surface_once_through_the_existing_gap_item_and_no_new_nag():
    assert dn.FOOD_GAP_AFFECTS_WEEK_DAYS == 4, "four days with no complete food day: the trailing week cannot hold the weekly minimum"
    assert dn.food_item(_insufficient(food_gap=3)) is None, "a three-day lag is the source's own cadence and changes nothing yet"
    package = _insufficient(food_gap=4)
    item = dn.food_item(package)
    last = (DAY - dt.timedelta(days=4)).strftime("%B ") + str((DAY - dt.timedelta(days=4)).day)
    assert item.what == f"No food day confirmed complete for 4 days (the last is {last}), so this week's food cannot be assessed"
    view, text, html = _note(package)
    assert view.decision.reason_class == "needs_you" and view.lead == dn.ADMIN_LEAD + " " + dn.ADMIN_INSUFFICIENT
    assert "Not assessed today: sleep, recovery, HRV and resting heart rate (not enough data to say)." in text
    assert dn.ADMIN_ASSESSED not in text and not bc.MISSED_RE.search(text) and dn.check(view, text, html, package) == []
    # no item exists for a device feed that is behind: that is the freshness alarm's and its own email's job
    assert {i.key for i in view.needs} == {"food_export"} and set(dn.NEEDS_POLICY) == set(dn.CLASS_ORDER)
    # shown once: an older gap with the same consequence does not open a note again, at any age
    shown = {item.parts[0][0]: {"stage": 0, "day": DAY.isoformat()}}
    for gap in (5, 6, 7, 8):
        later = copy.deepcopy(package)
        later["streaks"]["S.food_gap"]["days"] = 4  # same last complete day, so the same item
        aged = dn.Item("food_export", "w", "a", gap, ((item.parts[0][0], gap, 0),))
        assert not dn.opens(aged, shown), gap


def test_a_significant_cross_domain_day_leads_with_the_change_and_states_each_comparison():
    package = _cross_domain()
    assert {"dev:sleep_h", "dev:rec", "cross:multi_domain"} <= set(package["materiality"]["points"])
    view, text, html = _note(package)
    assert view.decision.reason_class == "significant_change" and view.lead_kind == "topic"
    assert view.lead.startswith("Sleep last night was 4.0 h against a median of ") and " h over your last 28 days (n " in view.lead
    assert len(view.lines) == 1 and view.lines[0].startswith("Recovery this morning was 22 against a median of ")
    assert view.topics_shown == ["dev:sleep_h", "dev:rec"] and "domains moved" not in text, "the list itself shows two domains moved"
    assert dn.check(view, text, html, package) == [] and "Morning Brief | Mon May 12 | 2 changes" == dn.subject(view, SHORT)
    for digits in BAND_DIGITS:
        assert digits not in text + html


def test_the_highest_scored_change_leads_and_a_history_line_states_its_deviation_once():
    package = copy.deepcopy(_cross_domain())
    package["analogues"]["A.high_steps"] = {"followed_by": {"dW_next": {"n": 6, "median": 0.6, "all_days_median": -0.4, "this_time": 1.9}}}
    weight = next(x for x in package["topics"] if x["id"] == "dev:weight_change")
    weight.update(state="significant_change", points=1)
    package["topics"].append({**weight, "id": "cross:high_steps>dW_next", "points": 2, "level": "consistent_with_history", "domain": None})
    view, text, html = _note(package)
    assert view.lead.startswith(
        "Sleep last night was 4.0 h"
    ), "at equal points the measured deviation leads, then the history that explains one"
    want = (
        "After your 6 earlier high-step days, the next-morning weight change had a median of +0.6 lb against -0.4 lb on all days; "
        "this time it was +1.9 lb. A pattern in your own record, not a cause."
    )
    assert want in view.lines and not any(x.startswith("Weight was") for x in view.lines)
    assert view.topics_shown == ["dev:sleep_h", "dev:rec", "cross:high_steps>dW_next"] and view.more == 0
    assert dn.check(view, text, html, package) == []
    # the composite "reconsider" rule and a stored alert lead whatever the other scores are
    package["topics"].append({**weight, "id": "alert:load", "points": 2, "level": "stored", "domain": None})
    assert _note(package)[0].lead.startswith("The stored training-load alert is on for ")


def test_a_supported_relationship_is_one_line_stated_as_an_association_with_its_n():
    package = copy.deepcopy(_cross_domain())
    package["relationships"]["rows"]["R.sleep_rec"] = {
        "what": "sleep duration and same-morning recovery",
        "status": "supported",
        "sign": 1,
        "rho": 0.41,
        "n": 64,
    }
    package["relationships"]["rows"]["R.steps_sleep1"] = {
        "what": "steps and that night's sleep",
        "status": "weak_uncorrected",
        "sign": 1,
        "rho": 0.9,
        "n": 64,
    }
    view, text, _html = _note(package)
    want = "In your record, sleep duration and same-morning recovery tend to rise and fall together: an association, not a cause (rho 0.41, n 64)."
    assert view.relationship == want and want in text and "steps and that night's sleep" not in text
    assert view.shown_ids[-1] == view.relationship_id, "the relationship is said once per window, like any sentence"
    again = dn.build(package=package, site_url=SITE, recent_sentences=(view.relationship_id,))
    assert again.relationship == "" and again.decision.send
    package["relationships"]["rows"]["R.sleep_rec"]["status"] = "not_distinguishable"
    assert _note(package)[0].relationship == ""


# ══════════════════════════════════════════════════════════════════════════════
# the decision rule, determinism, repetition, the word target
# ══════════════════════════════════════════════════════════════════════════════


def test_the_same_inputs_give_the_same_bytes_whatever_order_the_rows_arrive_in():
    rows = ev.make_rows()
    ev.row_for(rows, "whoop", DAY + dt.timedelta(days=1)).update(sleep_duration_hours=4.0, recovery_score=22.0)
    shuffled = {k: list(reversed(v)) for k, v in rows.items()}
    a, b = _note(ev.build(rows, DAY), items=[CHAPTER]), _note(ev.build(shuffled, DAY), items=[CHAPTER])
    assert a[1] == b[1] and a[2] == b[2] and a[0].shown_ids == b[0].shown_ids


def test_the_decision_rule_names_every_class_and_a_material_verdict_is_never_suppressed():
    quiet, busy = _quiet(), _cross_domain()
    fresh = dn.material_topics(busy)
    alert = bc.Alert("heart_rhythm", ["Heart rhythm (owner-only device records):", "synthetic line"])
    assert dn.decide(busy, fresh, len(fresh), [], []).reasons == ("significant_change",)
    assert dn.decide(busy, fresh, len(fresh), [WRITE], [alert]).reasons == ("significant_change", "verified_alert", "needs_you")
    assert dn.decide(quiet, [], 0, [], [alert]) == dn.Decision(True, "verified_alert", ("verified_alert",))
    assert dn.decide(quiet, [], 0, [], []) == dn.Decision(False, "no_meaningful_change")
    assert dn.decide(busy, [], len(fresh), [], []) == dn.Decision(False, "no_new_information")
    assert {dn.decide(p, [], 0, [], []).reason_class for p in (quiet, _insufficient())} == {"no_meaningful_change", "insufficient_evidence"}
    assert set(dn.SILENCE_REASONS) & set(dn.SEND_REASONS) == set()
    # the note threshold is the package's own: nothing here re-scores a day
    assert all(t2["points"] >= ep.TRIGGER_NOTE_MIN_SCORE for t2 in fresh)
    # an alert-only note says why it exists and concludes nothing
    view, text, html = _note(quiet, alerts=[alert])
    assert view.lead.startswith(dn.ALERT_LEAD) and "ALERT synthetic line" in text and dn.check(view, text, html, quiet) == []


def test_a_sentence_already_sent_word_for_word_is_not_sent_again_inside_the_window():
    package = copy.deepcopy(_quiet())
    package["topics"].append(
        {
            "id": "alert:anomaly",
            "state": "significant_change",
            "points": 1,
            "admin": False,
            "level": "moderate",
            "text": "x",
            "cites": [],
            "domain": None,
            "reason": None,
            "new": True,
        }
    )
    first = dn.build(package=package, site_url=SITE)
    assert first.decision.send and first.shown_ids and first.lead.startswith("The anomaly detector's stored verdict for ")
    again = dn.build(package=package, site_url=SITE, recent_sentences=tuple(first.shown_ids))
    assert again.decision == dn.Decision(False, "no_new_information") and again.repeats_suppressed == 1
    # a stored verdict's sentence differs only by its date, so its identity is the topic and its level
    later = copy.deepcopy(package)
    later["period"]["end"] = (DAY + dt.timedelta(days=1)).isoformat()
    assert dn.topic_sentence(later["topics"][-1], later) != first.lead
    assert dn.build(package=later, site_url=SITE, recent_sentences=tuple(first.shown_ids)).decision.reason_class == "no_new_information"
    later["topics"][-1]["level"] = "high"
    assert dn.build(package=later, site_url=SITE, recent_sentences=tuple(first.shown_ids)).decision.send, "a changed level is new"
    # a number that moved is a different sentence, so a second low morning is said again
    busy = _cross_domain()
    seen = dn.build(package=busy, site_url=SITE).shown_ids
    rows = ev.make_rows()
    ev.row_for(rows, "whoop", DAY + dt.timedelta(days=1)).update(sleep_duration_hours=4.3, recovery_score=22.0)
    moved = dn.build(package=ev.build(rows, DAY), site_url=SITE, recent_sentences=tuple(seen))
    assert moved.decision.send and moved.lead.startswith("Sleep last night was 4.3 h") and moved.repeats_suppressed == 1
    # a recorded event is never dropped by the repeat rule
    onset = _onset(sick=False)[0]
    assert dn.build(package=onset, site_url=SITE, recent_sentences=("0" * 16,)).ack


def test_the_word_target_yields_in_order_and_never_drops_the_acknowledgement_or_an_item():
    package, _rows, _marker = _onset(sick=True)
    package = copy.deepcopy(package)
    extra = {
        "state": "significant_change",
        "points": 1,
        "admin": False,
        "level": "3",
        "cites": [],
        "domain": None,
        "reason": None,
        "new": True,
    }
    for i in range(4):
        package["topics"].append(
            {**extra, "id": f"streak:synthetic_{i}", "text": "a synthetic standing observation number " + str(i) + " " + "word " * 14}
        )
    package["streaks"]["S.food_gap"]["days"], package["streaks"]["S.intake_14d"]["n"] = 7, 7
    items = [CHAPTER, dn.pending_writes_item([TODAY], TODAY)]  # the third, the food gap, is the package's own
    view, text, html = _note(package, items=items)
    assert view.length_trims == ["extra_topics"] and len(view.lines) == dn.TOPIC_CEILING and view.more == 1
    assert "and 1 more change, not listed." in text and len(view.shown_ids) == dn.TOPIC_CEILING
    assert dn.ACK_CLOSE in text and dn.NOT_ASSESSED_WORDS in text and len(view.needs) == 3 and text.count(". Approve") == 2
    assert dn.words(text) > dn.WORD_TARGET, "the target is a guideline: this note is over it and is still sent whole"
    assert dn.check(view, text, html, package) == []


def _weak(package, tid="dev:rec", points=1, domain="D.recovery"):
    """A copy of `package` whose only scored topic is one single-source deviation of `points`."""
    p = copy.deepcopy(package)
    t2 = next(x for x in p["topics"] if x["id"] == tid)
    t2.update(state="significant_change", points=points)
    p["domains"][domain].update(v=41.0, med28=60.0, n=28)
    return p


def _strain(package, gap, complete):
    p = copy.deepcopy(package)
    p["streaks"]["S.food_gap"]["days"], p["streaks"]["S.intake_14d"]["n"] = gap, complete
    p["topics"].append(
        {
            "id": "trend:deficit_strain",
            "state": "significant_change",
            "points": 3,
            "admin": False,
            "level": "active",
            "text": "weight has run faster than the plan band for seven days or more together with: protein under the charter floor on complete days",
            "cites": [],
            "domain": None,
            "reason": None,
            "new": True,
        }
    )
    return p


def test_a_notes_food_statements_come_from_one_read_and_cannot_contradict():
    """The 2026-11-27 shape: 7 days complete in the last 14, none in the last 7. Two windows, one fact."""
    package = _strain(_quiet(), gap=7, complete=7)
    foreign = dn.Item(
        "food_export", "No food day confirmed complete for 2 days (the last is January 1)", "x", 2, (("food_export:2031-01-01", 2, 0),)
    )
    view, text, html = _note(package, items=[foreign, CHAPTER])
    last = (DAY - dt.timedelta(days=7)).strftime("%B ") + str((DAY - dt.timedelta(days=7)).day)
    assert (
        f"This rests on the 7 food days confirmed complete in the last 14, the most recent on {last}, so under-logging cannot be ruled out."
        in text
    )
    assert (
        f"No food day confirmed complete for 7 days (the last is {last}), so this week's food cannot be assessed. Export from MacroFactor"
        in text
    )
    assert "January 1" not in text, "a food item handed in from another read is ignored: the package is the one source"
    assert set(dn._FOOD_DAY_RE.findall(text)) == {last} and dn.check(view, text, html, package) == []
    facts = dn.food_facts(package)
    assert facts == {"gap": 7, "last_complete": (DAY - dt.timedelta(days=7)).isoformat(), "complete_14": 7, "consistent": True}
    # counts that cannot both be true are refused, and so is a note that names two different last days
    impossible = _strain(_quiet(), gap=7, complete=9)
    v2, t2, h2 = _note(impossible)
    assert dn.food_facts(impossible)["consistent"] is False and "food_contradiction" in dn.check(v2, t2, h2, impossible)
    assert "food_contradiction" in dn.check(view, text.replace(f"the most recent on {last}", "the most recent on January 1"), html, package)
    # with the day itself complete there is no gap to name and no item
    whole = _strain(_quiet(), gap=0, complete=14)
    v3, t3, h3 = _note(whole)
    assert "confirmed complete in the last 14, so under-logging" in t3 and not v3.needs and dn.check(v3, t3, h3, whole) == []


def test_the_word_target_drops_whole_sentences_and_never_cuts_one():
    package, _rows, _marker = _onset(sick=True)
    package = copy.deepcopy(package)
    extra = {
        "state": "significant_change",
        "points": 1,
        "admin": False,
        "level": "3",
        "cites": [],
        "domain": None,
        "reason": None,
        "new": True,
    }
    for i in range(5):
        package["topics"].append({**extra, "id": f"trend:synthetic_{i}", "text": f"a synthetic observation number {i} " + "word " * 16})
    full = dn.build(package=package, site_url=SITE, items=[CHAPTER])
    before = dn.render_text(full, SHORT).splitlines()
    view, text, html = _note(package, items=[CHAPTER])
    assert view.length_trims and dn.words("\n".join(before)) > dn.WORD_TARGET
    for line in text.splitlines():
        assert line in before or line == "• and 2 more changes, not listed.", line
    for line in text.splitlines()[2:]:
        assert not line.strip() or line.strip()[-1] in ".:" or line.startswith(dn.LINK_WORDS), line
    assert dn.check(view, text, html, package) == []
    cut = text.replace(dn.ACK_CLOSE, dn.ACK_CLOSE[:-18])  # a sentence cut mid-clause
    assert cut != text and "truncated" in dn.check(view, cut, html, package)


def test_every_sent_note_says_its_primary_reason_and_every_category_that_would_have_opened_it():
    quiet = _quiet()
    strong = _weak(quiet, points=2)
    single = dn.build(package=strong, site_url=SITE)
    assert (
        single.categories == ["single_source"] and dn.trigger_type(single) == "single_source" and dn.single_source_apps(single) == ["WHOOP"]
    )
    cross = _cross_domain()
    assert dn.build(package=cross, site_url=SITE).categories == ["cross_domain"], "two domains moving together is not one app's news"
    strain = _strain(quiet, gap=0, complete=14)
    assert dn.build(package=strain, site_url=SITE, items=[WRITE]).categories == ["cross_domain", "needs_you"]
    onset = copy.deepcopy(_onset(sick=False)[0])
    onset["topics"] += [x for x in _strain(quiet, 0, 14)["topics"] if x["id"] == "trend:deficit_strain"]
    both = dn.build(package=onset, site_url=SITE, items=[WRITE])
    assert both.categories == ["event", "cross_domain", "needs_you"] and dn.trigger_type(both) == "event"
    assert dn.build(package=quiet, site_url=SITE, items=[WRITE]).categories == ["needs_you"]
    silent = dn.build(package=quiet, site_url=SITE)
    assert silent.categories == [] and dn.trigger_type(silent) == ""
    assert set(dn.SOURCE_APP) >= {"dev:" + x for x in ("sleep_h", "rec", "hrv", "rhr", "weight_change", "steps", "kcal")}


def test_a_routine_single_source_deviation_does_not_open_a_note_and_the_wider_rule_is_one_constant(monkeypatch):
    quiet = _quiet()
    weak = _weak(quiet)
    assert dn.SINGLE_SOURCE_OPENS_NOTE is False, "owner, 2026-11-29: the stricter rule is the default of the dark variant"
    # one device's ordinary deviation alone does not open a note, and the silence says why
    assert dn.build(package=weak, site_url=SITE).decision == dn.Decision(False, "single_source_only")
    # ...but it is a supporting line when a note is open for another reason, and it did not open it
    view, text, _html = _note(weak, items=[WRITE])
    assert view.decision.reasons == ("needs_you",) and "Recovery this morning was 41 against a median of 60" in text
    assert view.categories == ["needs_you"]
    # large (the package's strong level) opens; persistent (the third day running) opens
    assert dn.SINGLE_SOURCE_LARGE_POINTS == ep.POINTS_DEVIATION_STRONG == 2 and dn.SINGLE_SOURCE_PERSIST_DAYS == 3
    assert dn.build(package=_weak(quiet, points=2), site_url=SITE).decision.send
    assert not dn.build(package=weak, site_url=SITE, prior_runs={"dev:rec": 1}).decision.send
    assert dn.build(package=weak, site_url=SITE, prior_runs={"dev:rec": 2}).decision.send
    # single-source lines support a cross-domain note; cross-domain topics open exactly as before
    assert dn.build(package=_cross_domain(), site_url=SITE).decision.send
    assert dn.build(package=_strain(quiet, 0, 14), site_url=SITE).decision.send
    # the package is untouched by the rule
    assert weak["materiality"] == _weak(quiet)["materiality"]
    monkeypatch.setattr(dn, "SINGLE_SOURCE_OPENS_NOTE", True)
    assert dn.build(package=weak, site_url=SITE).decision.send, "the wider rule is one line away"


def test_a_recorded_event_is_never_suppressed_because_its_measurements_come_from_one_device():
    """Owner, 2026-11-29: "Do not suppress material contextual events merely because their associated measurements
    come from one source." A heart-rate regime change affects WHOOP's numbers only."""
    rows = ev.make_rows()
    marker = ({"date": ev.ONSET.isoformat(), "kind": "hr_regime_change", "rebaseline_days": 14, "memory_ref": "MEMORY#synthetic"},)
    package = ev.build(rows, ev.ONSET, markers=marker)
    excluded = {d for d, item in package["domains"].items() if item.get("excluded_by")}
    assert excluded == {"D.recovery", "D.hrv", "D.rhr"} and {package["domains"][d]["sources"][0] for d in excluded} == {"whoop"}
    assert package["materiality"]["points"] == {"context:recorded_event": ep.CONTEXT_EVENT_POINTS}, "nothing else scored that day"
    view, text, html = _note(package)
    assert dn.SINGLE_SOURCE_OPENS_NOTE is False and view.decision == dn.Decision(True, "contextual_event", ("contextual_event",))
    assert view.categories == ["event"] and "Recorded for " in text and "a heart-rate regime change" in text
    assert dn.check(view, text, html, package) == []


def test_a_trip_or_a_cycle_start_opens_a_note_only_when_it_changed_what_could_be_interpreted():
    quiet = copy.deepcopy(_quiet())
    eid = "C.event.experiment_cycle_start." + DAY.isoformat()
    quiet["context"][eid] = {
        "kind": "experiment_cycle_start",
        "date": DAY.isoformat(),
        "through": DAY.isoformat(),
        "in_period": True,
        "excludes": [],
    }
    cyc = {"id": "context:experiment_cycle_start." + DAY.isoformat(), "state": "material_contextual_event", "points": 0, "admin": False}
    cyc.update(level="experiment_cycle_start", text="x", cites=[eid], domain=None, reason=None, new=True)
    quiet["topics"].append(cyc)
    assert dn.event_opens(quiet, cyc) is False
    assert dn.build(package=quiet, site_url=SITE).decision.send is False, "recorded, and it changed nothing that could be read"
    view, text, html = _note(quiet, items=[WRITE])
    day_words = DAY.strftime("%A, %B ") + str(DAY.day)
    assert view.categories == ["needs_you"] and f"Also recorded for {day_words}: the start of an experiment cycle." in text
    assert dn.ACK_WORDS not in text and dn.check(view, text, html, quiet) == []
    # the same kind, once a domain is excluded because of it, opens a note and is acknowledged in the lead
    affected = copy.deepcopy(quiet)
    affected["domains"]["D.steps"]["excluded_by"] = eid
    affected["context"][eid]["excludes"] = ["D.steps"]
    assert dn.event_opens(affected, cyc) is True
    assert dn.build(package=affected, site_url=SITE).decision.reason_class == "contextual_event"
    # a real trip excludes every domain in the package, so it opens a note on the day it starts
    trip = ev.make_rows()
    trip["travel"].append(
        {"sk": "TRIP#synthetic", "start_date": DAY.isoformat(), "end_date": DAY.isoformat(), "created_at": ev._iso(DAY, 1)}
    )
    assert dn.build(package=ev.build(trip, DAY), site_url=SITE).decision.reason_class == "contextual_event"
    assert set(dn.CONDITIONAL_EVENT_KINDS) <= set(ep.EVENT_KINDS)


def test_persistence_is_read_from_the_run_rows_sent_or_suppressed():
    sends = [
        {"sk": "SEND#2031-05-08", "score_topics": ["dev:rec"]},
        {"sk": "SEND#2031-05-09", "suppressed": True, "score_topics": ["dev:rec", "dev:steps"]},
        {"sk": "SEND#2031-05-10", "suppressed": True, "score_topics": ["dev:rec"]},
    ]
    assert nt.memory(sends, "2031-05-11")["runs"] == {"dev:rec": 3}
    assert nt.memory(sends[:2], "2031-05-11")["runs"] == {}, "a day with no row breaks the run"


def test_every_hard_rule_can_fail_on_a_mutation_of_a_clean_note():
    package, _rows, _marker = _onset(sick=False)
    view, text, html = _note(package, items=[CHAPTER])
    assert dn.check(view, text, html, package) == []
    cases = {
        "reassurance": (text.replace(dn.ACK_CLOSE, "Nothing material changed."), html),
        "event_unacknowledged": (text.replace(dn.ACK_WORDS, "Noted for "), html),
        "not_assessed_missing": (text.replace(dn.NOT_ASSESSED_WORDS, "Skipped: "), html),
        "medical_conclusion": (text.replace(dn.ACK_CLOSE, "You should rest today."), html),
        "missed_wording": (text + "\nYou missed your food log.", html),
        "detail_link": (text, html.replace("data-detail-link", "data-other")),
        "empty": ("", html),
    }
    for code, (bad_text, bad_html) in cases.items():
        assert code in dn.check(view, bad_text, bad_html, package), code
    view.needs = view.needs * 4
    assert "needs_over" in dn.check(view, text, html, package)
    quiet_view, quiet_text, quiet_html = _note(_quiet(), items=[WRITE])
    assert dn.ADMIN_ASSESSED in quiet_text and dn.check(quiet_view, quiet_text, quiet_html, _quiet()) == []
    assert "reassurance" in dn.check(
        view, text + "\n" + dn.ADMIN_ASSESSED, html, package
    ), "the one reassuring sentence is refused off a quiet verdict"


def test_the_one_link_is_the_public_day_record_and_says_so_and_no_answer_link_exists():
    view, text, html = _note(_quiet(), items=[WRITE])
    assert html.count("<a ") == 1 and 'href="' + SITE + "/data/day/" + DAY.isoformat() + '/"' in html
    assert "The public day record for " + DAY.strftime("%A, %B ") + str(DAY.day) in html and "/respond" not in html + text
    assert "data-respond" not in html and "Suggested today" not in text and "data-rec" not in html


# ══════════════════════════════════════════════════════════════════════════════
# needs-you: the ranking and the escalation ages
# ══════════════════════════════════════════════════════════════════════════════


def test_the_ranking_is_the_fixed_class_order_whatever_order_the_queues_are_read_in():
    saturday = "2031-05-10"
    assert dt.date.fromisoformat(saturday).weekday() == dn.HABITS_WEEKDAY
    items = [
        dn.food_item(_insufficient(food_gap=4)),
        dn.habits_item([("2031-05-08", 2), ("2031-05-09", 1)], saturday),
        dn.pending_writes_item(["2031-05-01", "2031-05-06"], saturday),
        dn.chapter_item([{"week": 9, "day": "2031-05-09"}], saturday),
    ]
    assert [i.key for i in dn.rank(items)] == list(dn.CLASS_ORDER) == [i.key for i in dn.rank(reversed(items))]
    # the chapter draft ranks first when shown but never opens a note; the three opening classes fill the ceiling
    assert [i.key for i in dn.opening_items(items, {})] == [k for k in dn.CLASS_ORDER if k != "chapter_draft"]
    assert len(dn.opening_items(items, {})) == dn.NEEDS_CEILING
    assert dn.habits_item([("2031-05-08", 2)], "2031-05-11") is None, "the habits review keeps its Saturday and exists on no other day"
    assert items[1].what == "3 habit entries to settle from 2 days"
    assert items[2].what == "2 queued writes awaiting your yes or no, the oldest waiting 9 days"


def _days_opened(make, days, key_day=dt.date(2031, 5, 5)):
    """Replay one open item over `days` ages; the ages on which it opens a note, and those it rides along on (as if a
    note were open for another reason every day)."""
    shown: dict = {}
    opened, rode = [], []
    for age in days:
        day = (key_day + dt.timedelta(days=age)).isoformat()
        item = make(day)
        if item is None:
            continue
        if dn.opens(item, shown):
            opened.append(age)
        elif dn.rides_along(item, shown, day):
            rode.append(age)
        else:
            continue
        shown.update({pid: {"stage": stage, "day": day} for pid, _a, stage in item.parts})
    return opened, rode


def test_each_class_has_its_own_policy_and_nothing_reopens_a_note_by_age_alone():
    from coach import pending_writes as pw

    assert {k: v["kind"] for k, v in dn.NEEDS_POLICY.items()} == {
        "pending_writes": "time_sensitive",
        "food_export": "data_quality",
        "habits_to_settle": "weekly_review",
        "chapter_draft": "optional",
    }
    drafted = dt.date(2031, 5, 5)
    # OPTIONAL (owner decision 11, 2026-11-29): a chapter draft NEVER opens a note. With a note open for another
    # reason every day it rides along on the first and then at most weekly
    assert dn.NEEDS_POLICY["chapter_draft"]["stages"] == 0
    opened, rode = _days_opened(lambda day: dn.chapter_item([{"week": 9, "day": drafted.isoformat()}], day), range(0, 30))
    assert opened == [] and rode == [0, 7, 14, 21, 28]
    # first seen a day late: it rides along on that day, never opens one
    assert _days_opened(lambda day: dn.chapter_item([{"week": 9, "day": drafted.isoformat()}], day), range(1, 12)) == ([], [1, 8])
    # TIME-SENSITIVE: a queued write opens when new and once more at the queue's own stale mark; never after, never riding
    assert dn.PENDING_WRITES_STALE_DAYS == pw.DEAD_MAN_DAYS
    opened, rode = _days_opened(lambda day: dn.pending_writes_item([drafted.isoformat()], day), range(0, 30))
    assert opened == [0, dn.PENDING_WRITES_STALE_DAYS] and rode == []
    # WEEKLY REVIEW: habits to settle opens on its Saturday, once, and exists on no other day
    saturday = dt.date(2031, 5, 10)
    opened, rode = _days_opened(lambda day: dn.habits_item([("2031-05-08", 2)], day), range(0, 15), key_day=saturday)
    assert opened == [0, 7, 14] and rode == [], "each Saturday's review is its own, when there is something to settle"
    assert not dn.opens(
        dn.habits_item([("2031-05-08", 2)], saturday.isoformat()), {"habits_to_settle:2031-05-10": {"stage": 0, "day": "2031-05-09"}}
    )
    # DATA QUALITY: the food gap opens when the week is affected and again only when the two-week checks are
    quiet = _quiet()

    def gap_item(gap, complete):
        p = copy.deepcopy(quiet)
        p["streaks"]["S.food_gap"]["days"], p["streaks"]["S.intake_14d"]["n"] = gap, complete
        p["period"]["end"] = (DAY + dt.timedelta(days=gap)).isoformat()  # the data day moves on; the last complete day does not
        return dn.food_item(p)

    shown: dict = {}
    opened = []
    for gap in range(0, 14):
        item = gap_item(gap, max(0, 14 - gap))
        if item is not None and dn.opens(item, shown):
            opened.append(gap)
            shown.update({pid: {"stage": stage, "day": "x"} for pid, _a, stage in item.parts})
    assert opened == [4, 10], "day 4: the week cannot be assessed; day 10: fewer than five complete days in fourteen"
    assert "so the two-week intake checks cannot run" in gap_item(10, 4).what
    # a second draft arriving while one waits opens nothing either; the line counts both, and the weekly limit holds
    two = dn.chapter_item([{"week": 9, "day": "2031-05-05"}, {"week": 10, "day": "2031-05-10"}], "2031-05-10")
    told = {"chapter_draft:2031-05-05": {"stage": 0, "day": "2031-05-05"}}
    assert not dn.opens(two, told) and not dn.opens(two, {})
    assert not dn.rides_along(two, told, "2031-05-10") and dn.rides_along(two, told, "2031-05-12")
    assert two.what == "2 chapter drafts (weeks 9 and 10), the oldest waiting 5 days"


def test_a_chapter_draft_never_opens_a_note_and_rides_along_only_in_one_open_for_another_reason():
    quiet, busy = _quiet(), _cross_domain()
    # new or not, a chapter draft alone sends nothing (owner decision 11: no chapter-only daily notification)
    alone = dn.build(package=quiet, items=[CHAPTER], site_url=SITE)
    assert alone.decision == dn.Decision(False, "no_meaningful_change") and alone.categories == []
    view, text, _html = _note(busy, items=[CHAPTER])
    assert view.decision.reasons == ("significant_change",) and [i.key for i in view.needs] == ["chapter_draft"]
    assert "needs_you" not in view.categories and "1. Chapter draft for week 41, new today." in text
    told = {CHAPTER.parts[0][0]: {"stage": 0, "day": (DAY - dt.timedelta(days=8)).isoformat()}}
    assert dn.build(package=quiet, items=[CHAPTER], last_shown=told, site_url=SITE).decision == dn.Decision(False, "no_meaningful_change")
    view, text, _html = _note(busy, items=[CHAPTER], last_shown=told)
    assert view.decision.reasons == ("significant_change",) and [i.key for i in view.needs] == ["chapter_draft"]
    assert "needs_you" not in view.categories and "Needs you:" in text
    recent = {CHAPTER.parts[0][0]: {"stage": 0, "day": (DAY - dt.timedelta(days=3)).isoformat()}}
    assert not _note(busy, items=[CHAPTER], last_shown=recent)[0].needs, "at most once a week"
    # a time-sensitive item between its two stages does not ride along
    write = dn.pending_writes_item([(DAY - dt.timedelta(days=1)).isoformat()], TODAY)
    seen = {write.parts[0][0]: {"stage": 0, "day": (DAY - dt.timedelta(days=9)).isoformat()}}
    assert not _note(busy, items=[write], last_shown=seen)[0].needs


# ══════════════════════════════════════════════════════════════════════════════
# the run: reads, memory, the snapshot, retention
# ══════════════════════════════════════════════════════════════════════════════

P = "USER#matthew#SOURCE#"


def test_the_package_is_built_as_of_the_send_and_a_replay_cannot_read_what_arrived_later():
    morning = dt.datetime(2031, 5, 12, 17, 3, tzinfo=dt.timezone.utc)  # 10:03 Pacific on the send day
    assert nt.as_of_for("2031-05-11", morning) == morning
    replay = nt.as_of_for("2031-05-11", morning + dt.timedelta(days=3))
    assert replay == ev.as_of_for(dt.date(2031, 5, 11)) and replay.hour == nt.SEND_HOUR_PACIFIC
    with pytest.raises(ValueError):
        nt.as_of_for("not-a-day", morning + dt.timedelta(days=3))


def test_the_snapshot_round_trips_exactly_and_is_far_under_the_item_limit():
    package = _onset()[0]
    fields = nt.snapshot_fields(package)
    assert fields["evidence_hash"] == ep.content_hash(package) and fields["render_version"] == evidence_render.RENDER_VERSION
    assert fields["evidence_schema"] == ep.SCHEMA and fields["evidence_bytes"] == len(ep.package_bytes(package))
    assert fields["evidence_gz_bytes"] < 20_000 < nt.MAX_SNAPSHOT_BYTES < 400_000
    assert nt.snapshot_fields(package) == fields, "the compressed bytes are deterministic too"
    snap = nt.load_snapshot(fields)
    assert snap["package"] == json.loads(ep.package_bytes(package)) and ep.verify_snapshot(snap)
    assert nt.load_snapshot({**fields, "evidence_hash": "0" * 64}) is None and nt.load_snapshot({"evidence_hash": "x"}) is None
    # through the table's own write walker (floats to Decimal), the stored bytes still verify
    stored = bt._ddb({"pk": "p", "sk": "SEND#x", **fields})
    assert ep.verify_snapshot(nt.load_snapshot(stored)) and "as_of_limited_sources" in stored


def test_memory_is_read_from_the_run_rows():
    sends = [
        {
            "sk": "SEND#2031-05-01",
            "note_shown": ["old"],
            "evidence_said": [{"id": "trend:weight_rate", "level": "a", "last_said": "2031-05-01"}],
        },
        {
            "sk": "SEND#2031-05-08",
            "note_shown": ["aa"],
            "needs_shown": [{"id": "pending_writes:2031-05-08", "age": 0, "stage": 0}],
        },
        {"sk": "SEND#2031-05-09", "suppressed": True},
        {"sk": "SEND#2031-05-10", "needs_shown": [{"id": "pending_writes:2031-05-08", "age": 3, "stage": 1}], "evidence_said": []},
    ]
    live = nt.memory(sends, "2031-05-11")
    assert live["shown"] == {"aa"} and live["needs"] == {"pending_writes:2031-05-08": {"stage": 1, "day": "2031-05-10"}}
    assert [s["id"] for s in live["said"]] == ["trend:weight_rate"]


def test_retention_removes_the_bytes_past_one_hundred_and_twenty_days_and_never_the_row():
    tbl = t._dbb.FakeTable()
    assert nt.SNAPSHOT_RETENTION_DAYS == 120
    nt.prune_snapshots(tbl, P + "brief_trial", "2031-05-11", logging.getLogger("t"))
    keys = [u["Key"]["sk"] for u in tbl.updates]
    assert keys[0] == "SEND#2031-01-10" and len(keys) == nt.PRUNE_SPAN_DAYS and keys[-1] == "SEND#2031-01-04"
    for u in tbl.updates:
        assert u["UpdateExpression"].startswith("REMOVE evidence_gz") and u["ConditionExpression"] == "attribute_exists(evidence_gz)"
    assert not tbl.puts, "nothing is deleted and no row is created"


# ══════════════════════════════════════════════════════════════════════════════
# the handler: markers, the suppressed-run row, retention, the switch
# ══════════════════════════════════════════════════════════════════════════════


@pytest.fixture
def env(handler_env):
    r = t.computed_row(acwr=t.Decimal("1.05"), acwr_zone="safe", acwr_alert=False)
    handler_env["table"].store[(r["pk"], r["sk"])] = r
    t._seed(handler_env["table"].store)
    return handler_env


def _use(monkeypatch, package):
    monkeypatch.setattr(nt, "build_package", lambda *a, **k: package)


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.messages: list = []

    def emit(self, record):
        self.messages.append(record.getMessage())


@pytest.fixture
def log():
    """The handler's own log lines, read from a handler on its logger (the structured logger does not propagate)."""
    h = _Lines()
    t.brief.logger.addHandler(h)
    yield h.messages
    t.brief.logger.removeHandler(h)


def _lines(log, head):
    return [m for m in log if m.startswith(head)]


def _both(log, *heads):
    return [_lines(log, h) for h in heads]


def _ledger(env):
    return [p for p in env["table"].puts if str(p.get("pk", "")).endswith("email_log#daily_brief")]


def test_a_quiet_day_sends_no_email_logs_the_suppressed_marker_and_still_writes_the_run_row(env, monkeypatch, log):
    _use(monkeypatch, _quiet())
    assert t._run(env, "exception_note") is None and env["ses"].sent == []
    day = t._dbb.YESTERDAY
    marker, sent_lines = _both(log, bt.RUN_MARKER, "Sent: ")
    assert marker == [f"MORNING-BRIEF-RUN outcome=suppressed reason=no_meaningful_change variant=exception_note data_day={day}"]
    assert not sent_lines, "the send line is the dead-man's other term: a suppressed run must not write it"
    row = t._sends(env)[-1]
    assert row["sk"] == "SEND#" + day and row["variant"] == "exception_note" and row["format_version"] == dn.FORMAT_VERSION
    assert row["suppressed"] is True and row["outcome"] == "suppressed" and row["reason_class"] == "no_meaningful_change"
    assert row["verdict"] == "no_meaningful_change" and row["score"] == 0 and row["total_html_chars"] == 0
    assert row["evidence_hash"] == ep.content_hash(_quiet()) and "decided_at" in row and "sent_at" not in row
    assert ep.verify_snapshot(nt.load_snapshot(row)), "the suppressed run's evidence is replayable too"
    # the run is recorded as complete (replay guard, status page), marked as a run with no letter
    assert [p.get("outcome") for p in _ledger(env)] == ["suppressed"] and _ledger(env)[0]["period_key"] == day
    assert not [x for x in env["table"].puts if x.get("sk") == "SWITCH#format"], "the run reads the switch and never writes it"


def test_a_material_day_sends_the_note_logs_the_sent_marker_and_records_what_it_said_as_ids(env, monkeypatch, log):
    package = _onset(sick=False)[0]
    _use(monkeypatch, package)
    sent = t._run(env, "exception_note")["Content"]["Simple"]
    html, text = sent["Body"]["Html"]["Data"], sent["Body"]["Text"]["Data"]
    assert dn.ACK_WORDS in text and "THE BRIEF" not in html and 'data-note-lead="event"' in html and 'data-lead="' not in html
    assert sent["Subject"]["Data"].startswith("Morning Brief | ") and sent["Subject"]["Data"].endswith("| A recorded event")
    marker, sent_lines = _both(log, bt.RUN_MARKER, "Sent: ")
    assert marker == ["MORNING-BRIEF-RUN outcome=sent variant=exception_note data_day=" + t._dbb.YESTERDAY] and len(sent_lines) == 1
    row = t._sends(env)[-1]
    assert row["suppressed"] is False and row["outcome"] == "sent" and row["reason_class"] == "contextual_event" and row["score"] == 2
    assert "shadow_eligible" not in row and row["model_eligible"] is False and row["lead_kind"] == "event" and "sent_at" in row
    assert {e["id"].split(":")[0] for e in row["evidence_said"]} == {"context"} and row["check_violations"] == []
    assert row["words"] <= dn.WORD_TARGET and row["over_word_target"] is False and ep.verify_snapshot(nt.load_snapshot(row))
    # ids, hashes and counts only: no sentence of the note is copied onto the row
    flat = json.dumps({k: v for k, v in row.items() if k != "evidence_gz"}, default=str)
    assert "Recorded for" not in flat and "not compared" not in flat
    assert [p.get("outcome") for p in _ledger(env)] == [None]


def test_a_chapter_draft_alone_sends_nothing_and_rides_along_once_a_week_in_a_note_open_for_another_reason(env, monkeypatch):
    _use(monkeypatch, _quiet())
    p = t.brief.USER_PREFIX
    env["table"].store[(p + "chronicle", "DATE#" + t._dbb.YESTERDAY)] = {
        "pk": p + "chronicle",
        "sk": "DATE#" + t._dbb.YESTERDAY,
        "status": "draft",
        "week_number": t.Decimal("7"),
        "title": "SYNTHETIC-TITLE",
    }
    # owner decision 11: a new chapter draft never opens a note by itself
    assert t._run(env, "exception_note") is None and env["ses"].sent == []
    quiet_row = t._sends(env)[-1]
    assert quiet_row["reason_class"] == "no_meaningful_change" and quiet_row["needs_open"] == ["chapter_draft"]
    assert "needs_shown" not in quiet_row
    # a note open for another reason carries it as one line, and the row records that it was shown
    onset = copy.deepcopy(_onset(sick=False)[0])
    onset["period"]["end"] = t._dbb.YESTERDAY  # the handler's data day, so the weekly limit is measured on one calendar
    _use(monkeypatch, onset)
    sent = t._run(env, "exception_note")["Content"]["Simple"]
    assert "1. Chapter draft for week 7, waiting 1 day." in sent["Body"]["Text"]["Data"] and "SYNTHETIC-TITLE" not in json.dumps(sent)
    row = t._sends(env)[-1]
    assert row["needs_shown"] == [{"id": "chapter_draft:" + t._dbb.YESTERDAY, "age": 1, "stage": 0}]
    assert row["reason_class"] == "contextual_event" and row["trigger_categories"] == ["event"]
    # a later run that reads that row as an earlier day's: inside the week, the draft does not ride along again
    prior = {**row, "sk": "SEND#" + bt.shift_day_key(t._dbb.YESTERDAY, -1)}
    env["table"].store[(prior["pk"], prior["sk"])] = prior
    again = t._run(env, "exception_note")["Content"]["Simple"]["Body"]["Text"]["Data"]
    assert "Chapter draft" not in again and not t._sends(env)[-1].get("needs_shown")


def test_a_failure_is_never_silence_the_notice_goes_out_and_the_failed_marker_is_logged(env, monkeypatch, log):
    monkeypatch.setattr(nt, "build_package", lambda *a, **k: (_ for _ in ()).throw(KeyError("synthetic")))
    sent = t._run(env, "exception_note", expect_raise=True)["Content"]["Simple"]
    assert bc.FALLBACK_LEAD in sent["Body"]["Html"]["Data"] and "THE BRIEF" not in sent["Body"]["Html"]["Data"]
    row = t._sends(env)[-1]
    assert row["variant"] == "exception_note" and row["fallback"] is True and row["fallback_reason"] == "render:KeyError"
    assert row["outcome"] == "failed" and row["suppressed"] is False and row["format_version"] == dn.FORMAT_VERSION
    assert _lines(log, bt.RUN_MARKER) == [
        "MORNING-BRIEF-RUN outcome=failed reason=render variant=exception_note data_day=" + t._dbb.YESTERDAY
    ]
    # a note that would break a hard rule is a failure too, never a send
    log.clear()
    monkeypatch.setattr(nt, "build_package", lambda *a, **k: _onset(sick=False)[0])
    monkeypatch.setattr(dn, "ACK_CLOSE", "Nothing material changed.")
    assert bc.FALLBACK_LEAD in t._run(env, "exception_note", expect_raise=True)["Content"]["Simple"]["Body"]["Html"]["Data"]
    assert t._sends(env)[-1]["fallback_reason"] == "check:reassurance" and _lines(log, bt.RUN_FAILED)


def test_a_sick_day_gets_the_note_under_this_variant_and_the_recovery_email_under_every_other(env, monkeypatch, log):
    from health import sick_day_checker

    monkeypatch.setattr(sick_day_checker, "check_sick_day", lambda *a, **k: {"reason": ev.SECRET_REASON})
    _use(monkeypatch, _onset(sick=True)[0])
    legacy = t._run(env, "compact")["Content"]["Simple"]
    assert "Recovery Day" in legacy["Subject"]["Data"] and set(legacy["Body"]) == {"Html"} and not t._sends(env)
    assert not _evidence_updates(env) and not env["table"].updates, "another variant builds no package and writes no evidence"
    log.clear()
    sent = t._run(env, "exception_note")["Content"]["Simple"]
    text = sent["Body"]["Text"]["Data"]
    assert "Because of a sick day, steps is not compared with your baseline" in text and dn.ACK_CLOSE in text
    assert "Recovery Day" not in sent["Subject"]["Data"] and ev.SECRET_REASON not in json.dumps(sent), "the stored reason is never printed"
    assert "Rest" not in text and "%" not in text, "no raw score is shown on a day nothing is compared"
    row = t._sends(env)[-1]
    assert row["variant"] == "exception_note" and row["reason_class"] == "contextual_event" and ep.verify_snapshot(nt.load_snapshot(row))
    assert _lines(log, bt.RUN_MARKER) == ["MORNING-BRIEF-RUN outcome=sent variant=exception_note data_day=" + t._dbb.YESTERDAY]
    assert len(_lines(log, "Recovery brief sent: ")) == 1, "the dead-man's existing sick-day term still counts this send"


def test_an_exception_that_escapes_the_handler_logs_the_failed_marker_and_still_raises(env, monkeypatch, log):
    monkeypatch.setattr(t.brief, "fetch_profile", lambda: (_ for _ in ()).throw(RuntimeError("synthetic")))
    with pytest.raises(RuntimeError):
        t.brief.lambda_handler({"force_send": True}, None)
    assert _lines(log, bt.RUN_MARKER) == ["MORNING-BRIEF-RUN outcome=failed reason=exception:RuntimeError variant=off data_day="]
    assert t.brief.lambda_handler({"healthcheck": True}, None) == {"statusCode": 200, "body": "ok"}


def test_a_dry_run_of_a_quiet_day_records_nothing_and_logs_no_marker(env, monkeypatch, log):
    _use(monkeypatch, _quiet())
    env["table"].store[t.SWITCH_KEY] = {"pk": t.SWITCH_KEY[0], "sk": t.SWITCH_KEY[1], "value": "exception_note"}
    out = t.brief.lambda_handler({"dry_run": True}, None)
    assert "suppressed (no_meaningful_change), no email" in out["body"] and env["ses"].sent == []
    marker, dry = _both(log, bt.RUN_MARKER, "[DRY_RUN] would have sent nothing")
    assert not marker and dry and not _ledger(env) and not t._sends(env)


def _evidence_updates(env):
    return [u for u in env["table"].updates if "evidence_hash" in (u.get("ExpressionAttributeNames") or {}).values()]


def test_no_other_variant_builds_the_package_or_writes_evidence_and_the_trial_switch_is_gone(env, monkeypatch):
    """The shadow trial is cancelled (owner, 2026-11-29): the capture-only switch and its `shadow_*` fields were
    removed, so a run of any other variant reads no capture switch, builds no package, makes no model call and
    writes nothing beyond what it always wrote. Retention runs under the note variant only."""
    built = MagicMock(side_effect=AssertionError("another variant must not build the package"))
    monkeypatch.setattr(nt, "build_package", built)
    from ai import bedrock_client

    model = MagicMock(side_effect=AssertionError("no model call"))
    monkeypatch.setattr(bedrock_client, "invoke", model)
    env["table"].store[(t.brief.USER_PREFIX + "brief_trial", "SWITCH#evidence_capture")] = {"value": "on"}  # a stale word: inert
    for variant in ("compact", None):
        env["table"].updates.clear()
        t._run(env, variant)
        assert not _evidence_updates(env) and not [u for u in env["table"].updates if "evidence_gz" in u.get("UpdateExpression", "")]
    assert built.call_count == 0 and model.call_count == 0
    assert not hasattr(nt, "capture") and not hasattr(nt, "CAPTURE_SK") and not hasattr(dn, "shadow_eligible")
    assert not hasattr(bt, "capture_after_send")


def test_an_exception_inside_retention_cannot_change_the_send(env, monkeypatch, log):
    package = _cross_domain()
    _use(monkeypatch, package)
    before = t._run(env, "exception_note")
    monkeypatch.setattr(nt, "prune_snapshots", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("synthetic retention failure")))
    assert t._run(env, "exception_note") == before
    assert _lines(log, "exception note: snapshot retention failed (the brief is unaffected): RuntimeError")


def test_the_note_path_imports_no_model_client():
    import ast

    root = os.path.join(os.path.dirname(__file__), "..", "lambdas")
    for rel in (
        "emails/brief_note_trial.py",
        "intelligence/daily_note.py",
        "intelligence/evidence_render.py",
        "intelligence/evidence_reads.py",
    ):
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module} | {
            a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
        }
        assert not {n for n in names if n == "ai" or n.startswith("ai.") or "bedrock" in n or n.startswith("ses")}, rel


def test_the_new_variant_is_its_own_exact_word_and_never_a_default():
    assert brief_hybrid.SWITCH_NOTE == "exception_note" and brief_hybrid.SWITCH_VALUES[-1] == "exception_note"
    tbl = t._dbb.FakeTable()
    for raw in (None, "", "note", "exception note", "EXCEPTION_NOTES", ["exception_note"], {"value": "exception_note"}):
        tbl.store[t.SWITCH_KEY] = {"pk": t.SWITCH_KEY[0], "sk": t.SWITCH_KEY[1], "value": raw}
        assert bt.read_switch(tbl, t.brief.USER_PREFIX) == "off", raw
    tbl.store[t.SWITCH_KEY]["value"] = " Exception_Note "
    assert bt.read_switch(tbl, t.brief.USER_PREFIX) == "exception_note"
    root = os.path.join(os.path.dirname(__file__), "..", "lambdas")
    for rel in ("emails/brief_note_trial.py", "intelligence/daily_note.py"):
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            src = fh.read()
        assert "put_item" not in src and "SWITCH_SK" not in src and "delete_item" not in src, rel


# ══════════════════════════════════════════════════════════════════════════════
# `compact` is byte for byte what it was (golden, rendered from main before #6394)
# ══════════════════════════════════════════════════════════════════════════════


def _compact_cases():
    band = {"floor_lb_wk": 1.17, "ceiling_lb_wk": 2.63}  # synthetic
    quiet = t._view(data=t._quiet_data(), guidance=[])
    busy = t._view()
    data = t._quiet_data()
    status = t._status(data, weekly_rate_lbs=-3.3, rate_ci_low=-3.8, rate_ci_high=-2.8)
    full = tr.weight_rate_item(status, band, False)
    pointer = tr.apply_cadence(
        [tr.weight_rate_item(status, band, False)],
        [{"sk": "SEND#" + bt.shift_day_key(t.DAY, -1), "trend_notes": [{"key": "weight_rate", "sig": "faster:firm", "full": True}]}],
        t.DAY,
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
            site_url=t.SITE,
            persona=t.PERSONA,
            trends=tuple(items),
        )

    return {"quiet": quiet, "busy": busy, "trend_full": trend_view([full]), "trend_pointer": trend_view(pointer)}


def test_the_compact_variant_renders_byte_for_byte_what_main_rendered():
    with open(GOLDEN, encoding="utf-8") as fh:
        golden = json.load(fh)
    cases = _compact_cases()
    assert sorted(golden["cases"]) == sorted(cases)
    for name, view in cases.items():
        got = {"subject": bc.subject(view, t.SHORT), "text": bc.render_text(view, t.SHORT), "html": bc.render_html(view, t.SHORT)}
        want = golden["cases"][name]
        for part in ("subject", "text"):
            assert got[part] == want[part], name + " " + part
        assert hashlib.sha256(got["html"].encode("utf-8")).hexdigest() == want["html_sha256"], name + " html"
        assert len(got["html"]) == want["html_chars"]
        codes = sorted(
            {v.code for v in bb.check(got["html"], got["text"], persona_names=t.PERSONA, pending_inputs=tuple(view.pending_inputs))}
        )
        assert codes == want["budget_codes"], name + " budget reading"
    assert bc.WORD_CEILING == 250 and bc.FORMAT_VERSION == "compact-v1"


def test_the_compact_send_is_unchanged_by_the_new_variant_and_gains_only_the_marker_line(env, monkeypatch, log):
    before = t._run(env, "compact")["Content"]["Simple"]
    assert _lines(log, bt.RUN_MARKER) == ["MORNING-BRIEF-RUN outcome=sent variant=compact data_day=" + t._dbb.YESTERDAY]
    row = t._sends(env)[-1]
    assert "sent_at" in row and "suppressed" not in row and "outcome" not in row and "evidence_hash" not in row
    _use(monkeypatch, _quiet())
    assert t._run(env, "exception_note") is None
    after = t._run(env, "compact")["Content"]["Simple"]
    assert after["Body"] == before["Body"] and after["Subject"] == before["Subject"]
    assert 'data-lead="' in after["Body"]["Html"]["Data"] and "data-note-lead" not in after["Body"]["Html"]["Data"]
    assert [p.get("outcome") for p in _ledger(env)] == [None, "suppressed", None]
