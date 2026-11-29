"""Routing: which folder a new Claude task runs in (MTD-2uvfvt; README "Claude tasks", Routing).

Alex makes a top-level task and gives it to Claude without saying where it should run. Before
its first run the dispatcher asks a cheap `claude -p` (no tools; `route_model`, haiku) which of
his folders it belongs to. The candidates are the projects pebble.py finds (folders under life/
with a .pebble/, plus those added by hand in Settings), each with the first line of its
CLAUDE.md or README, and the life/ area folders with the names of their subfolders. It answers:

- existing <folder>: the task is about that project or folder. The dispatcher sets the task's
  folder (assignee_cwd) to it with a note saying why, so the run loads its CLAUDE.md and Alex
  sees (and can change) the folder in the app.
- new: clearly a new piece of multi-session project work that nothing covers. The run's prompt
  tells the session to set the project up with the start-project skill (without its Fable
  hand-off, which needs tmux), record the folder on the task, then plan it and work its tickets
  itself in the same run (never handing Alex a command to paste).
- none: a one-off errand, purchase or question: the usual fresh scratch folder.

A chat (task.chat set; todo pq1p, 2026-11-27) is routed by TOPIC instead (CHAT_PROMPT): Alex wants
every conversation filed where it belongs, and scratch is treated as a bug for chats. It answers
existing (the most specific project, area or subfolder the conversation is about, a topic folder
made earlier included) or topic: a new topic folder `<area>/<name>` (or a new area) that topics.py
creates on first use. Never none and never new (a chat does not start projects).

A task is routed once (the decision is kept in the dispatch state, meta `dispatch.routes`), and
only when it has no folder, no parent and has never run. Routing never holds a task up: if the
claude call fails or answers nonsense, the task runs in its scratch folder and the failure is
logged and kept with the decision.
"""

from __future__ import annotations

import contextvars
import datetime as dt
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import metrics, pebble
from .runner import claude_bin, claude_env

_task: contextvars.ContextVar[str | None] = contextvars.ContextVar("route_task", default=None)

MODEL = "haiku"
TIMEOUT = 120          # seconds for the routing call
SUMMARY_MAX = 160      # characters of a folder's one-line summary
SUBDIRS_MAX = 40       # subfolder names listed per area
DECISIONS = ("existing", "new", "none")
SKIP = {"_archive", "_inbox", "docs", "media", "node_modules", "venv", ".venv", "__pycache__"}

SYSTEM = """\
You decide where one task from Alex's to-do list should be worked on. He gave it to an AI
coding agent (Claude Code), which will run it in a folder of his Google Drive `life/` tree.
Answer with one JSON object on one line and nothing else."""

PROMPT = """\
## The task

{task}

## Alex's folders (paths relative to life/)

Projects (each is a repo with its own notes and tickets):
{projects}

Area folders (with their subfolders):
{areas}

## Answer

One JSON object, one of:
{{"decision": "existing", "folder": "<a path from the lists above, or area/subfolder>", "reason": "<under 15 words>"}}
{{"decision": "new", "reason": "<under 15 words>"}}
{{"decision": "none", "reason": "<under 15 words>"}}

- "existing": the task is work on that project or folder's own subject: its code, its documents,
  its ongoing affairs (a feature for an app he has a project for, a question about the insurance
  kept in that folder). Prefer the most specific folder that fits.
- "new": the task is clearly the start of a new project: something to build, set up or work
  on over several sessions, that none of the folders covers.
- "none": anything else: a one-off errand, purchase, booking, message, question or piece of
  research. Merely touching an area (a gift for a relative, a one-time purchase for the house)
  is "none". When unsure between "none" and anything else, answer "none".
"""

CHAT_SYSTEM = """\
You decide which folder of Alex's Google Drive `life/` tree one conversation belongs in. He is
chatting with an AI assistant (Claude Code) from his to-do app; the chat runs in that folder and is
filed under it, so he can find his chats by topic later. Answer with one JSON object on one line
and nothing else."""

