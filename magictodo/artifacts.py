"""Artifacts: the few things a Claude run produced that matter (MTD-xgwht3).

A session reports a deliverable with a line in its final message:

    ARTIFACT: <path or https URL> — <one-line label>

The runner stores it (table `artifacts`, filed under the same task id as the steps: a task id, or
`job:NAME`) and the app lists it on the task and the job, tappable. Only what the session names is
listed; the scratch files its calls touched are not (those stay in the run's "all files" list).

What counts as important (docs/claude-automations-design.md, "Artifacts"): something Alex would
open or send on later: a design doc, a report, a PDF, the final images, a spreadsheet he asked
for, a page that now exists. Not: screenshots taken to check work, logs, drafts, build output,
temp files, or source files of the project (those are in the repo).

Serving is by id only. A file is recorded only if, once symlinks are resolved, it is a regular
file under the `life/` Drive folder, and it is checked again when it is served, so no request can
name a path. A URL must be http(s); it is opened as a link, never fetched by the server.
"""

from __future__ import annotations

import mimetypes
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import drive
from .model import NotFound, descendants
from .store import MAIN_ROOT, Store, default_data_dir

LINE_RE = re.compile(r"^\W{0,4}ARTIFACT:\s*(.*?)\s*$", re.I)
SEP_RE = re.compile(r"\s+[—–-]+\s+|\s*[—–]+\s*|:\s+")   # between target and label
MAX_PER_RUN = 20
ALSO_SERVED: set[Path] = set()   # attachments folders outside life/ (attachments.root registers them)


def also_served() -> list[Path]:
    """Attachments folders outside life/ whose files may be served too: those registered, and the
    default store's (MAGICTODO_DATA: a test or temp server; the live one is under life/)."""
    return [*ALSO_SERVED, (default_data_dir() / "attachments").resolve()]


def life_root() -> Path:
    """The folder files may be served from: life/ in Drive (env MAGICTODO_LIFE_ROOT for tests)."""
    env = os.environ.get("MAGICTODO_LIFE_ROOT")
    return Path(env).resolve() if env else MAIN_ROOT.parents[1].resolve()


def split_line(rest: str) -> tuple[str, str]:
    """(target, label) of what follows `ARTIFACT:`. A target with spaces goes in backticks or quotes."""
    rest = rest.strip().strip("*_").strip()
    if rest[:1] in "`'\"" and rest[:1]:
        q = rest[0]
        end = rest.find(q, 1)
        if end > 0:
            return rest[1:end], rest[end + 1:].strip(" \t-—–:*_`")
    m = SEP_RE.search(rest)
    if m:
        return rest[:m.start()].strip("`*_ "), rest[m.end():].strip(" *_`")
    parts = rest.split(None, 1)
    return (parts[0].strip("`*_"), parts[1].strip(" *_`") if len(parts) > 1 else "") if parts else ("", "")


def parse(text: str) -> tuple[str, list[tuple[str, str]]]:
    """(text without ARTIFACT lines, [(target, label)])."""
    keep, found = [], []
    for ln in (text or "").splitlines():
        m = LINE_RE.match(ln.strip())
        if m:
            target, label = split_line(m.group(1))
            if target:
                found.append((target, label))
        else:
            keep.append(ln)
    return "\n".join(keep), found


def check_file(target: str, cwd: str | Path | None = None) -> Path:
    """The resolved path of a servable file; raises ValueError saying why not."""
    p = Path(os.path.expanduser(target))
    if not p.is_absolute():
        p = Path(cwd or ".") / p
    try:
        p = p.resolve(strict=True)
    except OSError:
        raise ValueError("no such file") from None
    root = life_root()
    if root != p and root not in p.parents:
        # an attachments folder (attachments.py) of a store outside life/: tests, temp servers
        root = next((r for r in also_served() if r in p.parents), root)
        if root not in p.parents:
            raise ValueError(f"outside {life_root()}")
    if not p.is_file():
        raise ValueError("not a regular file")
    if any(part.startswith(".") for part in p.relative_to(root).parts):
        raise ValueError("hidden file or folder")
    return p


