"""Pause all, and Retry (MTD-27hkhd).

Pause all = the flag file `~/.config/magic-todo/jobs.paused` (a plain file test: the runner, the
`todo-job` shim and so everything behind `wrap` and the dental timer all test it)
plus stopping what is running: runs of registered jobs and tasks given to Claude (recorded
`stopped`, never failed or retried), any other `todo-job-*` / `todo-dispatch-*`
unit, and any stray `claude -p` of a registered job. Resume all removes the file. Per-job
pause/resume (`jobs.pause`) is separate and survives both. The health poller calls
`stop_running` every pass while the file exists, so a session that slipped in (a launch racing
the file) is stopped within a poll. Fails soft: one thing that will not stop is reported, never
raised past the caller.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from . import jobrun, jobs, runner
from .model import TodoError
from .store import PROJECT_ROOT, Store

UNIT_PREFIXES = ("todo-job-", "todo-dispatch-")


def flag() -> Path:
    return jobrun.paused_path()


def is_paused() -> bool:
    return flag().exists()


def stop_running(store: Store, units: set[str] | None = None, procs: list[dict] | None = None) -> list[str]:
    """Stop every running Claude session of a job, or of dispatch. Returns what was stopped."""
    stopped: list[str] = []
    runs = store.runs()
    live = jobrun.LIVE
    # 1. recorded runs: through the runner, so the run says `stopped` and its steps keep the reason
    for key, r in list(runs.items()):
        if r.get("status") not in live or r.get("external") or r.get("stopping"):
            continue
        try:
            if r["status"] == "running":
                if r.get("job"):
                    runner.stop(store, r["task"], jobrun.OWNER)
                else:
                    from . import dispatch
                    dispatch.stop(store, r["task"])
            else:   # preflight / starting / finishing: no session worth keeping yet
                unit = r.get("unit") or (jobrun.unit_name(r["job"]) if r.get("job") else "")
                if unit:
                    runner.stop_unit(unit)
            stopped.append(f"run {key}")
        except (TodoError, subprocess.SubprocessError, KeyError, OSError):
            continue   # it ended on its own first, or will be seen on the next pass
    # 2. any other unit of ours still active (units without a record)
    for u in sorted(jobs.active_units() if units is None else units):
        if u.startswith(UNIT_PREFIXES):
            try:
                runner.stop_unit(u)
                stopped.append(f"unit {u}")
            except (subprocess.SubprocessError, OSError):
                pass
    # 3. a bare `claude -p` that belongs to a registered job
    names = {j["name"]: Path(j["cwd"]) for j in jobs.listing(store)}
    for p in jobs.claude_processes() if procs is None else procs:
        cwd = Path(p["cwd"])
        if p["job"] in names or any(cwd == root or root in cwd.parents for root in names.values()):
            try:
                os.kill(p["pid"], signal.SIGTERM)
                stopped.append(f"claude -p pid {p['pid']}")
            except OSError:
                pass
    return stopped


def pause_all(store: Store) -> dict:
    f = flag()
    f.parent.mkdir(parents=True, exist_ok=True)
    if not f.exists():
        f.write_text("")
    return {"paused": True, "stopped": stop_running(store)}


def resume_all() -> dict:
    flag().unlink(missing_ok=True)
    return {"paused": False, "stopped": []}


def retry(store: Store, name: str, wait_s: float = 4.0) -> dict:
    """Run the job now through `todo job run` (the runner's gates apply). {started: bool, detail}.
    Hook for 2c's retry/backoff: if `todo job run` grows a flag for it, pass it here."""
    j = jobs.get(store, name)
    if j["kind"] == "external":
        raise TodoError(f"{name} is an external job: its own timer or command runs it")
    env = {**os.environ, "MAGICTODO_DATA": str(store.dir)}
    p = subprocess.Popen([sys.executable, "-m", "magictodo.cli", "job", "run", name, "--reason", "Retry from the app", "--now"],
                         cwd=PROJECT_ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=wait_s)
    except subprocess.TimeoutExpired:
        return {"started": True, "detail": "running"}
    msg = re.sub(r"\s+", " ", out or "").strip()[:300]
    return {"started": p.returncode == 0, "detail": msg or f"exit {p.returncode}"}
