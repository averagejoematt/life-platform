/*
  cockpit.js — Door 1 behaviour (/cockpit)
  ----------------------------------------------------------------------------
  Binds the Cockpit to the live engine. No data is invented: every value comes
  from an existing endpoint, and anything absent is shown honestly or omitted.

  Endpoints (all read-only, already published):
    /api/snapshot          vitals + journey + character in one call
    /public_stats.json      the DAILY one-liner (elena_hero_line, minted each morning
                            by the daily brief) — #1115: the Today verdict speaks at
                            day altitude; the integrator's weekly call lives on the
                            Week lens of /coaching/, never here
    /api/coach_analysis?domain=<pillar>   lazy per-pillar read on disclosure
    /api/routine            the session on the sheet (shared by the three questions +
                            the levers strip — one memoized request)
    /api/nutrition_overview #4182 — yesterday's protein + the floor-hit count
    /api/coaching-dashboard #4182 — open_actions[0], "the one ask" (omitted when empty)

  #4182 (panel ruling 2(ii)/(iii), 2026-09-25): the first screen is THE THREE QUESTIONS
  (three_questions.js) — how's the week, last night, today — in plain third-person
  words. The engine's level + seven areas moved below the rings and the daily line,
  collapsed under a keyed heading; the level NAME and XP are off the reader surface.

  Two jobs (LOCKED): the glance answers "am I winning + the one thing"; a pillar
  view answers "why it's here, where it's heading, what to do". Detail opens in
  place (View Transitions) — never a navigation away.
*/

import { initTheme } from "/assets/js/theme.js";
import { sigil, instrumentMark } from "/assets/js/sigils.js";
import { portrait } from "/assets/js/portraits.js"; // §8.7 — portrait(c) || sigil(c)
import { sparkline, ring } from "/assets/js/charts.js";
import { domainIcon, icon } from "/assets/js/icons.js";
import { explainMount } from "/assets/js/explain.js"; // #403 one-tap explainer
import { momentsIndex, shareMount } from "/assets/js/share.js"; // #404 moment permalinks
import { preStart, GENESIS_ISO } from "/assets/js/coach_popover.js"; // #931 pre-start countdown · #1088 scrub-floor fallback
import { cohortAheadPercent } from "/assets/js/cohort_math.js"; // #1820 — direction-aware cohort percentile
import { BRIEF_LINE_KICKER } from "/assets/js/daily_line.js"; // #1995 — the one honest label for the morning brief's daily line
import { pausedByMode, refreshPaused } from "/assets/js/coach_asof.js";
import { coachPayloadRead, deterministicPillarRead, isDark } from "/assets/js/absence_read.js"; // #2388 — real payload fields + no trend verb on a dark source
import { mountOrientStrip } from "/assets/js/orient.js"; // #4182 — the one-line newcomer strip (replaces the PG-02 card)
import { mountMorningNoteBox } from "/assets/js/morning_note_box.js"; // #4189 — the owner-only four-word box
import { weekLine, nightLine, sessionLine, proteinLine, askLine, freshLine, nutritionPillarNote, unwrap, fmtDay } from "/assets/js/three_questions.js"; // #4182 — the first screen

const API = "/api";

// Pillar → domain grouping (LOCKED, Constitution §6). Consistency is the band.
const BODY = ["movement", "nutrition", "sleep", "metabolic"];
const MIND = ["mind", "relationships"];
const PILLAR_LABEL = {
  movement: "Movement", nutrition: "Nutrition", sleep: "Sleep",
  metabolic: "Metabolic", mind: "Mind", relationships: "Relationships",
  consistency: "Consistency",
};

const $ = (sel, root = document) => root.querySelector(sel);
const bind = (name, root = document) => root.querySelector(`[data-bind="${name}"]`);
const rows = (name) => document.querySelector(`[data-rows="${name}"]`);

const state = { scope: "today", pillars: {}, coachCache: {}, nutrition: null, timeTravel: false };

/* ── fetch helpers ───────────────────────────────────────────────────────── */
/* #2673: tag TRANSPORT failures so the empty state can tell "nothing has been
   computed yet" apart from "the request failed". Both used to land in the same
   catch and render the same sentence — laundering an outage into a computed-zero
   state, which ADR-104 forbids and which the sibling doors already get right. */
async function getJSON(path) {
  let res;
  try {
    res = await fetch(path, { headers: { accept: "application/json" } });
  } catch (e) {
    // Network-level failure (offline, DNS, CORS, aborted) — never a "no data yet".
    const err = new Error(`${path} → network`);
    err.transport = true;
    throw err;
  }
  if (!res.ok) {
    const err = new Error(`${path} → ${res.status}`);
    err.transport = true;
    throw err;
  }
  return res.json();
}

/* ── trend helpers ───────────────────────────────────────────────────────── */
function trendOf(delta) {
  if (delta == null) return "flat";
  if (delta > 0.05) return "up";
  if (delta < -0.05) return "down";
  return "flat";
}
const MARK = { up: "▲", down: "▼", flat: "›" };

/* ── render: the hub + honesty + dialogue ────────────────────────────────── */
function renderHub(character) {
  const lvl = Math.round(character.level ?? 1);
  bind("level").textContent = lvl;
  // #4182 (ruling 2(iii)): the level NAME ("Foundation") is off the reader surface —
  // the number stays, keyed in plain words; the name lives on /method/character/.
  const ed = bind("engine-date");
  if (ed) ed.textContent = character.as_of_date ? `Scored for ${fmtDay(character.as_of_date)}.` : "";

  // Spine carries the day index of the experiment.
  if (character.as_of_date && character.started_date) {
    const d0 = Date.parse(character.started_date);
    const d1 = Date.parse(character.as_of_date);
    if (!Number.isNaN(d0) && !Number.isNaN(d1)) {
      const day = Math.max(0, Math.round((d1 - d0) / 86400000));
      bind("day").textContent = String(day).padStart(3, "0");
    }
  }

  // composite_delta_1d is record-over-record (the morning sheet vs the prior
  // morning sheet), so the honest period label is "since yesterday morning",
  // not the ambiguous "today".
  const delta = character.composite_delta_1d;
  const mv = bind("movement");
  if (delta != null) {
    const dir = trendOf(delta);
    mv.dataset.dir = dir;
    mv.textContent = `${MARK[dir]} ${delta > 0 ? "+" : ""}${delta} since yesterday morning`;
    mv.hidden = false;
  }

  // Honesty: a down/flat composite is shown plainly, never hidden, never red.
  const honest = bind("honest");
  if (delta != null && delta < 0) {
    honest.textContent = `▼ ${delta} ${state.scope === "week" ? "this week" : "since yesterday morning"} — logged honestly, not hidden.`;
    honest.hidden = false;
  } else {
    honest.hidden = true;
  }
}

/* ── #1106: the hero instrument strip ─────────────────────────────────────────
   The first screen reads as a cockpit: four small instruments composed from the
   EXISTING ring() primitive (charts.js) with the instrument mark (sigils.js
   §8.5) as the strip's one marginal device — no new iconography. Everything is
   a re-read of the /api/snapshot payload the page already fetched; no extra
   endpoint. Earned glow (DESIGN_SYSTEM_V5 §7/§8): ember ONLY on the thresholds
   the vitals page already established (evidence_vitals._vitalsComponents —
   recovery ≥67%, sleep ≥7h) or a green stored-readiness band; consistency is
   the neutral discipline band, so it never glows. alert stays the same reserved
   run-down state as /data/vitals/ (recovery <34, sleep <5.5) — a state, never a
   direction. An absent reading renders an honest "—" at fill 0 (muted), so the
   Day-1 / pre-start strip reads as staged instruments, never broken (#1133:
   a null is honest, not an error). Present-tense only — hidden in time travel. */
function renderHeroInstruments({ character = null, readiness = null, vitals = null, pre = null } = {}) {
  const strip = bind("hero-instruments");
  if (!strip) return;
  // null/undefined/"" are ABSENT (→ "—"), never coerced to 0 — Number(null) is 0,
  // and a fabricated "0% · alert" on a no-reading morning is exactly the
  // unearned red state this strip must never show.
  const num = (x) => (x == null || x === "" ? null : Number.isFinite(Number(x)) ? Number(x) : null);
  const rec = num(vitals && vitals.recovery_pct);
  const slp = num(vitals && vitals.sleep_hours);
  const rdy = num(readiness && readiness.score);
  const band = String((readiness && readiness.band) || "").toLowerCase();
  const con = num(state.pillars.consistency && state.pillars.consistency.raw_score);
  // Thin-baseline treatment (<14 days in), mirroring the vitals page's forming-
  // baseline rings — a fresh cycle shows its state without overclaiming.
  let thin = true;
  if (character && character.as_of_date && character.started_date) {
    const d = Math.round((Date.parse(character.as_of_date) - Date.parse(character.started_date)) / 864e5);
    if (Number.isFinite(d)) thin = d < 14;
  }
  const comps = [
    { value: rec != null ? Math.round(rec) + "%" : "—", label: "recovery", fill: rec != null ? rec / 100 : 0,
      tone: rec == null ? "muted" : rec >= 67 ? "ember" : rec >= 34 ? "muted" : "alert" },
    { value: slp != null ? (Math.round(slp * 10) / 10).toFixed(1) : "—", sub: slp != null ? "h" : "", label: "sleep",
      fill: slp != null ? Math.min(1, slp / 8) : 0,
      tone: slp == null ? "muted" : slp >= 7 ? "ember" : slp >= 5.5 ? "muted" : "alert" },
    // The stored readiness band's own rule is "worded, never red" — so its ring
    // is ember on green, muted otherwise (a red band is worded below, not glowed).
    // #4182 (Tyrell's amendment): while readiness is NOT SERVED the ring is omitted,
    // not drawn blank — absence is absence (ADR-104), not a dash in a ring. Pre-start
    // keeps the staged "—" so the Day-1 strip still reads as instruments waiting.
    ...(rdy != null || pre ? [{ value: rdy != null ? String(Math.round(rdy)) : "—", label: "readiness",
      fill: rdy != null ? Math.max(0, Math.min(1, rdy / 100)) : 0,
      tone: rdy != null && band === "green" ? "ember" : "muted" }] : []),
    { value: con != null ? String(Math.round(con)) : "—", label: "consistency",
      fill: con != null ? Math.max(0, Math.min(1, con / 100)) : 0, tone: "muted" },
  ];
  const note = pre
    ? "staged — the instruments light with Day 1's data"
    : comps.every((c) => c.value === "—") ? "instruments on — today's readings land through the morning" : "";
  strip.innerHTML =
    `<span class="hi-mark" aria-hidden="true">${instrumentMark({ cls: "hi-imark" })}</span>` +
    `<div class="hi-rings">${comps.map((c) => ring({ value: c.value, sub: c.sub || "", label: c.label, fill: c.fill, tone: c.tone, thin })).join("")}</div>` +
    (note ? `<p class="hi-note label">${escapeHTML(note)}</p>` : "");
  strip.hidden = false;
}

// True for missing/sentinel/error values so they never render raw to a visitor
// (e.g. "[AI_UNAVAILABLE]", "", "N/A", any "[...]" placeholder).
function isBad(v) {
  if (v == null) return true;
  const s = String(v).trim();
  return s === "" || s.toUpperCase() === "N/A" || /^\[.*\]$/.test(s);
}

/* ── #591 presence helpers — honest marks + timestamps, no fake liveness ──── */

// A speaker's mark: a signed portrait when one exists, else the deterministic
// sigil (never null). Accepts {coach_id|persona_id|name}.
function coachMark(c, size = 22) {
  return portrait(c, { title: "", cls: "ck-mark", size }) || sigil(c, { title: "", cls: "ck-mark" });
}

const PT = "America/Los_Angeles";
const _dayPT = (d) => d.toLocaleDateString("en-CA", { timeZone: PT }); // YYYY-MM-DD

// The real authoring time, in Pacific (the site's tz). "this morning/afternoon/
// evening" ONLY when written today (PT); otherwise the date. Never a live cue.
function writtenStamp(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  const time = d.toLocaleTimeString("en-US", { timeZone: PT, hour: "numeric", minute: "2-digit" });
  if (_dayPT(d) === _dayPT(new Date())) {
    const h = +d.toLocaleString("en-US", { timeZone: PT, hour: "numeric", hour12: false });
    const part = h < 12 ? "this morning" : h < 18 ? "this afternoon" : "this evening";
    return `written ${time} ${part}`;
  }
  return `written ${d.toLocaleDateString("en-US", { timeZone: PT, month: "short", day: "numeric" })}`;
}

// #802 (R22-CONTENT-03): honest "as of / refresh paused" disclosure for a
// pillar's coach read. budget_guard (ADR-063/125) can pause a coach's
// narrative regeneration at tier >= 2 — when it does, a served read can be a
// HELD read from before the pause, not today's, and the cockpit must say so.
function pillarAsOf(iso, paused, byMode) {
  const d = iso ? new Date(iso) : null;
  const valid = d && !isNaN(d.getTime());
  const date = valid ? d.toLocaleDateString("en-US", { timeZone: PT, month: "short", day: "numeric" }) : "";
  if (paused) return date ? `as of ${date} — ${refreshPaused(byMode)}` : refreshPaused(byMode);
  if (valid && (Date.now() - d.getTime()) / 36e5 > 48) return `as of ${date} — next refresh pending`;
  return "";
}

