// The phone's matching and replay rules against the same cases as the PC's
// (tests/test_follows.py). Run with: node --test frontend/test/follows.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { matcher } from "../src/lib/follows.ts";
import { replay } from "../src/lib/personal.ts";

const cases = JSON.parse(
  readFileSync(new URL("../../tests/fixtures/follow_cases.json", import.meta.url), "utf8"),
);
const profile = cases.follows.map((f: object) => ({ ...f, active: true }));
const base = () => ({
  pulled_at: null,
  follows: structuredClone(profile),
  mutes: { tags: [], sources: [] },
  saved: [] as string[],
  weights: { tags: {}, follows: {}, sources: {} },
});

for (const c of cases.limits.matches) {
  test(`matching with the owner's settings: ${c.name}`, () => {
    assert.deepEqual(matcher(cases.limits.follows)(c.title, c.summary, c.tags, c.category), c.expect);
  });
}

for (const c of cases.matches) {
  test(`matching: ${c.name}`, () => {
    assert.deepEqual(matcher(cases.follows)(c.title, c.summary, c.tags), c.expect);
  });
}

for (const c of cases.replays) {
  test(`replay: ${c.name}`, () => {
    const now = c.now ? new Date(c.now) : undefined;
    const state = replay(base(), c.taps, now);
    const ids = new Set(profile.map((f: { id: string }) => f.id));
    assert.deepEqual(state.follows.filter((f) => !f.active).map((f) => f.id).sort(), c.inactive);
    assert.deepEqual(state.follows.map((f) => f.id).filter((id) => !ids.has(id)).sort(), c.added);
    assert.deepEqual([...state.mutes.tags].sort(), c.muted_tags);
    assert.deepEqual([...state.mutes.sources].sort(), c.muted_sources);
    if (c.saved) assert.deepEqual(state.saved, c.saved);
    for (const [id, want] of Object.entries(c.settings ?? {})) {
      const follow = state.follows.find((f) => f.id === id);
      assert.deepEqual({ also: follow?.also ?? [], only: follow?.only ?? [] }, want);
    }
    if (c.weights) assert.deepEqual(state.weights, c.weights);
    assert.deepEqual(replay(base(), [...c.taps, ...c.taps], now), state);
  });
}
