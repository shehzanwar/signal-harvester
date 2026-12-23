import assert from "node:assert/strict";
import { test } from "node:test";
import {
  companyText, insiderText, largestText, spanText, traderText, type InsiderTrades, type TraderTrades,
} from "../src/lib/storyTrades.ts";

const one: TraderTrades = {
  kind: "trader", company: "Meta", who: "Donald J. Trump", president: true, count: 1, side: "buy", options: "none",
  amount: "$5,000,001 - $25,000,000", partial: false, traded: ["2026-08-21", "2026-08-21"],
  reported: ["2026-10-08", "2026-10-08"], url: "https://f", largest: null, note: "", exec: true,
};

test("one trade says who, what and how much, and the company only when the block has two", () => {
  assert.equal(traderText(one, false), "Donald J. Trump bought $5,000,001–$25,000,000.");
  assert.equal(traderText(one, true), "Donald J. Trump bought Meta, $5,000,001–$25,000,000.");
  assert.equal(traderText({ ...one, side: "sell", options: "all", partial: true }, false),
    "Donald J. Trump sold options, $5,000,001–$25,000,000 (partial sale).");
});

test("several trades are summed in words, never netted", () => {
  const many = { ...one, company: "Microsoft", who: "Josh Gottheimer", president: false, count: 7,
    side: "both" as const, options: "some" as const };
  assert.equal(traderText(many, false),
    "Josh Gottheimer reported 7 Microsoft trades, both buys and sales, some in options.");
});

const several: InsiderTrades = {
  kind: "insiders", company: "Acme", who: "Jane Doe", role: "CEO", side: "sell",
  traded: ["2026-12-01", "2026-12-02"], reported: ["2026-12-03", "2026-12-04"], url: "u", plan_checked: true,
  largest: { action: "sell", value: 11_250_409 },
};

test("a line summing several trades names the largest, saying when it was options", () => {
  assert.equal(largestText(one), "");
  const many = { ...one, count: 9, largest: { action: "buy" as const, option: false, amount: one.amount } };
  assert.equal(largestText(many), "Largest: bought $5,000,001–$25,000,000.");
  assert.equal(largestText({ ...many, largest: { action: "sell", option: true, amount: "$500,001 - $1,000,000" } }),
    "Largest: sold options, $500,001–$1,000,000.");
  assert.equal(largestText(several), "Largest: sold $11.3M.");
});

test("companies, spans and an insider's several lines", () => {
  assert.equal(companyText(["Meta"]), "Meta");
  assert.equal(companyText(["Meta", "Netflix", "IBM"]), "Meta, Netflix and IBM");
  assert.equal(spanText(["2026-08-21", "2026-08-21"]), "Aug 21");
  assert.equal(spanText(["2026-08-10", "2026-08-28"]), "Aug 10–Aug 28");
  assert.equal(insiderText(several), "Jane Doe reported several Acme sales.");
});
