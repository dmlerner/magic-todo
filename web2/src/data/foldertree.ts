// The folder tree (todo 84aj, docs/design-ground-up-ui.md 3.5 "The folder tree"): the sidebar's Lists, Browse's
// Lists and the Projects screen show the project folders and the folders Claude works in as the tree they are in
// life/: area (house, finance, devtools...) > subfolder > project, nested projects under their parent.
//
//   listTree({...})   the sidebar's tree: every node with its own and rolled-up counts (open tasks, open chats, open
//                     tickets) and the query that shows its tasks, its subtree's included; plus the plain lists
//                     (no folder) that stay beside it. Nothing is stored: it is drawn from the tasks and the project
//                     registry (GET /api/pebble), so a folder made later (a chat's topic folder, todo pq1p) shows up
//                     on its own.
//   folderTree(rows)  the same shape over any rows that have a life/-relative folder (the Projects screen's).
//
// Where things sit:
// - a task or chat in a project's folder (or below it, not in a deeper project) is that project's node;
// - one in a folder under life/ with no project of its own sits at the area/subfolder it is in ("house/lawn"),
//   as rows already label it (lists.folderProjectLabel), instead of piling up in the `life` list;
// - one whose own list is a project's key sits at that project; one with a plain list (no folder) sits in that
//   list, which stays a plain row above the tree, except a plain list named like an area (the `house` chores
//   list and life/house) merges into that area's node: its tasks are the area's own;
// - a project outside life/ is a top-level node of its own.
// A node shows only when its subtree has something (unless show-all), and a run of folders that hold nothing but
// one child folds into one row ("medical-records/xray"); areas always keep their own row.
//
// The query of a node (what clicking it opens): a project with no projects below it is `list:<key>` (as before);
// any other node is its folder, `list:life/<area>/<sub>`, which covers the subtree (lib/query.ts folderIn,
// magictodo/query.py folder_in); a merged area adds its plain list: `list:house,life/house`.
import { quoteValue } from "@/lib/filter";
import { GENERIC, INBOX, lifeRel, listName, listOfChain, type FolderKey } from "./lists";
import type { ListDef, Task } from "./types";

export type Counts = { tasks: number; chats: number; tickets: number };
const zero = (): Counts => ({ tasks: 0, chats: 0, tickets: 0 });
const any = (c: Counts) => c.tasks + c.chats + c.tickets > 0;

export type TreeNode = {
  /** The life/-relative folder ("house/lawn"; "" is life/ itself), or "@<key>" for a project outside life/. */
  id: string;
  /** As drawn: the folder's name, a folded chain joined with "/". */
  name: string;
  rel: string | null;
  /** The project's key (its list id) when the folder is a project. */
  key: string | null;
  /** A plain list merged in: one named like this area. */
  list: string | null;
  own: Counts;
  total: Counts;
  children: TreeNode[];
  /** What clicking it shows: its tasks and its subtree's (see the top of this file). */
  query: string;
  /** Some project lies below it (then its query is the folder, never the bare key). */
  deep: boolean;
};

/** A plain list beside the tree, with its open tasks. */
export type PlainList = ListDef & { count: number };

const node = (id: string, rel: string | null, name: string): TreeNode =>
  ({ id, name, rel, key: null, list: null, own: zero(), total: zero(), children: [], query: "", deep: false });

/** The node a folder under life/ with no project of its own sits at: its area/subfolder, as rows name it. */
function looseRel(rel: string): string {
  const parts = rel.split("/").filter(Boolean);
  if (!parts.length || /^[_.]/.test(parts[0])) return "";
  return parts.length >= 2 && !/^[_.]/.test(parts[1]) && !GENERIC.has(parts[1]) ? `${parts[0]}/${parts[1]}` : parts[0];
}

