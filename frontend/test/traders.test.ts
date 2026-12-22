import assert from "node:assert/strict";
import { test } from "node:test";
import { entries, search, type Filing, type FilingsFile } from "../src/lib/filings.ts";
import {
  money, newLines, newText, pinOf, pinsNow, shown, sinceText, totalText, type Trader, type TradersFile,
} from "../src/lib/traders.ts";

const person = (id: string, total: number | null, more: Partial<Trader> = {}): Trader => ({
  id, ids: [id], chamber: "house", name: `Pat ${id}`, party: "R", state: "TX", role: "", total,
  trades: 1, president: false, uncounted: [], smaller: 0, unread: 0, largest: null, latest: "2027-02-20", companies: [], new: [], reports: [], ...more,
});
const file = (people: Trader[], more: Partial<TradersFile> = {}): TradersFile => ({
  generated_at: "2027-03-01T14:00:00Z", since: "2026-09-01", from: "2026-09-01", complete: true,
  sources: ["house"], count: 2, new_lines: 5, president_new_lines: 2, president_min: 1_001_000, exec_as_of: "", pins: {}, pulled_at: null, together: [], people, ...more,
});
const tap = (id: string, action: string, value: string, at = "2027-03-01T15:00:00Z") =>
  ({ id, action, value, created_at: at });
const bought = (name: string, total: number, date = "2027-02-27") =>
  ({ public: date, url: "https://x", name, action: "buy" as const, option: false, total, lots: 1, owner: "" });

test("money is rounded down, so 'at least' stays true", () => {
  assert.equal(money(389_179), "$389K");
  assert.equal(money(1_099_999), "$1M");
  assert.equal(money(1_850_000), "$1.8M");
  assert.equal(money(0), "$0");
});

test("the top ones come forward; hiding one brings up the next", () => {
  const people = [person("a", 300), person("b", 200), person("c", 100), person("x", null, { chamber: "exec" })];
  assert.deepEqual(shown(file(people), {}).top.map((p) => p.id), ["a", "b"]);
  const got = shown(file(people), { a: "hide", x: "show" });
  assert.deepEqual(got.top.map((p) => p.id), ["b", "c"]);
  assert.deepEqual(got.extra.map((p) => p.id), ["x"]);
  assert.deepEqual(got.hidden.map((p) => p.id), ["a"]);
});

test("the President is pinned above the ten, unranked, until hidden", () => {
  const boss = person("p", 900_000_000, { chamber: "exec", president: true });
  const f = file([person("a", 300), person("b", 200), boss]);
  const got = shown(f, {});
  assert.equal(got.president?.id, "p");
  assert.deepEqual(got.top.map((x) => x.id), ["a", "b"]);
  assert.deepEqual(shown(f, { p: "show" }).extra, []);
  const hidden = shown(f, { p: "hide" });
  assert.equal(hidden.president, null);
  assert.deepEqual(hidden.hidden.map((x) => x.id), ["p"]);
});

test("one report of the President's never takes the whole block", () => {
  const many = [1, 2, 3, 4, 5].map((n) => bought(`Co${n}`, n * 2_000_000, "2027-02-28"));
  const boss = person("p", 1, { chamber: "exec", president: true, new: many });
  const got = newLines(file([boss, person("a", 300, { new: [bought("Small", 60_000)] })]), {});
  assert.deepEqual(got.map((e) => e.line.name), ["Co5", "Co4", "Small"]);
});

test("this phone's taps sit on top of the PC's pins, and an undone tap doesn't count", () => {
  const f = file([], { pins: { a: "show", b: "hide" } });
  const got = pinsNow(f, [
    tap("1", "reset_trader", "a"), tap("2", "show_trader", "c"), tap("3", "hide_trader", "d"),
    tap("4", "undo", "3"), tap("5", "follow", "Lakers"),
  ]);
  assert.deepEqual(got, { b: "hide", c: "show" });
});

test("a pin made under an earlier seat's id still counts", () => {
  const who = person("senate:OH:gamma", 100, { ids: ["house:OH03:gamma", "senate:OH:gamma"] });
  assert.equal(pinOf(who, { "house:OH03:gamma": "hide" }), "hide");
});

test("new lines come from the people shown, newest and largest first", () => {
  const people = [
    person("a", 300, { new: [bought("Small", 60_000), bought("Old", 900_000, "2027-02-23")] }),
    person("b", 200, { new: [bought("Big", 2_000_000)] }),
    person("c", 100, { new: [bought("Not shown", 70_000)] }),
  ];
  const got = newLines(file(people), {});
  assert.deepEqual(got.map((e) => e.line.name), ["Big", "Small", "Old"]);
  assert.equal(newText(got[0]), "Pat b bought Big, at least $2M");
  assert.equal(newLines(file(people, { new_lines: 1 }), {}).length, 1);
});

test("an unread report is only said to have been filed", () => {
  const who = person("x", null, { new: [{ public: "2027-02-27", url: "https://x", report: true }] });
  const [entry] = newLines(file([who]), { x: "show" });
  assert.equal(newText(entry), "Pat x filed a report");
  assert.equal(totalText(who), "1 trade");
});

test("how far back the totals go is said", () => {
  const day = (iso: string) => iso;
  assert.equal(sinceText(file([]), day), "Trades since 2026-09-01.");
  assert.equal(
    sinceText(file([], { complete: false, from: "2027-01-05" }), day),
    "Still reading back to 2026-09-01; totals so far cover trades since 2027-01-05.",
  );
});

test("search finds a filer's whole report, or just the lines naming a company", () => {
  const line = (asset: string, ticker: string | null) => ({
    asset, ticker, kind: "ST", action: "buy" as const, partial: false, amount: "$1,001 - $15,000",
    traded: "2027-02-01", days: 5, owner: "", note: "",
  });
  const filing = (id: string, member: string): Filing => ({
    id, member, party: "", state: "", filed: "2027-02-10", url: "https://x", typed: true, amended: false,
    total: 2, lines: [line("Apple Inc.", "AAPL"), line("Example Co", null)],
  });
  const house: FilingsFile = { generated_at: "", source: "", filings: [filing("1", "Pat Alpha")] };
  const rows = entries({ house });
  assert.equal(search(rows, "alpha")[0].filing.lines.length, 2);
  assert.deepEqual(search(rows, "aapl")[0].filing.lines.map((l) => l.asset), ["Apple Inc."]);
  assert.equal(search(rows, "nothing").length, 0);
  assert.equal(search(rows, " ").length, 1);
});
