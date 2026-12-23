// Previous coverage, on a made-up file.
import assert from "node:assert/strict";
import { test } from "node:test";
import { pastOf, type PastStory, type PreviousFile } from "../src/lib/previous.ts";

const past = (title: string, tier = "T2"): PastStory => ({
  title, outlet: "Outlet", date: "2026-11-01T10:00:00+00:00", url: "https://example.org", summary: "", tier, tags: [],
});
const file: PreviousFile = {
  stories: { now: ["a", "b", "gone", "c"] },
  items: { a: past("A"), b: past("Muted"), c: past("Muted", "T1") },
};

test("the listed stories come in order, without muted or missing ones", () => {
  const found = pastOf(file, "now", (s) => s.title === "Muted");
  assert.deepEqual(found.map(([id]) => id), ["a", "c"]); // a Critical one is never muted away
});

test("no file or no list shows nothing", () => {
  assert.deepEqual(pastOf(null, "now", () => false), []);
  assert.deepEqual(pastOf(file, "other", () => false), []);
});
