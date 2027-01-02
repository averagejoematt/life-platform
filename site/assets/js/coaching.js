/*
  coaching.js — Door 4 "The Coaching" (/coaching/)
  ----------------------------------------------------------------------------
  COMMENTARY-FIRST (2026-06-28 redesign, COACHING_SECTION_REVIEW): the section's
  one job is "hear what your AI board is saying about your data right now — and
  zoom into any domain." Re-cut from roster-first to read-first:

    The Read   (default) — the board's read on you: today / this week. The
                           integrator's call + tensions + each coach's live line.
    By Coach             — a coach's read rendered ON TOP of their domain data
                           (observatory_week + coach_analysis) — the owner's ask.
    The Team             — roster · personalities · how they're built (reference).
    What the AI said,    — the weekly lab notes: the AI's read ↔ how the week felt
    and how it felt        (the "Third Wall" name was cut from reader surfaces, #4182 vii-8).
    Ask the board        — a reader's question → answered in an upcoming lab note.

  Pure surfacing of existing endpoints (/api/coaching-dashboard, /api/coach_team,
  /api/coach/{id}, /api/coach_analysis?domain=, /api/observatory_week?domain=,
  /api/weekly_priority, /api/state_of_matthew, /api/month_rollup,
  /api/field_notes, /public_stats.json) — nothing invented; honest empty-states.
  Reuses dx- and coach- styles from story.css; one type system (coaches speak serif).

  #1115 per-timeframe narratives — each lens speaks at its OWN altitude, and the
  same sentence never appears under two labels:
    Today       → the daily one-liner (public_stats.json elena_hero_line, minted
                  by the morning brief) — NOT the integrator's weekly priority.
    This week   → the integrator's weekly call (/api/weekly_priority) + the
                  State of Matthew weekly model brief (/api/state_of_matthew —
                  pre-existing artifact, previously consumed by no site JS).
    This month  → the integrator's month rollup (/api/month_rollup, written
                  weekly from the trailing ~4 lab notes; honest-empty early).
    Experiment  → the cross-week arc (/api/experiment_synthesis), unchanged.
*/
import { pageData } from "/assets/js/page_data.js"; // #3048 — per-page start section, JSON island
import { coachComparison, comparisonText } from "/assets/js/coach_comparison.js"; // #4585 — no coach count without what a simple guess scored
import { initTheme } from "/assets/js/theme.js";
import { enhanceCoachNames, stampGenesis, preStart, genesisCount } from "/assets/js/coach_popover.js"; // + #949 pre-start gate; #4182 the kicker's Day N
import { sigil, instrumentMark } from "/assets/js/sigils.js";
import { portrait, markStanceChange } from "/assets/js/portraits.js"; // §8.7 — portrait(c) || sigil(c); #594 stance-change sweep
import { momentsIndex, shareMount } from "/assets/js/share.js"; // #404 moment permalinks
import { wireTabList, markActiveTab } from "/assets/js/tabs.js"; // #579 — real ARIA tabs
import { BRIEF_LINE_KICKER } from "/assets/js/daily_line.js"; // #1995 — the one honest label for the morning brief's daily line
import { daysOverdue, lateWords } from "/assets/js/entry_age.js"; // #4219 — an overdue ask says it is late
import { summaryProvenanceHTML, trailCorrectionsHTML } from "/assets/js/summary_provenance.js"; // owner ruling 2026-11-03 — as-of, provenance, dated corrections
import { rosterEntries, scorecardSeats, retiredSeatNote, rateText, rateWord } from "/assets/js/coach_roster.js"; // #3517 — the pre-start-gated roster mapping; #4215 retired seats apart
import { callReasonText } from "/assets/js/scorecard_reason.js"; // #4220 — a graded call's reason in reader words
import { coachAsOf, datableTensions, pausedByMode, regenerationPaused, weeklyAsOf } from "/assets/js/coach_asof.js"; // #802/#1971/#2383 — the honest "as of / refresh paused" disclosure
import { instantDayInWords } from "/assets/js/entry_age.js"; // #4182 sweep fix 2 — the lab-note card's date in words
import { chooseTodaysRead, freshness, writtenStamp, weekCallLabel, sinceBanner, recordLine, glossesFor, pickAsk, writtenDay, calendarDay, isoWeekRange } from "/assets/js/coach_today.js"; // #4182/#4188 — one read, dated in words

/* #4182 (owner ruling 2026-09-26): the cycle count is internal. The server's archival
   sentence (site_api_phase_frame.archival_frame) says "from a previous cycle — N days
   before this cycle began DATE"; the reader reads it in the experiment's frame. */
const _dayFrame = (s) => String(s || "")
  .replace(/from a previous cycle/i, "from before the experiment")
  .replace(/before this cycle began/i, "before Day 1,")
  .replace(/before cycle \d+ began/i, "before the run that began");
// ISO week key → served genesis-week label ("2026-W38" → "Week 3"), filled by the list build.
const FIELD_NOTE_LABELS = {};

const SECTIONS = [
  { key: "read", label: "The Read", kicker: "what his board is saying — now", kind: "read" },
  { key: "by-coach", label: "By Coach", kicker: "each coach's read on his data", kind: "bycoach", url: "/api/coaches" },
  // Scorecard — the board's falsifiable track record: every call graded by the
  // daily evaluator (confirmed/refuted/pending). Honest-empty until calls resolve.
  { key: "scorecard", label: "Scorecard", kicker: "the board's track record", kind: "scorecard", url: "/api/predictions" },
  { key: "team", label: "The Team", kicker: "who they are · how they're built", kind: "team", url: "/api/coaches" },
  // #4182 (panel ruling vii-8): "the Third Wall" is cut from reader surfaces; the URL stays.
  { key: "lab-notes", label: "What the AI said, and how it felt", kicker: "the AI's read ↔ how it felt", kind: "fieldnotes", url: "/api/field_notes" },
  // Reader Q&A — ask a question (form) AND read the ones the board has answered
  // (PG-ENG-2 static feed published by scripts/publish_board_answer.py; empty-but-honest).
  { key: "qa", label: "Ask the Board", kicker: "you asked — the board answered", kind: "qa", url: "/board_answers/answers.json" },
];
const BYKEY = Object.fromEntries(SECTIONS.map((s) => [s.key, s]));
// Coaches whose 7-day domain data is available via /api/observatory_week.
const OBS_DOMAINS = new Set(["sleep", "training", "nutrition", "mind", "physical", "glucose"]);
// #1986 — ONE character runs the board. Every byline on this page is served by the
// API from config/personas.json's single `lead: true` persona; this constant is only
// the render-time fallback for a payload that predates the byline field, and
// tests/test_board_lead_single_character.py pins it equal to the registry's lead.
const LEAD_BYLINE_FALLBACK = "Eli Marsh";
const READ_SCOPES = [
  { id: "today", title: "Today", date: "every coach's latest read" },
  { id: "week", title: "This week", date: "the week in each domain" },
  { id: "month", title: "This month", date: "the month's pattern" }, // #1115
  { id: "experiment", title: "The experiment", date: "the arc so far" },
];

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
async function getJSON(p) { const r = await fetch(p, { headers: { accept: "application/json" } }); if (!r.ok) throw new Error(p + " " + r.status); return r.json(); }
async function tryJSON(p) { try { return await getJSON(p); } catch (e) { return null; } }
// #4182: the first screen and the Read tab read the same payloads — one request each per load.
const _once = {};
const tryOnce = (p) => _once[p] || (_once[p] = tryJSON(p));
const cache = {};
async function secFetch(s) {
  if (!s.url) return null;
  if (cache[s.key]) return cache[s.key];
  let d = await tryJSON(s.url);
  // #1574: the lab-notes surface also carries the coaches' reactions to diary entries
  // (the Third Wall, polarity inverted — the coach reacts to the human). Merge them
  // onto the section data so entriesFor lists them beside the weekly field notes.
  // Absent → nothing added (honest empty — an absent reaction renders nothing).
  if (s.key === "lab-notes") {
    const dr = await tryJSON("/api/diary_reactions");
    if (dr && Array.isArray(dr.reactions) && dr.reactions.length) {
      d = d || { entries: [] };
      d.diary_reactions = dr.reactions;
    }
  }
  cache[s.key] = d;
  return d;
}
const domainOf = (pid) => String(pid || "").replace(/_coach$/, "");

// #802 (R22-CONTENT-03): the honest "as of / refresh paused" disclosure now
// lives in coach_asof.js (imported above) so it is unit-tested — see #1971.

function entriesFor(s, data) {
  if (s.kind === "read") return READ_SCOPES.slice();
  // Reader Q&A — the ask form first, then any questions the board has answered.
  if (s.kind === "qa")
    return [{ id: "ask", title: "Ask a question", date: "to the whole board" }].concat(
      (((data && data.answers) || []).slice().reverse()).map((a) => ({ id: String(a.id), title: a.question, date: a.answered_at || "" }))
    );
  if (!data) return [];
  if (s.kind === "bycoach" || s.kind === "team") {
    // #1112: the head coach rides the same roster at lead tier — the card carries
    // c.tier so the list can render the cast hierarchy (lead treatment + badge).
    // #3517: the subtitle is pre-start-gated HERE, so every tab of the door tells one
    // story. Before this, `preStart()` was applied per TAB (the Read tab only) while the
    // roster served each coach's live Day-0 read as a card subtitle.
    const roster = rosterEntries(data.coaches, { preStart: !!preStart() });
    // The Team leads with the collective read (CC-10, re-mounted from the retired
    // /story/coaches/ surface) — the head coach + huddle live here now.
    return s.kind === "team" ? [{ id: "team", title: "My Team", date: "the team's collective read on you" }].concat(roster) : roster;
  }
  if (s.kind === "fieldnotes") {
    // #4182 (A-grade sweep fix 2): the card names the GENESIS week ("Week 3", the served
    // `week_label`) and the day in words — the ISO week ("2026-W38") is the storage key
    // (the id), never printed: "Week 3 · Sunday, September 20", sub-lined "what the AI said, and how it felt".
    const weeks = (data.entries || []).map((e) => {
      const lbl = e.week_label || "";
      if (lbl) FIELD_NOTE_LABELS[e.week] = lbl;
      const day = instantDayInWords(e.ai_generated_at);
      const head = [lbl, day].filter(Boolean).join(" · ") || "This week";
      // The section's own words ride as the sub-line (the ≤600 chip strip hides it, so the
      // chip stays one short line; the reader's h2 carries the same words).
      return { id: e.week, title: head, date: "", sub: "what the AI said, and how it felt" };
    });
    // #1574: coach reactions to things Matthew said, listed above the weekly notes.
    // #1675: the same list now also carries reactions to his PUBLIC social posts —
    // one mechanism, one surface. The id encodes date@channel~uid so the renderer can
    // find the reaction in the cached list; the uid segment (the server's per-record
    // sk id) is what keeps two same-day posts on one channel addressable. `~` and not
    // `#` because the id is written into location.hash by selectEntry.
    // #2957: a pre-genesis reaction is marked IN THE LIST too, not only once it is
    // opened — the list is the first (and often only) thing a reader scans, and the
    // reader-truth judge reads the whole rendered page, not just the detail pane.
    const reactions = (data.diary_reactions || []).map((r) => ({
      id: reactionId(r),
      title: `${r.coach_name || "A coach"} on ${r.kind === "social" ? "the post" : "the diary"}`,
      date: (r.date || "") + (r.archival && r.archival.pre_cycle ? " · before this experiment" : ""),
    }));
    return reactions.concat(weeks);
  }
  if (s.kind === "scorecard") {
    const o = (data && data.overall) || {};
    const out = [{ id: "all", title: "The whole board", date: o.decided ? `${o.decided} decided` : `${o.total || 0} calls` }];
    const byc = (data && data.by_coach) || {};
    const names = {};
    for (const p of (data && data.predictions) || []) names[p.coach_id] = p.coach_name;
    // #1376: a coach with zero calls THIS season never appeared in `predictions`
    // — fall back to the roster names so a fresh-slate coach still gets a title.
    for (const bareId of Object.keys(byc)) if (!names[bareId] && BOARD_PERSONAS[`${bareId}_coach`]) names[bareId] = BOARD_PERSONAS[`${bareId}_coach`].name;
    const seats = scorecardSeats(data);
    seats.live.forEach((cid) => {
      const c = byc[cid];
      const cl = c.lifetime || {};
      // #1376: fresh slate this season never disappears — it reads the career rate instead.
      const rate = c.total
        ? (c.decided ? rateText(c.confirmed, c.decided, c.hit_rate_pct, data && data.percent_floor) : "0 decided") // #4220: counts below the floor
        : `fresh slate · career ${cl.decided || 0} decided`;
      out.push({ id: cid, title: names[cid] || cid, date: rate });
    });
    // #4215: a retired seat's sealed calls stay on the record — after the live cast,
    // with the label in the title so no reader counts it as a current coach.
    seats.retired.forEach((cid) => out.push({ id: cid, title: `${names[cid] || cid} · retired seat`, date: retiredSeatNote(cid, data).replace(/^retired seat · /, "") }));
    return out;
  }
  return [];
}

// ── Coach page sub-renderers (one type system: coaches SPEAK serif; labels/data mono) ──
// The coach's evolving, evidence-derived read of Matthew (the coach-opinion
// engine's STANCE#latest). Consumes the normalized stance shape the API returns
// for BOTH the live stance and the weight-ladder fallback (graduation_gate is
// present only on the fallback).
function coachStanceHTML(st) {
  if (!st || (!st.headline_read && !(st.stage && st.stage.label))) return "";
  const list = (arr) => (Array.isArray(arr) ? arr.map(esc).join(" · ") : "");
  const stage = st.stage || {};
  let h = `<section class="coach-stance"><p class="dx-kicker label">where I think he is · what I'm focused on</p>`;
  if (stage.label) h += `<h3 class="cs-headline">${esc(stage.label)}</h3>`;
  if (st.headline_read) h += `<p class="dx-prose">${esc(st.headline_read)}</p>`;
  h += summaryProvenanceHTML(st, { cls: "cs" }); // owner ruling 2026-11-03: as-of, provenance, dated corrections
  if ((st.focused_on_now || []).length) h += `<p class="cs-care"><span class="label">focused on right now</span> ${list(st.focused_on_now)}</p>`;
  if ((st.set_aside_for_now || []).length) h += `<p class="cs-careless"><span class="label">set aside for now</span> ${list(st.set_aside_for_now)}</p>`;
  if (st.how_my_read_changed) h += `<p class="cs-evolve"><span class="label">how my read has changed</span> ${esc(st.how_my_read_changed)}</p>`;
  if (st.graduation_gate) h += `<p class="cs-gate label">graduates when — ${esc(st.graduation_gate)}</p>`;
  return h + `</section>`;
}
// #5626: a trail line whose call was re-graded is served at its CURRENT verdict, with the first one beside it.
function gradeCorrHTML(e) {
  const g = e && e.grade_correction;
  if (!g) return "";
  const at = g.corrected_at ? ` · correction recorded ${esc(String(g.corrected_at).slice(0, 10))}` : "";
  return ` <span class="cd-corr label">corrected — first graded ${esc(g.original_status)}${at}${g.explanation ? ` — ${esc(g.explanation)}` : ""}</span>`;
}
function coachReportHTML(rc) {
  const tr = (rc && rc.track_record) || {};
  let h = `<section class="coach-report"><p class="dx-kicker label">report card</p>`;
  // #4220: the served headline is the ONE record's own sentence ("0 of 9 checked calls right
  // through September 28" — counts, not a percentage, below n = 10).
  if (tr.headline && tr.decided) h += `<p class="cr-rate">${esc(tr.headline)}</p>`;
  else h += `<p class="cr-rate">${tr.hit_rate_pct == null ? `Score unlocks as predictions resolve <span class="label">— first calls land in the coming weeks</span>` : esc(tr.hit_rate_pct) + "% hit-rate" + ` <span class="label">${esc(tr.n_note || "")}</span>`}</p>`;
  if (tr.decided || tr.hit_rate_pct != null) h += coachComparison(tr.comparison, { cls: "cr-cmp label" }); // #4585: never the count alone
  if ((tr.recent || []).length) h += `<ul class="cr-calls">${tr.recent.map((r) => `<li class="cr-${esc(r.status)}"><span class="label">${esc(r.status)}</span> ${esc(r.metric || "")}${r.reason ? " — " + esc(r.reason) : ""}${gradeCorrHTML(r)}</li>`).join("")}</ul>`;
  else h += `<p class="dx-prose">No decided predictions yet — hits <em>and</em> misses will both show here as they resolve.</p>`;
  if (tr.caveat) h += `<p class="cr-caveat label">${esc(tr.caveat)}</p>`;
  return h + `</section>`;
}
function coachCharacterHTML(c) {
  if (!c || (!(c.principles || []).length && !c.signature_behavior && !c.relationship_to_matthew)) return "";
  let h = `<section class="coach-char"><p class="dx-kicker label">the character</p>`;
  if (c.relationship_to_matthew) h += `<p class="dx-prose">${esc(c.relationship_to_matthew)}</p>`;
  if (c.signature_behavior) h += `<p class="cc-sig"><span class="label">how they show up</span> ${esc(c.signature_behavior)}</p>`;
  if ((c.principles || []).length) h += `<ul class="cc-principles">${c.principles.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>`;
  if ((c.tendencies || []).length) h += `<p class="cc-tend label">tendencies: ${c.tendencies.map(esc).join(" · ")}</p>`;
  if ((c.focus_areas || []).length) h += `<p class="cc-focus label">tracks: ${c.focus_areas.map(esc).join(" · ")}</p>`;
  const vt = c.voice && (c.voice.tone || c.voice.style) ? [c.voice.tone, c.voice.style].filter(Boolean).join(" — ") : "";
  if (vt) h += `<p class="cc-voice label">voice: ${esc(vt)}</p>`;
  if (c.voice && c.voice.catchphrase) h += `<p class="cc-catch">“${esc(c.voice.catchphrase)}”</p>`;
  if (c.arc) h += `<p class="cc-arc label">their arc: ${esc(c.arc)}</p>`;
  return h + `</section>`;
}
function disclose(summary, innerHTML) {
  if (!innerHTML) return "";
  return `<details class="coach-more"><summary class="dx-kicker label">${esc(summary)}</summary>${innerHTML}</details>`;
}

