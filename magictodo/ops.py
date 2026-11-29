"""Operations on tasks. Each takes an open Txn and emits exactly one event.

These are what the CLI, the server and the pollers call; nothing else should
change tasks.
"""

from __future__ import annotations

import datetime as dt

from . import model
from .dates import add_interval, due_date, due_time, join, parse_interval
from .model import Conflict, NotFound, TodoError, descendants, now_stamp
from .recur import hiding_after_move, next_due

ASSIGNEES = (None, "claude")


def _check_priority(p):
    if p not in model.PRIORITIES:
        raise TodoError(f"priority must be high, low or none, not {p!r}")


def _check_assignee(a):
    if a not in ASSIGNEES:
        raise TodoError(f"assignee must be 'claude' or none, not {a!r}")


def _check_estimate(v):
    """Minutes as a number (whole minutes stay whole), or None."""
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or v > 60 * 24 * 60:
        raise TodoError(f"estimate must be minutes (0 to 60 days), not {v!r}")
    return int(v) if float(v).is_integer() else round(float(v), 1)


def _check_parent(txn, tid: str | None, parent: str | None) -> None:
    if parent is None:
        return
    if parent not in txn.tasks:
        raise TodoError(f"no task {parent!r}")
    if tid is not None and (parent == tid or parent in {d["id"] for d in descendants(txn.tasks, tid)}):
        raise TodoError("a task cannot be moved under itself or its own subtask")


def _check_blocked_by(txn, tid: str, blocked_by) -> list[str]:
    """Validate a new blocked_by list: known ids, not itself, no loop. Returns it de-duplicated, in order."""
    if not isinstance(blocked_by, (list, tuple)):
        raise TodoError("blocked_by must be a list of task ids")
    out = []
    for b in blocked_by:
        if b not in txn.tasks:
            raise TodoError(f"no task {b!r} to wait on")
        if b == tid:
            raise TodoError("a task can't wait on itself")
        if b in out:
            continue
        if b not in (txn.tasks[tid].get("blocked_by") or []) and model.would_cycle(txn.tasks, tid, b):
            raise TodoError(f"{txn.tasks[b]['title']!r} already waits on {txn.tasks[tid]['title']!r}")
        out.append(b)
    return out


def make_repeat(every: str | None, from_due: bool = False) -> dict | None:
    if every is None:
        return None
    return {"every": parse_interval(every), "from": "due" if from_due else "completion"}


def add(txn, title: str, *, parent=None, list=None, due=None, repeat=None, tags=(),
        notes="", assignee=None, assignee_cwd=None, capture=None, priority=None, today: dt.date | None = None,
        tid: str | None = None, extra: dict | None = None, estimate=None) -> dict:
    """`extra`: fields outside model.FIELDS that go in the task's extra JSON (a chat's `chat`, chat.py).
    `tid`: the id the app chose for a task made offline (model.valid_id); a fresh one when it is
    taken, so the caller must use the returned task's id. A subtask Alex adds under Claude's work
    (a task given to Claude, or one of its steps) goes to Claude too (todo s66v); the steps a run
    adds to its own task (source "claude") stay plain, they are its progress bar."""
    title = title.strip()
    if not title:
        raise TodoError("a task needs a title")
    _check_assignee(assignee)
    _check_priority(priority)
    _check_parent(txn, None, parent)
    if assignee is None and parent and txn.source != "claude" and model.is_claudes(txn.tasks, parent):
        assignee = "claude"
    if repeat and due is None:
        due = (today or dt.date.today()).isoformat()  # a new chore is due now; the clock starts when it's done
    if parent and list is None:
        list = txn.tasks[parent]["list"]
    task = model.normalise({
        "id": tid if tid and model.valid_id(tid) and tid not in txn.tasks else model.new_id(txn.tasks),
        "title": title,
        "notes": notes or "",
        "parent": parent,
        "list": list,
        "tags": sorted(set(tags)),
        "due": due,
        "repeat": repeat,
        "created": now_stamp(),
        "assignee": assignee,
        "assignee_cwd": assignee_cwd,
        "capture": capture,
        "priority": priority,
        "estimate": _check_estimate(estimate),
        **(extra or {}),
    })
    txn.insert(task)
    txn.emit("add", task["id"], snapshot=dict(task))
    return task


