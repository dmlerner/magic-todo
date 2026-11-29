// The calendar's day rule (docs/design-calendar-filters.md section 3), the client half of magictodo/agenda.py.
// Both run tests/cases/agenda.json (web2/tests/agenda.test.ts, tests/test_agenda.py). Change one, change both.
// The case-file format and the result shape are documented at the top of magictodo/agenda.py.
// Open tasks are read from the live store, so the screen needs no round trip; completions (the event log) come
// from GET /api/agenda?done=1 and go in as `done` rows.
import { addDays, addInterval, daysBetween } from "../lib/dates.ts";
import { Ctx, matches, parse, select, type Term } from "../lib/query.ts";
import type { Task } from "./types";

export type Kind = "due" | "wake" | "projected" | "done";
export type AgendaItem = {
  id: string; title: string; kind: Kind; day: string; late_days: number; time: string | null;
  list: string | null; repeat: Task["repeat"]; context: string | null;
};
export type AgendaDay = { day: string; count: number; minutes: number | null; items: AgendaItem[]; claude: { start: number; finished: number } };
export type Agenda = { today: string; from: string; to: string; overdue: AgendaItem[]; days: AgendaDay[] };
export type DoneRow = { task: string; day: string; time: string | null };

export const MAX_DAYS = 400;
export const DEFAULT_SPAN = 6;
const STATUS_IS = ["open", "done", "any", "archived"];

const dueTime = (s: string | null | undefined) => (s && s.length > 10 ? s.slice(11, 16) : null);
const dueDay = (s: string | null | undefined) => (s ? s.slice(0, 10) : null);
const rank = (p: string | null | undefined) => (p === "high" ? 0 : p === "low" ? 2 : 1);
const cmp = (a: string | number | boolean, b: string | number | boolean) => (a < b ? -1 : a > b ? 1 : 0);

/** (day, kind, time) for an open task, or null when it is not on the calendar. A snooze past the due date moves the day. */
export function taskDay(t: Task): [string, Kind, string | null] | null {
  const due = dueDay(t.due), hide = dueDay(t.hide_until);
  if (due && (!hide || hide <= due)) return [due, "due", dueTime(t.due)];
  if (due) return [hide!, "due", dueTime(t.hide_until) ?? dueTime(t.due)];
  return null;
}

function wake(t: Task, today: string): [string, Kind, string | null] | null {
  const hide = dueDay(t.hide_until);
  return !t.due && hide && hide > today ? [hide, "wake", dueTime(t.hide_until)] : null;
}

export const PROJECT_MONTHS = 12;

/** Where a repeating task's later occurrences fall: the client half of recur.occurrences (best case, "if done on time").
 *  from=completion chains one interval at a time from the task's day (or today when overdue); from=due is the stored
 *  due plus 1, 2, 3 intervals, skipping any not after today. */
export function occurrences(t: Task, lo: string, hi: string, today: string, day?: string): string[] {
  const due = dueDay(t.due);
  if (!t.repeat || !due) return [];
  const limit = hi < addInterval(today, `${PROJECT_MONTHS}m`) ? hi : addInterval(today, `${PROJECT_MONTHS}m`);
  const out: string[] = [];
  if ((t.repeat.from ?? "completion") === "due") {
    for (let k = 1; ; k++) {
      const nxt = addInterval(due, t.repeat.every, k);
      if (nxt > limit) break;
      if (nxt > today && nxt >= lo) out.push(nxt);
    }
    return out;
  }
  let nxt = day ?? due;
  if (nxt < today) nxt = today;
  for (;;) {
    nxt = addInterval(nxt, t.repeat.every);
    if (nxt > limit) break;
    if (nxt >= lo) out.push(nxt);
  }
  return out;
}

export type BuildOpts = { q?: string | null; projected?: boolean; done?: DoneRow[] | null; files?: Set<string>; showDone?: boolean; fuzzy?: boolean; hideChores?: boolean; hideSubtasks?: boolean };

