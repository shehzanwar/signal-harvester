import assert from "node:assert/strict";
import { test } from "node:test";
import type { Match, ScoresFile } from "../src/lib/scores.ts";
import { addDays, dayKey, ics, weekEntries } from "../src/lib/week.ts";

let n = 0;
const match = (kickoff: string, more: Partial<Match> = {}): Match => ({
  id: `football-data:${++n}`, source: "football-data", kickoff, time_known: true, status: "scheduled",
  detail: "", competition: "Test League", home: "Home", away: "Away", home_score: null, away_score: null,
  sides: { united: "home" }, ...more,
});
const file = (list: Match[], fetched: string): ScoresFile => ({
  generated_at: fetched,
  sources: { "football-data": { fetched_at: fetched, ok: true, data: list } },
});
const followed = new Set(["united"]);
const LA = "America/Los_Angeles";

test("the week is 7 calendar days, past events and other teams left out", () => {
  const now = Date.parse("2026-12-21T17:00:00Z"); // 9 AM in Los Angeles
  const f = file([
    match("2026-12-21T15:00:00Z"), // 7 AM today: already past
    match("2026-12-21T20:00:00Z"), // today
    match("2026-12-28T07:59:00Z"), // Dec 27, 11:59 PM LA: the 7th day, last in
    match("2026-12-28T08:01:00Z"), // Dec 28 00:01 LA: out
    match("2026-12-23T20:00:00Z", { sides: { other: "home" } }),
    match("2026-12-23T20:00:00Z", { status: "finished" }),
  ], "2026-12-21T14:00:00Z");
  const days = weekEntries(f, {}, followed, now, LA).map((e) => e.day);
  assert.deepEqual(days, ["2026-12-21", "2026-12-27"]);
});

test("local days across the spring clock change (Mar 14 2027, US)", () => {
  const now = Date.parse("2027-03-11T18:00:00Z"); // Thu Mar 11 10 AM PST
  const f = file([
    match("2027-03-14T09:30:00Z"), // 1:30 AM PST, before the change
    match("2027-03-14T10:30:00Z"), // 3:30 AM PDT, after
    match("2027-03-18T06:59:00Z"), // Mar 17 11:59 PM PDT: last day in
    match("2027-03-18T07:01:00Z"), // Mar 18 00:01 PDT: out
  ], "2027-03-11T14:00:00Z");
  assert.deepEqual(weekEntries(f, {}, followed, now, LA).map((e) => e.day), ["2027-03-14", "2027-03-14", "2027-03-17"]);
});

test("local days across the autumn clock change (Europe, Oct 31 2027)", () => {
  const now = Date.parse("2027-10-28T08:00:00Z");
  const f = file([match("2027-10-30T23:30:00Z"), match("2027-10-31T23:30:00Z")], "2027-10-28T05:00:00Z");
  assert.deepEqual(weekEntries(f, {}, followed, now, "Europe/London").map((e) => e.day), ["2027-10-31", "2027-10-31"]);
  assert.equal(dayKey(Date.parse("2027-10-31T23:30:00Z"), "Europe/London"), "2027-10-31");
  assert.equal(addDays("2027-10-30", 2), "2027-11-01");
});

test("a date with no time sits on its own date, in any zone", () => {
  const now = Date.parse("2026-12-21T17:00:00Z");
  const f = file([match("2026-12-23T12:00:00Z", { time_known: false })], "2026-12-21T14:00:00Z");
  for (const zone of [LA, "Pacific/Auckland", "UTC"]) {
    const [e] = weekEntries(f, {}, followed, now, zone);
    assert.equal(e.day, "2026-12-23");
    assert.equal(e.timeKnown, false);
  }
});

test("race sessions join, and extra entries from briefings sort in", () => {
  const f = file([], "2026-12-21T14:00:00Z");
  f.sources.f1 = { fetched_at: "2026-12-21T14:00:00Z", ok: true, data: {
    follows: ["f1"], drivers: [], constructors: [], last: null,
    next: { name: "Test GP", qualifying: [], sessions: [
      { name: "Qualifying", start: "2026-12-26T14:00:00Z", time_known: true },
      { name: "Race", start: "2026-12-27T14:00:00Z", time_known: true },
    ] },
  } };
  const now = Date.parse("2026-12-21T17:00:00Z");
  const extra = { id: "b:1", kind: "briefing" as const, title: "Talks", where: "World", start: "2026-12-22T17:00:00Z",
    timeKnown: true, minutes: 60, day: "", to: { screen: "story", arg: "x" } };
  const entries = weekEntries(f, {}, new Set(["f1"]), now, "UTC", [extra]);
  assert.deepEqual(entries.map((e) => e.title), ["Talks", "Test GP: Qualifying", "Test GP: Race"]);
});

test("the calendar file: UTC time, escaped text, CRLF, an all-day entry for a bare date", () => {
  const [timed] = weekEntries(file([match("2027-03-14T10:30:00Z", { home: "A, B", away: "C;D" })], "2027-03-11T14:00:00Z"),
    {}, followed, Date.parse("2027-03-11T18:00:00Z"), LA);
  const text = ics(timed, Date.parse("2027-03-11T18:00:00Z"));
  assert.match(text, /\r\nDTSTART:20270314T103000Z\r\n/);
  assert.match(text, /\r\nDTEND:20270314T123000Z\r\n/);
  assert.match(text, /SUMMARY:A\\, B v C\\;D\r\n/);
  assert.ok(text.endsWith("END:VCALENDAR\r\n"));
  const [bare] = weekEntries(file([match("2027-03-14T12:00:00Z", { time_known: false })], "2027-03-11T14:00:00Z"),
    {}, followed, Date.parse("2027-03-11T18:00:00Z"), LA);
  const day = ics(bare, 0);
  assert.match(day, /DTSTART;VALUE=DATE:20270314/);
  assert.match(day, /DTEND;VALUE=DATE:20270315/);
});
