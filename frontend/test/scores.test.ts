import assert from "node:assert/strict";
import { test } from "node:test";
import {
  anyOn, cards, kickoffText, matchStories, teamMatches, weekend,
  type Match, type ScoresFile, type Update,
} from "../src/lib/scores.ts";

const NOW = Date.parse("2027-01-09T20:30:00Z");
let n = 0;
const match = (kickoff: string, more: Partial<Match> = {}): Match => ({
  id: `football-data:${++n}`, source: "football-data", kickoff, time_known: true, status: "scheduled",
  detail: "", competition: "Test League", home: "Home", away: "Away", home_score: null, away_score: null,
  sides: { united: "home" }, ...more,
});
const file = (matches: Match[], fetched = "2027-01-09T14:00:00Z"): ScoresFile => ({
  generated_at: fetched,
  sources: { "football-data": { fetched_at: fetched, ok: true, data: matches } },
});
const followed = new Set(["united", "madrid", "barca"]);
const done = { status: "finished" as const, home_score: 2, away_score: 1 };

test("one card per team: on now, then a recent result, then the next one", () => {
  const next = match("2027-01-12T20:00:00Z");
  const result = match("2027-01-08T20:00:00Z", done);
  const on = match("2027-01-09T20:00:00Z", { status: "live", home_score: 0, away_score: 0 });
  assert.equal(cards(file([next, result, on]), {}, followed, NOW)[0].phase, "underway");
  assert.deepEqual(cards(file([next, result, on]), {}, followed, NOW).length, 1);
  assert.equal(cards(file([next, result]), {}, followed, NOW)[0].phase, "after");
  assert.equal(cards(file([next]), {}, followed, NOW)[0].phase, "before");
});

test("a match's page lists the team's other results, newest first, and its next fixtures", () => {
  const list = [
    match("2027-01-02T20:00:00Z", done), match("2027-01-06T20:00:00Z", done), match("2027-01-16T20:00:00Z"),
    match("2027-01-12T20:00:00Z"), match("2027-01-13T20:00:00Z", { sides: { madrid: "home" } }),
    match("2027-01-14T20:00:00Z", { status: "off" }),
  ];
  const { results, next } = teamMatches(file(list), {}, "united", list[3].id, NOW);
  assert.deepEqual(results.map((m) => m.id), [list[1].id, list[0].id]);
  assert.deepEqual(next.map((m) => m.id), [list[2].id]); // not itself, another team's, or one called off
});

test("a result stays two days, and an unfollowed team has no card", () => {
  const old = match("2027-01-07T20:00:00Z", done);
  assert.equal(cards(file([old]), {}, followed, NOW).length, 0);
  assert.equal(cards(file([match("2027-01-12T20:00:00Z")]), {}, new Set(), NOW).length, 0);
});

test("two followed teams playing each other make one card", () => {
  const clasico = match("2027-01-12T20:00:00Z", { sides: { madrid: "home", barca: "away" } });
  assert.equal(cards(file([clasico]), {}, followed, NOW).length, 1);
});

test("a live answer newer than the morning's replaces the score", () => {
  const on = match("2027-01-09T20:00:00Z");
  const update: Update = { status: "live", detail: "Half time", home_score: 1, away_score: 0, updated_at: "2027-01-09T20:20:00Z" };
  const [card] = cards(file([on]), { [on.id]: update }, followed, NOW);
  assert.equal(card.match.home_score, 1);
  assert.equal(card.asOf, "2027-01-09T20:20:00Z");
  const stale = { ...update, updated_at: "2027-01-08T10:00:00Z" };
  assert.equal(cards(file([on]), { [on.id]: stale }, followed, NOW)[0].match.home_score, null);
});

test("a match with no final score says so for a day, then disappears", () => {
  const on = match("2027-01-09T20:00:00Z");
  assert.equal(cards(file([on]), {}, followed, NOW)[0].phase, "underway");
  assert.equal(cards(file([on]), {}, followed, NOW + 6 * 3_600_000)[0].phase, "after");
  assert.equal(cards(file([on]), {}, followed, NOW + 30 * 3_600_000).length, 0);
});

test("a source silent for three days shows nothing", () => {
  const next = match("2027-01-12T20:00:00Z");
  assert.equal(cards(file([next], "2027-01-05T14:00:00Z"), {}, followed, NOW).length, 0);
  assert.equal(cards({ generated_at: "", sources: {} }, {}, followed, NOW).length, 0);
});

test("the app only keeps asking while someone is playing", () => {
  assert.equal(anyOn(file([match("2027-01-09T20:00:00Z")]), {}, NOW), true);
  assert.equal(anyOn(file([match("2027-01-10T20:00:00Z")]), {}, NOW), false);
  assert.equal(anyOn(file([match("2027-01-09T20:00:00Z", done)]), {}, NOW), false);
});

test("kick-off is shown in local time on both sides of a clock change", () => {
  const zone = "America/Los_Angeles";
  // US clocks go forward on 14 March 2027: the same UTC time is an hour later after it.
  assert.match(kickoffText("2027-03-13T20:00:00Z", true, zone), /Sat, Mar 13.*12:00/);
  assert.match(kickoffText("2027-03-14T20:00:00Z", true, zone), /Sun, Mar 14.*1:00/);
  assert.match(kickoffText("2026-10-31T19:00:00Z", true, zone), /12:00/);
  assert.match(kickoffText("2026-11-01T19:00:00Z", true, zone), /11:00/);
  assert.equal(kickoffText("2027-01-09T12:00:00Z", false, "Pacific/Auckland"), "Sat, Jan 9");
});

test("the race weekend shows only while F1 is followed", () => {
  const data = { follows: ["formula-1"], next: null, last: null, drivers: [], constructors: [] };
  const race: ScoresFile = { generated_at: "", sources: { f1: { fetched_at: "2027-01-09T14:00:00Z", ok: true, data } } };
  assert.ok(weekend(race, new Set(["formula-1"]), NOW));
  assert.equal(weekend(race, followed, NOW), null);
});

test("a result links to the team's stories since kick-off", () => {
  const [card] = cards(file([match("2027-01-09T12:00:00Z", done)]), {}, followed, NOW);
  const article = (title: string, published_at: string, follows: string[]) => ({ title, published_at, follows });
  const found = matchStories([
    article("before", "2027-01-09T08:00:00Z", ["united"]),
    article("report", "2027-01-09T15:00:00Z", ["united"]),
    article("other", "2027-01-09T15:00:00Z", ["madrid"]),
  ], card);
  assert.deepEqual(found.map((a) => a.title), ["report"]);
});
