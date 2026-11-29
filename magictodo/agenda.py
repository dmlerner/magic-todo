"""The calendar's day rule (docs/design-calendar-filters.md section 3), for `todo agenda`,
GET /api/agenda, voice and widgets.

The same rule is implemented in web2/src/data/agenda.ts (ticket MTD-8serzq); both run
tests/cases/agenda.json (tests/test_agenda.py, web2/tests/agenda.test.ts). Change one, change both.

Case file format (language-neutral JSON; Python-only keys are marked)
    {
      "today": "2026-11-17",                       the fixed today for every case
      "defaults": {...},                           fields every task gets unless it sets them (as in query.json)
      "tasks": [ {"id": ..., ...}, ... ],          the tasks, as stored
      "done": [ {"task": id, "day": "YYYY-MM-DD", "time": "HH:MM"|null}, ... ]
                                                   completions that were not undone (build() takes this
                                                   as `done`; done_rows() makes it from the events table)
      "cases": [ {"name": str,
                  "args": {"from": day|null, "to": day|null, "q": str|null, "projected": bool, "done": bool},
                  "expect": <exactly what build() returns, minus "speech">,
                  "speech": str                    Python only: the `speech` line } ]
    }
    `from`/`to` are ISO days here (the CLI and route also take day words; they are parsed before build()).

Result (the body of GET /api/agenda)
    {today, from, to,
     overdue: [item],                  tasks whose day is before today, oldest first; only when from..to holds today
     days: [{day, count, minutes, items: [item], claude: {start, finished}}],   one per day from..to
     speech}
    item = {id, title, kind: due|wake|projected|done, day, late_days, time, list, repeat, context}
    day        the day the item sits on (an overdue item: its old day)
    late_days  days past its due date: today - due for an overdue item, hide_until - due for a snoozed
               one on its new day, else 0
    time       "HH:MM" or null; a timed item sorts first in its day
    context    the parent's path title, or null
    count      items on the day (projected ones count: they are expected load)
    minutes    sum of `estimate` when every item on the day has one, else null
    claude     with no `who:` term in the query, Claude's work is folded to counts, never items:
               start (its day is this day, today or later; top-level tasks only) and finished (top-level
               jobs completed that day). With a `who:` term the matches are ordinary items.
    Housekeeper (list `housekeeper`) tasks are left out unless the query has a `who:` term.
"""

from __future__ import annotations

import datetime as dt

from . import dates, model, ops, query, recur, refs

MAX_DAYS = 400           # the longest range one call returns
DEFAULT_SPAN = 6         # `todo agenda` with no arguments: today through six days on


def task_day(t: dict) -> tuple[dt.date, str, str | None] | None:
    """(day, kind, time) for an open task, or None when it is not on the calendar (section 3).
    A snooze past the due date moves the day to hide_until; hidden with no due is a wake."""
    due, hide = dates.due_date(t.get("due")), dates.due_date(t.get("hide_until"))
    if due is not None and (hide is None or hide <= due):
        return due, "due", dates.due_time(t["due"])
    if due is not None:
        return hide, "due", dates.due_time(t["hide_until"]) or dates.due_time(t["due"])
    return None


def _wake(t: dict, today: dt.date):
    hide = dates.due_date(t.get("hide_until"))
    if t.get("due") is None and hide is not None and hide > today:
        return hide, "wake", dates.due_time(t["hide_until"])
    return None


def _item(tasks: dict, t: dict, kind: str, day: dt.date, today: dt.date, time) -> dict:
    due = dates.due_date(t.get("due"))
    late = max(0, ((today if day < today else day) - due).days) if due and kind == "due" else 0
    parent = tasks.get(t["parent"]) if t.get("parent") else None
    return {"id": t["id"], "title": t["title"], "kind": kind, "day": day.isoformat(), "late_days": late,
            "time": time, "list": t.get("list"), "repeat": t.get("repeat"),
            "context": model.path_title(tasks, parent["id"]) if parent else None}


def _order(it: dict, t: dict):
    return (it["time"] is None, it["time"] or "", model.priority_rank(t.get("priority")), it["title"].lower(), it["id"])


