// mobility_segments.js — the mobility timer's pure logic: link codec, timeline, cues, session log.
// The JSON it reads and writes is the wire contract of lambdas/training/mobility_routine.py.
// Nothing here touches the page or the network. The routine arrives in the link's fragment.

const PRIVATE = /^own-/; // a private pose has no public clip: chime, look at the screen, and never ask a server for its name
const SIDE_CLIP = { l: "left", r: "right" };
const HALFWAY_FROM_S = 90;
const TAIL_S = 5; // room after the last hold for the closing cue
const TIMER_TOLERANCE_S = 1.5;

const b64 = (bytes) => {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
};
const unb64 = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

async function through(bytes, stream) {
  const out = new Response(new Blob([bytes]).stream().pipeThrough(stream));
  return new Uint8Array(await out.arrayBuffer());
}
const pack = async (prefix, obj) =>
  prefix + b64(await through(new TextEncoder().encode(JSON.stringify(obj)), new CompressionStream("deflate")));

const toWire = (r) => ({
  v: 1, i: r.id, d: r.date, k: r.kind, m: r.mode, c: r.context,
  s: r.steps.map((s) => [s.pose, s.name, s.side, s.dose, s.amount, s.est, s.transition]),
});
export const packRoutine = (r) => pack("r=", toWire(r));

export async function decodeFragment(hash) {
  const m = /^#?r=([\w-]+)$/.exec(hash || "");
  if (!m) throw new Error("no routine in this link");
  const o = JSON.parse(new TextDecoder().decode(await through(unb64(m[1]), new DecompressionStream("deflate"))));
  if (o.v !== 1 || !Array.isArray(o.s) || !o.s.length) throw new Error("this link is not a routine");
  const steps = o.s.map(([pose, name, side, dose, amount, est, transition]) => {
    if (!/^[a-z0-9-]+$/.test(pose) || !(amount > 0) || !(est > 0) || !(transition >= 0) || !"blr".includes(side)) {
      throw new Error("this link has a step I cannot read");
    }
    return { pose, name: String(name), side, dose, amount, est, transition };
  });
  return { id: o.i, date: o.d, kind: o.k, mode: o.m, context: o.c, steps };
}

export function buildTimeline(routine) {
  const steps = [];
  const cues = [];
  let t = 0;
  routine.steps.forEach((s, i) => {
    const before = routine.steps[i - 1];
    const switching = before && before.pose === s.pose && before.side !== s.side;
    const holdFrom = t + s.transition;
    const holdTo = holdFrom + s.est;
    const clips = i ? ["chime"] : [];
    clips.push(switching ? "switch" : PRIVATE.test(s.pose) ? "chime" : s.pose);
    if (SIDE_CLIP[s.side]) clips.push(SIDE_CLIP[s.side]);
    if (s.dose === "r") clips.push(`reps_${s.amount}`);
    cues.push({ t, clips });
    if (s.transition) cues.push({ t: holdFrom, clips: ["tick"] });
    if (s.dose === "s" && s.est >= HALFWAY_FROM_S) cues.push({ t: holdFrom + s.est / 2, clips: ["tick"] });
    steps.push({ t0: t, holdFrom, holdTo });
    t = holdTo;
  });
  cues.push({ t, clips: ["chime", "done"] });
  return { steps, cues, workEnd: t, total: t + TAIL_S };
}

export function stepAt(timeline, t) {
  let i = 0;
  while (i < timeline.steps.length - 1 && timeline.steps[i + 1].t0 <= t) i += 1;
  return i;
}

export const cuesBetween = (timeline, from, to) => timeline.cues.filter((c) => c.t > from && c.t <= to);

// ── the session log ──────────────────────────────────────────────────────────
// `held` is time actually played inside the hold, so a pause never counts. `end` stays null until
// the step is skipped or the session closes: "t" ran out, "s" skipped, "a" abandoned.

export const newLog = (routine) => ({
  started: null, ended: null, pos: 0, steps: routine.steps.map(() => ({ held: 0, end: null, confirm: null })),
});

const withSteps = (log, timeline, fn) => ({
  ...log, steps: log.steps.map((s, i) => fn({ ...s, full: timeline.steps[i].holdTo - timeline.steps[i].holdFrom }, i)).map(({ full, ...s }) => s),
});

/** Credit continuous playback from `from` to `to` to every hold it crossed (the phone may have been locked). */
export function advance(log, timeline, from, to) {
  if (!(to > from)) return log;
  const next = withSteps(log, timeline, (s, i) => {
    const { holdFrom, holdTo } = timeline.steps[i];
    const held = Math.min(s.full, s.held + Math.max(0, Math.min(to, holdTo) - Math.max(from, holdFrom)));
    return { ...s, held, end: s.end || (held >= s.full - TIMER_TOLERANCE_S ? "t" : null) };
  });
  return { ...next, pos: to };
}

export function skipFrom(log, timeline, t) {
  const i = stepAt(timeline, t);
  const seekTo = i + 1 < timeline.steps.length ? timeline.steps[i + 1].t0 : timeline.workEnd;
  return { seekTo, log: { ...withSteps(log, timeline, (s, k) => (k === i && !s.end ? { ...s, end: "s" } : s)), pos: seekTo } };
}

export function restartStep(log, timeline, t) {
  const i = stepAt(timeline, t);
  const seekTo = timeline.steps[i].t0;
  return { seekTo, log: { ...withSteps(log, timeline, (s, k) => (k === i ? { ...s, held: 0, end: null } : s)), pos: seekTo } };
}

export const finishSteps = (log) => ({ ...log, steps: log.steps.map((s) => ({ ...s, end: s.end || "a" })) });

/** Ended by mistake: the steps never reached are open again. */
export const reopen = (log) => ({
  ...log, ended: null, copied: false, steps: log.steps.map((s) => ({ ...s, end: s.end === "a" ? null : s.end })),
});

/** The code the owner pastes back. It carries its own routine, so a hand-made session imports too. */
export const encodeResult = (routine, log) =>
  pack("d=", {
    v: 1, r: toWire(routine), a: log.started || "", z: log.ended || "",
    p: log.steps.map((s) => [s.end || "a", Math.round(s.held), s.confirm]),
  });
