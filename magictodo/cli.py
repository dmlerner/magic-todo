"""bin/todo: the command line for the task store. See README.md."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

from . import actions, artifacts, chatwake, attachments, cli_admin, cli_backlog, cli_projects, cli_runs, cli_tasks, cli_ticket, cli_timing, jobcli, offline, ops, pastwork, refs, savedviews, snapshot, triage, views
from .dates import DateError, due_date
from .model import TodoError, open_blockers, path_title, resolve
from .store import Store
from .views import ready, today, waiting_for_date, waiting_on_tasks


# --- output -----------------------------------------------------------------

def describe(t: dict, td: dt.date, tasks: dict | None = None) -> str:
    box = "[x]" if t["status"] == "done" else "[ ]"
    bits = [f"{t['id']}  {box} {t['title']}"]
    if t["due"]:
        d = due_date(t["due"])
        when = t["due"].replace("T", " ")
        if t["status"] == "open" and d < td:
            when += f" (overdue {(td - d).days}d)"
        bits.append(f"due {when}")
    if t["repeat"]:
        r = t["repeat"]
        bits.append(f"every {r['every']}" + (" from due" if r["from"] == "due" else ""))
    if t["hide_until"] and due_date(t["hide_until"]) > td:
        bits.append(f"snoozed until {t['hide_until']}")
    if t["list"]:
        bits.append(f"list {t['list']}")
    if t["tags"]:
        bits.append(" ".join("#" + x for x in t["tags"]))
    if t["assignee"]:
        bits.append(f"@{t['assignee']}")
    if t.get("priority"):
        bits.append({"high": "important", "low": "someday"}[t["priority"]])
    if t["archived"]:
        bits.append("archived")
    if tasks is not None and t["id"] in tasks and t["status"] == "open":
        waits = open_blockers(tasks, t["id"])
        if waits:
            bits.append("waits on " + ", ".join(b["id"] for b in waits))
    return "  ".join(bits)


def emit(args, data, text: str) -> None:
    if args.json:
        print(json.dumps(data, indent=1, ensure_ascii=False))
    elif text:
        print(text)


def link_line(tid: str) -> str:
    """The task's permalink as a second line (`todo add`, `todo show`; docs/design-panes.md 5, F9): the
    first line stays "added <id>  ..." for anything that reads it."""
    return "\n  link: " + refs.url(f"task:{tid}")


# --- argument helpers -------------------------------------------------------

def nonable(value: str | None) -> str | None:
    """The CLI's one rule of its own (docs/cli-parity.md): the word `none` means None (clear)."""
    return None if value is not None and value.strip().lower() == "none" else value


def task_flags(p: argparse.ArgumentParser, editing: bool) -> None:
    p.add_argument("--parent", help="put it under this task (id or title fragment)")
    p.add_argument("--list", help="list name" + ("; 'none' clears" if editing else ""))
    p.add_argument("--due", help="YYYY-MM-DD[THH:MM], today, tomorrow, +3d, friday"
                   + ("; 'none' clears" if editing else ""))
    p.add_argument("--every", help="repeat interval: 3d, 3w, 2m, 1y"
                   + ("; 'none' stops repeating" if editing else ""))
    p.add_argument("--from-due", action="store_true",
                   help="repeat from the due date instead of from completion")
    p.add_argument("--tag", action="append", default=[], help="add a tag (repeatable)")
    p.add_argument("--notes", help="notes" + (" (replaces them)" if editing else ""))
    p.add_argument("--assign", help="'claude'" + ("; 'none' unassigns" if editing else ""))
    p.add_argument("--cwd", help="working directory for a Claude-assigned task")
    p.add_argument("--estimate", help="minutes of work you expect it to take: 20m, 1h30m"
                   + ("; 'none' clears" if editing else "") + " (skill: estimating-task-time)")
    p.add_argument("--priority", type=cli_tasks.priority_word, choices=("high", "low", "none"),
                   help="important (or high), someday (or low)" + ("; normal or none clears" if editing else ""))
    chatwake.cli_flags(p)


