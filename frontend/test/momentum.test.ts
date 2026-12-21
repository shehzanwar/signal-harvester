import assert from "node:assert/strict";
import { test } from "node:test";
import { momentum } from "../src/lib/momentum.ts";
import type { Article } from "../src/types.ts";

const NOW = Date.parse("2026-12-21T12:00:00Z");
const H = 3_600_000;
let n = 0;
/** An article `hours` old from `outlet`, in the cluster `topic`. */
const art = (topic: string, outlet: string, hours: number): Article => {
  const at = new Date(NOW - hours * H).toISOString();
  return {
    id: `a${++n}`, feed_name: outlet, url: "", title: `${topic} story ${n}`, published_at: at, fetched_at: at,
    tier: "T2", sentiment_label: "neutral", sentiment_score: 0, tags: [], cluster_id: topic,
  };
};
const label = (list: Article[], topic: string) => momentum(list, NOW).get(list.find((a) => a.cluster_id === topic)!.id) ?? null;

test("New: first seen today with two outlets; one outlet is not enough", () => {
  assert.equal(label([art("t", "A", 2), art("t", "B", 5)], "t"), "new");
  assert.equal(label([art("t", "A", 2), art("t", "A", 5)], "t"), null);
});

test("Rising: three outlets now and at least double yesterday's", () => {
  const base = [art("t", "A", 30)]; // yesterday: 1 outlet
  assert.equal(label([...base, art("t", "A", 2), art("t", "B", 3), art("t", "C", 4)], "t"), "rising");
  // yesterday 2 outlets, now 3: not double
  assert.equal(label([art("t", "A", 30), art("t", "B", 31), art("t", "A", 2), art("t", "B", 3), art("t", "C", 4)], "t"), null);
  // yesterday 2, now 4: double
  assert.equal(label([art("t", "A", 30), art("t", "B", 31), ...["A", "B", "C", "D"].map((o) => art("t", o, 3))], "t"), "rising");
});

test("flat or falling shows nothing, and a group seen days ago isn't New", () => {
  assert.equal(label([art("t", "A", 30), art("t", "B", 31), art("t", "C", 32), art("t", "A", 2), art("t", "B", 3), art("t", "C", 4)], "t"), null);
  assert.equal(label([art("t", "A", 80), art("t", "A", 2), art("t", "B", 3)], "t"), null);
});

test("the 24 hours are counted from now, not the calendar day", () => {
  assert.equal(label([art("t", "A", 23.5), art("t", "B", 23.9)], "t"), "new");
  assert.equal(label([art("t", "A", 24.5), art("t", "B", 23.9)], "t"), null); // began 24.5 h ago: existed yesterday
});
