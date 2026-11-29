// Unit tests for just-made tasks kept over stale lists (todo 3skc). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { FRESH_MS, withFresh, type Fresh } from "../src/data/fresh.ts";
import type { ApiTask } from "../src/data/map.ts";

const task = (id: string): ApiTask => ({
  id, title: id, notes: "", parent: null, list: null, tags: [], due: null, hide_until: null, repeat: null,
  status: "open", created: "2026-11-15T10:32:12", completed: null, archived: null, assignee: "claude", assignee_cwd: null,
  assignee_result: null, capture: null, priority: null, position: null,
});
const ids = (ts: ApiTask[]) => ts.map((t) => t.id);

test("a just-made chat survives a list that predates it, then the server's copy wins", () => {
  const fresh: Fresh = new Map([["c2", { task: task("c2"), at: 0 }]]);
  const stale = [task("a"), task("c1")];
  assert.deepEqual(ids(withFresh(stale, fresh, 1000)), ["a", "c1", "c2"]);
  assert.deepEqual(ids(withFresh(stale, fresh, 5000)), ["a", "c1", "c2"], "still there on the next stale list");
  const server = { ...task("c2"), title: "from the server" };
  const caught = withFresh([task("a"), task("c1"), server], fresh, 6000);
  assert.equal(caught.find((t) => t.id === "c2")?.title, "from the server");
  assert.equal(caught.length, 3);
  assert.equal(fresh.size, 0, "forgotten once the list has it");
  assert.deepEqual(ids(withFresh(stale, fresh, 7000)), ["a", "c1"], "not brought back after (e.g. archived)");
});

test("an old one is dropped, and an empty set returns the list as is", () => {
  const fresh: Fresh = new Map([["c", { task: task("c"), at: 0 }]]);
  const list = [task("a")];
  assert.deepEqual(ids(withFresh(list, fresh, FRESH_MS + 1)), ["a"]);
  assert.equal(fresh.size, 0);
  assert.equal(withFresh(list, fresh, 0), list);
});
