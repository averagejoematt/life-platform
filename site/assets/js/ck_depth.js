// ck_depth.js — the detail layer of the living front page (#4586, epic #4580): a page per
// DAY and a page per TREND, in the kit and nothing else.
//
// Two rules carry the site's depth without a page per topic:
//   1. a day opens to everything recorded that day — what was lifted (every exercise,
//      sets, reps and load), what was eaten (calories and macros), sleep, recovery, steps;
//   2. every number on a day is a door to that number over the whole experiment.
// So the front page stays simple, a day is one tap away and a trend is two.
//
// Each page has its own address (`?d=2026-10-03`, `?m=steps`, `?m=lift&x=Squat (Barbell)`)
// so it can be linked and shared. Everything shown is read from routes the site already
// serves; a measure with no reading says so and is never drawn as a zero. Individual food
// log entries are owner-only, so a day shows that day's totals and the food trend shows
// the served summary of frequent meals.
//
// A day also carries what was SAID and SETTLED on it (#4648): the coaches' lines for that
// day, in their words, and any call that was checked that day with its verdict, the rule
// that decided it and a door to its own page. A day with neither prints nothing for them:
// no heading, no empty section, no filler.
//
// The builders are pure and exported for tests/js/ck_depth_4586.test.mjs; mount() is the
// only thing that touches the DOM.
import { tryJSON, esc, fmtShort } from "/assets/js/evidence_shared.js";
import { dayInWords } from "/assets/js/entry_age.js";
import { callHref, callsOf, withFrom, backFor, setBack } from "/assets/js/ck_call.js";
import { callCardHTML, hasRule, ruleless, gradedOnText } from "/assets/js/ck_verdict.js";
import { RECOVERY_UNIT } from "/assets/js/ck_terms.js";
export { RECOVERY_UNIT };

const LB_PER_KG = 2.20462;
const isDay = (s) => /^\d{4}-\d{2}-\d{2}$/.test(String(s || ""));
const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const trim1 = (v) => (num(v) === null ? "" : String(Number(v.toFixed(1))));
const whole = (v) => (num(v) === null ? "" : Math.round(v).toLocaleString("en-US"));
const lb = (kg) => (num(kg) === null ? null : Math.round(kg * LB_PER_KG));
const soft = (t) => (t ? `<p class="ck-soft">${esc(t)}</p>` : "");
const shortDay = (iso) => dayInWords(iso, { weekday: false });
const byDate = (rows) => Object.fromEntries((rows || []).filter((r) => r && isDay(r.date)).map((r) => [r.date, r]));
const shift = (iso, days) => new Date(Date.parse(`${iso}T12:00:00Z`) + days * 86400000).toISOString().slice(0, 10);

// ── the measures a trend page can show ─────────────────────────────────────────
// key -> its name, unit, where its daily values come from and how a value is written.
export const MEASURES = {
  weight: { name: "Weight", unit: "lb", write: (v) => `${v.toFixed(1)} lb`, about: "Every weigh-in since the start." },
  // #4980: each day's steps say whose count they are (the served `steps_source`, the resolver's answer).
  steps: { name: "Steps", unit: "steps", write: (v) => whole(v), about: "The phone and watch’s step count from the watch’s first full day, 18 October 2026, or the wrist strap’s on a day they counted none; before that day the wrist strap’s count came first. Each day below says whose count it is. A day nothing was worn or carried reads low, so some days here are lower than the training recorded suggests.", source: "phone and watch, else wrist strap" },
  sleep: { name: "Sleep", unit: "hours", write: (v) => `${trim1(v)} hours`, about: "Hours asleep each night." },
  // One unit for recovery on every kit page (site-to-A round 1, re-graded 2026-10-18): the unit the
  // route serves beside the score — " out of 100" (prediction_reason.MEASURE_UNITS, PR #4964) — so the
  // front band, the day page, the trend and the call card all print "62 out of 100", as the served
  // call sentences already do ("below 70 out of 100"). RECOVERY_UNIT is the one fallback when none is served.
  recovery: { name: "Recovery", unit: RECOVERY_UNIT, write: (v) => `${whole(v)} ${RECOVERY_UNIT}`, about: "My wrist strap’s morning score out of 100." },
  protein: { name: "Protein", unit: "g", write: (v) => `${whole(v)} g`, about: "Grams of protein logged each day." },
  calories: { name: "Calories", unit: "kcal", write: (v) => `${whole(v)} kcal`, about: "Calories logged each day." },
  carbs: { name: "Carbs", unit: "g", write: (v) => `${whole(v)} g`, about: "Grams of carbohydrate logged each day." },
  fat: { name: "Fat", unit: "g", write: (v) => `${whole(v)} g`, about: "Grams of fat logged each day." },
  training: { name: "Training time", unit: "minutes", write: (v) => `${whole(v)} minutes`, about: "Minutes of training recorded each day." },
  // #4980: the watch's active energy, from the day it arrived only (before it, a phone-only estimate — a
  // different instrument, left out rather than joined into one line).
  energy: { name: "Active energy", unit: "kcal", write: (v) => `${whole(v)} kcal`, about: "Calories the watch counted as burned by moving, each day since it arrived. Before the watch only the phone estimated this, a different instrument, so those days are left out. A day the watch was off reads low.", source: "watch" },
  // #4980: every VO2 max estimate on record, each labelled with the device that made it (/api/vitals_depth).
  vo2max: { name: "VO2 max", unit: "ml/kg/min", write: (v) => `${trim1(v)} ml/kg/min`, about: "A wearable’s estimate of the most oxygen the body can use, in millilitres per kilogram of body weight per minute. Every estimate on record, most from before the experiment began, each labelled with the device that made it. Two makers’ estimates are not one scale, so the line breaks where one device hands over to the next." },
};

// Own keys only: the measure name arrives from the address bar.
export const isMeasure = (m) => Object.prototype.hasOwnProperty.call(MEASURES, String(m));
// The field each measure is read from, so a served unit can be looked up by it.
const FIELD_OF = { weight: "weight_lbs", steps: "steps", sleep: "sleep_hours", recovery: "recovery_pct", protein: "protein_g", calories: "calories", carbs: "carbs_g", fat: "fat_g", training: "total_min", energy: "active_kcal", vo2max: "vo2max" };
/** The unit the route serves for a measure (lane E of #4580): `units: {field: unit}` on any served
 *  body, or the `unit` beside the measure on the edition's week (`measures[measure].data.unit`,
 *  served with its leading space — " lb", " out of 100"). Absent, the measure's own unit stands.
 *  "" when none is served. */
