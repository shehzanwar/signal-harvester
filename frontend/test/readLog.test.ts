// The reading log: what it keeps, for how long, what it carries over from the
// list before it, and what it does with full, blocked or damaged storage.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import {
  clearReadList, forgetRead, loadLog, loadReadList, noteFinished, noteOpened, noteRead, syncLog, type ReadEntry,
} from "../src/lib/readLog.ts";
import type { Article } from "../src/types.ts";

const kept = new Map<string, string>();
let full = false;
let blocked = false;
const check = () => {
  if (blocked) throw new Error("SecurityError");
};
globalThis.localStorage = {
  getItem: (k: string) => (check(), kept.get(k) ?? null),
  setItem: (k: string, v: string) => {
    check();
    if (full) throw new Error("QuotaExceededError");
    kept.set(k, v);
  },
  removeItem: (k: string) => (check(), void kept.delete(k)),
} as Storage;
beforeEach(() => {
  kept.clear();
  full = blocked = false;
});

const DAY = 86_400_000;
const article = (id: string, more: Partial<Article> = {}): Article => ({
  id, title: `Story ${id}`, feed_name: "Outlet", url: "https://example.org", tier: "T2", tags: [], category: "sports",
  fetched_at: new Date().toISOString(), sentiment_label: "neutral", sentiment_score: 0, ...more,
});
const stored = () => JSON.parse(kept.get("signal-read-log")!) as { entries: ReadEntry[] };

test("an opened story notes its outlet, section and names; reading it keeps the first dates", () => {
  noteOpened(article("a", { entities: ["Ada Ray"], follows: ["niners"] }));
  const [opened] = loadLog().entries;
  assert.equal(opened.outlet, "Outlet");
  assert.equal(opened.section, "sports");
  assert.deepEqual(opened.names, ["Ada Ray"]);
  assert.deepEqual(opened.follows, ["niners"]);
  assert.ok(opened.openedAt);
  assert.equal(opened.readAt, undefined);
  noteFinished(article("a"));
  const [first] = loadLog().entries;
  noteFinished(article("a"));
  const [again] = loadLog().entries;
  assert.equal(again.readAt, first.readAt);
  assert.equal(again.openedAt, opened.openedAt);
  assert.equal(loadLog().entries.length, 1);
});

test("saving a story is not opening or reading it", () => {
  noteRead(article("a"), "save");
  const [e] = loadLog().entries;
  assert.equal(e.openedAt, undefined);
  assert.equal(e.readAt, undefined);
});

test("taking a story off 'Because you read' leaves it counted as read", () => {
  noteRead(article("a"));
  noteRead(article("b"), "save");
  forgetRead("a");
  forgetRead("b", { saveOnly: true });
  assert.deepEqual(loadReadList(), []);
  assert.deepEqual(loadLog().entries.map((e) => e.id), ["a"]);
  assert.ok(loadLog().entries[0].readAt);
});

test("entries are kept 90 days", () => {
  const now = Date.now();
  const at = (days: number) => ({ id: `d${days}`, title: "t", at: now - days * DAY, readAt: now - days * DAY });
  kept.set("signal-read-log", JSON.stringify({
    since: now - 200 * DAY, entries: [at(0), at(89), at(91)],
    offered: { f: [{ ids: ["x"], at: now - 91 * DAY }], g: [{ ids: ["y"], at: now - DAY }] },
  }));
  const log = loadLog(now);
  assert.deepEqual(log.entries.map((e) => e.id), ["d0", "d89"]);
  assert.deepEqual(Object.keys(log.offered), ["g"]);
});

