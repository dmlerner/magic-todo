"""todo-keep: mirror the task list into Google Keep checklists, and bring changes there back.

    todo-keep [--dry-run] [--full]

Two notes (MIRRORS below). 'To-do' (pinned) is Alex's: what is due for him now. 'Housekeeper
list' is the housekeeper's: every open, not-hidden task in list 'housekeeper', due or not. The
steps below describe 'To-do'; the housekeeper's note differs in three ways:
   - a tick or a new line is logged with source 'housekeeper', not 'keep';
   - a line added there becomes a plain task in list 'housekeeper' and comes back as one of our
     lines, with no capture record and no due date;
   - housekeeper tasks never appear in 'To-do' (views.alexs_due leaves that list out).

One run (systemd runs it every minute), for each note:

1. Pull. For each line of the 'To-do' note:
   - a line we put there that Alex ticked: complete its task (source keep), remove the line;
   - a line we put there whose text he changed: retitle the task;
   - a line he added: capture it (capture.py: saved as a task exactly as typed, source keep,
     due today so it stays in the note), then remove it; it comes back as one of our lines.
     A line indented under one of ours is captured as a subtask of that task. A new line is left alone until
     two runs at least SETTLE seconds apart have seen the same text, so a half-typed line
     isn't taken. (Keep doesn't send per-line edit times; they all read as 1970.)
2. Push. Add a line for each task that is due or overdue (subtasks indented under their
   parent's line), retitle lines whose task was renamed elsewhere, remove lines for tasks
   that are no longer due (done elsewhere, rescheduled, archived), and keep tree order.

A line of ours that Alex deletes in Keep is put back while its task is still due: deleting
is not completing. Only the mirrored notes (MIRRORS) are ever touched, and none is ever deleted. The To-do mirror is retired (see MIRRORS). If Keep auth
fails nothing changes; Alex's phone is told once, not every minute.

The mapping (Keep item id -> task id) is in ~/.local/share/magic-todo/keep-state.json (the
'To-do' note's at the top level, any other note's under "notes"). A copy
of the gkeepapi state is cached in keep-cache.json so a run is one incremental sync (about a
second) instead of a full download of every note (about 18 s).

The sync logic (sync()) works on the small Note interface below, so tests drive it with a fake.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import sys
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import capture, ops, refs, views
from .model import TodoError, is_active, now_stamp
from .store import Store



@dataclass(frozen=True)
class Mirror:
    key: str            # name in keep-state.json and in the log
    title: str          # the Keep checklist's title
    list: str | None    # None: what is due for Alex, all his lists. A name: all of that list.
    source: str         # logged on every change made from this note
    capture: bool       # a new line is captured (capture.py), due today. Only for Alex's own note.
    pinned: bool        # pin the note if we have to create it


TODO = Mirror("todo", "To-do", None, "keep", capture=True, pinned=True)
HOUSEKEEPER = Mirror("housekeeper", "Housekeeper list", views.HOUSEKEEPER_LIST, "housekeeper",
                     capture=False, pinned=False)
# The To-do mirror was retired 2026-11-16 (Alex, todo sxqc): add TODO back here to turn it on.
MIRRORS = (HOUSEKEEPER,)
NOTE_TITLE = TODO.title
RETIRED_TITLE = "To-do (retired 2026-11-16: use the app, d/todo)"
EMAIL = "you@example.com"
MASTER_TOKEN = Path(os.environ.get(
    "MAGICTODO_KEEP_TOKEN", Path.home() / "gdrive/life/devtools/keep/.master_token"))
SETTLE = dt.timedelta(seconds=45)   # leave a new line alone until it stops changing
ALERT_AFTER = 30                    # consecutive failed runs (not auth) before telling Alex


def state_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo"))


# --- the note interface ------------------------------------------------------

@dataclass
class Item:
    id: str
    text: str
    checked: bool
    parent: str | None        # id of the item this one is indented under


class Note:
    """What sync() needs from the checklist. GkeepNote is the real one; tests use a fake."""

    def items(self) -> list[Item]: ...
    def add(self, text: str, parent: str | None) -> str: ...
    def set_text(self, item_id: str, text: str) -> None: ...
    def set_parent(self, item_id: str, parent: str | None) -> None: ...
    def remove(self, item_id: str) -> None: ...
    def order(self, item_ids: list[str]) -> None:
        """Put these items in this order (top first), leaving any others where they are."""


# --- what the note should hold -------------------------------------------------

def desired(tasks: dict, today: dt.date, mirror: Mirror = TODO) -> list[tuple[str, str, str | None]]:
    """(task id, line text, task id of the top-level line it is indented under) in tree order.

    Keep allows one level of indent, so every subtask goes under its top-level row. A due
    subtask whose parent isn't due is a top-level line that names its parent.
    """
    out, top = [], None
    shown = (views.alexs_due(tasks, today) if mirror.list is None
             else views.list_active(tasks, today, mirror.list))
    for depth, task, context in views.tree(tasks, shown):
        if depth == 0:
            top = task["id"]
            out.append((task["id"], render(task["title"], context), None))
        else:
            out.append((task["id"], task["title"], top))
    return out


def render(title: str, context: str | None) -> str:
    return f"{title} (in {context})" if context else title


def title_from_line(text: str, pushed: str, title: str) -> str:
    """The title Alex meant when he edited a line from `pushed` to `text`."""
    text = " ".join(text.split())
    suffix = pushed[len(title):] if pushed.startswith(title) else ""
    if suffix and text.endswith(suffix):
        text = text[: -len(suffix)].strip()
    return text


# --- one sync ------------------------------------------------------------------

def new_note_state() -> dict:
    return {"note_id": None, "items": {}, "queued": {}, "pending": {}}


def new_state() -> dict:
    return {**new_note_state(), "notes": {}, "alerted": None, "failures": 0}


def note_state(state: dict, mirror: Mirror) -> dict:
    """One note's part of the state: the top level for 'To-do' (where it has always been),
    state["notes"][key] for any other."""
    if mirror.key == TODO.key:
        return state
    return state.setdefault("notes", {}).setdefault(mirror.key, new_note_state())


def sync(store: Store, note: Note, state: dict, today: dt.date, now: dt.datetime,
         checkpoint=lambda: None, mirror: Mirror = TODO) -> dict:
    """Pull changes from one note, then push what it should hold. Returns what was done.

    `state` is that note's own part (note_state()).

    `state["items"]` maps item id -> {"task": id, "text": text we last put there}.
    `state["queued"]` remembers lines already captured, so a failed Keep write can't capture twice.
    `state["pending"]` is new lines not yet settled: item id -> {"text", "since"}.
    `checkpoint()` is called after the store has been written and before the note is, so the
    caller can save `state` (the note is only written when the caller syncs Keep afterwards).
    """
    report = {k: [] for k in ("completed", "retitled", "queued", "adopted", "added", "updated",
                              "removed", "ignored")}
    mapped: dict = state.setdefault("items", {})
    queued: dict = state.setdefault("queued", {})
    items = note.items()
    present = {i.id for i in items}
    for iid in [i for i in mapped if i not in present]:   # deleted in Keep: forget; push re-adds
        del mapped[iid]
    pending: dict = state.setdefault("pending", {})
    for d in (queued, pending):
        for iid in [i for i in d if i not in present]:
            del d[iid]

    # 1. pull
    tasks = refs.read(store)
    want = desired(tasks, today, mirror)
    unclaimed = {text: tid for tid, text, _ in want if tid not in {m["task"] for m in mapped.values()}}
    for it in items:
        m = mapped.get(it.id)
        if m is None and it.id not in queued and it.text.strip() in unclaimed and not it.checked:
            # A line that is exactly an unmapped due task's line (state lost, or our own add
            # whose sync failed after reaching Keep): adopt it rather than queue it as a phrase.
            m = mapped[it.id] = {"task": unclaimed.pop(it.text.strip()), "text": it.text.strip()}
            report["adopted"].append(m["task"])
        if m is not None:
            tid, task = m["task"], tasks.get(m["task"])
            if it.checked:
                with store.transaction(mirror.source) as txn:   # fresh: a parent ticked above may have done it
                    t = None
                    if tid in txn.tasks and is_active(txn.tasks, tid, today):
                        t = ops.complete(txn, tid, today=today)
                if t:
                    report["completed"].append({"task": tid, "title": t["title"],
                                                "next_due": t["due"] if t["status"] == "open" else None})
                note.remove(it.id)
                del mapped[it.id]
                report["removed"].append(tid)
                continue
            if task and " ".join(it.text.split()) != m["text"]:
                title = title_from_line(it.text, m["text"], task["title"])
                if title and title != task["title"]:
                    with store.transaction(mirror.source) as txn:
                        ops.edit(txn, tid, title=title)
                    report["retitled"].append({"task": tid, "from": task["title"], "to": title})
                m["text"] = " ".join(it.text.split())
            continue
        # a line Alex added
        text = " ".join(it.text.split())
        if it.id in queued:
            note.remove(it.id)
            continue
        p = pending.get(it.id)
        if p is None or p["text"] != text or p.get("checked") != it.checked:
            pending[it.id] = {"text": text, "checked": it.checked, "since": now.isoformat()}
            continue
        if now - dt.datetime.fromisoformat(p["since"]) < SETTLE:
            continue
        del pending[it.id]
        if not text:
            note.remove(it.id)
            continue
        if it.checked:   # added and ticked before we saw it: nothing to do
            report["ignored"].append(text)
            note.remove(it.id)
            continue
        parent = mapped.get(it.parent) if it.parent else None
        pid = parent["task"] if parent and parent["task"] in tasks else None
        if mirror.capture:
            t = capture.capture(store, text, mirror.source, parent=pid, due=today.isoformat())
        else:   # not Alex's note: a plain task, exactly as written, no due date.
            with store.transaction(mirror.source) as txn:
                t = ops.add(txn, text, parent=pid, list=mirror.list)
        queued[it.id] = now_stamp()
        report["queued"].append({"text": text, "task": t["id"], "parent": pid})
        note.remove(it.id)

    checkpoint()

    # 2. push
    tasks = refs.read(store)
    want = desired(tasks, today, mirror)
    wanted = {tid for tid, _, _ in want}
    by_task: dict[str, str] = {}
    for iid, m in list(mapped.items()):
        if m["task"] not in wanted or m["task"] in by_task:   # not due any more, or a duplicate
            note.remove(iid)
            del mapped[iid]
            report["removed"].append(m["task"])
        else:
            by_task[m["task"]] = iid
    current = {i.id: i for i in note.items()}
    order = []
    for tid, text, top in want:
        parent = by_task.get(top) if top else None
        iid = by_task.get(tid)
        if iid is None:
            iid = note.add(text, parent)
            by_task[tid] = iid
            mapped[iid] = {"task": tid, "text": text}
            report["added"].append(tid)
        else:
            it = current[iid]
            if " ".join(it.text.split()) != text:
                note.set_text(iid, text)
                report["updated"].append(tid)
            if it.parent != parent:
                note.set_parent(iid, parent)
            mapped[iid]["text"] = text
        order.append(iid)
    note.order(order)
    return report


def changed(report: dict) -> bool:
    return any(report.values())


# --- the real note (gkeepapi) ------------------------------------------------

class GkeepNote(Note):
    def __init__(self, glist):
        self.n = glist

    def _items(self) -> dict:
        return {i.id: i for i in self.n.items}

    def items(self) -> list[Item]:
        out = []
        for i in self.n.items:
            out.append(Item(i.id, i.text, i.checked, i.parent_item.id if i.parent_item else None))
        return out

    def add(self, text, parent):
        item = self.n.add(text, False)
        if parent:
            self._items()[parent].indent(item)
        return item.id

    def set_text(self, item_id, text):
        self._items()[item_id].text = text

    def set_parent(self, item_id, parent):
        items = self._items()
        item = items[item_id]
        if item.parent_item is not None:
            item.parent_item.dedent(item)
        if parent:
            for sub in list(item.subitems):   # Keep allows one level: lift its own subitems first
                item.dedent(sub)
            items[parent].indent(item)

    def remove(self, item_id):
        item = self._items()[item_id]
        if item.parent_item is not None:
            item.parent_item.dedent(item, dirty=False)
        for sub in list(item.subitems):
            item.dedent(sub)
        item.delete()

    def order(self, item_ids):
        items = self._items()
        if [i for i in (x.id for x in self.n.items) if i in set(item_ids)] == item_ids:
            return
        # Keep shows higher sort values first; subitems sort within their parent.
        top = max((int(i.sort) for i in items.values()), default=0) + len(item_ids) * 10000
        for k, iid in enumerate(item_ids):
            items[iid].sort = top - k * 10000


def keep_device_id() -> str:
    return uuid.UUID(int=uuid.getnode()).hex[:16]   # the same as the google-keep skill's


def connect(cache: Path | None, full: bool = False):
    import gkeepapi

    k = gkeepapi.Keep()
    saved = None
    if cache and cache.exists() and not full:
        with contextlib.suppress(ValueError, OSError):
            saved = json.loads(cache.read_text())
    try:
        k.authenticate(EMAIL, MASTER_TOKEN.read_text().strip(), state=saved, device_id=keep_device_id())
    except gkeepapi.exception.ResyncRequiredException:
        k = gkeepapi.Keep()
        k.authenticate(EMAIL, MASTER_TOKEN.read_text().strip(), device_id=keep_device_id())
    return k


def retire_todo_note(k, state: dict, dry_run: bool = False) -> str | None:
    """Once: unpin and retitle Alex's old To-do note. Never deletes it or touches its lines."""
    if TODO in MIRRORS or state.get("todo_retired") or not state.get("note_id"):
        return None
    n = k.get(state["note_id"])
    if n is None:
        return None
    msg = f"note {n.id}: title {n.title!r} pinned={n.pinned} -> {RETIRED_TITLE!r} unpinned"
    if not dry_run:
        n.title = RETIRED_TITLE
        n.pinned = False
        state["todo_retired"] = now_stamp()
    return msg


