// The wide week (docs/design-calendar-filters.md 4.3): seven day columns and a tray on the left (Overdue, a folded
// No date). A chip is a title of up to two lines, its repeat and list, and the tick circle. Chips drag to a day
// (DragLayer's third target, data-drop-day; the move is store.moveToDay, so one Undo and the same rule as the phone).
// A `+` in a day's header adds a task due that day. A task opens as a dialog (App.tsx), not in the right-hand pane.
import { ChevronRight, Plus } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { ClaudeMark } from "@/components/badges";
import { Row } from "@/components/Row";
import { EventLines } from "@/components/CalEvents";
import type { CalEvent } from "@/data/calevents";
import { href } from "@/lib/router";
import { SpreadButton } from "@/components/SpreadButton";
import { useStore } from "@/data/store";
import { hidesChores, hidesSubtasks } from "@/data/selectors";
import { undated as undatedOf, type CalItem, type CalLayout } from "@/lib/callayout";
import type { Task } from "@/data/types";
import { addDays, parse, weekday } from "@/lib/dates";
import { cn } from "@/lib/utils";

const FOLD_OVER = 5;
const minutesLabel = (m: number) => (m < 60 ? `~${m}m` : `~${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ""}`);

/** The calendar chip is the Row at its small size (components/Row.tsx `size="chip"`). */
function Chip({ task, item, past }: { task: Task; item?: CalItem; past?: boolean }) {
  return <Row task={task} size="chip" chipLate={task.status === "done" ? 0 : item?.late_days ?? 0} past={past} />;
}

function Tray({ title, tone, count, children, open, onToggle, id }: { title: string; tone: string; count: number; children?: React.ReactNode; open: boolean; onToggle: () => void; id: string }) {
  return (
    <section data-cal-tray={id} data-testid={`cal-tray-${id}`} className="grid gap-1.5">
      <button type="button" aria-expanded={open} onClick={onToggle} className="flex h-8 items-center gap-1.5 px-1 text-left">
        <span className={cn("text-[12px] font-semibold", tone)}>{title}</span>
        <span className="text-[12px] font-medium text-fg-3 tnum">{count}</span>
        <ChevronRight className={cn("ml-auto size-4 text-fg-3 transition-transform", open && "rotate-90")} />
      </button>
      {open && children}
    </section>
  );
}

export function WideWeek({ agenda, start, today, byId, tasks, q, events }: { agenda: CalLayout; start: string; today: string; byId: Map<string, Task>; tasks: Task[]; q: string; events?: Map<string, CalEvent[]> }) {
  const { capture, readOnly, settings } = useStore();
  const hideChores = hidesChores(settings);
  const hideSubtasks = hidesSubtasks(settings);
  const [adding, setAdding] = useState<string | null>(null);
  const [overOpen, setOverOpen] = useState<boolean | null>(null);
  const [noDate, setNoDate] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const days = Array.from({ length: 7 }, (_, i) => addDays(start, i));
  const byDay = new Map(agenda.days.map((d) => [d.day, d]));
  const open = overOpen ?? agenda.overdue.length <= FOLD_OVER;

  const undated = useMemo(() => undatedOf(tasks, today, q, hideChores, hideSubtasks), [tasks, today, q, hideChores, hideSubtasks]);

  const send = (day: string, text: string) => { if (text.trim()) void capture(text, { due: day }); setAdding(null); };

  return (
    <div className="grid grid-cols-[140px_repeat(7,minmax(0,1fr))] items-start gap-2" data-testid="cal-wide">
      <div className="grid gap-3">
        <Tray id="overdue" title="Overdue" tone="text-fg" count={agenda.overdue.length} open={open} onToggle={() => setOverOpen(!open)}>
          <SpreadButton agenda={agenda} byId={byId} today={today} />
          {agenda.overdue.map((i) => byId.get(i.id) && <Chip key={i.id} task={byId.get(i.id)!} item={i} />)}
        </Tray>
        <Tray id="nodate" title="No date" tone="text-fg-2" count={undated.length} open={noDate} onToggle={() => setNoDate(!noDate)}>
          {undated.map((t) => <Chip key={t.id} task={t} />)}
        </Tray>
      </div>
      {days.map((d) => {
        const col = byDay.get(d);
        const past = d < today, isToday = d === today;
        const tone = isToday ? "text-fg" : past ? "text-fg-3" : "text-fg-2";
        return (
          <section key={d} data-cal-day={d} data-drop-day={d} data-testid="cal-col" className={cn("grid min-h-[200px] content-start gap-1.5 rounded-xl border p-1.5", isToday ? "border-line-strong bg-white/[0.03]" : "border-transparent")}>
            <div className="flex h-7 items-center gap-1.5 px-0.5">
              <h2 className={cn("text-[12px] font-semibold", tone)}>{weekday(d).slice(0, 3)} {parse(d).getDate()}</h2>
              {!!col?.count && <span className="text-[12px] font-medium text-fg-3 tnum">{col.count}</span>}
              {col?.minutes != null && <span className="truncate text-[11.5px] text-fg-3 tnum" data-testid="cal-minutes">{minutesLabel(col.minutes)}</span>}
              {!past && !readOnly && <button type="button" aria-label={`Add a task on ${weekday(d, true)} ${parse(d).getDate()}`} data-testid="cal-add" onClick={() => { setAdding(d); setTimeout(() => input.current?.focus(), 0); }}
                className="ml-auto grid size-6 place-items-center rounded-full text-fg-3 hover:bg-white/[0.08] hover:text-fg"><Plus className="size-4" /></button>}
            </div>
            <EventLines events={events?.get(d)} compact />
            {adding === d && (
              <input ref={input} data-testid="cal-add-input" placeholder="Add" aria-label="Add" autoFocus
                onKeyDown={(e) => { if (e.key === "Enter") send(d, e.currentTarget.value); if (e.key === "Escape") setAdding(null); }}
                onBlur={(e) => send(d, e.currentTarget.value)}
                className="h-8 rounded-lg border border-accent/60 bg-raised px-2 text-[13px] text-fg outline-none" />
            )}
            {col?.items.map((i, k) => {
              const t = byId.get(i.id);
              if (!t) return null;
              if (i.kind === "projected") return <div key={`${i.id}-${k}`} className="truncate rounded-lg border border-dashed border-line px-2 py-1 text-[12.5px] text-fg-3">~ {i.title}</div>;
              return <Chip key={`${i.id}-${k}`} task={t} item={i} past={i.kind === "done"} />;
            })}
            {col && col.claude.start > 0 && <ClaudeLine n={col.claude.start} verb="start" day={d} />}
            {col && (past || isToday) && col.claude.finished > 0 && <ClaudeLine n={col.claude.finished} verb="finished" day={d} />}
          </section>
        );
      })}
    </div>
  );
}

function ClaudeLine({ day, n, verb }: { day: string; n: number; verb: "start" | "finished" }) {
  const q = verb === "start" ? `who:claude due:${day}` : `who:claude is:done done:${day}`;
  return (
    <a href={href("all", null, { q })} data-testid="cal-claude-line" className="flex h-7 items-center gap-1.5 px-1 text-[12px] text-fg-2">
      <ClaudeMark size={11} /><span><span className="font-semibold">{n}</span> {verb}</span>
    </a>
  );
}
