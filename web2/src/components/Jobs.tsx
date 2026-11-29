import { useEffect, useMemo, useRef, useState } from "react";
import { useTabTitle } from "@/lib/use-tab-title";
import { ITEM } from "@/lib/tabtitle";
import { ChevronDown, Workflow } from "lucide-react";
import { request } from "@/data/api";
import { jobAction, STATE_TONE, useJobs, type Job, type JobRun } from "@/data/jobs";
import { toStep } from "@/data/map";
import type { Artifact, Step } from "@/data/types";
import { ActivityFeed, ArtifactList } from "@/components/Activity";
import { PaneMenu } from "@/components/PaneMenu";
import { DetailBar, Frame, isPage, useOpenAt } from "@/components/Frame";
import { ReplyBox } from "@/components/ReplyBox";
import { OlderSays, ResultCard } from "@/components/Thread";
import { ItemRow, RowGroup, SectionHeader } from "@/components/Row";
import { openTicket } from "@/components/Pebble";
import { selectItems, type Item } from "@/lib/items";
import { ago } from "@/lib/dates";
import { go, PANE_PARAM } from "@/lib/router";
import { cn } from "@/lib/utils";
import { RUN_PARAM } from "@/lib/pane";
import { useStore } from "@/data/store";
import { useUI } from "@/ui-state";

const chip = (_state: string) => cn("inline-flex shrink-0 items-center rounded-full bg-well px-2 py-0.5 text-[11.5px] font-semibold text-fg-2");

/** A job's `--at` calendars, short: "price=*-*-* *:41:00; sweep=*-*-* 09:23:00" -> "price :41, sweep 09:23". */
export function atLabel(at: string): string {
  return at.split(";").map((e) => e.trim()).filter(Boolean).map((e) => {
    const m = e.match(/^([\w-]+)=(.*)$/);
    const cal = (m ? m[2] : e).replace(/^\*-\*-\* /, "").replace(/ \*-\*-\* /, " ").replace(/(\S*:\S*):00$/, "$1").replace(/^\*:/, ":");
    return m ? `${m[1]} ${cal}` : cal;
  }).join(", ");
}

function schedule(j: Job): string {
  const t = j.triggers;
  const bits = [t.every && `every ${t.every}`, t.at && `at ${atLabel(t.at)}`, t.mail && "on mail", j.next_due && `follow-up ${j.next_due.slice(0, 10)}`].filter(Boolean);
  return bits.length ? bits.join(", ") : j.kind === "external" ? "started by its own caller" : "no schedule";
}

const btn = "rounded-lg border border-line bg-well px-3 py-1.5 text-[13px] font-medium text-fg hover:border-line-2 disabled:opacity-50";
const RETRY_STATES = ["failing", "failed", "blocked", "stale", "broken"];

// --- a job in the detail frame (UI 17b, MTD-7i2hc4; design 4.4 and 4.8) ------------------------------------

/** A job's place in `?pt=`: "job:<name>" (a Pebble ticket's is "<project key>:<id>"; no project is called "job"). */
export const JOB_PANE = "job:";
export const jobPane = (name: string) => `${JOB_PANE}${name}`;
export const isJobPane = (v: string | null | undefined): v is string => !!v && v.startsWith(JOB_PANE);

/** The verbs of a job (its header): Pause / Resume; Run now on a managed job ("Retry" when it last failed;
 *  an external job is run by its own timer); Edit, which puts the cursor in the composer. */
