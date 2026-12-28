// track-sw.js — hands the timer its own rendered session track as an ordinary same-origin file.
// The site's security policy refuses audio made inside a page, and a locked iPhone only keeps playing
// a real media file. The page stores the track in the cache; this worker serves it, byte ranges
// included (Safari asks for ranges). It answers nothing else, and nothing leaves the phone.
const CACHE = "mobility-track";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin || !url.pathname.includes("/mobility/track/")) return;
  e.respondWith(serve(url.pathname, e.request.headers.get("range")));
});

async function serve(path, range) {
  const hit = await (await caches.open(CACHE)).match(path);
  if (!hit) return new Response("", { status: 404 });
  const blob = await hit.blob();
  const headers = { "Content-Type": "audio/wav", "Accept-Ranges": "bytes" };
  const m = /^bytes=(\d*)-(\d*)$/.exec(range || "");
  if (!m || (!m[1] && !m[2])) return new Response(blob, { headers: { ...headers, "Content-Length": String(blob.size) } });
  const start = m[1] ? Number(m[1]) : Math.max(0, blob.size - Number(m[2]));
  const end = m[1] && m[2] ? Math.min(Number(m[2]), blob.size - 1) : blob.size - 1;
  if (start > end) return new Response("", { status: 416, headers: { "Content-Range": `bytes */${blob.size}` } });
  return new Response(blob.slice(start, end + 1, "audio/wav"), {
    status: 206,
    headers: { ...headers, "Content-Range": `bytes ${start}-${end}/${blob.size}`, "Content-Length": String(end - start + 1) },
  });
}
