"""`todo ticket ...`: the app's Pebble view from the command line (README "Pebble"). Every project's
live tickets in one place, and Ask Alex answers written the same way the app writes them
(pebble.Pebble.answer), so jobs waiting on an answer fire. A wrapper over `pebble.Pebble`, like the
routes in pebble.register. Lives under `ticket` (like `job`), not top-level `answer`: `todo reply`
is the answer to a Claude task's question."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from . import pebble
from .model import TodoError

STATUS_ORDER = {"in_progress": 0, "open": 1, "blocked": 2}


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")


def add_parser(sub) -> None:
    p = sub.add_parser("ticket", help="Pebble tickets of every project: Ask Alex questions, answers, folders")
    ts = p.add_subparsers(dest="ticket_cmd", required=True, metavar="TICKET_COMMAND")

    q = ts.add_parser("list", help="Ask Alex questions, then each project's open work (PROJECT: that project's tickets)")
    q.add_argument("project", nargs="?", help="a project key (its folder name, as the app shows it)")
    q.add_argument("--asks", action="store_true", help="only the Ask Alex questions")
    q.add_argument("--all", action="store_true", help="every project's tickets, not just its counts")
    q.add_argument("--cached", action="store_true", help="what the app last read; no pb call (instant)")
    q.add_argument("--hidden", action="store_true",
                   help="also the tickets and projects hidden with `todo hide` (marked hidden)")
    _common(q)

    q = ts.add_parser("show", help="one ticket in full: description, recommended default, comments")
    q.add_argument("id")
    q.add_argument("--cached", action="store_true", help="what the app last read; no pb call")
    _common(q)

    q = ts.add_parser("answer", help="answer an Ask Alex ticket (a comment, and the ticket set open)")
    q.add_argument("id")
    q.add_argument("text", nargs="*", help="the answer")
    q.add_argument("--default", action="store_true", help="go with the ticket's recommended default")
    _common(q)

    q = ts.add_parser("file", help="file a bug report (or --idea) as a new ticket: in --project, else the project "
                                   "this folder is in, else magic-todo (the app's Report button)")
    q.add_argument("text", nargs="+", help="what is wrong; the first line becomes the title")
    q.add_argument("--project", help="a project key (its folder name, as `todo ticket list` shows it)")
    q.add_argument("--folder", help="file in the project this folder is in (default: the current folder)")
    q.add_argument("--idea", action="store_true", help="an idea or wish (a task ticket), not a bug")
    q.add_argument("--priority", type=int, default=pebble.REPORT_PRIORITY, help="0 (top) to 4; default %(default)s")
    q.add_argument("--page", help="the app page it is about (goes in the description)")
    q.add_argument("--screenshot", metavar="FILE", help="a PNG/JPEG/WebP of the page: copied to "
                   "data/attachments/reports/ and its path put in the description")
    _common(q)

    q = ts.add_parser("unanswer", help="take back an answer no session has picked up yet")
    q.add_argument("id")
    _common(q)

    q = ts.add_parser("refresh", help="scan for projects again and re-read the ones whose .pebble changed")
    _common(q)

    q = ts.add_parser("folders", help="the Pebble folders setting (no flags: show it)")
    q.add_argument("--extra", action="append", default=[], metavar="DIR",
                   help="add a project folder the scan misses (must hold .pebble/; repeatable)")
    q.add_argument("--unextra", action="append", default=[], metavar="DIR", help="stop adding DIR")
    q.add_argument("--hide", action="append", default=[], metavar="DIR", help="hide a project folder (repeatable)")
    q.add_argument("--unhide", action="append", default=[], metavar="DIR", help="show a hidden project folder again")
    _common(q)


def index(cached: bool = False) -> pebble.Pebble:
    from .nl import state_dir
    from .route import config_dir
    idx = pebble.Pebble(config_dir(), state_dir())
    if not cached or not idx.projects:
        idx.refresh()    # only projects whose .pebble changed are read again (pb); usually a second or less
    return idx


def locate(idx: pebble.Pebble, tid: str) -> tuple[str, dict]:
    """(project key, ticket) for a ticket id, across every project. Case-insensitive."""
    v = idx.view(kick=False)
    hits = [(p["key"], t) for p in v["projects"] for t in p["tickets"] if t["id"].lower() == tid.lower()]
    if not hits:
        raise TodoError(f"{tid} is not an open, in-progress or blocked ticket of any project")
    if len(hits) > 1:
        raise TodoError(f"{tid} is in several projects: " + ", ".join(k for k, _ in hits))
    return hits[0]


def line(t: dict, key: str | None = None) -> str:
    bits = [f"{key}  " if key else "", t["id"], "  ", "[hidden] " if t.get("hidden") else ""]
    if t["status"] != "open" and not t["ask"]:
        bits.append(f"[{t['status'].replace('_', ' ')}] ")
    if t.get("priority") is not None:
        bits.append(f"P{t['priority']} ")
    bits.append(t["title"])
    if t.get("blocked_by"):
        bits.append("  (after " + ", ".join(t["blocked_by"]) + ")")
    return "".join(bits)


def ordered(tickets: list[dict]) -> list[dict]:
    return sorted(tickets, key=lambda t: (STATUS_ORDER.get(t["status"], 9),
                                          t["priority"] if t.get("priority") is not None else 9, t["id"]))


def counts_text(c: dict) -> str:
    parts = [f"{c[s]} {s.replace('_', ' ')}" for s in ("in_progress", "open", "blocked") if c.get(s)]
    return ", ".join(parts) or "nothing open"


def asked(t: dict) -> str | None:
    """Alex's answer that no session has picked up yet, if any."""
    last = t["comments"][-1]["text"] if t["comments"] else ""
    if t["status"] == "open" and pebble.ASK_RE.match(t["title"]) and last.startswith(pebble.ANSWER_PREFIX):
        return last[len(pebble.ANSWER_PREFIX):].strip()
    return None


