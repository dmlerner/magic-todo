// Sorting a screen's list by a field, ascending or descending (todo 7y9a). The choice is in the address (below). "default" is the screen's own order (priority, due,
// hand order...). Rows without the field (no due date, never completed) go last either way, and
// ties keep the screen's own order. Claude usage is the task's runs plus its subtasks' (cost_usd,
// API-equivalent dollars, from GET /api/tasks). No React here (web2/tests run it under node);
// the hook is use-sort.ts.
import type { Task } from "@/data/types";
import { hashParams, writeParam } from "./address";

export type SortKey = "default" | "due" | "created" | "modified" | "completed" | "title" | "priority" | "cost";
export type Sort = { key: SortKey; desc: boolean };

export const SORT_LABEL: Record<SortKey, string> = {
  default: "Default order", due: "Due date", created: "Date created", modified: "Date modified",
  completed: "Date completed", title: "Title", priority: "Priority", cost: "Claude usage",
};
/** Which way a field starts when picked: dates of the past and usage newest/largest first. */
export const FIRST_DESC: Record<SortKey, boolean> = {
  default: false, due: false, created: true, modified: true, completed: true, title: false, priority: false, cost: true,
};
/** What the two directions mean, for the menu ("Oldest first"). */
export const DIRECTION_LABEL: Record<SortKey, [string, string]> = {
  default: ["", ""], due: ["Soonest first", "Latest first"], created: ["Oldest first", "Newest first"],
  modified: ["Oldest first", "Newest first"], completed: ["Oldest first", "Newest first"],
  title: ["A to Z", "Z to A"], priority: ["Important first", "Someday first"], cost: ["Least first", "Most first"],
};
export const SORT_KEYS = Object.keys(SORT_LABEL) as SortKey[];
export const DEFAULT_SORT: Sort = { key: "default", desc: false };
export const isDefault = (s: Sort) => s.key === "default";
/** A saved view's sort as the server keeps it (magictodo/savedviews.py): "" is the screen's own
 *  order, "due" a field ascending, "-created" descending (newest first). */
export const sortToString = (s: Sort) => (isDefault(s) ? "" : `${s.desc ? "-" : ""}${s.key}`);
export function sortFromString(v: string | null | undefined): Sort {
  const key = (v ?? "").replace(/^-/, "") as SortKey;
  if (!key || !SORT_KEYS.includes(key) || key === "default") return DEFAULT_SORT;
  return { key, desc: v!.startsWith("-") };
}

// --- the choice: in the address, over the view record's own sort ------------------------------------
// `#/ready?sort=-created`. With no `sort` in the address, the view record's (GET /api/views, set by
// setViewSorts from the store); `sort=default` is the screen's own order on purpose. Nothing is kept per
// device any more; the old `mtd.sort.*` values are carried into the views once (data/views.ts). The
// exception is a checklist inside a task ("subtasks"): not a view, so its choice stays on the device.

const PREFIX = "mtd.sort.";
const LOCAL = new Set(["subtasks"]);
/** The screens that are views, and the view each one reads its default from. */
export const SCREEN_VIEW: Record<string, string> = { today: "today", ready: "ready", blocked: "blocked", recent: "recent", claude: "claude", everything: "tasks" };
const mem = new Map<string, Sort>();
const viewSort = new Map<string, string>();   // view slug -> the record's sort
const parsed = new Map<string, Sort>();        // a stable object per sort string (useSyncExternalStore)
const listeners = new Set<() => void>();
let hooked = false;

const sortOf = (v: string): Sort => {
  let s = parsed.get(v);
  if (!s) { s = sortFromString(v); parsed.set(v, s); }
  return s;
};

function readLocal(screen: string): Sort {
  const hit = mem.get(screen);
  if (hit) return hit;
  let s = DEFAULT_SORT;
  try {
    const v = JSON.parse(globalThis.localStorage?.getItem(PREFIX + screen) ?? "null");
    if (v && SORT_KEYS.includes(v.key)) s = { key: v.key, desc: !!v.desc };
  } catch { /* no storage or bad JSON: default */ }
  mem.set(screen, s);
  return s;
}

/** The sort of a view record, as the store knows it (called when the views load or change). */
export function setViewSorts(views: { slug: string; sort: string }[]): void {
  viewSort.clear();
  for (const v of views) if (v.slug) viewSort.set(v.slug, v.sort);
  for (const l of listeners) l();
}

const onAddress = (screen: string) => !LOCAL.has(screen) && !!globalThis.location;
const recordSort = (screen: string) => viewSort.get(SCREEN_VIEW[screen] ?? "") ?? "";

