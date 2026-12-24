import assert from "node:assert/strict";
import { test } from "node:test";
import { SECTIONS, sectionTabs } from "../src/lib/home.ts";

const all = SECTIONS.map((s) => s.key as string);

test("without the reader's own settings every tab stays, in the same order", () => {
  const order = [...all].reverse();
  assert.deepEqual(sectionTabs(order, undefined), order);
});

test("with them, only sections that have a feed get a tab", () => {
  assert.deepEqual(sectionTabs(all, ["games", "sports", "world"]), ["world", "sports", "games"]);
});
