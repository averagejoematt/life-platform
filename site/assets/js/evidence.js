/*
  evidence.js — the archive ROUTER (#581 split). Registry dispatch, shared head/hero/tabs/
  sidebar chrome, theme toggle and the one-line first-run strip (#4182) for the three archive
  pillars (/data/, /protocols/, /method/). Every actual readout lives in a per-family
  renderer module (evidence_*.js) imported below — this file only wires them up.

  Registry + start slug are embedded by scripts/v4_build_evidence.py as a
  non-executable JSON island (#3048 — the hardened CSP has no 'unsafe-inline'):
    <script type="application/json" id="page-data">
      {registry: [{slug,title,blurb,group,mode,endpoint,root,legacy,editorial}],
       start, base, door, title, judge_calibration?}
    </script>
  The old window.__*__ globals remain as fallbacks for any stale cached shell.
*/
import { pageData } from "/assets/js/page_data.js";
import { initTheme } from "/assets/js/theme.js";
import { stampGenesis } from "/assets/js/coach_popover.js"; // #949 — the cross-site Day-N anchor / pre-start countdown
import { domainIcon } from "/assets/js/icons.js";
import { mountAsk } from "/assets/js/ask.js";
import { pausedByMode, refreshPaused } from "/assets/js/coach_asof.js";
import { esc, getJSON, tryJSON, isBad, sec, empty, note } from "/assets/js/evidence_shared.js";
import { indexRegistry, resolveSlugFromPath } from "/assets/js/evidence_router.js";
import { enhanceProvenance } from "/assets/js/provenance_popover.js";
import { renderSupplements, renderLabs, renderPhysical, renderTraining, physicalFold, trainingFold, labsFold } from "/assets/js/evidence_body.js";
import { wireCharacter, renderCharacter, renderBadges } from "/assets/js/evidence_character.js";
import { wireDataFigure, moveTrendMarker } from "/assets/js/evidence_datafigure.js";
import { renderDiscoveries, renderGenome, renderChallenges, renderProtocols, renderExperiments, wireChallenges, wireExperiments, wireDiscoveries } from "/assets/js/evidence_discovery.js";
import { renderHabits, renderLedger } from "/assets/js/evidence_habits.js";
import { renderResults, renderPostmortems, renderSurvival, renderVoiceFidelity, renderScenarios, renderWrong, renderCycles, renderCorrelations, renderCalibration, renderPredictions, renderBenchmarks } from "/assets/js/evidence_intelligence.js";
import { renderBoard, renderPlatform, renderState, renderCost, renderData, renderTools, renderInference, renderReceipts, renderPipeline, renderAsk, renderExplorer, renderVerify, renderGeneric, ASK_CHIPS } from "/assets/js/evidence_meta.js";
import { renderNutrition, renderGlucose, nutritionFold } from "/assets/js/evidence_nutrition.js";
import { renderReading } from "/assets/js/evidence_reading.js";
import { renderWall } from "/assets/js/evidence_wall.js"; // #1379 — the all-attempts fingerprint field
import { renderSleep, renderMind, renderVices, sleepFold } from "/assets/js/evidence_sleep.js";
import { renderPulse } from "/assets/js/evidence_vitals.js";
import { renderAutonomic, renderZone2 } from "/assets/js/evidence_autonomic.js";
import { mountSectionToc } from "/assets/js/section_toc.js";
import { mountOrientStrip } from "/assets/js/orient.js"; // #4182 — the one-line strip
import { dayInWords } from "/assets/js/entry_age.js"; // #4182 D5 — the ONE prose date formatter fold sentences use

const PAGE_DATA = pageData();

const REG = PAGE_DATA.registry || window.__EVIDENCE_REGISTRY__ || [];

