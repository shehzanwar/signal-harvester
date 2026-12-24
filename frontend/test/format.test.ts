import assert from "node:assert/strict";
import { test } from "node:test";
import { ago, pastDay } from "../src/hub/format.ts";

// Built from local parts, so the checks hold in any time zone.
const local = (day: number, h: number, m = 0) => new Date(2026, 11, day, h, m).toISOString();
const now = new Date(2026, 11, 14, 9, 30);

test("minutes and hours on the same day", () => {
  assert.equal(ago(new Date(now.getTime() - 30_000).toISOString(), now), "Just now");
  assert.equal(ago(local(14, 9, 6), now), "24m ago");
  assert.equal(ago(local(14, 8, 30), now), "1h ago");
  assert.equal(ago(local(14, 0, 5), now), "9h ago");
});

test("the day before is Yesterday, even a few hours ago", () => {
  assert.equal(ago(local(13, 23, 50), now), "Yesterday");
  assert.equal(ago(local(13, 6), now), "Yesterday");
});

test("days up to a week, then the date", () => {
  assert.equal(ago(local(12, 22), now), "2d ago");
  assert.equal(ago(local(8, 12), now), "6d ago");
  assert.equal(ago(local(7, 12), now), "Dec 7");
});

test("a clock a little ahead, a missing time and nonsense give no wrong answer", () => {
  assert.equal(ago(local(14, 9, 31), now), "Just now");
  assert.equal(ago(undefined, now), "");
  assert.equal(ago("not a date", now), "");
});

test("an older story's date carries the year only when it isn't this one", () => {
  const now = new Date(2026, 11, 20);
  assert.equal(pastDay("2026-09-12T12:00:00", now), "Sep 12");
  assert.equal(pastDay("2025-09-12T12:00:00", now), "Sep 12, 2025");
  assert.equal(pastDay(null, now), "");
});
