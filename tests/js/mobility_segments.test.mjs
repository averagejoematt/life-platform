import test from "node:test";
import assert from "node:assert/strict";
import {
  advance, buildTimeline, cuesBetween, decodeFragment, encodeResult, finishSteps, newLog, packRoutine, restartStep, skipFrom, stepAt,
} from "../../site/assets/js/mobility_segments.js";

const hold = (pose, side, s, tr = 10) => ({ pose, name: pose, side, dose: "s", amount: s, est: s, transition: tr });
const routine = (steps) => ({ id: "a1b2c3d4e5f6", date: "2026-12-30", kind: "hips", mode: "express", context: "standalone", steps });
const R = routine([hold("pigeon", "l", 120), hold("pigeon", "r", 120, 8), hold("child", "b", 60),
  { pose: "cat-cow", name: "Cat Cow", side: "b", dose: "r", amount: 10, est: 60, transition: 10 }]);

test("each step is its transition then its hold, end to end", () => {
  const t = buildTimeline(R);
  assert.deepEqual(t.steps.map((s) => [s.t0, s.holdFrom, s.holdTo]), [[0, 10, 130], [130, 138, 258], [258, 268, 328], [328, 338, 398]]);
  assert.equal(t.workEnd, 398);
  assert.ok(t.total > 398 && t.total <= 408);
});

test("cues: name and side, switch between sides, halfway only for long holds, reps, done", () => {
  const { cues } = buildTimeline(R);
  const at = (x) => cues.filter((c) => Math.abs(c.t - x) < 0.01).map((c) => c.clips);
  assert.deepEqual(at(0), [["pigeon", "left"]]);
  assert.deepEqual(at(130), [["chime", "switch", "right"]]);
  assert.deepEqual(at(258), [["chime", "child"]]);
  assert.deepEqual(at(328), [["chime", "cat-cow", "reps_10"]]);
  assert.deepEqual(at(398), [["chime", "done"]]);
  assert.deepEqual(at(70), [["tick"]]); // halfway through the 120 s hold
  assert.deepEqual(at(298), []); // a 60 s hold has no halfway tick
  assert.deepEqual(at(10), [["tick"]]); // the hold starts
});

test("skipping lands on the next step and records the part that was held", () => {
  const t = buildTimeline(R);
  let log = advance(newLog(R), t, 0, 50);
  const s = skipFrom(log, t, 50);
  assert.equal(s.seekTo, 130);
  assert.equal(s.log.steps[0].end, "s");
  assert.equal(Math.round(s.log.steps[0].held), 40);
  assert.equal(skipFrom(newLog(R), t, 390).seekTo, t.workEnd);
});

test("a gap while the phone was locked is credited to every hold it covered", () => {
  const t = buildTimeline(R);
  const log = advance(newLog(R), t, 20, 300);
  assert.deepEqual(log.steps.map((s) => Math.round(s.held)), [110, 120, 32, 0]);
  const done = finishSteps(advance(newLog(R), t, 0, 398));
  assert.deepEqual(done.steps.map((s) => s.end), ["t", "t", "t", "t"]);
});

test("ending early leaves the rest abandoned, never completed", () => {
  const t = buildTimeline(R);
  const log = finishSteps(advance(newLog(R), t, 0, 200));
  assert.deepEqual(log.steps.map((s) => s.end), ["t", "a", "a", "a"]);
  assert.equal(log.steps[3].held, 0);
});

test("restarting a step forgets its first attempt", () => {
  const t = buildTimeline(R);
  const r = restartStep(advance(newLog(R), t, 0, 60), t, 60);
  assert.equal(r.seekTo, 0);
  assert.equal(r.log.steps[0].held, 0);
});

test("stepAt and cuesBetween", () => {
  const t = buildTimeline(R);
  assert.equal(stepAt(t, 129.9), 0);
  assert.equal(stepAt(t, 130), 1);
  assert.equal(stepAt(t, 9999), 3);
  assert.deepEqual(cuesBetween(t, 129, 131).map((c) => c.clips[0]), ["chime"]);
  assert.deepEqual(cuesBetween(t, 131, 131), []);
});

test("a link round-trips and a damaged one is refused", async () => {
  const link = await packRoutine(R);
  assert.deepEqual(await decodeFragment("#" + link), R);
  await assert.rejects(decodeFragment("#" + link.slice(0, -10)));
  await assert.rejects(decodeFragment(""));
});

test("the result code is stable for the same finished session", async () => {
  const log = { ...finishSteps(advance(newLog(R), buildTimeline(R), 0, 398)), started: "a", ended: "b" };
  assert.equal(await encodeResult(R, log), await encodeResult(R, log));
});
