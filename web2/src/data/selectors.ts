import { daysBetween, dayOf, parse } from "@/lib/dates";
import { bySaid } from "./chatsearch";
import { localTime } from "./map";
import type { ApiRun, DispatchSettings, Run, Task } from "./types";

export const NEEDS_ALEX = "needs-alex";

/** 0 for Important, 1 for normal, 2 for Someday (model.priority_rank). */
export const rank = (t: Task) => (t.priority === "high" ? 0 : t.priority === "low" ? 2 : 1);

/** Order among siblings, as the server's model.sort_key: hand order first (tasks with a position
 *  before those without), then priority (Important first, Someday last), then by due date, then the
 *  server's order (oldest first). */
export function siblingCmp(a: Task, b: Task): number {
  if ((a.position === null) !== (b.position === null)) return a.position === null ? 1 : -1;
  if (a.position !== null && b.position !== null && a.position !== b.position) return a.position - b.position;
  if (rank(a) !== rank(b)) return rank(a) - rank(b);
  if (!a.due !== !b.due) return a.due ? -1 : 1;
  if (a.due && b.due && a.due !== b.due) return a.due < b.due ? -1 : 1;
  return a.order - b.order;
}

export const children = (tasks: Task[], id: string) =>
  tasks.filter((t) => t.parent === id && !t.archived).sort(siblingCmp);

/** The tasks a position orders (model.sibling_group): a task's subtasks, or a list's top level. */
export function siblingGroup(tasks: Task[], parent: string | null, list: string | null): Task[] {
  return tasks.filter((t) => !t.archived && t.parent === parent && (parent !== null || (t.list || null) === (list || null))).sort(siblingCmp);
}

/** Is this group in hand order (drag and drop), rather than by due date? */
export const handOrdered = (group: Task[]) => group.some((t) => t.position !== null);

export function progress(tasks: Task[], id: string): { done: number; total: number } {
  const kids = children(tasks, id);
  return { done: kids.filter((k) => k.status === "done").length, total: kids.length };
}

export const isHidden = (t: Task, now: string) => !!t.hide_until && parse(t.hide_until) > parse(dayOf(now));

/** Open, not archived, not snoozed (or a repeating task resting until its next date), not hidden with Hide. */
export const isActive = (t: Task, now: string) => t.status === "open" && !t.archived && !isHidden(t, now) && !t.hidden;

/** Like the server's `todo list`: also out when a parent up the chain is done, hidden or archived. */
export function isShown(t: Task, byId: Map<string, Task>, now: string): boolean {
  for (let x: Task | undefined = t, n = 0; x && n < 50; x = x.parent ? byId.get(x.parent) : undefined, n++) {
    if (!isActive(x, now)) return false;
  }
  return true;
}

export const indexById = (tasks: Task[]) => new Map(tasks.map((t) => [t.id, t]));

export type TodayRow = { task: Task; context: string | null };
export type TodayGroups = { overdue: TodayRow[]; today: TodayRow[]; next: TodayRow[]; housekeeper: TodayRow[]; upkeep: TodayRow[];
  /** Open Important tasks of Alex's, due or not, in order (Today shows the first IMPORTANT_MAX). */
  important: TodayRow[];
  /** Alex's top-level tasks with no due date (not Important, not Someday), newest first: without it a
   *  fresh capture is nowhere on Today (todo t43d). Today shows the first UNDATED_MAX. */
  undated: TodayRow[] };
export const IMPORTANT_MAX = 5;
export const UNDATED_MAX = 5;

/** The housekeeper's list (the server's views.HOUSEKEEPER_LIST): her chores are not Alex's. */
export const HOUSEKEEPER = "housekeeper";
/** Household chores (todo k030; lib/query.ts CHORE): tagged `chore` itself, or under a task that is. */
export function isChore(t: Task, byId: Map<string, Task>): boolean {
  for (let x: Task | undefined = t, n = 0; x && n < 50; x = x.parent ? byId.get(x.parent) : undefined, n++) {
    if (x.tags.some((g) => g.toLowerCase() === "chore")) return true;
  }
  return false;
}

