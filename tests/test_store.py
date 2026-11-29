"""The SQLite store: where the database lives, import of the v1 files, export, nesting,
schema migrations and the one-time live migration. Always against temp dirs."""

import json
import sqlite3

import pytest

from magictodo import ops, store as store_mod
from magictodo.migrate_v1 import migrate
from magictodo.store import MIGRATIONS, Store, db_path_for, is_live


def add(s, title, **kw):
    with s.transaction("test") as txn:
        return ops.add(txn, title, **kw)


def test_live_dir_keeps_its_database_outside_drive(tmp_path):
    live = store_mod.PROJECT_ROOT / "data"
    assert is_live(live) and db_path_for(live) == store_mod.LIVE_DB
    assert not is_live(tmp_path) and db_path_for(tmp_path) == tmp_path / "todo.db"


def test_main_copys_data_is_live_from_a_share(tmp_path, monkeypatch):
    """A parallel job runs from a share; MAGICTODO_DATA names the main copy's data/."""
    main = tmp_path / "main"
    (main / "data").mkdir(parents=True)
    monkeypatch.setattr(store_mod, "MAIN_ROOT", main)
    assert is_live(main / "data") and db_path_for(main / "data") == store_mod.LIVE_DB


def test_export_after_every_change(tmp_path):
    s = Store(tmp_path)
    a = add(s, "ZZ test one", tags=["x"])
    add(s, "ZZ test two")
    exported = json.loads((tmp_path / "tasks.json").read_text())
    assert exported["version"] == 1
    assert [t["title"] for t in exported["tasks"]] == ["ZZ test one", "ZZ test two"]
    assert exported["tasks"][0] == s.read()[a["id"]]
    lines = (tmp_path / "events.jsonl").read_text().splitlines()
    assert [json.loads(x)["op"] for x in lines] == ["add", "add"]
    backup = sqlite3.connect(tmp_path / "todo-backup.db")   # made by the first change, when missing
    assert backup.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1
    assert (tmp_path / "todo.changed").exists()


def test_db_copy_is_not_remade_per_change_only_when_asked_and_changed(tmp_path):
    # MTD-jfuy25: Insync re-uploaded the whole ~100 MB copy on every change.
    s = Store(tmp_path)
    add(s, "ZZ test one")
    copy = tmp_path / "todo-backup.db"
    ino = copy.stat().st_ino
    add(s, "ZZ test two")
    assert copy.stat().st_ino == ino                      # a change leaves the copy alone
    s.export(backup=True)                                 # todo-backup.timer: changed, so copied
    assert copy.stat().st_ino != ino
    assert sqlite3.connect(copy).execute("SELECT count(*) FROM tasks").fetchone()[0] == 2
    ino = copy.stat().st_ino
    s.export(backup=True)                                 # nothing changed since: left alone
    assert copy.stat().st_ino == ino
    copy.unlink()
    s.export()                                            # missing: any export makes it
    assert copy.exists()


def test_unchanged_export_files_are_not_rewritten(tmp_path):
    s = Store(tmp_path)
    add(s, "ZZ test one")
    names = ("tasks.json", "events.jsonl", "jobs.json", "views.json", "states.json", ".export.json")
    before = {n: (tmp_path / n).stat().st_ino for n in names}
    s.export()
    assert {n: (tmp_path / n).stat().st_ino for n in names} == before
    add(s, "ZZ test two")
    assert (tmp_path / "tasks.json").stat().st_ino != before["tasks.json"]
    assert (tmp_path / "views.json").stat().st_ino == before["views.json"]


def test_events_are_appended_and_rewritten_if_the_file_was_touched(tmp_path):
    s = Store(tmp_path)
    add(s, "ZZ test one")
    add(s, "ZZ test two")
    ev = tmp_path / "events.jsonl"
    ev.write_text("garbage\n")            # someone edited the export: it is rewritten whole
    add(s, "ZZ test three")
    assert [json.loads(x)["op"] for x in ev.read_text().splitlines()] == ["add"] * 3


