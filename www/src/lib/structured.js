// The structured prediction record, method 2 (#6408): the words of the approved page proposal around figures the
// snapshot's structured.json carries (/api/calibration `method_2`, as served). Pure; proven in
// tests/structured.test.mjs.
//
// Requirement A (www/README.md): nothing here divides, sums or estimates. Every count, interval and exploratory
// sentence is the producer's; this module only places it in the approved wording, and says "not served" when a figure
// is absent. With no structured.json (the record is dark) every function returns null and every section renders
// nothing.
//
// The page rules it carries (the proposal, sections A, B, C, F): two records, never one total; method 2 first; no
// skill figure and no percentage before 12 scored rounds; from 12, one exploratory sentence per primary family, never
// better / worse / the same; the earlier experiment (method 1) is presented as preserved with its limitations, never
// by its hit rate; a sealed question shows its question, its resolution day and its commitment only.

import { dayInWords } from "./format.js";

const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const isInt = (v) => Number.isInteger(v) && v >= 0;
const rounds = (n) => `${n} weekly round${n === 1 ? "" : "s"}`;

/** The record when it is live and well formed; else null (dark, absent or malformed — render nothing). */
export function liveRecord(doc) {
  if (!doc || typeof doc !== "object" || doc.state !== "ok") return null;
  if (!doc.rounds || !isInt(doc.rounds.filed) || !isInt(doc.rounds.scored) || !Array.isArray(doc.groups)) return null;
  return doc;
}

/** The homepage band (proposal A). */
export function homeBand(doc, sinceWords) {
  const d = liveRecord(doc);
  if (!d) return null;
  const r = d.rounds;
  return {
    label: `The prediction experiment, method 2${sinceWords ? ` since ${sinceWords}` : ""}`,
    title: "Does AI add anything to a statistical forecast?",
    lede: "Each Monday one AI forecaster answers the same dated questions about my week, in numbers. Statistical reference forecasts answer them too. Code scores them all against what happened.",
    status:
      r.scored < r.needed_for_report
        ? `${rounds(r.scored)} so far. Too early to say: the first, exploratory comparison is made at ${r.needed_for_report}.`
        : `${rounds(r.scored)} so far. The comparison is exploratory: one person, one season, one model version.`,
    earlier: "An earlier experiment, drawn from the coaches' commentary, is preserved with its limitations documented.",
    earlierLink: "The earlier experiment and its full record →",
  };
}

/** Block 1 of /system/ Depth 2 (proposal B): intro, references table, counts, and the families' sentences. */
export function systemBlock(doc, sinceWords) {
  const d = liveRecord(doc);
  if (!d) return null;
  const r = d.rounds;
  const early = r.scored < r.needed_for_report;
  const counts = d.groups.map((g) => ({
    label: g.label,
    resolved: isInt(g.resolved) ? String(g.resolved) : "not served",
    void: isInt(g.void) ? String(g.void) : "not served",
    held: isInt(g.covered) && isInt(g.coverage_of) ? `${g.covered} of ${g.coverage_of}` : "not served",
  }));
  const families = (d.families || []).map((f) => f && f.words).filter((w) => typeof w === "string" && w.trim());
  return {
    heading: `Structured predictions (method 2)${sinceWords ? `, since ${sinceWords}` : ""}`,
    intro: `One forecaster. ${d.questions_per_round} fixed questions a week, answered as an 80% range or a probability before the week starts. The forecaster is shown the statistical reference forecasts for each question and the experiment tests whether it adds anything to them. Every forecast here that is not sealed is one I can read too, and reading it may change what I do.`,
    references: (d.references || []).map((x) => ({ label: x.label, refs: (x.references || []).join("; ") })),
    referencesNote: "The evidence is counted in weekly rounds. The table's question counts say how much was asked, not how much is known.",
    counts,
    early,
    earlyText: early
      ? `${r.scored} of ${r.needed_for_report} rounds. It is too early to say anything about how these forecasts compare with the references.`
      : null,
    missedText: `Missed rounds: ${r.missed}.`,
    sealedText: `Three questions about things I can move myself (weight change, protein, lifting days) are sealed until they resolve, from me as well as from you: ${isInt(d.sealed_now) ? d.sealed_now : "not served"} sealed now. Each sealed answer has a hash published the day it was filed; when it resolves, the answer and the key to check the hash are published with it.`,
    families: early ? [] : families,
    shakedownText: r.shakedown > 0 ? `${r.shakedown} round${r.shakedown === 1 ? " was" : "s were"} filed as a shakedown and ${r.shakedown === 1 ? "is" : "are"} in no figure.` : null,
    modelText: d.segment && d.segment.model_id ? `Model: ${d.segment.model_id}, prompt ${d.segment.prompt_version}. A change of either starts a new count.` : null,
  };
}

