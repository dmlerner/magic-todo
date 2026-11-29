// The calendar screen `cal`: #/cal?v=week|month&d=2026-11-16&q=<filter> (docs/design-calendar-filters.md 4.1, 4.5).
// This file is the phone week, an agenda (also used below 980 px on a tablet): a sticky strip of seven days over a
// list of day sections, the Overdue tray, one Claude line a day, and past days from the event log.
// Hooks for the next tickets:
//   MTD-1909k9  DONE: move to a day = store.moveToDay (rule: lib/moveDay.ts planMove); phone targets are the Move to… sheet and, with rows selected, the strip cells (picking). Cells and sections still carry data-cal-day for the wide drag.
//   MTD-c71kld  DONE: the wide 7-column week (>= 980 px of content) is CalendarWide.tsx, drawn in `Calendar` where `wide` is computed.
//   MTD-x7bq0h  DONE: `v=month` is MonthScreen below (CalendarMonth.tsx: the phone grid over the picked day's list, the
//               wide month). Projected repeats (data/agenda.ts occurrences, hollow with a `~`) show in the week and the month.
import { Check, ChevronLeft, ChevronRight } from "lucide-react";
import { Fragment, useEffect, useMemo, useState } from "react";
import { ClaudeMark } from "@/components/badges";
import { LayoutSwitch } from "@/components/Views";
import { FilterBar, useFilter } from "@/components/FilterBar";
import { RowGroup, Row } from "@/components/Row";
import { get, enc } from "@/data/api";
import { layoutRange, addMonths, calendarLayout, doneRows, monthLabel, monthStart, withFinished, type CalDone, type CalItem, type CalLayout } from "@/lib/callayout";
import { useStore } from "@/data/store";
import { hidesChores, hidesSubtasks } from "@/data/selectors";
import type { Task } from "@/data/types";
import { addDays, daysBetween, longDate, parse, shortDate, weekday } from "@/lib/dates";
import { href, setParam } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { useCalWide } from "@/lib/calwide";
import { WideWeek } from "./CalendarWide";
import { EventLines } from "@/components/CalEvents";
import { useCalEvents, type CalEvent } from "@/data/calevents";
import { MonthGrid, WideMonth } from "./CalendarMonth";
import { SpreadButton } from "@/components/SpreadButton";
import { ScreenHeader } from "./ScreenHeader";
import { viewParams } from "@/lib/viewparams";
import { useView } from "./ViewScreen";

const FOLD_OVER = 5; // the Overdue tray folds above this many rows

export type CalView = "week" | "month";
export const calView = (v: string | null): CalView => (v === "month" ? "month" : "week");

const minutesLabel = (m: number) => (m < 60 ? `~${m}m` : `~${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ""}`);
const dayName = (d: string) => weekday(d);
const rangeLabel = (a: string, b: string) => {
  const A = parse(a), B = parse(b);
  const mon = (d: Date) => d.toLocaleString("en-US", { month: "short" });
  return A.getMonth() === B.getMonth() ? `${mon(A)} ${A.getDate()} – ${B.getDate()}` : `${mon(A)} ${A.getDate()} – ${mon(B)} ${B.getDate()}`;
};

/** The calendar layout for the screen (lib/callayout.ts): open tasks from the live store (with their projected repeats), completions from GET /api/agenda?done=1. */
function useAgenda(kind: CalView, tasks: Task[], today: string, anchor: string, q: string, more = 0, back = 0): CalLayout {
  const { version, settings } = useStore();
  const hideChores = hidesChores(settings);   // Settings > Show chores (todo k030)
  const hideSubtasks = hidesSubtasks(settings);   // Settings > Show subtasks (todo 49fc)
  const [done, setDone] = useState<{ rows: CalDone[]; finished: Map<string, number> }>({ rows: [], finished: new Map() });
  const { from, to } = layoutRange(kind, anchor, more, back);
  const last = to < today ? to : today;
  useEffect(() => {
    if (from > today) { setDone({ rows: [], finished: new Map() }); return; }
    let live = true;
    get<CalLayout>(`/agenda?from=${from}&to=${last}&done=1&q=${enc(q)}`).then((a) => { if (live) setDone(doneRows(a)); }).catch(() => { /* offline: no history */ });
    return () => { live = false; };
  }, [from, last, today, q, version]);
  return useMemo(() => withFinished(calendarLayout(kind, tasks, today, anchor, { q, done: done.rows, more, back, hideChores, hideSubtasks }), done.finished), [kind, tasks, today, anchor, q, more, back, done, hideChores, hideSubtasks]);
}

