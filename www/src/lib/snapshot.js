// Read-side helpers over the collections: one place that loads every collection, builds
// the relationship index once per build, and exposes the small vocabulary the templates
// use. Templates never import astro:content directly for the index — they import this.
import { getCollection } from "astro:content";

import { buildIndex, COLLECTION_OF, connected } from "./edges.js";
import { hasPage } from "./url.js";
import { applyChapterSummaries, applyDerivedCovers } from "./chapter_truth.js";
import { applyChapterNumbers } from "./format.js";
import { editionFor, editionOrdinal } from "./chapter_editions.js";

let _cache = null;

// Astro's `reference()` validates a cross-collection id at build and then hands the
// template `{ collection, id }`. The templates want the id string (one vocabulary for
// `all.get(type, id)` and the edge index), so the reference fields are flattened here —
// the validation has already happened by the time this runs.
const REFERENCE_FIELDS = ["coach_id", "coach_a", "coach_b"];
function plainIds(data) {
  const o = { ...data };
  for (const k of REFERENCE_FIELDS) {
    if (o[k] && typeof o[k] === "object" && "id" in o[k]) o[k] = o[k].id;
  }
  return o;
}

/** Every object of every collection, plus the index. Built once per build process. */
export async function loadAll() {
  if (_cache) return _cache;
  const byType = {};
  const objects = [];
  for (const [type, collection] of Object.entries(COLLECTION_OF)) {
    const entries = await getCollection(collection);
    byType[type] = entries.map((e) => plainIds(e.data));
    for (const o of byType[type]) objects.push(o);
  }
  // #6177 (behind lib/chapter_truth.js CHAPTER_TRUTH_LIVE; a no-op while it is off): a published chapter with no stored
  // covered days reads the days the platform's rule gives every other chapter, so every page names one span for it.
  applyDerivedCovers(byType.chapter || []);
  // the editorial release (owner, review 14): chapters numbered date-first, one number on every page (format.js)
  applyChapterNumbers(byType.chapter || []);
  // the ONE summary rule (chapter_truth.js applyChapterSummaries): a served edition's own summary (#6193 B4), else the
  // owner-approved replacement (owner ruling 2026-11-22 §10, behind CHAPTER_TRUTH_LIVE), else the served one
  const editionDoc = await loadChapterEditions();
  applyChapterSummaries(byType.chapter || [], (id) => editionFor(editionDoc, id), undefined, undefined, editionOrdinal);
  const index = buildIndex(objects);
  const lookup = new Map(objects.map((o) => [`${o.type}:${o.id}`, o]));
  _cache = { byType, objects, index, get: (type, id) => lookup.get(`${type}:${id}`) || null };
  return _cache;
}

/** The Connected rail for one object, resolved to the objects themselves. */
export async function connectedTo(type, id, opts) {
  const all = await loadAll();
  // A row is a link, so an object with no page (a held chapter, url.js::hasPage) is never a row.
  const keep = (e) => hasPage(e.type, all.get(e.type, e.id));
  const { items, total, more } = connected(all.index, type, id, { ...opts, keep });
  return {
    total,
    more,
    items: items.map((e) => ({ ...e, object: all.get(e.type, e.id) })).filter((e) => e.object),
  };
}

/** The newest edition (the dated document the front page reads). */
export async function latestEdition() {
  const all = await loadAll();
  const eds = [...all.byType.edition].sort((a, b) => (a.as_of < b.as_of ? 1 : -1));
  return eds[0] || null;
}

/** "Day 56" from the edition, or nothing — never computed from the wall clock. */
export function dayLine(edition) {
  if (!edition || edition.day_n == null) return null;
  return `Day ${edition.day_n}`;
}