def _out(args, data, text: str) -> None:
    print(json.dumps(data, indent=1, ensure_ascii=False) if getattr(args, "json", False) else text)


def drop_hidden(projects: list[dict], hidden: set[str]) -> tuple[list[dict], int]:
    """The projects with the tickets hidden with Hide (`ticket:<key>:<id>` ids in `hidden`) left out, and how
    many were. Counts are taken again so they match what is listed, as the app's lists do."""
    out, n = [], 0
    for p in projects:
        keep = [t for t in p["tickets"] if f"{p['key']}:{t['id']}" not in hidden]
        n += len(p["tickets"]) - len(keep)
        out.append({**p, "tickets": keep, "counts": pebble.counts(keep)} if len(keep) != len(p["tickets"]) else p)
    return out, n


def cmd_list(args) -> None:
    v = index(args.cached).view(kick=False)
    show_hidden = getattr(args, "hidden", False)
    projects = [p for p in v["projects"] if show_hidden or not p["hidden"]]
    hidden_projects = sum(p["hidden"] for p in v["projects"]) if not show_hidden else 0
    from . import refs
    from .store import Store
    hidden_ids = refs.hidden_ids(Store(), "ticket")
    hidden_tickets = 0
    if show_hidden:   # listed, with a [hidden] mark
        projects = [{**p, "tickets": [{**t, "hidden": True} if f"{p['key']}:{t['id']}" in hidden_ids else t
                                      for t in p["tickets"]]} for p in projects]
    else:
        projects, hidden_tickets = drop_hidden(projects, hidden_ids)
    if args.project:
        projects = [p for p in projects if p["key"].lower() == args.project.lower()]
        if not projects:
            keys = ", ".join(sorted(p["key"] for p in v["projects"] if show_hidden or not p["hidden"]))
            raise TodoError(f"no project {args.project!r} (projects: {keys})")
    asks = [(p["key"], t) for p in sorted(projects, key=lambda p: p["key"].lower())
            for t in ordered(p["tickets"]) if t["ask"]]
    waiting = [(p["key"], t, a) for p in projects for t in p["tickets"] if (a := asked(t)) is not None]
    if getattr(args, "json", False):
        out = {"questions": [{"project": k, **t} for k, t in asks],
               "answered": [{"project": k, "id": t["id"], "title": t["title"], "answer": a} for k, t, a in waiting]}
        if not args.asks:
            out["projects"] = [{k: p[k] for k in ("key", "rel", "path", "counts", "error", "read_at", "hidden")}
                               | {"tickets": ordered(p["tickets"])} for p in projects]
        out["left_out"] = {"projects": hidden_projects, "tickets": hidden_tickets}
        print(json.dumps(out, indent=1, ensure_ascii=False))
        return
    out = [f"Questions ({len(asks)})" if asks else "No questions."]
    for k, t in asks:
        out.append("  " + line(t, k))
        if t.get("recommended"):
            out.append(f"      recommended: {t['recommended']}")
    if waiting:
        out.append(f"\nAnswered, not picked up yet ({len(waiting)})")
        out += [f"  {k}  {t['id']}  {t['title']}\n      you said: {a}" for k, t, a in waiting]
    if not args.asks:
        out.append("")
        detail = args.all or bool(args.project)
        for p in sorted(projects, key=lambda p: p["key"].lower()):
            work = [t for t in p["tickets"] if not t["ask"]]
            if not work and not p["error"] and not detail:
                continue
            head = f"{p['key']}  ({p['rel']}): " + ("hidden" if p["hidden"] else counts_text(pebble.counts(work)))
            if p["error"]:
                head += f"  ERROR: {p['error']}"
            out.append(head)
            if detail:
                out += ["  " + line(t) for t in ordered(work)]
        if not detail:
            out.append("\n`todo ticket list PROJECT` lists one project's tickets; `todo ticket show ID` shows one.")
    if hidden_projects or hidden_tickets:
        bits = [f"{n} {w}{'s' if n != 1 else ''}" for n, w in ((hidden_projects, "project"), (hidden_tickets, "ticket")) if n]
        out.append(f"\n{' and '.join(bits)} hidden, left out (`--hidden` lists them; `todo hidden`).")
    print("\n".join(out).rstrip())