def test_cached_export_matches_a_full_render(tmp_path):
    # MTD-pw99pi: tasks.json is built from cached per-row chunks and events.jsonl from the tail;
    # both must stay byte for byte what render_tasks / render_events give, edits included.
    s = Store(tmp_path)
    a = add(s, "ZZ test one", tags=["x"], notes="línea\nzwei")
    add(s, "ZZ test two")
    with s.transaction("test") as txn:
        txn.set(a["id"], title="ZZ test one edited", weird={"n": 3.0, "l": [1, None]})
        txn.emit("edit", a["id"])
    tasks, events = s.dump()
    assert (tmp_path / "tasks.json").read_bytes() == store_mod.render_tasks(tasks)
    assert (tmp_path / "events.jsonl").read_bytes() == store_mod.render_events([b for _, b in events])
    assert store_mod.render_chunks([]) == store_mod.render_tasks([])


def test_events_file_ahead_of_the_database_is_rewritten(tmp_path):
    s = Store(tmp_path)
    add(s, "ZZ test one")
    add(s, "ZZ test two")
    state = tmp_path / ".export.json"
    st = json.loads(state.read_text())
    state.write_text(json.dumps({**st, "seq": st["seq"] + 50}))   # as if exported from a longer history
    s.export()
    assert [json.loads(x)["op"] for x in (tmp_path / "events.jsonl").read_text().splitlines()] == ["add", "add"]


def test_read_gives_fresh_dicts_from_the_row_cache(tmp_path):
    s = Store(tmp_path)
    a = add(s, "ZZ test one", tags=["x"])
    t = s.read()[a["id"]]
    t["tags"].append("mutated")              # a caller's change must not leak into the cache
    assert s.read()[a["id"]]["tags"] == ["x"]
    with s.transaction("test") as txn:       # nor an in-place change inside a transaction go unsaved
        txn.tasks[a["id"]]["tags"].append("y")
        txn.emit("edit", a["id"])
    assert s.read()[a["id"]]["tags"] == ["x", "y"]


def test_deferred_export_runs_in_the_background(tmp_path):
    s = Store(tmp_path)
    s.defer_exports(settle=1.0)
    add(s, "ZZ test one")
    assert not (tmp_path / "tasks.json").exists()         # the write did not wait for it
    assert (tmp_path / "todo.changed").exists()           # the dispatcher is still told at once
    import time
    for _ in range(200):
        if (tmp_path / "tasks.json").exists():
            break
        time.sleep(0.05)
    assert [t["title"] for t in json.loads((tmp_path / "tasks.json").read_text())["tasks"]] == ["ZZ test one"]
    add(s, "ZZ test two")
    s.flush_exports()
    assert len(json.loads((tmp_path / "tasks.json").read_text())["tasks"]) == 2


def test_v1_files_are_imported_byte_for_byte(tmp_path):
    src = tmp_path / "v1"
    s = Store(src)
    t = add(s, "ZZ test toilets", repeat={"every": "3w", "from": "completion"}, tags=["house"])
    with s.transaction("test") as txn:
        ops.complete(txn, t["id"])
    with s.transaction("test") as txn:
        txn.set(t["id"], weird=[1, 2])        # an unknown field survives
        txn.emit("edit", t["id"])
    copy = tmp_path / "copy"
    copy.mkdir()
    for f in ("tasks.json", "events.jsonl"):
        (copy / f).write_bytes((src / f).read_bytes())
    c = Store(copy)
    assert c.read() == s.read()
    assert c.events() == s.events()
    assert c.read()[t["id"]]["weird"] == [1, 2]
    c.export()
    for f in ("tasks.json", "events.jsonl"):
        assert (copy / f).read_bytes() == (src / f).read_bytes()


