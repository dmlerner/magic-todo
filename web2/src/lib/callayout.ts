// The engine's calendar layouts (docs/design-ground-up-ui.md 4.1): the Calendar record (group: day) drawn as a
// `week` or a `month`. A layout is the record's items placed on days: the day rule (data/agenda.ts: projected repeats,
// past completions from the event log, the Overdue tray, Claude's one line a day) is the engine's `day` group seen
// over a range, so it is read here and nowhere else. Calendar*.tsx draw a CalLayout and never import agenda.ts.
// Pure: no React, so node tests run it (web2/tests/callayout.test.ts).
import { buildAgenda, type Agenda, type AgendaDay, type AgendaItem, type DoneRow } from "@/data/agenda";
import type { Task } from "@/data/types";
import { Ctx, parse as parseQ, select } from "./query";
import { addDays, iso, parse } from "./dates";

export type CalLayout = Agenda;
export type CalDay = AgendaDay;
export type CalItem = AgendaItem;
export type CalDone = DoneRow;
export type CalKind = "week" | "month";

/** The Monday on or before `day`. */
export const weekStart = (day: string) => addDays(day, -((parse(day).getDay() + 6) % 7));
/** The first of `day`'s month. */
export const monthStart = (day: string) => `${day.slice(0, 7)}-01`;
/** The first of the month `n` months from `day`'s. */
export function addMonths(day: string, n: number): string {
  const d = parse(monthStart(day));
  d.setMonth(d.getMonth() + n);
  return iso(d);
}
/** The grid's first and last day: whole Monday-to-Sunday weeks around the month of `day`. */
export function monthRange(day: string): { from: string; to: string } {
  const first = monthStart(day);
  const last = addDays(addMonths(day, 1), -1);
  return { from: weekStart(first), to: addDays(weekStart(last), 6) };
}
export const monthLabel = (day: string) => parse(day).toLocaleString("en-US", { month: "long", year: "numeric" });

/** The days a layout covers: a week starts at the anchor (`back` days of past before it, `more` weeks after); a month is whole weeks. */
export function layoutRange(kind: CalKind, anchor: string, more = 0, back = 0): { from: string; to: string } {
  return kind === "month" ? monthRange(anchor) : { from: addDays(anchor, -back), to: addDays(anchor, 6 + 7 * more) };
}

export type LayoutOpts = { q?: string; done?: CalDone[] | null; files?: Set<string>; more?: number; back?: number; hideChores?: boolean; hideSubtasks?: boolean };

/** Draw the record as `kind` around `anchor`: its days, the overdue tray, projected repeats, past completions. */
export function calendarLayout(kind: CalKind, tasks: Task[], today: string, anchor: string, opts: LayoutOpts = {}): CalLayout {
  const { from, to } = layoutRange(kind, anchor, opts.more, opts.back);
  return buildAgenda(tasks, today, from, to, { q: opts.q, projected: true, done: opts.done ?? null, files: opts.files, fuzzy: true, hideChores: opts.hideChores, hideSubtasks: opts.hideSubtasks });
}

/** Completions from the event log (GET /api/agenda?done=1) as the layout wants them. */
export function doneRows(a: CalLayout): { rows: CalDone[]; finished: Map<string, number> } {
  return {
    rows: a.days.flatMap((d) => d.items.filter((i) => i.kind === "done").map((i) => ({ task: i.id, day: i.day, time: i.time }))),
    finished: new Map(a.days.map((d) => [d.day, d.claude.finished])),
  };
}

/** Claude's finished jobs are counts only (they come from the server); lay them over the days. */
export function withFinished(a: CalLayout, finished: Map<string, number>): CalLayout {
  for (const d of a.days) if (finished.has(d.day)) d.claude.finished = finished.get(d.day)!;
  return a;
}

/** Tasks with no date at all: top level, Alex's own (not Claude's, not the housekeeper's, not chats), matching the filter. The wide week's No date tray. */
export function undated(tasks: Task[], today: string, q: string, hideChores = false, hideSubtasks = false): Task[] {
  const ok = new Set(select(parseQ(q), new Ctx(tasks, today, undefined, { fuzzy: true, hideChores, hideSubtasks })));
  return tasks.filter((t) => ok.has(t.id) && t.status === "open" && !t.archived && !t.parent && !t.due && !t.hide_until && !t.chat && t.assignee !== "claude" && (t.list ?? "").toLowerCase() !== "housekeeper");
}
