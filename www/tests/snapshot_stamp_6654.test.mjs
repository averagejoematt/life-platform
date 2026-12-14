// #6654 (owner, 2026-12-13): the homepage states when its static snapshot was taken — the manifest's `generated_at`, in
// Pacific time and words — and carries the instant machine-readably for the nightly snapshot-age check. Synthetic instants.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { snapshotStamp } from "../src/lib/editorial.js";

test("a UTC instant reads as the Pacific morning it was taken, in words", () => {
  assert.deepEqual(snapshotStamp("2026-12-13T15:36:08+00:00"), { at: "2026-12-13T15:36:08Z", words: "13 December 2026, 7:36 am PT" });
  // summer time: the same wall-clock build lands an hour later in PT
  assert.equal(snapshotStamp("2026-07-01T15:34:00Z").words, "1 July 2026, 8:34 am PT");
  // the Pacific date, not the UTC date: 02:10Z on the 14th is the evening of the 13th
  assert.equal(snapshotStamp("2026-12-14T02:10:00Z").words, "13 December 2026, 6:10 pm PT");
  assert.equal(snapshotStamp("2026-12-14T08:05:00Z").words, "14 December 2026, 12:05 am PT");
});

test("no instant, or one without a zone, prints no stamp", () => {
  for (const bad of [null, undefined, "", "2026-12-13", "2026-12-13T15:36:08", "yesterday", 1765640168]) {
    assert.equal(snapshotStamp(bad), null, String(bad));
  }
});

test("the built homepage carries the stamp beside the data line, and the data line's words are unchanged", { skip: !existsSync(new URL("../dist/index.html", import.meta.url)) }, () => {
  const html = readFileSync(new URL("../dist/index.html", import.meta.url), "utf8");
  const m = /<p class="ed-dataline ed-stamp" data-snapshot-at="([^"]+)">\s*Snapshot taken <time datetime="([^"]+)">([^<]+)<\/time> · rebuilt each morning\s*<\/p>/.exec(html);
  assert.ok(m, "the stamp line is on the homepage");
  assert.equal(m[1], m[2]);
  assert.equal(snapshotStamp(m[1]).words, m[3]);
  const line = /<p class="ed-dataline" data-progress-line[^>]*>([^<]+)<\/p>/.exec(html);
  assert.ok(line && /^Day \d+ · latest weigh-in [\d.]+ lb on \d{1,2} \w+ \d{4} · [\d.]+ lb (below|above) the \d{1,2} \w+ start \([\d.]+ lb\)$/.test(line[1]), line && line[1]);
  assert.ok(html.indexOf("data-progress-line") < html.indexOf("data-snapshot-at"), "the stamp follows the data line");
});
