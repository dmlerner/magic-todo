import { addDays } from "./dates.ts";

/** Spread the overdue pile (docs/design-calendar-filters.md section 5, MTD-pcbggd). `overdue` is oldest first;
 *  `load` is how many tasks each day already has. Each task goes, in order, onto the day among today..today+6
 *  with the fewest tasks (the earlier day on a tie), and that day's count grows by one. Pure: returns the moves. */
export function spreadOverdue(overdue: string[], load: Record<string, number>, today: string): { id: string; day: string }[] {
  const days = Array.from({ length: 7 }, (_, i) => addDays(today, i));
  const n = new Map(days.map((d) => [d, load[d] ?? 0]));
  return overdue.map((id) => {
    let best = days[0];
    for (const d of days) if (n.get(d)! < n.get(best)!) best = d;
    n.set(best, n.get(best)! + 1);
    return { id, day: best };
  });
}