// Honest "held since {date}" — stance data is weekly (ADR-104/105), so this is a
// real date + a coarse "~N weeks", NEVER a fabricated day count.
function heldSince(iso) {
  if (!iso) return "";
  const d = new Date(String(iso).length <= 10 ? `${iso}T12:00:00-07:00` : iso);
  if (isNaN(d.getTime())) return "";
  const date = d.toLocaleDateString("en-US", { timeZone: PT, month: "short", day: "numeric" });
  const weeks = Math.floor((Date.now() - d.getTime()) / (7 * 864e5));
  return weeks >= 1 ? `held since ${date} · ~${weeks} wk${weeks > 1 ? "s" : ""}` : `held since ${date}`;
}

function renderVerdict(stats) {
  // #1115 — the Today verdict is the DAILY one-liner (public_stats.json
  // elena_hero_line, minted each morning by the daily brief), NOT the
  // integrator's weekly priority: each timeframe speaks at its own altitude,
  // and the same sentence never appears under two different labels. The weekly
  // call lives on the Week lens of /coaching/. Presentation unchanged from
  // uplevel P3: staged ≤3 beats (CSS gated on html.mo — reduced-motion reads
  // it all at once).
  const v = bind("verdict");
  const text = stats && stats.elena_hero_line;
  if (isBad(text)) {
    // #1995 — a "today"-possessive name here would re-anchor the brief to the
    // render-day; the line is the brief's read of the DATA day. Same
    // anchor-neutral name as the kicker ("the daily line").
    v.innerHTML = `<span class="mark">&rsaquo;</span> The daily line isn't in yet — it posts with the morning brief.`;
    return;
  }
  // Decimal-safe sentence split: the old /[^.!?]+[.!?]+/ regex treated the "." in
  // "7.3 lb/week" as a sentence boundary and rendered "3 lb/week" as its own beat
  // (truth audit 2026-07-10). Split only on terminal punctuation FOLLOWED BY
  // whitespace, so numbers pass through intact.
  const sentences = String(text).split(/(?<=[.!?])\s+/).filter(Boolean);
  if (!sentences.length) sentences.push(String(text));
  const beats = [];
  const per = Math.ceil(sentences.length / Math.min(3, sentences.length));
  for (let i = 0; i < sentences.length; i += per) beats.push(sentences.slice(i, i + per).join("").trim());
  // #591: the read is time-stamped — the honest hour the brief was written.
  // #1115: attributed to "the morning brief", not a named coach persona — the
  // TL;DR is written by the brief's intelligence engine, and a persona byline
  // it didn't earn would be a fabricated attribution (ADR-104).
  const stamp = writtenStamp(stats && stats._meta && stats._meta.generated_at);
  // #1251: the daily line is the morning brief's read of YESTERDAY's data (it's
  // minted before today has any). That scope was only ever explained by the
  // dismiss-once intro card — stamp it PERMANENTLY in the attribution so it can't
  // read as conflicting with the last-night panel's own-scope numbers directly below.
  // #1995 — the label text itself now lives in daily_line.js (BRIEF_LINE_KICKER),
  // shared by all three consumers so no surface can drift back to a render-day
  // "today" kicker.
  const who = `<p class="vd-who label">${BRIEF_LINE_KICKER}${stamp ? ` · <span class="vd-stamp">${escapeHTML(stamp)}</span>` : ""}</p>`;
  v.innerHTML = who + beats.map((b, i) =>
    `<span class="vd-beat" style="--vd-delay:${(i * 0.45).toFixed(2)}s">${i === 0 ? `<span class="mark">&rsaquo;</span> ` : ""}${escapeHTML(b)}</span>`
  ).join(" ");
}

/* ── #591: the board, made present — the argument underneath the verdict + where
   each coach stands. Both fed by /api/coach_team; both self-hide until real data
   exists. The threaded renderer handles 1..n turns, so it's ready for #540 to grow
   the exchange without a rewrite. ─────────────────────────────────────────────── */
const _TURN_ROLE = { position: "opens", reply: "replies", rejoinder: "counters" };

function renderThread(team) {
  const wrap = bind("thread");
  if (!wrap) return;
  const d = team && team.dispute;
  const turns = d && Array.isArray(d.turns) ? d.turns.filter((t) => t && t.line) : [];
  if (!turns.length) { wrap.hidden = true; wrap.innerHTML = ""; return; }
  const when = d.created_at ? ` · <span class="thread-when">${escapeHTML(writtenStamp(d.created_at))}</span>` : "";
  const head =
    `<p class="thread-cap label"><span class="mark">&rsaquo;</span> the argument underneath` +
    `${d.topic ? ` — ${escapeHTML(d.topic)}` : ""}${when}</p>`;
  const body = turns
    .map((t, i) => {
      const role = _TURN_ROLE[t.kind] || "";
      return (
        `<div class="turn turn-${escapeHTML(t.kind || "position")}" style="--vd-delay:${(i * 0.4).toFixed(2)}s">` +
        `<span class="turn-mark" aria-hidden="true">${coachMark({ coach_id: t.speaker, name: t.name }, 20)}</span>` +
        `<div class="turn-body"><p class="turn-who label">${escapeHTML(t.name || "")}` +
        `${role ? ` <span class="turn-role">${role}</span>` : ""}</p>` +
        `<p class="turn-line">${escapeHTML(t.line)}</p></div></div>`
      );
    })
    .join("");
  wrap.innerHTML = head + body;
  wrap.hidden = false;
}

function renderStances(team) {
  const wrap = bind("stances");
  if (!wrap) return;
  const huddle = team && Array.isArray(team.huddle) ? team.huddle : [];
  const chips = huddle
    .filter((h) => h && h.headline)
    .map((h) => {
      const held = heldSince(h.held_since);
      return (
        `<li class="stance-chip">` +
        `<span class="sc-mark" aria-hidden="true">${coachMark({ coach_id: h.persona_id, name: h.name }, 16)}</span>` +
        `<span class="sc-name label">${escapeHTML(h.name || "")}</span>` +
        `<span class="sc-stage">${escapeHTML(h.headline)}</span>` +
        `${held ? `<span class="sc-held label">${escapeHTML(held)}</span>` : ""}</li>`
      );
    })
    .join("");
  if (!chips) { wrap.hidden = true; wrap.innerHTML = ""; return; }
  wrap.innerHTML = `<p class="stance-cap label">where the team stands</p><ul class="stance-list">${chips}</ul>`;
  wrap.hidden = false;
}

async function renderBoard() {
  try {
    const team = await getJSON(`${API}/coach_team`);
    renderThread(team);
    renderStances(team);
  } catch (e) {
    /* both self-hide — the cockpit never blanks on a missing board */
  }
}

/* ── render: the two domains + consistency band ──────────────────────────── */
function rollup(keys) {
  // #747: a not-yet-instrumented pillar's placeholder neutral score must not
  // quietly drag the domain composite toward 50 — exclude it from the average,
  // the same way an absent reading is already excluded (typeof n === "number").
  const vals = keys
    .filter((k) => !state.pillars[k]?.not_instrumented)
    .map((k) => state.pillars[k]?.raw_score)
    .filter((n) => typeof n === "number");
  if (!vals.length) return null;
  return Math.round(vals.reduce((a, b) => a + b, 0) / vals.length);
}

function pillarRow(key) {
  const p = state.pillars[key];
  // #747: a pillar with no data source feeding it renders a labeled state
  // instead of the engine's placeholder neutral score — data-driven off the
  // engine's own flag (state.pillars[key].not_instrumented), not hardcoded
  // per pillar name, so this clears itself the day real data starts flowing.
  const notInstrumented = !!p?.not_instrumented;
  const score = Math.round(p?.raw_score ?? 0);
  // score_delta is the day-over-day move (vs yesterday's sheet); prefer it for the
  // glance arrow so the trend means the same thing the detail spells out.
  const dir = notInstrumented ? "flat" : trendOf(p?.score_delta ?? p?.xp_delta);
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = `row ${dir === "up" ? "up" : dir === "down" ? "dn" : ""}${notInstrumented ? " not-instrumented" : ""}`;
  btn.dataset.pillar = key;
  btn.setAttribute("aria-expanded", "false");
  btn.innerHTML = notInstrumented
    ? `<span class="lab">${domainIcon(key, { cls: "dom-ico" })}${PILLAR_LABEL[key] || key}</span>` +
      `<span class="track track-none" aria-hidden="true"></span>` +
      `<span class="val label" title="not yet instrumented">n/a</span>` +
      `<span class="tr"></span>` +
      `<span class="chev" aria-hidden="true">›</span>`
    : `<span class="lab">${domainIcon(key, { cls: "dom-ico" })}${PILLAR_LABEL[key] || key}</span>` +
      `<span class="track"><i style="width:${Math.min(100, score)}%"></i></span>` +
      `<span class="val num">${score}</span>` +
      `<span class="tr">${MARK[dir]}</span>` +
      `<span class="chev" aria-hidden="true">›</span>`;
  btn.addEventListener("click", () => togglePillar(btn, key));
  return btn;
}

function renderDomains() {
  const bodyRoll = rollup(BODY), mindRoll = rollup(MIND);
  if (bodyRoll != null) bind("roll-body").textContent = bodyRoll;
  if (mindRoll != null) bind("roll-mind").textContent = mindRoll;

  const bodyRows = rows("body"), mindRows = rows("mind");
  bodyRows.replaceChildren(...BODY.filter((k) => state.pillars[k]).map(pillarRow));
  mindRows.replaceChildren(...MIND.filter((k) => state.pillars[k]).map(pillarRow));
  renderPillarNotes();

  const c = state.pillars.consistency;
  if (c) {
    // #3522: the pillar ROWS above already refuse to print an unmeasured score (#747),
    // but this band printed `raw_score ?? 0` unconditionally — so on a fresh cycle
    // "WHERE YOU STAND" still showed a consistency of 0 with an empty bar, which reads
    // as "measured, and it is zero". Same held vocabulary as the rows: no bar, "n/a".
    const notInstrumented = !!c.not_instrumented;
    const score = Math.round(c.raw_score ?? 0);
    bind("consistency-fill").style.width = notInstrumented ? "0%" : `${Math.min(100, score)}%`;
    bind("consistency-val").textContent = notInstrumented ? "n/a" : String(score);
    const cv = bind("consistency-val");
    if (cv) {
      cv.classList.toggle("label", notInstrumented);
      cv.classList.toggle("num", !notInstrumented);
      if (notInstrumented) cv.title = "not yet instrumented";
      else cv.removeAttribute("title");
    }
  }
}

/* #4182 (ruling 2(iii)): where the engine marks a pillar absent / near-zero and the page
   ALREADY holds a served same-day count that says otherwise, print both side by side —
   today that is the nutrition pillar vs /api/nutrition_overview.days_logged. Present-
   tense only (the count is today's, so it is never set beside a time-travelled sheet). */
function renderPillarNotes() {
  document.querySelectorAll(".pillar-note").forEach((n) => n.remove());
  if (state.timeTravel) return;
  const row = document.querySelector('.row[data-pillar="nutrition"]');
  const text = nutritionPillarNote(state.pillars.nutrition, state.nutrition);
  if (!row || !text) return;
  const note = document.createElement("p");
  note.className = "pillar-note label";
  note.textContent = text;
  // After an open disclosure, never between the row and it (collapse() reads the
  // row's next sibling as its detail).
  const next = row.nextElementSibling;
  (next && next.classList.contains("pillar-detail") ? next : row).insertAdjacentElement("afterend", note);
}

/* ── Band: last night → today (readiness from raw vitals) ──────────────────────
   Recovery / sleep / HRV / resting-HR are wake-date-keyed: they describe last
   night and set today up. Raw readings come straight from snapshot.vitals — no
   extra fetch. Present-tense (hidden in time-travel, where no raw vitals exist
   for a past sheet); honest when a reading is absent (the row is just omitted). */