// BYSLUG keeps EVERY entry — an unlisted topic's direct URL (/data/ledger/) must
// still route + render. Only the menu surfaces below use the LISTED view (#1109).
// #1109: entries flagged `unlisted` in the build registry are deliberately off the
// tile rail, the group tabs and the "all N topics" count — footer/direct-URL only.
// Indexing is a pure function split into evidence_router.js (#1431) — no behavior
// change, just so the router mapping is unit-testable without evidence.js's DOM
// side effects (initTheme/buildTabs/renderCenter all run at import time below).
const { BYSLUG, LISTED, GROUPS } = indexRegistry(REG);

// v5: one engine serves three archive pillars (/data/, /protocols/, /method/).
// The builder sets the route base + door label per page; defaults keep the
// legacy /data/ door working if a page omits them.
export const BASE = PAGE_DATA.base || window.__ARCHIVE_BASE__ || "/data/";

const DOOR = PAGE_DATA.door || window.__ARCHIVE_DOOR__ || "evidence";

// #802 (R22-CONTENT-03): honest "refresh paused" disclosure for a coach's
// analysis, disclosed only when it's noteworthy — budget_guard paused this
// coach's regeneration (tier >= 2), or the served read is >48h old.
function coachRefreshNote(generatedAt, paused, byMode) {
  const d = generatedAt ? new Date(generatedAt) : null;
  const valid = d && !isNaN(d.getTime());
  const date = valid ? d.toLocaleDateString("en-US", { timeZone: "America/Los_Angeles", month: "short", day: "numeric" }) : "";
  if (paused) return date ? `written ${date} — ${refreshPaused(byMode)}` : refreshPaused(byMode);
  if (valid && (Date.now() - d.getTime()) / 36e5 > 48) return `written ${date} — next refresh pending`;
  return "";
}

const DOORTITLE = PAGE_DATA.title || window.__ARCHIVE_TITLE__ || "Evidence";

const slugFromPath = () => resolveSlugFromPath(location.pathname);

const RENDERERS = {
  vitals: renderPulse, autonomic: renderAutonomic, zone2: renderZone2, supplements: renderSupplements, labs: renderLabs, physical: renderPhysical, training: renderTraining, nutrition: renderNutrition, glucose: renderGlucose, sleep: renderSleep, mind: renderMind, reading: renderReading, vices: renderVices, ledger: renderLedger, discoveries: renderDiscoveries, biology: renderGenome, challenges: renderChallenges, protocols: renderProtocols, experiments: renderExperiments, habits: renderHabits, board: renderBoard, platform: renderPlatform, state: renderState, cost: renderCost, data: renderData, pipeline: renderPipeline, results: renderResults, tools: renderTools, ask: renderAsk, cycles: renderCycles, inference: renderInference, receipts: renderReceipts, wrong: renderWrong, survival: renderSurvival, postmortems: renderPostmortems, voicefidelity: renderVoiceFidelity, explorer: renderExplorer, verify: renderVerify, intelligence: renderCorrelations, predictions: renderPredictions, calibration: renderCalibration, benchmarks: renderBenchmarks, character: renderCharacter, badges: renderBadges, scenarios: renderScenarios, wall: renderWall };

