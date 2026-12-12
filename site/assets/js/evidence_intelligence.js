/*
  evidence_intelligence.js — the self-grading suite: results, post-mortems, the survival
  curve, the visitor mirror, scenario exploration, the wrong-page, and the correlation/
  calibration/prediction/benchmark readouts. Split out of evidence.js (#581) — no behavior
  change.
*/
import { pageData } from "/assets/js/page_data.js";
import { lineChart, dualWeight, nDots } from "/assets/js/charts.js";
import { evidenceBar } from "/assets/js/evidence_bar.js";
import { esc, tryJSON, has, fmt, ttl, fmtShort, todayPT, fig, figs, sec, empty, note, warmup } from "/assets/js/evidence_shared.js";
import { dataFigure } from "/assets/js/evidence_datafigure.js";
import { coachComparison } from "/assets/js/coach_comparison.js"; // #4585 — no coach count without what a simple guess scored
import { answersHTML, methodLine, shortHTML, v2Coach, v2Stratum } from "/assets/js/calibration_v2_words.js"; // owner 2026-11-09: calibration-v2 is the verdict

// #4780 — the "projected goal (80% range)" figure opts in to fmtShort's { yearIfNotCurrent }
// spelling, so a next-year window reads "Jul 2, 2027–Sep 18, 2027", never as past dates. The
// router calls renderResults(data, topic); `now` is a third, test-only argument.
export async function renderResults(d, _topic, { now = new Date() } = {}) { const _pd = (iso) => fmtShort(iso, { yearIfNotCurrent: true, now }); const j = d.journey || d; const wp = await tryJSON("/api/weight_progress"); const chart = sec("Weight trajectory", lineChart((wp && wp.weight_progress) || [], { valueKey: "weight_lbs", goal: j.goal_weight_lbs, unit: " lb", label: "Weight · recent readings", emptyMsg: "Weight trajectory fills as weigh-ins accrue." })); const lost = j.lost_lbs != null ? Number(j.lost_lbs) : null; const wdir = lost == null ? "" : (lost < -0.05 ? "up" : (Math.abs(lost) <= 0.05 ? "even" : "down")); const _wCap = (!j.last_weighin_date || String(j.last_weighin_date).slice(0, 10) === todayPT()) ? "today" : `latest · ${fmtShort(j.last_weighin_date)}`; return dataFigure(j) + chart + figs([lost != null && fig(dualWeight(Math.abs(lost), "lb"), wdir), j.current_weight_lbs != null && fig(dualWeight(j.current_weight_lbs, "lb"), _wCap), j.progress_pct != null && fig(fmt(j.progress_pct) + "%", "to goal"), (j.projected_goal_date_earliest && j.projected_goal_date_latest) ? fig(`${_pd(j.projected_goal_date_earliest)}–${_pd(j.projected_goal_date_latest)}`, "projected goal (80% range)", null, "ewma_forecast") : (j.projected_goal_date && fig(j.projected_goal_date, "projected goal", null, "ewma_forecast"))]) + `<p class="rd-archive">The headline outcome is weight, but the real results live in the mechanisms — see Experiments for what's confirmed, Bloodwork for what changed inside, and the Story for the arc.</p>` + note("Correlative projection — a range, not a promise."); }

// Post-mortems — what each closed cycle taught, derived live from the record.
export async function renderPostmortems(d) {
  const cc = await tryJSON("/api/cycle_compare");
  const byN = {};
  for (const c of (cc && cc.cycles) || []) byN[c.cycle] = c;
  const closed = (d.cycles || []).filter((c) => !c.is_current);
  // #2957: the live cycle is correctly excluded above — a post-mortem needs a death —
  // but on a page whose whole subject is "what each DEAD cycle taught," silent
  // exclusion reads as absence, not "still alive." The most recent card's own prose
  // can say "Restarted 2026-08-17 as cycle 14" and a reader has no signal that cycle
  // 14 is a live, ongoing thing rather than itself already closed like every card
  // above it (the live-cycle-as-closed class, #2958). `survival()` computes the
  // in-progress sentence for its own "day N · live" row off this SAME payload; reuse
  // its words here instead of re-deriving them, so the two pages can't disagree.
  const liveNote = d.in_progress_note ? `<p class="rd-archive">${esc(d.in_progress_note)}</p>` : "";
  if (!closed.length) return liveNote + empty("No closed cycles yet — post-mortems write themselves at each reset.");
  const cards = closed.map((c) => {
    const m = byN[c.cycle] || {};
    const fate = c.collapse_day ? `Engagement collapsed on day ${fmt(c.collapse_day)} — ${esc(d.collapse_definition || "")}.`
      : "Re-anchored while still engaged (administrative reset, not a collapse).";
    const next = (d.cycles || []).find((x) => x.cycle === c.cycle + 1);
    const changed = next ? `Restarted ${esc(next.genesis)} as cycle ${fmt(next.cycle)}.` : "";
    return sec(`Cycle ${fmt(c.cycle)} — ${esc(c.genesis)}, ${fmt(c.window_days)} days`,
      `<p class="rd-prose">${fate} Showed up ${fmt(c.engaged_days)} of ${fmt(c.window_days)} days.` +
      (m.weight_delta_lbs != null ? ` First-window weight: ${m.weight_delta_lbs > 0 ? "+" : ""}${fmt(m.weight_delta_lbs)} lb from ${fmt(m.weight_start_lbs)} lb.` : "") +
      (m.avg_recovery_pct != null ? ` Avg recovery ${fmt(m.avg_recovery_pct)}%.` : "") +
      (m.avg_sleep_hours != null ? ` Avg sleep ${fmt(m.avg_sleep_hours)}h.` : "") +
      ` ${changed}</p>` +
      `<p class="rd-meta label">strip: <span class="sv-strip">${esc(c.strip)}</span></p>`);
  }).join("");
  return cards + `<p class="correlative">Derived live from the engagement and comparison records — nothing curated, nothing deleted. The restarts are part of the experiment, not failures of it.</p>` + liveNote;
}

// The Survival Curve — engagement strips per cycle + loudly-caveated odds.
export function renderSurvival(d) {
  // #3549: null odds are the honest state until a prior cycle has been observed
  // at the horizon — render the counts that explain the dash, never "—%".
  const oddsFig = d.p_reach_30_pct != null
    ? fig(
        `${fmt(d.p_reach_30_pct)}%`,
        `odds of reaching day ${fmt(d.horizon_days)} · ${fmt(d.reached_horizon_n)} of ${fmt(d.n_prior_cycles)} prior cycles reached it`,
        Array.isArray(d.p_reach_30_ci95_pct) ? `95% CI ${fmt(d.p_reach_30_ci95_pct[0])}–${fmt(d.p_reach_30_ci95_pct[1])}%` : null,
      )
    : fig(
        "—",
        d.n_prior_cycles != null
          ? `odds of reaching day ${fmt(d.horizon_days)} · none of ${fmt(d.n_prior_cycles)} prior cycles reached it — no odds served`
          : `odds of reaching day ${fmt(d.horizon_days)}`,
      );
  const head = figs([
    oddsFig,
    fig(fmt(d.current_silent_days), "silent days right now"),
  ]);
  const rows = (d.cycles || []).map((c) => {
    const fate = c.is_current ? `day ${fmt(c.window_days)} · live`
      : c.collapse_day ? `collapsed day ${fmt(c.collapse_day)}`
      : c.censored ? "re-anchored while engaged" : "survived window";
    return `<tr class="${c.is_current ? "rd-flagmark" : c.collapse_day ? "rd-flag" : ""}"><td class="rd-name">cycle ${esc(String(c.cycle))}</td><td class="num">${esc(c.genesis)}</td><td class="sv-strip">${esc(c.strip)}</td><td class="num">${fmt(c.engaged_days)}/${fmt(c.window_days)}</td><td>${esc(fate)}</td></tr>`;
  }).join("");
  return head +
    sec("Engagement, day by day (█ showed up · — silent)", `<table class="rd-tbl"><thead><tr><th>cycle</th><th>genesis</th><th>the strip</th><th>engaged</th><th>fate</th></tr></thead><tbody>${rows}</tbody></table>`) +
    `<p class="rd-archive">Collapse = ${esc(d.collapse_definition || "")}. Method: ${esc(d.method || "")}</p>` +
    `<p class="correlative">${esc(d.note || "")} <span class="confidence conf-low">${esc(d.confidence || "")}</span></p>`;
}