export function servedUnit(measure, src) {
  const field = FIELD_OF[measure];
  const str = (v) => (typeof v === "string" ? v.trim() : "");
  for (const body of Object.values(src || {})) {
    if (!body) continue;
    const u = str(body.units && body.units[field]);
    if (u) return u;
    const week = body.week && body.week.data ? body.week.data : body;
    const m = week.measures && week.measures[measure];
    const w = str(m && m.data && m.data.unit);
    if (w) return w;
    // Recovery is not a week measure: its unit rides beside the Sleep fact (`detail[].facts[].recovery.unit`).
    if (measure === "recovery" && Array.isArray(week.detail)) {
      for (const d of week.detail) for (const f of (d && d.facts) || []) {
        const r = str(f && f.recovery && f.recovery.unit);
        if (r) return r;
      }
    }
  }
  return "";
}
/** The measure's writer, with the served unit when the route names one. */
export function writerFor(measure, src) {
  const m = MEASURES[measure];
  const u = servedUnit(measure, src);
  if (!u || u === m.unit) return m.write;
  const n = measure === "weight" ? (v) => v.toFixed(1) : measure === "sleep" ? trim1 : whole;
  return (v) => (u === "%" ? `${n(v)}%` : `${n(v)} ${u}`);
}
export const trendHref = (base, measure, lift = "", from = "") => `${base}trend/?m=${encodeURIComponent(measure)}${lift ? `&x=${encodeURIComponent(lift)}` : ""}${isDay(from) ? `&from=${from}` : ""}`;
export const dayHref = (base, iso) => `${base}day/?d=${encodeURIComponent(iso)}`;

// #4980: whose count a day's steps are, in the kit's words. The served `steps_source` is the
// resolver's answer; Apple Health's count is the phone's alone before the watch's first day (the
// served `watch_first_day`) and the phone's and watch's together from it. "" when not served.
export function stepsBy(source, iso, watchFirstDay = "") {
  if (source === "whoop") return "wrist strap";
  if (source === "apple_health") return isDay(watchFirstDay) && iso >= watchFirstDay ? "phone and watch" : "phone";
  if (source === "garmin") return "Garmin watch";
  return "";
}

// One {date, value} series for a measure from the served bodies. Null readings are dropped:
// a day with no value is a gap in the line, never a zero.
export function seriesOf(measure, src, today = "") {
  const pick = (rows, field) => (rows || []).filter((r) => r && isDay(r.date) && num(r[field]) !== null).map((r) => ({ date: r.date, value: r[field] }));
  const pulse = src.pulse && src.pulse.pulse_history;
  const food = src.nutrition && src.nutrition.nutrition_trend;
  // A switch on literal names: the measure comes from the address bar, so nothing is ever
  // looked up or called by a name the reader supplied.
  const read = () => {
    switch (measure) {
      case "weight":
        return pick(pulse, "weight_lbs");
      case "steps": {
        const by = Object.fromEntries((pulse || []).filter((r) => r && isDay(r.date)).map((r) => [r.date, r.steps_source]));
        const first = src.pulse && src.pulse.watch_first_day;
        return pick(pulse, "steps")
          .filter((p) => p.date !== today)
          .map((p) => (stepsBy(by[p.date], p.date, first) ? { ...p, device: stepsBy(by[p.date], p.date, first) } : p));
      }
      case "energy":
        return pick(pulse, "active_kcal");
      case "vo2max": {
        const vo = src.vitals && src.vitals.vo2max;
        const rows = vo && vo.available && Array.isArray(vo.series) ? vo.series : [];
        return rows.filter((r) => r && isDay(r.date) && num(r.value) !== null).map((r) => (r.device ? { date: r.date, value: r.value, device: String(r.device) } : { date: r.date, value: r.value }));
      }
      case "sleep":
        return pick(pulse, "sleep_hours");
      case "recovery":
        return pick(pulse, "recovery_pct");
      case "protein":
        return pick(food, "protein_g");
      case "calories":
        return pick(food, "calories");
      case "carbs":
        return pick(food, "carbs_g");
      case "fat":
        return pick(food, "fat_g");
      case "training":
        return pick(src.training && src.training.daily_modality_minutes_30d, "total_min").filter((p) => p.date !== today || p.value > 0);
      default:
        return [];
    }
  };
  return read().sort((a, b) => a.date.localeCompare(b.date));
}