def done_rows(events: list[dict]) -> list[dict]:
    """The `done` input of build(): completions in the event log that were not undone."""
    undone = ops.undone_ids(events, "undo")
    return [{"task": e["task"], "day": e["completed_on"], "time": (e.get("time") or "")[11:16] or None}
            for e in events if e["op"] == "done" and e["id"] not in undone and e.get("completed_on")]


def project(tasks: dict, tid: str, day: dt.date, today: dt.date, lo: dt.date, hi: dt.date) -> list[dict]:
    """Projected occurrences of a repeating task (kind `projected`, section 3), from recur.occurrences:
    day plus 1, 2, 3 intervals (from today if overdue), inside lo..hi, at most 12 months ahead."""
    t = tasks[tid]
    time = dates.due_time(t.get("due"))
    return [{**_item(tasks, t, "projected", d, today, time)} for d in recur.occurrences(t, lo, hi, today, day)]


def build(tasks: dict, today: dt.date, frm: dt.date | None = None, to: dt.date | None = None, *,
          q: str | None = None, projected: bool = False, done: list[dict] | None = None,
          files: set | None = None, show_done: bool = True) -> dict:
    """The agenda body. `tasks` id -> task; `done` as done_rows() makes it (None: no history)."""
    frm = frm or today
    to = to or frm + dt.timedelta(days=DEFAULT_SPAN)
    if to < frm:
        raise model.TodoError("--to is before --from")
    if (to - frm).days >= MAX_DAYS:
        raise model.TodoError(f"at most {MAX_DAYS} days at a time")
    ctx = query.Ctx(tasks, today, files)
    terms = query.parse(q or "")
    has_who = any(x["key"] == "who" for x in terms)
    chains = {i: [tasks[i], *model.ancestors(tasks, i)] for i in tasks}

    def hk(i): return any((x["list"] or "").lower() == "housekeeper" for x in chains[i])

    matched = query.select(terms, ctx)
    days_of: dict[str, tuple] = {}
    for i in matched:
        d = task_day(tasks[i]) or _wake(tasks[i], today)
        if d:
            days_of[i] = d
    items_by_day: dict[dt.date, list[tuple]] = {}
    overdue: list[tuple] = []
    claude = {}   # day -> {"start": n, "finished": n}

    def claude_day(d): return claude.setdefault(d, {"start": 0, "finished": 0})

    def top_claude(i):
        p = tasks[i].get("parent")
        return tasks[i]["assignee"] == "claude" and not (p and model.is_claudes(tasks, p))

    for i, (d, kind, time) in days_of.items():
        t = tasks[i]
        if not has_who and model.is_claudes(tasks, i):
            if top_claude(i) and d >= today:
                if frm <= d <= to:
                    claude_day(d)["start"] += 1
            continue
        if not has_who and hk(i):
            continue
        if any(a["id"] in days_of and days_of[a["id"]][0] == d for a in chains[i][1:]):
            continue   # an ancestor is on the same day: the subtask rides with it
        it = _item(tasks, t, kind, d, today, time)
        if d < today:
            overdue.append((it, t))
        elif frm <= d <= to:
            items_by_day.setdefault(d, []).append((it, t))
        if projected and kind == "due" and t.get("repeat"):   # also from an overdue or out-of-range day: a month shows next month's
            for p in project(tasks, i, d, today, frm, to):
                items_by_day.setdefault(dt.date.fromisoformat(p["day"]), []).append((p, t))

    if show_done and done:
        status_terms = any(x["key"] == "is" and any(v.lower() in query.STATUS_IS for v in x["values"]) for x in terms)
        dterms = terms if status_terms else [*terms, *query.parse("is:any")]
        for row in done:
            d = dt.date.fromisoformat(row["day"])
            i = row["task"]
            if not (frm <= d <= min(to, today)) or i not in tasks or tasks[i]["archived"]:
                continue
            if not query.matches(dterms, ctx, i):
                continue
            if not has_who and model.is_claudes(tasks, i):
                if top_claude(i):
                    claude_day(d)["finished"] += 1
                continue
            if not has_who and hk(i):
                continue
            it = _item(tasks, tasks[i], "done", d, today, row.get("time"))
            it["late_days"] = 0
            items_by_day.setdefault(d, []).append((it, tasks[i]))

    overdue.sort(key=lambda p: (p[0]["day"], *_order(*p)))
    days = []
    d = frm
    while d <= to:
        rows = sorted(items_by_day.get(d, []), key=lambda p: (p[0]["kind"] == "done", *_order(*p)))
        mins = [t.get("estimate") for _, t in rows]
        days.append({"day": d.isoformat(), "count": len(rows),
                     "minutes": sum(mins) if rows and all(m is not None for m in mins) else None,
                     "items": [it for it, _ in rows],
                     "claude": dict(claude.get(d, {"start": 0, "finished": 0}))})
        d += dt.timedelta(days=1)
    out = {"today": today.isoformat(), "from": frm.isoformat(), "to": to.isoformat(),
           "overdue": [it for it, _ in overdue] if frm <= today <= to else [], "days": days}
    return out


