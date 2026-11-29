"""The read-only lane (todo mt9v, docs/concurrency.md "Read-only lane").

One job holds a working copy at a time (dispatch.place; shares for opted-in repos). A task that only
reads (a question, a status check, research, a look at logs or tickets) does not need that slot: it
can run beside the job that holds the folder. This module is what is specific to that lane:

- which tasks qualify: tag `readonly` (Alex's or Claude's call), else one cheap coordinator call
  (`judge`, haiku) made only for a task that is actually waiting on a busy folder, or a subtask held
  behind its running parent job; the verdict is kept per task version (`_seq`) in the dispatch state
  (`state["readonly"]`), so a task is judged once unless it is edited;
- how the run is held to reading (`settings`): Claude Code permission `deny` rules, which win even in
  bypassPermissions (checked 2026-11-27): the file tools may not write under the folder's slot root,
  and Bash may not run the sl/git commands that change a working copy or its history; and the whole
  claude process runs in bubblewrap (`wrap`, MTD-riuem8) with the slot root mounted read-only, so a
  shell redirect or `sed -i` into the folder fails too. Bound writable again on top: the repo's
  metadata (`.sl`/`.hg`/`.git`: sl cannot even read without its lock files), the `.pebble/` folders
  pb uses, the database, the state dir, `data/`, the scratch folder, ~/.claude and the temp dir;
- the way out: a run that finds it must change files ends with `STATUS: needs-write <what>`;
  dispatch requeues it as an ordinary job (`write_needed`), which waits for the folder and then
  continues the same session with normal permissions.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

TAG = "readonly"        # Alex (or a job) marks a task read-only: no judge call
WRITE_TAG = "writes"    # ...or marks it as one that writes: never in the lane, no judge call
PER_FOLDER = 2          # read-only runs beside one folder's job (dispatch setting readonly_per_folder)
REASON_MAX = 160

# sl / git subcommands that change the working copy, the commit graph or a remote.
SL_WRITES = ("commit", "ci", "amend", "metaedit", "uncommit", "unamend", "rebase", "goto", "checkout",
             "co", "update", "up", "revert", "shelve", "unshelve", "add", "addremove", "remove", "rm",
             "mv", "copy", "cp", "forget", "hide", "unhide", "fold", "split", "absorb", "histedit",
             "graft", "backout", "strip", "purge", "clean", "push", "pull", "reset", "restack", "next",
             "prev", "undo", "redo", "uncopy")
GIT_WRITES = ("commit", "add", "rm", "mv", "checkout", "switch", "reset", "rebase", "merge", "stash",
              "restore", "cherry-pick", "revert", "clean", "push", "pull", "am", "apply")

JUDGE_SYSTEM = """\
You sort tasks for a dispatcher. Answer with one line of JSON and nothing else."""

JUDGE_PROMPT = """\
A Claude session will do the to-do task below in the folder named. Another session is changing files
in that folder right now, so this one may run beside it only if it can do the whole task without
creating, editing or deleting any file in that folder and without committing there.

That counts as read-only: answering a question, checking the status of something, research, a web
lookup, reading code, logs, tickets or data, comparing options, drafting text in its final message,
notes on the to-do task, comments or new tickets in the project's issue tracker, files in a scratch
folder elsewhere, reading Home Assistant or a device.
That is not read-only: changing code, docs, config or data in the folder, committing, building,
installing, deploying, restarting or changing services or settings, sending anything, buying
anything, or anything that says fix, add, build, implement, change, update, move, rename, delete,
set up.
When unsure, it is not read-only.

{task}

Reply exactly: {{"read_only": true or false, "reason": "<at most 15 words>"}}"""

PROMPT_TEXT = """

## Read-only run beside another job

Another job is changing files in {root} right now. This task was judged read-only
({why}), so it runs beside that job instead of waiting (todo mt9v, docs/concurrency.md):
- Don't create, edit or delete files under {root} and don't commit there: the file tools and the
  sl/git commands that change a working copy are refused there. Your scratch folder is {scratch}.
- Uncommitted changes you see there are the other job's work in progress, not finished work.
- The `todo` CLI (subtasks, notes) and `pb` (comments, new tickets) work as usual. No builds,
  installs, service restarts or test runs that write into the folder.
