// The Critical coral and the amber accent must stay readable on the page background (WCAG AA).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const css = readFileSync(new URL("../src/index.css", import.meta.url), "utf8");
const colour = (name: string) => css.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`))![1];
const lum = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a: string, b: string) => {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

test("Critical coral is AA on the page background and the panel", () => {
  assert.ok(ratio(colour("crit"), colour("bg")) >= 4.5, "on --bg");
  assert.ok(ratio(colour("crit"), colour("panel")) >= 4.5, "on --panel");
});

test("amber and the soft text are AA too", () => {
  assert.ok(ratio(colour("accent"), colour("bg")) >= 4.5);
  assert.ok(ratio(colour("soft"), colour("bg")) >= 4.5);
});
