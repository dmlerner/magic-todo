"""Chat with Claude (docs/chat.md): a chat is a top-level task assigned to Claude with the extra field
`chat: {"about": <task id> | None}`. Its first message is the title (first line, 80 characters) and the
notes (all of it). It runs through dispatch like a Claude job (CHAT_PROMPT instead of PROMPT, settled by
dispatch.finish_chat: no status line, the task stays open), and later turns are the ordinary reply path
with Alex's text verbatim. This module holds what is specific to chats: making one, its folder rule and
its prompt.

An incognito chat (todo smwj, docs/chat.md "Incognito") runs in a throwaway folder of its own, under
Claude Code's sandbox (Bash can write only there and has no network; the file tools are refused
elsewhere; no MCP servers, no skills), and ending it (`purge`, DELETE /api/chats/<id>, or `sweep` after
`incognito_idle_min` idle) erases the task, its steps and runs, the folder, the run logs, the text in the
metrics and Claude's own session files. It never reaches data/ or a snapshot (store.INCOGNITO)."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import shutil
from pathlib import Path

from . import ops, topics
from .model import NotFound, TodoError, ancestors, children, path_title, resolve
from .runner import LEAN, TODO, ddir, latest_run, log, state_dir, state_lock

TITLE_MAX = 80
NOTE_MARK = re.compile(r"\n\n\[\d{4}-\d\d-\d\d Claude\]")   # what routing appends to the notes

CHAT_PROMPT = """\
Alex is talking to you from his to-do app, as in the Claude app. Answer conversationally, in Markdown,
and be brief unless he asks for depth. This is a chat, not a job: there is no STATUS line, no progress
bar of subtasks, and nothing to complete or hand back.

## Your job: answer fast, never do the work

This chat is Alex's quick way to check on things: what's the status, what's on the list, where is X,
how did Y go. Answer from a few quick reads (the to-do list, tickets, docs, logs, git history) and reply.
Answer the follow-up he would ask next in the same reply (make that extra quick read now) instead of
ending with "I didn't check X, want me to?" (todo h2da). If the obvious next step is real work he
plainly wants, file the job below and give him its id instead of offering it.
You never do the work yourself: no building, fixing, editing code or docs, commits, long research or
subagents. When he asks for work ("yes, do it", "fix that", "make a dashboard"), even a small change,
file it as a Claude job and tell him its id:
`{todo} add "<what to do>" --assign claude --cwd <project folder> --notes "<context from this chat>"`
(add `--parent <id>` when it belongs under an existing task). The dispatcher starts it within seconds
and he follows it in the app. Write the notes so a fresh session can start without this chat.
You will hear back here: when a job you filed finishes (done, failed, or needs Alex), an automatic
message with its outcome wakes this chat, and you tell him how it went. So you can say "I'll tell you
here when it's done". If he doesn't want to hear back about one, add `--no-notify-chat`.

## Where you are

Your working directory is {cwd}; its CLAUDE.md rules apply. Read and run things to answer him, but
don't change files: that goes in a job. Other Claude sessions (jobs, his terminal) may be working here.
You can read and change Alex's to-do list with {todo} (see `{todo} --help`); `{todo} show <id>` shows a task.
To point him at something, a task id or ticket id in your reply is enough (the app links it); for a doc, view,
job or project, put the link `{todo} link <ref>` prints (`doc:<project key>:<path>`, `view:today`, `job:<name>`).
To show him an image in a reply: `{todo} attach {chat} FILE` prints `attached <ID> ...`; then write
`![what it shows](attachment:<ID>)`. Only images attached that way appear (remote image URLs never load).
{about}
## How to work

{lean}
## Alex's message

{text}{files}"""

INCOGNITO_PROMPT = """\
Alex is talking to you from his to-do app, as in the Claude app. Answer conversationally, in Markdown,
and be brief unless he asks for depth. This is a chat, not a job: there is no STATUS line, no progress
bar of subtasks, and nothing to complete or hand back. Answer the follow-up he would ask next in the
same reply (make that extra read now) instead of ending with "I didn't check X, want me to?".

## This chat is incognito

