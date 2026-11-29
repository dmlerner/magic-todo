// The folder tree (todo 84aj): web2/src/data/foldertree.ts, and the `list:<folder>` subtree match it relies on
// (web2/src/lib/query.ts folderIn; magictodo/query.py folder_in, tests/test_query.py).
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { folderTree, listTree, pathToQuery, placeOf, rowsIn, type TreeNode } from "../src/data/foldertree.ts";
import { deriveLists, type FolderKey } from "../src/data/lists.ts";
import type { Task } from "../src/data/types.ts";
import { Ctx, select } from "../src/lib/query.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/query.json", import.meta.url)), "utf8"));
const LIFE = "/home/d/Insync/x/Google Drive/life";
const P: FolderKey[] = [
  { key: "life", path: LIFE },
  { key: "ledger", path: `${LIFE}/finance/ledger` },
  { key: "beancount", path: `${LIFE}/finance/ledger/beancount` },
  { key: "house_model_fire", path: `${LIFE}/finance/ledger/beancount/house_model_fire` },
  { key: "dense-face", path: `${LIFE}/devtools/wear/dense-face` },
  { key: "noisedose", path: `${LIFE}/devtools/wear/noisedose` },
  { key: "xray", path: `${LIFE}/health/medical-records/xray` },
  { key: "dental", path: `${LIFE}/health/medical-records/dental` },
  { key: "lowesreturn", path: `${LIFE}/house/errands/lowesreturn` },
  { key: "garden", path: `${LIFE}/house/garden` },
  { key: "elsewhere", path: "/home/d/code/elsewhere" },
];
const t = (id: string, o: Partial<Task> = {}): Task =>
  ({ ...cases.defaults, id, capture: null, order: 0, position: null, assignee: null, assignee_cwd: null, ...o }) as Task;
const at = (id: string, folder: string, o: Partial<Task> = {}) => t(id, { assignee: "claude", assignee_cwd: folder.startsWith("/") ? folder : `${LIFE}/${folder}`, ...o });

const TASKS = [
  t("c1", { list: "house" }), t("c2", { list: "house" }), t("cp", { list: "coffee" }), t("in"),
  at("l1", "house/lawn"), at("l2", "house/lawn/photos"), at("g1", "house/garden"),
  at("b1", "finance/ledger/beancount"), at("r1", "finance/ledger/beancount/house_model_fire/model"),
  at("d1", "devtools/wear/dense-face"), at("w1", "devtools/wear"),
  t("own", { list: "house_model_fire" }), // own list = a project's key, no folder
  at("e1", "/home/d/code/elsewhere"), at("x1", "/tmp/x"),
];
const CHATS = [at("s1", "health/medical-records/xray", { chat: { id: "s1" } as Task["chat"] }), at("legal", "personal/legal/estate", { chat: {} as Task["chat"] })];

const find = (ns: TreeNode[], id: string): TreeNode | undefined => {
  for (const n of ns) { if (n.id === id) return n; const c = find(n.children, id); if (c) return c; }
};
const tree = (all = false) => listTree({ tasks: TASKS, chats: CHATS, lists: deriveLists(TASKS, P), projects: P, tickets: { dental: 0, garden: 2 }, all });

test("placeOf: project folder, area/subfolder for loose folders, own list, outside life/", () => {
  assert.deepEqual(placeOf(TASKS.find((x) => x.id === "l2")!, P), { node: "house/lawn" });
  assert.deepEqual(placeOf(TASKS.find((x) => x.id === "r1")!, P), { node: "finance/ledger/beancount/house_model_fire" });
  assert.deepEqual(placeOf(TASKS.find((x) => x.id === "own")!, P), { node: "finance/ledger/beancount/house_model_fire" });
  assert.deepEqual(placeOf(TASKS.find((x) => x.id === "c1")!, P), { list: "house" });
  assert.deepEqual(placeOf(TASKS.find((x) => x.id === "e1")!, P), { node: "@elsewhere" });
  assert.equal(placeOf(TASKS.find((x) => x.id === "x1")!, P), null);
  assert.deepEqual(placeOf(at("z", "personal/notes/x"), P), { node: "personal" }); // a generic subfolder: the area
});

