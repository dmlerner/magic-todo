// The list engine (web2/src/lib/engine.ts) against the hand-written rules it replaced (tests/legacy-views.ts:
// Ready, Blocked; selectors.recentlyAdded: Recently added), on the data of tests/cases/query.json: the view
// records give the same items in the same order. Plus the engine's own rules: first match, caps and focus,
// nesting, grouping, the count line.
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { shipped } from "../src/data/builtins.ts";
import { deriveLists } from "../src/data/lists.ts";
import { recentlyAdded } from "../src/data/selectors.ts";
import type { Task } from "../src/data/types.ts";
import { countLine, evaluate, sectioned, type ViewRecord } from "../src/lib/engine.ts";
import { Ctx, parse } from "../src/lib/query.ts";
import { blockedGroups, readyRows } from "./legacy-views.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/query.json", import.meta.url)), "utf8"));
const tasks: Task[] = cases.tasks.map((t: object, i: number) => ({ ...cases.defaults, capture: null, order: i, position: null, ...t }));
const NOW = `${cases.today}T09:00:00`;
const ctx = new Ctx(tasks, cases.today, undefined, { runs: cases.runs });
const view = (slug: string) => shipped(slug)!;
const ids = (rows: { task: Task }[]) => rows.map((r) => r.task.id);

test("Ready, the record, is readyRows: same items, same order inside each list, same context", () => {
  const r = evaluate(view("ready"), ctx);
  const old = readyRows(tasks, NOW);
  assert.ok(old.length > 3 && r.sections.length > 1, "grouped by list");
  assert.deepEqual([...r.ids].sort(), ids(old).sort());
  for (const s of r.sections) {
    assert.deepEqual(ids(s.rows), ids(old).filter((id) => s.rows.some((x) => x.task.id === id)), s.name);
    for (const row of s.rows) assert.equal(row.context, old.find((o) => o.task.id === row.task.id)!.context);
    assert.ok(s.rows.every((x) => x.depth === 0));
  }
});

test("Blocked, the record, is blockedGroups: Blocked = waiting on a task, Snoozed = waiting for a date, back soonest", () => {
  const r = evaluate(view("blocked"), ctx);
  const old = blockedGroups(tasks, NOW);
  const by = Object.fromEntries(r.sections.map((s) => [s.name, ids(s.rows)]));
  assert.deepEqual(by["Blocked"], ids(old.onTask));
  assert.deepEqual(by["Snoozed"], ids(old.onDate));
  assert.equal(countLine(view("blocked"), r), `${old.onTask.length} blocked, ${old.onDate.length} snoozed`);
});

test("Recently added, the record, is recentlyAdded over the last 14 days (by day), newest first, done ones too", () => {
  const since = Date.parse(NOW) - Date.parse("2026-11-03T00:00:00");
  const old = recentlyAdded(tasks, NOW, since);
  const r = evaluate(view("recent"), ctx);
  assert.ok(old.length >= 2 && old.some((t) => t.status === "done"));
  assert.deepEqual(r.ids, old.map((t) => t.id));
});

const rec = (sections: ViewRecord["sections"], query = "", group = ""): ViewRecord => ({ slug: "zz", name: "ZZ", query, group, sections });

test("an item is in the first section it matches, and a typed filter narrows every section", () => {
  const v = rec([{ name: "House", query: "list:house", cap: 0 }, { name: "Due", query: "due:any", cap: 0 }]);
  const r = evaluate(v, ctx);
  const [house, due] = r.sections;
  assert.ok(house.rows.length && due.rows.length);
  assert.ok(!due.rows.some((x) => house.rows.some((y) => y.task.id === x.task.id)), "nothing twice");
  assert.equal(new Set(r.ids).size, r.ids.length);
  const narrowed = evaluate(v, ctx, { typed: parse("toilets") });
  assert.deepEqual(narrowed.sections.map((s) => s.name), ["House"]);   // an empty section is not drawn
});

test("a subtask shows under its parent when both are in the section, else alone with the parent's title", () => {
  const r = evaluate(rec([{ name: "House", query: "list:house", cap: 0 }]), ctx);
  const rows = r.sections[0].rows;
  const kid = rows.find((x) => x.task.id === "t02")!;   // Scrub bowl, under Clean toilets
  assert.equal(kid.depth, 1);
  assert.ok(rows.findIndex((x) => x.task.id === "t01") < rows.indexOf(kid), "after its parent");
  assert.equal(kid.context, null);
  const alone = evaluate(rec([{ name: "Kids", query: "-is:top list:house", cap: 0 }]), ctx).sections[0].rows;
  const k2 = alone.find((x) => x.task.id === "t02")!;
  assert.equal(k2.depth, 0);
  assert.equal(k2.context, "Clean toilets");
});

test("a cap shows the first rows; the section in the address shows that section alone, uncapped", () => {
  const v = rec([{ name: "Inbox things", query: "list:inbox", cap: 2 }, { name: "Rest", query: "", cap: 0 }]);
  const r = evaluate(v, ctx);
  assert.equal(r.sections[0].shown.length, 2);
  assert.ok(r.sections[0].rows.length > 2);
  const f = evaluate(v, ctx, { section: "inbox-things" });
  assert.equal(f.focused, "inbox-things");
  assert.deepEqual(f.sections.map((s) => s.name), ["Inbox things"]);
  assert.equal(f.sections[0].shown.length, r.sections[0].rows.length);
  assert.equal(countLine(v, f), `${r.sections[0].rows.length} tasks`);
});