// Voice-fidelity scoreboard (#545) — a blind panel guessing which of 8 coaches wrote
// a sample. #2957: `n` is `_load_cumulative_judgments` — every judgment ever scored,
// never reset at a restart (VOICEFIDELITY# is PHASE_TAXONOMY's cross_phase class).
// Unlabeled, "N=16" on Day 8 of a fresh cycle reads as this cycle's own count; it
// never is one. The producer ships `scope` (site_api_phase_frame.lifetime_scope())
// so the figure names its own window instead of leaving it to the reader to guess —
// the same fix calibration used for its career card, reused rather than re-invented.
export function renderVoiceFidelity(d) {
  if (!d || !(d.n > 0)) {
    return empty("No voice-fidelity panel has scored yet — the monthly blind judging fills in once the first sample completes.") +
      note((d && d.disclosure) || "Self-measured: a blind panel guesses which coach wrote a sample of their own real output.");
  }
  const scopeLabel = d.scope ? ` · ${esc(d.scope)}` : "";
  const head = figs([
    fig(fmt(d.n), `judgments${scopeLabel}`),
    d.correct != null && fig(fmt(d.correct), "correct"),
    d.accuracy_pct != null && fig(fmt(d.accuracy_pct) + "%", "accuracy"),
    d.chance_accuracy_pct != null && fig(fmt(d.chance_accuracy_pct) + "%", `chance accuracy · ${fmt(d.candidate_pool_size)}-coach roster`),
  ]);
  const rows = (d.coaches || []).map((c) =>
    `<tr><td class="rd-name">${esc(c.coach_id || "")}</td><td class="num">${fmt(c.correct)}/${fmt(c.n)}${scopeLabel}</td><td class="num">${c.accuracy_pct != null ? fmt(c.accuracy_pct) + "%" : "—"}</td><td>${esc(c.distinguishability || "—")}</td></tr>`
  ).join("");
  const table = rows ? sec("Per coach", `<table class="rd-tbl"><thead><tr><th>coach</th><th>correct/n</th><th>accuracy</th><th>distinguishability</th></tr></thead><tbody>${rows}</tbody></table>`) : "";
  const confusedNote = d.worst_confused_pair
    ? `<p class="rd-meta label">Most confused pair: ${esc((d.worst_confused_pair.coaches || []).join(" ↔ "))} (${fmt(d.worst_confused_pair.confusions)} mix-ups).</p>`
    : "";
  const runNote = d.run_month
    ? `<p class="rd-archive">Latest panel run: ${esc(d.run_month)}${d.updated_at ? ` (scored ${esc(String(d.updated_at).slice(0, 10))})` : ""} — the tally above is everything scored since this scoreboard began, not just that run.</p>`
    : "";
  return head + table + confusedNote + runNote +
    note(d.disclosure || "Self-measured: a blind panel guesses which coach wrote a sample of their own real output.");
}

// Scenario explorer (#550) — pick a kind of day, see the distribution of what
// historically FOLLOWED similar days. The anti-causal framing is the feature:
// what followed, never what it causes. All math is precomputed nightly
// (stats_core matching + block-bootstrap CIs); thin cells never arrive — the
// compute's effective-n gate hides them at the source.
export let _scnState = { data: null, pick: null };

export function _scnRow(metric, c) {
  const lo = Math.min(c.p25, c.comparison_mean), hi = Math.max(c.p75, c.comparison_mean);
  const span = (hi - lo) || 1, min = lo - span * 0.3, max = hi + span * 0.3;
  const W = 220, x = (v) => Math.max(0, Math.min(W, ((v - min) / (max - min)) * W));
  const ci = c.diff_ci95
    ? ` · vs other days ${c.diff > 0 ? "+" : ""}${fmt(c.diff)} [95% CI ${fmt(c.diff_ci95[0])}, ${fmt(c.diff_ci95[1])}]${c.ci_excludes_zero ? "" : " — could be nothing"}`
    : "";
  return `<div class="scn-row"><div class="scn-rowhead"><span class="label">${esc(c.label || metric)}</span>` +
    `<span class="scn-med num">${fmt(c.median)}${esc(c.unit || "")}</span>` +
    `<span class="label">median next day · n = ${fmt(c.n)} similar days (effective ${fmt(c.n_eff)})</span></div>` +
    `<svg viewBox="0 0 ${W} 22" class="scn-band" role="img" aria-label="${esc(c.label || metric)}: middle half ${fmt(c.p25)} to ${fmt(c.p75)}">` +
    `<line x1="0" x2="${W}" y1="11" y2="11" class="scn-axis"/>` +
    `<rect x="${x(c.p25).toFixed(1)}" y="6" width="${Math.max(2, x(c.p75) - x(c.p25)).toFixed(1)}" height="10" rx="2" class="scn-iqr"/>` +
    `<line x1="${x(c.median).toFixed(1)}" x2="${x(c.median).toFixed(1)}" y1="3" y2="19" class="scn-medline"/>` +
    `<line x1="${x(c.comparison_mean).toFixed(1)}" x2="${x(c.comparison_mean).toFixed(1)}" y1="6" y2="16" class="scn-base"/>` +
    `</svg><p class="scn-meta label">box = middle half of similar days · thin mark = other days' average (${fmt(c.comparison_mean)}${esc(c.unit || "")})${ci}</p></div>`;
}

export function _scnBody(lever, d) {
  const cells = Object.entries((lever && lever.outcomes) || {});
  const head = figs([fig(lever.n_matched_days, "similar days"), fig(d.window_days || 180, "day window")]);
  if (!cells.length) {
    return head + empty(`Only ${fmt(lever.n_matched_days)} matching days in the window — not enough to show an honest distribution yet.`);
  }
  return head + `<div class="scn-rows">${cells.map(([m, c]) => _scnRow(m, c)).join("")}</div>`;
}

