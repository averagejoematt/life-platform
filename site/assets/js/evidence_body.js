/*
  evidence_body.js — the body domain: supplements, bloodwork, physical (weight cockpit +
  composition arc) and training. Split out of evidence.js (#581) — no behavior change.
*/
import { lineChart, baselineChangeIndex, barChart, dualWeight, stackedBar, dualLineChart, sparkline, targetSpine, heatStrip, stackedDayColumns, landmarkBars, weightTrendChart, projectionCone, ciWhisker } from "/assets/js/charts.js";
import { esc, tryJSON, isBad, has, fmt, ttl, fmtShort, todayPT, dayBefore, fig, figs, sec, empty, note, evClass, kvtable, socialContextSection } from "/assets/js/evidence_shared.js";
import { dataFigure } from "/assets/js/evidence_datafigure.js";
import { preStart, GENESIS_ISO, genesisCount } from "/assets/js/coach_popover.js"; // #978 pre-start signal · #1252 genesis for carry-forward markers
import { dataThrough, dayInWords, countWord, servedWindow, windowPhrase } from "/assets/js/entry_age.js"; // #4182 — prose dates + small counts in words, one spelling
import { calendarDay } from "/assets/js/coach_today.js"; // #4182 — the compact date LABEL ("Fri Sep 25"), for chart labels/captions only — fold sentences use dayInWords

// #1940 — the correction, stated rather than applied quietly.
// #1892 withdrew citations that pointed at papers which did not support the claims
// attached to them. The data was fixed the same day; the READER was never told —
// and structurally could not be, because a withdrawn source carries no url by
// design (the #1892 contract) and the card renderer filters sources on x.url.
// So the fix landed and the page went silent about it.
//
// The count is DERIVED from the payload this function just rendered, never
// written down here: the published number cannot drift from the data because it
// IS the data. A test binds the same derivation to the config registries.
const isWithdrawn = (x) => x && !x.url && /withdrawn/i.test(String(x.title || ""));

function withdrawnCount(d) {
  return Object.values(d.groups || {})
    .flatMap((g) => g.items || [])
    .flatMap((s) => s.sources || [])
    .filter(isWithdrawn).length;
}

function correctionNotice(d) {
  const n = withdrawnCount(d);
  if (!n) return "";
  // #4182 — the correction is still stated, never removed, but it no longer opens the
  // page: seven weeks on it sits UNDER the cards, collapsed to one dated line a reader
  // can open. The count in the summary is the same payload derivation as the body.
  return `<details class="supp-correction" role="note"><summary class="supp-correction-h label">A correction, August 2 &mdash; ${n} citations withdrawn</summary>` +
    `<p class="supp-correction-dates label">Correction &middot; 2 August 2026 &middot; updated 4 August 2026</p>` +
    `<p><strong>${n} citations on this page were withdrawn.</strong> They pointed to papers that did not support the claims ` +
    `they were attached to &mdash; they were never verified when they were written. Two more were withdrawn from the ` +
    `experiments registry the same day. On 4 August 2026 one of those two (Tongkat Ali) was re-resolved to a real ` +
    `supporting trial and restored &mdash; the original claim was sound, the link attached to it was not.</p>` +
    `<p>Nothing was removed quietly: each withdrawn claim now reads &ldquo;Open question&rdquo; below, and the affected ` +
    `compounds&rsquo; evidence ratings were downgraded to match what is actually cited &mdash; in two cases, nothing. ` +
    `Every citation that survives now stores the resolved title of the paper it points to, and a test re-resolves each one ` +
    `against PubMed, so a citation that does not say what it claims fails the build instead of sitting on the page.</p></details>`;
}

// #4182 — the door's return trigger: what's queued next, from the SAME /api/experiments
// payload /protocols/experiments/ renders (a status count, never a typed number).
// Fail-soft: no payload, no line.
async function queuedLine() {
  const ex = await tryJSON("/api/experiments");
  const xs = (ex && ex.experiments) || [];
  if (!xs.length) return "";
  const running = xs.filter((x) => x.origin !== "library").length;
  const ready = xs.filter((x) => x.origin === "library" && x.status === "available").length;
  if (running) return `<p class="rd-meta rd-return"><a href="/protocols/experiments/">${countWord(running, { capital: true })} experiment${running === 1 ? "" : "s"} running now &rarr;</a></p>`;
  if (!ready) return "";
  return `<p class="rd-meta rd-return"><a href="/protocols/experiments/">${countWord(ready, { capital: true })} experiment${ready === 1 ? "" : "s"} ready &mdash; none scheduled &rarr;</a></p>`;
}

