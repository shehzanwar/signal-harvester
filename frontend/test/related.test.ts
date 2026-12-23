// "Because you read", on made-up stories: the list kept on the device and what For
// you does with it.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { forYou, type FollowInfo, type Story } from "../src/lib/home.ts";
import {
  clearReadList, forgetRead, loadReadList, noteOpened, noteRead, READ_MAX, type ReadEntry,
} from "../src/lib/readLog.ts";
import { becauseOf, closeToRead, type RelatedFile } from "../src/lib/related.ts";
import type { Article } from "../src/types.ts";

const kept = new Map<string, string>();
globalThis.localStorage = {
  getItem: (k: string) => kept.get(k) ?? null,
  setItem: (k: string, v: string) => void kept.set(k, v),
  removeItem: (k: string) => void kept.delete(k),
} as Storage;
beforeEach(() => kept.clear());

const DAY = 86_400_000;
const entry = (id: string, at: number): ReadEntry => ({ id, title: `Read ${id}`, at, spentAt: at });

const story = (id: string, relevance = 0, outlets = 1, interests: string[] = []): Story => {
  const lead = {
    id, feed_name: "Outlet", url: "https://example.org", title: id, tier: "T3", tags: [],
    published_at: "2026-12-20T10:00:00+00:00", fetched_at: "2026-12-20T14:00:00+00:00",
    sentiment_label: "neutral", sentiment_score: 0,
  } as Article;
  return {
    id, lead, members: [lead], tier: "T3", outlets: Array.from({ length: outlets }, (_, i) => `${id}-${i}`),
    places: {}, headlines: {}, relevance, interests, published: lead.published_at!, arrived: lead.fetched_at,
  };
};

const follows: FollowInfo[] = [];
const pick = (stories: Story[], because: Record<string, string>) =>
  forYou(stories, {
    follows, shown: new Set(), grouped: new Set(), interestLabel: (k) => k,
    because: (s) => because[s.id],
  });

test("the list keeps a week and at most fifty, newest first", () => {
  const now = Date.now();
  const many = Array.from({ length: 60 }, (_, i) => entry(`s${i}`, now - i * 1000));
  kept.set("signal-read-log", JSON.stringify({ since: now, entries: [...many, entry("old", now - 8 * DAY)], offered: {} }));
  const list = loadReadList(now);
  assert.equal(list.length, READ_MAX);
  assert.equal(list[0].id, "s0");
  assert.ok(!list.some((e) => e.id === "old"));
});

test("a story only opened is not on the list", () => {
  noteOpened({ id: "a", title: "A" });
  assert.deepEqual(loadReadList(), []);
});

test("unsaving takes off only what was there for the save", () => {
  noteRead({ id: "a", title: "A" }, "save");
  noteRead({ id: "b", title: "B" });
  noteRead({ id: "b", title: "B" }, "save");
  noteRead({ id: "c", title: "C" }, "save");
  noteRead({ id: "c", title: "C" });
  forgetRead("a", { saveOnly: true });
  forgetRead("b", { saveOnly: true });
  forgetRead("c", { saveOnly: true });
  assert.deepEqual(loadReadList().map((e) => e.id).sort(), ["b", "c"]);
});

test("Less takes a story off, its Undo puts it back, and a reset clears all", () => {
  noteRead({ id: "a", title: "A" });
  noteRead({ id: "b", title: "B" });
  const back = forgetRead("a");
  assert.deepEqual(loadReadList().map((e) => e.id), ["b"]);
  back();
  assert.equal(loadReadList().length, 2);
  clearReadList();
  assert.deepEqual(loadReadList(), []);
});

const file: RelatedFile = {
  stories: { read: ["x", "y"], z: ["read"], other: ["w"] },
  taps: { y: { id: "t", title: "Tapped" }, q: { id: "t", title: "Tapped" } },
};

test("links count from both ends, reading before taps", () => {
  const close = closeToRead(file, [entry("read", 1)]);
  assert.deepEqual(
    [...close].sort(),
    [["q", "Tapped"], ["x", "Read read"], ["y", "Read read"], ["z", "Read read"]],
  );
  // Nothing read: only what the taps name. No file: nothing.
  assert.deepEqual([...closeToRead(file, []).keys()].sort(), ["q", "y"]);
  assert.equal(closeToRead(null, [entry("read", 1)]).size, 0);
});

test("a story already read takes no place", () => {
  const close = closeToRead(file, [entry("read", 1)]);
  assert.equal(becauseOf(close, [{ id: "x" }], new Set()), "Read read");
  assert.equal(becauseOf(close, [{ id: "x" }], new Set(["x"])), undefined);
  assert.equal(becauseOf(close, [{ id: "n" }, { id: "x" }], new Set()), "Read read");
});

test("at most three places come from reading, first within their level", () => {
  const stories = [
    story("followed", 2), story("interest", 1, 3, ["ai"]),
    ...["a", "b", "c", "d", "e"].map((id) => story(id)),
  ];
  const because = Object.fromEntries(["a", "b", "c", "d", "e"].map((id) => [id, "Headline"]));
  const { top, rest } = pick(stories, because);
  const ids = top.map((x) => x.story.id);
  // Follows first, then the three from reading ahead of the other level-1 story.
  assert.deepEqual(ids, ["followed", "a", "b", "c", "interest"]);
  assert.deepEqual(top.filter((x) => x.because).map((x) => x.story.id), ["a", "b", "c"]);
  assert.equal(rest.length, 0);
});

test("a linked story that matches anyway goes first in its level, and loses nothing past the third", () => {
  const stories = ["p", "q", "r", "s"].map((id, i) => story(id, 1, 4 - i, [id]));
  const { top } = pick(stories, { p: "H", q: "H", r: "H", s: "H" });
  assert.deepEqual(top.map((x) => x.story.id), ["p", "q", "r", "s"]);
  assert.equal(top.filter((x) => x.because).length, 3);
  assert.equal(pick(stories, { s: "H" }).top[0].story.id, "s");
});

test("without reading, For you is as before", () => {
  const stories = [story("low", 0), story("one", 1, 1, ["ai"]), story("two", 2)];
  const { top } = pick(stories, {});
  assert.deepEqual(top.map((x) => x.story.id), ["two", "one"]);
  assert.ok(top.every((x) => !("because" in x)));
});
