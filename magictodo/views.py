"""Task reads shared by the CLI and the server: today, filtering, tree order, and the three
bodies the API sends (list_rows, task_detail, summary) plus glance.

Like actions.py (docs/cli-parity.md) each takes the store and returns exactly the JSON body of
its route; `todo list|show|summary --json` prints the same thing. Errors are model.NotFound /
Conflict (an unknown or ambiguous task name)."""

from __future__ import annotations

import datetime as dt
import os
import re

from . import artifacts, model, ops, refs
from .model import (ancestors, blocking, descendants, due_date, is_blocked, is_claudes, is_hidden,
                    is_runnable, is_due, open_blockers, path_title, priority_rank, resolve, sort_key)
from .store import Store


def is_active(tasks: dict, tid: str, td: dt.date) -> bool:
    """model.is_active, and not hidden with Hide (docs/design-panes.md 4.5): every list builder here reads this one."""
    return model.is_active(tasks, tid, td) and not model.out_of_sight(tasks, tid)


def today() -> dt.date:
    """MAGICTODO_TODAY=YYYY-MM-DD overrides today (for tests)."""
    env = os.environ.get("MAGICTODO_TODAY")
    return dt.date.fromisoformat(env) if env else dt.date.today()


def select(tasks: dict, td: dt.date, *, due: bool = False, all: bool = False,
           list: str | None = None, tag: str | None = None, assigned: str | None = None,
           not_tag: str | None = None, q: str | None = None, files: set | None = None,
           runs: list | None = None, projects: dict | None = None) -> set[str]:
    """Ids shown by `todo list` with these filters (default: active = open and not hidden).
    `not_tag` drops tasks that have the tag or sit under a task that has it (`--not-tag fun`:
    the responsibilities). `q` is a filter (query.py, docs/design-calendar-filters.md 6.2): it narrows
    the result; a status or `who:` word in it replaces the base (active, or --due) as the language says.
    `runs`: run_states()'s, for the Claude-state words in a q (is:running, is:unread, needs:me...).
    `list` and a q's `list:` match the derived list (query.list_of: own list, else the folder's project);
    `projects` is the project registry for that (default: pebble.folder_keys())."""
    from . import pebble, query
    if projects is None and (list or (q and re.search(r"(?:^|[\s-])(?:list|project):", q))):
        projects = pebble.folder_keys()
    ctx = query.Ctx(tasks, td, files, runs, projects)
    if all or (q and query.overrides_base(q)):
        shown = set(tasks)
    elif due:
        shown = {i for i in tasks if is_due(tasks, i, td)}
    elif q:   # a filter decides what is hidden by Hide (below), with the F4 exception
        shown = {i for i in tasks if model.is_active(tasks, i, td)}
    else:
        shown = {i for i in tasks if is_active(tasks, i, td)}
    if q:
        shown = query.select(q, ctx, shown)   # drops what Hide hides unless the q says is:hidden (waiting-on-Alex stays)
    if not all and not q:
        shown = {i for i in shown if not model.out_of_sight(tasks, i)}
    elif not all and not query.names_hidden(q):
        shown = {i for i in shown if not query.out_of_sight(ctx, i)}
    if list:
        shown = {i for i in shown if (query.list_of(ctx, i) or "inbox").lower() == list.lower()}
    if tag:
        shown = {i for i in shown if tag.lower() in [x.lower() for x in tasks[i]["tags"]]}
    if assigned:
        shown = {i for i in shown if tasks[i]["assignee"] == assigned}
    if not_tag:
        nt = not_tag.lower()
        shown = {i for i in shown
                 if not any(nt in [x.lower() for x in t["tags"]] for t in [tasks[i], *ancestors(tasks, i)])}
    return shown