def undone_ids(events: list[dict], op: str) -> set[str]:
    """Ids of events reversed by an `op` event (undo / unsnooze) or by a revert."""
    out = {e.get("undoes") for e in events if e["op"] == op}
    for e in events:
        if e["op"] == "revert":
            out.update(e.get("reverts") or [])
    return out


def complete(txn, tid: str, *, at: dt.date | None = None, today: dt.date | None = None,
             stamp: str | None = None, keep: frozenset[str] = frozenset(),
             took_s: float | None = None) -> dict:
    """Complete a task. A repeating task is rescheduled and reopened, never left done.
    `stamp`: the moment it was done, when known (a tick the app made offline and sent later).
    `keep`: open subtasks to leave open (Claude jobs still to run under a task Claude finished).
    `took_s`: how long it took, when someone said (docs/timing.md). Else a running timer
    (`started`, set by start()) gives it, and is cleared either way."""
    today = today or dt.date.today()
    task = txn.tasks[tid]
    if task["archived"]:
        raise TodoError(f"{task['title']!r} is archived")
    if task["status"] == "done":
        raise TodoError(f"{task['title']!r} is already done")
    completed_on = at or today
    # The stamp must agree with the completion day (MAGICTODO_TODAY can differ from the clock).
    if not stamp:
        stamp = now_stamp() if completed_on == dt.date.today() and not at else completed_on.isoformat()
    subs = [d for d in descendants(txn.tasks, tid) if not d["archived"] and d["id"] not in keep]
    timed = {}
    if took_s is not None:
        if took_s < 0:
            raise TodoError("a duration can't be negative")
        timed = {"took_s": round(took_s)}
    elif task.get("started"):
        began, ended = dt.datetime.fromisoformat(task["started"]), dt.datetime.fromisoformat(stamp)
        if began.tzinfo is None:
            began = began.astimezone()
        if ended.tzinfo is None:
            ended = ended.astimezone()
        secs = (ended - began).total_seconds()
        if 0 < secs <= MAX_TIMER_S:   # a timer left on overnight measures nothing
            timed = {"took_s": round(secs), "timer": True}
    if task.get("started"):
        txn.set(tid, started=None)
    if task["repeat"]:
        due = next_due(task["repeat"], task["due"], completed_on, today)
        txn.set(tid, due=due, hide_until=due[:10], status="open", completed=stamp)
        for d in subs:
            if d["status"] == "done":
                txn.set(d["id"], status="open", completed=None)
    else:
        txn.set(tid, status="done", completed=stamp)
        for d in subs:
            if d["status"] == "open":
                txn.set(d["id"], status="done", completed=stamp)
    applied = apply_review(txn, task, today) if task.get("review") else None
    # Whatever waited on it stops waiting (a repeating task reopens, so open/done can't say it).
    # Same event, so undo puts the dependencies back.
    for d in list(txn.tasks.values()):
        if tid in (d.get("blocked_by") or []):
            txn.set(d["id"], blocked_by=[b for b in d["blocked_by"] if b != tid])
    txn.emit("done", tid, completed_on=completed_on.isoformat(), **timed,
             **({"review_applied": applied} if applied else {}))
    return txn.tasks[tid]


# A weekly review suggestion (bin/todo-review, docs/review.md) is a task with a `review` field:
# {"op": "every" | "archive" | "due" | "someday", "task": ID, "every": "5w" | "due": "YYYY-MM-DD"}.
# Ticking it applies the change in the same event, so undoing the tick undoes the change too.
REVIEW_OPS = ("every", "archive", "due", "someday")


