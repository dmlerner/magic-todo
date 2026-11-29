"""Orphans and the unregistered scan of the Claude jobs (MTD-m02tkj). Design doc, "Health and what Alex sees".

Hourly (`todo-jobscan.timer`), no AI calls; writes `jobs/orphans.json` and `jobs/unregistered.json`
(lists of {name, detail}) in the poller's state dir, which `GET /api/jobs` and `todo job list` show.

- **Orphans:** a Pebble project with an open `Watch:` ticket and no registered job working in it
  (a job's project is the nearest `.pebble` folder above its `tickets` or `cwd`). Nothing is
  watching what that ticket waits for.
- **Unregistered:** a crontab line or a user systemd timer's service that runs `claude` or
  `with-claude-token` (directly, or in a script it runs: one level, comments skipped) and is not
  a job. Registered means: wrapped (`todo-job wrap|run`), a generated job timer, or running a
  file inside a registered job's folder. Support pieces are on IGNORE (substring of the command
  or unit name); Alex may add lines to `~/.config/magic-todo/jobscan-ignore`.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path

from . import jobhealth, jobs, jobtimer, pebble
from .store import Store

# Support pieces that call claude and are not jobs (design doc: claude-relogin, autoresume,
# claude-prune-transcripts, usage bars), plus magic-todo's own plumbing (todo-nl, todo-dispatch
# until phase 2 puts it on the runner).
IGNORE = ("claude-relogin", "autoresume", "claude-prune-transcripts", "usage-bar",
          "todo-dispatch", "todo-nl")
CALLS_RE = re.compile(r"(?:^|[\s;&|(`$\"'=/])(?:claude|with-claude-token)(?=[\s;&|)`\"']|$)")
# Inside a script a bare word is not a call (a set of process names, a log line): claude must stand where a
# command goes, be the first item of a python argv list, or be the with-claude-token wrapper.
SCRIPT_CALLS_RE = re.compile(
    r"with-claude-token|(?:^|[;&|(`]|\$\(|\bexec\s|\bthen\s|\bdo\s|\bxargs\s)\s*[\"']?(?:[\w$./~{}-]*/)?claude[\"']?\s+(?:-p|--print)\b"
    r"|\[\s*[\"'](?:[^\"']*/)?claude[\"']\s*,\s*[\"'](?:-p|--print)[\"']")
REGISTERED_RE = re.compile(r"todo-job\s+(?:wrap|run)\b|todo\s+job\s+run\b")
CRON_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")
MAX_SCRIPT = 256 * 1024
WATCH_RE = re.compile(r"\s*watch\b", re.I)


def ignore_list() -> tuple[str, ...]:
    f = Path(os.environ.get("MAGICTODO_CONFIG") or Path.home() / ".config/magic-todo") / "jobscan-ignore"
    try:
        extra = tuple(l.strip() for l in f.read_text().splitlines() if l.strip() and not l.startswith("#"))
    except OSError:
        extra = ()
    return IGNORE + extra


# --- orphans --------------------------------------------------------------------------------

def orphans(store: Store, root: Path | None = None) -> list[dict]:
    covered = {os.path.realpath(d) for j in jobs.listing(store) if (d := jobhealth.project_dir(j))}
    out = []
    for proj in pebble.discover(root or pebble.life_root()):
        if os.path.realpath(proj) in covered:
            continue
        try:   # cheap filter first: pb is about a second per call
            if "watch" not in (Path(proj) / ".pebble/issues.jsonl").read_text(errors="replace").lower():
                continue
            tickets = pebble.read_project(proj)
        except Exception:
            continue
        w = [t for t in tickets if t["status"] == "blocked" and WATCH_RE.match(t["title"])
             and not re.match(r"\s*watch:?\s*zz test", t["title"], re.I) and not t["title"].lower().startswith("zz")]
        if w:
            name = "/".join(Path(proj).parts[-2:])
            out.append({"name": name, "detail": f"{len(w)} open Watch ticket{'s' * (len(w) > 1)}, no job: "
                        + ", ".join(t["id"] for t in w[:4]) + (" ..." if len(w) > 4 else "")})
    return out


def quiet_tickets(root: Path | None = None, days: float = 3.0, now=None) -> list[dict]:
    """In-progress tickets untouched for `days` days, in every Pebble project, with the project's open Watch ticket ids.
    Input of the weekly orphans job (prompts/orphans.md): it decides which ones wait on someone and files the Watch tickets."""
    import datetime as dt
    cutoff = (now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=days)
    out = []
    for proj in pebble.discover(root or pebble.life_root()):
        try:
            if "in_progress" not in (Path(proj) / ".pebble/issues.jsonl").read_text(errors="replace"):
                continue
            tickets = pebble.read_project(proj)
        except Exception:
            continue
        watch = [t["id"] for t in tickets if t["status"] == "blocked" and WATCH_RE.match(t["title"])]
        for t in tickets:
            if t["status"] != "in_progress" or t["title"].lower().startswith("zz"):
                continue
            when = pebble.parse_time(t.get("updated"))
            if when and when.tzinfo is None:
                when = when.replace(tzinfo=dt.timezone.utc)
            if when and when > cutoff:
                continue
            last = (t["comments"] or [{}])[-1].get("text", "")
            out.append({"project": proj, "id": t["id"], "title": t["title"], "updated": t.get("updated"),
                        "last_comment": last[:600], "open_watch_tickets": watch})
    return out


# --- unregistered ---------------------------------------------------------------------------

def _tokens(command: str) -> list[str]:
    """Words of a command line, without redirections (`>> log 2>&1`)."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    out = []
    for i, w in enumerate(words):
        if re.match(r"^\d*>", w) or (i and re.match(r"^\d*>>?$", words[i - 1])):
            continue
        out.append(w)
    return out