const WIRE = {
  ask: () => {
    const mount = document.querySelector("[data-ask-mount]");
    if (!mount) return;
    mountAsk(mount, {
      chips: ASK_CHIPS,
      note: "Answers are AI-generated from the published data — correlative, never medical advice. Rate-limited (5/hour), and may be paused by the budget guard.",
    });
  },
  board: () => {
    const picks = [...document.querySelectorAll(".coach-pick")];
    if (!picks.length) return;
    const load = async (btn) => {
      picks.forEach((p) => p.classList.toggle("is-active", p === btn));
      const id = btn.dataset.coach, name = btn.dataset.name, title = btn.dataset.title;
      const out = document.querySelector("[data-board-read]");
      out.innerHTML = `<p class="rd-archive"><span class="shimmer">Reading ${esc(name)}…</span></p>`;
      const [an, tl] = await Promise.all([tryJSON(`/api/coach_analysis?domain=${encodeURIComponent(id)}`), tryJSON(`/api/coach_timeline?coach_id=${encodeURIComponent(id)}`)]);
      // #2972: the board is a READER surface — render only the public-audience read
      // (third person about the experiment, audience-guarded server-side). Never fall
      // back to `an.analysis`: that is the coaching register, written TO Matthew.
      const analysis = an && an.public_read; const ms = (tl && tl.milestones) || [];
      const refreshNote = an ? coachRefreshNote(an.generated_at, !!an.regeneration_paused, pausedByMode(an)) : "";
      out.innerHTML = `<div class="coach-detail"><p class="dx-kicker label">${esc(title)} · ${esc(name)}</p>` +
        (analysis && !isBad(analysis) ? `<p class="rd-prose">${esc(analysis)}</p>` : `<p class="rd-archive">${esc(name)}'s read posts here as data in their domain accrues.</p>`) +
        (refreshNote ? `<p class="rd-meta label">${esc(refreshNote)}</p>` : "") +
        (ms.length ? sec("Track record", `<ul class="coach-tl">${ms.slice(0, 12).map((m) => `<li><span class="label">${esc(String(m.date || "").slice(0, 10))}</span> ${esc(m.title || m.text || m.note || "")}</li>`).join("")}</ul>`) : "") +
        `</div>`;
    };
    picks.forEach((b) => b.addEventListener("click", () => load(b)));
    const start = picks.find((p) => p.dataset.coach === "training") || picks[0]; // open the lifting coach first
    if (start) load(start);
  },
  results: () => wireDataFigure(),
  character: wireCharacter,
  // Reader participation switch-on (2026-07): votes/follows/check-ins/suggestions/
  // findings, all against the already-live, already-rate-limited write endpoints.
  challenges: () => wireChallenges(),
  experiments: () => wireExperiments(),
  discoveries: () => wireDiscoveries(),
  physical: () => {
    // P0.2 — silhouette scrubs the trend marker in lockstep; P4 adds the inverse:
    // hovering the weight chart drives the silhouette to that day's weigh-in.
    // Fire-and-forget both ways — a failure in the link never breaks either.
    const dfRender = wireDataFigure(moveTrendMarker);
    if (dfRender) {
      document.addEventListener("chart:point", (e) => {
        try {
          if (!e.target.closest || !e.target.closest(".wt-chart")) return;
          const w = Number(e.detail && e.detail.v);
          if (Number.isFinite(w)) dfRender(w);
        } catch (err) { /* decorative link */ }
      });
    }
  },
};

const $ = (s) => document.querySelector(s);

// #1015 — the deepest readouts (~19 screens for labs, ~15 for character at 390px)
// get the sticky mobile section-TOC (section_toc.js). Allowlisted: the other
// topics are shallow enough to thumb-scroll, and the /data/ hub keeps its rail.
// #4182: labs left the set — its readout opens on the flagged rows with the full panel
// collapsed, so it is no longer a deep page.
const TOC_SLUGS = new Set(["character"]);

let current = PAGE_DATA.start || window.__START_SLUG__ || (LISTED[0] && LISTED[0].slug);

function buildTabs() {
  const g = BYSLUG[current] ? BYSLUG[current].group : GROUPS[0];
  $("[data-tabs]").innerHTML = GROUPS.map((grp) => `<button class="ev-tab ${grp === g ? "is-active" : ""}" data-group="${esc(grp)}">${esc(grp)}</button>`).join("");
  document.querySelectorAll(".ev-tab").forEach((b) => b.addEventListener("click", () => { const grp = b.dataset.group; const first = LISTED.find((t) => t.group === grp); if (first) select(first.slug); }));
}

/* #1014 — tiles are REAL anchors (open-in-new-tab / long-press / crawl all work);
   an unmodified left-click is intercepted for the no-reload master-detail swap. */
const tileHTML = (t) =>
  `<a class="ev-tile ${t.slug === current ? "is-active" : ""}" href="${esc(BASE + t.slug + "/")}" data-slug="${esc(t.slug)}"${t.slug === current ? ' aria-current="page"' : ""}><span class="ev-tile-t">${domainIcon(t.slug, { cls: "dom-ico" })}${esc(t.title)}</span><span class="ev-tile-b">${esc(t.blurb)}</span></a>`;

