"""bin/todo-snapshot and `todo restore`: dated copies of the task data, and putting one back.

A snapshot is data/snapshots/YYYY-MM-DD/ holding tasks.json and events.jsonl (the export
formats, read from the database in one transaction so they agree with each other) plus
todo-backup.db, a copy of the whole database (Claude runs included) made with the SQLite
backup API. A run makes no snapshot when both JSON files are byte-identical to the latest
one. Nothing is overwritten: a second, different snapshot on the same day is YYYY-MM-DD.2,
then .3, ... The JSON pair stays forever; only the newest KEEP_DBS snapshots keep their
todo-backup.db (each ~100 MB, and every newer one holds what an older one did; MTD-qm4a31).
Every run then trims old step data (Store.trim_steps: archived outside Drive first) and
refreshes the export in data/ (the daily floor under the after-every-change export),
data/todo-backup.db included if the database changed.

`todo-snapshot --db` (todo-backup.timer, hourly) only refreshes data/todo-backup.db, and only
when the database changed since its last copy: changes no longer remake it (MTD-jfuy25).

restore() copies a snapshot's JSON files into a directory that is not the live data dir and
has no task files in it yet, so restoring can never clobber the real list. Opening a store
there imports them. See README.md (Backups).
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import sys
from pathlib import Path

from .model import TodoError
from .store import BACKUP_NAME, Store, default_data_dir, is_live, render_events, render_tasks

FILES = ("tasks.json", "events.jsonl")
KEEP_DBS = 7   # snapshots that keep their todo-backup.db; older ones keep only the JSON pair
NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:\.(\d+))?$")


def snapshots_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "snapshots"


def list_snapshots(data_dir: Path) -> list[Path]:
    """Snapshot dirs, oldest first."""
    root = snapshots_dir(data_dir)
    if not root.is_dir():
        return []
    found = []
    for p in root.iterdir():
        m = NAME.match(p.name)
        if p.is_dir() and m:
            found.append(((m[1], int(m[2] or 1)), p))
    return [p for _, p in sorted(found)]


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def snapshot(data_dir: str | Path | None = None, day: dt.date | None = None) -> Path | None:
    """Take a snapshot; return its dir, or None when nothing changed since the last one."""
    store = Store(data_dir)
    day = day or dt.date.today()
    tasks, events = store.dump()
    if not tasks and not events:
        raise TodoError(f"no task data in {store.db_path}")
    current = {"tasks.json": render_tasks(tasks), "events.jsonl": render_events([b for _, b in events])}
    existing = list_snapshots(store.dir)
    if existing and all(_read(existing[-1] / f) == current[f] for f in FILES):
        return None
    target = snapshots_dir(store.dir) / day.isoformat()
    n = 1
    while target.exists():
        n += 1
        target = snapshots_dir(store.dir) / f"{day.isoformat()}.{n}"
    tmp = target.with_name("." + target.name + ".tmp")
    tmp.mkdir(parents=True)
    for f, body in current.items():
        (tmp / f).write_bytes(body)
    store.backup(tmp / BACKUP_NAME)   # may hold a change or two newer than the JSON; never older
    os.replace(tmp, target)  # a half-written snapshot never looks like a real one
    return target


def prune_dbs(data_dir: Path, keep: int = KEEP_DBS) -> list[Path]:
    """Delete todo-backup.db from all but the newest `keep` snapshots; return what went."""
    gone = []
    for s in list_snapshots(Path(data_dir))[:-keep or None]:
        db = s / BACKUP_NAME
        if db.exists():
            db.unlink()
            gone.append(db)
    return gone


def resolve_snapshot(name: str, data_dir: Path | None = None) -> Path:
    """A snapshot given as a path, or by name (2026-11-09, 2026-11-09.2) under the live data dir."""
    p = Path(name).expanduser()
    if p.is_dir():
        return p
    q = snapshots_dir(data_dir or default_data_dir()) / name
    if q.is_dir():
        return q
    raise TodoError(f"no snapshot {name!r} (not a directory, and not in {q.parent})")


def restore(src: str | Path, dest: str | Path, live: str | Path | None = None) -> dict:
    """Copy a snapshot's files into dest (never the live data dir); return dest's tasks."""
    src = resolve_snapshot(str(src), Path(live) if live else None)
    dest = Path(dest).expanduser()
    live = Path(live) if live else default_data_dir()
    if dest.resolve() == live.resolve() or is_live(dest):
        raise TodoError(f"refusing to restore into the live data dir {live}; "
                        "restore elsewhere and swap by hand (README.md, Backups)")
    if not (src / "tasks.json").exists():
        raise TodoError(f"{src} has no tasks.json")
    clash = [f for f in (*FILES, "todo.db") if (dest / f).exists()]
    if clash:
        raise TodoError(f"{dest} already has {', '.join(clash)}; restore into an empty directory")
    dest.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        if (src / f).exists():
            shutil.copy2(src / f, dest / f)
    return Store(dest).read()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="todo-snapshot", description=__doc__.split("\n")[0])
    p.add_argument("--list", action="store_true", help="list existing snapshots")
    p.add_argument("--db", action="store_true",
                   help="only refresh data/todo-backup.db, if the database changed since its last copy")
    args = p.parse_args(argv)
    data = default_data_dir()
    if args.db:
        Store(data).export(backup=True)
        return 0
    if args.list:
        for s in list_snapshots(data):
            print(s.name)
        return 0
    try:
        made = snapshot(data)
    except TodoError as e:
        print(f"todo-snapshot: {e}", file=sys.stderr)
        return 1
    pruned = prune_dbs(data)
    store = Store(data)
    trimmed = store.trim_steps()
    store.export(backup=True)
    print(f"snapshot {made}" if made else "unchanged since the last snapshot; none taken")
    if pruned or trimmed:
        print(f"dropped todo-backup.db from {len(pruned)} old snapshot(s); trimmed {trimmed} old step(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