function JobVerbs({ job, onEdit }: { job: Job; onEdit: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const go = async (path: string) => { setBusy(true); setErr(await jobAction(`${encodeURIComponent(job.name)}/${path}`)); setBusy(false); };
  const off = job.state === "paused" || job.state === "tripped";
  return (
    <div className="-mt-3 flex flex-wrap items-center gap-2" data-testid="job-buttons">
      <button type="button" className={btn} disabled={busy} data-testid="job-pause" onClick={() => go(off ? "resume" : "pause")}>{off ? "Resume" : "Pause"}</button>
      {job.kind === "managed" && <button type="button" className={btn} disabled={busy} data-testid="job-run" onClick={() => go("retry")}>{RETRY_STATES.includes(job.state) ? "Retry" : "Run now"}</button>}
      <button type="button" className={btn} data-testid="job-edit" onClick={onEdit}>Edit</button>
      {err && <span className="text-[12.5px] text-fg-2" data-testid="job-error">{err}</span>}
    </div>
  );
}

/** One run as a message of the job's conversation: its outcome, when, what it said and cost; a tap opens its
 *  steps. Claude's own words for the run (its result) follow it: the newest as the result card, older ones as
 *  one gist line each (the brief rule). */
function RunMessage({ run, steps, last, aimed }: { run: JobRun; steps: Step[]; last: boolean; aimed?: boolean }) {
  const { now } = useStore();
  const [open, setOpen] = useState(!!aimed);
  useEffect(() => { if (aimed && steps.length) setOpen(true); }, [aimed, steps.length]);
  const at = run.started ?? run.finished;
  const said = run.result?.trim();
  return (
    <li data-testid="job-run-row" data-run={run.key} data-status={run.status} {...(last ? { "data-last-claude": "" } : {})} className="grid min-w-0 grid-cols-1 gap-2">
      <button type="button" disabled={!steps.length} onClick={() => setOpen((o) => !o)} className="flex w-full min-w-0 items-baseline gap-2 text-left text-[13px] disabled:cursor-default">
        <span className={cn("w-[62px] shrink-0 font-medium", run.status === "failed" ? "text-late" : run.status === "running" ? "text-claude" : "text-fg-2")}>{run.status}</span>
        <span className="shrink-0 text-fg-3 tnum">{at ? ago(at, now) : ""}</span>
        <span className="min-w-0 flex-1 truncate text-fg-3">{run.summary ?? run.error ?? ""}</span>
        {run.cost_usd != null && <span className="shrink-0 text-fg-4 tnum">${run.cost_usd.toFixed(2)}</span>}
        {steps.length > 0 && <ChevronDown className={cn("size-3.5 shrink-0 text-fg-4", open && "rotate-180")} />}
      </button>
      {open && <ActivityFeed steps={steps} running={run.status === "running"} />}
      {said && (last ? <ResultCard text={said} /> : <OlderSays text={said} at={at ?? undefined} />)}
    </li>
  );
}

/** A job in the detail frame: the bar, its name and verbs (header), state, schedule and this week's runs
 *  (properties), purpose, what it may do and why it is in its state (notes), its runs oldest first with the
 *  newest last (conversation), what its runs delivered (files). The composer is Edit: what is typed starts a
 *  chat with Claude about the job, which changes it with `todo job set`. A page under 1200 px, the pane from
 *  1200 px (App.tsx), opened as `?pt=job:<name>`. */
export function JobPane({ value, onClose }: { value: string; onClose: () => void }) {
  const name = value.slice(JOB_PANE.length);
  const data = useJobs();
  const job = data?.jobs.find((j) => j.name === name);
  useTabTitle(name, ITEM);
  const { now, startChat } = useStore();
  const ui = useUI();
  const page = isPage(ui.layout);
  const scroller = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLDivElement>(null);
  const [steps, setSteps] = useState<Step[] | null>(null);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  useEffect(() => {
    let live = true;
    request<{ steps: Step[]; artifacts?: Artifact[] }>("GET", `/jobs/${encodeURIComponent(name)}/activity`)
      .then((r) => { if (live && r.data) { setSteps(r.data.steps.map(toStep)); setArtifacts(r.data.artifacts ?? []); } })
      .catch(() => { if (live) setSteps([]); });
    return () => { live = false; };
  }, [name, job?.last_run]);
  const runs = useMemo(() => [...(job?.recent ?? [])].sort((a, b) => (a.started ?? a.finished ?? "").localeCompare(b.started ?? b.finished ?? "")), [job?.recent]);
  const running = runs.some((r) => r.status === "running");
  const onScroll = useOpenAt(scroller, value, !!job && steps !== null, runs.length, running);
  // `#/i/run/job:<name>@<time>` (F12): that run's row opens and scrolls to the top, after useOpenAt's own scroll
  const wantRun = ui.route.params.get(RUN_PARAM);
  const hasRun = !!wantRun && runs.some((r) => r.key === wantRun);
  useEffect(() => {
    if (!hasRun || steps === null) return;
    const raf = requestAnimationFrame(() => requestAnimationFrame(() =>
      scroller.current?.querySelector(`[data-run="${CSS.escape(wantRun!)}"]`)?.scrollIntoView({ block: "start" })));
    return () => cancelAnimationFrame(raf);
  }, [hasRun, wantRun, steps === null]); // eslint-disable-line react-hooks/exhaustive-deps
  const edit = () => composer.current?.querySelector("textarea")?.focus();
  const send = async (text: string) => {
    if (!job) return false;
    const id = await startChat(editRequest(job, text), { cwd: job.recent.find((r) => r.cwd)?.cwd ?? null });
    if (!id) return false;
    go("claude", id);
    return true;
  };
  const tone = (STATE_TONE[job?.state ?? ""] ?? "bg-well text-fg-2");
  const where = (
    <div className="flex min-w-0 flex-1 items-center gap-1.5 px-1 text-[13.5px] text-fg-3">
      <Workflow className="size-4 shrink-0" /><span className="truncate">Job</span>
    </div>
  );
  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas" data-testid="job-pane" data-job={name}>
      <DetailBar id={value} where={where} onClose={onClose} menu={<PaneMenu refv={{ kind: "job", id: name }} />} />
      {!job ? (
        <div className="grid flex-1 place-items-center p-8 text-center text-[14px] text-fg-3">{data ? `No job called ${name} any more.` : "Loading…"}</div>
      ) : <>
        <div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
          <div className={cn("mx-auto grid w-full max-w-(--page-max) grid-cols-1 gap-6", page && ui.layout === "phone" ? "px-(--pad-x) pb-6 pt-4" : "px-(--pad-x) pb-12 pt-6")}>
            <Frame frame="job" parts={{
              header: <>
                <h1 className="text-[22px] font-semibold leading-[29px] tracking-[-0.015em] text-fg [overflow-wrap:anywhere]">{job.name}</h1>
                <JobVerbs job={job} onEdit={edit} />
              </>,
              properties: (
                <div className="-mt-2 flex flex-wrap items-center gap-2 text-[12.5px] text-fg-3" data-testid="job-props">
                  <span className={cn("inline-flex items-center rounded-full px-2 py-0.5 text-[11.5px] font-semibold", tone)} data-testid="job-state">{job.state}</span>
                  <span>{schedule(job)}</span>
                  <span className="tnum" data-testid="job-week">{job.runs_week} {job.runs_week === 1 ? "run" : "runs"}, ${job.usage_week_usd.toFixed(2)} this week</span>
                  {job.last_run && <span className="tnum">last {ago(job.last_run, now)}</span>}
                  {job.ends && <span>ends {job.ends.slice(0, 10)}</span>}
                  <span>{job.kind}</span>
                </div>
              ),
              notes: (
                <div className="grid gap-1.5">
                  <p className="text-[15px] leading-[23px] text-fg-2" data-testid="job-purpose">{job.purpose || "No purpose written down."}</p>
                  {job.why && <p className="text-[13.5px] text-fg-2" data-testid="job-why">{job.why}</p>}
                  {job.nothing_scheduled && <p className="text-[13.5px] text-fg-2">Nothing is scheduled to start it.</p>}
                  <p className="text-[12.5px] leading-[18px] text-fg-3">{job.may}</p>
                </div>
              ),
              conversation: (
                <ul className="grid min-w-0 grid-cols-1 gap-3" data-testid="job-runs">
                  {runs.length === 0 && <li className="text-[13px] text-fg-3">No runs yet.</li>}
                  {runs.map((r, i) => <RunMessage key={r.key} run={r} aimed={r.key === wantRun} last={i === runs.length - 1} steps={(steps ?? []).filter((s) => s.run === r.key)} />)}
                </ul>
              ),
              files: artifacts.length > 0 && <ArtifactList artifacts={artifacts} />,
            }} />
          </div>
        </div>
        <div ref={composer} data-testid="composer" data-mode="job" className={cn("shrink-0 border-t border-line bg-canvas/95 backdrop-blur-xl", ui.layout === "phone" ? "px-3 pb-[max(10px,env(safe-area-inset-bottom))] pt-2.5" : "px-5 pb-3 pt-3")}>
          <ReplyBox key={name} variant="pinned" offlineOk className="mx-auto w-full max-w-(--page-max)" label="Send" placeholder="How should this job change?"
            footer={ui.layout === "phone" ? undefined : <>Starts a chat with Claude about {job.name}; it changes the job with <code>todo job set</code>.</>}
            onSend={send} />
        </div>
      </>}
    </div>
  );
}

