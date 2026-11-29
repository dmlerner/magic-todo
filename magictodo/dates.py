"""Dates, due expressions and repeat intervals.

A due value is stored as an ISO string: "2026-11-09" or "2026-11-09T17:00".
An interval is stored normalised as "<n><unit>", unit one of d w m y.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

_UNIT_WORDS = {
    "d": "d", "day": "d", "days": "d",
    "w": "w", "wk": "w", "wks": "w", "week": "w", "weeks": "w",
    "m": "m", "mo": "m", "month": "m", "months": "m",
    "y": "y", "yr": "y", "yrs": "y", "year": "y", "years": "y",
}
_INTERVAL_RE = re.compile(r"^\s*(\d+)\s*([a-z]+)\s*$")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


class DateError(ValueError):
    pass


def parse_interval(text: str) -> str:
    """'3w', '3 weeks', '2mo', '1 year' -> normalised '3w' / '2m' / '1y'."""
    t = text.strip().lower()
    if t in ("daily", "weekly", "monthly", "yearly"):
        return {"daily": "1d", "weekly": "1w", "monthly": "1m", "yearly": "1y"}[t]
    m = _INTERVAL_RE.match(t)
    if not m or m.group(2) not in _UNIT_WORDS or int(m.group(1)) == 0:
        raise DateError(f"bad interval {text!r}: use e.g. 3d, 3w, 2m, 1y")
    return f"{int(m.group(1))}{_UNIT_WORDS[m.group(2)]}"


def add_months(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, m + 1
    return d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))


def add_interval(d: dt.date, every: str, times: int = 1) -> dt.date:
    every = parse_interval(every)
    n, unit = int(every[:-1]) * times, every[-1]
    if unit == "d":
        return d + dt.timedelta(days=n)
    if unit == "w":
        return d + dt.timedelta(weeks=n)
    if unit == "m":
        return add_months(d, n)
    return add_months(d, 12 * n)


def due_date(due: str | None) -> dt.date | None:
    """The date part of a stored due/hide_until value."""
    if not due:
        return None
    return dt.date.fromisoformat(due[:10])


def due_time(due: str | None) -> str | None:
    """'HH:MM' if the stored value has a time, else None."""
    if due and len(due) > 10:
        return due[11:16]
    return None


def join(d: dt.date, time: str | None) -> str:
    return f"{d.isoformat()}T{time}" if time else d.isoformat()


def _parse_day(word: str, today: dt.date) -> dt.date:
    w = word.lower()
    if w == "today":
        return today
    if w == "tomorrow":
        return today + dt.timedelta(days=1)
    if w == "yesterday":
        return today - dt.timedelta(days=1)
    if w.startswith("+"):
        return add_interval(today, w[1:])
    for i, name in enumerate(WEEKDAYS):
        if len(w) >= 3 and name.startswith(w):
            # The next such weekday, counting today.
            return today + dt.timedelta(days=(i - today.weekday()) % 7)
    try:
        return dt.date.fromisoformat(w)
    except ValueError:
        raise DateError(
            f"bad date {word!r}: use YYYY-MM-DD, today, tomorrow, +3d, or a weekday"
        ) from None


def parse_due(text: str, today: dt.date) -> str:
    """Parse a due expression into the stored ISO form.

    Accepts: 2026-11-20, 2026-11-20T17:00, '2026-11-20 17:00', today, tomorrow,
    yesterday, +3d / +2w / +1m, weekday names (mon, friday: the next one, today
    counts), each optionally followed by a time 'HH:MM'.
    """
    t = text.strip()
    if "T" in t and len(t) > 10 and t[:4].isdigit():
        day_part, time_part = t.split("T", 1)
    else:
        parts = t.split()
        if len(parts) == 2:
            day_part, time_part = parts
        elif len(parts) == 1:
            day_part, time_part = parts[0], None
        else:
            raise DateError(f"bad date {text!r}")
    d = _parse_day(day_part, today)
    if time_part is None:
        return d.isoformat()
    m = _TIME_RE.match(time_part)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise DateError(f"bad time {time_part!r}: use HH:MM")
    return join(d, f"{int(m.group(1)):02d}:{m.group(2)}")


def parse_snooze(text: str | None, today: dt.date) -> dt.date:
    """The day a snoozed task comes back. Always after today.

    Default (None/""): tomorrow. Takes the due words (tomorrow, sat, 2026-11-20, +3d) and also a
    bare interval (3d, 2w, "3 days"), "weekend" (the next Saturday) and "next week" (the next
    Monday). A weekday name means the next one after today, so "sat" on a Saturday is a week out.
    """
    t = (text or "").strip().lower()
    if not t:
        return today + dt.timedelta(days=1)
    if t in ("weekend", "the weekend", "this weekend"):
        return today + dt.timedelta(days=(5 - today.weekday()) % 7 or 7)
    if t in ("next week", "week"):
        return today + dt.timedelta(days=(0 - today.weekday()) % 7 or 7)
    try:
        return add_interval(today, parse_interval(t))
    except DateError:
        pass
    d = due_date(parse_due(t, today))
    if d == today and t not in ("today",) and any(n.startswith(t) for n in WEEKDAYS if len(t) >= 3):
        d += dt.timedelta(days=7)
    if d <= today:
        raise DateError(f"snooze until {text!r} is not after today; pick a later day")
    return d