// ── data files beside the collections (not collections: one JSON per metric series, one
// pairs file). Read once per build from the snapshot directory the collections load from.
// Resolved from the build's working directory (`astro build` runs in www/, as the content
// loaders' paths do) — NOT from import.meta.url, which points into the bundled output.
// A missing directory or file is a broken export, not an empty data room: the build fails.
import { readFile, readdir } from "node:fs/promises";
import { join, resolve } from "node:path";

const SNAPSHOT_DIR = resolve(process.cwd(), "content", "snapshot");

let _mode = null;
/** "fixture" or "live" — the snapshot manifest's `mode`, read once per build. Throws when absent. */
export async function snapshotMode() {
  if (_mode) return _mode;
  _mode = JSON.parse(await readFile(join(SNAPSHOT_DIR, "manifest.json"), "utf8")).mode;
  return _mode;
}
let _series = null;
let _pairs = null;

/** Every metric series in the snapshot, keyed by metric id. */
export async function loadSeries() {
  if (_series) return _series;
  const out = {};
  const dir = join(SNAPSHOT_DIR, "series");
  const names = await readdir(dir); // throws when the exporter did not write series/
  for (const name of names) {
    if (!name.endsWith(".json")) continue;
    out[name.slice(0, -5)] = JSON.parse(await readFile(join(dir, name), "utf8"));
  }
  _series = out;
  return out;
}

/** The precomputed pair statistics (the platform's numbers; the island reads, never computes). */
export async function loadPairs() {
  if (_pairs) return _pairs;
  _pairs = JSON.parse(await readFile(join(SNAPSHOT_DIR, "pairs.json"), "utf8")); // throws when absent
  return _pairs;
}

let _journey = null;
/** The Journey's data file (#5579): the platform's published weight-story figures, or its absent record. */
export async function loadJourney() {
  if (_journey) return _journey;
  _journey = JSON.parse(await readFile(join(SNAPSHOT_DIR, "journey.json"), "utf8")); // throws when absent: the exporter always writes it
  return _journey;
}

let _ownWords = null;
/** The owner's approved first-person lines as the platform serves them (owner ruling 2026-11-15): the exporter always
 *  writes the file (absent when the route did not answer). A snapshot made before it existed reads as absent, so every
 *  placement renders nothing — never a guess. Pages read it only through lib/own_words.js::ownWords. */
export async function loadOwnWords() {
  if (_ownWords) return _ownWords;
  try {
    _ownWords = JSON.parse(await readFile(join(SNAPSHOT_DIR, "own_words.json"), "utf8"));
  } catch {
    _ownWords = { state: "absent", quotes: [] };
  }
  return _ownWords;
}

let _forecasts = null;
/** The rules-based platform forecasts (#6170): written by the producer ONLY when the public route served one (none while
 *  the stream is dark) or on a private WEB_FORECAST=1 fixture export. Absent = no forecast = no page (never an error). */
export async function loadForecasts() {
  if (_forecasts) return _forecasts;
  try {
    _forecasts = JSON.parse(await readFile(join(SNAPSHOT_DIR, "forecasts.json"), "utf8"));
  } catch {
    _forecasts = { forecasts: [] };
  }
  return _forecasts;
}

let _chapterCorrections = null;
/** The approved, platform-signed chapter corrections (#6177): the exporter always writes the file (absent when the
 *  route did not serve the field). A snapshot made before it existed reads as absent, so nothing is placed. Pages
 *  read it only through lib/chapter_corrections.js::correctionsFor. */
export async function loadChapterCorrections() {
  if (_chapterCorrections) return _chapterCorrections;
  try {
    _chapterCorrections = JSON.parse(await readFile(join(SNAPSHOT_DIR, "chapter_corrections.json"), "utf8"));
  } catch {
    _chapterCorrections = { state: "absent", corrections: [] };
  }
  return _chapterCorrections;
}

let _chapterEditions = null;
/** Approved second editions (#6193): the exporter writes chapter_editions.json ONLY while the platform's switch is on,
 *  so a missing file is the switch off — nothing is placed and no first-edition page is built. Pages read it only
 *  through lib/chapter_editions.js. */