def find_note(k, state: dict, create: bool = True, mirror: Mirror = TODO):
    """A mirror's checklist: by the id we saved, else an untrashed list with its title (pinned
    first), else a new one. Never any other note, and never a plain text note."""
    import gkeepapi

    n = k.get(state["note_id"]) if state.get("note_id") else None
    if n is None or n.trashed or not isinstance(n, gkeepapi.node.List):
        cands = [x for x in k.all() if x.title == mirror.title and not x.trashed
                 and isinstance(x, gkeepapi.node.List)]
        cands.sort(key=lambda x: (not x.pinned, x.archived))
        n = cands[0] if cands else None
    if n is None:
        if not create:
            return None
        n = k.createList(mirror.title, [])
        n.pinned = mirror.pinned
        print(f"created the {mirror.title!r} note")
    state["note_id"] = n.id
    return n


# --- the command ------------------------------------------------------------------

def load_state(path: Path) -> dict:
    if path.exists():
        return {**new_state(), **json.loads(path.read_text())}
    return new_state()


def save_json(path: Path, data, indent=1) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent))
    os.chmod(tmp, 0o600)   # the cache is a copy of every Keep note
    os.replace(tmp, path)


def alert(state: dict, key: str, message: str) -> None:
    """Notify Alex's phone once per kind of failure, until a run succeeds again."""
    if state.get("alerted") == key:
        return
    from .nl import notify

    err = notify(message, "To-do: Keep sync")
    if err:
        print(f"notify failed: {err}", file=sys.stderr)   # try again next run
    else:
        state["alerted"] = key