/** Block 2 of /system/ Depth 2 and the ledger's method 1 heading (proposals B, C, E). */
export function earlierBlock(doc, startWords, cutoverWords) {
  const d = liveRecord(doc);
  if (!d) return null;
  const m = d.method_1 || {};
  const ok = m.state === "ok" && [m.number_calls, m.repeating_engine, m.ever_graded, m.removed, m.removed_wrong, m.removed_right, m.now_n].every(isInt) && isNum(m.first_pct) && isNum(m.now_pct);
  return {
    heading: `An earlier experiment (method 1)${startWords ? `, ${startWords}` : ""}${cutoverWords ? ` to ${cutoverWords}` : ""}, preserved`,
    ledgerHeading: `Method 1: predictions drawn from the coaches' commentary${cutoverWords ? `, closed ${cutoverWords}` : ""}`,
    text: `From ${startWords || "the start"} to ${cutoverWords || "the change of method"} predictions were drawn from the coaches' written commentary and graded right or wrong. That experiment is kept in full: every call, its original grade, every exclusion and correction with its reason, and its later grades. It had two methodological limitations, set out below. It is not comparable with method 2 and is never added to it. Calls still open on ${cutoverWords || "the change of method"} are graded under the rules they were filed with.`,
    disclosures: ok
      ? [
          {
            title: "Repetition of the platform's statistical forecasts.",
            text: `Most of the number predictions in this record were not independent of the platform's own statistics. Of ${m.number_calls} graded number calls drawn from the coaches' commentary, ${m.repeating_engine} stated the same figure that the platform's statistical forecast had given that day. The coaches were shown that forecast when they wrote.`,
          },
          {
            title: "Retrospective selection of the graded predictions.",
            text: `The set of graded predictions was chosen after the outcomes were known. ${m.ever_graded} public calls were at some point graded right or wrong. ${m.removed} of them were later removed from the graded set under rules written afterwards: ${m.removed_wrong} that had been graded wrong and ${m.removed_right} that had been graded right. As first graded ${m.first_pct}% were right; of the ${m.now_n} graded now, ${m.now_pct}%. Neither figure is a fair summary of this experiment. Every original grade is kept and every change is recorded with its reason. (As of ${m.as_of}.)`,
          },
        ]
      : [],
  };
}

/** One ledger row per round, newest first (proposal C), with its questions. A sealed question: its question, the day
 *  it resolves and its commitment hash only. */
export function ledgerRounds(doc) {
  const d = liveRecord(doc);
  if (!d) return [];
  const rec = d.record || {};
  const byRound = {};
  for (const q of rec.questions || []) (byRound[q.round_id] ||= []).push(q);
  return (rec.rounds || []).map((r) => {
    const qs = byRound[r.round_id] || [];
    return {
      round: r.round_id,
      status: r.status,
      kind: r.shakedown === true ? "shakedown" : "scored",
      asked: qs.length,
      resolved: qs.filter((q) => q.status === "resolved").length,
      void: qs.filter((q) => q.status === "void").length,
      sealed: qs.filter(isSealed).length,
      questions: qs.map(questionLine),
    };
  });
}

/** The same fail-closed rule as structured_prediction_policy.is_sealed. */
export function isSealed(q) {
  return !(q && (q.blinded === false || q.status === "resolved" || q.status === "void"));
}

function questionLine(q) {
  if (isSealed(q)) {
    return { id: q.question_id, text: q.question, sealed: true, resolves: q.resolves_from || null, hash: (q.commitment && q.commitment.sha256) || null };
  }
  const a = q.answer || {};
  const answer = isNum(a.probability) ? `probability ${a.probability}` : isNum(a.q10) ? `${a.q10} to ${a.q90} (middle ${a.q50})` : "not served";
  const res = q.resolution || {};
  const outcome = q.status === "void" ? `void (${res.void_reason || "no reason served"})` : q.status === "resolved" && isNum(res.value) ? `resolved at ${res.value}` : "open";
  return { id: q.question_id, text: q.question, sealed: false, answer, outcome, resolves: q.resolves_from || null, nonce: q.commitment_nonce || null };
}

/** The Coaching Room's entry on /system/ while the method 2 record is public (coordinator decision 2026-11-29 under the
 *  owner's ruling): method 1 as a preserved earlier experiment with its documented limitations, a link to the full
 *  record, and no hit-rate headline. */
export function roomEntryWords(doc, startDay, cutoverDay) {
  const d = liveRecord(doc);
  if (!d) return null;
  const from = startDay ? dayInWords(startDay) : null;
  const to = cutoverDay ? dayInWords(cutoverDay) : null;
  return {
    label: "The coaches' predictions · an earlier experiment (method 1), preserved",
    text: `From ${from || "the start"} to ${to || "the change of method"} the coaches' predictions were drawn from their written commentary and graded right or wrong. That experiment is preserved in full with its documented methodological limitations. It is no longer how this experiment is measured, it is not comparable with method 2, and it is never added to it.`,
    recordLink: "The full historical record →",
    checkedLink: "How the earlier experiment's forecasts were checked",
  };
}
