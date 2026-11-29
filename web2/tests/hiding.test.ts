// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { hidingAfterMove as h } from "../src/lib/hiding.ts";

const today = "2026-11-17";
test("resting chore moved earlier or to today", () => {
  assert.equal(h("2026-12-01", "2026-12-01", "2026-11-24", today), "2026-11-24");
  assert.equal(h("2026-12-01", "2026-12-01", "2026-11-17", today), null);
  assert.equal(h("2026-12-01", "2026-12-01", "2026-11-10", today), null);
});
test("resting chore moved later keeps resting until the new day", () => {
  assert.equal(h("2026-11-20", "2026-11-20", "2026-11-27T09:00", today), "2026-11-27");
});
test("snoozed task", () => {
  assert.equal(h("2026-11-25", "2026-11-16", "2026-11-30", today), "2026-11-25");
  assert.equal(h("2026-11-25", "2026-11-16", "2026-11-20", today), "2026-11-20");
  assert.equal(h("2026-11-25", "2026-11-16", "2026-11-17", today), null);
});
test("never hidden stays as it is", () => {
  assert.equal(h(null, "2026-11-20", "2026-11-18", today), null);
  assert.equal(h("2026-11-15", "2026-11-20", "2026-11-18", today), "2026-11-15");
  assert.equal(h("2026-11-25", "2026-11-20", null, today), "2026-11-25");
});