/** Chores are hidden unless Settings > Show chores is on (the server's `show_chores`, default off). */
export const hidesChores = (s: DispatchSettings | null): boolean => s?.settings.show_chores !== "on";
/** Subtasks show unless Settings > Show subtasks (or a list header's subtask button) is off (`show_subtasks`, todo 49fc). */
export const hidesSubtasks = (s: DispatchSettings | null): boolean => s?.settings.show_subtasks === "off";
/** Left out while subtasks are hidden: a task with a parent, unless it waits on Alex (lib/query.ts `matches`). */
export const isHiddenSubtask = (t: Task): boolean => !!t.parent && !t.tags.includes(NEEDS_ALEX);

/** Small recurring upkeep (coffee maker parts, smoke alarms, filters; the server's views.UPKEEP_TAG): out of the
 *  default lists, folded into one line on Today. */
export const UPKEEP = "upkeep";
/** Tagged `upkeep` itself, or under a task that is (views.is_upkeep). */
export function isUpkeep(t: Task, byId: Map<string, Task>): boolean {
  for (let x: Task | undefined = t, n = 0; x && n < 50; x = x.parent ? byId.get(x.parent) : undefined, n++) {
    if (x.tags.some((g) => g.toLowerCase() === UPKEEP)) return true;
  }
  return false;
}
/** In list `name` itself, or under a task that is (views.in_list). */
export function inList(t: Task, byId: Map<string, Task>, name: string): boolean {
  for (let x: Task | undefined = t, n = 0; x && n < 50; x = x.parent ? byId.get(x.parent) : undefined, n++) {
    if ((x.list ?? "").toLowerCase() === name) return true;
  }
  return false;
}

/** Overdue, Due today, Next up (the coming 7 days): Alex's own (the server's alexs_due rule).
 *  The housekeeper's overdue and due-today chores are kept apart in `housekeeper`, and upkeep's in `upkeep`. A dated subtask shows on its own (with its
 *  parent's title as context) unless an ancestor is already in the list. */
export function todayGroups(all: Task[], now: string, hideChores = false, hideSubtasks = false): TodayGroups {
  const byId = indexById(all);
  const tasks = all.filter((t) => !(hideChores && isChore(t, byId)) && !(hideSubtasks && isHiddenSubtask(t)));   // Settings > Show chores / Show subtasks off (todo k030, 49fc)
  const g: TodayGroups = { overdue: [], today: [], next: [], housekeeper: [], upkeep: [], important: [], undated: [] };
  const inWeek = (t: Task) => !!t.due && daysBetween(now, t.due) <= 7;
  // A repeating task resting until its next due date is coming up, so it counts for Next up.
  const resting = (t: Task) => !!t.repeat && !t.hidden && t.status === "open" && !t.archived && !!t.due && t.hide_until === dayOf(t.due) && daysBetween(now, t.due) > 0
    && (!t.parent || isShown(byId.get(t.parent)!, byId, now));
  const cand = new Set(tasks.filter((t) => !t.chat && t.due && inWeek(t) && (isShown(t, byId, now) || resting(t))).map((t) => t.id));
  for (const id of cand) {
    const t = byId.get(id)!;
    let covered = false;
    for (let p = t.parent ? byId.get(t.parent) : undefined; p; p = p.parent ? byId.get(p.parent) : undefined) {
      if (cand.has(p.id)) { covered = true; break; }
    }
    if (covered) continue;
    const parent = t.parent ? byId.get(t.parent) : undefined;
    const row = { task: t, context: parent ? parent.title : null };
    const d = daysBetween(now, t.due!);
    if (inList(t, byId, HOUSEKEEPER)) { if (d <= 0) g.housekeeper.push(row); }
    else if (isUpkeep(t, byId)) { if (d <= 0) g.upkeep.push(row); }
    else if (d < 0) g.overdue.push(row);
    else if (d === 0) g.today.push(row);
    else g.next.push(row);
  }
  const byDue = (a: TodayRow, b: TodayRow) => (a.task.due! < b.task.due! ? -1 : a.task.due! > b.task.due! ? 1 : rank(a.task) - rank(b.task) || a.task.order - b.task.order);
  // Important: open, shown (not hidden or archived), Alex's (not Claude's, not the housekeeper's).
  const claudes = (t: Task) => isClaudes(t, byId);
  for (const t of tasks) {
    if (t.chat || t.priority !== "high" || !isShown(t, byId, now) || claudes(t) || inList(t, byId, HOUSEKEEPER)) continue;
    const parent = t.parent ? byId.get(t.parent) : undefined;
    g.important.push({ task: t, context: parent ? parent.title : null });
  }
  for (const t of tasks) {
    if (t.chat || t.parent || t.due || t.priority === "high" || t.priority === "low" || !isShown(t, byId, now) || claudes(t) || inList(t, byId, HOUSEKEEPER) || isUpkeep(t, byId)) continue;
    g.undated.push({ task: t, context: null });
  }
  g.undated.sort((a, b) => (a.task.created < b.task.created ? 1 : a.task.created > b.task.created ? -1 : b.task.order - a.task.order));
  g.important.sort((a, b) => (!a.task.due !== !b.task.due ? (a.task.due ? -1 : 1) : (a.task.due ?? "") < (b.task.due ?? "") ? -1 : (a.task.due ?? "") > (b.task.due ?? "") ? 1 : a.task.order - b.task.order));
  g.overdue.sort(byDue);
  g.today.sort(byDue);
  g.next.sort(byDue);
  g.housekeeper.sort(byDue);
  g.upkeep.sort(byDue);
  return g;
}

