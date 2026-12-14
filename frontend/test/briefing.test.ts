import assert from "node:assert/strict";
import { test } from "node:test";
import { briefing, editionCounts, isRead } from "../src/lib/briefing.ts";
import type { Place, Story } from "../src/lib/home.ts";
import type { Article, Tier } from "../src/types.ts";

let n = 0;
function story(tier: Tier, more: { outlets?: number; places?: Record<string, Place>; arrived?: string; published?: string; relevance?: number } = {}): Story {
  n++;
  const lead = { id: `a${n}`, title: `Story ${n}`, tier } as Article;
  return {
    id: lead.id, lead, members: [lead], tier,
    outlets: Array.from({ length: more.outlets ?? 1 }, (_, i) => `o${i}`),
    places: more.places ?? {}, headlines: {}, relevance: more.relevance ?? 0, interests: [],
    published: more.published ?? "2026-12-14T08:00:00+00:00",
    arrived: more.arrived ?? "2026-12-14T09:00:00+00:00",
  };
}
const ids = (list: Story[]) => list.map((s) => s.id);

test("the edition line counts Critical, Notable and what is new since the last visit", () => {
  const today = [
    story("T1"), story("T1"), story("T2"), story("T2"), story("T2"), story("T3"),
    story("T3", { arrived: "2026-12-14T05:00:00+00:00" }),
  ];
  assert.deepEqual(editionCounts(today, "2026-12-14T08:00:00+00:00"), { critical: 2, notable: 3, fresh: 6 });
});

test("on a first visit nothing is new, and empty parts are zero so the line can hide them", () => {
  assert.deepEqual(editionCounts([story("T3")], null), { critical: 0, notable: 0, fresh: 0 });
  assert.deepEqual(editionCounts([], "2026-12-14T08:00:00+00:00"), { critical: 0, notable: 0, fresh: 0 });
});

test("the briefing is unread Critical, then Notable by outlets, then Following", () => {
  const c1 = story("T1", { outlets: 2 });
  const c2 = story("T1", { outlets: 5 });
  const n1 = story("T2", { outlets: 1 });
  const n2 = story("T2", { outlets: 4 });
  const n3 = story("T2", { outlets: 3 });
  const n4 = story("T2", { outlets: 2 });
  const f1 = story("T3", { places: { rovers: "title" }, relevance: 3 });
  const f2 = story("T3", { places: { league: "tag" }, relevance: 2 });
  const f3 = story("T3", { places: { city: "title" }, relevance: 1 });
  const passing = story("T3", { places: { rovers: "passing" }, relevance: 9 });
  const b = briefing([n1, c1, n2, f3, c2, n3, n4, f1, passing, f2], new Set());
  assert.deepEqual(ids(b.critical), [c2.id, c1.id]);
  assert.deepEqual(ids(b.notable), [n2.id, n3.id, n4.id]);
  assert.deepEqual(ids(b.following), [f1.id, f2.id]);
  assert.deepEqual(ids(b.all), [c2.id, c1.id, n2.id, n3.id, n4.id, f1.id, f2.id]);
});

test("read stories drop out, so it differs from the tier view", () => {
  const read = story("T1", { outlets: 9 });
  const fresh = story("T1", { outlets: 1 });
  const b = briefing([read, fresh], new Set([read.id]));
  assert.deepEqual(ids(b.critical), [fresh.id]);
  assert.equal(isRead(read, new Set([read.id])), true);
});

test("a story counts as read when any report in it was opened", () => {
  const s = story("T1");
  const second = { id: "other", title: "Other", tier: "T1" } as Article;
  s.members.push(second);
  assert.equal(isRead(s, new Set(["other"])), true);
  assert.deepEqual(briefing([s], new Set(["other"])).all, []);
});

test("Critical is capped at seven and the rest stay in the tier view", () => {
  const many = Array.from({ length: 10 }, () => story("T1"));
  assert.equal(briefing(many, new Set()).critical.length, 7);
});

test("a Following story already chosen as Notable is not shown twice, and noise is never picked", () => {
  const both = story("T2", { outlets: 3, places: { rovers: "title" }, relevance: 3 });
  const noise = story("NOISE", { places: { rovers: "title" }, relevance: 3 });
  const b = briefing([both, noise], new Set());
  assert.deepEqual(ids(b.all), [both.id]);
});

test("updated stories (from B3) come after Critical and are not repeated", () => {
  const c = story("T1");
  const up = story("T2");
  const b = briefing([c, up], new Set(), [up]);
  assert.deepEqual(ids(b.all), [c.id, up.id]);
  assert.deepEqual(b.notable, []);
});

test("minutes follow the story count: twelve stories take about four", () => {
  const twelve = [...Array.from({ length: 7 }, () => story("T1")), ...Array.from({ length: 3 }, () => story("T2")),
    story("T3", { places: { a: "title" } }), story("T3", { places: { b: "title" } })];
  const b = briefing(twelve, new Set());
  assert.equal(b.all.length, 12);
  assert.equal(b.minutes, 4);
  assert.equal(briefing([], new Set()).minutes, 1);
});
