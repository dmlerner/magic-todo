"""Pebble tickets of Alex's code projects, shown in the app (MTD-sdk845). README "Pebble".

Read-only except for one thing: Alex answers an `Ask Alex:` ticket, which adds his answer as a
pb comment and sets the ticket open, so the project's next session picks it up. Nothing is
copied into the to-do database.

- **Projects** are the folders under the Drive `life/` tree that hold a `.pebble/` (found by a
  scan, depth SCAN_DEPTH, skipping _archive, node_modules, venv and the like), plus folders Alex
  added by hand (`extra` in `~/.config/magic-todo/pebble.json`), minus the ones he hid (`project:<key>`
  rows in ref_state, refs.py; the old settings route still takes a `hidden` folder list). The scan
  keeps finding new projects by itself.
- **Tickets** come from running `pb` in the project folder (pb finds the nearest .pebble above
  its cwd): `pb list --all --flat` for the statuses, then `pb list --status S --all --flat -v`
  for each live status that has tickets (`-v` on everything takes 18 s on the biggest project;
  per status it is a few). pb is slow (about a second per call, node), so:
  - a project is read again only when a file in its `.pebble/` changed (mtime + size);
  - reads happen in a background thread, several projects at once; a request never waits for
    one: it gets what is cached (`refreshing` says a read is going) and kicks a check when the
    cache is older than CHECK_S;
  - the cache is kept on disk (`~/.local/share/magic-todo/pebble-cache.json`), so a restart
    serves the last known tickets at once.
- **Ask Alex** = a `blocked` ticket whose title starts "Ask Alex" (the rule every project's
  CLAUDE.md uses), or "ZZ test Ask Alex" (a test one). `recommended` is pulled from its "Recommended default: ..." sentence.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import Body, Request
from fastapi.responses import JSONResponse, Response

from .model import TodoError
from .store import MAIN_ROOT, default_data_dir

SCAN_DEPTH = 6          # life/<area>/<project>/... ; the deepest project found is 4 down
SCAN_S = 600            # how often the folder scan runs again (new projects appear by themselves)
CHECK_S = 15            # a request older than this kicks a check of the .pebble files
PB_TIMEOUT = 90         # seconds for one pb call
WORKERS = 6             # projects read at once
LIVE = ("in_progress", "open", "blocked")
SKIP_DIRS = {"_archive", "node_modules", "venv", ".venv", "env", "__pycache__", "site-packages",
             "target", "dist", "build", ".git", ".sl", ".hg"}
ASK_RE = re.compile(r"^\s*(?:zz test\s+)?ask alex\b", re.I)   # "ZZ test ..." = a test ticket
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-[A-Za-z0-9]+$")
RECOMMENDED_RE = re.compile(r"\brecommend(?:ed|ation)\b[^:.\n]{0,40}:[\s*_]*(.+)", re.I)
DEFAULT_YES_NO_RE = re.compile(r"\bdefault:?\s+(yes|no)\b", re.I)
RECOMMENDED_MAX = 240
ANSWER_PREFIX = "Alex (in the to-do app): "
CACHE_VERSION = 2      # bump when ticket_view() changes, so a cache written by older code is dropped
WITHDRAWN = "Alex withdrew his answer in the to-do app; waiting on Alex again."


HOME_PROJECT = "personal/magic-todo"   # under life/: the app's own project, where reports default to
KINDS = ("bug", "task")                # a bug report, or an idea / wish (a task)
REPORT_PRIORITY = 1                    # Alex noticed it himself: ahead of the P2 backlog
TITLE_MAX = 90
# Context lines a report carries, in this order, with their labels (the app sends what it knows).
CONTEXT = (("page", "Page"), ("url", "URL"), ("task", "Task"), ("folder", "Folder"),
           ("ticket", "Ticket"), ("screenshot", "Screenshot"), ("build", "App build"), ("device", "Device"),
           ("via", "Filed from"))
# A screenshot of the page a report came from (MTD-dpj2xj): kept beside task attachments, in Drive.
SHOT_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
SHOT_MAX = 15 << 20
DATA_URL = re.compile(r"data:(image/[a-z]+);base64,(.*)", re.S)


class PebbleError(TodoError):
    pass


def share_key(rel: str) -> str:
    """`personal/magic-todo` -> `personal-magic-todo`, as share.project_key names a project's shares."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", rel.replace("/", "-"))


def report_text(text: str, context: dict, kind: str = "bug") -> tuple[str, str]:
    """A report Alex wrote -> (ticket title, description). Title: his first line, cut at a word
    near TITLE_MAX; description: all he wrote, then where he was when he wrote it."""
    first = text.strip().splitlines()[0].strip()
    title = first
    if len(title) > TITLE_MAX:
        cut = title[:TITLE_MAX].rsplit(" ", 1)[0] or title[:TITLE_MAX]
        title = cut.rstrip(" ,.;:") + "…"
    what = "Bug report" if kind == "bug" else "Idea"
    lines = [text.strip(), "", "---", f"{what} from Alex (to-do app's Report button, todo yhtg). Where he was:"]
    lines += [f"- {label}: {context[k]}" for k, label in CONTEXT if context.get(k)]
    lines += [f"- {k}: {v}" for k, v in context.items() if k not in dict(CONTEXT)]
    lines.append(f"- Filed: {now_iso()}")
    return title, "\n".join(lines)


