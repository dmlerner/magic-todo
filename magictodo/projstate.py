"""A State doc per project (MTD-eo2dia; docs/project-state.md, docs/design-declutter.md section 5).

Each project gets one short markdown doc written for Alex: what works now, what changed lately,
what is in flight, what waits on him. Under about 40 lines. It lives in the database (table
`project_state`, one row per project's main copy) and is exported to data/states.json; it is not a
file in the repo (that would mean a commit after every job and conflicts between parallel shares).

When it refreshes: after a job's commits land on the main copy. For a parallel project that is the
dispatcher's landing (dispatch.land_shares, share.land); for any other Claude task or registered job
it is the job's end (dispatch.settle, jobrun.contract), and only when the main copy has commits the
last refresh did not see. `queue` appends the job to the row's `pending` list and starts a worker
(`python -m magictodo.projstate ROOT`, detached, live data only). The worker takes a per-project
lock (one refresh per project at a time; a second worker leaves at once and the first one picks up
what was queued meanwhile), asks quota.py (`managed_hold`: out of usage, the 90% weekly reserve),
then makes one cheap `claude -p` (route.ask, sonnet, no tools) with the old State, the jobs' results,
the new commit messages, the open ticket counts and the Claude tasks in flight, and stores the new
State. A failed or held refresh keeps its pending jobs; the dispatcher's poll (`due`) retries it after
RETRY_MIN minutes.

By hand: `todo state [PROJECT] [--refresh]`; GET / POST /api/projects/{name}/state.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

from .model import NotFound, TodoError
from .nl import state_dir

MODEL = "sonnet"
KIND = "state"           # the metrics row's kind
TIMEOUT = 240.0
MAX_LINES = 40           # what the prompt asks for
CUT_LINES = 60           # what is kept if the model runs long
PENDING_MAX = 8          # jobs kept waiting for one refresh (the oldest drop off)
RESULT_CHARS = 2000      # of each job's result
COMMITS_MAX = 30         # new commit messages shown
FIRST_COMMITS = 15       # commits shown for a project's first State
CLAUDE_MD_CHARS = 4000   # of the project's CLAUDE.md
TITLES_MAX = 10          # ticket / task titles per group
RETRY_MIN = 30           # a failed or held refresh is retried by the poll after this long

SYSTEM = ("You keep the State doc for one of Alex's projects: a short status page he reads on his phone. "
          "Answer with the markdown of the new State doc only: no preamble, no code fence.")

PROMPT = """Rewrite the State doc of Alex's project {rel} from the facts below.

The doc has exactly these four sections, in this order, each a few short bullets:
## Works now
What Alex can use today, in his words (features, not files); at most 8 bullets, the biggest \
things. Change it only when the facts show something new working, or something broken.
## Changed lately
The newest changes first, each with its date (YYYY-MM-DD) and the todo task or ticket id if there is \
one; at most 6 bullets, so the oldest drop off.
## In flight
What Claude is working on now or has queued (from the in-flight tasks and in-progress tickets), and \
how many tickets are left; at most 4 bullets. "Nothing running." if none.
## Waits on Alex
The Ask Alex tickets (id and the question in a few words), and anything else only he can do; \
at most 6 bullets, the most important first, then "+N more" if there are more. "Nothing." if none.

Rules: under {max_lines} lines in all. Plain words for Alex, not for a programmer: name what a \
thing does, not its module or file, unless the file is something he opens. Keep what the old doc \
says unless the facts change it. Don't invent anything the facts don't say. No heading above the \
four sections.

