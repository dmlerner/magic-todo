// Hand order (drag and drop, Ctrl+arrows, "Move to…"): where a task can go, the API body for it,
// and the same placement the server makes (magictodo/ops.py place()), so the list can show the
// result before the server answers.
import { listValue } from "./lists";
import { siblingGroup } from "./selectors";
import type { Task } from "./types";

/** before/after: next to a sibling (its parent, and at the top level its list). into: the last
 *  subtask of a task. end: the end of a list's top level (`list` = list id; "inbox" = no list). */
export type Spot = { before: string } | { after: string } | { into: string } | { end: string };

/** The task and every subtask under it, at any depth. */
export function subtree(tasks: Task[], id: string): Set<string> {
  const out = new Set([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const t of tasks) if (t.parent && out.has(t.parent) && !out.has(t.id)) { out.add(t.id); grew = true; }
  }
  return out;
}

/** Can `id` go there? Not next to itself, nor under itself or its own subtasks. */
export function canPlace(tasks: Task[], id: string, spot: Spot): boolean {
  if ("end" in spot) return true;
  const anchor = "before" in spot ? spot.before : "after" in spot ? spot.after : spot.into;
  if (anchor === id) return false;
  const a = tasks.find((t) => t.id === anchor);
  if (!a) return false;
  const banned = subtree(tasks, id);
  if ("into" in spot) return !banned.has(anchor);
  return !a.parent || !banned.has(a.parent);
}

/** POST /api/tasks/{id}/move body. */
export function moveBody(spot: Spot): Record<string, unknown> {
  if ("before" in spot) return { before: spot.before };
  if ("after" in spot) return { after: spot.after };
  if ("into" in spot) return { parent: spot.into };
  return { last: true, parent: null, list: listValue(spot.end) };
}

/** What the server will change: {task id: fields}. Mirrors ops.move / ops.place. */
export function planPlace(tasks: Task[], id: string, spot: Spot): Record<string, Partial<Task>> {
  const t = tasks.find((x) => x.id === id);
  if (!t) return {};
  const out: Record<string, Partial<Task>> = {};
  const put = (tid: string, f: Partial<Task>) => { out[tid] = { ...out[tid], ...f }; };
  if ("into" in spot) {
    if (t.parent !== spot.into) put(id, { parent: spot.into, position: null });
    return out;
  }
  let parent: string | null, list: string | null, anchor: string | null = null;
  if ("end" in spot) { parent = null; list = listValue(spot.end); }
  else {
    anchor = "before" in spot ? spot.before : spot.after;
    const a = tasks.find((x) => x.id === anchor)!;
    parent = a.parent;
    list = a.parent === null ? a.list : t.list;
  }
  if (parent === null && (t.list || null) !== (list || null)) put(id, { list: list || null });
  if (t.parent !== parent) put(id, { parent, position: null });
  const group = siblingGroup(tasks, parent, list).filter((x) => x.id !== id);
  const i = anchor === null ? group.length : group.findIndex((x) => x.id === anchor) + ("after" in spot ? 1 : 0);
  const prev = i > 0 ? group[i - 1] : null, next = i < group.length ? group[i] : null;
  if (group.every((x) => x.position !== null)) {
    const lo = prev ? prev.position! : next ? next.position! - 2 : 0;
    const hi = next ? next.position! : lo + 2;
    const mid = (lo + hi) / 2;
    if (lo < mid && mid < hi && Math.abs(hi - lo) > 1e-6) { put(id, { position: mid }); return out; }
  }
  [...group.slice(0, i), t, ...group.slice(i)].forEach((x, n) => { if (x.position !== n + 1) put(x.id, { position: n + 1 }); });
  return out;
}

/** Apply a plan to a task list (for planning several moves in a row). */
export const applyPlan = (tasks: Task[], plan: Record<string, Partial<Task>>) =>
  tasks.map((t) => (plan[t.id] ? { ...t, ...plan[t.id] } : t));