def decode_shot(data_url: str) -> tuple[bytes, str]:
    """The app's screenshot (a `data:image/...;base64,` URL) -> (bytes, extension)."""
    m = DATA_URL.fullmatch((data_url or "").strip())
    if not m or m.group(1) not in SHOT_TYPES:
        raise PebbleError(f"screenshot must be a data: URL of one of {', '.join(SHOT_TYPES)}")
    if len(m.group(2)) > SHOT_MAX * 4 // 3 + 4:
        raise PebbleError("screenshot too big")
    try:
        data = base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError):
        raise PebbleError("screenshot is not valid base64") from None
    if not data:
        raise PebbleError("screenshot is empty")
    return data, SHOT_TYPES[m.group(1)]


def shots_dir() -> Path:
    """Where report screenshots go: data/attachments/reports/ (in Drive, served like attachments)."""
    return default_data_dir() / "attachments" / "reports"


def save_shot(folder: Path, data: bytes, ext: str, key: str) -> Path:
    """Write a report's screenshot as <folder>/<project key>-<UTC time>.<ext> (never over another)."""
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    path, n = folder / f"{share_key(key)}-{stamp}.{ext}", 1
    while path.exists():
        n += 1
        path = folder / f"{share_key(key)}-{stamp}-{n}.{ext}"
    tmp = path.with_name(f".{path.name}.part")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return path


def life_root() -> Path:
    """The Drive life/ folder (this repo is life/personal/magic-todo). MAGICTODO_LIFE overrides."""
    env = os.environ.get("MAGICTODO_LIFE")
    return Path(env) if env else MAIN_ROOT.parents[1]


def pb_bin() -> str:
    """pb's path. The server runs under systemd with a bare PATH, so look in nvm too."""
    env = os.environ.get("MAGICTODO_PB")
    if env:
        return env
    found = shutil.which("pb")
    if found:
        return found
    nvm = sorted((Path.home() / ".nvm/versions/node").glob("v*/bin/pb"))
    return str(nvm[-1]) if nvm else "pb"