/** How far back Today's "Just added" looks, and the Tasks screen's Recent view (todo n46f). */
export const JUST_ADDED_HOURS = 24;
export const RECENT_DAYS = 14;
export const JUST_ADDED_MAX = 5;

/** Top-level tasks Alex entered himself (they have a capture record: typed in the app, said to the
 *  watch or Assistant, added to Keep) since `sinceMs` before `now`, newest first. Done ones too:
 *  most are jobs for Claude, often finished minutes later. Not chats, not archived. */
export function recentlyAdded(tasks: Task[], now: string, sinceMs: number): Task[] {
  const cutoff = Date.parse(now) - sinceMs;
  return tasks
    .filter((t) => !t.parent && !t.chat && !t.archived && !!t.capture && Date.parse(t.created) >= cutoff)
    .sort((a, b) => b.created.localeCompare(a.created) || b.order - a.order);
}

/** Assigned to Claude, or under a task that is. */
export function isClaudes(t: Task, byId: Map<string, Task>): boolean {
  for (let x: Task | undefined = t, n = 0; x && n < 50; x = x.parent ? byId.get(x.parent) : undefined, n++) if (x.assignee === "claude") return true;
  return false;
}

// --- dependencies (blocked_by) ----------------------------------------------------------------

// One id index per tasks array: rows call these per render, and the array only changes on an update.
const indexCache = new WeakMap<Task[], Map<string, Task>>();
const index = (tasks: Task[]) => { let m = indexCache.get(tasks); if (!m) { m = indexById(tasks); indexCache.set(tasks, m); } return m; };

/** The tasks this one waits on that still count: they exist, are open and not archived. */
export function openBlockers(tasks: Task[], task: Task): Task[] {
  const byId = index(tasks);
  return (task.blocked_by ?? []).map((id) => byId.get(id)).filter((b): b is Task => !!b && b.status === "open" && !b.archived);
}

/** Why a task is blocked: the nearest task (itself or an ancestor) with open blockers, and those
 *  blockers. `via` is that task. Empty `blockers` = not blocked. */
export function blockedBy(tasks: Task[], task: Task): { via: Task; blockers: Task[] } {
  const byId = index(tasks);
  for (let x: Task | undefined = task, n = 0; x && n < 50; x = x.parent ? byId.get(x.parent) : undefined, n++) {
    const blockers = openBlockers(tasks, x);
    if (blockers.length) return { via: x, blockers };
  }
  return { via: task, blockers: [] };
}

/** Blocked: it, or any ancestor, has an open blocker. */
export const isBlocked = (tasks: Task[], task: Task) => blockedBy(tasks, task).blockers.length > 0;