HOUSEKEEPER_LIST = "housekeeper"
# Small recurring upkeep (coffee maker parts, smoke alarms, filters): left out of the default due lists
# (Keep, Home Assistant, widget, Ready); the app's Today screen folds them into one line. README "Upkeep".
UPKEEP_TAG = "upkeep"
# Household chores (todo k030): fighting entropy around the house, about monthly or more often (laundry,
# toilets, towels, vacuuming), not rare upkeep like the water heater. The app hides them unless Settings >
# Show chores is on (dispatch `show_chores`) or the filter names #chore (web2/src/lib/query.ts). README "Chores".
CHORE_TAG = "chore"


def in_list(tasks: dict, tid: str, name: str) -> bool:
    """In this list itself, or under a task that is (a subtask moved in from elsewhere)."""
    return any((t["list"] or "").lower() == name.lower() for t in [tasks[tid], *ancestors(tasks, tid)])


def has_tag(tasks: dict, tid: str, tag: str) -> bool:
    """Tagged itself, or under a task that is."""
    return any(tag in [x.lower() for x in t["tags"]] for t in [tasks[tid], *ancestors(tasks, tid)])


def is_upkeep(tasks: dict, tid: str) -> bool:
    return has_tag(tasks, tid, UPKEEP_TAG)


def _due_for_alex(tasks: dict, td: dt.date) -> set[str]:
    return {i for i in select(tasks, td, due=True)
            if not is_claudes(tasks, i) and not in_list(tasks, i, HOUSEKEEPER_LIST) and not is_blocked(tasks, i)}


def alexs_due(tasks: dict, td: dt.date) -> set[str]:
    """What is due for Alex: due or overdue, minus Claude's jobs and their steps (they are on
    the app's Claude tab; ticking one in Keep would complete it before Claude ran) and minus the
    housekeeper's list (it has its own Keep note), and minus what waits on another task (it can't be
    done yet; it is on the app's Blocked screen), and minus upkeep (upkeep_due)."""
    return {i for i in _due_for_alex(tasks, td) if not is_upkeep(tasks, i)}


def upkeep_due(tasks: dict, td: dt.date) -> set[str]:
    """The upkeep tasks that alexs_due leaves out (tag `upkeep`, or under a task that has it)."""
    return {i for i in _due_for_alex(tasks, td) if is_upkeep(tasks, i)}


# --- dependencies: docs/dependencies.md -------------------------------------------

def ready(tasks: dict, td: dt.date) -> set[str]:
    """What Alex can do now: active, not waiting on another task (itself or through a parent),
    not Claude's, the housekeeper's or upkeep, and with no active subtasks (a task with open steps is done through those)."""
    act = {i for i in tasks if is_active(tasks, i, td)}
    parents = {tasks[i]["parent"] for i in act}
    return {i for i in act if i not in parents and not is_claudes(tasks, i)
            and not in_list(tasks, i, HOUSEKEEPER_LIST) and not is_blocked(tasks, i) and not is_upkeep(tasks, i)}


def waiting_on_tasks(tasks: dict, td: dt.date) -> set[str]:
    """Active tasks with open blockers of their own (subtasks blocked only through a parent
    are left out: they come along with it)."""
    return {i for i in tasks if is_active(tasks, i, td) and open_blockers(tasks, i)}


def waiting_for_date(tasks: dict, td: dt.date) -> set[str]:
    """Snoozed or hidden until a later day: open, unarchived, hidden, and under nothing done,
    archived or hidden (those come along with their parent)."""
    out = set()
    for i, t in tasks.items():
        if t["status"] != "open" or t["archived"] or not is_hidden(t, td):
            continue
        if t["repeat"] and t["due"] and t["hide_until"] <= t["due"][:10]:
            continue   # a chore resting until it is next due, not waiting on anything
        if all(a["status"] == "open" and not a["archived"] and not is_hidden(a, td) for a in ancestors(tasks, i)):
            out.add(i)
    return out


def list_active(tasks: dict, td: dt.date, name: str) -> set[str]:
    """Everything open and not hidden in one list, due or not: what the housekeeper's note holds.
    A repeating chore is hidden from the day it is done until it is next due, so a ticked one
    leaves the note and comes back on its due day."""
    return {i for i in tasks if is_active(tasks, i, td) and in_list(tasks, i, name)
            and not is_claudes(tasks, i)}


