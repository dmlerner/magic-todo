// The hand-written list rules the engine replaced (MTD-8rladv), frozen as they were in selectors.ts: Ready (readyRows)
// and Blocked (blockedGroups). The equivalence tests (engine.test.ts, viewqueries.test.ts) compare the view
// records against them on the same data. Not app code.
import { dayOf } from "../src/lib/dates.ts";
import { flatCmp, HOUSEKEEPER, inList, indexById, isActive, isBlocked, isClaudes, isHidden, isShown, isUpkeep, openBlockers } from "../src/data/selectors.ts";
import type { Task } from "../src/data/types.ts";

const index = (tasks: Task[]) => indexById(tasks);

export type PathRow = { task: Task; context: string | null };
const withContext = (tasks: Task[], t: Task): PathRow => {
  const parent = t.parent ? index(tasks).get(t.parent) : undefined;
  return { task: t, context: parent ? parent.title : null };
};

/** Ready: the actionable leaves. Alex's own (not Claude's), shown (active all the way up), not
 *  blocked, and with no active subtasks left to do first. */
export function readyRows(tasks: Task[], now: string): PathRow[] {
  const byId = index(tasks);
  const hasActiveKid = new Set<string>();
  for (const t of tasks) if (t.parent && isActive(t, now)) hasActiveKid.add(t.parent);
  return tasks
    .filter((t) => !t.chat && isShown(t, byId, now) && !isClaudes(t, byId) && !inList(t, byId, HOUSEKEEPER) && !isUpkeep(t, byId) && !hasActiveKid.has(t.id) && !isBlocked(tasks, t))
    .sort(flatCmp).map((t) => withContext(tasks, t));
}

export type BlockedGroups = { onTask: (PathRow & { waits: Task[] })[]; onDate: (PathRow & { until: string })[] };

/** Blocked: waiting on a task (its own open blockers), and waiting for a date (snoozed: hide_until
 *  is after today and no ancestor is hidden either, so the row is the one that was snoozed). */
export function blockedGroups(tasks: Task[], now: string): BlockedGroups {
  const byId = index(tasks);
  const onTask: BlockedGroups["onTask"] = [];
  const onDate: BlockedGroups["onDate"] = [];
  for (const t of tasks) {
    if (t.chat || t.status !== "open" || t.archived) continue;
    const hidden = isHidden(t, now);
    if (!hidden) {
      const waits = openBlockers(tasks, t);
      if (waits.length) onTask.push({ ...withContext(tasks, t), waits });
    } else {
      if (t.repeat && t.due && dayOf(t.hide_until!) <= dayOf(t.due)) continue;   // a chore resting until next due
      let ancestorHidden = false;
      for (let p = t.parent ? byId.get(t.parent) : undefined, n = 0; p && n < 50; p = p.parent ? byId.get(p.parent) : undefined, n++) if (isHidden(p, now)) { ancestorHidden = true; break; }
      if (!ancestorHidden) onDate.push({ ...withContext(tasks, t), until: dayOf(t.hide_until!) });
    }
  }
  onTask.sort((a, b) => flatCmp(a.task, b.task));
  onDate.sort((a, b) => a.until.localeCompare(b.until) || flatCmp(a.task, b.task));
  return { onTask, onDate };
}