function fmtNight(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
  if (!m) return "";
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${MON[+m[2] - 1]} ${+m[3]}`;
}

// RQA-04 — the STORED readiness score + component breakdown (computed by daily-metrics-compute,
// surfaced via snapshot.readiness), not a band re-derived from raw vitals. Band worded, never red.
const RD_BAND = { green: ["primed", "rd-band-high"], yellow: ["moderate", "rd-band-mid"], red: ["go easy", "rd-band-low"] };
function renderReadinessScore(readiness) {
  const wrap = $("[data-bind=readiness-score-wrap]"), comp = $("[data-bind=readiness-components]");
  const confEl = $("[data-bind=readiness-confidence]");
  if (!wrap || !comp) return;
  if (!readiness || readiness.score == null) {
    wrap.hidden = true; comp.innerHTML = "";
    if (confEl) { confEl.hidden = true; confEl.textContent = ""; }
    return;
  }
  const [word, cls] = RD_BAND[String(readiness.band || "").toLowerCase()] || ["", ""];
  bind("readiness-score").textContent = Math.round(readiness.score);
  const bandEl = $("[data-bind=readiness-band]");
  bandEl.textContent = word; bandEl.className = "rd-score-band label " + cls;
  // #492/M-4: these are now the score's ACTUAL inputs (recovery / sleep / HRV
  // trend / training balance, stored by daily-metrics-compute), not the
  // day-grade set. A 0 here is a real reading (e.g. deep fatigue), so zero
  // rows stay de-emphasized but the caption no longer blames a "quiet day".
  const comps = readiness.components || [];
  comp.innerHTML = comps.map((c) => {
    const pct = Math.max(0, Math.min(100, Number(c.score) || 0));
    return `<li class="rd-comp-row${pct === 0 ? " rd-comp-zero" : ""}"><span class="label">${escapeHTML(c.label)}</span>` +
      `<span class="rd-comp-track"><span class="rd-comp-fill" style="width:${pct}%"></span></span>` +
      `<span class="rd-comp-v num">${Math.round(pct)}</span></li>`;
  }).join("") + (comps.some((c) => !Number(c.score))
    ? `<li class="rd-comp-note label">a 0 is a real reading — counted, not hidden.</li>`
    : "");
  wrap.hidden = false;
  // DIL-049 D4 (score-transparency, cheap half) — #3049's input_manifest rides
  // along on computed_metrics; `note` is only ever non-empty when the compute run
  // that produced THIS score was built on stale/missing/unverified input, so this
  // stays silent on a fully-qualified morning and only speaks up when the score
  // is less certain than it looks.
  const note = readiness.input_manifest && readiness.input_manifest.note;
  if (confEl) {
    if (note) { confEl.textContent = note; confEl.hidden = false; }
    else { confEl.textContent = ""; confEl.hidden = true; }
  }
}
function renderReadiness(vitals) {
  const sec = $("[data-readiness]");
  if (!sec) return;
  // Keep the section if the stored readiness score is showing, even with no raw vitals.
  const scoreShown = () => { const w = $("[data-bind=readiness-score-wrap]"); return w && !w.hidden; };
  const rows = $("[data-bind=readinessrows]");
  if (!vitals) { if (rows) rows.innerHTML = ""; sec.hidden = !scoreShown(); return; }

  const night = fmtNight(vitals.night_of);
  bind("readiness-night").textContent = night ? ` · the night of ${night}` : "";

  const defs = [
    { key: "recovery_pct", label: "recovery", unit: "%", status: vitals.recovery_status },
    { key: "sleep_hours", label: "sleep", unit: "h" },
    { key: "hrv_ms", label: "HRV", unit: "ms" },
    { key: "rhr_bpm", label: "resting HR", unit: "bpm" },
  ];
  const html = defs
    .filter((d) => vitals[d.key] != null)
    .map((d) => {
      const cls = d.status ? ` is-${escapeHTML(String(d.status))}` : "";
      return `<li class="rd-row${cls}"><span class="label">${d.label}</span>` +
        `<span class="rd-val num">${escapeHTML(String(vitals[d.key]))}<small> ${d.unit}</small></span></li>`;
    })
    .join("");
  if (!html) { bind("readinessrows").innerHTML = ""; sec.hidden = !scoreShown(); return; }
  bind("readinessrows").innerHTML = html;
  sec.hidden = false;
}

/* ── in-place pillar disclosure (View Transitions) ───────────────────────── */
function withTransition(fn) {
  if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    document.startViewTransition(fn);
  } else {
    fn();
  }
}

async function togglePillar(btn, key) {
  const open = btn.getAttribute("aria-expanded") === "true";
  // Lateral focus model: only one pillar open at a time.
  document.querySelectorAll('.row[aria-expanded="true"]').forEach((r) => {
    if (r !== btn) collapse(r);
  });
  if (open) { withTransition(() => collapse(btn)); return; }

  btn.setAttribute("aria-expanded", "true");
  const detail = document.createElement("div");
  detail.className = "pillar-detail";
  detail.setAttribute("aria-live", "polite");

  const pNow = state.pillars[key] || {};
  // #747: nothing to fetch from the coach for a pillar with no data — the
  // engine's own note is the honest read, so skip the lazy /api/coach_analysis
  // call entirely rather than asking a coach to comment on a placeholder score.
  if (pNow.not_instrumented) {
    detail.innerHTML =
      `<p class="pd-read">${escapeHTML(pNow.not_instrumented_note || "Not yet instrumented — no data source feeds this pillar yet.")}</p>` +
      `<p class="pd-meta"><span class="pd-conf">not yet instrumented</span></p>`;
    withTransition(() => btn.after(detail));
    return;
  }

  detail.innerHTML = `<p class="pd-read"><span class="pd-who">loading ${PILLAR_LABEL[key]}…</span></p>`;
  withTransition(() => btn.after(detail));

  const read = await loadPillarRead(key);
  const p = state.pillars[key] || {};
  const sd = p.score_delta;
  // Day-over-day move, with the period made explicit so the arrow isn't ambiguous.
  const sdTxt = (typeof sd === "number" && sd !== 0)
    ? ` · ${sd > 0 ? "▲ +" : "▼ −"}${Math.abs(sd)} since yesterday`
    : "";
  detail.innerHTML =
    `<p class="pd-read">${read.text}</p>` +
    (read.action ? `<p class="pd-action">→ ${escapeHTML(read.action)}</p>` : "") +
    `<p class="pd-meta">` +
      `<span class="pd-conf">score ${Math.round(p.raw_score ?? 0)}${sdTxt}</span>` +
      `<span class="pd-conf">${read.confidence}</span>` +
      (read.asOf ? `<span class="pd-conf">${escapeHTML(read.asOf)}</span>` : "") +
    `</p>`;
}

function collapse(btn) {
  btn.setAttribute("aria-expanded", "false");
  const d = btn.nextElementSibling;
  if (d && d.classList.contains("pillar-detail")) d.remove();
}

// Lazy per-pillar read from the coach intelligence; honest correlative framing.
async function loadPillarRead(key) {
  if (state.coachCache[key]) return state.coachCache[key];
  let text = "", action = "", confidence = "", asOf = "";
  try {
    const data = await getJSON(`${API}/coach_analysis?domain=${encodeURIComponent(key)}`);
    // #2388: `data.analysis` is a STRING at the top level of this payload. The old read
    // (`const a = data.analysis || …; a.summary || a.analysis || a.read`) asked a string
    // for object attributes — all undefined — so the served coach read was discarded and
    // the deterministic fallback fired on every pillar that had one. coachPayloadRead
    // reads the real fields (analysis / key_recommendation / confidence_language).
    const r = coachPayloadRead(data);
    text = r.text;
    action = r.action;
    confidence = r.confidence;
    // #802: disclose only when it's noteworthy — the budget guard paused this
    // coach's regeneration, or the served read is >48h old (see pillarAsOf()).
    asOf = pillarAsOf(data.generated_at, !!data.regeneration_paused, pausedByMode(data));
  } catch (e) { /* fall through to the deterministic read */ }

  const pFall = state.pillars[key] || {};
  // #2388: a pillar whose own source is dark never renders a trend claim — not from the
  // fallback ("Nutrition is at 1 and slipping" over a cycle with zero food logs), and not
  // from a held coach read written before the source went quiet.
  if (!text || isDark(pFall)) {
    text = deterministicPillarRead(PILLAR_LABEL[key], pFall);
    if (isDark(pFall)) { action = ""; confidence = "no data logged"; }
    asOf = "";  // the deterministic fallback has no coach generation to date-stamp
  }
  const out = { text: escapeHTML(text).replace(/^&gt;\s*/, ""), action, confidence: confidence || "correlative", asOf };
  state.coachCache[key] = out;
  return out;
}

/* ── board one-liner (the interpretation layer, made glanceable) ─────────── */
// renderBoardline — REMOVED (#1115). It quoted the integrator's weekly
// cross-domain notes into the daily slice — the same weekly narrative the
// verdict was reusing, at the wrong altitude. The weekly material renders on
// the Week lens of /coaching/ ("domain by domain"); the cockpit's daily slice
// carries only daily artifacts. The [data-bind="boardline"] element stays in
// the shell (hidden) so scope-switch code that hides it keeps a target.

/* ── Predict the week (PG-ENG-1) ─────────────────────────────────────────────
   A reader bets which way a leading SIGNAL moves this week — not the outcome.
   Honest small-n: the reader % only appears past a threshold, rounds to 5% while
   thin, and a wrong call is never red. No streaks, no nags. Hides itself when
   there's no active weekly challenge with predict_metrics. */
const PREDICT_DIRS = [
  { key: "up", glyph: "▲", label: "up" },
  { key: "flat", glyph: "›", label: "hold" },
  { key: "down", glyph: "▼", label: "down" },
];
function _predictKey(week, metric) { return `ajm-predict-${week}-${metric}`; }
function _predictPrior(week, metric) { try { return localStorage.getItem(_predictKey(week, metric)); } catch (e) { return null; } }
function _dirChip(key) { const d = PREDICT_DIRS.find((x) => x.key === key); return d ? `<span class="predict-pick">${d.glyph} ${d.label}</span>` : escapeHTML(String(key)); }
function _pctOf(n, total, round5) { const p = total ? (100 * n) / total : 0; return round5 ? Math.round(p / 5) * 5 : Math.round(p); }

async function renderPredict() {
  const sec = $("[data-predict]");
  if (!sec) return;
  let d;
  try { d = await getJSON(`${API}/predict_week`); } catch (e) { d = null; }
  // #2622 — an absent subject is a STATEMENT, not a blank. The API names the state
  // and supplies the prose; a surface that renders nothing reads exactly like a
  // broken one, which is how this stayed dark for a whole cycle. Only a FAILED
  // fetch still hides (a 500 is not a statement we can honestly make).
  if (!d) { sec.hidden = true; return; }
  const foot = sec.querySelector(".predict-foot");
  if (!d.active || !d.metrics || !Object.keys(d.metrics).length) {
    bind("predict-body").innerHTML = `<p class="predict-none label">${escapeHTML(d.note || "No prediction subject this week.")}</p>`;
    if (foot) foot.hidden = true;
    sec.hidden = false;
    return;
  }
  if (foot) foot.hidden = false;
  const week = d.week_id;
  const result = d.result || null;
  const body = bind("predict-body");
  body.innerHTML = "";
  for (const [metric, label] of Object.entries(d.metrics)) {
    const tallies = (d.tallies && d.tallies[metric]) || { up: 0, down: 0, flat: 0 };
    const item = document.createElement("div");
    item.className = "predict-item";
    _renderPredictItem(item, week, metric, label, tallies, result, _predictPrior(week, metric));
    body.appendChild(item);
  }
  sec.hidden = false;
}

function _predictTallyLine(tallies) {
  const total = (tallies.up || 0) + (tallies.down || 0) + (tallies.flat || 0);
  if (total < 8) return `<span class="predict-n label">early · ${total} ${total === 1 ? "vote" : "votes"}</span>`;
  const round5 = total < 20;
  return `<span class="predict-tally label">` +
    PREDICT_DIRS.map((dir) => `<span class="pt-seg pt-${dir.key}">${dir.glyph} ${_pctOf(tallies[dir.key] || 0, total, round5)}%</span>`).join(" · ") +
    `</span>`;
}

function _renderPredictItem(item, week, metric, label, tallies, result, prior) {
  // Week closed — the honest reveal (never red for a wrong call).
  if (result && result.metric === metric && result.direction) {
    const actual = PREDICT_DIRS.find((x) => x.key === result.direction);
    const youRight = prior && prior === result.direction;
    item.innerHTML =
      `<p class="predict-q">${escapeHTML(label)}</p>` +
      `<p class="predict-reveal">readers said ${_predictTallyLine(tallies)}` +
      (prior ? ` · you said ${_dirChip(prior)}${youRight ? ' <span class="predict-hit">✓</span>' : ""}` : "") +
      ` · <span class="predict-actual">actual: ${actual ? actual.glyph + " " + actual.label : escapeHTML(String(result.direction))}</span></p>`;
    return;
  }
  // Already predicted this week — your pick + the reader read.
  if (prior) {
    item.innerHTML =
      `<p class="predict-q">${escapeHTML(label)}</p>` +
      `<p class="predict-state">you said ${_dirChip(prior)} · ${_predictTallyLine(tallies)}</p>`;
    return;
  }
  // Not yet — the vote row.
  item.innerHTML =
    `<p class="predict-q">Will <strong>${escapeHTML(label)}</strong> go up, hold, or down this week?</p>` +
    `<div class="predict-vote" role="group" aria-label="Your prediction">` +
    PREDICT_DIRS.map((dir) => `<button class="predict-btn" type="button" data-choice="${dir.key}"><span class="pb-g" aria-hidden="true">${dir.glyph}</span><span>${dir.label}</span></button>`).join("") +
    `</div><p class="predict-tallyrow">${_predictTallyLine(tallies)}</p>`;
  item.querySelectorAll(".predict-btn").forEach((b) => b.addEventListener("click", () => _castPredict(item, week, metric, label, b.dataset.choice)));
}

async function _castPredict(item, week, metric, label, choice) {
  item.querySelectorAll(".predict-btn").forEach((b) => (b.disabled = true));
  try {
    const res = await fetch(`${API}/predict_week`, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify({ week_id: week, metric, choice }),
    });
    if (res.ok) {
      try { localStorage.setItem(_predictKey(week, metric), choice); } catch (e) {}
      const data = await res.json().catch(() => ({}));
      _renderPredictItem(item, week, metric, label, (data && data.tallies) || {}, null, choice);
    } else if (res.status === 429) {
      // Already counted (other tab / cleared storage) — honor it, show the voted state.
      try { localStorage.setItem(_predictKey(week, metric), choice); } catch (e) {}
      _renderPredictItem(item, week, metric, label, {}, null, choice);
    } else {
      item.querySelectorAll(".predict-btn").forEach((b) => (b.disabled = false));
    }
  } catch (e) {
    item.querySelectorAll(".predict-btn").forEach((b) => (b.disabled = false));
  }
}

/* ── The Cohort Strip (#1394, epic #1366): where do I sit this week? ──────────
   A weekly ANONYMOUS distribution of participant-reported single numbers with
   Matthew's dot marked. One-tap submit (a bounded slider — a single number, never
   free text). Hidden entirely below n≥5 (k-anonymity), with a dignified waiting
   state — never a fabricated chart. Self-hides when no cohort week is active. */
function _cohortKey(week) { return `ajm-cohort-${week}`; }
function _cohortDone(week) { try { return localStorage.getItem(_cohortKey(week)) === "1"; } catch (e) { return false; } }
function _num(v, digits = 1) { return Number(v).toFixed(digits).replace(/\.0$/, ""); }

async function renderCohort() {
  const sec = $("[data-cohort]");
  if (!sec) return;
  let d;
  try { d = await getJSON(`${API}/cohort_strip`); } catch (e) { d = null; }
  if (!d || !d.active) { sec.hidden = true; return; }
  const body = bind("cohort-body");
  if (!body) { sec.hidden = true; return; }
  const unit = d.unit ? ` ${escapeHTML(String(d.unit))}` : "";
  const label = escapeHTML(String(d.label || d.metric_id || "this week's number"));

  if (d.visible) {
    // At/above the floor — the aggregate strip + Matthew's dot + provenance.
    body.innerHTML =
      `<p class="cohort-q">This week: <strong>${label}</strong></p>` +
      _cohortStripSVG(d, unit) +
      `<p class="cohort-read label">` +
      (d.matthew_value != null
        ? `Matthew: <span class="cohort-me num">${escapeHTML(_num(d.matthew_value))}${unit}</span>` +
          (() => {
            const ahead = cohortAheadPercent(d.matthew_percentile, d.lower_is_better);
            return ahead != null ? ` · ahead of ${ahead}% of the cohort` : "";
          })()
        : "") +
      ` · median <span class="num">${escapeHTML(_num(d.median))}${unit}</span></p>` +
      `<p class="provenance">n=${d.n} · self-reported · ${escapeHTML(String(d.week))}</p>` +
      _cohortSubmit(d, unit);
  } else {
    // HARD k-anonymity gate not yet met — a dignified waiting state, no chart.
    const need = Math.max(0, (d.floor || 5) - (d.n || 0));
    body.innerHTML =
      `<p class="cohort-q">This week: <strong>${label}</strong></p>` +
      `<p class="cohort-wait">The strip stays hidden until at least ${d.floor || 5} people have added a number — ` +
      `so no one is identifiable. <span class="cohort-need">${d.n || 0} in · ${need} to go.</span></p>` +
      `<p class="provenance">n=${d.n || 0} · self-reported · ${escapeHTML(String(d.week))}</p>` +
      _cohortSubmit(d, unit);
  }
  _wireCohortSubmit(sec, d, unit);
  sec.hidden = false;
}

function _cohortStripSVG(d, unit) {
  const bins = Array.isArray(d.bins) ? d.bins : [];
  const nBins = bins.length || 1;
  const W = 320, H = 84, padX = 6, padTop = 22, baseY = H - 16;
  const plotW = W - padX * 2;
  const bw = plotW / nBins;
  const maxCount = Math.max(1, ...bins);
  const span = (d.axis_max - d.axis_min) || 1;
  const xOf = (v) => padX + ((v - d.axis_min) / span) * plotW;
  let bars = "";
  bins.forEach((c, i) => {
    const h = c > 0 ? Math.max(2, (c / maxCount) * (baseY - padTop)) : 0;
    if (h <= 0) return;
    const x = padX + i * bw + 1;
    bars += `<rect class="ch-bar" x="${x.toFixed(1)}" y="${(baseY - h).toFixed(1)}" width="${(bw - 2).toFixed(1)}" height="${h.toFixed(1)}" rx="1"></rect>`;
  });
  // Matthew's dot — an ember marker with a stem, above the bars.
  let me = "";
  if (d.matthew_value != null) {
    const mx = Math.max(padX, Math.min(W - padX, xOf(d.matthew_value)));
    me =
      `<line class="ch-mstem" x1="${mx.toFixed(1)}" y1="${padTop - 6}" x2="${mx.toFixed(1)}" y2="${baseY}"></line>` +
      `<circle class="ch-mdot" cx="${mx.toFixed(1)}" cy="${padTop - 8}" r="4"></circle>`;
  }
  const axis = `<line class="ch-axis" x1="${padX}" y1="${baseY}" x2="${W - padX}" y2="${baseY}"></line>`;
  const lo = `<text class="ch-tick" x="${padX}" y="${H - 3}" text-anchor="start">${escapeHTML(_num(d.axis_min))}${escapeHTML(String(unit).trim())}</text>`;
  const hi = `<text class="ch-tick" x="${W - padX}" y="${H - 3}" text-anchor="end">${escapeHTML(_num(d.axis_max))}${escapeHTML(String(unit).trim())}</text>`;
  const aria = `Distribution of ${d.n} self-reported values${d.matthew_value != null ? `; Matthew at ${_num(d.matthew_value)}` : ""}.`;
  return `<svg class="cohort-strip-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${escapeHTML(aria)}" preserveAspectRatio="xMidYMid meet">${axis}${bars}${me}${lo}${hi}</svg>`;
}

function _cohortSubmit(d, unit) {
  if (_cohortDone(d.week)) {
    return `<p class="cohort-thanks label">Your number's in for ${escapeHTML(String(d.week))}. Thanks for adding it.</p>`;
  }
  const mid = Math.round((d.axis_min + d.axis_max) / 2);
  return (
    `<div class="cohort-add" role="group" aria-label="Add your number">` +
    `<label class="cohort-add-lbl label" for="cohort-range">your number` +
    `<output class="cohort-out num" data-bind="cohort-out">${mid}${escapeHTML(String(unit))}</output></label>` +
    `<input class="cohort-range" id="cohort-range" type="range" min="${d.axis_min}" max="${d.axis_max}" value="${mid}" step="1" aria-label="Your ${escapeHTML(String(d.label || "value"))}">` +
    `<button class="cohort-btn" type="button" data-cohort-go>Add my number</button>` +
    `</div>`
  );
}