def tree(tasks: dict, shown: set[str]) -> list[tuple[int, dict, str | None]]:
    """Rows (depth, task, context) for the shown tasks, nested under shown parents.

    A shown task whose parent isn't shown goes at the top with its path as context.
    """
    rows = []
    kids: dict[str | None, list[dict]] = {}   # children() per parent, built once (todo ns24: was O(n²))
    for t in tasks.values():
        kids.setdefault(t["parent"], []).append(t)

    def walk(tid, depth):
        for c in sorted(kids.get(tid, ()), key=sort_key):
            if c["id"] in shown:
                rows.append((depth, c, None))
                walk(c["id"], depth + 1)

    # In the store's order (not the set's), so tasks that tie on sort_key keep a stable order.
    tops = [t for t in tasks.values() if t["id"] in shown and t["parent"] not in shown]
    for t in sorted(tops, key=sort_key):
        rows.append((0, t, path_title(tasks, t["id"]) or None))
        walk(t["id"], 1)
    return rows


def run_states(tasks: dict, run_records: dict) -> list[dict]:
    """The Claude job states query.Ctx takes, [{"task", "status", "run": {"seen", "finished"} | None}], from the
    store's run records: the latest run per task (job runs aside), as web2's deriveRuns reads them. A task with
    no entry is derived from itself by query.run_state."""
    latest: dict[str, dict] = {}
    for r in run_records.values():
        if r.get("job") or r.get("task") not in tasks:
            continue
        cur = latest.get(r["task"])
        if not cur or (r.get("started") or "") >= (cur.get("started") or ""):
            latest[r["task"]] = r
    out = []
    for tid, r in latest.items():
        t = tasks[tid]
        if t.get("archived"):
            continue
        replies = r.get("replies") or []
        if r["status"] in ("running", "finishing") or (r.get("reply_running") and replies):
            status = "running"
        elif any(x.get("status") == "queued" for x in replies):
            status = "queued"
        elif t["status"] == "open" and "needs-alex" in t["tags"]:
            status = "waiting"
        elif t.get("chat") and r["status"] in ("done", "stopped"):
            status = r["status"]
        elif t["status"] == "open" and t["assignee"] == "claude":
            status = "queued"
        elif t["status"] == "done":
            status = "done"
        elif t["status"] == "open":
            status = {"handed_back": "waiting", "done": "done", "stopped": "stopped"}.get(r["status"], "failed")
        else:
            continue
        out.append({"task": tid, "status": status, "run": {"seen": r.get("seen"), "finished": r.get("finished")}})
    return out


def list_rows(store: Store, td: dt.date, **filters) -> dict:
    """GET /api/tasks: the shown tasks in tree order, each with its `depth`, `context` (the path,
    when its parent isn't shown), `artifacts` (count), `modified` and `cost_usd`. `filters`: select()'s."""
    version = store.version()   # before the read, so a write in between makes the ETag stale, not the rows
    tasks = refs.read(store)
    arts = store.artifact_counts()   # deliverables filed under each task (artifacts.py)
    q = filters.get("q")
    runs = run_states(tasks, store.runs()) if q else None   # is:running, is:unread, needs:me ...
    shown = select(tasks, td, files=set(arts), runs=runs, **filters)   # has:files in a q
    mods, costs = store.modified_times(), store.run_costs()   # the app's sorts (todo 7y9a)
    rows = [{**t, "depth": d, "context": ctx, "artifacts": arts.get(t["id"], 0),
             "modified": mods.get(t["id"]) or t.get("created"), "cost_usd": round(costs.get(t["id"], 0), 4)}
            for d, t, ctx in tree(tasks, shown)]
    return {"version": version, "today": td.isoformat(), "tasks": rows}


