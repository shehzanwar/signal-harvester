import assert from "node:assert/strict";
import { test } from "node:test";
import {
  actionText, amountText, datesText, daysText, entries, kindText, overLimit, ownerText, place, who,
  yesterday, type Filing, type FilingsFile, type TradeLine,
} from "../src/lib/filings.ts";

const line = (more: Partial<TradeLine> = {}): TradeLine => ({
  asset: "Example Corp", ticker: "EXMP", kind: "ST", action: "buy", partial: false,
  amount: "$1,001 - $15,000", traded: "2027-01-04", days: 7, owner: "", note: "", ...more,
});
const filing = (id: string, filed: string, more: Partial<Filing> = {}): Filing => ({
  id, member: "Pat Example", party: "R", state: "TX99", filed, url: `https://x/${id}.pdf`,
  typed: true, amended: false, total: 1, lines: [line()], ...more,
});
const file = (filings: Filing[], at = "2027-01-12T14:00:00Z"): FilingsFile => ({
  generated_at: at, source: "Test", filings,
});

test("filings from all sources, newest public first, each keeping its own lines", () => {
  const got = entries({
    house: file([filing("h", "2027-01-08")]),
    senate: file([filing("s", "2027-01-11", { lines: [line(), line()] })]),
    exec: file([filing("e", "2026-12-01", { public: "2027-01-10" })]),
  });
  assert.deepEqual(got.map((e) => e.key), ["senate:s", "exec:e", "house:h"]);
  assert.equal(got[0].filing.lines.length, 2);
});

test("wording stays on what was reported", () => {
  assert.equal(actionText(line()), "Bought");
  assert.equal(actionText(line({ action: "sell" })), "Sold");
  assert.equal(actionText(line({ action: "sell", partial: true })), "Sold part of");
  assert.equal(amountText("$1,001 - $15,000"), "$1,001–$15,000");
  assert.equal(amountText(""), "Amount not given");
  assert.equal(kindText(line()), "");
  assert.equal(kindText(line({ kind: "OP" })), "Option");
  assert.equal(kindText(line({ kind: "Municipal Security" })), "Municipal Security");
  assert.equal(ownerText("SP"), "Spouse");
  assert.equal(ownerText("Self"), "");
  assert.equal(daysText(line({ days: 0 }), "house"), "Filed the same day");
  assert.equal(daysText(line({ days: 1 }), "senate"), "Filed 1 day after");
  assert.equal(daysText(line({ days: 80 }), "exec"), "Public 80 days after");
  assert.equal(daysText(line({ days: null }), "senate"), "");
});

test("party and state when known, otherwise the post", () => {
  assert.equal(place(filing("1", "2027-01-08")), "R-TX");
  assert.deepEqual(who(filing("1", "2027-01-08", { party: "" })), { name: "Pat Example (TX)", role: "" });
  assert.deepEqual(who(filing("1", "2027-01-08", { party: "", state: "", role: "Secretary" })),
    { name: "Pat Example", role: "Secretary" });
});

test("late is about the filing date, so a late posting alone is not marked", () => {
  assert.equal(overLimit(line({ days: 45 })), false);
  assert.equal(overLimit(line({ days: 46 })), true);
  assert.equal(overLimit(line({ days: 120, late: false })), false);
  assert.equal(overLimit(line({ days: null, late: false })), false);
});

test("an executive filing gives both dates", () => {
  assert.equal(datesText(filing("1", "2026-12-04")), "Filed Dec 4");
  assert.equal(datesText(filing("1", "2026-08-31", { public: "2026-11-26" })),
    "Posted Nov 26, signed Aug 31");
});

test("yesterday counts what became public the day before the newest file", () => {
  const now = Date.parse("2027-01-12T15:00:00Z");
  assert.equal(yesterday({ house: file([filing("1", "2027-01-08")]) }, now).count, 0);
  const busy = { house: file([filing("1", "2027-01-08")]), senate: file([filing("2", "2027-01-11")]) };
  assert.deepEqual(yesterday(busy, now), { count: 1, stale: false, made: "2027-01-12" });
  assert.equal(yesterday(busy, Date.parse("2027-01-15T15:00:00Z")).stale, true);
});
