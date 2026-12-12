// tests/js/wrong_obit_dates_6242.test.mjs — an obituary card names BOTH of its days (#6242).
//
// /method/wrong/ printed one bare date per card — the day the call was GRADED. A late
// re-grade read as a call made weeks after the reading that refuted it ("REFUTED ·
// 2026-10-11 … measured on September 13"; the call was made 2026-09-12). The header now
// prints `called <called_on> · graded <date>`. Synthetic values; pure string assertions.
import "./support/loader.mjs";
import test from "node:test";
import assert from "node:assert/strict";

const { renderWrong, wrongObitHead } = await import("../../site/assets/js/evidence_intelligence.js");

const OBIT = {
  id: "abc123def456",
  date: "2026-10-11",
  called_on: "2026-09-12",
  coach: "physical",
  believed: "recovery score would come in at 50 ±10",
  number: "recovery score measured 80 on September 13 — the call was 50 ±10",
  what_changed: "It landed 30 from the call, outside the ±10 band.",
  permalink: "/moments/wrong/abc123def456/",
};

test("the header labels the call day and the grading day", () => {
  const head = wrongObitHead(OBIT);
  assert.match(head, /refuted<\/span> · called 2026-09-12 · graded 2026-10-11 · physical$/);
});

test("the rendered card carries the labeled header, never the bare grading date", () => {
  const out = renderWrong({ obituaries: [OBIT], validator: {}, predictions: {} });
  assert.match(out, /called 2026-09-12 · graded 2026-10-11 · physical/);
  // the pre-#6242 shape: the grading day printed bare right after the verdict
  assert.doesNotMatch(out, /refuted<\/span> · 2026-10-11 ·/);
});

test("a card without called_on still labels its date as the grading day", () => {
  const { called_on, ...noCall } = OBIT;
  void called_on;
  assert.match(wrongObitHead(noCall), /refuted<\/span> · graded 2026-10-11 · physical$/);
  assert.doesNotMatch(wrongObitHead(noCall), /called/);
});

test("header values are escaped", () => {
  assert.doesNotMatch(wrongObitHead({ ...OBIT, coach: "<b>x</b>" }), /<b>x<\/b>/);
});
