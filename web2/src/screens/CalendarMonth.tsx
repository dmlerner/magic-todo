// The month (docs/design-calendar-filters.md 4.2, 4.4). Two pieces, both drawn from the same CalLayout the week uses:
//   MonthGrid  the phone's small grid, a map: a day's dots (filled = stored, hollow = projected "if done on time", a
//              number above three), a dim tick count on past days, the overdue count on today. Tap picks the day;
//              the list under it (Calendar.tsx) is where things are read and done.
//   WideMonth  seven columns of weeks, up to three one-line titles a day then "+4". Projections are hollow with a `~`.
//              Stored titles drag between days (DragLayer's data-drop-day, store.moveToDay as in the week). A day's
//              number opens the week starting there.
// Weeks start on Monday, so Saturday and Sunday sit together.
import { Check } from "lucide-react";
import { Row } from "@/components/Row";
import { useStore } from "@/data/store";
import { monthLabel, type CalItem, type CalLayout } from "@/lib/callayout";
import { addDays, parse } from "@/lib/dates";
import { href } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

const DOTS = 3;
const MAX_TITLES = 3;
const HEAD = ["M", "T", "W", "T", "F", "S", "S"];

/** The weeks of the grid: arrays of seven days. */
function weeks(from: string, to: string): string[][] {
  const out: string[][] = [];
  for (let d = from; d <= to; d = addDays(d, 7)) out.push(Array.from({ length: 7 }, (_, i) => addDays(d, i)));
  return out;
}

const split = (items: CalItem[]) => ({
  stored: items.filter((i) => i.kind === "due" || i.kind === "wake"),
  projected: items.filter((i) => i.kind === "projected"),
  done: items.filter((i) => i.kind === "done"),
});

