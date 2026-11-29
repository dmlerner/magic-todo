"""Claude runs: one function per thing a person does with a task's or job's runs, from any front end.

runs_api.py (the HTTP routes) and the `todo` commands are thin wrappers around these
(docs/cli-parity.md); same conventions as actions.py: the functions that change something take
`(store, source, ...)`, reads take `(store, ...)`, and every one returns `(data, events)` where
`data` is exactly the JSON body the API sends and `events` are the task events written (empty
for reads and for run bookkeeping, which has no task event). Errors: TodoError (bad input),
NotFound (no such task or job), Conflict (nothing to stop, no finished run, ambiguous name).

The runner (dispatch.py, its own process) writes steps and run records to the database;
`follow` polls the database's change counters and yields what changed.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path
from typing import Any, Iterator

from . import artifacts, chat, dispatch, ops
from .model import Conflict, NotFound, TodoError, children, now_stamp, resolve
from .store import Store

Result = tuple[Any, list[dict]]

POLL_S = 0.5          # how often `follow` looks at the database
PING_S = 15           # keep-alive, so proxies and phones keep the stream open
FILES_MAX = 200       # files listed per run
WALK_MAX = 5000       # directory entries looked at per run
SKIP_DIRS = {"node_modules", "venv", ".venv", "__pycache__", ".git", ".sl", ".hg", "_archive"}


# --- views ---------------------------------------------------------------------

def run_view(key: str, r: dict, counts: dict, last: dict | None = None) -> dict:
    """What the app sees of a run record (dispatch.py keeps more)."""
    starts = r.get("starts") or []
    return {
        "key": key, "task": r["task"], "title": r["title"], "status": r["status"],
        "attempts": r.get("attempts", 0), "started": starts[-1] if starts else None,
        "starts": starts, "finished": r.get("finished"), "session_id": r.get("session_id"),
        "model": r.get("model"), "cwd": r.get("cwd"), "steps": counts.get(key, 0),
        "last_step": last, "result": r.get("result"), "error": r.get("error"),
        "cost_usd": r.get("api_equiv_usd"),
        "job": r.get("job"), "outcome": r.get("outcome"), "seen": r.get("seen"), "summary": r.get("summary"),
        "replying": bool(r.get("reply_running")),
        "replies": [{k: x.get(k) for k in ("id", "text", "time", "status", "started", "finished", "error")}
                    for x in r.get("replies", [])],
    }


def run_files(r: dict, steps: list[dict]) -> list[dict]:
    """Files the run produced: those its Write/Edit calls named, plus files in its working
    folder changed since it first started. Newest first."""
    starts = r.get("starts") or []
    if not starts or not r.get("cwd"):
        return []
    since = dt.datetime.fromisoformat(starts[0]).timestamp() - 5
    cwd = Path(r["cwd"])
    found: dict[str, os.stat_result] = {}
    for s in steps:
        f = s["data"].get("file") if s["kind"] == "tool" else None
        if f:
            p = Path(f) if os.path.isabs(f) else cwd / f
            try:
                st = p.stat()
            except OSError:
                continue
            if p.is_file():
                found[str(p)] = st
    seen = 0
    stack = [cwd] if cwd.is_dir() else []
    while stack and seen < WALK_MAX:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            seen += 1
            if e.name.startswith(".") or e.name in SKIP_DIRS:
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(Path(e.path))
                elif e.is_file(follow_symlinks=False):
                    st = e.stat()
                    if st.st_mtime >= since:
                        found[e.path] = st
            except OSError:
                continue
    out = []
    for path, st in sorted(found.items(), key=lambda kv: -kv[1].st_mtime)[:FILES_MAX]:
        try:
            rel = str(Path(path).relative_to(cwd))
        except ValueError:
            rel = None
        out.append({"path": path, "rel": rel, "size": st.st_size,
                    "modified": dt.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")})
    return out


def task_runs(store: Store, tid: str) -> list[tuple[str, dict]]:
    return list(store.runs(task=tid).items())


def cursor_str(c: tuple[int, int]) -> str:
    return f"{c[0]}-{c[1]}"


def parse_cursor(s: str | None) -> tuple[int, int] | None:
    try:
        a, b = (s or "").strip().split("-")
        return int(a), int(b)
    except ValueError:
        return None


def file_of(store: Store, name: str, path: str) -> str:
    """`path`, if one of the task's runs produced it (only what activity lists), else NotFound."""
    t = resolve(store.read(), name)
    steps = store.steps(task=t["id"])
    for k, r in task_runs(store, t["id"]):
        for f in run_files(r, [s for s in steps if s["run"] == k]):
            if f["path"] == path:
                return path
    raise NotFound("not a file this task's Claude runs produced")


# --- reads ---------------------------------------------------------------------

