import assert from "node:assert/strict";
import { test } from "node:test";
import { pruneOtdCache } from "../src/lib/otdCache.ts";

function storage(keys: string[]) {
  const map = new Map(keys.map((k) => [k, "[]"]));
  return {
    map,
    get length() {
      return map.size;
    },
    key: (i: number) => [...map.keys()][i] ?? null,
    removeItem: (k: string) => void map.delete(k),
  };
}

test("only today's On This Day entry is kept", () => {
  const s = storage([
    "signal-wiki-otd-12-08",
    "signal-wiki-otd-12-09",
    "signal-wiki-otd-12-10",
    "signal-wiki-otd-12-11",
    "signal-follows",
  ]);
  pruneOtdCache(s, "signal-wiki-otd-12-10");
  assert.deepEqual([...s.map.keys()], ["signal-wiki-otd-12-10", "signal-follows"]);
});