def calls_claude(command: str) -> str | None:
    """Why this command counts as calling claude (the command itself, or a script it runs), or None."""
    if CALLS_RE.search(command):
        return "calls claude"
    for tok in _tokens(command):
        p = Path(os.path.expandvars(os.path.expanduser(tok)))
        try:
            if not p.is_file() or p.stat().st_size > MAX_SCRIPT:
                continue
            for ln in p.read_text().splitlines():
                if not ln.lstrip().startswith("#") and SCRIPT_CALLS_RE.search(ln):
                    return f"runs {p.name}, which calls claude"
        except (OSError, UnicodeDecodeError):
            continue
    return None


def cron_commands(text: str) -> list[str]:
    out = []
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("#") or CRON_ENV_RE.match(ln):
            continue
        parts = ln.split(None, 1 if ln.startswith("@") else 5)
        if len(parts) >= (2 if ln.startswith("@") else 6):
            out.append(parts[-1])
    return out


def crontab_text() -> str:
    try:
        r = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout if r.returncode == 0 else ""


def timer_commands(unit_dir: Path) -> list[tuple[str, str]]:
    """(timer name, ExecStart command) of every user timer that is not a generated job timer."""
    out = []
    for t in sorted(unit_dir.glob("*.timer")) if unit_dir.is_dir() else []:
        try:
            if t.read_text().startswith(jobtimer.MARK):
                continue
            body = t.read_text()
        except OSError:
            continue
        m = re.search(r"^Unit=(\S+)", body, re.M)
        svc = unit_dir / (m.group(1) if m else t.stem + ".service")
        try:
            lines = svc.read_text().splitlines()
        except OSError:
            continue
        for ln in lines:
            if ln.startswith("ExecStart="):
                cmd = ln.split("=", 1)[1].lstrip("-@+!:")
                out.append((t.name, cmd.replace("%h", str(Path.home()))))
    return out


def unregistered(store: Store, crontab: str | None = None, unit_dir: Path | None = None) -> list[dict]:
    roots = [str(Path(p).resolve()) + os.sep for j in jobs.listing(store) for p in (j["cwd"], j["tickets"]) if p]
    skip = ignore_list()

    def in_job(command: str) -> bool:
        for tok in _tokens(command):
            tok = os.path.expandvars(os.path.expanduser(tok))
            if tok.startswith("/") and any(os.path.realpath(tok).startswith(r) for r in roots):
                return True
        return False

    found = []
    items = [("cron", c, c) for c in cron_commands(crontab_text() if crontab is None else crontab)]
    items += [("timer", name, cmd) for name, cmd in timer_commands(unit_dir or jobtimer.unit_dir())]
    for kind, label, cmd in items:
        if any(s in cmd or s in label for s in skip):
            continue
        if REGISTERED_RE.search(cmd) or in_job(cmd):
            continue
        why = calls_claude(cmd)
        if why:
            nm = label if kind == "timer" else "cron: " + next(
                (Path(t).name for t in reversed(_tokens(cmd)) if t.startswith("/") and not t.startswith("/dev/")), cmd[:40])
            found.append({"name": nm, "detail": f"{why}; {cmd[:140]}"})
    seen = set()
    return [f for f in found if not (f["detail"] in seen or seen.add(f["detail"]))]


def scan(store: Store, **kw) -> dict:
    return {"orphans": orphans(store, kw.get("root")), "unregistered": unregistered(store, kw.get("crontab"), kw.get("unit_dir"))}


def write(result: dict) -> None:
    d = jobhealth.jobs_dir()
    d.mkdir(parents=True, exist_ok=True)
    for k in ("orphans", "unregistered"):
        tmp = d / f".{k}.json.tmp"
        tmp.write_text(json.dumps(result[k], indent=1, ensure_ascii=False))
        tmp.replace(d / f"{k}.json")


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="todo-jobscan", description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print; write nothing")
    ap.add_argument("--quiet-tickets", action="store_true",
                    help="print (JSON) the in-progress tickets quiet for 3 days, for the weekly orphans job; write nothing")
    a = ap.parse_args(argv)
    if a.quiet_tickets:
        print(json.dumps(quiet_tickets(), indent=1, ensure_ascii=False))
        return 0
    r = scan(Store())
    if not a.dry_run:
        write(r)
    for k in ("orphans", "unregistered"):
        for x in r[k]:
            print(f"{k[:-1] if k == 'orphans' else k:<13} {x['name']}  {x['detail']}")
    if not any(r.values()):
        print("no orphans, nothing unregistered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