def list_runs(store: Store, limit: int = 50, task: str | None = None, current: bool = False) -> Result:
    """Recent Claude task runs, newest first, each with its last step. Runs of registered
    jobs (`job` set) are not listed: they are not to-do tasks (see job_activity).
    `current`: also the latest run of every open, unarchived task that the newest `limit` left out,
    so an old handed-back run still says when Claude asked (MTD-dwi8um); appended after the window."""
    counts, last = store.step_counts(task), store.last_steps(task)
    rows = [run_view(k, r, counts, last.get(k)) for k, r in store.runs(task).items()
            if not r.get("job") and (not task or r["task"] == task)]
    rows.sort(key=lambda v: v["started"] or "", reverse=True)
    out = rows[:max(1, min(limit, 500))]
    if current:
        tasks = store.read()
        have = {r["task"] for r in out}
        for r in rows[len(out):]:   # newest first, so the first one per task is its latest
            t = tasks.get(r["task"])
            if r["task"] not in have and t and t["status"] == "open" and not t["archived"]:
                have.add(r["task"])
                out.append(r)
    return {"cursor": cursor_str(store.cursor()), "runs": out}, []


def activity(store: Store, name: str, after: int = 0) -> Result:
    """A task's Claude runs (oldest first, with files) and its steps (id > after)."""
    cur = store.cursor()   # first, so nothing written while this is built is missed
    tasks = store.subtree(name.strip().lower()) if name.strip() else None   # an exact id: just its subtree
    if tasks is None:
        tasks = store.read()   # a title fragment: resolve needs every task
    t = resolve(tasks, name)
    tid = t["id"]
    steps = store.steps(task=tid)
    counts = store.step_counts(task=tid)
    runs = []
    for k, r in task_runs(store, tid):
        mine = [s for s in steps if s["run"] == k]
        live = [s for s in mine if "review" not in s["data"]]   # a review step is never the live line (store.last_steps)
        runs.append({**run_view(k, r, counts, live[-1] if live else None), "files": run_files(r, mine)})
    subs = [c for c in children(tasks, tid) if not c["archived"]]
    return {"task": tid, "title": t["title"], "cursor": cursor_str(cur),
            "subtasks": {"done": sum(c["status"] == "done" for c in subs), "total": len(subs)},
            "running": any(r["status"] == "running" for r in runs),
            # archived too: a reply brings it back; a chat before its first turn has a session (todo szs8)
            "can_reply": any(r["session_id"] for r in runs) or early_reply(t),
            "artifacts": artifacts.for_task(store, tasks, tid),
            "runs": runs, "steps": [s for s in steps if s["id"] > after]}, []


def job_activity(store: Store, name: str, after: int = 0) -> Result:
    """A job's runs (runner runs, skips, blocked preflights and external reports; oldest
    first, with files) and its runner runs' steps (id > after), filed under task `job:NAME`."""
    from . import jobrun, jobs
    cur = store.cursor()
    try:
        j = jobs.get(store, name)
    except NotFound:
        raise
    except TodoError as e:
        raise NotFound(str(e)) from None
    tid = jobrun.task_id(name)
    steps = store.steps(task=tid)
    counts = store.step_counts()
    runs = []
    for k, r in store.runs().items():
        if r.get("job") == name:
            mine = [s for s in steps if s["run"] == k]
            runs.append({**run_view(k, r, counts, mine[-1] if mine else None), "files": run_files(r, mine)})
    return {"job": name, "task": tid, "title": j["purpose"] or name, "cursor": cursor_str(cur),
            "running": any(r["status"] in jobrun.LIVE for r in runs),
            "artifacts": artifacts.views(store, store.artifacts(tid)),
            "runs": runs, "steps": [s for s in steps if s["id"] > after]}, []


# --- writes --------------------------------------------------------------------

def reply(store: Store, source: str, name: str, text: Any, files: Any = None, op: str | None = None,
          quote: Any = None) -> Result:
    """Continue the task's latest Claude session with a message (queued until a slot is free
    and the run isn't going). `files`: ids of attachments on the task sent with it (a chat's
    message files, docs/chat.md "Files"). `quote`: a passage Alex quoted with it (selected text in the app,
    docs/design-panes.md F10). Returns {run, reply, step}. A follow-up on an archived
    task brings it back (unarchived), so it shows in the app again; those events are returned."""
    if not isinstance(text, str) or not text.strip():
        raise TodoError("send text")
    t = find_task(store, name)
    ids = chat.check_files(store, t["id"], files)
    try:
        key, rep, step = dispatch.queue_reply(store, t["id"], text, ids, op=op,
                                              early=t if early_reply(t) else None,
                                              quote=quote if isinstance(quote, str) else None)
    except NotFound:
        raise
    except TodoError as e:
        raise Conflict(str(e)) from None
    events: list[dict] = []
    meta = None
    if chat.is_chat(t):   # stamp when Alex last spoke: the chat lists are ordered by it (todo sb03)
        meta = {**((not chat.is_incognito(t) and chat.wrist_meta(t["chat"], source)) or t["chat"]),
                "said": now_stamp()}
    if t["archived"] or meta is not None:
        with store.transaction(source) as txn:
            if t["archived"]:
                ops.unarchive(txn, t["id"])
            if meta is not None:
                txn.set(t["id"], chat=meta)
                txn.emit("edit", t["id"])
        events = txn.events
    r = store.runs(t["id"]).get(key) or store.runs().get(key)   # None: sent before the dispatcher made the first run (todo szs8)
    return {"run": r and run_view(key, r, store.step_counts(r["task"]), step), "reply": rep, "step": step}, events


