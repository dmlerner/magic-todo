// The front of a project (MTD-r2d57p, docs/design-declutter.md section 5, docs/project-state.md): its State
// doc first, rendered in the one Markdown viewer; then a short "Right now" (the design's In flight: running
// and queued jobs, the Ask Alex tickets, live rather than as of the State's writing); the rest (when the State was written and from what, the longest chain, blocked tickets,
// the docs) one tap away behind Details. The project page (#/claude?q=project:<key>, ViewScreen) draws
// ProjectFront above its tickets and jobs; a project on the Projects screen opens on StateDoc.
// Data: GET /api/projects/{key}/state (projstate.view) and GET /api/projects/{key} (projects.one), on
// mount and every 60 s; "Rewrite" is POST /api/projects/{key}/state, then a poll every 5 s while it runs.
import { ChevronDown, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { get, post } from "@/data/api";
import { useStore } from "@/data/store";
import { isoTime, said } from "@/lib/dates";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { DocList, MarkdownViewer, useProjectBase } from "./MarkdownViewer";
import { openTicket } from "./Pebble";
import { PaneMenu } from "./PaneMenu";

export type Job = { task: string; title: string; running: boolean; spent_s: number; left_s: number | null; steps: number; steps_done: number; basis: string };
export type Eta = { low: string; mid: string; high: string; low_s: number; mid_s: number; high_s: number; work_s: number; paced_s: number; likely: string; text: string;
  // Half the work done (MTD-j1d1uh): "all" waits on the one ticket that sits for days. Null below 3 pieces.
  half?: { low_s: number; mid_s: number; high_s: number; likely: string; text: string } | null };
export type ProjectRow = {
  path: string; rel: string; worked: boolean; why: string; lanes: number;
  running: Job[]; queued: Job[]; tickets_left: number; ready: number;
  chain: { id: string; title: string }[];
  waiting: { id: string; title: string; ask: boolean; behind: boolean }[];
  last_active: string | null; closed_7d: number; per_day: number | null; eta: Eta | null; eta_if_worked: Eta | null;
};
export type ProjectState = {
  path: string; rel: string; body: string; updated_at: string | null; run: string | null; task: string | null;
  cost: number | null; pending: number; error: string | null; error_at: string | null; refreshing: boolean;
};

export const mins = (s: number) => (s < 90 ? `${Math.max(1, Math.round(s))}s` : s < 5400 ? `${Math.round(s / 60)}m` : `${Math.round(s / 360) / 10}h`);

export function jobLine(j: Job): string {
  const parts = [`${mins(j.spent_s)} in`];
  if (j.left_s != null) parts.push(`~${mins(j.left_s)} left`);
  if (j.steps) parts.push(`${j.steps_done}/${j.steps} steps`);
  return parts.join(", ");
}

export function etaText(p: ProjectRow): string {
  if (p.worked) return p.eta?.text ?? "Nothing left";
  return `Not worked: ${p.why}${p.eta_if_worked ? `, would take ${p.eta_if_worked.text}` : ""}`;
}

const link = "text-left text-fg-2 hover:text-fg hover:underline";
const label = "text-[12px] font-medium text-fg-3";
const nowIso = () => isoTime(new Date());

/** GET `path` on mount and every `every` ms (and on `bump`); null until the first answer, "failed" on an error. */
function usePoll<T>(path: string, every: number): [T | null | "failed", () => void] {
  const { conn } = useStore();
  const [data, setData] = useState<T | null | "failed">(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (conn === "offline" || conn === "login") return;
    let live = true;
    const load = () => get<T>(path).then((d) => { if (live) setData(d); }).catch(() => { if (live) setData((x) => (x && x !== "failed" ? x : "failed")); });
    void load();
    const t = setInterval(() => void load(), every);
    return () => { live = false; clearInterval(t); };
  }, [path, every, conn, tick]);
  return [data, useCallback(() => setTick((n) => n + 1), [])];
}