def task_detail(store: Store, name: str) -> dict:
    """GET /api/tasks/{name}: the task plus `path`, `root` and `ancestors` (ids, root first),
    `subtasks` (all levels, with `depth` from 1), `completions`, `artifacts` (its own and its
    subtasks'), `waits_on` and `blocks` (task ids), and `chats` ({id, title, said}: the chats about it
    that its page shows, the one Alex last spoke in first; docs/design-panes.md F14)."""
    tasks = refs.read(store)
    t = resolve(tasks, name)
    up = list(reversed(ancestors(tasks, t["id"])))
    subs = [{**s, "depth": d + 1} for d, s, _ in tree(tasks, {x["id"] for x in descendants(tasks, t["id"])})]
    return {**t, "path": path_title(tasks, t["id"]) or None, "root": up[0]["id"] if up else None,
            "ancestors": [a["id"] for a in up], "subtasks": subs,
            "completions": ops.completions(store.events(t["id"]), t["id"]),
            "artifacts": artifacts.for_task(store, tasks, t["id"]),
            "waits_on": [b["id"] for b in open_blockers(tasks, t["id"])],
            "blocks": [b["id"] for b in blocking(tasks, t["id"])],
            "chats": chats_about(tasks, t["id"])}


def chats_about(tasks: dict, tid: str) -> list[dict]:
    """The chats about task `tid` (`chat.about`) that show on its page, as {id, title, said}: not
    archived, hidden or incognito, the one Alex last spoke in first. The app's TaskChats.chatsAbout."""
    cs = [(n, c) for n, c in enumerate(tasks.values()) if isinstance(c.get("chat"), dict)
          and c["chat"].get("about") == tid and not c["archived"] and not c.get("hidden")
          and not c["chat"].get("incognito")]
    said = {c["id"]: c["chat"].get("said") or c["created"] for _, c in cs}   # chat.last_said's stamp
    # ties (the same second) like the app's bySaid: the newer created, then the one listed later
    cs.sort(key=lambda nc: (dt.datetime.fromisoformat(said[nc[1]["id"]]).timestamp(), nc[1]["created"] or "", nc[0]),
            reverse=True)
    return [{"id": c["id"], "title": c["title"], "said": said[c["id"]]} for _, c in cs]


def summary(store: Store, td: dt.date) -> dict:
    """GET /api/summary: what is due for Alex, for Home Assistant (counts, titles, a sentence)."""
    tasks = refs.read(store)
    due_rows = tree(tasks, alexs_due(tasks, td))
    overdue = [t for _, t, _ in due_rows if t["due"][:10] < td.isoformat()]
    titles = [t["title"] for _, t, _ in due_rows]
    return {
        "today": td.isoformat(),
        "due": len(due_rows),
        "due_today": len(due_rows) - len(overdue),
        "overdue": len(overdue),
        "claude": len(select(tasks, td, assigned="claude")),
        "upkeep": len(tree(tasks, upkeep_due(tasks, td))),   # due upkeep, left out of the rest
        "titles": titles,
        "tasks": [{"id": t["id"], "title": t["title"], "due": t["due"], "context": ctx} for _, t, ctx in due_rows],
        "text": (f"{len(titles)} due: " + ", ".join(titles)) if titles else "nothing due",
    }


def ask_count(pebble) -> int:
    """Open Ask Alex tickets in the projects shown (pebble.Pebble, or None before it exists),
    for glance()'s `questions`. Reads the cache; never starts a refresh."""
    if not pebble:
        return 0
    return sum(p["counts"].get("asks", 0) for p in pebble.view(kick=False)["projects"] if not p["hidden"])


GLANCE_DUE_MAX = 30
GLANCE_QUESTION_MAX = 300
NEEDS_TAG = "needs-alex"   # dispatch.NEEDS_TAG: a Claude job handed back to Alex