export function renderSupplements(d) {
  const g = d.groups || {};
  const allItems = Object.values(g).flatMap((x) => x.items || []);
  // #1252: an "as of" date earlier than the current cycle's genesis is a deliberately
  // carried-forward stack (cross_phase, ADR-077), not a staleness bug — co-render a
  // "carried from prep" marker so a pre-genesis date reads as intentional. Genesis is
  // the shared client literal (re-anchors on reset), never a new hardcoded date.
  const asof = String(d.as_of_date || "").slice(0, 10);
  const asofCarried = /^\d{4}-\d{2}-\d{2}$/.test(asof) && /^\d{4}-\d{2}-\d{2}$/.test(GENESIS_ISO) && asof < GENESIS_ISO;
  // #4182 — the fold is one sentence a friend can read, from the served stack: how many
  // he takes, how many are paused (`paused` per item), and ONE freshness line in words.
  // (The old "N/M with stated hypotheses" figure left the fold: the cards below still
  // render every stated loop, and an unannotated card still renders nothing.)
  const pausedN = allItems.filter((s) => s && s.paused).length;
  const takingN = allItems.length - pausedN;
  const through = dataThrough(asof);
  const head = allItems.length
    ? `<p class="rd-primary rd-fold">What he takes: ${fmt(takingN)} in the current stack${pausedN ? `, ${fmt(pausedN)} paused` : ""}.</p>` +
      (through ? `<p class="rd-meta label rd-fresh">${esc(through)}${asofCarried ? " · carried from prep" : ""}</p>` : "")
    : "";
  // #978 — cycle-aware framing. Before genesis this catalog is the plan going in, not a
  // progress report; say so, keyed off the same pre-start signal every door uses. Once
  // the experiment starts, preStart() returns null and the frame drops away.
  const pre = preStart();
  const frame = pre
    ? `<p class="supp-frame">The stack Matthew starts ${esc(pre.startDow)} — the plan going in, not a progress report. Nothing's been logged yet; adherence and results fill in once the experiment begins.</p>`
    : "";
  const secs = Object.values(g).map((grp) => {
    const cards = (grp.items || []).map((s) => {
      const [c, l] = evClass(s.ev);
      const pct = Math.max(4, Math.min(100, s.evPct ?? 0));
      const paused = !!s.paused;
      const pausedNote = paused && (s.pausedReason || "Paused — not currently taken");
      // P2.3 — the honesty layer: what the stack CLAIMS (evidence meter) vs what's
      // actually swallowed (adherence_pct, merged server-side from the real log —
      // served since Sprint 9, never drawn until now).
      const adherence = s.adherence_pct != null
        ? `<div class="supp-ev supp-adh"><span class="supp-evlabel">taken</span><span class="supp-meter"><i class="supp-adh-i" style="width:${Math.max(2, Math.min(100, Number(s.adherence_pct))).toFixed(0)}%"></i></span><span class="supp-evpct num">${fmt(s.adherence_pct)}% of days</span></div>`
        : "";
      // P2.3 — the disclosure: the science bullets, the SPLIT sources (the dissent
      // listed first — a stack that only cites support isn't showing its work),
      // rationale/synergy/watching, genome flags.
      const srcs = (s.sources || []).filter((x) => x && x.url);
      // #1940: withdrawn entries have no url, so the filter above drops them —
      // render them explicitly or the card silently shows fewer claims than it made.
      const withdrawn = (s.sources || []).filter(isWithdrawn);
      const withdrawnList = withdrawn.length
        ? `<p class="supp-srchead label supp-src-withdrawn">withdrawn ${withdrawn.length === 1 ? "citation" : "citations"} (#1892)</p><ul class="supp-srcs supp-srcs--withdrawn">${withdrawn.map((x) => `<li>${esc(x.title || "")}</li>`).join("")}</ul>`
        : "";
      const evNote = s.evidence_note && !isBad(s.evidence_note)
        ? `<p class="rd-line supp-evnote"><span class="label">why this cites nothing</span> ${esc(s.evidence_note)}</p>`
        : "";
      const against = srcs.filter((x) => /challeng|against|counter|skeptic/i.test(String(x.stance || "")));
      const forSrcs = srcs.filter((x) => !against.includes(x));
      const srcList = (list, cls, lbl) => list.length
        ? `<p class="supp-srchead label ${cls}">${lbl}</p><ul class="supp-srcs">${list.map((x) => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title || x.url)}</a></li>`).join("")}</ul>`
        : "";
      const lines = [["rationale", s.rationale], ["synergy", s.synergy], ["watching", s.watching]]
        .filter(([, v]) => v && !isBad(v))
        .map(([k, v]) => `<p class="rd-line"><span class="label">${k}</span> ${esc(v)}</p>`).join("");
      const sci = (s.science || []).length ? `<ul class="supp-sci">${s.science.slice(0, 6).map((b) => `<li>${esc(b)}</li>`).join("")}</ul>` : "";
      const hasMore = sci || lines || srcs.length > 1 || against.length || withdrawn.length || evNote;
      const more = hasMore
        ? `<details class="supp-more"><summary class="label">the work — science, sources${against.length ? " (incl. the dissent)" : ""}, rationale</summary>${sci}${lines}${srcList(against, "supp-src-against", "challenges it")}${srcList(forSrcs, "supp-src-for", "supports it")}${evNote}${withdrawnList}</details>`
        : "";
      // Containment, not equality: the registry names are richer than the SNP's
      // supplement key ("Vitamin D3 + K2" vs "Vitamin D3") — verified 1:1 on the
      // live registry; a non-match simply means no chip (fail-soft).
      const snps = (d.genome_snps || []).filter((x) => x && x.supp && String(s.name || "").toLowerCase().includes(String(x.supp).toLowerCase()));
      const snpChips = snps.length ? snps.map((x) => `<p class="supp-snp label" title="${esc(x.note || "")}">genome · ${esc(x.id || "")}${x.note ? ` — ${esc(String(x.note).split("—")[0].trim())}` : ""}</p>`).join("") : "";
      // #1116 — the closed loop, first-class on the card face: what we expect
      // (hoped_outcome) and which instrument adjudicates it (measured_by).
      // Honest-empty per ADR-104: an entry without a stated hypothesis renders
      // NOTHING here — no placeholder prose, ever.
      const loop = (s.hoped_outcome && !isBad(s.hoped_outcome)) || (s.measured_by && !isBad(s.measured_by))
        ? `<div class="supp-loop">${s.hoped_outcome && !isBad(s.hoped_outcome) ? `<p class="rd-line supp-hope"><span class="label">what it should move</span> ${esc(s.hoped_outcome)}</p>` : ""}${s.measured_by && !isBad(s.measured_by) ? `<p class="rd-line supp-measure"><span class="label">how we'd know</span> ${esc(s.measured_by)}</p>` : ""}</div>`
        : "";
      return `<article class="supp${paused ? " supp--paused" : ""}"><header class="supp-top"><h3 class="supp-name">${esc(s.name)}</h3>${paused ? `<span class="supp-flag label">paused</span>` : s.timing ? `<span class="supp-timing label">${esc(s.timing)}</span>` : ""}${s.dose ? `<span class="supp-dose num">${esc(s.dose)}</span>` : ""}</header>${paused ? `<p class="supp-paused-note label">${esc(pausedNote)}</p>` : ""}${s.why ? `<p class="supp-why">${esc(s.why)}</p>` : ""}${loop}<div class="supp-ev"><span class="supp-evlabel ${c}">${l}</span><span class="supp-meter"><i class="${c}" style="width:${pct}%"></i></span><span class="supp-evpct num">${s.evPct != null ? s.evPct + "%" : ""}</span></div>${adherence}${more}${snpChips}<p class="supp-meta label">${[s.board && "src: " + esc(s.board), s.cost_monthly != null && "$" + esc(s.cost_monthly) + "/mo", (s.evidence_url || (srcs[0] || {}).url) && `<a class="supp-ev-link" href="${esc(s.evidence_url || (srcs[0] || {}).url)}" target="_blank" rel="noopener">evidence ↗</a>`].filter(Boolean).join("  ·  ")}</p></article>`;
    }).join("");
    return `<section class="rd-sec"><div class="rd-grouphead"><h2 class="rd-h">${esc(grp.name)}</h2>${grp.desc ? `<p class="rd-desc">${esc(grp.desc)}</p>` : ""}</div><div class="supp-grid">${cards}</div></section>`;
  }).join("");
  // Returns a promise (evidence.js awaits every renderer) so the return line can read the
  // experiments payload; the correction sits under the cards now, collapsed.
  return queuedLine().then((queued) => head + queued + frame + secs + correctionNotice(d) + note("Evidence strength is the published research consensus — not a claim about Matthew."));
}

// #3728: the draws count is a LIFETIME figure — labs is CROSS_PHASE, so no restart
// trims it. Served unlabelled beside a coach narrating its own shorter window, a reader
// saw "8" next to "zero" with nothing to reconcile them. Name the denominator, and the
// in-cycle companion when the server sends one. Both fields are additive and may be
// absent on an artifact written before the fix — degrade to no label, never to a guess.
function drawsScope(L) {
  // #4182 (owner ruling 2026-09-26): the cycle count is internal — the API's lifetime
  // scope word ("all cycles", site_api_phase_frame.lifetime_scope) reads as "all time" here.
  const scope = L.total_draws_scope === "all cycles" ? "all time" : L.total_draws_scope;
  if (!scope) return null;
  const n = L.draws_this_cycle;
  return typeof n === "number" ? `${scope} · ${n} since Day 1` : scope;
}

// #4182 — lab names arrive title-cased from their codes ("Apob Cardio Iq"). De-code the
// NAME only — acronyms back to their spelling, a handful of compound names in words. No
// medical meaning text, by the panel's ruling: the reference range is the lab's own.
const LAB_NAMES = {
  "Apob Cardio Iq": "ApoB (Cardio IQ method)", "Apob Apoa1 Ratio": "ApoB / ApoA1 ratio", "Chol Hdl Ratio": "Cholesterol / HDL ratio",
  "Cholesterol Total": "Total cholesterol", "Ldl C": "LDL cholesterol", "Non Hdl C": "Non-HDL cholesterol", "Hdl Large": "Large HDL particles",
  "Ldl Medium": "Medium LDL particles", "Ldl Small": "Small LDL particles", "C Peptide": "C-peptide", "Crp Hs": "hs-CRP",
  "Lp Pla2 Activity": "Lp-PLA2 activity", "Vitamin D 25Oh": "Vitamin D (25-OH)", "Lipoprotein A": "Lipoprotein(a)",
  "Insulin Intact Lcms": "Insulin, intact (LC-MS)", "Hdlfx Pcad Score": "HDL-FX pCAD score", "Hdlfx Pcec": "HDL-FX PCEC",
  "Psa Pct Free": "Free PSA (%)", "Omega 3 Total Pct": "Omega-3 total (%)", "Omega 6 Total Pct": "Omega-6 total (%)",
  "Omega 6 Omega 3 Ratio": "Omega-6 / omega-3 ratio", "Arachidonic Epa Ratio": "Arachidonic acid / EPA ratio",
  "Iron Saturation Pct": "Iron saturation (%)", "Nfl Neurofilament Light Chain": "Neurofilament light chain (NfL)",
  "Magnesium Rbc": "Magnesium (red blood cell)",
};
const LAB_TOKENS = {
  Apob: "ApoB", Apoa1: "ApoA1", Aalp: "AALP", Hdl: "HDL", Ldl: "LDL", Crp: "CRP", Hba1C: "HbA1c", Tmao: "TMAO", Mch: "MCH", Mchc: "MCHC",
  Mcv: "MCV", Mpv: "MPV", Rbc: "RBC", Rdw: "RDW", Wbc: "WBC", Alt: "ALT", Ast: "AST", Ggt: "GGT", Bun: "BUN", Egfr: "eGFR", Tsh: "TSH",
  Dhea: "DHEA", Fsh: "FSH", Lh: "LH", Shbg: "SHBG", Psa: "PSA", Abo: "ABO", Ige: "IgE", Ana: "ANA", Dha: "DHA", Dpa: "DPA", Epa: "EPA",
  Ph: "pH", Iq: "IQ", T3: "T3", T4: "T4",
};
export function labName(raw) {
  const s = String(raw || "").trim();
  if (LAB_NAMES[s]) return LAB_NAMES[s];
  return s.split(/\s+/).map((w) => LAB_TOKENS[w] || w).join(" ")
    .replace(/^Allergy (.+)$/, "Allergy — $1")
    .replace(/\bOmega (3|6)\b/g, "Omega-$1");
}

// #5456 — the panel is ONE draw, and the page's own fold says it predates the experiment, but the
// table below the fold read as current-cycle data (reader-truth: "temporal_contradiction"). Name
// the draw date and its relation to Day 1 at the table itself — both DERIVED from the served
// payload (latest_draw_date + the server's latest_draw_archival block), never a hard-coded date.
// Absent on an artifact written before #3728: degrade to the date alone, or to nothing.
export function labsDrawFrame(L, now = new Date()) {
  const when = dayInWords((L || {}).latest_draw_date, { weekday: false, yearIfNotCurrent: true, now });
  if (!when) return "";
  const arch = (L || {}).latest_draw_archival || {};
  const n = Number(arch.days_before);
  const before = arch.pre_cycle ? ` — ${Number.isFinite(n) && n > 0 ? `${n} day${n === 1 ? "" : "s"} before Day 1` : "before Day 1"}, not a result from this experiment` : "";
  return `From the ${when} draw${before}.`;
}

export function labsDrawShort(L, now = new Date()) {
  const when = dayInWords((L || {}).latest_draw_date, { weekday: false, yearIfNotCurrent: true, now });
  return when ? `${when} draw${((L || {}).latest_draw_archival || {}).pre_cycle ? ", before Day 1" : ""}` : "";
}

const _labFlagged = (b) => !!b.flag && String(b.flag).toLowerCase() !== "null";
const _labFlagWord = (f) => ({ H: "high", L: "low" })[String(f).toUpperCase()] || String(f);
const _labRow = (b) => {
  const f = _labFlagged(b);
  return `<tr class="${f ? "rd-flag" : ""}"><td class="rd-name">${esc(labName(b.name))}</td><td class="num">${esc(b.value)}${b.unit ? ` <span class="rd-unit">${esc(b.unit)}</span>` : ""}${f ? ` <span class="rd-flagmark">${esc(_labFlagWord(b.flag))}</span>` : ""}</td><td class="rd-range">${esc(b.range || "—")}</td></tr>`;
};
const _labTable = (rows) => `<table class="rd-tbl rd-tbl--labs"><thead><tr><th>marker</th><th>result</th><th>reference range</th></tr></thead><tbody>${rows.map(_labRow).join("")}</tbody></table>`;

// #4182 — the labs fold: the last draw dated in words, the served counts, and the honest
// absence of a next one (no schedule field exists — the page says so instead of implying one).
export function labsFold(d) {
  const L = (d && (d.labs || d)) || {};
  const bm = L.biomarkers || [];
  if (!bm.length || !L.latest_draw_date) return null;
  const flagged = L.flagged_count ?? bm.filter(_labFlagged).length;
  const pre = (L.latest_draw_archival || {}).pre_cycle;
  return {
    text: `Last blood test: ${dayInWords(L.latest_draw_date)}${pre ? " — before this experiment began" : ""}. ${bm.length} markers; ${flagged} outside their reference range. No next test scheduled.`,
    through: null, // the draw date is IN the sentence — a second freshness line would repeat it
  };
}

// #4182 — flagged rows FIRST (the reader's question is "what's wrong?"), the full panel
// collapsed under its served row count. The flag rides in the result cell as a word
// ("high"/"low"), so there is no narrow FLAG column left to clip at 390px.
export function renderLabs(d, clock) {
  const now = clock instanceof Date ? clock : new Date(); // evidence.js passes the topic as arg 2
  const L = d.labs || d; const bm = L.biomarkers || [];
  if (!bm.length) return empty("No bloodwork drawn yet — panels appear here as they're added.");
  const flagged = bm.filter(_labFlagged);
  const by = {}; for (const b of bm) (by[b.category || "Other"] ||= []).push(b);
  const panel = Object.entries(by).map(([cat, rows]) => `<h3 class="hb-group label">${esc(cat)}</h3>${_labTable(rows)}`).join("");
  const frame = labsDrawFrame(L, now);
  const frameP = frame ? `<p class="rd-meta label" data-labs-frame>${esc(frame)}</p>` : "";
  return (flagged.length ? sec(`Outside the reference range — ${flagged.length} of ${bm.length}`, frameP + _labTable(flagged)) : frameP) +
    `<section class="rd-sec"><details class="lab-full"><summary class="pa-sum label">The full panel — ${bm.length} rows${frame ? ` · ${esc(labsDrawShort(L, now))}` : ""}</summary><div class="lab-full-body">${panel}</div></details></section>` +
    figs([fig(L.total_draws ?? "—", "draws", drawsScope(L))]) +
    note("Reference ranges are the lab's own; a flag marks a result outside them. Nothing here is medical advice.");
}

// ── /data/physical/ — two tiers: the weight cockpit (daily) + the composition arc
// (episodic). "Weight is the metronome; composition is the arc." `d` = physical_overview.
export const PHYS_GENESIS = "2026-09-06";

// Staleness honesty (truth audit 2026-07-10): present-tense weight copy over a dead
// scale reads false. Mirrors the withings threshold in source_registry (7 days).
export const WEIGHIN_STALE_DAYS = 7;
export function weighinStaleness(j) {
  const lw = String((j && j.last_weighin_date) || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(lw)) return { lw: "", days: null, silent: false };
  const days = Math.round((Date.parse(todayPT()) - Date.parse(lw)) / 86400000);
  return { lw, days, silent: days > WEIGHIN_STALE_DAYS };
}

// #4182 — the fold. One served fact, dated in words, on the first screen of /data/ and
// /data/physical/. Every number is a /api/journey field; the date comes from dayInWords()
// — the one prose formatter every fold sentence uses (entry_age.js); calendarDay() stays
// reserved for compact labels/captions elsewhere on the page.
const _one = (v) => (Math.round(Number(v) * 10) / 10).toFixed(1);
const _minus = (v) => (Number(v) < 0 ? "−" : "") + _one(Math.abs(Number(v)));
const _daysBetween = (a, b) => { const x = Date.parse(a), y = Date.parse(b); return Number.isFinite(x) && Number.isFinite(y) ? Math.round((y - x) / 86400000) : null; };

export function weightFoldLine(j, today = todayPT()) {
  if (!j || j.pre_start || j.current_weight_lbs == null || !/^\d{4}-\d{2}-\d{2}/.test(String(j.last_weighin_date || ""))) return "";
  const lw = String(j.last_weighin_date).slice(0, 10);
  const age = _daysBetween(lw, today);
  // Inside a week the weekday alone is unambiguous ("Saturday's weigh-in"); past it, the date joins.
  const when = age != null && age >= 0 && age <= 6 ? `${dayInWords(lw).split(",")[0]}'s weigh-in` : `the ${dayInWords(lw)} weigh-in`;
  let s = `${_one(j.current_weight_lbs)} lb at ${when}`;
  if (j.lost_lbs != null && j.start_weight_lbs != null && j.started_date) {
    s += ` — ${Number(j.lost_lbs) >= 0 ? "down" : "up"} ${_one(Math.abs(Number(j.lost_lbs)))} lb from ${_one(j.start_weight_lbs)} on ${dayInWords(String(j.started_date).slice(0, 10))}`;
  }
  // weighin_count runs from the start day, so it is paired with the experiment's own day count. weighin_span_days covers only
  // the recent readings behind the rate: pairing the two printed "94 weigh-ins in 18 days".
  if (Number(j.weighin_count) > 0) s += `, ${j.weighin_count} weigh-ins${Number(j.day_n) > 0 ? ` in ${j.day_n} days` : " so far"}`;
  return s + ".";
}

// The goal half (the /data/physical/ fold, not the hub): goal, what's left, the rate WITH
// its interval and its provisional flag, and the projection only when the engine dates one.
// #4766: projected dates opt in to the year when they fall outside the current Pacific year —
// a 2027 window printed year-less in 2026 reads as dates already past.
export function weightGoalLine(j, now = new Date()) {
  if (!j || j.goal_weight_lbs == null) return "";
  const pday = (iso) => dayInWords(iso, { yearIfNotCurrent: true, now });
  const bits = [`Goal ${fmt(j.goal_weight_lbs)}${j.remaining_lbs != null ? `; ${_one(j.remaining_lbs)} lb to go` : ""}.`];
  const r = j.weekly_rate_lbs;
  if (r != null && Number(r) !== 0) {
    const ci = j.weekly_rate_ci_low != null && j.weekly_rate_ci_high != null ? ` — the likely range is ${_minus(j.weekly_rate_ci_low)} to ${_minus(j.weekly_rate_ci_high)}` : "";
    bits.push(`Weekly rate about ${_minus(r)} lb${j.rate_provisional ? ", provisional" : ""}${ci}.`);
  }
  const lo = j.projected_goal_date_earliest, hi = j.projected_goal_date_latest;
  if (!j.projected_goal_date) bits.push("No dated projection yet.");
  else if (lo && hi && lo !== hi) bits.push(`Projected to reach ${fmt(j.goal_weight_lbs)} between ${pday(lo)} and ${pday(hi)}.`);
  else bits.push(`Projected to reach ${fmt(j.goal_weight_lbs)} around ${pday(j.projected_goal_date)}.`);
  return bits.join(" ");
}

export async function physicalFold(hub) {
  const wj = await tryJSON("/api/journey");
  const j = (wj && wj.journey) || {};
  const line = weightFoldLine(j);
  if (!line) return null;
  return { text: hub ? line : `${line} ${weightGoalLine(j)}`.trim(), through: String(j.last_weighin_date || "").slice(0, 10) };
}

// P0.1 — trend-weight hero (dual-layer). Faint raw daily dots + a confident ember smoothed
// trend; goal is an annotation NOT an axis anchor (HARD RULE 4); genesis marked; two-voice.
export function physicalTrendHero(readings, j, goal) {
  const now = j.current_weight_lbs, start = j.start_weight_lbs, lost = j.lost_lbs, rate = j.weekly_rate_lbs, prov = j.rate_provisional;
  const chart = weightTrendChart(readings, { goal, genesis: PHYS_GENESIS, label: "Weight · daily scale vs smoothed trend" });
  const down = lost != null && lost > 0;
  // #535: the trend rate carries its 80% CI — the band is the honest part.
  const ciLo = j.weekly_rate_ci_low, ciHi = j.weekly_rate_ci_high;
  // Staleness gate: when the last weigh-in is older than the withings threshold,
  // "now X lb · The scale is moving." is a false present tense — everything reads
  // as-of the last weigh-in and the silence itself becomes the headline.
  const ws = weighinStaleness(j);
  const rateStr = (rate != null && rate !== 0)
    ? `trend ${fmt(rate)} lb/wk${ciLo != null && ciHi != null ? ` (${fmt(ciLo)}…${fmt(ciHi)})` : ""}${ws.silent ? " · from the last logged stretch" : prov ? " · early = water" : ""}`
    : "";
  const machine = [
    ws.silent && `as of ${_physShortDate(ws.lw)}`,
    now != null && (ws.silent ? `${fmt(now)} lb at last weigh-in` : `now ${fmt(now)} lb`),
    lost != null && `${down ? "down" : "up"} ${fmt(Math.abs(lost))} lb from ${fmt(start)}`,
    rateStr,
  ].filter(Boolean).join(" · ");
  const serif = ws.silent
    ? `The scale has been silent for ${ws.days} days — the last weigh-in was ${_physShortDate(ws.lw)}. Everything on this page reads as of that morning, not today; the trend picks back up at the next weigh-in, and the gap itself is part of the record.`
    : rate != null && rate < 0
      ? `The scale is moving. ${prov ? "Most of an early cut is water — this rate will slow, and the line knows it; trust the smoothed trend over any single morning's dot." : "The smoothed trend is the signal; the daily dots are scale noise — water, food, the time of the weigh-in."} Goal ${fmt(goal)} sits off the bottom of this axis on purpose: anchoring to it would flatten the slope you're actually walking.`
      : `Weight is the daily metronome — the thing that moves every morning. The faint dots are the raw scale; the line is the trend underneath the noise.`;
  // #551 — the rate as an honest FORECAST: the point slope with its real block-bootstrap
  // 80% CI drawn as a band. If the band crosses zero the loss isn't statistically nailed
  // down yet — the honest read the bare number hides. Honest fallback: no CI ⇒ point only.
  const rateForecast = (rate != null && rate !== 0)
    ? sec("How fast — the rate, with its honest interval",
        ciWhisker(rate, ciLo, ciHi, {
          unit: " lb/wk", label: "trend slope", confidence: j.projection_confidence ?? 0.8,
          caption: (ws.silent ? `As of ${_physShortDate(ws.lw)} — the scale has been silent ${ws.days} days, so this is the rate of the last logged stretch, not the current pace. ` : "") + ((ciLo != null && ciHi != null)
            ? `The band is the ${Math.round((Number(j.projection_confidence) || 0.8) * 100)}% CI on the trend slope${(Number(ciLo) < 0 && Number(ciHi) > 0) ? " — it crosses zero, so the loss isn't statistically established yet (direction, not verdict)" : ""}. The point is the best estimate; the band is the honesty.`
            : "No interval yet — the slope needs a longer run of weigh-ins before a band is honest. The point alone, for now."),
        }))
    : "";
  return sec("Weight — the daily metronome",
    chart + `<div class="two-voice"><p class="tv-machine"><span class="tv-mark">›</span> ${esc(machine)}</p><p class="tv-human">${esc(serif)}</p></div>`) + rateForecast;
}

// P0.3 — HappyScale-style stat cluster: High / Latest / Low · Yesterday (day-over-day) ·
// % complete (314.5 → 185 denominator). These REPLACE the DEXA percentages as the page's
// top figures. Ember reads positive on a down day; never red.
export function physicalStatCluster(readings, j, goal) {
  const ws = readings.map((r) => Number(r.weight_lbs)).filter(Number.isFinite);
  if (ws.length < 1) return "";
  // Latest comes from the SAME raw series as high/low so they reconcile (journey's
  // current_weight is pre-rounded, which can read below the raw min — confusing).
  const latest = ws[ws.length - 1];
  const high = Math.max(...ws), low = Math.min(...ws);
  const prev = ws.length >= 2 ? ws[ws.length - 2] : null;
  const dayDelta = prev != null ? Math.round((ws[ws.length - 1] - prev) * 10) / 10 : null;
  // #491/M-5: label the readings by their actual dates — "yesterday" only when the
  // previous reading truly is yesterday's; a gap shows "Jun 26", never a fake day-delta.
  const withDates = readings.filter((r) => Number.isFinite(Number(r.weight_lbs)));
  const latestD = String((withDates[withDates.length - 1] || {}).date || "").slice(0, 10);
  const prevD = withDates.length >= 2 ? String(withDates[withDates.length - 2].date || "").slice(0, 10) : "";
  const latestCap = latestD && latestD !== todayPT() ? `latest · ${_physShortDate(latestD)}` : "latest";
  const prevWord = prevD && prevD === dayBefore(todayPT()) && latestD === todayPT() ? "yesterday" : (_physShortDate(prevD) || "previous");
  const ydayCap = dayDelta == null ? prevWord : `${prevWord} · ${dayDelta > 0 ? "+" : ""}${fmt(dayDelta)} lb`;
  const pct = j.progress_pct != null ? j.progress_pct : Math.round((j.start_weight_lbs - latest) / (j.start_weight_lbs - goal) * 1000) / 10;
  // #3197 — same undated-321 problem as the data figure: label the start value with its
  // baseline date so "to goal · 321→185" can't read as an uncounted reading. Derived from
  // journey.started_date, never hardcoded; #948-style fallback when absent leaves the
  // strings below byte-for-byte unchanged.
  const startTag = fmtShort(j.started_date) ? ` (${fmtShort(j.started_date)} baseline)` : "";
  return figs([
    fig(fmt(high) + " lb", "high"),
    fig(fmt(latest) + " lb", latestCap),
    fig(fmt(low) + " lb", "low"),
    prev != null && fig(fmt(prev) + " lb", ydayCap),
    pct != null && fig(fmt(pct) + "%", `to goal · ${fmt(j.start_weight_lbs ?? 314.5)}${startTag}→${fmt(goal)}`),
  ]) + `<p class="rd-meta label">The weight figures lead the page now — the body-composition percentages move to the dated scan arc below. % complete is against the full ${fmt(j.start_weight_lbs ?? 314.5)}${startTag} → ${fmt(goal)} lb span.</p>`;
}

// P0.4 — the milestone ladder: the measuring-rule tick-spine made vertical, 315 → 185 in
// 10-lb rungs. Each crossed rung clicks ember + stamps the day it fell and the days since the
// previous rung (widening gaps = the honest pace arc). The current weight marks the live edge.
export const _PHYS_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function _physShortDate(iso) { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || "")); return m ? `${_PHYS_MON[+m[2] - 1]} ${+m[3]}` : ""; }

