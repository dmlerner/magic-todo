// Unit tests for list sorting (todo 7y9a). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_SORT, pick, readSort, setSort, sortCmp, sortFromString, sortRows, sortToString, subtreeCost } from "../src/lib/sort.ts";
import { Ctx, select } from "../src/lib/query.ts";
import type { Task } from "../src/data/types.ts";

let n = 0;
const task = (f: Partial<Task>): Task => ({
  id: `t${n}`, title: "", notes: "", parent: null, list: null, tags: [], due: null, hide_until: null, repeat: null,
  status: "open", created: "2026-11-01T09:00:00", completed: null, archived: null, assignee: null, assignee_cwd: null,
  assignee_result: null, capture: null, priority: null, position: null, order: n++, ...f,
});

const ids = (ts: Task[]) => ts.map((t) => t.id);

test("dates sort both ways, missing values last either way", () => {
  const a = task({ id: "a", due: "2026-11-20" }), b = task({ id: "b", due: "2026-11-10" }), c = task({ id: "c" });
  const all = [a, b, c];
  assert.deepEqual(ids([...all].sort(sortCmp({ key: "due", desc: false }, all))), ["b", "a", "c"]);
  assert.deepEqual(ids([...all].sort(sortCmp({ key: "due", desc: true }, all))), ["a", "b", "c"]);
});

test("created, modified (falls back to created) and title", () => {
  const a = task({ id: "a", title: "banana", created: "2026-11-02T00:00:00", modified: "2026-11-14T00:00:00" });
  const b = task({ id: "b", title: "Apple", created: "2026-11-05T00:00:00" });
  const all = [a, b];
  assert.deepEqual(ids([...all].sort(sortCmp({ key: "created", desc: true }, all))), ["b", "a"]);
  assert.deepEqual(ids([...all].sort(sortCmp({ key: "modified", desc: true }, all))), ["a", "b"]);
  assert.deepEqual(ids([...all].sort(sortCmp({ key: "title", desc: false }, all))), ["b", "a"]);
});

test("Claude usage counts subtasks' runs", () => {
  const p = task({ id: "p", cost_usd: 0.1 }), k = task({ id: "k", parent: "p", cost_usd: 2 }), q = task({ id: "q", cost_usd: 1 });
  const all = [p, k, q];
  assert.equal(subtreeCost(all).get("p"), 2.1);
  assert.deepEqual(ids([p, q].sort(sortCmp({ key: "cost", desc: true }, all))), ["p", "q"]);
});

test("completed only counts done tasks; ties keep the screen's order", () => {
  const a = task({ id: "a", status: "done", completed: "2026-11-03T00:00:00" });
  const b = task({ id: "b" }), c = task({ id: "c" });
  const rows = [{ t: c }, { t: a }, { t: b }];
  assert.deepEqual(sortRows(rows, (r) => r.t, { key: "completed", desc: true }, [a, b, c]).map((r) => r.t.id), ["a", "c", "b"]);
  assert.equal(sortRows(rows, (r) => r.t, DEFAULT_SORT, [a, b, c]), rows);
});

test("picking a field again flips it; choices are kept per screen", () => {
  const s1 = pick(DEFAULT_SORT, "created");
  assert.deepEqual(s1, { key: "created", desc: true });
  assert.deepEqual(pick(s1, "created"), { key: "created", desc: false });
  assert.deepEqual(pick(s1, "default"), DEFAULT_SORT);
  setSort("zz-a", s1);
  assert.deepEqual(readSort("zz-a"), s1);
  assert.deepEqual(readSort("zz-b"), DEFAULT_SORT);
});

test("a saved view's sort round-trips: '' is the screen's order, '-' is descending (docs/find-filter-sort.md)", () => {
  assert.equal(sortToString(DEFAULT_SORT), "");
  assert.equal(sortToString({ key: "due", desc: false }), "due");
  assert.equal(sortToString({ key: "created", desc: true }), "-created");
  assert.deepEqual(sortFromString("-created"), { key: "created", desc: true });
  assert.deepEqual(sortFromString("title"), { key: "title", desc: false });
  for (const bad of ["", null, undefined, "nope", "-", "default"]) assert.deepEqual(sortFromString(bad), DEFAULT_SORT);
});

test("filter words match scattered letters in titles only when the app asks (Ctx fuzzy)", () => {
  const ts = [task({ id: "a", title: "Clean toilets" }), task({ id: "b", title: "Buy milk", notes: "clean the fridge" }),
    task({ id: "c", title: "predicted vs actual graphs on task timing should have a y=x line and show r^2" })];
  const plain = new Ctx(ts, "2026-11-17"), fuzzy = new Ctx(ts, "2026-11-17", undefined, { fuzzy: true });
  assert.deepEqual([...select("cln tlts", plain)], []);
  assert.deepEqual([...select("cln tlts", fuzzy)], ["a"]);
  assert.deepEqual([...select("clean", fuzzy)].sort(), ["a", "b"]);   // substrings still reach notes
  assert.deepEqual([...select("-tlts", fuzzy)].sort(), ["b", "c"]);  // and "not" works on fuzzy words
  assert.deepEqual([...select("tlts", fuzzy)], ["a"]);               // letters strewn across a long title are not a match
});
