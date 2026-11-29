import { dayOf, hasTime } from "./dates.ts";
import { hidingAfterMove } from "./hiding.ts";

/** What moving one task to a day does (docs/design-calendar-filters.md section 5). One rule for every caller:
 *  the phone's Move to… and Select-then-strip (MTD-1909k9), the wide week's drag (MTD-c71kld) and Spread
 *  (MTD-pcbggd) all go through store.moveToDay, which asks this.
 *  - `due`: the due date becomes `day` (a time of day is kept); `hide_until` follows via hidingAfterMove
 *    (the server applies the same rule: recur.hiding_after_move).
 *  - `snooze`: a task repeating `from: due` moved LATER only hides until `day` and keeps its due, so the
 *    series keeps its dates. Moved earlier or onto its own day, it stays put (none).
 *  - `none`: a past day, the day it already has, or a finished task. */
export type MovePlan =
  | { kind: "due"; due: string; hide_until: string | null }
  | { kind: "snooze"; hide_until: string }
  | { kind: "none"; why: "past" | "same" | "series" | "done" };

type Movable = { status: string; due: string | null; hide_until: string | null; repeat: { from: "completion" | "due" } | null };

export function planMove(t: Movable, day: string, today: string): MovePlan {
  if (t.status === "done") return { kind: "none", why: "done" };
  if (day < today) return { kind: "none", why: "past" };
  if (t.repeat?.from === "due" && t.due) {
    return day > dayOf(t.due) ? { kind: "snooze", hide_until: day } : { kind: "none", why: "series" };
  }
  if (t.due && dayOf(t.due) === day) return { kind: "none", why: "same" };
  const due = t.due && hasTime(t.due) ? day + t.due.slice(10) : day;
  return { kind: "due", due, hide_until: hidingAfterMove(t.hide_until, t.due, due, today) };
}
