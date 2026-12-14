// The structured prediction record's page words (#6408): lib/structured.js places the producer's figures in the
// approved wording and renders nothing while the record is dark. Synthetic values only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { earlierBlock, homeBand, isSealed, ledgerRounds, liveRecord, roomEntryWords, systemBlock } from "../src/lib/structured.js";

const fixture = JSON.parse(readFileSync(new URL("../content/fixtures/structured.json", import.meta.url), "utf8"));

test("dark: every section is null", () => {
  for (const doc of [null, undefined, {}, { state: "off" }, { state: "ok" }]) {
    assert.equal(liveRecord(doc), null);
    assert.equal(homeBand(doc, "4 Jan"), null);
    assert.equal(systemBlock(doc, "4 January"), null);
    assert.equal(earlierBlock(doc, "6 September", "4 January"), null);
    assert.deepEqual(ledgerRounds(doc), []);
  }
});

test("before 12 scored rounds: counts only, no result sentence, and the too-early words", () => {
  const b = systemBlock(fixture, "4 January 2027");
  assert.equal(b.early, true);
  assert.deepEqual(b.families, []);
  assert.match(b.earlyText, /^1 of 12 rounds\. It is too early to say/);
  assert.match(homeBand(fixture, "4 Jan").status, /^1 weekly round so far\. Too early to say/);
  assert.equal(b.references[0].label, "Recovery, each day");
});

test("from 12: one exploratory sentence per primary family, carried, never rewritten", () => {
  const words = "Exploratory. Recovery, each day: in 12 weekly rounds the forecaster's loss was 5% lower than the forecast engine's.";
  const doc = { ...fixture, rounds: { ...fixture.rounds, scored: 12 }, families: [{ family: "recovery_daily", evidence: "exploratory", words }] };
  const b = systemBlock(doc, null);
  assert.deepEqual(b.families, [words]);
  assert.equal(b.earlyText, null);
});

test("the ledger shows a sealed question's commitment and never its answer", () => {
  const rows = ledgerRounds(fixture);
  assert.equal(rows.length, 1);
  const sealed = rows[0].questions.filter((q) => q.sealed);
  assert.equal(sealed.length, 3);
  for (const q of sealed) {
    assert.match(q.hash, /^[0-9a-f]{64}$/);
    assert.equal("answer" in q, false);
  }
  assert.equal(isSealed({ blinded: true, status: "open" }), true);
  assert.equal(isSealed({ blinded: true }), true, "a projected read without a status stays sealed");
  assert.equal(isSealed({ blinded: true, status: "resolved" }), false);
});

test("method 1 disclosures render only with their rebuilt figures", () => {
  assert.equal(earlierBlock(fixture, "6 September 2026", "4 January 2027").disclosures.length, 2);
  const pending = { ...fixture, method_1: { state: "figures_pending" } };
  assert.equal(earlierBlock(pending, null, null).disclosures.length, 0);
});

test("the Coaching Room entry presents method 1 as preserved, with no hit-rate headline", () => {
  const w = roomEntryWords(fixture, "2026-09-06", fixture.since);
  assert.match(w.label, /earlier experiment \(method 1\), preserved/);
  assert.match(w.text, /preserved in full with its documented methodological limitations/);
  assert.doesNotMatch(`${w.label} ${w.text}`, /\d+ of \d+|right\b.*guess|better than a guess/);
  assert.equal(roomEntryWords(null, null, null), null);
});
