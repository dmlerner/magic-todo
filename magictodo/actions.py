"""Task writes: one function per thing a person does to a task, from any front end.

The HTTP routes (server.py) and the `todo` commands (cli.py) are thin wrappers around these
(docs/cli-parity.md): a route turns its body into the arguments, a command turns its flags into
the same arguments, and both call the same function. So a change made in the app and the same
change made with `todo` go through the same code.

Every action

- takes the store, the source (who is making the change: "web", "cli", "ha", ...; model.SOURCES)
  and plain values the way a person gives them: task names (an id or a title fragment,
  model.resolve), date words ("friday", "+3d", "none"; dates.parse_due), intervals ("3w"),
  None to clear;
- resolves, parses and validates, and runs ONE store transaction;
- returns `(data, events)`: `data` is exactly the JSON body the API sends back, `events` the
  events the transaction wrote, oldest first (the API sends their ids as X-Todo-Event).

add, edit, move and capture take the route's JSON body as a dict: those keys are the only
vocabulary (edit's is the PATCH /api/tasks/{name} fields, listed in EDIT_FIELDS). The rest take
their few values as arguments.

Errors (model.py): TodoError (bad input; API 400), NotFound (no such task or event; 404) and
Conflict (an ambiguous name, with `candidates`; already undone; changed since; 409). The CLI
prints `todo: <message>` and exits 1.

Pollers that already hold a transaction (keepsync, dispatch, the runner) call ops.py directly.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from . import capture as capture_mod
from . import chatwake, ops
from .dates import parse_due, parse_snooze
from .model import Conflict, TodoError, resolve
from .store import Store
from .timing import parse_minutes
from .views import today as _today

Result = tuple[Any, list[dict]]   # (the API's JSON body, the events written)


class _Unset:
    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = _Unset()   # "not given", where None means "clear" (complete's expect_due)


# --- values -------------------------------------------------------------------

def due_value(v: Any, td: dt.date) -> str | None:
    """A due expression as a person gives it ("friday", "+3d", "2026-11-20T09:00"). None, ""
    and "none" clear."""
    if v is None or (isinstance(v, str) and v.strip().lower() in ("", "none")):
        return None
    if not isinstance(v, str):
        raise TodoError(f"bad date {v!r}")
    return parse_due(v, td)


def moment(v: Any, td: dt.date) -> tuple[dt.date | None, str | None]:
    """When something happened: (the day, the exact moment when a timestamp was given). A
    timestamp without an offset is this machine's local time; a day is a due expression."""
    if not v:
        return None, None
    if isinstance(v, str) and "T" in v:
        try:
            when = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            raise TodoError(f"bad time {v!r}") from None
        when = when.astimezone()   # naive: local time here
        return when.date(), when.isoformat(timespec="seconds")
    day = due_value(v, td)
    return (dt.date.fromisoformat(day[:10]) if day else None), None


def minutes(v: Any) -> float | None:
    """A duration as a person gives it ("20m", "1h30m", 1.5, "none") -> minutes, or None."""
    try:
        return parse_minutes(v)
    except ValueError as e:
        raise TodoError(str(e)) from None


def _id(txn, name: str, prefer: str | None = None) -> str:
    return resolve(txn.tasks, str(name), prefer=prefer)["id"]


# --- add and edit -------------------------------------------------------------

ADD_FIELDS = ("title", "parent", "list", "due", "every", "from", "tags", "notes", "assignee",
              "assignee_cwd", "priority", "id", "blocked_by", "estimate", "notify_chat")