/** The chat's first message from the job's composer: what Alex typed, then what the job is and how it is
 *  changed, so the chat needs no lookup to start. */
export function editRequest(j: Job, text: string): string {
  return `${text.trim()}\n\n(About the scheduled job "${j.name}": ${j.purpose || "no purpose written"}. Schedule: ${schedule(j)}. `
    + `State: ${j.state}. \`todo job show ${j.name}\` shows it in full; change it with \`todo job set ${j.name} ...\`, `
    + `pause or resume it with \`todo job pause|resume ${j.name}\`.)`;
}

/** A job as an item (lib/items.ts): kind job; failed when its health says so; open unless paused. */
export const jobItem = (j: Job): Item & { job: Job } => ({
  kind: "job", id: j.name, title: j.name, words: `${j.purpose} ${j.state}`, time: j.last_run ?? "",
  open: j.state !== "paused" && j.state !== "tripped", failed: ["failing", "failed", "broken", "stale", "tripped"].includes(j.state), job: j,
});

/** A job (design 4.3, 4.8): the glyph is its health (a dot in the state's colour, the state its label), the second line
 *  its schedule and last result, the when its last run. A tap opens it in the detail frame (`?pt=job:<name>`). */
function JobRow({ job }: { job: Job }) {
  const { now } = useStore();
  const ui = useUI();
  const value = jobPane(job.name);
  const tone = (STATE_TONE[job.state] ?? "bg-well text-fg-2").split(" ").find((c) => c.startsWith("text-")) ?? "text-fg-2";
  return (
    <div data-testid="job-row" data-job={job.name} data-state={job.state}>
      <ItemRow kind="job" id={value} onOpen={() => openTicket(ui.route.screen, ui.route.params, value)} active={ui.route.params.get(PANE_PARAM) === value} lines={1}
        glyph={<span className={cn("grid place-items-center", tone)} role="img" aria-label={job.state} title={job.state}><span className="size-2.5 rounded-full bg-current" /></span>}
        title={<span className="inline-flex min-w-0 items-center gap-2"><span className="truncate">{job.name}</span><span className={chip(job.state)}>{job.state}</span></span>}
        second={<>
          <span className="truncate">{schedule(job)}</span>
          <span className="truncate">{job.last_run ? `${job.last_outcome ?? "ran"}${job.last_summary ? `: ${job.last_summary}` : ""}` : "No run yet"}</span>
          {job.nothing_scheduled && <span className="text-fg-2">nothing scheduled</span>}
        </>}
        when={job.last_run ? ago(job.last_run, now) : null} />
    </div>
  );
}