// ── #1387 THE DOSSIER — what this coach KNOWS, verbatim from memory ──────────
// Renders /api/coach/{id}.dossier exactly as served: a deterministic projection
// of the COACH# records (no AI wrote or rewrote any line here). Every line
// carries its date; empty sections render an honest zero-state, never padding.
function coachDossierHTML(coach) {
  const d = coach && coach.dossier;
  if (!d) return ""; // payload predates the dossier — show nothing, invent nothing
  const first = String(coach.name || "This coach").replace(/^Dr\.?\s+/i, "").split(" ")[0] || "This coach";
  const dateLine = (date, extra) => `<span class="ce-date label">${esc(String(date || "").slice(0, 10))}${extra ? " · " + extra : ""}</span>`;
  const evLink = (e) => (e && e.evidence_link ? ` <a class="label" href="${esc(e.evidence_link)}">evidence ↗</a>` : "");
  const corrNotes = (e) => ((e && e.corrections) || []).map((c) =>
    `<p class="cd-corr label">corrected by Matthew · ${esc(String(c.date || "").slice(0, 10))}${c.note ? ` — ${esc(c.note)}` : ""}</p>`).join("");

  let h = `<section class="bc-dossier"><p class="dx-kicker label">the dossier · what ${esc(first.toLowerCase())} knows — verbatim from memory</p>`;

  // Commitments held — the honest zero-state is the AC4 reference line.
  const cc = d.commitment_counts || {};
  const commits = d.commitments || [];
  h += `<p class="cd-h label">commitments held</p>`;
  if (!commits.length) {
    h += `<p class="dx-prose">${esc(first)} has held ${esc(cc.held || 0)} commitments since Day 1.</p>`;
  } else {
    // #3553: "not gradeable" is its own count. Folding it into "open" told the reader
    // a verdict was still coming on a record whose metric was never observed.
    const notGradeable = cc.ungradeable || 0;
    h += `<p class="cd-count label">${esc(cc.held || commits.length)} held · ${esc(cc.kept || 0)} kept · ${esc(cc.broken || 0)} broken · ${esc((cc.pending || 0) + (cc.unresolved || 0))} open${notGradeable ? ` · ${esc(notGradeable)} not gradeable` : ""}</p><ul class="ce-trail">`;
    for (const c of commits.slice(0, 8)) {
      const st = c.status && c.status !== "pending" ? esc(c.status) : (c.due_date ? `due ${esc(c.due_date)}` : "open");
      h += `<li class="ce-item">${dateLine(c.date, st)}<p class="ce-say" data-verbatim>${esc(c.text)}</p>${c.check ? `<p class="label cd-check">graded on ${esc(c.check.metric)} ${esc(c.check.direction)}${evLink(c)}</p>` : ""}${corrNotes(c)}</li>`;
    }
    h += `</ul>`;
  }

  // Learnings — each from a graded call; evidence lives on the public scorecard.
  const learns = d.learnings || [];
  h += `<p class="cd-h label">learnings on the record</p>`;
  if (!learns.length) {
    h += `<p class="dx-prose">${esc(first)} has 0 learnings on the record since Day 1 — they accrue as the evaluator grades real calls.</p>`;
  } else {
    h += `<ul class="ce-trail">`;
    for (const l of learns.slice(0, 8)) {
      h += `<li class="ce-item">${dateLine(l.date, l.status ? esc(l.status) : "")}<p class="ce-say">${esc(l.reason || l.metric || "")}</p>${gradeCorrHTML(l)}${l.evidence_link ? `<p class="label cd-check"><a href="${esc(l.evidence_link)}">the graded call ↗</a></p>` : ""}${corrNotes(l)}</li>`;
    }
    h += `</ul>`;
  }

  // Relationship state — the deterministic rapport arc (#536), dated.
  const r = d.relationship;
  h += `<p class="cd-h label">the working relationship</p>`;
  if (r) {
    const bits = [r.journey_phase ? `phase: ${esc(String(r.journey_phase).replace(/_/g, " "))}` : "", r.tenure_days ? `${esc(r.tenure_days)} days in` : "", `${esc(r.interaction_count || 0)} interactions`].filter(Boolean).join(" · ");
    h += `<p class="ce-say">${bits}${r.first_interaction_date ? ` <span class="label">· since ${esc(r.first_interaction_date)}</span>` : ""} <span class="label">· as of ${esc(r.date)}</span></p>`;
  } else {
    h += `<p class="dx-prose">No relationship state on record yet.</p>`;
  }

  // Open docket positions — this coach's frozen claims with skin in the game (#1386).
  const dockets = d.docket_positions || [];
  h += `<p class="cd-h label">open docket positions</p>`;
  if (!dockets.length) {
    h += `<p class="dx-prose">${esc(first)} holds 0 open docket positions.</p>`;
  } else {
    h += `<ul class="ce-trail">`;
    for (const p of dockets.slice(0, 4)) {
      h += `<li class="ce-item">${dateLine(p.date, p.topic ? esc(p.topic) : "")}<p class="ce-say">&ldquo;${esc(p.my_claim)}&rdquo;${p.versus ? ` <span class="label">vs ${esc(String(p.versus).replace(/_coach$/, ""))} coach</span>` : ""}</p><p class="label cd-check">${p.criterion ? `resolves by code: ${esc(p.criterion)}` : ""}${p.resolution_date ? ` · ${esc(p.resolution_date)}` : ""}${evLink(p)}</p>${corrNotes(p)}</li>`;
    }
    h += `</ul>`;
  }

  // The honesty ledger: retractions are disclosed, never silent. Lines the privacy filter held are
  // not counted here (owner ruling 2026-11-06: a count of them moves with private activity).
  const audit = [];
  if (d.retracted) audit.push(`${d.retracted} record${d.retracted === 1 ? "" : "s"} retracted by Matthew (each retraction is itself logged)`);
  if (audit.length) h += `<p class="cd-audit label">${esc(audit.join(" · "))}</p>`;
  if (d.disclosure) h += `<p class="dx-disclosure label">${esc(d.disclosure)}</p>`;
  return h + `</section>`;
}

// ── #1113 immersive bios — the three dossier layers ──────────────────────────
// 1) THE CAST SHEET — authored trait scores. Deterministic config written by the
//    author (lambdas/coach_traits.py), rendered as position-between-poles bars.
//    The API payload carries its own disclosure; always shown — never implied
//    to be measured behavior.
function coachTraitsHTML(ts) {
  if (!ts || !Array.isArray(ts.axes) || !ts.axes.length) return "";
  let h = `<section class="coach-traits"><p class="dx-kicker label">the cast sheet · authored trait scores</p>`;
  if (ts.note) h += `<p class="ct-note dx-prose">${esc(ts.note)}</p>`;
  h += `<ul class="ct-list">`;
  for (const a of ts.axes) {
    const score = Math.max(0, Math.min(100, Number(a.score) || 0));
    h += `<li class="ct-row"><span class="ct-axis label">${esc(a.label)}</span>` +
      `<span class="ct-track" role="img" aria-label="${esc(a.label)}: ${score} of 100 — between ${esc(a.low)} and ${esc(a.high)}">` +
      `<span class="ct-fill" style="width:${score}%"></span></span>` +
      `<span class="ct-poles label"><span>${esc(a.low)}</span><span>${esc(a.high)}</span></span></li>`;
  }
  h += `</ul>`;
  if (ts.disclosure) h += `<p class="ct-disclosure label">${esc(ts.disclosure)}</p>`;
  return h + `</section>`;
}
// 2) HOW THIS VOICE IS BUILT — prompt transparency (build-in-public honesty).
//    Everything here is the coach's actual voice spec (_voice_subset: the same
//    config/coaches/{id}.json the generation prompt is built from) + the
//    config-authored source list — surfaced verbatim, never paraphrased by AI.
function coachBuildHTML(v, c) {
  v = v || {};
  const ds = v.decision_style || {};
  const rows = [
    ["evidence bar", ds.default_evidence_threshold],
    ["bold claims", ds.comfort_with_bold_claims],
    ["when wrong", ds.revision_style],
  ].filter((r) => typeof r[1] === "string" && r[1].trim());
  const forbidden = (((v.structural_voice_rules || {}).opening_patterns || {}).forbidden || []).filter((f) => typeof f === "string");
  const sources = (c && c.data_sources) || [];
  if (!rows.length && !forbidden.length && !sources.length && !(typeof v.few_shot_example === "string" && v.few_shot_example.trim())) return "";
  let h = `<section class="coach-build"><p class="dx-kicker label">how this voice is built · the actual prompt spec</p>` +
    `<p class="dx-prose">This coach is an AI character. What follows isn't marketing copy — it's the working spec the voice is generated from, shown as-is.</p>`;
  if (sources.length) h += `<p class="cb-sources"><span class="label">reads</span> ${sources.map(esc).join(" · ")} <span class="label">— real data, nothing else</span></p>`;
  if (rows.length) {
    h += `<dl class="cb-style">`;
    for (const [k, val] of rows) h += `<dt class="label">${esc(k)}</dt><dd>${esc(val)}</dd>`;
    h += `</dl>`;
  }
  if (forbidden.length) {
    h += `<p class="cb-forbid-k label">phrases this coach is forbidden to open with</p><ul class="cb-forbid">` +
      forbidden.slice(0, 6).map((f) => `<li>“${esc(f)}”</li>`).join("") + `</ul>`;
  }
  if (typeof v.few_shot_example === "string" && v.few_shot_example.trim()) {
    h += `<p class="cb-few-k label">a calibration example from the spec</p><blockquote class="cv-example">${esc(v.few_shot_example)}</blockquote>`;
  }
  return h + `</section>`;
}
// 3) THE LIVE RECORD — dynamic sections composed from the real records the
//    coach-opinion engine persists (STANCE#latest / PREDICTION#+THREAD# /
//    STANCE# trail + OUTPUT# trail). Honest-empty pre-data (ADR-104): early in
//    a cycle these are absences, and each one says so instead of hiding or
//    fabricating. `stance.source` distinguishes an evidence-derived stance
//    ("stance") from the authored starting scaffold ("ladder").
function coachLiveRecordHTML(d) {
  const st = d.stance || {};
  const live = st.source === "stance";
  // #1112: the head coach (lead tier) files no weekly domain stance and makes no
  // graded calls — the eight specialists do. His honest-empty states say THAT,
  // instead of promising engine records that are never written for him (ADR-104).
  const isLead = d.tier === "lead";
  let h = `<section class="coach-live"><p class="dx-kicker label">the live record · since Day 1</p>`;
  if (live) {
    h += coachStanceHTML(st);
    if (st.as_of) h += `<p class="cl-asof label">evidence-derived stance · as of ${esc(String(st.as_of).slice(0, 10))}</p>`;
  } else if (isLead) {
    h += `<p class="cl-empty dx-prose">No domain stance — the head coach reads the whole program, not one lane. The eight specialists hold the domain stances, on their own pages.</p>`;
  } else {
    h += `<p class="cl-empty dx-prose">No evidence-derived stance yet — the opinion engine writes its first weekly read once the data accrues.` +
      (st.stage && st.stage.label ? ` Until then the authored starting scaffold has them at <strong>${esc(String(st.stage.label).replace(/[.\s]+$/, ""))}</strong>.` : "") + `</p>`;
  }
  // #4649: /api/coach/<id> no longer carries `working_hypotheses` (it was [] for every coach).
  if (isLead) h += `<p class="cl-empty dx-prose">No graded calls of his own on the board — the specialists make the falsifiable predictions; his job is the one call for the phase. Their record is the <a href="/coaching/scorecard/">scorecard</a>.</p>`;
  else h += `<p class="cl-empty dx-prose">No open calls on the board yet — when this coach makes a falsifiable prediction it shows here, then gets graded on the <a href="/coaching/scorecard/">scorecard</a>, hit or miss.</p>`;
  const trail = (d.stance_history || []).filter((s) => s && (s.how_my_read_changed || s.headline_read));
  const outs = (d.recent_outputs || []).filter((o) => o && (o.summary || (o.themes || []).length));
  if (trail.length) {
    h += `<p class="cl-trail-k label">how the read has moved</p><ol class="ce-trail">` + trail.slice(0, 6).map((s) =>
      `<li class="ce-item"><span class="ce-date label">${esc(String(s.as_of || "").slice(0, 10))}${s.stage && s.stage.label ? " · " + esc(s.stage.label) : ""}</span>` +
      `<p class="ce-say">${esc(s.how_my_read_changed || s.headline_read)}</p>${trailCorrectionsHTML(s)}</li>`).join("") + `</ol>`;
  } else if (outs.length) {
    h += `<p class="cl-trail-k label">recent output trail</p><ol class="ce-trail">` + outs.slice(0, 6).map((o) =>
      `<li class="ce-item"><span class="ce-date label">${esc(String(o.date || "").slice(0, 10))}</span>` +
      (o.summary ? `<p class="ce-say">${esc(o.summary)}</p>` : "") + trailCorrectionsHTML(o) +
      ((o.themes || []).length ? `<p class="ce-themes label">${(o.themes || []).slice(0, 4).map(esc).join(" · ")}</p>` : "") + `</li>`).join("") + `</ol>`;
  } else if (isLead) {
    h += `<p class="cl-empty dx-prose">No dated output trail of his own — the head coach's synthesis surfaces through the staff's weekly reads and the board's one call for the phase.</p>`;
  } else {
    h += `<p class="cl-empty dx-prose">No output trail yet — the coach's dated reads accumulate here as the engine runs.</p>`;
  }
  return h + `</section>`;
}

// ── THE TENSIONS BAND — the board's disagreements (reused by The Read) ──
function tensionsHTML(d, opts = {}) {
  // #2383 (ADR-104 honest dating) — every AI-authored band is datable: undated
  // argument prose refuses to render (datableTensions — the band shows its
  // honest-empty copy instead), and the band carries its own as-of stamp, so a
  // paused week's argument reads "as of <date>", never as today's live coaching.
  const _tt = datableTensions(d.tensions);
  // #4182: under the first screen's own "Where they disagree" heading the band drops its
  // kicker (the same words twice, stacked).
  let h = `<section class="team-tension">${opts.titled ? "" : `<p class="dx-kicker label">where the board disagrees — the argument, not the headline</p>`}`;
  if (_tt.length) {
    const _pretty = (id) => String(id || "").replace(/_coach$/, "").replace(/_/g, " ") || "a coach";
    const _strip = (s) => String(s || "").replace(/^[A-Za-z'’ .]{1,40}:\s*/, "");
    h += `<ul class="tt-list">${_tt.map((t) => {
      const [a, b] = t.coaches || [];
      const call = t.resolution || t.summary || "";
      return `<li class="tt-card"><p class="tt-topic">${esc(t.topic || "An open disagreement")}</p>` +
        (t.position_a || t.position_b ? `<div class="tt-cols"><div class="tt-pos"><span class="tt-who label">${esc(_pretty(a))}</span><p class="tt-text">${esc(_strip(t.position_a))}</p></div><div class="tt-pos"><span class="tt-who label">${esc(_pretty(b))}</span><p class="tt-text">${esc(_strip(t.position_b))}</p></div></div>` : "") +
        (call ? `<p class="tt-call"><span class="tt-call-k label">the integrator's call</span> ${esc(call)}</p>` : "") +
        `</li>`;
    }).join("")}</ul>`;
    // One band-level stamp — every tension comes from the same weekly integrator
    // digest, so they share one generated_at (#2383).
    // #4182 (vocabulary ruling vii-6): the stamp is in words — "written Monday Sep 21" —
    // never the machine "as of"; the class stays (the render gate pins it, #2383).
    const _wd = writtenDay(_tt[0].generated_at);
    h += `<p class="tt-asof label">${_wd ? `written ${esc(_wd)} · ` : ""}the integrator's weekly synthesis</p>`;
  } else {
    h += `<p class="dx-prose">No live disagreements right now — the board's aligned (or it's early and the threads haven't formed). When they pull in different directions, the tradeoff shows here.</p>`;
  }
  // #540 — THE DISPUTE: a real exchange, not a summary. Coach B answered coach A's
  // specific recorded claim (gated turns); shown verbatim from the persisted thread.
  const dp = d.dispute;
  // #6224: a turn whose words the publication gate (or the medical screen) withheld arrives as "". The labels
  // never print over an empty line: an exchange with fewer than two published turns says so plainly instead.
  const spoken = dp && Array.isArray(dp.turns) ? dp.turns.filter((t) => String((t && t.line) || "").trim()) : [];
  if (dp && Array.isArray(dp.turns) && dp.turns.length >= 2 && spoken.length < 2) {
    h += `<div class="tt-dispute"><p class="dx-kicker label">the dispute · an actual exchange${isoWeekRange(dp.week) ? ` · week of ${esc(isoWeekRange(dp.week))}` : ""}</p>` +
      `<p class="dx-prose">The words of this week's exchange are not published.</p></div>`;
  } else if (dp && spoken.length >= 2) {
    const kindLabel = { position: "the claim", reply: "the reply", rejoinder: "the rejoinder" };
    h += `<div class="tt-dispute"><p class="dx-kicker label">the dispute · an actual exchange${isoWeekRange(dp.week) ? ` · week of ${esc(isoWeekRange(dp.week))}` : ""}</p>` +
      `<p class="tt-topic">${esc(dp.topic || "")}</p>` +
      spoken.map((t) =>
        `<div class="ttd-turn ttd-${esc(t.kind || "turn")}"><span class="ttd-who label">${esc(t.name || t.speaker || "")}` +
        `<span class="ttd-kind"> · ${esc(kindLabel[t.kind] || t.kind || "")}</span></span><p class="ttd-line">${esc(t.line || "")}</p></div>`).join("") +
      `<p class="ttd-note label">Generated in each coach's own voice from their recorded positions — grounded, no invented numbers. AI characters arguing over real data.</p></div>`;
  }
  return h + `</section>`;
}

