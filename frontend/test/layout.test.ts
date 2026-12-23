// The desktop layout: where Today's blocks stand, and so the order Next walks.
import assert from "node:assert/strict";
import { test } from "node:test";
import { todayColumns, widthClass, type TodayBlock } from "../src/lib/layout.ts";
import { listOrder, type ListRow } from "../src/lib/reading.ts";

// Today's story links by block, as they would stand on the page.
const ROWS: Record<TodayBlock, ListRow[]> = {
  must: [{ id: "must1" }, { id: "must2" }],
  teams: [{ id: "team1" }],
  forYou: [{ id: "you1" }],
  end: [],
  after: [{ id: "only1", extra: true }],
};
const next = (wide: boolean) => listOrder(todayColumns(wide).flat().flatMap((block) => ROWS[block]));

test("Next on a phone goes down the one column", () => {
  assert.deepEqual(next(false), ["must1", "must2", "team1", "you1"]);
});

test("Next on a computer goes down the main column, then the right one", () => {
  assert.deepEqual(next(true), ["must1", "must2", "you1", "team1"]);
});

test("both layouts hold every block once", () => {
  assert.deepEqual(todayColumns(true).flat().sort(), todayColumns(false).flat().sort());
});

test("each screen has its width, and settings and forms keep the usual one", () => {
  assert.equal(widthClass({ screen: "home", arg: "" }), "w-front");
  assert.equal(widthClass({ screen: "s", arg: "world" }), "w-list");
  assert.equal(widthClass({ screen: "traders", arg: "insiders" }), "w-table");
  assert.equal(widthClass({ screen: "following", arg: "" }), "");
  assert.equal(widthClass({ screen: "following", arg: "luka" }), "w-list");
  assert.equal(widthClass({ screen: "settings", arg: "" }), "");
});