def common(p, top=False):
    # Subcommand copies use SUPPRESS so they don't reset a --json given before the command.
    p.add_argument("--json", action="store_true", default=False if top else argparse.SUPPRESS,
                   help="machine-readable output")


def build_parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="todo", description="Alex's magic to-do list.")
    common(top, top=True)
    top.add_argument("--source", default=os.environ.get("MAGICTODO_SOURCE", "cli"),
                     help="who is making the change: cli web keep nl claude ha (default cli)")
    sub = top.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    jobcli.add_parser(sub)
    cli_ticket.add_parser(sub)
    cli_tasks.add_parser(sub)
    cli_admin.add_parser(sub, common)
    cli_backlog.add_parser(sub, common)
    triage.add_parser(sub, common)
    cli_projects.add_parser(sub, common)
    cli_projects.add_state_parser(sub, common)
    cli_timing.add_parser(sub)
    cli_runs.add_parser(sub)

    p = sub.add_parser("add", help="add a task")
    p.add_argument("title")
    task_flags(p, editing=False)
    p.add_argument("--blocked-by", action="append", default=[], metavar="TASK",
                   help="it waits until TASK is done (repeatable)")
    common(p)

    p = sub.add_parser("list", help="list tasks as a tree (default: open, not snoozed)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--due", action="store_true", help="only tasks due today or overdue")
    g.add_argument("--all", action="store_true", help="everything, including done, snoozed, archived")
    p.add_argument("-f", "--filter", dest="filter", metavar="QUERY",
                   help="a filter, e.g. 'list:house due:<2w' or '#fun is:ready' (see the todo skill; write a leading minus as --filter=-list:house); a status or who: word replaces the default base")
    p.add_argument("--view", metavar="NAME", help="use a saved view's filter (todo view list); -f adds to it")
    p.add_argument("--list", dest="list_name", help="only this list")
    p.add_argument("--tag", help="only tasks with this tag")
    p.add_argument("--not-tag", help="leave out tasks with this tag, and their subtasks (--not-tag fun: responsibilities)")
    p.add_argument("--assigned", help="only tasks assigned to this assignee (claude)")
    common(p)

    for name, hlp in [("show", "show one task, its subtasks and recent completions"),
                      ("undo", "undo the last completion"),
                      ("log", "completion history")]:
        p = sub.add_parser(name, help=hlp)
        p.add_argument("task")
        common(p)

    p = sub.add_parser("block", help="make a task wait until others are done")
    p.add_argument("task")
    p.add_argument("--on", action="append", required=True, metavar="TASK", help="the task to wait on (repeatable)")
    common(p)

    p = sub.add_parser("unblock", help="stop a task waiting on others")
    p.add_argument("task")
    p.add_argument("--on", action="append", default=[], metavar="TASK", help="only this one (repeatable; default all)")
    common(p)

    p = sub.add_parser("ready", help="what you can do now: active leaves not waiting on anything, minus Claude's")
    common(p)

    p = sub.add_parser("blocked", help="what is waiting: on another task, or for a later day (snoozed)")
    common(p)

    p = sub.add_parser("unsnooze", help="unsnooze: undo its last snooze, so it shows today")
    p.add_argument("task")
    common(p)

    p = sub.add_parser("edit", help="change a task")
    p.add_argument("task")
    p.add_argument("--title")
    task_flags(p, editing=True)
    p.add_argument("--from-completion", action="store_true", help="repeat from completion (the default)")
    p.add_argument("--untag", action="append", default=[], help="remove a tag (repeatable)")
    p.add_argument("--add-note", help="append a line to the notes")
    p.add_argument("--hide-until", help="snooze it until this date (like `todo snooze`); 'none' unsnoozes")
    p.add_argument("--result", help="set assignee_result (what Claude did)")
    common(p)

    p = sub.add_parser("move", help="move a task under another, to the top, or next to a sibling")
    p.add_argument("task")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--parent")
    g.add_argument("--top", action="store_true")
    g.add_argument("--before", metavar="TASK", help="put it just above TASK (same parent, hand order)")
    g.add_argument("--after", metavar="TASK", help="put it just below TASK (same parent, hand order)")
    g.add_argument("--last", action="store_true",
                   help="put it at the end of its siblings (hand order); with --list, of that list's top level")
    p.add_argument("--list", help="with --top or --last: the list (a top-level task's siblings are its list's)")
    common(p)

    p = sub.add_parser("unorder", help="drop the hand order of a task's subtasks, or of a list's top "
                                       "level: back to due-date order")
    p.add_argument("task", nargs="?", help="whose subtasks (omit for the top level of --list)")
    p.add_argument("--list", help="the list whose top level to unorder (omit for no list, the Inbox)")
    common(p)

    p = sub.add_parser("revert", help="undo one event by its id (events.jsonl), e.g. a move")
    p.add_argument("event")
    common(p)

    p = sub.add_parser("artifact", help="the deliverables listed on a task: add TASK PATH|URL [--label L], list TASK, rm ID, url ID (its Google Drive page)")
    p.add_argument("action", choices=["add", "list", "rm", "url"])
    p.add_argument("target", help="task (add, list) or artifact id (rm)")
    p.add_argument("path", nargs="?", help="file under life/ (or an https URL) for add")
    p.add_argument("--label", default="", help="one-line label")
    common(p)

    p = sub.add_parser("files", help="every deliverable Claude named (ARTIFACT lines) across tasks and jobs, newest first: the app's Files view")
    p.add_argument("-n", type=int, default=50, help="how many (default 50, at most 1000)")
    common(p)

    p = sub.add_parser("search", help="past work: every task (done and archived too, not chats) whose title, notes, "
                       "Claude result or named files match all the words; where its work is (folder, files) and what it found")
    p.add_argument("words", nargs="+", help='words that must all match (any case), or one "/regex/"')
    p.add_argument("-n", type=int, default=20, help="how many (default 20)")
    common(p)

    p = sub.add_parser("attach", help="attach files (photos, recordings, anything) to a task: copied into "
                       "data/attachments/; remove one with `todo artifact rm ID`")
    p.add_argument("task")
    p.add_argument("files", nargs="+", help="local files")
    p.add_argument("--label", default="", help="one-line label (default: the file name)")
    p.add_argument("--move", action="store_true", help="move the files instead of copying them")
    common(p)

    p = sub.add_parser("restore", help="copy a snapshot into another directory (never the live one)")
    p.add_argument("--from", dest="src", required=True,
                   help="snapshot dir, or its name under data/snapshots (2026-11-09)")
    p.add_argument("--to", dest="dest", required=True, help="an empty directory, not the live data dir")
    common(p)

    p = sub.add_parser("metrics", help="where the Claude quota went and how the app is used (metrics.db)")
    p.add_argument("what", nargs="?", default="summary",
                   choices=["summary", "claude", "models", "top", "http", "app", "usage", "backfill", "repair-runs",
                            "attribute", "path"],
                   help="summary (default), claude [--by], models, top, http [--by], app, usage (what the "
                        "app's Settings > Usage card shows), backfill "
                        "(load old run logs), repair-runs (set each run's cost to the sum of its calls here; "
                        "idempotent), attribute (give scratch folders their billing project, "
                        "--days 30 by default; --no-claude: files and folders only), path (the database file)")
    p.add_argument("--no-claude", action="store_true", help="attribute: never ask claude")
    p.add_argument("--days", type=float, default=7, help="look back this many days (default 7)")
    p.add_argument("--by", default=None, help="claude: kind|project (billed)|folder (where it ran)|model|pick (who chose the model)|day|hour|task; http: route|device|day|hour|source")
    p.add_argument("-n", type=int, default=15, help="rows (top, and each table)")
    common(p)
    return top


