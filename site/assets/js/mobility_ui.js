// mobility_ui.js — the mobility timer page. It plays the routine carried in the link's fragment and
// ends on a code the owner pastes into the planning chat. Progress stays on this phone.
import {
  advance, buildTimeline, decodeFragment, encodeResult, finishSteps, newLog, reopen, restartStep, skipFrom, stepAt,
} from "/assets/js/mobility_segments.js";
import { createTrackPlayer, loadClips } from "/assets/js/mobility_track.js";
import { createLivePlayer } from "/assets/js/mobility_live.js";

const $ = (id) => document.getElementById(id);
const SIDE = { b: "", l: "Left side", r: "Right side" };
const base = document.baseURI.split("#")[0];
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const show = (id) => ["ready", "run", "end", "problem"].forEach((x) => { $(x).hidden = x !== id; });

let routine, timeline, log, clips, player, last = 0, mode = "track";
let turn = 0; // which prepare() is current: a player that arrives after a newer one started is thrown away
let starting = false; // between Start and the first true position, the clock proves nothing
const key = () => `mobility-${routine.id}`;
const save = () => { try { localStorage.setItem(key(), JSON.stringify(log)); } catch { /* private mode */ } };
const load = () => { try { return JSON.parse(localStorage.getItem(key())); } catch { return null; } };

function problem(message) { $("problem-text").textContent = message; show("problem"); }

function credit() {
  if (starting) return;
  const now = player.time();
  if (now > last) log = advance(log, timeline, last, now);
  last = now;
  save();
}
function jump({ seekTo, log: next }) { log = next; player.seek(seekTo); last = seekTo; save(); draw(); }

function draw() {
  const t = player.time();
  const i = stepAt(timeline, t);
  const step = routine.steps[i];
  const { holdFrom, holdTo } = timeline.steps[i];
  const getting = t < holdFrom;
  $("pose").textContent = step.name;
  $("side").textContent = [SIDE[step.side], step.dose === "r" ? `${step.amount} reps` : ""].filter(Boolean).join(" · ");
  $("count").textContent = clock(Math.ceil(getting ? holdFrom - t : Math.max(0, holdTo - t)));
  $("phase").textContent = getting ? "Get into position" : "Hold";
  if (!getting && step.dose === "r") $("phase").textContent = "Move slowly";
  const next = routine.steps[i + 1];
  $("next").textContent = next ? `Next: ${[next.name, SIDE[next.side].toLowerCase()].filter(Boolean).join(", ")}` : "Last one";
  $("place").textContent = `${i + 1} of ${routine.steps.length} · ${clock(Math.max(0, timeline.workEnd - t))} left`;
  $("toggle").textContent = player.playing() ? "Pause" : "Resume";
  player.label([step.name, SIDE[step.side]].filter(Boolean).join(", "), $("place").textContent);
}

function on(event) {
  if (!player) return;
  if (event === "error") return problem("The session audio did not load. Reload, or use the screen-on mode.");
  if (event === "ended") { credit(); return finish(); }
  credit();
  if (event === "skip") jump(skipFrom(log, timeline, last));
  else if (event === "restart") jump(restartStep(log, timeline, last));
  else draw();
}

const canPlay = (yes) => { $("start").disabled = !yes; $("resume").disabled = !yes; };

async function prepare() {
  const mine = ++turn;
  canPlay(false);
  $("status").textContent = "Preparing the session…";
  player?.close();
  player = null;
  try {
    clips = clips || await loadClips(timeline.cues.flatMap((c) => c.clips), base);
    const make = mode === "track" ? createTrackPlayer : createLivePlayer;
    const made = await make({ timeline, clips, sessionId: routine.id, base, on: (event) => { if (mine === turn) on(event); } });
    if (mine !== turn) return made.close();
    player = made;
    canPlay(true);
    $("status").textContent = mode === "track"
      ? "Works with the phone locked. Other audio will stop."
      : "Keep this page open. Plays over your music; the ringer must be on.";
  } catch (e) {
    if (mine === turn) $("status").textContent = `${e.message}. Try the other mode.`;
  }
}