def add(store: Store, source: str, fields: dict, *, today: dt.date | None = None) -> Result:
    """A new task. `fields`: the body of POST /api/tasks (ADD_FIELDS): title, parent (a name),
    list, due, every (+ from: "due" to repeat from the due date), tags, notes, assignee,
    assignee_cwd, priority, id (the app's id for a task made offline), blocked_by (names),
    estimate (minutes, or "20m"; docs/timing.md), notify_chat (a chat that is told when it finishes,
    chatwake.py). Returns the task."""
    td = today or _today()
    f = fields
    repeat = ops.make_repeat(f.get("every"), f.get("from") == "due")
    with store.transaction(source) as txn:
        parent = _id(txn, f["parent"]) if f.get("parent") else None
        t = ops.add(txn, str(f.get("title") or ""), parent=parent, list=f.get("list"),
                    due=due_value(f.get("due"), td), repeat=repeat, tags=f.get("tags") or [],
                    notes=f.get("notes") or "", assignee=f.get("assignee"),
                    assignee_cwd=f.get("assignee_cwd"), priority=f.get("priority") or None,
                    today=td, tid=f.get("id"), estimate=minutes(f.get("estimate")))
        if f.get("blocked_by"):
            t = ops.edit(txn, t["id"], blocked_by=[_id(txn, b) for b in f["blocked_by"]])
        if f.get("notify_chat"):
            if chatwake.subscribe(txn, t["id"], f["notify_chat"]):
                txn.emit("edit", t["id"])
            t = txn.tasks[t["id"]]
    return t, txn.events


EDIT_FIELDS = ("title", "notes", "add_note", "list", "due", "hide_until", "every", "from", "tags",
               "add_tags", "remove_tags", "assignee", "assignee_cwd", "assignee_result", "parent",
               "priority", "blocked_by", "add_blocked_by", "remove_blocked_by", "estimate", "notify_chat")


def edit(store: Store, source: str, name: str, changes: dict, *, today: dt.date | None = None) -> Result:
    """Change a task. `changes`: the body of PATCH /api/tasks/{name}, keys from EDIT_FIELDS;
    None (or "") clears. title, notes (replaces them), add_note (appends a line), list, due and
    hide_until (date words), every (an interval; None stops repeating) and from ("due" or
    "completion"), tags (replaces) / add_tags / remove_tags, assignee ("claude" or None),
    assignee_cwd, assignee_result, parent (a name; None = top level), priority ("high", "low",
    None), blocked_by (names; replaces) / add_blocked_by / remove_blocked_by
    (docs/dependencies.md), estimate (minutes or "20m"; None clears; docs/timing.md), notify_chat (a
    chat told when it finishes, chatwake.py; None stops). Returns the task."""
    b = changes
    bad = set(b) - set(EDIT_FIELDS)
    if bad:
        raise TodoError(f"unknown fields: {', '.join(sorted(bad))}")
    td = today or _today()
    runs = store.runs() if b.get("notify_chat") else None   # what it already did is not news (chatwake)
    with store.transaction(source) as txn:
        t = resolve(txn.tasks, name)
        f: dict[str, Any] = {}
        for k in ("title", "notes", "list", "assignee", "assignee_cwd", "assignee_result"):
            if k in b:
                f[k] = b[k] if b[k] != "" or k in ("notes", "title") else None
        if "priority" in b:
            f["priority"] = b["priority"] or None
        if "estimate" in b:
            f["estimate"] = minutes(b["estimate"])
        if b.get("add_note"):
            base = f.get("notes", t["notes"])
            f["notes"] = (base + "\n" if base else "") + b["add_note"]
        if "due" in b:
            f["due"] = due_value(b["due"], td)
        if "hide_until" in b:
            h = due_value(b["hide_until"], td)
            f["hide_until"] = h[:10] if h else None
        if "every" in b:
            f["repeat"] = ops.make_repeat(b["every"], b.get("from") == "due") if b["every"] else None
        elif "from" in b:
            if not t["repeat"]:
                raise TodoError(f"{t['title']!r} doesn't repeat; set every too")
            f["repeat"] = {**t["repeat"], "from": "due" if b["from"] == "due" else "completion"}
        if "tags" in b or "add_tags" in b or "remove_tags" in b:
            drop = {x.lower() for x in b.get("remove_tags") or []}
            base = b["tags"] if "tags" in b else t["tags"]
            f["tags"] = [x for x in (base or []) + (b.get("add_tags") or []) if x.lower() not in drop]
        if "blocked_by" in b or "add_blocked_by" in b or "remove_blocked_by" in b:
            drop = {_id(txn, x) for x in b.get("remove_blocked_by") or []}
            base = b["blocked_by"] if "blocked_by" in b else t.get("blocked_by")
            add_ = [_id(txn, x) for x in [*(base or []), *(b.get("add_blocked_by") or [])]]
            f["blocked_by"] = [x for x in add_ if x not in drop]
        if not f and "parent" not in b and "notify_chat" not in b:
            raise TodoError("nothing to change")
        if f.get("assignee") == "claude" and t["assignee"] != "claude" and t["status"] == "done":
            # Claude never starts a done task, so this assignment would do nothing, silently (a timer
            # assigned a subtask ticked with its parent days before, MTD-vql7id).
            raise Conflict(f"{t['title']!r} is done, so Claude would never start it: "
                           f"`todo again {t['id']}` reopens it and gives it to Claude")
        if f:
            t = ops.edit(txn, t["id"], today=td, **f)
        if "notify_chat" in b:
            if chatwake.subscribe(txn, t["id"], b["notify_chat"] or None, runs):
                txn.emit("edit", t["id"])
            t = txn.tasks[t["id"]]
        if "parent" in b:
            t = ops.move(txn, t["id"], _id(txn, b["parent"]) if b["parent"] else None)
    return t, txn.events


