"""Naming chats (todo pne2, docs/chat.md "Names"). A new chat's title is the first line of Alex's first
message (chat.create), which reads badly in the Chats list. Once its first turn has ended, a cheap
`claude -p` (route.ask: no tools, one turn, `MODEL`) reads his first message and Claude's first answer
and writes a short description of what the chat is about; that becomes the title, and `chat.named`
records it, so each chat is named once.

Left alone: incognito chats (their words never go to another claude call), chats whose title is no
longer the first line (Alex renamed it), archived or completed chats, and one whose naming failed
`MAX_TRIES` times (`chat.name_tries`). The dispatcher calls `name_new` each poll, before it takes its
lock; `todo chat --name ID|all` does it by hand (the backfill for chats made before this)."""

from __future__ import annotations

import re

from . import chat, chatsearch, route
from .model import TodoError, resolve
from .runner import log

MODEL = "haiku"
TIMEOUT = 60.0
MAX_TRIES = 2
PER_SIDE = 1500        # characters of his first message and of Claude's first answer
WORKERS = 4
PER_POLL = 8           # at most this many chats named per poll (a backfill spreads over polls)

SYSTEM = ("You write short titles for conversations in a chat list. Answer with the title only: one line, "
          "no quotes, no Markdown, no ending period.")

PROMPT = """Below is the start of a chat between Alex and Claude (his assistant). Write the title it gets \
in his list of chats: what the chat is about, 3 to 8 words, sentence case, specific enough to tell it \
apart from other chats (name the thing: "Dryer power draw on the LG", not "Question about an appliance"). \
Don't start with "Alex", "User", "Chat about" or "Question about".

Alex:
{alex}

Claude:
{claude}"""


def default_title(task: dict) -> str:
    """The title chat.create gave it: the first line of the first message, TITLE_MAX characters."""
    lines = chat.message(task).splitlines()
    return (lines[0].strip() if lines else "")[:chat.TITLE_MAX]


def wants_name(task: dict) -> bool:
    """A chat that has not been named, still has the title it started with, and isn't incognito."""
    if not chat.is_chat(task) or chat.is_incognito(task) or task["archived"] or task["status"] != "open":
        return False
    c = task["chat"]
    if c.get("named") or int(c.get("name_tries") or 0) >= MAX_TRIES:
        return False
    return task["title"].strip() == default_title(task).strip()


def first_exchange(store, task: dict) -> tuple[str, str] | None:
    """(his first message, Claude's first answer), or None while Claude has not answered yet."""
    conv = chatsearch.conversation(store, task)
    answer = next((t for w, t in conv if w == "claude"), None)
    if answer is None:
        return None
    return conv[0][1][:PER_SIDE], answer[:PER_SIDE]


def clean(text: str) -> str:
    """The model's answer as a title: its first line, no quotes, Markdown or ending period, TITLE_MAX long."""
    line = next((x for x in (text or "").splitlines() if x.strip()), "")
    line = re.sub(r"^\s*(?:#+\s*|title:\s*)", "", line, flags=re.I)
    line = re.sub(r"[*_`]", "", line).strip().strip("\"'“”‘’").strip()
    line = line.rstrip(".").strip()
    if len(line) > chat.TITLE_MAX:
        line = line[:chat.TITLE_MAX - 1].rsplit(" ", 1)[0].rstrip(",;:-") + "…"
    return line


def describe(alex: str, claude: str, tid: str | None = None, cwd: str | None = None) -> str:
    """The title for a chat that began with this exchange. RuntimeError/ValueError when it fails."""
    ans = route.ask(PROMPT.format(alex=alex, claude=claude), MODEL, kind="chat-name", system=SYSTEM,
                    timeout=TIMEOUT, task=tid, cwd=cwd)
    title = clean(ans["text"])
    if not title:
        raise ValueError(f"no title in the answer: {ans['text'][:200]!r}")
    return title


def name(store, tid: str, *, force: bool = False) -> str | None:
    """Name one chat; returns the new title, or None when it isn't due (not answered yet, already named,
    renamed by Alex, incognito). `force`: name it again even if named. A failure counts a try."""
    task = store.read().get(tid)
    if not task or not chat.is_chat(task):
        raise TodoError(f"{tid} is not a chat")
    if chat.is_incognito(task):
        return None
    if not force and not wants_name(task):
        return None
    pair = first_exchange(store, task)
    if pair is None:
        return None
    try:
        title = describe(*pair, tid=tid, cwd=task["assignee_cwd"])
    except (RuntimeError, ValueError) as e:
        with store.transaction("claude") as txn:
            t = txn.tasks.get(tid)
            if t and chat.is_chat(t):
                txn.set(tid, chat={**t["chat"], "name_tries": int(t["chat"].get("name_tries") or 0) + 1})
                txn.emit("edit", tid)
        log(f"chat {tid}: naming failed: {e}")
        return None
    with store.transaction("claude") as txn:
        t = txn.tasks.get(tid)
        if not t or not chat.is_chat(t) or (not force and t["title"] != task["title"]):
            return None   # erased, or renamed while the model was thinking: his title wins
        txn.set(tid, title=title, chat={**t["chat"], "named": title})
        txn.emit("edit", tid)
    return title


def due(store, tasks: dict, runs: dict) -> list[str]:
    """Chats to name now: wanting a name and their turn over (a run still going may only have said
    "let me look"), oldest first."""
    out = []
    for t in sorted(tasks.values(), key=lambda x: x["created"]):
        if not wants_name(t):
            continue
        r = runs.get(f"{t['id']}@new") or {}
        if not r or r.get("status") in ("running", "finishing", "starting"):
            continue
        if first_exchange(store, t) is not None:   # unanswered ones would hold up the rest
            out.append(t["id"])
    return out


def name_new(store, runs: dict | None = None) -> list[tuple[str, str]]:
    """The poll's pass: name the chats that are due, a few at a time. Returns [(id, title)]."""
    ids = due(store, store.read(), store.runs() if runs is None else runs)[:PER_POLL]
    if not ids:
        return []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(min(WORKERS, len(ids))) as ex:
        titles = list(ex.map(lambda i: name(store, i), ids))
    done = [(i, t) for i, t in zip(ids, titles) if t]
    for i, t in done:
        log(f"chat {i} named: {t}")
    return done


def name_cmd(store, which: str) -> list[tuple[str, str]]:
    """`todo chat --name ID|all`: one chat (named again even if it was), or every chat that wants one."""
    if which == "all":
        tasks, out = store.read(), []
        for tid in [t["id"] for t in sorted(tasks.values(), key=lambda x: x["created"]) if wants_name(t)]:
            title = name(store, tid)
            if title:
                out.append((tid, title))
        return out
    tid = resolve(store.read(), which)["id"]
    title = name(store, tid, force=True)
    return [(tid, title)] if title else []