export function renderScenarios(d) {
  if (!d || !d.available || !Array.isArray(d.levers) || !d.levers.length) {
    return empty("The scenario engine hasn't published a run yet — check back tomorrow.");
  }
  _scnState.data = d;
  if (!_scnState.pick || !d.levers.some((l) => l.slug === _scnState.pick)) {
    _scnState.pick = (d.levers.find((l) => Object.keys(l.outcomes || {}).length) || d.levers[0]).slug;
  }
  const chips = d.levers.map((l) =>
    `<button class="scn-chip${l.slug === _scnState.pick ? " is-on" : ""}" data-scn="${esc(l.slug)}">${esc(l.label)}</button>`).join("");
  const lever = d.levers.find((l) => l.slug === _scnState.pick);
  setTimeout(() => {
    document.querySelectorAll(".scn-chip").forEach((btn) => btn.addEventListener("click", () => {
      _scnState.pick = btn.dataset.scn;
      const host = document.querySelector("[data-readout]");
      if (host) host.innerHTML = renderScenarios(_scnState.data);
    }));
  }, 0);
  return `<div class="rd-obs"><p class="dx-kicker label">what tends to follow</p>` +
    `<p class="rd-primary">Pick a kind of day. These are the distributions of what historically <em>followed</em> similar days — what followed, not what it causes.</p></div>` +
    `<div class="scn-chips">${chips}</div>${_scnBody(lever, d)}` +
    note(`Correlative only — “similar days” share one feature, not a life. Cells with an effective n under ${fmt(d.min_effective_n || 8)} are hidden, not padded${d.cells_hidden_thin ? ` (${fmt(d.cells_hidden_thin)} hidden today)` : ""}.`);
}

// #6242: an obituary's header names BOTH of its days. `date` is the day the call was
// GRADED, which can trail the call by weeks; printed bare, a 2026-10-11 grade of a call
// made 2026-09-12 and measured 09-13 read as a call made a month after the reading that
// refuted it. `called_on` (the ledger row's created_date) is printed first when served.
export function wrongObitHead(o) {
  const called = String((o && o.called_on) || "").slice(0, 10);
  const graded = String((o && o.date) || "").slice(0, 10);
  return `<span class="wrong-ob-verdict">refuted</span>` +
    (called ? ` · called ${esc(called)}` : "") +
    (graded ? ` · graded ${esc(graded)}` : "") +
    ` · ${esc((o && o.coach) || "")}`;
}

// The Wrong Page — the AI's misses, uncurated. #1377: a FEED of obituary cards,
// one per graded failure, plus the validator/ledger tables underneath.
export function renderWrong(d) {
  const v = d.validator || {}, pr = d.predictions || {};
  // #1369: the validator's own count DERIVES from the parts the page can account for —
  // detailed catches (the rows below) + count-only catches from older records
  // (explicitly annotated under the table).
  const detailed = v.caught_detailed ?? (v.recent || []).length;
  const undetailed = v.caught_undetailed || 0;
  const caughtTotal = v.caught_detailed != null ? detailed + undetailed : v.caught;

  // #1377 (AC1): the obituary feed — one card per GRADED failure, sourced only from
  // deterministic verdicts (never AI-asserted). Build the cards FIRST so the headline
  // count can be computed from the cards actually rendered.
  const obits = Array.isArray(d.obituaries) ? d.obituaries : [];
  const obitCards = obits.map((o) => {
    const perma = o.permalink || "";
    const link = perma ? `<a class="wrong-ob-perma" href="${esc(perma)}">permalink →</a>` : "";
    return `<article class="wrong-ob" id="obit-${esc(o.id || "")}">` +
      `<p class="wrong-ob-head label">${wrongObitHead(o)}</p>` +
      `<p class="wrong-ob-believed">We believed: ${esc(o.believed || "")}</p>` +
      (o.number ? `<p class="wrong-ob-number">The number that killed it: ${esc(o.number)}</p>` : "") +
      (o.what_changed ? `<p class="wrong-ob-changed label">What changed: ${esc(o.what_changed)}</p>` : "") +
      link +
      `</article>`;
  }).join("");
  // #1377 (AC4): the headline count IS the number of obituary cards rendered above —
  // computed from `obits`, never a separate literal that can drift from the feed.
  const gradedFailures = obits.length;

  const head = figs([
    fig(fmt(gradedFailures), "graded failures"),
    fig(fmt(v.claims_checked), "claims audited"),
    fig(fmt(caughtTotal), "caught wrong"),
  ]);
  const feed = obitCards
    ? sec("The obituaries — one card per graded failure", `<div class="wrong-feed">${obitCards}</div>`)
    : sec("The obituaries — one card per graded failure",
      `<p class="rd-archive">No graded failures on the board yet — an empty slate early in the experiment is honest, not flattering. Each refuted call earns its own card here as the evaluator grades it.</p>`);
  // #2957: the validator window runs 120 days back — well past the live genesis —
  // so a catch dated months before this cycle began sits in the same flat table as
  // one from yesterday. The producer decided per-row (site_api_foresight.wrong →
  // site_api_phase_frame.archival_frame) and ships `archival`; the date cell just
  // wears the same "· previous cycle" suffix the lab-notes list already uses for
  // the identical fact, so the two surfaces can't drift about what counts as old.
  const cr = (v.recent || []).map((c) =>
    `<tr class="${c.severity === "error" ? "rd-flag" : ""}"><td class="rd-name">${esc(String(c.date || "").slice(0, 10) + (c.archival && c.archival.pre_cycle ? " · before this experiment" : ""))}</td><td>${esc(c.coach || "")}</td><td>${esc(c.what)}</td></tr>`).join("");
  const undetailedNote = undetailed
    ? `<p class="rd-archive">+ ${fmt(undetailed)} earlier ${undetailed === 1 ? "catch was" : "catches were"} logged count-only (before per-catch detail was recorded) — included in the total above.</p>`
    : "";
  const caught = cr
    ? sec("Caught by the validator — claims the data contradicted", `<table class="rd-tbl"><thead><tr><th>date</th><th>coach</th><th>what was wrong</th></tr></thead><tbody>${cr}</tbody></table>${undetailedNote}`)
    : sec("Caught by the validator", undetailed ? undetailedNote : `<p class="rd-archive">No catches in the window — every audited claim matched the data it cited.</p>`);
  /* #4220 — one record per coach, "K of N through <day>", from the same producer the
     scorecard and the roster print (the PREDICTION# ledger, one resolution per call).
     This table used to re-count LEARNING# rows and read Webb 20 confirmed beside the
     scorecard's 0 of 5. Every figure here is served: confirmed, n, through. */
  const lr = (pr.by_coach || []).map((c) => {
    // `n` and `through` arrive with the site-api deploy; until then (site/** deploys first)
    // n falls back to confirmed + refuted and the day column reads "—", never a guess.
    const n = c.n != null ? c.n : (Number(c.confirmed) || 0) + (Number(c.refuted) || 0);
    return `<tr><td class="rd-name">${esc(c.coach)}</td><td class="num">${fmt(c.confirmed)} of ${fmt(n)}</td><td class="num">${fmt(c.refuted)}</td><td>${c.through ? esc(fmtShort(c.through)) : "—"}</td></tr>`;
  }).join("");
  const ledger = lr
    ? sec(
        "The prediction ledger — every checked call, one record per coach",
        `<table class="rd-tbl"><thead><tr><th>coach</th><th>checked calls right</th><th>refuted</th><th>through</th></tr></thead><tbody>${lr}</tbody></table>` +
          coachComparison(pr.comparison, { cls: "correlative" }), // #4585: the ledger never appears alone
      )
    : "";
  const mr = (pr.refuted_recent || []).map((m) =>
    `<tr class="rd-flag"><td class="rd-name">${esc(String(m.date || "").slice(0, 10))}</td><td>${esc(m.coach)}</td><td>${esc(m.what)}</td></tr>`).join("");
  const misses = mr ? sec("Refuted predictions", `<table class="rd-tbl"><thead><tr><th>date</th><th>coach</th><th>the call</th></tr></thead><tbody>${mr}</tbody></table>`) : "";
  /* #1411 — authored priors the data hasn't confirmed. The character engine's
     cross-pillar effects are re-fitted quarterly (lagged pairs, block-bootstrap
     CI, BH-FDR); a prior tested with real n that failed to confirm is a
     published finding here, with its honest n_eff + CI (ADR-104/105). */
  const ef = d.effect_fits;
  let fits = "";
  if (ef && ef.available) {
    const reasonTxt = (u) => (u.reason === "sign_mismatch" ? "confidently the WRONG direction" : "interval includes no-effect");
    const fr = (ef.unconfirmed || []).map((u) =>
      `<tr class="rd-flag"><td class="rd-name">${esc(u.name || "")}</td><td>${esc(reasonTxt(u))}</td><td class="num">${u.r != null ? fmt(u.r) : "—"}</td><td class="num">${Array.isArray(u.ci_95) ? `[${fmt(u.ci_95[0])}, ${fmt(u.ci_95[1])}]` : "—"}</td><td class="num">${u.n_eff != null ? fmt(u.n_eff) : "—"}</td></tr>`).join("");
    const tally = `<p class="rd-archive">Latest quarterly fit (${esc(ef.as_of || "")}): ${fmt(ef.fitted)} of ${fmt(ef.tested)} effects earned "fitted"${ef.not_yet_tested ? `; ${fmt(ef.not_yet_tested)} still lack the data to be tested at all (that is "not yet", not "wrong")` : ""}.</p>`;
    fits = sec("Authored priors the data hasn't confirmed — the character engine's cross-pillar effects",
      (fr ? `<table class="rd-tbl"><thead><tr><th>effect</th><th>why it failed to confirm</th><th>lagged r</th><th>95% CI</th><th>n_eff</th></tr></thead><tbody>${fr}</tbody></table>` :
        `<p class="rd-archive">Every effect with enough data to test earned its "fitted" badge in the latest quarterly fit.</p>`) + tally);
  } else if (ef) {
    fits = sec("Authored priors the data hasn't confirmed — the character engine's cross-pillar effects",
      `<p class="rd-archive">${esc(ef.note || "The first quarterly effect fit has not run yet — every cross-pillar effect currently wears its authored-prior badge.")}</p>`);
  }
  return head + feed + caught + ledger + misses + fits + `<p class="correlative">${esc(d.note || "")}</p>`;
}