def cmd_show(args) -> None:
    key, t = locate(index(args.cached), args.id)
    out = [line(t, key), f"created {t.get('created')}  updated {t.get('updated')}"]
    if t.get("parent"):
        out.append(f"parent {t['parent']}")
    if t["description"]:
        out += ["", t["description"].rstrip()]
    if t.get("recommended"):
        out += ["", f"recommended: {t['recommended']}  (`todo ticket answer {t['id']} --default`)"]
    for c in t["comments"]:
        out += ["", f"--- {c.get('time')}", c["text"].rstrip()]
    _out(args, {"project": key, **t}, "\n".join(out))


def _lookup(f, *a):
    """Pebble raises LookupError (no such ticket) and ValueError (wrong state); the CLI reports both as TodoError."""
    try:
        return f(*a)
    except (LookupError, ValueError, pebble.PebbleError) as e:
        raise TodoError(str(e).strip("'\"")) from None


def cmd_answer(args) -> None:
    text = " ".join(args.text).strip()
    if bool(text) == bool(args.default):
        raise TodoError("give the answer as text, or --default for the recommended one (not both)")
    idx = index()
    key, t = locate(idx, args.id)
    if args.default:
        if not t.get("recommended"):
            raise TodoError(f"{t['id']} has no recommended default to go with; answer in words")
        text = f"Go with your recommended default: {t['recommended']}"   # the app's one-tap wording
    done = _lookup(idx.answer, key, t["id"], text, True)
    _out(args, {"project": key, "ticket": done}, f"answered {key} {done['id']} ({done['status']}): {text}")


def cmd_file(args) -> None:
    idx = index(cached=True)
    ctx = {"page": args.page, "via": "todo ticket file"}
    folder = None if args.project else (args.folder or os.getcwd())
    shot = None
    if args.screenshot:
        ext = os.path.splitext(args.screenshot)[1].lower().lstrip(".").replace("jpeg", "jpg")
        if ext not in pebble.SHOT_TYPES.values():
            raise TodoError(f"--screenshot must be one of {', '.join(pebble.SHOT_TYPES.values())}")
        shot = (Path(args.screenshot).read_bytes(), ext)
    made = _lookup(lambda: idx.file(args.project, " ".join(args.text), folder=folder, context=ctx,
                                    kind="task" if args.idea else "bug", priority=args.priority, screenshot=shot))
    _out(args, {"ticket": made}, f"filed {made['project']} {made['id']} (P{made['priority']} {made['type']}): {made['title']}")


def cmd_unanswer(args) -> None:
    idx = index()
    key, t = locate(idx, args.id)
    done = _lookup(idx.unanswer, key, t["id"], True)
    _out(args, {"project": key, "ticket": done}, f"took back the answer to {key} {done['id']}; it waits on you again")


def cmd_refresh(args) -> None:
    from .nl import state_dir
    from .route import config_dir
    idx = pebble.Pebble(config_dir(), state_dir())
    idx.refresh(rescan=True)
    v = idx.view(kick=False)
    n = sum(len(p["tickets"]) for p in v["projects"])
    _out(args, v, f"{len(v['projects'])} projects, {n} live tickets")


def cmd_folders(args) -> None:
    from .nl import state_dir
    from .route import config_dir
    idx = pebble.Pebble(config_dir(), state_dir())

    def norm(x: str) -> str:
        p = Path(os.path.expanduser(x.strip()))
        return os.path.normpath(p if p.is_absolute() else idx.root / p)

    cur = idx.settings()
    body = {}
    for key, add, drop in (("extra", args.extra, args.unextra), ("hidden", args.hide, args.unhide)):
        if add or drop:
            gone = {norm(x) for x in drop}
            keep = [x for x in cur[key] if x not in gone]
            body[key] = keep + [x for x in add if norm(x) not in keep]
    if body:
        cur = idx.save_settings(body)   # PebbleError is a TodoError
    text = "\n".join([f"extra (added by hand): {', '.join(cur['extra']) or 'none'}",
                      f"hidden: {', '.join(cur['hidden']) or 'none'}"])
    _out(args, cur, text)


COMMANDS = {"list": cmd_list, "show": cmd_show, "answer": cmd_answer, "file": cmd_file, "unanswer": cmd_unanswer,
            "refresh": cmd_refresh, "folders": cmd_folders}


def run(args, store=None) -> int:
    COMMANDS[args.ticket_cmd](args)
    return 0
