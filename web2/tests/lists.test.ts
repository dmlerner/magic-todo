// UI 20 (docs/design-ground-up-ui.md 3.5): lists and projects as one. A task's list is derived: its own list, else
// its Claude folder's project, else the Inbox (web2/src/data/lists.ts; magictodo/query.py list_of is the same rule).
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { shipped } from "../src/data/builtins.ts";
import { chatProject, chatProjectOf, deriveLists, folderProjectLabel, listOfChain, movableLists, projectOf, shownListId, type FolderKey } from "../src/data/lists.ts";
import type { Task } from "../src/data/types.ts";
import { evaluate } from "../src/lib/engine.ts";
import { Ctx, select } from "../src/lib/query.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/query.json", import.meta.url)), "utf8"));
const LIFE = "/home/d/Insync/x/Google Drive/life";
const PROJECTS: FolderKey[] = [
  { key: "magic-todo", path: `${LIFE}/personal/magic-todo` },
  { key: "wear", path: `${LIFE}/devtools/wear` },
  { key: "noisedose", path: `${LIFE}/devtools/wear/noisedose` },
];
const t = (id: string, o: Partial<Task> = {}): Task =>
  ({ ...cases.defaults, id, capture: null, order: 0, position: null, assignee: null, assignee_cwd: null, ...o }) as Task;

test("projectOf: the deepest project at or above the folder, any path to life/; none outside", () => {
  assert.equal(projectOf(`${LIFE}/personal/magic-todo/`, PROJECTS), "magic-todo");
  assert.equal(projectOf(`${LIFE}/devtools/wear/noisedose/app`, PROJECTS), "noisedose");
  assert.equal(projectOf(`${LIFE}/devtools/wear/battery`, PROJECTS), "wear");
  assert.equal(projectOf("/home/d/gdrive/life/personal/magic-todo", PROJECTS), "magic-todo");
  assert.equal(projectOf("/tmp/scratch", PROJECTS), null);
  assert.equal(projectOf("/tmp/scratch", []), "scratch"); // projects not loaded: the folder's own name
  assert.equal(projectOf(null, PROJECTS), null);
});

const tasks = [
  t("a", { list: "house", assignee: "claude", assignee_cwd: `${LIFE}/personal/magic-todo` }),
  t("b", { title: "Widget polish", assignee: "claude", assignee_cwd: `${LIFE}/personal/magic-todo` }),
  t("c", { parent: "b" }),
  t("d", { assignee: "claude", assignee_cwd: "/tmp/x" }),
  t("e", { status: "done", assignee: "claude", assignee_cwd: `${LIFE}/devtools/wear/noisedose` }),
];

test("the derived list: own list wins, then the folder's project, then the Inbox; project: is list:", () => {
  const ctx = new Ctx(tasks, cases.today, undefined, { projects: PROJECTS });
  assert.deepEqual(tasks.map((x) => ctx.listOf(x)), ["house", "magic-todo", "magic-todo", null, "noisedose"]);
  assert.deepEqual([...select("list:magic-todo", ctx)].sort(), ["b", "c"]);
  assert.deepEqual([...select("project:magic-todo", ctx)].sort(), ["b", "c"]);
  assert.deepEqual([...select("list:inbox", ctx)], ["d"]);
  assert.deepEqual([...select("list:noisedose is:done", ctx)], ["e"]);
  assert.deepEqual([...select("project:personal/magic-todo", ctx)].sort(), ["a", "b", "c"]);
  assert.equal(listOfChain([tasks[1]], PROJECTS), "magic-todo");
  assert.equal(shownListId(tasks[3], PROJECTS), "inbox");
});

test("Lists hold the projects with tasks; Move… offers every project, with its folder", () => {
  const lists = deriveLists(tasks, PROJECTS);
  assert.deepEqual(lists.map((l) => l.id), ["inbox", "house", "magic-todo", "noisedose"]);
  assert.equal(lists.find((l) => l.id === "magic-todo")!.folder, `${LIFE}/personal/magic-todo`);
  assert.equal(lists.find((l) => l.id === "house")!.folder, null);
  const move = movableLists(lists, PROJECTS);
  assert.deepEqual(move.map((l) => l.id), ["inbox", "house", "magic-todo", "noisedose", "wear"]);
  assert.equal(move.at(-1)!.folder, `${LIFE}/devtools/wear`);
});

test("Tasks groups Claude's work under its list", () => {
  const ctx = new Ctx(tasks, cases.today, undefined, { projects: PROJECTS });
  const r = evaluate(shipped("tasks")!, ctx, { lists: deriveLists(tasks, PROJECTS) });
  const of = (name: string) => r.sections.find((s) => s.name === name)?.rows.map((x) => x.task.id) ?? [];
  assert.ok(of("Magic-todo").includes("b"), JSON.stringify(r.sections.map((s) => s.name)));
  assert.ok(!of("Inbox").includes("b"));
  assert.ok(of("Inbox").includes("d"));
});

