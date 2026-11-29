// Width and Padding (todo 696d, src/lib/spacing.ts). Run with the loader:
// node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { asPadding, asWidth, DEFAULT_PADDING, DEFAULT_WIDTH, spacingVars } from "../src/lib/spacing.ts";

const px = (v: string) => (v === "none" ? Infinity : Number(v.replace("px", "")));

test("narrow keeps the caps every screen had before todo znds", () => {
  const v = spacingVars("narrow", "normal", "desktop");
  assert.deepEqual(v, { "--content-max": "860px", "--content-solo": "1200px", "--page-max": "720px", "--wide-max": "1160px", "--pad-x": "24px" });
});

test("the default is wider than before and narrower than full; each step is wider than the last", () => {
  assert.equal(DEFAULT_WIDTH, "medium");
  const order = (["narrow", "medium", "wide", "full"] as const).map((w) => spacingVars(w, "normal", "desktop"));
  for (const k of ["--content-max", "--content-solo", "--page-max", "--wide-max"]) {
    for (let i = 1; i < order.length; i++) assert.ok(px(order[i][k]) > px(order[i - 1][k]), `${k} grows at step ${i}`);
  }
  assert.equal(order[3]["--content-max"], "none");
});

test("the phone is always full width; only its padding follows the setting", () => {
  for (const w of ["narrow", "medium", "wide"] as const) assert.equal(spacingVars(w, "normal", "phone")["--page-max"], "none");
  assert.equal(spacingVars("medium", "normal", "phone")["--pad-x"], "16px");
  assert.equal(spacingVars("medium", "tight", "phone")["--pad-x"], "8px");
  assert.equal(spacingVars("medium", "roomy", "tablet")["--pad-x"], "48px");
});

test("a stored value that is not a choice falls back to the default", () => {
  assert.equal(asWidth("huge"), DEFAULT_WIDTH);
  assert.equal(asWidth(null), DEFAULT_WIDTH);
  assert.equal(asPadding(""), DEFAULT_PADDING);
  assert.equal(asPadding("extra"), "extra");
});
