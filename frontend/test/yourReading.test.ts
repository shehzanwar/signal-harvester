// "Your reading" on an invented history with known totals. Times are local, in a
// place where the clocks change.
process.env.TZ = "America/New_York";

import assert from "node:assert/strict";
import { test } from "node:test";
import type { Follow } from "../src/lib/follows.ts";
import type { ReadEntry, ReadLog } from "../src/lib/readLog.ts";
import { weekStart, yourReading, type Owner } from "../src/lib/yourReading.ts";

const DAY = 86_400_000;
const on = (month: number, day: number, hour = 12, minute = 0) => new Date(2026, month - 1, day, hour, minute).getTime();
// Wednesday 23 December 2026.
const now = on(12, 23, 9);

let n = 0;
const read = (at: number, more: Partial<ReadEntry> = {}): ReadEntry => ({
  id: `s${++n}`, title: "t", at, openedAt: at, readAt: at, section: "sports", ...more,
});
const follow = (id: string, label: string, names = [id]): Follow & { active: boolean } =>
  ({ id, label, kind: "team", names, active: true });
const matched = [follow("niners", "49ers", ["49ers"]), follow("f1", "Formula 1", ["formula 1"]), follow("chess", "Chess")];
const owner: Owner = { follows: matched.map(({ id, label, kind }) => ({ id, label, kind })), matched, mutedTags: [] };
const log = (entries: ReadEntry[], offered: ReadLog["offered"] = {}, since = on(11, 1)): ReadLog =>
  ({ since, entries, offered });
const had = (count: number, prefix: string, at = on(12, 15)) =>
  Array.from({ length: count }, (_, i) => ({ ids: [`${prefix}${i}`], at }));

test("weeks start on Monday at midnight, local time, across a clock change", () => {
  assert.equal(weekStart(now).getTime(), on(12, 21, 0));
  assert.equal(weekStart(on(12, 21, 0)).getTime(), on(12, 21, 0));
  assert.equal(weekStart(on(12, 20, 23, 59)).getTime(), on(12, 14, 0));
  assert.equal(weekStart(now, 3).getTime(), on(11, 30, 0));
  // The clocks go back on 1 November: the weeks either side are still midnights.
  assert.equal(weekStart(on(11, 4), 1).getTime(), on(10, 26, 0));
});

test("an invented history gives its totals by week and section", () => {
  const entries = [
    read(on(12, 23, 8)), read(on(12, 21, 0)),
    read(on(12, 20, 23, 59), { section: "world" }), read(on(12, 14, 0), { section: "world" }),
    read(on(12, 8), { section: "technology" }),
    read(on(11, 30, 0)), read(on(11, 29, 23, 59)), // the last one is too old
    // Opened, not read; saved only.
    { id: "o", title: "t", at: now, openedAt: now },
    { id: "v", title: "t", at: now, spentAt: now, saveOnly: true },
  ];
  const data = yourReading(log(entries), owner, now);
  assert.equal(data.total, 6);
  assert.deepEqual(data.weeks.map((w) => w.count), [2, 2, 1, 1]);
  assert.deepEqual(data.weeks.map((w) => w.start.getTime()), [on(12, 21, 0), on(12, 14, 0), on(12, 7, 0), on(11, 30, 0)]);
  assert.deepEqual(data.sections.map((s) => [s.label, s.count]), [["Sports", 3], ["World", 2], ["Tech", 1]]);
});

test("a follow is compared with what was opened, one event once", () => {
  const offered = {
    niners: [...had(11, "n"), { ids: ["c1", "x", "y"], at: on(12, 16) }, ...had(3, "old", on(11, 1))],
  };
  const entries = [read(on(12, 16), { id: "y" })];
  const data = yourReading(log(entries, offered), owner, now);
  assert.deepEqual(data.follows, [{ id: "niners", label: "49ers", opened: 1, total: 12 }]);
});

test("little data: nothing is made up", () => {
  const data = yourReading(log([], {}, now), owner, now);
  assert.equal(data.total, 0);
  assert.deepEqual([data.sections, data.follows, data.suggestions], [[], [], []]);
  assert.deepEqual(data.weeks.map((w) => w.count), [0, 0, 0, 0]);
  assert.deepEqual(yourReading(log([read(now)]), null, now).follows, []);
});

const named = (days: number[], ...names: string[]) => days.map((d) => read(on(12, d), { names }));
const suggestions = (entries: ReadEntry[], offered: ReadLog["offered"] = {}, since?: number, o = owner) =>
  yourReading(log(entries, offered, since), o, now).suggestions;

test("a name read often is suggested: three stories on two days, not followed, muted or broad", () => {
  assert.deepEqual(suggestions(named([20, 21, 22], "Ada Ray")), [{ kind: "follow", name: "Ada Ray", count: 3 }]);
  assert.deepEqual(suggestions(named([20, 21], "Ada Ray")), []);
  assert.deepEqual(suggestions(named([22, 22, 22], "Ada Ray")), []);
  for (const name of ["49ers", "San Francisco 49ers", "Formula 1", "United States", "U.S.", "China"]) {
    assert.deepEqual(suggestions(named([20, 21, 22], name)), [], name);
  }
  assert.deepEqual(suggestions(named([20, 21, 22], "Ada Ray"), {}, undefined, { ...owner, mutedTags: ["ada ray"] }), []);
  // Without the owner's follows there is no telling what is followed.
  assert.deepEqual(yourReading(log(named([20, 21, 22], "Ada Ray")), null, now).suggestions, []);
});

test("titles come off, and a lone surname joins the one full name that has it", () => {
  const entries = [...named([20], "Governor Ada Ray"), ...named([21], "Ray"), ...named([22], "Ada Ray")];
  assert.deepEqual(suggestions(entries), [{ kind: "follow", name: "Ada Ray", count: 3 }]);
  const two = [...entries, ...named([22], "Bo Ray")];
  assert.deepEqual(suggestions(two), []);
});

test("a follow never opened is offered for review after two weeks and eight stories", () => {
  const offered = { chess: had(8, "c") };
  assert.deepEqual(suggestions([], offered), [{ kind: "review", id: "chess", label: "Chess", total: 8 }]);
  assert.deepEqual(suggestions([], { chess: had(7, "c") }), []);
  assert.deepEqual(suggestions([], offered, now - 13 * DAY), []);
  assert.deepEqual(suggestions([read(on(12, 16), { id: "c3" })], offered), []);
});

test("at most three, names and reviews turn about", () => {
  const entries = [...named([20, 21, 22], "Ada Ray"), ...named([20, 21, 22], "Bo Lin"), ...named([20, 21], "Cy Poe")];
  const offered = { chess: had(8, "c"), f1: had(9, "g") };
  assert.deepEqual(suggestions(entries, offered).map((s) => (s.kind === "follow" ? s.name : s.id)), ["Ada Ray", "f1", "Bo Lin"]);
});