export function physicalMilestoneLadder(readings, j, goal) {
  const ws = readings.map((r) => ({ d: r.date, w: Number(r.weight_lbs) })).filter((p) => Number.isFinite(p.w));
  if (ws.length < 2) return "";
  const start = j.start_weight_lbs != null ? Number(j.start_weight_lbs) : 314.5;
  const latest = ws[ws.length - 1].w;
  const top = Math.floor(start / 10) * 10;
  const rungs = [{ w: start, cap: "start" }];
  for (let w = top; w > goal + 0.5; w -= 10) if (w < start - 0.5) rungs.push({ w });
  rungs.push({ w: goal, cap: "goal" });
  const crossDate = (rung) => { for (const p of ws) if (p.w <= rung + 1e-9) return p.d; return null; };
  let prevDate = null, nowPlaced = false;
  const rows = rungs.map((r) => {
    const crossed = latest <= r.w + 1e-9;
    const date = crossed ? crossDate(r.w) : null;
    let days = "";
    if (crossed && date && prevDate) { const dd = Math.round((Date.parse(date) - Date.parse(prevDate)) / 86400000); if (dd > 0) days = ` · ${dd}d`; }
    if (crossed && date) prevDate = date;
    // The "now" edge: the first uncrossed rung gets the live marker.
    let nowMark = "";
    if (!crossed && !nowPlaced) { nowPlaced = true; nowMark = `<span class="ml-now">now ${fmt(latest)} lb · ${fmt(Math.round((latest - goal) * 10) / 10)} to goal</span>`; }
    const cls = crossed ? "ml-crossed" : (nowMark ? "ml-next" : "ml-future");
    const cap = r.cap ? `<span class="ml-cap label">${esc(r.cap)}</span>` : "";
    const meta = crossed && date ? `<span class="ml-meta label">crossed ${esc(_physShortDate(date))}${esc(days)}</span>` : "";
    return `<div class="ml-rung ${cls}"><span class="ml-tick"></span><span class="ml-w mono">${fmt(r.w)}</span>${cap}${meta}${nowMark}</div>`;
  }).join("");
  // #949: the heading derives from the same start/goal the ladder body already uses —
  // a hand-coded "315 to 185" strands on the next reset's re-anchored baseline.
  return sec(`Milestone ladder — ${fmt(Math.round(start))} to ${fmt(goal)}, ten pounds at a time`,
    `<div class="ml-ladder">${rows}</div>` +
    `<p class="rd-meta label">Each rung is a 10-lb mark on the way down; it clicks ember the day the trend crosses it, stamped with how long that rung took. The gaps widen as the cut matures — that's the real pace, not a straight line to the goal.</p>`);
}

// P0.5 — rate tempo strip. The pace over 7d / 30d / 90d / since-genesis as ember-intensity
// slope-gauges (not four naked numbers): faster loss = longer, more-saturated ember bar.
// A GAIN window reads muted ink, never red. The 7-day carries the "early = water" flag.
export function _slopePerDay(pts) {
  if (pts.length < 3) return null;
  const t0 = Date.parse(pts[0].d);
  const x = pts.map((p) => (Date.parse(p.d) - t0) / 86400000), y = pts.map((p) => p.w);
  const n = x.length, sx = x.reduce((a, b) => a + b, 0), sy = y.reduce((a, b) => a + b, 0);
  const sxy = x.reduce((a, b, i) => a + b * y[i], 0), sxx = x.reduce((a, b) => a + b * b, 0);
  const denom = n * sxx - sx * sx;
  return denom ? (n * sxy - sx * sy) / denom : null;
}

