// Date helpers. Dates are local, as strings: YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS].
import type { Task } from "@/data/types";

const DAY = 86_400_000;
const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const WD_LONG = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function parse(s: string): Date {
  const [d, t = "00:00"] = s.split("T");
  const [y, m, day] = d.split("-").map(Number);
  const [hh, mm, ss = 0] = t.split(":").map(Number);
  return new Date(y, m - 1, day, hh, mm, ss);
}
export const dayOf = (s: string) => s.slice(0, 10);
export const hasTime = (s: string) => s.includes("T");
export function iso(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
export function isoTime(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${iso(d)}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
export function daysBetween(a: string, b: string): number {
  return Math.round((parse(dayOf(b)).getTime() - parse(dayOf(a)).getTime()) / DAY);
}
export function addDays(s: string, n: number): string {
  const d = parse(dayOf(s));
  d.setDate(d.getDate() + n);
  return iso(d);
}

export function clock(s: string): string {
  const d = parse(s);
  const h = d.getHours() % 12 || 12;
  const m = d.getMinutes();
  return `${h}${m ? ":" + String(m).padStart(2, "0") : ""} ${d.getHours() < 12 ? "AM" : "PM"}`;
}
export function clock24(s: string): string {
  const d = parse(s);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}
export function shortDate(s: string, now?: string): string {
  const d = parse(s);
  const sameYear = !now || parse(now).getFullYear() === d.getFullYear();
  return `${MON[d.getMonth()]} ${d.getDate()}${sameYear ? "" : ", " + d.getFullYear()}`;
}
export function weekday(s: string, long = false): string {
  return (long ? WD_LONG : WD)[parse(s).getDay()];
}
export function longDate(s: string): string {
  const d = parse(s);
  return `${WD_LONG[d.getDay()]}, ${MON[d.getMonth()]} ${d.getDate()}`;
}

/** "Thu", "Tomorrow", "Nov 21", "Today" relative to now. */
export function friendlyDay(s: string, now: string): string {
  const n = daysBetween(now, s);
  if (n === 0) return "Today";
  if (n === 1) return "Tomorrow";
  if (n === -1) return "Yesterday";
  if (n > 1 && n < 7) return weekday(s);
  return shortDate(s, now);
}

export type DueKind = "late" | "today" | "soon" | "later" | "none";
export type DueInfo = { kind: DueKind; days: number; label: string; short: string };

export function dueInfo(task: Pick<Task, "due">, now: string): DueInfo {
  if (!task.due) return { kind: "none", days: 0, label: "", short: "" };
  const days = daysBetween(now, task.due);
  const time = hasTime(task.due) ? " " + clock(task.due) : "";
  if (days < 0) {
    const late = -days;
    return {
      kind: "late", days,
      label: late === 1 ? "1 day late" : `${late} days late`,
      short: late === 1 ? "Yesterday" : `${late}d late`,
    };
  }
  if (days === 0) return { kind: "today", days, label: "Today" + time, short: time ? time.trim() : "Today" };
  if (days < 7) return { kind: "soon", days, label: friendlyDay(task.due, now) + time, short: friendlyDay(task.due, now) };
  return { kind: "later", days, label: shortDate(task.due, now) + time, short: shortDate(task.due, now) };
}

const UNIT: Record<string, [string, string]> = { d: ["day", "days"], w: ["week", "weeks"], m: ["month", "months"], y: ["year", "years"] };

export function repeatParts(every: string): { n: number; u: string } {
  const m = /^(\d+)\s*([dwmy])/.exec(every) ?? ["", "1", "w"];
  return { n: Number(m[1]), u: m[2] };
}
/** "every 3 weeks", "weekly", "every 3 months" */
export function repeatLabel(every: string): string {
  const { n, u } = repeatParts(every);
  if (n === 1) return { d: "daily", w: "weekly", m: "monthly", y: "yearly" }[u] ?? every;
  return `every ${n} ${UNIT[u][1]}`;
}
/** "3w", "1w", "3mo" */
export function repeatShort(every: string): string {
  const { n, u } = repeatParts(every);
  return `${n}${u === "m" ? "mo" : u}`;
}
/** `day` plus `times` intervals; months and years clamp to the month's last day (Jan 31 + 1m = Feb 28), as dates.add_interval does. */
export function addInterval(day: string, every: string, times = 1): string {
  const { n, u } = repeatParts(every);
  const d = parse(dayOf(day));
  if (u === "d") d.setDate(d.getDate() + n * times);
  if (u === "w") d.setDate(d.getDate() + 7 * n * times);
  if (u === "m" || u === "y") {
    const dom = d.getDate();
    d.setDate(1);
    d.setMonth(d.getMonth() + (u === "y" ? 12 : 1) * n * times);
    d.setDate(Math.min(dom, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()));
  }
  return iso(d);
}
export function intervalDays(every: string): number {
  const { n, u } = repeatParts(every);
  return n * ({ d: 1, w: 7, m: 30.4, y: 365 }[u] ?? 7);
}

/** When a repeating task would next be due if completed on `on`. */
export function nextDue(task: Task, on: string): string | null {
  if (!task.repeat) return null;
  if (task.repeat.from === "completion") return addInterval(on, task.repeat.every);
  let d = task.due ? dayOf(task.due) : dayOf(on);
  do d = addInterval(d, task.repeat.every);
  while (daysBetween(on, d) <= 0);
  return d;
}

/** "4m", "47m", "1h 12m" */
export function elapsed(from: string, to: string): string {
  const mins = Math.max(0, Math.floor((parse(to).getTime() - parse(from).getTime()) / 60000));
  if (mins < 1) return "<1m";
  if (mins < 60) return `${mins}m`;
  return `${Math.floor(mins / 60)}h ${mins % 60}m`;
}
/** Elapsed with seconds while it is short, for a live clock: "42s", "4m 05s", "47m", "1h 12m". */
export function elapsedLive(from: string, toMs: number): string {
  const s = Math.max(0, Math.floor((toMs - parse(from).getTime()) / 1000));
  if (s < 60) return `${s}s`;
  if (s < 600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  const mins = Math.floor(s / 60);
  return mins < 60 ? `${mins}m` : `${Math.floor(mins / 60)}h ${mins % 60}m`;
}
/** "just now", "6 min ago", "2 h ago", "yesterday 9:14 PM", "Nov 7" */
export function ago(s: string, now: string): string {
  const mins = Math.floor((parse(now).getTime() - parse(s).getTime()) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const d = daysBetween(s, now);
  if (d === 0) return `${Math.floor(mins / 60)} h ago`;
  if (d === 1) return `yesterday ${clock(s)}`;
  if (d < 7) return `${weekday(s)} ${clock(s)}`;
  return shortDate(s, now);
}

/** When something was said (todo v62d), short enough for under every message, telling stale from fresh at a
 *  glance: "just now", "2:14 PM, 6 min ago", "2:14 PM, 3 h ago", "yesterday 9:14 PM", "Mon 9:14 PM",
 *  "Nov 7, 9:14 PM". A day alone (a notes entry, "[2026-11-18 Claude]") reads "today", "yesterday", "Mon",
 *  "Nov 7". Takes a local time or an offset one ("…T15:40:31-08:00", a step's time). */
export function said(at: string, now: string): string {
  const s = at.slice(0, 19);
  if (!hasTime(s)) {
    const d = daysBetween(s, now);
    return d === 0 ? "today" : d === 1 ? "yesterday" : d > 1 && d < 7 ? weekday(s) : shortDate(s, now);
  }
  const mins = Math.floor((parse(now).getTime() - parse(s).getTime()) / 60000);
  if (mins < 1) return "just now";
  const d = daysBetween(s, now);
  if (d === 0) return `${clock(s)}, ${mins < 60 ? `${mins} min` : `${Math.floor(mins / 60)} h`} ago`;
  if (d >= 7 || d < 0) return `${shortDate(s, now)}, ${clock(s)}`;
  return ago(s, now);
}

/** The full when, for the stamp's tooltip and its tap: "Wednesday, Nov 18, 2026, 3:40:31 PM". */
export function saidFull(at: string): string {
  const s = at.slice(0, 19);
  const d = parse(s);
  const day = `${longDate(s)}, ${d.getFullYear()}`;
  if (!hasTime(s)) return day;
  const sec = String(d.getSeconds()).padStart(2, "0");
  return `${day}, ${d.getHours() % 12 || 12}:${String(d.getMinutes()).padStart(2, "0")}:${sec} ${d.getHours() < 12 ? "AM" : "PM"}`;
}

/** "Tomorrow", "Thu Nov 12", "Nov 30": a day relative to now, with the date when it helps. */
export function whenLabel(s: string, now: string): string {
  const f = friendlyDay(s, now);
  return f.length === 3 ? `${f} ${shortDate(s, now)}` : f;
}

/** "in 3 weeks", "in a month", "tomorrow" */
export function inInterval(every: string): string {
  const { n, u } = repeatParts(every);
  if (n === 1) return { d: "tomorrow", w: "in a week", m: "in a month", y: "in a year" }[u] ?? "";
  return `in ${n} ${UNIT[u][1]}`;
}
