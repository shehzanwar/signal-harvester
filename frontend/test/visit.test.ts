import assert from "node:assert/strict";
import { test } from "node:test";
import { nextVisit } from "../src/lib/visit.ts";

const at = (time: string) => new Date(`2026-12-10T${time}:00Z`);

test("a short break stays in the same visit", () => {
  const first = nextVisit({ since: "2026-12-09T15:00:00.000Z", seen: at("07:00").toISOString() }, at("07:20"));
  assert.equal(first.since, "2026-12-09T15:00:00.000Z");
});

test("after 30 minutes away the last visit has ended", () => {
  const next = nextVisit({ since: null, seen: at("07:00").toISOString() }, at("07:31"));
  assert.equal(next.since, at("07:00").toISOString());
});

test("the first visit marks nothing as new", () => {
  assert.equal(nextVisit(null, at("07:00")).since, null);
});
