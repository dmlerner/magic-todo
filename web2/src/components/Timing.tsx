// "How long it takes": the task page's Time section, the row chip, the Today total and the Undo
// pill's "How long?" chips. Data and writes: data/timing.ts. All of it hides when the server has
// no timing routes (404).
import { ExternalLink, Timer, TimerOff } from "lucide-react";
import { useEffect, useState } from "react";
import { useStore } from "@/data/store";
import { isClaudes, indexById } from "@/data/selectors";
import { clockFrom, fmtDur, fmtMin, useTaskTiming, useTimingActions, useTimingMap, type Pred } from "@/data/timing";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { Task } from "@/data/types";

const EST = [5, 15, 30, 60, 120, 240];
/** Grafana: predicted vs actual for every finished piece of work (docs/timing.md, "Dashboard"). */
export const ACCURACY_URL = "http://desktop.example.ts.net:3000/d/magictodo-timing";
const TOOK = [5, 15, 30, 60, 120];

const small = "inline-flex h-8 items-center rounded-full border border-line-strong bg-raised px-3 text-[13.5px] text-fg-2 transition-colors hover:text-fg disabled:opacity-50 tnum";

function useSecond(on: boolean): number {
  const [ms, setMs] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    setMs(Date.now());
    const h = setInterval(() => setMs(Date.now()), 1000);
    return () => clearInterval(h);
  }, [on]);
  return ms;
}

/** "Usually ~20m" / "About 20m". */
export const predText = (p: Pred) => `${p.how === "history" ? "Usually ~" : "About "}${fmtDur(p.active_s)}`;

export function TimeSection({ task, isJob, running }: { task: Task; isJob: boolean; running?: boolean }) {
  const { tasks, readOnly, version } = useStore();
  const acts = useTimingActions();
  const { data, reload } = useTaskTiming(task.id, [version, task.modified, task.started, task.status, task.estimate], !!running);
  const mineOpen = task.status === "open" && !task.archived && !isClaudes(task, indexById(tasks));
  const started = data?.started ?? null;
  const ms = useSecond(!!started);
  const [busy, setBusy] = useState(false);
  if (!data) return null;
  const pred = data.prediction && data.prediction.kind !== "step" ? data.prediction : null;
  const measured = [...data.history].filter((h) => h.active_s != null).sort((a, b) => (a.done < b.done ? 1 : -1)).slice(0, 5);
  const latest = [...data.history].sort((a, b) => (a.done < b.done ? 1 : -1))[0];
  const askTook = task.status === "done" && !isJob && (!latest || latest.active_s == null);
  const pr = data.progress;
  const est = data.estimate;
  if (!pred && !pr && !measured.length && !askTook && !mineOpen) return null;
  const act = async (f: () => Promise<boolean>) => { setBusy(true); await f(); reload(); setBusy(false); };

  return (
    <section data-testid="time-section">
      <h3 className="mb-2.5 text-[13px] font-semibold text-fg-2">Time</h3>
      <div className="grid gap-2.5 text-[14px]">
        {pred && (
          <div data-testid="time-prediction">
            <span className="text-fg tnum">{predText(pred)}</span>
            {pred.high_s > pred.low_s && <span className="ml-2 text-fg-3 tnum">{fmtDur(pred.low_s)}–{fmtDur(pred.high_s)}</span>}
            {pred.basis && <div className="text-[12.5px] leading-[17px] text-fg-3">{pred.basis}</div>}
            <a href={ACCURACY_URL} target="_blank" rel="noopener" data-testid="accuracy-link" title="Predicted vs actual for everything finished (Grafana)"
              className="mt-0.5 inline-flex items-center gap-1 text-[12.5px] text-fg-3 hover:text-fg-2"><ExternalLink className="size-3.5" />How good are these guesses?</a>
          </div>
        )}
        {pr && (
          <div data-testid="time-progress" className="text-fg-2 tnum">
            Claude so far: <span className="text-fg">{fmtDur(pr.active_s)}</span>
            {pr.left_s != null && <>, about {fmtDur(pr.left_s)} left ({pr.steps_open} {pr.steps_open === 1 ? "step" : "steps"})</>}
            {pr.wait_s > 60 && <span className="text-fg-3">, waited {fmtDur(pr.wait_s)} in the queue</span>}
          </div>
        )}
        {mineOpen && (
          <div className="flex flex-wrap items-center gap-2">
            {started ? (
              <>
                <span className="inline-flex h-9 items-center gap-1.5 rounded-full bg-well px-3 font-semibold text-fg tnum" data-testid="timer-clock"><Timer className="size-4" />{clockFrom(started, ms)}</span>
                <Button variant="ghost" size="sm" data-write disabled={readOnly || busy} onClick={() => act(() => acts.timer(task.id, false))}><TimerOff />Drop</Button>
                <span className="text-[12.5px] text-fg-3">Tick it as usual; the time is kept.</span>
              </>
            ) : (
              <Button variant="secondary" size="sm" data-write data-testid="timer-start" disabled={readOnly || busy} onClick={() => act(() => acts.timer(task.id, true))}><Timer />Start</Button>
            )}
          </div>
        )}
        {task.status === "open" && (
          <div className="flex flex-wrap items-center gap-1.5" data-testid="estimate-chips">
            <span className="mr-1 text-fg-3">Estimate</span>
            {EST.map((m) => (
              <button key={m} type="button" data-write disabled={readOnly || busy} aria-pressed={est === m} onClick={() => act(() => acts.setEstimate(task.id, m))}
                className={cn(small, est === m && "border-line-strong bg-well text-fg")}>{fmtMin(m)}</button>
            ))}
            {est != null && !EST.includes(est) && <span className={cn(small, "border-line-strong bg-well text-fg")}>{fmtMin(est)}</span>}
            {est != null && <button type="button" data-write disabled={readOnly || busy} onClick={() => act(() => acts.setEstimate(task.id, null))} className="h-8 px-2 text-[13.5px] text-fg-3 hover:text-fg">Clear</button>}
          </div>
        )}
        {measured.length > 0 && (
          <div className="text-fg-2 tnum" data-testid="time-history">
            <span className="text-fg-3">Took</span> {measured.map((h) => fmtDur(h.active_s!)).join(", ")}
          </div>
        )}
        {askTook && (
          <div className="flex flex-wrap items-center gap-1.5" data-testid="took-chips">
            <span className="mr-1 text-fg-3">How long did it take?</span>
            {TOOK.map((m) => <button key={m} type="button" data-write disabled={readOnly || busy} onClick={() => act(() => acts.took(task.id, m))} className={small}>{fmtMin(m)}</button>)}
          </div>
        )}
      </div>
    </section>
  );
}