function _wireCohortSubmit(sec, d, unit) {
  const range = sec.querySelector(".cohort-range");
  const out = sec.querySelector("[data-bind='cohort-out']");
  const btn = sec.querySelector("[data-cohort-go]");
  if (range && out) range.addEventListener("input", () => { out.textContent = `${range.value}${String(unit)}`; });
  if (btn && range) btn.addEventListener("click", () => _castCohort(sec, d, unit, Number(range.value)));
}

async function _castCohort(sec, d, unit, value) {
  const btn = sec.querySelector("[data-cohort-go]");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`${API}/cohort_submit`, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify({ value }),
    });
    if (res.ok || res.status === 429) {
      try { localStorage.setItem(_cohortKey(d.week), "1"); } catch (e) {}
      renderCohort(); // re-read — the aggregate may now cross the floor
    } else if (btn) {
      btn.disabled = false;
    }
  } catch (e) {
    if (btn) btn.disabled = false;
  }
}

/* ── Tonight's forecast: circadian-compliance (predictive) ─────────────────── */
async function renderCircadian() {
  const sec = $("[data-circadian]");
  if (!sec) return;
  let d = null;
  try { d = await getJSON(`${API}/circadian`); } catch (e) { d = null; }
  if (!d || !d.available || d.score == null) { sec.hidden = true; return; }
  const score = Math.max(0, Math.min(100, Math.round(d.score)));
  const cat = String(d.category || "").trim();
  bind("circ-score").textContent = score;
  bind("circ-fill").style.width = score + "%";
  bind("circ-cat").textContent = cat ? ` · ${cat}` : "";
  sec.dataset.cat = cat.toLowerCase();
  bind("circ-rx").textContent = d.prescription || "";
  const weak = bind("circ-weak");
  if (d.weakest_component) {
    weak.textContent = `weakest anchor — ${String(d.weakest_component).replace(/_/g, " ")}`;
    weak.hidden = false;
  } else {
    weak.hidden = true;
  }
  sec.hidden = false;
}

// The model expects (#541): tomorrow's deterministic expectations with 80% ranges,
// plus yesterday's grade (expected vs actual) and the running coverage stat once
// forecasts have actually been graded. Correlative framing only — "the model
// expects", never a promise. Self-hides until the engine has a summary.
async function renderForecast() {
  const sec = $("[data-forecast]");
  if (!sec) return;
  let d = null;
  try { d = await getJSON(`${API}/forecast`); } catch (e) { d = null; }
  const fx = d && d.available && Array.isArray(d.forecasts) ? d.forecasts : [];
  const NAMES = { recovery_pct: "recovery", sleep_hours: "sleep", weight_lbs: "weight" };
  const h1 = fx.filter((f) => f.horizon_days === 1 && f.point != null && f.lo != null && f.hi != null);
  if (!h1.length) { sec.hidden = true; return; }
  const rows = h1.map((f) => {
    const unit = f.unit === "%" ? "%" : ` ${f.unit}`;
    return `<li class="fx-row"><span class="label">${escapeHTML(NAMES[f.metric] || String(f.metric))}</span>` +
      `<span class="fx-point num">${escapeHTML(String(f.point))}<small>${escapeHTML(unit)}</small></span>` +
      `<span class="fx-range label">${escapeHTML(String(f.frame || "tomorrow"))} · 80% range ${escapeHTML(String(f.lo))}–${escapeHTML(String(f.hi))}</span></li>`;
  });
  bind("fx-rows").innerHTML = rows.join("");
  // #948 pre-start frame: before genesis these are the model's physiology warm-up —
  // Home's "no projections yet" promise is about finish-line math, and a prior-cycle
  // "range held N% of M graded" stat would read as this cycle's track record.
  // Payload flag first (/api/forecast carries pre_start), client GENESIS fallback.
  const preFx = preStart(d);
  const cov = d.coverage;
  bind("fx-cov").textContent = preFx
    ? " · the forecast's warm-up — physiology expectations only; the finish-line math begins with Day 1's weigh-in"
    : (cov && cov.n_resolved
      ? ` · range held ${Math.round(cov.coverage_pct)}% of ${cov.n_resolved} graded`
      : " · ungraded until tomorrow");
  const res = (d.resolutions_today || []).filter((r) => r.horizon_days === 1 && r.actual != null && r.point != null);
  const rline = bind("fx-resolved");
  if (res.length) {
    rline.textContent = "graded today — " + res.map((r) =>
      `${NAMES[r.metric] || r.metric}: ${r.actual} actual vs ${r.point} expected${r.covered ? "" : " (outside range)"}`).join(" · ");
    rline.hidden = false;
  } else {
    rline.hidden = true;
  }
  sec.hidden = false;
}

// The weekday name for an ISO date (YYYY-MM-DD → "Friday"), for "since Friday".
function _weekdaySince(iso) {
  if (!iso) return "";
  try {
    const dt = new Date(iso + "T12:00:00");
    return ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"][dt.getDay()] || "";
  } catch (e) { return ""; }
}

// ONE shared /api/routine read — the levers strip and the three questions (#4182) both
// consume it; memoized so the page never asks the same endpoint twice.
let _routineReq = null;
function fetchRoutine() {
  if (!_routineReq) _routineReq = getJSON(`${API}/routine`).catch(() => null);
  return _routineReq;
}

/* ── #4182: the three questions — the first screen ────────────────────────────
   How's the week? · Last night? · Today? — each answered from served fields with its
   own date / n / interval (three_questions.js holds the pure sentence builders). A
   block whose fields are all absent is hidden, never a dash-wall; the whole section
   hides pre-start and in time travel (it speaks only in the present). Two fetches are
   new here (/api/nutrition_overview, /api/coaching-dashboard); vitals + journey ride
   the snapshot the page already has, and /api/routine is shared with the levers. */
