// mobility_live.js — the fallback player: the screen stays awake and each cue is played as it falls
// due, mixed over whatever else is playing. It cannot run with the phone locked, so leaving the page
// pauses it rather than letting holds pass in silence.
import { cuesBetween } from "/assets/js/mobility_segments.js";

export async function createLivePlayer({ timeline, clips, on }) {
  const ctx = new AudioContext();
  let offset = 0;
  let startedAt = null;
  let cued = -0.001;
  let lock = null;
  const time = () => Math.min(timeline.total, offset + (startedAt === null ? 0 : (performance.now() - startedAt) / 1000));

  const speak = (names) => {
    let at = ctx.currentTime + 0.05;
    for (const name of names) {
      const node = ctx.createBufferSource();
      node.buffer = clips.get(name);
      node.connect(ctx.destination);
      node.start(at);
      at += node.buffer.duration + 0.2;
    }
  };
  const awake = async () => { try { lock = await navigator.wakeLock?.request("screen"); } catch { lock = null; } };
  const pause = () => {
    if (startedAt === null) return;
    offset = time();
    startedAt = null;
    lock?.release();
    on("state");
  };
  const timer = setInterval(() => {
    if (startedAt === null) return;
    const t = time();
    const due = cuesBetween(timeline, cued, t);
    if (due.length) speak(due[due.length - 1].clips);
    cued = t;
    on("tick");
    if (t >= timeline.total) { pause(); on("ended"); }
  }, 200);
  const hidden = () => { if (document.hidden) pause(); };
  document.addEventListener("visibilitychange", hidden);
  ctx.onstatechange = () => { if (ctx.state !== "running") pause(); }; // a call took the sound: a hold must not pass in silence

  return {
    play: async () => { if (navigator.audioSession) navigator.audioSession.type = "ambient"; await ctx.resume(); startedAt = performance.now(); await awake(); on("state"); },
    pause,
    seek: (t) => { offset = t; cued = t - 0.001; if (startedAt !== null) startedAt = performance.now(); },
    time,
    playing: () => startedAt !== null,
    label: () => {},
    close: () => { pause(); clearInterval(timer); document.removeEventListener("visibilitychange", hidden); ctx.close(); },
  };
}