export function physicalRateTempo(readings, j) {
  const ws = readings.map((r) => ({ d: r.date, w: Number(r.weight_lbs) })).filter((p) => Number.isFinite(p.w) && /^\d{4}/.test(p.d));
  if (ws.length < 3) return "";
  const today = ws[ws.length - 1].d;
  const since = (days) => { const cut = new Date(Date.parse(today) - days * 86400000).toISOString().slice(0, 10); return ws.filter((p) => p.d >= cut); };
  const genDays = Math.max(1, Math.round((Date.parse(today) - Date.parse(PHYS_GENESIS)) / 86400000));
  const spanOf = (pts) => (pts.length ? Math.max(1, Math.round((Date.parse(today) - Date.parse(pts[0].d)) / 86400000)) : 0);
  const windows = [
    { k: "7-day", days: 7, pts: since(7), flag: "early = water" },
    { k: "30-day", days: 30, pts: since(30) },
    { k: "90-day", days: 90, pts: since(90) },
    { k: "since Day 1", pts: ws.filter((p) => p.d >= PHYS_GENESIS), sub: `${genDays}d` },
  ];
  // Honest windows (truth-audit Phase 4b): with only ~13 days of data the 30/90-day
  // windows hold the SAME points and render identical bars. Label a window that doesn't
  // actually reach back its nominal length with the real span, and drop any window whose
  // point-set is identical to one already shown (no duplicate bars).
  const seen = new Set();
  const rates = [];
  for (const w of windows) {
    if (!w.pts.length) continue;
    const sig = w.pts.length + ":" + w.pts[0].d;
    const span = spanOf(w.pts);
    if (w.days && span < w.days - 1) {
      if (seen.has(sig)) continue; // identical to a shorter window — don't repeat the bar
      w.k = `${span}-day`; // be honest: it's a span-day window, not a full 30/90
    } else if (seen.has(sig)) {
      continue;
    }
    seen.add(sig);
    const s = _slopePerDay(w.pts);
    rates.push({ ...w, wk: s == null ? null : Math.round(s * 7 * 10) / 10 });
  }
  const maxMag = Math.max(0.5, ...rates.map((r) => (r.wk == null ? 0 : Math.abs(r.wk))));
  const row = (r) => {
    if (r.wk == null) return `<div class="rt-row"><span class="rt-label">${esc(r.k)}</span><span class="rt-gauge"></span><span class="rt-v mono rt-na">—  too few weigh-ins</span></div>`;
    const losing = r.wk < 0;
    const width = Math.min(100, (Math.abs(r.wk) / maxMag) * 100);
    const op = (0.4 + 0.6 * Math.min(1, Math.abs(r.wk) / maxMag)).toFixed(2);
    const tone = losing ? "rt-ember" : "rt-ink";
    return `<div class="rt-row"><span class="rt-label">${esc(r.k)}${r.sub ? ` <span class="rt-sub">${esc(r.sub)}</span>` : ""}</span>` +
      `<span class="rt-gauge"><span class="rt-fill ${tone}" style="width:${width.toFixed(0)}%;opacity:${op}"></span></span>` +
      `<span class="rt-v mono">${r.wk > 0 ? "+" : ""}${fmt(r.wk)} lb/wk</span>${r.flag ? `<span class="rt-flag label">${esc(r.flag)}</span>` : ""}</div>`;
  };
  // Staleness honesty: every window here is anchored to the LAST weigh-in — when the
  // scale has been silent past the withings threshold, say so instead of reading as pace.
  const wst = weighinStaleness(j);
  const staleNote = wst.silent
    ? `<p class="rd-meta label">Weigh-ins ended <strong>${esc(_physShortDate(wst.lw))}</strong> — ${wst.days} days ago. Every window above is measured up to that date; this is the pace of the last logged stretch, not the current one.</p>`
    : "";
  return sec("Rate tempo — the pace across windows",
    `<div class="rt-strip">${rates.map(row).join("")}</div>` + staleNote +
    `<p class="rd-meta label">Each bar is a loss rate; the longer and more saturated, the faster. The 7-day runs hot early because a new cut sheds water — it isn't fat coming off that fast, and it will slow. A gain window would read muted ink, never an alarm.</p>`);
}

// P0.7 — BMI, deliberately de-emphasized. Included because HappyScale-literate readers
// expect it, but small, last in Tier 1, and captioned with its own limitation (near-
// meaningless on a heavy frame rebuilding lean mass). Height from the profile, never a hero.
export function physicalBMI(readings, j) {
  const hIn = Number(j.height_inches);
  // #948: Number(null) is 0 — a nulled pre-start weight must hide the BMI, not compute 0.0.
  const latest = readings.length ? Number(readings[readings.length - 1].weight_lbs) : (j.current_weight_lbs != null ? Number(j.current_weight_lbs) : NaN);
  if (!Number.isFinite(hIn) || hIn <= 0 || latest <= 0 || !Number.isFinite(latest)) return "";
  const bmi = Math.round((703 * latest / (hIn * hIn)) * 10) / 10;
  return sec("BMI — included, but kept in its place",
    `<p class="rd-bmi"><span class="rd-bmi-v mono">${fmt(bmi)}</span> <span class="label">BMI</span></p>` +
    `<p class="rd-meta label">BMI is here only because people look for it — it's near-meaningless on a heavy frame carrying real muscle. It can't tell fat from lean, so it reads "obese" for a lineman and a couch alike. The DEXA composition below is the honest version; this is the number to distrust.</p>`);
}

// P1.1 — next-DEXA countdown: the Tier-2 arc anchor. Turns a single scan from a stale tile
// into anticipation ("the next chapter lands in ~X days"). Cut-aware target: ~10 weeks past
// genesis, when fat-vs-lean change finally clears the DEXA error bar — NOT the API's generic
// last+90 cadence (which would fall 2 weeks into the cut, too soon to mean anything). Honest
// that it isn't booked — scheduling it is the P2.1 capture step this countdown waits on.
export function physicalDexaCountdown(d) {
  const x = d.latest_dexa; if (!x || !x.scan_date) return "";
  const genesisMs = Date.parse(PHYS_GENESIS);
  const apiMs = x.next_dexa_recommended ? Date.parse(x.next_dexa_recommended) : 0;
  const targetMs = Math.max(genesisMs + 70 * 86400000, apiMs || 0);
  const today = new Date(); const todayMs = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate());
  const days = Math.round((targetMs - todayMs) / 86400000);
  const td = new Date(targetMs), tStr = `${_PHYS_MON[td.getUTCMonth()]} ${td.getUTCFullYear()}`;
  const sinceLast = Math.round((todayMs - Date.parse(x.scan_date)) / 86400000);
  return sec("The composition arc — scan two is the next chapter",
    `<div class="dx-count"><span class="dx-days mono">${days > 0 ? "~" + days : "due"}</span><span class="dx-unit label">${days > 0 ? "days to the recommended scan two" : "scan two is due"}</span></div>` +
    `<p class="rd-meta label">The last DEXA was ${sinceLast} days ago, <strong>pre-cut</strong>. A second scan around <strong>${tStr}</strong> — roughly ten weeks into the cut — is when fat-vs-lean change finally clears the scan's own error bar and composition <em>velocity</em> becomes real. It isn't booked yet; scheduling it is the next data-capture step, and it's what this countdown is waiting on. Everything below is that one pre-cut scan — a dated snapshot, not a trend.</p>`);
}

// P1.2 — DEXA baseline as ONE dated stacked bar (lean vs fat). A snapshot, never a trend:
// lean is ember (the asset the cut protects), fat muted ink. Dated + pre-cut-labeled, with
// the honest line that this is where the cut STARTED — the scale above shows where it is now.
export function _physDexaAgeDays(scanDate) {
  const t = Date.parse(scanDate); if (!Number.isFinite(t)) return null;
  const today = new Date(); return Math.round((Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate()) - t) / 86400000);
}

export function physicalDexaBaseline(d, journey) {
  const x = d.latest_dexa; if (!x) return "";
  const bc = x.body_composition || {};
  const lean = Number(bc.lean_mass_lb), fat = Number(bc.fat_mass_lb);
  if (!Number.isFinite(lean) || !Number.isFinite(fat)) return "";
  const age = _physDexaAgeDays(x.scan_date);
  const bfp = bc.body_fat_pct != null ? `${fmt(bc.body_fat_pct, 1)}% body fat` : "";
  // #3558: ONE body-fat percentage, not two that disagree. stackedBar's own legend
  // % is fat/(sum of the segments passed in) — passing only {lean, fat} makes that
  // denominator soft tissue only, a DIFFERENT number than body_fat_pct (of
  // total_mass_lb, which also includes bone + residual). Two fixes at once: (a)
  // add the remainder as a third, muted "bone/other" segment so the BAR's own
  // proportions read against the true total, and (b) showPct:false so the only
  // printed body-fat percentage is the caption's real body_fat_pct — never a
  // second, bar-derived one that can round to a different figure.
  const total = Number(bc.total_mass_lb);
  const other = Number.isFinite(total) ? total - lean - fat : NaN;
  const segs = [{ label: "lean mass", value: lean, tone: "ember" }, { label: "fat mass", value: fat, tone: "ink" }];
  if (Number.isFinite(other) && other > 0) segs.push({ label: "bone/other", value: other, tone: "faint" });
  const bar = stackedBar(segs, { label: `Lean vs fat · ${esc(calendarDay(x.scan_date) || x.scan_date)}`, unit: " lb", showPct: false });
  // #3526: pre-start, "this is where the cut started ... shows where it is now" is
  // a temporal premise the scan can't back — nothing has started yet. Branch on the
  // SAME /api/journey.pre_start the other doors' banners use (v4_proof.py's home
  // banner, coaching's pre-start read) rather than a static, dateless claim.
  const preStart = !!(journey && journey.pre_start);
  const cutClause = preStart && journey.start_date
    ? `This is the pre-cut baseline — the cut starts ${esc(_physShortDate(journey.start_date))}.`
    : `This is where the cut <em>started</em>; the weight cockpit above shows where it is now.`;
  return sec("DEXA baseline — lean vs fat (one scan, dated)",
    bar + `<p class="rd-meta label"><strong>Scanned ${esc(calendarDay(x.scan_date) || x.scan_date)}${age != null ? ` · ~${age} days ago` : ""} · pre-cut baseline.</strong> A snapshot, not a trend${bfp ? ` — ${esc(bfp)}` : ""}. ${cutClause} Lean (ember) is the asset the cut is trying to keep while the fat comes off — proven only when scan two lands.</p>`);
}

