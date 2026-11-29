// Server JSON -> the UI's shapes. The server stamps times with a UTC offset
// ("2026-11-09T19:40:00-08:00"); the UI's date maths (lib/dates) works on local wall-clock
// strings, so every timestamp is converted to local "YYYY-MM-DDTHH:MM:SS" here, once.
import { isoTime } from "@/lib/dates";
import type { ApiRun, Capture, Completion, RunFile, RunReply, Step, Task } from "./types";

/** A server timestamp as a local wall-clock string. Dates and naive times pass through. */
export function localTime(s: string | null | undefined): string | null {
  if (!s) return null;
  if (!/[zZ]$|[+-]\d\d:?\d\d$/.test(s) || !s.includes("T")) return s;
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? s : isoTime(d);
}

export type ApiTask = Omit<Task, "order" | "archived"> & { archived: string | boolean | null; depth?: number; context?: string | null };

export function toTask(t: ApiTask, order: number): Task {
  const cap = t.capture as Capture | null;
  return {
    id: t.id,
    title: t.title ?? "",
    notes: t.notes ?? "",
    parent: t.parent ?? null,
    list: t.list ?? null,
    tags: t.tags ?? [],
    due: t.due ?? null,
    hide_until: t.hide_until ?? null,
    repeat: t.repeat ?? null,
    status: t.status === "done" ? "done" : "open",
    created: localTime(t.created) ?? "",
    completed: localTime(t.completed),
    archived: t.archived ? localTime(typeof t.archived === "string" ? t.archived : "") || "yes" : null,
    assignee: t.assignee === "claude" ? "claude" : null,
    assignee_cwd: t.assignee_cwd ?? null,
    assignee_result: t.assignee_result ?? null,
    capture: cap ? { ...cap, time: localTime(cap.time) ?? cap.time } : null,
    priority: t.priority === "high" || t.priority === "low" ? t.priority : null,
    position: typeof t.position === "number" ? t.position : null,
    chat: t.chat && typeof t.chat === "object" ? {
      about: t.chat.about ?? null, ...(t.chat.incognito ? { incognito: true } : {}), ...(t.chat.incognito && typeof t.chat.keep_min === "number" ? { keep_min: t.chat.keep_min } : {}),
      ...(Array.isArray(t.chat.files) && t.chat.files.length ? { files: t.chat.files } : {}), ...(t.chat.hold ? { hold: true } : {}),
      // a chat about a ticket is drawn in the ticket's pane, and a quoted passage above its first message (design-panes F10)
      ...(t.chat.ticket && typeof t.chat.ticket === "object" && typeof t.chat.ticket.id === "string" && typeof t.chat.ticket.project === "string"
        ? { ticket: { project: t.chat.ticket.project, id: t.chat.ticket.id, ...(typeof t.chat.ticket.title === "string" ? { title: t.chat.ticket.title } : {}) } } : {}),
      ...(typeof t.chat.quote === "string" && t.chat.quote ? { quote: t.chat.quote } : {}),
      // when Alex last spoke in it (todo sb03): the chat lists, and which chat a task's page opens, go by it
      ...(typeof t.chat.said === "string" && t.chat.said ? { said: localTime(t.chat.said)! } : {}),
    } : null,
    blocked_by: Array.isArray(t.blocked_by) ? t.blocked_by : [],
    artifacts: typeof t.artifacts === "number" ? t.artifacts : 0,
    modified: localTime(t.modified) ?? undefined,
    cost_usd: typeof t.cost_usd === "number" ? t.cost_usd : 0,
    estimate: typeof t.estimate === "number" ? t.estimate : null,
    started: localTime(t.started),
    ...(t.hidden ? { hidden: true } : {}),
    order,
  };
}

export type ApiCompletion = { completed_on: string; time: string; source: string; event: string };

export const toCompletion = (task: string, c: ApiCompletion): Completion =>
  ({ task, on: c.completed_on, time: localTime(c.time) ?? c.time, source: c.source, event: c.event });

// --- runs API ---------------------------------------------------------------------------------

export const toStep = (s: Step): Step => ({ ...s, time: localTime(s.time) ?? s.time, data: s.data ?? {} });

const toReply = (r: RunReply): RunReply => ({ ...r, time: localTime(r.time) ?? r.time, started: localTime(r.started), finished: localTime(r.finished) });
const toFile = (f: RunFile): RunFile => ({ ...f, modified: localTime(f.modified) ?? f.modified });

export function toRun(r: ApiRun): ApiRun {
  return {
    ...r,
    started: localTime(r.started),
    starts: (r.starts ?? []).map((x) => localTime(x) ?? x),
    finished: localTime(r.finished),
    seen: localTime(r.seen ?? null),
    last_step: r.last_step ? toStep(r.last_step) : null,
    replies: (r.replies ?? []).map(toReply),
    ...(r.files ? { files: r.files.map(toFile) } : {}),
  };
}