# --- completing, snoozing, archiving -------------------------------------------

def complete(store: Store, source: str, name: str, *, at: Any = None, expect_due: Any = UNSET,
             took: Any = None, today: dt.date | None = None) -> Result:
    """Tick a task (a repeating one is rescheduled from `at`, default today). `at`: a day ("2026-11-10",
    "yesterday") or a timestamp (the moment of a tick the app queued offline). `expect_due`: the
    due date the caller saw; Conflict when the task repeats and its due date has moved since
    (ticked in Keep meanwhile). `took`: how long it took (minutes or "20m"; else a running timer
    measures it; docs/timing.md). Returns the task."""
    td = today or _today()
    day, stamp = moment(at, td)
    took_min = minutes(took)
    with store.transaction(source) as txn:
        t = resolve(txn.tasks, name, prefer="open")
        if expect_due is not UNSET and t["repeat"] and t["due"] != expect_due:
            raise Conflict(f"{t['title']!r} changed since: now due {t['due'] or 'never'}")
        t = ops.complete(txn, t["id"], at=day, today=td, stamp=stamp,
                         took_s=None if took_min is None else took_min * 60)
    return t, txn.events


def undo(store: Store, source: str, name: str) -> Result:
    """Undo the task's last completion. Returns the task."""
    events = store.events()
    with store.transaction(source) as txn:
        t = ops.undo(txn, _id(txn, name, prefer="done"), events)
    return t, txn.events


def snooze(store: Store, source: str, name: str, until: Any = None, *, today: dt.date | None = None) -> Result:
    """Snooze: hide it until `until` (a day word; default tomorrow). Its due date stays.
    Returns the task (hide_until is the day it comes back)."""
    td = today or _today()
    if until is not None and not isinstance(until, str):
        raise TodoError(f"bad date {until!r}")
    day = parse_snooze(until, td)
    with store.transaction(source) as txn:
        t = ops.snooze(txn, _id(txn, name, prefer="open"), day, today=td)
    return t, txn.events


def unsnooze(store: Store, source: str, name: str) -> Result:
    """Undo the task's last snooze. Returns the task."""
    events = store.events()
    with store.transaction(source) as txn:
        t = ops.unsnooze(txn, _id(txn, name), events)
    return t, txn.events


def archive(store: Store, source: str, name: str) -> Result:
    """Archive a task and its subtasks (nothing is ever deleted). Returns the task."""
    with store.transaction(source) as txn:
        t = ops.archive(txn, _id(txn, name))
    return t, txn.events


def unarchive(store: Store, source: str, name: str) -> Result:
    """Bring back an archived task and what was archived with it. Returns the task."""
    with store.transaction(source) as txn:
        t = ops.unarchive(txn, _id(txn, name))
    return t, txn.events


# --- order -------------------------------------------------------------------

MOVE_FIELDS = ("parent", "before", "after", "last", "list")


