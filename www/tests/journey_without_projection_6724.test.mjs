// #6724 — the Journey with no goal date and no pace, and a program week that spans New Year.
import test from "node:test";
import assert from "node:assert/strict";
import { chapterMeta, rangeInWords } from "../src/lib/format.js";
import { journeyCaption, nearForecast, paceBar, projectionWords } from "../src/lib/journey.js";

const J = { projected_goal_date: "2027-07-25", projected_goal_date_earliest: "2027-07-09", projected_goal_date_latest: "2027-08-28", days_to_goal: 207, goal_weight_lbs: 185, start_date: "2026-09-06" };
const NONE = { ...J, projected_goal_date: null, projected_goal_date_earliest: null, projected_goal_date_latest: null, days_to_goal: null };

test("a goal date is given with its range, or its absence is explained", () => {
  assert.deepEqual(projectionWords(J), { date: "25 July 2027", note: "185 lb if the pace holds · range 9 Jul to 28 August 2027 · 207 days" });
  assert.equal(projectionWords(NONE).date, null);
  assert.match(projectionWords(NONE).note, /21 days/);
  assert.doesNotMatch(JSON.stringify(projectionWords(NONE)), /undefined|NaN/);
});

test("an open-ended range names no latest date", () => {
  const w = projectionWords({ ...J, projected_goal_date_latest: null });
  assert.equal(w.note, "185 lb if the pace holds · 9 Jul at the earliest, no latest date · 207 days");
});

test("no interval is no pace bar", () => {
  assert.equal(paceBar({ weekly_rate_lbs: null, weekly_rate_ci_low: null, weekly_rate_ci_high: null }), null);
  assert.ok(paceBar({ weekly_rate_lbs: -2, weekly_rate_ci_low: -2.5, weekly_rate_ci_high: -1.5 }).bar > 0);
});

test("the caption describes a projection only when one is drawn", () => {
  const o = { days: [{ date: "2026-09-06", value: 300 }], range: null, frame: "distance", show: { projection: true, mean: true }, markers: [] };
  assert.match(journeyCaption({ ...o, journey: J }), /wedge/);
  assert.doesNotMatch(journeyCaption({ ...o, journey: NONE }), /wedge/);
});

test("a week that spans New Year carries both years, short and long", () => {
  assert.equal(rangeInWords("2026-12-27", "2027-01-02", { short: true }), "27 Dec 2026 – 2 Jan 2027");
  assert.equal(chapterMeta({ status: "draft", week: 17, week_start: "2026-12-27", week_end: "2027-01-02" }).windowShort, "program week 27 Dec 2026 – 2 Jan 2027");
  assert.equal(rangeInWords("2026-09-30", "2026-10-06", { short: true }), "30 Sep – 6 Oct");
});

test("the next weigh-in is forecast only from a recent one", () => {
  const forecasts = [{ horizon_days: 1, point: 275.5, lo: 273.9, hi: 277.1 }, { horizon_days: 7, point: 275.5, lo: 271.5, hi: 279.6 }];
  const fresh = nearForecast({ forecasts, silent_days: 2, last_weighin_date: "2026-12-19" });
  assert.deepEqual([fresh.tomorrow, fresh.week], ["275.5 lb · 80% range 273.9 to 277.1", "275.5 lb · 80% range 271.5 to 279.6"]);
  // 11 days of silence: a one-day-ahead range drawn from an 11-day-old reading claims a precision it does not have
  const old = nearForecast({ forecasts, silent_days: 11, last_weighin_date: "2026-12-19" });
  assert.deepEqual([old.tomorrow, old.week], ["not shown", "not shown"]);
  assert.match(old.note, /last weigh-in was 19 December 2026/);
  assert.equal(nearForecast({ forecasts: [], silent_days: 0, last_weighin_date: "2026-12-19" }).tomorrow, "not served");
});
