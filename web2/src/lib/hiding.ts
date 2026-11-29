const dayOf = (s: string) => s.slice(0, 10);

/** What hide_until becomes when a task's due date moves. Mirrors recur.hiding_after_move in
 *  magictodo/recur.py (docs/design-calendar-filters.md section 5): a task hidden today whose hiding
 *  ends on the old due day (a resting chore) or after the new due day is never hidden past the
 *  day it was moved to (hide_until = the new day, or null when that is today or earlier).
 *  Everything else keeps its hide_until. Dates are "YYYY-MM-DD" or with a time. */
export function hidingAfterMove(
  hideUntil: string | null, oldDue: string | null, newDue: string | null, today: string,
): string | null {
  if (!hideUntil || !newDue) return hideUntil;
  const hide = dayOf(hideUntil), day = dayOf(newDue);
  if (hide <= today) return hideUntil;
  if (hide > day || (oldDue && hide === dayOf(oldDue))) return day <= today ? null : day;
  return hideUntil;
}
