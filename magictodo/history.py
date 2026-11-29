"""GET /api/history: the event log as the app's History screen shows it (design-v3 3.6).

Newest first, one row per change a person or Claude made, each with a one-line text and whether
it can still be undone through ops.revert_event. Events that only reverse another event (undo,
unsnooze, revert) are not rows: the row they reversed is marked `undone` instead.

Not undoable, and why:
- undo, unsnooze, revert: they are the undo. Undoing one would redo the original; make the
  change again instead.
- an event that changed nothing (a re-sort of a group that had no hand order): nothing to restore.
- an event already undone.
"""

from __future__ import annotations

import datetime as dt
import json

from . import query, textmatch
from .store import fetch_all

# What a person uses (the app, the phone, the watch, Keep, voice, the command line); the rest is
# Claude's jobs, phrase edits, the housekeeper's Keep ticks and tests.
MINE = ("web", "android", "watch", "keep", "ha", "cli")
# What History names each source (web2/src/lib/sources.ts SOURCE): find reads these words too.
SOURCE = {"web": "App", "android": "App", "watch": "Watch", "keep": "Keep", "ha": "Voice", "cli": "Terminal",
          "claude": "Claude", "nl": "Phrase", "housekeeper": "Housekeeper", "test": "Test"}
REVERSALS = ("undo", "unsnooze", "revert")
BY = ("me", "claude")


def by_of(source: str) -> str:
    """`by:` of a change (query `by:me|claude`): me is Alex's own hands (MINE); claude is everything else
    (Claude's sessions, phrase edits, the housekeeper's Keep ticks, tests)."""
    return "me" if source in MINE else "claude"


def verb_of(ev: dict) -> str:
    """The verb (web2/src/verbs.ts id) a change was, so History names its button by the verb's inverse.
    `unarchive` and `takeback` are themselves inverses: their button is the verb they undo (Archive, Give
    to Claude). `unhide` likewise: its button is Hide. `notes` and `edit` have no verb: their button says Undo."""
    op = ev["op"]
    tid = ev.get("task")
    ch = ev.get("changes", {}).get(tid, {}) if tid else {}
    if op in ("done", "snooze", "add", "archive", "unarchive", "hide", "unhide"):
        return op
    if op == "move":
        return "reorder" if not tid or set(ch) <= {"position"} else "move"
    if op == "edit":
        keys = [k for k in ch if k != "position"]
        if keys == ["assignee"]:
            return "claude" if ch["assignee"][1] == "claude" else "takeback"
        if keys == ["due"] or set(keys) == {"due", "hide_until"}:
            return "due"
        if keys == ["hide_until"]:
            return "snooze"
        one = {"priority": "priority", "list": "list", "title": "rename", "notes": "notes", "repeat": "repeat", "tags": "tags"}
        if len(keys) == 1 and keys[0] in one:
            return one[keys[0]]
    return "edit"


def _day(iso: str | None) -> str:
    try:
        d = dt.date.fromisoformat((iso or "")[:10])
    except ValueError:
        return iso or ""
    return f"{d:%a %b} {d.day}"


def _new(ev: dict, task: str, field: str):
    ch = ev.get("changes", {}).get(task, {}).get(field)
    return ch[1] if ch else None


