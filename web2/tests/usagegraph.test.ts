// The pace card graph's geometry (todo vffj). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { atLabel, graphModel } from "../src/lib/usagegraph.ts";
import type { Usage } from "../src/data/types.ts";

const base: Usage = {
  status: "ok", used_pct: 40, projected_pct: 80, runs_out: null, resets: "2026-11-25T01:00", elapsed_pct: 50,
  at: "2026-11-21T13:00", age_min: 1, stale: false, source: "live", five_hour: null, app: null,
  history: { start: "2026-11-18T01:00", points: [[0.5, 0.2], [24, 10], [60, 30], [84, 40]] },
};

test("no history, no graph", () => {
  assert.equal(graphModel({ ...base, history: null }), null);
  assert.equal(graphModel({ ...base, used_pct: null }), null);
});

test("the curve starts at 0% and ends at now; the projection runs to the reset", () => {
  const m = graphModel(base)!;
  assert.deepEqual(m.points[0], [0, 0]);
  assert.deepEqual(m.points.at(-1), [84, 40]);
  assert.equal(m.nowH, 84);
  assert.deepEqual(m.projection, [[84, 40], [168, 80]]);
  assert.equal(m.reserve, 90);
});

test("over pace: the projection ends where it runs out, at 100%", () => {
  const m = graphModel({ ...base, status: "over", used_pct: 60, projected_pct: 120, runs_out: "2026-11-23T01:00",
    history: { start: "2026-11-18T01:00", points: [[80, 58]] } })!;
  assert.deepEqual(m.points.at(-1), [84, 60]);         // the current reading is appended
  assert.deepEqual(m.projection, [[84, 60], [120, 100]]);
});

test("one label per local day, Wed to Tue (the hour of Wed after midnight before the reset is too short)", () => {
  const m = graphModel(base)!;
  assert.deepEqual(m.days.map((d) => d.label), ["Wed", "Thu", "Fri", "Sat", "Sun", "Mon", "Tue"]);
  assert.equal(atLabel("2026-11-18T01:00", 38), "Thu 3 PM");
});
