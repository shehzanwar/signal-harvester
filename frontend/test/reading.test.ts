// Next story, the read rule, bulk marking and reading time.
import assert from "node:assert/strict";
import { test } from "node:test";
import { listOrder, marksRead, notYet, placeIn, readingMinutes, withAll } from "../src/lib/reading.ts";

const rows = (...ids: string[]) => ids.map((id) => ({ id }));

test("Next follows Today's sections in screen order and stops at the finish line", () => {
  const today = [...rows("must1", "must2"), ...rows("team1"), ...rows("you1", "you2"), { id: "only1", extra: true }];
  assert.deepEqual(listOrder(today), ["must1", "must2", "team1", "you1", "you2"]);
});

test("repeats are walked once and folded muted stories are left out", () => {
  assert.deepEqual(listOrder([...rows("a", "b"), { id: "m", folded: true }, ...rows("a", "c")]), ["a", "b", "c"]);
});

test("a story's place, the last story, and a story with no list", () => {
  assert.deepEqual(placeIn(["a", "b", "c"], "a"), { at: 1, total: 3, next: "b" });
  assert.deepEqual(placeIn(["a", "b", "c"], "c"), { at: 3, total: 3, next: null });
  assert.equal(placeIn(["a", "b"], "z"), null);
  assert.equal(placeIn([], "a"), null);
});

test("leaving marks read from 10 seconds, Next marks it at once", () => {
  assert.equal(marksRead({ next: false, openMs: 9_999, turnedOff: false }), false);
  assert.equal(marksRead({ next: false, openMs: 9_000, turnedOff: false }), false);
  assert.equal(marksRead({ next: false, openMs: 10_000, turnedOff: false }), true);
  assert.equal(marksRead({ next: true, openMs: 0, turnedOff: false }), true);
});

test("Read turned off by hand holds, by Next and by time", () => {
  assert.equal(marksRead({ next: true, openMs: 0, turnedOff: true }), false);
  assert.equal(marksRead({ next: false, openMs: 60_000, turnedOff: true }), false);
});

test("Undo after a bulk mark leaves the stories that were already read", () => {
  const before = new Set(["a"]);
  const changed = notYet(before, ["a", "b", "c", "b"]);
  assert.deepEqual(changed, ["b", "c"]);
  const after = withAll(before, changed, true);
  assert.deepEqual([...after], ["a", "b", "c"]);
  assert.deepEqual([...withAll(after, changed, false)], ["a"]);
  // Setting twice does not flip.
  assert.deepEqual([...withAll(withAll(after, changed, true), [], false)], ["a", "b", "c"]);
});

test("reading time is the words over 230, rounded up", () => {
  const text = (n: number) => Array.from({ length: n }, () => "word").join(" ");
  assert.equal(readingMinutes(text(1)), 1);
  assert.equal(readingMinutes(text(230)), 1);
  assert.equal(readingMinutes(text(231)), 2);
  assert.equal(readingMinutes(text(14_478)), 63);
  assert.equal(readingMinutes(" \n "), 0);
});