def check(target: str, cwd: str | Path | None = None) -> tuple[str, str]:
    """(kind, normalised target) or ValueError."""
    if re.match(r"https?://\S+$", target, re.I):
        return "url", target
    if "://" in target:
        raise ValueError("only http(s) URLs")
    return "file", str(check_file(target, cwd))


def record(store: Store, task: str, run: str, text: str, cwd: str | Path | None = None) -> list[dict]:
    """Store the ARTIFACT lines of a final message; a rejected one becomes an error step (the
    session sees it in the run's activity, Alex sees why a file is missing). Returns the stored rows."""
    stored = []
    for target, label in parse(text)[1][:MAX_PER_RUN]:
        try:
            kind, tgt = check(target, cwd)
        except ValueError as e:
            store.add_step(task, run, "error", f"Artifact not listed: {target}: {e}", {"artifact": target})
            continue
        stored.append(store.add_artifact(task, run, kind, tgt, label or Path(tgt).name))
    return stored


AUDIO = {".weba": "audio/webm", ".opus": "audio/ogg", ".m4a": "audio/mp4", ".oga": "audio/ogg"}


def mime(target: str) -> str:
    low = target.lower()
    if low.endswith((".md", ".markdown", ".yaml", ".yml")):
        return "text/plain; charset=utf-8"   # shown, not downloaded
    if low.endswith(".webm") and Path(low).name.startswith("recording"):
        return "audio/webm"   # the app's voice recordings (attachments.py)
    return AUDIO.get(Path(low).suffix) or mimetypes.guess_type(target)[0] or "application/octet-stream"


def rel_path(p: Path) -> str:
    """p relative to life/ (or to the attachments folder outside life/ it is in)."""
    if life_root() in p.parents:
        return str(p.relative_to(life_root()))
    for root in also_served():
        if root in p.parents:
            return str(p.relative_to(root.parent))
    return str(p)


def view(a: dict) -> dict:
    """What the app sees of an artifact row. A file also gets `drive`: its Google Drive page once
    known (drive.py), else the server link that looks it up and redirects there; on Alex's phone
    either opens the Drive app. A Google-native file (Insync's .gddoc/.gdsheet stub) is its page."""
    out = {"id": a["id"], "run": a["run"], "task": a["task"], "kind": a["kind"], "label": a["label"], "time": a["time"],
           "attached": bool(a.get("attached"))}
    if a["kind"] == "url":
        return {**out, "url": a["target"], "mime": None, "size": None, "drive": None}
    try:
        p = check_file(a["target"])
        rel = rel_path(p)
        size, missing = p.stat().st_size, False
    except (ValueError, OSError):
        p, rel, size, missing = None, a["target"], None, True
    native = drive.stub_url(p) if p else None
    if native:
        return {**out, "kind": "url", "url": native, "path": rel, "mime": None, "size": None, "drive": native}
    dlink = None if missing else drive.file_url(a["drive_id"]) if a.get("drive_id") else f"/api/artifacts/{a['id']}/drive"
    return {**out, "url": f"/api/artifacts/{a['id']}/file", "path": rel, "mime": mime(a["target"]),
            "size": size, "missing": missing, "drive": dlink}


# --- Drive ids, looked up in the background so the next listing links straight to Drive -------

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="drive-id")
_tried: dict[int, float] = {}   # artifact id -> when its lookup last ran (and found nothing)
_tried_lock = threading.Lock()
RETRY_S = 600


def drive_id(store: Store, a: dict) -> str | None:
    """Look up (and store) the Drive id of a file artifact now. None: not on Drive (yet)."""
    if a.get("drive_id"):
        return a["drive_id"]
    if a["kind"] != "file" or not drive.enabled():
        return None
    try:
        p = check_file(a["target"])
        fid = drive.find_id(p, life_root().parent)
    except Exception:   # noqa: BLE001  not servable, not uploaded, network trouble: no link this time
        fid = None
    if fid:
        store.set_artifact_drive(a["id"], fid)
    return fid


