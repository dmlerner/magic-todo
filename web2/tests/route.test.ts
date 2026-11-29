// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { routeOf } from "../src/lib/route.ts";

test("route words stay, ids become {id}", () => {
  assert.equal(routeOf("/summary"), "/summary");
  assert.equal(routeOf("/settings"), "/settings");
  assert.equal(routeOf("/tasks"), "/tasks");
  assert.equal(routeOf("/tasks/sxqc/activity"), "/tasks/{id}/activity");
  assert.equal(routeOf("/tasks/sxqc?since=3"), "/tasks/{id}");
  assert.equal(routeOf("/events/ab12cd/revert"), "/events/{id}/revert");
  assert.equal(routeOf("/views/This%20week"), "/views/{id}");
  assert.equal(routeOf("/pebble/MTD/MTD-ihm2tf/answer"), "/pebble/{id}/{id}/answer");
  assert.equal(routeOf("/pebble/refresh"), "/pebble/refresh");
  assert.equal(routeOf("/pebble/settings"), "/pebble/settings");
});

// The address grammar (lib/hash.ts, docs/design-panes.md 6.2).
import { parseHash } from "../src/lib/hash.ts";

test("#/i/<kind>/<id> is a permalink; #/hidden is a screen", () => {
  const r = parseHash("#/i/task/ab12");
  assert.deepEqual(r.ref, { kind: "task", id: "ab12" });
  assert.equal(r.task, null);
  assert.deepEqual(parseHash("#/i/ticket/mtd:MTD-7ln4cv").ref, { kind: "ticket", id: "mtd:MTD-7ln4cv" });
  // a doc path with a `t` segment is not a task
  const d = parseHash("#/i/doc/mtd:docs/t/x.md");
  assert.deepEqual(d.ref, { kind: "doc", id: "mtd:docs/t/x.md" });
  assert.equal(d.task, null);
  assert.deepEqual(parseHash("#/i/view/This%20week?full=1").ref, { kind: "view", id: "This week" });
  assert.equal(parseHash("#/i/view/This%20week?full=1").params.get("full"), "1");
  assert.equal(parseHash("#/i/nokind/x").ref, null);
  assert.equal(parseHash("#/i/nokind/x").screen, "today");
  assert.equal(parseHash("#/today").ref, null);
  assert.equal(parseHash("#/hidden").screen, "hidden");
  assert.equal(parseHash("#/claude/t/7k2m?full=1").task, "7k2m");
});