/* #4182 — the page you are on is always the active tile. An UNLISTED topic's own URL
   (/protocols/ lands on the supplements readout, which the 25-page reach set took off
   the rail as a duplicate tile) used to render a rail with NOTHING active — and at
   ≤600, where the rail collapses to the active tile, an empty chip. The current topic
   joins its group's tiles (first) on its own page only; it is never added to the
   "All N topics" count and never appears on any other page. */
function railTiles(grp) {
  const tiles = LISTED.filter((t) => t.group === grp);
  const cur = BYSLUG[current];
  return cur && cur.unlisted && cur.group === grp ? [cur, ...tiles] : tiles;
}

let listOpen = false; // #1014 — the rail's full-index view (mobile wayfinding)

function buildSide() {
  const side = $("[data-side]");
  const g = BYSLUG[current] ? BYSLUG[current].group : GROUPS[0];
  side.classList.toggle("is-list", listOpen);
  side.innerHTML = listOpen
    ? GROUPS.map((grp) => `<p class="ev-side-h label">${esc(grp)}</p>` + railTiles(grp).map(tileHTML).join("")).join("")
    : railTiles(g).map(tileHTML).join("");
  side.querySelectorAll(".ev-tile").forEach((a) => a.addEventListener("click", (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return; // let the browser do link things
    // #1392: an external entry (e.g. The Mirror) is a curated page, not an archive
    // slug — there is no renderer for it here, so follow the link for real.
    if (BYSLUG[a.dataset.slug] && BYSLUG[a.dataset.slug].external) return;
    e.preventDefault();
    if (listOpen) setList(false);
    select(a.dataset.slug);
  }));
  // Keep the active tile in view when the rail is a horizontal swipe strip.
  const act = side.querySelector(".is-active");
  if (act && !listOpen && side.scrollWidth > side.clientWidth) side.scrollLeft = Math.max(0, act.offsetLeft - 16);
  updateRailPos();
}

/* ── #1014: rail wayfinding — index/count readout + a list-view toggle ────────
   The swipe rail hides most of a 16–29 topic tree behind blind horizontal
   scrolling (measured 2,044px on /data/, 2,728px on /method/ in a 355px window).
   This mounts, on mobile only (CSS-gated at the 820 boundary), a bar above the
   rail: a "k / n" position readout, and an "all N topics" toggle that flips the
   rail into a vertical, group-labelled index of EVERY topic — so any subpage is
   two taps from the hub. Injected from JS (like the first-run card) so the
   generated shells need no rebuild. */
function setList(open) {
  listOpen = open;
  const btn = document.querySelector("[data-railtoggle]");
  if (btn) {
    btn.setAttribute("aria-expanded", String(open));
    btn.querySelector("[data-railtoggle-label]").textContent = open ? "Close the list" : `All ${LISTED.length} topics`;
  }
  buildSide();
}

function updateRailPos() {
  const side = $("[data-side]"), out = document.querySelector("[data-railpos]");
  if (!side || !out) return;
  const tiles = side.querySelectorAll(".ev-tile");
  const n = tiles.length;
  if (!n || listOpen || side.scrollWidth <= side.clientWidth + 8) { out.textContent = ""; return; }
  // First tile whose midpoint is inside the strip, measured strip-relative
  // (offsetLeft is offsetParent-relative — the static rail's parent, not the strip).
  const left = side.getBoundingClientRect().left;
  let idx = 0;
  for (let i = 0; i < n; i++) { const r = tiles[i].getBoundingClientRect(); if (r.left - left + r.width / 2 > 0) { idx = i; break; } }
  out.textContent = `${idx + 1} / ${n}`;
}