# --- commands ---------------------------------------------------------------

# Task writes: each maps its flags onto the arguments of the actions.py function the matching
# API route calls, and prints the same data with --json.

def cmd_add(args, store, td):
    follow = chatwake.from_env(args.notify_chat, args.no_notify_chat, nonable(args.assign) == "claude")
    t, _ = actions.add(store, args.source, {**({"notify_chat": follow} if follow else {}),
        "title": args.title, "parent": nonable(args.parent), "list": nonable(args.list),
        "due": args.due, "every": args.every, "from": "due" if args.from_due else None,
        "tags": args.tag, "notes": args.notes, "assignee": nonable(args.assign),
        "assignee_cwd": args.cwd, "priority": nonable(args.priority), "blocked_by": args.blocked_by,
        "estimate": args.estimate,
    }, today=td)
    emit(args, t, "added " + describe(t, td, store.read()) + link_line(t["id"]))


def cmd_list(args, store, td):
    data = views.list_rows(store, td, due=args.due, all=args.all, list=args.list_name, tag=args.tag,
                           assigned=args.assigned, not_tag=args.not_tag,
                           q=savedviews.combine(store, args.view, args.filter))
    tasks = store.read()
    text = "\n".join("  " * t["depth"] + describe(t, td, tasks) + (f"  (in {t['context']})" if t["context"] else "")
                     for t in data["tasks"]) or "(nothing)"
    emit(args, data, text)