// ── THE DISPUTE DOCKET (#1386) — standing disagreements, skin in the game ──
// Verdicts are code against the criterion frozen at open; each side's stake is
// its own Brier record. Losses and no-data voids render in the same shape and
// order as wins — nothing gets buried. Renders nothing until the first docket
// opens (graceful-empty by design).
function docketHTML(dk) {
  const open = (dk && Array.isArray(dk.open)) ? dk.open : [];
  const resolved = (dk && Array.isArray(dk.resolved)) ? dk.resolved : [];
  if (!open.length && !resolved.length) return "";
  const _pretty = (id) => String(id || "").replace(/_coach$/, "").replace(/_/g, " ") || "a coach";
  const symbols = { gt: ">", gte: "≥", lt: "<", lte: "≤", eq: "=" };
  const critLine = (c) => (c && c.metric) ? `${c.metric} ${symbols[c.condition] || c.condition || ""} ${c.threshold}` : "";
  const stakeLine = (s) => !s ? "" : (s.brier == null ? "stake: unscored Brier (no graded calls yet)" :
    `stake: Brier ${s.brier}${s.brier_n ? ` over ${s.brier_n} graded calls` : ""}`);
  let h = `<section class="team-tension"><p class="dx-kicker label">the dispute docket · standing disagreements, skin in the game</p>`;
  if (open.length) {
    h += `<ul class="tt-list">` + open.map((e) => {
      const claims = e.claims || {}, stakes = e.stakes || {}, sides = e.sides || {};
      const pos = (id) => `<div class="tt-pos"><span class="tt-who label">${esc(_pretty(id))}` +
        (sides[id] === true ? ` · says it holds` : sides[id] === false ? ` · says it won't` : ``) +
        (stakeLine(stakes[id]) ? ` · ${esc(stakeLine(stakes[id]))}` : ``) +
        `</span><p class="tt-text">${esc(claims[id] || "")}</p></div>`;
      return `<li class="tt-card"><p class="tt-topic">${esc(e.topic || "An open docket")}</p>` +
        `<div class="tt-cols">${pos(e.coach_a)}${pos(e.coach_b)}</div>` +
        `<p class="tt-call"><span class="tt-call-k label">resolves by code</span> ${esc(critLine(e.criterion))}${e.resolution_date ? ` · on ${esc(e.resolution_date)}` : ""}</p></li>`;
    }).join("") + `</ul>`;
  }
  if (resolved.length) {
    h += `<p class="cl-trail-k label">resolved — wins and losses alike</p><ol class="ce-trail">` + resolved.slice(0, 6).map((e) => {
      const v = e.verdict || {};
      const w = e.winner || v.winner, l = e.loser || v.loser;
      const line = w
        ? `${_pretty(w)} was right; ${_pretty(l)} conceded.`
        : `No verdict — ${v.reason || "no data arrived by the deadline"}.`;
      return `<li class="ce-item"><span class="ce-date label">${esc(String(e.resolved_date || "").slice(0, 10))}${e.topic ? ` · ${esc(e.topic)}` : ""}</span>` +
        `<p class="ce-say">${esc(line)}${e.actual_value != null ? ` (${esc(critLine(e.criterion))}; actual ${esc(String(e.actual_value))})` : ""}</p>` +
        (e.concession ? `<p class="ce-themes label">${esc(e.concession)}</p>` : "") + `</li>`;
    }).join("") + `</ol>`;
  }
  h += `<p class="ttd-note label">Each side's stake is its own Brier record, frozen when the docket opened. The verdict is computed from the data on the agreed date — no AI grades the outcome, and lost disputes stay on the record.</p>`;
  return h + `</section>`;
}

// ── #4182/#4188 THE FIRST SCREEN — one read, dated in words; the week's call labelled
// weekly; where they disagree; the other coaches one line each. Mounted only on the hub
// and /coaching/read/ (the builder emits [data-coach-today] there and nowhere else).
//
// Reverses #1115's "Today leads with the morning brief's line" on THIS surface only: the
// door now opens on a coach's own read (the freshest served one), because the brief's line
// is yesterday's data narrated, and the panel ruled the coaching door opens on a coach.
// The brief's line keeps its slot on the Read tab below. Nothing here edits served text:
// the page chooses, dates and glosses (panel §4 item 6).
const _roleOf = (c) => String(c.title || "").toLowerCase();
// #4182: every served-coach-text element below carries `data-verbatim` — the fence the
// runtime gloss pass (gloss_runtime.js → orient.js::glossFirst) never crosses. Glosses for a
// coach's words render BESIDE them (glossHTML), never inside.
function glossHTML(text) {
  const g = glossesFor(text);
  if (!g.length) return "";
  return `<p class="ct-terms">${g.map((x) => `<dfn class="gloss" title="${esc(x.plain)}">${esc(x.term)}</dfn>: ${esc(x.plain)}`).join(" ")}</p>`;
}
async function renderToday(mount) {
  if (!mount || preStart()) return; // #949 — the countdown owns the pre-start door
  // The read paints on the dashboard alone: it is the page's LCP element, and on a CDN miss
  // /api/coach_team and /api/predictions take ~2 s at origin against the dashboard's ~0.8 s.
  // All four requests still start together; the record line and the disagreement band
  // fill their slots below when the slower three land.
  const teamP = tryOnce("/api/coach_team");
  const predsP = tryOnce("/api/predictions");
  const docketP = tryOnce("/api/coach_docket");
  const d = await tryOnce("/api/coaching-dashboard");
  if (!d) return; // the Read tab below states the failure; the first screen stays quiet
  const now = Date.now();
  const coaches = (d.coaches || []).filter((c) => String(c.position_summary || "").trim());
  // #4182: the deterministic selection chain (coach_today.chooseTodaysRead) — the open
  // ask, else the best checked record at n >= 10 among today's batch, else the freshest.
  // /api/calibration is fetched only when rule 1 cannot decide (no other code on this
  // page reads it, so this is the one added request).
  const hasAsk = (d.open_actions || []).some((a) => a && String(a.text || "").trim());
  const leadFirst = chooseTodaysRead([], [], null, d.lead_daily, now); // #4188 rule 0 needs no calibration
  const calib = hasAsk || leadFirst ? null : await tryOnce("/api/calibration");
  // #4188: rule 0 — the head coach's daily lead read, when served and under 24 h old.
  let pick = chooseTodaysRead(coaches, d.open_actions, calib, d.lead_daily, now);
  if (pick && pick.rule !== "ask" && pick.rule !== "lead" && hasAsk) pick = chooseTodaysRead(coaches, d.open_actions, await tryOnce("/api/calibration"));
  const chosen = pick ? pick.coach : null;
  const wp = d.weekly_priority || {};
  const wpText = String(wp.text || "").trim();
  const readTier = chosen ? freshness(chosen.analysis_generated_at, now) : "unknown";
  const wpTier = wpText ? freshness(wp.generated_at, now) : "unknown";
  // The deltas behind a >48 h banner come from served series, never from the read — fetched
  // only when some banner on this screen actually needs them.
  let weights = null, nutrition = null;
  if (readTier === "stale" || readTier === "old" || wpTier === "stale" || wpTier === "old") {
    const [wpr, nov] = await Promise.all([tryOnce("/api/weight_progress"), tryOnce("/api/nutrition_overview")]);
    weights = (wpr && wpr.weight_progress) || [];
    nutrition = (nov && nov.nutrition) || null;
  }
  const paused = regenerationPaused(d);
  let h = "";

  // 1) TODAY'S READ
  if (chosen && readTier !== "old") {
    const pid = chosen.persona_id || `${chosen.coach_id}_coach`; // #4188: the lead's anchor is his persona id
    const banner = readTier === "stale" ? sinceBanner(chosen.analysis_generated_at, now, weights, nutrition) : "";
    const text = String(chosen.position_summary);
    const clipped = /…$|\.\.\.$/.test(text.trim());
    h += `<section class="ct-read" aria-labelledby="ct-read-h" style="--coach:${esc(chosen.color || "")}">`;
    if (banner) h += `<p class="ct-banner">${esc(banner)}</p>`;
    // #4589: the long coach reads are written twice a week (Mon/Thu), so a 3-4 day old read is the
    // normal state; past the 48 h banner it is "the latest read", never "today's".
    const kicker = readTier === "stale" ? "the latest read" : "today's read";
    h += `<h2 class="ct-kicker label" id="ct-read-h">${kicker}</h2>` +
      `<p class="ct-who"><span class="ct-name">${esc(chosen.name || "")}</span>${_roleOf(chosen) ? ` <span class="ct-role label">· ${esc(_roleOf(chosen))}</span>` : ""}</p>` +
      `<p class="provenance"><span class="pv-src${readTier === "stale" ? " pv-stale" : ""}">${esc(writtenStamp(chosen.analysis_generated_at, now))}</span>` +
      `${paused ? ` <span>· new reads are paused${pausedByMode(d) ? "" : " by the budget guard"}</span>` : ""}</p>` +
      `<p class="provenance ct-why"><span>${esc(pick.reason)}</span></p>` +
      `<div class="prose ct-text" data-verbatim><p>${esc(text)}</p></div>` +
      (chosen.lead ? "" : summaryProvenanceHTML(chosen, { cls: "ct" })) +
      `<p class="ct-full label"><a href="/coaching/by-coach/#${esc(pid)}">${clipped ? "full read" : "more from this coach"} →</a></p>` +
      glossHTML(text);
    const ask = pickAsk(d.open_actions, chosen.coach_id);
    if (ask) {
      h += `<p class="ct-ask"><span class="label">the ask</span> <span data-verbatim>${esc(ask.text)}</span>` +
        `<span class="ct-ask-meta label">${ask.coach_name ? ` · ${esc(ask.coach_name)}` : ""}${ask.due ? ` · due ${esc(calendarDay(ask.due) || ask.due)}` : ""}${lateWords(daysOverdue(ask, now)) ? ` · ${esc(lateWords(daysOverdue(ask, now)))}` : ""}</span></p>`;
    }
    h += `<div data-ct-record></div>`; // filled from /api/predictions below
    h += `</section>`;
  } else if (chosen) {
    // > 7 days: no read on the first screen. Say why, then the standing stances.
    h += `<section class="ct-read ct-old" aria-labelledby="ct-read-h"><h2 class="ct-kicker label" id="ct-read-h">today's read</h2>` +
      `<p class="ct-banner">${esc(sinceBanner(chosen.analysis_generated_at, now, weights, nutrition))} That is too old to put first, so no coach read leads this page today.</p>`;
    const team = await teamP;
    const huddle = ((team && team.huddle) || []).filter((x) => x && x.read_of_him);
    if (huddle.length) {
      h += `<p class="ct-kicker label">where each coach has him — their standing stance, not a daily read</p><ul class="ct-stances">` +
        huddle.map((x) => `<li><span class="ct-name">${esc(x.name || "")}</span> <span class="prose" data-verbatim>${esc(x.read_of_him)}</span></li>`).join("") + `</ul>`;
    }
    h += `</section>`;
  }

  // 2) THE WEEK'S CALL — labelled weekly, below today's read, never as the current read.
  if (wpText) {
    const banner = wpTier === "stale" || wpTier === "old" ? sinceBanner(wp.generated_at, now, weights, nutrition) : "";
    h += `<section class="ct-week" aria-labelledby="ct-week-h">` +
      `<h2 class="ct-kicker label" id="ct-week-h">${esc(weekCallLabel(wp.generated_at))}${wp.coach_name ? ` · ${esc(wp.coach_name)}` : ""}</h2>` +
      (banner ? `<p class="ct-banner">${esc(banner)}</p>` : "") +
      `<details class="coach-more ct-week-more"><summary class="label">read the week's call</summary><div class="prose"><p>${esc(wpText)}</p></div></details>` +
      `</section>`;
  }

  // 3) WHERE THEY DISAGREE — uncollapsed: it is the page's return trigger (the chair's
  // amendment to ruling 2(iv)); the docket carries resolution dates.
  h += `<div data-ct-disagree></div>`; // filled from /api/coach_team + /api/coach_docket below

  // 4) THE OTHER COACHES — one line each with its written stamp, collapsed.
  const others = coaches.filter((c) => c !== chosen);
  if (others.length) {
    h += `<details class="coach-more ct-others"><summary class="label">the other ${esc(others.length)} coaches · one line each</summary><ul class="ct-olist">` +
      others.map((c) => `<li><a class="ct-o" href="/coaching/by-coach/#${esc(c.coach_id)}_coach">` +
        `<span class="ct-o-top"><span class="ct-name">${esc(c.name || "")}</span> <span class="label">${esc(_roleOf(c))} · ${esc(writtenStamp(c.analysis_generated_at, now))}</span></span>` +
        `<span class="ct-o-say">${esc(c.position_summary)}</span></a></li>`).join("") +
      `</ul></details>`;
  }
  mount.innerHTML = h;
  mount.hidden = !mount.textContent.trim();

  const [team, preds, docket] = await Promise.all([teamP, predsP, docketP]);
  const recSlot = mount.querySelector("[data-ct-record]");
  const rec = recordLine(preds && preds.overall);
  if (recSlot && rec) recSlot.outerHTML = `<p class="ct-record label">The board's record since Day 1: ${esc(rec)}. <a href="/coaching/scorecard/">the scorecard →</a></p>` + coachComparison(preds && preds.comparison, { cls: "ct-record label" }); // #4585
  else if (recSlot) recSlot.remove();
  const disSlot = mount.querySelector("[data-ct-disagree]");
  const dis = (team ? tensionsHTML(team, { titled: true }) : "") + docketHTML(docket);
  if (disSlot && dis) disSlot.outerHTML = `<section class="ct-disagree" aria-labelledby="ct-dis-h"><h2 class="ct-h" id="ct-dis-h">Where they disagree</h2>${dis}</section>`;
  else if (disSlot) disSlot.remove();
  mount.hidden = !mount.textContent.trim();
  enhanceCoachNames(mount);
}