// P1.3 — visceral fat callout (dated). The fat around the organs — a better predictor of
// metabolic risk than total body-fat %. One figure + a risk-band gauge where ember INTENSITY
// (never red) rises with risk; thresholds are DEXA-system-dependent, so the band is explicitly
// directional, not a diagnosis.
export function physicalVisceralCallout(d) {
  const x = d.latest_dexa; if (!x) return "";
  const bc = x.body_composition || {};
  const vlb = Number(bc.visceral_fat_lb), vg = Number(bc.visceral_fat_g);
  if (!Number.isFinite(vlb) && !Number.isFinite(vg)) return "";
  const lb = Number.isFinite(vlb) ? vlb : vg / 453.592;
  const maxS = 3; // lb full-scale — the drawn zone widths (vf-z1/2/3, CSS) are fixed
  // thirds tied to the REAL 1 lb / 2 lb band boundaries, so maxS can't just grow to
  // fit a bigger datum without also misdrawing where "moderate" ends and "elevated"
  // starts. #3558 (DV-7): the only scan on record already exceeds this scale, which
  // clamped the marker to the right edge (100%) while the aria-label kept asserting
  // "0–3 lb" as if the datum were on it. Clamp the MARKER short of the edge and say
  // so explicitly — never silently misplace it at the boundary as if it fit.
  const offScale = lb > maxS;
  // Clamp the visual marker to 97% max regardless — never flush against the
  // gauge's right edge (the boundary case lb === maxS is still "on scale" for
  // the text/aria below, but a marker rendered at the literal 100% edge reads
  // identically to one that's actually off it, and the track's overflow:hidden
  // can clip a translateX(-50%)-centred dot sitting exactly at 100%).
  const pos = Math.max(0, Math.min(97, (lb / maxS) * 100));
  const band = lb < 1 ? "low" : lb < 2 ? "moderate" : "elevated";
  const age = _physDexaAgeDays(x.scan_date);
  const fig6 = `${fmt(Math.round(lb * 100) / 100)} lb${Number.isFinite(vg) ? ` · ${fmt(Math.round(vg))} g` : ""}`;
  const scaleAria = offScale
    ? `Visceral fat ${esc(fig6)} — ${band} band, off the right edge of the drawn 0–${maxS} lb scale`
    : `Visceral fat ${esc(fig6)} — ${band} band on a directional 0–${maxS} lb scale`;
  return sec("Visceral fat — the number under the number",
    `<div class="vf-wrap"><div class="vf-fig"><span class="vf-v mono">${esc(fig6)}</span><span class="vf-band label vf-${band}">${esc(band)}</span></div>` +
    `<div class="vf-gauge" role="img" aria-label="${scaleAria}"><span class="vf-zone vf-z1"></span><span class="vf-zone vf-z2"></span><span class="vf-zone vf-z3"></span><span class="vf-mark${offScale ? " vf-mark-offscale" : ""}" style="left:${pos.toFixed(1)}%"></span></div>` +
    `<div class="vf-scale label"><span>0</span><span>low · moderate · elevated</span><span>${maxS}${offScale ? "+" : ""} lb</span></div></div>` +
    `<p class="rd-meta label">Visceral fat wraps the organs and drives metabolic risk more than total body-fat % does — it's the number to actually watch, and the one a cut moves early.${offScale ? ` This reading is past the drawn scale's ${maxS} lb edge — still elevated, just off the chart.` : ""} Dated <strong>${esc(calendarDay(x.scan_date) || x.scan_date)}${age != null ? ` · ~${age} days ago` : ""}</strong>, pre-cut. The bands are directional only — DEXA systems disagree on exact cutoffs, so this reads the zone, never a diagnosis.</p>`);
}

// P1.4 — lean / ALMI longevity context, demoted. Appendicular lean mass index is the
// body-comp number that best predicts healthy aging (sarcopenia/frailty). Small: a few figs,
// a one-line reference floor, plain language — out of the raw index table. Dated.
export function physicalLeanLongevity(d) {
  const x = d.latest_dexa; if (!x) return "";
  const idx = x.indices || {}, bc = x.body_composition || {};
  const almi = Number(idx.almi_kg_m2), pct = Number(idx.almi_percentile), lean = Number(bc.lean_mass_lb);
  if (!Number.isFinite(almi) && !Number.isFinite(lean)) return "";
  const FLOOR = 7.0; // commonly-cited male sarcopenia ALMI floor (kg/m²); cutoffs vary
  const clear = Number.isFinite(almi) ? Math.round((almi - FLOOR) * 10) / 10 : null;
  return sec("Lean mass & longevity — the aging number",
    figs([
      Number.isFinite(almi) && fig(fmt(almi, 1), "ALMI · kg/m²"),
      Number.isFinite(pct) && fig(fmt(pct) + "th", "percentile"),
      Number.isFinite(lean) && fig(dualWeight(lean, "lb"), "appendicular + trunk lean"),
    ]) +
    `<p class="rd-meta label">Appendicular lean mass — the muscle on the arms and legs — is the body-comp figure that best predicts how well you age: it's the buffer against sarcopenia and frailty. ${Number.isFinite(almi) ? `At ${fmt(almi, 1)} kg/m²${Number.isFinite(pct) ? `, ${fmt(pct)}th percentile,` : ""} that's ${clear != null && clear > 0 ? `~${fmt(clear)} clear of` : "near"} the ~${FLOOR} sarcopenia floor.` : ""} The cut's whole job is to keep this while the fat comes off — confirmed only when scan two lands. Dated <strong>${esc(calendarDay(x.scan_date) || x.scan_date)}</strong>, pre-cut.</p>`);
}

// P1.5 — PhenoAge (transparent), MARKERS ONLY since the owner's ruling of 2026-11-14. The endpoint no longer serves
// a figure of his own: the Levine formula is linear in chronological age and the 9 markers are public, so the number
// at any precision gave his age away (tests/test_age_inversion.py). What it serves, and this renders, is the
// markers-only reading — what the same 9 markers return for a person of each reference age — plus the 9 inputs.
// Honest "needs marker X" if any input is missing.
function _paOffsetWords(ref) {
  const lo = ref.offset_low, hi = ref.offset_high;
  const y = (v) => `${Math.abs(v).toFixed(1)} years`;
  if (hi <= 0 && lo < 0) return `${Math.abs(hi).toFixed(1)} to ${y(lo)} younger than the calendar`;
  if (lo >= 0 && hi > 0) return `${lo.toFixed(1)} to ${y(hi)} older than the calendar`;
  return `between ${y(lo)} younger and ${y(hi)} older than the calendar`;
}
export function physicalPhenoAge(pa) {
  if (!pa) return "";
  const ref = pa.reference && Array.isArray(pa.reference.points) && pa.reference.points.length >= 2 ? pa.reference : null;
  if (ref) {
    const drivers = pa.drivers || [];
    const driverRows = drivers.map((dv) => {
      const tone = dv.direction === "younger" ? "pa-younger" : dv.direction === "older" ? "pa-older" : "pa-neutral";
      const val = dv.value != null ? `${fmt(dv.value)}${dv.unit ? " " + dv.unit : ""}` : "—";
      return `<div class="pa-driver ${tone}"><span class="pa-d-name">${esc(dv.name)}${dv.derived ? ` <span class="pa-derived">derived</span>` : ""}</span><span class="pa-d-val mono">${esc(val)}</span><span class="pa-d-dir label">${esc(dv.direction || "")}</span></div>`;
    }).join("");
    const points = ref.points.map((p) => `at ${esc(String(p.at_years))}, <strong>${esc(Number(p.reads_years).toFixed(1))}</strong>`).join(" · ");
    return sec("Biological age — PhenoAge (markers only)",
      `<p class="rd-meta label">For a reference adult these 9 markers read <strong>${esc(_paOffsetWords(ref))}</strong> — ${points}. Levine Phenotypic Age (2018) turns 9 standard blood markers and a person's age into a mortality score and back into years. ${pa.as_of ? `Recomputed per blood draw · <strong>${esc(pa.as_of)}</strong>.` : ""} <strong>His own figure isn't published, by design:</strong> the formula moves ${esc(Number(ref.slope).toFixed(2))} years per year of age and the markers are public, so the number at any precision would give his age away. <strong>Caveats:</strong> population-level, not a diagnosis; this is blood-based <em>Phenotypic</em> Age, NOT the DNAm epigenetic clock; it's volatile to single markers (a CRP spike from a cold can swing it). <a href="/data/labs/">See the full bloodwork →</a></p>` +
      `<details class="pa-details"><summary class="pa-sum label">The 9 markers driving it — show the inputs</summary><div class="pa-drivers">${driverRows}</div>` +
      `<p class="rd-meta label">Ember = the marker is pushing the number <em>younger</em> vs a healthy reference; muted = older; faint = neutral. Lymphocyte % is derived from absolute lymphocytes ÷ WBC.</p></details>`);
  }
  if (pa.phenoage == null) {
    const miss = (pa.missing || []).join(", ");
    return sec("Biological age — PhenoAge (transparent)",
      `<p class="rd-meta label">Phenotypic Age needs all 9 blood markers and is never approximated from partial data${miss ? ` — waiting on: <strong>${esc(miss)}</strong>` : ""}. It fills in at the next complete draw.</p>`);
  }
  // A payload that still carries a figure of his own (a stale cache from before 2026-11-14) is not rendered.
  return "";
}

// P2.1–P2.5 — new-capture + velocity, honestly gated. Each is a real capability with an
// honest empty/pending state until the data exists; none fabricate or surface a gated metric.
// P2.4 (composition velocity) STAYS a placeholder until a SECOND valid DEXA exists and the
// delta clears least-significant-change — never built off one scan.
export function physicalCaptureBacklog(d, pa) {
  const x = d.latest_dexa || {};
  const haveTape = d.tape_measurements && Object.keys(d.tape_measurements).length;
  const cards = [];
  // P2.1 — DEXA cadence / scan-two scheduling (drives the countdown; unlocks velocity).
  cards.push(`<div class="cap-card"><h3 class="cap-h">Scan two — scheduling <span class="cap-tag">unlocks velocity</span></h3><p class="rd-meta label">A second DEXA ~10 weeks into the cut turns every composition figure above from a dated snapshot into a real fat-vs-lean <em>trajectory</em>. Booking it is the single highest-value capture step — it's what the countdown at the top of the arc is waiting on. Not yet scheduled.</p></div>`);
  // P2.2 — tape measurements (between-DEXA proxy). #3662: when the API flags a
  // measurer change between the latest and prior session, that note renders here —
  // never left implicit in the raw deltas below.
  const measurerNote = haveTape && d.tape_measurements.measurer_changed && d.tape_measurements.measurer_change_note
    ? `<p class="rd-flag-note label">⚑ ${esc(d.tape_measurements.measurer_change_note)}</p>`
    : "";
  cards.push(`<div class="cap-card"><h3 class="cap-h">Tape measurements <span class="cap-tag">${haveTape ? "flowing" : "needs capture"}</span></h3><p class="rd-meta label">${haveTape ? "Tape sessions are logging — a cheap, frequent proxy for the silhouette and segmental change between scans." : "Zero sessions yet. A monthly tape (waist, hips, limbs) is the cheap, frequent proxy that keeps the silhouette honest between the expensive scans. Awaiting the first measurement."}</p>${measurerNote}</div>`);
  // P2.3 — progress photos (PRIVATE by default; explicit opt-in before any public render).
  cards.push(`<div class="cap-card"><h3 class="cap-h">Progress photos <span class="cap-tag cap-private">private by default</span></h3><p class="rd-meta label">The most powerful change signal and the most sensitive — so they're private by default, never rendered here without an explicit opt-in. The faceless silhouette above is the public-safe stand-in. No photo is shown.</p></div>`);
  // P2.4 — composition velocity (GATED on scan two + LSC).
  cards.push(`<div class="cap-card"><h3 class="cap-h">Composition velocity <span class="cap-tag">awaits scan two</span></h3><p class="rd-meta label">Lean/fat/visceral change per week — the number everyone wants — stays blank on purpose. One DEXA is a point; velocity needs a second valid scan AND a delta that clears the scan's least-significant-change, or it's noise dressed as progress. Until then, weight is the only honest "change." Placeholder, not hidden.</p></div>`);
  // P2.5 — complementary ages (optional; PhenoAge stays the anchor; WHOOP Age NOT built).
  cards.push(`<div class="cap-card"><h3 class="cap-h">Complementary ages <span class="cap-tag">secondary lenses</span></h3><p class="rd-meta label">Vascular age (Withings pulse-wave velocity) and a VO₂max fitness age could sit beside PhenoAge as secondary lenses — PhenoAge stays the anchor. WHOOP's "age" isn't in their official API (only a fragile unofficial scrape), so it's deliberately not built. Awaiting the source wiring.</p></div>`);
  return sec("What unlocks the arc — the capture backlog",
    `<div class="cap-grid">${cards.join("")}</div>` +
    `<p class="rd-meta label">Each of these is a real capability waiting on data, not a stub — honest empty states, ranked by what would move the picture most. Composition velocity is gated hardest: it does not get built off a single scan.</p>`);
}

// P1.6 — full-scan expander (dated). The remaining indices / segmental / bone numbers tucked
// behind a "full scan" disclosure, all dated. The +3.9 bone T-score is SUPPRESSED as an
// artifact (a T-score that high is physiologically implausible — almost certainly a parse
// error), shown as a flag, never as fact. The DEXA "Body Score" is already gone (never
// surfaced in the redesign — replaced by transparent PhenoAge above).
export function physicalFullScanExpander(d) {
  const x = d.latest_dexa; if (!x) return "";
  const idx = x.indices || {}, bone = x.bone || {}, sf = x.segmental_fat || {}, sl = x.segmental_lean || {};
  const tval = Number(bone.t_score);
  const tImplausible = Number.isFinite(tval) && tval >= 3;
  const boneBlock = `<h3 class="hb-group label">Bone density</h3>` + (
    tImplausible
      ? `<p class="rd-flag-note label">⚑ Bone T-score reported <strong>+${esc(fmt(tval, 1))}</strong> — suppressed as a likely scan artifact: a T-score that high is physiologically implausible (it would mean bone density ~4 SD above the young-adult peak). Treated as a parse/scan error pending a re-read, not shown as a result.</p>`
      : kvtable(bone)
  );
  const idxSlim = {};
  for (const k of ["ffmi_kg_m2", "fmi_kg_m2", "ffmi_rating", "fmi_rating"]) if (idx[k] != null) idxSlim[k] = idx[k];
  const inner =
    (Object.keys(idxSlim).length ? `<h3 class="hb-group label">Indices (FFMI / FMI)</h3>${kvtable(idxSlim)}` : "") +
    boneBlock +
    (Object.keys(sf).length ? `<h3 class="hb-group label">Segmental fat %</h3>${kvtable(sf)}` : "") +
    (Object.keys(sl).length ? `<h3 class="hb-group label">Segmental lean</h3>${kvtable(sl)}` : "");
  return sec("The full scan — everything else, dated",
    `<details class="fs-exp"><summary class="pa-sum label">Open the full ${esc(calendarDay(x.scan_date) || "DEXA")} scan — indices, segmental, bone</summary><div class="fs-body">${inner}</div></details>` +
    note(`Every figure here is from the single ${esc(calendarDay(x.scan_date))} pre-cut scan — a dated snapshot, not a trend. Composition velocity unlocks at scan two.`));
}

// #1119 — the two-tier structure made explicit: a labeled group-head for the fluid
// (daily) block and for the checkpoint (slow) block. The cadence chips render from the
// API's measurement metadata (physical_overview.cadences ← source_registry + the DEXA
// recheck interval), never hand-typed here.
export function physicalTierHead(title, desc, chips) {
  const chipHtml = (chips || []).filter(Boolean).map((c) => `<span class="tier-cad label">${esc(c)}</span>`).join("");
  return `<section class="rd-grouphead tier-head"><div class="tier-row"><h2 class="rd-h">${esc(title)}</h2>${chipHtml}</div>${desc ? `<p class="rd-desc">${esc(desc)}</p>` : ""}</section>`;
}

// #1119 — cadence labels from the payload's metadata. Fail-soft for an older cached
// payload without `cadences`: the DEXA interval is derived from the payload's own dates
// (still metadata, not a hand-typed number); anything underivable is simply omitted.
export function physicalCadences(d) {
  const c = (d && d.cadences) || {};
  const lbl = (k) => (c[k] && c[k].label) || null;
  const out = { weight: lbl("weight"), dexa: lbl("dexa"), phenoage: lbl("phenoage"), tape: lbl("tape") };
  if (!out.dexa && d && d.latest_dexa && d.latest_dexa.scan_date && d.next_dexa_recommended) {
    const days = Math.round((Date.parse(d.next_dexa_recommended) - Date.parse(d.latest_dexa.scan_date)) / 86400000);
    if (Number.isFinite(days) && days > 0) out.dexa = `DEXA — re-scanned ~every ${days} days`;
  }
  return out;
}

