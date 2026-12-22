import assert from "node:assert/strict";
import { test } from "node:test";
import {
  actionText, amountText, dayText, daysText, items, overLimit, place, yesterday,
  type HouseFile, type HouseFiling, type HouseLine,
} from "../src/lib/house.ts";

const line = (more: Partial<HouseLine> = {}): HouseLine => ({
  asset: "Example Corp", ticker: "EXMP", kind: "ST", action: "buy", partial: false,
  amount: "$1,001 - $15,000", traded: "2027-01-04", days: 7, owner: "", note: "", ...more,
});
const filing = (id: string, filed: string, lines: HouseLine[], more: Partial<HouseFiling> = {}): HouseFiling => ({
  id, member: "Pat Example", party: "R", state: "TX99", filed, url: `https://x/${id}.pdf`,
  typed: true, amended: false, total: lines.length, lines, ...more,
});
const file = (filings: HouseFiling[], at = "2027-01-12T14:00:00Z"): HouseFile => ({
  generated_at: at, source: "House Clerk", filings,
});

test("a trade per line, a report we could not read as one 'Filed a report' line", () => {
  const rows = items(file([
    filing("2", "2027-01-11", [line(), line({ asset: "Other" })]),
    filing("1", "2027-01-08", [], { typed: false }),
  ]));
  assert.deepEqual(rows.map((r) => [r.key, r.line?.asset ?? null]),
    [["2:0", "Example Corp"], ["2:1", "Other"], ["1:", null]]);
});

test("wording stays on what was reported", () => {
  assert.equal(actionText(line()), "Bought");
  assert.equal(actionText(line({ action: "sell" })), "Sold");
  assert.equal(actionText(line({ action: "sell", partial: true })), "Sold part of");
  assert.equal(amountText("$1,001 - $15,000"), "$1,001–$15,000");
  assert.equal(place(filing("1", "2027-01-08", [])), "R-TX");
  assert.equal(place(filing("1", "2027-01-08", [], { party: "" })), "TX");
  assert.equal(daysText(0), "Filed the same day");
  assert.equal(daysText(1), "Filed 1 day after");
  assert.equal(dayText("2026-12-04"), "Dec 4");
});

test("past the 45-day limit is marked, 45 exactly is not", () => {
  assert.equal(overLimit(line({ days: 45 })), false);
  assert.equal(overLimit(line({ days: 46 })), true);
});

test("yesterday counts reports filed the day before the file was made", () => {
  const now = Date.parse("2027-01-12T15:00:00Z");
  const quiet = file([filing("1", "2027-01-08", [line()])]);
  assert.deepEqual(yesterday(quiet, now), { count: 0, stale: false });
  const busy = file([filing("2", "2027-01-11", [line()]), filing("1", "2027-01-08", [line()])]);
  assert.deepEqual(yesterday(busy, now), { count: 1, stale: false });
  assert.equal(yesterday(busy, Date.parse("2027-01-15T15:00:00Z")).stale, true);
});
