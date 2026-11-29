"""`todo runs / activity / reply / seen / stop / again / model / chat` and `todo job activity`: the
app's Claude tab, task watch page and chats from the command line (docs/cli-parity.md). Thin
wrappers over runs.py, actions.py and chat.py, the functions the routes call; `--json` prints
exactly the route's body."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
from pathlib import Path

from . import actions, attachments, brief, chat, chatname, chatsearch, chatwake, runner, runs, voicechat
from .model import TodoError, resolve


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")


def add_parser(sub) -> None:
    p = sub.add_parser("runs", help="recent Claude runs, newest first (the app's Claude tab)")
    p.add_argument("--task", help="only this task's runs")
    p.add_argument("-n", type=int, default=20, help="how many (default 20)")
    p.add_argument("--current", action="store_true",
                   help="also the latest run of every open task older than the newest N (what the app loads)")
    _common(p)

    p = sub.add_parser("activity", help="a task's Claude runs and steps (the app's watch page)")
    p.add_argument("task")
    p.add_argument("--after", type=int, default=0, help="only steps with an id above this")
    p.add_argument("--follow", action="store_true", help="keep printing new steps until Ctrl-C")
    _common(p)

    p = sub.add_parser("reply", help="answer a Claude task: continues its session, or (no session) hands it back with your answer")
    p.add_argument("task")
    p.add_argument("text", nargs="+")
    p.add_argument("--attach", nargs="+", metavar="FILE", default=[], help="files to send with the message (a chat's message files)")
    p.add_argument("--quote", metavar="TEXT", help="a passage the message is about (Claude reads it quoted above your words)")
    chatwake.cli_flags(p, explicit=False)
    _common(p)

    p = sub.add_parser("brief", help="a Claude task's result as the app shows it: the gist, the parts for you, next and "
                       "changed, the rest folded by heading (docs/design-skimmable-output.md)")
    p.add_argument("task")
    p.add_argument("--all", action="store_true", help="print the folded parts too")
    _common(p)

    p = sub.add_parser("read", aliases=["seen"],
                       help="mark a task's newest finished Claude run read (--unread: unread again; `seen` is the old name)")
    p.add_argument("task", nargs="?")
    p.add_argument("--unread", action="store_true")
    p.add_argument("--all", action="store_true", help="mark every unread finished run read")
    _common(p)

    p = sub.add_parser("stop", help="stop a task's running Claude job")
    p.add_argument("task")
    _common(p)

    p = sub.add_parser("again", help="run a finished Claude job again (undo its completion, give it back to Claude)")
    p.add_argument("task")
    chatwake.cli_flags(p, explicit=False)
    _common(p)

    p = sub.add_parser("model", help="the model a Claude task runs on: a name, or `none` for the default")
    p.add_argument("task")
    p.add_argument("model")
    _common(p)

    p = sub.add_parser("chat", help="start a chat with Claude (it runs as a Claude task; follow it with `todo activity`)")
    p.add_argument("text", nargs="*")
    p.add_argument("--about", help="a task the chat is about")
    p.add_argument("--quote", metavar="TEXT", help="with --about, --ticket or --view: the passage of it the chat is about (the app's Chat on a part of a result or a text selection)")
    p.add_argument("--view", metavar="NAME", help="a saved view the chat is about: its name, filter and the tasks it shows now (todo view list; the app's Chat about this on a list)")
    p.add_argument("--ticket", metavar="ID", help="a Pebble ticket the chat is about (an Ask Alex: talk it through, then have Claude answer it)")
    p.add_argument("--cwd", help="the folder it works in")
    p.add_argument("--incognito", action="store_true", help="leave no trace; erase with --erase")
    p.add_argument("--attach", nargs="+", metavar="FILE", default=[], help="files to send with the first message")
    p.add_argument("--keep", metavar="MINUTES", help="with --incognito: keep it this many minutes idle instead of erasing it when you leave ('leave' = erase on leave)")
    p.add_argument("--set-keep", nargs=2, metavar=("ID", "MINUTES"), help="change an incognito chat's keep time ('leave' = erase on leave)")
    p.add_argument("--erase", metavar="ID", help="end an incognito chat and erase it")
    p.add_argument("--search", metavar="WORDS", help="find chats by words anywhere in them (the app's chat search box); \"/regex/\" for a regular expression")
    p.add_argument("--ai", action="store_true", help="with --search: have a cheap Claude read the chats and pick the matches")
    p.add_argument("--quick", action="store_true", help="with --search: a fast Claude (about 1 s) picks matches from each chat's title and Alex's words")
    p.add_argument("--name", metavar="CHAT", help="title a chat with a short AI description of what it is about (the dispatcher does this "
                   "after a chat's first turn); 'all' names every open chat still titled with its first line")
    p.add_argument("--voice", metavar="FILE", help="a recording: transcribed by Whisper and sent as your message, Claude answering "
                   "for the ear (the watch walkie-talkie, docs/watch-chat.md); a new chat, or with --to a reply")
    p.add_argument("--to", metavar="CHAT", help="with --voice: the chat to reply in")
    p.add_argument("--refile", metavar="CHAT", help="move a chat out of its scratch folder into the folder its topic belongs in "
                   "(routed by a cheap Claude; a new topic folder if none fits): its transcripts, files and runs "
                   "(docs/chat.md \"Topic folders\"); 'all' = every chat in scratch, IDs comma-separated")
    p.add_argument("--into", metavar="FOLDER", help="with --refile: this folder (under life/ or absolute) instead of routing")
    p.add_argument("--dry-run", action="store_true", help="with --refile: say where each would go, move nothing")
    p.add_argument("--archived", action="store_true", help="with --refile all: archived chats too")
    _common(p)


def add_job_parser(js) -> None:
    q = js.add_parser("activity", help="a job's runs and steps (the app's job watch page)")
    q.add_argument("name")
    q.add_argument("--after", type=int, default=0, help="only steps with an id above this")
    _common(q)


def emit(args, data, text: str) -> None:
    if args.json:
        print(json.dumps(data, indent=1, ensure_ascii=False))
    elif text:
        print(text)


def _t(stamp: str | None) -> str:
    return (stamp or "")[:16].replace("T", " ")


def run_line(r: dict) -> str:
    bits = [f"{r['status']:<11}", _t(r["started"]), f"{r['steps']:>3} steps"]
    if r["cost_usd"]:
        bits.append(f"${r['cost_usd']:.2f}")
    if r["model"]:
        bits.append(r["model"])
    if r["seen"] is None and r["finished"]:
        bits.append("unread")
    return f"{r['task']}  {r['title'][:50]:<50}  " + "  ".join(b for b in bits if b)


def step_line(s: dict) -> str:
    return f"{_t(s['time'])[11:]}  {s['kind']:<8} {s['summary']}"


def _activity_text(a: dict) -> str:
    out = [a["title"] + ("  (running)" if a["running"] else "")]
    sub = a.get("subtasks")
    if sub and sub["total"]:
        out.append(f"subtasks {sub['done']}/{sub['total']}")
    for r in a["runs"]:
        out.append(f"run {r['key']}: {r['status']}  {_t(r['started'])}  {r['steps']} steps"
                   + (f"  session {r['session_id']}" if r["session_id"] else ""))
        for rep in r["replies"]:
            out.append(f"  reply ({rep['status']}): {rep['text'][:80]}")
        if r["result"]:
            out.append("  result: " + str(r["result"]).strip().replace("\n", "\n    "))
        if r["error"]:
            out.append(f"  error: {r['error']}")
        out += [f"  file {f['path']}" for f in r["files"]]
    out += [f"{'attachment' if x.get('attached') else 'artifact'} {x['kind']} {x.get('path') or x.get('url')}" for x in a.get("artifacts", [])]
    out += [step_line(s) for s in a["steps"]]
    return "\n".join(out)


def cmd_brief(args, store, today) -> None:
    tasks = store.read()
    t = resolve(tasks, args.task)
    text = (t.get("assignee_result") or "").strip()
    if not text:   # no result yet: Claude's newest note entry (a question it handed back)
        entries = re.findall(r"^\[\d{4}-\d\d-\d\d Claude\] ?(.*?)(?=^\[\d{4}-\d\d-\d\d \w+\]|\Z)", t["notes"], re.M | re.S)
        text = entries[-1].strip() if entries else ""
    if not text:
        raise TodoError(f"{t['id']} has nothing from Claude")
    data = {"id": t["id"], **brief.brief(text)}
    emit(args, data, brief.render(data, everything=args.all))


def cmd_runs(args, store, today) -> None:
    task = resolve(store.read(), args.task)["id"] if args.task else None
    data, _ = runs.list_runs(store, args.n, task, args.current)
    emit(args, data, "\n".join(run_line(r) for r in data["runs"]) or "no Claude runs")


def _follow(args, store, a: dict) -> None:
    tid = a["task"]
    shown = {x["id"] for x in a["steps"]}   # a step is also re-sent when it is updated (a tool gets its result)
    for item in runs.follow(store, runs.parse_cursor(a["cursor"]), task=tid):
        if item is None:
            continue
        event, data, _ = item
        if args.json:
            print(json.dumps({"event": event, "data": data}, ensure_ascii=False), flush=True)
        elif event == "step" and data["id"] not in shown:
            shown.add(data["id"])
            print(step_line(data), flush=True)
        elif event == "run":
            print(f"run {data['key']}: {data['status']}", flush=True)


def cmd_activity(args, store, today) -> None:
    data, _ = runs.activity(store, args.task, args.after)
    if not args.follow:
        emit(args, data, _activity_text(data))
        return
    # --follow: what is there now, then new steps as they arrive (with --json: one JSON object per line)
    print(json.dumps({"event": "activity", "data": data}, ensure_ascii=False) if args.json else _activity_text(data),
          flush=True)
    try:
        _follow(args, store, data)
    except KeyboardInterrupt:
        pass


def cmd_reply(args, store, today) -> None:
    text = " ".join(args.text)
    t = resolve(store.read(), args.task)
    a, _ = runs.activity(store, t["id"])
    if a["can_reply"]:
        ids = [attachments.add_file(store, t["id"], f)["id"] for f in args.attach]
        data, _ = runs.reply(store, args.source, t["id"], text, ids, quote=args.quote)
        emit(args, data, f"reply queued on run {data['run']['key']} ({data['run']['status']})" if data["run"]
             else "reply queued: Claude answers it after the chat's first turn")
    else:   # no session to continue: hand the task back with the answer, as the app does
        if args.attach:
            raise TodoError("no session to send files to yet: `todo attach` them to the task instead")
        if args.quote and args.quote.strip():
            text = runner.reply_text({"text": text, "quote": args.quote})
        data, _ = actions.answer(store, args.source, t["id"], text, today=today)
        emit(args, data, f"answered {data['id']}: {data['title']} (back with Claude)")
    chatwake.follow(store, args.source, t["id"], args.no_notify_chat)   # a chat hears how it went


def cmd_seen(args, store, today) -> None:
    if args.all:
        data, _ = runs.mark_all_seen(store)
        emit(args, data, f"marked {len(data['runs'])} run(s) read")
        return
    if not args.task:
        raise TodoError("name a task, or use --all")
    data, _ = runs.mark_seen(store, args.task, not args.unread)
    emit(args, data, f"{data['run']['task']}: {'unread' if args.unread else 'read'}")


def cmd_stop(args, store, today) -> None:
    data, _ = runs.stop(store, args.task)
    emit(args, data, f"{data['outcome']}: run {data['run']['key']}")


def cmd_again(args, store, today) -> None:
    t, _ = actions.run_again(store, args.source, args.task, today=today)
    chatwake.follow(store, args.source, t["id"], args.no_notify_chat)
    emit(args, t, f"{t['id']}: {t['title']} -> Claude again")


def cmd_model(args, store, today) -> None:
    t, _ = actions.set_model(store, args.source, args.task, args.model, today=today)
    m = [g for g in t["tags"] if g.lower().startswith("model:")]
    emit(args, t, f"{t['id']}: model {m[0][6:] if m else 'default'}")


def ticket_field(tid: str) -> dict:
    """POST /api/chats's `ticket` for a ticket id, found across every project (todo ticket)."""
    from . import cli_ticket
    idx = cli_ticket.index(cached=True)
    key, t = cli_ticket.locate(idx, tid)
    path = next(p for p, k in idx.keys().items() if k == key)
    return {"project": path, "id": t["id"], "title": t["title"]}