// Cycle vs cycle — matched first-K-days windows across experiment restarts.
export function renderCycles(d) {
  // #948 pre-start: window 0 — there is no matched window before Day 1, so say when
  // the comparison begins instead of tabling a degenerate 1-day pseudo-window.
  if (d && d.pre_start) {
    return empty(d.note || `The matched-window comparison begins with Day 1${d.start_date ? ` — cycle ${fmt(d.current_cycle)} starts ${d.start_date}` : ""}.`);
  }
  const cs = d.cycles || [];
  if (!cs.length) return empty("Cycle comparison fills in once a restart has data to compare.");
  const K = d.window_days;
  const rows = [
    ["Genesis", (c) => c.genesis],
    ["Start weight", (c) => c.weight_start_lbs != null ? `${fmt(c.weight_start_lbs)} lb` : "—"],
    [`Weight change (first ${K}d)`, (c) => c.weight_delta_lbs != null ? `${c.weight_delta_lbs > 0 ? "+" : ""}${fmt(c.weight_delta_lbs)} lb` : "—"],
    ["Avg recovery", (c) => c.avg_recovery_pct != null ? `${fmt(c.avg_recovery_pct)}%` : "—"],
    ["Avg sleep", (c) => c.avg_sleep_hours != null ? `${fmt(c.avg_sleep_hours)} h` : "—"],
    // #2957: name the denominator on the row itself — "Days with data: 7" alone reads
    // as a claim about the cycle's length; "7 of 7" reads as the window it is measured in.
    ["Days with data", (c) => `${fmt(c.days_with_data)} of ${fmt(K)}`],
  ];
  // #2957: "· now" left the live column looking like a finished result sitting beside
  // finished ones, so "Days with data: 7" next to "—" for start weight read as a
  // contradiction. Say the column is still filling, and how far in it is. `in_progress`
  // is the server's own word for it; `is_current` is the older field the flagmark below
  // still keys off, and is the fallback for a payload served before the API ships.
  // #3548: the corner cell names the row axis instead of shipping empty — axe's
  // empty-table-header flags a <th> with no accessible text, and a screen-reader
  // user landing on it heard nothing at all.
  const head = `<tr><th class="sr-only">Metric</th>${cs.map((c) => { const live = c.in_progress ?? c.is_current; return `<th>cycle ${esc(String(c.cycle))}${live ? ` · in progress${c.days_elapsed ? ` · day ${esc(String(c.days_elapsed))}` : ""}` : ""}</th>`; }).join("")}</tr>`;
  const body = rows.map(([lbl, f]) => `<tr><td class="rd-name">${esc(lbl)}</td>${cs.map((c) => `<td class="num${c.is_current ? " rd-flagmark" : ""}">${f(c)}</td>`).join("")}</tr>`).join("");
  // #948: the day-1 case reads "first 1 day" — the singular recurs on every genesis day.
  return sec(`The same first ${K} day${K === 1 ? "" : "s"}, every restart`, `<table class="rd-tbl"><thead>${head}</thead><tbody>${body}</tbody></table>`) +
    `<p class="correlative">${esc(d.note || "")}</p>`;
}