def describe(ev: dict, tasks: dict[str, dict]) -> tuple[str, str]:
    """(title of the task, one line) for an event."""
    tid = ev.get("task")
    snap = ev.get("snapshot") or {}
    title = (tasks.get(tid) or {}).get("title") or snap.get("title") or _new(ev, tid, "title") or ""
    op = ev["op"]
    ch = ev.get("changes", {}).get(tid, {}) if tid else {}
    n = len(ev.get("changes", {}))
    if op == "done":
        line = "Done"
    elif op == "snooze":
        line = f"Snoozed until {_day(ev.get('until') or _new(ev, tid, 'hide_until'))}"
    elif op == "add":
        line = "Added"   # one word for making a task, captured or not (UI 18; "capture" is only the CLI's word)
        if snap.get("assignee") == "claude":
            line = "Given to Claude"
    elif op == "archive":
        line = "Archived"
    elif op == "unarchive":
        line = "Unarchived"
    elif op == "hide":
        line = "Hidden"
    elif op == "unhide":
        line = "Unhidden"
    elif op == "move":
        if not tid:
            line, title = "Sorted by due date", ""
        elif "parent" in ch:
            p = _new(ev, tid, "parent")
            line = f"Moved under {(tasks.get(p) or {}).get('title', 'a task')}" if p else "Moved to the top level"
        elif "list" in ch:
            line = f"Moved to {_new(ev, tid, 'list') or 'Inbox'}"
        elif "position" in ch:
            line = "Reordered"
        else:
            line = "Moved"
    elif op == "edit":
        line = _edit_line(ev, tid, ch)
    else:
        line = op.capitalize()
    if n > 1 and op in ("done", "archive", "unarchive"):
        line += f" (with {n - 1} subtask{'s' if n > 2 else ''})"
    return title, f"{line} · {title}" if title else line


DETAIL_MAX = 4000


def detail(ev: dict) -> str:
    """The long text a change carries, for History to fold by the brief rule (UI 17b,
    docs/design-skimmable-output.md 2.2): what a notes change added (the whole new notes when they
    were rewritten rather than added to), a result Claude wrote, the notes a task was added with.
    '' for the rest. Capped at DETAIL_MAX characters."""
    tid = ev.get("task")
    if not tid:
        return ""
    ch = ev.get("changes", {}).get(tid, {})
    text = ""
    if ev["op"] == "add":
        text = (ev.get("snapshot") or {}).get("notes") or ""
    elif "assignee_result" in ch and ch["assignee_result"][1]:
        text = ch["assignee_result"][1]
    elif "notes" in ch:
        old, new = (ch["notes"][0] or ""), (ch["notes"][1] or "")
        text = new[len(old):].lstrip("\n") if old and new.startswith(old) else new
    text = text.strip()
    return text if len(text) <= DETAIL_MAX else text[:DETAIL_MAX].rstrip() + "…"


def _edit_line(ev: dict, tid: str, ch: dict) -> str:
    keys = [k for k in ch if k != "position"]
    if keys == ["priority"]:
        return {"high": "Important", "low": "Someday"}.get(ch["priority"][1], "Normal priority")
    if keys == ["assignee"]:
        return "Given to Claude" if ch["assignee"][1] == "claude" else "Taken back from Claude"
    if keys == ["due"] or set(keys) == {"due", "hide_until"}:
        d = ch["due"][1] if "due" in ch else None
        return f"Due → {_day(d)}" if d else "Due date cleared"
    if keys == ["hide_until"]:
        return f"Snoozed until {_day(ch['hide_until'][1])}"
    if keys == ["list"]:
        return f"Moved to {ch['list'][1] or 'Inbox'}"
    if keys == ["title"]:
        return "Renamed"
    if keys == ["notes"]:
        return "Notes changed"
    if keys == ["assignee_result"]:
        return "Claude's result"
    if keys == ["repeat"]:
        return "Repeat changed"
    if keys == ["tags"]:
        return "Tags changed"
    if keys:
        return "Edited " + ", ".join(sorted(keys))
    return "Edited"


def reversed_ids(bodies: list[dict]) -> set[str]:
    out: set[str] = set()
    for e in bodies:
        if e["op"] in ("undo", "unsnooze") and e.get("undoes"):
            out.add(e["undoes"])
        elif e["op"] == "revert":
            out.update(e.get("reverts") or [])
    return out


def _words(row: dict) -> tuple[str, str]:
    """(title, other words) find reads in a row, as History's item (web2 screens/History.tsx asItem)."""
    return row["title"] or row["text"], f"{row['text']} {SOURCE.get(row['source'], row['source'])} {row['detail']}"