test("listTree: areas > subfolders > projects, counts rolled up, plain lists beside it, house merged", () => {
  const { plain, nodes } = tree();
  assert.deepEqual(plain.map((p) => [p.id, p.count]), [["inbox", 2], ["coffee", 1]]); // in + x1 (outside life/, no project)
  assert.deepEqual(nodes.map((n) => n.name), ["devtools", "elsewhere", "finance", "health", "house", "personal"]);
  const house = find(nodes, "house")!;
  assert.equal(house.list, "house");
  assert.deepEqual(house.own, { tasks: 2, chats: 0, tickets: 0 });
  assert.deepEqual(house.total, { tasks: 5, chats: 0, tickets: 2 });
  assert.equal(house.query, "list:house,life/house");
  assert.deepEqual(house.children.map((c) => c.name), ["garden", "lawn"]); // errands/lowesreturn holds nothing
  assert.equal(find(nodes, "house/lawn")!.own.tasks, 2);
  assert.equal(find(nodes, "house/garden")!.query, "list:garden");
  const fin = find(nodes, "finance")!;
  assert.equal(fin.total.tasks, 3);
  // ledger is a project: no fold; beancount has a project below it, so its query is its folder
  assert.equal(find(nodes, "finance/ledger")!.query, "list:life/finance/ledger");
  assert.equal(find(nodes, "finance/ledger/beancount")!.query, "list:life/finance/ledger/beancount");
  assert.equal(find(nodes, "finance/ledger/beancount/house_model_fire")!.own.tasks, 2);
  // devtools/wear holds a task of its own: it keeps its row; health/medical-records holds nothing but xray: folded
  assert.equal(find(nodes, "devtools/wear")!.own.tasks, 1);
  const health = find(nodes, "health")!;
  assert.deepEqual(health.children.map((c) => [c.id, c.name]), [["health/medical-records/xray", "medical-records/xray"]]);
  assert.equal(health.total.chats, 1);
  assert.equal(find(nodes, "personal/legal")!.own.chats, 1);
  assert.equal(find(nodes, "@elsewhere")!.query, "list:elsewhere");
  assert.deepEqual(pathToQuery(nodes, "list:life/finance/ledger/beancount"), ["finance", "finance/ledger", "finance/ledger/beancount"]);
});

test("listTree all: the empty projects show too, unfolded chains where a sibling appears", () => {
  const { nodes } = tree(true);
  assert.ok(find(nodes, "house/errands/lowesreturn"));
  assert.deepEqual(find(nodes, "health")!.children.map((c) => c.name), ["medical-records"]);
  assert.deepEqual(find(nodes, "health/medical-records")!.children.map((c) => c.name), ["dental", "xray"]);
});

test("a node's query shows exactly its subtree's tasks", () => {
  const ctx = new Ctx(TASKS, cases.today, undefined, { projects: P });
  const { nodes } = tree();
  const q = (id: string) => [...select(find(nodes, id)!.query, ctx)].sort();
  assert.deepEqual(q("house"), ["c1", "c2", "g1", "l1", "l2"]);
  assert.deepEqual(q("house/lawn"), ["l1", "l2"]);
  assert.deepEqual(q("finance"), ["b1", "own", "r1"]);
  assert.deepEqual(q("finance/ledger/beancount"), ["b1", "own", "r1"]);
  assert.deepEqual(q("finance/ledger/beancount/house_model_fire"), ["own", "r1"]);
  assert.deepEqual(q("devtools"), ["d1", "w1"]);
  assert.deepEqual(q("devtools/wear/dense-face"), ["d1"]);
  // the old suffix form still matches its folder, and now its subfolders
  assert.deepEqual([...select("list:lawn/photos", ctx)], ["l2"]);
  assert.deepEqual([...select("list:house/lawn", ctx)].sort(), ["l1", "l2"]);
  assert.deepEqual([...select("list:life", ctx)].sort(), ["l1", "l2", "w1"]); // life/'s own: the loose folders
});

test("folderTree: rows as the tree of their folders, in the rows' order, nested rows under their parent", () => {
  const rows = ["personal/magic-todo", "finance/ledger/beancount", "finance/ledger", "health/medical-records/xray", "finance/ledger/beancount/house_model_fire", "devtools/wear/dense-face", "devtools/wear/noisedose"];
  const ns = folderTree(rows, (r) => r);
  assert.deepEqual(ns.map((n) => n.name), ["personal", "finance", "health", "devtools"]);
  const fin = ns[1];
  assert.deepEqual(fin.children.map((c) => [c.name, c.row]), [["ledger", "finance/ledger"]]);
  assert.deepEqual(fin.children[0].children.map((c) => c.row), ["finance/ledger/beancount"]);
  assert.deepEqual(fin.children[0].children[0].children.map((c) => c.row), ["finance/ledger/beancount/house_model_fire"]);
  assert.deepEqual(ns[2].children.map((c) => c.name), ["medical-records/xray"]);
  assert.deepEqual(ns[3].children.map((c) => c.name), ["wear"]); // two rows below: no fold
  assert.deepEqual(rowsIn(ns[1]).sort(), ["finance/ledger", "finance/ledger/beancount", "finance/ledger/beancount/house_model_fire"]);
  assert.deepEqual(ns[0].children.map((c) => c.row), ["personal/magic-todo"]);
});
