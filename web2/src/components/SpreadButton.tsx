import { useStore } from "@/data/store";
import type { CalLayout as Agenda } from "@/lib/callayout";
import type { Task } from "@/data/types";
import { spreadOverdue } from "@/lib/spread";

/** "Spread" on the Overdue tray (docs/design-calendar-filters.md section 5, MTD-pcbggd): Alex's own overdue tasks,
 *  oldest first, each onto the lightest of the next seven days. One moveToDay per task, so each is its own
 *  History entry and undo. Never automatic. */
export function SpreadButton({ agenda, byId, today }: { agenda: Agenda; byId: Map<string, Task>; today: string }) {
  const { moveToDay, readOnly } = useStore();
  const mine = agenda.overdue.map((i) => byId.get(i.id)).filter((t): t is Task => !!t && t.assignee !== "claude" && (t.list ?? "").toLowerCase() !== "housekeeper" && !t.chat);
  if (readOnly || mine.length < 2) return null;
  const load = Object.fromEntries(agenda.days.map((d) => [d.day, d.count]));
  const go = async () => { for (const m of spreadOverdue(mine.map((t) => t.id), load, today)) await moveToDay([m.id], m.day); };
  return (
    <button type="button" data-testid="cal-spread" onClick={() => void go()} className="h-8 shrink-0 rounded-lg border border-line-strong px-2.5 text-[13px] font-medium text-fg-2 hover:text-fg">
      Spread over the week
    </button>
  );
}