function mountRailbar() {
  const side = $("[data-side]");
  if (!side || LISTED.length < 2 || document.querySelector("[data-railbar]")) return;
  if (!side.id) side.id = "ev-topics";
  const bar = document.createElement("div");
  bar.className = "ev-railbar";
  bar.setAttribute("data-railbar", "");
  bar.innerHTML = `<button class="ev-railbar-toggle" type="button" data-railtoggle aria-expanded="false" aria-controls="${side.id}"><span data-railtoggle-label>All ${LISTED.length} topics</span></button><span class="ev-railbar-pos" data-railpos aria-hidden="true"></span>`;
  side.insertAdjacentElement("beforebegin", bar);
  bar.querySelector("[data-railtoggle]").addEventListener("click", () => setList(!listOpen));
  let raf = 0;
  side.addEventListener("scroll", () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; updateRailPos(); }); }, { passive: true });
  window.addEventListener("resize", updateRailPos);
}

// Loading skeleton (#1019) — a design-system shimmer sketch of the readout
// anatomy (stat row · chart · prose lines), swapped in synchronously on every
// topic tap so a slow endpoint never reads as a broken page. Styles: evidence.css.
const skeletonReadout = () =>
  `<div class="sk" role="status" aria-label="Loading">` +
  `<div class="sk-stats" aria-hidden="true">${'<span class="sk-b sk-stat"></span>'.repeat(4)}</div>` +
  `<span class="sk-b sk-chart" aria-hidden="true"></span>` +
  `<span class="sk-b sk-line" aria-hidden="true"></span><span class="sk-b sk-line sk-line--short" aria-hidden="true"></span></div>`;

let renderSeq = 0; // rapid topic taps race their async renders — only the latest may paint

/* The width below which the topic nav STACKS ABOVE the readout instead of sitting
   beside it — the same boundary evidence.css switches .ev-layout on
   (`@media (max-width: 820px)` / `@media (min-width: 821px)`). It is the
   DESIGN_SYSTEM_V5 §10.1 token 820, spelled exactly: the old literal here was 819,
   a rogue breakpoint that no CSS rule used and that scripts/check_css_tokens.py
   could not see because its §10.1 sweep never read JS (#3542 extends it). */
const NAV_STACKS_MQ = "(max-width: 820px)";

/* #3542 (DES-1): `scrollToTop` is the USER-INITIATED flag. renderCenter used to pull
   the viewport down to the readout on every mobile render — including the initial
   route — so on a phone every archive shell scrolled itself past its own hero, intro
   and tabs on FIRST PAINT with no input at all (measured: /data/physical/ scrollY
   0 → 1297 between 200ms and 800ms at 390x844), while the page's own orientation copy
   promised "no page jumps". Only select(slug, push=true) — a tap on a topic tile/tab —
   passes true. Initial render and popstate never do (the browser owns history scroll
   restoration). */