export async function renderPhysical(d) {
  const [wp, wj, pa] = await Promise.all([tryJSON("/api/weight_progress"), tryJSON("/api/journey"), tryJSON("/api/phenoage")]);
  const readings = (wp && wp.weight_progress) || [];
  const j = (wj && wj.journey) || {};
  const goal = j.goal_weight_lbs ?? 185;
  const cad = physicalCadences(d);
  const parts = [];
  // ── TIER 1 — the weight cockpit (daily) — the fluid block leads the page (#1119) ──
  parts.push(physicalTierHead("The daily signal",
    "The fluid layer — the numbers that move morning to morning. Sparse early in a cycle; it thickens with every weigh-in.",
    [cad.weight]));
  parts.push(physicalTrendHero(readings, j, goal)); // P0.1
  if (j.start_weight_lbs != null && j.current_weight_lbs != null) parts.push(dataFigure(j)); // P0.2 — silhouette scrubber (links to the trend marker)
  parts.push(physicalStatCluster(readings, j, goal)); // P0.3 — stat cluster (replaces DEXA % as top figures)
  parts.push(physicalMilestoneLadder(readings, j, goal)); // P0.4 — milestone ladder (the vertical measuring-rule signature)
  parts.push(physicalRateTempo(readings, j)); // P0.5 — rate tempo strip (ember-intensity slope-gauges)
  // P0.6 — projection cone (widening; rate from the readings, rungs date-marked; the bet, gradeable).
  // Staleness gate: a projection extended from a scale that's been silent past the
  // withings threshold is a forecast off dead data — pause it honestly instead.
  const _wStale = weighinStaleness(j);
  if (readings.length >= 3 && _wStale.silent) {
    parts.push(sec("Projection to 185 — paused",
      `<p class="rd-meta label">No live projection is drawn from a silent scale — the last weigh-in was <strong>${esc(_physShortDate(_wStale.lw))}</strong>, ${_wStale.days} days ago. The cone resumes at the next weigh-in; the pause is part of the honest record, not an error.</p>`));
  } else if (readings.length >= 3) {
    const ws6 = readings.map((r) => ({ d: r.date, w: Number(r.weight_lbs) })).filter((p) => Number.isFinite(p.w));
    const slope = _slopePerDay(ws6.slice(-30));
    const ratePerWeek = slope != null ? Math.round(slope * 7 * 100) / 100 : (j.weekly_rate_lbs ?? null);
    const last6 = ws6[ws6.length - 1];
    const rungList = []; for (let w = Math.floor((last6.w - 5) / 10) * 10; w > goal; w -= 10) rungList.push(w);
    // #4182 (S15): the title and caption say what the chart DRAWS. With no dated
    // projection (or a provisional rate) it is a point trajectory, not a cone — the old
    // "the cone, not a line" title contradicted its own chart.
    const _band = !j.rate_provisional && j.weekly_rate_ci_low != null && j.weekly_rate_ci_high != null;
    const _projTitle = j.projected_goal_date ? `Toward ${fmt(goal)} — the projection, with its range` : `Toward ${fmt(goal)} — no dated projection yet`;
    parts.push(sec(_projTitle,
      projectionCone({ date: last6.d, w: last6.w }, goal, ratePerWeek, {
        provisional: !!j.rate_provisional, rungs: rungList, label: "Projected weight → 185",
        // #551 — the fan edges bind to the REAL block-bootstrap slope CI, and the dated bet
        // to the backend's OWN goal-date range. Honest fallback (no CI) draws the line only.
        rateCiLow: j.weekly_rate_ci_low, rateCiHigh: j.weekly_rate_ci_high,
        goalDateRange: { earliest: j.projected_goal_date_earliest, latest: j.projected_goal_date_latest },
        confidence: j.projection_confidence,
      }) +
      (_band
        ? `<p class="rd-meta label">The band is the real ${j.projection_confidence != null ? Math.round(Number(j.projection_confidence) * 100) + "% " : ""}confidence interval on the loss slope — wide because the rate is young, tightening as weigh-ins accrue.${j.projected_goal_date ? " The dated range is the engine's own, checked against what actually happens." : " No date is attached until the engine will stand behind one."}</p>`
        : "")));  // no band: the chart's own caption already says there is no dated projection
  }
  parts.push(physicalBMI(readings, j)); // P0.7 — BMI (de-emphasized, last in Tier 1)
  // ── TIER 2 — the composition arc (episodic) — the checkpoint block, grouped and
  // labeled with its actual cadence (#1119) ──
  parts.push(physicalTierHead("The checkpoints",
    "The slow measurements, grouped and dated — they move on scans and blood draws, not mornings. Read them as chapters, not a feed.",
    [cad.dexa, cad.phenoage, cad.tape]));
  parts.push(physicalDexaCountdown(d)); // P1.1 — next-DEXA countdown (arc anchor)
  parts.push(physicalDexaBaseline(d, j)); // P1.2 — dated lean-vs-fat baseline (one scan, not a trend)
  parts.push(physicalVisceralCallout(d)); // P1.3 — visceral fat callout + risk band (dated)
  parts.push(physicalLeanLongevity(d)); // P1.4 — lean/ALMI longevity context (dated, demoted)
  parts.push(physicalPhenoAge(pa)); // P1.5 — transparent PhenoAge (Option A: no chronological/gap)
  parts.push(physicalFullScanExpander(d)); // P1.6 — full-scan expander, dated; +3.9 T-score suppressed
  parts.push(physicalCaptureBacklog(d, pa)); // P2.1–P2.5 — capture backlog, honestly gated
  return parts.join("");
}

// P0.1 — The Lift Index: per-lift estimated-1RM TREND (sparkline + ▲/▼/flat tag), never a
// 1RM target/"goal met". Frame = building the engine, not PRs. Ember = load up; down = muted
// ink (never red); honesty gate: no arrow/slope until ~3+ sessions of that lift.
export function liftIndex(benchmarks) {
  const tiles = (benchmarks || []).map((l) => {
    const hist = (l.history || []).map((h) => h.e1rm).filter((v) => Number.isFinite(v));
    const sess = l.sessions != null ? l.sessions : hist.length;
    if (sess < 3) {
      return `<div class="li-tile li-thin"><span class="li-name">${esc(ttl(l.lift))}</span>` +
        `<span class="li-fill label">fills in — ${fmt(sess)} session${sess === 1 ? "" : "s"} logged</span></div>`;
    }
    const first = hist[0], last = hist[hist.length - 1], delta = last - first;
    const thr = Math.max(2, first * 0.02);
    const tag = delta > thr ? `<span class="li-tag li-up">▲ load up</span>`
      : delta < -thr ? `<span class="li-tag li-down">▼ load down</span>`
        : `<span class="li-tag li-flat">› holding</span>`;
    return `<div class="li-tile"><div class="li-top"><span class="li-name">${esc(ttl(l.lift))}</span>${tag}</div>` +
      sparkline(hist) +
      `<span class="li-meta label">est. ${dualWeight(last, "lb")} · ${fmt(sess)} sessions</span></div>`;
  }).join("");
  return `<div class="li-grid">${tiles}</div>`;
}

export const _weekKey = (iso) => { const d = new Date(iso + "T00:00:00"); const off = (d.getDay() + 6) % 7; d.setDate(d.getDate() - off); return d.toISOString().slice(0, 10); };

// §0 hero — the session-volume ramp (P0.2): building, with the load watched. WoW % +
// honest "ACWR unlocks ~4 weeks" placeholder; two-voice load-management caution (signed off).
export function trainingVolumeRamp(workouts) {
  const sess = (workouts || []).filter((w) => w.total_volume_kg != null && w.date).slice().sort((a, b) => (a.date < b.date ? -1 : 1));
  if (!sess.length) return "";
  const series = sess.map((w) => ({ date: w.date, value: w.total_volume_kg }));
  const first = sess[0].total_volume_kg, last = sess[sess.length - 1].total_volume_kg;
  const ratio = first > 0 ? last / first : null;
  const byWeek = {};
  for (const w of sess) { const k = _weekKey(w.date); byWeek[k] = (byWeek[k] || 0) + w.total_volume_kg; }
  const weeks = Object.keys(byWeek).sort();
  let wow = null;
  if (weeks.length >= 2) { const a = byWeek[weeks[weeks.length - 2]], b = byWeek[weeks[weeks.length - 1]]; if (a > 0) wow = Math.round((b / a - 1) * 100); }
  const chart = lineChart(series, { valueKey: "value", unit: " kg", label: "Per-session volume", spine: true, emptyMsg: "The volume ramp draws in as sessions accrue." });
  const rmult = ratio ? ratio.toFixed(1) : "—";
  // Staleness honesty (truth audit 2026-07-10): a 30-day series with no session in
  // over a week isn't "BUILDING" — it's a layoff, and the connective-tissue caution
  // flips to apply to the RESTART, not the ramp.
  const lastDate = String(sess[sess.length - 1].date || "").slice(0, 10);
  const daysSince = /^\d{4}-\d{2}-\d{2}$/.test(lastDate) ? Math.round((Date.parse(todayPT()) - Date.parse(lastDate)) / 86400000) : null;
  const layoff = daysSince != null && daysSince > 7;
  if (layoff) {
    const machineL = [`${sess.length} sessions in the window`, `last session ${_physShortDate(lastDate)}`, `${daysSince} days since`].join(" · ");
    const serifL = `No sessions in ${daysSince} days — the ramp is paused, not building. The connective-tissue caution doesn't disappear on a layoff; it moves to the RESTART: tendons detrain slower than enthusiasm returns, so the first weeks back are the ones to ramp gently, not the chart above.`;
    return sec("The volume ramp — paused, not building",
      chart + `<p class="rd-meta label">Last session ${esc(_physShortDate(lastDate))} — the line above is the last active stretch, not the current week.</p>` +
      `<div class="two-voice"><p class="tv-machine"><span class="tv-mark">›</span> ${esc(machineL)}</p><p class="tv-human">${esc(serifL)}</p></div>`);
  }
  const machine = [`${sess.length} sessions`, `${fmt(Math.round(first))} → ${fmt(Math.round(last))} kg`, ratio ? `×${rmult} so far` : null, wow != null ? `week over week ${wow >= 0 ? "+" : ""}${wow}%` : null, "the weekly load gauge needs ~4 weeks"].filter(Boolean).join(" · ");
  const serif = `Session volume roughly ${rmult}×'d ${weeks.length <= 1 ? "this week" : "over the window"} — ${fmt(Math.round(first))} → ${fmt(Math.round(last))} kg. That's how a foundation gets built, but it's also the kind of jump where connective tissue — which adapts slower than muscle — starts writing cheques the joints have to cash. Nothing here says too much yet; only that the rate is worth watching. The acute:chronic load ratio that would flag it properly needs ~4 weeks of history — until then this is watched, not judged.`;
  const note2 = `<p class="rd-meta label">${weeks.length < 2 ? "Week-over-week fills in next week · " : ""}ACWR (acute:chronic load) unlocks at ~4 weeks.</p>`;
  return sec("The volume ramp — building, with the load watched",
    chart + note2 + `<div class="two-voice"><p class="tv-machine"><span class="tv-mark">›</span> ${esc(machine)}</p><p class="tv-human">${esc(serif)}</p></div>`);
}

// §0 hero (twin) — RHR decline (P0.3), promoted out of vitals. The inversion: RHR-DOWN is
// the WIN → reads ember-positive (the engine answering), with a multi-factorial caveat in
// mono. Refuses <4 points. Binds pulse_history rhr_bpm.
export function trainingRHRHero(hist, baselineChange = null) {
  const series = (hist || []).map((h) => ({ date: h.date, value: h.rhr_bpm })).filter((p) => Number.isFinite(Number(p.value)));
  if (series.length < 4) return "";
  const first = series[0].value, last = series[series.length - 1].value, delta = Math.round(last - first);
  const down = delta < 0;
  const chart = lineChart(series, { valueKey: "value", unit: " bpm", label: "Resting heart rate · nightly", spine: true, baselineChange });
  // #5029 — when the series spans the served baseline change, a drop across it is the baseline moving,
  // not the engine answering: the copy stops scoring the whole-series delta and reads only the side after it.
  const bcIdx = baselineChangeIndex(series.map((p) => p.date), baselineChange);
  if (bcIdx > 0) {
    const post = series.slice(bcIdx), pd = post.length >= 2 ? Math.round(post[post.length - 1].value - post[0].value) : null;
    const since = pd == null ? "too few readings since it to read a direction yet" : pd < 0 ? "drifting down" : pd > 0 ? "drifting up" : "holding flat";
    const machineBC = `RHR ${fmt(first)} → ${fmt(last)} bpm · the line breaks at the baseline change (${fmtShort(post[0].date)}) — compare within each side, never across it · not a VO2max claim`;
    const serifBC = `The step down at the baseline change is the baseline moving, not a fitness gain, so it isn't read as one. Only the direction within one side of the break counts: since the change it's ${since} — early, and not a fitness verdict either way.`;
    return sec("Resting heart rate — read within each side of the baseline change",
      chart + `<div class="two-voice"><p class="tv-machine"><span class="tv-mark">›</span> ${esc(machineBC)}</p><p class="tv-human">${esc(serifBC)}</p></div>`);
  }
  const machine = `RHR ${fmt(first)} → ${fmt(last)} bpm · ${delta <= 0 ? "−" : "+"}${fmt(Math.abs(delta))} since the cut began · multi-factorial (fluid · sleep · deload), not a VO2max claim`;
  const serif = down
    ? `The resting heart rate is drifting down — and down is the win here: the engine starting to answer the work. Early in a cut that's the body responding, not a fitness verdict yet, but it's the direction you want.`
    : `Resting heart rate is holding ${delta === 0 ? "flat" : "up"} so far — early-cut noise more than signal; the engine's read fills in as the weeks accrue.`;
  return sec("Resting heart rate — the engine answering",
    chart + `<div class="two-voice"><p class="tv-machine"><span class="tv-mark">›</span> ${esc(machine)}</p><p class="tv-human">${esc(serif)}</p></div>`);
}

