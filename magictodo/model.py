"""The task record, the tree helpers and name resolution."""

from __future__ import annotations

import datetime as dt
import secrets

from .dates import due_date

# Crockford base32, lower case: no i, l, o, u.
ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
ID_LEN = 4

# "housekeeper": a tick or a line in the housekeeper's Keep note (not Alex; never sent to todo-nl).
SOURCES = ("cli", "web", "keep", "nl", "claude", "ha", "housekeeper", "android", "watch", "test")

FIELDS = {
    "id": None,
    "title": "",
    "notes": "",
    "parent": None,
    "list": None,
    "tags": [],
    "due": None,          # "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM"
    "hide_until": None,   # "YYYY-MM-DD": out of the default and due views before this day
    "repeat": None,       # {"every": "3w", "from": "completion" | "due"}
    "status": "open",     # open | done
    "created": None,
    "completed": None,    # last completion (kept on a repeating task after it reopens)
    "archived": None,     # timestamp; archived tasks are out of every view but --all
    "assignee": None,     # None or "claude"
    "assignee_cwd": None,
    "assignee_result": None,
    "capture": None,      # set on a task made by capture (/api/capture, Keep, voice): magictodo/capture.py
    "priority": None,     # "high" (Important), "low" (Someday) or None: PRIORITIES, sort_key
    "position": None,     # number: manual order among its siblings (drag and drop, `todo move --before`);
                          # None = by due date. See ops.place().
    "blocked_by": [],     # ids of tasks to finish first (docs/dependencies.md); completing one drops it
    "estimate": None,     # minutes of work someone expects it to take (docs/timing.md); None = no guess
    "started": None,      # timestamp Alex pressed Start (todo start); completing records how long it took
}


PRIORITIES = (None, "high", "low")


def priority_rank(priority) -> int:
    """0 for high, 1 for none, 2 for low: the order priority gives (high first, someday last)."""
    return {"high": 0, "low": 2}.get(priority, 1)


class TodoError(Exception):
    """A user-facing error: something the person asked for can't be done as asked. The CLI
    prints `todo: <message>` and exits 1; the API answers 400 (server.error_response). The
    subclasses say why, so a front end can tell them apart without reading the message."""

    def __init__(self, message: str, candidates: list[dict] | None = None):
        super().__init__(message)
        self.candidates = candidates or []


class NotFound(TodoError):
    """What it names doesn't exist: no task matches the name, no such event (API: 404)."""


class Conflict(TodoError):
    """It exists, but its state stops this: the name matches several tasks (`candidates`
    holds them), the event is already undone, the due date changed since (API: 409)."""


def now_stamp(now: dt.datetime | None = None) -> str:
    return (now or dt.datetime.now()).astimezone().isoformat(timespec="seconds")


def valid_id(tid) -> bool:
    """An id in the shape new_id makes (the app makes its own for tasks created offline)."""
    return isinstance(tid, str) and len(tid) == ID_LEN and all(c in ID_ALPHABET for c in tid)


def new_id(existing) -> str:
    while True:
        tid = "".join(secrets.choice(ID_ALPHABET) for _ in range(ID_LEN))
        if tid not in existing:
            return tid


def normalise(task: dict) -> dict:
    """Fill in any missing fields with defaults (copies list defaults)."""
    out = {}
    for k, default in FIELDS.items():
        v = task.get(k, default)
        out[k] = list(v) if isinstance(v, list) else v
    for k, v in task.items():  # keep unknown fields rather than drop data
        out.setdefault(k, v)
    return out


# --- tree -------------------------------------------------------------------

def children(tasks: dict, tid: str | None) -> list[dict]:
    return [t for t in tasks.values() if t["parent"] == tid]


def descendants(tasks: dict, tid: str) -> list[dict]:
    out, stack = [], [tid]
    while stack:
        for c in children(tasks, stack.pop()):
            out.append(c)
            stack.append(c["id"])
    return out


def ancestors(tasks: dict, tid: str) -> list[dict]:
    out, seen = [], set()
    p = tasks[tid]["parent"]
    while p and p in tasks and p not in seen:
        seen.add(p)
        out.append(tasks[p])
        p = tasks[p]["parent"]
    return out


def path_title(tasks: dict, tid: str) -> str:
    return " > ".join(t["title"] for t in reversed(ancestors(tasks, tid)))


def is_hidden(task: dict, today: dt.date) -> bool:
    h = due_date(task.get("hide_until"))
    return h is not None and h > today


def out_of_sight(tasks: dict, tid: str) -> bool:
    """Hidden with Hide (refs.read sets `hidden`), itself or through an ancestor: out of every list until
    unhidden (docs/design-panes.md 4.5). Not is_hidden (Snooze), and not what dispatch asks: Hide never
    changes what Claude runs."""
    return any(t.get("hidden") for t in [tasks[tid], *ancestors(tasks, tid)])