def test_events_for_a_task_include_changes_to_it(tmp_path):
    s = Store(tmp_path)
    p = add(s, "ZZ test parent")
    c = add(s, "ZZ test child", parent=p["id"])
    with s.transaction("test") as txn:
        ops.complete(txn, p["id"])               # completes the child too
    assert [e["op"] for e in s.events(c["id"])] == ["add", "done"]


def test_nested_transactions_commit_together_and_roll_back_together(tmp_path):
    s = Store(tmp_path)
    t = add(s, "ZZ test job")
    with s.dispatch_state() as box:
        box["state"]["runs"]["k"] = {"task": t["id"], "title": "x", "status": "running", "attempts": 1,
                                     "starts": ["2026-11-09T10:00:00"]}
        with s.transaction("test") as txn:
            ops.edit(txn, t["id"], notes="inside")
        assert s.read()[t["id"]]["notes"] == "inside"   # visible inside the outer transaction
    assert s.runs()["k"]["status"] == "running" and s.read()[t["id"]]["notes"] == "inside"

    with pytest.raises(ZeroDivisionError):
        with s.dispatch_state() as box:
            box["state"]["runs"]["k"]["status"] = "done"
            with s.transaction("test") as txn:
                ops.edit(txn, t["id"], notes="lost")
            1 / 0
    assert s.runs()["k"]["status"] == "running" and s.read()[t["id"]]["notes"] == "inside"
    assert json.loads((tmp_path / "tasks.json").read_text())["tasks"][0]["notes"] == "inside"


def test_runs_only_change_does_not_touch_the_task_stamp(tmp_path):
    s = Store(tmp_path)
    t = add(s, "ZZ test job")
    stamp = tmp_path / "todo.changed"
    stamp.unlink()
    rev = s.version()
    with s.dispatch_state() as box:
        box["state"]["runs"]["k"] = {"task": t["id"], "title": "x", "status": "running", "attempts": 1}
        box["state"]["cap_noted"] = "2026-11-09"
    assert not stamp.exists() and s.version() == rev
    with s.dispatch_state() as box:
        assert box["state"]["cap_noted"] == "2026-11-09"
    add(s, "ZZ test two")
    assert stamp.exists() and s.version() != rev