def _applies(term: dict, row: dict, today: dt.date) -> bool:
    """One filter term over one row: web2/src/lib/items.ts applies() for a change. A term that does not apply to
    a change (due:, is:open, list:, ...) finds nothing there too."""
    key, low = term["key"], [v.lower() for v in term["values"]]
    title, words = _words(row)
    if key == "kind":
        return "change" in low
    if key == "text":
        return low[0] in title.lower() or low[0] in words.lower()
    if key == "title":
        return low[0] in title.lower()
    if key == "regex":
        rx = textmatch.compile_regex(term["values"][0])
        return not isinstance(rx, str) and bool(rx.search(title) or rx.search(words))
    if key == "by":
        return row["by"] in low
    if key == "created":
        day = row["time"][:10]
        for v in term["values"]:
            r = query._date_range(v, today, False, "created")
            if r and (r[0] == "any" or r[0] == "range" and (r[1] is None or day >= r[1]) and (r[2] is None or day <= r[2])):
                return True
        return False
    if key == "is":
        return "any" in low
    return False


def matches(terms: list[dict], row: dict, today: dt.date) -> bool:
    """Does the row match every term (query.parse terms; `-` negates one)?"""
    return all(_applies(t, row, today) != t["neg"] for t in terms)


def _row(ev: dict, tasks: dict[str, dict], undone: set[str]) -> dict:
    title, text = describe(ev, tasks)
    is_undone = ev["id"] in undone
    return {
        "id": ev["id"], "time": ev["time"], "source": ev["source"], "op": ev["op"], "task": ev.get("task"),
        "title": title, "text": text, "verb": verb_of(ev), "by": by_of(ev["source"]), "detail": detail(ev),
        "undoable": not is_undone and (ev["op"] in ("add", "hide", "unhide") or bool(ev.get("changes"))),
        "undone": is_undone,
    }


def rows(store, tasks: dict[str, dict], *, limit: int = 100, before: str | None = None,
         sources: tuple[str, ...] | None = None, by: str | None = None, q: str | None = None,
         today: dt.date | None = None) -> dict:
    """{events: [...], more: bool}. `before`: an event id; rows older than it. `by`: "me" or "claude"
    (by_of), or None for everyone; `sources` narrows to those sources.

    `q` (MTD-2plvgl): History's find line, run over the whole event log rather than the page the app holds:
    the filter language's words, "phrases", /regex/, title:, created:<days>, by: and kind: (see _applies;
    `today` anchors created:, default views.today()). With it the answer also carries `matched`, how
    many rows in the whole log match, and `limit` is the first that many of them."""
    limit = max(1, min(limit, 500))
    terms = query.parse(q) if q and q.strip() else []
    if today is None:
        from .views import today as _today   # MAGICTODO_TODAY in tests
        today = _today()
    marks = ",".join("?" * len(REVERSALS))
    with store._reader() as conn:
        floor = None
        if before:
            r = conn.execute("SELECT seq FROM events WHERE id = ?", (before,)).fetchone()
            floor = r[0] if r else 0
        undone = reversed_ids([json.loads(r[0]) for r in conn.execute(
            f"SELECT body FROM events WHERE op IN ({marks})", REVERSALS)])
        where, args = [f"op NOT IN ({marks})"], list(REVERSALS)
        if floor is not None:
            where.append("seq < ?")
            args.append(floor)
        if sources:
            where.append(f"source IN ({','.join('?' * len(sources))})")
            args += list(sources)
        if by in BY:
            where.append(f"source {'' if by == 'me' else 'NOT '}IN ({','.join('?' * len(MINE))})")
            args += list(MINE)
        sql = f"SELECT body FROM events WHERE {' AND '.join(where)} ORDER BY seq DESC"
        if not terms:
            got = conn.execute(sql + " LIMIT ?", (*args, limit + 1)).fetchall()
        else:
            got = fetch_all(conn, sql, args)
    if not terms:
        return {"events": [_row(json.loads(b), tasks, undone) for (b,) in got[:limit]], "more": len(got) > limit}
    out, matched = [], 0
    for (body,) in got:
        row = _row(json.loads(body), tasks, undone)
        if matches(terms, row, today):
            matched += 1
            if len(out) < limit:
                out.append(row)
    return {"events": out, "more": matched > limit, "matched": matched}