test("chatProject: a chat's project for the Chats list (todo pne2)", () => {
  const chat = (o: Partial<Task>) => t("c", { assignee: "claude", chat: { about: null }, ...o });
  assert.equal(chatProject(chat({ assignee_cwd: `${LIFE}/devtools/wear/noisedose` }), PROJECTS), "Noisedose");
  assert.equal(chatProject(chat({ assignee_cwd: "/home/d/.local/share/magic-todo/work/ab12" }), PROJECTS), null); // scratch
  assert.equal(chatProject(chat({ assignee_cwd: null }), PROJECTS), null);              // routing still picking
  assert.equal(chatProject(chat({ assignee_cwd: `${LIFE}/personal/magic-todo` }), []), null); // projects not loaded
  const inc = chat({ assignee_cwd: "/home/d/.local/share/magic-todo/incognito/c",
    chat: { about: null, incognito: true, project: `${LIFE}/personal/magic-todo` } });
  assert.equal(chatProject(inc, PROJECTS), "Magic-todo");                                // the project it is about
});

// todo bj8h: life/ has a .pebble too, and its root path (no "/life/" in it) used to beat every deeper project.
const WITH_LIFE: FolderKey[] = [...PROJECTS, { key: "life", path: LIFE }];

test("projectOf: life/ itself is the shallowest project (todo bj8h)", () => {
  assert.equal(projectOf(`${LIFE}/personal/magic-todo`, WITH_LIFE), "magic-todo");          // exact match on a sub-project
  assert.equal(projectOf(`${LIFE}/devtools/wear/battery/app`, WITH_LIFE), "wear");          // under a sub-project
  assert.equal(projectOf(`${LIFE}/house/lawn`, WITH_LIFE), "life");                        // an area with no project
  assert.equal(projectOf(LIFE, WITH_LIFE), "life");
  assert.equal(projectOf(`${LIFE}/`, WITH_LIFE), "life");
  assert.equal(projectOf("/home/d/gdrive/life/house/lawn", WITH_LIFE), "life");              // the symlink path
  assert.equal(projectOf("/home/d/gdrive/life/personal/magic-todo", WITH_LIFE), "magic-todo");
  assert.equal(projectOf("/home/d/gdrive/life", WITH_LIFE), "life");
  assert.equal(projectOf("/home/d/.local/share/magic-todo/work/ab12", WITH_LIFE), null);   // scratch
  assert.equal(projectOf(`${LIFE}-old/x`, WITH_LIFE), null);                                // a sibling named life-old
  assert.equal(listOfChain([{ list: null, assignee_cwd: `${LIFE}/personal/magic-todo` }], WITH_LIFE), "magic-todo");
});

test("folderProjectLabel: a project's name, else area/subfolder under life/ (todo bj8h)", () => {
  assert.equal(folderProjectLabel(`${LIFE}/personal/magic-todo/web2`, WITH_LIFE), "Magic-todo");
  assert.equal(folderProjectLabel(`${LIFE}/house/lawn`, WITH_LIFE), "house/lawn");
  assert.equal(folderProjectLabel(`${LIFE}/house/lawn/2026`, WITH_LIFE), "house/lawn");
  assert.equal(folderProjectLabel(`${LIFE}/house`, WITH_LIFE), "house");
  assert.equal(folderProjectLabel(`${LIFE}/house/docs`, WITH_LIFE), "house");               // a generic subfolder
  assert.equal(folderProjectLabel(LIFE, WITH_LIFE), "Life");
  assert.equal(folderProjectLabel("/tmp/x", WITH_LIFE), null);
  assert.equal(folderProjectLabel(`${LIFE}/house/lawn`, PROJECTS), null);                   // no life project known
});

test("chatProjectOf: scratch chats get their billed project, marked a guess (todo bj8h)", () => {
  const chat = (o: Partial<Task>) => t("c1", { assignee: "claude", chat: { about: null }, ...o });
  const billed = { ab12: "personal/magic-todo", c1: "house/lawn", zz99: "shopping research" };
  assert.deepEqual(chatProjectOf(chat({ assignee_cwd: "/home/d/.local/share/magic-todo/work/ab12" }), WITH_LIFE, billed),
    { label: "Magic-todo", guess: true });
  assert.deepEqual(chatProjectOf(chat({ assignee_cwd: null }), WITH_LIFE, billed), { label: "house/lawn", guess: true }); // runs in work/<own id>
  assert.deepEqual(chatProjectOf(chat({ assignee_cwd: "/home/d/.local/share/magic-todo/work/zz99" }), WITH_LIFE, billed),
    { label: "shopping research", guess: true });                                               // a category
  assert.equal(chatProjectOf(chat({ assignee_cwd: "/home/d/.local/share/magic-todo/work/none" }), WITH_LIFE, billed), null);
  assert.deepEqual(chatProjectOf(chat({ assignee_cwd: `${LIFE}/personal/magic-todo` }), WITH_LIFE, billed),
    { label: "Magic-todo", guess: false });
  assert.deepEqual(chatProjectOf(chat({ assignee_cwd: `${LIFE}/house/lawn` }), WITH_LIFE, billed), { label: "house/lawn", guess: false });
  assert.equal(chatProject(chat({ assignee_cwd: `${LIFE}/devtools/wear/noisedose` }), WITH_LIFE), "Noisedose");
});
