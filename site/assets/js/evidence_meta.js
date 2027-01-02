/*
  evidence_meta.js — the board of coaches + the platform/cost/data/tools/inference/pipeline
  meta pages (the /method/ build-transparency family), plus Ask + Explorer + the generic
  fallback renderer. Split out of evidence.js (#581) — no behavior change.
*/
import { sigil } from "/assets/js/sigils.js";
import { portrait } from "/assets/js/portraits.js";
import { esc, tryJSON, isBad, fmt, ttl, fig, figs, sec, empty, note, kvtable } from "/assets/js/evidence_shared.js";
import { lineChart } from "/assets/js/charts.js";
import { pausedByMode, regenerationPaused } from "/assets/js/coach_asof.js";
import { weeklyCadenceLine } from "/assets/js/coach_today.js"; // #4188 — the weekly call says its cadence

/* #4182 (owner ruling 2026-09-26): the cycle count is internal. The server's archival
   sentence (site_api_phase_frame.archival_frame) says "from a previous cycle — N days
   before this cycle began DATE"; the reader reads it in the experiment's frame. */
const _dayFrame = (s) => String(s || "")
  .replace(/from a previous cycle/i, "from before the experiment")
  .replace(/before this cycle began/i, "before Day 1,")
  .replace(/before cycle \d+ began/i, "before the run that began");