def check_review(txn, action: dict, today: dt.date | None = None) -> dict:
    """A validated, normalised review action; TodoError when it can't be applied."""
    op, target = action.get("op"), action.get("task")
    if op not in REVIEW_OPS:
        raise TodoError(f"unknown review op {op!r}")
    if target not in txn.tasks:
        raise NotFound(f"no task {target!r}")
    out = {"op": op, "task": target}
    if op == "every":
        if not txn.tasks[target]["repeat"]:
            raise TodoError(f"{txn.tasks[target]['title']!r} does not repeat")
        out["every"] = parse_interval(str(action.get("every") or ""))
    elif op == "due":
        d = dt.date.fromisoformat(str(action.get("due") or ""))
        if d < (today or dt.date.today()):
            raise TodoError(f"{d} is in the past")
        out["due"] = d.isoformat()
    elif op == "someday" and txn.tasks[target]["repeat"]:
        raise TodoError(f"{txn.tasks[target]['title']!r} repeats: change its interval or archive it")
    return out


def apply_review(txn, review_task: dict, today: dt.date | None = None) -> str:
    """Apply a ticked review suggestion. Returns what happened (also kept on the done event)."""
    try:
        a = check_review(txn, review_task["review"], today)
    except (TodoError, ValueError) as e:
        return f"nothing changed: {e}"
    t = txn.tasks[a["task"]]
    if t["archived"]:
        return f"nothing changed: {t['title']!r} is archived already"
    if a["op"] == "archive":
        _archive_tree(txn, t["id"])
        return f"archived {t['title']!r}"
    if t["status"] == "done" and not t["repeat"]:
        return f"nothing changed: {t['title']!r} is done already"
    if a["op"] == "every":
        _set_fields(txn, t["id"], today=today, repeat={**t["repeat"], "every": a["every"]})
        return f"{t['title']!r} now repeats every {a['every']}"
    if a["op"] == "due":
        _set_fields(txn, t["id"], today=today, due=join(dt.date.fromisoformat(a["due"]), due_time(t["due"])))
        return f"{t['title']!r} now due {a['due']}"
    _set_fields(txn, t["id"], today=today, priority="low", due=None, hide_until=None)   # someday
    return f"{t['title']!r} moved to Someday, no due date"


MAX_TIMER_S = 12 * 3600


def start(txn, tid: str) -> dict:
    """Start the timer on a task Alex is about to do: completing it records how long it took."""
    task = txn.tasks[tid]
    if task["status"] != "open" or task["archived"]:
        raise TodoError(f"{task['title']!r} isn't open")
    txn.set(tid, started=now_stamp())
    txn.emit("start", tid)
    return task


def stop(txn, tid: str) -> dict:
    """Drop a running timer without completing the task."""
    task = txn.tasks[tid]
    if not task.get("started"):
        raise TodoError(f"{task['title']!r} has no timer running")
    txn.set(tid, started=None)
    txn.emit("stop", tid)
    return task


def took(txn, tid: str, events: list[dict], seconds: float) -> dict:
    """Say how long the last completion of a task took (after the fact: the app's "How long?").
    A newer report for the same completion replaces an older one."""
    if seconds is None or seconds < 0:
        raise TodoError("give how long it took, like 20m")
    done = completions(events, tid)
    if not done:
        raise TodoError(f"{txn.tasks[tid]['title']!r} hasn't been done yet")
    txn.emit("took", tid, took_s=round(seconds), for_event=done[-1]["event"])
    return txn.tasks[tid]


def undo(txn, tid: str, events: list[dict]) -> dict:
    """Reverse the most recent completion of a task that hasn't been undone already."""
    undone = undone_ids(events, "undo")
    dones = [e for e in events if e["op"] == "done" and e["task"] == tid and e["id"] not in undone]
    if not dones:
        raise TodoError(f"{txn.tasks[tid]['title']!r} has no completion to undo")
    ev = dones[-1]
    for t, fields in ev["changes"].items():
        if t in txn.tasks:
            txn.set(t, **{k: old for k, (old, _new) in fields.items()})
    txn.emit("undo", tid, undoes=ev["id"])
    return txn.tasks[tid]