def cmd_show(args, store, td):
    t = views.task_detail(store, args.task)
    tasks = store.read()
    lines = [describe(t, td) + link_line(t["id"])]
    if t["ancestors"]:   # ids too, so `todo show <id>` gets to the parent or the root in one step (todo g9rx)
        lines.append("  in: " + " > ".join(f"{tasks[i]['title']} ({i})" for i in t["ancestors"]))
    for label, ids in (("waits on", t["waits_on"]), ("blocks", t["blocks"])):
        for i in ids:
            lines.append(f"  {label}: {i}  {tasks[i]['title']}")
    for k in ("notes", "assignee_cwd", "assignee_result"):
        if t[k]:
            label = k.replace("assignee_", "claude ")
            lines.append(f"  {label}: " + str(t[k]).replace("\n", "\n    "))
    lines.append(f"  created {t['created']}" + (f", last done {t['completed']}" if t["completed"] else ""))
    if t["completions"]:
        lines.append("  done on: " + ", ".join(h["completed_on"] for h in t["completions"][-10:]))
    for a in t["artifacts"]:
        lines.append(f"  {'attachment' if a['attached'] else 'artifact'}: {a['label']} ({a.get('path') or a['url']})")
    for c in t["chats"]:   # the chats its page shows (docs/design-panes.md F14)
        lines.append(f"  chat: {c['id']}  {c['title']}  (last said {c['said'][:16].replace('T', ' ')})")
    for s in t["subtasks"]:
        lines.append("  " * s["depth"] + describe(s, td))
    emit(args, t, "\n".join(lines))


def cmd_block(args, store, td):
    t, _ = actions.edit(store, args.source, args.task, {"add_blocked_by": args.on}, today=td)
    emit(args, t, "changed: " + describe(t, td, store.read()))


def cmd_unblock(args, store, td):
    tasks = store.read()
    t = resolve(tasks, args.task)
    cur = set(t.get("blocked_by") or [])
    if not cur or (args.on and not {resolve(tasks, b)["id"] for b in args.on} & cur):
        raise TodoError(f"{t['title']!r} doesn't wait on that")
    t, _ = actions.edit(store, args.source, t["id"],
                        {"remove_blocked_by": args.on} if args.on else {"blocked_by": []}, today=td)
    emit(args, t, "changed: " + describe(t, td, store.read()))