def view_field(store, name: str, today) -> dict:
    """POST /api/chats's `view` for a saved view: its name, filter and the ids `todo list --view` shows."""
    from . import savedviews, views
    v = savedviews.find(store, name)
    rows = views.list_rows(store, today, q=v["query"] or None)["tasks"]
    return {"name": v["name"], "query": v["query"] or "", "ids": [t["id"] for t in rows]}


def cmd_chat(args, store, today) -> None:
    if args.search is not None:
        data = (chatsearch.quick if args.quick else chatsearch.ask if args.ai else chatsearch.search)(store, args.search)
        lines = [f"{r['id']}  {r['created'][:10]}  {r['title']}" + ("  (archived)" if r["archived"] else "")
                 + (f"\n      {r['why']}" if r.get("why") else f"\n      {r['snippet']}" if r.get("snippet") else "")
                 for r in data["results"]]
        emit(args, data, "\n".join(lines) or "no chats match")
        return
    if args.refile:
        from . import chatmove
        res = chatmove.refile_cmd(store, args.refile, to=args.into, dry_run=args.dry_run, archived=args.archived)
        lines = [f"{r['id']}  {r['status']:<10} {(r['rel'] if str(r['rel']).startswith('/') else 'life/' + r['rel']) if r.get('rel') else ''}  {r['title'][:60]}"
                 + (f"\n      {r['why']}" if r.get("why") else f"\n      {r['reason']}" if r.get("reason") else "")
                 for r in res]
        emit(args, {"refiled": res}, "\n".join(lines) or "no chats in scratch folders")
        return
    if args.name:
        named = chatname.name_cmd(store, args.name)
        emit(args, {"named": [{"id": i, "title": t} for i, t in named]},
             "\n".join(f"{i}  {t}" for i, t in named) or "nothing to name")
        return
    if args.set_keep:
        data, _ = chat.set_keep(store, *args.set_keep)
        emit(args, data, f"{data['id']}: " + (f"kept {data['keep_min']} min idle" if data["keep_min"] else "erased when you leave"))
        return
    if args.erase:
        data, _ = chat.erase(store, args.erase)
        emit(args, data, f"erased {data['erased']}")
        return
    if args.voice:
        _voice(args, store, today)
        return
    if args.attach and args.incognito:
        raise TodoError("an incognito chat takes no attachments")
    body = {"text": " ".join(args.text), "about": args.about, "cwd": args.cwd, "incognito": args.incognito,
            "keep_min": args.keep, "quote": args.quote, "ticket": ticket_field(args.ticket) if args.ticket else None,
            "hold": bool(args.attach), "view": view_field(store, args.view, today) if args.view else None}
    data, _ = chat.start(store, args.source, {k: v for k, v in body.items() if v}, today)
    if args.attach:   # as the app does: made held, the files attached, then let go
        ids: list[int] = []
        try:
            for f in args.attach:
                ids.append(attachments.add_file(store, data["id"], f)["id"])
        finally:   # a bad file still lets the chat start, with the files that made it
            chat.release(store, data["id"], ids)
    emit(args, data, f"chat {data['id']} started; watch it: todo activity {data['id']} --follow")


def _voice(args, store, today) -> None:
    src = Path(args.voice).expanduser()
    if not src.is_file():
        raise TodoError(f"not a file: {src}")
    tid = resolve(store.read(), args.to)["id"] if args.to else "new"
    with tempfile.TemporaryDirectory(prefix="voice-") as d:   # post() moves its file; keep the caller's
        tmp = Path(d) / src.name
        shutil.copy2(src, tmp)
        data = voicechat.post(store, args.source, tid, tmp, args.about, today)
    emit(args, data, f"chat {data['id']} {'started' if data['new'] else 'reply queued'}: heard \"{data['text']}\" "
         f"({data['seconds']['transcribe']} s, {data['via']}); watch it: todo activity {data['id']} --follow")


def cmd_job_activity(args, store) -> None:
    data, _ = runs.job_activity(store, args.name, args.after)
    emit(args, data, _activity_text({**data, "subtasks": None}))


COMMANDS = {"brief": cmd_brief, "runs": cmd_runs, "activity": cmd_activity, "reply": cmd_reply, "read": cmd_seen, "seen": cmd_seen, "stop": cmd_stop,
            "again": cmd_again, "model": cmd_model, "chat": cmd_chat}