async function renderThreeQuestions(snapV, pre) {
  const sec = $("[data-three-q]");
  if (!sec) return;
  if (pre || !snapV) { sec.hidden = true; return; }
  const journey = unwrap(snapV.journey, "journey");
  const vitals = unwrap(snapV.vitals, "vitals");
  const [rt, nut, dash] = await Promise.all([
    fetchRoutine(),
    getJSON(`${API}/nutrition_overview`).catch(() => null),
    getJSON(`${API}/coaching-dashboard`).catch(() => null),
  ]);
  if (state.timeTravel) return; // a scrub landed while we were fetching
  state.nutrition = nut;
  const put = (key, html) => {
    const el = bind(key);
    if (!el) return false;
    const block = el.closest(".tq-block");
    if (html) { el.innerHTML = html; if (block) block.hidden = false; return true; }
    el.innerHTML = "";
    if (block) block.hidden = true;
    return false;
  };
  const a = put("tq-week", weekLine(journey));
  const b = put("tq-night", nightLine(vitals));
  const today = [sessionLine(rt), proteinLine(nut)].filter(Boolean).join(" ");
  const c = put("tq-today", today);
  const ask = askLine(dash);
  const askEl = bind("tq-ask");
  if (askEl) { askEl.innerHTML = ask; askEl.hidden = !ask; }
  if (ask && !c) { const blk = askEl.closest(".tq-block"); if (blk) blk.hidden = false; }
  const fresh = bind("tq-fresh");
  if (fresh) fresh.textContent = freshLine({ journey, vitals, nutrition: nut });
  sec.hidden = !(a || b || c || ask);
  renderPillarNotes();
}

// ONE shared /api/presence read (#975) — the lull line and the inputs row both
// consume it; memoized so the cockpit never fetches the same endpoint twice.
let _presenceReq = null;
function fetchPresence() {
  if (!_presenceReq) _presenceReq = getJSON(`${API}/presence`).catch(() => null);
  return _presenceReq;
}

// Presence / quiet-stretch (2026-06-30): an honest line when the OWNER's own
// logging has gone quiet — or when he's just returned after a lull. No streaks,
// no shame, no red; the platform simply notices, the way a coach would. Reads the
// fail-closed /api/presence. Self-hides when present.
async function renderPresence(pre) {
  const sec = $("[data-presence]");
  if (!sec) return;
  // #955 pre-start: mirror story.js renderQuiet — launch eve reads as
  // anticipation, not a lull. The wiped cycle's silence must never sit next to
  // the T−N countdown as if it were a current gap.
  if (pre) { sec.hidden = true; return; }
  const d = await fetchPresence();
  if (!d || (!d.in_lull && !d.returned)) { sec.hidden = true; return; }
  let line = "", sub = "";
  if (d.returned) {
    const n = d.resumed_after_days;
    line = n ? `Back after ${n} ${n === 1 ? "day" : "days"} away.` : "Back at it.";
    const wd = d.weight_delta_over_gap_lbs;
    if (wd != null && wd > 0) sub = `The scale came back up about ${Math.abs(wd)} lb over the gap — data, not a verdict.`;
    else if (d.passive_still_flowing) sub = "The wearables kept the thread while the logs were dark.";
  } else {
    const n = d.gap_days;
    const since = _weekdaySince(d.last_log_date);
    if (d.planned_pause) {
      line = `Quiet on the logs${since ? ` since ${since}` : ""} — looks like a planned break.`;
    } else {
      line = `Off the grid${since ? ` since ${since}` : ""} — ${n != null ? n : "several"} ${n === 1 ? "day" : "days"} without a log.`;
      if (d.passive_still_flowing) sub = "The wearables are still reporting — the story picks back up when the logging does.";
    }
  }
  bind("presence-line").textContent = line;
  const subEl = bind("presence-sub");
  if (sub) { subEl.textContent = sub; subEl.hidden = false; } else { subEl.hidden = true; }
  sec.dataset.cls = d.returned ? "returned" : (d.presence_class || "");
  sec.hidden = false;
}

/* ── #975: the inputs the machine needs — manual-channel freshness ───────────
   Cycle 4 died of 14 silent days no standing surface showed: the lull note above
   only speaks AFTER a quiet stretch is established. This row is the always-visible
   instrument-health readout for the self-logged channels (food / journal /
   training / habits — registry-owned via /api/presence `channels`, #914/#921):
   one last-logged mark per channel, framed exactly like the Data door's source
   board — DATA FRESHNESS, never a streak, never a nag, no red. A quiet channel
   gets the site's ember accent, not an alarm. Pre-genesis (#931/#955) the marks
   read as staged for Day 1 — pre-cycle silence is the archive's story, never
   scolded here. Complements the lull note; never replaces it. */

// Whole days since an ISO date, in the site's tz (PT) — 0 = logged today.
function _markDaysPT(iso) {
  if (!iso) return null;
  const n = Math.round((new Date(`${_dayPT(new Date())}T12:00:00`) - new Date(`${String(iso).slice(0, 10)}T12:00:00`)) / 864e5);
  return Number.isFinite(n) ? Math.max(0, n) : null;
}

async function renderInputs(pre) {
  const sec = $("[data-inputs]");
  if (!sec) return;
  const d = await fetchPresence();
  const chans = d && Array.isArray(d.channels) ? d.channels.filter((c) => c && c.label) : [];
  // Post-genesis with nothing computed yet (or a failed read) → hide rather than
  // fake marks; pre-genesis the registry labels alone are honest (config, not data).
  if (!chans.length || (!pre && !d.available)) { sec.hidden = true; return; }
  const note = bind("inputs-note");
  if (note) note.textContent = pre ? " · staged — marks begin with Day 1's logs" : " · freshness, not a score";
  bind("input-rows").innerHTML = chans.map((c) => {
    if (pre) {
      // Pre-genesis: no dates, no gaps — the row exists, the marks start with Day 1.
      return `<li class="input-row"><span class="input-ch label">${escapeHTML(c.label)}</span>` +
        `<span class="input-mark label">from Day 1</span></li>`;
    }
    const n = _markDaysPT(c.last_log_date);
    const mark = n == null ? "no mark yet" : n === 0 ? "today" : `${n}d`;
    return `<li class="input-row${c.quiet === true ? " is-quiet" : ""}">` +
      `<span class="input-ch label">${escapeHTML(c.label)}</span>` +
      `<span class="input-mark num">${escapeHTML(mark)}</span></li>`;
  }).join("");
  sec.hidden = false;
}

// Since your last visit — the returning-visitor strip. Keyed to the visitor's own
// gap via localStorage (the legacy key, so v3-era returners keep their continuity;
// no accounts, privacy-clean). Self-hides on: first visit, gaps under 12h (same-day
// reloads aren't a "return"), corrupted/ancient timestamps, fetch failure, empty
// deltas. The stamp only advances after a successful read, so a failed fetch
// doesn't eat the gap. /api/changes-since wants EPOCH SECONDS.
const _LV_KEY = "amj_last_visit";
function _lvSpark(values) {
  const v = (values || []).map(Number).filter(Number.isFinite);
  if (v.length < 2) return "";
  const min = Math.min(...v), max = Math.max(...v), span = max - min || 1;
  const pts = v.map((x, i) => `${(i / (v.length - 1)) * 72},${16 - ((x - min) / span) * 12 + 2}`).join(" ");
  return `<svg class="lv-spark" viewBox="0 0 72 20" width="72" height="20" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>`;
}
async function renderSinceLastVisit() {
  const sec = $("[data-lastvisit]");
  if (!sec) return;
  const now = Date.now();
  const raw = localStorage.getItem(_LV_KEY);
  const ts = raw ? parseInt(raw, 10) : NaN;
  if (!Number.isFinite(ts) || ts <= 0 || ts > now || now - ts > 365 * 86400000) {
    localStorage.setItem(_LV_KEY, String(now));  // first visit / corrupted / ancient → stamp + stay silent
    return;
  }
  const gapH = (now - ts) / 3600000;
  if (gapH < 12) { localStorage.setItem(_LV_KEY, String(now)); return; }
  let d = null;
  try { d = await getJSON(`${API}/changes-since?ts=${Math.floor(ts / 1000)}`); } catch (e) { return; }
  const deltas = (d && d.deltas) || {};
  const METRICS = [
    { key: "weight", label: "weight", unit: " lb" },
    { key: "hrv", label: "HRV", unit: " ms" },
    { key: "sleep", label: "sleep", unit: " h" },
    { key: "character", label: "character", unit: " pts" },
  ];
  const rows = METRICS.filter((m) => deltas[m.key] && deltas[m.key].from != null && deltas[m.key].to != null).map((m) => {
    const x = deltas[m.key];
    const chg = Number(x.change);
    const chgTxt = Number.isFinite(chg) ? `${chg > 0 ? "+" : ""}${Math.round(chg * 10) / 10}${m.unit}` : "";
    return `<li class="lv-row"><span class="label">${escapeHTML(m.label)}</span>` +
      `<span class="lv-delta num">${escapeHTML(String(x.from))} → ${escapeHTML(String(x.to))}</span>` +
      `<span class="lv-chg num">${escapeHTML(chgTxt)}${x.trend ? ` <span class="label">${escapeHTML(String(x.trend))}</span>` : ""}</span>` +
      `${_lvSpark(x.sparkline)}</li>`;
  });
  if (!rows.length) { localStorage.setItem(_LV_KEY, String(now)); return; }  // nothing moved → silent
  const days = Math.max(1, Math.round(gapH / 24));
  bind("lv-gap").textContent = ` · ${days === 1 ? "a day" : days + " days"} away`;
  bind("lv-rows").innerHTML = rows.join("");
  sec.hidden = false;
  localStorage.setItem(_LV_KEY, String(now));
}

// >>> CARRY_MARK_START (#1252) — a lever's "as of / last prescribed" date that
// predates the current cycle's genesis is a deliberately CARRIED-FORWARD cross_phase
// lever (ADR-077), not stale data. Co-render a small "carried from prep" marker so
// the pre-genesis date reads as intentional, not a staleness bug. Pure + marker-
// bracketed so the guard exercises the shipped logic under node. Genesis is the
// runtime value the scrubber already resolved (API-first), else the client
// GENESIS_ISO fallback — never a new hardcoded date (both re-anchor on reset).
function _isPreGenesis(dateStr, genesisISO) {
  const s = String(dateStr || "").slice(0, 10);
  const g = String(genesisISO || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s) || !/^\d{4}-\d{2}-\d{2}$/.test(g)) return false;
  return s < g; // ISO YYYY-MM-DD sorts lexically = chronologically
}
function carryMark(dateStr, genesisISO) {
  return _isPreGenesis(dateStr, genesisISO) ? ` <span class="carry-tag">carried from prep</span>` : "";
}
// <<< CARRY_MARK_END

/* ── #974: the levers — the Protocols station in the daily slice ─────────────
   /cockpit/ rendered Coaching (the board), Data (pillars/trends/forecast) and Story
   (log/achievements) but never Protocols — the loop's fourth station. This strip
   is the morning checklist: the supplement stack in protocol and the experiment
   under way, each row a link into /protocols/. Real reads of the EXISTING
   read-only /api/supplements + /api/experiments — nothing is invented, and the
   strip self-hides if neither endpoint answers. Pre-genesis (#931) the same rows
   read as STAGED for Day 1: the registry and the pre-registered design exist
   before the data does, so naming them is honest — but a day count is never
   faked. Training block (#1066, the #974 follow-up): the third row reads the
   read-only /api/routine projection — block name + prescription COUNTS only,
   never loads, exercise names, or notes. */