/** Open, unarchived tasks that wait on this one. */
export const blocking = (tasks: Task[], task: Task): Task[] =>
  tasks.filter((t) => t.status === "open" && !t.archived && (t.blocked_by ?? []).includes(task.id)).sort((a, b) => a.order - b.order);

/** Flat-list order (the server's sort_key without hand order, which only means something among siblings). */
export const flatCmp = (a: Task, b: Task) => rank(a) - rank(b) || (!a.due !== !b.due ? (a.due ? -1 : 1) : (a.due ?? "") < (b.due ?? "") ? -1 : (a.due ?? "") > (b.due ?? "") ? 1 : 0) || a.order - b.order;

export const cap = (m: string) => m.charAt(0).toUpperCase() + m.slice(1);

/** The model a task's next run uses: its `model:` tag, else the dispatcher's default. */
export const modelTag = (t: Task) => t.tags.find((x) => x.startsWith("model:"))?.slice(6) ?? null;

const modelOf = (t: Task, run: ApiRun | null, fallback: string | null) => {
  const m = run?.model ?? modelTag(t) ?? fallback;
  return m ? cap(m) : "Default";
};

/** Hidden with Hide, or under a task that is (docs/design-panes.md 4.5). */
export function outOfSight(t: Task, byId: Map<string, Task>): boolean {
  for (let x: Task | undefined = t, n = 0; x && n < 50; x = x.parent ? byId.get(x.parent) : undefined, n++) if (x.hidden) return true;
  return false;
}

/** `outOfSight` against the whole list, with the cached index: rows call it per render (the Hidden pill, F13). */
export const hiddenIn = (tasks: Task[], t: Task): boolean => outOfSight(t, index(tasks));

/** The newest run record of each task (by start time; a task has one per cycle). */
export function latestRuns(runs: ApiRun[]): Map<string, ApiRun> {
  const out = new Map<string, ApiRun>();
  for (const r of runs) {
    const cur = out.get(r.task);
    if (!cur || (r.started ?? "") >= (cur.started ?? "")) out.set(r.task, r);
  }
  return out;
}

/** Claude jobs: every task that is, was or will be Claude's, with its latest run record.
 *  Running (the run or a reply is going) beats a queued reply, which beats waiting on Alex
 *  (`needs-alex`), then queued (assigned to Claude, open), then done. /api/settings' running
 *  list stands in when the runs API has nothing (an older server). */
export function deriveRuns(tasks: Task[], apiRuns: ApiRun[], settings: DispatchSettings | null, now?: string): Run[] {
  const latest = latestRuns(apiRuns);
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const running = new Map((settings?.running ?? []).map((r) => [r.task, r]));
  const out: Run[] = [];
  for (const t of tasks) {
    if (t.archived) continue;
    const r = latest.get(t.id) ?? null;
    const reply = r?.replies.find((x) => x.status === "running" && r.replying) ?? r?.replies.find((x) => x.status === "queued");
    let status: Run["status"] | null = null;
    if ((r && (r.status === "running" || r.status === "finishing")) || (!r && running.has(t.id))) status = "running";
    else if (reply) status = "queued";
    else if (t.status === "open" && t.tags.includes(NEEDS_ALEX)) status = "waiting";
    else if (t.chat && r && (r.status === "done" || r.status === "stopped")) status = r.status; // a chat stays open between turns
    else if (t.status === "open" && t.assignee === "claude") status = "queued";
    else if (t.status === "done" && (t.assignee === "claude" || t.assignee_result || r)) status = "done";
    else if (r && t.status === "open") status = r.status === "handed_back" ? "waiting" : r.status === "done" ? "done" : r.status === "stopped" ? "stopped" : "failed";
    if (!status) continue;
    const fallbackStart = running.get(t.id)?.started;
    out.push({
      id: r?.key ?? `task-${t.id}`, task: t.id, top: !t.parent, chat: !!t.chat, status, run: r,
      started: r?.started ?? (fallbackStart ? localTime(fallbackStart) : null),
      finished: status === "done" ? r?.finished ?? t.completed : r?.finished ?? null,
      model: modelOf(t, status === "queued" && !reply ? null : r, settings?.settings.model ?? null),
      cwd: r?.cwd ?? t.assignee_cwd ?? "", attempt: r?.attempts ?? 0, cost_usd: r?.cost_usd ?? null,
      session: r?.session_id ?? "", last: r?.last_step ?? null,
      question: status === "waiting" ? t.assignee_result ?? r?.result ?? undefined : undefined,
      reply: reply ?? undefined,
      retrying: status === "queued" && !reply && !!r && (r.status === "failed" || r.status === "interrupted"),
      starts: status === "queued" && !reply && now ? startsOn(t, byId, now) : undefined,
      ...(outOfSight(t, byId) && status !== "waiting" && status !== "failed" ? { hidden: true } : {}),   // hiding never swallows a question or a failure (F4)
    });
  }
  return out;
}

