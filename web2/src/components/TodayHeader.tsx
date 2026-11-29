import { ChevronRight } from "lucide-react";
import { useMemo } from "react";
import { useStore } from "@/data/store";
import { buildAgenda } from "@/data/agenda";
import { claudeGroups, hidesChores, hidesSubtasks, isUnread } from "@/data/selectors";
import { JobsStrip } from "@/components/Jobs";
import { ClaudeMark } from "@/components/badges";
import { toolLine, toolName } from "@/components/Activity";
import type { Run } from "@/data/types";
import { deviceWait } from "@/lib/devices";
import { useRunClock } from "@/screens/Claude";
import { addDays, dayOf, parse, weekday } from "@/lib/dates";
import { href } from "@/lib/router";
import { cn } from "@/lib/utils";

/** The next seven days, live (MTD-c71kld): the counts are the calendar's day rule (data/agenda.ts, design section 3), each cell
 *  opens the calendar on that day and takes a dropped task (a mouse drag from any row below; DragLayer's day target). */
function WeekStrip() {
  const { tasks, now, settings } = useStore();
  const hideChores = hidesChores(settings);
  const hideSubtasks = hidesSubtasks(settings);
  const today = dayOf(now);
  const agenda = useMemo(() => buildAgenda(tasks, today, today, addDays(today, 6), { showDone: false, hideChores, hideSubtasks }), [tasks, today, hideChores, hideSubtasks]);
  const late = agenda.overdue.length;
  return (
    <div className="grid grid-cols-7 gap-1.5" data-testid="week-strip">
      {agenda.days.map((day, i) => {
        const n = day.count + (i === 0 ? late : 0);
        const d = day.day;
        return (
          <a key={d} href={href("cal", null, i === 0 ? {} : { d })} data-drop-day={d} data-testid="week-strip-day" className={cn("flex flex-col items-center gap-1 rounded-xl border py-2 hover:bg-white/[0.04]", i === 0 ? "border-line-strong bg-raised" : "border-transparent")}>
            <span className={cn("text-[12px] font-medium", i === 0 ? "text-fg" : "text-fg-3")}>{i === 0 ? "Today" : weekday(d)}</span>
            <span className={cn("text-[17px] font-semibold tnum leading-none", i === 0 ? "text-fg" : "text-fg-2")}>{parse(d).getDate()}</span>
            <span className="flex h-1.5 items-center gap-[3px]">
              {Array.from({ length: Math.min(n, 4) }, (_, k) => (
                <span key={k} className={cn("size-[5px] rounded-full", i === 0 && k < late ? "bg-late" : i === 0 ? "bg-today" : "bg-fg-3")} />
              ))}
            </span>
          </a>
        );
      })}
    </div>
  );
}

function RunClock({ run }: { run: Run }) {
  const clock = useRunClock(run);
  return clock ? <span className="ml-auto text-fg-3 tnum">{clock}</span> : null;
}

/** Jobs Claude handed back (Pebble questions are not in it: the Claude tab counts those itself).
 *  Phone: one 44 px line, only when there is one. Tablet and desktop also show what is running. */
function ClaudeStrip({ phone }: { phone: boolean }) {
  const { runs, tasks, settings } = useStore();
  const g = claudeGroups(runs);
  const needDev = g.queued.filter((r) => deviceWait(settings?.waiting?.[r.task])).length;
  const waiting = g.waiting.length;
  const unread = g.unread; // finished jobs Alex has not seen
  const latest = phone ? undefined : g.running[0];
  if (!latest && !waiting && !unread) return null;
  const link = href("claude", null, { section: waiting ? "needs-you" : "finished" });
  const focus = latest ?? g.waiting[0] ?? g.finished.find(isUnread);
  const t = focus && tasks.find((x) => x.id === focus.task);
  if (phone) {
    return (
      <a href={link} data-testid="claude-line" className="flex h-11 items-center gap-2.5 rounded-xl border border-line bg-well pl-3 pr-2 text-[13px]">
        <ClaudeMark size={13} />
        {waiting > 0 && <span className="shrink-0 font-semibold text-fg">{waiting} {waiting === 1 ? "needs" : "need"} you{unread > 0 ? "," : ""}</span>}
        {unread > 0 && <span className="shrink-0 font-semibold text-fg">{unread} finished</span>}
        {t && <span className="min-w-0 flex-1 truncate text-fg-2">{t.title}</span>}
        <ChevronRight className="ml-auto size-4 shrink-0 text-fg-3" />
      </a>
    );
  }
  const last = latest?.last;
  const parts: string[] = [];
  if (g.running.length) parts.push(`${g.running.length} running`);
  if (waiting) parts.push(`${waiting} ${waiting === 1 ? "needs" : "need"} you`);
  if (unread) parts.push(`${unread} finished`);
  if (g.queued.length - needDev) parts.push(`${g.queued.length - needDev} queued`);
  if (needDev) parts.push(`${needDev} need${needDev === 1 ? "s" : ""} device`);
  return (
    <a href={link} data-testid="claude-line" className="group flex items-center gap-3 rounded-xl border border-line bg-well p-3 pr-2 transition-colors hover:border-line-strong">
      <ClaudeMark running={!!latest} size={14} />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-[13px]">
          <span className="font-semibold text-fg">{parts.join(", ")}</span>
          {latest && <RunClock run={latest} />}
        </div>
        {t && <div className="mt-0.5 truncate text-[14px] text-fg">{t.title}</div>}
        {last && <div className={cn("truncate text-[12.5px] text-fg-3", last.kind === "tool" && "font-mono text-[12px]")}>{last.kind === "tool" ? `${toolName(last)}: ${toolLine(last)}` : last.summary}</div>}
      </div>
      <ChevronRight className="size-4 shrink-0 text-fg-3 group-hover:text-fg-2" />
    </a>
  );
}

/** The header of the Today record (`header: "week"`, docs/design-ground-up-ui.md 4.1): the week strip (tablet and
 *  desktop; the phone has the "this week" chip in the title), the Claude line and the jobs strip. */
export function TodayHeader({ phone }: { phone: boolean }) {
  return (
    <>
      {!phone && <WeekStrip />}
      <ClaudeStrip phone={phone} />
      <JobsStrip />
    </>
  );
}