def plain(text: str) -> str:
    """Markdown stripped to plain words on one line (for a widget or a watch)."""
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)          # links and images keep their text
    t = re.sub(r"^\s{0,3}(?:#{1,6}|>|[-*+]|\d+[.)])\s+", "", t, flags=re.M)   # headings, quotes, bullets
    t = re.sub(r"[*_`~]+", "", t)
    return re.sub(r"\s+", " ", t).strip()


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def glance_row(tasks: dict, tid: str, td: dt.date, section: str | None = None) -> dict:
    """One task in the glance shape (the widget's and the watch's row). `done` and `section` are for view rows."""
    t = tasks[tid]
    d = due_date(t["due"])
    row = {"id": tid, "title": t["title"], "due": t["due"], "late_days": max(0, (td - d).days) if d else 0,
           "repeat": t["repeat"], "list": t["list"], "context": path_title(tasks, tid) or None,
           "priority": t.get("priority")}
    if t["status"] != "open":
        row["done"] = True
    if section:
        row["section"] = section
    return row


def _ordered(tasks: dict, ids, sort: str = "") -> list[str]:
    """Ids by a view's sort (savedviews.SORTS). The default, and the fallback for the fields a task
    record does not carry (modified, cost): by due (undated last), important first, then title."""
    def base(i):
        t = tasks[i]
        return (t["due"] or "9999", priority_rank(t.get("priority")), t["title"].lower(), i)
    out = sorted(ids, key=base)
    field = sort.lstrip("-")
    if field in ("created", "completed", "title"):
        out.sort(key=lambda i: (tasks[i].get(field) or "").lower())
    elif field == "priority":
        out.sort(key=lambda i: priority_rank(tasks[i].get("priority")))
    return out[::-1] if sort.startswith("-") else out


# How far ahead a calendar view reaches on a widget or the watch (overdue included, undated left out).
VIEW_DAYS = {"week": 6, "month": 30}
WATCH_VIEW = "This week"   # the watch list's last section (docs/design-calendar-filters.md 8)
WATCH_VIEW_MAX = 15


def view_rows(store: Store, tasks: dict, run_records: dict, td: dt.date, v: dict) -> list[dict]:
    """A saved view (savedviews.py) as glance rows: each section in turn (the view's filter, then the
    section's; its cap), or the view's filter alone; in the view's sort. A week or month view keeps
    what is due up to 6 or 30 days ahead, overdue included."""
    files = set(store.artifact_counts())
    runs = run_states(tasks, run_records)
    span = VIEW_DAYS.get(v["layout"])
    last = (td + dt.timedelta(days=span)).isoformat() if span is not None else None
    out, seen = [], set()
    for s in v.get("sections") or [{"name": "", "query": "", "cap": 0}]:
        q = " ".join(x for x in (v["query"], s["query"]) if x and x.strip()) or None
        ids = select(tasks, td, q=q, files=files, runs=runs)
        if last:
            ids = {i for i in ids if tasks[i]["due"] and tasks[i]["due"][:10] <= last}
        ids = [i for i in _ordered(tasks, ids, v.get("sort") or "") if i not in seen]
        if s.get("cap"):
            ids = ids[:s["cap"]]
        seen.update(ids)
        out += [glance_row(tasks, i, td, s["name"] or None) for i in ids]
    return out[:GLANCE_DUE_MAX]


def glance_payload(store: Store, td: dt.date, questions: int = 0, chats: list | None = None,
                   view: str | None = None) -> dict:
    """GET /api/glance and `todo glance`: glance() plus `views` (the pinned ones, for the phone's app
    shortcuts) and `week` (the This week view's rows not already in `due`, for the watch list).
    With `view` (a saved view's name): `due` is that view's rows and `view` says which; the built-in
    Today is the plain glance. docs/design-calendar-filters.md 8."""
    from . import savedviews
    from .model import NotFound
    tasks, run_records = refs.read(store), store.runs()
    g = glance(tasks, run_records, td, questions, chats)
    every = store.views()
    g["views"] = [{"name": v["name"], "slug": v["slug"] or None, "layout": v["layout"], "builtin": v["builtin"],
                   "query": v["query"]} for v in every if v["pinned"]]
    try:
        wv = savedviews.find(store, WATCH_VIEW, loose=False)
    except NotFound:
        wv = None
    if wv:
        in_due = {r["id"] for r in g["due"]}
        rows = [r for r in view_rows(store, tasks, run_records, td, wv) if r["id"] not in in_due and not r.get("done")]
        # What is still coming this week first, then the overdue leftovers (upkeep), each by date: a pile of
        # overdue chores must not push the week's own rows past the phone's cut for the watch (todo f4k8).
        rows = [r for r in rows if not r.get("late_days")] + [r for r in rows if r.get("late_days")]
        g["week"] = {"name": wv["name"], "rows": rows[:WATCH_VIEW_MAX]}
    else:
        g["week"] = None
    if view:
        v = savedviews.find(store, view)
        g["view"] = {"name": v["name"], "slug": v["slug"] or None, "layout": v["layout"], "builtin": v["builtin"]}
        if not (v["builtin"] and v["slug"] == "today"):
            g["due"] = view_rows(store, tasks, run_records, td, v)
            g["text"] = f"{v['name']}: " + (", ".join(r["title"] for r in g["due"]) if g["due"] else "nothing")
    return g