def drive_url(store: Store, a: dict) -> str | None:
    """The Google Drive page of a file artifact (looked up now if not yet known); None: not on
    Drive yet. NotFound: not a file artifact, or the file is gone."""
    if not a or a["kind"] != "file":
        raise NotFound("no such artifact")
    v = view(a)
    if v.get("missing"):
        raise NotFound("artifact not available: the file is gone")
    if not v["drive"].startswith("/api/"):
        return v["drive"]
    fid = drive_id(store, a)
    return drive.file_url(fid) if fid else None


def remove(store: Store, aid: int) -> dict:
    """Remove an artifact or attachment row: `{"removed": id, "moved_to": path|None}`. An
    attachment (Alex's file) is moved aside to data/attachments/_removed/, never deleted."""
    from . import attachments   # attachments imports this module
    a = store.artifact(aid)
    if not a:
        raise NotFound(f"no artifact {aid}")
    moved = attachments.remove(store, a) if a.get("attached") else None
    if not a.get("attached"):
        store.remove_artifact(a["id"])
    return {"removed": a["id"], "moved_to": str(moved) if moved else None}


def _lookup(store: Store, a: dict) -> None:
    if not drive_id(store, a):
        with _tried_lock:
            _tried[a["id"]] = time.time()


def views(store: Store, rows: list[dict], tasks: dict | None = None) -> list[dict]:
    """view() of each row, with the title of the (sub)task it is filed under when `tasks` is
    given; files without a Drive id yet get one looked up in the background."""
    now = time.time()
    out = []
    for a in rows:
        v = view(a)
        if tasks is not None and a["task"] in tasks:
            v["task_title"] = tasks[a["task"]]["title"]
        out.append(v)
        if a["kind"] == "file" and not a.get("drive_id") and not v.get("missing") \
                and isinstance(v.get("drive"), str) and v["drive"].startswith("/api/") and drive.enabled():
            with _tried_lock:
                if now - _tried.get(a["id"], 0) < RETRY_S:
                    continue
                _tried[a["id"]] = now
            _pool.submit(_lookup, store, a)
    return out


def for_task(store: Store, tasks: dict, tid: str) -> list[dict]:
    """The task's artifacts and its subtasks' (not archived ones'), oldest first, as the app sees them."""
    ids = {tid} | {c["id"] for c in descendants(tasks, tid) if not c["archived"]}
    rows = store.artifacts(tasks=ids)
    return views(store, rows, tasks)


def recent(store: Store, tasks: dict, limit: int = 200) -> dict:
    """The Files view (UI 17b, docs/design-skimmable-output.md 2.3): every deliverable a Claude run named with
    an ARTIFACT line, across tasks and jobs, newest first: `{files: [...], more}`. Each is view()'s, with
    `task_title` (the task it is filed under, archived or not) or `job` (the job's name, for `job:NAME`).
    Alex's own attachments are not deliverables and are left out."""
    rows, more = store.recent_artifacts(max(1, min(limit, 1000)))
    out = views(store, rows, tasks)
    for v in out:
        if v["task"].startswith("job:"):
            v["job"] = v["task"][4:]
    return {"files": out, "more": more}


PROMPT = """\
Deliverables: for each file or page Alex will want to open later (a design doc, a report, a PDF,
the final images, a spreadsheet he asked for, a page you published), put one line before the
status line, `ARTIFACT: <path or https URL> — <one-line label>` (a path under `life/` in Drive;
absolute, or relative to your working folder). Only real deliverables: not screenshots you took
to check your work, logs, drafts, temp or build files, or source files of the project. None: no
ARTIFACT lines. They are shown on the task, tappable on his phone.
"""