def move(store: Store, source: str, name: str, where: dict, *, today: dt.date | None = None) -> Result:
    """Move a task. `where`: the body of POST /api/tasks/{name}/move (MOVE_FIELDS).
    {"parent": a name, or None for the top level} re-parents; with "list" too (at the top level)
    it also goes into that list. {"before": name} / {"after": name} puts it next to that task, in
    hand order (ops.place). {"last": true, "parent"?, "list"?} puts it at the end of a group
    (default: its own). Returns the task."""
    if not {"parent", "before", "after", "last"} & set(where):
        raise TodoError("send parent (an id, or null for the top level), before, after or last")
    td = today or _today()
    with store.transaction(source) as txn:
        t = resolve(txn.tasks, name)
        parent = _id(txn, where["parent"]) if where.get("parent") else None
        if where.get("before") or where.get("after"):
            key = "before" if where.get("before") else "after"
            t = ops.place(txn, t["id"], **{key: _id(txn, where[key])})
        elif where.get("last"):
            t = ops.place(txn, t["id"], parent=parent if "parent" in where else t["parent"],
                          list=where["list"] if "list" in where else t["list"])
        else:
            t = ops.move(txn, t["id"], parent)
            if "list" in where and parent is None:
                t = ops.edit(txn, t["id"], today=td, list=where["list"] or None)
    return t, txn.events


def unorder(store: Store, source: str, *, parent: str | None = None, list: str | None = None) -> Result:
    """Drop the hand order of a group: the subtasks of `parent` (a name), or else the top level
    of `list` (None: no list, the Inbox). Back to due-date order. Returns {"tasks": the group}."""
    with store.transaction(source) as txn:
        pid = _id(txn, parent) if parent else None
        group = ops.unorder(txn, parent=pid, list=list or None)
    return {"tasks": group}, txn.events


def revert(store: Store, source: str, eid: str) -> Result:
    """Undo one event by its id (a move, a "Sort by due", an edit): each field it changed goes
    back unless it has changed again since (listed in `skipped`). NotFound for no such event,
    Conflict when it is already undone. Returns {"reverts", "skipped", "task"}."""
    from . import refs   # refs imports savedviews; kept out of this module's import time
    events = store.events()
    with store.transaction(source) as txn:
        ev = next((e for e in events if e["id"] == eid), None)
        flip, skipped = None, []
        if ev and ev["op"] in ops.HIDE_OPS:
            # Hide is a ref_state row, not a task field: put it back only if it still holds what the event
            # left there (as _revert does for fields); a task gone since has nothing to show again.
            ref, left = ev.get("ref") or f"task:{ev['task']}", ev["op"] == "hide"
            if ev["task"] in txn.tasks and (ev["task"] in refs.hidden_ids(store, "task")) == left:
                flip = (ref, not left)
            else:
                skipped.append({"task": ev["task"], "title": (txn.tasks.get(ev["task"]) or {}).get("title", ""),
                                "field": "hidden"})
        res = ops.revert_event(txn, events, eid, skipped=skipped)
        if flip:
            refs.set_state(store, flip[0], hidden=flip[1], source=source, log=False)
    return ({"reverts": res["events"], "skipped": res["skipped"],
             "task": txn.tasks.get(res["task"]) if res["task"] else None}, txn.events)


# --- Claude jobs: answer, run again, model -------------------------------------

NEEDS_ALEX = "needs-alex"


def answer(store: Store, source: str, name: str, text: str, *, today: dt.date | None = None) -> Result:
    """Alex's answer to a task Claude handed back: a "[day Alex] text" line goes on the notes,
    the task goes to Claude, and the needs-alex tag comes off. todo-dispatch starts a fresh
    cycle. Returns the task."""
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise TodoError("an answer needs text")
    td = today or _today()
    with store.transaction(source) as txn:
        t = resolve(txn.tasks, name)
        note = f"[{td.isoformat()} Alex] {text}"
        t = ops.edit(txn, t["id"], today=td, assignee="claude",
                     notes=(t["notes"] + "\n" if t["notes"] else "") + note,
                     tags=[g for g in t["tags"] if g.lower() != NEEDS_ALEX])
    return t, txn.events