/** Where a top-level task or chat sits: `{ node }` a tree node's id, `{ list }` a plain list, or null (the Inbox). */
export function placeOf(t: Pick<Task, "list" | "assignee_cwd">, projects: FolderKey[]): { node: string } | { list: string } | null {
  const at = (p: FolderKey) => { const r = lifeRel(p.path); return r === null ? `@${p.key}` : r; };
  if (t.list) {
    const p = projects.find((x) => x.key.toLowerCase() === t.list!.toLowerCase());
    return p ? { node: at(p) } : { list: t.list };
  }
  const key = listOfChain([t], projects);
  if (!key || !t.assignee_cwd) return null;
  const p = projects.find((x) => x.key === key);
  if (!p) return { list: key };
  const pr = lifeRel(p.path);
  if (pr === null || pr !== "") return { node: at(p) };
  return { node: looseRel(lifeRel(t.assignee_cwd) ?? "") }; // life/ itself: the area/subfolder it is in
}

/** Make the node for `rel` and every folder above it. */
function ensure(byId: Map<string, TreeNode>, root: TreeNode, rel: string): TreeNode {
  let cur = root, path = "";
  for (const seg of rel.split("/").filter(Boolean)) {
    path = path ? `${path}/${seg}` : seg;
    let n = byId.get(path);
    if (!n) { n = node(path, path, seg); byId.set(path, n); cur.children.push(n); }
    cur = n;
  }
  return cur;
}

function rollUp(n: TreeNode): Counts {
  const t = { ...n.own };
  for (const c of n.children) { const s = rollUp(c); t.tasks += s.tasks; t.chats += s.chats; t.tickets += s.tickets; }
  n.total = t;
  return t;
}

function markDeep(n: TreeNode): boolean {
  let below = false;
  for (const c of n.children) if (markDeep(c) || c.key) below = true;
  n.deep = below;
  return below;
}

/** Drop what holds nothing (unless `all`), fold empty single-child runs below the areas, sort by name. */
function shape(nodes: TreeNode[], all: boolean, depth: number): TreeNode[] {
  const out: TreeNode[] = [];
  for (const n0 of nodes) {
    if (!all && !any(n0.total)) continue;
    let n = { ...n0, children: shape(n0.children, all, depth + 1) };
    while (depth > 0 && !n.key && !n.list && !any(n.own) && n.children.length === 1) {
      const c = n.children[0];
      n = { ...c, name: `${n.name}/${c.name}` };
    }
    out.push(n);
  }
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

function setQuery(n: TreeNode) {
  const folder = n.id.startsWith("@") ? null : n.rel ? `life/${n.rel}` : null;
  const vals = n.key && (!n.deep || !folder) ? [n.key] : folder ? [folder] : ["life"];
  if (n.list) vals.unshift(n.list);
  n.query = "list:" + vals.map(quoteValue).join(",");
  n.children.forEach(setQuery);
}

/** The sidebar's tree and the plain lists beside it. `tasks`: the open top-level tasks the counts are of; `chats`:
 *  the open chats; `tickets`: open tickets by project key; `all`: every project and folder, empty ones too. */
export function listTree({ tasks, chats = [], lists, projects, tickets, all = false }: {
  tasks: Pick<Task, "list" | "assignee_cwd">[]; chats?: Pick<Task, "list" | "assignee_cwd">[]; lists: ListDef[];
  projects: FolderKey[]; tickets?: Record<string, number>; all?: boolean;
}): { plain: PlainList[]; nodes: TreeNode[] } {
  const root = node("", "", "Life"), byId = new Map<string, TreeNode>([["", root]]);
  const outside: TreeNode[] = [];
  for (const p of projects) {
    const r = lifeRel(p.path);
    let n: TreeNode;
    if (r === null) { n = node(`@${p.key}`, null, p.key); byId.set(n.id, n); outside.push(n); }
    else n = ensure(byId, root, r);
    n.key = p.key;
    n.own.tickets += tickets?.[p.key] ?? 0;
  }
  const plain = new Map<string, number>(lists.filter((l) => !l.folder).map((l) => [l.id, 0]));
  const add = (t: Pick<Task, "list" | "assignee_cwd">, k: "tasks" | "chats") => {
    const at = placeOf(t, projects);
    if (at && "node" in at) { (byId.get(at.node) ?? ensure(byId, root, at.node)).own[k] += 1; return; }
    if (k === "chats") return; // chats are in no plain list
    const id = at ? at.list : INBOX;
    plain.set(id, (plain.get(id) ?? 0) + 1);
  };
  tasks.forEach((t) => add(t, "tasks"));
  chats.forEach((t) => add(t, "chats"));
  // a plain list named like an area merges into it
  const shown: PlainList[] = [];
  for (const [id, count] of plain) {
    const area = id !== INBOX ? root.children.find((c) => c.name.toLowerCase() === id.toLowerCase()) : undefined;
    if (area && !area.key) { area.list = id; area.own.tasks += count; continue; }
    shown.push({ id, name: listName(id), folder: null, count });
  }
  const order = lists.map((l) => l.id);
  shown.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id));
  // life/ itself only shows when something sits right in it
  const top = [...root.children, ...outside];
  if (any(root.own)) top.unshift({ ...root, children: [] }); // keeps the `life` key: tickets-only opens its tickets
  for (const n of top) { rollUp(n); markDeep(n); }
  const nodes = shape(top, all, 0);
  nodes.forEach(setQuery);
  return { plain: shown, nodes };
}