def speak(body: dict) -> str:
    """One sentence for Home Assistant about the first day of the range: "Thursday: 6 things.
    Take bins to the curb, vacuum carpets and 4 more.\""""
    td = dt.date.fromisoformat(body["today"])
    day = body["days"][0]
    d = dt.date.fromisoformat(day["day"])
    delta = (d - td).days
    name = ("Today" if delta == 0 else "Tomorrow" if delta == 1 else d.strftime("%A") if 0 < delta < 7
            else d.strftime("%A %b ") + str(d.day))
    open_ = [it for it in day["items"] if it["kind"] != "done"]
    late = body["overdue"] if d == td else []
    titles = [it["title"] for it in [*late, *open_]]
    if not titles:
        return f"{name}: nothing."
    n = len(titles)
    head = f"{name}: {n} thing{'s' if n != 1 else ''}"
    if late:
        head += f", {len(late)} overdue"
    if n <= 3:
        names = titles[0] if n == 1 else ", ".join(titles[:-1]) + " and " + titles[-1]
    else:
        names = f"{titles[0]}, {titles[1]} and {n - 2} more"
    return f"{head}. {names}."


def _span(today: dt.date, frm: str | None, to: str | None) -> tuple[dt.date, dt.date]:
    f = dates.due_date(dates.parse_due(frm, today)) if frm else today
    t = dates.due_date(dates.parse_due(to, today)) if to else f + dt.timedelta(days=DEFAULT_SPAN)
    if t < f:
        raise model.TodoError("--to is before --from")
    if (t - f).days >= MAX_DAYS:
        raise model.TodoError(f"at most {MAX_DAYS} days at a time")
    return f, t


def calendar_events(today: dt.date, *, frm: str | None = None, to: str | None = None, cfg=None, state=None) -> dict:
    """GET /api/calendar / `todo agenda --events`: his Google Calendar's events on those days, read-only
    (calevents.py; same day words and defaults as agenda())."""
    from . import calevents
    f, t = _span(today, frm, to)
    return calevents.events(f, t, cfg=cfg, state=state)


def agenda(store, today: dt.date, *, frm: str | None = None, to: str | None = None, q: str | None = None,
           projected: bool = False, done: bool = False, events: bool = False) -> dict:
    """GET /api/agenda / `todo agenda`. `frm`/`to` take the words `todo edit --due` takes (default: today,
    and six days after `from`). Done rows come from the events table when `done`; `events` adds each
    day's calendar events as `events` (calendar_events)."""
    f = dates.due_date(dates.parse_due(frm, today)) if frm else today
    t = dates.due_date(dates.parse_due(to, today)) if to else None
    tasks = refs.read(store)
    body = build(tasks, today, f, t, q=q, projected=projected,
                 done=done_rows(store.events()) if done else None, files=set(store.artifact_counts()),
                 show_done=done)
    if events:
        cal = calendar_events(today, frm=body["from"], to=body["to"])
        for d in body["days"]:
            d["events"] = [e for e in cal["events"] if e["day"] == d["day"]]
    body["speech"] = speak(body)
    return body
