import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildStories, forYou, isNew, mainFollow, mustKnow, reasons, section, yourTeams,
  type FollowInfo, type Place, type Story,
} from "../src/lib/home.ts";
import type { Article, Tier } from "../src/types.ts";

let n = 0;
function article(title: string, more: Partial<Article> = {}): Article {
  n++;
  return {
    id: `a${n}`, feed_name: `Outlet ${n}`, url: `https://example.org/${n}`, title, tier: "T3",
    published_at: "2026-12-10T10:00:00+00:00", fetched_at: "2026-12-10T14:00:00+00:00",
    enrich_summary: title, tags: [], sentiment_label: "neutral", sentiment_score: 0, ...more,
  };
}

/** A story with a set number of outlets, bypassing the merge. */
function story(id: string, more: Partial<Story> & { tier?: Tier; count?: number } = {}): Story {
  const lead = article(id, { tier: more.tier ?? "T3" });
  return {
    id, lead, members: [lead], tier: lead.tier,
    outlets: Array.from({ length: more.count ?? 1 }, (_, i) => `${id}-${i}`),
    places: {}, headlines: {}, relevance: 0, interests: [],
    published: "2026-12-10T10:00:00+00:00", arrived: "2026-12-10T14:00:00+00:00", ...more,
  };
}

const follows: FollowInfo[] = [
  { id: "league", label: "Northern League", kind: "competition" },
  { id: "rovers", label: "Redtown Rovers", kind: "team" },
  { id: "city", label: "Harbour City", kind: "team" },
  { id: "silva", label: "Ana Silva", kind: "person" },
  { id: "rates", label: "Interest rates", kind: "other" },
];
const named = (id: string, places: Record<string, Place>, more: Partial<Story> = {}) =>
  story(id, { places, relevance: Object.values(places).includes("title") ? 3 : 2, ...more });

const filler = () => [
  article("Library opens late for winter reading week", { tags: ["libraries"] }),
  article("Bakers report shortage of rye flour", { tags: ["food"] }),
  article("New ferry timetable starts in spring", { tags: ["transport"] }),
  article("Museum restores century old clock", { tags: ["culture"] }),
];

test("two reports of one event are merged, whatever outlet and wording", () => {
  const stories = buildStories([
    article("Far-right Heimat party takes power in Altmark state", {
      tier: "T2", tags: ["germany", "elections"],
      enrich_summary: "The Heimat party formed a government in Altmark after months of talks, its first state premier.",
    }),
    article("Heimat party takes power in Altmark, a first for the far right", {
      tags: ["germany", "heimat"],
      enrich_summary: "Altmark has a Heimat state premier after the party formed a government following months of talks.",
    }),
    ...filler(),
  ]);
  const merged = stories.find((s) => s.members.length === 2);
  assert.equal(stories.length, 5);
  assert.equal(merged?.tier, "T2");
  assert.equal(merged?.outlets.length, 2);
});

test("different events with words in common stay apart", () => {
  const stories = buildStories([
    article("House passes bill to ban foreign drones", { tags: ["us_politics"],
      enrich_summary: "Lawmakers approved a ban on foreign drones for federal agencies." }),
    article("House passes bill to avert shutdown", { tags: ["us_politics"],
      enrich_summary: "A stopgap funding measure keeps agencies open into January." }),
    article("Central bank raises rates as Fed fight deepens", { tags: ["fed"],
      enrich_summary: "The Fed lifted its benchmark rate by a quarter point." }),
    article("Bodies fed to alligators by drug gang, police say", { tags: ["crime"],
      enrich_summary: "Police say a gang disposed of victims in a swamp." }),
    ...filler(),
  ]);
  assert.equal(stories.length, 8);
});

test("events the PC settled are neither joined nor split by the app", () => {
  const settled = (title: string, event: string) => article(title, { cluster_id: event, grouped: true });
  const stories = buildStories([
    settled("Heimat party takes power in Altmark state", "x"),
    settled("Heimat party takes power in Altmark state again", "y"),
    settled("Quiet day in the regional parliament", "x"),
    // Not settled, so grouped here as before, and never with the settled ones.
    article("Heimat party takes power in Altmark state"),
    article("Heimat party takes power in Altmark state, a first"),
    ...filler(),
  ]);
  assert.deepEqual(stories.map((s) => s.members.length).sort(), [1, 1, 1, 1, 1, 2, 2]);
});

