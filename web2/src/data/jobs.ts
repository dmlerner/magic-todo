// The registered Claude jobs and their health (GET /api/jobs, magictodo/jobs_api.py).
import { useEffect, useState } from "react";
import { request } from "@/data/api";

export type JobRun = { key: string; status: string; cwd?: string | null; started: string | null; finished: string | null; summary: string | null; result: string | null; error: string | null; cost_usd: number | null; steps: number };
export type Job = {
  name: string; purpose: string; kind: "managed" | "external"; state: string; why: string; nothing_scheduled: boolean;
  triggers: { mail?: string; every?: string; at?: string }; expect_every: string | null; ends: string | null; next_due: string | null;
  last_run: string | null; last_outcome: string | null; last_summary: string | null; usage_week_usd: number; runs_week: number;
  may: string; recent: JobRun[];
};
export type Problem = { kind: "job" | "dependency" | "poller"; name: string; state: string; why: string };
export type Overview = {
  time: string; paused_all: boolean; pace?: import("./types").Pace; health_time: string | null; poller_stale: boolean; jobs: Job[]; problems: Problem[];
  deps: Record<string, { ok: boolean; detail: string; since: string }>;
  orphans: { name: string; detail?: string }[]; unregistered: { name: string; detail?: string }[];
};

const POLL_MS = 30000;
const REFRESH = "magictodo:jobs-refresh";

/** Ask every mounted `useJobs` to reload now (after Pause all, Retry and so on). */
export const refreshJobs = () => window.dispatchEvent(new Event(REFRESH));

/** The job buttons: each calls the server, then reloads the overview. Returns an error line, or null. */
export async function jobAction(path: string): Promise<string | null> {
  try {
    const r = await request<{ started?: boolean; detail?: string }>("POST", `/jobs/${path}`);
    refreshJobs();
    return r.data && r.data.started === false ? `Not started: ${r.data.detail ?? ""}` : null;
  } catch (e) {
    refreshJobs();
    return e instanceof Error ? e.message : "failed";
  }
}

/** The overview, refreshed every 30 s while the page is open (null until the first answer, or on an older server). */
export function useJobs(): Overview | null {
  const [data, setData] = useState<Overview | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => request<Overview>("GET", "/jobs").then((r) => { if (live && r.data) setData(r.data); }).catch(() => {});
    load();
    const id = setInterval(load, POLL_MS);
    window.addEventListener(REFRESH, load);
    return () => { live = false; clearInterval(id); window.removeEventListener(REFRESH, load); };
  }, []);
  return data;
}

/** Tone class per health state: red for what lights the Today strip, amber for what waits on someone. */
export const STATE_TONE: Record<string, string> = {
  failing: "bg-late/12 text-late", broken: "bg-late/12 text-late", tripped: "bg-late/12 text-late", stale: "bg-today/12 text-today",
  failed: "bg-today/12 text-today", blocked: "bg-today/12 text-today", "waiting on Alex": "bg-today/12 text-today",
  running: "bg-claude/12 text-claude", ok: "bg-accent/12 text-accent", paused: "bg-well text-fg-2", ended: "bg-well text-fg-3",
};
