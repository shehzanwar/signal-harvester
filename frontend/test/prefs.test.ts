// Settings saved by the app before the hub must still load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_CATEGORY_ORDER, parsePrefs } from "../src/lib/prefsData.ts";

test("settings from the old app load, keeping mutes and dropping category interest", () => {
  const prefs = parsePrefs({
    mutedTags: ["golf"], mutedKeywords: ["royals"], categoryInterest: { sports: "low" },
    categoryOrder: ["technology", "finance", "politics", "sports", "world"],
  });
  assert.deepEqual(prefs, { mutedTags: ["golf"], mutedKeywords: ["royals"], categoryOrder: DEFAULT_CATEGORY_ORDER });
});

test("an order the owner changed is kept, with the new sections added at the end", () => {
  const prefs = parsePrefs({ categoryOrder: ["sports", "world", "politics", "technology", "finance"] });
  assert.deepEqual(prefs.categoryOrder, ["sports", "world", "politics", "technology", "finance", "entertainment", "games"]);
});

test("nonsense becomes the defaults", () => {
  for (const raw of [null, 5, "x", { mutedTags: "golf" }]) {
    assert.deepEqual(parsePrefs(raw), { mutedTags: [], mutedKeywords: [], categoryOrder: DEFAULT_CATEGORY_ORDER });
  }
});