/** The ids of the nodes above the one whose query is `q` (to open them), and its own id; null when none is. */
export function pathToQuery(nodes: TreeNode[], q: string): string[] | null {
  const want = q.trim();
  for (const n of nodes) {
    if (n.query === want) return [n.id];
    const below = pathToQuery(n.children, want);
    if (below) return [n.id, ...below];
  }
  return null;
}

// --- any rows with a folder (the Projects screen) ---------------------------------------------------------------

export type FolderNode<T> = { id: string; name: string; rel: string; row: T | null; children: FolderNode<T>[] };

/** Rows with a life/-relative folder as their tree (area > subfolder > row; a row under another row's folder is its
 *  child). Empty single-child folder runs below the areas fold into one ("medical-records/xray"). Siblings keep the
 *  order the rows came in (the screen's sort): a folder ranks where its first row came. */
export function folderTree<T>(rows: T[], relOf: (r: T) => string): FolderNode<T>[] {
  const root: FolderNode<T> = { id: "", name: "", rel: "", row: null, children: [] };
  const byId = new Map<string, FolderNode<T>>([["", root]]);
  const rank = new Map<FolderNode<T>, number>();
  rows.forEach((r, i) => {
    let cur = root, path = "";
    const rel = relOf(r);
    for (const seg of /^[/~]/.test(rel) ? [rel] : rel.split("/").filter(Boolean)) { // a folder outside life/: one node
      path = path ? `${path}/${seg}` : seg;
      let n = byId.get(path);
      if (!n) { n = { id: path, name: seg, rel: path, row: null, children: [] }; byId.set(path, n); cur.children.push(n); }
      if (!rank.has(n)) rank.set(n, i);
      cur = n;
    }
    cur.row = r;
  });
  const fold = (ns: FolderNode<T>[], depth: number): FolderNode<T>[] => ns
    .map((n0) => {
      let n = { ...n0, children: fold(n0.children, depth + 1) };
      while (depth > 0 && !n.row && n.children.length === 1) { const c = n.children[0]; n = { ...c, name: `${n.name}/${c.name}` }; }
      return n;
    });
  const sortBy = (ns: FolderNode<T>[]) => { ns.sort((a, b) => (rank.get(byId.get(a.id)!) ?? 0) - (rank.get(byId.get(b.id)!) ?? 0)); ns.forEach((n) => sortBy(n.children)); return ns; };
  return sortBy(fold(root.children, 0));
}

/** Every row in a node and below it. */
export function rowsIn<T>(n: FolderNode<T>): T[] {
  return [...(n.row ? [n.row] : []), ...n.children.flatMap(rowsIn)];
}