// Intelligence — the weekly correlation matrix (Pearson r + BH-FDR), strongest first,
// headed by the engine's live tallies (/api/intelligence_summary: open bets + pairs).
export async function renderCorrelations(d) {
  const summary = await tryJSON("/api/intelligence_summary");
  const hypCount = summary && summary.hypotheses && summary.hypotheses.count;
  // The loop continues: the machine's bets live on the Protocols door.
  const betsLine = hypCount
    ? `<p class="rd-meta label">The engine also holds ${fmt(hypCount)} open bet${hypCount === 1 ? "" : "s"} on this data — graded weekly under <a href="/protocols/discoveries/">What the machine suspects</a>.</p>`
    : "";
  const c = d && d.correlations;
  const obj = (c && !Array.isArray(c)) ? c : {};
  const pairs = obj.pairs || [];
  if (!pairs.length) {
    // #1371: the zero-state is an ARMED instrument — the engine's real gates +
    // measured progress (payload `gates`, same objects the compute enforces),
    // rendered as the warming-up grammar. Copy derives from the numbers; the
    // authored "~2 weeks" promise is gone.
    const g = d && d.gates;
    if (g && g.min_n) {
      const interp = g.interp_n || {};
      const thresholds = interp.moderate && interp.strong ? ` Strength labels are earned by sample size: n≥${fmt(interp.moderate)} before a pair may read "moderate", n≥${fmt(interp.strong)} for "strong".` : "";
      return betsLine +
        warmup(g.current_n, g.min_n, "days of data toward the first correlation matrix") +
        empty(`No correlations yet — the honest state, not a broken pipeline. The weekly matrix computes its first pairs once ${fmt(g.min_n)} overlapping days of the experiment's data exist.${thresholds} The marks above fill as real days accrue.`);
    }
    return betsLine + empty("No correlations yet — and that's the honest state, not a broken pipeline. The experiment is freshly anchored to its current genesis, and the weekly matrix only computes once there are ~2+ weeks of overlapping daily data. An empty matrix means the sample is still too small to claim a pattern; it fills in as the days accrue.");
  }
  const sig = pairs.filter((p) => p.fdr_significant).length;
  // Pairs with fewer than 5 overlapping days can't claim anything — collapse them
  // into one honest line instead of tabling a wall of r=0.00 / n=2 rows.
  const tabled = pairs.filter((p) => (p.n ?? 0) >= 5);
  const belowFloor = pairs.length - tabled.length;
  const head = figs([fig(obj.count ?? pairs.length, "pairs", null, "pearson_r"), sig ? fig(sig, "FDR-significant", null, "bh_fdr") : "", hypCount ? fig(hypCount, "open bets") : "", obj.week && fig(obj.week, "week")]);
  const pTxt = (p) => (p.p === 0 ? "&lt;0.001" : p.p == null ? "—" : fmt(p.p, 3));
  // #1372 — the Evidence Bar column: the served per-claim rigor score (n / CI width /
  // FDR, composed by stats_core.correlation_evidence). The column only exists when the
  // payload carries evidence objects — an older cached payload renders the old table,
  // never a column of dashes.
  const hasEv = tabled.some((p) => p && p.evidence);
  // #551 — the n column reads as sample-size DOTS (the confidence grammar): a reader SEES
  // the evidence weight, not just a number. Real overlapping-day n only, never padded.
  const rows = tabled.slice(0, 30).map((p) => `<tr class="${p.fdr_significant ? "rd-flag" : ""}"><td class="rd-name">${esc(p.label_a || p.metric_a)} <span class="rd-unit">↔</span> ${esc(p.label_b || p.metric_b)}</td><td class="num">${fmt(p.r, 2)}</td><td class="num rd-range">${pTxt(p)}</td><td class="corr-n">${nDots(p.n, { unit: "overlapping days" })}</td>${hasEv ? `<td class="corr-evb">${p.evidence ? evidenceBar(p.evidence) : "—"}</td>` : ""}<td>${p.fdr_significant ? `<span class="rd-flagmark">FDR ✓</span>` : esc(p.strength || "")}</td></tr>`).join("");
  const floorNote = belowFloor ? `<p class="rd-desc">${belowFloor} more pair${belowFloor === 1 ? "" : "s"} had fewer than 5 overlapping days this week — below the floor for claiming a pattern, so they aren't tabled.</p>` : "";
  const tbl = sec("Correlation matrix — strongest first", `<table class="rd-tbl"><thead><tr><th>pair</th><th>r</th><th>p</th><th>n</th>${hasEv ? "<th>evidence</th>" : ""}<th>significance</th></tr></thead><tbody>${rows}</tbody></table>${floorNote}`);
  return head + betsLine + tbl + (obj.methodology ? `<p class="rd-desc">${esc(obj.methodology)}</p>` : "") + note("Correlative only — Pearson r with Benjamini-Hochberg FDR control across all pairs. Never causal. p-values below 0.001 display as &lt;0.001.");
}

// #1980: the sealed pre-registration — a link to the current cycle's frozen,
// hash-stamped artifact + its SHA-256 + the copy-pasteable verify command, read
// verbatim from the .sha256.json stamp (site_api_common.prereg_seal_meta — the
// hash is never recomputed client-side). Shared by renderCalibration and
// renderPredictions, the platform's two forward-looking credibility surfaces, so
// a skeptic reaches the frozen artifact whichever door they came in. Honest-empty:
// a freshly re-anchored cycle whose stamp hasn't published yet renders nothing.
function _sealBlock(seal) {
  if (!seal || !seal.sha256) return "";
  // Owner ruling 2026-11-11 (item 3): the file link and the verify command render ONLY when the API says the file
  // served at the sealed address hashes to this digest (verifiable === true, decided from the served bytes by
  // prereg_seal_state.assess). Anything else — false, or absent from an older API — publishes the digest and the
  // reason, and offers no check a reader could not complete.
  if (seal.verifiable !== true || !seal.artifact_url) {
    return sec(
      "The frozen pre-registration — sealed before Day 1",
      `<p class="rd-line">${esc(seal.unverifiable_text || "The file served at the sealed address cannot be checked against this hash from this site.")}</p>` +
        `<p class="rd-line label">SHA-256</p><pre class="rd-code">${esc(seal.sha256)}</pre>`,
    );
  }
  return sec(
    "The frozen pre-registration — sealed before Day 1",
    `<p class="rd-line">This experiment's predictions and hypotheses were locked and hash-sealed before any Day-1 data existed: ` +
      `<a class="supp-ev-link" href="${esc(seal.artifact_url)}" target="_blank" rel="noopener">the frozen artifact ↗</a></p>` +
      `<p class="rd-line label">SHA-256</p><pre class="rd-code">${esc(seal.sha256)}</pre>` +
      (seal.verify
        ? `<div class="rd-verify"><pre class="rd-code rd-verify-cmd">${esc(seal.verify)}</pre>` +
          `<button type="button" class="rd-copy-btn" data-copy="${esc(seal.verify)}">copy verify command</button></div>` +
          `<p class="rd-archive">Anyone can run that command and compare the printed hash against the one above — the claims can't be quietly edited after they were made.</p>`
        : ""),
  );
}

// #1980: one delegated copy-to-clipboard listener for every .rd-copy-btn this
// module renders (calibration + predictions share it) — same clipboard pattern
// as share.js, wired once at module load since ES modules are singletons.
if (typeof document !== "undefined") {
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest && e.target.closest(".rd-copy-btn");
    if (!btn) return;
    const text = btn.dataset.copy || "";
    try {
      await navigator.clipboard.writeText(text);
      const was = btn.textContent;
      btn.textContent = "copied ✓";
      btn.classList.add("is-copied");
      setTimeout(() => {
        btn.textContent = was;
        btn.classList.remove("is-copied");
      }, 1800);
    } catch (err) {
      /* clipboard unavailable — the command is already selectable in the <pre> above */
    }
  });
}

// One stat block (season OR career) — shared so the two cards render identically.
// #2957: `scope` labels the n ON THE FIGURE ("graded forecasts · this cycle" /
// "· all cycles"). The two cards were distinguished only by their headings, so a
// reader — and the reader-truth judge, which reads the page as flat text — saw
// "THIS SEASON · CYCLE 14" adjacent to the CAREER count and read one claim: 26
// graded forecasts inside a 5-day cycle. Every number was true; only the frame
// travelled badly. A stat that can span a reset now says which side it is on.
// #3550: a pooled card must show the strata it was pooled from. The platform card
// is scored against a STRATIFIED base rate (calibration_core.score_strata) so it can
// never read skilled while every stratum is unskilled — and this line puts each
// stratum's own n, skill and gap beside the pooled figures (the 2026-09-05 card hid a
// 27-point coach over-confidence under 137 well-behaved interval forecasts).
const _STRATUM_LABEL = { coaches: "coach calls", hypotheses: "hypothesis bets", interval_forecasts: "interval forecasts" };
function _strataLine(s) {
  const strata = s && s.strata;
  if (!strata || typeof strata !== "object") return "";
  const parts = Object.entries(strata).map(([k, v]) => {
    const name = _STRATUM_LABEL[k] || String(k).replace(/_/g, " ");
    if (!(v && v.n > 0)) return `${esc(name)} n=0`;
    const skill = v.brier_skill != null ? `skill ${fmt(v.brier_skill, 2)}` : "skill undefined";
    const gap = v.reliability_gap != null ? ` · gap ${v.reliability_gap > 0 ? "+" : ""}${fmt(v.reliability_gap, 2)}` : "";
    // Owner ruling 2026-11-09: no calibration-v1 verdict word here — the strata's calibration-v2 answers sit in their own section.
    return `${esc(name)} n=${esc(String(v.n))} · ${skill}${gap}`;
  });
  return `<p class="cs-fresh cs-strata">By stratum, each against its own base rate — ${parts.join(" · ")}.</p>`;
}

