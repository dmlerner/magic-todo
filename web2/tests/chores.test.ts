// Chores hidden by default (todo k030): a task tagged `chore` (itself or through a parent) is left out of the
// lists while Ctx's hideChores is on, unless the filter names #chore; todayGroups leaves them out too.
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { buildAgenda } from "../src/data/agenda.ts";
import { hidesChores, todayGroups } from "../src/data/selectors.ts";
import type { DispatchSettings, Task } from "../src/data/types.ts";
import { evaluate } from "../src/lib/engine.ts";
import { Ctx, select } from "../src/lib/query.ts";

const TODAY = "2026-11-21";
const base = { notes: "", parent: null, list: "house", tags: [] as string[], due: null, hide_until: null, repeat: null,
  status: "open", created: "2026-11-01T09:00:00", completed: null, archived: null, assignee: null, assignee_cwd: null,
  assignee_result: null, capture: null, position: null, priority: null, blocked_by: [], order: 0 };
const task = (id: string, o: Partial<Task> = {}): Task => ({ ...base, id, title: id, ...o } as unknown as Task);
const tasks: Task[] = [
  task("toil", { tags: ["chore"], due: TODAY, repeat: { every: "3w", from: "completion" } as Task["repeat"] }),
  task("lndr", { tags: ["Chore"] }),
  task("step", { parent: "lndr", due: TODAY }),   // under a chore: a chore too
  task("heat", { tags: ["upkeep"], due: TODAY }),
  task("code", { list: null, due: TODAY }),
];
const ids = (s: Set<string>) => [...s].sort();

test("hideChores leaves chores and their subtasks out, unless the query names #chore", () => {
  const hide = new Ctx(tasks, TODAY, undefined, { hideChores: true });
  assert.deepEqual(ids(select("", hide)), ["code", "heat"]);
  assert.deepEqual(ids(select("#chore", hide)), ["lndr", "step", "toil"]);
  assert.deepEqual(ids(select("tag:chore,upkeep", hide)), ["heat", "lndr", "step", "toil"]);
  assert.deepEqual(ids(select("-#chore", hide)), ["code", "heat"]);
  assert.deepEqual(ids(select("", new Ctx(tasks, TODAY))), ["code", "heat", "lndr", "step", "toil"]);   // off: everything
});

test("the engine's views and the Today groups follow it", () => {
  const view = { slug: "tasks", name: "Tasks", query: "is:active", group: "", sections: [] };
  assert.deepEqual(evaluate(view, new Ctx(tasks, TODAY, undefined, { hideChores: true })).ids.sort(), ["code", "heat"]);
  assert.deepEqual(evaluate(view, new Ctx(tasks, TODAY, undefined, { hideChores: true }), { typed: [{ neg: false, key: "tag", values: ["chore"], raw: "#chore" }] }).ids.sort(), ["lndr", "step", "toil"]);
  const now = `${TODAY}T09:00:00`;
  assert.deepEqual(todayGroups(tasks, now, true).today.map((r) => r.task.id).sort(), ["code"]);
  assert.deepEqual(todayGroups(tasks, now).today.map((r) => r.task.id).sort(), ["code", "step", "toil"]);
  const days = buildAgenda(tasks, TODAY, TODAY, TODAY, { hideChores: true }).days.flatMap((d) => d.items.map((i) => i.id));
  assert.ok(!days.includes("toil") && !days.includes("step"));
});

test("hidden unless the server says show_chores is on", () => {
  const s = (v?: "on" | "off") => ({ settings: { max_parallel: 1, max_attempts: 1, model: null, show_chores: v } }) as unknown as DispatchSettings;
  assert.equal(hidesChores(null), true);
  assert.equal(hidesChores(s()), true);
  assert.equal(hidesChores(s("off")), true);
  assert.equal(hidesChores(s("on")), false);
});