def test_schema_migrations_run_in_order(tmp_path, monkeypatch):
    s = Store(tmp_path)
    add(s, "ZZ test one")
    con = sqlite3.connect(tmp_path / "todo.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    con.close()
    monkeypatch.setattr(store_mod, "MIGRATIONS", [*MIGRATIONS, ["CREATE TABLE later (x TEXT)"]])
    s2 = Store(tmp_path)
    assert len(s2.read()) == 1
    con = sqlite3.connect(tmp_path / "todo.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) + 1
    assert con.execute("SELECT count(*) FROM later").fetchone()[0] == 0


def test_migrate_v1(tmp_path):
    data = tmp_path / "data"
    v1 = Store(tmp_path / "make")        # make some v1-format files
    t = add(v1, "ZZ test job", assignee="claude")
    data.mkdir()
    for f in ("tasks.json", "events.jsonl"):
        (data / f).write_bytes((tmp_path / "make" / f).read_bytes())
    (data / ".lock").write_text("")
    disp = tmp_path / "state" / "dispatch"
    disp.mkdir(parents=True)
    runs = {f"{t['id']}@new": {"task": t["id"], "title": "ZZ test job", "status": "done", "attempts": 1,
                               "starts": ["2026-11-09T10:00:00"], "finished": "2026-11-09T10:05:00",
                               "result": "ok"}}
    (disp / "state.json").write_text(json.dumps({"runs": runs, "cap_noted": "2026-11-08"}))
    (disp / "state.lock").write_text("")
    before = {f: (data / f).read_bytes() for f in ("tasks.json", "events.jsonl")}
    db, archive = tmp_path / "live" / "todo.db", tmp_path / "archive"

    plan = migrate(data, disp / "state.json", db, archive, check=True)
    assert plan["tasks"] == 1 and plan["runs"] == 1 and not db.exists() and not archive.exists()

    migrate(data, disp / "state.json", db, archive)
    s = Store(data, db=db)
    assert {k: {a: b for a, b in r.items() if a != "seen"} for k, r in s.runs().items()} == runs and len(s.read()) == 1 and len(s.events()) == 1
    with s.dispatch_state() as box:
        assert box["state"]["cap_noted"] == "2026-11-08"
    for f, body in before.items():
        assert (data / f).read_bytes() == body          # the export reproduces the v1 files
        assert (archive / f).read_bytes() == body       # and the originals are archived
    assert (archive / "dispatch-state.json").exists() and not (disp / "state.json").exists()
    assert not (data / ".lock").exists() and not (disp / "state.lock").exists()
    with pytest.raises(SystemExit, match="already migrated"):
        migrate(data, disp / "state.json", db, tmp_path / "archive2")


def test_migrate_v1_after_something_already_opened_the_store(tmp_path):
    """What happened live: a poller created the database from the JSON files and the new
    dispatcher started a run that state.json also has; the migration merges them."""
    data, db = tmp_path / "data", tmp_path / "live" / "todo.db"
    v1 = Store(tmp_path / "make")
    t = add(v1, "ZZ test job", assignee="claude")
    data.mkdir()
    for f in ("tasks.json", "events.jsonl"):
        (data / f).write_bytes((tmp_path / "make" / f).read_bytes())
    key = f"{t['id']}@new"
    old = {"task": t["id"], "title": "ZZ test job", "status": "running", "attempts": 1,
           "starts": ["2026-11-09T20:07:17"]}
    (tmp_path / "state.json").write_text(json.dumps({"runs": {key: old}}))
    s = Store(data, db=db)
    with s.dispatch_state() as box:
        box["state"]["runs"][key] = {**old, "starts": ["2026-11-09T20:39:07"], "unit": "u"}
    add(s, "ZZ test added after")
    migrate(data, tmp_path / "state.json", db, tmp_path / "archive")
    r = Store(data, db=db).runs()[key]
    assert r["attempts"] == 2 and r["starts"] == ["2026-11-09T20:07:17", "2026-11-09T20:39:07"]
    assert r["unit"] == "u" and len(Store(data, db=db).read()) == 2


def test_a_version_2_database_gets_steps(tmp_path):
    """Migration 3: the steps table and runs.rev; an existing run keeps its record."""
    db = tmp_path / "todo.db"
    con = sqlite3.connect(db)
    for stmt in MIGRATIONS[0] + MIGRATIONS[1]:
        con.execute(stmt)
    con.execute("PRAGMA user_version = 2")
    con.execute("INSERT INTO meta (key, value) VALUES ('created', '{}')")
    con.execute("INSERT INTO runs (key, task, status, body) VALUES ('ab12@new', 'ab12', 'done', "
                "'{\"task\": \"ab12\", \"status\": \"done\"}')")
    con.commit()
    con.close()
    s = Store(tmp_path)
    assert s.runs() == {"ab12@new": {"task": "ab12", "status": "done", "seen": "1970-01-01T00:00:00"}}
    assert s.cursor() == (0, 0)
    a = s.add_step("ab12", "ab12@new", "tool", "Read x", {"tool": "Read"})
    b = s.update_step(a["id"], {"ok": True})
    assert b["data"] == {"tool": "Read", "ok": True} and b["rev"] > a["rev"]
    assert [x["id"] for x in s.steps(task="ab12", since_rev=a["rev"])] == [a["id"]]
    assert s.cursor() == (b["rev"], 0)
    assert sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)


def drop_jobs_migration(con):
    """Undo migration 5 (the jobs registry), to test the migrations after and before it."""
    for t in ("jobs", "job_due", "job_seen", "artifacts", "client_ops"):   # artifacts: 6, client_ops: 7
        con.execute(f"DROP TABLE {t}")
    con.execute("DROP INDEX runs_job")
    con.execute("ALTER TABLE runs DROP COLUMN seen")   # 9
    con.execute("ALTER TABLE tasks DROP COLUMN priority")   # 10
    con.execute("ALTER TABLE tasks DROP COLUMN blocked_by")   # 12
    con.execute("ALTER TABLE tasks DROP COLUMN estimate")   # 13
    con.execute("ALTER TABLE tasks DROP COLUMN started")   # 13
    con.execute("DROP TABLE saved_views")   # 14
    con.execute("ALTER TABLE runs DROP COLUMN job")
    con.execute("ALTER TABLE steps DROP COLUMN job")


def test_a_version_4_database_gets_the_jobs_registry(tmp_path):
    """Migration 5 is additive: existing tasks, runs and steps are untouched and gain job = NULL."""
    s = Store(tmp_path)
    t = add(s, "ZZ test one")
    s.add_step("abcd", "abcd@new", "text", "hello")
    con = sqlite3.connect(tmp_path / "todo.db")
    con.execute("INSERT INTO runs (key, task, status, body) VALUES ('abcd@new', 'abcd', 'done', '{}')")
    drop_jobs_migration(con)
    con.execute("PRAGMA user_version = 4")
    con.commit()
    con.close()
    s = Store(tmp_path)
    assert s.read()[t["id"]]["title"] == "ZZ test one"
    con = sqlite3.connect(tmp_path / "todo.db")
    assert con.execute("SELECT job FROM runs").fetchall() == [(None,)]
    assert con.execute("SELECT job, summary FROM steps").fetchall() == [(None, "hello")]
    assert con.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)