CHAT_PROMPT = """\
## The conversation (his first message)

{task}

## Alex's folders (paths relative to life/)

Projects and topic folders (each with its own notes):
{projects}

Area folders (with their subfolders):
{areas}

## Answer

File the conversation by its TOPIC. One JSON object, one of:
{{"decision": "existing", "folder": "<a path from the lists above, or area/subfolder>", "reason": "<under 15 words>"}}
{{"decision": "topic", "folder": "<area>/<new-name>", "about": "<what the folder is for, under 20 words>", "reason": "<under 15 words>"}}

- "existing": the most specific project, topic folder, area subfolder or area the conversation is
  about. A question about a project, its app, its status or a bug in it belongs in that project
  (a question about the to-do app itself goes in its project). Asking, not working, is fine: the
  topic decides. A specific folder on the subject (a device, an item, a hobby) beats a broad one
  like shopping: an e-paper display question goes in an e-ink folder, not a shopping one.
- "topic": nothing above fits. Name a NEW folder for the topic, lower case with hyphens, in the
  area it belongs to (`<area>/<name>`, e.g. a recipe question: `personal/cooking`), or a new area
  when no area fits (e.g. trips: `travel`). Name the general topic, not this one conversation
  (`travel`, not `travel/port-city-cruise-2026`), so later chats on it land there too. Never make
  a near-duplicate of a folder listed above: use that one.
"""

TOPIC_NAME = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")
TOPIC_NEW_MAX = 2      # new path segments a topic answer may add (a new area plus its subfolder)
TOPIC_DEPTH_MAX = 3    # segments under life/ in all


def config_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_CONFIG", Path.home() / ".config/magic-todo"))


def summary(folder: Path) -> str:
    """The first line of prose in the folder's CLAUDE.md (or README), for the router."""
    for name in ("CLAUDE.md", "README.md", "README"):
        try:
            text = (folder / name).read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip().lstrip(">").strip()
            if line and not line.startswith(("#", "```", "<!--", "|", "---")):
                return line if len(line) <= SUMMARY_MAX else line[:SUMMARY_MAX].rstrip() + "..."
    return ""


def subdirs(folder: Path) -> list[str]:
    try:
        names = sorted(e.name for e in os.scandir(folder) if e.is_dir() and not e.name.startswith((".", "_"))
                       and e.name not in SKIP)
    except OSError:
        return []
    return names


def candidates(life: Path | None = None, cfg_dir: Path | None = None,
               state: Path | None = None) -> dict:
    """{"projects": [(rel, summary)], "areas": [(rel, [subfolder names])], "allowed": {rel: abs}}.
    Projects come from pebble.py's index (its cache plus a fresh scan: about 0.3 s), without the
    life/ root itself."""
    from .nl import state_dir
    life = Path(life or pebble.life_root())
    idx = pebble.Pebble(cfg_dir or config_dir(), state or state_dir(), life)
    idx.found = pebble.discover(life)
    allowed: dict[str, str] = {}
    projects = []
    for path, _hidden in idx.paths():
        p = Path(path)
        if p == life:
            continue
        rel = idx.rel(path)
        allowed[rel] = path
        projects.append((rel, summary(p)))
    areas = []
    for name in subdirs(life):
        subs = subdirs(life / name)
        areas.append((name, subs[:SUBDIRS_MAX]))
        allowed.setdefault(name, str(life / name))
        for s in subs:
            allowed.setdefault(f"{name}/{s}", str(life / name / s))
    return {"projects": projects, "areas": areas, "allowed": allowed, "life": str(life),
            "project_rels": {rel for rel, _ in projects}}


def task_text(task: dict) -> str:
    out = [f"Title: {task['title']}"]
    if task.get("tags"):
        out.append(f"Tags: {', '.join(task['tags'])}")
    if (task.get("notes") or "").strip():
        out.append("Notes:\n" + task["notes"].strip()[:2000])
    return "\n".join(out)