- If the task turns out to need changes in that folder, stop there: put what you found and what you
  would change in your final message and make its last line `STATUS: needs-write <what you would
  change>` instead of done or needs-alex. The task is then queued again with write access and
  continues once the folder is free.
"""

NEEDS_WRITE_NOTE = ("This run was read-only (it ran beside another job in the folder) and found it has to "
                    "change files: {what}. You now hold the folder with normal permissions; carry on from "
                    "what you found.")


def is_on(cfg: dict) -> bool:
    v = cfg.get("readonly_lane", "on")
    return v is True or str(v).strip().lower() in ("on", "true", "1")


def per_folder(cfg: dict) -> int:
    try:
        return max(0, int(cfg.get("readonly_per_folder", PER_FOLDER)))
    except (TypeError, ValueError):
        return PER_FOLDER


def lane_key(k: str) -> str:
    """The count key read-only runs beside slot `k` use (dispatch.take / holders)."""
    return "ro:" + k


def verdict(t: dict, recs: dict) -> bool | None:
    """True / False when the task's tags or its judgment for this version decide; None: not judged."""
    if WRITE_TAG in t["tags"]:
        return False
    if TAG in t["tags"]:
        return True
    rec = recs.get(t["id"])
    # (a task read without dispatch.assign_seq has no _seq: its latest verdict stands)
    if not rec or ("_seq" in t and rec.get("seq") != t["_seq"]) or rec.get("error"):
        return None
    return bool(rec.get("read_only"))


def reason(t: dict, recs: dict) -> str:
    if TAG in t["tags"]:
        return f"tagged {TAG}"
    return (recs.get(t["id"]) or {}).get("reason") or "judged read-only"


def judge_text(t: dict, tasks: dict, cwd: str) -> str:
    from . import route
    out = [route.task_text(t)]
    p = tasks.get(t.get("parent") or "")
    if p:
        out.append(f"It is a step of the task: {p['title']}")
    out.append(f"Folder: {cwd}")
    return "\n".join(out)


def parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError(f"no JSON in {text[:120]!r}")
    d = json.loads(m.group(0))
    if not isinstance(d.get("read_only"), bool):
        raise ValueError("read_only is not true/false")
    return {"read_only": d["read_only"], "reason": str(d.get("reason") or "")[:REASON_MAX]}


def judge(t: dict, tasks: dict, cwd: str, cfg: dict) -> dict:
    """One haiku call: may task t run read-only? Never raises; a failure is recorded as not read-only
    (with `error`, so a later poll asks again). Returns {at, seq, read_only, reason, cost, error}."""
    from . import coordinator
    rec = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "seq": t.get("_seq"),
           "read_only": False, "reason": "", "cost": None, "error": None}
    try:
        res = coordinator.ask(JUDGE_PROMPT.format(task=judge_text(t, tasks, cwd)), kind="coord-readonly",
                              model=cfg.get("coord_model") or "haiku", effort=cfg.get("coord_effort"),
                              system=JUDGE_SYSTEM, timeout=cfg.get("coord_timeout", 90), task=t["id"])
        rec["cost"] = res.get("cost")
        rec.update(parse(res["text"]))
    except Exception as e:   # noqa: BLE001 - judging must never hold or lose a task
        rec.update(read_only=False, error=f"{type(e).__name__}: {e}"[:300])
    return rec


def scratch_dir(work_root: Path, tid: str, root: str | Path) -> Path:
    """Where a read-only run may write: its own scratch folder, unless that lies under the folder it
    must not write (a task in ~, say): then a temp folder."""
    d = Path(work_root) / tid
    try:
        d.resolve().relative_to(Path(root).resolve())
    except ValueError:
        return d
    return Path(tempfile.gettempdir()) / f"magic-todo-ro-{tid}"


def deny_rules(root: str | Path) -> list[str]:
    root = str(Path(root)).rstrip("/")
    files = [f"{tool}(/{root}/**)" for tool in ("Edit", "Write", "NotebookEdit")]
    vcs = [f"Bash(sl {c}:*)" for c in SL_WRITES] + [f"Bash(git {c}:*)" for c in GIT_WRITES]
    return files + vcs


