// Followed stories on the phone. The same cases as tests/test_stories.py.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { replay, type Personal, type ReplayTap } from "../src/lib/personal.ts";
import { MAX_STORIES, isQuiet, itemOf, lines, merge, newDays, pick, storyFromTap, suggestNames } from "../src/lib/stories.ts";
import type { Article } from "../src/types.ts";

const fixture = JSON.parse(readFileSync(new URL("../../tests/fixtures/story_cases.json", import.meta.url), "utf8")) as {
  articles: Article[];
  cases: { name: string; tap: object; expect: [string, string, string[]][] }[];
};
const items = fixture.articles.map((a) => itemOf({ fetched_at: a.published_at!, ...a }));
const answer = (days: ReturnType<typeof lines>) => days.map((d) => [d.day, d.line.id, d.others.map((o) => o.id)]);

for (const c of fixture.cases) {
  test(c.name, () => {
    const story = storyFromTap(JSON.stringify(c.tap), "2026-12-07T00:00:00Z")!;
    assert.deepEqual(answer(lines(pick(story, items))), c.expect);
  });
}

test("what the PC kept stays when the phone no longer has the story", () => {
  const story = storyFromTap('{"name":"Vantor"}', "2026-12-07T00:00:00Z")!;
  const kept = pick(story, items);
  const days = lines(merge(story, kept, items.filter((i) => i.id === "a8")));
  assert.deepEqual(days.map((d) => d.day), ["2026-12-06", "2026-12-02", "2026-12-01"]);
});

test("new days are those after the newest one seen, and quiet after ten days", () => {
  const story = storyFromTap('{"name":"Vantor"}', "2026-12-07T00:00:00Z")!;
  const days = lines(pick(story, items));
  assert.equal(newDays(days, undefined), 0);
  assert.equal(newDays(days, "2026-12-02"), 1);
  assert.equal(isQuiet(days, story.since, "2026-12-15"), false);
  assert.equal(isQuiet(days, story.since, "2026-12-16"), true);
  // No line yet: counted from when it was followed.
  assert.equal(isQuiet([], "2026-12-07T20:00:00Z", "2026-12-16"), false);
  assert.equal(isQuiet([], "2026-12-07T20:00:00Z", "2026-12-17"), true);
});

const base: Personal = { pulled_at: null, follows: [], mutes: { tags: [], sources: [] }, weights: { tags: {}, follows: {}, sources: {} } };
const tap = (id: string, action: string, value: string): ReplayTap => ({ id, action, value, created_at: `2026-12-07T00:00:${id.padStart(2, "0")}Z` });

test("taps follow, change, stop and undo a story, up to the limit", () => {
  const taps = [tap("1", "follow_story", '{"name":"Vantor"}'), tap("2", "follow_story", '{"id":"vantor","name":"Vantor","needs":["Zentrum"]}')];
  let state = replay(base, taps);
  assert.deepEqual(state.stories!.map((s) => [s.id, s.needs, s.since]), [["vantor", ["zentrum"], "2026-12-07T00:00:01Z"]]);
  assert.deepEqual(state.follows, []);
  state = replay(base, [...taps, tap("3", "unfollow_story", "vantor")]);
  assert.deepEqual(state.stories, []);
  state = replay(base, [...taps, tap("3", "unfollow_story", "vantor"), tap("4", "undo", "3")]);
  assert.equal(state.stories!.length, 1);
  const many = Array.from({ length: MAX_STORIES + 3 }, (_, i) => tap(String(i + 10), "follow_story", `{"name":"Subject ${i}"}`));
  assert.equal(replay(base, many).stories!.length, MAX_STORIES);
});

test("offers up to three names, those in the headline first, a person by surname", () => {
  assert.deepEqual(
    suggestNames("Eisenkot gives Knesset an ultimatum", ["Benjamin Netanyahu", "Gadi Eisenkot", "Likud", "knesset"]),
    ["Eisenkot", "Knesset", "Benjamin Netanyahu"],
  );
  // "City" alone says nothing, so the club keeps its whole name.
  assert.deepEqual(suggestNames("City face the verdict", ["Manchester City"]), ["Manchester City"]);
});