function _calStatFigs(s, scope) {
  const nLabel = scope ? `graded forecasts · ${scope}` : "graded forecasts";
  const skillLabel = s.skill_reference === "stratified" ? "skill vs stratified base-rate" : "skill vs base-rate";
  const skillMethod = s.skill_reference === "stratified" ? "calibration_score_strata" : "brier_skill_score";
  return figs([
    fig(s.n, nLabel, null, s.skill_reference === "stratified" ? "calibration_score_strata" : "calibration_score_pairs"),
    s.brier != null && fig(fmt(s.brier), "Brier", null, "brier_score"),
    s.brier_skill != null && fig(fmt(s.brier_skill), skillLabel, null, skillMethod),
    // #3450, ADR-105: a bare hit rate off a small n reads as more precise than it
    // is — the 95% Wilson interval rides along as the figure's delta line.
    s.accuracy_pct != null &&
      fig(
        fmt(s.accuracy_pct) + "%",
        "hit rate",
        s.accuracy_ci95 ? `95% CI ${fmt(s.accuracy_ci95[0])}–${fmt(s.accuracy_ci95[1])}%` : null,
        "calibration_score_pairs",
      ),
    // Owner ruling 2026-11-09: the pooled card carries no calibration verdict — calibration-v2 never pools strata,
    // and the v1 badge that used to sit here is retired. The verdicts are the three answers below, per stratum.
  ]) + _strataLine(s);
}

// Owner ruling 2026-11-09: calibration-v2 — three separate answers per stratum, each in the server's words. The
// strata are assessed separately and never pooled.
const _V2_STRATA = [
  ["coaches", "The coaches' calls"],
  ["hypotheses", "Hypothesis bets"],
  ["interval_forecasts", "Interval forecasts (the daily metric engine)"],
  ["weekly_prescriptions", "Weekly training prescriptions"],
];
// Each coach's three answers in full — the interval and the Holm-corrected p ride in the words — behind a disclosure,
// so the table above stays scannable on a phone.
function _v2CoachDetails(d, coaches) {
  const items = (coaches || [])
    .map((c) => {
      const a = v2Coach(d, c.coach_id);
      return a && a.n > 0 ? `<div class="cv2-coach"><h4 class="cs-h">${esc(c.coach_name || c.coach_id)} · ${esc(String(a.n))} calls this season</h4>${answersHTML(a)}</div>` : "";
    })
    .join("");
  return items ? `<details class="cv2-details"><summary>Each coach's three answers, in full</summary>${items}</details>` : "";
}

function _v2StrataBlock(d) {
  const blocks = _V2_STRATA.map(([k, name]) => {
    const a = v2Stratum(d, k);
    return a && a.n > 0 ? `<div class="cv2-stratum"><h4 class="cs-h">${esc(name)} · ${esc(String(a.n))} resolved this season</h4>${answersHTML(a)}</div>` : "";
  }).join("");
  return blocks ? sec("Calibration — three separate questions, this season", methodLine(d) + blocks) : "";
}

// Predictions — the coaches' forward calls, scored against measured outcomes.
// Calibration scoreboard (#538) — every forecast graded against reality. Platform +
// per-coach Brier, the reliability curve (stated confidence vs. what came true), and
// the hypothesis engine's own ledger. The honesty moat, made legible.
//
// #1396: the scorer behind this page is published as a standalone MIT package
// (oss/calibration-core) with a paste-your-own-ledger tool at /method/grade-your-coach/.
// Surfaced from BOTH the zero state and the scored state — the offer to check the
// engine is most useful precisely when there is nothing of Matthew's to look at.
const _OPEN_ARTIFACT_LINE =
  '<p class="rd-archive">The scorer on this page is open source. Same Brier, same reliability curve, same skill-vs-base-rate, ' +
  'pinned to the same test vectors: <a href="/method/grade-your-coach/">grade your own LLM coach</a> — paste any forecaster\'s ' +
  'predictions and outcomes and get this scorecard, computed in your browser.</p>';

// #1376: career (every cycle, the CROSS_PHASE calibration ledger + every
// archived PREDICTION#) beside this season (current cycle only) — sports-card
// pattern. A reset wipes the SEASON view honestly to zero; it must never wipe
// the platform's actual track record out of sight along with it.
// #3520: the scorecard walks retired seats too — their career records are real and keep
// their real byline — but it said nothing about it, so a stranger met "Sarah Chen"
// alongside seven current coaches with no way to tell she left at the cycle-13 genesis.
// The flag is served by /api/calibration and /api/predictions, derived from the persona
// registry's own `retired` field; the page never decides who is retired.
const _retiredTag = (c) => (c && c.retired ? ' <span class="rd-unit">· retired</span>' : "");