// ── THE READ (default) — Today / This week / The experiment ──
// #949 pre-start: until Day 1 exists, the stored board read narrates the WIPED
// prior cycle (the exact leak cockpit.js guards its verdict slot against) — the
// countdown owns this surface instead. Same one-genesis source as every door.
function preStartReadHTML(pre) {
  return `<p class="dx-kicker label">the coaching · pre-start</p>` +
    `<h2 class="dx-title">The board convenes with Day 1.</h2>` +
    `<p class="dx-prose">The experiment begins <strong>${esc(pre.startLabel)}</strong>, with the first baseline weigh-in. ` +
    `The coaches read only this run's data — their first take lands here once Day 1's numbers exist. ` +
    `Meanwhile: <a href="/coaching/team/">who the coaches are</a> and <a href="/coaching/scorecard/">how their calls get graded</a>.</p>`;
}
async function renderReadToday(read) {
  const pre = preStart();
  if (pre) { read.innerHTML = preStartReadHTML(pre); return; }
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the board…</span></p>`;
  // #1115: Today leads with the DAILY one-liner (public_stats.json, minted each
  // morning by the daily brief) — never the integrator's weekly priority, which
  // lives on the This-week lens. Same sentence, two labels = the exact defect.
  const [d, team, stats, docket] = await Promise.all([
    tryOnce("/api/coaching-dashboard"),
    tryOnce("/api/coach_team"), // for the tensions band + disclosure
    tryJSON("/public_stats.json"),
    tryOnce("/api/coach_docket"), // #1386 — the Dispute Docket band (empty until the first docket opens)
  ]);
  if (!d) { read.innerHTML = `<p class="dx-prose">Couldn't load the board's read just now.</p>`; return; }
  // #4182: third person — the friend and the owner read one page ("about you" on a public
  // page was a B1 finding). The disagreements moved to the first screen's "Where they
  // disagree" when that mount exists, so this tab doesn't print them twice.
  const firstScreen = !!document.querySelector("[data-coach-today]");
  let h = `<p class="dx-kicker label">the board · every coach's latest read</p><h2 class="dx-title">What each coach is saying</h2>`;
  const daily = stats && stats.elena_hero_line;
  if (daily) {
    // #1995 — never a render-day "today" kicker: the brief's deictics are anchored
    // to the DATA day (yesterday by mint time, #1251). One honest label, shared
    // with cockpit/home.
    h += `<section class="read-priority"><p class="dx-kicker label">${BRIEF_LINE_KICKER}</p>` +
      `<blockquote class="rp-text" data-verbatim>${esc(daily)}</blockquote></section>`;
  }
  if (!firstScreen) {
    if (team) h += tensionsHTML(team);
    h += docketHTML(docket); // #1386 — renders "" until the first docket opens
  }
  // The stacked all-coach digest — each coach's LIVE read (position_summary), domain-labeled, deep-linking into By Coach.
  const coaches = (d.coaches || []).filter((c) => String(c.position_summary || "").trim());
  // #1971 (completes #802 on the door's first screen): the dashboard now carries
  // the same budget-guard pause signal /api/coach_analysis does — under a tier >= 2
  // pause every read below is HELD, and each card's kicker must say so instead of
  // presenting "as of <date>" as merely dated. regenerationPaused is strict
  // (`=== true`): an ABSENT field (an API deploy racing the site deploy) is
  // unknown and renders exactly what rendered before the field existed.
  const regenPaused = regenerationPaused(d);
  if (coaches.length) {
    h += `<section class="read-digest"><p class="dx-kicker label">each coach's read · click to go deeper</p><ul class="rd-list">`;
    for (const c of coaches) {
      // #1226 (completes #787 on the digest surface): stamp each card with its
      // read's own as-of date so a stale Day-1 vitals quote can't read as current.
      // Graceful when the field is absent (an API deploy racing the site deploy) —
      // coachAsOf returns "" and no kicker renders, never a crash.
      // 2026-08-27: `analysis_as_of_day_n` is the DAY the card's prose is about —
      // the frame the prose itself uses. Absent (an API deploy racing the site
      // deploy) renders exactly what rendered before the field existed.
      const asOf = coachAsOf(c.analysis_generated_at, regenPaused, c.analysis_as_of_day_n, pausedByMode(d));
      h += `<li class="rd-card" data-coach="${esc(c.coach_id + "_coach")}" style="--coach:${esc(c.color || "")}"><button type="button" class="rd-btn">` +
        `<span class="sigil-md">${sigil(c, { title: "" })}</span><span class="rd-body">` +
        `<span class="rd-top"><span class="rd-dom label">${esc(String(c.title || c.coach_id))}</span><span class="rd-name">${esc(c.name || "")}</span></span>` +
        `<span class="rd-say">${esc(c.position_summary)}</span>` +
        (asOf ? `<span class="rd-asof label${regenPaused ? " rd-paused" : ""}">${esc(asOf)}</span>` : "") +
        summaryProvenanceHTML(c, { cls: "rd", inline: true }) +
        `</span></button></li>`;
    }
    h += `</ul></section>`;
  } else {
    // Honest empty — never a promising heading over dead air. The reads regenerate
    // with the daily sync; a transient gap is stated, not hidden.
    h += `<section class="read-digest"><p class="dx-kicker label">each coach's read</p>` +
      `<p class="dx-prose">The per-coach reads refresh with the next daily sync — the full roster and stances live under <button type="button" class="dx-readfull" data-goto="by-coach">By Coach →</button></p></section>`;
  }
  if (d.disclosure) h += `<p class="dx-disclosure label">${esc(d.disclosure)}</p>`;
  read.innerHTML = h;
  read.querySelectorAll(".rd-card").forEach((li) => li.querySelector(".rd-btn").addEventListener("click", () => selectSection("by-coach", li.dataset.coach)));
  const goBtn = read.querySelector("[data-goto]");
  if (goBtn) goBtn.addEventListener("click", () => selectSection(goBtn.dataset.goto));
  enhanceCoachNames(read);
}
async function renderReadWeek(read) {
  const pre = preStart();
  if (pre) { read.innerHTML = preStartReadHTML(pre); return; }  // #949 — no week exists to read yet
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the week…</span></p>`;
  // #1115: the Week lens also carries the State of Matthew weekly model brief —
  // a pre-existing artifact (/api/state_of_matthew, written Sundays) that no
  // site JS consumed until now. Reuse over new generation (ADR-063 posture).
  const [wp, som] = await Promise.all([tryJSON("/api/weekly_priority"), tryJSON("/api/state_of_matthew")]);
  let h = `<p class="dx-kicker label">the week · what each domain showed</p><h2 class="dx-title">This week</h2>`;
  if (wp && wp.weekly_priority) {
    // #3252 — the SECOND surface that renders the integrator's call, and it was
    // undated too. The prose makes relative-time claims ("eleven days into the
    // cycle"), so the dateline carries the day number the text was written FOR,
    // above the quote it frames — never below it, and never a literal (the API's
    // derived `as_of_day_n`; absent renders nothing at all).
    const wpAsOf = weeklyAsOf(wp.generated_at, wp.as_of_day_n);
    h += `<section class="read-priority"><p class="dx-kicker label">the week's call · ${esc(wp.coach_name || LEAD_BYLINE_FALLBACK)}</p>` +
      (wpAsOf ? `<p class="rp-asof label">${esc(wpAsOf)}</p>` : "") +
      `<blockquote class="rp-text" data-verbatim>${esc(wp.weekly_priority)}</blockquote></section>`;
  }
  const notes = (wp && wp.cross_domain_notes) || {};
  const keys = Object.keys(notes);
  if (keys.length) {
    h += `<section class="read-week"><p class="dx-kicker label">domain by domain</p><dl class="rw-list">`;
    for (const k of keys) {
      if (!notes[k]) continue;
      h += `<dt class="rw-dom label">${esc(k)}</dt><dd class="rw-note dx-prose">${esc(notes[k])}</dd>`;
    }
    h += `</dl></section>`;
  } else if (!(wp && wp.weekly_priority)) {
    h += `<p class="dx-prose">The week's domain read isn't in yet — it's written once a week from the integrator's synthesis.</p>`;
  }
  // #1115: the State of Matthew — the weekly model brief (forecast + live bets +
  // panel consensus + calibration, narrated). Deterministic numbers, one narration
  // pass; honest-absent until the first Sunday run of the cycle.
  if (som && som.available && som.narrative) {
    h += `<section class="read-som"><p class="dx-kicker label">the state of Matthew · the weekly model brief${som.date ? ` · ${esc(String(som.date).slice(0, 10))}` : ""}</p>`;
    for (const para of String(som.narrative).split(/\n\n+/).filter(Boolean)) h += `<p class="dx-prose">${esc(para)}</p>`;
    if (som.disclosure) h += `<p class="dx-disclosure label">${esc(som.disclosure)}</p>`;
    h += `</section>`;
  }
  read.innerHTML = h;
  enhanceCoachNames(read);
}

// #1115 — THIS MONTH: the integrator's month rollup (written weekly by the
// analyzer from the trailing ~4 lab notes). Month altitude only — never the
// weekly call re-labeled. Honest-empty early in a cycle: the rollup needs at
// least 2 weeks of lab notes to exist, and pre-data it simply isn't written.
async function renderReadMonth(read) {
  const pre = preStart();
  if (pre) { read.innerHTML = preStartReadHTML(pre); return; }
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the month…</span></p>`;
  const mr = await tryJSON("/api/month_rollup");
  let h = `<p class="dx-kicker label">the month · the pattern across the weeks</p><h2 class="dx-title">This month</h2>`;
  if (mr && mr.narrative) {
    h += `<section class="read-priority"><p class="dx-kicker label">the month's read · ${esc(mr.coach_name || LEAD_BYLINE_FALLBACK)}` +
      `${mr.window_label ? ` · ${esc(mr.window_label)}` : ""}</p>`;
    if (mr.headline) h += `<p class="exp-throughline">${esc(mr.headline)}</p>`;
    for (const para of String(mr.narrative).split(/\n\n+/).filter(Boolean)) h += `<p class="dx-prose">${esc(para)}</p>`;
    if (mr.week_count) h += `<p class="dx-disclosure label">written from the last ${esc(mr.week_count)} weekly lab notes${mr.generated_at ? ` · ${esc(String(mr.generated_at).slice(0, 10))}` : ""}</p>`;
    h += `</section>`;
  } else {
    h += `<p class="dx-prose">The month's rollup isn't written yet — it needs at least two weeks of lab notes to say anything honest. ` +
      `Early in a cycle, <strong>This week</strong> carries the story; the month's pattern appears here once the weeks accrue.</p>`;
  }
  read.innerHTML = h;
  enhanceCoachNames(read);
}
async function renderReadExperiment(read) {
  // The arc, composed from the weekly lab notes the board has written across the run —
  // each week's tone is how the board landed that week; click to read it. Grows over time.
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the arc…</span></p>`;
  const [fn, syn] = await Promise.all([tryJSON("/api/field_notes"), tryJSON("/api/experiment_synthesis")]);
  const entries = (fn && fn.entries) || [];
  let h = `<p class="dx-kicker label">the experiment · the board's read, week by week</p><h2 class="dx-title">The experiment to date</h2>`;
  h += `<p class="dx-prose">How the board has read him across the whole run. Each week's lab note is the AI's read against how the week actually felt; the tone is how the board landed that week.</p>`;
  // The board's cross-week synthesis (C-1) — the lead's read of the whole trajectory,
  // written once >=2 weeks of lab notes exist. Sits above the week-by-week list.
  // #1986: the byline comes from the API (persona registry's single lead), never from
  // a name typed here — a second copy of the name is how the cast forked in the first
  // place. LEAD_BYLINE_FALLBACK only covers a response served before the API ships.
  if (syn && syn.arc) {
    const chapMap = {};
    for (const c of syn.chapters || []) if (c && c.week_label) chapMap[c.week_label] = c.headline || "";
    const who = esc(syn.coach_name || LEAD_BYLINE_FALLBACK);
    h += `<section class="exp-synth"><p class="exp-synth-k label">${who} · the arc${syn.week_count ? ` · ${esc(syn.week_count)} weeks` : ""}</p>`;
    if (syn.throughline) h += `<p class="exp-throughline">${esc(syn.throughline)}</p>`;
    for (const para of String(syn.arc).split(/\n\n+/).filter(Boolean)) h += `<p class="dx-prose">${esc(para)}</p>`;
    h += `</section>`;
    // hand the per-week headlines down to the list below
    renderReadExperiment._chapters = chapMap;
  } else {
    renderReadExperiment._chapters = {};
  }
  if (entries.length) {
    h += `<ol class="exp-arc">`;
    const chapters = renderReadExperiment._chapters || {};
    for (const e of entries) {
      const wk = e.week_label || `Week ${e.week || ""}`;
      const headline = chapters[wk] || chapters[e.week_label] || "";
      h += `<li class="exp-wk"><button type="button" class="exp-btn" data-week="${esc(e.week)}">` +
        `<span class="exp-top"><span class="exp-wkn">${esc(wk)}</span><span class="exp-tone label tone-${esc(e.ai_tone || "")}">${esc(e.ai_tone || "—")}</span></span>` +
        (headline ? `<span class="exp-headline">${esc(headline)}</span>` : "") +
        `<span class="exp-date label">${esc(String(e.ai_generated_at || "").slice(0, 10))}${e.has_matthew_response ? " · Matthew replied" : ""}</span></button></li>`;
    }
    h += `</ol>`;
    h += `<p class="bc-datalink label"><a href="/coaching/lab-notes/">read the full lab notes ↗</a> · <a href="/story/chronicle/">the chronicle ↗</a></p>`;
  } else {
    h += `<p class="dx-prose">The week-by-week arc fills in as the lab notes accrue. <a href="/story/chronicle/">The chronicle ↗</a> carries the narrative meanwhile.</p>`;
  }
  h += `<p class="hero-day label" data-bind="genesisStamp"></p>`;
  read.innerHTML = h;
  read.querySelectorAll(".exp-btn").forEach((btn) => btn.addEventListener("click", () => selectSection("lab-notes", btn.dataset.week)));
  stampGenesis();
}

// ── BY COACH — the coach's read ON TOP of their domain data (the owner's ask) ──
// #1112 — the head coach's page (lead tier). He has no single domain: his read IS
// the program. The lead header, the program block (bio · philosophy · staff focus,
// the same classes as the team-lead card), the authored cast sheet, the live
// record (honest-empty — he files no domain stances and makes no graded calls;
// the eight specialists do), and the character one disclosure down.
async function renderByCoachLead(read, coach) {
  const team = await tryJSON("/api/coach_team");
  let h = `<div class="coach-head coach-head--lead" style="--coach:${esc(coach.color || "")}">${portrait(coach, { title: "", cls: "portrait-lg", size: 96 }) || `<span class="sigil-lg">${sigil(coach, { title: "" })}</span>`}<div><h2 class="coach-head-role">${esc(coach.board_role || "")}</h2><p class="coach-head-name label">${esc(coach.name || "")}</p><p class="coach-head-tier label">the head coach · lead tier</p></div></div>`;
  h += `<section class="team-lead"><p class="dx-kicker label">running the program</p>`;
  if (coach.short_bio) h += `<p class="dx-prose tl-bio">${esc(coach.short_bio)}</p>`;
  if (coach.philosophy) h += `<blockquote class="tl-philosophy" data-verbatim>${esc(coach.philosophy)}</blockquote>`;
  const focus = (team && (((team.lead || {}).staff_focus || []).length ? team.lead.staff_focus : team.team_focus)) || [];
  if (focus.length) h += `<p class="tl-focus label">what he's got the staff focused on: ${focus.slice(0, 3).map(esc).join(" · ")}</p>`;
  else h += `<p class="tl-focus label">staff focus lands with the coaches' first weekly stances — nothing to synthesize yet.</p>`;
  if ((coach.expertise || []).length) h += `<p class="cc-focus label">brings: ${coach.expertise.map(esc).join(" · ")}</p>`;
  h += `</section>`;
  h += coachTraitsHTML(coach.trait_scores);
  h += coachLiveRecordHTML(coach);
  h += disclose("who this coach is · their voice", coachCharacterHTML(coach.character));
  h += `<p class="bc-datalink label"><a href="/coaching/read/">the board's current read ↗</a> · <a href="/coaching/team/#${esc(coach.persona_id)}">his team profile ↗</a></p>`;
  read.innerHTML = h;
  enhanceCoachNames(read);
  const _pt = read.querySelector(".coach-head .portrait");
  if (_pt) markStanceChange(_pt, coach.persona_id, coach.stance_history);
}