async function renderLevers(pre) {
  const sec = $("[data-levers]");
  if (!sec) return;
  const [supp, exp, rt] = await Promise.all([
    getJSON(`${API}/supplements`).catch(() => null),
    getJSON(`${API}/experiments`).catch(() => null),
    fetchRoutine(),
  ]);
  const out = [];

  // The stack — registry truth (what's IN protocol), never an adherence claim.
  const groups = (supp && supp.groups) || {};
  const nGroups = Object.keys(groups).length;
  const nSupp = Number(supp && supp.total_count) ||
    Object.values(groups).reduce((a, g) => a + (((g && g.items) || []).length), 0);
  if (nSupp > 0) {
    out.push(
      `<li class="lever-row"><a class="lever-link" href="/protocols/supplements/">` +
      `<span class="lever-k label">${icon("nutrition", { cls: "dom-ico" })}the stack</span>` +
      `<span class="lever-what"><span class="num">${nSupp}</span> supplement${nSupp === 1 ? "" : "s"}` +
      `${nGroups ? ` · ${nGroups} group${nGroups === 1 ? "" : "s"}` : ""}</span>` +
      `<span class="lever-note label">${pre ? "staged — in protocol from Day 1" : "in protocol today"}</span>` +
      `<span class="lever-go" aria-hidden="true">→</span></a></li>`
    );
  }

  // The experiment under way — live runs only (library entries are the shelf).
  // Same status vocabulary as the protocols-door renderer (evidence_discovery.js).
  const xs = exp && Array.isArray(exp.experiments) ? exp.experiments : [];
  const live = xs.filter((x) => x && x.origin !== "library" && !/complete|done|ended|closed|abandon/i.test(String(x.status || "")));
  for (const x of live.slice(0, 2)) {
    const name = isBad(x.name) ? "Experiment" : String(x.name);
    const dur = Number(x.planned_duration_days);
    const dayN = Number(x.days_in);
    const counted = !pre && Number.isFinite(dayN) && dayN >= 1 && Number.isFinite(dur) && dur > 0;
    // Pre-genesis a run has no honest day count — it starts with Day 1.
    const note = pre
      ? `starts ${pre.startDow} — Day 1`
      : counted ? `day ${dayN} of ${dur}` : (x.start_date ? `since ${x.start_date}` : "");
    const pct = counted
      ? Math.max(2, Math.min(100, Math.round(Number(x.progress_pct) || (dayN / dur) * 100)))
      : null;
    out.push(
      `<li class="lever-row"><a class="lever-link" href="/protocols/experiments/">` +
      `<span class="lever-k label">${icon("milestone", { cls: "dom-ico" })}experiment</span>` +
      `<span class="lever-what">${escapeHTML(name)}</span>` +
      (pct != null ? `<span class="lever-meter" aria-hidden="true"><i style="width:${pct}%"></i></span>` : "") +
      `${note ? `<span class="lever-note label">${escapeHTML(note)}</span>` : ""}` +
      `<span class="lever-go" aria-hidden="true">→</span></a></li>`
    );
  }
  // No run under way — said plainly, with the stocked shelf as the pointer.
  if (!live.length && xs.length) {
    const ready = xs.filter((x) => x && x.origin === "library" && x.status === "available").length;
    out.push(
      `<li class="lever-row"><a class="lever-link" href="/protocols/experiments/">` +
      `<span class="lever-k label">${icon("milestone", { cls: "dom-ico" })}experiment</span>` +
      `<span class="lever-what lever-none">${pre ? "runs begin with Day 1" : "none running"}</span>` +
      `${ready ? `<span class="lever-note label">${ready} ready on the shelf</span>` : ""}` +
      `<span class="lever-go" aria-hidden="true">→</span></a></li>`
    );
  }

  // The training block (#1066) — what the routine engine has on the sheet, from
  // the counts-only /api/routine projection (block name + archetype + exercise/set
  // counts; never loads or notes). Same honesty rules as the rows above: the date
  // math is server-computed (days_out, PT), pre-genesis a prescription reads as
  // staged for Day 1, and a real block with nothing prescribed is said plainly —
  // never a fabricated "today's session".
  const blk = rt && rt.block;
  const r = rt && rt.routine;
  const phase = blk && !isBad(blk.phase) ? String(blk.phase) : "";
  if (r && !isBad(r.archetype)) {
    const type = String(r.archetype).replace(/_/g, " ");
    const nEx = Number(r.exercise_count);
    const nSets = Number(r.total_sets);
    const counts = Number.isFinite(nEx) && nEx > 0
      ? ` — <span class="num">${nEx}</span> exercise${nEx === 1 ? "" : "s"}` +
        (Number.isFinite(nSets) && nSets > 0 ? ` · ${nSets} set${nSets === 1 ? "" : "s"}` : "")
      : "";
    const dOut = Number(r.days_out);
    const when = String(r.target_date || "");
    // #1252: a "last prescribed" date before genesis is a carried-forward lever, not stale.
    const carry = carryMark(when, scrubState.genesis || GENESIS_ISO);
    const note = pre
      ? "staged — prescribed for Day 1"
      : !Number.isFinite(dOut) ? ""
        : dOut === 0 ? "on the sheet today"
          : dOut > 0 ? (when ? `up next · ${escapeHTML(when)}` : "up next")
            : (when ? `last prescribed ${escapeHTML(when)}${carry}` : "");
    out.push(
      `<li class="lever-row"><a class="lever-link" href="/protocols/">` +
      `<span class="lever-k label">${icon("training", { cls: "dom-ico" })}training</span>` +
      `<span class="lever-what">${phase ? `${escapeHTML(phase)} · ` : ""}${escapeHTML(type)}${counts}</span>` +
      `${note ? `<span class="lever-note label">${note}</span>` : ""}` +
      `<span class="lever-go" aria-hidden="true">→</span></a></li>`
    );
  } else if (rt && phase && !pre) {
    // The block is real (phase-registry truth) but nothing is on the sheet.
    out.push(
      `<li class="lever-row"><a class="lever-link" href="/protocols/">` +
      `<span class="lever-k label">${icon("training", { cls: "dom-ico" })}training</span>` +
      `<span class="lever-what lever-none">${escapeHTML(phase)} block · no session on the sheet</span>` +
      `<span class="lever-go" aria-hidden="true">→</span></a></li>`
    );
  }

  if (!out.length) { sec.hidden = true; return; }
  const capNote = bind("levers-note");
  if (capNote) capNote.textContent = pre ? " · staged for Day 1" : " · in play today";
  bind("lever-rows").innerHTML = out.join("");
  sec.hidden = false;
}

// Reading line (Mind pillar, ADR-097): current book + read-today tick + streak.
// Recall prompts/retention are owner-private — never fetched on the public cockpit.
/* ── #1379: the Daily Fingerprint in the masthead ─────────────────────────────
   The day's deterministic mark — a pure function of today's real numbers, rendered
   server-side by lambdas/web/fingerprint.py and injected here (no client-side mark
   maths, no new dep). Fire-and-forget: a grace note, never a broken box — a missing
   endpoint just leaves the masthead as it was. */
async function renderFingerprint() {
  const mount = bind("fingerprint");
  if (!mount) return;
  let d = null;
  try { d = await getJSON(`${API}/fingerprint`); } catch (e) { return; }
  const fp = d && d.fingerprint;
  if (!fp || !fp.svg) return;
  const cap = fp.warming_up ? "today's mark · warming up" : "today's mark";
  mount.innerHTML = `<a class="cfp-link" href="/data/wall/" aria-label="Today's fingerprint — see every day's mark on the wall">${fp.svg}<span class="cfp-cap label">${cap}</span></a>`;
  mount.hidden = false;
}

async function renderReading() {
  const sec = $("[data-reading]");
  if (!sec) return;
  let d = null;
  try { d = await getJSON(`${API}/reading_overview`); } catch (e) { d = null; }
  const line = d && d.cockpit_line;
  const current = line && line.current;
  const streak = line && line.input_streak_days != null ? line.input_streak_days : 0;
  if (!current && !streak) { sec.hidden = true; return; }  // nothing to show yet
  const tick = bind("reading-tick");
  if (tick) tick.textContent = line && line.read_today ? " · read today ✓" : "";
  const now = bind("reading-now");
  if (now) {
    const b = (current && current.book) || {};
    const title = isBad(b.title) ? "" : b.title;
    const author = isBad(b.author) ? "" : b.author;
    now.innerHTML = title
      ? `<span class="rl-title">${escapeHTML(title)}</span>${author ? `<span class="rl-author"> · ${escapeHTML(author)}</span>` : ""}`
      : ""; // #4182: no "the shelf →" link-text — the line is no longer a link (/data/reading/ is unlisted)
  }
  const st = bind("reading-streak");
  if (st) st.textContent = streak ? `${streak} day${streak === 1 ? "" : "s"} in a row` : "";
  sec.hidden = false;
}

/* ── Journey scope: level-up timeline + achievements (gamified layer) ──────── */
const DAILY_SEL = [".dialogue", ".board-thread", ".stance-strip", "[data-readiness]", ".cap-today", ".domains", ".band", "[data-circadian]"];
function showJourney(on) {
  DAILY_SEL.forEach((s) => { const el = $(s); if (el) el.style.display = on ? "none" : ""; });
  if (on) bind("boardline").hidden = true;
  const jr = document.querySelector("[data-journey]"); if (jr) jr.hidden = !on;
}

async function renderJourney() {
  showJourney(true);
  const [tl, ach] = await Promise.all([
    getJSON(`${API}/journey_timeline`).catch(() => null),
    getJSON(`${API}/achievements`).catch(() => null),
  ]);
  const events = (tl && tl.events) || [];
  bind("timeline").innerHTML = events.length
    ? events.map((e) => `<li class="tl-item"><span class="tl-date label">${escapeHTML(String(e.date || "").slice(0, 10))}</span><div class="tl-body"><p class="tl-title">${escapeHTML(e.title || e.type || "")}</p>${e.body ? `<p class="tl-note">${escapeHTML(e.body)}</p>` : ""}</div></li>`).join("")
    : `<li class="tl-empty">No level-ups logged yet — the timeline fills as the score climbs. Day 1 starts the clock.</li>`;
  const list = (ach && ach.achievements) || [];
  const sm = (ach && ach.summary) || {};
  bind("ach-count").textContent = list.length ? `${sm.earned ?? list.filter((a) => a.earned).length}/${sm.total ?? list.length}` : "";
  bind("achievements").innerHTML = list.length
    ? list.map((a) => `<div class="ach ${a.earned ? "is-earned" : ""}" title="${escapeHTML(a.description || "")}"><span class="ach-dot" aria-hidden="true"></span><span class="ach-label">${escapeHTML(a.label || a.id)}</span>${a.earned && a.earned_date ? `<span class="ach-when label">${escapeHTML(String(a.earned_date).slice(0, 10))}</span>` : ""}</div>`).join("")
      // #1126: the wall's dedicated, linkable page — same /api/achievements, richer render.
      + `<a class="ach ach-more" href="/data/badges/"><span class="ach-label">all badges →</span></a>`
    : `<p class="tl-empty">Achievements are defined and ready — they unlock as you go.</p>`;
}

/* ── Week scope: six instruments, seven days (S-03) ─────────────────────────
   Real data only: each row is /api/observatory_week?domain=<d> — sparkline of
   the actual daily values, this week's primary number, delta vs the week
   before. A domain that errors or has no points is omitted (shown honestly
   in the verdict count), never faked. */
const WEEK_DOMAINS = ["sleep", "training", "nutrition", "glucose", "physical", "mind"];

function hideDaily() {
  document.querySelector("[data-journey]").hidden = true;
  ["[data-readiness]", ".cap-today", ".domains", ".band", "[data-circadian]"].forEach((s) => { const el = $(s); if (el) el.style.display = "none"; });
  const hr = $(".voice.human"); if (hr) hr.style.display = "none";
  bind("boardline").hidden = true; bind("honest").hidden = true; bind("movement").hidden = true;
}

async function renderWeek() {
  hideDaily();
  const wv = document.querySelector("[data-weekview]"); if (wv) wv.hidden = false;
  const wm = $(".voice.machine .who"); if (wm) wm.textContent = "Week";
  bind("verdict").textContent = "Reading the week…";

  const reads = await Promise.all(WEEK_DOMAINS.map((d) =>
    getJSON(`${API}/observatory_week?domain=${d}`).then((r) => ({ d, r })).catch(() => ({ d, r: null }))));

  const rows = reads
    .filter(({ r }) => r && r.summary && r.summary.primary && (r.summary.primary.sparkline || []).length >= 2)
    .map(({ d, r }) => {
      const p = r.summary.primary;
      const delta = typeof p.delta === "number" && p.delta !== 0
        ? `<span class="wk-delta ${p.trend === "up" ? "is-up" : "is-down"}">${p.trend === "up" ? "▲" : "▼"} ${escapeHTML(String(Math.abs(p.delta)))}</span>`
        : `<span class="wk-delta">—</span>`;
      return `<li class="wk-row"><span class="label">${escapeHTML(d)}</span>${sparkline(p.sparkline)}<span class="wk-val num">${escapeHTML(String(p.value))}<small> ${escapeHTML(p.unit || "")}</small></span>${delta}<span class="wk-note">${escapeHTML(p.delta_label || "")}</span></li>`;
    });

  // #404: the week's recap permalink (minted daily by the moments sweep).
  const wk = ((await momentsIndex()) || {}).week;
  bind("weekrows").innerHTML = (rows.length
    ? rows.join("")
    : `<li class="tl-empty">No week data yet — instruments fill in as the record deepens.</li>`)
    + `<li class="wk-explain">${explainMount("observatory_week")}${wk && wk.current ? shareMount(wk.current, "The week so far — one measured life") : ""}</li>`;
  bind("verdict").textContent = rows.length
    ? `Seven days, ${rows.length} of ${WEEK_DOMAINS.length} instruments reporting — deltas read against the week before.`
    : "The week view fills in as the record deepens.";
  // Reader-truth (#1094 drill): "seven days" over a young window is a lie —
  // the cap speaks in the filling-in voice until instruments actually report.
  const wkcap = bind("week-cap");
  if (wkcap) wkcap.textContent = rows.length ? "seven days, by instrument" : "the week, by instrument — filling in from Day 1";
}