// The board — pick an expert, read their actual per-domain take + track record.
// WQA-06 — surface the cross-coach DISAGREEMENTS (the moat), not eight parallel monologues.
// Reads /api/coach_team tensions: topic + the two coaches' positions head-to-head + the
// board lead's call. Interpretation, never alarm; ember on the verdict. The lead is named
// by the API from config/personas.json (#1986) — never spelled out in this file.
export function boardDisagreements(tensions) {
  const ts = (tensions || []).filter((t) => t && (t.position_a || t.position_b));
  if (!ts.length) return "";
  const pretty = (id) => ttl(String(id || "").replace(/_coach$/, "").replace(/_/g, " ")) || "Coach";
  const strip = (txt) => String(txt || "").replace(/^[A-Za-z'’ .]{1,40}:\s*/, "");
  const cards = ts.map((t) => {
    const [a, b] = t.coaches || [];
    return `<article class="dis-card"><h4 class="dis-topic">${esc(t.topic || "An open disagreement")}</h4>` +
      `<div class="dis-cols">` +
      `<div class="dis-pos"><span class="dis-who label">${esc(pretty(a))}</span><p class="dis-text">${esc(strip(t.position_a))}</p></div>` +
      `<div class="dis-vs" aria-hidden="true">vs</div>` +
      `<div class="dis-pos"><span class="dis-who label">${esc(pretty(b))}</span><p class="dis-text">${esc(strip(t.position_b))}</p></div>` +
      `</div>` +
      (t.resolution ? `<div class="dis-call"><span class="dis-call-k label">the integrator's call</span><p class="dis-text">${esc(t.resolution)}</p></div>` : "") +
      `</article>`;
  }).join("");
  return sec("Where the coaches disagree — the argument, not the consensus",
    `<div class="dis-grid">${cards}</div>` +
    `<p class="rd-meta label">The moat isn't eight assistants nodding along — it's that they don't, and the disagreement is surfaced instead of averaged away. Each is an AI persona arguing from its own discipline; the board lead adjudicates, but the tension is the point. Interpretation of the data, never an instruction.</p>`);
}

/* #3252 — the board's day span, disclosed.
   The seven coach cards and the integrator's call are separate stored records
   written by separate runs, so they routinely span more than one experiment day —
   measured live 2026-08-27: six coaches on Day 11, one on Day 10, the integrator on
   Day 11, all served under one envelope stamped "now". While budget_guard pauses
   regeneration (ADR-125 tier >= 2) that span WIDENS every day. A reader cannot see
   it from the roster, which shows names and nothing else, so the API's
   `content_day_span` is stated here rather than left implicit. Absent or
   single-day => nothing renders (absent-is-unknown, #1971). */
function boardSpanNote(span, paused, byMode) {
  if (!span || span.mixed !== true) return "";
  const lo = span.oldest_day_n, hi = span.newest_day_n;
  if (!Number.isInteger(lo) || !Number.isInteger(hi)) return "";
  const why = paused
    ? ` Narrative regeneration is paused${byMode ? "" : " by the budget guard"}, so the members that haven't refreshed keep their earlier day.`
    : " Each member refreshes on its own daily run.";
  return `<p class="rd-meta label">The reads below were not all written on the same day — they span Day ${esc(lo)} to Day ${esc(hi)} of the experiment.${why}</p>`;
}

export async function renderBoard(d) {
  const coaches = d.coaches || []; const wp = d.weekly_priority || {};
  const team = await tryJSON("/api/coach_team");
  const disagreements = boardDisagreements(team && team.tensions);
  // #3252: the integrator's call is the most prominent block on this page and it makes
  // explicit RELATIVE-TIME claims in its own prose ("he's been eleven days into the
  // cycle…"). It rendered with no dateline at all — no calendar date, no day number, no
  // pause disclosure — so a held read asserted its frozen day number as today's, and
  // gained a day of error for every day the pause lasted. That is what tripped the
  // gating reader-truth judge on /method/board/ on 2026-08-27. Same helper, same copy,
  // same absent-is-unknown discipline as every other coach dateline on the site.
  const regenPaused = regenerationPaused(d);
  // #6748: the operating mode pauses the coaches' own reads; the integrator's weekly read keeps its schedule.
  const byMode = pausedByMode(d);
  const chairPaused = regenPaused && !byMode;
  // #4188/#4163: the dateline states the WRITER's cadence in words — "The integrator's
  // read is weekly — written Mondays; this one is from Monday Sep 21, Day 16." — so a
  // Monday read on a Friday reads as the week's call, not as today's. It keeps the day
  // number (#3252) and stays ABOVE the prose. The daily 48 h "next refresh pending" tail
  // coachAsOf appends is wrong for a weekly writer, so the pause disclosure is the only
  // piece of it kept.
  const cadence = weeklyCadenceLine(wp.generated_at, wp.as_of_day_n);
  const chairStamp = cadence
    ? `<p class="board-asof label${chairPaused ? " rd-paused" : ""}">${esc(cadence)}${chairPaused ? " New reads are paused by the budget guard." : ""}</p>`
    : "";
  const chair = wp.text && !isBad(wp.text)
    ? `<div class="rd-obs"><p class="board-kicker label">the integrator's weekly read · ${esc(wp.coach_name || "")}</p>${chairStamp}<p class="rd-primary">${esc(wp.text)}</p></div>`
    : `<div class="rd-obs"><p class="rd-primary">The board's weekly read posts after the next briefing.</p></div>`;
  const roster = coaches.length
    ? `<div class="coach-grid">${coaches.map((c) => `<button class="coach coach-pick" data-coach="${esc(c.coach_id)}" data-name="${esc(c.name)}" data-title="${esc(c.title || "")}" style="--coach:${/^#|rgb/.test(c.color || "") ? c.color : "var(--ember)"}"><span class="coach-badge">${portrait(c, { title: "", size: 24 }) || sigil(c, { title: "" })}<span class="sr-only">${esc(c.initials || (c.name || "?").slice(0, 2))}</span></span><div><h3 class="coach-name">${esc(c.name)}</h3><p class="coach-title label">${esc(c.title || "")}</p></div></button>`).join("")}</div>`
    : empty("The expert board is being assembled.");
  return chair + disagreements + sec("The experts — pick one to read their take", boardSpanNote(d.content_day_span, regenPaused, byMode) + roster) +
    `<div class="coach-read" data-board-read></div>` +
    note("A board of named AI characters who each read the data differently. Interpretation, not instruction.");
}

export function renderPlatform(d) { return figs([fig(d.data_sources, "data sources (incl. derived)"), fig(d.mcp_tools, "MCP tools"), fig(d.lambdas, "lambdas"), fig(d.cdk_stacks, "CDK stacks")]) + sec("By the numbers", kvtable({ adrs: d.adrs, review_grade: d.review_grade, review_grades_by_lens: d.review_grade_distribution, site_pages: d.site_pages }) + (d.review_grade_calibration ? `<p class="rd-meta label"><strong>About that grade.</strong> ${esc(d.review_grade_calibration)}</p>` : "")) + note("Built with the wearables already on his body — not a million-dollar lab. The full architecture (alarms, tests, the deeper counts) lives in the build write-up; this page keeps the human-legible ones."); }

/* The ceiling is the platform's most-quoted number, and this function used to hand-type
   it three times — once in the figure and twice in the prose (base and surge). That is
   how the page went on quoting a retired ceiling for weeks after the base moved, and it
   was stale AGAIN on the day #2898 landed: the ADR-133 dated raise window had lifted the
   live base and this file had not heard about it. A number no reader can see going stale
   is a number that will.
   It now reads the governor's own envelope off /api/receipts (base_ceiling_usd /
   surge_ceiling_usd / ceiling_window — site_api_budget._ceiling_envelope), the same
   payload /method/receipts/ renders. ADR-104 omit-when-stale, exactly like renderReceipts
   below: when the governor's breakdown is missing or stale the dollar figures are LEFT OUT
   and the gap is stated, never frozen at a last-known value.
   tests/test_budget_ceiling_registry_2898.py fails if any current ceiling figure comes
   back as a literal anywhere under site/ — including here. The ADR-063 original stays,
   because it is dated history and no longer a figure the governor owns. */
export async function renderCost(d) {
  const r = await tryJSON("/api/receipts");
  const live = r && !r.stale && r.base_ceiling_usd != null ? r : null;
  const base = live ? `$${fmt(live.base_ceiling_usd)}` : null;
  const surge = live && live.surge_ceiling_usd != null ? `$${fmt(live.surge_ceiling_usd)}` : null;
  const w = (live && live.ceiling_window) || null;
  const windowClause = w && w.end_exclusive && w.reverts_to_base_ceiling != null
    ? ` That base is a dated raise; it reverts to $${fmt(w.reverts_to_base_ceiling)} on ${esc(String(w.end_exclusive))}, on its own.`
    : "";
  const provenance = "(ADR-063 set the original $75; ADR-133 owns the current number)";
  const ceilingProse = base
    ? `against a self-imposed hard ceiling — ${base} base${surge ? `, floating to ${surge} only in reader-traffic surge mode` : ""} ${provenance}.${windowClause}`
    : `against a self-imposed hard ceiling ${provenance}. The current figure is deliberately blank: the budget governor's last projection is unavailable or stale, and a cost page that quietly freezes a number is worse than one that admits the gap.`;
  // The run-rate is omitted rather than defaulted for the same ADR-104 reason: the old
  // `|| "$20"` fallback printed a figure nobody had measured whenever the feed was down.
  // It is also used VERBATIM: the served string already carries its own "$" and its own
  // approximation marker ("~$80"), and the old `"$" + …replace("$","")` round-trip
  // re-prefixed the marker instead of the digits — the live page reads "$~80" today.
  const spend = isBad(d.monthly_cost) ? "" : String(d.monthly_cost).trim();
  const spendPhrase = spend ? `runs for ${esc(spend)}/month` : "runs on a monthly cost the platform-stats feed isn't reporting right now —";
  return figs([spend && fig(spend, "per month"), base && fig(base, "hard ceiling (ADR-133)")]) +
    `<p class="rd-archive">The whole platform ${spendPhrase} ${ceilingProse} Radical accessibility is the point: an ordinary person did this with a model and consumer wearables, not a lab.</p>` +
    note("Cost is the receipt for 'you could do this too.'");
}

export function renderData(d) { const src = d.sources || []; if (!src.length) return empty("Data-source registry unavailable."); const by = {}; for (const s of src) (by[s.category || "other"] ||= []).push(s); const secs = Object.entries(by).map(([cat, rows]) => sec(cat, `<table class="rd-tbl"><tbody>${rows.map((s) => `<tr><td class="rd-name">${esc(s.name)}</td><td>${esc(s.metrics || "")}</td><td class="rd-range">${esc(s.method || "")}</td></tr>`).join("")}</tbody></table>`)).join(""); return figs([fig(src.length, "sources catalogued")]) + secs + note(`The full catalogue (live + manual + derived). The Pipeline page shows which are actively monitored right now${d._meta && d._meta.updated ? ` · updated ${esc(d._meta.updated)}` : ""}.`); }
/* ── PG-14 Tier-A: "the data figure" ──────────────────────────────────────────
   A faceless, monochrome body silhouette whose girth is a *direct function* of
   the real weight number (start → current → goal). No photo, no face, nothing
   generated or guessed — it moves only when the measured number moves. Honest
   (Henning standard), privacy-safe, on-brand. Productionised from spikes/pg14_ai_me
   (PG-14, ADR-078 Wedge-B). Fill = var(--ink) so it adapts to light/dark. */

export function renderTools(d) { return figs([fig(d.mcp_tools ?? "—", "MCP tools"), fig(d.data_sources ?? "—", "data sources")]) + `<p class="rd-archive">The tools Claude uses to read this data back — spanning sleep, training, nutrition, labs, CGM, the character sheet, the board, correlations and more. They're how a conversation with the data is possible at all.</p>` + note("The interface between the model and the measured life."); }

// The inference receipt — every AI call priced, the meter behind the budget ceiling (ADR-133 owns the number).
export function renderInference(d) {
  const head = figs([
    d.ai_month_to_date_usd != null && fig(`$${fmt(d.ai_month_to_date_usd)}`, "AI spend MTD"),
    fig(`$${fmt(d.budget_ceiling_usd)}`, "hard ceiling (all-in)"),
    d.budget_tier != null && fig(String(d.budget_tier), "budget tier (0–3)"),
  ]);
  const mrows = (d.models || []).map((m) =>
    `<tr><td class="rd-name">${esc(m.model)}</td><td class="num">${fmt(m.today.input_tokens)} / ${fmt(m.today.output_tokens)}</td><td class="num">$${fmt(m.today.est_cost_usd)}</td><td class="num">${fmt(m.month.input_tokens)} / ${fmt(m.month.output_tokens)}</td><td class="num">$${fmt(m.month.est_cost_usd)}</td></tr>`).join("");
  const models = mrows ? sec("By model", `<table class="rd-tbl"><thead><tr><th>model</th><th>today in/out</th><th>today $</th><th>month in/out</th><th>month $</th></tr></thead><tbody>${mrows}</tbody></table>`) : "";
  // #3555 — the per-feature DOLLAR column. It was withheld for four years' worth of
  // reader-months on a stated reason that was never true of this platform ("the per-Lambda
  // metric stream carries no model dimension"): the chokepoint has resolved the model and
  // emitted EstimatedCostUSD per LambdaFunction since #142. `month_est_cost_usd` comes
  // from the API — nothing is priced or summed here — and renders as "—" when a feature's
  // spend genuinely was not metered, never as $0.
  const frows = (d.features || []).slice(0, 14).map((f) =>
    `<tr><td class="rd-name">${esc(f.lambda)}</td><td class="num">${fmt(f.month_input_tokens)}</td><td class="num">${fmt(f.month_output_tokens)}</td><td class="num">${f.month_est_cost_usd != null ? `$${fmt(f.month_est_cost_usd, 2)}` : "—"}</td></tr>`).join("");
  const features = frows ? sec("By feature (month-to-date)", `<table class="rd-tbl"><thead><tr><th>lambda</th><th>input</th><th>output</th><th>month $</th></tr></thead><tbody>${frows}</tbody></table>`) : "";
  const a = d.attribution;
  const attribution = (a && a.note)
    ? `<p class="rd-archive">${esc(a.note)}${a.reconciliation_ratio != null ? ` Right now that ratio is ${fmt(a.reconciliation_ratio, 3)}.` : ""}${a.unattributed_usd != null ? ` $${fmt(a.unattributed_usd, 2)} of this month sits in the unknown row.` : ""}</p>`
    : "";
  return head + models + features + attribution + `<p class="correlative">${esc(d.note || "")}</p>`;
}

/* The Glass Engine (#1397) — the budget envelope as an instrument.
   /method/inference/ prices the AI calls; this page shows the ceiling around them,
   where the month is projected to land, and what the current tier has switched off.
   Honesty contract (ADR-104): when the governor's breakdown is missing or stale the
   dollar figures are OMITTED and the reason is stated — never frozen at a last-known
   value, because a silently stale cost page is worse than an absent one. */
const TIER_BANDS = ["0 · normal", "1 · caution", "2 · restrict", "3 · hard stop"];

export function renderReceipts(d) {
  if (!d || typeof d !== "object") return empty("Receipts unavailable.");

  // Tier + what it actually pauses reads from SSM independently of the dollar
  // figures, so it stays truthful even when the breakdown is stale.
  const tier = d.tier;
  const tierBlock = tier == null ? "" : sec("What is paused right now",
    `<div class="rcp-gauge" role="img" aria-label="Budget tier ${esc(String(tier))} of 3">` +
    TIER_BANDS.map((b, i) => `<span class="rcp-band${i === tier ? " is-on" : ""}${i < tier ? " is-past" : ""}">${esc(b)}</span>`).join("") +
    `</div><p class="rd-archive">${esc(d.tier_semantics || "")}</p>`);

  // The stale state needs this MORE than the healthy one, not less: "how stale?" is the
  // reader's first question, and computed_at is the only thing that answers it concretely.
  // When stale, the TIMESTAMP goes inside the emphasized span too — the date is the part
  // that answers the question, so leaving it faint would emphasise the wrong half.
  const provDate = d.computed_at ? ` · last run ${esc(String(d.computed_at).slice(0, 16).replace("T", " "))} UTC` : "";
  const prov = d.stale
    ? `<p class="provenance"><span class="pv-src pv-stale">computed every 8h by cost_governor${provDate}</span></p>`
    : `<p class="provenance"><span class="pv-src">computed every 8h by cost_governor</span>${provDate}</p>`;

  if (d.stale) {
    return figs([tier != null && fig(String(tier), "budget tier (0–3)")].filter(Boolean)) + tierBlock +
      empty(`The spend figures aren't current: ${esc(d.stale_reason || "the budget breakdown is unavailable")}. ` +
        "They're deliberately left blank rather than shown at their last-known value — a cost page that quietly freezes is worse than one that admits the gap.") +
      prov +
      note("The governor reprojects every 8 hours; this page fills in on its next run.");
  }

  // #3554 — the headline projection is the SCOPE-COMPLETE one when the API publishes it.
  // This tile used to print `projected_month_end_usd` under the bare label "projected
  // month-end". That is the governor's TIER-DECIDING projection, which extrapolates only
  // the caller classes that recur on a schedule (#2892) — on 2026-09-05 it read $83.70 /
  // 33.2% of ceiling in green while the same payload's all-class figure was $103.49. A
  // narrow number wearing a broad label, on the page whose whole pitch is "here is what
  // running this actually costs". Both figures now ship from the API and neither is
  // derived here: `projected_all_classes_pct_of_ceiling` is computed server-side beside
  // its sibling, so the front-end can never mint a second percentage.
  const narrowProj = d.projected_month_end_usd;
  const narrowPct = d.projected_pct_of_ceiling;
  const allProj = d.projected_all_classes_usd;
  const scoped = allProj != null && narrowProj != null && allProj !== narrowProj;
  const proj_ = allProj != null ? allProj : narrowProj;
  const pct = allProj != null ? d.projected_all_classes_pct_of_ceiling : narrowPct;
  const head = figs([
    d.month_to_date_usd != null && fig(`$${fmt(d.month_to_date_usd)}`, "spent this month", d.mtd_pct_of_ceiling != null ? `${fmt(d.mtd_pct_of_ceiling)}% of ceiling` : null),
    proj_ != null && fig(`$${fmt(proj_)}`, scoped ? "projected month-end · all spend" : "projected month-end", pct != null ? `${fmt(pct)}% of ceiling` : null),
    d.ceiling_usd != null && fig(`$${fmt(d.ceiling_usd)}`, d.surge_active ? "ceiling (surge mode)" : "hard ceiling (all-in)"),
    tier != null && fig(String(tier), "budget tier (0–3)"),
  ].filter(Boolean));

  // The narrower figure is not hidden — it is the number the tier ladder above is
  // actually decided on, so a reader who wants to know why nothing has switched off
  // needs it. Its scope prose comes from the API (`projection_note`), never composed here.
  const scopeBlock = (scoped || d.projection_note)
    ? `<p class="rd-archive">${scoped ? `The tier ladder is decided on a narrower figure — <b>$${fmt(narrowProj)}</b>${narrowPct != null ? ` (${fmt(narrowPct)}% of ceiling)` : ""}. ` : ""}${esc(d.projection_note || "")}</p>`
    : "";

  // #1618 — extend the curve past today with a dashed projection to month-end, anchored on
  // the governor's projected_month_end_usd (NOT re-extrapolated in JS — a second projection
  // that disagreed with the governor is the exact defect this avoids). When the projection is
  // absent (stale/null breakdown) `proj` is null and only the solid actual line renders.
  // #3554: the dashed segment anchors on the SAME figure the headline tile shows, so the
  // chart and the number above it can never answer two different questions.
  const proj = (proj_ != null && d.month_end_date)
    ? { value: proj_, date: d.month_end_date, label: scoped ? "projected (all spend)" : "projected" }
    : null;
  const curveChart = (d.history || []).length
    ? lineChart(d.history, { valueKey: "mtd_usd", dateKey: "date", unit: "", label: "month-to-date spend · UTC billing days", goal: d.ceiling_usd, projection: proj, emptyMsg: "The spend curve draws in as the month accrues." })
    : "";
  // ADR-105: the dashed line is a forecast, not a measurement — say so in prose, not just the
  // caption, so a reader can never mistake the projected continuation for recorded spend.
  const curveNote = (proj && curveChart)
    ? `<p class="rd-archive">The solid line is what has actually been spent this month; the dashed line is the governor's projection to month-end — $${fmt(proj_)}${scoped ? " across all spend classes" : ""}, an estimate it re-runs every 8 hours, not a measured value (ADR-105). AWS bills on UTC days, so late in a Pacific evening the curve can already show a point for a day that hasn't finished here.</p>`
    : "";
  const curve = curveChart
    ? sec(proj ? "The month so far — and where it's heading" : "The month so far", curveChart + curveNote)
    : "";

  // Hand-built rather than kvtable(): kvtable title-cases its keys via ttl(), which
  // renders `ai_per_day` as "Ai Per Day" — wrong for AI, and title case is off-register
  // for a site whose labels are lowercase throughout.
  const split = (d.ai_daily_usd != null || d.non_ai_daily_usd != null)
    ? sec("Daily run rate", `<table class="rd-tbl"><tbody>` +
      `<tr><td class="rd-name">AI, per day</td><td class="num">${d.ai_daily_usd != null ? `$${fmt(d.ai_daily_usd)}` : "—"}</td></tr>` +
      `<tr><td class="rd-name">infrastructure, per day</td><td class="num">${d.non_ai_daily_usd != null ? `$${fmt(d.non_ai_daily_usd)}` : "—"}</td></tr>` +
      `</tbody></table>`)
    : "";

  // A projection ABOVE the ceiling is the single most important thing this page can
  // say, and in the figure row it renders in the same faint `.rd-delta` as a benign
  // "74% of ceiling" — no cue that one of them is a breach. State it in prose.
  // #3554: the ladder responds to the TIER-DECIDING projection, so when the two scopes
  // disagree about a breach the prose has to say which one is over — claiming "the tier
  // ladder is the response" while the ladder's own input is under the ceiling would be a
  // second untrue sentence on the same page.
  const ladderResponds = narrowPct != null && narrowPct > 100;
  const breach = (pct != null && pct > 100)
    ? `<p class="rd-archive"><b>Projected to finish the month over the ceiling</b> — $${fmt(proj_)}${scoped ? " across all spend classes" : ""} against $${fmt(d.ceiling_usd)} (${fmt(pct)}%). ` +
      (ladderResponds
        ? `The tier ladder above is the response: features switch off as the projection climbs, which is what pulls the real figure back under.</p>`
        : `The tier ladder above has not moved: it is decided on the recurring-classes-only projection, $${fmt(narrowProj)}${narrowPct != null ? ` (${fmt(narrowPct)}% of ceiling)` : ""}, which is still inside the ceiling.</p>`)
    : "";

  const surge = d.surge_active
    ? `<p class="rd-archive">Surge mode is active: the ceiling floats from $${fmt(d.base_ceiling_usd)} to $${fmt(d.ceiling_usd)} while reader traffic stays above ${esc(fmt(d.surge_threshold_uniques))} unique visitors over 7 days (currently ${esc(fmt(d.recent_uniques))}) — ADR-133.</p>`
    : "";

  // #1999 — a dated ceiling window used to render as an unexplained gap between the
  // base figure and the one in effect. The governor now names the window in the payload;
  // this states it. Entirely absent when no window is active (the normal case).
  const w = d.ceiling_window;
  const window_ = (w && w.start && w.end_exclusive && w.base_ceiling != null)
    ? `<p class="rd-archive">The base ceiling is temporarily $${fmt(w.base_ceiling)} rather than the usual $${fmt(w.reverts_to_base_ceiling)}, ` +
      `under a dated window running ${esc(String(w.start))} until ${esc(String(w.end_exclusive))}${w.reason ? ` — ${esc(String(w.reason))}` : "."}</p>`
    : "";

  const feat = d.per_feature_note
    ? `<p class="correlative">${esc(d.per_feature_note)} <a href="/method/inference/">See the per-model receipt →</a></p>`
    : "";

  return head + scopeBlock + breach + tierBlock + surge + window_ + curve + split + feat + prov +
    `<p class="correlative">${esc(d.note || "")}</p>`;
}

export function renderGeneric(d, t) { const root = (t && t.root && d[t.root]) ? d[t.root] : d; const scal = Object.entries(root).filter(([k, v]) => !k.startsWith("_") && ["string", "number", "boolean"].includes(typeof v)); let arr = null, key = null; for (const [k, v] of Object.entries(root)) if (Array.isArray(v) && v.length && typeof v[0] === "object") { arr = v; key = k; break; } let tbl = ""; if (arr) { const cols = [...new Set(arr.flatMap((r) => Object.keys(r)))].filter((c) => !c.startsWith("_")).slice(0, 5); tbl = sec(key, `<table class="rd-tbl"><thead><tr>${cols.map((c) => `<th>${esc(ttl(c))}</th>`).join("")}</tr></thead><tbody>${arr.slice(0, 40).map((r) => `<tr>${cols.map((c) => `<td class="num">${esc(fmt(r[c]))}</td>`).join("")}</tr>`).join("")}</tbody></table>`); } if (!scal.length && !tbl) return empty("No data published for this section yet — it fills from the live pipeline."); return figs(scal.slice(0, 4).map(([k, v]) => fig(fmt(v), ttl(k)))) + tbl + note("Correlative read only."); }

/* Interactive: Ask the data + Explorer (wired after insert) */

export const ASK_CHIPS = [
  "How's the sleep trending lately?",
  "What predicts good recovery days?",
  "Is the weight loss on track?",
  "What foods spike the glucose most?",
  "Any signs of overtraining?",
  "What changed in the data this week?",
];

export function renderAsk() {
  // The widget itself is the shared module (assets/js/ask.js) — mounted by WIRE.ask
  // so Home and this archive render the SAME experience. The container is all we emit.
  return `<div data-ask-mount></div>`;
}

export function renderExplorer(d) { const v = (d.vitals && d.vitals.vitals) || d.vitals || {}; const ch = (d.character && d.character.character) || {}; const j = (d.journey && d.journey.journey) || d.journey || {}; const rows = { weight_lbs: j.current_weight_lbs, character_level: ch.level, ...Object.fromEntries(Object.entries(v).filter(([k, x]) => ["string", "number"].includes(typeof x)).slice(0, 12)) }; return `<p class="rd-archive">Today's raw record, straight from the pipeline — the unfiltered daily snapshot the rest of the site is built from.</p>` + sec("Today", kvtable(rows)) + note("The unfiltered daily record."); }

/* #735 — /verify/: make "the data is real" independently checkable. Three parts:
   (1) cross-device agreement (the disagreement IS the credibility — synthetic
       numbers don't misbehave the way two real sensors do), (2) public device-
       profile cross-links (honest "not yet linked" states — never invent a URL),
       (3) a privacy-filtered raw-payload sample. Endpoint: /api/device_agreement
       (lambdas/web/site_api_data.py::handle_device_agreement). */
function verifyDeviceLinks() {
  // No confirmed public-profile URLs exist for these accounts yet — this section
  // states that honestly rather than guessing a username/URL. Whoever picks this
  // up next: drop the real public URL in the href below (and drop the "not yet
  // linked" wording) once Matthew confirms it; Whoop has no public-profile
  // feature at all, so its row explains the cross-check instead of a dead link.
  const rows = [
    ["Whoop", "No public profile pages exist on Whoop's platform — its resting heart rate is instead cross-checked against the Apple Watch's independent sensor above."],
    ["Apple Watch", "No public profile pages exist for Apple Health — the watch is the second sensor in the comparison above."],
    ["Strava", "Not yet linked publicly. <!-- TODO(#735): Matthew's public Strava athlete profile URL, if training is shared publicly -->"],
    ["Hevy", "Not yet linked publicly. <!-- TODO(#735): Matthew's public Hevy profile URL, if lifting sessions are shared publicly -->"],
    ["Garmin Connect", "Not linked — the direct Garmin feed is retired (#4640); the Garmin watch's activities arrive through Strava."],
  ];
  return sec("Public device profiles", `<p class="rd-prose">The devices behind this data, and whether their own platforms let a stranger check them directly. No links are invented — a row says "not yet linked" until a real, confirmed public URL exists.</p>` +
    `<ul class="rd-tierlist">${rows.map(([name, text]) => `<li><strong>${esc(name)}</strong> — ${text}</li>`).join("")}</ul>`);
}

function verifyRawSample() {
  // One real day (2026-09-20, inside the current experiment, day 15), straight from DynamoDB — partition/sort keys (pk/sk,
  // which carry the internal user-id shape) stripped; every remaining field is exactly
  // what the ingestion pipeline wrote, unedited. #4976: the Garmin half of this sample
  // is gone with the Garmin comparison (its stored rows are untouched).
  const whoop = { source: "whoop", date: "2026-09-20", phase: "experiment", ingested_at: "2026-09-23T04:00:34.808956+00:00", resting_heart_rate: 53, hrv: 51.38, recovery_score: 97, sleep_duration_hours: 7.51, sleep_efficiency_percentage: 81.52, respiratory_rate: 13.6, strain: 13.19 };
  return sec("A raw payload, identifiers stripped", `<p class="rd-prose">One real night from this experiment (September 20), as Whoop actually reported it. Partition/sort keys (the internal row-id shape) are removed; every other field is untouched.</p>` +
    `<pre class="rd-code">// Whoop — DATE#2026-09-20\n${esc(JSON.stringify(whoop, null, 2))}</pre>` +
    "");
}

// #4980: "two instruments" — which device answers for each measure both can report, and what the
// other does, as the producer derives it from the registry (`instruments`, METRIC_TRUTH). Words only:
// no heart-rate value is served for the watch (its resting HR, HRV and sleep are not publishable).
export function verifyInstruments(d) {
  const rows = (d && Array.isArray(d.instruments) ? d.instruments : []).filter((r) => r && r.measure && r.answers);
  if (!rows.length) return "";
  return sec("Two instruments", `<p class="rd-prose">Matthew wears two devices day and night: a Whoop strap and an Apple Watch, made by different companies and never connected to each other. For each measure both can report, one answers on this site and the other is kept beside it. Nothing is averaged across the two until their comparison has been read and ruled on.</p>` +
    `<ul class="rd-tierlist">${rows.map((r) => `<li><strong>${esc(r.measure)}</strong> — ${esc(r.answers)}${r.other ? ` ${esc(r.other)}` : ""}</li>`).join("")}</ul>`);
}

// #4980: the comparison itself. Before the dual-wear study has ruled (`study.state` collecting or
// awaiting_ruling) the page counts nights and states no agreement — no rate, no verdict, no per-night
// band. Only a ruled study (`status: "ok"`) shows the counts, and even then a night is its date and its
// band, never either device's number.
function verifyComparison(d, watchFrom, watchLabel) {
  const nNights = d.n_nights != null ? d.n_nights : (d.period ? d.period.overlapping_days : 0);
  const minN = d.min_nights || 30;
  const nightsFig = figs([fig(nNights, `nights Whoop and the ${watchLabel} both recorded`)]);
  const hrvNote = d.hrv_note ? `<p class="rd-meta label">${esc(d.hrv_note)}</p>` : "";
  const title = "Do the two agree? — the comparison";
  if (d.status === "too_few_nights") {
    return sec(title, nightsFig +
      empty(`Too few nights to compare yet — ${nNights} of the ${minN} the agreement study needs. The comparison starts when the Apple Watch did${watchFrom ? ` (${esc(watchFrom)})` : ""}; earlier Apple Health heart-rate readings came from other devices, so they are left out rather than padded in.`) +
      hrvNote) + note("No agreement is stated until the study has its nights and has been read — the count above is nights recorded, not a finding.");
  }
  if (d.status === "awaiting_ruling") {
    return sec(title, nightsFig + empty(d.study_reason || `${nNights} nights are in. The result is published once the comparison has been read and ruled on.`) + hrvNote) +
      note("The study has its nights; its result is not published until it has been read and ruled on.");
  }
  const rhr = d.rhr_agreement;
  const agreeDays = rhr ? rhr.agree_days : 0, minorDays = rhr ? rhr.minor_days : 0, flagDays = rhr ? rhr.flagged_days : 0;
  const headFigs = figs([
    fig(nNights, `nights Whoop and the ${watchLabel} both recorded`),
    d.combined_agreement_rate_pct != null && fig(d.combined_agreement_rate_pct + "%", "agreement rate"),
    rhr && fig(flagDays, "nights flagged (RHR diff >6bpm)"),
  ]);
  const archivalNote = d.archival && d.archival.pre_cycle ? `<p class="rd-meta label">${esc(_dayFrame(d.archival.label))} — the comparison window itself.</p>` : "";
  const period = d.period ? ` — ${esc(d.period.start)} to ${esc(d.period.end)}` : "";
  const band = { agree: "within 3 bpm", minor_variance: "within 6 bpm", flag: "flagged" };
  const rows = (d.daily || []).slice(0, 30).map((r) => `<tr class="${r.rhr_agreement === "flag" ? "rd-flag" : ""}"><td class="rd-name">${esc(r.date)}</td><td>${esc(band[r.rhr_agreement] || "—")}</td></tr>`).join("");
  const table = rows ? sec(`Whoop vs ${watchLabel}, night by night (resting heart rate)${period}`, `<table class="rd-tbl"><thead><tr><th>date</th><th>agreement</th></tr></thead><tbody>${rows}</tbody></table>`) : "";
  return sec(title, headFigs +
      `<p class="rd-prose">Across every overlapping night since the watch arrived${watchFrom ? ` (${esc(watchFrom)})` : ""}: ${esc(agreeDays)} agreed within 3bpm, ${esc(minorDays)} were within 6bpm, and ${esc(flagDays)} disagreed enough to flag. Two real pieces of hardware produce a correlated-but-imperfect pattern like this; identical numbers would be the red flag.</p>` +
      hrvNote + archivalNote) + table +
    note(d.interpretation || "Cross-device resting-heart-rate comparison, thresholded from real inter-device variance — not a claim either sensor is 'right.'");
}

export function renderVerify(d) {
  const links = verifyDeviceLinks();
  const sample = verifyRawSample();
  const methodLink = `<p class="rd-archive">Every statistic this platform publishes — its exact formula, the window it runs over, what it can't tell you — is documented at <a href="/method/registry/">the Methods Registry</a>, generated straight from the code, not hand-written. The devices behind these readings — what each measures and where to get it — are on <a href="/gear/">the gear page</a> (kept separate from this page's honesty checks on purpose).</p>`;
  const two = verifyInstruments(d);
  if (!d || d.status === "unavailable") {
    return two + sec("Do the two agree? — the comparison", empty(d && d.reason ? d.reason : "No overlapping device data recorded yet.")) + links + sample + methodLink + note("Nothing here is fabricated to fill a gap — an empty section says so.");
  }
  // #5042: the comparison is the Apple WATCH era only (the producer floors it at the registry's
  // first watch day) — every heading names that start.
  const watchFrom = d.watch_era && d.watch_era.start ? d.watch_era.start : null;
  const watchLabel = watchFrom ? `Apple Watch (from ${esc(watchFrom)})` : "Apple Watch";
  return two + verifyComparison(d, watchFrom, watchLabel) + links + sample + methodLink;
}

export function renderPipeline(d) {
  const src = d.sources || [];
  if (!src.length) return empty("Pipeline status unavailable — check back shortly.");
  const sm = d.summary || {};
  const rank = { fresh: 0, "behavioral-stale": 1, stale: 2, unknown: 3, paused: 4 };
  const badge = { fresh: "● flowing", "behavioral-stale": "○ awaiting log", stale: "▲ stale", paused: "⏸ paused", unknown: "– unknown" };
  const flagCls = (s) => (s === "stale" || s === "unknown") ? "rd-flag" : "";
  // #589: the documented-but-until-now-unadopted .provenance kit (DESIGN_SYSTEM_V5 —
  // "every number says where it came from and how fresh") gets its first real use here.
  // The dot pulses ONLY while data-fresh-ts/-window (this source's OWN registry-derived
  // window, from /api/source_freshness) are inside range; non-fresh statuses fall
  // through to the existing motionless .pv-stale — never a decorative loop either way.
  const lastUpdateCell = (s) => {
    const freshAttrs = (s.last_update_ts && s.stale_hours != null)
      ? ` data-fresh-ts="${esc(s.last_update_ts)}" data-fresh-window="${Math.round(Number(s.stale_hours) * 3600)}"`
      : "";
    // #2798: state the FRAME where the date is shown. last_update is a stored DATE# day
    // key — a UTC calendar day for the near-real-time sources (TD-19 Phase 2) — and UTC
    // rolls over at 5pm Pacific, so between 5pm and midnight PT a source that has just
    // delivered reads one day ahead of this Pacific-framed page. The server proves the
    // frame per row and hands us the Pacific day; the client must NOT re-derive either
    // from the browser clock, which is not Pacific for most readers. An ahead-of-PT date
    // with no proven UTC frame is a real anomaly and is flagged, never explained away.
    const frame = s.last_update_frame === "utc" ? ` <span class="rd-unit">UTC</span>` : "";
    const ahead = (s.last_update_ahead_of_pt && s.last_update_frame !== "utc")
      ? ` <span class="rd-badge">ahead of today</span>` : "";
    return `<p class="provenance${s.status !== "fresh" ? " pv-stale" : ""}"><span class="fr-dot"${freshAttrs} aria-hidden="true"></span>` +
      `<span class="pv-src">${esc(s.last_update || "—")}</span>${frame}${ahead}${s.age_hours != null ? ` <span class="rd-unit">${Math.round(s.age_hours)}h</span>` : ""}</p>`;
  };
  // #746: honest degraded stamp for a manual source (HAE / Notion / MCP) gone
  // quiet past its threshold — "manual source dark N days", the same behavioral-
  // absence honesty (ADR-104) a device gap gets. Never fabricated: days_dark is a
  // real count from /api/source_freshness, only present on a stale manual source.
  const statusCell = (s) => {
    let txt = badge[s.status] || s.status;
    if (s.manual && s.days_dark != null && s.days_dark > 0) txt += ` · dark ${s.days_dark}d`;
    let html = esc(txt);
    // #1371/#2002: cross-cycle provenance — this source's newest record predates
    // the current genesis, so its age is carried history from an earlier attempt,
    // not a live-cycle outage. Numbered server-side from the record's date against
    // the cycle-genesis ledger (no stamp dependency); null = predates cycle 1.
    if (s.carried) {
      const from = "before this experiment";
      html += ` <span class="rd-badge wu-carried">carried from ${from}</span>`;
    }
    return html;
  };
  // #746: apple_health is one partition fed by many streams; a dark hand-captured
  // stream (CGM/BP/State of Mind/water) is surfaced explicitly so a "fresh"
  // partition can't hide it. Passive device streams (steps/workouts) are labelled
  // as such — the nudge can't fix those, and honesty says which is which.
  const feedsCell = (s) => {
    let html = esc(s.desc || "");
    const dark = s.dark_datatypes || [];
    if (dark.length) {
      // #2001: days_dark is now numeric even for months-long lapses (the checker
      // deep-scans past its window); days_dark_floor is the honest ">Nd" bound for
      // a stream with no record inside even the deep horizon (ADR-104).
      const darkTxt = (d) => (d.days_dark != null ? ` dark ${d.days_dark}d` : d.days_dark_floor != null ? ` dark >${d.days_dark_floor}d` : " dark");
      const parts = dark.map((d) => `${esc(d.label)}${darkTxt(d)}${d.manual ? "" : " (device)"}`);
      html += `<span class="rd-meta label" style="display:block">${parts.join(" · ")}</span>`;
    }
    return html;
  };
  const by = {};
  for (const s of src) (by[s.category || "Other"] ||= []).push(s);
  const secs = Object.entries(by).map(([cat, rows]) => sec(cat,
    `<table class="rd-tbl"><thead><tr><th>source</th><th>what it feeds</th><th>last update</th><th>status</th></tr></thead><tbody>${rows
      .slice().sort((a, b) => (rank[a.status] ?? 9) - (rank[b.status] ?? 9))
      .map((s) => `<tr class="${flagCls(s.status)}"><td class="rd-name">${esc(s.label)}</td><td>${feedsCell(s)}</td><td class="num rd-range">${lastUpdateCell(s)}</td><td>${statusCell(s)}</td></tr>`).join("")}</tbody></table>`)).join("");
  const carriedNote = (d.experiment && src.some((s) => s.carried))
    ? ` carried = the newest record predates Day 1 of the experiment (${esc(d.experiment.genesis || "")}) — history from before it, not a live outage.`
    : "";
  // #2798: the frame, explained in-page the moment it can be seen. Without this a reader
  // between 5pm and midnight Pacific sees a "last update" one day ahead of the date this
  // page says it is, with nothing on the page accounting for it — which is what the
  // reader-truth judge (correctly) read as a future date. Shown only when a row is
  // actually ahead, so the other 17 hours of the day carry no extra copy.
  const frameNote = src.some((s) => s.last_update_ahead_of_pt)
    ? ` Day keys are stored in UTC, which rolls over at 5pm Pacific — so between 5pm and midnight Pacific a source that has just delivered reads one UTC day ahead of this page's Pacific date${d.pacific_today ? ` (${esc(d.pacific_today)})` : ""}. The hours-since figure is a duration and is unaffected.`
    : "";
  return figs([fig(sm.fresh ?? "—", "flowing"), fig(sm.paused ?? "—", "paused"), fig(sm.total ?? src.length, "live-monitored")]) + secs +
    `<p class="correlative">Live pipeline status — fresh = flowing on schedule, paused = intentionally off, awaiting-log = a manual entry not yet made, dark Nd = a manual source quiet that many days.${carriedNote}${frameNote}</p>`;
}

/* ── /method/state/ — "The build" (#3691) ────────────────────────────────────────
   The owner-as-builder read: how the BUILDING of this platform is going, as opposed
   to how the experiment is going. Everything here is derived at build time by
   scripts/build_platform_state.py from the repo, GitHub and the public cost API —
   this renderer computes nothing, it only arranges.

   ADR-104 throughout: a section whose generator could not reach its source arrives as
   {error: "...", data: null} and is rendered AS an absence with the reason shown. The
   one thing this page must never do is present a stale number as a current one — it
   exists to be trusted at a glance, so a wrong number here is worse than a gap. */

// A section that failed to compute. Named, not hidden — the reason is the content.
const stErr = (s, label) => `<p class="correlative">${esc(label)} — not computed this run: ${esc(String(s.error))}</p>`;

const stAgo = (iso) => {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d.getTime())) return "";
  const h = (Date.now() - d.getTime()) / 36e5;
  if (h < 1) return "just now";
  if (h < 48) return `${Math.round(h)}h ago`;
  return `${Math.round(h / 24)}d ago`;
};