async function renderByCoach(read, id) {
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the coach…</span></p>`;
  const dom = domainOf(id);
  // #1112: only the eight domain coaches (…_coach ids) have a domain read/data —
  // the head coach skips those fetches entirely (his lane is the whole program).
  const isDomainCoach = /_coach$/.test(String(id));
  const wantsSession = isDomainCoach && (dom === "training" || dom === "physical");
  const wantsTraining = isDomainCoach && dom === "training";
  const [coach, analysis, obs, sessions, training] = await Promise.all([
    tryJSON(`/api/coach/${encodeURIComponent(id)}`),
    isDomainCoach ? tryJSON(`/api/coach_analysis?domain=${encodeURIComponent(dom)}`) : Promise.resolve(null),
    isDomainCoach && OBS_DOMAINS.has(dom) ? tryJSON(`/api/observatory_week?domain=${encodeURIComponent(dom)}`) : Promise.resolve(null),
    wantsSession ? tryJSON("/api/workouts") : Promise.resolve(null),
    wantsTraining ? tryJSON("/api/training_overview") : Promise.resolve(null),
  ]);
  if (!coach) { read.innerHTML = `<p class="dx-prose">Couldn't load this coach just now.</p>`; return; }
  if (coach.tier === "lead") return renderByCoachLead(read, coach);
  // #1102 — coach-card header inversion (Matthew's product call): the specialty leads
  // big, the name follows small. Coach-scoped classes; dx-kicker/dx-title untouched.
  let h = `<div class="coach-head" style="--coach:${esc(coach.color || "")}">${portrait(coach, { title: "", cls: "portrait-lg", size: 96 }) || `<span class="sigil-lg">${sigil(coach, { title: "" })}</span>`}<div><h2 class="coach-head-role">${esc(coach.board_role || coach.domain || "")}</h2><p class="coach-head-name label">${esc(coach.name || "")}</p></div></div>`;

  // 0) THE STANCE — the coach's evolving, evidence-derived read of Matthew (the
  //    durable "where I think he is", above this week's domain detail).
  h += coachStanceHTML(coach.stance);

  // 1) THE READ — lead with the coach's actual verdict on the domain.
  if (analysis && (analysis.analysis || analysis.key_recommendation)) {
    // #787/#802: stamp the read with ITS OWN as-of date (coaches regenerate on
    // staggered days, so any two can quote different "current" vitals) AND
    // disclose when the budget guard has paused regeneration — a served read
    // can then be a HELD read from before the pause, not today's (#802).
    // 2026-08-27 — a DATELINE, not a footnote. The prose is frozen text that dates
    // itself in experiment days ("Day 10 as of today"); under a budget-guard pause
    // (ADR-125 tier >= 2) it is re-served unchanged while the real day advances, so
    // on 2026-08-27 a Day-10 sentence was served on Day 11 and the gating visual-QA
    // judge failed the page. Three things make the held text honest without touching
    // the pause (which is correct and stays):
    //   1. the stamp carries the READ's OWN day number (`as_of_day_n`), the same
    //      frame the sentence inside uses — so "Day 10" reads as datelined history;
    //   2. it renders ABOVE the prose, where a dateline belongs — a reader must meet
    //      the frame before the claim, not after three paragraphs of it;
    //   3. the kicker drops "· this week" while paused — a held read is not this
    //      week's read, and saying so was the present-tense half of the same lie.
    const regenPaused = regenerationPaused(analysis);
    const asOf = coachAsOf(analysis.generated_at, regenPaused, analysis.as_of_day_n, pausedByMode(analysis));
    h += `<section class="bc-read"><p class="dx-kicker label">their read on his ${esc(dom)}${regenPaused ? "" : " · this week"}</p>`;
    // #1397: asOf is escaped (it is plain text), so the "why is this paused" link is
    // appended OUTSIDE the esc() call — putting it inside would render as literal markup.
    if (asOf) h += `<p class="bc-asof bc-dateline label">${esc(asOf)}${regenPaused && !pausedByMode(analysis) ? ' <a href="/method/receipts/">See the live budget and the current tier →</a>' : ""}</p>`;
    if (analysis.analysis) h += `<p class="bc-analysis dx-prose">${esc(analysis.analysis)}</p>`;
    if (analysis.key_recommendation) h += `<p class="bc-rec"><span class="label">the one thing</span> ${esc(analysis.key_recommendation)}</p>`;
    if (analysis.cross_domain_note) h += `<p class="bc-xnote label">cross-domain: ${esc(analysis.cross_domain_note)}</p>`;
    if (analysis.confidence_language) h += `<p class="bc-conf label">${esc(analysis.confidence_language)}</p>`;
    h += `</section>`;
  } else if (typeof coach.daily === "string" && coach.daily.trim()) {
    h += `<section class="bc-read"><p class="dx-kicker label">today's read</p><p class="bc-analysis dx-prose">${esc(coach.daily)}</p></section>`;
  }

  // 2) THE DATA — the numbers the read is about (the owner's "my cardio/lifts/volume this week").
  // #948: pre-start / empty-window payloads carry a null summary (or a null primary
  // value) — that's the honest "numbers aren't in yet" state, not a renderable week.
  if (obs && obs.summary && obs.summary.primary && obs.summary.primary.value != null) {
    const p = obs.summary.primary;
    const spark = Array.isArray(p.sparkline) ? p.sparkline : [];
    const dl = p.delta_label || (p.delta ? `${p.delta > 0 ? "+" : ""}${p.delta}` : "");
    h += `<section class="bc-data"><p class="dx-kicker label">the data · last 7 days${obs.period ? ` · ${esc(obs.period.start)} → ${esc(obs.period.end)}` : ""}</p>` +
      `<p class="bc-stat"><span class="bc-statn">${esc(p.value)}${p.unit ? " " + esc(p.unit) : ""}</span> <span class="label">${esc(p.label || "")}</span>${dl ? ` <span class="bc-delta label">${esc(dl)} ${esc(p.trend || "")}</span>` : ""}</p>` +
      (spark.length ? `<p class="bc-spark label">${spark.map((v) => esc(v)).join(" · ")}</p>` : "") +
      `<p class="bc-datalink label"><a href="/data/${esc(dom)}/">see the full ${esc(dom)} data ↗</a></p></section>`;
  } else if (OBS_DOMAINS.has(dom)) {
    h += `<section class="bc-data"><p class="dx-kicker label">the data</p><p class="dx-prose">The 7-day ${esc(dom)} numbers aren't in yet — the read above is what the coach has so far. <a href="/data/${esc(dom)}/">Full ${esc(dom)} data ↗</a></p></section>`;
  }

  // 2.5) MOST RECENT SESSION — the owner's "my most recent session, how does it compare".
  const w = sessions && sessions.workouts && sessions.workouts[0];
  if (w) {
    const top = (w.exercises || []).slice(0, 5).map((ex) => {
      const best = (ex.sets || []).filter((s) => s.weight_kg != null).sort((a, b) => (b.weight_kg || 0) - (a.weight_kg || 0))[0];
      const detail = best ? `${esc(best.reps != null ? best.reps : "")}×${esc(best.weight_kg)}kg` : ((ex.sets || []).length ? `${(ex.sets || []).length} sets` : "");
      return `<li><span class="ms-ex">${esc(ex.name || "")}</span>${detail ? ` <span class="label">${detail}</span>` : ""}</li>`;
    }).join("");
    const meta = [w.duration_min ? `${esc(w.duration_min)} min` : "", w.exercise_count != null ? `${esc(w.exercise_count)} exercises` : "", w.set_count != null ? `${esc(w.set_count)} sets` : "", w.total_volume_kg ? `${Math.round(w.total_volume_kg)} kg volume` : ""].filter(Boolean).join(" · ");
    h += `<section class="bc-session"><p class="dx-kicker label">most recent session · ${esc(w.date || "")}</p>` +
      `<p class="ms-title">${esc(w.title || "Workout")}${meta ? ` <span class="label">${meta}</span>` : ""}</p>` +
      (top ? `<ul class="ms-ex-list">${top}</ul>` : "") +
      `<p class="bc-datalink label"><a href="/data/training/">full training log ↗</a></p></section>`;
  }

  // 2.7) CARDIO vs STRENGTH + MUSCLE BALANCE — the owner's "my cardio, my lifts, my volume,
  // the exercises, how that compares" (all from /api/training_overview, already computed).
  if (training) {
    const mods = (training.modality_breakdown || []).filter((m) => (m.count_30d || 0) > 0);
    const isStrength = (t) => /weight|strength|lift/i.test(t || "");
    const cardio = mods.filter((m) => !isStrength(m.type)).sort((a, b) => (b.total_minutes_30d || 0) - (a.total_minutes_30d || 0));
    const strength = mods.filter((m) => isStrength(m.type));
    if (cardio.length || strength.length) {
      h += `<section class="bc-modality"><p class="dx-kicker label">cardio vs lifts · last 30 days</p>`;
      if (cardio.length) {
        h += `<p class="bc-mod-h label">cardio</p><ul class="bc-mod-list">`;
        for (const m of cardio) {
          const bits = [`${esc(m.count_30d)}×`, m.total_minutes_30d ? `${esc(m.total_minutes_30d)} min` : "", m.total_distance_mi ? `${esc(m.total_distance_mi)} mi` : "", m.z2_minutes ? `${esc(m.z2_minutes)} Z2 min` : ""].filter(Boolean).join(" · ");
          h += `<li><span class="bc-mod-t">${esc(m.type)}</span> <span class="label">${bits}</span></li>`;
        }
        h += `</ul>`;
      }
      if (strength.length) {
        const s = strength[0];
        h += `<p class="bc-mod-h label">lifts</p><ul class="bc-mod-list"><li><span class="bc-mod-t">${esc(s.type)}</span> <span class="label">${esc(s.count_30d)}× · ${esc(s.total_minutes_30d || 0)} min</span></li></ul>`;
      }
      h += `</section>`;
    }
    // Per-muscle balance — sets/week vs MEV/MAV/MRV, status-colored (the lifts detail).
    const mv = (training.muscle_volume || []).filter((m) => m.muscle);
    if (mv.length) {
      h += `<section class="bc-muscle"><p class="dx-kicker label">muscle balance · sets per week vs the optimal range</p><ul class="bc-musc-list">`;
      for (const m of mv) {
        h += `<li class="bc-musc musc-${esc(m.status || "")}"><span class="bc-musc-m">${esc(m.muscle)}</span>` +
          `<span class="bc-musc-n label">${esc(m.sets_per_week)}/wk</span>` +
          `<span class="bc-musc-s label">${esc(m.status || "")}${m.MAV_lo ? ` · optimal ${esc(m.MAV_lo)}–${esc(m.MAV_hi)}` : ""}</span></li>`;
      }
      h += `</ul><p class="bc-datalink label"><a href="/data/training/">full training breakdown ↗</a></p></section>`;
    }
  }

  // 3) LIVE BETS + a thin track strip (the accountability, not a whole section).
  const tr = (coach.report_card && coach.report_card.track_record) || {};
  if (tr.hit_rate_pct != null || (tr.recent || []).length) {
    // #4220: the ONE record's headline when served; the legacy rate line only for an older response.
    const trLine = tr.headline && tr.decided ? tr.headline : tr.hit_rate_pct != null ? tr.hit_rate_pct + "% hit-rate " + (tr.n_note || "") : "accruing";
    h += `<p class="bc-track label">track record: ${esc(trLine)}</p>` + coachComparison(tr.comparison, { cls: "bc-track label" }); // #4585
  }
  // 3.2) CONVERSATIONS WITH MATTHEW (#1483, ADR-142 theme-referenceable tier) — the
  // coach ALLUDES to private check-in conversations. The payload carries ONLY the
  // sanctioned fields (date, coarse laundered theme, read direction): the words
  // exchanged never crossed the wire, so nothing rendered here can quote them.
  const convRefs = (((coach.conversations || {}).references) || []).filter((c) => c && c.date);
  if (convRefs.length) {
    const convTheme = { anxiety_stress: "stress and worry", health_body: "the body — training, sleep, food", relationships: "relationships", work_ambition: "work and ambition", gratitude: "gratitude", personal_growth: "habits and growth", reflection: "reflection" };
    const convMove = { up: "it firmed up my read", down: "I've walked my read back a step", hold: "my read held" };
    h += `<section class="bc-conv"><p class="dx-kicker label">conversations with matthew · off the record</p>` +
      `<ul class="ce-trail">${convRefs.slice(0, 5).map((c) => {
        const about = convTheme[c.theme] ? ` — we talked about ${esc(convTheme[c.theme])}` : "";
        return `<li class="ce-item"><span class="ce-date label">${esc(String(c.date).slice(0, 10))}</span>` +
          `<p class="ce-say">Matthew and I talked${about}; ${esc(convMove[c.direction] || convMove.hold)}.</p></li>`;
      }).join("")}</ul>` +
      `<p class="bc-conv-note label">What was said stays between us — the record shows only that we talked, the theme, and how it moved my read.</p></section>`;
  }
  // 3.4) THE DOSSIER (#1387) — what this coach knows, rendered verbatim from the
  // COACH# memory records (privacy-filtered server-side; honest zero-states).
  h += coachDossierHTML(coach);
  // 3.5) THE EVOLVING READ — prefer the dated STANCE# trail (how the coach's read of
  //      Matthew actually moved, week to week), falling back to recent dated commentary.
  const sh = (coach.stance_history || []).filter((s) => s && (s.how_my_read_changed || s.headline_read));
  if (sh.length) {
    h += disclose(`how this read has evolved · ${sh.length}`,
      `<ol class="ce-trail">${sh.slice(0, 8).map((s) => {
        const stage = (s.stage && s.stage.label) ? " · " + esc(s.stage.label) : "";
        const say = s.how_my_read_changed || s.headline_read || "";
        return `<li class="ce-item"><span class="ce-date label">${esc(String(s.as_of || "").slice(0, 10))}${stage}</span>` +
          (say ? `<p class="ce-say">${esc(say)}</p>` : "") + trailCorrectionsHTML(s) + `</li>`;
      }).join("")}</ol>`);
  } else {
    const ro = (coach.recent_outputs || []).filter((o) => o && (o.summary || (o.themes || []).length));
    if (ro.length) {
      h += disclose(`how this read has evolved · ${ro.length} recent`,
        `<ol class="ce-trail">${ro.slice(0, 8).map((o) =>
          `<li class="ce-item"><span class="ce-date label">${esc(String(o.date || "").slice(0, 10))}</span>` +
          (o.summary ? `<p class="ce-say">${esc(o.summary)}</p>` : "") + trailCorrectionsHTML(o) +
          ((o.themes || []).length ? `<p class="ce-themes label">${(o.themes || []).slice(0, 4).map(esc).join(" · ")}</p>` : "") +
          `</li>`).join("")}</ol>`);
    }
  }
  // 4) The bio is one disclosure click down — not the lead (the stance now leads).
  h += disclose("who this coach is · their voice", coachCharacterHTML(coach.character));
  read.innerHTML = h;
  enhanceCoachNames(read);
  // #594 "stance-change" — a ONE-TIME sweep when this coach's stance_history has
  // grown since our last recorded visit (id is the stable route/API key already
  // used for /api/coach/${id} above, not the display name). No-op when this
  // coach has no commissioned portrait (sigil-only fallback, nothing to sweep).
  const _bcPortrait = read.querySelector(".coach-head .portrait");
  if (_bcPortrait) markStanceChange(_bcPortrait, id, coach.stance_history);
}

// ── THE TEAM — roster / personalities / config (demoted reference) ──
// CC-10 — "My Team": the team's collective read on Matthew right now. Re-mounted
// here (the section's lead entry) after its /story/coaches/ home was retired in v4.
async function renderTeamRead(read) {
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the team…</span></p>`;
  let d;
  try { d = await getJSON("/api/coach_team"); }
  catch (e) { read.innerHTML = `<p class="dx-prose">Couldn't load the team just now.</p>`; return; }
  let h = `<p class="dx-kicker label">his team · the collective read on him right now</p><h2 class="dx-title">His team</h2>`;
  if (d.disclosure) h += `<p class="dx-disclosure label">${esc(d.disclosure)}</p>`;
  if (d.lead) {
    const L = d.lead;
    h += `<section class="team-lead"><p class="dx-kicker label">running the program</p>`;
    h += `<div class="tl-head" style="--coach:${esc(L.color || "")}">${portrait(L, { title: "", cls: "portrait-lg", size: 96 }) || `<span class="sigil-lg">${sigil(L, { title: "" })}</span>`}<span class="tl-name">${esc(L.name || "")}</span><span class="tl-role label">${esc(L.role || "")}</span></div>`;
    if (L.short_bio) h += `<p class="dx-prose tl-bio">${esc(L.short_bio)}</p>`;
    if (L.philosophy) h += `<blockquote class="tl-philosophy" data-verbatim>${esc(L.philosophy)}</blockquote>`;
    if ((L.staff_focus || []).length) h += `<p class="tl-focus label">what he's got the staff focused on: ${L.staff_focus.map(esc).join(" · ")}</p>`;
    h += `</section>`;
  }
  if ((d.team_focus || []).length) {
    h += `<section class="team-focus"><p class="dx-kicker label">what the team is focused on for him${d.current_stage ? ` · the ${esc(d.current_stage)} stage` : ""}</p>`;
    h += `<ul class="tf-list">${d.team_focus.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></section>`;
  }
  h += `<section class="team-tension"><p class="dx-kicker label">where the team disagrees</p>`;
  if ((d.tensions || []).length) {
    h += `<ul class="tt-list">${d.tensions.map((t) => `<li><span class="label">${esc((t.coaches || []).map((c) => String(c).replace("_coach", "")).join(" ↔ ") || t.topic || "")}</span> ${esc(t.summary || "")}</li>`).join("")}</ul>`;
  } else {
    h += `<p class="dx-prose">No live disagreements right now — the team's aligned (or it's early and the threads haven't formed yet). When they pull in different directions, you'll see the tradeoff here.</p>`;
  }
  h += `</section>`;
  h += `<section class="team-huddle"><p class="dx-kicker label">the huddle — each coach's current read</p><ul class="th-list">`;
  for (const c of d.huddle || []) {
    h += `<li class="th-item" data-coach="${esc(c.persona_id)}" style="--coach:${esc(c.color || "")}"><button type="button" class="th-btn"><span class="th-name"><span class="coach-mark">${portrait(c, { title: "", size: 18 }) || sigil(c, { title: "" })}</span>${esc(c.name || "")}</span><span class="th-head">${esc(c.headline || "")}</span>${c.watch ? `<span class="th-watch label">watching: ${esc(c.watch)}</span>` : ""}</button></li>`;
  }
  h += `</ul></section>`;
  read.innerHTML = h;
  read.querySelectorAll(".th-item").forEach((li) => li.querySelector(".th-btn").addEventListener("click", () => selectEntry(BYKEY["team"], li.dataset.coach)));
}
async function renderTeamCoach(read, id) {
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the profile…</span></p>`;
  const d = await tryJSON(`/api/coach/${encodeURIComponent(id)}`);
  if (!d) { read.innerHTML = `<p class="dx-prose">Couldn't load this profile just now.</p>`; return; }
  // #1102 — same inversion at the second call site (team profile view).
  // #1112 — the head coach's profile carries the lead-tier header + his philosophy.
  const isLead = d.tier === "lead";
  let h = `<div class="coach-head${isLead ? " coach-head--lead" : ""}" style="--coach:${esc(d.color || "")}">${portrait(d, { title: "", cls: "portrait-lg", size: 96 }) || `<span class="sigil-lg">${sigil(d, { title: "" })}</span>`}<div><h2 class="coach-head-role">${esc(d.board_role || d.domain || "")}</h2><p class="coach-head-name label">${esc(d.name || "")}</p>${isLead ? `<p class="coach-head-tier label">the head coach · lead tier</p>` : ""}</div></div>`;
  if (d.disclosure) h += `<p class="dx-disclosure label">${esc(d.disclosure)}</p>`;
  if (isLead && d.philosophy) h += `<blockquote class="tl-philosophy" data-verbatim>${esc(d.philosophy)}</blockquote>`;
  h += coachCharacterHTML(d.character);
  // #1113 immersive bio: the cast sheet (authored traits) → the live record
  // (real engine records, honest-empty pre-data) → how the voice is built
  // (prompt transparency — the actual spec, including its own few-shot example).
  h += coachTraitsHTML(d.trait_scores);
  h += coachLiveRecordHTML(d);
  h += coachBuildHTML(d.voice, d.character);
  const rel = d.relationships || {};
  const edge = (e) => `${esc(domainOf(e.coach))} (${esc(e.weight)})`;
  if ((rel.leans_on || []).length || (rel.leaned_on_by || []).length) {
    let rh = `<section class="coach-rel"><p class="dx-kicker label">on the team</p>`;
    if ((rel.leans_on || []).length) rh += `<p class="cr-edges"><span class="label">leans on</span> ${rel.leans_on.map(edge).join(" · ")}</p>`;
    if ((rel.leaned_on_by || []).length) rh += `<p class="cr-edges"><span class="label">leaned on by</span> ${rel.leaned_on_by.map(edge).join(" · ")}</p>`;
    h += rh + `</section>`;
  }
  // #1112: no report card for the lead — he makes no graded calls, and "score
  // unlocks as predictions resolve" would be a promise the engine never keeps.
  // The live record above states that honestly instead.
  if (!isLead) h += disclose("their report card", coachReportHTML(d.report_card));
  h += isLead
    ? `<p class="bc-datalink label"><a href="/coaching/by-coach/#${esc(id)}">→ how he runs the program, on the by-coach surface</a></p>`
    : `<p class="bc-datalink label"><a href="/coaching/by-coach/#${esc(id)}">→ what they're saying about his ${esc(domainOf(id))}</a></p>`;
  read.innerHTML = h;
  enhanceCoachNames(read);
}