def settings(root: str | Path) -> dict:
    return {"permissions": {"deny": deny_rules(root)}}


# --- the bubblewrap wrapper (MTD-riuem8) ------------------------------------------------------
VCS_META = (".sl", ".hg", ".git")   # sl takes lock files even to read (tested 2026-11-27): kept writable


def sandbox_on(cfg: dict) -> bool:
    v = cfg.get("readonly_sandbox", "on")
    return v is True or str(v).strip().lower() in ("on", "true", "1")


@functools.lru_cache(maxsize=1)
def bwrap_works() -> str | None:
    """None when unprivileged bwrap runs here, else why not (no binary, user namespaces refused)."""
    exe = shutil.which("bwrap")
    if not exe:
        return "bwrap is not installed"
    try:
        p = subprocess.run([exe, "--dev-bind", "/", "/", "--", "true"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        return f"bwrap failed: {type(e).__name__}: {e}"
    return None if p.returncode == 0 else f"bwrap failed: {(p.stderr or '').strip()[:200]}"


def _real(p: str | Path) -> Path:
    return Path(os.path.realpath(os.path.expanduser(str(p))))


def _under(p: Path, root: Path) -> bool:
    return p != root and p.is_relative_to(root)


def writable(root: str | Path, cwd: str | Path, extra: list[str | Path] = ()) -> list[Path]:
    """What stays writable inside the read-only root: existing folders under it only (the rest of
    the disk is not touched), in mount order (a parent before its children)."""
    from .nl import state_dir
    from .store import LIVE_DB, default_data_dir
    rt, here = _real(root), _real(cwd)
    want = [rt / m for m in VCS_META]
    d = here if here.is_relative_to(rt) else rt   # pb uses the nearest .pebble/ from the folder up
    while True:
        want.append(d / ".pebble")
        if d == rt:
            break
        d = d.parent
    want += [default_data_dir(), LIVE_DB.parent, state_dir(), Path.home() / ".claude",
             Path(tempfile.gettempdir()), *extra]
    out: list[Path] = []
    for p in map(_real, want):
        if _under(p, rt) and p.is_dir() and p not in out:
            out.append(p)
    return sorted(out, key=lambda p: len(p.parts))


def wrap(root: str | Path, cwd: str | Path, extra: list[str | Path] = ()) -> tuple[list[str], str]:
    """The bwrap prefix that runs claude with `root` read-only, and a note for the log. ([], why)
    when the run goes unwrapped: bwrap does not work here, or the root holds the home folder (then
    ~/.claude.json, caches and the rest could not stay writable; the deny rules still hold)."""
    rt = _real(root)
    if Path.home().resolve().is_relative_to(rt):
        return [], f"not sandboxed: {rt} holds the home folder"
    if why := bwrap_works():
        return [], f"not sandboxed: {why}"
    args = [shutil.which("bwrap") or "bwrap", "--dev-bind", "/", "/", "--ro-bind", str(rt), str(rt)]
    keep = writable(rt, cwd, extra)
    for p in keep:
        args += ["--bind", str(p), str(p)]
    return args + ["--die-with-parent", "--"], f"sandboxed: {rt} read-only, {len(keep)} folders under it writable"


def run_cfg(r: dict | None, cfg: dict) -> dict:
    """The config for a read-only run's own turn (not a reply: a reply is an ordinary writer): the
    deny rules, and the bwrap wrapper (`wrap`) unless `readonly_sandbox` is off."""
    if not r or not r.get("readonly"):
        return cfg
    root = r.get("ro_root") or r["cwd"]
    extra = [*(cfg.get("extra_args") or []), "--settings", json.dumps(settings(root))]
    out = {**cfg, "extra_args": extra}
    if sandbox_on(cfg):
        out["wrap"], note = wrap(root, r["cwd"], [r["scratch"]] if r.get("scratch") else [])
        from .runner import log
        log(f"read-only run in {r['cwd']}: {note}")
    return out


def prompt_text(r: dict) -> str:
    return PROMPT_TEXT.format(root=r.get("ro_root") or r["cwd"], scratch=r.get("scratch") or "/tmp",
                              why=r.get("readonly_why") or "judged read-only")