test("a muted story is hidden, unless it is rated Critical", () => {
  const stories = buildStories(
    [article("Golf final goes to a playoff", { tags: ["golf"] }),
     article("Golf course fire forces evacuations", { tier: "T1", tags: ["golf"] }),
     article("Filtered celebrity item", { tier: "NOISE" })],
    null,
    (a) => a.tags.includes("golf"),
  );
  assert.deepEqual(stories.map((s) => s.tier), ["T1"]);
});

test("a follow tapped on the phone counts at once, and a removed one stops", () => {
  const card = article("Ana Silva signs for two more years", { follows: ["rovers"], follow_places: { rovers: "title" }, relevance: 3 });
  const personal = { follows: [
    { id: "rovers", label: "Redtown Rovers", kind: "team", names: ["rovers"], active: false },
    { id: "silva", label: "Ana Silva", kind: "person", names: ["silva"], active: true },
  ] };
  const [s] = buildStories([card], personal);
  assert.deepEqual(s.places, { silva: "title" });
  assert.equal(s.relevance, 3);
});

test("a story that only mentions a follow in passing is not about it", () => {
  const [s] = buildStories([article("Striker closes in on old record", { follows: ["silva"], follow_places: { silva: "passing" }, relevance: 3 })]);
  assert.equal(s.relevance, 0);
  assert.equal(mainFollow(s, follows), undefined);
});

const tiered = (tier: Tier, ...counts: number[]) => counts.map((count) => story(`${tier}-${count}`, { tier, count }));
const picks = (...pool: Story[][]) => {
  const { top, rest } = mustKnow(pool.flat());
  return [top.map((s) => s.id).join(" "), rest.map((s) => s.id).join(" ")];
};

test("Must know: four Critical then one Notable, the rest behind in the same order", () => {
  assert.deepEqual(picks(tiered("T2", 9, 8), tiered("T1", 1, 5, 3, 2, 4, 6), tiered("T3", 12)),
    ["T1-6 T1-5 T1-4 T1-3 T2-9", "T1-2 T1-1 T2-8"]);
});

test("Must know: Notable stories fill the places Critical ones leave", () => {
  assert.deepEqual(picks(tiered("T1", 2, 1), tiered("T2", 7, 6, 5, 4)), ["T1-2 T1-1 T2-7 T2-6 T2-5", "T2-4"]);
  assert.deepEqual(picks(tiered("T2", 7, 6, 5, 4, 3, 2)), ["T2-7 T2-6 T2-5 T2-4 T2-3", "T2-2"]);
});

test("Must know: with no Notable story a fifth Critical one takes the place", () => {
  assert.deepEqual(picks(tiered("T1", 6, 5, 4, 3, 2, 1)), ["T1-6 T1-5 T1-4 T1-3 T1-2", "T1-1"]);
  assert.deepEqual(picks(tiered("T1", 2), tiered("T2", 9)), ["T1-2 T2-9", ""]);
});

test("a merged story is Critical if any report in it is", () => {
  const stories = buildStories([
    article("Heimat party takes power in Altmark state", { tier: "T2", cluster_id: "c" }),
    article("Altmark votes in a Heimat premier", { tier: "T1", cluster_id: "c" }),
  ]);
  assert.deepEqual(stories.map((s) => s.tier), ["T1"]);
});

test("every team gets one story before any gets a second, most specific follow first", () => {
  const stories = [
    named("rovers one", { rovers: "title" }), named("rovers two", { rovers: "title" }),
    named("rovers three", { rovers: "title" }), named("city one", { city: "title" }),
    named("silva at rovers", { rovers: "title", silva: "title" }),
    named("league table", { league: "title" }),
    named("rates", { rates: "title" }),
  ];
  const { groups, rest } = yourTeams(stories, follows, new Set(), 4);
  assert.deepEqual(groups.map((g) => g.follow.id), ["rovers", "silva", "city", "league"]);
  assert.ok(groups.every((g) => g.items.length === 1));
  assert.deepEqual(rest.map((s) => s.id).sort(), ["rovers three", "rovers two"].sort());
});

