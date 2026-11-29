"""Rotation of the state dir's growing files (MTD-v3cow6): `todo-rotate [--dry-run]`, daily.

- dispatch/logs/: raw run streams (steps are in todo.db). Files older than GZIP_DAYS are gzipped (metrics
  backfill reads .jsonl.gz); older than DELETE_DAYS they are deleted, except those of a task that is
  still open (the file name starts with the task id, then `_`).
- metrics.db: http rows older than HTTP_DAYS become http_daily counts (metrics.prune_http).
- work/<task id>/: only reported, never touched. Folders no artifact points into and whose task is gone or
  done are the candidates Alex decides on (ticket "Ask Alex").
- shares/<project>/<task id>/ (parallel jobs, docs/parallel-jobs.md "Cleanup"): deleted when the task has been
  done or archived (or gone) for SHARE_DAYS, no run of it is going or has a reply queued, it has no unlanded
  commits and `sl status` (untracked files included) is empty. The commits are in the shared store, so the
  folder is regenerable; `share.ensure` makes it again if the task ever runs there. The rest are reported.
"""

from __future__ import annotations

import argparse
import datetime as dt
import filecmp
import gzip
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import metrics
from .runner import ddir
from .store import Store

GZIP_DAYS = 14
DELETE_DAYS = 90
HTTP_DAYS = 90
KEEP_SUFFIXES = (".gz",)
SHARE_DAYS = 7
LIVE_RUN = ("starting", "running", "finishing")


def _task_of(name: str) -> str | None:
    head = name.split("_", 1)[0]
    return head if "_" in name and head.isalnum() and len(head) == 4 else None


def rotate_logs(logs: Path, open_tasks: set[str], now: float | None = None, dry_run: bool = False,
                gzip_days: int = GZIP_DAYS, delete_days: int = DELETE_DAYS) -> dict:
    now = now or time.time()
    out = {"gzipped": 0, "gzip_bytes": 0, "deleted": 0, "deleted_bytes": 0, "kept_open": 0}
    if not logs.is_dir():
        return out
    for f in sorted(logs.iterdir()):
        if not f.is_file() or f.name.startswith("."):
            continue
        st = f.stat()
        age = (now - st.st_mtime) / 86400
        if age > delete_days:
            if _task_of(f.name) in open_tasks:
                out["kept_open"] += 1
                continue
            out["deleted"] += 1
            out["deleted_bytes"] += st.st_size
            if not dry_run:
                f.unlink()
        elif age > gzip_days and not f.name.endswith(KEEP_SUFFIXES) and st.st_size:
            out["gzipped"] += 1
            out["gzip_bytes"] += st.st_size
            if not dry_run:
                tmp = f.with_name("." + f.name + ".gz.tmp")
                with open(f, "rb") as src, gzip.open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.utime(tmp, (st.st_atime, st.st_mtime))   # keep the run's time for backfill and aging
                os.replace(tmp, f.with_name(f.name + ".gz"))
                f.unlink()
    return out


def _size(p: Path) -> int:
    n = 0
    for root, _, files in os.walk(p):
        for x in files:
            try:
                n += os.lstat(os.path.join(root, x)).st_size
            except OSError:
                pass
    return n


def report_work(work: Path, tasks: dict, artifacts: list[dict]) -> list[dict]:
    """One row per work/<id> folder: size, whether it is safe to consider (no artifact points in, task
    done or gone). Nothing is changed."""
    targets = [a["target"] for a in artifacts if a.get("kind") == "file"]
    rows = []
    if not work.is_dir():
        return rows
    for d in sorted(work.iterdir()):
        if not d.is_dir():
            continue
        t = tasks.get(d.name)
        prefix = str(d) + os.sep
        refd = any(x == str(d) or x.startswith(prefix) for x in targets)
        notes = bool(t and str(d) in (t.get("notes") or ""))
        live = bool(t and t.get("status") == "open" and not t.get("archived"))
        rows.append({"id": d.name, "bytes": _size(d), "artifact": refd, "notes": notes, "open": live,
                     "candidate": not (refd or notes or live)})
    return rows


def _finished_at(t: dict | None, share: Path) -> float | None:
    """When the task stopped being open (epoch seconds); None while it is open. A task that is gone
    counts from the share's own mtime."""
    if t is None:
        return share.stat().st_mtime
    if t.get("status") == "open" and not t.get("archived"):
        return None
    stamp = t.get("archived") or t.get("completed") or t.get("updated")
    try:
        return dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return share.stat().st_mtime


def _share_busy(runs: dict) -> set[str]:
    from .runner import queued_reply
    return {str(r["share"]) for r in runs.values()
            if r.get("share") and (r.get("status") in LIVE_RUN or queued_reply(r))}