// P1.4 — Stylized anatomical body-map (front + back), each muscle zone shaded by ember
// intensity = weekly working sets vs its optimal band. ONE hue (intensity), never red.
// Signed off despite the app-cliché cost. Binds muscle_volume.
export function muscleBodyMap(mv) {
  if (!mv || !mv.length) return "";
  const by = {}; for (const m of mv) by[m.muscle] = m;
  const op = (name) => { const m = by[name]; if (!m) return 0.1; return Math.max(0.12, Math.min(1, m.sets_per_week / (m.MAV_hi || 16))); };
  const z = (name, shape) => `<g class="bm-zone" style="--o:${op(name).toFixed(2)}"><title>${esc(by[name] ? `${name}: ${by[name].sets_per_week}/wk · ${by[name].status}` : `${name}: none logged`)}</title>${shape}</g>`;
  const head = (cx) => `<circle class="bm-head" cx="${cx}" cy="20" r="13"/>`;
  const S = 140;
  const front = head(64) +
    z("Shoulders", `<ellipse class="bm-m" cx="44" cy="46" rx="13" ry="9"/><ellipse class="bm-m" cx="84" cy="46" rx="13" ry="9"/>`) +
    z("Chest", `<rect class="bm-m" x="48" y="42" width="32" height="22" rx="6"/>`) +
    z("Biceps", `<ellipse class="bm-m" cx="30" cy="80" rx="8" ry="16"/><ellipse class="bm-m" cx="98" cy="80" rx="8" ry="16"/>`) +
    z("Core", `<rect class="bm-m" x="50" y="66" width="28" height="40" rx="5"/>`) +
    z("Quads", `<rect class="bm-m" x="46" y="112" width="15" height="46" rx="6"/><rect class="bm-m" x="67" y="112" width="15" height="46" rx="6"/>`) +
    z("Calves", `<rect class="bm-m" x="47" y="166" width="13" height="36" rx="5"/><rect class="bm-m" x="68" y="166" width="13" height="36" rx="5"/>`) +
    `<text class="bm-cap" x="64" y="220">front</text>`;
  const back = head(64 + S) +
    z("Shoulders", `<ellipse class="bm-m" cx="${44 + S}" cy="46" rx="13" ry="9"/><ellipse class="bm-m" cx="${84 + S}" cy="46" rx="13" ry="9"/>`) +
    z("Back", `<rect class="bm-m" x="${48 + S}" y="44" width="32" height="40" rx="6"/>`) +
    z("Triceps", `<ellipse class="bm-m" cx="${30 + S}" cy="80" rx="8" ry="16"/><ellipse class="bm-m" cx="${98 + S}" cy="80" rx="8" ry="16"/>`) +
    z("Glutes", `<rect class="bm-m" x="${50 + S}" y="88" width="28" height="20" rx="8"/>`) +
    z("Hamstrings", `<rect class="bm-m" x="${46 + S}" y="110" width="15" height="48" rx="6"/><rect class="bm-m" x="${67 + S}" y="110" width="15" height="48" rx="6"/>`) +
    z("Calves", `<rect class="bm-m" x="${47 + S}" y="166" width="13" height="36" rx="5"/><rect class="bm-m" x="${68 + S}" y="166" width="13" height="36" rx="5"/>`) +
    `<text class="bm-cap" x="${64 + S}" y="220">back</text>`;
  return sec("The body map — volume by muscle",
    `<figure class="chart bodymap"><svg viewBox="0 0 270 232" role="img" aria-label="Body map shaded by per-muscle weekly volume, front and back.">${front}${back}</svg>` +
    `<figcaption class="chart-cap label">Ember intensity = working sets vs the optimal band — brighter is more trained. Hover a muscle for its sets/week.</figcaption></figure>`);
}

// P1.1 — Effort / autoregulation: avg working-set RPE per session (Hevy logs RPE per set).
// Renders only when RPE is actually logged; the trend draws at 4+ sessions.
export function trainingRPE(workouts) {
  const sess = [];
  for (const w of workouts || []) {
    const rpes = [];
    for (const e of w.exercises || []) for (const s of e.sets || []) { const r = Number(s.rpe); if (Number.isFinite(r) && r > 0) rpes.push(r); }
    if (rpes.length) sess.push({ date: w.date, avg: rpes.reduce((a, b) => a + b, 0) / rpes.length, n: rpes.length });
  }
  if (!sess.length) return "";
  sess.sort((a, b) => (a.date < b.date ? -1 : 1));
  const series = sess.map((s) => ({ date: s.date, value: Math.round(s.avg * 10) / 10 }));
  const last = series[series.length - 1].value;
  const chart = series.length >= 4
    ? lineChart(series, { valueKey: "value", unit: "", label: "Average effort per session, 1–10 (RPE, rate of perceived exertion)", spine: true })
    : `<p class="rd-meta label">Latest session effort ${last} of 10 · ${series.length} session${series.length === 1 ? "" : "s"} — the trend draws in at 4+.</p>`;
  return sec("How hard each session felt",
    chart + `<p class="rd-meta label">The average effort Matthew logs for his working sets, on the 1–10 RPE scale (rate of perceived exertion) — how hard the work actually felt. It feeds the session load below.</p>`);
}

// P1.2 — Internal load: session sRPE = session RPE × duration (min). The honest input for ACWR.
export function trainingSRPE(workouts) {
  const sess = [];
  for (const w of workouts || []) {
    const rpes = [];
    for (const e of w.exercises || []) for (const s of e.sets || []) { const r = Number(s.rpe); if (Number.isFinite(r) && r > 0) rpes.push(r); }
    const dur = Number(w.duration_min);
    if (rpes.length && Number.isFinite(dur) && dur > 0) {
      const avg = rpes.reduce((a, b) => a + b, 0) / rpes.length;
      sess.push({ date: w.date, srpe: Math.round(avg * dur) });
    }
  }
  if (!sess.length) return "";
  sess.sort((a, b) => (a.date < b.date ? -1 : 1));
  const rows = sess.map((s) => ({ label: fmtShort(s.date).split(" ")[1] || "", value: s.srpe }));
  return sec("Load per session — effort × minutes",
    barChart(rows, { valueKey: "value", labelKey: "label", label: "Session load (effort 1–10 × minutes)" }) +
    `<p class="rd-meta label">Session load = how hard it felt × how long it lasted (sports scientists call it sRPE). It is the input for the weekly load gauge, which unlocks at ~4 weeks, not before.</p>`);
}

/* #3523 (ADR-104) — "This week — daily movement", as a PURE builder so the three
   states that matter (a pre-genesis week, Day 1, a week with real data) can be
   pinned by tests/js instead of only existing inside an async render.

   The defect it closes: `weekly_physical_summary`'s query window is clamped to
   EXPERIMENT_START by `_experiment_date`, so a calendar day before genesis was never
   asked about — yet the handler built its 7-day array unconditionally and stamped
   `total_active_minutes: round(0)` on every one of them. `fmt` returns "—" for null
   but "0" for 0, so a single absence was encoded TWO ways in the same row: steps "—"
   beside active-min "0". The table then read "Sat — 0 · Sun — 0 · …" — seven days of
   measured stillness that were never measured at all. The API now sends null for a
   pre-genesis day (that is the real fix; the front end cannot tell 0-the-measurement
   from 0-the-fabrication), and this caption says WHY the week opens with dashes. */
export function movementWeekBody(days) {
  const rows = (days || []).map((x) => `<tr><td class="rd-name">${esc(x.day_of_week || x.date)}</td><td class="num">${fmt(x.steps)}</td><td class="num">${fmt(x.total_active_minutes)}</td></tr>`).join("");
  const pre = (days || []).filter((x) => x && x.pre_genesis).length;
  const note = pre
    ? `<p class="rd-meta label">${pre} of these ${(days || []).length} days fall before Day 1 — outside the experiment window, so they read as absence in every column, never as zero minutes of movement.</p>`
    : "";
  return `<table class="rd-tbl"><thead><tr><th>day</th><th>steps</th><th>active min</th></tr></thead><tbody>${rows}</tbody></table>` + note;
}

// #4182 — the training fold: the 30-day count split the way the reader thinks about it
// (gym sessions vs walks), distance, steps with the days behind the average, and the
// latest day named in words. Split only when the parts sum to the served total — else
// "including", never a split that doesn't add up.
// #4370: the window is the one the API actually counted over — "in the 22 days since the
// experiment began" until it is 30 days old, never a flat "in 30 days" it cannot have.
export function trainingWindow(t, now) {
  return servedWindow(t, 30, genesisCount(now).dayN);
}
export function trainingFold(d, wo, now) {
  const t = (d && d.training) || {}, w = (d && d.walking) || {};
  if (t.workouts_30d == null) return null;
  const n = Number(t.workouts_30d), gym = t.strength_sessions_30d, walks = w.total_walks_30d;
  const phrase = windowPhrase(trainingWindow(t, now));
  let s = `${n} session${n === 1 ? "" : "s"}${phrase ? " " + phrase : ""}`;
  if (gym != null && walks != null) s += Number(gym) + Number(walks) === n ? ` — ${gym} in the gym, ${walks} walks` : ` — including ${gym} in the gym and ${walks} walks`;
  const bits = [s + "."];
  const move = [
    w.total_miles_30d != null && `${fmt(w.total_miles_30d)} miles walked`,
    w.avg_daily_steps != null && `${Number(w.avg_daily_steps).toLocaleString("en-US")} steps a day${w.avg_daily_steps_n ? `, averaged over ${w.avg_daily_steps_n} days` : ""}`,
  ].filter(Boolean);
  if (move.length) bits.push(move.join("; ") + ".");
  const gymDates = ((wo && wo.workouts) || []).map((x) => String(x.date || "").slice(0, 10)).filter((x) => /^\d{4}-\d{2}-\d{2}$/.test(x));
  const walkDates = (d.cardio_sessions || []).filter((c) => /walk/i.test(String(c.sport || ""))).map((c) => String(c.date || "").slice(0, 10));
  const latest = [...gymDates, ...walkDates].sort().pop();
  if (latest) {
    const kinds = [gymDates.includes(latest) && "a gym session", walkDates.includes(latest) && "a walk"].filter(Boolean);
    bits.push(`Latest: ${kinds.join(" and ")}, ${dayInWords(latest)}.`);
  }
  return { text: bits.join(" "), through: latest || null };
}

