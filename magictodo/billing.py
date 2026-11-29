"""Billing projects: which real project a scratch run's Claude cost belongs to (todo task 81t8).

A task with no folder runs in a scratch folder of its own (`~/.local/share/magic-todo/work/<id>`),
so metrics.db files its calls under `scratch/<id>`. That says nothing about what the money went
on, so each scratch folder is given a billing project once its run ends, kept in metrics.db
table `billed_projects` (folder `scratch/<id>` -> project), and every report shows that instead:

  folder  the task (or a subtask) has since been given a folder under life/: that folder.
  test-task  a `ZZ test ...` task (or one dictated as one): the app's own tests, billed to personal/magic-todo.
  files   the project its runs worked in: the life/ files their Write/Edit calls named and the
          artifacts they reported (3 votes each), each counted for the nearest folder at or above
          it that is a repo (.pebble, CLAUDE.md, .sl, .git), else its area (life/<area>).
  claude  neither: a cheap `claude -p` (route.py's call: haiku, no tools) names the project or area
          folder it belongs to, or a short category for errands that have no folder ("shopping",
          "errands"), reusing a category already given where one fits.

`folder` and `files` are worked out again after every run (cheap); `claude` only when a folder has
no project yet. A folder left without one (the call failed) is shown as UNSORTED and retried by
`todo metrics attribute`, which also fills in older folders.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import Counter
from pathlib import Path

from . import metrics

UNSORTED = metrics.UNSORTED
MARKERS = (".pebble", "CLAUDE.md", ".sl", ".git")
ARTIFACT_VOTES = 3
THIS_PROJECT = "personal/magic-todo"
GENERIC = {"docs", "media", "notes", "misc", "tmp", "scratch", "attachments"}   # not a project of their own
CATEGORY_RE = re.compile(r"^[a-z][a-z0-9 &'-]{1,30}$")

PROMPT = """\
## The task

{task}

## Alex's folders (paths relative to life/)

Projects:
{projects}

Area folders (with their subfolders):
{areas}

## Answer

The task above was done by an AI agent in a scratch folder. Say which project its cost should be
billed to, as one JSON object on one line:
{{"project": "<a path from the lists above, or area/subfolder>"}}
or, when no folder fits (an errand, a purchase, a booking, a one-off question), a short category
of 1 to 3 lower-case words:
{{"category": "<category>"}}
Prefer the most specific folder that fits; a task that merely touches an area (a return to a
hardware shop for the house) belongs to that area. Categories already in use (reuse one if it fits):
{categories}
"""


def life_root() -> Path:
    from .pebble import life_root as root
    return root()


def claude_allowed() -> bool:
    """MAGICTODO_BILLING_CLAUDE=0 (set by the tests) stops the claude step."""
    return os.environ.get("MAGICTODO_BILLING_CLAUDE", "1") != "0"


def scratch_root() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo")) / "work"


def _rel(p: Path, life: Path) -> Path | None:
    for root in (life, Path.home() / "gdrive" / "life"):   # ~/gdrive is a link to the same Drive
        try:
            return p.relative_to(root)
        except ValueError:
            pass
    try:
        return p.resolve().relative_to(life.resolve())
    except (ValueError, OSError):
        return None


def folder_project(path: str | Path, life: Path | None = None) -> str | None:
    """The project a file under life/ belongs to, relative to life/; None outside life/: the
    nearest folder above it that is a repo, else area/subfolder (a folder since moved or one
    with no repo), else the area."""
    life = Path(life or life_root())
    rel = _rel(Path(path), life)
    if rel is None:
        return None
    parts = rel.parts
    if len(parts) < 2 or parts[0].startswith(("_", ".")):
        return None
    d, best = life / parts[0], None
    if any((d / m).exists() for m in MARKERS):
        best = d
    for name in parts[1:-1]:          # walk down; the deepest repo is the nearest
        d = d / name
        if any((d / m).exists() for m in MARKERS):
            best = d
    if best is not None:
        return str(best.relative_to(life))
    if len(parts) > 2 and not parts[1].startswith(("_", ".")) and parts[1] not in GENERIC:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def _family(tasks: dict, tid: str) -> list[str]:
    from .model import descendants
    return [tid, *(t["id"] for t in descendants(tasks, tid))] if tid in tasks else [tid]


def from_folder(tasks: dict, tid: str, life: Path | None = None) -> str | None:
    life = Path(life or life_root())
    for x in _family(tasks, tid):
        cwd = (tasks.get(x) or {}).get("assignee_cwd")
        if cwd:
            got = folder_project(Path(os.path.expanduser(cwd)) / "x", life)
            if got:
                return got
    return None


def from_files(store, tasks: dict, tid: str, life: Path | None = None) -> str | None:
    life = Path(life or life_root())
    votes: Counter = Counter()
    for x in _family(tasks, tid):
        for s in store.steps(task=x):
            f = s["data"].get("file") if s["kind"] == "tool" else None
            if f and os.path.isabs(f):
                got = folder_project(f, life)
                if got:
                    votes[got] += 1
        for a in store.artifacts(task=x):
            if a["kind"] == "file":
                got = folder_project(a["target"], life)
                if got:
                    votes[got] += ARTIFACT_VOTES
    return votes.most_common(1)[0][0] if votes else None


def categories(path: Path | None = None) -> list[str]:
    q = "SELECT DISTINCT project FROM billed_projects WHERE how = 'claude-category' ORDER BY 1"
    return [r[0] for r in metrics.connect(path).execute(q)]


def parse(text: str, allowed: dict) -> tuple[str, str]:
    """(project, how) from the model's answer. Raises ValueError on anything else."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"no JSON in the answer: {text[:200]!r}")
    a = json.loads(m.group(0))
    if a.get("project"):
        rel = str(a["project"]).strip().strip("/")
        rel = rel[len("life/"):] if rel.startswith("life/") else rel
        if rel not in allowed:
            raise ValueError(f"folder {rel!r} was not offered")
        return rel, "claude-folder"
    cat = re.sub(r"\s+", " ", str(a.get("category") or "").strip().lower())
    if not CATEGORY_RE.match(cat):
        raise ValueError(f"bad category {cat!r}")
    return cat, "claude-category"


