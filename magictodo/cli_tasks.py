"""`todo capture / summary / glance / history`, and done / snooze / archive / unarchive over several
tasks (docs/cli-parity.md). Thin wrappers: each calls the function the matching route calls
(actions.capture, views.summary, views.glance, history.rows, actions.complete/snooze/archive/unarchive),
and `--json` prints what the route returns. With several tasks the JSON is a list of the task bodies
(one task: the one body, as before); the app's completeMany/snoozeMany/archiveMany are the same loop."""

from __future__ import annotations

import argparse
import datetime as dt
import sys

from . import actions, agenda, calevents, chatwake, history, pebble, savedviews, views
from .dates import DateError, parse_snooze
from .model import TodoError

Names = list[str]


# The app's priority words (design-ground-up-ui.md 3.4) beside the stored values; argparse applies this
# before checking `choices`, so `--priority someday` and `--priority low` both work.
PRIORITY_WORDS = {"important": "high", "normal": "none", "someday": "low"}


def priority_word(value: str) -> str:
    return PRIORITY_WORDS.get(value.lower(), value.lower())


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")


def add_parser(sub) -> None:
    p = sub.add_parser("capture", help="save what was typed or said as a task at once, exactly as typed")
    p.add_argument("text", nargs="+", help="the words (several words need no quotes)")
    p.add_argument("--parent", help="put it under this task (id or title fragment)")
    p.add_argument("--list", help="list name")
    p.add_argument("--due", help="YYYY-MM-DD[THH:MM], today, tomorrow, +3d, friday")
    p.add_argument("--claude", action="store_true", help="give it to Claude (assignee claude)")
    p.add_argument("--cwd", help="working directory for a Claude job (with --claude)")
    p.add_argument("--priority", type=priority_word, choices=("high", "low", "none"),
                   help="important (or high), normal, someday (or low)")
    chatwake.cli_flags(p, explicit=False)
    _common(p)

    p = sub.add_parser("voice", help="one spoken command as HA Assist sends it: HA's matcher, else claude -p (POST /api/voice)")
    p.add_argument("text", nargs="+", help="the words (several words need no quotes)")
    p.add_argument("--room", help="where it was said: a task it hands to Claude is answered aloud there")
    p.add_argument("--device", help="the satellite (entity or device id) that heard it; its HA area is the room")
    _common(p)

    p = sub.add_parser("summary", help="what is due for Alex, as Home Assistant reads it (GET /api/summary)")
    _common(p)

    p = sub.add_parser("agenda", help="what sits on each day, from today through six days on (GET /api/agenda)")
    p.add_argument("--from", dest="frm", metavar="DAY", help="first day (the words --due takes; default today)")
    p.add_argument("--to", metavar="DAY", help="last day (default: six days after --from)")
    p.add_argument("-f", "--filter", dest="filter", metavar="QUERY", help="a filter, as `todo list -f`")
    p.add_argument("--view", metavar="NAME", help="use a saved view's filter (todo view list); -f adds to it")
    p.add_argument("--projected", action="store_true", help="include projected repeats (not built yet)")
    p.add_argument("--done", action="store_true", help="include what was completed on days up to today")
    p.add_argument("--events", action="store_true",
                   help="include his Google Calendar's events, read-only (GET /api/calendar; feed refreshed every 15 min)")
    _common(p)

    p = sub.add_parser("glance", help="the phone widget / watch payload: due list, jobs needing Alex, counts")
    p.add_argument("--view", metavar="NAME", help="a saved view's rows instead of the due list (todo view list)")
    _common(p)

    p = sub.add_parser("history", help="the event log the app's History screen shows, newest first")
    p.add_argument("--mine", action="store_true", help="only changes made by Alex (app, Keep, voice, CLI); same as --by me")
    p.add_argument("--by", choices=history.BY, help="me: Alex's own changes; claude: everyone else's (Claude, phrases, the housekeeper)")
    p.add_argument("-n", type=int, default=20, help="how many rows (default 20, at most 500)")
    p.add_argument("--before", metavar="EVENT", help="only rows older than this event id")
    p.add_argument("-f", "--filter", metavar="QUERY", help="History's find over the whole log: words, \"a phrase\", /regex/, "
                   "title:, created:<7d (write a leading minus as --filter=-word)")
    _common(p)

    p = sub.add_parser("done", help="complete tasks (a repeating one is rescheduled)")
    p.add_argument("task", nargs="+", help="one or more tasks")
    p.add_argument("--at", help="date it was actually done (default today)")
    p.add_argument("--took", help="how long it took: 20m, 1h30m (else a running timer measures it)")
    _common(p)

    p = sub.add_parser("snooze", help="snooze tasks: put them away until a later day without completing them")
    p.add_argument("task", nargs="+", help="one or more tasks; for one task the day may follow it "
                   "(`snooze milk sat`)")
    p.add_argument("--until", help="tomorrow (default), sat, 3d, weekend, next week, 2026-11-20")
    _common(p)

    for name, hlp in (("archive", "archive tasks and their subtasks (there is no delete)"),
                      ("unarchive", "bring archived tasks (and what was archived with them) back")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("task", nargs="+", help="one or more tasks")
        _common(p)


def _each(args, names: Names, fn, word: str, describe, td) -> None:
    """Run `fn(name)` for each task in order. A failure stops there: what was already done is
    listed on stderr before the error, so nothing is silently half-applied."""
    from .cli import emit
    done = []
    try:
        for n in names:
            done.append(fn(n)[0])
    except TodoError:
        for t in done:
            print(f"{word}: " + describe(t, td), file=sys.stderr)
        raise
    emit(args, done[0] if len(names) == 1 else done, "\n".join(f"{word}: " + describe(t, td) for t in done))


def cmd_done(args, store, td):
    from .cli import describe

    def one(n):
        return actions.complete(store, args.source, n, at=args.at, took=args.took, today=td)
    _each(args, args.task, one, "done", lambda t, td: (f"next due {t['due']}: " if t["status"] == "open" else "") + describe(t, td), td)


def cmd_snooze(args, store, td):
    from .cli import describe
    names, until = list(args.task), args.until
    if until is None and len(names) > 1:
        # Older form `snooze milk sat`: a last word that is a day is the day, not a task.
        try:
            parse_snooze(names[-1], td)
            until = names.pop()
        except DateError:
            pass

    def one(n):
        return actions.snooze(store, args.source, n, until, today=td)
    _each(args, names, one, "snoozed", lambda t, td: f"until {dt.date.fromisoformat(t['hide_until']):%a %Y-%m-%d}: " + describe(t, td), td)


def cmd_archive(args, store, td):
    from .cli import describe
    _each(args, args.task, lambda n: actions.archive(store, args.source, n), "archived", describe, td)


def cmd_unarchive(args, store, td):
    from .cli import describe
    _each(args, args.task, lambda n: actions.unarchive(store, args.source, n), "unarchived", describe, td)


def cmd_capture(args, store, td):
    from .cli import describe, emit, nonable
    fields = {"text": " ".join(args.text), "parent": args.parent, "list": nonable(args.list), "due": args.due,
              "assignee": "claude" if args.claude else None, "assignee_cwd": args.cwd, "priority": None if args.priority == "none" else args.priority}
    t, _ = actions.capture(store, args.source, {k: v for k, v in fields.items() if v is not None}, today=td)
    if args.claude:
        chatwake.follow(store, args.source, t["id"], args.no_notify_chat)
    emit(args, t, "captured: " + describe(t, td))


def cmd_voice(args, store, td):
    from . import voice
    from .cli import emit
    rec = voice.assist(" ".join(args.text), room=args.room, device=args.device)
    emit(args, rec, f"{rec['result']}  ({rec['path']}, {rec['ms']} ms)")


def cmd_summary(args, store, td):
    from .cli import emit
    s = views.summary(store, td)
    emit(args, s, "\n".join([s["text"], f"{s['due_today']} due today, {s['overdue']} overdue, "
                             f"{s['claude']} with Claude"]))


def cmd_agenda(args, store, td):
    from .cli import emit
    a = agenda.agenda(store, td, frm=args.frm, to=args.to, q=savedviews.combine(store, args.view, args.filter), projected=args.projected, done=args.done,
                      events=args.events)
    lines = []
    if a["overdue"]:
        lines.append("overdue:")
        lines += [f"  {it['title']}  (since {it['day']})" for it in a["overdue"]]
    for d in a["days"]:
        c = d["claude"]
        extra = (f"  claude: {c['start']} start" if c["start"] else "") + \
                (f"  claude: {c['finished']} finished" if c["finished"] else "")
        lines.append(f"{d['day']}  {d['count']}" + (f" ~{d['minutes']}m" if d["minutes"] else "") + extra)
        lines += [f"  · {calevents.label(e)}" for e in d.get("events", [])]
        for it in d["items"]:
            mark = {"done": "x", "projected": "~", "wake": "z"}.get(it["kind"], "-")
            lines.append(f"  {mark} {it['time'] + ' ' if it['time'] else ''}{it['title']}"
                         + (f"  (late {it['late_days']}d)" if it["late_days"] else ""))
    lines.append(a["speech"])
    emit(args, a, "\n".join(lines))


def cmd_glance(args, store, td):
    from .cli import emit
    try:
        from .nl import state_dir
        from .route import config_dir
        asks = views.ask_count(pebble.Pebble(config_dir(), state_dir()))
    except Exception:   # no Pebble view here: the count is only a convenience
        asks = 0
    from . import chatsearch
    g = views.glance_payload(store, td, asks, chatsearch.for_watch(store), view=args.view)
    lines = [g["text"]]
    lines += [f"  needs you: {n['title']}" + (f" - {n['question']}" if n["question"] else "") for n in g["needs_you"]]
    lines.append(f"running {g['running']}, queued {g['queued']}, unread {len(g['finished_unread'])}, "
                 f"Ask Alex questions {g['questions']}")
    emit(args, g, "\n".join(lines))


def cmd_history(args, store, td):
    from .cli import emit
    if args.n < 1:
        raise TodoError("-n must be at least 1")
    h = history.rows(store, store.read(), limit=args.n, before=args.before,
                     by="me" if args.mine else args.by, q=args.filter)
    lines = [f"{e['time'][:16].replace('T', ' ')}  {e['id']}  {e['source']:<8} {e['title']}: {e['text']}"
             + ("  (undone)" if e["undone"] else "") for e in h["events"]]
    if h["more"] and h["events"]:
        lines.append(f"... more: --before {h['events'][-1]['id']}")
    if "matched" in h:
        lines.append(f"{h['matched']} match{'' if h['matched'] == 1 else 'es'} in all")
    emit(args, h, "\n".join(lines) or "no history")


COMMANDS = {"capture": cmd_capture, "voice": cmd_voice, "summary": cmd_summary, "agenda": cmd_agenda, "glance": cmd_glance, "history": cmd_history,
            "done": cmd_done, "snooze": cmd_snooze, "archive": cmd_archive, "unarchive": cmd_unarchive}