// ── WHAT THE AI SAID, AND HOW IT FELT (the weekly lab notes; #4182 cut "the Third Wall") ──
async function renderFieldNote(read, id) {
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Reading the field note…</span></p>`;
  try {
    const d = await getJSON(`/api/field_notes?week=${encodeURIComponent(id)}`); const e = d.entry || {};
    const ai = [["The AI's read", e.ai_present, "machine"], ["Worth watching", e.ai_cautionary, "machine"], ["Worth celebrating", e.ai_affirming, "machine"]].filter((v) => v[1]);
    const mattText = e.matthew_notes || e.matthew_agreement;
    const mattVoice = mattText
      ? `<div class="voice human"><span class="who">Matthew</span><p class="what">${esc(mattText)}</p></div>`
      : `<div class="voice human voice-pending"><span class="who">Matthew</span>` +
        `<p class="what pending-lead">The other half — Matthew's reply — is held open for this week.</p>` +
        `<p class="pending-sub label">He answers the AI on his own time; an empty slot is honest, not a gap. When he writes back, it lands right here, beside the machine's read.</p></div>`;
    const hasAny = ai.length || mattText;
    // #4182 (ruling vii-8): the section's own title, in words — "the Third Wall" is cut.
    const wk = e.week_label || FIELD_NOTE_LABELS[id] || ""; // #4182 sweep fix 2 — the genesis week, never the ISO key
    read.innerHTML = `<p class="dx-kicker label">${wk ? `${esc(wk)} · ` : ""}the AI's read and Matthew's response${e.ai_tone ? ` · ${esc(e.ai_tone)}` : ""}</p>` +
      `<h2 class="dx-title">What the AI said, and how it felt</h2>` +
      (hasAny ? ai.map(([who, txt, cls]) => `<div class="voice ${cls}"><span class="who">${esc(who)}</span><p class="what">${esc(txt)}</p></div>`).join("") + mattVoice
        : `<p class="dx-prose">No field note recorded for this week yet.</p>`);
  } catch (e) { read.innerHTML = `<p class="dx-prose">Couldn't load this field note just now.</p>`; }
  enhanceCoachNames(read);
}

// ── COACH REACTIONS TO WHAT MATTHEW SAID (#1574, #1675) — the Third Wall, inverted ──
// The HUMAN is the primary voice; the coach REACTS. Two channels, one mechanism and
// one render: a V3-consented diary entry (#1574), or a public social post that cleared
// the origin membrane + the sensitivity gate (#1675). The reaction is already in the
// section's cached data (secFetch merged it), so this is a pure render — no second
// fetch. Neither source record crossed the wire: the producer reduced it to a
// leak-proof public context (theme + optional cleared quote) before storing, so
// nothing here can leak unmarked words.
const REACTION_CHANNEL_LABEL = { video_diary: "video diary", solo_recording: "solo recording", youtube: "YouTube" };
// The list id: date@channel~uid. See the comment in entriesFor for why `~` not `#`.
const reactionId = (r) => `diary:${r.date}${r.channel ? "@" + r.channel : ""}${r.uid ? "~" + r.uid : ""}`;

function renderDiaryReaction(read, id) {
  const list = (cache["lab-notes"] || {}).diary_reactions || [];
  const r = list.find((x) => reactionId(x) === id);
  if (!r) { read.innerHTML = `<p class="dx-prose">This reaction isn't available.</p>`; return; }
  const isSocial = r.kind === "social";
  const channelLabel = REACTION_CHANNEL_LABEL[r.channel] || (isSocial ? String(r.channel || "social") : "diary");
  const themeLabel = String(r.theme || "").replace(/_/g, " ");
  // The HUMAN voice. Diary: the V3-consented sliver — (quote tier) the one line he
  // cleared, else an allude-only line naming the theme; his raw words stay private.
  // Social: a line of the post's own already-public words, plus a link to the post —
  // nothing is being disclosed here that he did not publish himself.
  let human = `<div class="voice human"><span class="who">Matthew · ${esc(channelLabel)}</span>`;
  if (r.quote) human += `<p class="what">“${esc(r.quote)}”</p>`;
  else if (isSocial) human += `<p class="what pending-lead">He posted on ${esc(channelLabel)}${themeLabel ? ` about ${esc(themeLabel)}` : ""}.</p>`;
  else human += `<p class="what pending-lead">He recorded a ${esc(channelLabel)}${themeLabel ? ` on ${esc(themeLabel)}` : ""} and cleared a short public reaction — the words themselves stay private.</p>`;
  if (isSocial && r.post_url) human += `<p class="pending-sub label"><a href="${esc(r.post_url)}" rel="noopener noreferrer" target="_blank">see the post →</a></p>`;
  human += `</div>`;
  // The MACHINE voice — the coach, responding to the human, not the sensors.
  const machine = r.reaction
    ? `<div class="voice machine"><span class="who">${esc(r.coach_name || "The coach")}</span><p class="what">${esc(r.reaction)}</p></div>`
    : "";
  // #2957: after a restart the newest surviving reaction can predate the live genesis
  // by weeks, and lab-notes opens on it — a 2026-07-26 diary reaction was the featured
  // "current coaching" on Day 7 of cycle 14. The server decides (site_api_thirdwall →
  // site_api_phase_frame.archival_frame) and ships `archival.label`; the render never
  // re-derives the cycle boundary, so the two can't disagree. In-cycle rows carry no
  // `archival` key and pick up no badge.
  // Keyed off `pre_cycle` — the SAME field the list badge in entriesFor uses — so the
  // two can never show a badge in one place and not the other. `label` is the server's
  // sentence when it has one; the fallback is the claim without the arithmetic, never
  // a guessed number.
  const arch = r.archival && r.archival.pre_cycle
    ? `<p class="dx-archival label">${esc(_dayFrame(r.archival.label) || "From before this experiment")} — kept on the record, not a reading of this experiment.</p>`
    : "";
  read.innerHTML =
    `<p class="dx-kicker label">${isSocial ? "post" : "diary"} reaction · ${esc(r.date || "")} · Matthew ↔ ${esc(r.coach_name || "the coach")}${r.tone ? ` · ${esc(r.tone)}` : ""}</p>` +
    arch + human + machine;
  enhanceCoachNames(read);
}

// #743: "grounded in: recovery 48% · protein 30d avg 132g · presence quiet 9d" — (#1919: was 7d, the label was wrong)
// the reader-facing receipt for what the coach actually read before answering.
// `grounding` is the server's `[{label, value}, ...]` array — every value is
// code-derived from the generation brief (site_api_ai_lambda / ai_context.py),
// never authored by the model. "" (render nothing) when the brief was too thin
// to produce any receipts — an empty footer would be worse than no footer.
function groundingFooterHTML(grounding) {
  if (!Array.isArray(grounding) || !grounding.length) return "";
  const text = grounding.map((r) => `${esc(r.label)} ${esc(r.value)}`).join(" · ");
  return `<footer class="cv-grounding label">grounded in: ${text}</footer>`;
}

// ── CONVENE THE BOARD (uplevel P2) — the live 6-persona panel, made visible.
// /api/board_ask existed with ZERO front-end callers; this is the site's clearest
// "watch the AI think" moment. Three of the six answer by default (latency + cost —
// the server's 5/IP/hour rate limit and budget tiers bound the spend); a toggle
// convenes all six. Cards render in a "deliberating" shimmer the moment you ask,
// then reveal in sequence — interaction, not animation, so reduced-motion simply
// shows all answers at once. Every failure state is honest: rate-limited (429 +
// Retry-After), budget-paused ({paused:true}), and a per-persona unavailability.
// The moderated weekly Reader Q&A stays as the considered-answer fallback path.
// #373: ONE cast — the same eight coaches the rest of the site displays, so the
// sigils and names on the convene cards match the roster (the phantom second
// cast answered ungrounded and is retired; the API maps old cached ids).
// Coaching-team v2 (2026-08-10): the training seat retired — the merged Performance
// seat (Max Reyes) carries training. Keep this map equal to /api/coaches'
// operational roster (tests/test_board_ask_roster.py + cast-consistency guard).
const BOARD_PERSONAS = {
  nutrition_coach: { name: "Marcus Webb", title: "Evidence-Based Nutrition" },
  sleep_coach: { name: "Lisa Park", title: "Sleep & Recovery" },
  physical_coach: { name: "Max Reyes", title: "Performance & Training" },
  glucose_coach: { name: "Amara Patel", title: "Glucose & Metabolic Response" },
  mind_coach: { name: "Nathan Reeves", title: "Mind & Behaviour" },
  labs_coach: { name: "James Okafor", title: "Labs & Biomarkers" },
  explorer_coach: { name: "Henning Brandt", title: "Cross-Domain Patterns" },
};
const BOARD_TRIO = ["physical_coach", "nutrition_coach", "sleep_coach"];

// #546: a per-card follow-up thread with ONE coach. The server holds the
// transcript (opaque session token, IP-bound, TTL ≤ 1h, ≤3 follow-ups), so the
// coach can genuinely reference what it already said. Every failure state stays
// honest: rate-limited (429), thread complete (429 + followups_remaining:0),
// budget-paused. Reduced-motion needs nothing special here — it's a plain form.
function attachFollowup(card, pid, sessionToken, getLeft, setLeft) {
  if (getLeft() <= 0 || card.querySelector(".cv-followup")) return;
  const wrap = document.createElement("form");
  wrap.className = "cv-followup";
  wrap.setAttribute("novalidate", "");
  wrap.innerHTML =
    `<input class="cv-fu-in" name="fq" maxlength="500" placeholder="Ask ${esc(BOARD_PERSONAS[pid].name)} a follow-up…" aria-label="Follow-up question for ${esc(BOARD_PERSONAS[pid].name)}">` +
    `<button class="cv-fu-btn" type="submit">Ask</button>` +
    `<span class="cv-fu-note label" role="status" aria-live="polite">${getLeft()} follow-up${getLeft() === 1 ? "" : "s"} left</span>`;
  card.appendChild(wrap);
  const input = wrap.querySelector(".cv-fu-in");
  const note = wrap.querySelector(".cv-fu-note");
  wrap.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = input.value.trim();
    if (q.length < 5) { note.textContent = "A little more detail — at least 5 characters."; return; }
    const btn = wrap.querySelector(".cv-fu-btn");
    btn.disabled = true; input.disabled = true; note.textContent = "thinking…";
    try {
      const res = await fetch("/api/board_ask", { method: "POST", headers: { "content-type": "application/json", accept: "application/json" }, body: JSON.stringify({ session_token: sessionToken, persona: pid, question: q }) });
      const d = await res.json().catch(() => ({}));
      if (res.status === 429) {
        note.textContent = (d && d.followups_remaining === 0) ? "That's the end of this thread — convene the board again for a fresh one." : "The board's hourly limit is reached — give it a bit.";
        setLeft(0); return;
      }
      if (d && d.paused) { note.textContent = "The board is paused for the rest of the month to stay within budget."; return; }
      if (d && d.response) {
        const el = card.querySelector(".cv-text");
        el.innerHTML += `<span class="cv-fu-q">${esc(q)}</span>` + esc(String(d.response)).replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
        // #743: a follow-up re-fetches its own brief (the data may have moved
        // since the opening turn) — swap in the fresh receipt for this turn,
        // pinned right after the (now-extended) answer text.
        const oldFooter = card.querySelector(".cv-grounding");
        if (oldFooter) oldFooter.remove();
        el.insertAdjacentHTML("afterend", groundingFooterHTML(d.grounding));
        const left = Number.isFinite(d.followups_remaining) ? d.followups_remaining : Math.max(0, getLeft() - 1);
        setLeft(left);
        input.value = "";
        if (left <= 0) { wrap.remove(); }
        else { input.disabled = false; note.textContent = `${left} follow-up${left === 1 ? "" : "s"} left`; }
      } else {
        note.textContent = "Couldn't get a follow-up just now — try again in a moment.";
        input.disabled = false;
      }
    } catch (err) {
      note.textContent = "Network hiccup — try again in a moment.";
      input.disabled = false;
    } finally {
      btn.disabled = false;
    }
  });
}