def test_a_version_3_database_gets_task_positions(tmp_path):
    """Migration 4: tasks.position (hand order). Existing tasks keep everything, with no position."""
    s = Store(tmp_path)
    t = add(s, "ZZ test one")
    con = sqlite3.connect(tmp_path / "todo.db")
    con.execute("ALTER TABLE tasks DROP COLUMN position")
    drop_jobs_migration(con)
    con.execute("PRAGMA user_version = 3")
    con.commit()
    con.close()
    s = Store(tmp_path)
    assert s.read()[t["id"]] == {**t, "position": None}
    with s.transaction("test") as txn:
        txn.set(t["id"], position=2.5)
        txn.emit("move", t["id"])
    assert Store(tmp_path).read()[t["id"]]["position"] == 2.5
    assert sqlite3.connect(tmp_path / "todo.db").execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)


def test_subtree_is_the_task_and_its_descendants_only(tmp_path):
    s = Store(tmp_path)
    p = add(s, "ZZ test parent")
    c = add(s, "ZZ test child", parent=p["id"])
    g = add(s, "ZZ test grandchild", parent=c["id"])
    other = add(s, "ZZ test other")
    assert list(s.subtree(p["id"])) == [p["id"], c["id"], g["id"]]
    assert list(s.subtree(c["id"])) == [c["id"], g["id"]]
    assert s.subtree("nope") is None and other["id"] not in s.subtree(p["id"])