def cmd_ready(args, store, td):
    tasks = store.read()
    rows = sorted((tasks[i] for i in ready(tasks, td)), key=lambda t: (t["due"] is None, t["due"] or "", t["created"] or ""))
    text = "\n".join(describe(t, td) + (f"  (in {path_title(tasks, t['id'])})" if t["parent"] else "")
                     for t in rows) or "(nothing)"
    emit(args, rows, text)


def cmd_blocked(args, store, td):
    tasks = store.read()
    on = sorted((tasks[i] for i in waiting_on_tasks(tasks, td)), key=lambda t: t["created"] or "")
    later = sorted((tasks[i] for i in waiting_for_date(tasks, td)), key=lambda t: t["hide_until"])
    lines = ["waiting on a task:"] + [
        "  " + describe(t, td) + "\n      on: " + "; ".join(f"{b['id']} {b['title']}" for b in open_blockers(tasks, t["id"]))
        for t in on] or []
    if not on:
        lines.append("  (nothing)")
    lines.append("waiting for a date:")
    lines += ["  " + describe(t, td) for t in later] or ["  (nothing)"]
    emit(args, {"on_tasks": [{**t, "waits_on": [b["id"] for b in open_blockers(tasks, t["id"])]} for t in on],
                "for_date": later}, "\n".join(lines))


def cmd_undo(args, store, td):
    t, _ = actions.undo(store, args.source, args.task)
    emit(args, t, "undone: " + describe(t, td))


def cmd_unsnooze(args, store, td):
    t, _ = actions.unsnooze(store, args.source, args.task)
    emit(args, t, "unsnoozed: " + describe(t, td))


def edit_changes(args) -> dict:
    """`todo edit`'s flags as the PATCH /api/tasks/{name} body (actions.EDIT_FIELDS)."""
    c: dict = {}
    for flag, key in (("title", "title"), ("notes", "notes"), ("add_note", "add_note"), ("list", "list"),
                      ("due", "due"), ("hide_until", "hide_until"), ("every", "every"), ("assign", "assignee"),
                      ("cwd", "assignee_cwd"), ("result", "assignee_result"), ("priority", "priority"),
                      ("parent", "parent"), ("estimate", "estimate")):
        v = getattr(args, flag)
        if v is not None:
            c[key] = v if key in ("title", "notes", "add_note", "assignee_result") else nonable(v)
    if args.from_due or args.from_completion:
        c["from"] = "due" if args.from_due else "completion"
    if args.tag:
        c["add_tags"] = args.tag
    if args.untag:
        c["remove_tags"] = args.untag
    follow = chatwake.from_env(args.notify_chat, args.no_notify_chat, c.get("assignee") == "claude")
    if follow or args.no_notify_chat:
        c["notify_chat"] = follow
    return c


def cmd_edit(args, store, td):
    t, _ = actions.edit(store, args.source, args.task, edit_changes(args), today=td)
    emit(args, t, "changed: " + describe(t, td))


def cmd_move(args, store, td):
    if args.before or args.after:
        where = {"before": args.before} if args.before else {"after": args.after}
    else:
        where = {"last": True} if args.last else {"parent": None if args.top else nonable(args.parent)}
        if args.list is not None:
            where["list"] = nonable(args.list)
    t, _ = actions.move(store, args.source, args.task, where, today=td)
    emit(args, t, f"moved to {path_title(store.read(), t['id']) or 'top level'}: " + describe(t, td))


def cmd_unorder(args, store, td):
    lst = nonable(args.list)
    data, _ = actions.unorder(store, args.source, parent=args.task, list=lst)
    where = resolve(store.read(), args.task)["title"] if args.task else f"top level of {lst or 'the Inbox'}"
    # The bare group, not the route's {"tasks": ...}: scripts (and tests/test_core.py) read a list.
    emit(args, data["tasks"], f"{where}: back to due-date order ({len(data['tasks'])} tasks)")


def cmd_log(args, store, td):
    tasks = store.read()
    t = resolve(tasks, args.task)
    hist = ops.completions(store.events(t["id"]), t["id"])
    text = "\n".join(f"{h['completed_on']}  (logged {h['time']} via {h['source']})" for h in hist)
    emit(args, hist, f"{t['id']}  {t['title']}\n" + (text or "  never done"))