// Month scope (SS-08): "what changed" — real trailing-30d-vs-prior deltas + correlations
// newly FDR-significant in the last 30 days, so a flat day still shows monthly motion.
// honest_null → a calm "steady month" state, never fake motion.
async function renderMonth() {
  hideDaily();
  const mv = document.querySelector("[data-monthview]"); if (mv) mv.hidden = false;
  const wm = $(".voice.machine .who"); if (wm) wm.textContent = "Month";
  bind("verdict").textContent = "Reading the month…";

  const wc = await getJSON(`${API}/what_changed`).catch(() => null);
  const deltas = (wc && wc.deltas) || [];
  const unlocks = (wc && wc.newly_unlocked) || [];

  const drows = deltas.map((d) => {
    const up = d.direction === "improved";
    const arrow = d.delta > 0 ? "▲" : "▼";
    const pct = typeof d.pct === "number" ? ` (${d.pct > 0 ? "+" : ""}${escapeHTML(String(d.pct))}%)` : "";
    return `<li class="mo-row ${up ? "is-up" : "is-down"}"><span class="label">${escapeHTML(d.label)}</span>` +
      `<span class="mo-val num">${escapeHTML(String(d.this_month_avg))}<small> ${escapeHTML(d.unit || "")}</small></span>` +
      `<span class="mo-delta">${arrow} ${escapeHTML(String(Math.abs(d.delta)))}${pct}</span>` +
      `<span class="mo-note">vs ${escapeHTML(String(d.prior_month_avg))} prior 30d</span></li>`;
  });
  bind("month-deltas").innerHTML = drows.join("");

  const urows = unlocks.map((u) => {
    const nTxt = Number.isFinite(Number(u.n)) ? `, n=${escapeHTML(String(Math.round(u.n)))}` : "";
    const r = typeof u.r === "number" ? ` <span class="mo-unlock-r">r=${escapeHTML(u.r.toFixed(2))}${nTxt}</span>` : "";
    const txt = u.interpretation || `${u.metric_a || ""} ↔ ${u.metric_b || ""}`;
    // #1996: the engine's own n-gate can downgrade a strong-r pair's label (real
    // rigor, ADR-105) — served bare it reads as a stats error. `gloss` is only set
    // when a downgrade actually happened; never invented for an ungated label.
    const gloss = u.gloss ? ` <span class="mo-unlock-gloss">— ${escapeHTML(u.gloss)}</span>` : "";
    return `<div class="mo-unlock"><span class="mo-unlock-k label">newly unlocked</span> ${escapeHTML(txt)}${r}${gloss}</div>`;
  });
  bind("month-unlocks").innerHTML = urows.join("") + explainMount("what_changed");

  if (wc && wc.honest_null) {
    bind("verdict").textContent = "A steady month — no metric crossed its monthly threshold and no new correlation reached significance. Calm is data too.";
  } else if (drows.length || urows.length) {
    const bits = [];
    if (drows.length) bits.push(`${drows.length} metric${drows.length === 1 ? "" : "s"} moved`);
    if (urows.length) bits.push(`${urows.length} new correlation${urows.length === 1 ? "" : "s"} unlocked`);
    bind("verdict").textContent = `Past 30 days vs the 30 before — ${bits.join(", ")}.`;
  } else {
    bind("verdict").textContent = "The month view fills in as the record deepens.";
  }
  // Reader-truth (#1094 drill): same class as the week cap — no month of data,
  // no "this month" claim.
  const mocap = bind("month-cap");
  if (mocap) mocap.textContent = (drows.length || urows.length || (wc && wc.honest_null)) ? "what changed this month" : "the month's motion — filling in from Day 1";
}

/* ── scope + theme controls ──────────────────────────────────────────────── */

// #2672: the scopes a URL may name. Anything else is ignored rather than trusted —
// `?scope=` is reader-supplied, and an unknown value must not blank the view.
const SCOPES = ["today", "week", "month", "journey"];

/** The scope a URL asks for, or "" when it names none/an unknown one. */
function scopeFromUrl(search = location.search) {
  const raw = new URLSearchParams(search).get("scope");
  return SCOPES.includes(raw) ? raw : "";
}

/** #2672: the canonical URL for a scope. "today" is the bare page, not ?scope=today,
 *  so the default view keeps exactly one address instead of two that differ only in
 *  a query string — a shared link and a typed link land identically. */
function urlForScope(scope) {
  return scope && scope !== "today" ? `/cockpit/?scope=${scope}` : "/cockpit/";
}

/** Apply a scope to the view. Pure view work — the caller owns history, so this
 *  serves the click, the deep link and popstate identically (#2672). */
function applyScope(scope) {
  if (!SCOPES.includes(scope)) return;
  const btn = document.querySelector(`.scope-btn[data-scope="${scope}"]`);
  document.querySelectorAll(".scope-btn").forEach((x) => {
    const on = x.dataset.scope === scope;
    x.classList.toggle("is-active", on);
    x.setAttribute("aria-pressed", String(on));
  });
  state.scope = scope;
  // #4182: the level's cap no longer carries a scope word ("level · today" sat under
  // "Scored for <yesterday>"); the scope buttons' own pressed state says which lens is on.
  const sl = bind("scopeLabel");
  if (btn && sl) sl.textContent = btn.textContent.toLowerCase();
  const wv = document.querySelector("[data-weekview]"); if (wv) wv.hidden = true;
  const mv = document.querySelector("[data-monthview]"); if (mv) mv.hidden = true;
  if (scope === "journey") renderJourney();
  else if (scope === "week") renderWeek();
  else if (scope === "month") renderMonth();
  else {
    // Today: restore what hideDaily() inline-hid (children of .dialogue —
    // restoring the parent alone leaves them display:none), then reload.
    const hr = $(".voice.human"); if (hr) hr.style.display = "";
    const wm = $(".voice.machine .who"); if (wm) wm.textContent = "Today"; // #1115 — the slot holds the daily line, matching Week/Month scope labels
    showJourney(false); load();
  }
}

function wireScope() {
  document.querySelectorAll(".scope-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const scope = b.dataset.scope;
      if (scope === state.scope) return;
      // #2672: push BEFORE applying, so the entry exists even if a render throws.
      // Without this the switch mutated the view with no history entry: Back ejected
      // the reader off /cockpit/ entirely, and no scope but the default was linkable.
      try { history.pushState({ scope }, "", urlForScope(scope)); } catch (e) {}
      applyScope(scope);
    });
  });

  // Back/forward restores the scope in place — no reload. `state.scope` is read from
  // the history entry when present and re-derived from the URL otherwise (a manually
  // edited address, or an entry pushed before this shipped).
  window.addEventListener("popstate", (e) => {
    const scope = (e.state && e.state.scope) || scopeFromUrl() || "today";
    if (scope !== state.scope) applyScope(scope);
  });
}

/* ── First-run orientation → one line (#4182, panel ruling 2(v)) ─────────────
   PG-02 shipped a full-viewport "NEW HERE?" card here; on a phone it WAS the first
   screen (B1 newcomer audit, 2026-09-25). It is now one dismissible line under the
   kicker — same localStorage key, so a reader who dismissed the card never sees the
   strip. The card's definitions moved inline to where each term appears: the daily
   line's kicker, "provisional" / "recovery" / "HRV" in the three questions, and the
   engine section's key (score · level · "absent"). The #807 level hint is folded into
   that key — it is no longer a separate dismiss-once sentence. */
const INTRO_KEY = "ajm-cockpit-intro-v1";
function wireFirstRun() {
  mountOrientStrip({ key: INTRO_KEY, what: "today, in one screen", anchor: $(".cockpit-hero .ph-kicker") });
}

/* ── load + orchestrate ──────────────────────────────────────────────────── */
async function load(dateStr) {
  const main = $("#cockpit");
  try {
    // Time travel: a dated request renders that morning's sheet. The board's
    // verdict/boardline stay present-tense only, so they're replaced by an
    // honest note rather than faked for the past.
    if (dateStr) {
      // Phase 4 historical window: the cockpit AS OF that date — the character sheet,
      // the REAL vitals from that morning (no longer hidden — /api/vitals?date= serves
      // them), and a cross-link into the chronicle installment that narrates the week.
      const [charBody, vitBody, posts] = await Promise.all([
        getJSON(`${API}/character?date=${encodeURIComponent(dateStr)}`),
        getJSON(`${API}/vitals?date=${encodeURIComponent(dateStr)}`).catch(() => null),
        getJSON(`/journal/posts.json`).catch(() => null),
      ]);
      const character = charBody?.character;
      state.pillars = {};
      for (const p of charBody?.pillars || []) state.pillars[p.name] = p;
      if (!character || !Object.keys(state.pillars).length) throw new Error("no sheet for that date");
      // #4182: the three questions speak only in the present; a past morning IS the
      // engine's sheet, so the collapsed engine section opens itself.
      state.timeTravel = true;
      { const tq = $("[data-three-q]"); if (tq) tq.hidden = true; }
      { const en = $("[data-engine]"); if (en) en.open = true; }
      renderHub(character);
      renderDomains();
      // Real readings from that date (renderReadiness self-hides if the date has none).
      renderReadiness(vitBody?.vitals || null);
      // #1106: the hero strip is present-tense only — a past sheet carries no
      // stored readiness, so the strip hides rather than half-render history.
      { const hi = bind("hero-instruments"); if (hi) hi.hidden = true; }
      bind("boardline").hidden = true;
      const post = nearestPost(posts, dateStr);
      const xlink = post ? ` <a href="/story/chronicle/#${escapeHTML(post.date)}">Read ${escapeHTML(post.label || ("Week " + post.week))} &rarr;</a>` : "";
      bind("verdict").innerHTML =
        `<span class="mark">&rsaquo;</span> Time travel — the cockpit as of <strong>${escapeHTML(character.as_of_date || dateStr)}</strong>. ` +
        `The board speaks only in the present.${xlink} <a href="/cockpit/">Back to today →</a>`;
      bind("asof").textContent = `as of ${character.as_of_date || dateStr} (history)`;
      main.dataset.state = "ready";
      $(".panel").setAttribute("aria-busy", "false");
      return;
    }

    const [snap, pubStats] = await Promise.allSettled([
      getJSON(`${API}/snapshot`),
      getJSON("/public_stats.json"), // #1115 — the daily one-liner for the Today verdict
    ]);

    const snapV = snap.status === "fulfilled" ? snap.value : null;
    // #931 pre-start: snapshot's top level carries the countdown contract; client
    // GENESIS is the fallback. Truthy only in the staged-reset window (T−N days).
    const pre = preStart(snapV);
    // #1088: the runtime genesis — pre-start the snapshot's top level carries
    // start_date; started, the journey block does. Re-scopes the time-travel
    // floor if the cached client fallback lags a re-anchor.
    const apiGenesis = snapV && (snapV.start_date || (snapV.journey && snapV.journey.started_date));
    if (apiGenesis) configureScrub(String(apiGenesis).slice(0, 10));
    // #4182: the three questions first — they need no character sheet, so they render
    // (fire-and-forget) even when today's score hasn't computed.
    state.timeTravel = false;
    renderThreeQuestions(snapV, pre);
    const charBody = snapV?.character || null;   // handle_character body (or {error} on 503)
    const character = charBody?.character || (charBody && !charBody.error ? charBody : null);
    const pillarList = charBody?.pillars || character?.pillars || [];
    state.pillars = {};
    for (const p of pillarList) state.pillars[p.name] = p;

    // No real sheet today (uncomputed / pre-experiment / error) → calm empty state,
    // never misleading zeros.
    //
    // #2673: allSettled DISCARDS the rejection above (`snap.status === "fulfilled"
    // ? snap.value : null`), so a failed request arrived here indistinguishable from
    // an uncomputed one and the untagged `new Error` below always rendered "hasn't
    // computed yet". Carry the distinction across the allSettled boundary by hand:
    // a rejected snapshot, or a body that carries {error}, is a FAILED REQUEST —
    // only a clean 200 with no sheet is genuinely "not computed yet".
    if (!character || charBody.error || !pillarList.length) {
      const err = new Error("character sheet unavailable");
      err.transport = (snap.status === "rejected" && !!snap.reason?.transport) || !!charBody?.error;
      throw err;
    }

    renderHub(character);
    renderReadinessScore(snapV?.readiness);  // RQA-04 — stored readiness score + components
    renderReadiness(snapV?.vitals?.vitals);  // last night → today; hides itself if no readings
    renderDomains();
    // #1106: the hero instrument strip — same snapshot payload, glance-first.
    renderHeroInstruments({ character, readiness: snapV?.readiness, vitals: snapV?.vitals?.vitals, pre });
    const stats = pubStats.status === "fulfilled" ? pubStats.value : null;
    renderVerdict(stats);
    renderBoard();      // #591 fire-and-forget; the inter-coach thread + team stances, self-hiding
    renderPresence(pre); // fire-and-forget; hides itself unless he's gone quiet / just returned (#955: and pre-start)
    renderInputs(pre);   // fire-and-forget (#975); the always-visible manual-channel freshness row (staged pre-genesis)
    renderSinceLastVisit(); // fire-and-forget; only speaks to a genuine returning visitor
    renderCircadian();  // fire-and-forget; hides itself if no forecast available
    renderForecast();   // fire-and-forget (#541); hides itself until the engine has a summary
    renderReading();    // fire-and-forget; hides itself if no book in hand
    renderFingerprint(); // #1379 fire-and-forget; the day's deterministic mark in the masthead
    renderPredict();    // fire-and-forget; hides itself if no active weekly prediction
    renderCohort();     // #1394 fire-and-forget; the anonymous cohort strip — hides below n≥5 / when no cohort week active
    renderLevers(pre);  // fire-and-forget (#974); the Protocols station — staged pre-genesis, self-hiding

    if (pre) {
      // #931 pre-start banner — the same calm voice as the rest of the cockpit:
      // the countdown owns the verdict slot (a stale-cycle board read pre-genesis
      // would be about wiped data), and the spine's day index reads T−N.
      bind("verdict").innerHTML = preStartLine(pre);
      const bl = bind("boardline");
      if (bl) bl.hidden = true;
      const d = bind("day");
      if (d) d.textContent = `T−${pre.daysUntil}`;
    }

    if (character.as_of_date) bind("asof").textContent = `as of ${character.as_of_date}`;
    main.dataset.state = "ready";
    $(".panel").setAttribute("aria-busy", "false");
  } catch (e) {
    // Calm, honest empty state — no misleading zeros, no raw error tokens, no
    // stuck shimmer. Force display:none (the [hidden] attr is overridden by the
    // author display rules on .domains/.band/.voice). The score recomputes daily.
    main.dataset.state = "ready";
    const gone = (sel) => { const el = typeof sel === "string" ? $(sel) : sel; if (el) el.style.display = "none"; };
    // #931: pre-start with no sheet at all is still a countdown, not a shrug.
    const preC = preStart();
    bind("level").textContent = "—";
    bind("day").textContent = preC ? `T−${preC.daysUntil}` : "";
    gone(bind("movement")); gone(bind("honest")); gone(bind("boardline"));
    gone("[data-readiness]"); gone(".cap-today");
    gone(".domains"); gone(".band"); gone(".voice.human"); gone("[data-circadian]"); gone("[data-predict]");
    // #2673: two different truths, two different sentences. A failed request is
    // NOT "hasn't computed yet" — that copy claims knowledge of the backend's
    // state that a failed call cannot have. Wording matches the sibling doors.
    bind("verdict").innerHTML = preC
      ? preStartLine(preC)
      : e && e.transport
        ? "The cockpit couldn't load its data just now — that's a failed request, not a missing score. Try again in a moment."
        : "Today's score hasn't computed yet — the numbers refresh each morning. Check back shortly.";
    // #974: the levers still render without a sheet — the registry and the
    // pre-registered design are real before (and independent of) today's score.
    renderLevers(preC);
    // #975: same for the inputs row — the manual channels' freshness is exactly
    // the thing that must stay visible when the daily compute has nothing to say.
    renderInputs(preC);
    // #1106: the strip still renders without a sheet — staged instruments at "—"
    // are the designed pre-start/empty state, never a blank hero.
    renderHeroInstruments({ pre: preC });
    // #1379: the fingerprint is independent of the character sheet — it renders
    // from its own endpoint even in the empty / pre-start state (a warming-up mark).
    renderFingerprint();
    $(".panel").setAttribute("aria-busy", "false");
  }
}