def snooze(txn, tid: str, until: dt.date, *, today: dt.date | None = None) -> dict:
    """Snooze: keep the task out of every list until `until`, without completing it.

    Only hide_until changes. The due date stays, so the task comes back late, and a repeating
    task done after that still gets next due = completion + interval. Subtasks are hidden
    along with it (views treat a hidden ancestor as hiding them)."""
    today = today or dt.date.today()
    task = txn.tasks[tid]
    if task["archived"]:
        raise TodoError(f"{task['title']!r} is archived")
    if task["status"] == "done":
        raise TodoError(f"{task['title']!r} is done; nothing to snooze")
    if until <= today:
        raise TodoError("a snooze has to end after today")
    txn.set(tid, hide_until=until.isoformat())
    txn.emit("snooze", tid, until=until.isoformat())
    return txn.tasks[tid]


def unsnooze(txn, tid: str, events: list[dict]) -> dict:
    """Reverse the task's most recent snooze that hasn't been reversed: hide_until goes back."""
    undone = undone_ids(events, "unsnooze")
    snoozes = [e for e in events if e["op"] == "snooze" and e["task"] == tid and e["id"] not in undone]
    if not snoozes:
        raise TodoError(f"{txn.tasks[tid]['title']!r} has no snooze to undo")
    ev = snoozes[-1]
    change = ev["changes"].get(tid, {}).get("hide_until")
    if change:  # a snooze to the day it was already hidden until changed nothing
        txn.set(tid, hide_until=change[0])
    txn.emit("unsnooze", tid, undoes=ev["id"])
    return txn.tasks[tid]


def _rescheduled(task: dict, repeat: dict | None, today: dt.date) -> dict:
    """Due/hide_until for a repeating task whose interval just changed.

    With from=completion and a recorded completion, the new interval counts from that
    completion, as if it had been the interval all along. Otherwise nothing moves.
    """
    old = task["repeat"]
    if not (old and repeat and task["completed"]) or repeat.get("from", "completion") != "completion":
        return {}
    if repeat["every"] == old["every"]:
        return {}
    d = add_interval(due_date(task["completed"]), repeat["every"])
    return {"due": join(d, due_time(task["due"])), "hide_until": max(d, today).isoformat()}


def edit(txn, tid: str, *, today: dt.date | None = None, **fields) -> dict:
    """Set fields. Keys: title notes list due hide_until repeat tags assignee
    assignee_cwd assignee_result priority blocked_by. (Use move() to change parent.)

    Changing a from=completion task's interval reschedules it from its last
    completion, unless due is set in the same edit."""
    _set_fields(txn, tid, today=today, **fields)
    txn.emit("edit", tid)
    return txn.tasks[tid]


def _set_fields(txn, tid: str, *, today: dt.date | None = None, **fields) -> None:
    """edit() without its event, so another op (a review suggestion's tick) can fold an edit into its own."""
    allowed = {"title", "notes", "list", "due", "hide_until", "repeat", "tags",
               "assignee", "assignee_cwd", "assignee_result", "priority", "blocked_by", "estimate"}
    bad = set(fields) - allowed
    if bad:
        raise TodoError(f"cannot edit {', '.join(sorted(bad))}")
    if "title" in fields:
        fields["title"] = fields["title"].strip()
        if not fields["title"]:
            raise TodoError("a task needs a title")
    if "assignee" in fields:
        _check_assignee(fields["assignee"])
    if "priority" in fields:
        _check_priority(fields["priority"])
    if "tags" in fields:
        fields["tags"] = sorted(set(fields["tags"]))
    if "blocked_by" in fields:
        fields["blocked_by"] = _check_blocked_by(txn, tid, fields["blocked_by"] or [])
    if "estimate" in fields:
        fields["estimate"] = _check_estimate(fields["estimate"])
    if "list" in fields and txn.tasks[tid]["parent"] is None and (fields["list"] or None) != (txn.tasks[tid]["list"] or None):
        fields["position"] = None   # its place was among the old list's tasks
    if "repeat" in fields and "due" not in fields:
        moved = _rescheduled(txn.tasks[tid], fields["repeat"], today or dt.date.today())
        if fields["repeat"] and txn.tasks[tid]["due"] is None:
            # As in add(): a chore that starts repeating with no date is due now (a captured
            # "clean the gutters every 3 weeks" is tidied with an edit, and must reach the lists).
            moved = {"due": (today or dt.date.today()).isoformat()}
        fields = {**moved, **fields} if "hide_until" in fields else {**fields, **moved}
    if "due" in fields and "hide_until" not in fields:
        t = txn.tasks[tid]
        h = hiding_after_move(t["hide_until"], t["due"], fields["due"], today or dt.date.today())
        if h != t["hide_until"]:
            fields["hide_until"] = h    # the hiding follows the date (design-calendar-filters.md s.5)
    txn.set(tid, **fields)