test("a summary-only mention shows only when the team has nothing better", () => {
  const better = yourTeams(
    [named("headline", { city: "title" }), named("aside", { city: "summary" })], follows, new Set());
  assert.deepEqual(better.groups[0].items.map((i) => i.story.id), ["headline"]);
  const only = yourTeams([named("aside", { city: "summary" })], follows, new Set());
  assert.deepEqual(only.groups[0].items.map((i) => i.story.id), ["aside"]);
});

test("a team's card shows the headline that names it", () => {
  const lead = article("League leaders slip up", { tier: "T3" });
  const other = article("Harbour City stunned at home", { tier: "T3" });
  const s = named("merged", { city: "title" }, { lead, members: [lead, other], headlines: { city: other } });
  assert.equal(yourTeams([s], follows, new Set()).groups[0].items[0].article.title, other.title);
});

test("For you: learning orders only within a relevance level, three per interest", () => {
  const ai = (id: string, relevance = 1) => story(id, { relevance, interests: ["ai"] });
  const stories = [ai("a"), ai("b"), ai("c"), ai("d"), named("followed", { rates: "title" }), ai("liked")];
  const { top, rest } = forYou(stories, {
    follows, shown: new Set(), grouped: new Set(), interestLabel: () => "AI",
    learned: (a) => (a.title === "liked" ? 5 : 0),
  });
  assert.deepEqual(top.map((x) => x.story.id), ["followed", "liked", "a", "b"]);
  assert.deepEqual(rest.map((x) => x.story.id), ["c", "d"]);
  assert.equal(top[0].label, "Interest rates");
});

test("For you leaves out what is shown and the teams already grouped", () => {
  const { top } = forYou(
    [named("team story", { city: "title" }), story("seen", { relevance: 1 }), story("other", { relevance: 1 })],
    { follows, shown: new Set(["seen"]), grouped: new Set(["city"]), interestLabel: (k) => k });
  assert.deepEqual(top.map((x) => x.story.id), ["other"]);
});

test("a section has a Top strip only when three stories have two outlets", () => {
  const inSport = (id: string, count: number) => story(id, { count, lead: article(id, { category: "sports" }) });
  const two = section([inSport("a", 2), inSport("b", 3), inSport("c", 1)], "sports");
  assert.deepEqual(two.top, []);
  assert.equal(two.latest.length, 3);
  const three = section([inSport("a", 2), inSport("b", 3), inSport("c", 2), inSport("d", 1)], "sports");
  assert.deepEqual(three.top.map((s) => s.id)[0], "b");
  assert.deepEqual(three.latest.map((s) => s.id), ["d"]);
});

test("new means it reached the app after the last visit", () => {
  const s = story("s", { arrived: "2026-12-10T14:00:00+00:00" });
  assert.equal(isNew(s, "2026-12-10T07:00:00+00:00"), true);
  assert.equal(isNew(s, "2026-12-10T15:00:00+00:00"), false);
  assert.equal(isNew(s, null), false);
});

test("reasons are given in plain words", () => {
  const s = named("s", { city: "title" }, { outlets: ["a", "b"] });
  assert.deepEqual(reasons(s, { follows, interestLabel: (k) => k }), ["You follow Harbour City.", "2 outlets covered it."]);
});

test("times with different offsets are ordered by the instant, not the text", () => {
  const early = story("early", { published: "2026-12-10T17:00:00+00:00", lead: article("early", { category: "technology" }) });
  const late = story("late", { published: "2026-12-10T13:00:00-05:00", lead: article("late", { category: "technology" }) });
  assert.deepEqual(section([early, late], "technology").latest.map((s) => s.id), ["late", "early"]);
});

test("a headline match beats a passing summary mention of a more specific follow", () => {
  const s = named("derby", { rovers: "summary", league: "tag" });
  assert.equal(mainFollow(s, follows)?.id, "league");
});