def open_blockers(tasks: dict, tid: str) -> list[dict]:
    """The tasks in this one's blocked_by that still block it: they exist, are open and not archived."""
    out = []
    for b in tasks[tid].get("blocked_by") or []:
        t = tasks.get(b)
        if t and t["status"] == "open" and not t["archived"]:
            out.append(t)
    return out


def is_blocked(tasks: dict, tid: str) -> bool:
    """Waiting on another task: it or an ancestor has an open blocker."""
    return any(open_blockers(tasks, t["id"]) for t in [tasks[tid], *ancestors(tasks, tid)])


def blocking(tasks: dict, tid: str) -> list[dict]:
    """Open, unarchived tasks that list this one in their blocked_by."""
    return [t for t in tasks.values()
            if tid in (t.get("blocked_by") or []) and t["status"] == "open" and not t["archived"]]


def would_cycle(tasks: dict, tid: str, blocker: str) -> bool:
    """True if `tid` blocked by `blocker` closes a loop (blocker already waits on tid, directly or not)."""
    seen, stack = set(), [blocker]
    while stack:
        cur = stack.pop()
        if cur == tid:
            return True
        if cur in seen or cur not in tasks:
            continue
        seen.add(cur)
        stack.extend(tasks[cur].get("blocked_by") or [])
    return False


def is_active(tasks: dict, tid: str, today: dt.date) -> bool:
    """Open, not archived, not hidden, and the same holds for every ancestor."""
    for t in [tasks[tid], *ancestors(tasks, tid)]:
        if t["status"] != "open" or t["archived"] or is_hidden(t, today):
            return False
    return True


def is_runnable(tasks: dict, tid: str, today: dt.date) -> bool:
    """What Claude may start: like is_active, but a done ancestor does not stop it. A subtask
    assigned to Claude under a finished task is a follow-up Alex wants done (todo task zbv7)."""
    t = tasks[tid]
    if t["status"] != "open" or t["archived"] or is_hidden(t, today):
        return False
    if is_blocked(tasks, tid):   # waits for its blockers to be done (docs/dependencies.md)
        return False
    return not any(a["archived"] or is_hidden(a, today) for a in ancestors(tasks, tid))


def is_due(tasks: dict, tid: str, today: dt.date) -> bool:
    d = due_date(tasks[tid]["due"])
    return d is not None and d <= today and is_active(tasks, tid, today)


def is_claudes(tasks: dict, tid: str) -> bool:
    """Claude's work, not Alex's: assigned to Claude, or under a task that is (the subtasks a
    run adds as its progress bar). Kept off Alex's chore lists (Keep note, summary/HA)."""
    return any(t["assignee"] == "claude" for t in [tasks[tid], *ancestors(tasks, tid)])


def sort_key(task: dict):
    """Order among siblings: manual position first (tasks without one after those with one),
    then priority (important first, someday last), then by due date, then oldest first."""
    pos = task.get("position")
    return (pos is None, pos or 0, priority_rank(task.get("priority")),
            task["due"] is None, task["due"] or "", task["created"] or "")


def sibling_group(tasks: dict, parent: str | None, list_: str | None) -> list[dict]:
    """The tasks a position orders: the subtasks of `parent`, or the top-level tasks of a list
    (each list is ordered on its own). Archived tasks are left out. In sibling order."""
    if parent is not None:
        out = [t for t in tasks.values() if t["parent"] == parent]
    else:
        out = [t for t in tasks.values() if t["parent"] is None and (t["list"] or None) == (list_ or None)]
    return sorted((t for t in out if not t["archived"]), key=sort_key)


# --- naming -----------------------------------------------------------------

def resolve(tasks: dict, name: str, prefer: str | None = None) -> dict:
    """Find one task by id or by a unique case-insensitive title fragment.

    An exact id wins (archived tasks included). Otherwise non-archived tasks are
    searched: an exact title match, then a fragment match. If several match and
    `prefer` ("open" / "done") narrows them to one, that one is used.
    """
    key = name.strip().lower()
    if not key:
        raise NotFound("empty task name")
    if key in tasks:
        return tasks[key]
    live = [t for t in tasks.values() if not t["archived"]]
    for matches in (
        [t for t in live if t["title"].lower() == key],
        [t for t in live if key in t["title"].lower()],
    ):
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            if prefer:
                narrowed = [t for t in matches if t["status"] == prefer]
                if len(narrowed) == 1:
                    return narrowed[0]
            lines = "\n".join(
                f"  {t['id']}  {t['title']}" + (f"  (in {path_title(tasks, t['id'])})" if t["parent"] else "")
                for t in sorted(matches, key=lambda t: t["title"].lower())
            )
            raise Conflict(f"{name!r} matches {len(matches)} tasks; use an id:\n{lines}", matches)
    raise NotFound(f"no task matches {name!r}")