/** The sort chosen for a screen: its address, else its view record's, else its own order; useSort (use-sort.ts) in components. */
export function readSort(screen: string): Sort {
  if (!onAddress(screen)) return readLocal(screen);
  const a = hashParams().get("sort");
  return sortOf(a === null ? recordSort(screen) : a);
}

export function setSort(screen: string, s: Sort): void {
  if (onAddress(screen)) {
    const v = sortToString(s);
    // back to the record's own sort needs no param; its own order against a record that sorts needs "default"
    writeParam("sort", v === recordSort(screen) ? null : v || "default");
  } else {
    mem.set(screen, s);
    try {
      if (isDefault(s)) globalThis.localStorage?.removeItem(PREFIX + screen);
      else globalThis.localStorage?.setItem(PREFIX + screen, JSON.stringify(s));
    } catch { /* private mode: memory only */ }
  }
  for (const l of listeners) l();
}

export const subscribeSort = (l: () => void) => {
  listeners.add(l);
  if (!hooked && globalThis.addEventListener) { hooked = true; globalThis.addEventListener("hashchange", () => { for (const x of listeners) x(); }); }
  return () => { listeners.delete(l); };
};

/** Picking a field: a new field starts in its natural direction; picking the current one flips it. */
export const pick = (cur: Sort, key: SortKey): Sort =>
  key === "default" ? DEFAULT_SORT : cur.key === key ? { key, desc: !cur.desc } : { key, desc: FIRST_DESC[key] };

// --- comparing ----------------------------------------------------------------------------------

const costCache = new WeakMap<Task[], Map<string, number>>();

/** {task id: its own runs' cost plus every subtask's}, computed once per task list. */
export function subtreeCost(tasks: Task[]): Map<string, number> {
  const hit = costCache.get(tasks);
  if (hit) return hit;
  const kids = new Map<string, Task[]>();
  for (const t of tasks) if (t.parent) kids.set(t.parent, [...(kids.get(t.parent) ?? []), t]);
  const out = new Map<string, number>();
  const total = (t: Task, depth: number): number => {
    const known = out.get(t.id);
    if (known !== undefined) return known;
    let n = t.cost_usd ?? 0;
    if (depth < 50) for (const k of kids.get(t.id) ?? []) n += total(k, depth + 1);
    out.set(t.id, n);
    return n;
  };
  for (const t of tasks) total(t, 0);
  costCache.set(tasks, out);
  return out;
}

const PRIO = (t: Task) => (t.priority === "high" ? 0 : t.priority === "low" ? 2 : 1);

/** The field's value, or null when the task has none (sorted last). */
function value(t: Task, key: SortKey, cost: Map<string, number> | null): string | number | null {
  switch (key) {
    case "due": return t.due;
    case "created": return t.created || null;
    case "modified": return t.modified || t.created || null;
    case "completed": return t.status === "done" ? t.completed : null;
    case "title": return t.title.toLocaleLowerCase();
    case "priority": return PRIO(t);
    case "cost": return cost?.get(t.id) ?? t.cost_usd ?? 0;
    default: return null;
  }
}

/** A comparator for the sort, falling back to `fallback` (the screen's own order) on ties.
 *  `tasks` is the whole task list (for subtasks' Claude usage). */
export function sortCmp(sort: Sort, tasks: Task[], fallback: (a: Task, b: Task) => number = (a, b) => a.order - b.order): (a: Task, b: Task) => number {
  if (isDefault(sort)) return fallback;
  const cost = sort.key === "cost" ? subtreeCost(tasks) : null;
  const dir = sort.desc ? -1 : 1;
  return (a, b) => {
    const va = value(a, sort.key, cost), vb = value(b, sort.key, cost);
    if (va === null || vb === null) return va === vb ? fallback(a, b) : va === null ? 1 : -1;
    if (va !== vb) {
      const c = typeof va === "number" && typeof vb === "number" ? va - vb : String(va).localeCompare(String(vb));
      if (c) return c * dir;
    }
    return fallback(a, b);
  };
}

/** Sort rows that carry a task ({task, context} and the like) in place of the screen's order;
 *  `default` keeps the array as it came. Returns a new array. */
export function sortRows<R>(rows: R[], get: (r: R) => Task, sort: Sort, tasks: Task[]): R[] {
  if (isDefault(sort)) return rows;
  const idx = new Map(rows.map((r, i) => [r, i]));
  const cmp = sortCmp(sort, tasks, () => 0);
  return [...rows].sort((a, b) => cmp(get(a), get(b)) || idx.get(a)! - idx.get(b)!);
}

/** "$0.42" for the Claude usage sort's row hint. */
export const usd = (n: number) => (n >= 10 ? `$${Math.round(n)}` : n >= 0.01 ? `$${n.toFixed(2)}` : n > 0 ? "<$0.01" : "$0");
