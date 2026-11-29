// One status per task and one "when" per row (docs/design-ground-up-ui.md 3.3 and 4.3). Pure: the Row draws it,
// tests/status.test.ts holds the table. The first matching rule wins.
import type { Run, Task } from "@/data/types";
import { ago, dueInfo, elapsed, friendlyDay, shortDate } from "@/lib/dates";

export type Status = "archived" | "needs" | "running" | "queued" | "failed" | "stopped" | "done" | "blocked" | "snoozed" | "open";
/** Shape says the state; tone says whose move it is (amber yours, violet Claude's, coral wrong, lime finished). */
export type Glyph = "box" | "spark" | "spark-ring" | "cross" | "square" | "check" | "circle" | "circle-bar" | "circle-dash";
export type Tone = "dim" | "today" | "claude" | "late" | "accent" | "plain";

export const STATUS: Record<Status, { label: string; glyph: Glyph; tone: Tone; filter: string; ticks: boolean }> = {
  archived: { label: "Archived", glyph: "box", tone: "dim", filter: "is:archived", ticks: false },
  needs: { label: "Needs you", glyph: "spark", tone: "today", filter: "needs:me", ticks: false },
  running: { label: "Running", glyph: "spark", tone: "claude", filter: "is:running", ticks: false },
  queued: { label: "Queued", glyph: "spark-ring", tone: "claude", filter: "is:queued", ticks: false },
  failed: { label: "Failed", glyph: "cross", tone: "late", filter: "is:failed", ticks: false },
  stopped: { label: "Stopped", glyph: "square", tone: "dim", filter: "is:stopped", ticks: false },
  done: { label: "Done", glyph: "check", tone: "accent", filter: "is:done", ticks: true },
  blocked: { label: "Blocked", glyph: "circle-bar", tone: "plain", filter: "is:blocked", ticks: true },
  snoozed: { label: "Snoozed", glyph: "circle-dash", tone: "plain", filter: "is:snoozed", ticks: true },
  open: { label: "Open", glyph: "circle", tone: "plain", filter: "is:open", ticks: true },
};

type RunLike = Pick<Run, "status" | "chat"> | null | undefined;

/** `blocked`: it or an ancestor has an open blocker. `snoozed`: its start day is in the future (a resting chore too). */
export function statusOf(task: Pick<Task, "archived" | "status">, run: RunLike, o: { blocked?: boolean; snoozed?: boolean } = {}): Status {
  if (task.archived) return "archived";
  if (run?.status === "waiting") return "needs";
  if (run?.status === "running") return "running";
  if (run?.status === "queued") return "queued";
  if (run?.status === "failed") return "failed";
  if (run?.status === "stopped" && !run.chat) return "stopped";
  if (task.status === "done") return "done";
  if (o.blocked) return "blocked";
  if (o.snoozed) return "snoozed";
  return "open";
}

export type When = { text: string; tone: "late" | "today" | "plain" | "claude" } | null;

/** The one right-aligned value: a due day (coral late, amber today), "back Mon", "starts Mon", the time running,
 *  or how long ago the last message came. `since`: the last message's time (needs you). `added`: show the age.
 *  `edited`: show when it last changed ("edited 35 min ago"), for the date-modified sort (todo 6rd5). */
export function whenOf(task: Pick<Task, "due" | "hide_until" | "repeat" | "created" | "completed"> & { modified?: string }, run: Pick<Run, "status" | "started" | "starts"> | null | undefined, status: Status,
  o: { now: string; showDue?: boolean; added?: boolean; edited?: boolean; since?: string | null }): When {
  const { now } = o;
  if (status === "running") return run?.started ? { text: elapsed(run.started, now), tone: "claude" } : null;
  if (status === "needs") return o.since ? { text: ago(o.since, now), tone: "today" } : null;
  if (status === "queued") {
    const day = run?.starts ?? task.hide_until;
    return day ? { text: `starts ${friendlyDay(day, now)}`, tone: "plain" } : null;
  }
  if (status === "snoozed" && task.hide_until) {
    const resting = !!task.repeat && !!task.due && task.hide_until === task.due.slice(0, 10);
    return { text: `back ${resting ? shortDate(task.due!, now) : friendlyDay(task.hide_until, now)}`, tone: "plain" };
  }
  if (o.added) return { text: ago(task.created, now), tone: "plain" };
  if (o.edited && (task.modified || task.created)) return { text: `edited ${ago(task.modified || task.created, now)}`, tone: "plain" };
  if (status === "done") return task.completed ? { text: ago(task.completed, now), tone: "plain" } : null;
  if (status === "open" || status === "blocked") {
    if (o.showDue === false) return null;
    const d = dueInfo(task, now);
    return d.kind === "none" ? null : { text: d.short, tone: d.kind === "late" ? "late" : d.kind === "today" ? "today" : "plain" };
  }
  return null;
}