/** Pause all / Resume all. Pausing stops running sessions, so it asks first. */
function PauseAll({ on }: { on: boolean }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const go = async () => {
    if (!on && !window.confirm("Pause all Claude jobs? Running sessions are stopped and nothing starts until you resume.")) return;
    setBusy(true); setErr(await jobAction(on ? "resume-all" : "pause-all")); setBusy(false);
  };
  return (
    <>
      {err && <span className="text-[12.5px] text-fg-2">{err}</span>}
      <button type="button" data-testid="pause-all" className={cn(btn, on && "text-fg-2")} disabled={busy} onClick={go}>{on ? "Resume all" : "Pause all"}</button>
    </>
  );
}

/** The Claude tab's Jobs section: a row per registered job, then orphans and unregistered. */
export function JobsSection() {
  const all = useJobs();
  const { isHiddenRef } = useStore();
  const data = useMemo(() => all && { ...all, jobs: all.jobs.filter((j) => !isHiddenRef(`job:${j.name}`)) }, [all, isHiddenRef]);
  if (!data || (!data.jobs.length && !data.orphans.length && !data.unregistered.length && !data.problems.length)) return null;
  const down = data.problems.filter((p) => p.kind !== "job");
  return (
    <section data-testid="jobs">
      <SectionHeader title="Jobs" count={data.jobs.length} />
      <div className="-mt-1 mb-2 flex items-center gap-3">
        <p className="min-w-0 flex-1 text-[12.5px] text-fg-3">{data.paused_all ? "Pause all is on: nothing starts, wrapped commands skip." : "Standing Claude work that runs on its own."}{data.pace && !data.paused_all && <span data-testid="pace-line"> Quota: {data.pace.reason}.</span>}</p>
        <PauseAll on={data.paused_all} />
      </div>
      {down.map((p) => <p key={p.name} className="mb-2 text-[12.5px] text-fg-2">{p.kind === "poller" ? "Health check not running" : `${p.name} down`}: {p.why}</p>)}
      <RowGroup>{selectItems("kind:job", data.jobs.map(jobItem), [], "").map((x) => <JobRow key={x.id} job={x.job} />)}</RowGroup>
      {data.orphans.length > 0 && (
        <div className="mt-3"><SectionHeader title="Orphans" count={data.orphans.length} sub="Watch tickets with no job" />
          <ul className="px-1 text-[13px] text-fg-2">{data.orphans.map((o) => <li key={o.name}>{o.name}{o.detail ? `, ${o.detail}` : ""}</li>)}</ul></div>
      )}
      {data.unregistered.length > 0 && (
        <div className="mt-3"><SectionHeader title="Unregistered" count={data.unregistered.length} sub="calls Claude, not a job" />
          <ul className="px-1 text-[13px] text-fg-2">{data.unregistered.map((o) => <li key={o.name}>{o.name}{o.detail ? `, ${o.detail}` : ""}</li>)}</ul></div>
      )}
    </section>
  );
}