def cmd_revert(args, store, td):
    data, _ = actions.revert(store, args.source, args.event)
    skipped = "".join(f"\n  left alone (changed since): {x['title']} {x['field']}" for x in data["skipped"])
    emit(args, data, f"reverted event {args.event}{skipped}")


def cmd_files(args, store, td):
    if args.n < 1:
        raise TodoError("-n must be at least 1")
    r = artifacts.recent(store, store.read(), args.n)
    lines = [f"{f['time'][:16].replace('T', ' ')}  {f['id']:>4}  {f['label']}  ({f.get('path') or f['url']})"
             f"  {('job ' + f['job']) if f.get('job') else f.get('task_title') or f['task']}"
             + ("  (gone)" if f.get("missing") else "") for f in r["files"]]
    if r["more"]:
        lines.append(f"... more: -n {args.n * 2}")
    emit(args, r, "\n".join(lines) or "no files")


def cmd_search(args, store, td):
    r = pastwork.search(store, " ".join(args.words), max(1, args.n))
    emit(args, r, pastwork.text(r))


def cmd_artifact(args, store, td):
    if args.action == "url":
        cli_admin.artifact_url(args, store)
        return
    if args.action == "rm":
        r = artifacts.remove(store, int(args.target))   # an attachment's file is moved aside, never deleted
        emit(args, r, f"removed artifact {r['removed']}" + (f"; the file is now {r['moved_to']}" if r["moved_to"] else ""))
        return
    tid = resolve(store.read(), args.target)["id"]
    if args.action == "add":
        if not args.path:
            raise TodoError("add needs a path or URL")
        try:
            kind, target = artifacts.check(args.path, os.getcwd())
        except ValueError as e:
            raise TodoError(f"not listed: {e}") from None
        store.add_artifact(tid, "", kind, target, args.label or os.path.basename(target))
    rows = [artifacts.view(a) for a in store.artifacts(tid)]
    emit(args, rows, "\n".join(f"{r['id']}  {r['label']}  ({r.get('path') or r['url']})" for r in rows) or "(none)")


def cmd_attach(args, store, td):
    tid = resolve(store.read(), args.task)["id"]
    rows = [artifacts.view(attachments.add_file(store, tid, f, args.label, args.move)) for f in args.files]
    emit(args, rows, "\n".join(f"attached {r['id']}  {r['label']}  ({r['path']})" for r in rows))


def cmd_restore(args, store, td):
    tasks = snapshot.restore(args.src, args.dest, store.dir)
    n_open = sum(t["status"] == "open" and not t["archived"] for t in tasks.values())
    emit(args, {"to": str(args.dest), "tasks": len(tasks), "open": n_open},
         f"restored {len(tasks)} tasks ({n_open} open) into {args.dest}\n"
         f"look: MAGICTODO_DATA={args.dest} todo list --all")