/** The `~20m` chip on a row (not for Claude's progress steps), or the live timer when it is running. */
export function RowTime({ task, className }: { task: Task; className?: string }) {
  const map = useTimingMap();
  const running = !!task.started && task.status === "open";
  const ms = useSecond(running);
  if (running) {
    const mins = Math.max(0, Math.floor((ms - new Date(task.started!).getTime()) / 60000));
    return <span className={cn("inline-flex items-center gap-0.5 text-[12.5px] text-fg-3 tnum", className)} title="Timer running" data-testid="row-timer"><Timer className="size-3.5" />{mins}m</span>;
  }
  const p = task.status === "open" ? map[task.id] : undefined;
  if (!p || p.kind === "step") return null;
  return <span className={cn("text-[12.5px] text-fg-3 tnum", className)} title={p.basis || "Predicted time of work"} data-testid="row-time">~{fmtDur(p.active_s)}</span>;
}

/** Today's header line: the predicted work of the Alex tasks shown. */
export function TodayTotal({ ids }: { ids: string[] }) {
  const map = useTimingMap();
  const ps = ids.map((i) => map[i]).filter((p): p is Pred => !!p && p.kind !== "step");
  if (!ps.length) return null;
  const total = ps.reduce((a, p) => a + p.active_s, 0);
  return <span className="text-[13px] text-fg-3 tnum" data-testid="today-total">~{fmtDur(total)} of work{ps.length < ids.length && <> for {ps.length} of {ids.length}</>}</span>;
}

/** The Undo pill's "How long?" chips for a tick of Alex's own task. */
export function TookChips({ id }: { id: string }) {
  const acts = useTimingActions();
  const [done, setDone] = useState<number | null>(null);
  if (done != null) return <span className="shrink-0 px-1 text-[13px] text-fg-2 tnum" data-testid="took-done">Took {fmtMin(done)}</span>;
  return (
    <span className="flex shrink-0 items-center gap-0.5" data-testid="took-pill">
      <span className="pl-1 text-[12.5px] text-fg-3">How long?</span>
      {[5, 15, 30, 60].map((m) => (
        <button key={m} type="button" data-write onClick={() => { setDone(m); void acts.took(id, m); }}
          className="h-8 rounded-full px-2 text-[13px] font-medium text-fg-2 hover:bg-white/[0.06] hover:text-fg tnum">{fmtMin(m)}</button>
      ))}
    </span>
  );
}