def move(txn, tid: str, parent: str | None) -> dict:
    """Re-parent. A task that changes parent loses its manual position (it was a place among
    its old siblings), so it goes to the end of a hand-ordered group, or by due date."""
    _check_parent(txn, tid, parent)
    if txn.tasks[tid]["parent"] != parent:
        txn.set(tid, parent=parent, position=None)
    txn.emit("move", tid)
    return txn.tasks[tid]


def place(txn, tid: str, *, before: str | None = None, after: str | None = None,
          parent: str | None = None, list: str | None = None) -> dict:
    """Put a task at a spot in a hand-ordered group of siblings (drag and drop).

    With `before` or `after` (a task id), the task goes next to that task, under its parent
    (and, at the top level, into its list). Otherwise it goes to the end of the subtasks of
    `parent`, or of the top level of `list`. The group it lands in becomes hand-ordered: every
    task in it gets a position. Usually only the moved task changes (it takes a position
    between its new neighbours); when there is no room, or the group had no order yet, the
    whole group is numbered 1, 2, 3... in its current order. One "move" event."""
    anchor = before or after
    if before and after:
        raise TodoError("give before or after, not both")
    if anchor:
        if anchor not in txn.tasks:
            raise TodoError(f"no task {anchor!r}")
        if anchor == tid:
            raise TodoError("a task cannot be placed next to itself")
        a = txn.tasks[anchor]
        parent, list = a["parent"], (a["list"] if a["parent"] is None else txn.tasks[tid]["list"])
    _check_parent(txn, tid, parent)
    task = txn.tasks[tid]
    if task["archived"]:
        raise TodoError(f"{task['title']!r} is archived")
    if parent is None and (task["list"] or None) != (list or None):
        txn.set(tid, list=list or None)
    if task["parent"] != parent:
        txn.set(tid, parent=parent, position=None)
    group = [t for t in model.sibling_group(txn.tasks, parent, list) if t["id"] != tid]
    i = len(group) if not anchor else [t["id"] for t in group].index(anchor) + (1 if after else 0)
    prev, nxt = (group[i - 1] if i > 0 else None), (group[i] if i < len(group) else None)
    if all(t.get("position") is not None for t in group):
        lo = prev["position"] if prev else (nxt["position"] - 2 if nxt else 0)
        hi = nxt["position"] if nxt else lo + 2
        mid = (lo + hi) / 2
        if lo < mid < hi and abs(hi - lo) > 1e-6:
            txn.set(tid, position=int(mid) if float(mid).is_integer() else mid)
            txn.emit("move", tid)
            return txn.tasks[tid]
    order = [*group[:i], task, *group[i:]]
    for n, t in enumerate(order, 1):
        txn.set(t["id"], position=n)
    txn.emit("move", tid)
    return txn.tasks[tid]


def unorder(txn, *, parent: str | None = None, list: str | None = None) -> list[dict]:
    """Drop the hand order of a group of siblings (back to due-date order). One "move" event,
    on the parent (or with no task, for a list's top level). Returns the group."""
    if parent is not None and parent not in txn.tasks:
        raise TodoError(f"no task {parent!r}")
    group = model.sibling_group(txn.tasks, parent, list)
    for t in group:
        txn.set(t["id"], position=None)
    txn.emit("move", parent, **({} if parent else {"list": list or None}))
    return group