def test_repair_run_costs_sets_each_run_to_the_own_cost_of_its_calls(tmp_path):
    """MTD-ngj6kn: runs written before MTD-k75sc1 summed claude's total_cost_usd, the session's running total
    on --resume. The repair sets api_equiv_usd from metrics.db's per-call costs (runner kinds only) and
    leaves runs without calls there alone. Idempotent; a changed cost bumps the tasks rev (cost sort, ETag)."""
    from magictodo import metrics
    s = Store(tmp_path)
    run = {"task": "ab12", "status": "done", "starts": ["2026-11-10T10:00:00"]}
    with s.dispatch_state() as box:
        box["state"]["runs"].update({
            "ab12@new": {**run, "api_equiv_usd": 9.0},                    # $2 run + $1 reply counted as 2 + 7
            "cd34@new": {**run, "task": "cd34", "api_equiv_usd": 4.0},     # no metrics rows: untouched
            "ef56@new": {**run, "task": "ef56"}})                          # metrics only: gets its cost
    db = tmp_path / "metrics.db"
    c = metrics.connect(db)
    for kind, key, usd in [("run", "ab12@new", 2.0), ("reply", "ab12@new", 1.0), ("coord-review", "ab12@new", 0.5),
                           ("run", "ef56@new", 0.25), ("route", None, 3.0)]:
        c.execute("INSERT INTO claude_calls (started, kind, key, cost_usd, session_cost_usd) VALUES (?, ?, ?, ?, ?)",
                  ("2026-11-10T10:00:00", kind, key, usd, usd))
    costs = metrics.run_costs(db)
    assert costs == {"ab12@new": 3.0, "ef56@new": 0.25}

    rev = s.version()
    assert sorted(s.repair_run_costs(costs)) == [("ab12@new", 9.0, 3.0), ("ef56@new", None, 0.25)]
    assert s.run_costs() == {"ab12": 3.0, "cd34": 4.0, "ef56": 0.25}
    assert s.version() != rev
    assert s.repair_run_costs(costs) == []                              # idempotent
    assert s.runs()["ab12@new"]["status"] == "done"