/** Seven cells, one per day of the shown week: a bar for how many, today ringed with the overdue in the late colour. Tap scrolls to the day. */
function Strip({ agenda, start, today, onPick, picking }: { agenda: CalLayout; start: string; today: string; onPick: (d: string) => void; picking?: boolean }) {
  const byDay = new Map(agenda.days.map((d) => [d.day, d]));
  const days = Array.from({ length: 7 }, (_, i) => addDays(start, i));
  const late = agenda.overdue.length;
  return (
    <div className="grid grid-cols-7 gap-1" data-testid="cal-strip">
      {days.map((d) => {
        const isToday = d === today;
        const n = (byDay.get(d)?.items.filter((i) => i.kind !== "done").length ?? 0) + (isToday ? late : 0);
        const h = n === 0 ? 3 : Math.min(26, 6 + n * 4);
        const lateH = isToday && late ? Math.min(h, 6 + late * 4) : 0;
        return (
          <button key={d} type="button" data-cal-day={d} data-testid="cal-strip-day" onClick={() => onPick(d)}
            aria-label={picking ? `Move to ${weekday(d, true)} ${parse(d).getDate()}` : undefined} disabled={picking && d < today}
            className={cn("flex h-[52px] flex-col items-center justify-between rounded-xl border py-1 disabled:opacity-40", isToday ? "border-line-strong bg-raised" : "border-transparent", picking && "border-accent/60 bg-accent/10")}>
            <span className={cn("text-[10.5px] font-medium", isToday ? "text-fg" : "text-fg-3")}>{weekday(d).slice(0, 1)}</span>
            <span className={cn("text-[15px] font-semibold leading-none tnum", isToday ? "text-fg" : "text-fg-2")}>{parse(d).getDate()}</span>
            <span className="flex h-[26px] w-3 flex-col justify-end overflow-hidden rounded-sm">
              <span className="w-full rounded-sm bg-fg-3" style={{ height: h - lateH }} />
              {lateH > 0 && <span data-when className="w-full rounded-sm bg-late" style={{ height: lateH }} />}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** A projected occurrence (MTD-x7bq0h): hollow, a `~`, no tick, not draggable; a tap opens the real task. */
function ProjectedRow({ item }: { item: CalItem }) {
  const ui = useUI();
  return (
    <button type="button" onClick={() => ui.open(item.id)} className="flex h-11 w-full items-center gap-3 px-4 text-left text-[14px] text-fg-3">
      <span className="size-[22px] shrink-0 rounded-full border border-dashed border-fg-4" /><span className="shrink-0">~</span><span className="truncate">{item.title}</span>
    </button>
  );
}

/** What was done that day, from the event log: a dim, ticked row (a chore shows on every day it was done). */
function DoneRow({ item }: { item: CalItem }) {
  const ui = useUI();
  return (
    <button type="button" data-testid="cal-done-row" onClick={() => ui.open(item.id)} className="flex min-h-11 w-full items-center gap-3 px-4 py-2 text-left">
      <span data-glyph className="grid size-[22px] shrink-0 place-items-center rounded-full bg-accent/25 text-accent"><Check className="size-3.5" strokeWidth={3} /></span>
      <span className="min-w-0 flex-1 truncate text-[14.5px] text-fg-3 line-through decoration-fg-4">{item.title}</span>
      {item.time && <span className="shrink-0 text-[12.5px] text-fg-4 tnum">{item.time}</span>}
    </button>
  );
}

/** One line per day for Claude, not chips (design section 3): "✦ 2 start" ahead, "✦ 28 finished" behind. A tap lists them. */
function ClaudeLine({ day, n, verb }: { day: string; n: number; verb: "start" | "finished" }) {
  if (!n) return null;
  const q = verb === "start" ? `who:claude due:${day}` : `who:claude is:done done:${day}`;
  return (
    <a href={href("all", null, { q })} data-testid="cal-claude-line" className="flex h-9 items-center gap-2 px-4 text-[13px] text-fg-2">
      <ClaudeMark size={12} /><span><span className="font-semibold">{n}</span> {verb}</span><ChevronRight className="ml-auto size-4 text-fg-3" />
    </a>
  );
}

function Overdue({ rows, byId, today, agenda }: { rows: CalItem[]; byId: Map<string, Task>; today: string; agenda: CalLayout }) {
  const [open, setOpen] = useState(rows.length <= FOLD_OVER);
  if (!rows.length) return null;
  const oldest = daysBetween(rows[0].day, today);
  return (
    <section data-testid="cal-overdue" data-cal-tray="overdue">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex h-9 w-full items-center gap-2 px-1 text-left">
        <span className="text-[13px] font-semibold text-fg">Overdue</span>
        <span className="text-[13px] font-medium text-fg-3 tnum">{rows.length}</span>
        {oldest > 1 && <span className="truncate text-[13px] text-fg-3">oldest {oldest} days</span>}
        <ChevronRight className={cn("ml-auto size-4 text-fg-3 transition-transform", open && "rotate-90")} />
      </button>
      {open && <div className="flex px-1 pb-1.5"><SpreadButton agenda={agenda} byId={byId} today={today} /></div>}
      {open && <RowGroup>{rows.map((i) => byId.get(i.id) && <Row key={i.id} task={byId.get(i.id)!} context={byId.get(byId.get(i.id)!.parent ?? "")?.title ?? null} plain />)}</RowGroup>}
    </section>
  );
}

function DaySection({ day, d, today, byId, events }: { day: string; d: CalLayout["days"][number]; today: string; byId: Map<string, Task>; events?: CalEvent[] }) {
  const past = day < today;
  const isToday = day === today;
  const title = <>{isToday && <span className="mr-2">Today</span>}<span>{dayName(day)} {parse(day).getDate()}</span></>;
  const tone = isToday ? "text-fg" : past ? "text-fg-3" : "text-fg-2";
  const empty = !d.items.length && !d.claude.start && !d.claude.finished && !events?.length;
  if (empty) return (
    <section id={`cal-${day}`} data-cal-day={day} data-testid="cal-day-empty" className="flex h-8 scroll-mt-[150px] items-center px-1">
      <span className={cn("text-[13px] font-semibold", tone)}>{title}</span>
    </section>
  );
  return (
    <section id={`cal-${day}`} data-cal-day={day} data-testid="cal-day" className="scroll-mt-[150px]">
      <div className="flex h-9 items-baseline gap-2 px-1 pt-1.5">
        <h2 className={cn("text-[13px] font-semibold", tone)}>{title}</h2>
        {d.count > 0 && <span className="text-[13px] font-medium text-fg-3 tnum">{d.count}</span>}
        {d.minutes != null && <span className="text-[13px] text-fg-3 tnum" data-testid="cal-minutes">{minutesLabel(d.minutes)}</span>}
      </div>
      <EventLines events={events} />
      {(d.items.length > 0 || d.claude.start > 0 || d.claude.finished > 0) && <RowGroup>
        {d.items.map((i, k) => {
          const t = byId.get(i.id);
          if (i.kind === "done") return <DoneRow key={`${i.id}-${k}`} item={i} />;
          if (i.kind === "projected") return <ProjectedRow key={`${i.id}-${k}`} item={i} />;
          if (!t) return null;
          const parent = t.parent ? byId.get(t.parent) : undefined;
          return (
            <div key={`${i.id}-${k}`} data-cal-row={i.id}>
              {i.late_days > 0 && t.due && <div className="px-4 pt-1.5 text-[12px] text-late">late since {shortDate(t.due)}</div>}
              <Row task={t} context={parent?.title ?? null} plain showDue={false} />
            </div>
          );
        })}
        <ClaudeLine day={day} n={d.claude.start} verb="start" />
        <ClaudeLine day={day} n={past || isToday ? d.claude.finished : 0} verb="finished" />
      </RowGroup>}
    </section>
  );
}

function WeekScreen() {
  const { tasks, now, moveToDay, readOnly } = useStore();
  const ui = useUI();
  const phone = ui.layout === "phone";
  const today = now.slice(0, 10);
  const f = useFilter();
  const start = ui.route.params.get("d") || today;
  const [back, setBack] = useState(0);   // days of past shown above the week
  const [more, setMore] = useState(0);   // extra weeks after it
  useEffect(() => { setBack(0); setMore(0); }, [start]);
  const agenda = useAgenda("week", tasks, today, start, f.q, more, back);
  const byId = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);
  const events = useCalEvents(agenda.days[0]?.day, agenda.days[agenda.days.length - 1]?.day);   // MTD-28uk08
  const step = (n: number) => setParam("d", addDays(start, 7 * n) === today ? null : addDays(start, 7 * n));
  const wide = useCalWide();  // MTD-c71kld DONE: >= 980 px of content gets the seven-column week (CalendarWide.tsx)
  // Select some rows and the strip's cells become targets (MTD-1909k9): tap a day, they move there (one Undo, History per move).
  const picking = ui.selectMode && ui.selected.size > 0 && !readOnly && phone;
  const onCell = (d: string) => {
    if (!picking) return scrollTo(d);
    if (d < today) return;
    moveToDay([...ui.selected], d);
    ui.clearSelect();
  };
  const scrollTo = (d: string) => document.getElementById(`cal-${d}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const total = agenda.days.reduce((n, d) => n + d.items.filter((i) => i.kind !== "done").length, 0) + agenda.overdue.length;
  const weekEnd = addDays(start, 6);

  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : wide ? "px-3" : "max-w-(--content-max) px-(--pad-x)")} data-testid="calendar">
      <ScreenHeader oneLine title="Calendar" sub={phone ? rangeLabel(start, weekEnd) : longDate(today)} />
      <div className="sticky top-0 z-10 -mx-4 grid gap-2 bg-canvas/95 px-4 pb-2 backdrop-blur-xl">
        <div className="flex h-10 items-center gap-1">
          <button type="button" aria-label="Previous week" data-testid="cal-prev" onClick={() => step(-1)} className="grid size-10 place-items-center rounded-full text-fg-2 hover:bg-white/[0.06]"><ChevronLeft className="size-5" /></button>
          <span className="min-w-0 flex-1 truncate text-center text-[15px] font-semibold text-fg" data-testid="cal-range">{rangeLabel(start, weekEnd)}</span>
          <button type="button" aria-label="Next week" data-testid="cal-next" onClick={() => step(1)} className="grid size-10 place-items-center rounded-full text-fg-2 hover:bg-white/[0.06]"><ChevronRight className="size-5" /></button>
          {start !== today && <button type="button" onClick={() => setParam("d", null)} data-testid="cal-today" className="ml-1 h-8 rounded-full border border-line-strong px-3 text-[13px] font-medium text-fg-2">Today</button>}
        </div>
        {picking && <div className="text-center text-[13px] font-medium text-fg-2" data-testid="cal-move-hint">Move {ui.selected.size} to…</div>}
        {!wide && <Strip agenda={agenda} start={start} today={today} onPick={onCell} picking={picking} />}
      </div>
      <div className="grid grid-cols-1 gap-2 pt-1">
        <FilterBar f={f} count={total} noun="on the calendar" always={<LayoutSwitch f={f} on={calView(viewParams(ui.route.params).layout)} />} />
        {wide ? <WideWeek agenda={agenda} start={start} today={today} byId={byId} tasks={tasks} q={f.q} events={events} /> : <>
        <button type="button" data-testid="cal-earlier" onClick={() => setBack((b) => b + 7)} className="flex h-9 items-center gap-2 px-1 text-left text-[13.5px] text-fg-3 hover:text-fg-2">
          <ChevronRight className="-rotate-90 size-4" /><span>Earlier</span><span>what got done</span>
        </button>
        {agenda.days.map((d) => (
          <Fragment key={d.day}>
            {d.day === today && <Overdue rows={agenda.overdue} byId={byId} today={today} agenda={agenda} />}
            <DaySection day={d.day} d={d} today={today} byId={byId} events={events.get(d.day)} />
          </Fragment>
        ))}
        <button type="button" data-testid="cal-later" onClick={() => setMore((m) => m + 1)} className="flex h-11 items-center gap-2 px-1 text-left text-[13.5px] text-fg-3 hover:text-fg-2">
          <ChevronRight className="size-4" />Next week
        </button>
        </>}
        <p className="px-1 pb-2 text-[12px] text-fg-4">~ if done on time</p>
      </div>
    </div>
  );
}

/** The month (#/cal?v=month&d=<any day of it>): a grid over the picked day's list on a phone or narrow tablet, seven columns of weeks when wide. */
function MonthScreen() {
  const { tasks, now } = useStore();
  const ui = useUI();
  const phone = ui.layout === "phone";
  const today = now.slice(0, 10);
  const f = useFilter();
  const anchor = ui.route.params.get("d") || today;
  const month = monthStart(anchor);
  const [pick, setPick] = useState<string | null>(null);
  useEffect(() => setPick(null), [month]);
  const picked = pick ?? (today.slice(0, 7) === month.slice(0, 7) ? today : month);
  const agenda = useAgenda("month", tasks, today, anchor, f.q);
  const byId = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);
  const wide = useCalWide();
  const step = (n: number) => { const m = addMonths(month, n); setParam("d", m === monthStart(today) ? null : m); };
  const total = agenda.days.reduce((n, d) => n + d.items.filter((i) => i.kind !== "done").length, 0) + agenda.overdue.length;
  const day = agenda.days.find((d) => d.day === picked);

  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : wide ? "px-3" : "max-w-(--content-max) px-(--pad-x)")} data-testid="calendar-month">
      <ScreenHeader oneLine title="Month" sub={phone ? monthLabel(month) : longDate(today)} />
      <div className="sticky top-0 z-10 -mx-4 grid gap-2 bg-canvas/95 px-4 pb-2 backdrop-blur-xl">
        <div className="flex h-10 items-center gap-1">
          <button type="button" aria-label="Previous month" data-testid="cal-prev" onClick={() => step(-1)} className="grid size-10 place-items-center rounded-full text-fg-2 hover:bg-white/[0.06]"><ChevronLeft className="size-5" /></button>
          <span className="min-w-0 flex-1 truncate text-center text-[15px] font-semibold text-fg" data-testid="cal-range">{monthLabel(month)}</span>
          <button type="button" aria-label="Next month" data-testid="cal-next" onClick={() => step(1)} className="grid size-10 place-items-center rounded-full text-fg-2 hover:bg-white/[0.06]"><ChevronRight className="size-5" /></button>
          {month !== monthStart(today) && <button type="button" onClick={() => setParam("d", null)} data-testid="cal-today" className="ml-1 h-8 rounded-full border border-line-strong px-3 text-[13px] font-medium text-fg-2">Today</button>}
        </div>
        {!wide && <MonthGrid agenda={agenda} month={month} today={today} picked={picked} onPick={setPick} />}
      </div>
      <div className="grid grid-cols-1 gap-2 pt-1">
        <FilterBar f={f} count={total} noun="on the calendar" always={<LayoutSwitch f={f} on="month" />} />
        {wide ? <WideMonth agenda={agenda} month={month} today={today} /> : <>
          {picked === today && <Overdue rows={agenda.overdue} byId={byId} today={today} agenda={agenda} />}
          {day && <DaySection day={picked} d={day} today={today} byId={byId} />}
        </>}
        <p className="px-1 pb-2 text-[12px] text-fg-4">~ if done on time</p>
      </div>
    </div>
  );
}

export function Calendar() {
  const ui = useUI();
  const record = useView("calendar");   // the record's layout is the default; the address (layout=, or v=) is what was chosen on the spot
  return calView(viewParams(ui.route.params).layout ?? record?.layout ?? null) === "month" ? <MonthScreen /> : <WeekScreen />;
}
