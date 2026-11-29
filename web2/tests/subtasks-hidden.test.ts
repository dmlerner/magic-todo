// Show subtasks off (todo 49fc): one switch for the whole app (`show_subtasks`). A task with a parent is left out of
// the lists, Today and the calendar while Ctx's hideSubtasks is on, unless it needs Alex or the query searches
// (words, a regex) or names subtasks (`-is:top`, `under:`).
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { buildAgenda } from "../src/data/agenda.ts";
import { hidesSubtasks, todayGroups } from "../src/data/selectors.ts";
import type { DispatchSettings, Task } from "../src/data/types.ts";
import { evaluate } from "../src/lib/engine.ts";
import { Ctx, select } from "../src/lib/query.ts";

const TODAY = "2026-11-26";
const base = { notes: "", parent: null, list: "house", tags: [] as string[], due: null, hide_until: null, repeat: null,
  status: "open", created: "2026-11-01T09:00:00", completed: null, archived: null, assignee: null, assignee_cwd: null,
  assignee_result: null, capture: null, position: null, priority: null, blocked_by: [], order: 0 };
const task = (id: string, o: Partial<Task> = {}): Task => ({ ...base, id, title: id, ...o } as unknown as Task);
const tasks: Task[] = [
  task("poli", { title: "things to polish" }),
  task("widg", { parent: "poli", title: "polish the widgets", due: TODAY }),
  task("deep", { parent: "widg", title: "widget corners" }),
  task("askd", { parent: "poli", tags: ["needs-alex"], title: "pick a colour" }),
  task("toil", { due: TODAY, title: "clean toilets" }),
];
const ids = (s: Set<string>) => [...s].sort();

test("hideSubtasks leaves subtasks out, except ones waiting on Alex", () => {
  const hide = new Ctx(tasks, TODAY, undefined, { hideSubtasks: true });
  assert.deepEqual(ids(select("", hide)), ["askd", "poli", "toil"]);
  assert.deepEqual(ids(select("", new Ctx(tasks, TODAY))), ["askd", "deep", "poli", "toil", "widg"]);   // off: everything
});

test("a search or a filter naming subtasks still finds them", () => {
  const hide = new Ctx(tasks, TODAY, undefined, { hideSubtasks: true });
  assert.deepEqual(ids(select("widget", hide)), ["deep", "widg"]);
  assert.deepEqual(ids(select("-is:top", hide)), ["askd", "deep", "widg"]);
  assert.deepEqual(ids(select("is:top", hide)), ["poli", "toil"]);
});

test("the engine's views, Today and the agenda follow it", () => {
  const view = { slug: "tasks", name: "Tasks", query: "is:active", group: "", sections: [] };
  assert.deepEqual(evaluate(view, new Ctx(tasks, TODAY, undefined, { hideSubtasks: true })).ids.sort(), ["askd", "poli", "toil"]);
  const now = `${TODAY}T09:00:00`;
  assert.deepEqual(todayGroups(tasks, now, false, true).today.map((r) => r.task.id).sort(), ["toil"]);
  assert.deepEqual(todayGroups(tasks, now).today.map((r) => r.task.id).sort(), ["toil", "widg"]);
  const day = (o: { hideSubtasks?: boolean }) => buildAgenda(tasks, TODAY, TODAY, TODAY, o).days.flatMap((d) => d.items.map((i) => i.id)).sort();
  assert.deepEqual(day({ hideSubtasks: true }), ["toil"]);
  assert.deepEqual(day({}), ["toil", "widg"]);
});

test("hidesSubtasks reads the server setting: shown unless it is off", () => {
  const s = (v?: "on" | "off") => ({ settings: { show_subtasks: v } }) as unknown as DispatchSettings;
  assert.equal(hidesSubtasks(null), false);
  assert.equal(hidesSubtasks(s()), false);
  assert.equal(hidesSubtasks(s("on")), false);
  assert.equal(hidesSubtasks(s("off")), true);
});