def run_pb(cwd: Path, *args: str, timeout: float = PB_TIMEOUT) -> Any:
    """Run pb in `cwd` and return its JSON. pb is a node script: its folder (where node is)
    goes first on PATH."""
    exe = pb_bin()
    path = f"{Path(exe).parent}:{os.environ.get('PATH') or '/usr/local/bin:/usr/bin:/bin'}"
    try:
        p = subprocess.run([exe, *args], cwd=cwd, env={**os.environ, "PATH": path},
                           capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise PebbleError(f"pb not found ({exe})") from None
    except subprocess.TimeoutExpired:
        raise PebbleError(f"pb {args[0]} took longer than {timeout:.0f} s") from None
    out = p.stdout.strip()
    try:
        data = json.loads(out) if out else None
    except json.JSONDecodeError:
        data = None
    if p.returncode != 0 or (isinstance(data, dict) and data.get("error")):
        msg = data.get("error") if isinstance(data, dict) else (p.stderr.strip() or out or f"exit {p.returncode}")
        raise PebbleError(f"pb {args[0]}: {msg}")
    return data


# --- finding projects ------------------------------------------------------------------------

def discover(root: Path, depth: int = SCAN_DEPTH) -> list[str]:
    """Folders under `root` (to `depth` levels) that hold a .pebble/ directory. `root` itself is
    never a project: pb auto-creates an empty tracker in whatever folder it is run from when it
    finds none (that is how a stray `LIFE` stub appeared in life/ on 2026-11-10), so one at
    the top is always such a stub."""
    found: list[str] = []
    stack = [(root, 0)]
    while stack:
        d, level = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            if e.name == ".pebble":
                if d != root:
                    found.append(str(d))
            elif not e.name.startswith((".", "_archive")) and e.name not in SKIP_DIRS and level < depth:
                stack.append((Path(e.path), level + 1))
    return sorted(found)


def signature(path: str) -> list | None:
    """What changes when pb writes: name, mtime and size of each file in .pebble/."""
    try:
        return sorted([e.name, e.stat().st_mtime_ns, e.stat().st_size]
                      for e in os.scandir(Path(path) / ".pebble") if e.is_file())
    except OSError:
        return None


# --- tickets ---------------------------------------------------------------------------------

def recommended(desc: str) -> str | None:
    """The answer the ticket recommends, from its "Recommended default: ...", "Recommendation: ..."
    or "Default YES" wording: the first sentence after it, kept only when short enough to be a
    one-tap answer."""
    desc = desc or ""
    m = RECOMMENDED_RE.search(desc)
    if not m:
        y = DEFAULT_YES_NO_RE.search(desc)
        return y.group(1).lower() if y else None
    text = m.group(1).strip()
    text = re.split(r"\s+(?:Options?|Alternatives?|Other options?)\s*:", text, maxsplit=1, flags=re.I)[0]
    text = re.split(r"(?<=[.?!])\s+(?=[A-Z(\d])", text, maxsplit=1)[0]
    depth = 0   # "(recommended: yes, as a service)? (2) ...": stop at the bracket it was inside
    for i, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if depth < 0:
            text = text[:i]
            break
    text = text.strip(" *_?")
    if not text or len(text) > RECOMMENDED_MAX:
        return None
    return text


def ticket_view(t: dict, live_ids: set[str]) -> dict:
    title = t.get("title") or ""
    status = t.get("status") or "open"
    ask = status == "blocked" and bool(ASK_RE.match(title))
    desc = t.get("description") or ""
    return {
        "id": t["id"], "title": title, "status": status, "priority": t.get("priority"),
        "type": t.get("type") or "task", "description": desc,
        "comments": [{"text": c.get("text", ""), "time": c.get("timestamp")} for c in t.get("comments") or []],
        "created": t.get("createdAt"), "updated": t.get("updatedAt"),
        "status_changed": t.get("statusChangedAt"), "parent": t.get("parent"),
        # Only the blockers still open matter ("after MTD-x").
        "blocked_by": [b for b in t.get("blockedBy") or [] if b in live_ids],
        "ask": ask, "recommended": recommended(desc) if ask else None,
    }


def read_project(path: str) -> list[dict]:
    """The project's open, in-progress and blocked tickets, through pb."""
    cwd = Path(path)
    if not (cwd / ".pebble").is_dir():
        raise PebbleError(f"no .pebble in {path}")
    every = run_pb(cwd, "list", "--all", "--flat") or []
    statuses = {t.get("status") for t in every}
    live: list[dict] = []
    for st in LIVE:
        if st in statuses:
            live += run_pb(cwd, "list", "--status", st, "--all", "--flat", "-v") or []
    ids = {t["id"] for t in live}
    return [ticket_view(t, ids) for t in live]


def counts(tickets: list[dict]) -> dict:
    c = {s: 0 for s in LIVE}
    for t in tickets:
        c[t["status"]] = c.get(t["status"], 0) + 1
    c["asks"] = sum(t["ask"] for t in tickets)
    return c


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


# --- the project's event log, read directly (no pb call) -----------------------------------

def parse_time(s) -> dt.datetime | None:
    """A Pebble or run time ("...Z", an offset, or naive local) as an aware datetime."""
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone()


def log_events(project: str | Path) -> list[dict]:
    """Every line of `<project>/.pebble/issues.jsonl` (an append-only log: create, update,
    comment, close, ...) as {id, type, time (aware), data}, in file order. A line in the
    snapshot form ({id, title, createdAt}) counts as a create."""
    out = []
    try:
        lines = (Path(project) / ".pebble/issues.jsonl").read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        if e.get("issueId"):
            t = parse_time(e.get("timestamp"))
            if t:
                out.append({"id": e["issueId"], "type": e.get("type") or "", "time": t, "data": e.get("data") or {}})
        elif e.get("id"):
            t = parse_time(e.get("createdAt"))
            if t:
                out.append({"id": e["id"], "type": "create", "time": t, "data": {"title": e.get("title") or ""}})
    return out


def touched(project: str | Path, since: dt.datetime, until: dt.datetime | None = None) -> dict:
    """Tickets of the project written between `since` and `until` (now): {"created": [ids
    created], "touched": [ids with any event], "asks": [touched ids whose title is an Ask
    Alex], "titles": {id: title}}. The runner records these on a job's run (Jobs 2c)."""
    until = until or dt.datetime.now().astimezone()
    titles: dict[str, str] = {}
    created, hit = [], []
    for e in log_events(project):
        if e["type"] in ("create", "update") and e["data"].get("title"):
            titles[e["id"]] = e["data"]["title"]
        if since <= e["time"] <= until:
            if e["type"] == "create" and e["id"] not in created:
                created.append(e["id"])
            if e["id"] not in hit:
                hit.append(e["id"])
    return {"created": created, "touched": hit, "asks": [i for i in hit if ASK_RE.match(titles.get(i, ""))],
            "titles": {i: titles.get(i, "") for i in hit}}


def project_root(folder: str | Path) -> Path | None:
    """The Pebble project a folder belongs to: the nearest folder at or above it holding a
    `.pebble/` (as pb finds it)."""
    p = Path(folder).resolve()
    for d in (p, *p.parents):
        if (d / ".pebble").is_dir():
            return d
    return None


def cached_tickets(folder: str | Path, state_dir: Path | None = None) -> list[dict] | None:
    """The live tickets of the Pebble project `folder` is in, as the app's index last read them
    (its on-disk cache; no pb call), or None when the folder is in no project or the index has not
    read it. For the dispatcher, which has no Pebble instance (coordinator.ready_titles)."""
    root = project_root(folder)
    if root is None:
        return None
    if state_dir is None:
        from .nl import state_dir as default_state
        state_dir = default_state()
    try:
        c = json.loads((Path(state_dir) / "pebble-cache.json").read_text())
    except (OSError, ValueError):
        return None
    if c.get("version") != CACHE_VERSION:
        return None
    for path, have in (c.get("projects") or {}).items():
        if Path(path).resolve() == root:
            return (have or {}).get("tickets")
    return None


def answered(project: str | Path) -> list[dict]:
    """Ask Alex tickets Alex answered that no session has picked up yet (the Pebble view's
    "answered, not picked up"): title an Ask Alex, status open, last comment his answer
    (ANSWER_PREFIX). Read from the event log, no pb call. [{id, title, answer, time (aware),
    description}], oldest answer first (Jobs 3b: an answer starts the project's job)."""
    t: dict[str, dict] = {}
    for e in log_events(project):
        x = t.setdefault(e["id"], {"id": e["id"], "title": "", "status": "open", "last": None, "description": ""})
        d = e["data"]
        if e["type"] in ("create", "update"):
            x["title"] = d.get("title") or x["title"]
            x["description"] = d.get("description") or x["description"]
            x["status"] = d.get("status") or x["status"]
        elif e["type"] == "close":
            x["status"] = "closed"
        elif e["type"] == "reopen":
            x["status"] = "open"
        elif e["type"] == "delete":
            x["status"] = "deleted"
        elif e["type"] == "comment":
            x["last"] = (d.get("text") or "", e["time"])
    out = [{"id": x["id"], "title": x["title"], "answer": x["last"][0][len(ANSWER_PREFIX):].strip(),
            "time": x["last"][1], "description": x["description"]}
           for x in t.values()
           if x["status"] == "open" and ASK_RE.match(x["title"]) and x["last"] and x["last"][0].startswith(ANSWER_PREFIX)]
    return sorted(out, key=lambda a: a["time"])


def project_keys(paths: list[str]) -> dict[str, str]:
    """Project folder -> its short key: the folder's name, parent-name when two of `paths` share one."""
    names: dict[str, int] = {}
    for p in paths:
        names[Path(p).name] = names.get(Path(p).name, 0) + 1
    return {p: Path(p).name if names[Path(p).name] == 1 else f"{Path(p).parent.name}-{Path(p).name}" for p in paths}


# --- the index: projects, cached tickets, background refresh ---------------------------------

class Pebble:
    """One per server. Thread-safe; reads happen on a background thread."""

    def __init__(self, cfg_dir: Path, state_dir: Path, root: Path | None = None, shots: Path | None = None,
                 store=None):
        self.store = store                      # for hidden projects (ref_state); None: Store() when first needed
        self.root = Path(root or life_root())
        self.shots = Path(shots) if shots else None   # report screenshots; None: shots_dir()
        self.cfg_path = Path(cfg_dir) / "pebble.json"
        self.cache_path = Path(state_dir) / "pebble-cache.json"
        self.lock = threading.RLock()           # the fields below
        self.busy = threading.Lock()            # one refresh at a time
        self.found: list[str] = []
        self.scanned_at: str | None = None
        self.scanned_mono = 0.0
        self.checked_at: str | None = None
        self.checked_mono = 0.0
        self.projects: dict[str, dict] = {}     # path -> {sig, tickets, error, read_at}
        self.thread: threading.Thread | None = None
        self.writer = ThreadPoolExecutor(1, thread_name_prefix="pebble-write")   # pb writes, in order
        self.pending: dict[str, int] = {}       # path -> writes not yet in pb
        self.write_errors: dict[str, dict] = {}  # path -> the last write that failed
        self._load_cache()

    # settings ---------------------------------------------------------------------------------
    # pebble.json holds `extra` (folders added by hand). Hidden projects are `project:<key>` rows in
    # ref_state (refs.py, docs/design-panes.md F3), so `todo hide project:<key>`, the app's Hide and the
    # old settings route all say the same thing. A `hidden` folder list left in pebble.json by an older
    # version is moved there on first use (migrate_hidden).

    def _store(self):
        if self.store is None:
            from .store import Store
            self.store = Store()
        return self.store

    def _file(self) -> dict:
        try:
            s = json.loads(self.cfg_path.read_text())
        except (OSError, ValueError):
            s = {}
        return s if isinstance(s, dict) else {}

    def _write_file(self, s: dict) -> None:
        self.cfg_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cfg_path.with_suffix(f".{os.getpid()}.tmp")   # the server and `todo` both write it
        tmp.write_text(json.dumps(s, indent=1) + "\n")
        os.replace(tmp, self.cfg_path)

    def _every(self, extra: list[str] | None = None) -> list[str]:
        """Every project folder, scanned + added by hand, sorted."""
        if extra is None:
            extra = [str(x) for x in self._file().get("extra") or []]
        with self.lock:
            return sorted(set(self.found) | set(extra))

    def migrate_hidden(self) -> list[str]:
        """Move the `hidden` folder list an older pebble.json has into ref_state as `project:<key>` rows (keys as
        the view gives them), then drop it from the file. Returns the keys it hid; [] when there was none."""
        s = self._file()
        if "hidden" not in s:
            return []
        from . import refs
        old = [str(x) for x in s.get("hidden") or [] if str(x).strip()]
        keys = project_keys(sorted(set(self._every([str(x) for x in s.get("extra") or []])) | set(old)))
        done = []
        for p in old:
            refs.set_state(self._store(), refs.fmt("project", keys[p]), hidden=True)
            done.append(keys[p])
        s.pop("hidden")
        self._write_file(s)
        return done

    def hidden_keys(self) -> set[str]:
        """Keys of the hidden projects (`project:<key>` rows, every device)."""
        from . import refs
        self.migrate_hidden()
        return refs.hidden_ids(self._store(), "project")

    def settings(self) -> dict:
        """{"extra": [folders added by hand], "hidden": [folders of the hidden projects]}: the old shape, which
        the app's Projects settings still reads."""
        extra = [str(x) for x in self._file().get("extra") or []]
        hidden = self.hidden_keys()
        every = self._every(extra)
        keys = project_keys(every)
        return {"extra": extra, "hidden": [p for p in every if keys[p] in hidden]}

    def save_settings(self, body: dict) -> dict:
        """{"extra": [folders added by hand], "hidden": [folders not shown]}; either may be left
        out. A folder is absolute or relative to life/, and an extra one must hold a .pebble/.
        `hidden` is the whole list, as old clients send it: it becomes `project:<key>` rows in
        ref_state (shown projects not in it are unhidden)."""
        from . import refs
        self.migrate_hidden()
        given = {}
        for key in ("extra", "hidden"):
            if key not in body:
                continue
            v = body[key]
            if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
                raise PebbleError(f"{key} must be a list of folders")
            paths = []
            for x in v:
                p = Path(os.path.expanduser(x.strip()))
                p = p if p.is_absolute() else self.root / p
                p = Path(os.path.normpath(p))
                if key == "extra" and not (p / ".pebble").is_dir():
                    raise PebbleError(f"no .pebble folder in {p}")
                if str(p) not in paths:
                    paths.append(str(p))
            given[key] = paths
        if "extra" in given:
            s = self._file()
            s["extra"] = given["extra"]
            self._write_file(s)
        if "hidden" in given:
            every = self._every()
            keys = project_keys(sorted(set(every) | set(given["hidden"])))
            want = {keys[p] for p in given["hidden"]}
            shown = {keys[p] for p in every}
            have = self.hidden_keys()
            for k in sorted(want - have):
                refs.set_state(self._store(), refs.fmt("project", k), hidden=True)
            for k in sorted((have & shown) - want):
                refs.set_state(self._store(), refs.fmt("project", k), hidden=False)
        self.kick(force=True)
        return self.settings()

    def paths(self) -> list[tuple[str, bool]]:
        """Every project folder with whether it is hidden: scanned + added, sorted."""
        every = self._every()
        keys = project_keys(every)
        hidden = self.hidden_keys()
        return [(p, keys[p] in hidden) for p in every]

    # refreshing -------------------------------------------------------------------------------

    def kick(self, force: bool = False) -> None:
        """Start a background refresh if none is going (and the last check is old, or `force`, or a shown
        project has never been read: one just unhidden with `todo unhide project:<key>`)."""
        unread = not force and self.checked_mono and any(
            not hidden and p not in self.projects and not self.pending.get(p) for p, hidden in self.paths())
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            if not force and not unread and self.checked_mono and time.monotonic() - self.checked_mono < CHECK_S:
                return
            self.thread = threading.Thread(target=self.refresh, kwargs={"rescan": force},
                                           name="pebble-refresh", daemon=True)
            self.thread.start()

    def refreshing(self) -> bool:
        with self.lock:
            return bool(self.thread and self.thread.is_alive())

    def wait(self, timeout: float = 60) -> None:
        """For tests and the CLI: wait for the background refresh to finish."""
        t = self.thread
        if t:
            t.join(timeout)

    def refresh(self, rescan: bool = False) -> None:
        """Scan for projects when due, then read every shown project whose .pebble changed."""
        with self.busy:
            if rescan or not self.scanned_mono or time.monotonic() - self.scanned_mono > SCAN_S:
                found = discover(self.root)
                with self.lock:
                    self.found, self.scanned_at, self.scanned_mono = found, now_iso(), time.monotonic()
            todo = []
            for path, hidden in self.paths():
                if hidden:
                    continue
                sig = signature(path)
                with self.lock:
                    have = self.projects.get(path)
                if self.pending.get(path):
                    continue   # a write is on its way: reading now would undo what the app shows
                if not have or have.get("sig") != sig or have.get("error"):
                    todo.append((path, sig))
            if todo:
                with ThreadPoolExecutor(min(WORKERS, len(todo))) as ex:
                    list(ex.map(lambda ps: self._read(*ps), todo))
                self._save_cache()
            with self.lock:
                self.checked_at, self.checked_mono = now_iso(), time.monotonic()

    def _read(self, path: str, sig: list | None) -> None:
        try:
            tickets, error = read_project(path), None
        except Exception as e:   # one broken project must not hide the others
            tickets, error = None, str(e)
        with self.lock:
            old = self.projects.get(path) or {}
            self.projects[path] = {"sig": sig if error is None else None,
                                   "tickets": tickets if tickets is not None else old.get("tickets", []),
                                   "error": error, "read_at": now_iso()}

    def _load_cache(self) -> None:
        try:
            c = json.loads(self.cache_path.read_text())
        except (OSError, ValueError):
            return
        if c.get("root") != str(self.root) or c.get("version") != CACHE_VERSION:
            return
        self.found = c.get("found") or []
        self.scanned_at = c.get("scanned_at")
        self.projects = c.get("projects") or {}

    def _save_cache(self) -> None:
        keep = {p for p, _ in self.paths()}
        with self.lock:
            self.projects = {p: v for p, v in self.projects.items() if p in keep}
            data = {"version": CACHE_VERSION, "root": str(self.root), "found": self.found, "scanned_at": self.scanned_at,
                    "projects": self.projects}
            text = json.dumps(data)
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(f".{os.getpid()}.tmp")   # the server and `todo ticket` both write it
            tmp.write_text(text)
            os.replace(tmp, self.cache_path)
        except OSError:
            pass

    # what the app sees ------------------------------------------------------------------------

    def keys(self) -> dict[str, str]:
        """Project folder -> its short key (the folder's name; parent-name when two share one)."""
        return project_keys(self._every())

    def rel(self, path: str) -> str:
        try:
            return str(Path(path).relative_to(self.root))
        except ValueError:
            return path

    def view(self, kick: bool = True) -> dict:
        """GET /api/pebble. Never waits for pb: cached tickets, and a refresh kicked if stale."""
        if kick:
            self.kick()
        s = self.settings()
        extra = set(s["extra"])
        keys = self.keys()
        projects = []
        with self.lock:
            found = set(self.found)
            for path, hidden in self.paths():
                have = self.projects.get(path)
                tickets = [] if hidden or not have else have["tickets"]
                projects.append({
                    "key": keys[path], "name": Path(path).name, "path": path, "rel": self.rel(path),
                    "hidden": hidden, "found": path in found, "extra": path in extra,
                    "error": None if hidden or not have else have.get("error"),
                    "write_error": self.write_errors.get(path),
                    "read_at": have.get("read_at") if have else None,
                    "loaded": hidden or have is not None,
                    "counts": counts(tickets), "tickets": tickets,
                })
            # Nothing to show yet for some project, and a refresh will bring it.
            loading = not self.scanned_at or (any(not p["loaded"] for p in projects)
                                               and (self.refreshing() or not self.checked_at))
            out = {"root": str(self.root), "scanned_at": self.scanned_at, "checked_at": self.checked_at,
                   "refreshing": self.refreshing(), "loading": loading, "settings": s, "projects": projects}
        from .billing import scratch_projects   # lazy: keeps metrics.db out of importing this module
        out["billed"] = scratch_projects()   # scratch folder id -> billed project (the Chats rows, todo bj8h)
        return out

    def version(self, view: dict) -> str:
        """ETag of a view: changes whenever anything shown changes."""
        body = json.dumps([view["settings"], view["projects"], view["loading"], view["refreshing"], view.get("billed")],
                          sort_keys=True)
        return hashlib.sha1(body.encode()).hexdigest()[:16]

    # filing (bug reports, todo yhtg) ----------------------------------------------------------

    def project_for(self, folder: str | Path | None) -> str | None:
        """The project folder a working folder belongs to: the deepest project at or above it. A
        parallel job's share (shares/<personal-magic-todo>/<task>/...) counts as its main copy."""
        if not folder:
            return None
        f = Path(os.path.expanduser(str(folder)))
        every = [p for p, _ in self.paths()]
        try:
            from .share import shares_root
            first = f.relative_to(shares_root()).parts[0]
        except (ValueError, IndexError):
            first = None
        if first:
            for p in every:
                if share_key(self.rel(p)) == first:
                    return p
        best = None
        for p in every:
            if f == Path(p) or Path(p) in f.parents:
                if best is None or len(p) > len(best):
                    best = p
        return best

    def home(self) -> str | None:
        """magic-todo's own project folder: where a report about the app itself goes."""
        want = str(self.root / HOME_PROJECT)
        return want if want in {p for p, _ in self.paths()} else None

    def file(self, project: str | None, text: str, *, folder: str | None = None, context: dict | None = None,
             kind: str = "bug", priority: int = REPORT_PRIORITY, screenshot: tuple[bytes, str] | None = None) -> dict:
        """File a new ticket from a report Alex wrote (POST /api/pebble/report, `todo ticket file`).
        Project: the key given, else the project `folder` (or context["folder"]) is in, else
        magic-todo itself. `screenshot` (bytes, extension), the page it came from, is saved under
        data/attachments/reports/ and its path goes in the description. Waits for pb (about a
        second) so the caller gets the new id."""
        text = (text or "").strip()
        if not text:
            raise PebbleError("send text")
        if kind not in KINDS:
            raise PebbleError(f"bad kind {kind!r} (one of {', '.join(KINDS)})")
        if not isinstance(priority, int) or isinstance(priority, bool) or not 0 <= priority <= 4:
            raise PebbleError(f"bad priority {priority!r} (0 to 4)")
        context = {k: str(v) for k, v in (context or {}).items() if v not in (None, "")}
        keys = self.keys()
        if project:
            path = next((p for p, k in keys.items() if k.lower() == project.lower()), None)
            if not path:
                raise LookupError(f"no project {project!r}")
        else:
            path = self.project_for(folder or context.get("folder")) or self.home()
            if not path:
                raise LookupError("no project to file it in: name one")
        shot = None
        if screenshot:
            shot = save_shot(self.shots or shots_dir(), *screenshot, keys[path])
            context["screenshot"] = str(shot)
        title, desc = report_text(text, context, kind)
        try:
            out = run_pb(Path(path), "create", "--type", kind, "--priority", str(priority),
                         f"--description={desc}", "--", title)   # = form: a desc starting "-" is not a flag
            tid = (out or {}).get("id")
            if not tid:
                raise PebbleError(f"pb create gave no id ({out!r})")
        except BaseException:
            if shot:
                shot.unlink(missing_ok=True)   # no ticket points at it: the app keeps the draft and retries
            raise
        with self.lock:
            have = self.projects.get(path)
            if have:
                have["sig"] = None   # read it again: the new ticket shows in the app's Pebble view
            self.checked_mono = 0.0   # so the kick below reads it now, without a folder rescan
        self.kick(force=False)
        return {"project": keys[path], "path": self.rel(path), "id": tid, "title": title,
                "type": kind, "priority": priority, "screenshot": str(shot) if shot else None}

    # answering --------------------------------------------------------------------------------

    def find(self, key: str, tid: str) -> tuple[str, dict]:
        if not ID_RE.match(tid or ""):
            raise PebbleError(f"bad ticket id {tid!r}")
        for path, k in self.keys().items():
            if k == key:
                break
        else:
            raise LookupError(f"no project {key!r}")
        with self.lock:
            have = self.projects.get(path) or {}
            t = next((x for x in have.get("tickets") or [] if x["id"] == tid), None)
        if not t:
            raise LookupError(f"{tid} is not an open ticket of {key}")
        return path, t

    def _write(self, path: str, tid: str, comment: str, status: str) -> dict:
        """Show the change in the cache at once and return that ticket; the two pb calls (comment,
        then status) run on a background thread, in order. If one fails the ticket goes back to what
        it was and the project's `write_error` says so (shown in GET /api/pebble until the next
        write there succeeds). `wait_writes()` joins them (tests)."""
        with self.lock:
            have = self.projects.setdefault(path, {"sig": None, "tickets": [], "error": None, "read_at": None})
            old = next((x for x in have["tickets"] if x["id"] == tid), None)
            if old is None:
                raise LookupError(f"{tid} is not an open ticket here")
            ask = status == "blocked" and bool(ASK_RE.match(old["title"]))
            t = {**old, "status": status, "ask": ask, "recommended": recommended(old["description"]) if ask else None,
                 "comments": [*old["comments"], {"text": comment, "time": now_iso()}],
                 "updated": now_iso(), "status_changed": now_iso()}
            have["tickets"] = [t if x["id"] == tid else x for x in have["tickets"]]
            self.pending[path] = self.pending.get(path, 0) + 1
        self._save_cache()
        self.writer.submit(self._push, path, tid, comment, status, old)
        return t

    def _push(self, path: str, tid: str, comment: str, status: str, old: dict) -> None:
        cwd = Path(path)
        error = None
        try:
            run_pb(cwd, "comments", "add", "--", tid, comment)
            run_pb(cwd, "update", tid, "--status", status)
        except Exception as e:
            error = f"{tid}: {status} not written ({e})"
        with self.lock:
            have = self.projects.get(path)
            self.pending[path] -= 1
            if error and have:
                have["tickets"] = [old if x["id"] == tid else x for x in have["tickets"]]
            if error:
                self.write_errors[path] = {"text": error, "time": now_iso()}
            elif not self.pending[path]:
                self.write_errors.pop(path, None)
            if have and not self.pending[path]:
                have["sig"] = None   # re-read once to pick up pb's own timestamps
        self._save_cache()
        if not self.pending.get(path):
            self.kick(force=False)

    def wait_writes(self) -> None:
        self.writer.submit(lambda: None).result()

    def settle(self, path: str) -> None:
        """Wait for the background writes, then raise PebbleError if one of this project's failed (the CLI: a
        script expects the write done when the command returns)."""
        self.wait_writes()
        err = self.write_errors.get(path)
        if err:
            raise PebbleError(err["text"])

    def answer(self, key: str, tid: str, text: str, wait: bool = False) -> dict:
        """Add Alex's answer as a comment and set the ticket open (POST .../answer)."""
        text = (text or "").strip()
        if not text:
            raise PebbleError("send text")
        path, t = self.find(key, tid)
        if t["status"] != "blocked":
            raise ValueError(f"{tid} is {t['status'].replace('_', ' ')}, not waiting on you")
        t = self._write(path, tid, ANSWER_PREFIX + text, "open")
        if wait:
            self.settle(path)
        return t

    def unanswer(self, key: str, tid: str, wait: bool = False) -> dict:
        """Undo an answer that no session has picked up yet: a comment saying so, and blocked again."""
        path, t = self.find(key, tid)
        last = t["comments"][-1]["text"] if t["comments"] else ""
        if t["status"] != "open" or not last.startswith(ANSWER_PREFIX):
            raise ValueError(f"{tid} has no answer from you that a session hasn't picked up")
        t = self._write(path, tid, WITHDRAWN, "blocked")
        if wait:
            self.settle(path)
        return t


# --- routes ----------------------------------------------------------------------------------

def folder_keys(cfg_dir: Path | None = None, state_dir: Path | None = None) -> dict[str, str]:
    """Every project folder -> its key, from the index's cache and settings (no pb call): the lists a
    Claude folder files its tasks under (query.project_of, UI 20). Empty when nothing can be read."""
    try:
        if cfg_dir is None:
            from .route import config_dir as cfg_dir_of
            cfg_dir = cfg_dir_of()
        if state_dir is None:
            from .nl import state_dir as state_dir_of
            state_dir = state_dir_of()
        return Pebble(cfg_dir, state_dir).keys()
    except Exception:   # a missing or broken cache: folders fall back to their own names
        return {}


def register(app, cfg_dir: Path, state_dir: Path, shots: Path | None = None, store=None) -> Pebble:
    from .server import ApiError   # here, not at the top: server imports this module

    pebble = Pebble(cfg_dir, state_dir, shots=shots, store=store)
    app.state.pebble = pebble

    pebble.kick(force=True)   # warm: the scan and any project changed since the cached read

    def send(view: dict, request: Request | None = None, status: int = 200):
        v = pebble.version(view)
        if request is not None and request.headers.get("if-none-match", "").strip('"') == v:
            return Response(status_code=304, headers={"ETag": f'"{v}"'})
        return JSONResponse(view, status_code=status, headers={"ETag": f'"{v}"'})

    def call(f, *a):
        try:
            return f(*a)
        except LookupError as e:
            raise ApiError(404, str(e).strip("'\"")) from None
        except ValueError as e:
            raise ApiError(409, str(e)) from None
        except PebbleError as e:
            raise ApiError(400 if str(e).startswith(("bad ", "send ", "screenshot ", "no .pebble", "extra ", "hidden ")) else 502,
                           str(e)) from None

    @app.get("/api/pebble")
    def get_pebble(request: Request):
        """Every project's open, in-progress and blocked tickets (cached; see pebble.py)."""
        return send(pebble.view(), request)

    @app.post("/api/pebble/refresh")
    def refresh_pebble():
        """Scan for projects again and re-read changed ones, in the background."""
        pebble.kick(force=True)
        return send(pebble.view(kick=False))

    @app.put("/api/pebble/settings")
    def put_pebble_settings(body: Any = Body(None)):
        """{"extra": [...], "hidden": [...]} (folders, absolute or relative to life/)."""
        if not isinstance(body, dict):
            raise ApiError(400, "the body must be a JSON object")
        call(pebble.save_settings, body)
        return send(pebble.view(kick=False))

    @app.post("/api/pebble/report")
    def report(body: Any = Body(None)):
        """Body {"text", "project"?, "folder"?, "kind"? ("bug"|"task"), "priority"? (0-4), "context"? {page,
        url, task, ...}, "screenshot"? (a data:image/png|jpeg|webp;base64 URL of the page)}: a new ticket in
        that project (default: the one `folder` is in, else magic-todo)."""
        if not isinstance(body, dict):
            raise ApiError(400, "the body must be a JSON object")
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError(400, "send text")
        ctx = body.get("context") or {}
        if not isinstance(ctx, dict):
            raise ApiError(400, "context must be an object")
        shot = body.get("screenshot")
        if shot is not None and not isinstance(shot, str):
            raise ApiError(400, "screenshot must be a data: URL")
        made = call(lambda: pebble.file(body.get("project") or None, text, folder=body.get("folder") or None,
                                        context=ctx, kind=body.get("kind") or "bug",
                                        priority=body.get("priority", REPORT_PRIORITY),
                                        screenshot=decode_shot(shot) if shot else None))
        return {"ticket": made}

    @app.post("/api/pebble/{project}/{tid}/answer")
    def answer(project: str, tid: str, body: Any = Body(None)):
        """Body {"text": "..."}: a pb comment with Alex's answer, and the ticket set open."""
        text = body.get("text") if isinstance(body, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise ApiError(400, "send text")
        return {"project": project, "ticket": call(pebble.answer, project, tid, text)}

    @app.post("/api/pebble/{project}/{tid}/unanswer")
    def unanswer(project: str, tid: str):
        """Undo an answer (while the ticket is still open): a comment, and blocked again."""
        return {"project": project, "ticket": call(pebble.unanswer, project, tid)}

    return pebble