export function buildAgenda(tasks: Task[], today: string, frm?: string | null, to?: string | null, opts: BuildOpts = {}): Agenda {
  const from = frm || today;
  const end = to || addDays(from, DEFAULT_SPAN);
  if (end < from) throw new Error("--to is before --from");
  if (daysBetween(from, end) >= MAX_DAYS) throw new Error(`at most ${MAX_DAYS} days at a time`);
  const ctx = new Ctx(tasks, today, opts.files, { fuzzy: opts.fuzzy, hideChores: opts.hideChores, hideSubtasks: opts.hideSubtasks });
  const byId = ctx.byId;
  const terms: Term[] = parse(opts.q ?? "");
  const hasWho = terms.some((x) => x.key === "who");
  const chain = (t: Task) => ctx.chain(t);
  const isHk = (t: Task) => chain(t).some((x) => (x.list ?? "").toLowerCase() === "housekeeper");
  const isClaudes = (t: Task) => chain(t).some((x) => x.assignee === "claude");
  const topClaude = (t: Task) => t.assignee === "claude" && !(t.parent && byId.has(t.parent) && isClaudes(byId.get(t.parent)!));
  const contextOf = (t: Task) => {
    const p = t.parent ? byId.get(t.parent) : undefined;
    return p ? chain(p).slice(1).reverse().map((x) => x.title).join(" > ") : null;
  };
  const item = (t: Task, kind: Kind, day: string, time: string | null): AgendaItem => {
    const due = dueDay(t.due);
    const late = due && kind === "due" ? Math.max(0, daysBetween(due, day < today ? today : day)) : 0;
    return { id: t.id, title: t.title, kind, day, late_days: late, time, list: t.list, repeat: t.repeat, context: contextOf(t) };
  };
  const order = (it: AgendaItem, t: Task) => [it.time === null, it.time ?? "", rank(t.priority), it.title.toLowerCase(), it.id] as const;
  const cmpOrder = (a: readonly (string | number | boolean)[], b: readonly (string | number | boolean)[]) => {
    for (let i = 0; i < a.length; i++) { const c = cmp(a[i], b[i]); if (c) return c; }
    return 0;
  };

  const daysOf = new Map<string, [string, Kind, string | null]>();
  for (const id of select(terms, ctx)) {
    const t = byId.get(id)!;
    const d = taskDay(t) ?? wake(t, today);
    if (d) daysOf.set(id, d);
  }
  const itemsByDay = new Map<string, [AgendaItem, Task][]>();
  const overdue: [AgendaItem, Task][] = [];
  const claude = new Map<string, { start: number; finished: number }>();
  const claudeDay = (d: string) => { let c = claude.get(d); if (!c) claude.set(d, (c = { start: 0, finished: 0 })); return c; };
  const push = (d: string, p: [AgendaItem, Task]) => { const l = itemsByDay.get(d); if (l) l.push(p); else itemsByDay.set(d, [p]); };

  for (const [id, [d, kind, time]] of daysOf) {
    const t = byId.get(id)!;
    if (!hasWho && isClaudes(t)) {
      if (topClaude(t) && d >= today && from <= d && d <= end) claudeDay(d).start++;
      continue;
    }
    if (!hasWho && isHk(t)) continue;
    if (chain(t).slice(1).some((a) => daysOf.get(a.id)?.[0] === d)) continue; // an ancestor is on the same day: the subtask rides with it
    const it = item(t, kind, d, time);
    if (d < today) overdue.push([it, t]);
    else if (from <= d && d <= end) {
      push(d, [it, t]);
    }
    if (opts.projected && kind === "due" && t.repeat) for (const day of occurrences(t, from, end, today, d)) push(day, [item(t, "projected", day, dueTime(t.due)), t]);
  }

  if (opts.showDone !== false && opts.done?.length) {
    const statusTerms = terms.some((x) => x.key === "is" && x.values.some((v) => STATUS_IS.includes(v.toLowerCase())));
    const dterms = statusTerms ? terms : [...terms, ...parse("is:any")];
    const last = end < today ? end : today;
    for (const row of opts.done) {
      const t = byId.get(row.task);
      if (!(from <= row.day && row.day <= last) || !t || t.archived) continue;
      if (!matches(dterms, ctx, row.task)) continue;
      if (!hasWho && isClaudes(t)) { if (topClaude(t)) claudeDay(row.day).finished++; continue; }
      if (!hasWho && isHk(t)) continue;
      const it = item(t, "done", row.day, row.time ?? null);
      it.late_days = 0;
      push(row.day, [it, t]);
    }
  }

  overdue.sort((a, b) => cmp(a[0].day, b[0].day) || cmpOrder(order(...a), order(...b)));
  const days: AgendaDay[] = [];
  for (let d = from; d <= end; d = addDays(d, 1)) {
    const rows = [...(itemsByDay.get(d) ?? [])].sort((a, b) => cmp(a[0].kind === "done", b[0].kind === "done") || cmpOrder(order(...a), order(...b)));
    const ests = rows.map(([, t]) => t.estimate);
    days.push({
      day: d, count: rows.length,
      minutes: rows.length && ests.every((m) => m != null) ? ests.reduce<number>((s, m) => s + (m as number), 0) : null,
      items: rows.map(([it]) => it), claude: { ...(claude.get(d) ?? { start: 0, finished: 0 }) },
    });
  }
  return { today, from, to: end, overdue: from <= today && today <= end ? overdue.map(([it]) => it) : [], days };
}