export function MonthGrid({ agenda, month, today, picked, onPick }: { agenda: CalLayout; month: string; today: string; picked: string; onPick: (d: string) => void }) {
  const byDay = new Map(agenda.days.map((d) => [d.day, d]));
  const inMonth = (d: string) => d.slice(0, 7) === month.slice(0, 7);
  return (
    <div data-testid="cal-month-grid" role="grid" aria-label={monthLabel(month)}>
      <div className="grid grid-cols-7 pb-1 text-center text-[11px] font-medium text-fg-3">{HEAD.map((h, i) => <span key={i}>{h}</span>)}</div>
      <div className="grid gap-y-0.5">
        {weeks(agenda.from, agenda.to).map((w) => (
          <div key={w[0]} className="grid grid-cols-7 gap-x-0.5">
            {w.map((d) => {
              const { stored, projected, done } = split(byDay.get(d)?.items ?? []);
              const isToday = d === today, past = d < today;
              const late = isToday ? agenda.overdue.length : 0;
              const open = stored.length + projected.length;
              return (
                <button key={d} type="button" role="gridcell" data-cal-day={d} data-testid="cal-month-cell" aria-selected={d === picked}
                  aria-label={`${parse(d).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" })}, ${open} on it${projected.length ? `, ${projected.length} projected` : ""}`}
                  onClick={() => onPick(d)}
                  className={cn("flex h-[50px] flex-col items-center justify-between rounded-xl border py-1", d === picked ? "border-accent bg-accent/10" : isToday ? "border-line-strong bg-raised" : "border-transparent", !inMonth(d) && "opacity-45")}>
                  <span className={cn("flex items-baseline gap-0.5 text-[14px] font-semibold leading-none tnum", isToday ? "text-fg" : past ? "text-fg-3" : "text-fg-2")}>
                    {parse(d).getDate()}
                    {past && done.length > 0 && <span className="text-[9.5px] font-medium text-fg-4">✓{done.length}</span>}
                    {late > 0 && <span className="text-[10px] font-semibold text-fg-2" data-testid="cal-month-late">{late}!</span>}
                  </span>
                  <span className="flex h-3 items-center gap-[3px] text-[8px] leading-none text-fg-2" aria-hidden>
                    {open > DOTS ? <span className="text-[11px] font-medium text-fg-2 tnum">{open}</span> : <>
                      {stored.map((_, k) => <span key={`s${k}`} className="size-[7px] rounded-full bg-fg-2" />)}
                      {projected.map((_, k) => <span key={`p${k}`} className="size-[7px] rounded-full border border-fg-3" />)}
                    </>}
                  </span>
                </button>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

function Title({ item, past }: { item: CalItem; past: boolean }) {
  const ui = useUI();
  const { tasks } = useStore();
  const task = tasks.find((t) => t.id === item.id);
  if (item.kind === "projected") {
    return <button type="button" data-testid="cal-month-title" data-kind="projected" onClick={() => ui.open(item.id)} title={`${item.title}: if done on time`}
      className="block w-full truncate rounded border border-dashed border-line px-1.5 py-px text-left text-[12px] text-fg-3">~ {item.title}</button>;
  }
  if (item.kind === "done") {
    return <button type="button" data-testid="cal-month-title" data-kind="done" onClick={() => ui.open(item.id)}
      className="flex w-full items-center gap-1 truncate px-1 py-px text-left text-[12px] text-fg-3 line-through decoration-fg-4"><Check className="size-3 shrink-0 text-accent" strokeWidth={3} /><span className="truncate">{item.title}</span></button>;
  }
  return task ? <Row task={task} size="mini" chipLate={item.late_days} past={past} /> : null;
}

export function WideMonth({ agenda, month, today }: { agenda: CalLayout; month: string; today: string }) {
  const byDay = new Map(agenda.days.map((d) => [d.day, d]));
  const inMonth = (d: string) => d.slice(0, 7) === month.slice(0, 7);
  return (
    <div data-testid="cal-wide-month" className="grid gap-1">
      <div className="grid grid-cols-7 gap-1 px-1 text-[12px] font-semibold text-fg-3">
        {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((n) => <span key={n}>{n}</span>)}
      </div>
      {weeks(agenda.from, agenda.to).map((w) => (
        <div key={w[0]} className="grid grid-cols-7 gap-1">
          {w.map((d) => {
            const col = byDay.get(d);
            const rows = col?.items ?? [];
            const past = d < today, isToday = d === today;
            const shown = rows.slice(0, MAX_TITLES);
            const extra = rows.length - shown.length;
            return (
              <section key={d} data-cal-day={d} data-drop-day={d} data-testid="cal-month-day"
                className={cn("grid min-h-[104px] content-start gap-0.5 rounded-xl border p-1.5", isToday ? "border-line-strong bg-white/[0.03]" : "border-transparent bg-white/[0.015]", !inMonth(d) && "opacity-50")}>
                <div className="flex items-baseline gap-1.5 px-0.5">
                  <a href={href("cal", null, { v: "week", d })} data-testid="cal-month-num" aria-label={`Week from ${d}`}
                    className={cn("text-[12.5px] font-semibold tnum hover:underline", isToday ? "text-fg" : past ? "text-fg-3" : "text-fg-2")}>{parse(d).getDate()}</a>
                  {rows.length > 0 && <span className="text-[11.5px] text-fg-3 tnum">{rows.length}</span>}
                  {isToday && agenda.overdue.length > 0 && <span className="text-[11.5px] font-medium text-fg-2 tnum" data-testid="cal-month-late">{agenda.overdue.length} overdue</span>}
                </div>
                {shown.map((i, k) => <Title key={`${i.id}-${i.kind}-${k}`} item={i} past={past} />)}
                {extra > 0 && <a href={href("cal", null, { v: "week", d })} data-testid="cal-month-more" className="px-1.5 text-[12px] text-fg-3 hover:text-fg-2">+{extra}</a>}
              </section>
            );
          })}
        </div>
      ))}
    </div>
  );
}