async function renderCenter({ scrollToTop = false } = {}) {
  const my = ++renderSeq;
  const t = BYSLUG[current]; if (!t) return;
  const main = $("[data-main]");
  main.dataset.slug = t.slug; // #4182 D5 — so CSS can target one topic's landing view (the /protocols/ fold-height fix) without a client-side class hack
  main.querySelector("[data-crumb]").innerHTML = `${esc(DOOR)} / ${esc(t.slug)}`;
  { const _ti = main.querySelector("[data-title]"); _ti.innerHTML = domainIcon(t.slug, { cls: "dom-ico dom-ico-lead" }) + esc(t.title); }
  // #4035: an unconditional overwrite here discarded the server's already-glossed
  // topic-lede (v4_glossary.py wraps its first-appearance terms in `<abbr
  // class="gloss">` at build time) on EVERY render, including the initial page
  // load — the newcomer's actual first screen. Only touch the DOM when the topic
  // actually changed (flattened text differs from the incoming plain blurb); a
  // same-topic render — first paint, or a re-select of the current slug — leaves
  // the server-rendered markup (and its gloss wraps) untouched. A genuine client-
  // side topic switch still gets plain text — no client-side glossing, by design
  // (see v4_glossary.py's module docstring on the declared JSON-tile residual).
  { const be = main.querySelector("[data-blurb]"); if (be.textContent.trim() !== String(t.blurb || "").trim()) be.textContent = t.blurb; }
  const ro = main.querySelector("[data-readout]");
  const deeper = main.querySelector("[data-deeper]");
  { const staleToc = main.querySelector(".stoc"); if (staleToc) staleToc.remove(); } // #1015 — never carry a TOC across topics
  deeper.innerHTML = "";   // no link-outs to /legacy — everything lives inline in v4 now
  if (t.mode !== "data" || !t.endpoint) renderFold(t, Promise.resolve(null), my); // clears a previous topic's fold
  if (t.mode === "editorial") { ro.innerHTML = t.editorial || empty("—"); return; }
  if (t.mode === "interactive") { ro.innerHTML = (RENDERERS[t.slug] || renderGeneric)({}, t); if (WIRE[t.slug]) WIRE[t.slug](); enhanceProvenance(ro); return; }
  if (t.mode !== "data" || !t.endpoint) { ro.innerHTML = empty(t.archive_note || "This section lives in the archive while it's rebuilt."); return; }
  ro.innerHTML = skeletonReadout();
  const dataP = getJSON(t.endpoint);
  renderFold(t, dataP.catch(() => null), my);
  try {
    const data = await dataP; const fn = RENDERERS[t.slug] || renderGeneric; const html = await fn(data, t);
    if (my !== renderSeq) return; // superseded by a newer topic selection
    ro.innerHTML = html && html.trim() ? html : empty("No data published for this section yet."); if (WIRE[t.slug]) WIRE[t.slug](); enhanceProvenance(ro);
    if (TOC_SLUGS.has(t.slug)) mountSectionToc(main, { content: ro, before: ro }); // #1015 — after the race guard, never on a superseded paint
  } catch (e) { if (my === renderSeq) ro.innerHTML = empty("This readout couldn't load its data just now. The preserved view is linked below."); }
  // Only pull the viewport to the readout on MOBILE (the nav stacks above the
  // content there). On desktop the readout sits beside the sticky nav, so a smooth
  // scroll-to-top just fights the user's own scrolling — the "freezing / pulling
  // up" bug. Respect reduced-motion.
  if (scrollToTop && matchMedia(NAV_STACKS_MQ).matches) {
    const smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    main.scrollIntoView({ block: "start", behavior: smooth ? "smooth" : "auto" });
  }
}

function select(slug, push = true) {
  if (!BYSLUG[slug] || BYSLUG[slug].external) return; // external pages navigate for real (#1392)
  current = slug;
  if (push) history.pushState({ slug }, "", `${BASE}${slug}/`);
  document.title = `${BYSLUG[slug].title} — The ${DOORTITLE} — averagejoematt`;
  buildTabs(); buildSide(); renderCenter({ scrollToTop: push === true });
}
window.addEventListener("popstate", (e) => { const slug = (e.state && e.state.slug) || slugFromPath() || (LISTED[0] && LISTED[0].slug); current = BYSLUG[slug] ? slug : current; buildTabs(); buildSide(); renderCenter(); });


/* ── First-run orientation → one line (#4182, panel ruling 2(v)) ─────────────
   The Data door used to open on a full-viewport "NEW HERE?" card — on a 390px phone
   the topic's own content started ~1.4 viewports down (B1 newcomer audit, 2026-09-25).
   It is now one dismissible line under the kicker, same localStorage key (a reader who
   dismissed the card never sees the strip). The card's three definitions move INLINE
   onto the hero promise, where the reader first meets the words: "Correlative" (N=1 —
   a pattern in one life, not proof of cause), "read-only" (the real numbers, not
   medical advice) and "flagged when thin" (what "preliminary" means). Injected from JS
   so the generated shells need no rebuild; scoped to the Data door, as before. */

const INTRO_KEY = "ajm-data-intro-v1";

