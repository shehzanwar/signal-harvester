import assert from "node:assert/strict";
import { test } from "node:test";
import {
  detailFileFor,
  detailFiles,
  editionId,
  isNewerEdition,
  newestDays,
} from "../src/lib/editionPlan.ts";

test("newestDays takes the two newest days, newest first", () => {
  const items = [
    { fetched_at: "2026-12-09T05:00:00Z" },
    { fetched_at: "2026-12-11T05:10:00Z" },
    { fetched_at: "2026-12-11T06:00:00Z" },
    { fetched_at: "2026-12-10T05:00:00Z" },
    { fetched_at: "garbage" },
    {},
  ];
  assert.deepEqual(newestDays(items), ["2026-12-11", "2026-12-10"]);
  assert.deepEqual(newestDays([]), []);
});

test("a private day outside the week is read from its month file", () => {
  const meta = { exported_at: "x", detail_days: ["2026-12-11", "2026-12-10"] };
  assert.equal(detailFileFor("2026-12-11", meta), "detail/2026-12-11.json");
  assert.equal(detailFileFor("2026-11-30", meta), "detail/2026-11.json");
});

test("the public demo always has one file a day", () => {
  assert.equal(detailFileFor("2026-12-11", { exported_at: "x" }), "detail/2026-12-11.json");
});

test("two days in one month file are fetched once", () => {
  const meta = { exported_at: "x", detail_days: [] };
  assert.deepEqual(detailFiles(["2026-11-30", "2026-11-29"], meta), ["detail/2026-11.json"]);
});

test("isNewerEdition", () => {
  assert.equal(isNewerEdition(null, "2026-12-11T06:45:00+00:00"), true);
  assert.equal(isNewerEdition("2026-12-11T06:45:00+00:00", "2026-12-11T06:45:00Z"), false);
  assert.equal(isNewerEdition("2026-12-11T06:45:00Z", "2026-12-12T06:45:00Z"), true);
  // An older one on the server (a rolled-back publish) is not offered.
  assert.equal(isNewerEdition("2026-12-12T06:45:00Z", "2026-12-11T06:45:00Z"), false);
});

test("editionId is safe for a cache name", () => {
  assert.equal(editionId("2026-12-11T06:45:00.123+00:00"), "20261211T0645001230000");
});