test("the old list is carried over with its own dates, once", () => {
  const then = Date.now() - 2 * DAY;
  kept.set("signal-read-list", JSON.stringify([
    { id: "a", title: "A", at: then },
    { id: "b", title: "B", at: then, saveOnly: true },
    { id: 7 },
  ]));
  // Read marks have no dates, and include bulk ones: none are taken.
  kept.set("signal-read", JSON.stringify(["a", "z"]));
  const log = loadLog();
  assert.deepEqual(log.entries, [
    { id: "a", title: "A", at: then, spentAt: then, openedAt: then, readAt: then },
    { id: "b", title: "B", at: then, spentAt: then, saveOnly: true },
  ]);
  assert.ok(!kept.has("signal-read-list"));
  assert.deepEqual(loadLog().entries, log.entries);
  assert.deepEqual(loadReadList().map((e) => e.id), ["a", "b"]);
  assert.equal(kept.get("signal-read"), JSON.stringify(["a", "z"]));
});

test("a full store keeps the old list and still answers", () => {
  kept.set("signal-read-list", JSON.stringify([{ id: "a", title: "A", at: Date.now() }]));
  full = true;
  assert.deepEqual(loadReadList().map((e) => e.id), ["a"]);
  noteOpened(article("b"));
  assert.ok(kept.has("signal-read-list"));
  assert.ok(!kept.has("signal-read-log"));
});

test("blocked storage breaks nothing", () => {
  blocked = true;
  noteOpened(article("a"));
  noteRead(article("a"));
  forgetRead("a")();
  syncLog([article("a")], { follows: [] }, () => undefined);
  clearReadList();
  assert.deepEqual(loadLog().entries, []);
});

test("damaged data is left out and written over", () => {
  for (const bad of ["{", "null", "5", '"x"', "[]", '{"entries":5}']) {
    kept.set("signal-read-log", bad);
    assert.deepEqual(loadLog().entries, [], bad);
  }
  kept.set("signal-read-log", JSON.stringify({
    since: "soon",
    entries: [null, 4, { id: "a" }, { id: "b", title: "B", at: Date.now(), names: "x", readAt: "y" }],
    offered: { f: "no", g: [null, { ids: [] }, { ids: ["a"], at: Date.now() }] },
  }));
  const log = loadLog();
  assert.deepEqual(log.entries.map((e) => [e.id, e.names, e.readAt]), [["b", undefined, undefined]]);
  assert.deepEqual(Object.keys(log.offered), ["g"]);
  noteOpened(article("c"));
  assert.deepEqual(stored().entries.map((e) => e.id), ["c", "b"]);
});

const niners = {
  id: "niners", label: "49ers", kind: "team", names: ["49ers"], active: true,
};

test("each follow's stories are noted once, from the day the log began", () => {
  const since = new Date(2026, 11, 20, 15).getTime();
  const now = new Date(2026, 11, 22, 9).getTime();
  kept.set("signal-read-log", JSON.stringify({ since, entries: [{ id: "a", title: "A", at: since }], offered: {} }));
  const at = (day: number, hour: number) => new Date(2026, 11, day, hour).toISOString();
  const week = [
    article("a", { title: "49ers win", cluster_id: "c1", fetched_at: at(20, 6) }),
    article("b", { title: "49ers win again", cluster_id: "c1", fetched_at: at(21, 6) }),
    article("old", { title: "49ers last week", fetched_at: at(19, 23) }),
    article("other", { title: "Nothing here", fetched_at: at(21, 6) }),
  ];
  const find = (id: string) => week.find((x) => x.id === id);
  syncLog(week, { follows: [niners] }, find, now);
  syncLog(week, { follows: [niners] }, find, now);
  const log = loadLog(now);
  assert.equal(log.offered.niners.length, 1);
  assert.deepEqual([...log.offered.niners[0].ids].sort(), ["a", "b", "c1"]);
  // The entry learns its story's outlet, section and follows.
  assert.deepEqual([log.entries[0].outlet, log.entries[0].section, log.entries[0].follows], ["Outlet", "sports", ["niners"]]);
  assert.equal(log.since, since);
});

test("a reset leaves nothing, old list included", () => {
  noteRead(article("a"));
  kept.set("signal-read-list", "[]");
  clearReadList();
  assert.deepEqual([...kept.keys()], []);
  assert.deepEqual(loadLog().entries, []);
});
