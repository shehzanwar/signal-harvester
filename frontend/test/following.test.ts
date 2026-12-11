// The Following screen's rules and the mute and settings rules around them, on
// made-up stories. Run with: node --test frontend/test/following.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Follow } from "../src/lib/follows.ts";
import { followStories, fullerNames, nudges, preview, strength, week } from "../src/lib/following.ts";
import { buildStories } from "../src/lib/home.ts";
import { muteReason, replay, type Personal } from "../src/lib/personal.ts";
import type { Article } from "../src/types.ts";

let next = 0;
const article = (title: string, extra: Partial<Article> = {}): Article => ({
  id: `a${++next}`, feed_name: "Example News", url: "https://example.org", title,
  fetched_at: "2026-12-10T14:00:00+00:00", published_at: "2026-12-10T10:00:00+00:00", tier: "T3",
  sentiment_label: "neutral", sentiment_score: 0, tags: [], category: "sports", ...extra,
});
const arsenal: Follow = { id: "arsenal", label: "Arsenal", kind: "other", names: ["arsenal"] };
const owner = (follows: (Follow & { active: boolean })[] = []): Personal => ({
  pulled_at: null, follows, mutes: { tags: [], sources: [] }, saved: [],
  weights: { tags: {}, follows: {}, sources: {} },
});

test("the week is seven days, without noise, newest first", () => {
  const list = week([
    article("Today"),
    article("Six days ago", { fetched_at: "2026-12-04T14:00:00+00:00", published_at: "2026-12-04T10:00:00+00:00" }),
    article("Seven days ago", { fetched_at: "2026-12-03T14:00:00+00:00" }),
    article("Noise", { tier: "NOISE" }),
  ]);
  assert.deepEqual(list.map((a) => a.title), ["Today", "Six days ago"]);
});

test("only in Sports leaves out the nuclear story, and one event counts once", () => {
  const stories = [
    article("Russia's nuclear arsenal grows", { category: "world" }),
    article("Arsenal win the derby", { cluster_id: "c1" }),
    article("Derby goes to Arsenal", { cluster_id: "c1" }),
  ];
  assert.equal(preview(stories, arsenal).length, 2);
  assert.deepEqual(preview(stories, { ...arsenal, only: ["sports"] }).map((a) => a.title), ["Arsenal win the derby"]);
});

test("a count follows what was tapped since the export", () => {
  // The export filed the world story under Arsenal before the limit was tapped.
  const stories = [
    article("Russia's nuclear arsenal grows", { category: "world", follows: ["arsenal"], follow_places: { arsenal: "title" } }),
    article("Arsenal win the derby", { follows: ["arsenal"], follow_places: { arsenal: "title" } }),
  ];
  const count = (follow: Follow & { active: boolean }) => followStories(stories, owner([follow])).get("arsenal")?.length ?? 0;
  assert.equal(count({ ...arsenal, active: true }), 2);
  assert.equal(count({ ...arsenal, only: ["sports"], active: true }), 1);
  assert.equal(count({ ...arsenal, active: false }), 0);
  // The demo has no owner's data: only what the export says.
  assert.equal(followStories(stories, null).get("arsenal")?.length, 2);
});

test("fuller names come from the stories, commonest first", () => {
  const names: [string, number][] = [["Elon Musk", 9], ["Musk", 20], ["Golden State Warriors", 4], ["Warriors", 7], ["Muskegon", 3], ["elon musk", 2]];
  assert.deepEqual(fullerNames("musk", names), ["Elon Musk"]);
  assert.deepEqual(fullerNames("Warriors", names), ["Golden State Warriors"]);
  assert.deepEqual(fullerNames("mu", names), []);
});

test("what taps changed, biggest first, in words", () => {
  const list = nudges({ tags: { golf: -0.25 }, follows: { arsenal: 0.8 }, sources: { "Example News": -0.4 } });
  assert.deepEqual(list.map((n) => [n.kind, n.key, strength(n.weight)]),
    [["Follow", "arsenal", "a lot"], ["Source", "Example News", "some"], ["Topic", "golf", "a little"]]);
});

test("a mute names what it hid, and the owner's mutes replace the phone's", () => {
  const story = article("Golf and politics", { tags: ["local_politics", "golf"] });
  const local = { mutedTags: ["golf"], mutedKeywords: ["politics"] };
  assert.equal(muteReason(story, null, local), "golf");
  // Unmuted on another device: the phone's old list no longer counts.
  assert.equal(muteReason(story, owner(), { mutedTags: ["golf"], mutedKeywords: [] }), null);
  assert.equal(muteReason(story, owner(), local), "politics");
  const muted = owner();
  muted.mutes = { tags: ["local politics"], sources: ["Example News"] };
  assert.equal(muteReason(story, muted, local), "Example News");
});

test("a muted Critical story is still listed, and a lesser one is not", () => {
  const hidden = () => true;
  const stories = [article("Major quake hits", { tier: "T1" }), article("Small tremor noted somewhere else")];
  assert.deepEqual(buildStories(stories, null, hidden).map((s) => s.tier), ["T1"]);
});

test("muting one outlet leads with another's report, still Critical", () => {
  const reports = [
    article("Quake hits city", { tier: "T1", cluster_id: "q", feed_name: "Muted Wire" }),
    article("City shaken by quake", { tier: "T2", cluster_id: "q", feed_name: "Other News" }),
  ];
  const [story] = buildStories(reports, null, (a) => a.feed_name === "Muted Wire");
  assert.equal(story.lead.feed_name, "Other News");
  assert.equal(story.tier, "T1");
});

test("older data without saves leaves the phone's own list in charge", () => {
  const old = owner();
  delete old.saved;
  const tap = { id: "1", action: "save", value: null, article_id: "a", created_at: "2026-12-10T00:00:00.000Z" };
  assert.equal(replay(old, [tap]).saved, undefined);
});