def from_claude(task: dict, result: str = "", path: Path | None = None, ask=None) -> tuple[str, str]:
    from . import route
    cands = route.candidates()
    projects = "\n".join(f"- {rel}: {s}" if s else f"- {rel}" for rel, s in cands["projects"]) or "(none)"
    areas = "\n".join(f"- {n}: {', '.join(s)}" if s else f"- {n}" for n, s in cands["areas"]) or "(none)"
    text = route.task_text(task) + (f"\n\nWhat the agent reported:\n{result.strip()[:1500]}" if result.strip() else "")
    prompt = PROMPT.format(task=text, projects=projects, areas=areas,
                           categories=", ".join(categories(path)) or "(none yet)")
    route._task.set(task.get("id"))
    res = (ask or route.ask)(prompt, route.MODEL, kind="bill")
    return parse(res["text"], cands["allowed"])


def get(folder: str, path: Path | None = None) -> dict | None:
    r = metrics.connect(path).execute("SELECT * FROM billed_projects WHERE folder = ?", (folder,)).fetchone()
    return dict(r) if r else None


def scratch_projects(path: Path | None = None) -> dict[str, str]:
    """Scratch folder id -> its billed project (a life/-relative folder or a category): what the app shows
    as a scratch chat's project (GET /api/pebble `billed`, todo bj8h). Empty when metrics.db can't be read."""
    try:
        q = "SELECT folder, project FROM billed_projects WHERE folder LIKE 'scratch/%'"
        return {f[len("scratch/"):]: proj for f, proj in metrics.connect(path).execute(q)}
    except Exception:   # noqa: BLE001  - no metrics.db yet: no guesses
        return {}


def save(folder: str, project: str, how: str, path: Path | None = None) -> None:
    metrics.insert("billed_projects", {"folder": folder, "project": project, "how": how,
                                       "at": metrics.now()}, path, replace=True)


def last_result(store, tid: str) -> str:
    rs = [r for r in store.runs().values() if r.get("task") == tid and r.get("result")]
    return str(rs[-1]["result"]) if rs else ""


def attribute(store, folder_id: str, *, use_claude: bool = True, path: Path | None = None,
              ask=None, life: Path | None = None) -> dict | None:
    """Give scratch folder `folder_id` (a task id) its billing project. Returns the row, or None
    when it has none (no files, no folder, and claude was not asked or failed)."""
    folder = f"scratch/{folder_id}"
    tasks = store.read()
    got = from_folder(tasks, folder_id, life)
    how = "folder"
    t = tasks.get(folder_id) or {}
    if not got and "ZZ test" in f"{t.get('title') or ''} {t.get('notes') or ''}":
        got, how = THIS_PROJECT, "test-task"   # the app's own test tasks (CLAUDE.md: "ZZ test ...")
    if not got:
        got, how = from_files(store, tasks, folder_id, life), "files"
    old = get(folder, path)
    if not got:
        if old or not use_claude or not claude_allowed() or folder_id not in tasks:
            return old
        try:
            got, how = from_claude(tasks[folder_id], last_result(store, folder_id), path, ask)
        except Exception as e:   # noqa: BLE001  - best effort; stays unsorted, retried by `todo metrics attribute`
            print(f"billing: {folder}: not attributed: {type(e).__name__}: {e}", flush=True)
            return None
    if not old or (old["project"], old["how"]) != (got, how):
        save(folder, got, how, path)
    return get(folder, path)


def after_run(store, cwd: str | Path) -> None:
    """Called by the runner when a run or reply ends: attribute its folder if it is a scratch one.
    Never raises."""
    try:
        p = Path(cwd)
        if p.parent == scratch_root():
            attribute(store, p.name)
    except Exception as e:   # noqa: BLE001
        print(f"billing: {cwd}: {type(e).__name__}: {e}", flush=True)


def backfill(store, days: float = 30, use_claude: bool = True, path: Path | None = None) -> list[dict]:
    """Attribute every scratch folder with calls in the last `days`. Returns what each got."""
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    q = "SELECT DISTINCT project FROM claude_calls WHERE project LIKE 'scratch/%' AND started >= ? ORDER BY 1"
    out = []
    for (folder,) in metrics.connect(path).execute(q, (since,)).fetchall():
        row = attribute(store, folder.split("/", 1)[1], use_claude=use_claude, path=path)
        out.append({"folder": folder, "project": row["project"] if row else UNSORTED,
                    "how": row["how"] if row else ""})
    return out