When Alex ends it ({erasure}) the chat, your folder and your session transcript are
erased. It must leave no trace and change nothing outside your folder:
- Your working directory, {cwd}, is a throwaway folder: the only place you may create or change files
  (scratch scripts, copies, notes). Bash runs in a sandbox where everything else is read-only and the
  network is blocked, and the file tools are refused outside this folder. Don't try to get around either.
- You may read anything on this machine, and the web through WebSearch and WebFetch.{project}
- His to-do list: read {tasks_json} (the latest export). The `todo` CLI can't open the database here.
- Asked to change a file elsewhere, say you can't in an incognito chat: show the change as a diff, or make
  the changed copy in your folder.
- Nothing that touches the outside world or Alex's data: no email, messages, notifications, posts, forms,
  purchases, commits or pushes, no to-do list, Keep or Home Assistant changes, no memories, CLAUDE.md
  edits, notes or logs about this chat anywhere.
{about}
## How to work

{lean}
## Alex's message

{text}"""

# A chat started from a reply box on a job that has a session (todo 8fgc): the first turn resumes a copy
# of the job's own session (--fork-session), so this Claude knows everything the job did and asked.
FORK_PROMPT = """\
Alex opened a chat with you about this job (task {about}: {title}) from his to-do app, to talk it
through with you before he answers. This is a side conversation in a copy of your session: nothing you
say here reaches the job, and the job's own session is unchanged and still waits for his answer.

Answer him conversationally, in Markdown, and be brief unless he asks for depth. This is a chat, not
the job: no STATUS line, no progress-bar subtasks, nothing to complete or hand back, and don't carry on
the job's work here (read and run things to answer him, but change no files). Answer the follow-up he
would ask next in the same reply (make that extra read now) instead of ending with "want me to check X?".
{send}
To show him an image in a reply: `{todo} attach {chat} FILE` prints `attached <ID> ...`; then write
`![what it shows](attachment:<ID>)`. Only images attached that way appear (remote image URLs never load).

## Alex's message

{text}{files}"""

SEND_REPLY = """
When he has decided and asks you to pass it on ("tell it to go with B", "send that"), send it to the job:
`{todo} reply {about} "<his answer, with what you two settled, written so the job can act on it alone>"`.
That continues the job's own session with it. Only when he asks; then tell him it is sent. Other work he
asks for goes in a new Claude job: `{todo} add "<what>" --assign claude --cwd <folder> --notes "<context>"`.
"""

# The question a job handed back, for a chat about it that does not fork its session.
HANDED_BACK = """Claude worked on this and handed it back to him with:
{result}
"""

QUOTE_MAX = 4000
QUOTE = """
## The part he means

He opened this chat from this passage of it:

{quote}
"""


SEND_TICKET = """
When he has decided and asks you to send it, answer the ticket: `{todo} ticket answer {id} "<his answer,
with what you two settled>"` (a comment on it, and the ticket set open for its next session). Only when he
asks; then tell him it is sent.
"""

TICKET = """
## What he is asking about

Pebble ticket {id} in {project}{title}. `{todo} ticket show {id}` shows it in full (description,
recommended default, comments); read it before you answer.
{send}"""

PROJECT_LINE = """
- He is asking about the project in {folder}: read its CLAUDE.md for context. Its rules about changing
  things don't apply, because here you change nothing there."""

# A chat about a list (docs/design-skimmable-output.md 2.3, UI 15b): the view's name, its query and the
# items it showed when he asked, in order.
VIEW_IDS_MAX = 300    # ids kept on the chat
VIEW_LINES_MAX = 120  # of them, written into the prompt
VIEW = """
## What he is asking about

The list he was looking at in the app: the view "{name}"{query}. It showed {count}, in this order
(`{todo} show <id>` gives one in full):
{lines}"""

ABOUT = """
## What he is asking about

Task {id}: {path}
{notes}{subtasks}{result}"""


def is_chat(task: dict | None) -> bool:
    """Whether the task is a chat (the app and dispatch go by this field, not by assignee)."""
    return bool(task) and isinstance(task.get("chat"), dict)


def last_said(task: dict) -> float:
    """When Alex last spoke in the chat (its `said` stamp, set on each message; else when it was made),
    as epoch seconds: the chat lists go newest first by this (todo sb03)."""
    stamp = (task.get("chat") or {}).get("said") or task["created"]
    return dt.datetime.fromisoformat(stamp).timestamp()


