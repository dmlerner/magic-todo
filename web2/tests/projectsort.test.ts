// Projects screen sort (todo 1b7r). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { readProjectSort, saveProjectSort, sortProjects, type SortableProject } from "../src/lib/projectsort.ts";

const p = (rel: string, f: Partial<SortableProject> = {}): SortableProject => ({ rel, running: [], queued: [], tickets_left: 0, last_active: null, eta: null, eta_if_worked: null, ...f });
const rows = [
  p("beta", { tickets_left: 2, last_active: "2026-11-10T00:00:00Z", eta: { mid_s: 500 } }),
  p("Alpha", { tickets_left: 9, last_active: "2026-11-16T00:00:00Z", eta_if_worked: { mid_s: 100 } }),
  p("gamma", { queued: [1], last_active: "2026-11-01T00:00:00Z" }),
  p("delta", { running: [1], tickets_left: 1, last_active: "2026-11-02T00:00:00Z", eta: { mid_s: 900 } }),
];
const names = (k: Parameters<typeof sortProjects>[1]) => sortProjects(rows, k).map((r) => r.rel);

test("activity: running, then queued, then most recent", () => assert.deepEqual(names("activity"), ["delta", "gamma", "Alpha", "beta"]));
test("name is A to Z, case-insensitive", () => assert.deepEqual(names("name"), ["Alpha", "beta", "delta", "gamma"]));
test("eta is soonest first, none last", () => assert.deepEqual(names("eta"), ["Alpha", "beta", "delta", "gamma"]));
test("tickets left: most first", () => assert.deepEqual(names("tickets"), ["Alpha", "beta", "delta", "gamma"]));
test("recent: newest first", () => assert.deepEqual(names("recent"), ["Alpha", "beta", "delta", "gamma"]));
test("the choice is kept and a bad value falls back to activity", () => {
  const mem = new Map<string, string>();
  (globalThis as any).localStorage = { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) };
  assert.equal(readProjectSort(), "activity");
  saveProjectSort("eta");
  assert.equal(readProjectSort(), "eta");
  mem.set("mtd.projects.sort", "junk");
  assert.equal(readProjectSort(), "activity");
});
