// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { planMove } from "../src/lib/moveDay.ts";

const today = "2026-11-17";
const t = (o: object = {}) => ({ status: "open", due: "2026-11-17", hide_until: null, repeat: null, ...o });

test("a plain task gets the new due day, a time of day is kept", () => {
  assert.deepEqual(planMove(t(), "2026-11-20", today), { kind: "due", due: "2026-11-20", hide_until: null });
  assert.deepEqual(planMove(t({ due: "2026-11-17T09:30" }), "2026-11-20", today), { kind: "due", due: "2026-11-20T09:30", hide_until: null });
});
test("hiding follows the date (the hiding.ts rule)", () => {
  assert.deepEqual(planMove(t({ due: "2026-12-01", hide_until: "2026-12-01", repeat: { from: "completion" } }), "2026-11-20", today),
    { kind: "due", due: "2026-11-20", hide_until: "2026-11-20" });
});
test("nothing to do: past day, same day, finished", () => {
  assert.equal(planMove(t(), "2026-11-16", today).kind, "none");
  assert.equal(planMove(t(), "2026-11-17", today).kind, "none");
  assert.equal(planMove(t({ status: "done" }), "2026-11-20", today).kind, "none");
});
test("from: due repeat: later snoozes, earlier does nothing", () => {
  const r = t({ due: "2026-11-19", repeat: { from: "due" } });
  assert.deepEqual(planMove(r, "2026-11-22", today), { kind: "snooze", hide_until: "2026-11-22" });
  assert.equal(planMove(r, "2026-11-18", today).kind, "none");
});