def glance(tasks: dict, runs: dict, td: dt.date, questions: int = 0, chats: list | None = None) -> dict:
    """The small payload for phone widgets, the watch tile and list (GET /api/glance): Alex's
    due list (overdue first), Claude jobs waiting on him, and counts. `runs`: the run records. `chats`:
    chatsearch.for_watch, the watch's Chats screen (docs/watch-chat.md)."""
    # Overdue first, and within one due date important before normal before someday.
    due = [glance_row(tasks, tid, td) for tid in _ordered(tasks, alexs_due(tasks, td))][:GLANCE_DUE_MAX]

    job_runs = {}   # latest finish per task
    for r in runs.values():
        if not r.get("job"):
            job_runs.setdefault(r["task"], []).append(r)
    needs = []
    for t in tasks.values():
        if t["status"] != "open" or t["archived"] or NEEDS_TAG not in t["tags"] or t["assignee"] == "claude":
            continue
        asked = max((r.get("finished") or "" for r in job_runs.get(t["id"], [])), default="") or None
        needs.append({"id": t["id"], "title": t["title"], "asked": asked,
                      "question": clip(plain(t["assignee_result"] or ""), GLANCE_QUESTION_MAX)})
    needs.sort(key=lambda n: n["asked"] or "", reverse=True)

    running_tasks = {r["task"] for rs in job_runs.values() for r in rs if r["status"] in ("running", "finishing")}
    queued = sum(1 for t in tasks.values()
                 if t["assignee"] == "claude" and t["id"] not in running_tasks and is_runnable(tasks, t["id"], td))
    text = (f"{len(due)} due: " + ", ".join(r["title"] for r in due)) if due else "nothing due"
    if needs:
        text += f"; Claude needs you on {len(needs)}"
    unread = []   # top-level tasks whose newest finished run Alex has not seen (subtasks never count)
    for tid, rs in job_runs.items():
        t = tasks.get(tid)
        done = [r for r in rs if r["status"] in ("done", "failed", "stopped", "handed_back")]
        if not t or t["archived"] or t["parent"] or not done:
            continue
        r = max(done, key=lambda x: (x.get("starts") or [""])[-1])
        if r.get("seen") or r["status"] == "handed_back" or not r.get("finished"):
            continue
        if t.get("hidden") and r["status"] != "failed":
            continue   # hidden with Hide: its finished result is not news; a failure still is (F4)
        unread.append({"id": tid, "title": t["title"], "outcome": r.get("outcome") or r["status"],
                       "first_line": clip(plain(t["assignee_result"] or r.get("result") or r.get("error") or ""), GLANCE_QUESTION_MAX),
                       "finished": r["finished"]})
    unread.sort(key=lambda u: u["finished"], reverse=True)
    return {"today": td.isoformat(), "due": due, "needs_you": needs, "running": len(running_tasks),
            "queued": queued, "finished_unread": unread[:GLANCE_DUE_MAX], "questions": questions,
            "upkeep": len(upkeep_due(tasks, td)), "text": text, "chats": chats or []}
