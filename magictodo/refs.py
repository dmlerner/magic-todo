"""Refs: one address for everything (docs/design-panes.md 3-5). A ref is the string `kind:id` (`task:ab12`,
`ticket:mtd:MTD-7ln4cv`, `job:nightly-review`, `doc:mtd:docs/chat.md`, `view:today`, `pane:sidebar`).
Per-ref state (hidden, later full-screen and pop-out size) lives in table ref_state, is exported to
data/refs.json and announced to open apps by the `refs` event on /api/events. `todo hide`, `unhide`,
`hidden`, `link` and GET/PUT /api/refs all call the functions here.

Hide is out of sight and nothing else: a hidden task stays open and due and a hidden Claude task still
runs, so dispatch, ops and actions keep reading `store.read()`; only the view layer reads `read()`."""

from __future__ import annotations

import json
import os
import re
import secrets
from urllib.parse import quote

from . import model, savedviews
from .model import SOURCES, NotFound, TodoError, now_stamp
from .store import Store, bump_tasks, insert_event

KINDS = ("task", "run", "ticket", "job", "project", "state", "doc", "view", "screen", "pane", "section", "part")
HIDEABLE = tuple(k for k in KINDS if k != "run")
SCOPES = ("", "phone", "tablet", "desktop")
APP_URL = os.environ.get("MTD_APP_URL", "https://desktop.example.ts.net:8445/")
ID_MAX = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
CHROME_TITLES = {"sidebar": "Sidebar", "detail": "Detail", "info": "Time and files"}


def parse(ref: str) -> tuple[str, str]:
    """("task", "ab12") from "task:ab12"; the id is everything after the first colon. TodoError when malformed."""
    kind, colon, rid = (ref or "").partition(":")
    if not colon or kind not in KINDS:
        raise TodoError(f"{ref!r} is not a ref: say kind:id, kind one of {', '.join(KINDS)}")
    if not 1 <= len(rid) <= ID_MAX or _CONTROL.search(rid):
        raise TodoError(f"{ref!r} is not a ref: the id is 1 to {ID_MAX} characters, no control characters")
    return kind, rid


def run_owner(rid: str) -> tuple[str, str]:
    """Whose run a run key is (runner.py, jobrun.py): `<task id>@<completed|new>` -> ("task", id),
    `job:<name>@<time>[#n]` -> ("job", name). A key without `@` (the design's old `<task>-<n>` example) is read
    as `<task>-<n>`."""
    if rid.startswith("job:"):
        return "job", rid[4:].split("@", 1)[0]
    if "@" in rid:
        return "task", rid.split("@", 1)[0]
    return "task", rid.rsplit("-", 1)[0]


def fmt(kind: str, id: str) -> str:
    ref = f"{kind}:{id}"
    parse(ref)
    return ref


def route(ref: str) -> str:
    """The permalink's hash route, "#/i/task/ab12": the id percent-encoded, "/" and ":" kept readable."""
    kind, rid = parse(ref)
    return f"#/i/{kind}/{quote(rid, safe='/:')}"


def url(ref: str) -> str:
    return APP_URL + route(ref)


def _pebble_view() -> dict | None:
    """The cached Pebble view (no pb call, no refresh), or None when it cannot be read."""
    try:
        from . import pebble
        from .nl import state_dir
        from .route import config_dir
        return pebble.Pebble(config_dir(), state_dir()).view(kick=False)
    except Exception:
        return None


def _ticket_key(word: str) -> str | None:
    """`ticket:<project key>:<id>` for a ticket id like MTD-7ln4cv: the project that holds it, else the one whose
    key is the id's prefix; None when no project matches."""
    m = re.fullmatch(r"([A-Za-z][A-Za-z0-9]*)-[0-9A-Za-z]+", word.strip())
    view = _pebble_view() if m else None
    if not m or not view:
        return None
    wanted = word.strip().lower()
    prefix = m.group(1).lower()
    for p in view["projects"]:
        if any(str(t["id"]).lower() == wanted for t in p["tickets"]):
            return f"ticket:{p['key']}:{word.strip()}"
    for p in view["projects"]:
        if p["key"].lower() == prefix or p["key"].lower().startswith(prefix):
            return f"ticket:{p['key']}:{word.strip()}"
    return None