// #931 — the pre-start verdict line, shared by the loaded and empty paths.
// T−N, quiet confidence, and the concrete anchor: the first baseline weigh-in.
function preStartLine(pre) {
  const dow = escapeHTML(pre.startDow);
  return `<span class="mark">&rsaquo;</span> T&minus;${pre.daysUntil} day${pre.daysUntil === 1 ? "" : "s"}. ` +
    `The instruments are on; the experiment starts ${dow}. First baseline: ${dow}'s weigh-in.`;
}

function escapeHTML(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Phase 4: the chronicle installment that narrates a given date = the soonest week
// ending on/after it (mirrors the timeline's postFor). Null-safe; decorative.
function nearestPost(pj, date) {
  const arr = (pj && pj.posts) || [];
  let best = null;
  for (const p of arr) { if (!p.date) continue; if (p.date >= date && (!best || p.date < best.date)) best = p; }
  return best || arr[0] || null;
}

/* ── #1088: time-travel scopes to the CURRENT cycle ─────────────────────────
   The scrub floor is the current experiment genesis, derived at RUNTIME:
   payload-first (/api/snapshot — top-level start_date pre-start, else
   journey.started_date), with the client GENESIS_ISO (coach_popover.js, the
   single swept client literal) as the boot fallback. Never a per-cycle literal
   here — the old hardcoded cycle-1 floor (April 2026) deliberately spanned all
   cycles, but it dropped readers into prior-cycle data with no framing, and a stranded
   genesis literal is exactly what has broken on past re-anchors. Prior cycles
   are simply out of range for now; an explicit "archive · cycle N" replay mode
   could return later. Pre-genesis (staged reset, #931) the current cycle has
   no past mornings yet, so the whole control hides rather than render an
   empty/broken slider. configureScrub() is re-entrant: load() re-calls it when
   the API's genesis differs from the client fallback (a cached JS bundle
   lagging a re-anchor).                                                      */
const scrubState = { genesis: null, t0: NaN, days: 1 };

function configureScrub(genesisISO) {
  const iso = /^\d{4}-\d{2}-\d{2}$/.test(genesisISO || "") ? genesisISO : GENESIS_ISO;
  if (iso === scrubState.genesis) return;
  const inp = document.querySelector("[data-scrub]");
  if (!inp) return;
  const wrap = inp.closest(".scrub-wrap");
  const slider = document.querySelector("[data-scrub-days]");
  const lab = document.querySelector("[data-scrub-label]");
  const today = new Date().toISOString().slice(0, 10);
  if (iso >= today) {
    // Day 1 or pre-start: nothing behind today inside this cycle — hide, don't break.
    if (wrap) wrap.hidden = true;
    return;
  }
  scrubState.genesis = iso;
  scrubState.t0 = Date.parse(`${iso}T12:00:00`);
  scrubState.days = Math.max(1, Math.round((Date.parse(`${today}T12:00:00`) - scrubState.t0) / 86400000));
  if (wrap) wrap.hidden = false;
  inp.max = today;
  inp.min = iso;
  if (!slider || !lab) return;
  slider.max = String(scrubState.days);
  const fromUrl = new URLSearchParams(location.search).get("date");
  const cur = fromUrl && /^\d{4}-\d{2}-\d{2}$/.test(fromUrl) && fromUrl >= iso ? fromUrl : today;
  slider.value = String(Math.max(0, Math.min(scrubState.days, Math.round((Date.parse(`${cur}T12:00:00`) - scrubState.t0) / 86400000))));
  lab.textContent = cur === today ? "today" : cur;
  slider.hidden = false;
  lab.hidden = false;
}

function wireScrub() {
  const inp = document.querySelector("[data-scrub]");
  if (!inp) return;
  const today = new Date().toISOString().slice(0, 10);
  const fromUrl = new URLSearchParams(location.search).get("date");
  // A pre-genesis deep link (a prior-cycle URL) doesn't pre-fill the input —
  // the boot loader falls back to today's cockpit for those (see module foot) —
  // and the URL is cleaned so the address bar doesn't claim a date we won't show.
  if (fromUrl && fromUrl >= GENESIS_ISO) inp.value = fromUrl;
  else if (fromUrl) { try { history.replaceState({}, "", "/cockpit/"); } catch (e) {} }
  const go = (d) => {
    const url = d && d < today ? `/cockpit/?date=${d}` : "/cockpit/";
    try { history.replaceState({}, "", url); } catch (e) {}
    if (d && d < today) load(d);
    else { inp.value = ""; load(); }
  };
  inp.addEventListener("change", () => go(inp.value));

  // uplevel P4: the raw date input was the least-elite element on the flagship
  // instrument. A day-slider over the cycle's real span (min = the current
  // genesis) makes time-travel a drag, not a form fill. Debounced so scrubbing
  // doesn't hammer the API; the date input stays as the precise/accessible path.
  const slider = document.querySelector("[data-scrub-days]");
  const lab = document.querySelector("[data-scrub-label]");
  if (slider && lab) {
    let deb = null;
    slider.addEventListener("input", () => {
      if (!scrubState.genesis) return; // hidden pre-genesis; nothing to scrub
      const d = new Date(scrubState.t0 + Number(slider.value) * 86400000).toISOString().slice(0, 10);
      lab.textContent = d === today ? "today" : d;
      clearTimeout(deb);
      deb = setTimeout(() => { inp.value = d === today ? "" : d; go(d === today ? "" : d); }, 350);
    });
  }
  configureScrub(GENESIS_ISO);
}

// #4189: the owner's four-word box — renders ONLY from his signed #note=<day>.<token> link; a reader's
// cockpit is untouched (no element, no request). Fail-soft: the cockpit never breaks on it.
try { mountMorningNoteBox({ doc: document, loc: location, hist: history, anchor: $(".cockpit-hero") }); } catch (e) {}
wireScope();
initTheme();
wireFirstRun();
wireScrub();
{ const sl = bind("scopeLabel"); if (sl) sl.textContent = "today"; } // #4182: the node may be absent
const _deepDate = new URLSearchParams(location.search).get("date");
// #2672: a shared /cockpit/?scope=week must OPEN on that scope. Seed the history
// entry so the first Back has somewhere to return to, then apply it — `applyScope`
// runs the same render the click path does, so there is no second code path to drift.
// A ?date= deep link keeps precedence: time travel is a scope of its own.
const _deepScope = scopeFromUrl();
if (_deepScope && _deepScope !== "today" && !_deepDate) {
  try { history.replaceState({ scope: _deepScope }, "", urlForScope(_deepScope)); } catch (e) {}
  applyScope(_deepScope);
} else {
  // #1088: pre-genesis deep links (prior-cycle URLs) fall back to today's cockpit —
  // time travel is scoped to the current cycle.
  load(_deepDate && /^\d{4}-\d{2}-\d{2}$/.test(_deepDate) && _deepDate >= GENESIS_ISO ? _deepDate : undefined);
}

// Build stamp — muted deploy fingerprint in the footer (apples-to-apples in QA). Reads
// the <meta name="build"> the deploy script injects; no-op locally where it's absent.
(function () {
  try {
    const m = document.querySelector('meta[name="build"]');
    const foot = document.querySelector(".site-foot") || document.querySelector(".cockpit-foot");
    if (!m || !m.content || !foot) return;
    const s = document.createElement("span");
    s.className = "build-stamp label";
    s.textContent = "build " + m.content.split(" ")[0];
    s.title = m.content;
    foot.appendChild(s);
  } catch (e) {}
})();

/* ── #406/#1101: the sync strip — "measured, live" made checkable ────────────
   EVERY registry source from /api/last_sync (#1101 — a stale or paused source
   is visible, never masked; the old single-source "freshest" marker is gone). Each
   source renders its best honest evidence: a ticking "ago" from the REAL
   ingestion write stamp (precision "instant"), a day-level "ago" when only the
   day-granular DATE key exists (precision "day" — never implied minutes),
   "paused" for an intentionally-off pipe, or "—" when nothing was ever written.
   The "ago" text ticks client-side every 30s; the data re-fetches every 5
   minutes. The pulse dot glows ONLY when a pipe wrote within ITS OWN
   registry-derived freshness window (#589 — data-fresh-ts + data-fresh-window
   hand off to motion.js's shared wireFreshness() primitive; nothing is animated
   to imply data that isn't there); stale states render truthfully ("9h ago"). */
let _sync = null;
let _syncSkewMs = 0;

function _agoText(iso) {
  const ms = Date.now() + _syncSkewMs - Date.parse(iso);
  if (!Number.isFinite(ms)) return "";
  const m = Math.floor(ms / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

function _dayAgoText(iso) {
  // Day-granular sources: honest day-level wording only — "16h ago" off a
  // midnight-anchored DATE key would imply an instant the pipe never stamped.
  const ms = Date.now() + _syncSkewMs - Date.parse(iso);
  if (!Number.isFinite(ms)) return "";
  const d = Math.floor(ms / 86400000);
  return d < 1 ? "today" : `${d}d ago`;
}

function _syncAgo(s) {
  if (s.status === "paused") return "paused";
  const ts = s.last_seen || s.last_write; // last_write fallback: renders sanely against a not-yet-redeployed API
  if (!ts) return "—";
  return s.precision === "day" ? _dayAgoText(ts) : _agoText(ts);
}

function renderSyncLine() {
  const el = bind("syncline");
  if (!el) return;
  const srcs = (_sync && _sync.sources) || [];
  if (!srcs.length) { el.hidden = true; return; }
  el.innerHTML = srcs.map((s) => {
    const windowS = Number.isFinite(Number(s.stale_hours)) ? Math.round(Number(s.stale_hours) * 3600) : "";
    return `<span class="sync-src"><span class="sync-dot fr-dot" data-fresh-ts="${escapeHTML(s.last_seen || s.last_write || "")}" data-fresh-window="${windowS}" aria-hidden="true"></span>` +
      `${escapeHTML(s.label)} <span class="sync-ago num">${escapeHTML(_syncAgo(s))}</span></span>`;
  }).join(`<span class="sync-sep" aria-hidden="true">·</span>`);
  el.hidden = false;
}

async function loadSync() {
  try {
    const d = await getJSON(`${API}/last_sync`);
    _sync = d;
    _syncSkewMs = d && d.server_now ? Date.parse(d.server_now) - Date.now() : 0;
  } catch (e) { _sync = null; }
  renderSyncLine();
}
loadSync();
setInterval(renderSyncLine, 30_000); // the "ago" ticks
setInterval(loadSync, 300_000);      // the data re-checks

/* ── #1375 RETIRED at the September 1st launch re-anchor (owner decision, Session O
   Phase D1). `loadAttemptLine()` rendered "Attempt #N — previous best: D days" into the
   cockpit hero's [data-bind="attempt"] node from /api/survival (+ /api/cycle_compare
   pre-start). Both the node and this renderer are gone: the cockpit is the live
   instrument for the run that is starting, not a scoreboard against earlier ones.
   /api/survival is unchanged and the same aliveDays semantics still drive
   /story/attempts/, which keeps the whole record — served at its URL, unlinked since #4182
   (owner ruling 2026-09-26: the cycle count is internal; the public frame is the day).
   NB: no ISO genesis literal in this comment, deliberately — cockpit.js is asserted free
   of them so a re-anchor sweep never has to rewrite this file (#1088). */
