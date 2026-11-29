"""Capture: whatever Alex types or says is saved as a task at once, exactly as typed.

    capture()  POST /api/capture, POST /api/say (HA voice) and lines added to the Keep note.
               Saves the text as an open task (title = first line, the rest in notes), with
               a `capture` record on it saying where it came from.

Until 2026-11-12 todo-nl (claude -p) then "tidied" each capture (title, due, repeat, parent,
assignee) or applied it as a command, with an Undo. Alex had that removed (todo task njqt):
a capture is now final as typed. Tasks captured before then may still carry the old status,
summary, fields, others and events keys in their record; nothing reads them any more.

The capture record on the task:
    id        capture id (8 hex chars)
    text      exactly what was typed or said (with typed terms in the app's Add box: the whole line
              as typed, `#tag` and `due:fri` included, while the title is the text without them)
    source    web / ha / keep / ...
    time      when it was captured
"""

from __future__ import annotations

import secrets

from . import ops
from .model import TodoError, now_stamp
from .store import Store

TITLE_MAX = 100


def title_and_notes(text: str) -> tuple[str, str]:
    """The first line as the title (cut at a word near TITLE_MAX); the whole text goes into
    the notes when the title doesn't hold all of it."""
    lines = [" ".join(ln.split()) for ln in text.strip().splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        raise TodoError("nothing to capture")
    title = lines[0]
    if len(title) > TITLE_MAX:
        cut = title[:TITLE_MAX].rsplit(" ", 1)[0] or title[:TITLE_MAX]
        title = cut.rstrip(" ,.;:-") + "…"
    full = len(lines) == 1 and title == lines[0]
    return title, "" if full else text.strip()


def capture(store: Store, text: str, source: str, *, parent: str | None = None,
            list: str | None = None, due: str | None = None, assignee: str | None = None,
            priority: str | None = None, tid: str | None = None, time: str | None = None,
            assignee_cwd: str | None = None, tags=(), repeat: dict | None = None,
            typed: str | None = None) -> dict:
    """Save the text as a task now. Returns the task. `assignee`: "claude" for a job typed on
    the app's Claude tab; `assignee_cwd`: the folder it runs in (a job given from a project's page).
    `tid` / `time`: the id and moment the app gave a line captured offline (ops.add keeps the id
    unless it is taken). `tags`, `repeat`: the view's chips and the terms typed in the app's Add
    box (UI 16); `typed`: the line exactly as typed when the app took terms out of `text`."""
    with store.transaction(source) as txn:
        return save(txn, text, parent=parent, list=list, due=due, assignee=assignee, priority=priority,
                    tid=tid, time=time, assignee_cwd=assignee_cwd, tags=tags, repeat=repeat, typed=typed)


def save(txn, text: str, *, parent: str | None = None, list: str | None = None, due: str | None = None,
         assignee: str | None = None, priority: str | None = None, tid: str | None = None,
         time: str | None = None, assignee_cwd: str | None = None, tags=(), repeat: dict | None = None,
         typed: str | None = None) -> dict:
    """capture() inside an open transaction (actions.capture uses it to return the events)."""
    title, notes = title_and_notes(text)
    raw = typed.strip() if typed and typed.strip() else text.strip()
    rec = {"id": secrets.token_hex(4), "text": raw, "source": txn.source, "time": time or now_stamp()}
    return ops.add(txn, title, parent=parent, list=list, due=due, notes=notes, assignee=assignee,
                   assignee_cwd=assignee_cwd, priority=priority, capture=rec, tid=tid, tags=tags, repeat=repeat)