/** The day a queued job may start, when that is after today: the latest hide_until among the
 *  task and the tasks it is under (the dispatcher starts nothing hidden, or under something hidden:
 *  model.is_runnable). undefined when nothing holds it back by date. */
function startsOn(t: Task, byId: Map<string, Task>, now: string): string | undefined {
  let out: string | undefined;
  const seen = new Set<string>();
  for (let x: Task | undefined = t; x && !seen.has(x.id); x = x.parent ? byId.get(x.parent) : undefined) {
    seen.add(x.id);
    if (isHidden(x, now) && (!out || dayOf(x.hide_until!) > out)) out = dayOf(x.hide_until!);
  }
  return out;
}

/** queued: may start as soon as a slot is free. scheduled: held until a later day (hide_until),
 *  soonest first. */
export type ClaudeGroups = { running: Run[]; queued: Run[]; scheduled: Run[]; waiting: Run[]; finished: Run[]; unread: number };

/** A finished top-level job, or a chat's newest reply, Alex has not seen yet (a lime dot; opening it marks it
 *  read, TaskPage). Needs a run record: a task Claude completed with no run has nothing to mark. */
export const isUnread = (r: Run) => r.top && r.status !== "waiting" && !!r.run && !r.run.seen && !!r.run.finished && ["done", "failed", "stopped"].includes(r.status);

export function claudeGroups(runs: Run[]): ClaudeGroups {
  const g: ClaudeGroups = { running: [], queued: [], scheduled: [], waiting: [], finished: [], unread: 0 };
  for (const r of runs) {
    if (r.chat || r.hidden) continue; // chats have their own list (Chat screen); a hidden job leaves the Claude lists
    if (r.status === "running") g.running.push(r);
    else if (r.status === "queued") (r.starts ? g.scheduled : g.queued).push(r);
    else if (r.status === "waiting") g.waiting.push(r);
    else if (r.top) g.finished.push(r); // a subtask never gets a row in Finished
  }
  g.finished.sort((a, b) => Number(isUnread(b)) - Number(isUnread(a)) || (b.finished ?? "").localeCompare(a.finished ?? ""));
  g.scheduled.sort((a, b) => a.starts!.localeCompare(b.starts!));
  g.unread = g.finished.filter(isUnread).length;
  return g;
}

/** Open chats with Claude, the one Alex last spoke in first. */
export const openChats = (tasks: Task[]) => tasks.filter((t) => !!t.chat && !t.archived && !t.hidden).sort(bySaid);

export const runFor = (runs: Run[], task: string) => runs.find((r) => r.task === task);

export const sameDay = (a: string, b: string) => dayOf(a) === dayOf(b);

/** The tasks above `t`, root first, its parent last ([] for a top-level task). Stops at a missing
 *  or repeated id, so a broken chain never loops. */
export function ancestors(t: Task, get: (id: string) => Task | undefined): Task[] {
  const out: Task[] = [];
  const seen = new Set([t.id]);
  for (let p = t.parent ? get(t.parent) : undefined; p && !seen.has(p.id) && out.length < 50; p = p.parent ? get(p.parent) : undefined) {
    seen.add(p.id);
    out.unshift(p);
  }
  return out;
}