def clean_shares(root: Path, tasks: dict, runs: dict, now: float | None = None, dry_run: bool = False,
                 days: int = SHARE_DAYS) -> list[dict]:
    """One row per share under `root` (shares/<project>/<task>): deleted, or kept with the reason."""
    from . import share as sh
    now = now or time.time()
    busy = _share_busy(runs)
    rows = []
    if not root.is_dir():
        return rows
    for proj in sorted(root.iterdir()):
        if not proj.is_dir() or proj.name.startswith("_"):
            continue
        for d in sorted(proj.iterdir()):
            if not d.is_dir() or d.name.startswith("_"):
                continue
            row = {"project": proj.name, "id": d.name, "path": str(d), "bytes": _size(d), "deleted": False}
            row["why"] = _keep_share(d, tasks.get(d.name), busy, now, days, sh)
            if row["why"] is None:
                row["deleted"] = True
                if not dry_run:
                    shutil.rmtree(d)   # does not follow the share's symlinks (venv, node_modules)
            rows.append(row)
    return rows


def _own_extra(d: Path, main: Path, line: str) -> bool:
    """An untracked entry the share setup made itself: a link into the main copy (`links`) or a copy
    still identical to the main copy's file (`copies`). Shares made before `.sl/share-ignore` existed
    list their `venv` link as `? venv`; that is not work to keep."""
    if not line.startswith("? "):
        return False
    rel = line[2:]
    p, src = d / rel, main / rel
    if p.is_symlink():
        return os.path.realpath(p) == os.path.realpath(src)
    return p.is_file() and src.is_file() and filecmp.cmp(p, src, shallow=False)


def _keep_share(d: Path, t: dict | None, busy: set[str], now: float, days: int, sh) -> str | None:
    """Why share `d` stays, or None when it may go."""
    when = _finished_at(t, d)
    if when is None:
        return "task open"
    age = (now - when) / 86400
    if age < days:
        return f"task finished {age:.0f} d ago"
    if str(d) in busy:
        return "a run is going or a reply is queued"
    try:
        main = Path((d / ".sl" / "sharedpath").read_text().strip()).parent
    except OSError:
        return "not a share (no .sl/sharedpath)"
    if not (main / ".sl").is_dir():
        return f"main copy {main} not found"
    try:
        ahead = sh.unlanded(d, main)
        if ahead:
            return f"{len(ahead)} unlanded commit(s)"
        status = [ln for ln in sh.sl(d, "status").stdout.splitlines()
                  if ln.strip() and not _own_extra(d, main, ln)]
    except (sh.ShareError, OSError, subprocess.TimeoutExpired) as e:
        return f"sl failed: {str(e)[:120]}"
    if status:
        return f"{len(status)} uncommitted or untracked file(s): " + ", ".join(ln[2:] for ln in status[:3])
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="todo-rotate", description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="say what would change; change nothing")
    args = ap.parse_args(argv)
    store = Store()
    tasks = store.read()
    open_tasks = {i for i, t in tasks.items() if t.get("status") == "open" and not t.get("archived")}
    tag = "would " if args.dry_run else ""
    r = rotate_logs(ddir() / "logs", open_tasks, dry_run=args.dry_run)
    mb = lambda n: f"{n / 1e6:.1f} MB"   # noqa: E731
    print(f"logs: {tag}gzip {r['gzipped']} file(s) ({mb(r['gzip_bytes'])}), {tag}delete {r['deleted']} "
          f"({mb(r['deleted_bytes'])}), kept {r['kept_open']} of open tasks")
    h = metrics.prune_http(HTTP_DAYS, dry_run=args.dry_run)
    print(f"metrics http: {tag}roll up {h['rows']} row(s) over {h['days']} day(s) older than {h['cutoff'][:10]}")
    from .dispatch import work_root
    w = report_work(work_root(), tasks, store.artifacts())
    cand = [x for x in w if x["candidate"]]
    print(f"work: {len(w)} folder(s), {mb(sum(x['bytes'] for x in w))}; "
          f"{len(cand)} unreferenced and not open ({mb(sum(x['bytes'] for x in cand))}); left alone")
    from .share import shares_root
    rows = clean_shares(shares_root(), tasks, store.runs(), dry_run=args.dry_run)
    gone = [x for x in rows if x["deleted"]]
    print(f"shares: {len(rows)}, {mb(sum(x['bytes'] for x in rows))}; {tag}delete {len(gone)} landed and finished "
          f"({mb(sum(x['bytes'] for x in gone))})")
    for x in rows:
        if not x["deleted"] and not x["why"].startswith(("task open", "task finished")):
            print(f"  kept {x['project']}/{x['id']}: {x['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
