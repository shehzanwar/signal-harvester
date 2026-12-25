// The bars at the top ("New edition ready", "Sign in again") must not cover the page:
// everything held at the top of the screen starts below --banner, their height.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const read = (file: string) => readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8");
const css = read("index.css").replace(/\/\*[\s\S]*?\*\//g, "");
const rules = [...css.matchAll(/([^{};]+)\{([^{}]*)\}/g)].map(([, selector, body]) => ({ selector: selector.trim(), body }));
const bodyOf = (selector: string) => rules.filter((r) => r.selector === selector).map((r) => r.body).join(";");

test("the bars' height is measured, and is nothing without a bar", () => {
  assert.match(read("components/Notices.tsx"), /setProperty\("--banner"/);
  assert.match(bodyOf(":root"), /--banner:\s*0px/);
  assert.match(bodyOf(":root"), /--top:\s*max\(var\(--sat\), var\(--banner\)\)/);
});

test("the page and all that is held at its top make room for the bars", () => {
  assert.match(bodyOf(".shell"), /padding-top:\s*var\(--top\)/);
  assert.match(bodyOf(".tabs-wrap"), /top:\s*var\(--top\)/);
  assert.match(bodyOf(".pull"), /top:\s*var\(--top\)/);
  assert.match(bodyOf(".story-page"), /inset:\s*var\(--banner\) 0 0/);
  assert.match(bodyOf(".nav"), /top:\s*var\(--banner\)/);
  assert.match(bodyOf(".split .wrap"), /top:\s*var\(--banner\)/);
  assert.match(bodyOf(".wrap label.field"), /top:\s*calc\(var\(--banner\)/);
});