def from_word(store: Store, word: str) -> str:
    """The CLI's short forms: anything starting with a known `kind:` is taken as written; a ticket id like
    MTD-7ln4cv becomes ticket:<key>:<id>; otherwise a task id or title words (model.resolve)."""
    word = (word or "").strip()
    kind = word.partition(":")[0]
    if ":" in word and kind in KINDS:
        parse(word)
        return word
    t = _ticket_key(word)
    if t:
        return t
    return fmt("task", model.resolve(store.read(), word)["id"])


# --- state -------------------------------------------------------------------------

def _row(store: Store, ref: str, scope: str = "") -> dict | None:
    return next((r for r in store.ref_rows() if r["ref"] == ref and r["scope"] == scope), None)


def hidden_ids(store: Store, kind: str = "task") -> set[str]:
    """Ids of `kind` with a hidden row (scope '': every device)."""
    return {parse(r["ref"])[1] for r in store.ref_rows()
            if r["hidden"] and r["scope"] == "" and r["ref"].startswith(kind + ":")}


def read(store: Store) -> dict:
    """store.read() with `hidden: True` on every task hidden with Hide. For the view layer only: Hide must
    never change what Claude runs, so dispatch, ops and actions keep calling store.read()."""
    tasks = store.read()
    for tid in hidden_ids(store, "task") & set(tasks):
        tasks[tid]["hidden"] = True
    return tasks


def _title(store: Store, kind: str, rid: str, tasks: dict | None) -> tuple[str, bool | None, str | None]:
    """(title, exists, status) for one ref; exists is None when it was not checked."""
    if kind == "run":
        owner, oid = run_owner(rid)
        if owner == "job":
            return _title(store, "job", oid, tasks)
        kind, rid = "task", oid
    if kind == "task":
        t = (tasks if tasks is not None else store.read()).get(rid)
        if not t:
            return rid, False, None
        status = "archived" if t["archived"] else t["status"]
        return t["title"], True, status
    if kind == "view":
        try:
            v = savedviews.find(store, rid, loose=False)
            return v["name"], True, None
        except NotFound:
            return rid, False, None
    if kind == "job":
        from . import jobs
        try:
            j = jobs.get(store, rid)
            return j["name"], True, None
        except TodoError:
            return rid, False, None
    if kind in ("pane",):
        return CHROME_TITLES.get(rid, rid), rid in CHROME_TITLES, None
    if kind == "screen":
        return rid.capitalize(), True, None
    if kind in ("ticket", "project", "state", "doc"):
        key, _, tail = rid.partition(":")
        view = _pebble_view()
        if view:
            for p in view["projects"]:
                if p["key"] != key:
                    continue
                if kind in ("project", "state"):
                    return p["name"], True, None
                if kind == "ticket":
                    for t in p["tickets"]:
                        if t["id"] == tail:
                            return t["title"], True, t.get("status")
                    return tail or rid, None, None
                return tail or rid, None, None
        return (tail if kind in ("ticket", "doc") and tail else rid), None, None
    return rid, None, None


def resolve(store: Store, ref: str, *, _rows: list[dict] | None = None, _tasks: dict | None = None) -> dict:
    """GET /api/refs/{ref}: {"ref", "kind", "id", "title", "exists", "status", "url", "route", "hidden", "state"}.
    A run also carries its `task`. `exists` is None when it was not checked (tickets, docs without a cached
    Pebble view)."""
    kind, rid = parse(ref)
    title, exists, status = _title(store, kind, rid, _tasks)
    rows = store.ref_rows() if _rows is None else _rows
    row = next((r for r in rows if r["ref"] == ref and r["scope"] == ""), None)
    out = {"ref": ref, "kind": kind, "id": rid, "title": title, "exists": exists, "status": status,
           "url": url(ref), "route": route(ref), "hidden": bool(row and row["hidden"]),
           "state": row["state"] if row else {}, "updated": row["updated"] if row else None}
    if kind == "run":
        owner, oid = run_owner(rid)
        out[owner] = oid
    return out