export function renderCalibration(d) {
  const p = (d && d.platform) || {};
  const life = p.lifetime || {};
  const coaches = (d && d.coaches) || [];
  const hyp = (d && d.hypotheses) || {};
  // True zero state: nothing has ever graded, this cycle or any before it.
  // The seal still renders here — a skeptic can verify the pre-registration
  // exists and is unedited even before the first forecast has come due.
  if (!(p.n > 0) && !(life.n > 0))
    return (
      _sealBlock(d && d.prereg_seal) +
      empty("No graded forecasts yet — the calibration ledger restarts at each genesis. Coaches log forward predictions with a stated confidence; a deterministic evaluator scores each against measured outcomes as its target date passes. Brier scores and the reliability curve fill in as the first calls come due — the platform grading its own predictions, in public.") +
      // The judge panel measures the GRADER, not Matthew's forecast ledger, so an
      // empty ledger is no reason to hide it — and it is the one moment the page
      // has nothing else on it. Same argument the seal above already makes.
      _judgeBlock() +
      _OPEN_ARTIFACT_LINE
    );

  // #5615 (owner ruling 2026-11-02): the platform card BLENDS coach calls with the weight model's 80% ranges and
  // the weekly prescriptions; the ranges are right by design, so the blend is never the coaches' record. Each card
  // leads with the coaches' own stratum (served counts, nothing computed here) and names the blend as the blend.
  const _coachLead = (st, scope) =>
    st && st.n > 0
      ? `<p class="rd-prose"><strong>The coaches: ${esc(String(st.confirmed))} of ${esc(String(st.n))} checked calls right${scope ? ` · ${esc(scope)}` : ""}.</strong> Brier ${st.brier != null ? fmt(st.brier) : "—"}, skill ${st.brier_skill != null ? fmt(st.brier_skill) : "—"} against the base rate.</p>`
      : "";
  const _blendNote = (st, all) =>
    st && all && all.n > st.n
      ? `<p class="cs-fresh">The figures below pool all ${esc(String(all.n))} graded items — the coaches' ${esc(String(st.n))} calls with the weight model's forecast ranges and the weekly prescriptions. The ranges are right by design, so this blend is <em>not</em> the coaches' record.</p>`
      : "";
  const pc = p.strata && p.strata.coaches;
  const lc = life.strata && life.strata.coaches;
  const seasonBody = p.n > 0
    ? _coachLead(pc, "since Day 1") + _blendNote(pc, p) + _calStatFigs(p, "all graded items, since Day 1")
    : `<p class="cs-fresh">Fresh slate — career: n=${life.n}. Nothing has graded since Day 1 yet; the coaches' calls are already logged and resolve as their windows close.</p>`;
  const careerBody = life.n > 0 ? _coachLead(lc, "all time") + _blendNote(lc, life) + _calStatFigs(life, "all graded items, all time") : `<p class="cs-fresh">No graded forecasts in the archive yet.</p>`;
  // #1893: the void ledger, made visible. A reset voids (never grades) every
  // still-open pre-registered bet; without this line the career n silently
  // reads as the whole record when ~85% of all bets were voided at resets.
  const voided = (d && d.voided) || {};
  const voidLine = voided.n > 0
    ? `<p class="cs-fresh">${esc(String(voided.n))} pre-registered bets voided at resets — never graded, shown so this denominator is honest.</p>`
    : "";
  // #2957: the season heading names the window it counts. "This season · cycle 14"
  // bounded nothing on its own — "since 2026-08-17" does, and it is the same date the
  // rest of the site's day-number arithmetic runs off.
  const since = (d && d.cycle_start) ? ` · since ${esc(d.cycle_start)}` : "";
  const pair = `<div class="cs-pair">` +
    `<div class="cs-card"><h3 class="cs-h">This season${since}</h3>${seasonBody}</div>` +
    `<div class="cs-card"><h3 class="cs-h">Career · all time${since ? " · the record before this experiment included" : ""}</h3>${careerBody}${voidLine}</div>` +
    `</div>`;

  const bins = p.reliability_bins || [];
  const relRows = bins
    .map(
      (b) =>
        `<tr><td class="rd-name">${Math.round(b.lo * 100)}–${Math.round(b.hi * 100)}%</td><td class="num">${b.n}</td><td class="num">${Math.round(b.mean_confidence * 100)}%</td><td class="num rd-range">${Math.round(b.observed_rate * 100)}%</td></tr>`,
    )
    .join("");
  // #5615: say where the coaches' own calls sit — nearly all at one stated confidence, so they are one point, not a curve.
  const atOne = coaches.reduce((a, c) => a + (((c.reliability_bins || []).length === 1 ? c.n : 0) || 0), 0);
  const coachN = coaches.reduce((a, c) => a + (c.n || 0), 0);
  const relTbl = bins.length
    ? sec(
        "Stated confidence vs. what happened — all graded items pooled",
        `<table class="rd-tbl"><thead><tr><th>confidence band</th><th>n</th><th>said</th><th>came true</th></tr></thead><tbody>${relRows}</tbody></table>` +
          (coachN > 0
            ? `<p class="rd-prose">These bands pool every graded item; the weight model's ranges fill most of them. The coaches' own calls are not a curve: ${esc(String(atOne))} of their ${esc(String(coachN))} checked calls come from coaches whose every call was stated at one confidence, so their calibration cannot be read yet.</p>`
            : ""),
      )
    : "";
  const cRows = coaches
    .map((c) => {
      const cl = c.lifetime || {};
      const seasonN = c.n > 0 ? String(c.n) : "fresh slate";
      const careerN = cl.n != null ? String(cl.n) : "—";
      // Owner ruling 2026-11-09: the cell is calibration-v2's three answers (estimable? · over/under at an observed
      // level · vs the same-call guess), in the server's words — never the retired v1 label.
      const calCell = shortHTML(v2Coach(d, c.coach_id));
      // #3450: the CI rides as a title tooltip in this dense per-coach table — the
      // platform-wide figure above carries the same interval inline, uncollapsed.
      const accTitle = c.accuracy_ci95 ? ` title="95% CI ${fmt(c.accuracy_ci95[0])}–${fmt(c.accuracy_ci95[1])}%"` : "";
      return `<tr><td class="rd-name">${esc(c.coach_name || c.coach_id)}${_retiredTag(c)}</td><td class="num">${seasonN}</td><td class="num">${careerN}</td><td class="num">${c.brier != null ? fmt(c.brier) : "—"}</td><td class="num rd-range"${accTitle}>${c.accuracy_pct != null ? fmt(c.accuracy_pct) + "%" : "—"}</td><td>${calCell}</td></tr>`;
    })
    .join("");
  const board = sec(
    "The scoreboard — by coach",
    `<table class="rd-tbl"><thead><tr><th>coach</th><th>season</th><th>career</th><th>Brier</th><th>hit rate</th><th>calibration (this season): estimable? · over/under-confident? · vs the guess?</th></tr></thead><tbody>${cRows}</tbody></table>` +
      coachComparison(d && d.comparison, { cls: "correlative" }) + // #4585: the scoreboard never appears alone
      _v2CoachDetails(d, coaches),
  );
  const hypLine = hyp && hyp.n > 0 ? note(`Hypothesis engine: ${hyp.n} resolved this season (career ${(hyp.lifetime && hyp.lifetime.n) || hyp.n}), Brier ${fmt(hyp.brier)}.`) : "";
  return _sealBlock(d && d.prereg_seal) + pair + _v2StrataBlock(d) + relTbl + board + hypLine + _judgeBlock() + note(d.disclosure || "Self-graded against the platform's own data — Brier 0 is perfect, 0.25 is the always-say-50% baseline, lower is better.") + _OPEN_ARTIFACT_LINE;
}

// #1374 — calibrating the GRADER, not the forecasts. Everything above scores the
// coaches' predictions; this scores the instrument that decides whether a coach's
// draft is allowed to ship at all (the blocking ADR-108 quality gate). A verdict
// published without the judge's own error rates is an instrument reading with no
// calibration certificate.
//
// The data is inlined by scripts/v4_build_evidence.py from the artifact the
// harness writes, so nothing here is hand-typed. Two rules this renderer must
// never break: (1) never print a point estimate without its n and interval;
// (2) never drop `must_ship_with` — those caveats are the difference between a
// measurement and a boast.
function _judgeBlock() {
  const j = pageData().judge_calibration || (typeof window !== "undefined" && window.__JUDGE_CALIBRATION__) || null;
  const figures = (j && j.figures) || {};
  const keys = Object.keys(figures);
  if (!keys.length)
    return sec(
      "Calibrating the grader",
      // Plain text only: empty() HTML-escapes its argument, so markup here would
      // render as literal tags to the reader.
      empty("The blocking quality gate that decides whether a coach's draft ships has not been re-measured against the labeled corpus yet. No figure is shown rather than a stale one — the panel fills back in when the calibration harness is next run and republished."),
    );
  const rows = keys
    .map((k) => {
      const f = figures[k];
      const [lo, hi] = f.ci95_wilson || [];
      return `<tr><td class="rd-name">${esc(f.what || k)}</td><td class="num">${esc(String(f.numerator))}/${esc(String(f.denominator))}</td><td class="num">${fmt(f.point * 100)}%</td><td class="num rd-range">${lo != null ? fmt(lo * 100) + "–" + fmt(hi * 100) + "%" : "—"}</td></tr>`;
    })
    .join("");
  const caveats = (j.must_ship_with || []).map((c) => `<li>${esc(c)}</li>`).join("");
  const margin =
    j.margin_verdict === "NOT_ESTIMABLE"
      ? `<p class="rd-prose"><strong>What is deliberately not built:</strong> gating does <em>not</em> soften near the pass mark. ${esc(j.margin_reason || "")} A margin fitted to no data is a made-up number wearing a statistic, so the gate keeps its hard regenerate-or-hold behaviour until borderline drafts are labeled.</p>`
      : "";
  return sec(
    "Calibrating the grader — the gate that blocks a coach's draft",
    `<p class="rd-prose">Everything above grades the coaches' <em>forecasts</em>. This grades the <em>grader</em>: the blocking quality gate every coach narrative must pass before it ships. It was replayed against ${esc(String(j.corpus_n))} hand-labeled coach outputs${j.measured_at ? ` on ${esc(j.measured_at)}` : ""} — known-good ones it should pass, fault-injected ones it should catch.</p>` +
      // "hits / n", not "n": the cell is a fraction, and a column headed "n" over
      // "29/30" invites the reader to take 29 as the denominator.
      `<table class="rd-tbl"><thead><tr><th>what was measured</th><th>hits / n</th><th>rate</th><th>95% CI</th></tr></thead><tbody>${rows}</tbody></table>` +
      margin +
      `<p class="rd-prose">Read these with:</p><ul class="rd-tierlist">${caveats}</ul>` +
      `<p class="rd-archive">Full record — every case, every score, the margin analysis: <a href="/data/judge_calibration.json">/data/judge_calibration.json</a>.</p>`,
  );
}

