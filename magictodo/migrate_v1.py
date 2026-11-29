"""One-time move of the v1 JSON store into the SQLite database (done 2026-11-09).

    venv/bin/python -m magictodo.migrate_v1            # the live store
    venv/bin/python -m magictodo.migrate_v1 --check    # what it would do, changing nothing

Copies data/tasks.json, data/events.jsonl and dispatch/state.json into an archive folder
first (copies: data/ is in Drive and the export rewrites the same files in place). Opening
the store creates the database and imports the JSON files, unless some process already did
that (on 2026-11-09 the per-minute todo-keep run did, minutes before this ran). Then it adds
the Claude runs from state.json (a run the database already has is merged: starts and
attempts add up), checks that the database holds every v1 task and begins with the v1 event
log, exports, and moves the retired state.json and lock files into the archive. Stop the
services first (README.md, Database).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

from .store import PROJECT_ROOT, Store, default_data_dir, read_v1, save_run


def migrate(data_dir: Path, state_json: Path, db: Path, archive: Path, check: bool = False) -> dict:
    data_dir, state_json, db, archive = Path(data_dir), Path(state_json), Path(db), Path(archive)
    if not state_json.exists() and db.exists():
        raise SystemExit(f"{db} exists and {state_json} is gone: already migrated")
    tasks, lines = read_v1(data_dir)
    st = json.loads(state_json.read_text()) if state_json.exists() else {"runs": {}}
    plan = {"tasks": len(tasks), "events": len(lines), "runs": len(st["runs"]),
            "running": [k for k, r in st["runs"].items() if r["status"] == "running"],
            "db": str(db), "db_exists": db.exists(), "archive": str(archive)}
    if check:
        return plan
    archive.mkdir(parents=True, exist_ok=False)
    for f in ("tasks.json", "events.jsonl"):
        if (data_dir / f).exists():
            shutil.copy2(data_dir / f, archive / f)
    if state_json.exists():
        shutil.copy2(state_json, archive / "dispatch-state.json")

    store = Store(data_dir, db=db)
    with store.write() as conn:   # opening a new database imported tasks.json + events.jsonl
        have = {r["key"]: json.loads(r["body"]) for r in conn.execute("SELECT key, body FROM runs")}
        for key, rec in st["runs"].items():
            if key in have:   # started again by the new code: one record, every start
                newer = have[key]
                rec = {**rec, **newer, "starts": [*rec.get("starts", []), *newer.get("starts", [])],
                       "attempts": rec.get("attempts", 0) + newer.get("attempts", 0)}
            save_run(conn, key, rec)
        for k, v in st.items():
            if k != "runs":
                conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                             (f"dispatch.{k}", json.dumps(v)))

    got_tasks, got_events = store.dump()
    problems = []
    if {t["id"] for t in tasks} - {t["id"] for t in got_tasks}:
        problems.append("tasks missing from the database")
    if [b for _, b in got_events][:len(lines)] != [ln.strip() for ln in lines]:
        problems.append("the database's event log does not begin with events.jsonl")
    if set(st["runs"]) - set(store.runs()):
        problems.append("runs missing from the database")
    if problems:
        raise SystemExit(f"migration check failed ({'; '.join(problems)}); {db} left for inspection, "
                         f"originals copied to {archive}")
    store.export()
    for p in (state_json, state_json.with_name("state.lock"), data_dir / ".lock"):
        if p.exists():
            shutil.move(str(p), str(archive / f"{p.parent.name}-{p.name}"))
    return plan


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="migrate_v1", description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="say what would happen; change nothing")
    a = ap.parse_args(argv)
    data = default_data_dir()
    store = Store(data)
    state_json = Path.home() / ".local/share/magic-todo/dispatch/state.json"
    stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M")
    archive = PROJECT_ROOT / "_archive" / f"v1-json-store-{stamp}"
    plan = migrate(data, state_json, store.db_path, archive, check=a.check)
    print(json.dumps(plan, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