def early_reply(t: dict) -> bool:
    """Whether the task takes a message before its first turn has a session (todo szs8): an open chat
    of Claude's. It is queued and answered once that turn has ended (runner.queue_reply)."""
    return chat.is_chat(t) and t["assignee"] == "claude" and t["status"] == "open"


def mark_seen(store: Store, name: str, seen: bool = True) -> Result:
    """The task's newest finished Claude run is seen (or, seen=False, unread again). Returns
    {run}; Conflict when the task has no finished run. Sends a `run` event."""
    t = find_task(store, name)
    key = store.set_seen(t["id"], seen)
    if not key:
        raise Conflict("this task has no finished Claude run")
    return {"run": one_run_view(store, t["id"], key)}, []


def mark_all_seen(store: Store) -> Result:
    """Every task whose newest finished Claude run is unread: mark it seen (`todo seen --all`; the
    app's "mark all read"). Returns {runs: [run, ...]} (those marked)."""
    newest: dict[str, tuple[str, dict]] = {}
    for k, r in sorted(store.runs().items(), key=lambda kr: kr[1].get("starts", [""])[-1:] or [""]):
        if not r.get("job") and r["status"] not in ("running", "finishing"):
            newest[r["task"]] = (k, r)
    marked = [mark_seen(store, tid)[0]["run"] for tid, (_, r) in newest.items() if not r.get("seen")]
    return {"runs": marked}, []


def stop(store: Store, name: str) -> Result:
    """Stop the task's running Claude job (or the reply being answered): its unit is stopped
    and the run recorded `stopped`, not failed or retried (dispatch.stop). Returns {run,
    outcome}, outcome "stopped" or "finished" (it ended on its own first). Conflict when
    nothing is running."""
    t = find_task(store, name)
    try:
        key, outcome = dispatch.stop(store, t["id"])
    except NotFound:
        raise
    except TodoError as e:
        raise Conflict(str(e)) from None
    return {"run": one_run_view(store, t["id"], key), "outcome": outcome}, []


def find_task(store: Store, name: str) -> dict:
    """resolve(store.read(), name), reading just the task's subtree when `name` is an exact id."""
    tasks = store.subtree(name.strip().lower()) if name.strip() else None
    return resolve(tasks if tasks is not None else store.read(), name)


def one_run_view(store: Store, task: str, key: str) -> dict:
    """run_view of run `key` of task `task`, from that task's runs and steps only (MTD-pw99pi:
    all runs and steps cost ~0.5 s a write)."""
    runs_ = store.runs(task)
    if key not in runs_:   # a run filed under another task id: the slow way
        runs_, task = store.runs(), None
    return run_view(key, runs_[key], store.step_counts(task), store.last_steps(task).get(key))


# --- live ----------------------------------------------------------------------

def follow(store: Store, cursor: tuple[int, int] | None = None, task: str | None = None,
           max_seconds: float | None = None, poll_s: float = POLL_S,
           sleep=time.sleep) -> Iterator[tuple[str, Any, str] | None]:
    """Live changes, forever (or for `max_seconds`): `(event, data, cursor)` tuples, starting
    with `hello`, then `step` / `run` / `tasks` as the database changes, and `ping` every
    PING_S of quiet. After each poll it yields None, then sleeps `poll_s`
    (`sleep`: a caller that waits itself passes a no-op), so a caller can check whether its
    client is still there. `cursor` (from activity or
    list_runs) resumes; None starts now. `task` limits step/run events to one task id."""
    rev, seq = cursor or store.cursor()
    tasks_version = store.version()
    yield "hello", {"cursor": cursor_str((rev, seq)), "tasks_version": tasks_version}, cursor_str((rev, seq))
    began = last_out = time.monotonic()
    while True:
        out = []
        steps = store.steps(task=task, since_rev=rev)
        runs = store.runs_since(rev)
        top = max([rev, *(s["rev"] for s in steps), *(r[1] for r in runs)])
        counts = store.step_counts() if runs else {}
        new_seq, changed = store.changed_since(seq)
        for s in steps:
            out.append(("step", s, s["rev"]))
        for k, r_rev, r in runs:
            if not task or r["task"] == task:
                out.append(("run", run_view(k, r, counts), r_rev))
        out.sort(key=lambda x: x[2])
        rev = top
        for name, data, _ in out:
            yield name, data, cursor_str((rev, seq))
        if new_seq > seq:
            seq = new_seq
            yield "tasks", {"version": store.version(), "changed": changed}, cursor_str((rev, seq))
        now = time.monotonic()
        if out or changed:
            last_out = now
        elif now - last_out >= PING_S:
            last_out = now
            yield "ping", None, cursor_str((rev, seq))
        yield None   # end of a poll
        if max_seconds is not None and now - began >= max_seconds:
            return
        sleep(poll_s)


def sse(event: str, data: Any, eid: str | None = None) -> str:
    """One server-sent event, as text (ping is a comment)."""
    if event == "ping":
        return ": ping\n\n"
    head = f"id: {eid}\n" if eid else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