def rows(store: Store, hidden: bool | None = None) -> dict:
    """GET /api/refs: {"rev", "refs": [resolved rows, every scope]}; with `hidden`, only rows hidden (or not)."""
    rev = store.refs_rev()
    every = store.ref_rows()
    tasks = store.read() if any(r["ref"].startswith(("task:", "run:")) for r in every) else {}
    out = []
    for r in every:
        if hidden is not None and r["hidden"] != hidden:
            continue
        out.append({**resolve(store, r["ref"], _rows=[r], _tasks=tasks), "scope": r["scope"],
                    "hidden": r["hidden"], "state": r["state"], "updated": r["updated"]})
    return {"rev": rev, "refs": out}


def set_state(store: Store, ref: str, *, hidden: bool | None = None, scope: str = "",
              state: dict | None = None, source: str = "cli", log: bool = True) -> dict:
    """Set what is given (None: leave it) for ref in scope; a row back at the default is deleted. Returns
    the resolved row, `rev` and `events` (the ids of the events written). A task ref must exist (NotFound)
    and also bumps the task list's revision so every client's lists refresh.

    Hiding or unhiding a task on every device (scope '') also writes a `hide` / `unhide` event to the task
    event log (Panes F5), so History lists it and its Undo (ops.revert_event) takes it back; `log=False` is
    that revert, which writes its own `revert` event. Other kinds and scoped (chrome) rows are not logged:
    the log is the tasks' log."""
    kind, _ = parse(ref)
    if source not in SOURCES:
        raise TodoError(f"unknown source {source!r}; one of {', '.join(SOURCES)}")
    if kind not in HIDEABLE:
        raise TodoError(f"{kind} refs have no state of their own (a run: use its task)")
    if scope not in SCOPES:
        raise TodoError(f"unknown scope {scope!r}; one of {', '.join(repr(s) for s in SCOPES)}")
    if state is not None and not isinstance(state, dict):
        raise TodoError("state must be an object")
    if hidden is not None and not isinstance(hidden, bool):
        raise TodoError("hidden must be true or false")
    if kind == "task" and parse(ref)[1] not in store.read():
        raise NotFound(f"no task {parse(ref)[1]!r}")
    with store.write() as conn:
        cur = conn.execute("SELECT hidden, state FROM ref_state WHERE ref = ? AND scope = ?", (ref, scope)).fetchone()
        h = int(hidden) if hidden is not None else (cur["hidden"] if cur else 0)
        st = json.dumps(state, sort_keys=True) if state is not None else (cur["state"] if cur else "{}")
        if h == 0 and st == "{}":
            changed = cur is not None
            conn.execute("DELETE FROM ref_state WHERE ref = ? AND scope = ?", (ref, scope))
        else:
            changed = cur is None or (cur["hidden"], cur["state"]) != (h, st)
            if changed:
                conn.execute("INSERT INTO ref_state (ref, scope, hidden, state, updated) VALUES (?, ?, ?, ?, ?) "
                             "ON CONFLICT(ref, scope) DO UPDATE SET hidden = excluded.hidden, state = excluded.state, "
                             "updated = excluded.updated", (ref, scope, h, st, now_stamp()))
        events = []
        if log and kind == "task" and scope == "" and hidden is not None and h != (cur["hidden"] if cur else 0):
            ev = {"id": secrets.token_hex(4), "time": now_stamp(), "source": source,
                  "op": "hide" if hidden else "unhide", "task": parse(ref)[1], "ref": ref, "changes": {}}
            insert_event(conn, ev)
            events.append(ev["id"])
        if changed:
            conn.execute("INSERT INTO meta (key, value) VALUES ('refs_rev', '1') ON CONFLICT(key) "
                         "DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)")
            if kind == "task" and scope == "":   # only an every-device row is in /api/tasks (hidden); a layout
                bump_tasks(conn)                    # class's remembered layout (F11) must not refetch every list
            store.touch_export()
    return {**resolve(store, ref), "scope": scope, "rev": store.refs_rev(), "events": events}