def build_prompt(task: dict, cands: dict, chat: bool = False) -> str:
    projects = "\n".join(f"- {rel}: {s}" if s else f"- {rel}" for rel, s in cands["projects"]) or "(none)"
    areas = "\n".join(f"- {name}: {', '.join(subs)}" if subs else f"- {name}" for name, subs in cands["areas"]) or "(none)"
    return (CHAT_PROMPT if chat else PROMPT).format(task=task_text(task), projects=projects, areas=areas)


def ask(prompt: str, model: str, kind: str = "route", *, system: str = SYSTEM, effort: str | None = None,
        timeout: float = TIMEOUT, task: str | None = None, key: str | None = None,
        cwd: str | Path | None = None) -> dict:
    """One claude -p call with no tools, one turn, in an empty folder (no CLAUDE.md, no settings,
    no MCP). Returns {"text", "cost"}; raises RuntimeError on failure. Its metrics row has `kind`,
    the task (default: the one route() is deciding), run `key` and `cwd` (only for the row's
    project; the process still runs in the empty folder). coordinator.ask uses it too. Tests
    replace this."""
    cmd = [claude_bin(), "-p", prompt, "--model", model, "--output-format", "json",
           "--system-prompt", system, "--tools", "", "--setting-sources", "",
           "--strict-mcp-config", "--disable-slash-commands", "--max-turns", "1"]
    if effort:
        cmd += ["--effort", effort]
    task = task or _task.get()
    started, used = metrics.now(), metrics.used7d()
    row = {"task": task, "key": key, "cwd": cwd, "model": model, "prompt": prompt, "used_start": used}
    with tempfile.TemporaryDirectory(prefix="todo-route-") as tmp:
        try:
            p = subprocess.run(cmd, cwd=tmp, env=claude_env(), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            metrics.record_call(kind, metrics.Usage(), started=started, ok=False,
                                error=f"timed out after {timeout}s", **row)
            raise RuntimeError(f"timed out after {timeout}s") from None
        except OSError as e:
            raise RuntimeError(f"could not run claude: {e}") from None
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {}
    text = str(out.get("result") or "").strip()
    error = None
    if p.returncode != 0 or out.get("is_error") or not text:
        error = out.get("subtype") or p.stderr.strip()[-300:] or text[:300] or f"exit {p.returncode}"
    metrics.record_call(kind, metrics.from_result(out), started=started, rc=p.returncode, ok=not error,
                        error=error, **row)
    if error:
        raise RuntimeError(error)
    return {"text": text, "cost": out.get("total_cost_usd")}


CHAT_DECISIONS = ("existing", "topic")


def _rel(a: dict) -> str:
    rel = str(a.get("folder") or "").strip().strip("/")
    return rel[len("life/"):] if rel.startswith("life/") else rel


def parse(text: str, allowed: dict, cands: dict | None = None, chat: bool = False) -> dict:
    """The router's answer as {"decision", "folder" (absolute; existing and topic), "rel", "reason"}
    (a topic answer also has "about"). Raises ValueError when it is not one of the answers its prompt
    offers (a chat: existing or topic) or names a folder not offered. `cands` (candidates()) is needed
    to check a topic answer."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"no JSON in the answer: {text[:200]!r}")
    a = json.loads(m.group(0))
    decision = str(a.get("decision") or "").strip().lower()
    if decision not in (CHAT_DECISIONS if chat else DECISIONS):
        raise ValueError(f"unknown decision {decision!r}")
    # no closing full stop: the reason goes mid-sentence into the task's note
    out = {"decision": decision, "reason": str(a.get("reason") or "").strip().rstrip(".").strip()[:200]}
    if decision == "topic":
        rel = _rel(a)
        if rel in allowed:   # it named a folder that is there after all
            out.update(decision="existing", folder=allowed[rel], rel=rel)
            return out
        check_topic(rel, cands or {})
        folder = Path((cands or {})["life"]) / rel
        if folder.is_dir() and any(folder.iterdir()):   # there already, deeper than the list shows: use it as is
            out.update(decision="existing", folder=str(folder), rel=rel)
            return out
        about = str(a.get("about") or "").strip().rstrip(".").strip()[:200]
        out.update(folder=str(folder), rel=rel, about=about)
    elif decision == "existing":
        rel = _rel(a)
        if rel not in allowed:
            raise ValueError(f"folder {rel!r} was not offered")
        out["folder"], out["rel"] = allowed[rel], rel
    return out


def check_topic(rel: str, cands: dict) -> None:
    """A new topic folder must be `<existing area or subfolder>/<name>` or a new area (at most
    TOPIC_NEW_MAX new segments, TOPIC_DEPTH_MAX in all), every new segment a lower-case name, and
    never inside a project (a repo of its own). Raises ValueError."""
    parts = rel.split("/") if rel else []
    if not parts or len(parts) > TOPIC_DEPTH_MAX:
        raise ValueError(f"topic folder {rel!r}: 1 to {TOPIC_DEPTH_MAX} levels under life/")
    allowed, projects = cands.get("allowed") or {}, cands.get("project_rels") or set()
    if any(rel == p or rel.startswith(p + "/") for p in projects):
        raise ValueError(f"topic folder {rel!r} is inside a project")
    have = 0   # the leading segments that are folders already offered (an area, a subfolder)
    while have < len(parts) and "/".join(parts[:have + 1]) in allowed:
        have += 1
    new = parts[have:]
    if len(new) > TOPIC_NEW_MAX:
        raise ValueError(f"topic folder {rel!r} adds {len(new)} new levels")
    bad = [x for x in new if not TOPIC_NAME.fullmatch(x)]
    if bad:
        raise ValueError(f"topic folder name {bad[0]!r} is not lower-case-with-hyphens")


def list_folder(task: dict, cands: dict) -> dict | None:
    """When the task's own list is a project's key (the folder's name, or parent-name as pebble.py keys
    them), that project: list and project are one concept (UI 20, docs/design-ground-up-ui.md 3.5)."""
    name = (task.get("list") or "").strip().lower()
    if not name:
        return None
    rels = [rel for rel, _ in cands.get("projects") or []]
    names: dict[str, list[str]] = {}
    for rel in rels:
        names.setdefault(Path(rel).name.lower(), []).append(rel)
    for rel in rels:
        p = Path(rel)
        key = p.name.lower() if len(names[p.name.lower()]) == 1 else f"{p.parent.name}-{p.name}".lower()
        if key == name and rel in cands["allowed"]:
            return {"decision": "existing", "folder": cands["allowed"][rel], "rel": rel,
                    "reason": f"its list {task['list']} is this project"}
    return None


def is_chat(task: dict) -> bool:
    return isinstance(task.get("chat"), dict)


def route(task: dict, model: str = MODEL, cands: dict | None = None) -> dict:
    """Decide where `task` runs. Never raises: a failure is decision "none" with an "error".
    The result also has "at", "model", "cost" and, for a chat, "chat": True. A chat whose
    answer was unusable is asked once more (scratch is a bug for chats)."""
    rec: dict = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "model": model}
    _task.set(task.get("id"))   # for ask()'s metrics row (route_new calls this in a worker thread)
    talk = is_chat(task)
    if talk:
        rec["chat"] = True
    try:
        cands = cands or candidates()
        by_list = list_folder(task, cands)
        if by_list:   # UI 20: a list with a folder is a project; its tasks run there, no call needed
            rec.update(by_list)
            return rec
        prompt, cost, err = build_prompt(task, cands, chat=talk), 0.0, None
        for _ in range(2 if talk else 1):
            res = ask(prompt, model, kind="route-chat", system=CHAT_SYSTEM) if talk else ask(prompt, model)
            cost += res.get("cost") or 0
            try:
                rec.update(parse(res["text"], cands["allowed"], cands, chat=talk))
                err = None
                break
            except ValueError as e:
                err = e
        rec["cost"] = cost
        if err:
            raise err
    except Exception as e:   # routing must never stop the task from running
        rec.update(decision="none", error=f"{type(e).__name__}: {e}"[:300])
    return rec