function renderAskBoard(read) {
  read.innerHTML =
    `<p class="dx-kicker label">convene the board</p><h2 class="dx-title">Put a question to the AI board.</h2>` +
    `<p class="dx-prose">Ask, and the board answers live — each member from their own discipline, reading the same real data. Correlative, never medical advice.</p>` +
    `<form class="askboard-form" novalidate>` +
    `<textarea class="askboard-in" name="q" rows="3" maxlength="500" placeholder="e.g. Is the glucose spike the supplement, or just a bad night's sleep?" aria-label="Your question for the board"></textarea>` +
    `<div class="askboard-row">` +
    `<label class="cv-all label"><input type="checkbox" name="allsix"> convene the full board (7)</label>` +
    `<button class="askboard-btn" type="submit">Convene the board</button>` +
    `</div><p class="askboard-out label" role="status" aria-live="polite"></p></form>` +
    `<div class="cv-panel" data-cv-panel aria-live="polite"></div>` +
    `<p class="dx-disclosure label">Rate-limited (7/hour — one full board) and budget-guarded. Prefer a considered, human-reviewed answer? ` +
    `<button type="button" class="dx-readfull" data-cv-queue>Send it to the weekly Reader Q&amp;A →</button></p>` +
    `<p class="dx-prose" data-qa-feedstate></p>` +
    `<div class="imark-rail" aria-hidden="true">${instrumentMark()}</div>`;
  // #397: the honest state of the answered-questions feed — real count when the
  // loop has closed before, an honest "none yet" (never seeded fakes) when not.
  tryJSON("/board_answers/answers.json").then((d) => {
    const el = read.querySelector("[data-qa-feedstate]");
    if (!el) return;
    const n = ((d && d.answers) || []).length;
    el.textContent = n
      ? `${n} reader question${n === 1 ? "" : "s"} answered so far — they're in the list on the left, dated, next to the board's take.`
      : "No reader questions answered yet — ask one. Answered questions appear here publicly, dated, alongside the board's take.";
  });
  const form = read.querySelector(".askboard-form");
  const out = read.querySelector(".askboard-out");
  const panel = read.querySelector("[data-cv-panel]");
  // The moderated path stays first-class: the same question can go to the weekly
  // Reader Q&A queue (existing /api/board_question capture — no AI on submit).
  read.querySelector("[data-cv-queue]").addEventListener("click", async () => {
    const q = form.q.value.trim();
    if (q.length < 10) { out.textContent = "Type the question above first (at least 10 characters), then send it to the queue."; return; }
    out.textContent = "Sending to the queue…";
    try {
      const res = await fetch("/api/board_question", { method: "POST", headers: { "content-type": "application/json", accept: "application/json" }, body: JSON.stringify({ question: q }) });
      if (res.ok) { out.textContent = "Queued — Matthew reviews these, and the board answers a selection in the weekly Reader Q&A."; form.q.value = ""; }
      else if (res.status === 429) { out.textContent = "You've queued a few already — give it an hour."; }
      else { out.textContent = "Couldn't queue that just now — try again shortly."; }
    } catch (e) { out.textContent = "Network hiccup — try again in a moment."; }
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = form.q.value.trim();
    if (q.length < 10) { out.textContent = "A little more detail — at least 10 characters."; return; }
    const btn = form.querySelector(".askboard-btn");
    const personas = form.allsix.checked ? Object.keys(BOARD_PERSONAS) : BOARD_TRIO;
    btn.disabled = true; out.textContent = "";
    // The deliberation, visible: every convened member's card appears immediately,
    // thinking — then the answers land.
    panel.innerHTML = `<p class="cv-q"><span class="label">the question</span>${esc(q)}</p>` +
      personas.map((pid) => {
        const p = BOARD_PERSONAS[pid];
        return `<article class="cv-card" data-pid="${esc(pid)}">` +
          `<header class="cv-head"><span class="sigil-md">${portrait({ coach_id: pid, name: p.name }, { title: "", size: 24 }) || sigil({ coach_id: pid, name: p.name }, { title: "" })}</span>` +
          `<span class="cv-who"><span class="cv-name">${esc(p.name)}</span><span class="cv-title label">${esc(p.title)}</span></span></header>` +
          `<p class="cv-text is-thinking"><span class="shimmer">deliberating…</span></p></article>`;
      }).join("");
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    try {
      const res = await fetch("/api/board_ask", { method: "POST", headers: { "content-type": "application/json", accept: "application/json" }, body: JSON.stringify({ question: q, personas }) });
      const d = await res.json().catch(() => ({}));
      if (res.status === 429) {
        const mins = Math.max(1, Math.round(Number(res.headers.get("Retry-After") || 3600) / 60));
        panel.innerHTML = `<p class="cv-note">The board's hourly limit is reached — it reconvenes in about ${mins} min. Or leave the question for the weekly Reader Q&amp;A below.</p>`;
      } else if (d && d.paused) {
        panel.innerHTML = `<p class="cv-note">${esc(d.answer || "The board is paused for the rest of the month to stay within budget — it's back on the 1st.")}</p>`;
      } else if (d && d.responses && Object.keys(d.responses).length) {
        // #546: the server mints a short-lived session so a reader can follow up
        // with the SAME coach; the token is opaque and IP-bound. Each answered
        // card gets a follow-up affordance (up to 3 per thread).
        const sessionToken = d.session_token || null;
        let followupsLeft = Number.isFinite(d.followups_remaining) ? d.followups_remaining : 3;
        personas.forEach((pid, i) => {
          const card = panel.querySelector(`[data-pid="${pid}"]`);
          if (!card) return;
          const text = String(d.responses[pid] || "");
          const unavailable = !text || /^\[.*unavailable\]$/i.test(text.trim());
          const el = card.querySelector(".cv-text");
          el.classList.remove("is-thinking");
          el.style.setProperty("--cv-delay", `${i * 0.35}s`);
          if (unavailable) {
            el.classList.add("cv-unavailable");
            el.textContent = `${BOARD_PERSONAS[pid].name} couldn't join this one.`;
          } else {
            // Personas emit light markdown bold — escape first, then render **…**
            // as <strong> so emphasis reads as emphasis, not raw asterisks.
            el.innerHTML = esc(text).replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
            // #743: one shared receipt per round (every persona this request
            // read the SAME brief), pinned right after the answer text so it
            // stays there even once the follow-up form is appended below it.
            el.insertAdjacentHTML("afterend", groundingFooterHTML(d.grounding));
            if (sessionToken) attachFollowup(card, pid, sessionToken, () => followupsLeft, (n) => { followupsLeft = n; });
          }
          el.classList.add("is-answered");
        });
        out.textContent = "";
        form.q.value = "";
      } else {
        panel.innerHTML = `<p class="cv-note">The board couldn't convene just now — try again shortly, or leave it for the weekly Reader Q&amp;A.</p>`;
      }
    } catch (err) {
      panel.innerHTML = `<p class="cv-note">Couldn't reach the board just now — try again in a moment.</p>`;
    } finally {
      btn.disabled = false;
    }
  });
}

async function renderRead(s, id) {
  const read = $("[data-dx-read]");
  if (s.kind === "read") { if (id === "week") return renderReadWeek(read); if (id === "month") return renderReadMonth(read); if (id === "experiment") return renderReadExperiment(read); return renderReadToday(read); }
  if (s.kind === "bycoach") return renderByCoach(read, id);
  if (s.kind === "team") return String(id) === "team" ? renderTeamRead(read) : renderTeamCoach(read, id);
  if (s.kind === "fieldnotes") return String(id).startsWith("diary:") ? renderDiaryReaction(read, id) : renderFieldNote(read, id);
  if (s.kind === "scorecard") return renderScorecard(read, id);
  if (s.kind === "qa") { if (String(id) === "ask") return renderAskBoard(read); return renderAnswer(read, id); }
}

// THE SCORECARD — the board's falsifiable record. Every call the coaches make is
// graded by the daily evaluator (EWMA-trend directional / machine). Honest about
// the early state: most calls are still inside their 2–4 week resolution window.
const _STATUS_LABEL = { confirmed: "confirmed", refuted: "refuted", pending: "still open", inconclusive: "no signal", expired: "expired", observational: "on record · not gradeable" };
async function renderScorecard(read, id) {
  read.innerHTML = `<p class="dx-kicker label"><span class="shimmer">Tallying the board's calls…</span></p>`;
  const data = (await tryJSON("/api/predictions")) || {};
  const momentUrl = _momentUrlFor(await momentsIndex()); // #404 share permalinks
  const o = data.overall || {};
  const life = o.lifetime || {}; // #1376: career (every cycle) beside this season
  const byc = data.by_coach || {};
  const preds = data.predictions || [];
  const names = {};
  for (const p of preds) names[p.coach_id] = p.coach_name;
  // #1376: a coach with zero calls THIS season (fresh slate) never appeared in
  // `preds` — fall back to the same roster names used on the "convene the board" card.
  for (const bareId of Object.keys(byc)) if (!names[bareId] && BOARD_PERSONAS[`${bareId}_coach`]) names[bareId] = BOARD_PERSONAS[`${bareId}_coach`].name;
  const decided = o.decided || 0;

  if (String(id) === "all" || !id) {
    let h = `<p class="dx-kicker label">the scorecard · every call, graded</p><h2 class="dx-title">The board's track record</h2>`;
    h += `<p class="dx-prose">The coaches don't just talk — they make falsifiable calls, and a deterministic evaluator grades each one against the data once its window closes. This is the honest tally. <span class="label">Self-assessment of the board's own calls, not external validation.</span></p>`;
    // The headline tiles — this season.
    h += `<p class="dx-kicker label sc-sub">this season · since Day 1</p>`;
    h += `<div class="sc-tiles">` +
      `<div class="sc-tile"><span class="sc-n">${rateText(o.confirmed, decided, o.accuracy_pct, data.percent_floor)}</span><span class="sc-l label">${rateWord(decided, data.percent_floor)}${decided ? ` · ${decided} decided` : ""}</span></div>` +
      `<div class="sc-tile"><span class="sc-n">${o.confirmed || 0}</span><span class="sc-l label">confirmed</span></div>` +
      `<div class="sc-tile"><span class="sc-n">${o.refuted || 0}</span><span class="sc-l label">refuted</span></div>` +
      `<div class="sc-tile"><span class="sc-n">${o.pending || 0}</span><span class="sc-l label">still open</span></div>` +
      `</div>`;
    if (decided) h += coachComparison(data.comparison, { cls: "dx-prose sc-note" }); // #4585: the tiles never appear alone
    if (!decided) {
      // #3046 (was #1371): due-vs-pending context comes from the API's `due`
      // block, computed server-side from the evaluator's OWN domain-clamped
      // windows. The old copy inferred it from CREATED dates — always in the
      // past on a fresh cycle, so it claimed the earliest window had "closed"
      // when in truth nothing was due for a week.
      const due = o.due || null;
      let countdown = "";
      if (due && due.due_now > 0) {
        countdown = ` <strong>${due.due_now}</strong> ${due.due_now === 1 ? "call is past its window" : "calls are past their windows"} — grading at the evaluator's next daily pass.`;
      } else if (due && due.earliest_due) {
        countdown = ` <strong>0 due yet</strong> — the earliest window closes <strong>${esc(due.earliest_due)}</strong>.`;
      }
      // #1376: a fresh cycle reads "fresh slate — career: n=X", never a bare
      // "none have resolved yet" that hides the record a reset didn't actually erase.
      const freshCareer = life.decided > 0
        ? ` Fresh slate — career: n=${life.decided} decided (${rateText(life.confirmed, life.decided, life.accuracy_pct, data.percent_floor)} ${rateWord(life.decided, data.percent_floor)}) across the whole record so far.`
        : "";
      const falsifiableN = Math.max(0, (o.total || 0) - (o.observational || 0));
      h += `<p class="dx-prose sc-note">The board has made <strong>${falsifiableN}</strong> falsifiable calls so far in this experiment; none have resolved yet — each one grades only after its 2–4 week window closes.${countdown}${o.inconclusive ? ` ${o.inconclusive} came back with no clear signal.` : ""}${freshCareer} The record fills in as the experiment runs. Watch a coach's calls under their name at left.</p>`;
    }
    // #3046: qualitative claims are on the record but have no deterministic
    // grading path — labeled, and never counted among the open calls above.
    if (o.observational) {
      h += `<p class="dx-prose sc-note sc-obs label">${o.observational} further claim${o.observational === 1 ? "" : "s"} since Day 1 ${o.observational === 1 ? "is" : "are"} observational — no measurable metric + direction, so no grading path. ${o.observational === 1 ? "It stays" : "They stay"} on the record, labeled, and ${o.observational === 1 ? "is" : "are"} never counted as an open falsifiable call.</p>`;
    }
    // The career tiles — every cycle, sports-card pattern (#1376). A reset wipes
    // this SEASON honestly to zero; it must never wipe the record from view too.
    if (life.total > 0) {
      h += `<p class="dx-kicker label sc-sub">career · all time</p>`;
      h += `<div class="sc-tiles">` +
        `<div class="sc-tile"><span class="sc-n">${rateText(life.confirmed, life.decided, life.accuracy_pct, data.percent_floor)}</span><span class="sc-l label">${rateWord(life.decided, data.percent_floor)}${life.decided ? ` · ${life.decided} decided` : ""}</span></div>` +
        `<div class="sc-tile"><span class="sc-n">${life.confirmed || 0}</span><span class="sc-l label">confirmed</span></div>` +
        `<div class="sc-tile"><span class="sc-n">${life.refuted || 0}</span><span class="sc-l label">refuted</span></div>` +
        `<div class="sc-tile"><span class="sc-n">${life.pending || 0}</span><span class="sc-l label">still open</span></div>` +
        `</div>`;
    }
    // #3553: the follow-through ledger, beside the hit rate it belongs next to.
    h += commitmentLedgerHTML(data.commitments);
    // Per-coach rows — include a coach with ONLY a career record (fresh slate
    // this season) so its track record never disappears from the list (#1376).
    // #4215: the live cast and any retired seat are two groups, never interleaved.
    const seats = scorecardSeats(data);
    const rows = seats.live;
    if (rows.length) {
      h += `<p class="dx-kicker label sc-sub">by coach</p><ul class="sc-coachlist">`;
      for (const cid of rows) {
        const c = byc[cid];
        const cl = c.lifetime || {};
        const rate = c.total ? rateText(c.confirmed, c.decided, c.hit_rate_pct, data.percent_floor) : "fresh slate"; // #4220: counts below the floor
        const mix = c.total
          ? `${c.confirmed || 0} confirmed · ${c.refuted || 0} refuted · ${c.pending || 0} open`
          : `career: ${cl.confirmed || 0} confirmed · ${cl.refuted || 0} refuted · ${cl.total || 0} total`;
        h += `<li class="sc-row"><button type="button" class="sc-coachbtn" data-coach="${esc(cid)}">` +
          `<span class="sc-coach">${esc(names[cid] || cid)}</span>` +
          `<span class="sc-rate label">${esc(rate)}</span>` +
          `<span class="sc-mix label">${esc(mix)}</span></button></li>`;
      }
      h += `</ul>`;
    }
    if (seats.retired.length) {
      h += `<p class="dx-kicker label sc-sub">retired seat${seats.retired.length === 1 ? "" : "s"} · no longer on the team</p><ul class="sc-coachlist sc-retired">`;
      for (const cid of seats.retired) {
        const c = byc[cid];
        h += `<li class="sc-row"><button type="button" class="sc-coachbtn" data-coach="${esc(cid)}">` +
          `<span class="sc-coach">${esc(names[cid] || cid)}</span>` +
          `<span class="sc-rate label">retired seat</span>` +
          `<span class="sc-mix label">${esc(retiredSeatNote(cid, data).replace(/^retired seat · /, ""))} · ${c.confirmed || 0} confirmed · ${c.refuted || 0} refuted · ${c.pending || 0} open</span></button></li>`;
      }
      h += `</ul>`;
    }
    // Recent decided calls (the real signal once they exist).
    const decidedCalls = preds.filter((p) => p.status === "confirmed" || p.status === "refuted").slice(0, 8);
    if (decidedCalls.length) {
      h += `<p class="dx-kicker label sc-sub">recently graded</p>` + decidedCalls.map((p) => _scCallHTML(p, momentUrl(p))).join("");
    }
    // #1377 — "Most Wrong This Month": the graded-failure obituaries from /api/wrong,
    // filtered to the current PT month. Sourced only from deterministic verdicts; links
    // out to the full Wrong Feed. Fail-soft — a missing /api/wrong never breaks the card.
    const wrong = (await tryJSON("/api/wrong")) || {};
    const monthPrefix = new Date().toLocaleDateString("en-CA", { timeZone: "America/Los_Angeles" }).slice(0, 7);
    const monthObits = (Array.isArray(wrong.obituaries) ? wrong.obituaries : [])
      .filter((o) => String(o.date || "").slice(0, 7) === monthPrefix)
      .slice(0, 5);
    if (monthObits.length) {
      h += `<p class="dx-kicker label sc-sub">most wrong this month</p>` +
        `<ul class="sc-wronglist">` +
        monthObits.map((o) =>
          `<li class="sc-wrong"><a href="/method/wrong/#obit-${esc(o.id || "")}">` +
          `<span class="sc-wrong-believed">${esc(o.believed || "")}</span>` +
          (o.number ? `<span class="sc-wrong-num label">${esc(o.number)}</span>` : "") +
          `<span class="sc-wrong-meta label">${esc(o.coach || "")} · ${esc(String(o.date || "").slice(0, 10))}</span></a></li>`).join("") +
        `</ul>` +
        `<p class="sc-note label"><a href="/method/wrong/">the full Wrong Feed →</a></p>`;
    }
    read.innerHTML = h;
    read.querySelectorAll(".sc-coachbtn").forEach((b) => b.addEventListener("click", () => selectEntry(BYKEY.scorecard, b.dataset.coach)));
    enhanceCoachNames(read);
    return;
  }

  // A single coach's record.
  const c = byc[id] || {};
  const cl = c.lifetime || {}; // #1376: career beside this season
  const name = names[id] || id;
  const mine = preds.filter((p) => p.coach_id === id);
  const decidedC = c.decided || 0;
  let h = `<p class="dx-kicker label">scorecard · one coach</p><h2 class="dx-title">${esc(name)}</h2>`;
  // #4215: a retired seat says so under its name, with the reason it still has calls.
  if (scorecardSeats(data).retired.includes(String(id))) h += `<p class="dx-prose sc-note label">${esc(retiredSeatNote(String(id), data))} — this seat is no longer on the team.</p>`;
  h += `<p class="dx-kicker label sc-sub">this season</p>`;
  h += `<div class="sc-tiles">` +
    `<div class="sc-tile"><span class="sc-n">${rateText(c.confirmed, decidedC, c.hit_rate_pct, data.percent_floor)}</span><span class="sc-l label">${rateWord(decidedC, data.percent_floor)}${decidedC ? ` · ${decidedC} decided` : ""}</span></div>` +
    `<div class="sc-tile"><span class="sc-n">${c.confirmed || 0}</span><span class="sc-l label">confirmed</span></div>` +
    `<div class="sc-tile"><span class="sc-n">${c.refuted || 0}</span><span class="sc-l label">refuted</span></div>` +
    `<div class="sc-tile"><span class="sc-n">${c.pending || 0}</span><span class="sc-l label">still open</span></div>` +
    `</div>`;
  if (decidedC) h += coachComparison(c.comparison, { cls: "dx-prose sc-note" }); // #4585: the tiles never appear alone
  if (!decidedC) {
    const freshCareer = cl.decided > 0 ? ` Fresh slate — career: n=${cl.decided} decided (${rateText(cl.confirmed, cl.decided, cl.hit_rate_pct, data.percent_floor)} ${rateWord(cl.decided, data.percent_floor)}) across the whole record so far.` : "";
    // #3046: count only falsifiable calls; observational claims are labeled in the list below.
    const falsifiableC = Math.max(0, (c.total || 0) - (c.observational || 0));
    const obsNote = c.observational ? ` ${c.observational} more ${c.observational === 1 ? "claim is" : "claims are"} observational — on the record, no grading path.` : "";
    h += `<p class="dx-prose sc-note">${esc(name)} has ${falsifiableC} falsifiable call${falsifiableC === 1 ? "" : "s"} on the board since Day 1; none have resolved yet. Each grades after its window closes.${obsNote}${freshCareer}</p>`;
  }
  if (cl.total > 0) {
    h += `<p class="dx-kicker label sc-sub">career · all time</p>`;
    h += `<div class="sc-tiles">` +
      `<div class="sc-tile"><span class="sc-n">${rateText(cl.confirmed, cl.decided, cl.hit_rate_pct, data.percent_floor)}</span><span class="sc-l label">${rateWord(cl.decided, data.percent_floor)}${cl.decided ? ` · ${cl.decided} decided` : ""}</span></div>` +
      `<div class="sc-tile"><span class="sc-n">${cl.confirmed || 0}</span><span class="sc-l label">confirmed</span></div>` +
      `<div class="sc-tile"><span class="sc-n">${cl.refuted || 0}</span><span class="sc-l label">refuted</span></div>` +
      `<div class="sc-tile"><span class="sc-n">${cl.pending || 0}</span><span class="sc-l label">still open</span></div>` +
      `</div>`;
  }
  const show = mine.slice(0, 14);
  if (show.length) h += `<p class="dx-kicker label sc-sub">the calls</p>` + show.map((p) => _scCallHTML(p, momentUrl(p))).join("");
  h += `<p class="bc-datalink label"><a href="/coaching/scorecard/#all">← the whole board</a></p>`;
  read.innerHTML = h;
  read.querySelectorAll("[data-coach]").forEach((b) => b.addEventListener("click", () => selectEntry(BYKEY.scorecard, b.dataset.coach)));
  enhanceCoachNames(read);
}
// ── #3553 THE FOLLOW-THROUGH LEDGER — kept/broken with its n, and what could not
// be graded, said out loud ────────────────────────────────────────────────────
// The platform published a commitment ledger for four months and never scored a
// commitment: 503 records, 0 kept, 0 broken. A reader looking at a ledger reasonably
// concludes the commitments are being graded. Now they are — and the records that
// CANNOT be graded are labelled with their count and their reason rather than being
// filtered out of view, because hiding them would make the symptom disappear and the
// credibility problem worse.
function commitmentLedgerHTML(cm) {
  if (!cm) return ""; // API served no block (or the read failed) — invent nothing
  const life = cm.lifetime || {};
  const season = cm.season || {};
  if (!life.total) return "";
  const n = life.graded || 0;
  const ci = Array.isArray(life.follow_through_ci95) ? life.follow_through_ci95 : null;
  const rateLabel = n
    ? `kept · n=${n}${ci ? ` · 95% CI ${ci[0]}–${ci[1]}%` : ""}`
    : "kept · nothing graded yet";
  // The tally is a DATED artifact the grader publishes daily, not a per-request
  // re-derivation — so the reader is told when it was last graded rather than being
  // shown a fresh-looking recomputation of a stale corpus.
  const asOf = cm.as_of ? ` · as of ${esc(String(cm.as_of).slice(0, 10))}` : "";
  let h = `<p class="dx-kicker label sc-sub">follow-through · all time${asOf}</p>`;
  h += `<p class="dx-prose">A commitment is a concrete action a coach pushed Matthew to take. Where it maps to a measurable metric, the same deterministic evaluator that grades the calls above grades the follow-through — kept or broken, against the data of the commitment's own window. <span class="label">Self-scored on Matthew's own data, n=1.</span></p>`;
  h += `<div class="sc-tiles">` +
    `<div class="sc-tile"><span class="sc-n">${n ? `${esc(life.follow_through_pct)}%` : "—"}</span><span class="sc-l label">${esc(rateLabel)}</span></div>` +
    `<div class="sc-tile"><span class="sc-n">${esc(life.kept || 0)}</span><span class="sc-l label">kept</span></div>` +
    `<div class="sc-tile"><span class="sc-n">${esc(life.broken || 0)}</span><span class="sc-l label">broken</span></div>` +
    `<div class="sc-tile"><span class="sc-n">${esc(life.ungradeable || 0)}</span><span class="sc-l label">not gradeable</span></div>` +
    `</div>`;
  if (life.ungradeable) {
    const by = life.ungradeable_by_metric || {};
    const named = Object.keys(by).slice(0, 3).map((m) => `${esc(m)} (${esc(by[m])})`).join(", ");
    h += `<p class="dx-prose sc-note sc-obs label">${esc(life.ungradeable)} of the ${esc(life.checkable)} commitments carrying a deterministic check could not be graded: the metric each binds to had too few readings inside the commitment's own window to show a trend at all${named ? ` — ${named}` : ""}. That is an absence of evidence, not a verdict on Matthew. They stay on the record, labelled and counted here; none are dropped to flatter the rate above.</p>`;
  }
  const qualitative = Math.max(0, (life.total || 0) - (life.checkable || 0));
  const openBits = [
    life.pending ? `${life.pending} still inside their window` : "",
    life.unresolved ? `${life.unresolved} expired with no coach follow-up` : "",
    qualitative ? `${qualitative} carry no machine-checkable action — the coach owns those` : "",
  ].filter(Boolean).join(" · ");
  if (openBits) h += `<p class="sc-note label">${esc(openBits)}.</p>`;
  h += season.graded
    ? `<p class="sc-note label">Since Day 1: ${esc(season.kept || 0)} kept · ${esc(season.broken || 0)} broken (n=${esc(season.graded)}).</p>`
    : `<p class="sc-note label">Nothing has been graded yet since Day 1 — commitments grade when their own window closes.</p>`;
  return h;
}
function _scCallHTML(p, shareUrl) {
  const st = p.status || "pending";
  // #3046: an open call shows WHEN its verdict is due (the API computes it from
  // the evaluator's own domain-clamped window), not just when it was made.
  const dueBit = st === "pending" && p.due_date ? `<span class="sc-call-d label">grades ${esc(p.due_date)}</span>` : "";
  // #4701: a held call (`text: ""` + `unsourced`) prints the API's sentence, never a blank
  // quote, and offers no share card — there are no words of his to share.
  const held = p.unsourced && typeof p.unsourced.text === "string" ? p.unsourced.text.trim() : "";
  return `<div class="sc-call sc-${esc(st)}"><div class="sc-call-top"><span class="sc-call-st label">${esc(_STATUS_LABEL[st] || st)}</span>` +
    `${p.metric ? `<span class="sc-call-m label">${esc(p.metric)}</span>` : ""}` +
    `${p.date ? `<span class="sc-call-d label">${esc(p.date)}</span>` : ""}${dueBit}</div>` +
    (held ? `<p class="sc-call-claim sc-call-unsourced label" data-unsourced>${esc(held)}</p>` : `<p class="sc-call-claim" data-verbatim>${esc(p.text || "")}</p>`) +
    `${callReasonText(st, p.outcome_notes) ? `<p class="sc-call-why label">${esc(callReasonText(st, p.outcome_notes))}</p>` : ""}` + // #4220: reader words, never the raw dict
    `${shareUrl && !held ? shareMount(shareUrl, p.text || "a graded prediction") : ""}</div>`;
}
// #404: a graded call's permalink, from the moments index (built by the daily
// sweep). Key mirrors og_moments._prediction_key — plain composite, no hashing.
function _momentUrlFor(mi) {
  const map = {};
  for (const m of (mi && mi.predictions) || []) map[m.key] = m.url;
  return (p) => map[`${p.coach_id}|${p.date}|${String(p.text || "").slice(0, 60)}`];
}