/** Today's strip: only when a job is failing, broken, stale or tripped, or a dependency (or the poller) is down. */
export function JobsStrip() {
  const all = useJobs();
  const { isHiddenRef } = useStore();
  const data = useMemo(() => all && { ...all, problems: all.problems.filter((p) => p.kind !== "job" || !isHiddenRef(`job:${p.name}`)) }, [all, isHiddenRef]);
  if (!data) return null;
  const paused = data.paused_all && (
    <div data-testid="pause-strip" className="flex items-center gap-3 rounded-xl border border-line bg-well p-3">
      <span className="size-2 shrink-0 rounded-full bg-today" />
      <div className="min-w-0 flex-1">
        <div className="text-[13px] font-semibold text-fg">Pause all is on</div>
        <div className="text-[13px] text-fg-2">No Claude job or watcher starts until you resume.</div>
      </div>
      <PauseAll on />
    </div>
  );
  // The pace is for information only, so Today leaves it out (docs/design-declutter.md); it is on Claude's System line.
  if (!data.problems.length) return paused || null;
  const p = data.problems;
  const first = p[0];
  const line = (x: (typeof p)[number]) => (x.kind === "job" ? `${x.name} ${x.state}` : x.kind === "poller" ? "job health check not running" : `${x.name} down`);
  return (
    <>
    {paused}
    <a href="#/claude?seg=system" data-testid="jobs-strip" className="flex items-center gap-3 rounded-xl border border-line bg-well p-3 transition-colors hover:border-line-strong max-md:h-11 max-md:py-0">
      <span className="size-2 shrink-0 rounded-full bg-late animate-pulse-dot" />
      <div className="min-w-0 flex-1">
        <div className="text-[13px] font-semibold text-fg max-md:flex max-md:gap-2"><span className="shrink-0">{p.length === 1 ? "A Claude job needs a look" : `${p.length} Claude jobs need a look`}</span><span className="hidden min-w-0 truncate font-normal text-fg-2 max-md:inline">{p.map(line).join(", ")}</span></div>
        <div className="truncate text-[13.5px] text-fg max-md:hidden">{p.map(line).join(", ")}</div>
        <div className="truncate text-[12.5px] text-fg-3 max-md:hidden">{first.why}</div>
      </div>
    </a>
    </>
  );
}
