import assert from "node:assert/strict";
import { test } from "node:test";
import {
  CORE_FILES,
  EDITION_MAX_BYTES,
  collectEdition,
  fingerprintOf,
  type EditionMeta,
  type EditionSource,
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

// ── putting an edition together ──────────────────────────────────────────────

const hashOf = async (text: string) => fingerprintOf(new Blob([text]));

/** A server and the phone's held edition, both just maps from file name to text. */
async function world(server: Record<string, string>, held: Record<string, string> = {}) {
  const asked: string[] = [];
  const kept = new Map<string, string>();
  const source: EditionSource = {
    network: async (file) => {
      asked.push(file);
      if (server[file] === "BROKEN") throw new Error("connection lost");
      return file in server ? new Blob([server[file]]) : null;
    },
    held: async (file) => (file in held ? new Blob([held[file]]) : undefined),
    keep: async (file, body) => void kept.set(file, await body.text()),
  };
  return { source, asked, kept };
}

const WEEK = JSON.stringify({
  items: [{ fetched_at: "2026-12-11T13:00:00Z" }, { fetched_at: "2026-12-10T13:00:00Z" }],
});

async function server(texts: Record<string, string>): Promise<{ files: Record<string, string>; meta: EditionMeta }> {
  const meta: EditionMeta = { exported_at: "2026-12-11T13:30:00Z", text_files: {} };
  const files: Record<string, string> = Object.fromEntries(CORE_FILES.map((f) => [f, "{}"]));
  files["index-7d.json"] = WEEK;
  for (const [day, text] of Object.entries(texts)) {
    files[`detail/${day}.json`] = "{}";
    files[`text/${day}.json`] = text;
    meta.text_files![day] = await hashOf(text);
  }
  return { files, meta };
}

const TODAY = "text/2026-12-11.json";
const YESTERDAY = "text/2026-12-10.json";
const both = { "2026-12-11": "today's text", "2026-12-10": "yesterday's text" };

test("yesterday's text is copied from the phone, not downloaded", async () => {
  const { files, meta } = await server(both);
  const { source, asked, kept } = await world(files, { [YESTERDAY]: "yesterday's text" });
  await collectEdition(meta, source);
  assert.ok(asked.includes(TODAY));
  assert.ok(!asked.includes(YESTERDAY));
  assert.equal(kept.get(YESTERDAY), "yesterday's text");
  assert.equal(kept.get(TODAY), "today's text");
});

test("a text file that changed is downloaded", async () => {
  const { files, meta } = await server(both);
  const { source, asked, kept } = await world(files, { [YESTERDAY]: "an older version" });
  await collectEdition(meta, source);
  assert.ok(asked.includes(YESTERDAY));
  assert.equal(kept.get(YESTERDAY), "yesterday's text");
});

test("an edition from the old app has no text files: they are downloaded", async () => {
  const { files, meta } = await server(both);
  const { source, asked } = await world(files, { "detail/2026-12-10.json": '{"a":{"reader_text":"x"}}' });
  await collectEdition(meta, source);
  assert.ok(asked.includes(TODAY) && asked.includes(YESTERDAY));
});

test("data without fingerprints, from before the split, asks for no text file", async () => {
  const { files, meta } = await server(both);
  delete meta.text_files;
  const { source, asked } = await world(files);
  await collectEdition(meta, source);
  assert.ok(!asked.some((f) => f.startsWith("text/")));
});

test("a named text file that is missing fails the whole edition", async () => {
  const { files, meta } = await server(both);
  delete files[TODAY];
  const { source } = await world(files);
  await assert.rejects(collectEdition(meta, source), /Missing text\/2026-12-11\.json/);
});

test("a download that breaks off fails the whole edition", async () => {
  const { files, meta } = await server(both);
  files[TODAY] = "BROKEN";
  const { source } = await world(files);
  await assert.rejects(collectEdition(meta, source), /connection lost/);
});

test("a held file that can't be read is downloaded again", async () => {
  const { files, meta } = await server(both);
  const { source, asked } = await world(files);
  source.held = async () => {
    throw new Error("cache gone");
  };
  await collectEdition(meta, source);
  assert.ok(asked.includes(YESTERDAY));
});

test("the trade pages' files are the owner's, and each may be absent", async () => {
  const { files, meta } = await server(both);
  files["traders.json"] = "{}";
  const owner = await world(files);
  await collectEdition(meta, owner.source, { owner: true });
  for (const f of ["traders.json", "insiders.json", "funds.json", "related.json", "previous.json"]) assert.ok(owner.asked.includes(f), f);
  assert.ok(owner.kept.has("traders.json"));
  const demo = await world(files);
  await collectEdition(meta, demo.source);
  assert.ok(!demo.asked.includes("traders.json"));
});

test("an edition over the size limit is abandoned", async () => {
  const { files, meta } = await server(both);
  files["stats.json"] = "x".repeat(EDITION_MAX_BYTES + 1);
  const { source } = await world(files);
  await assert.rejects(collectEdition(meta, source), /too large/);
});

test("Rising and Sources are saved on both sites, and an older export without them still saves", async () => {
  const { files, meta } = await server(both);
  const without = await world(files);
  await collectEdition(meta, without.source);
  assert.ok(!without.kept.has("rising.json"));
  files["rising.json"] = '{"names":[]}';
  files["sources.json"] = '{"outlets":[]}';
  const withThem = await world(files);
  await collectEdition(meta, withThem.source);
  assert.equal(withThem.kept.get("rising.json"), '{"names":[]}');
  assert.equal(withThem.kept.get("sources.json"), '{"outlets":[]}');
});