def run(dry_run: bool = False, full: bool = False) -> int:
    import gkeepapi

    sd = state_dir()
    sd.mkdir(parents=True, exist_ok=True)
    state_path, cache = sd / "keep-state.json", sd / "keep-cache.json"
    with open(sd / "keep.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0   # a run is already going
        state = load_state(state_path)
        try:
            k = connect(cache, full)
        except gkeepapi.exception.LoginException as e:
            print(f"Keep login failed: {e}", file=sys.stderr)
            alert(state, "auth", "Keep login failed, so the To-do note isn't syncing. "
                  "Ask Claude to repair it (google-keep skill, Auth).")
            save_json(state_path, state)
            return 1
        except Exception as e:
            return failed(state, state_path, e)
        try:
            version = k._keep_version
            report, shown = {}, {}
            retired = retire_todo_note(k, state, dry_run)
            if retired:
                (shown if dry_run else report)["retired_todo_note"] = retired
            for mirror in MIRRORS:
                st = note_state(state, mirror)
                n = find_note(k, st, create=not dry_run, mirror=mirror)
                if dry_run:
                    shown[mirror.title] = {
                        "note": n.id if n else None,
                        "lines": [i.text for i in n.items] if n else [],
                        "want": [w[1] for w in desired(Store().read(), views.today(), mirror)]}
                    continue
                r = sync(Store(), GkeepNote(n), st, views.today(),
                         dt.datetime.now(dt.timezone.utc),
                         checkpoint=lambda: save_json(state_path, state), mirror=mirror)
                for key, v in r.items():   # the To-do note's under the old keys, others prefixed
                    if v:
                        report[key if mirror.key == TODO.key else f"{mirror.key}.{key}"] = v
            if dry_run:
                print(json.dumps(shown, ensure_ascii=False, indent=1))
                return 0
            k.sync()
        except Exception as e:
            return failed(state, state_path, e)
        state.update(alerted=None, failures=0)
        save_json(state_path, state)
        if k._keep_version != version or not cache.exists() or changed(report):
            save_json(cache, k.dump(), indent=None)
        if changed(report):
            rec = {"time": now_stamp(), **{k_: v for k_, v in report.items() if v}}
            print(json.dumps(rec, ensure_ascii=False))
            with open(sd / "keep.log", "a") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return 0


def failed(state: dict, state_path: Path, e: Exception) -> int:
    traceback.print_exc()
    state["failures"] = state.get("failures", 0) + 1
    if state["failures"] >= ALERT_AFTER:
        alert(state, "error", f"Keep sync has failed {state['failures']} times in a row: "
              f"{type(e).__name__}: {str(e)[:120]}")
    save_json(state_path, state)
    return 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="todo-keep", description="sync the Housekeeper list Keep note with the task list")
    p.add_argument("--dry-run", action="store_true", help="show the note and what it should hold; change nothing")
    p.add_argument("--full", action="store_true", help="ignore the cached Keep state and download everything")
    a = p.parse_args(argv)
    try:
        return run(a.dry_run, a.full)
    except TodoError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