export async function renderTraining(d) { const t = d.training || {}; const _win = trainingWindow(t); const _wd = _win && !_win.full ? `${_win.days}d` : "30d", _wday = _win && !_win.full ? `${_win.days}-day` : "30-day"; const [str, wk, wo, ph, sc] = await Promise.all([tryJSON("/api/strength_benchmarks"), tryJSON("/api/weekly_physical_summary"), tryJSON("/api/workouts"), tryJSON("/api/pulse_history"), tryJSON("/api/social_context?route=training")]); const ctxSec = socialContextSection((sc && sc.items) || [], "From the broadcast — training posts"); const ramp = trainingVolumeRamp((wo && wo.workouts) || []); const rhrHero = trainingRHRHero((ph && ph.pulse_history) || [], (ph && ph.baseline_change) || null); const head = figs([fig(t.workouts_30d ?? "—", `workouts · ${_wd}`), fig(t.weekly_avg ?? "—", "weekly avg"), t.z2_pct != null && fig(t.z2_pct + "%", "zone-2 target"), t.strength_sessions_30d != null && fig(t.strength_sessions_30d, `strength · ${_wd}`), d.walking && d.walking.avg_daily_steps != null && fig(fmt(d.walking.avg_daily_steps), "avg daily steps")]); const _cardioHR = (d.cardio_sessions || []).filter((c) => c.avg_hr != null && c.minutes); const hrSec = _cardioHR.length ? sec("Heart rate on cardio — is the easy work staying easy?", barChart(_cardioHR.slice(0, 12).map((c) => ({ label: String(c.sport || "—").slice(0, 8), value: Math.round(Number(c.avg_hr)) })), { valueKey: "value", labelKey: "label", label: "Avg HR per cardio session (bpm)" }) + `<p class="rd-meta label">Easy aerobic work should sit low (≈ under 129 bpm, ~70% of max) — proof the base stays base. Lifting HR isn't shown: Whoop returns 0 HR-zone minutes for lifts, so that's an honest gap an HR strap would fill — never a 0 bar.</p>`) : ""; const z2v = t.z2_weekly_avg_min, z2t = t.z2_target_min || 150, z2cur = t.z2_trailing_7d_min; const z2CurLine = z2cur != null ? `<p class="rd-meta label">This week (trailing 7 days): <strong>${fmt(Math.round(z2cur))} min</strong> vs the ${fmt(z2t)}-min target${z2v != null && z2v >= z2t && z2cur < z2t * 0.5 ? ` — the ${_wday} average above is history carrying a quiet current week, not the present pace` : ""}.</p>` : ""; const z2Sec = z2v != null ? sec("Easy cardio — minutes a week in Zone 2", targetSpine(z2v, z2t, { valueLabel: `Zone 2 min/wk · ${_wday} avg`, targetLabel: "150 target", unit: " min", label: `Zone-2 minutes per week · ${_wday} average` }) + z2CurLine + `<p class="rd-meta label">Zone 2 is easy, conversational-pace cardio, counted as the minutes Whoop and Strava actually record in their own Zone 2 — gym bike, elliptical and treadmill time logged in Hevy counts as cardio minutes, not Zone 2. The spine is a ${_wday} average — the current week is stated above it, honestly.</p>`) : ""; const lifts = (str && str.benchmarks) || []; const strSec = lifts.length ? sec("Strength — is the load going up?", liftIndex(lifts) + `<p class="rd-meta label">Each lift's one-rep max (1RM) is estimated from its working sets with the Epley formula — a direction, not a goal. Foundation block: building the engine, not chasing PRs.</p>`) : ""; const days = (wk && wk.days) || []; const wkSec = days.length ? sec("This week — daily movement", movementWeekBody(days)) : ""; const rpeSec = trainingRPE((wo && wo.workouts) || []); const srpeSec = trainingSRPE((wo && wo.workouts) || []); const hrStrapSec = sec("Lifting HR zones — coming online", `<div class="nut-coming"><p class="rd-archive">Whoop returns 0 HR-zone minutes for lifting, so the cardiovascular cost of the lifts is a gap. A chest HR strap worn during sessions would fill it — turning "how hard did the lift tax the engine" from blank into data. <span class="confidence conf-low">needs HR strap</span></p></div>`); const ruckSec = sec("Rucking load & incline — coming online", `<div class="nut-coming"><p class="rd-archive">Walking is the primary engine, but it's logged flat — no pack weight or grade. Capturing rucking load / incline would make the walk progressible (same minutes, more stimulus) instead of a fixed floor. <span class="confidence conf-low">needs capture</span></p></div>`); const acwrSec = sec("Weekly load — coming online", `<div class="nut-coming"><p class="rd-archive">The acute:chronic workload ratio (ACWR) — this week's load against the rolling 4-week baseline — is the standard read on whether the ramp is sustainable or tipping into the danger zone. It needs ~3–4 weeks of history before it means anything; computing it at week one would be noise dressed as a verdict. The inputs (session sRPE, volume) are already accruing. <span class="confidence conf-low">unlocks ~4 weeks</span></p></div>`); const _strainDays = ((ph && ph.pulse_history) || []).map((h) => ({ date: h.date, value: Number(h.strain) })).filter((x) => Number.isFinite(x.value) && x.value > 0); const strainSec = _strainDays.length ? sec("Absorbing the work — daily strain", barChart(_strainDays.map((x) => ({ label: fmtShort(x.date).split(" ")[1] || "", value: Math.round(x.value * 10) / 10 })), { valueKey: "value", labelKey: "label", label: "Whoop day strain (0–21)" }) + `<p class="rd-meta label">Day-by-day cardiovascular load, not a single average headline. The strain-vs-recovery overlay fills in (P2.1).</p>`) : ""; const _phRec = ((ph && ph.pulse_history) || []).map((h) => ({ date: h.date, rec: Number(h.recovery_pct), str: Number(h.strain) })); const _recS = _phRec.filter((x) => Number.isFinite(x.rec)).map((x) => ({ date: x.date, value: x.rec })); const _strS = _phRec.filter((x) => Number.isFinite(x.str)).map((x) => ({ date: x.date, value: Math.round(x.str * 100 / 21) })); const _strPaired = _phRec.filter((x) => Number.isFinite(x.rec) && Number.isFinite(x.str)).length; const overlaySec = (_recS.length >= 4 && _strS.length >= 4) ? sec("Strain vs recovery", dualLineChart(_recS, _strS, { aLabel: "recovery %", bLabel: "strain ·scaled", label: "does the load cost next-day recovery?", showGap: false }) + `<p class="rd-meta label">Recovery % (ember) against day strain scaled to 100 (muted dashed). Observation only — ${_strPaired} paired day${_strPaired === 1 ? "" : "s"}, one person, no coefficient drawn${_strPaired < 14 ? " (needs ≥2 weeks)" : ""}.</p>`) : ""; const _sessDates = ((wo && wo.workouts) || []).map((w) => String(w.date || "").slice(0, 10)).filter((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)).sort(); const _lastSess = _sessDates[_sessDates.length - 1]; const _daysSinceSess = _lastSess ? Math.round((Date.parse(todayPT()) - Date.parse(_lastSess)) / 86400000) : null; const _layoffWks = _daysSinceSess != null && _daysSinceSess > 7 ? Math.max(1, Math.floor(_daysSinceSess / 7)) : 0; const _mvFreeze = _layoffWks ? `<p class="rd-meta label">Last trained <strong>${esc(_physShortDate(_lastSess))}</strong> — ${_daysSinceSess} days ago: the current rate is 0 sets/wk for every muscle, ${_layoffWks} week${_layoffWks > 1 ? "s" : ""} running. The bars show the last active window, frozen, not this week's work.</p>` : ""; const _mv = d.muscle_volume || []; const mvSec = _mv.length ? sec("Sets per muscle, each week", landmarkBars(_mv, { label: "MEV = minimum effective · MAV = optimal range · MRV = max recoverable." }) + _mvFreeze + `<p class="rd-meta label">Weekly working sets per muscle against the volume landmarks (Israetel). Ember = in the optimal MEV–MAV band; muted = under or over. Week-one sets/week are extrapolated from a short window.</p>`) : ""; const bodyMapSec = _mv.length ? muscleBodyMap(_mv) : ""; const _tbp = d.training_blueprint; const blueprintSec = (_tbp && _tbp.public) ? sec("Present vs the proven blueprint", `<p class="rd-meta label">Present training vs the proven loss-period blueprint${_tbp.confidence ? ` · ${esc(_tbp.confidence)} confidence` : ""}. <span class="confidence conf-low">private — blueprint</span></p>`) : ""; const _ppl = { Push: 0, Pull: 0, Legs: 0 }; for (const w of (wo && wo.workouts) || []) { const ti = String(w.title || "").toLowerCase(); const cat = ti.includes("push") ? "Push" : ti.includes("pull") ? "Pull" : (ti.includes("leg") || ti.includes("squat")) ? "Legs" : null; if (!cat) continue; let vol = w.total_volume_kg; if (vol == null) { vol = 0; for (const e of w.exercises || []) for (const s of e.sets || []) vol += (Number(s.reps) || 0) * (Number(s.weight_kg) || 0); } _ppl[cat] += Number(vol) || 0; } const _pplRows = Object.entries(_ppl).filter(([, v]) => v > 0).map(([k, v]) => ({ label: k, value: Math.round(v) })); const pplSec = _pplRows.length ? sec("Push / Pull / Legs balance", barChart(_pplRows, { valueKey: "value", labelKey: "label", label: "Working-set volume by split (kg)" }) + `<p class="rd-meta label">Is one pattern carrying the others? Working-set volume tagged from Hevy session titles.</p>`) : ""; const _mod = (d.daily_modality_minutes_30d || []).map((m) => ({ date: m.date, lift: m.strength_min || 0, cardio: (m.walking_min || 0) + (m.cycling_min || 0) + (m.hiking_min || 0) + (m.soccer_min || 0) + (m.other_min || 0), mob: (m.stretching_min || 0) + (m.breathwork_min || 0) })); const modSec = _mod.some((m) => m.lift + m.cardio + m.mob > 0) ? sec("Training time — where the minutes go", stackedDayColumns(_mod, [{ key: "lift", label: "lift", tone: "lift" }, { key: "cardio", label: "walk/cardio", tone: "cardio" }, { key: "mob", label: "mobility", tone: "mob" }], { label: "minutes by modality · per day" }) + `<p class="rd-meta label">Is the engine work happening, or getting crowded out? Mobility gets its own lane here instead of hiding in the cardio list.</p>`) : ""; const _stepsTrend = (d.walking && d.walking.daily_steps_trend) || []; const wlk = d.walking || {}; const walkSec = _stepsTrend.length ? sec("Walking — the primary engine", figs([wlk.avg_daily_steps != null && fig(fmt(wlk.avg_daily_steps), "avg daily steps"), wlk.total_miles_30d != null && fig(fmt(wlk.total_miles_30d) + " mi", `walked · ${_wd}`), wlk.avg_pace_min_per_mi != null && fig(fmt(wlk.avg_pace_min_per_mi) + "/mi", "avg pace")]) + heatStrip(_stepsTrend, { valueKey: "steps", label: "Daily steps", unit: " steps" })) : ""; const _MOBRE = /stretch|yoga|mobility|foam|recovery|\brest\b/i; const cardio = (d.cardio_sessions || []).filter((w) => w.modality !== "mobility" && !_MOBRE.test(String(w.sport || ""))); const _km = (mi) => (mi != null ? (mi * 1.60934).toFixed(1) : null); const sessSec = cardio.length ? sec("Recent cardio", `<table class="rd-tbl"><thead><tr><th>date</th><th>activity</th><th>distance</th><th>min</th><th>avg HR</th></tr></thead><tbody>${cardio.slice(0, 20).map((w) => `<tr><td class="rd-name">${esc(fmtShort(w.date) || String(w.date || "").slice(0, 10))}</td><td>${esc(ttl(w.sport || "—"))}</td><td class="num rd-range">${w.distance_mi != null ? `${fmt(w.distance_mi, 1)} mi · ${_km(w.distance_mi)} km` : "—"}</td><td class="num">${fmt(w.minutes)}</td><td class="num">${fmt(w.avg_hr)}</td></tr>`).join("")}</tbody></table>`) : ""; const log = (wo && wo.workouts) || []; const logSec = log.length ? sec("Every gym session — sets and weights", log.slice(0, 12).map((w) => `<details class="wlog"><summary class="wlog-sum"><span class="wlog-t">${esc(w.title || w.date)}</span><span class="wlog-m label">${[calendarDay(String(w.date || "").slice(0, 10)) || w.date, w.exercise_count != null && Math.round(w.exercise_count) + " exercises", Number(w.total_volume_kg) > 0 && dualWeight(w.total_volume_kg, "kg")].filter(Boolean).map(esc).join("  ·  ")}</span></summary>${(w.exercises || []).map((e) => `<div class="wlog-ex"><p class="wlog-ex-n">${esc(e.name)}</p><table class="rd-tbl"><tbody>${(e.sets || []).map((s, i) => `<tr><td class="rd-name">${esc(s.type && s.type.toLowerCase() !== "normal" ? s.type : "set")} ${i + 1}</td><td class="num">${s.reps != null ? fmt(s.reps) + " reps" : "—"}</td><td class="num rd-range">${Number(s.weight_kg) > 0 ? dualWeight(s.weight_kg, "kg") : (Number(s.distance_m) > 0 ? fmt(s.distance_m) + " m" : "—")}</td></tr>`).join("")}</tbody></table></div>`).join("")}</details>`).join("")) : ""; if (!ramp && !rhrHero && !head.includes("fig-v") && !strSec && !wkSec && !sessSec && !logSec) return empty("No training logged yet — workouts, Zone-2, and strength benchmarks appear here as sessions accrue."); return ramp + rhrHero + head + z2Sec + hrSec + walkSec + strSec + pplSec + mvSec + bodyMapSec + blueprintSec + modSec + strainSec + overlaySec + rpeSec + srpeSec + acwrSec + hrStrapSec + ruckSec + logSec + sessSec + wkSec + ctxSec + note("Correlative — training load vs the body's response. Per-exercise sets from Hevy; per-session strain & zones from Whoop."); }