// A single board-answered reader question (PG-ENG-2 static feed).
async function renderAnswer(read, id) {
  const data = await tryJSON("/board_answers/answers.json");
  const a = ((data && data.answers) || []).find((x) => String(x.id) === String(id));
  if (!a) { read.innerHTML = `<p class="dx-prose">That question isn't here yet.</p>`; return; }
  const resp = (a.responses && a.responses.length)
    ? a.responses.map((r) => `<div class="voice machine"><span class="who">${esc(r.name || r.coach || "The board")}</span><p class="what" data-verbatim>${esc(r.text)}</p></div>`).join("")
    : (a.answer ? `<div class="voice machine"><span class="who">The board</span><p class="what">${esc(a.answer)}</p></div>` : `<p class="dx-prose">An answer is on the way.</p>`);
  // #404: the answer's permalink (a static moment shell with its own share
  // card) — button appears only once the daily sweep has minted it.
  const mi = await momentsIndex();
  const momentUrl = ((mi && mi.qa) || {})[String(id)];
  read.innerHTML =
    `<p class="dx-kicker label">a reader asked${a.answered_at ? ` · ${esc(a.answered_at)}` : ""}</p>` +
    `<h2 class="dx-title">${esc(a.question)}</h2>` +
    (a.note ? `<p class="dx-prose">${esc(a.note)}</p>` : "") + resp +
    (momentUrl ? `<p class="qa-share">${shareMount(momentUrl, a.question)}</p>` : "");
  enhanceCoachNames(read);
}

// On the By-Coach / Team lists, enrich each card subtitle with the coach's live one-line read.
async function enrichCoachLive(data) {
  if (!data || data._enriched) return data;
  const dash = await tryJSON("/api/coaching-dashboard");
  const live = {};
  for (const c of (dash && dash.coaches) || []) live[c.coach_id + "_coach"] = c.position_summary;
  for (const c of data.coaches || []) c._live = live[c.persona_id] || "";
  data._enriched = true;
  return data;
}

function selectEntry(s, id, silent) {
  document.querySelectorAll(".dx-item").forEach((b) => b.classList.toggle("is-active", String(b.dataset.id) === String(id)));
  if (!silent) { try { history.replaceState({ sec: s.key, id }, "", `/coaching/${s.key}/#${id}`); } catch (e) {} }
  renderRead(s, id);
}
async function selectSection(key, preId, push = true) {
  const s = BYKEY[key]; if (!s) return;
  markActiveTab($("[data-dx-tabs]"), $("[data-dx-read]"), key);
  if (push) { try { history.pushState({ sec: key }, "", `/coaching/${key}/`); } catch (e) {} }
  document.title = `${s.label} — The Coaching — averagejoematt`;
  const listEl = $("[data-dx-list]");
  listEl.innerHTML = `<li class="dx-empty"><span class="shimmer">Loading…</span></li>`;
  let data = await secFetch(s);
  // #3517: no live enrichment pre-start — the only board read that exists before genesis
  // is the WIPED prior cycle's. Fetching it and then dropping it would still ship it in
  // the payload, so the fetch itself is gated.
  if ((s.kind === "bycoach" || s.kind === "team") && !preStart()) data = await enrichCoachLive(data);
  const entries = entriesFor(s, data);
  if (!entries.length) { listEl.innerHTML = `<li class="dx-empty">Nothing here yet — it fills as the experiment runs.</li>`; $("[data-dx-read]").innerHTML = `<p class="dx-prose">Nothing to read yet. This section fills in once the experiment is underway — the first entries land after Day 1.</p>`; return; }
  listEl.innerHTML = entries.map((e) => `<li><button class="dx-item${e.tier === "lead" ? " dx-item--lead" : ""}" data-id="${esc(e.id)}"><span class="dx-item-t">${esc(e.title)}</span>${e.tier === "lead" ? `<span class="dx-item-lead label">head coach</span>` : ""}<span class="dx-item-d label">${esc(e.date || "")}</span>${e.sub ? `<span class="dx-item-sub">${esc(String(e.sub).slice(0, 90))}</span>` : ""}</button></li>`).join("");
  listEl.querySelectorAll(".dx-item").forEach((b) => b.addEventListener("click", () => selectEntry(s, b.dataset.id)));
  const initId = preId && entries.some((e) => String(e.id) === String(preId)) ? preId : entries[0].id;
  selectEntry(s, initId, true);
}

function build() {
  const tabsEl = $("[data-dx-tabs]"); if (!tabsEl) return;
  tabsEl.innerHTML = SECTIONS.map((s) => `<button class="dx-tab" data-sec="${s.key}">${esc(s.label)}</button>`).join("");
  tabsEl.querySelectorAll(".dx-tab").forEach((b) => b.addEventListener("click", () => selectSection(b.dataset.sec)));
  wireTabList(tabsEl, (key) => selectSection(key));
  // #3048: the shell's start section ships as the #page-data JSON island (the
  // old window.__COACHING_START__ inline global stays as a fallback).
  const startRaw = pageData().start || window.__COACHING_START__;
  const start = startRaw && BYKEY[startRaw] ? startRaw : "read";
  const hashId = (location.hash || "").replace("#", "") || undefined;
  selectSection(start, hashId, false);
  renderToday(document.querySelector("[data-coach-today]"));
  wireMachineryRibbon(tabsEl);
}

// #4182: the hero kicker reads "the coaching · Day N" — the SAME PT clock as the
// genesisStamp binding (genesisCount), so the two can't disagree.
function stampKickerDay() {
  const el = document.querySelector('[data-bind="coachingDay"]');
  if (!el || preStart()) return;
  const { dayN } = genesisCount();
  if (dayN >= 1) { el.textContent = ` · Day ${dayN}`; el.hidden = false; }
}

// ── The machinery ribbon (uplevel P3) — the elite AI machinery (live tensions +
// the falsifiable track record) was one tab too deep; the landing view showed
// none of it. One quiet line above the tabs, from data already computed:
// a live disagreement when one exists, and the scorecard tally always (honest
// about "none decided yet" — the count itself is the credibility signal).
// Fail-quiet: no data → no ribbon.
async function wireMachineryRibbon(tabsEl) {
  try {
    // #949 pre-start: tensions + the record are prior-cycle artifacts until Day 1 —
    // the ribbon stays honestly absent rather than quoting a wiped board.
    if (preStart()) return;
    // #4182: where the first screen is mounted it carries both bits (the disagreements
    // and the record) itself — the ribbon would say them a second time.
    if (document.querySelector("[data-coach-today]")) return;
    const [team, preds] = await Promise.all([tryOnce("/api/coach_team"), tryOnce("/api/predictions")]);
    const bits = [];
    const tension = ((team && team.tensions) || []).find((t) => t && (t.topic || t.summary));
    if (tension) {
      bits.push(`<button type="button" class="cm-bit cm-tension" data-sec="read"><span class="cm-k label">the board disagrees</span> ${esc(tension.topic || tension.summary)} →</button>`);
    }
    const o = (preds && preds.overall) || {};
    // #3046: observational claims are on the record but not falsifiable — say the
    // falsifiable count, and say when the first verdict is actually due.
    const falsifiable = Math.max(0, (o.total || 0) - (o.observational || 0));
    // #4182 (B1 fix #4): counts in words — "33 predictions checked, 17 came true" —
    // replaces "153 falsifiable calls · 33 decided · 51.5% held up".
    if (falsifiable) {
      const tally = recordLine(o) ||
        (o.due && !o.due.due_now && o.due.earliest_due
          ? `none checked yet — the first comes due ${o.due.earliest_due}`
          : "none checked yet — each is checked once its window closes");
      const cmp = recordLine(o) ? ` — ${esc(comparisonText(preds && preds.comparison))}` : ""; // #4585: a count never rides alone
      bits.push(`<button type="button" class="cm-bit" data-sec="scorecard"><span class="cm-k label">the record</span> ${esc(tally)}${cmp} →</button>`);
    }
    if (!bits.length) return;
    const rib = document.createElement("div");
    rib.className = "cm-ribbon";
    rib.innerHTML = bits.join("");
    tabsEl.insertAdjacentElement("beforebegin", rib);
    rib.querySelectorAll("[data-sec]").forEach((b) => b.addEventListener("click", () => selectSection(b.dataset.sec)));
  } catch (e) { /* ribbon is an enhancement — never block the page */ }
}
window.addEventListener("popstate", (e) => { const sec = (e.state && e.state.sec) || (location.pathname.match(/\/coaching\/([^/]+)\//) || [])[1] || "read"; selectSection(sec, e.state && e.state.id, false); });

initTheme();
build();
stampKickerDay();
stampGenesis();  // cross-site Day-N/Week-N anchor (matches the Home hero)