// #4182: the promise now reads in plain words ("Weight, sleep, training, eating, blood
// tests — what his devices and apps record."), so the three inline definitions the card
// carried ("Correlative", "read-only", "flagged when thin") have no term left to sit on.
// "Not medical advice" moved to where it binds — the bloodwork readout's note.
function wireFirstRun() {
  if (DOOR !== "data") return;
  const hero = $(".page-hero");
  mountOrientStrip({ key: INTRO_KEY, what: "his numbers", anchor: hero && hero.querySelector(".ph-kicker") });
}

/* ── The fold (#4182, A-grade rubric 2/4/5/6) ────────────────────────────────
   One served fact with its date, in the first screen at 390px: a short paragraph above
   the tile rail, ONE "Data through <day>" line (the day in words via dayInWords — the
   one prose formatter; >48 h old says how old), and the Data door's return trigger. Each topic
   module owns its own fold builder next to its renderer (the SAME payload, fetched once
   — renderCenter hands the endpoint's promise over); the hub and /data/physical/ read
   /api/journey. A topic without a fold, or a failed fetch, leaves the slot empty —
   never a template with holes. */
const FOLDS = {
  physical: async () => physicalFold(location.pathname === BASE),
  sleep: async (data) => sleepFold(data),
  training: async (data) => trainingFold(data, await tryJSON("/api/workouts")),
  nutrition: async (data) => nutritionFold(data, await tryJSON("/api/meal_glucose")),
  labs: async (data) => labsFold(data),
};
// The Data door's return trigger. "Most mornings", not "every": the weight cadence the
// API serves is ~5 weigh-ins a week, and no labs payload carries a next draw date.
const DATA_RETURN = "He weighs in most mornings · no blood test scheduled";

export function throughLine(ymd, today) {
  const day = dayInWords(ymd);
  if (!day) return "";
  const age = Math.round((Date.parse(today) - Date.parse(ymd)) / 86400000);
  return `Data through ${day}${Number.isFinite(age) && age >= 2 ? ` — ${age} days ago` : ""}`;
}

function foldSlot() {
  let el = document.querySelector("[data-fold]");
  if (el || DOOR !== "data") return el;
  const hero = $(".page-hero");
  if (!hero) return null;
  el = document.createElement("section");
  el.className = "ev-fold";
  el.setAttribute("data-fold", "");
  el.setAttribute("aria-label", "In short");
  el.hidden = true;
  hero.insertAdjacentElement("afterend", el);
  return el;
}

async function renderFold(t, dataP, seq) {
  const el = foldSlot();
  if (!el) return;
  const build = FOLDS[t.slug];
  if (!build) { el.hidden = true; el.innerHTML = ""; return; }
  el.hidden = false;
  el.classList.add("is-loading");
  let f = null;
  try { const data = await dataP; f = await build(data); } catch (e) { f = null; }
  if (seq !== renderSeq) return; // a newer topic owns the slot
  el.classList.remove("is-loading");
  if (!f || !f.text) { el.hidden = true; el.innerHTML = ""; return; }
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/Los_Angeles" });
  const through = f.through ? throughLine(f.through, today) : "";
  el.innerHTML = `<p class="ev-fold-k label">${esc(t.title)}</p><p class="ev-fold-t">${esc(f.text)}</p>` +
    (through ? `<p class="ev-fold-through label">${esc(through)}</p>` : "") +
    `<p class="ev-fold-next label">${esc(DATA_RETURN)}</p>`;
}

initTheme();
wireFirstRun();
mountRailbar();   // #1014 — rail position readout + all-topics index (mobile)
buildTabs();
buildSide();
renderCenter();
stampGenesis();  // #949 — same Day-N anchor as every door; pre-start it reads as the countdown

// Build stamp — muted deploy fingerprint in the footer (apples-to-apples in QA). Reads
// the <meta name="build"> the deploy script injects; no-op locally where it's absent.
(function () {
  try {
    const m = document.querySelector('meta[name="build"]');
    const foot = document.querySelector(".site-foot");
    if (!m || !m.content || !foot) return;
    const s = document.createElement("span");
    s.className = "build-stamp label";
    s.textContent = "build " + m.content.split(" ")[0];
    s.title = m.content;
    foot.appendChild(s);
  } catch (e) {}
})();