test("group: one section per value in the facet's order; narrowed to one value it groups by status", () => {
  const lists = [{ id: "house", name: "House" }, { id: "inbox", name: "Inbox" }];
  const r = evaluate(rec([], "", "list"), ctx, { lists });
  assert.deepEqual(r.sections.slice(0, 2).map((s) => s.name), ["House", "Inbox"]);
  const one = evaluate(rec([], "list:house", "list"), ctx, { lists });
  assert.equal(one.group, "status");
  assert.ok(one.sections.every((s) => ["Needs you", "Running", "Queued", "Blocked", "Snoozed", "Open", "Done", "Other"].includes(s.name)));
  const p = evaluate(rec([], "", "priority"), ctx);
  assert.equal(p.sections[0].name, "Important");
  const all = evaluate(rec([], "", ""), ctx);
  assert.equal(p.total, all.total, "grouping only splits, it never adds or drops");
});

test("Tasks, the record: the active tasks grouped by list; a typed status replaces its is:active", () => {
  const lists = [{ id: "house", name: "House" }, { id: "inbox", name: "Inbox" }];
  const r = evaluate(view("tasks"), ctx, { lists });
  assert.equal(r.group, "list");
  const active = tasks.filter((t) => ctx.active(t) && !t.archived && !t.chat && !ctx.outOfSight(t));
  assert.deepEqual([...r.ids].sort(), active.map((t) => t.id).sort(), "exactly the active tasks, each once");
  const done = evaluate(view("tasks"), ctx, { lists, typed: parse("is:any") });
  assert.ok(done.total > r.total, "Show done (is:any) widens");
  assert.ok(done.ids.some((id) => ctx.byId.get(id)!.status === "done"));
  const resting = evaluate(view("tasks"), ctx, { lists, typed: parse("is:hidden") });
  assert.ok(resting.total > 0 && resting.ids.every((id) => ctx.hidden(ctx.byId.get(id)!) || ctx.outOfSight(ctx.byId.get(id)!)), "Hidden and snoozed (is:hidden)");
});

// tests/cases/engine.json: the cases tests/test_engine.py runs on magictodo/engine.py, so `todo view show --items`
// lists what this screen draws.
const engineCases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/engine.json", import.meta.url)), "utf8")).cases;
const filesCtx = new Ctx(tasks, cases.today, new Set<string>(cases.files), { runs: cases.runs });
for (const c of engineCases) {
  test(`engine.json: ${c.name}`, () => {
    const v: ViewRecord = c.builtin ? view(c.builtin) : { slug: "zz", name: "ZZ", query: "", group: "", sections: [], ...c.view };
    const lists = c.lists ? c.lists.map((id: string) => ({ id, name: id })) : deriveLists(tasks);
    const r = evaluate(v, filesCtx, { typed: c.typed ? parse(c.typed) : [], group: c.group ?? null, section: c.section ?? null, lists });
    assert.deepEqual({ group: r.group, focused: r.focused, total: r.total, count: countLine(v, r),
      sections: r.sections.map((s) => ({ name: s.name, slug: s.slug, shown: s.shown.length, rows: s.rows.map((x) => [x.task.id, x.depth, x.context]) })) }, c.expect);
  });
}

test("a view of Alex's own with sections opens as itself, not as Tasks with its (empty) filter (todo xpeq)", () => {
  const own = { ...view("recent"), name: "Started today", slug: "started-today", builtin: false, query: "", sort: "-created",
    sections: [{ name: "Chats", query: "is:any is:chat created:today", cap: 0 }, { name: "Tasks", query: "is:any is:top has:capture created:today", cap: 0 }] };
  assert.equal(sectioned(own), own);
  assert.equal(sectioned({ ...own, sections: [] }), undefined, "no sections: the Tasks record with the view's filter");
  assert.equal(sectioned({ ...own, layout: "week" }), undefined, "a calendar view opens the calendar");
  assert.equal(sectioned(view("today")), undefined, "a built-in has its own screen");
  const day = cases.today;
  const mk = (id: string, created: string, extra: Partial<Task> = {}): Task => ({ ...cases.defaults, capture: null, order: 0, position: null, id, title: id, created, ...extra });
  const mine = [
    mk("cap1", `${day}T08:00:00`, { capture: { text: "x" } as Task["capture"] }),
    mk("done1", `${day}T08:30:00`, { capture: { text: "y" } as Task["capture"], status: "done", completed: `${day}T09:00:00` }),
    mk("chat1", `${day}T07:00:00`, { chat: { said: `${day}T07:05:00` } as Task["chat"] }),
    mk("old", "2020-01-01T08:00:00", { capture: { text: "z" } as Task["capture"] }),
    mk("claude1", `${day}T06:00:00`),
  ];
  const c = new Ctx(mine, day);
  const r = evaluate(own, c);
  assert.deepEqual(Object.fromEntries(r.sections.map((s) => [s.name, ids(s.rows).sort()])), { Chats: ["chat1"], Tasks: ["cap1", "done1"] });
  assert.ok(evaluate(view("tasks"), c).ids.includes("old"), "the old way: Tasks with an empty filter lists what is not from today");
});