def is_incognito(task: dict | None) -> bool:
    return is_chat(task) and bool(task["chat"].get("incognito"))


WRIST_SOURCES = ("watch", "ha")   # the Wear app, or a notification's Reply button (spoken on the watch)
DESK_SOURCES = ("web", "android", "cli")


def wrist_meta(meta: dict, source: str) -> dict | None:
    """docs/watch-chat.md "Push every turn": a chat Alex last spoke to from the watch (or a notification's
    Reply) pushes every answer, whole, with a Reply button, since he isn't watching the app. Speaking from the
    app again turns that off. Returns the new chat meta, or None when nothing changes."""
    if source in WRIST_SOURCES and not meta.get("wrist"):
        return {**meta, "wrist": True}
    if source in DESK_SOURCES and meta.get("wrist"):
        return {k: v for k, v in meta.items() if k != "wrist"}
    return None


WRIST_TEXT_MAX = 1500   # a phone notification's payload is small (FCM: 4 KB in all)


def wrist_text(text: str, n: int = WRIST_TEXT_MAX) -> str:
    """Claude's answer for a notification or the watch: Markdown marks dropped, lines kept, code as [code]."""
    t = re.sub(r"```.*?```", "[code]", text or "", flags=re.S)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", lambda m: f"[image: {m[1]}]" if m[1] else "[image]", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"^\s{0,3}(?:#{1,6}|>)\s+", "", t, flags=re.M)
    t = re.sub(r"^\s{0,3}[-*+]\s+", "• ", t, flags=re.M)
    t = re.sub(r"(\*\*|__|`|~~)", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def incognito_root() -> Path:
    return state_dir() / "incognito"


def incognito_dir(tid: str) -> Path:
    return incognito_root() / tid


def shown_title(task: dict | None, title: str = "") -> str:
    """The title for logs (the journal keeps them): an incognito chat's is never written."""
    return "(incognito chat)" if is_incognito(task) else (task["title"] if task else title)


def message(task: dict) -> str:
    """Alex's first message: the notes without anything routing appended."""
    notes = NOTE_MARK.split(task["notes"], maxsplit=1)[0]
    return (notes if notes.strip() else task["title"]).strip()


def is_scratch(folder: str | Path | None) -> bool:
    """A dispatch scratch folder (work/<id>), live or a test's."""
    from . import dispatch
    if not folder:
        return False
    p = Path(os.path.expanduser(str(folder)))
    return p.parent in (dispatch.work_root(), dispatch.LIVE_SCRATCH)


def chat_folder(tasks: dict, about: str | None) -> str | None:
    """The folder a chat about task `about` should run in: an assignee_cwd on it or the nearest
    ancestor that has one, or a scratch folder (dispatch.work_root) that already exists for it or an
    ancestor; else None (the router places the chat from its first message)."""
    from . import dispatch
    if not about or about not in tasks:
        return None
    for x in [tasks[about], *ancestors(tasks, about)]:
        if x["assignee_cwd"]:
            return x["assignee_cwd"]
        if (dispatch.work_root() / x["id"]).is_dir():
            return str(dispatch.work_root() / x["id"])
    return None


# --- files Alex sends with a message (todo ge9a, docs/chat.md "Files") ------------------

HOLD_MAX = dt.timedelta(minutes=10)   # a held chat whose files never came starts anyway


def held(task: dict, now: dt.datetime | None = None) -> bool:
    """A new chat whose files are still uploading (create(hold=True) until release): dispatch
    leaves it alone, for at most HOLD_MAX after it was made (the app may have died mid-upload)."""
    if not is_chat(task) or not task["chat"].get("hold"):
        return False
    try:
        made = dt.datetime.fromisoformat(task["created"]).replace(tzinfo=None)
    except (TypeError, ValueError):
        return False
    return (now or dt.datetime.now()) - made < HOLD_MAX


def check_files(store, tid: str, ids) -> list[int]:
    """The attachment ids Alex sent with a message: each must be a file attached to task (or chat) `tid`."""
    if ids in (None, []):
        return []
    if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise TodoError("files: a list of attachment ids")
    for i in ids:
        a = store.artifact(i)
        if not a or not a.get("attached") or a["task"] != tid:
            raise TodoError(f"no attachment {i} on this task")
    return list(dict.fromkeys(ids))


def file_lines(store, ids) -> str:
    """What the prompt adds under Alex's words for the files he sent with them, or ''."""
    rows = [a for a in (store.artifact(i) for i in ids or []) if a]
    voice = [a for a in rows if a.get("label") == VOICE_LABEL]
    rows = [a for a in rows if a not in voice]
    out = "".join(SPOKEN.format(path=a["target"]) for a in voice[:1])
    if rows:
        out += ("\n\nHe attached these files to this message (photos, voice recordings, documents). Look at them: "
                "read images with the Read tool; transcribe recordings with the transcribe-audio skill.\n"
                + "\n".join(f"- {a['target']}" for a in rows))
    return out


VOICE_LABEL = "Voice message"   # the walkie-talkie's recording (voicechat.py)
SPOKEN = """

(He said this aloud, holding the talk button on his watch: the words above are a Whisper transcript of
{path}, so a word may be misheard; if something doesn't make sense, take the likely meaning or ask.
He will hear your answer spoken by the watch, or read it on its small screen (his choice there). Answer in two
or three short sentences (under about 60 words), in plain words: no Markdown, lists, tables, code or links, and no task ids
unless he asks. Offer the detail if he wants it; it can go in a later turn.)"""


def release(store, tid: str, files=None) -> tuple[dict, list]:
    """Let a held chat start (POST /api/chats/<id>/start): its uploads are done. `files`: the
    attachment ids sent with the first message (shown in its bubble, listed in the first prompt)."""
    t = store.read().get(tid)
    if not is_chat(t):
        raise NotFound(f"no chat {tid!r}")
    ids = check_files(store, tid, files)
    with store.transaction("web") as txn:
        meta = {k: v for k, v in txn.tasks[tid]["chat"].items() if k != "hold"}
        if ids:
            meta["files"] = ids
        txn.set(tid, chat=meta)
        txn.emit("edit", tid)
    store.poke()
    return {"id": tid}, []


def create(store, text: str, about: str | None = None, cwd: str | None = None, *,
           source: str = "web", today=None, incognito: bool = False, hold: bool = False,
           keep_min: int | None = None, tid: str | None = None, ticket: dict | None = None,
           quote: str | None = None, view: dict | None = None, voice: bool = False) -> dict:
    """Make a chat (POST /api/chats) and poke the poller. `tid`: the id the app chose for a chat started
    offline (ops.add keeps it unless it is taken or malformed). Raises TodoError on empty text; `about`
    must be a task id that exists (checked by the caller, which resolves names). Incognito: the
    chat runs in incognito_dir(id) (so it is never routed), and `cwd`, or the about task's folder,
    is only the project it is about (chat.project, read-only context). A chat about a job with a
    session forks that session (chat.fork, run in the job's folder; docs/chat.md "From a reply box");
    `ticket` ({project, id, title}, check_ticket) is a Pebble ticket it is about, run in its project.
    `quote`: with `about`, `ticket` or `view`, the passage of it Alex means (a part of a result or a text
    selection, docs/design-skimmable-output.md 2.3). `view` ({name, query, ids}, check_view): the list he
    was looking at; ids that are not tasks are dropped."""
    text = (text or "").strip()
    if not text:
        raise TodoError("send text")
    title = text.splitlines()[0].strip()[:TITLE_MAX]
    with store.transaction(source) as txn:
        if about and about not in txn.tasks:
            raise TodoError(f"no task {about!r}")
        fork = None if incognito or not about else latest_run(store.runs(task=about), about)
        folder = ((cwd or "").strip() or (fork and fork[1].get("cwd")) or (ticket and ticket["project"])
                  or chat_folder(txn.tasks, about))
        if folder and not incognito and not (cwd or "").strip() and is_scratch(folder):
            folder = None   # the about task's scratch folder: route the chat by topic instead (todo pq1p)
        meta = {"about": about}
        if view and not about:
            meta["view"] = {**view, "ids": [i for i in view["ids"] if i in txn.tasks]}
        if (about or ticket or view) and quote and quote.strip():
            meta["quote"] = quote.strip()[:QUOTE_MAX]
        if fork and (fork[1].get("cwd") == folder or not folder):
            # --resume finds a session from any folder (Claude Code looks in every project's dir; checked
            # 2026-11-27, todo pq1p), so a chat routed away from the job's scratch folder still forks it
            meta["fork"] = fork[1]["session_id"]
        if ticket:
            meta["ticket"] = ticket
        if hold and not incognito:   # files follow (release); incognito chats take none
            meta["hold"] = True
        if voice:   # the watch walkie-talkie (voicechat.py): not routed, so it starts seconds sooner
            meta["voice"] = True
        if incognito:
            meta.update(incognito=True, project=folder)
            if keep_min:
                meta["keep_min"] = keep_min
        elif source in WRIST_SOURCES:
            meta["wrist"] = True
        t = ops.add(txn, title, notes=text, assignee="claude", today=today, extra={"chat": meta},
                    assignee_cwd=None if incognito else folder, tid=tid)
        if incognito:
            ops.edit(txn, t["id"], assignee_cwd=str(incognito_dir(t["id"])))
    if incognito:
        incognito_dir(t["id"]).mkdir(parents=True, exist_ok=True)
    store.poke()
    return store.read()[t["id"]]


def quoted(meta: dict) -> str:
    """The QUOTE block of a chat started from a part of a result, else ""."""
    q = (meta.get("quote") or "").strip()
    return QUOTE.format(quote="\n".join("> " + ln for ln in q.splitlines())) if q else ""


def view_block(tasks: dict, vw: dict) -> str:
    """The VIEW block of a chat about a list: one line per item it showed (as chat's ABOUT subtasks)."""
    ids = [i for i in vw.get("ids") or [] if i in tasks]
    lines = [f"- [{'x' if tasks[i]['status'] == 'done' else ' '}] {tasks[i]['title']} (id {i})"
             for i in ids[:VIEW_LINES_MAX]]
    if len(ids) > VIEW_LINES_MAX:
        lines.append(f"- … and {len(ids) - VIEW_LINES_MAX} more")
    q = (vw.get("query") or "").strip()
    return VIEW.format(name=vw.get("name") or "a list", query=f" (filter `{q}`)" if q else "", todo=TODO,
                       count=f"{len(ids)} item{'' if len(ids) == 1 else 's'}" if ids else "nothing",
                       lines="\n".join(lines) + ("\n" if lines else ""))


def render_prompt(tasks: dict, tid: str, cwd: Path, files: str = "", fork: bool = False,
                  session: bool = False, model_note: str = "") -> str:
    """The first turn of chat `tid`: the framing, the about task if any, and Alex's message (then
    `files`: file_lines of what he attached to it). `fork`: this turn resumes a copy of the about job's
    session (FORK_PROMPT); `session`: the about task has a Claude session `todo reply` can continue."""
    t = tasks[tid]
    meta = t.get("chat") or {}
    about = meta.get("about")
    send = SEND_REPLY.format(todo=TODO, about=about) if about and (fork or session) else ""
    if fork and about in tasks and not is_incognito(t):
        return FORK_PROMPT.format(about=about, title=tasks[about]["title"], send=send, todo=TODO, chat=t["id"],
                                  text=quoted(meta) + message(t), files=files)
    block = ""
    tk = meta.get("ticket")
    if tk:
        block = TICKET.format(id=tk["id"], project=tk["project"], todo=TODO,
                              title=f": {tk['title']}" if tk.get("title") else "",
                              send="" if is_incognito(t) else SEND_TICKET.format(todo=TODO, id=tk["id"]))
        block += quoted(meta)
    vw = meta.get("view")
    if vw and not about:
        block = view_block(tasks, vw) + quoted(meta)
    if about and about in tasks:
        a = tasks[about]
        lines: list[str] = []

        def walk(pid: str, depth: int) -> None:
            for c in sorted(children(tasks, pid), key=lambda c: c["created"] or ""):
                if c["archived"]:
                    continue
                lines.append(f"{'  ' * depth}- [{'x' if c['status'] == 'done' else ' '}] {c['title']} (id {c['id']})")
                walk(c["id"], depth + 1)
        walk(about, 0)
        path = " > ".join(x for x in (path_title(tasks, about), a["title"]) if x)
        block = ABOUT.format(id=about, path=path,
                             notes=f"Notes:\n{a['notes'].rstrip()}\n" if a["notes"].strip() else "",
                             subtasks=("Subtasks:\n" + "\n".join(lines) + "\n") if lines else "",
                             result=HANDED_BACK.format(result=a["assignee_result"].rstrip())
                             if (res := (a.get("assignee_result") or "").strip()) and res[:200] not in a["notes"]
                             else "")
        work = chat_folder(tasks, about)
        if work and is_scratch(work) and str(work) != str(cwd):   # the chat was filed by topic (todo pq1p)
            block += f"Its Claude work ran in the scratch folder {work}: its files are there.\n"
        block += quoted(meta)
        if not is_incognito(t):
            block += send
    if is_incognito(t):
        project = t["chat"].get("project")
        from .store import default_data_dir
        return INCOGNITO_PROMPT.format(erasure=erasure_text(t), cwd=cwd, about=block, lean=LEAN, text=message(t),
                                       tasks_json=default_data_dir() / "tasks.json",
                                       project=PROJECT_LINE.format(folder=project) if project else "")
    return CHAT_PROMPT.format(cwd=cwd, todo=TODO, about=block, chat=t["id"],
                              lean=LEAN + topics.memory_lines(cwd) + model_note,   # model_note: taskmodel.CHAT_NOTE
                              text=message(t), files=files)


# --- incognito: how it runs, and erasing it -------------------------------------------

READ_TOOLS = ("Read", "Grep", "Glob", "WebSearch", "WebFetch", "Agent", "TodoWrite")


def idle_minutes() -> float:
    """The backup idle timer of an erase-on-leave incognito chat (leaving is not reliably seen on a phone)."""
    from . import dispatch
    return float(dispatch.config().get("incognito_idle_min", 30))


def keep_minutes(task: dict) -> float | None:
    """Minutes of idleness after which the chat is erased, if Alex chose to keep it for a set time
    (chat.keep_min); None: it is erased when he leaves."""
    k = (task.get("chat") or {}).get("keep_min")
    return float(k) if isinstance(k, (int, float)) and not isinstance(k, bool) and k > 0 else None


def idle_limit(task: dict) -> float:
    """Minutes idle before sweep erases this incognito chat: its keep time, else the backup timer."""
    return keep_minutes(task) or idle_minutes()


def fmt_minutes(m: float) -> str:
    m = float(m)
    if m % 1440 == 0:
        return f"{int(m // 1440)} day{'s' if m > 1440 else ''}"
    if m % 60 == 0:
        return f"{int(m // 60)} h"
    return f"{m:g} min"


def erasure_text(task: dict) -> str:
    k = keep_minutes(task)
    if k is None:
        return f"when Alex leaves the chat, or after {fmt_minutes(idle_minutes())} idle"
    return f"after {fmt_minutes(k)} idle"


def check_keep(v) -> int | None:
    """A keep time from a request or flag: a positive number of minutes, or None / "leave" for erase-on-leave."""
    if v is None or (isinstance(v, str) and v.strip().lower() in ("", "leave", "none", "null")):
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise TodoError(f"keep must be minutes or 'leave', not {v!r}") from None
    if isinstance(v, bool) or not 0 < n <= 60 * 24 * 30:
        raise TodoError("keep must be between 1 minute and 30 days, or 'leave'")
    return int(n) if n == int(n) else int(n) + 1


def sandbox_settings(cwd: str | Path) -> dict:
    """Claude Code settings for an incognito turn (with --permission-mode dontAsk, anything not
    allowed here is refused): Bash only inside the sandbox (writes confined to the working folder,
    no network), the read tools, and file edits under `cwd` only (an Edit rule covers every
    file-editing tool)."""
    return {"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False},
            "permissions": {"allow": [*READ_TOOLS, f"Edit(/{Path(cwd)}/**)"]}}


def run_cfg(store, key: str, cfg: dict) -> dict:
    """dispatch.run / run_reply: the config for run `key`, made incognito when its task is one."""
    tid = key.split("@", 1)[0]
    task = store.read().get(tid)
    if not is_incognito(task):
        return cfg
    cwd = task["assignee_cwd"] or str(incognito_dir(tid))
    Path(cwd).mkdir(parents=True, exist_ok=True)
    extra = [*(cfg.get("extra_args") or []), "--settings", json.dumps(sandbox_settings(cwd)),
             "--strict-mcp-config", "--disallowedTools", "Skill"]
    return {**cfg, "permission_mode": "dontAsk", "extra_args": extra}


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def project_slug(cwd: str | Path) -> str:
    """Claude's folder name for a working directory under <config>/projects/."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def remove(p: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()


def erase_files(tid: str, sessions: set[str]) -> None:
    """Everything on disk an incognito chat left: its folder, Claude's transcript and per-session
    files, the run logs, and the text in the metrics (its cost rows stay, as numbers only)."""
    folder = incognito_dir(tid)
    remove(folder)
    base = claude_dir()
    remove(base / "projects" / project_slug(folder))
    for sid in {s for s in sessions if s and re.fullmatch(r"[0-9A-Za-z_-]+", s)}:
        for p in [*base.glob(f"projects/*/{sid}.jsonl"), *base.glob(f"projects/*/{sid}"),
                  base / "file-history" / sid, base / "session-env" / sid, base / "debug" / f"{sid}.txt",
                  *base.glob(f"todos/{sid}*"), *base.glob(f"tasks/{sid}")]:
            remove(p)
    logs = ddir() / "logs"
    if logs.is_dir():
        for p in logs.iterdir():
            if p.name.startswith(f"{tid}_"):
                remove(p)
    try:
        from . import metrics
        conn = metrics.connect()
        with conn:
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute("UPDATE claude_calls SET cwd = 'incognito', project = 'incognito', session_id = NULL, "
                         "error = NULL, subagent_detail = NULL, result_event = NULL, extra = NULL "
                         "WHERE task = ?", (tid,))
    except Exception as e:   # noqa: BLE001 - the metrics never stop an erase
        log(f"incognito {tid}: metrics not scrubbed: {type(e).__name__}: {e}")


def purge(store, tid: str) -> None:
    """End incognito chat `tid` and erase it (DELETE /api/chats/<id>, sweep). A running turn is
    stopped first. TodoError when it is not an incognito chat."""
    from . import dispatch, metrics
    if not is_incognito(store.read().get(tid)):
        raise TodoError(f"{tid} is not an incognito chat")
    with contextlib.suppress(TodoError):
        dispatch.stop(store, tid)
    sessions: set[str] = set()
    with contextlib.suppress(Exception):   # the metrics know every turn's session
        sessions = {r[0] for r in metrics.connect().execute(
            "SELECT session_id FROM claude_calls WHERE task = ?", (tid,))}
    with state_lock(store) as box:
        runs = box["state"]["runs"]
        for k in [k for k, r in runs.items() if r["task"] == tid]:
            sessions |= {runs[k].get("session_id"), runs[k].get("resumed_from")}
            del runs[k]
        store.erase([tid])
    with contextlib.suppress(Exception):
        store.checkpoint()
    erase_files(tid, sessions)
    log(f"incognito chat {tid} erased")


def start(store, source: str, fields: dict, today=None) -> tuple[dict, list]:
    """What POST /api/chats and `todo chat` do. `fields`: text, about (a task id or name), cwd,
    incognito, id (the app's id for a chat started offline), ticket (a Pebble ticket: {project, id,
    title?}), quote (with about, ticket or view: the passage it is about), view (a list: {name, query, ids}). Returns ({"id"}, []); TodoError empty text or a bad ticket, NotFound unknown about."""
    text = fields.get("text")
    if not isinstance(text, str) or not text.strip():
        raise TodoError("send text")
    about = resolve(store.read(), str(fields["about"]))["id"] if fields.get("about") else None
    cwd = fields.get("cwd") if isinstance(fields.get("cwd"), str) else None
    t = create(store, text, about, cwd, source=source, today=today, incognito=fields.get("incognito") is True,
               hold=fields.get("hold") is True, keep_min=check_keep(fields.get("keep_min")),
               tid=fields["id"] if isinstance(fields.get("id"), str) else None,
               ticket=check_ticket(fields.get("ticket")),
               quote=fields["quote"] if isinstance(fields.get("quote"), str) else None,
               view=check_view(fields.get("view")), voice=fields.get("voice") is True)
    return {"id": t["id"]}, []


def check_view(v) -> dict | None:
    """A chat's `view` field: {name, query?, ids: [task id, ...]} (the app's list when Chat about this was
    given with nothing chosen). Strings are trimmed and capped, ids keep their order, up to VIEW_IDS_MAX."""
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict) or not isinstance(v.get("name", ""), str) or not isinstance(v.get("query", ""), str) \
            or not isinstance(v.get("ids", []), list) or not all(isinstance(i, str) for i in v.get("ids", [])):
        raise TodoError("view: {name, query, ids}")
    ids = list(dict.fromkeys(i.strip() for i in v.get("ids", []) if i.strip()))[:VIEW_IDS_MAX]
    return {"name": v.get("name", "").strip()[:80] or "a list", "query": v.get("query", "").strip()[:1000], "ids": ids}


TICKET_ID = re.compile(r"[A-Za-z][A-Za-z0-9]*-[A-Za-z0-9]+")


def check_ticket(v) -> dict | None:
    """A chat's `ticket` field: {project: an existing folder (absolute), id: a Pebble id, title?}."""
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict) or not isinstance(v.get("project"), str) or not isinstance(v.get("id"), str):
        raise TodoError("ticket: {project, id}")
    project, tid = v["project"].strip(), v["id"].strip()
    if not Path(project).is_absolute() or not Path(project).is_dir():
        raise TodoError(f"ticket: no folder {project!r}")
    if not TICKET_ID.fullmatch(tid):
        raise TodoError(f"ticket: {tid!r} is not a ticket id")
    title = v.get("title") if isinstance(v.get("title"), str) else ""
    return {"project": project, "id": tid, **({"title": title.strip()[:200]} if title.strip() else {})}