// ── a lift ─────────────────────────────────────────────────────────────────────
// A session's working sets for one exercise (warm-ups set aside), heaviest load first in
// the summary: "3 sets at 175 lb: 12, 12 and 10 reps".
const isWarm = (s) => s && s.type === "warmup";
const isWork = (s) => s && !isWarm(s) && num(s.reps) !== null;
const MILES_PER_M = 1 / 1609.344;
// Estimated one-rep max (Epley): load x (1 + reps / 30). An ESTIMATE, named as one wherever
// it is shown; it lets a 175 lb set of 12 be compared with a 205 lb set of 5.
export const epley = (loadLb, reps) => (num(loadLb) === null || num(reps) === null || reps < 1 ? null : reps === 1 ? loadLb : loadLb * (1 + reps / 30));
export function liftSummary(exercise) {
  const sets = (exercise.sets || []).filter(isWork);
  const warm = (exercise.sets || []).filter(isWarm).length;
  if (!sets.length) return warm ? `${warm} warm-up ${warm === 1 ? "set" : "sets"} only.` : "";
  const groups = [];
  for (const s of sets) {
    const load = lb(s.weight_kg);
    const g = groups.find((x) => x.load === load);
    if (g) g.reps.push(Math.round(s.reps));
    else groups.push({ load, reps: [Math.round(s.reps)] });
  }
  const words = (list) => (list.length < 2 ? String(list[0]) : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`);
  return groups
    .map((g) => {
      const n = `${g.reps.length} ${g.reps.length === 1 ? "set" : "sets"}`;
      const at = g.load ? ` at ${g.load} lb` : "";
      return `${n}${at}: ${words(g.reps)} reps`;
    })
    .join("; ");
}
// One point per session for one exercise: its best working set. With a load, "best" is the
// highest estimated one-rep max and the point carries the set it came from ("175 lb x 12");
// for a bodyweight exercise it is the most reps in a set.
export function liftSeries(workouts, name) {
  return (workouts || [])
    .map((w) => {
      const ex = (w.exercises || []).find((e) => e && e.name === name);
      const sets = ex ? (ex.sets || []).filter(isWork) : [];
      if (!sets.length || !isDay(w.date)) return null;
      const loaded = sets.filter((s) => lb(s.weight_kg));
      if (!loaded.length) {
        const reps = Math.max(...sets.map((s) => s.reps));
        return { date: w.date, value: reps, set: `${Math.round(reps)} reps`, bodyweight: true };
      }
      const best = loaded.map((s) => ({ load: lb(s.weight_kg), reps: Math.round(s.reps), max: epley(lb(s.weight_kg), s.reps) })).sort((a, b) => b.max - a.max)[0];
      return { date: w.date, value: Math.round(best.max), set: `${best.load} lb × ${best.reps}` };
    })
    .filter(Boolean)
    .sort((a, b) => a.date.localeCompare(b.date));
}

// #4980: where a series changes device. Each point may carry `device`; a run is a stretch of
// consecutive points from one device. [] when no point names one.
export function deviceRuns(points) {
  const runs = [];
  (points || []).forEach((p, i) => {
    if (!p || !p.device) return;
    const last = runs[runs.length - 1];
    if (last && last.device === p.device && last.end === i - 1) {
      last.end = i;
      last.last = p.date;
    } else runs.push({ device: p.device, start: i, end: i, first: p.date, last: p.date });
  });
  return runs;
}
// The sentence under a chart whose line spans more than one device: which device, when. "" for one.
export function deviceRunsText(points, day = shortDay) {
  const runs = deviceRuns(points);
  if (runs.length < 2) return "";
  const span = (r) => (r.first === r.last ? `${r.device}, ${day(r.first)}` : `${r.device}, ${day(r.first)} to ${day(r.last)}`);
  return `The line breaks where the device changes: ${runs.map(span).join("; ")}.`;
}
// A day with its year, always (a record that spans years; no clock is read, so nothing moves as the year turns).
export const yearDay = (iso) => (isDay(iso) ? `${shortDay(iso)}, ${iso.slice(0, 4)}` : "");

// ── the chart: one line, both ends labelled, and a sentence saying what it shows ─
export function trendChartHTML(points, write, name, { fromZero = false, baselineChange = null, day = shortDay } = {}) {
  const pts = (points || []).filter((p) => p && isDay(p.date) && num(p.value) !== null);
  if (pts.length < 2) return "";
  const t = (iso) => Date.parse(`${iso}T12:00:00Z`);
  const [t0, t1] = [t(pts[0].date), t(pts[pts.length - 1].date)];
  const lo = Math.min(...pts.map((p) => p.value));
  const hi = Math.max(...pts.map((p) => p.value));
  // A count (steps, grams, minutes) is scaled from zero, so a height means an amount. A
  // level is scaled to its own range and drawn as a line alone: filling under it would
  // make its lowest reading look like nothing.
  const floor = fromZero ? 0 : lo;
  const x = (p) => 8 + (624 * (t(p.date) - t0)) / (t1 - t0 || 1);
  const y = (p) => 20 + (122 * (hi - p.value)) / (hi - floor || 1);
  // #5029 — a heart-rate-derived measure breaks its line at the baseline change (two polylines, one
  // dashed rule); the caller footnotes it. `bcI` is the first point on/after the date, -1 = no break.
  const bcDay = /^\d{4}-\d{2}-\d{2}/.test(String(baselineChange || "")) ? String(baselineChange).slice(0, 10) : "";
  const bcI = bcDay && pts[0].date < bcDay ? pts.findIndex((p) => p.date >= bcDay) : -1;
  const pair = (p) => `${x(p).toFixed(1)},${y(p).toFixed(1)}`;
  const line = pts.map(pair).join(" ");
  // #4980: the line also breaks where the device changes — two makers' estimates are not one
  // series, so a step at the hand-over must not be drawn as the body changing.
  const runs = deviceRuns(pts);
  const cuts = [...new Set([...(bcI > 0 ? [bcI] : []), ...(runs.length > 1 ? runs.slice(1).map((r) => r.start) : [])])].sort((a, b) => a - b);
  const bounds = [0, ...cuts, pts.length];
  const polylines = bounds.slice(0, -1).map((a, k) => `<polyline class="ck-chart__line" points="${pts.slice(a, bounds[k + 1]).map(pair).join(" ")}"/>`).join("");
  const bcRule = bcI > 0 ? `<line class="ck-chart__bc" x1="${((x(pts[bcI - 1]) + x(pts[bcI])) / 2).toFixed(1)}" x2="${((x(pts[bcI - 1]) + x(pts[bcI])) / 2).toFixed(1)}" y1="14" y2="150"/>` : "";
  const lineEls = cuts.length ? `${polylines}${bcRule}` : `<polyline class="ck-chart__line" points="${line}"/>`;
  const area = fromZero ? `<polygon class="ck-chart__area" points="8.0,164 ${line} 632.0,164"/>` : "";
  const [first, last] = [pts[0], pts[pts.length - 1]];
  const runsText = deviceRunsText(pts, day);
  const aria = `${name} from ${write(first.value)} on ${day(first.date)} to ${write(last.value)} on ${day(last.date)}, ${pts.length} readings, lowest ${write(lo)}, highest ${write(hi)}${bcI > 0 ? `, line broken at the baseline change on ${day(bcDay)}` : ""}${runsText ? `, line broken where the device changes` : ""}`;
  return `<svg class="ck-chart" viewBox="0 0 640 164" role="img" aria-label="${esc(aria)}">${area}${lineEls}<circle class="ck-chart__now" cx="${x(last).toFixed(1)}" cy="${y(last).toFixed(1)}" r="5"/></svg><div class="ck-ends"><span>${esc(`${day(first.date)} · ${write(first.value)}`)}</span><span>${esc(`${day(last.date)} · ${write(last.value)}`)}</span></div>${bcI > 0 ? `<p class="ck-soft ck-bc-note">baseline change · ${esc(day(bcDay))}</p>` : ""}${runsText ? `<p class="ck-soft">${esc(runsText)}</p>` : ""}`;
}
// A daily COUNT as bars from zero. A bar at or above the target is drawn in the accent (the
// kit's colour for progress); the line over the bars is the average of the seven readings
// ending on that day; the dashed rule is the target. No text is set inside the drawing —
// at phone width it would be too small to read — so the caption says what each mark is.
export function barChartHTML(points, write, name, { target = null, targetWords = "" } = {}) {
  const pts = (points || []).filter((p) => p && isDay(p.date) && num(p.value) !== null);
  if (pts.length < 2) return "";
  const hi = Math.max(...pts.map((p) => p.value), target || 0);
  const slot = 624 / pts.length;
  const w = Math.max(2, slot * 0.72);
  const y = (v) => 20 + (136 * (hi - v)) / (hi || 1);
  const bars = pts
    .map((p, i) => `<rect class="${target !== null && p.value >= target ? "ck-chart__now" : "ck-chart__area"}" x="${(8 + i * slot + (slot - w) / 2).toFixed(1)}" y="${y(p.value).toFixed(1)}" width="${w.toFixed(1)}" height="${(156 - y(p.value)).toFixed(1)}"/>`)
    .join("");
  const avg = pts.map((p, i) => {
    const win = pts.slice(Math.max(0, i - 6), i + 1).map((q) => q.value);
    return win.length === 7 ? `${(8 + i * slot + slot / 2).toFixed(1)},${y(win.reduce((a, b) => a + b, 0) / 7).toFixed(1)}` : "";
  }).filter(Boolean);
  const line = avg.length > 1 ? `<polyline class="ck-chart__line" points="${avg.join(" ")}"/>` : "";
  const rule = target !== null ? `<line x1="8" x2="632" y1="${y(target).toFixed(1)}" y2="${y(target).toFixed(1)}" stroke="currentColor" stroke-width="1.5" stroke-dasharray="5 5"/>` : "";
  const [first, last] = [pts[0], pts[pts.length - 1]];
  const aria = `${name}, ${pts.length} days from ${shortDay(first.date)} to ${shortDay(last.date)}, highest ${write(Math.max(...pts.map((p) => p.value)))}${target !== null ? `, target ${write(target)}` : ""}`;
  const key = [target !== null ? `Dashed line: ${targetWords || write(target)}. Dark bars are days at or above it.` : "", line ? "The line is the average of the seven days ending on that day." : ""].filter(Boolean).join(" ");
  return `<svg class="ck-chart" viewBox="0 0 640 164" role="img" aria-label="${esc(aria)}">${bars}${rule}${line}</svg><div class="ck-ends"><span>${esc(shortDay(first.date))}</span><span>${esc(`${shortDay(last.date)} · ${write(last.value)}`)}</span></div>${key ? `<p class="ck-small">${esc(key)}</p>` : ""}`;
}
// `today` (a running daily count only): today's reading is a day still in progress, so it is
// left out of the lowest, highest, average and floor count and said on its own as "today so far"
// (red team round 3, B-12: a partial Sunday's 41 minutes was printed as the 30 days' lowest).
export function trendSentence(points, write, { average = true, floor = null, floorWords = "", today = "", day = shortDay } = {}) {
  const all = points || [];
  if (!all.length) return "";
  const partial = isDay(today) && all.length > 2 && all[all.length - 1].date === today ? all[all.length - 1] : null;
  if (partial) return `${trendSentence(all.slice(0, -1), write, { average, floor, floorWords, day })} Today so far: ${write(partial.value)}.`;
  const pts = all;
  const values = pts.map((p) => p.value);
  const [lo, hi] = [Math.min(...values), Math.max(...values)];
  if (pts.length === 1) return `One reading so far: ${write(pts[0].value)} on ${day(pts[0].date)}.`;
  const mean = (list) => list.reduce((a, b) => a + b, 0) / list.length;
  const parts = [`${pts.length} readings from ${day(pts[0].date)} to ${day(pts[pts.length - 1].date)}.`, `Lowest ${write(lo)}, highest ${write(hi)}${average ? `, average ${write(mean(values))}` : ""}.`];
  if (floor !== null) parts.push(`At or above ${floorWords || write(floor)} on ${values.filter((v) => v >= floor).length} of ${values.length} days.`);
  return parts.join(" ");
}
// The last seven readings against the seven before: two averages, said plainly. "" until
// there are fourteen readings to compare.
export function weekOnWeek(points, write) {
  const v = (points || []).map((p) => p.value);
  if (v.length < 14) return "";
  const mean = (list) => list.reduce((a, b) => a + b, 0) / list.length;
  return `The last seven readings average ${write(mean(v.slice(-7)))}; the seven before, ${write(mean(v.slice(-14, -7)))}.`;
}
// The most recent readings, newest first, each a door to its day. #4980: a reading that names its
// device says so ("· wrist strap", "· Garmin watch"); `link: false` (a measure whose record runs
// from before the experiment, which has no day pages) lists the readings without doors, each
// with its year.
export function recentRowsHTML(points, write, base, first = 7, { link = true } = {}) {
  const rows = [...(points || [])].reverse();
  if (!rows.length) return "";
  const text = (p) => `${link ? fmtShort(p.date) : `${fmtShort(p.date)}, ${p.date.slice(0, 4)}`} · ${dayInWords(p.date).split(",")[0]} · ${p.set && !p.bodyweight ? `${p.set} · est. max ${write(p.value)}` : write(p.value)}${p.device ? ` · ${p.device}` : ""}`;
  const li = (p) => (link ? `<li><a href="${esc(dayHref(base, p.date))}">${esc(text(p))} <span aria-hidden="true">→</span></a></li>` : `<li><span>${esc(text(p))}</span></li>`);
  const list = (items) => `<ul class="ck-rows ck-rows--more">${items.map(li).join("")}</ul>`;
  const rest = rows.slice(first);
  // The newest week is on the page; the rest is one tap away, never dropped.
  return `${list(rows.slice(0, first))}${rest.length ? `<details><summary>The ${rest.length} earlier ${rest.length === 1 ? "reading" : "readings"}</summary>${list(rest)}</details>` : ""}`;
}

// ── the day page ───────────────────────────────────────────────────────────────
export function latestDay(src) {
  const days = [...Object.keys(byDate(src.pulse && src.pulse.pulse_history)), ...Object.keys(byDate(src.workouts && src.workouts.workouts))].sort();
  return days[days.length - 1] || "";
}
// The day's measured facts, each a door to its trend. A measure with no reading is absent.
export function dayFactsHTML(iso, src, base, today = "") {
  const p = byDate(src.pulse && src.pulse.pulse_history)[iso] || {};
  const row = (measure, value, note = "") => {
    const m = MEASURES[measure];
    return num(value) === null ? "" : `<li><a href="${esc(trendHref(base, measure, "", iso))}">${esc(`${m.name}: ${writerFor(measure, src)(value)}${note}`)} <span aria-hidden="true">→</span></a></li>`;
  };
  const rows = [row("weight", p.weight_lbs), row("sleep", p.sleep_hours), row("recovery", p.recovery_pct)].join(""); // step counts are left out: the stored day totals are unreliable (#4628)
  return rows ? `<ul class="ck-rows ck-rows--more">${rows}</ul>` : soft("Nothing was measured on this day.");
}
// What was lifted: every exercise with its working sets, each a door to that lift's trend.
export function dayLiftsHTML(iso, src, base) {
  const session = (src.workouts && src.workouts.workouts ? src.workouts.workouts : []).find((w) => w && w.date === iso);
  const minutes = byDate(src.training && src.training.daily_modality_minutes_30d)[iso];
  const lifted = !!(session && (session.exercises || []).length);
  // The served modality keys, the edition's _MODALITY_WORDS list (site_api_edition.py). Strength
  // minutes are named only on a day with no logged lifting session: a strength session the
  // wrist strap recorded (Strava WeightTraining) is training the day page must not deny
  // (red team round 3, B-06/B-02/B-11 — the week and the trend counted 41 minutes the day
  // page called "no training"); on a lifting day those minutes are the session itself.
  const KEYS = [["strength_min", "strength"], ["walking_min", "walking"], ["cycling_min", "cycling"], ["hiking_min", "hiking"], ["soccer_min", "soccer"], ["stretching_min", "stretching"], ["breathwork_min", "breathwork"], ["other_min", "other training"]];
  const other = minutes
    ? KEYS.filter(([k]) => !(lifted && k === "strength_min"))
        .filter(([k]) => num(minutes[k]) && minutes[k] > 0)
        .map(([k, word]) => `${whole(minutes[k])} minutes of ${word}`)
    : [];
  const otherLine = other.length ? soft(`Also that day: ${other.join("; ")}.`) : "";
  // "What I lifted." over a walk alone read as a heading over nothing (#4580 D1): the absence
  // is said first, then what else the day recorded. The walking minutes are the served
  // training_overview.daily_modality_minutes_30d[date].walking_min, the field the front reads too.
  if (!lifted) return otherLine ? `${soft("No lifting logged that day.")}${otherLine}` : soft("No training was recorded on this day.");
  const named = session.exercises.filter((e) => e && e.name);
  const worked = named.filter((e) => (e.sets || []).some(isWork));
  // Timed or distance work (the bike, stretching, a carry) has no reps: it is named with its
  // distance when one was recorded, not given a row of sets it does not have.
  const timed = named
    .filter((e) => !(e.sets || []).some(isWork))
    .map((e) => {
      const metres = (e.sets || []).reduce((a, x) => a + (num(x && x.distance_m) || 0), 0);
      return metres > 0 ? `${e.name} (${trim1(metres * MILES_PER_M)} miles)` : e.name;
    });
  const warmLine = timed.length ? soft(`Also in the session: ${timed.join(", ")}.`) : "";
  const all = (src.workouts && src.workouts.workouts) || [];
  const before = (name) => {
    const prior = liftSeries(all, name).filter((pt) => pt.date < iso);
    const last = prior[prior.length - 1];
    return last ? `Last time, ${fmtShort(last.date)}: ${last.set}.` : "First time recorded.";
  };
  const rows = worked
    .map((e) => `<li><a class="ck-coach__who" href="${esc(trendHref(base, "lift", e.name, iso))}">${esc(e.name)}</a><span>${esc(liftSummary(e))}</span><span class="ck-small">${esc(before(e.name))}</span></li>`)
    .join("");
  const moved = worked.reduce((sum, e) => sum + (e.sets || []).filter(isWork).reduce((a, x) => a + (lb(x.weight_kg) || 0) * x.reps, 0), 0);
  const head = num(session.duration_min) !== null ? soft(`${whole(session.duration_min)} minutes in the session${moved > 0 ? `, ${whole(moved)} lb moved in working sets` : ""}. Warm-up sets are left out; each lift opens its own trend.`) : "";
  return `${head}${rows ? `<ul class="ck-coach">${rows}</ul>` : ""}${warmLine}${otherLine}`;
}
// What was eaten: the day's totals. The log's individual entries are not public.
export function dayFoodHTML(iso, src, base) {
  const f = byDate(src.nutrition && src.nutrition.nutrition_trend)[iso];
  if (!f) return soft("No food was logged on this day.");
  const floor = num(src.nutrition && src.nutrition.nutrition && src.nutrition.nutrition.protein_floor_g);
  const row = (measure, value, note = "") => {
    const m = MEASURES[measure];
    return num(value) === null ? "" : `<li><a href="${esc(trendHref(base, measure, "", iso))}">${esc(`${m.name}: ${writerFor(measure, src)(value)}${note}`)} <span aria-hidden="true">→</span></a></li>`;
  };
  const versus = floor !== null && num(f.protein_g) !== null ? (f.protein_g >= floor ? `, at or above the ${whole(floor)} g floor` : `, under the ${whole(floor)} g floor`) : "";
  return `<ul class="ck-rows ck-rows--more">${row("calories", f.calories)}${row("protein", f.protein_g, versus)}${row("carbs", f.carbs_g)}${row("fat", f.fat_g)}</ul>${soft(macroShare(f))}`;
}
// Where the day's calories came from, from the logged grams (4 kcal a gram for protein and
// carbohydrate, 9 for fat). "" unless all three were logged.
export function macroShare(f) {
  const [p, c, fat] = [num(f && f.protein_g), num(f && f.carbs_g), num(f && f.fat_g)];
  if (p === null || c === null || fat === null) return "";
  const kcal = [p * 4, c * 4, fat * 9];
  const total = kcal[0] + kcal[1] + kcal[2];
  if (!(total > 0)) return "";
  const pct = kcal.map((k) => Math.round((100 * k) / total));
  return `Of the calories from those three: protein ${pct[0]}%, carbs ${pct[1]}%, fat ${pct[2]}%.`;
}
export function dayNavHTML(iso, src, base) {
  const known = new Set([...Object.keys(byDate(src.pulse && src.pulse.pulse_history)), ...Object.keys(byDate(src.workouts && src.workouts.workouts))]);
  const link = (d, text) => (known.has(d) ? `<a class="ck-btn ck-btn--ghost" href="${esc(dayHref(base, d))}">${esc(text)}</a>` : "");
  const [prev, next] = [shift(iso, -1), shift(iso, 1)];
  const html = `${link(prev, `← ${dayInWords(prev).split(",")[0]}`)}${link(next, `${dayInWords(next).split(",")[0]} →`)}`;
  return html ? `<div class="ck-actions">${html}</div>` : "";
}

// ── what was said and settled on the day (#4648) ───────────────────────────────
const SETTLED_FIRST = 2; // calls shown before the rest fold under one disclosure
// A call that can be checked names a day and a number: a month, a weekday, "tomorrow", "tonight",
// "next week" or "by/within/in N days", and a figure.
const DATE_WORD = /\b(january|february|march|april|may|june|july|august|september|october|november|december|monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|tonight|next week|this week|(?:by|within|in|over) (?:the )?(?:next )?\d+ (?:days?|weeks?|mornings?|nights?))\b/i;
export const datedCall = (text) => DATE_WORD.test(String(text || "")) && /\d/.test(String(text || ""));
// The day the checked reading was taken, in words (#4580 D2): the served `observed_on` when the
// route carries it ("Graded on Friday’s reading, October 16."); until then the day named in the
// served `called` sentence, through the shared reader. "" when neither names one.
export function observedOnText(call) {
  const iso = call && isDay(call.observed_on) ? call.observed_on : "";
  // The served words ("Friday, October 16", lane E's `observed_on_text`) when the day itself is not.
  const words = iso ? dayInWords(iso) : String((call && call.observed_on_text) || "").trim();
  if (words) {
    const [weekday, ...rest] = words.split(", ");
    return weekday && rest.length ? `Graded on ${weekday}’s reading, ${rest.join(", ")}.` : `Graded on the reading for ${words}.`;
  }
  return gradedOnText(call);
}
export const coachHref = (base, id) => `${base}coach/?c=${encodeURIComponent(id)}`;
// The coaches' lines for the day, from GET /api/coach_moves?date=<day>: who, the kind of
// line it is, and the words exactly as served. "" when the day has none, when the body is
// for another day, or when the route is not served.
export function daySaidHTML(iso, movesBody, base) {
  const lines = movesBody && movesBody.state === "ok" && movesBody.date === iso && Array.isArray(movesBody.lines) ? movesBody.lines.filter((l) => l && l.coach && l.text) : [];
  if (!lines.length) return "";
  const rows = lines
    .map((l) => {
      // The coach's page returns to this day by name (#4675).
      const name = l.coach_id ? `<a class="ck-link" href="${esc(withFrom(coachHref(base, l.coach_id), iso))}">${esc(l.coach)}</a>` : esc(l.coach);
      // A "call" with no date and no number in it cannot be checked, so it is labelled a note
      // (#4580 D3: an undated "I expect this continues" line was served as "A call"). The
      // engine's own relabelling is lane E's; this is the page's floor.
      const label = l.move === "call" && !datedCall(l.text) ? "A note" : l.move_label;
      const kind = l.move === "reply" && l.replies_to ? `A reply to ${l.replies_to}` : [label, l.replies_to ? `replying to ${l.replies_to}` : ""].filter(Boolean).join(" · ");
      return `<li><span class="ck-coach__who">${name}${kind ? esc(` · ${kind}`) : ""}</span><span>“${esc(l.text)}”</span></li>`;
    })
    .join("");
  // Two coaches who opened a bet in these lines share its date: it is said once, below.
  const bets = [...new Set(lines.map((l) => l.bet_settles).filter(isDay))].map((d) => soft(`A bet opened in these lines settles ${dayInWords(d)}.`)).join("");
  return `<p class="ck-label">The coaches</p><h2>What the coaches said.</h2><ul class="ck-coach">${rows}</ul>${bets}`;
}
// One settled call on a day, in the house order every page uses (#4808): the verdict with its
// rule, the call with the result in bold, then what the allowed distance is and the door.
function settledRow(call, base, iso = "") {
  const href = withFrom(callHref(base, call.id), iso);
  // A bet has a verdict per side, so the route's own sentence stands, in the same order.
  if (call.kind === "bet") {
    return `<li><span class="ck-soft">${esc(call.verdict_text || "Settled")}</span><span>${esc(call.called_short || call.called)} <b>${esc(call.happened_short)}</b></span><a class="ck-link" href="${esc(href)}">The whole call</a></li>`;
  }
  return callCardHTML(call, { href, wrap: "li", when: observedOnText(call) });
}
// Every call settled on the day, from GET /api/calls. "" when none settled that day. Under
// the coaches' lines it takes a label, not a second heading: the two are one part of the day.
export function daySettledHTML(iso, callsBody, base, { under = false } = {}) {
  // A call with no readable rule is never shown as right or wrong (#4808): left out, and counted.
  const day = callsOf(callsBody).filter((c) => c.settled_date === iso);
  const calls = day.filter((c) => c.kind === "bet" || hasRule(c));
  const skipped = soft(ruleless(day.length - calls.length));
  if (!calls.length) return skipped;
  const list = (items) => `<ul class="ck-coach">${items.map((c) => settledRow(c, base, iso)).join("")}</ul>`;
  const rest = calls.slice(SETTLED_FIRST);
  const more = rest.length ? `<details><summary>${rest.length} more settled this day</summary>${list(rest)}</details>` : "";
  const title = calls.length === 1 ? "A call was checked this day." : `${calls.length} calls were checked this day.`;
  const head = under ? `<p class="ck-label">${esc(title)}</p>` : `<p class="ck-label">Settled</p><h2>${esc(title)}</h2>`;
  return `${head}${list(calls.slice(0, SETTLED_FIRST))}${more}${skipped}`;
}
// Both, in reading order, as ONE section. "" for a day with neither: the page prints
// nothing extra.
export function dayStoryHTML(iso, movesBody, callsBody, base) {
  const said = daySaidHTML(iso, movesBody, base);
  const settled = daySettledHTML(iso, callsBody, base, { under: Boolean(said) });
  return said || settled ? `<section class="ck-section" id="ck-story">${said}${settled}</section>` : "";
}

// ── the food trend's extra: what is eaten most often ───────────────────────────
export function frequentMealsHTML(body) {
  const meals = ((body && body.meals) || []).filter((m) => m && m.name && num(m.frequency) !== null).slice(0, 8);
  if (!meals.length) return "";
  const days = num(body.period_days);
  return `${soft(`The foods I logged most often${days ? ` over ${whole(days)} days` : ""}, with the protein in one serving.`)}<ul class="ck-rows ck-rows--chapters">${meals
    .map((m) => `<li><span class="ck-rows__key">${whole(m.frequency)} times</span><span>${esc(m.name)}</span><span class="ck-rows__value">${num(m.avg_protein_g) !== null ? `${whole(m.avg_protein_g)} g` : ""}</span></li>`)
    .join("")}</ul>`;
}
// The other trends a reader on this one is most likely to want next.
const RELATED = { protein: ["calories", "carbs", "fat"], calories: ["protein", "carbs", "fat"], carbs: ["calories", "protein", "fat"], fat: ["calories", "protein", "carbs"], weight: ["calories", "steps", "training"], steps: ["training", "energy", "weight"], sleep: ["recovery"], recovery: ["sleep", "training"], training: ["steps", "recovery"], energy: ["steps", "training"], vo2max: ["training", "steps"] };
export function relatedHTML(measure, base, from = "") {
  const keys = measure === "lift" ? ["training", "weight"] : RELATED[measure] || [];
  if (!keys.length) return "";
  return `<ul class="ck-rows ck-rows--more">${keys.map((k) => `<li><a href="${esc(trendHref(base, k, "", from))}">${esc(MEASURES[k].name)} <span aria-hidden="true">→</span></a></li>`).join("")}</ul>`;
}

// ── every trend, in four areas ─────────────────────────────────────────────────
// One index, one template behind every link. It is a table of contents for the depth
// layer, reached from a day or a trend — never a set of sections in the site's menu.
export const TREND_AREAS = [
  { name: "Body", measures: ["weight"] },
  { name: "Food", measures: ["calories", "protein", "carbs", "fat"] },
  { name: "Training", measures: ["training", "steps", "energy", "vo2max"] },
  { name: "Sleep", measures: ["sleep", "recovery"] },
];
// A lift's trend is reached from the lift itself on a day page, so the index lists the
// nine measures only: a list of every exercise is a menu, and nothing links to a menu.
// Site-to-A round 1: each row carries its latest served reading and the day it is from ("Weight ·
// 302.2 lb · October 17"), read from the same series the measure's page draws — the index showed
// nine bare names, less than the day page a reader comes from. With no bodies (`src` null) or no
// reading, the name alone.
export function trendIndexHTML(base, src = null, today = "") {
  const link = (href, text, day) => `<li><a href="${esc(href)}">${esc(text)} <span>${esc(day ? `${day} ` : "")}<span aria-hidden="true">→</span></span></a></li>`;
  const row = (m) => {
    const pts = src ? seriesOf(m, src, today) : [];
    const last = pts[pts.length - 1];
    // A measure two devices can count names whose count it is (red team round 3, B-10: "Steps ·
    // 17,866" was the strap's count while the phone's that day was 13,856, and nothing said which).
    const name = MEASURES[m].source ? `${MEASURES[m].name} (${MEASURES[m].source})` : MEASURES[m].name;
    return link(trendHref(base, m), last ? `${name} · ${writerFor(m, src)(last.value)}` : name, last ? shortDay(last.date) : "");
  };
  return TREND_AREAS.map((a) => `<p class="ck-label">${esc(a.name)}</p><ul class="ck-rows ck-rows--more">${a.measures.map(row).join("")}</ul>`).join("");
}
// The index's date line, like the sibling pages' ("Saturday, October 17 · Day 42"): the newest
// served day of the pulse. "" with none.
export function trendIndexDay(src) {
  const rows = (src && src.pulse && src.pulse.pulse_history) || [];
  const last = [...rows].filter((r) => r && isDay(r.date)).sort((a, b) => a.date.localeCompare(b.date)).pop();
  if (!last) return "";
  const day = dayInWords(last.date);
  return num(last.day_number) !== null && last.day_number >= 1 ? `${day} · Day ${last.day_number}` : day;
}

// ── mount ──────────────────────────────────────────────────────────────────────
const fill = (id, html) => {
  const el = document.getElementById(id);
  if (el) el.innerHTML = html;
};
const param = (name) => new URLSearchParams(location.search).get(name) || "";

async function load(routes) {
  const entries = await Promise.all(Object.entries(routes).map(async ([key, path]) => [key, await tryJSON(path)]));
  return Object.fromEntries(entries);
}

const todayPT = () => new Date().toLocaleDateString("en-CA", { timeZone: "America/Los_Angeles" });

const movesPath = (iso) => `/api/coach_moves?date=${iso}`;
// persona id -> coach name, from the day's served lines, for a back link to a coach page.
const movesNames = (body) => Object.fromEntries(((body && body.lines) || []).filter((l) => l && l.coach_id && l.coach).map((l) => [l.coach_id, l.coach]));

async function mountDay(base) {
  const asked = isDay(param("d")) ? param("d") : "";
  // Back goes to the page named by `from=`, by name; without it, the front page (#4675).
  const from = param("from");
  setBack(backFor(from, base));
  // The day's lines are asked for alongside everything else when the address names the day.
  const early = asked ? tryJSON(movesPath(asked)) : null;
  const src = await load({ pulse: "/api/pulse_history", workouts: "/api/workouts", training: "/api/training_overview", nutrition: "/api/nutrition_overview", calls: "/api/calls" });
  const iso = asked || latestDay(src);
  if (!iso) {
    fill("ck-title", "This day");
    fill("ck-facts", soft("The day’s record is not served right now."));
    return;
  }
  const row = byDate(src.pulse && src.pulse.pulse_history)[iso];
  fill("ck-label", esc(row && num(row.day_number) !== null ? `Day ${row.day_number}` : "One day"));
  fill("ck-title", esc(dayInWords(iso)));
  document.title = `${dayInWords(iso)} — Average Joe Matt`;
  fill("ck-nav", dayNavHTML(iso, src, base));
  // Said and settled: whole sections, added only when the day has them (#4648).
  const moves = await (early || tryJSON(movesPath(iso)));
  setBack(backFor(from, base, movesNames(moves)));
  const story = dayStoryHTML(iso, moves, src.calls, base);
  if (story) document.getElementById("ck-head")?.insertAdjacentHTML("afterend", story);
  fill("ck-facts", dayFactsHTML(iso, src, base, todayPT()));
  fill("ck-lifts", dayLiftsHTML(iso, src, base));
  fill("ck-food", dayFoodHTML(iso, src, base));
}

// How each measure is drawn and described: a COUNT is scaled from zero and has a meaningful
// average; a LEVEL (weight, sleep, recovery, a lift) is a line with no average.
export const NO_READINGS = "Nothing has been recorded for this yet.";
const COUNTS = new Set(["steps", "protein", "calories", "carbs", "fat", "training", "energy"]);
// The line above a trend's title, when it is not the whole experiment (#4980: the watch's measures).
const TREND_LABEL = { training: "The last 30 days", energy: "Since the watch arrived", vo2max: "Every estimate on record" };
// The rows of a record older than the experiment have no day pages, so their section says what they are instead.
export const LONG_RECORD_LEDE = "Each estimate with the device that made it. Most are from before the experiment, so they have no day page.";

async function mountTrend(base) {
  const measure = param("m");
  if (!measure) {
    // The same bodies the measure pages read, so each row's latest reading is the page's own.
    const src = await load({ pulse: "/api/pulse_history", nutrition: "/api/nutrition_overview", training: "/api/training_overview", vitals: "/api/vitals_depth" });
    fill("ck-label", "The detail");
    fill("ck-title", "Every trend");
    document.title = "Every trend — Average Joe Matt";
    // The date line the sibling pages carry; the shell has no slot for it yet, so one is added to the header.
    const header = document.querySelector(".ck-header");
    if (!document.getElementById("ck-day") && header) header.insertAdjacentHTML("beforeend", '<span class="ck-header__day" id="ck-day"></span>');
    fill("ck-day", esc(trendIndexDay(src)));
    fill("ck-about", soft("Each one is a single measure over the whole experiment. Every reading links back to its day."));
    fill("ck-chart", trendIndexHTML(base, src, todayPT()));
    for (const id of ["ck-recent-section", "ck-extra-section", "ck-related-section"]) document.getElementById(id)?.remove();
    return;
  }
  const lift = param("x");
  const from = isDay(param("from")) ? param("from") : "";
  const today = todayPT();
  let points = [];
  let name = "";
  let about = "";
  let write = (v) => trim1(v);
  let extra = "";
  let sentenceOpts = { average: false };
  let bcDate = null; // #5029 — the served baseline-change date, for the heart-rate-derived measure (recovery) only
  if (measure === "lift" && lift) {
    const src = await load({ workouts: "/api/workouts" });
    points = liftSeries(src.workouts && src.workouts.workouts, lift);
    name = lift;
    const bodyweight = points.length && points.every((p) => p.bodyweight);
    about = bodyweight
      ? "The most reps in one set, each session."
      : "Estimated one-rep max from the best set of each session: the load times one plus reps over thirty. It is an estimate, so a set of 12 at 175 lb can be compared with a set of 5 at 205.";
    write = bodyweight ? (v) => `${whole(v)} reps` : (v) => `${whole(v)} lb`;
  } else if (isMeasure(measure)) {
    const food = ["protein", "calories", "carbs", "fat"].includes(measure);
    const routes = food ? { nutrition: "/api/nutrition_overview", meals: "/api/frequent_meals" } : measure === "training" ? { training: "/api/training_overview" } : measure === "vo2max" ? { vitals: "/api/vitals_depth" } : { pulse: "/api/pulse_history" };
    const src = await load(routes);
    points = seriesOf(measure, src, today);
    if (measure === "recovery") bcDate = (src.pulse && src.pulse.baseline_change) || null;
    // #5029 / #4980: a wearable's VO2 max estimate is derived from heart rate, so it breaks at the baseline change too.
    if (measure === "vo2max") bcDate = (src.vitals && src.vitals.baseline_change) || null;
    ({ name, about } = MEASURES[measure]);
    write = writerFor(measure, src);
    sentenceOpts = { average: COUNTS.has(measure), today: COUNTS.has(measure) ? today : "" };
    if (measure === "protein") {
      const floor = num(src.nutrition && src.nutrition.nutrition && src.nutrition.nutrition.protein_floor_g);
      if (floor !== null) sentenceOpts = { ...sentenceOpts, floor, floorWords: `my ${whole(floor)} g floor` };
    }
    if (measure === "protein" || measure === "calories") extra = frequentMealsHTML(src.meals);
  }
  if (from) {
    const back = document.getElementById("ck-back");
    if (back) {
      back.href = dayHref(base, from);
      back.textContent = `← ${dayInWords(from)}`;
    }
  }
  if (!name) {
    fill("ck-title", "Not a measure");
    fill("ck-about", soft("This address does not name a measure the site records."));
    return;
  }
  fill("ck-label", esc(TREND_LABEL[measure] || "Over the whole experiment"));
  fill("ck-title", esc(name));
  document.title = `${name} — Average Joe Matt`;
  fill("ck-about", soft(about));
  // #4980: VO2 max runs back years before the experiment, so its dates carry their year and its
  // readings are listed without day doors (a day page exists only inside the experiment).
  const longRecord = measure === "vo2max";
  const day = longRecord ? yearDay : shortDay;
  const chart = COUNTS.has(measure)
    ? barChartHTML(points, write, name, { target: sentenceOpts.floor ?? null, targetWords: sentenceOpts.floorWords ? sentenceOpts.floorWords.replace(/^my /, "the ") : "" })
    : trendChartHTML(points, write, name, { baselineChange: bcDate, day });
  fill("ck-chart", points.length ? `${soft(trendSentence(points, write, { ...sentenceOpts, day }))}${chart}${COUNTS.has(measure) ? soft(weekOnWeek(points, write)) : ""}` : soft(NO_READINGS));
  // No reading, no list: the section goes with its heading rather than standing empty (#4586 box 2).
  fill("ck-recent", recentRowsHTML(points, write, base, 7, { link: !longRecord }));
  if (longRecord) {
    // The shell's "each day opens to everything recorded on it" is not true of these rows: say what they are.
    const sec = document.getElementById("ck-recent-section");
    const h2 = sec && sec.querySelector("h2");
    const lede = sec && sec.querySelector("p.ck-soft");
    if (h2) h2.textContent = "Estimate by estimate.";
    if (lede) lede.textContent = LONG_RECORD_LEDE;
  }
  if (!points.length) document.getElementById("ck-recent-section")?.remove();
  fill("ck-extra", extra);
  if (!extra) document.getElementById("ck-extra-section")?.remove();
  const related = relatedHTML(measure, base, from);
  fill("ck-related", related);
  if (!related) document.getElementById("ck-related-section")?.remove();
  const all = document.getElementById("ck-all");
  if (all) all.href = `${base}trend/`;
}

export async function mount() {
  const page = document.body && document.body.dataset.ckPage;
  const base = (document.body && document.body.dataset.ckBase) || "/";
  if (page === "day") await mountDay(base);
  else if (page === "trend") await mountTrend(base);
  else return;
  document.body.dataset.ckReady = "1";
}

if (typeof document !== "undefined") mount();
