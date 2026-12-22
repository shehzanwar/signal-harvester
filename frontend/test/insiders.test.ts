import assert from "node:assert/strict";
import { test } from "node:test";
import {
  FRONT, amountUsd, latestLines, lineText, positionText, quarterText, share, type InsiderLine, type InsidersFile,
} from "../src/lib/insiders.ts";

const total = (c: ReturnType<typeof share>) => c.people + c.together + c.insiders + c.funds;

test("a busy day leaves room for insiders and one several-members line", () => {
  assert.deepEqual(share({ people: 5, together: 2, insiders: 8, funds: 0 }),
    { funds: 0, insiders: 2, people: 4, together: 1 });
  assert.deepEqual(share({ people: 5, together: 2, insiders: 8, funds: 1 }),
    { funds: 1, insiders: 2, people: 3, together: 1 });
});

test("places nobody else wants are used, and the block never passes seven lines", () => {
  assert.deepEqual(share({ people: 2, together: 0, insiders: 8, funds: 0 }),
    { funds: 0, insiders: 3, people: 2, together: 0 });
  assert.deepEqual(share({ people: 5, together: 2, insiders: 0, funds: 0 }),
    { funds: 0, insiders: 0, people: 5, together: 2 });
  for (const people of [0, 3, 9]) {
    for (const together of [0, 2]) {
      for (const insiders of [0, 1, 8]) {
        for (const funds of [0, 1]) assert.ok(total(share({ people, together, insiders, funds })) <= FRONT);
      }
    }
  }
});

const line: InsiderLine = {
  type: "buy", ticker: "ACME", company: "Acme", value: 1_200_000, traded: "2026-12-08",
  filed: "2026-12-09", url: "https://www.sec.gov/x", people: 1, who: "Doe Jane", role: "Director",
};

test("a line says who did what, and a week-old reading is not called new", () => {
  assert.equal(lineText(line), "Doe Jane bought Acme (ACME), $1.2M");
  assert.equal(lineText({ ...line, type: "sale", people: 3 }),
    "Doe Jane and 2 others sold Acme (ACME), $1.2M");
  const file: InsidersFile = {
    generated_at: "", as_of: "2026-12-09", days: [{ date: "2026-12-09", lines: [line], total: 1 }],
  };
  assert.equal(latestLines(file, Date.parse("2026-12-10T12:00:00Z")).length, 1);
  assert.equal(latestLines(file, Date.parse("2026-12-20T12:00:00Z")).length, 0);
});

test("options and debt are counted in their own units", () => {
  const p = { company: "A", ticker: "A", now: 1500, before: 1000, change_pct: 50 };
  assert.equal(positionText({ ...p, kind: "shares" }, "added"), "+50% to 1,500 shares");
  assert.equal(positionText({ ...p, kind: "put" }, "sold"), "All of 1,000 shares under option");
  assert.equal(positionText({ ...p, kind: "debt" }, "new"), "$1,500 of face value");
});

test("a fund that stopped filing is dated with the year", () => {
  assert.equal(quarterText("2025-09-30"), "September 2025");
});

test("exact amounts are rounded, not floored, and billions read as billions", () => {
  assert.equal(amountUsd(1_977_600), "$2.0M");
  assert.equal(amountUsd(5_049_000_000), "$5.0B");
  assert.equal(amountUsd(999_990_000), "$1.0B");
  assert.equal(amountUsd(999_700), "$1.0M");
  assert.equal(amountUsd(389_179), "$389K");
});
