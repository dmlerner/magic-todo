"""Recurrence: where a repeating task's next due date goes when it is completed.

from=completion (the default, and the reason this project exists): next due is the
completion date plus the interval, however late the completion was.
from=due: next due is the old due plus the interval, stepped forward until it is
after the reference day (the later of the completion date and today).
"""

from __future__ import annotations

import datetime as dt

from .dates import add_interval, due_date, due_time, join


def next_due(repeat: dict, old_due: str | None, completed_on: dt.date, today: dt.date) -> str:
    every = repeat["every"]
    time = due_time(old_due)
    base = due_date(old_due)
    if repeat.get("from", "completion") == "due" and base is not None:
        ref = max(completed_on, today)
        times = 1
        nxt = add_interval(base, every, times)
        while nxt <= ref:
            times += 1
            nxt = add_interval(base, every, times)  # from base, so month-end days don't drift
        return join(nxt, time)
    return join(add_interval(completed_on, every), time)


def hiding_after_move(hide_until: str | None, old_due: str | None, new_due: str | None,
                      today: dt.date) -> str | None:
    """What hide_until becomes when a task's due date moves (docs/design-calendar-filters.md
    section 5). The one rule; web2/src/lib/hiding.ts mirrors it.

    A task hidden today (hide_until after today) whose hiding ends on the old due day (a
    chore resting until it is next due) or after the new due day is never hidden past the day
    it was moved to: hide_until becomes the new due day, or None when that is today or earlier.
    Anything else (not hidden, a snooze ending on or before the new day, no new date) keeps
    its hide_until."""
    if not hide_until or not new_due or due_date(hide_until) <= today:
        return hide_until
    new_day = due_date(new_due)
    if due_date(hide_until) > new_day or (old_due and due_date(hide_until) == due_date(old_due)):
        return None if new_day <= today else new_day.isoformat()
    return hide_until


PROJECT_MONTHS = 12   # projections stop this far ahead


def occurrences(task: dict, frm: dt.date, to: dt.date, today: dt.date, day: dt.date | None = None) -> list[dt.date]:
    """Where a repeating task's later occurrences fall, for the calendar (docs/design-calendar-filters.md
    section 3), inside frm..to and at most PROJECT_MONTHS after today. They are the best case, "if done on
    time": the task is assumed ticked on `day` (default: its due day), or today when that is already past.
    from=completion: each later one is one interval after the one before (as ticking each in turn does,
    so a month-end can drift exactly as it would). from=due: the stored due plus 1, 2, 3 intervals (no
    drift), skipping any that are not after today. web2/src/data/agenda.ts mirrors this."""
    repeat = task.get("repeat")
    due = due_date(task.get("due"))
    if not repeat or due is None:
        return []
    day = day or due
    limit = min(to, add_interval(today, f"{PROJECT_MONTHS}m"))
    out: list[dt.date] = []
    if repeat.get("from", "completion") == "due":
        k = 1
        while (nxt := add_interval(due, repeat["every"], k)) <= limit:
            if nxt > today and nxt >= frm:
                out.append(nxt)
            k += 1
        return out
    nxt = max(day, today)
    while (nxt := add_interval(nxt, repeat["every"])) <= limit:
        if nxt >= frm:
            out.append(nxt)
    return out