def run_again(store: Store, source: str, name: str, *, today: dt.date | None = None) -> Result:
    """A finished job, again: undo its completion (when it is done) and give it back to Claude,
    in one change. Returns the task."""
    td = today or _today()
    events = store.events()
    t = resolve(store.read(), name, prefer="done")
    live = any(r.get("task") == t["id"] and r.get("status") in ("starting", "running", "finishing")
               for r in store.runs().values())
    if t["status"] != "done" and t.get("assignee") == "claude" and not live:
        # Open and still Claude's, but its run gave up (handed back, stopped): the dispatcher only
        # starts a new cycle on a new assignment to claude (dispatch.assign_seq), so unassign in a
        # change of its own first. One transaction would net out to no assignee change at all.
        with store.transaction(source) as txn:
            ops.edit(txn, t["id"], today=td, assignee=None)
    with store.transaction(source) as txn:
        t = resolve(txn.tasks, t["id"], prefer="done")
        if t["status"] == "done":
            ops.undo(txn, t["id"], events)
        t = ops.edit(txn, t["id"], today=td, assignee="claude",
                     tags=[g for g in txn.tasks[t["id"]]["tags"] if g.lower() != NEEDS_ALEX])
    return t, txn.events


def set_model(store: Store, source: str, name: str, model: str | None, *, today: dt.date | None = None) -> Result:
    """The model a Claude job runs on: swaps the task's `model:X` tag. `model` None, "" or
    "default" clears it (the worker model). Returns the task."""
    m = (model or "").strip()
    m = "" if m.lower() in ("none", "default") else m
    td = today or _today()
    with store.transaction(source) as txn:
        t = resolve(txn.tasks, name)
        tags = [g for g in t["tags"] if not g.lower().startswith("model:")] + ([f"model:{m}"] if m else [])
        if tags != t["tags"]:
            t = ops.edit(txn, t["id"], today=td, tags=tags)
    return t, txn.events


# --- capture -----------------------------------------------------------------

CAPTURE_FIELDS = ("text", "parent", "list", "due", "assignee", "assignee_cwd", "priority", "id", "time", "tags",
                  "every", "typed")


def capture(store: Store, source: str, fields: dict, *, today: dt.date | None = None) -> Result:
    """Save what was typed or said as a task at once, exactly as typed (capture.py). `fields`:
    the body of POST /api/capture (CAPTURE_FIELDS): text, parent (a name), list, due, assignee,
    assignee_cwd, priority, id (the app's task id), time (when it was typed), tags (a list), every (an
    interval), typed (the line as typed, when the app's Add box took terms out of text: UI 16). Returns
    the task."""
    td = today or _today()
    text = fields.get("text")
    if not isinstance(text, str) or not text.strip():
        raise TodoError("nothing to capture")
    lst = fields.get("list")
    if lst is not None and not isinstance(lst, str):
        raise TodoError("list must be a string")
    cwd = fields.get("assignee_cwd")
    if cwd is not None and not isinstance(cwd, str):
        raise TodoError("assignee_cwd must be a string")
    tags = fields.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
        raise TodoError("tags must be a list of strings")
    typed = fields.get("typed")
    if typed is not None and not isinstance(typed, str):
        raise TodoError("typed must be a string")
    when = moment(fields["time"], td)[1] if fields.get("time") is not None else None
    due = due_value(fields.get("due"), td) if fields.get("due") else None
    repeat = ops.make_repeat(fields["every"]) if fields.get("every") else None
    with store.transaction(source) as txn:
        parent = _id(txn, fields["parent"]) if fields.get("parent") else None
        t = capture_mod.save(txn, text, parent=parent, list=lst or None, due=due,
                             assignee=fields.get("assignee") or None, priority=fields.get("priority") or None,
                             tid=fields.get("id"), time=when, assignee_cwd=cwd or None,
                             tags=[x for x in tags if x.strip()], repeat=repeat, typed=typed)
    return t, txn.events