export function renderState(d) {
  // NOT isBad(d). isBad is a SCALAR placeholder detector — String(anyObject) is
  // "[object Object]", which matches its /^\[.*\]$/ test, so isBad(payload) is
  // unconditionally true and this page rendered its empty state on every load with
  // ZERO console errors. Every other call site in this family passes a string FIELD;
  // passing the payload was a novel misuse and it failed silently, which is the only
  // reason it survived a first render. Guard on the payload's own shape instead.
  if (!d || typeof d !== "object" || !d.board) return empty("The build readout has not been generated yet.");
  const out = [];

  // ── the headline: what actually warrants worry ──
  // The whole reason this page exists. A raw open-issue count reads as an emergency;
  // the decomposition reads as a workload. Both are the same fact.
  const b = d.board;
  if (b.error) {
    out.push(sec("The board", stErr(b, "Backlog")));
  } else {
    const c = b.cohorts || {};
    out.push(figs([
      fig(b.actionable, "actionable"),
      fig(b.by_prio && b.by_prio.P1 ? b.by_prio.P1 : 0, "P1 open"),
      fig(b.reader_facing, "reader-facing"),
      fig(b.from_review_total, "from audits"),
    ]));
    out.push(sec("What the open count is actually made of",
      `<table class="rd-tbl"><thead><tr><th>cohort</th><th>n</th><th>what it means</th></tr></thead><tbody>` +
      `<tr><td class="rd-name">epics</td><td class="num">${c.epic ?? "—"}</td><td>containers for other issues, not work themselves</td></tr>` +
      `<tr><td class="rd-name">roadmap (parked)</td><td class="num">${c.roadmap_parked ?? "—"}</td><td>product vision, deliberately outside the debt count (ADR-099)</td></tr>` +
      `<tr><td class="rd-name">gated</td><td class="num">${c.gated ?? "—"}</td><td>blocked on an owner decision or an upstream</td></tr>` +
      `<tr><td class="rd-name">actionable</td><td class="num">${b.actionable ?? "—"}</td><td>the real queue</td></tr>` +
      `</tbody></table>` +
      `<p class="correlative">${b.total_open} open in total. Of the ${b.actionable} actionable, <strong>${b.from_review_total}</strong> arrived from commissioned audits rather than accumulated neglect, and <strong>${b.reader_facing}</strong> touch anything a visitor sees. The rest is the platform maintaining its own tooling.</p>`));
    if (b.by_area) {
      // Rendered explicitly rather than through kvtable(): its ttl() helper splits on
      // hyphens and title-cases, which turns the LABELS THEMSELVES into different words
      // ("ai" -> "Ai", "site-ux" -> "Site Ux"). These are label slugs, not prose.
      const areaRows = Object.entries(b.by_area)
        .map(([k, v]) => `<tr><td class="rd-name">${esc(k)}</td><td class="num">${esc(String(v))}</td></tr>`).join("");
      // WHICH audit produced the pile is the actual answer to "why are there so many".
      // A single aggregate ("N from reviews") still leaves the reader wondering whether
      // that is one deliberate sweep or five years of sediment.
      if (b.from_review && Object.keys(b.from_review).length) {
        const revRows = Object.entries(b.from_review)
          .map(([k, v]) => `<tr><td class="rd-name">${esc(k)}</td><td class="num">${esc(String(v))}</td></tr>`).join("");
        out.push(sec("Which audit filed them",
          `<table class="rd-tbl"><thead><tr><th>review</th><th>still open</th></tr></thead><tbody>${revRows}</tbody></table>` +
          `<p class="correlative">Findings we commissioned, not defects that accumulated. A large number here is a sweep that ran, and the honest question is whether its findings were worth filing — not whether the platform is decaying.</p>`));
      }
      out.push(sec("Actionable, by area",
        `<table class="rd-tbl"><thead><tr><th>area</th><th>n</th></tr></thead><tbody>${areaRows}</tbody></table>`));
    }
  }

  // ── delivery ──
  const dl = d.delivery;
  if (dl && !dl.error) {
    const cy = dl.cycle_hours || {};
    out.push(sec("Delivery — trailing " + dl.window_days + " days",
      figs([
        fig(cy.median != null ? cy.median + "h" : "—", "median cycle time"),
        fig(cy.p90 != null ? cy.p90 + "h" : "—", "p90"),
        fig(dl.closed ?? "—", "issues closed"),
        fig(dl.prs_merged ?? "—", "PRs merged"),
      ]) +
      `<table class="rd-tbl"><thead><tr><th>cohort</th><th>n</th><th>median</th></tr></thead><tbody>` +
      `<tr><td class="rd-name">found organically</td><td class="num">${cy.n_organic ?? "—"}</td><td class="num">${cy.median_organic != null ? cy.median_organic + "h" : "—"}</td></tr>` +
      `<tr><td class="rd-name">found by an audit</td><td class="num">${cy.n_review_sourced ?? "—"}</td><td class="num">${cy.median_review_sourced != null ? cy.median_review_sourced + "h" : "—"}</td></tr>` +
      `</tbody></table>` +
      `<p class="correlative">Split deliberately: a single median hides that audit-sourced work is the slower population, which is the opposite of the obvious objection that batch-filed issues flatter the number. ${dl.closed_within_24h ?? "—"} closed inside a day; ${dl.over_7_days ?? "—"} took longer than a week.${dl.sampled ? ` <strong>Sampled</strong> — ${dl.n_sampled} of ${dl.closed}; the medians are over the sample.` : ""}</p>`));
  } else if (dl) {
    out.push(sec("Delivery", stErr(dl, "Cycle time")));
  }

  // ── what is improving vs not ──
  const g = d.grades;
  if (g && !g.error) {
    const moved = (g.lenses || []).filter((x) => x.prior && x.moved);
    const rows = (g.lenses || []).map((x) =>
      `<tr><td class="rd-name">${esc(x.title || x.lens)}</td><td class="num">${esc(x.prior || "—")}</td><td class="num">${esc(x.grade || "—")}</td></tr>`).join("");
    out.push(sec("Graded, prior → now",
      `<table class="rd-tbl"><thead><tr><th>lens</th><th>prior</th><th>now</th></tr></thead><tbody>${rows}</tbody></table>` +
      `<p class="correlative">${g.n_lenses} lenses graded on ${esc(g.review_date || "")}; ${moved.length} moved from their prior grade; ${g.n_at_A} sit at A. Grades are a panel's judgement against a written rubric, not a measurement.</p>`));
  } else if (g) {
    out.push(sec("Graded", stErr(g, "Review grades")));
  }

  // ── the jury ──
  const j = d.jury_out;
  if (j && !j.error) {
    const lst = (arr) => arr && arr.length
      ? `<ul class="rd-list">${arr.slice(0, 12).map((x) => `<li>#${x.number} — ${esc(x.title)}</li>`).join("")}</ul>`
      : `<p class="correlative">None.</p>`;
    out.push(sec("The jury is out on",
      `<p class="correlative"><strong>${j.n_awaiting}</strong> shipped changes are merged and deployed but have not yet been observed producing their named live output. That is the honest definition of "we think it works and have not watched it work".</p>` +
      lst(j.awaiting_live_proof) +
      // An issue can be BOTH awaiting live proof and a P1 — #3511 was, and appeared
      // twice within ten lines, which reads as a data error rather than as two true
      // facts about one issue. The second list states the overlap instead of repeating.
      `<p class="correlative"><strong>${j.n_p1}</strong> open P1${
        (() => {
          const seen = new Set((j.awaiting_live_proof || []).map((x) => x.number));
          const dup = (j.open_p1 || []).filter((x) => seen.has(x.number)).length;
          return dup ? ` (${dup} of them already listed above)` : "";
        })()
      }.</p>` + lst((j.open_p1 || []).filter((x) => !(j.awaiting_live_proof || []).some((y) => y.number === x.number)))));
  } else if (j) {
    out.push(sec("The jury is out on", stErr(j, "Open P1 + awaiting-live-proof")));
  }

  // ── bets ──
  const bt = d.bets;
  if (bt && !bt.error) {
    out.push(sec("What we're betting on",
      `<p class="correlative">${bt.n_epics} open epics (the standing bets) and ${bt.n_roadmap} parked Roadmap items (vision, deliberately outside the debt count — one promotion per cycle).</p>` +
      `<ul class="rd-list">${(bt.epics || []).slice(0, 20).map((x) => `<li>#${x.number} — ${esc(x.title)}</li>`).join("")}</ul>`));
  } else if (bt) {
    out.push(sec("What we're betting on", stErr(bt, "Epics + Roadmap")));
  }

  // ── incidents ──
  const inc = d.incidents;
  if (inc && !inc.error) {
    // Months are rendered explicitly for the same reason as the areas above: ttl()
    // would print "2026-03" as "2026 03". And the sub-block is a plain table rather
    // than a nested sec() — a section inside a section gets full top-level chrome and
    // reads as a peer of "Incidents" rather than part of it.
    const sevRows = Object.entries(inc.by_severity || {})
      .map(([k, v]) => `<tr><td class="rd-name">${esc(k)}</td><td class="num">${esc(String(v))}</td></tr>`).join("");
    const monRows = Object.entries(inc.by_month_recent || {})
      .map(([k, v]) => `<tr><td class="rd-name">${esc(k)}</td><td class="num">${esc(String(v))}</td></tr>`).join("");
    out.push(sec("Incidents",
      figs([fig(inc.total_rows ?? "—", "logged, all time")]) +
      (sevRows ? `<table class="rd-tbl"><thead><tr><th>severity</th><th>n</th></tr></thead><tbody>${sevRows}</tbody></table>` : "") +
      (monRows ? `<h3 class="rd-sub">Recent months</h3><table class="rd-tbl"><thead><tr><th>month</th><th>n</th></tr></thead><tbody>${monRows}</tbody></table>` : "") +
      // The note is labelled. Unlabelled it began "not computed — TTD/TTR are free
      // prose…" with nothing on the page naming the metric it is declining to report.
      `<p class="correlative"><strong>Mean time to detect / recover:</strong> ${esc(inc.mttr_note || "")}</p>`));
  } else if (inc) {
    out.push(sec("Incidents", stErr(inc, "Incident log")));
  }

  // ── testing / guards ──
  const q = d.quality;
  if (q && !q.error) {
    out.push(sec("Testing & the guards",
      figs([
        fig(q.test_functions ?? "—", "test functions"),
        fig(q.gates_total ?? "—", "declared gates"),
        fig(q.gates_proven_can_fail ?? "—", "proven able to fail"),
        fig(q.proven_fraction_pct != null ? q.proven_fraction_pct + "%" : "—", "proven fraction"),
      ]) +
      `<p class="correlative">A gate that has never been watched failing is a gate nobody has shown to work — ${q.gates_unproven} of ${q.gates_total} are in that state. The proven fraction is the number that should go up; it is tracked deliberately rather than assumed, because this platform has repeatedly shipped guards that could not fail.</p>`));
  } else if (q) {
    out.push(sec("Testing & the guards", stErr(q, "Gate census")));
  }

  // ── autonomy ──
  const a = d.autonomy;
  if (a && !a.error) {
    out.push(sec("Autonomy & alerting",
      figs([fig(a.lambdas ?? "—", "lambdas"), fig(a.scheduled ?? "—", "scheduled"), fig(a.alarms ?? "—", "alarms")]) +
      (a.alarms_by_routing ? kvtable(a.alarms_by_routing) : "") +
      // The source string is prose written for a repo reader and carries markdown
      // backticks; esc() correctly escapes them into visible ` characters. Strip them
      // rather than ship markup punctuation onto a rendered page.
      `<p class="correlative">Remediation agent: ${esc(String(a.remediation_mode || "").replace(/`/g, ""))}</p>`));
  } else if (a) {
    out.push(sec("Autonomy & alerting", stErr(a, "Fleet + alarm routing")));
  }

  // ── cost ──
  const c2 = d.cost;
  if (c2 && !c2.error && c2.receipts) {
    // Rendered explicitly, NOT through kvtable(), for two reasons — one cosmetic and
    // one an honesty defect. Cosmetic: ttl() prints `ceiling_usd` as "Ceiling Usd".
    // Honest: kvtable routes numbers through fmt(), which is toFixed(1), so a
    // projection of $85.06 rendered as "85.1" — a dollar figure silently rounded on
    // the one page whose subject is whether the numbers can be trusted. Money is shown
    // at the precision the governor reported it, with its unit attached.
    const MONEY = /(_usd|^mtd$|^ai_usd$|^non_ai_usd$)/;
    const label = (k) => k.replace(/_usd$/, "").replace(/_/g, " ");
    const costRows = Object.entries(c2.receipts).map(([k, v]) => {
      const money = MONEY.test(k) && typeof v === "number";
      const shown = money ? `$${v.toFixed(2)}`
        : v == null ? "—"
        : typeof v === "boolean" ? (v ? "yes" : "no")
        : typeof v === "number" ? String(v)
        : String(v);
      return `<tr><td class="rd-name">${esc(label(k))}</td><td class="num">${esc(shown)}</td></tr>`;
    }).join("");
    // #3554: the projection extrapolates only the recurring spend classes. Quoting the
    // figure without the governor's own scope sentence would be quoting a number without
    // the caveat that makes it true — which is the defect that issue fixed on the
    // receipts page, and it would be re-created here by omission.
    const scope = c2.projected_scope ? `<p class="correlative">Projection scope: ${esc(String(c2.projected_scope))}.</p>` : "";
    const surge = c2.receipts.surge_active === true
      ? `<p class="correlative">Surge mode is <strong>active</strong> — the effective ceiling is the surge figure, not the base.</p>`
      : "";
    out.push(sec("Spend",
      `<table class="rd-tbl"><thead><tr><th>measure</th><th>value</th></tr></thead><tbody>${costRows}</tbody></table>` +
      surge + scope +
      `<p class="correlative">Read live from the budget governor's own output via /api/receipts — the same payload <a href="/method/receipts/">the receipts page</a> renders. Nothing recomputed here.</p>`));
  } else if (c2) {
    out.push(sec("Spend", stErr(c2, "Budget governor")));
  }

  // ── provenance + the dead-man ──
  // The generation stamp is rendered, always. A page like this earns trust by being
  // current; if it silently stopped regenerating it would keep looking authoritative.
  const degraded = (d.degraded_sections || []).length;
  out.push(`<p class="correlative">Generated ${esc(d.generated_at || "—")} (${stAgo(d.generated_at)}) by <code>scripts/build_platform_state.py</code>, on every site deploy. ` +
    (degraded ? `<strong>${degraded} section(s) could not be computed this run</strong> and are shown as gaps above, never as stale values.` : `All sections computed.`) +
    ` This page is unlisted, not private — the repository is public and every figure here is already derivable from it.</p>`);

  return out.join("");
}