async function begin(from) {
  if (from === 0) log = newLog(routine);
  log.started = log.started || new Date().toISOString();
  starting = true;
  player.seek(from);
  try { await player.play(); } catch (e) { $("status").textContent = `Could not start: ${e.message}`; return; } finally { starting = false; }
  if (from) player.seek(from); // Safari can drop a seek made before the first play
  last = from;
  show("run");
  draw();
}

function finish() {
  const done = player;
  player = null;
  done.close();
  log = { ...finishSteps(log), ended: log.ended || new Date().toISOString() };
  save();
  drawEnd();
}

async function drawEnd() {
  show("end");
  $("carry-on").hidden = !log.steps.some((s) => s.end === "a");
  $("review").replaceChildren(...routine.steps.map((s, i) => {
    const li = document.createElement("li");
    const label = document.createElement("label");
    label.textContent = [s.name, SIDE[s.side]].filter(Boolean).join(", ");
    li.append(label);
    if (log.steps[i].end !== "t") {
      li.append(` ${log.steps[i].end === "s" ? "skipped" : "not reached"}, ${clock(log.steps[i].held)} held`);
      return li;
    }
    const pick = document.createElement("select");
    pick.id = `confirm-${i}`;
    label.htmlFor = pick.id;
    for (const [value, text] of [["", "not answered"], ["d", "done as timed"], ["m", "modified"], ["n", "not done"]]) pick.add(new Option(text, value));
    pick.value = log.steps[i].confirm || "";
    pick.addEventListener("change", () => { log.steps[i].confirm = pick.value || null; save(); code(); });
    li.append(pick);
    return li;
  }));
  await code();
}
async function code() { $("code").value = await encodeResult(routine, log); $("copied").textContent = ""; }

async function ready() {
  $("resume").hidden = !(log.pos > 0);
  $("resume").textContent = `Resume at ${clock(log.pos)}`;
  show("ready");
  await prepare();
}

$("carry-on").addEventListener("click", () => { log = reopen(log); save(); ready(); });
$("again").addEventListener("click", () => {
  if (!log.copied) {
    log.copied = true; // asked once
    $("copied").textContent = "This result is not copied yet. Tap Do it again once more to drop it.";
    return;
  }
  log = newLog(routine);
  save();
  ready();
});
$("start").addEventListener("click", () => begin(0));
$("resume").addEventListener("click", () => begin(log.pos));
$("mode").addEventListener("change", () => { mode = $("mode").value; prepare(); });
$("toggle").addEventListener("click", () => (player.playing() ? player.pause() : player.play()));
$("skip").addEventListener("click", () => { credit(); jump(skipFrom(log, timeline, last)); });
$("stop").addEventListener("click", () => { credit(); finish(); });
$("all-done").addEventListener("click", () => {
  log.steps.forEach((s) => { if (s.end === "t" && !s.confirm) s.confirm = "d"; });
  save();
  drawEnd();
});
$("copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("code").value); log.copied = true; save(); $("copied").textContent = "Copied. Paste it into the planning chat."; }
  catch { $("code").select(); $("copied").textContent = "Select and copy the code above."; }
});
document.addEventListener("visibilitychange", () => { if (!document.hidden && player && !$("run").hidden) { credit(); draw(); } });
window.addEventListener("hashchange", () => location.reload());

(async () => {
  try { routine = await decodeFragment(location.hash); }
  catch { return problem("Open this page from the link in your plan. This link has no readable session in it."); }
  timeline = buildTimeline(routine);
  log = load() || newLog(routine);
  $("title").textContent = `${Math.round(timeline.workEnd / 60)} minutes, ${new Set(routine.steps.map((s) => s.pose)).size} poses`;
  $("list").replaceChildren(...routine.steps.map((s) => {
    const li = document.createElement("li");
    li.textContent = [s.name, SIDE[s.side], s.dose === "r" ? `${s.amount} reps` : clock(s.amount)].filter(Boolean).join(" · ");
    return li;
  }));
  await (log.ended ? drawEnd() : ready());
})();