def cmd_metrics(args, store, td):
    from . import metrics
    from .runner import ddir
    w = args.what
    if w == "path":
        print(metrics.db_path())
        return
    if w == "backfill":
        n = metrics.backfill(ddir() / "logs", store.runs())
        print(f"added {n} Claude session(s) from {ddir() / 'logs'}")
        return
    if w == "repair-runs":
        changed = store.repair_run_costs(metrics.run_costs())
        before, after = sum(o or 0 for _, o, _ in changed), sum(n for _, _, n in changed)
        print(f"{len(changed)} run(s) repaired: ${before:,.2f} -> ${after:,.2f}")
        return
    if w == "attribute":
        from . import billing
        days = args.days if args.days != 7 else 30
        print(metrics.table(billing.backfill(store, days, use_claude=not args.no_claude)))
        return
    if w == "usage":
        tasks = store.read()
        r = metrics.usage_report(args.days, titles=lambda t: (tasks.get(t) or {}).get("title"), n=args.n)
        if args.json:
            print(json.dumps(r, indent=1, ensure_ascii=False))
            return
        print(f"Last {args.days:g} days: {r['total']['calls']} Claude sessions, ${r['total']['usd']:g} API-equivalent,"
              f" peak context {r['total']['max_ctx']:,}, {r['total']['compactions']} compactions.\n")
        for title, rows in (("By kind", r["kinds"]), ("By project", r["projects"]), ("Costliest tasks and jobs", r["sessions"]),
                            ("Screens", r["screens"]), ("Devices", r["devices"])):
            print(f"## {title}\n{metrics.table(rows)}\n")
        return
    parts = {
        "claude": lambda: ("Claude sessions by " + (args.by or "kind"),
                           metrics.claude_report(args.days, args.by or "kind", limit=args.n)),
        "models": lambda: ("Models actually used (subagents included)", metrics.model_report(args.days)),
        "top": lambda: ("Costliest sessions", metrics.top_calls(args.days, args.n)),
        "http": lambda: ("API requests by " + (args.by or "route"),
                         metrics.http_report(args.days, args.by or "route", limit=args.n)),
        "app": lambda: ("App events", metrics.app_report(args.days, limit=args.n)),
        "taps": lambda: ("Taps", metrics.app_taps(args.days, limit=args.n)),
    }
    if w == "summary":
        out = [parts["claude"](), ("Claude sessions by project", metrics.claude_report(args.days, "project", limit=args.n)),
               parts["models"](), parts["top"](), parts["http"](), parts["app"](), parts["taps"]()]
    elif w == "app":
        out = [parts["app"](), parts["taps"]()]
    else:
        out = [parts[w]()]
    if args.json:
        print(json.dumps({t: rows for t, rows in out}, indent=1, ensure_ascii=False))
        return
    print(f"Last {args.days:g} days. usd = API-equivalent list price (the plan bills quota in proportion);"
          f" ctx = tokens in context.\n")
    for title, rows in out:
        print(f"## {title}\n{metrics.table(rows)}\n")


COMMANDS = {**cli_tasks.COMMANDS, **cli_runs.COMMANDS,
    "add": cmd_add, "list": cmd_list, "show": cmd_show, "undo": cmd_undo,
    "unsnooze": cmd_unsnooze,
    "edit": cmd_edit, "move": cmd_move, "unorder": cmd_unorder, 
    "log": cmd_log, "revert": cmd_revert, "artifact": cmd_artifact, "files": cmd_files, "search": cmd_search, "attach": cmd_attach,
    "restore": cmd_restore, "metrics": cmd_metrics,
    "block": cmd_block, "unblock": cmd_unblock, "ready": cmd_ready, "blocked": cmd_blocked,
}


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "ticket":
            return cli_ticket.run(args)
        if args.cmd in ("timing", "timer", "took"):
            return cli_timing.run(args, Store())
        if args.cmd in ("settings", "usage", "quota", "outbox", "view", "hide", "unhide", "hidden", "link"):
            return cli_admin.run(args, Store()) or 0
        if args.cmd == "job":
            return jobcli.run(args, Store())
        if args.cmd == "backlog":
            return cli_backlog.run(args, Store())
        if args.cmd == "offline":
            return cli_admin.run_offline(args, Store())
        if args.cmd == "triage":
            return triage.run(args, Store())
        if args.cmd == "projects":
            return cli_projects.run(args, Store())
        if args.cmd == "doc":
            return cli_projects.run_doc(args)
        if args.cmd == "state":
            return cli_projects.run_state(args, Store())
        COMMANDS[args.cmd](args, Store(), today())
    except (TodoError, DateError) as e:
        cands = [{"id": c["id"], "title": c["title"]} for c in getattr(e, "candidates", [])]
        if args.json:
            print(json.dumps({"error": str(e), "candidates": cands}, indent=1, ensure_ascii=False))
        else:
            print(f"todo: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
