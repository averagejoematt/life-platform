// A count and the period printed beside it must cover the same days. /api/journey serves two periods: weighin_count and day_n
// run from the start day; weighin_span_days covers only the recent readings behind the weekly rate. /data/physical/ joined the
// first to the third and read "94 weigh-ins in 18 days" (live 2026-12-30).
import "./support/loader.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";

if (typeof globalThis.window === "undefined") {
  const noop = () => {};
  globalThis.document = { readyState: "complete", body: {}, addEventListener: noop, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] };
  globalThis.window = { document: globalThis.document, addEventListener: noop, removeEventListener: noop, requestAnimationFrame: (cb) => setTimeout(cb, 0) };
}
const { weightFoldLine } = await import("../../site/assets/js/evidence_body.js");

const J = {
  current_weight_lbs: 275.7, lost_lbs: 51.6, start_weight_lbs: 327.3, started_date: "2026-09-06",
  last_weighin_date: "2026-12-19", weighin_count: 94, weighin_span_days: 18, day_n: 116,
};

/** Counts printed against a period too short to hold them: at most one counted weigh-in a day. */
const impossible = (text) => [...text.matchAll(/(\d+) weigh-ins (?:in|over) (\d+) days/g)].filter(([, n, days]) => Number(n) > Number(days)).map((m) => m[0]);

test("the weigh-in count is printed with its own period", () => {
  const line = weightFoldLine(J, "2026-12-30");
  assert.match(line, /, 94 weigh-ins in 116 days\.$/);
  assert.deepEqual(impossible(line), []);
});

test("with no day count served, no period is claimed", () => {
  assert.match(weightFoldLine({ ...J, day_n: null }, "2026-12-30"), /, 94 weigh-ins so far\.$/);
});

test("control: the sentence that was live is caught", () => {
  assert.deepEqual(impossible("down 51.6 lb from 327.3 on Sunday, September 6, 94 weigh-ins in 18 days."), ["94 weigh-ins in 18 days"]);
});

test("no page script joins the whole-experiment count to the recent span in one sentence", () => {
  const dir = new URL("../../site/assets/js/", import.meta.url);
  const joined = (src) => /weighin_count\b[^\n]{0,40}weigh-ins[^\n]{0,30}weighin_span_days/.test(src);
  assert.ok(joined("`, ${j.weighin_count} weigh-ins in ${j.weighin_span_days} days`"), "control: the old line is caught");
  const files = readdirSync(dir).filter((f) => f.endsWith(".js"));
  assert.ok(files.length > 20);
  assert.deepEqual(files.filter((f) => joined(readFileSync(new URL(f, dir), "utf8"))), []);
});