Facts (JSON):
{facts}
"""


# --- where a project is ---------------------------------------------------------------------------

def _scratch() -> str:
    return str(Path.home() / ".local/share/magic-todo/work") + "/"


def is_project(root: Path) -> bool:
    return (root / "CLAUDE.md").is_file() or (root / ".pebble").is_dir()


def root_of(path: str | Path | None) -> Path | None:
    """A folder -> the project it belongs to: its Sapling repo's main copy, when that repo has a
    CLAUDE.md or a .pebble. None for scratch folders, folders outside a repo and plain repos."""
    from . import share
    if not path or str(path).startswith(_scratch()):
        return None
    rel = share.main_rel(path)        # a folder inside a parallel job's share: the main copy's
    if rel:
        path = share.LIFE / rel
    root = share.repo_root(str(path))
    if root is None or str(root).startswith(str(share.shares_root())):
        return None
    return root if is_project(root) else None


def run_root(r: dict) -> Path | None:
    if r.get("root"):
        return Path(r["root"]) if is_project(Path(r["root"])) else None
    return root_of(r.get("cwd"))


def head(root: Path) -> str | None:
    from . import share
    try:
        return share.whereami(root)
    except Exception:   # noqa: BLE001 - not a repo any more, sl missing: no commit facts
        return None


def known(store) -> list[str]:
    """Every project a State can be asked for: those with a row and those Pebble knows."""
    paths = set(store.states())
    try:
        from . import backlog
        paths |= {p["path"] for p in backlog.read_view(cached=True)["projects"]}
    except Exception:   # noqa: BLE001 - no Pebble index: only the rows
        pass
    return sorted(paths)


def resolve(store, name: str) -> Path:
    """A project by its folder, its path under life/ or a fragment of it (`magic-todo`)."""
    from .projects import rel
    name = (name or "").strip()
    if not name:
        raise TodoError("name a project")
    if name.startswith("/") and Path(name).is_dir():
        root = root_of(name)
        if root:
            return root
    paths = known(store)
    hits = [p for p in paths if p == name or rel(p) == name.strip("/")]
    if not hits:
        hits = [p for p in paths if name.lower() in rel(p).lower()]
    if len(hits) > 1:
        hits = [p for p in hits if Path(p).name.lower() == name.lower()] or hits
    if len(hits) == 1:
        return Path(hits[0])
    if hits:
        raise TodoError(f"{name!r} matches {len(hits)} projects: " + ", ".join(rel(p) for p in hits[:8]))
    raise NotFound(f"no project matches {name!r}")


# --- the row ----------------------------------------------------------------------------------

def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _lock_path(root: Path) -> Path:
    from . import share
    d = state_dir() / "locks"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{share.project_key(root)}.state"


@contextlib.contextmanager
def _locked(root: Path):
    """Yields True while holding the project's refresh lock, False when another refresh holds it."""
    with open(_lock_path(root), "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def refreshing(root: Path) -> bool:
    with _locked(root) as got:
        return not got


def _update(store, root: Path, **cols) -> None:
    with store.write() as conn:
        conn.execute("INSERT OR IGNORE INTO project_state (path) VALUES (?)", (str(root),))
        if cols:
            if "pending" in cols:
                cols["pending"] = json.dumps(cols["pending"], ensure_ascii=False)
            conn.execute(f"UPDATE project_state SET {', '.join(f'{k} = ?' for k in cols)} WHERE path = ?",
                         (*cols.values(), str(root)))
        store.touch_export()


def row(store, root: Path) -> dict | None:
    return store.states().get(str(root))


def view(store, root: Path) -> dict:
    """What `todo state PROJECT` and GET /api/projects/{name}/state show."""
    from .projects import rel
    r = row(store, root) or {}
    return {"path": str(root), "rel": rel(str(root)), "body": r.get("body") or "",
            "updated_at": r.get("updated_at"), "run": r.get("run"), "task": r.get("task"),
            "cost": r.get("cost"), "pending": len(r.get("pending") or []),
            "error": r.get("error"), "error_at": r.get("error_at"), "refreshing": refreshing(root)}


# --- queueing ---------------------------------------------------------------------------------

def queue(store, root: Path, *, run: str | None = None, task: str | None = None, title: str | None = None,
          result: str | None = None, commits: list[str] | None = None, why: str = "job",
          start: bool = True) -> dict:
    """Add a job that ended (or a by-hand request) to the project's pending list; start a worker."""
    root = Path(root)
    item = {"id": secrets.token_hex(4), "why": why, "run": run, "task": task, "title": (title or "")[:200],
            "result": (result or "")[:RESULT_CHARS], "commits": (commits or [])[:COMMITS_MAX], "at": _now()}
    with store.write():
        old = row(store, root)
        pending = ((old or {}).get("pending") or []) + [item]
        _update(store, root, pending=pending[-PENDING_MAX:])
    if start:
        spawn(store, root)
    return item


def after_run(store, r: dict, status: str | None = None, key: str | None = None) -> dict | None:
    """A Claude task's or job's run ended: queue a refresh when its project's main copy has commits
    the last refresh did not see (or the project has no State yet). Share runs are queued when they
    land (dispatch.land_shares), chats never. Never raises."""
    try:
        if r.get("share") or status == "chat" or r.get("incognito") or r.get("readonly"):   # a read-only run commits nothing
            return None
        if r.get("task") and isinstance((store.read().get(r["task"]) or {}).get("chat"), dict):
            return None
        root = run_root(r)
        if root is None:
            return None
        old = row(store, root)
        node = head(root)
        if old and old.get("body") and (node is None or node == old.get("node")):
            return None
        return queue(store, root, run=key, task=r.get("task"), title=r.get("title"),
                     result=r.get("result"))
    except Exception as e:   # noqa: BLE001 - a State refresh never breaks a job's end
        _log(f"after_run: {type(e).__name__}: {e}")
        return None


def spawn(store, root: Path) -> bool:
    """Start a detached worker for the live store (tests and temp stores never start one)."""
    from .store import PROJECT_ROOT, is_live
    if not is_live(store.dir) or refreshing(root):
        return False
    log = state_dir() / "projstate.log"
    with open(log, "a") as out:
        subprocess.Popen([sys.executable, "-m", "magictodo.projstate", str(root)], cwd=str(PROJECT_ROOT),
                         stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                         env={**os.environ})
    return True


def due(store, now: dt.datetime | None = None) -> list[str]:
    """The dispatcher's poll: projects with jobs waiting and no worker (it crashed, or the last try
    failed or was held more than RETRY_MIN minutes ago) get one."""
    now = now or dt.datetime.now().astimezone()
    out = []
    for path, r in store.states().items():
        if not r["pending"]:
            continue
        if r.get("error_at") and dt.datetime.fromisoformat(r["error_at"]) > now - dt.timedelta(minutes=RETRY_MIN):
            continue
        if spawn(store, Path(path)):
            out.append(path)
    return out


# --- the refresh ------------------------------------------------------------------------------

def _sl_log(root: Path, revs: str, limit: int) -> list[str]:
    from . import share
    try:
        p = share.sl(root, "log", "-r", revs, "-l", str(limit), "-T", "{node|short} {date|shortdate} {desc|firstline}\n",
                     check=False)
    except Exception:   # noqa: BLE001
        return []
    return [x for x in p.stdout.splitlines() if x.strip()] if p.returncode == 0 else []


def tickets(root: Path) -> dict | None:
    """The project's Pebble tickets in a few fields (the server's cached index)."""
    try:
        from . import backlog
        p = next((x for x in backlog.read_view(cached=True)["projects"] if x["path"] == str(root)), None)
    except Exception:   # noqa: BLE001
        return None
    if not p:
        return None
    ts = [t for t in p["tickets"] if not (t.get("title") or "").startswith("ZZ test")]

    def titles(pick):
        got = sorted((t for t in ts if pick(t)), key=lambda t: (t.get("priority") or 9, t["id"]))
        return [f"{t['id']} P{t.get('priority')}: {t['title'][:110]}" for t in got[:TITLES_MAX]]
    return {"counts": p.get("counts"),
            "in_progress": titles(lambda t: t["status"] == "in_progress"),
            "ask_alex": titles(lambda t: t.get("ask") and t["status"] == "blocked"),
            "open_next": titles(lambda t: t["status"] == "open" and t.get("type") != "epic")}


def in_flight(store, root: Path) -> list[str]:
    """Claude tasks open in this project (by their folder), running first."""
    runs = store.runs()
    running = {r["task"] for r in runs.values() if r.get("status") in ("running", "finishing", "starting")}
    out = []
    for t in store.read().values():
        if t.get("assignee") != "claude" or t["status"] != "open" or t.get("archived"):
            continue
        if isinstance(t.get("chat"), dict):
            continue
        if root_of(t.get("assignee_cwd")) != root:
            continue
        out.append(((t["id"] not in running), f"{'running' if t['id'] in running else 'queued'} "
                                              f"{t['id']}: {t['title'][:110]}"))
    return [x for _, x in sorted(out)][:TITLES_MAX]


def facts(store, root: Path, old: dict | None, jobs: list[dict]) -> dict:
    from .projects import rel
    node = head(root)
    since = (old or {}).get("node")
    commits = (_sl_log(root, f"only(., {since})", COMMITS_MAX) if since and node and since != node
               else [] if since else _sl_log(root, "reverse(ancestors(.))", FIRST_COMMITS))
    md = root / "CLAUDE.md"
    try:
        claude_md = md.read_text(errors="replace")[:CLAUDE_MD_CHARS]
    except OSError:
        claude_md = None
    return {"project": rel(str(root)), "today": dt.date.today().isoformat(),
            "old_state": (old or {}).get("body") or None,
            "old_state_written": (old or {}).get("updated_at"),
            "jobs_ended_since": [{k: j.get(k) for k in ("at", "task", "title", "result", "commits") if j.get(k)}
                                 for j in jobs if j.get("why") != "by hand"],
            "new_commits": commits, "tickets": tickets(root), "claude_tasks_in_flight": in_flight(store, root),
            "project_claude_md_start": claude_md, "_node": node}


def prompt(f: dict) -> str:
    shown = {k: v for k, v in f.items() if not k.startswith("_") and v not in (None, [], "")}
    return PROMPT.format(rel=f["project"], max_lines=MAX_LINES,
                         facts=json.dumps(shown, indent=1, ensure_ascii=False, default=str))


def clean(text: str) -> str:
    """The model's answer -> the doc: no fence, nothing before the first section, at most CUT_LINES."""
    t = (text or "").strip()
    i = t.find("## ")
    if i > 0:
        t = t[i:]
    lines = [x for x in t.splitlines() if not re.fullmatch(r"\s*```\w*\s*", x)]
    return "\n".join(lines[:CUT_LINES]).strip()


def _ask(text: str, *, task: str | None, key: str | None, cwd: str) -> dict:
    from . import route
    return route.ask(text, MODEL, KIND, system=SYSTEM, timeout=TIMEOUT, task=task, key=key, cwd=cwd)


def _hold() -> str | None:
    from . import quota
    return quota.managed_hold()


def refresh(store, root: Path, *, force: bool = False, ask=None, hold=None) -> dict:
    """Fold every pending job into a new State (or rewrite it anyway: force). One per project at a
    time: returns {"status": "busy"} when another refresh holds the lock. Else refreshed (+ body),
    nothing (no jobs pending), held (+ why: quota) or error (+ why); the last two keep the jobs."""
    root = Path(root)
    res: dict = {"status": "nothing"}
    while True:
        with _locked(root) as got:
            if not got:
                return res if res["status"] == "refreshed" else {"status": "busy"}
            while True:
                old = row(store, root)
                jobs = (old or {}).get("pending") or []
                if not jobs and not force:
                    break
                force = False
                why = (hold or _hold)()
                if why:
                    _update(store, root, error=f"held: {why}", error_at=_now())
                    return {"status": "held", "why": why}
                f = facts(store, root, old, jobs)
                last = next((j for j in reversed(jobs) if j.get("run") or j.get("task")), {})
                try:
                    got_ = (ask or _ask)(prompt(f), task=last.get("task"), key=last.get("run"), cwd=str(root))
                    body = clean(got_["text"])
                    if "## " not in body:
                        raise RuntimeError(f"no sections in the answer: {body[:120]!r}")
                except (RuntimeError, ValueError, KeyError) as e:
                    _update(store, root, error=str(e)[:300], error_at=_now())
                    return {"status": "error", "why": str(e)[:300]}
                taken = {j["id"] for j in jobs}
                with store.write():
                    now_pending = [j for j in ((row(store, root) or {}).get("pending") or []) if j["id"] not in taken]
                    _update(store, root, body=body, updated_at=_now(), run=last.get("run"), task=last.get("task"),
                            node=f["_node"], cost=got_.get("cost"), pending=now_pending, error=None, error_at=None)
                res = {"status": "refreshed", "body": body, "jobs": len(jobs)}
        # queued after the last look but before the lock went: take them too (else the worker
        # started for them found the lock held and left)
        r = row(store, root) or {}
        if not r.get("pending") or r.get("error_at"):
            return res


def _log(msg: str) -> None:
    try:
        with open(state_dir() / "projstate.log", "a") as fh:
            fh.write(f"{_now()} {msg}\n")
    except OSError:
        pass


def main(argv=None) -> int:
    from .store import Store
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print("usage: python -m magictodo.projstate ROOT", file=sys.stderr)
        return 2
    root = Path(args[0])
    res = refresh(Store(), root)
    _log(f"{root}: {res['status']} {res.get('why', '')}")
    return 0 if res["status"] in ("refreshed", "nothing", "busy", "held") else 1


if __name__ == "__main__":
    sys.exit(main())
