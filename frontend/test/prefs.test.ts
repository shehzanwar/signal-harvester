// Settings saved by the app before the hub must still load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_CATEGORY_ORDER, parsePrefs, tabOrder } from "../src/lib/prefsData.ts";

test("settings from the old app load, keeping mutes and dropping category interest", () => {
  const prefs = parsePrefs({
    mutedTags: ["golf"], mutedKeywords: ["royals"], categoryInterest: { sports: "low" },
    categoryOrder: ["technology", "finance", "politics", "sports", "world"],
  });
  assert.deepEqual(prefs, { mutedTags: ["golf"], mutedKeywords: ["royals"], categoryOrder: DEFAULT_CATEGORY_ORDER, pinnedSections: [], textSize: "normal" });
});

test("an order the owner changed is kept, with the new sections added at the end", () => {
  const prefs = parsePrefs({ categoryOrder: ["sports", "world", "politics", "technology", "finance"] });
  assert.deepEqual(prefs.categoryOrder, ["sports", "world", "politics", "technology", "finance", "entertainment", "games"]);
});

test("nonsense becomes the defaults", () => {
  for (const raw of [null, 5, "x", { mutedTags: "golf" }]) {
    assert.deepEqual(parsePrefs(raw), { mutedTags: [], mutedKeywords: [], categoryOrder: DEFAULT_CATEGORY_ORDER, pinnedSections: [], textSize: "normal" });
  }
});

test("pinned sections are kept, unknown ones dropped, and they lead the tab order", () => {
  const prefs = parsePrefs({ pinnedSections: ["sports", "nonsense", "sports", "finance"] });
  assert.deepEqual(prefs.pinnedSections, ["sports", "finance"]);
  assert.deepEqual(tabOrder(prefs.categoryOrder, prefs.pinnedSections),
    ["sports", "finance", "world", "politics", "entertainment", "games", "technology"]);
  assert.deepEqual(tabOrder(["a", "b"], []), ["a", "b"]);
});

test("text size: old settings and unknown values read as Normal, a chosen one is kept", () => {
  assert.equal(parsePrefs({ mutedTags: ["golf"] }).textSize, "normal");
  assert.equal(parsePrefs({ textSize: "huge" }).textSize, "normal");
  assert.equal(parsePrefs({ textSize: "xlarge" }).textSize, "xlarge");
});