export async function loadChapterEditions() {
  if (_chapterEditions) return _chapterEditions;
  try {
    _chapterEditions = JSON.parse(await readFile(join(SNAPSHOT_DIR, "chapter_editions.json"), "utf8"));
  } catch {
    _chapterEditions = { state: "absent", editions: [] };
  }
  return _chapterEditions;
}

let _calibration = null;
/** The Coaching Room's data file (CR1, built dark): written by the producer ONLY on a WEB_ROOM=1 export and read only
 *  by room pages, which exist only on a room build. Throws when absent — a room build over a flag-off snapshot is a
 *  setup error, not an empty room (re-export with WEB_ROOM=1). */
export async function loadCalibration() {
  if (_calibration) return _calibration;
  _calibration = JSON.parse(await readFile(join(SNAPSHOT_DIR, "calibration.json"), "utf8"));
  return _calibration;
}

let _structured;
/** The structured prediction record, method 2 (#6408): structured.json is written by the producer ONLY while
 *  /api/calibration serves a live `method_2` block (never while its switch is off) or on a private WEB_STRUCTURED=1
 *  fixture export. Absent = null = every method 2 section renders nothing (never an error). */
export async function loadStructured() {
  if (_structured !== undefined) return _structured;
  try {
    _structured = JSON.parse(await readFile(join(SNAPSHOT_DIR, "structured.json"), "utf8"));
  } catch {
    _structured = null;
  }
  return _structured;
}

let _coachRoom = null;
/** The Coaching Room's coach profiles (CR2, built dark): written ONLY on a WEB_ROOM=1 export, read only by room pieces,
 *  which render nothing with the switch off. Throws when absent — re-export with WEB_ROOM=1. */
export async function loadCoachRoom() {
  if (_coachRoom) return _coachRoom;
  _coachRoom = JSON.parse(await readFile(join(SNAPSHOT_DIR, "coach_room.json"), "utf8"));
  return _coachRoom;
}

let _lab = null;
/** The Laboratory's data file (L1, built dark): written by the producer ONLY on a WEB_LAB=1 export and read only by
 *  Lab pages, which exist only on a Lab build. Throws when absent — a Lab build over a flag-off snapshot is a setup
 *  error, not an empty Lab (re-export with WEB_LAB=1). */
export async function loadLab() {
  if (_lab) return _lab;
  _lab = JSON.parse(await readFile(join(SNAPSHOT_DIR, "lab.json"), "utf8"));
  return _lab;
}

let _asOf = null;
/** The snapshot's as-of day (the manifest's `as_of`), read once per build: the "this month" of the room's ledger view
 *  (CR3). Never the wall clock. Read only by room pages. */
export async function snapshotAsOf() {
  if (_asOf) return _asOf;
  _asOf = JSON.parse(await readFile(join(SNAPSHOT_DIR, "manifest.json"), "utf8")).as_of || null;
  return _asOf;
}

let _generatedAt;
/** The instant the snapshot was taken (the manifest's `generated_at`, its only clock), read once per build — the
 *  homepage's snapshot stamp (#6654). Null when the manifest carries none. */
export async function snapshotGeneratedAt() {
  if (_generatedAt !== undefined) return _generatedAt;
  _generatedAt = JSON.parse(await readFile(join(SNAPSHOT_DIR, "manifest.json"), "utf8")).generated_at || null;
  return _generatedAt;
}

let _story = null;
/** The Human Story's data file (HS1, built dark): written by the producer ONLY on a WEB_STORY=1 export and read only by
 *  story pages and the self-gating entry, which exist only on a story build. Throws when absent — re-export with
 *  WEB_STORY=1. */
export async function loadStory() {
  if (_story) return _story;
  _story = JSON.parse(await readFile(join(SNAPSHOT_DIR, "story.json"), "utf8"));
  return _story;
}
