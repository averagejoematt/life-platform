// mobility_track.js — renders the whole session as one quiet audio file and plays it like a podcast.
// One media file is what a locked iPhone keeps playing, so every cue sounds on time with the screen
// off, and the lock screen and headphone buttons pause and skip.

const RATE = 11025;
const CACHE = "mobility-track";
const GAP_S = 0.2;

export async function loadClips(names, base) {
  const ctx = new OfflineAudioContext(1, 1, RATE);
  const out = new Map();
  await Promise.all([...new Set(names)].map(async (name) => {
    const res = await fetch(new URL(`audio/${name}.mp3`, base));
    if (!res.ok) throw new Error(`the "${name}" cue is missing`);
    out.set(name, await ctx.decodeAudioData(await res.arrayBuffer()));
  }));
  return out;
}

/** 8-bit mono WAV: silence everywhere, the cues laid in at their times. */
export function renderWav(timeline, clips) {
  const n = Math.ceil(timeline.total * RATE);
  const bytes = new Uint8Array(44 + n).fill(128, 44);
  const v = new DataView(bytes.buffer);
  const text = (at, s) => [...s].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); v.setUint32(4, 36 + n, true); text(8, "WAVEfmt "); v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, RATE, true); v.setUint32(28, RATE, true);
  v.setUint16(32, 1, true); v.setUint16(34, 8, true); text(36, "data"); v.setUint32(40, n, true);
  for (const cue of timeline.cues) {
    let at = Math.round(cue.t * RATE);
    for (const name of cue.clips) {
      const pcm = clips.get(name).getChannelData(0);
      for (let i = 0; i < pcm.length && at + i < n; i += 1) {
        bytes[44 + at + i] = 128 + Math.round(Math.max(-1, Math.min(1, pcm[i])) * 127);
      }
      at += pcm.length + Math.round(GAP_S * RATE);
    }
  }
  return new Blob([bytes], { type: "audio/wav" });
}

async function workerReady(base) {
  if (!("serviceWorker" in navigator)) throw new Error("this browser cannot hold the audio track");
  const reg = await navigator.serviceWorker.register(new URL("track-sw.js", base), { scope: new URL("./", base).pathname });
  const worker = reg.installing || reg.waiting || reg.active;
  if (worker.state !== "activated") {
    await new Promise((ok, no) => worker.addEventListener("statechange", () => {
      if (worker.state === "activated") ok();
      if (worker.state === "redundant") no(new Error("the audio helper did not start"));
    }));
  }
  if (!navigator.serviceWorker.controller) {
    await new Promise((ok, no) => {
      navigator.serviceWorker.addEventListener("controllerchange", ok, { once: true });
      setTimeout(() => (navigator.serviceWorker.controller ? ok() : no(new Error("reload the page once"))), 4000);
    });
  }
}

export async function createTrackPlayer({ timeline, clips, sessionId, base, on }) {
  await workerReady(base);
  const url = new URL(`track/${sessionId}.wav`, base);
  const cache = await caches.open(CACHE);
  for (const old of await cache.keys()) await cache.delete(old);
  await cache.put(url.pathname, new Response(renderWav(timeline, clips), { headers: { "Content-Type": "audio/wav" } }));

  const audio = new Audio();
  audio.preload = "auto";
  audio.src = url.href;
  for (const [event, name] of [["play", "state"], ["pause", "state"], ["ended", "ended"], ["timeupdate", "tick"], ["error", "error"]]) {
    audio.addEventListener(event, () => on(name));
  }
  const media = navigator.mediaSession;
  const controls = { play: () => audio.play(), pause: () => audio.pause(), nexttrack: () => on("skip"), previoustrack: () => on("restart") };
  let holding = false; // only the player he started owns the lock screen
  const lockScreen = (yes) => {
    if (!media || yes === holding) return;
    holding = yes;
    for (const [action, fn] of Object.entries(controls)) {
      try { media.setActionHandler(action, yes ? fn : null); } catch { /* an action this browser lacks */ }
    }
    if (!yes) media.metadata = null;
  };
  return {
    play: () => { if (navigator.audioSession) navigator.audioSession.type = "playback"; lockScreen(true); return audio.play(); },
    pause: () => audio.pause(),
    seek: (t) => { audio.currentTime = t; },
    time: () => audio.currentTime,
    playing: () => !audio.paused && !audio.ended,
    label: (title, sub) => { if (media) media.metadata = new MediaMetadata({ title, artist: sub, album: "Mobility" }); },
    close: () => { lockScreen(false); audio.pause(); audio.removeAttribute("src"); },
  };
}
