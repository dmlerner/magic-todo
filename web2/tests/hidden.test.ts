// Hide (docs/design-panes.md 3.2): the refs slice helpers, the live `refs` event, and a hidden task's absence from Today.
// Run: see register.mjs.
import assert from "node:assert/strict";
import { test } from "node:test";

const g = globalThis as Record<string, unknown>;
const store: Record<string, string> = {};
g.localStorage = { getItem: (k: string) => store[k] ?? null, setItem: (k: string, v: string) => { store[k] = v; } };
const listeners: Record<string, (() => void)[]> = {};
g.document = { visibilityState: "visible", addEventListener: () => {}, removeEventListener: () => {} };
g.window = { addEventListener: () => {}, removeEventListener: () => {} };
g.fetch = async () => new Response(JSON.stringify({ version: "1", today: "2026-11-18", tasks: [] }), { status: 200, headers: { ETag: '"1"' } });
class FakeES {
  static CLOSED = 2;
  static last: FakeES | null = null;
  readyState = 1;
  onerror: (() => void) | null = null;
  constructor() { FakeES.last = this; }
  addEventListener(k: string, f: () => void) { (listeners[k] ??= []).push(f); }
  close() { this.readyState = 2; }
}
g.EventSource = FakeES;

const { startSync } = await import("../src/data/live.ts");
const { applyDirty, clearDirty, hiddenTaskIds, isHiddenIn, markDirty, withHidden } = await import("../src/data/refstate.ts");
const { todayGroups } = await import("../src/data/selectors.ts");
const { Ctx, namesHidden, parse, select } = await import("../src/lib/query.ts");

test("the refs event calls onRefs", async () => {
  let n = 0;
  const sync = startSync({ onList: () => {}, onError: () => {}, onEvent: () => {}, onTransport: () => {}, onPoll: () => {}, onRefs: () => { n++; } });
  try {
    await new Promise((r) => setTimeout(r, 0));
    (listeners.refs ?? []).forEach((f) => (f as (e: unknown) => void)({ lastEventId: "", data: "{}" }));
    assert.equal(n, 1);
  } finally { sync.stop(); }
});

test("withHidden, isHiddenIn, hiddenTaskIds", () => {
  let rows = withHidden([], "task:a1", true, "", "2026-11-18T00:00:00Z");
  rows = withHidden(rows, "ticket:p:1", true, "", "2026-11-18T00:00:00Z");
  assert.ok(isHiddenIn(rows, "task:a1"));
  assert.deepEqual([...hiddenTaskIds(rows)], ["a1"]);
  rows = withHidden(rows, "task:a1", false);
  assert.ok(!isHiddenIn(rows, "task:a1"));
  assert.deepEqual(withHidden([], "task:x", false), []);   // unhiding what was never hidden adds nothing
});

test("dirty writes lay over the server's list, and clear only when unchanged", () => {
  let d = markDirty({}, "task:a1", "", true);
  assert.ok(isHiddenIn(applyDirty([], d), "task:a1"));
  d = markDirty(d, "task:a1", "", false);
  assert.deepEqual(clearDirty(d, "task:a1", "", true), d);   // changed again meanwhile: kept
  assert.deepEqual(clearDirty(d, "task:a1", "", false), {});
});

const task = (id: string, extra: object = {}) => ({ id, title: id, notes: "", parent: null, list: null, tags: [], due: "2026-11-18", hide_until: null, repeat: null,
  status: "open", created: "2026-11-01T08:00:00", completed: null, archived: null, assignee: null, assignee_cwd: null, priority: null, blocked_by: [], estimate: null, chat: null, order: 0, position: null, capture: null, ...extra });

test("a hidden task and its subtree are out of Today and every filter but is:hidden", () => {
  const tasks = [task("a"), task("b", { hidden: true }), task("c", { parent: "b" })] as never[];
  const groups = todayGroups(tasks, "2026-11-18T09:00:00");
  const shown = Object.values(groups).flat().map((x: { task?: { id: string }; id?: string }) => x.task?.id ?? x.id);
  assert.ok(shown.includes("a") && !shown.includes("b"));
  const ctx = new Ctx(tasks, "2026-11-18");
  assert.deepEqual([...select("", ctx)].sort(), ["a"]);
  assert.deepEqual([...select("is:hidden", ctx)].sort(), ["b", "c"]);
  assert.ok(!select("-is:hidden", ctx).has("b"));
  assert.ok(namesHidden(parse("list:x is:hidden")) && !namesHidden(parse("-is:hidden")));
});