def test_a_version_24_database_gets_ref_state(tmp_path):
    """Migration 25: ref_state (docs/design-panes.md 4.1). Existing tasks keep everything."""
    s = Store(tmp_path)
    t = add(s, "ZZ test one")
    con = sqlite3.connect(tmp_path / "todo.db")
    con.execute("DROP TABLE ref_state")
    con.execute("PRAGMA user_version = 24")
    con.commit()
    con.close()
    s = Store(tmp_path)
    assert s.read()[t["id"]]["title"] == "ZZ test one" and s.ref_rows() == [] and s.refs_rev() == "0"
    con = sqlite3.connect(tmp_path / "todo.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) >= 25
    assert [c[1] for c in con.execute("PRAGMA table_info(ref_state)")] == ["ref", "scope", "hidden", "state", "updated"]


def _open_store(data_dir):
    try:
        with Store(data_dir)._reader() as c:
            c.execute("SELECT count(*) FROM tasks").fetchone()
        return None
    except Exception as e:   # noqa: BLE001 - the test wants to see every failure
        return repr(e)


def test_many_first_opens_of_one_fresh_database_at_once(tmp_path):
    """MTD-vpdza5: processes and threads opening one new database together used to race on
    the switch to WAL and fail at once with 'database is locked' (busy_timeout or not)."""
    import multiprocessing
    import threading

    errors = []
    with multiprocessing.get_context("fork").Pool(8) as pool:
        for i in range(10):
            errors += [e for e in pool.map(_open_store, [tmp_path / f"p{i}"] * 8) if e]
    for i in range(10):
        d = tmp_path / f"t{i}"
        threads = [threading.Thread(target=lambda: errors.append(_open_store(d))) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
    assert [e for e in errors if e] == []
    assert sqlite3.connect(db_path_for(tmp_path / "p0")).execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_fetch_all_matches_fetchall(tmp_path):
    """MTD-pw99pi: fetch_all reads a whole result in one SQLite step (row-by-row steps each wait for
    the GIL). Same rows, order, types, names and parameters as fetchall; first of a repeated name wins."""
    from magictodo.store import fetch_all
    c = sqlite3.connect(tmp_path / "x.db")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, score REAL, body TEXT)")
    c.executemany("INSERT INTO t (name, score, body) VALUES (?, ?, ?)",
                  [("b", 3.0, '{"x": [1, "é\\n"]}'), ("a", None, "plain \"quoted\" ☃ \U0001f600"), ("c", 0.25, "")])
    for sql, args in [("SELECT * FROM t ORDER BY name", ()), ("SELECT * FROM t WHERE id > ? ORDER BY id DESC", (1,)),
                      ("SELECT name, count(*) FROM t GROUP BY name", ()), ("SELECT * FROM t WHERE id > 99", ()),
                      ("SELECT a.id, b.id, a.name FROM t a JOIN t b ON b.id = a.id ORDER BY a.id", ())]:
        want, got = c.execute(sql, args).fetchall(), fetch_all(c, sql, args)
        assert [tuple(r) for r in got] == [tuple(r) for r in want], sql
        assert [dict(r) for r in got] == [dict(r) for r in want], sql
        assert all(g.keys() == w.keys() for g, w in zip(got, want)), sql
        assert fetch_all(c, sql, args) == got   # the cached shape
    rows = fetch_all(c, "SELECT * FROM t ORDER BY id")
    assert rows[0]["score"] == 3.0 and isinstance(rows[0]["score"], float) and rows[1]["score"] is None
    assert rows[1]["body"] == "plain \"quoted\" ☃ \U0001f600" and rows[0]["id"] == 1 == rows[0][0]
    c.execute("ALTER TABLE t ADD COLUMN extra TEXT")   # a SELECT * whose table changed under the cached shape
    assert fetch_all(c, "SELECT * FROM t ORDER BY id")[0].keys() == ["id", "name", "score", "body", "extra"]


def test_last_steps_and_step_counts_of_one_task(tmp_path):
    """The per-task forms (mark_seen, stop, reply, GET /api/runs?task=) equal the full ones cut to that task."""
    from magictodo import runs
    s = Store(tmp_path)
    for task in ("ab12", "cd34"):
        with s.dispatch_state() as box:
            box["state"]["runs"][f"{task}@new"] = {"task": task, "title": task, "status": "done",
                                                  "starts": ["2026-11-10T10:00:00"]}
        s.add_step(task, f"{task}@new", "text", "one")
        s.add_step(task, f"{task}@new", "text", "two")
        s.add_step(task, f"{task}@new", "review", "coordinator", {"review": True})
    assert s.last_steps("ab12") == {"ab12@new": s.last_steps()["ab12@new"]}
    assert s.last_steps("ab12")["ab12@new"]["summary"] == "two"
    assert s.step_counts("ab12") == {"ab12@new": 3}
    full = runs.run_view("ab12@new", s.runs()["ab12@new"], s.step_counts(), s.last_steps().get("ab12@new"))
    assert runs.one_run_view(s, "ab12", "ab12@new") == full
    assert runs.one_run_view(s, "zz99", "ab12@new") == full   # a run under another task id: the full read


def test_task_rows_cache_matches_a_fresh_read(tmp_path):
    """MTD-pw99pi: the rows a commit leaves are cached (write()), so the next transaction need not
    read 6k rows again. The cache equals a fresh read after adds, edits, done and a write from
    another Store (another process); a rolled-back transaction leaves nothing behind."""
    s, other = Store(tmp_path), Store(tmp_path)

    def fresh():
        return Store(tmp_path).read()

    a = add(s, "ZZ test a", tags=["x"])
    add(s, "ZZ test b", estimate=2.5)
    assert s._tasks_cache is not None and s.read() == fresh() and list(s.read()) == list(fresh())
    with s.transaction("test") as txn:
        ops.add(txn, "ZZ test c")
        ops.edit(txn, a["id"], title="ZZ test a2")
        ops.complete(txn, a["id"])
    assert s.read() == fresh() and list(s.read()) == list(fresh())
    add(other, "ZZ test from elsewhere")
    assert s.read() == fresh() and "ZZ test from elsewhere" in {t["title"] for t in s.read().values()}
    with pytest.raises(RuntimeError):
        with s.transaction("test") as txn:
            ops.add(txn, "ZZ test rolled back")
            raise RuntimeError("no")
    assert s.read() == fresh() and "ZZ test rolled back" not in {t["title"] for t in s.read().values()}
    got = s.read()
    got[a["id"]]["title"] = "changed by a caller"   # the dicts handed out are copies
    assert s.read()[a["id"]]["title"] == "ZZ test a2"