/** The project's State (GET /api/projects/{key}/state); `rewrite` queues a new one and polls until it is in. */
export function useProjectState(project: string) {
  const [busy, setBusy] = useState(false);
  const [state, reload] = usePoll<ProjectState>(`/projects/${encodeURIComponent(project)}/state`, busy ? 5_000 : 60_000);
  const s = state && state !== "failed" ? state : null;
  const started = useRef(0);
  useEffect(() => {   // a rewrite has finished once nothing is running or waiting; give up after 5 minutes
    if (busy && s && !s.refreshing && !s.pending && Date.now() - started.current > 6_000) setBusy(false);
    if (busy && Date.now() - started.current > 300_000) setBusy(false);
  }, [busy, s]);
  const rewrite = async () => {
    started.current = Date.now();
    setBusy(true);
    try { await post(`/projects/${encodeURIComponent(project)}/state`); } catch { setBusy(false); }
    reload();
  };
  return { state, s, busy: busy || !!s?.refreshing, rewrite };
}

/** The State doc in the Markdown viewer, with when it was written and a Rewrite button. */
export function StateDoc({ project, path, st }: { project: string; path: string; st: ReturnType<typeof useProjectState> }) {
  const base = useProjectBase(path, true);
  const { state, s, busy, rewrite } = st;
  const when = s?.updated_at ? said(s.updated_at, nowIso()) : null;
  return (
    <section data-testid="project-state" data-project={project} className="grid gap-1.5">
      <div className="flex items-center justify-between gap-3 px-1">
        <div className="flex min-w-0 items-baseline gap-2">
          <h2 className="text-[15px] font-semibold text-fg">State</h2>
          <span className="truncate text-[12.5px] text-fg-3" data-testid="project-state-when">
            {busy ? "Rewriting…" : when ? `written ${when}` : ""}
          </span>
        </div>
        <button type="button" onClick={() => void rewrite()} disabled={busy} data-testid="project-state-rewrite" aria-label="Rewrite the State"
          title="Rewrite the State now (one short Claude call)"
          className="ml-auto grid size-9 shrink-0 place-items-center rounded-full text-fg-3 hover:bg-white/[0.06] hover:text-fg disabled:opacity-50 pointer-coarse:size-11">
          <RefreshCw className={cn("size-4", busy && "animate-spin")} />
        </button>
        {/* Full screen, Pop out, Copy link for `state:<project>` (F12); no Hide: a State has nothing to hide from yet */}
        <PaneMenu refv={{ kind: "state", id: project }} />
      </div>
      <div className="rounded-xl bg-well px-4 py-3">
        {state === null ? <div className="h-24 animate-pulse" aria-busy="true" aria-label="Loading" />
          : state === "failed" ? <div className="text-[14px] text-fg-3">The State needs the server.</div>
          : s?.body ? <MarkdownViewer title={`${project}: State`} base={base}>{s.body}</MarkdownViewer>
          : <div className="text-[14px] text-fg-3" data-testid="project-state-empty">No State yet. Claude writes one after the next job's commits land here; Rewrite writes it now.</div>}
        {s?.error && <div className="mt-2 text-[12.5px] text-fg-3" data-testid="project-state-error">Last rewrite didn't finish{s.error_at ? ` (${said(s.error_at, nowIso())})` : ""}; Details has why.</div>}
      </div>
    </section>
  );
}

/** A fold, closed until tapped. */
export function DetailsFold({ children, testid = "project-details" }: { children: ReactNode; testid?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div data-testid={testid}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} data-testid={`${testid}-toggle`}
        className="inline-flex items-center gap-1 rounded-lg px-1 py-1 text-[13px] text-fg-3 hover:text-fg pointer-coarse:min-h-11">
        Details<ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
      </button>
      {open && <div className="mt-1 space-y-2 rounded-xl bg-well px-3 py-2 text-[13.5px] leading-5" data-testid={`${testid}-body`}>{children}</div>}
    </div>
  );
}

/** What sits behind Details: the backlog's lists, the docs, and where the State came from. */
export function ProjectDetails({ p, project, s }: { p: ProjectRow | null; project: string | null; s?: ProjectState | null }) {
  const ui = useUI();
  const blocked = p?.waiting ?? [];
  return (
    <>
      {p && <div><div className={label}>When it should be done</div><div className="text-fg-2">{etaText(p)}{p.eta?.half ? `; half done ${p.eta.half.text}` : ""}</div></div>}
      {p && p.chain.length > 0 && (
        <div><div className={label}>Longest chain</div>
          {p.chain.map((c) => <div key={c.id} className="text-fg-2"><span className="font-mono text-fg-3">{c.id}</span> {c.title}</div>)}</div>
      )}
      {p && p.queued.length > 0 && (
        <div><div className={label}>Queued</div>
          {p.queued.map((j) => <div key={j.task}><button type="button" onClick={() => ui.open(j.task)} className={link}>{j.title}</button></div>)}</div>
      )}
      {blocked.length > 0 && (
        <div><div className={label}>Blocked</div>
          {blocked.map((w) => <div key={w.id} className="text-fg-2"><span className="font-mono text-fg-3">{w.id}</span> {w.title}{w.ask ? ", question" : w.behind ? ", behind another" : ""}</div>)}</div>
      )}
      {s && (s.updated_at || s.error) && (
        <div data-testid="project-state-meta"><div className={label}>The State</div>
          <div className="text-fg-2">
            {s.updated_at && <>Written {said(s.updated_at, nowIso())}{s.cost != null ? `, $${s.cost.toFixed(2)}` : ""}</>}
            {s.task && <>{" "}from <button type="button" onClick={() => ui.open(s.task!)} className={link}>task {s.task}</button></>}
            {s.pending ? `; ${s.pending} job${s.pending === 1 ? "" : "s"} waiting to be folded in` : ""}
          </div>
          {s.error && <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-[12px] text-fg-3">{s.error}</pre>}
        </div>
      )}
      {project && <div data-testid="project-docs"><div className={label}>Docs</div><DocList project={project} /></div>}
    </>
  );
}

/** Running and queued jobs, and the Ask Alex tickets: a few short lines, each opening its item. */
export function InFlight({ p, project }: { p: ProjectRow | null; project: string }) {
  const ui = useUI();
  if (!p) return null;
  const asks = p.waiting.filter((w) => w.ask);
  const nothing = !p.running.length && !p.queued.length && !asks.length;
  return (
    <section data-testid="project-inflight" className="grid gap-1.5">
      <h2 className="px-1 text-[15px] font-semibold text-fg">Right now</h2>
      {nothing ? <div className="px-1 text-[13.5px] text-fg-3">Nothing running, queued or waiting on you.</div> : (
        <ul className="space-y-1 px-1 text-[13.5px] leading-5">
          {p.running.map((j) => (
            <li key={j.task} data-testid="inflight-running">
              <span className="mr-1.5 text-fg-3">Running</span>
              <button type="button" onClick={() => ui.open(j.task)} className={link}>{j.title}</button>
              <span className="ml-1.5 text-fg-3">{jobLine(j)}</span>
            </li>
          ))}
          {p.queued.length > 0 && (
            <li data-testid="inflight-queued">
              <span className="mr-1.5 text-fg-3">Queued</span>
              {p.queued.slice(0, 2).map((j, i) => (
                <span key={j.task}>{i > 0 && ", "}<button type="button" onClick={() => ui.open(j.task)} className={link}>{j.title}</button></span>
              ))}
              {p.queued.length > 2 && <span className="text-fg-3">, and {p.queued.length - 2} more</span>}
            </li>
          )}
          {asks.map((a) => (
            <li key={a.id} data-testid="inflight-ask">
              <span className="mr-1.5 text-fg-3">Asks you</span>
              <button type="button" onClick={() => openTicket(ui.route.screen, ui.route.params, `${project}:${a.id}`)} className={link}>{a.title.replace(/^Ask Alex:\s*/i, "")}</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** The top of the project page: State, Right now, Details. */
export function ProjectFront({ project, path }: { project: string; path: string }) {
  const st = useProjectState(project);
  const [one] = usePoll<{ project: ProjectRow }>(`/projects/${encodeURIComponent(project)}`, 60_000);
  const p = one && one !== "failed" ? one.project : null;
  return (
    <div className="grid gap-4" data-testid="project-front">
      <StateDoc project={project} path={path} st={st} />
      <InFlight p={p} project={project} />
      <DetailsFold><ProjectDetails p={p} project={project} s={st.s} /></DetailsFold>
    </div>
  );
}
