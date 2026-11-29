// How long tasks take: GET /api/timing (a prediction per open task), GET /api/tasks/{id}/timing
// (one task's detail) and the timer / took / estimate writes (magictodo timing API).
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { ApiError, enc, patch, post, request } from "@/data/api";
import { useStore } from "@/data/store";
import { localTime } from "@/data/map";
import { parse } from "@/lib/dates";

export type Pred = { active_s: number; low_s: number; high_s: number; how: "history" | "estimate" | "similar" | "typical" | "steps"; kind: "alex" | "claude" | "step"; n: number; basis: string };
export type Sample = { task: string; title: string; kind: string; how: string; active_s: number | null; wall_s: number | null; wait_s: number | null; done: string; estimate_min: number | null; cost_usd: number | null };
export type Progress = { active_s: number; wait_s: number; steps: number; steps_open: number; left_s: number | null };
export type TaskTiming = { task: string; estimate: number | null; started: string | null; history: Sample[]; prediction: Pred | null; progress: Progress | null };

/** 12s, 4m, 1h 20m, 3h, 2d. */
export function fmtDur(s: number): string {
  s = Math.max(0, Math.round(s));
  if (s < 60) return `${s}s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60), r = m % 60;
  if (h < 24) return r ? `${h}h ${r}m` : `${h}h`;
  const d = Math.round(m / 1440);
  return `${d}d`;
}
export const fmtMin = (min: number) => fmtDur(min * 60);

/** A running clock: "12:34", or "1:02:03" past an hour. `startedLocal` is a local wall-clock string. */
export function clockFrom(startedLocal: string, nowMs: number): string {
  const s = Math.max(0, Math.floor((nowMs - parse(startedLocal).getTime()) / 1000));
  const p = (n: number) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${p(Math.floor(s / 60) % 60)}:${p(s % 60)}` : `${Math.floor(s / 60)}:${p(s % 60)}`;
}

// --- the all-tasks map, shared by every row -------------------------------------------------

let estimates: Record<string, Pred> = {};
let etag: string | null = null;
let loadedFor: string | null = null;
let inflight = false;
let retryAt = 0;
const subs = new Set<() => void>();
const emit = () => subs.forEach((f) => f());

async function loadAll(version: string | null) {
  const key = version ?? "";
  if (inflight || loadedFor === key || Date.now() < retryAt) return;
  inflight = true;
  try {
    const r = await request<{ estimates: Record<string, Pred> }>("GET", "/timing", { etag });
    if (r.status !== 304 && r.data) { estimates = r.data.estimates ?? {}; etag = r.etag; emit(); }
    loadedFor = key;
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) { estimates = {}; emit(); retryAt = Date.now() + 120000; }
    else retryAt = Date.now() + 30000;
  } finally { inflight = false; }
}

/** Every open task's prediction (empty until the first answer, or on a server without the route).
 *  Reloads when the task list's version changes; any number of rows can call it. */
export function useTimingMap(): Record<string, Pred> {
  const { version } = useStore();
  useEffect(() => { void loadAll(version); }, [version]);
  return useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => estimates);
}

// --- one task ---------------------------------------------------------------------------------

/** GET /api/tasks/{id}/timing: when the page opens, when `deps` change, and every 30 s while `poll`.
 *  null while loading or when the server has no such route. */
export function useTaskTiming(id: string, deps: unknown[], poll: boolean): { data: TaskTiming | null; reload: () => void } {
  const [data, setData] = useState<TaskTiming | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    const load = () => request<TaskTiming>("GET", `/tasks/${enc(id)}/timing`).then((r) => {
      if (live && r.data) setData({ ...r.data, started: localTime(r.data.started) });
    }).catch((e) => { if (live && e instanceof ApiError && e.status === 404) setData(null); });
    setData((d) => (d && d.task === id ? d : null));
    // after the page has painted (4.4, item 8: the first paint makes no request)
    let t = 0;
    const raf = requestAnimationFrame(() => { t = window.setTimeout(() => { void load(); }, 0); });
    const h = poll ? setInterval(load, 30000) : undefined;
    return () => { live = false; cancelAnimationFrame(raf); clearTimeout(t); if (h) clearInterval(h); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, poll, n, ...deps]);
  return { data, reload: useCallback(() => setN((x) => x + 1), []) };
}

/** The writes. Each returns an error line or null; the list is refreshed after. */
export function useTimingActions() {
  const { refresh, notify } = useStore();
  const run = useCallback(async (f: () => Promise<unknown>): Promise<boolean> => {
    try { await f(); refresh(); return true; }
    catch (e) { notify({ title: "Couldn't save the time", detail: e instanceof Error ? e.message : undefined, tone: "error" }); return false; }
  }, [refresh, notify]);
  return {
    setEstimate: (id: string, min: number | null) => run(() => patch(`/tasks/${enc(id)}`, { estimate: min })),
    timer: (id: string, on: boolean) => run(() => post(`/tasks/${enc(id)}/timer`, { on })),
    took: (id: string, min: number) => run(() => post(`/tasks/${enc(id)}/took`, { took: min })),
  };
}