def erase(store, tid: str) -> tuple[dict, list]:
    """End an incognito chat and erase it (DELETE /api/chats/<id>). Returns ({"erased": id}, [])."""
    if store.read().get(tid) is None:
        raise NotFound(f"no task {tid!r}")
    purge(store, tid)
    return {"erased": tid}, []


def set_keep(store, tid: str, keep) -> tuple[dict, list]:
    """Change how long incognito chat `tid` is kept (PATCH /api/chats/<id>, `todo chat --set-keep`): minutes
    idle before it is erased, or None / "leave" to erase it when he leaves. Returns ({"id", "keep_min"}, []).
    NotFound unknown; TodoError not an incognito chat or a bad value."""
    t = store.read().get(tid)
    if t is None:
        raise NotFound(f"no task {tid!r}")
    if not is_incognito(t):
        raise TodoError(f"{tid} is not an incognito chat")
    k = check_keep(keep)
    with store.transaction("web") as txn:
        meta = {x: v for x, v in txn.tasks[tid]["chat"].items() if x != "keep_min"}
        if k:
            meta["keep_min"] = k
        txn.set(tid, chat=meta)
        txn.emit("edit", tid)
    return {"id": tid, "keep_min": k}, []


def last_activity(task: dict, runs: dict) -> str:
    stamps = [task.get("created") or ""]
    for r in runs.values():
        if r["task"] == task["id"]:
            stamps += [*(r.get("starts") or []), r.get("finished") or ""]
            stamps += [x.get(k) or "" for x in r.get("replies", []) for k in ("started", "finished")]
    return max(stamps)


def sweep(store, now: dt.datetime | None = None) -> list[str]:
    """Erase incognito chats idle past their keep time (chat.keep_min), else past incognito_idle_min (the poller calls this). Returns their ids."""
    tasks = [t for t in store.read().values() if is_incognito(t)]
    if not tasks:
        return []
    runs = store.runs()
    now = now or dt.datetime.now().astimezone()
    gone = []
    for t in tasks:
        if any(r["task"] == t["id"] and r["status"] in ("running", "finishing") for r in runs.values()):
            continue
        last = last_activity(t, runs)
        try:
            when = dt.datetime.fromisoformat(last)
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.astimezone()
        if when < now - dt.timedelta(minutes=idle_limit(t)):
            purge(store, t["id"])
            gone.append(t["id"])
    return gone