export function renderPredictions(d) {
  const o = (d && d.overall) || {};
  const list = (d && d.predictions) || [];
  const resolved = (o.confirmed || 0) + (o.refuted || 0);
  // The seal renders even at zero — a skeptic can verify the pre-registration
  // exists and is unedited before the first call has come due.
  if (!(o.total > 0) && !list.length) return _sealBlock(d && d.prereg_seal) + empty("No scored predictions yet — the prediction ledger restarts with each genesis rather than carrying old scores forward. Coaches log forward calls that get auto-graded against measured outcomes as target dates pass, so the track record rebuilds honestly from day one. It fills in as the first calls come due.");
  const head =
    figs([fig(o.total ?? 0, "predictions"), o.confirmed != null && fig(o.confirmed, "confirmed"), o.refuted != null && fig(o.refuted, "refuted"), o.pending != null && fig(o.pending, "pending"), resolved > 0 && fig(fmt(o.accuracy_pct) + "%", "accuracy")]) +
    (resolved > 0 ? coachComparison(d && d.comparison, { cls: "correlative" }) : ""); // #4585: the count never appears alone
  const badge = (s) => s === "confirmed" ? "rd-badge-live" : "";
  // #3480: a pre-registered claim carries two dates — the instant it was FROZEN
  // (pre_registered_at) and the day it grades FROM (date = genesis). Before the
  // 2026-09-05 genesis the ledger printed "made 2026-09-05" on 2026-09-04, a date
  // in the future; the freeze is the made-date, genesis is the effective date.
  const made = (p) => {
    const frozen = p.pre_registered_at ? String(p.pre_registered_at).slice(0, 10) : "";
    if (frozen && p.date && frozen !== p.date) return `${esc(frozen)} <span class="rd-unit">· from ${esc(p.date)}</span>`;
    return esc(frozen || p.date || "");
  };
  // #3511: sealed vs unsealed, in the table itself. The seal block above says a
  // pre-registration EXISTS; until now no row said whether IT was in it, so a bet
  // frozen before Day 1 and a call logged on Day 9 rendered identically. `sealed` is
  // the API's `pre_registered` boolean (not a guess from the nullable timestamp);
  // everything else is an ordinary in-cycle call, which is honest rather than damning
  // — so it is labelled "in-cycle", not "unsealed", and the note below defines both.
  const provenance = (p) => p.pre_registered
    ? `<span class="rd-badge rd-badge-live" title="pre-registered before Day 1 and covered by the published seal">sealed</span>`
    : `<span class="rd-badge" title="logged by the coach during the cycle — not part of the pre-registration">in-cycle</span>`;
  // #3511 residue: the same newest-first truncation that hid the seal in the API hid
  // it again here. `list` arrives date-descending and every sealed bet is dated at
  // genesis, so a bare `slice(0, 40)` renders 40 in-cycle rows and zero sealed ones —
  // the provenance column below would say "in-cycle" for the whole cycle. Sealed rows
  // displace the OLDEST in-cycle rows, the row count stays 40, and the date order the
  // table renders is unchanged.
  // #4701: a call whose words rest on a sensor that had sent no reading by the day it was
  // made is served with `text: ""` and an `unsourced` note. Print the note's own sentence
  // in the call column, never a blank quote — the row keeps its verdict and its date.
  const callCell = (p) => {
    const held = p && p.unsourced && typeof p.unsourced.text === "string" ? p.unsourced.text.trim() : "";
    return held ? `<span class="rd-unit" data-unsourced>${esc(held)}</span>` : esc(p.text);
  };
  const _ROW_CAP = 40;
  const _sealedRows = list.filter((p) => p.pre_registered);
  const _shown = (list.length > _ROW_CAP && _sealedRows.length)
    ? list.filter((p) => !p.pre_registered).slice(0, Math.max(0, _ROW_CAP - _sealedRows.length))
        .concat(_sealedRows.slice(0, _ROW_CAP))
        .sort((a, b) => String(b.date || "").localeCompare(String(a.date || "")))
        .slice(0, _ROW_CAP)
    : list.slice(0, _ROW_CAP);
  const rows = _shown.map((p) => `<tr><td class="rd-name">${esc(p.coach_name || p.coach_id)}${_retiredTag(p)}</td><td>${callCell(p)}</td><td><span class="rd-badge ${badge(p.status)}">${esc(p.status)}</span></td><td>${provenance(p)}</td><td class="num rd-range">${made(p)}</td></tr>`).join("");
  const tbl = list.length ? sec("The prediction ledger", `<table class="rd-tbl"><thead><tr><th>coach</th><th>call</th><th>verdict</th><th>provenance</th><th>made</th></tr></thead><tbody>${rows}</tbody></table>`) : "";
  return _sealBlock(d && d.prereg_seal) + head + tbl + note("Forward calls logged, then scored against reality — the coaches' track record, kept honest. <strong>sealed</strong> = pre-registered before Day 1 and covered by the published seal above; <strong>in-cycle</strong> = logged by the coach during the cycle.");
}

// Benchmarks — where the numbers sit vs age-band + centenarian-decathlon targets.
export function renderBenchmarks(d) {
  const trends = (d && d.trends) || (Array.isArray(d) ? d : []);
  if (!trends.length) return empty("No benchmark readouts here — this board would place current numbers against age-band and centenarian-decathlon targets, but that reference data isn't wired to a live source yet, so the board stays empty rather than inventing numbers. It's a cross-cycle reference view, not a per-genesis readout — nothing auto-populates it. Direction, not destiny.");
  const rows = trends.slice(0, 40).map((t) => {
    const name = t.metric || t.name || t.label || t.sk || "—";
    const cur = t.current ?? t.value ?? t.current_value;
    const tgt = t.target ?? t.target_value ?? t.centenarian_target;
    const band = t.age_band ?? t.band ?? t.percentile;
    return `<tr><td class="rd-name">${esc(ttl(String(name).replace(/^.*#/, "")))}</td><td class="num">${fmt(cur)}</td><td class="num rd-range">${fmt(tgt)}</td><td class="num">${band != null ? esc(band) : "—"}</td></tr>`;
  }).join("");
  return figs([fig(trends.length, "benchmarks")]) + sec("Where the numbers stand", `<table class="rd-tbl"><thead><tr><th>metric</th><th>current</th><th>target</th><th>age-band</th></tr></thead><tbody>${rows}</tbody></table>`) + note("Targets are age-band and centenarian-decathlon references — direction, not destiny.");
}