def archive(txn, tid: str) -> dict:
    """Archive a task and its subtasks. Nothing is ever deleted."""
    _archive_tree(txn, tid)
    txn.emit("archive", tid)
    return txn.tasks[tid]


def _archive_tree(txn, tid: str) -> None:
    stamp = now_stamp()
    for t in [txn.tasks[tid], *descendants(txn.tasks, tid)]:
        if not t["archived"]:
            txn.set(t["id"], archived=stamp)


def unarchive(txn, tid: str) -> dict:
    stamp = txn.tasks[tid]["archived"]
    if not stamp:
        raise TodoError(f"{txn.tasks[tid]['title']!r} is not archived")
    for t in [txn.tasks[tid], *descendants(txn.tasks, tid)]:
        if t["archived"] == stamp:  # only what was archived along with it
            txn.set(t["id"], archived=None)
    txn.emit("unarchive", tid)
    return txn.tasks[tid]


def completions(events: list[dict], tid: str) -> list[dict]:
    """Completion history of a task, oldest first, without undone ones."""
    undone = undone_ids(events, "undo")
    return [
        {"completed_on": e["completed_on"], "time": e["time"], "source": e["source"], "event": e["id"]}
        for e in events
        if e["op"] == "done" and e["task"] == tid and e["id"] not in undone
    ]


# Events refs.set_state writes when a task is hidden or shown again (Panes F5); no task field changes.
HIDE_OPS = ("hide", "unhide")

# Fields a revert leaves alone: capture is bookkeeping about where a task came from.
REVERT_SKIP = {"capture"}


def revert_event(txn, events: list[dict], eid: str, *, skipped: list[dict] | None = None) -> dict:
    """Undo one event (the app's Undo after a drag, a bulk move or "Sort by due") and emit the
    "revert" event. Each field goes back to its value before the event, but only if it still
    holds what the event left there; a field changed since is left alone and reported. A task
    the event added is archived (nothing is deleted). Returns {"events", "skipped", "task"}.

    A hide / unhide event changes no task field (Hide lives in ref_state): the caller flips the
    ref back itself (actions.revert) and passes in `skipped` what it could not."""
    ev = next((e for e in events if e["id"] == eid), None)
    if ev is None:
        raise NotFound(f"no event {eid!r}")
    if ev["op"] in ("revert", "undo", "unsnooze"):
        raise Conflict("that change was itself an undo; make the change again instead")
    if eid in undone_ids(events, "revert") or eid in undone_ids(events, "undo") \
            or eid in undone_ids(events, "unsnooze"):
        raise Conflict("already undone")
    res = _revert(txn, [ev])
    res["skipped"] += skipped or []
    txn.emit("revert",ev.get("task"), reverts=res["events"], skipped=res["skipped"])
    return {**res, "task": ev.get("task")}


def _revert(txn, evs: list[dict]) -> dict:
    net: dict[tuple[str, str], list] = {}
    added = []
    for e in evs:
        if e["op"] == "add":
            added.append(e["task"])
        for t, fields in e.get("changes", {}).items():
            for k, (old, new) in fields.items():
                if k in REVERT_SKIP:
                    continue
                if (t, k) in net:
                    net[(t, k)][1] = new
                else:
                    net[(t, k)] = [old, new]
    skipped = []
    for (t, k), (old, new) in net.items():
        if t not in txn.tasks or t in added:
            continue
        if txn.tasks[t].get(k) == new:
            txn.set(t, **{k: old})
        else:
            skipped.append({"task": t, "title": txn.tasks[t]["title"], "field": k})
    stamp = now_stamp()
    for t in added:
        if t in txn.tasks and not txn.tasks[t]["archived"]:
            txn.set(t, archived=stamp)
    return {"events": [e["id"] for e in evs], "skipped": skipped}
