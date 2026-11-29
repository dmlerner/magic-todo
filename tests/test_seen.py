"""Run seen state (MTD-la9368): POST /api/tasks/ID/seen and /unseen, the run event, the migration, glance."""

import sqlite3

from tests.test_server import api, claude_run, env, sse_events  # noqa: F401  (fixtures)
from magictodo import dispatch, ops
from magictodo.store import Store


def finish(store, key, **extra):
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][key].update(status="done", finished="2026-11-09T10:05:00", **extra)


def test_seen_and_unseen_change_the_run_and_send_an_event(env, api):
    store, task, key, _ = claude_run(env[2], status="done")
    assert api.get("/api/runs").json()["runs"][0]["seen"] is None
    cur = api.get("/api/runs").json()["cursor"]
    r = api.post(f"/api/tasks/{task['id']}/seen")
    assert r.status_code == 200 and r.json()["run"]["seen"]
    assert api.get("/api/runs").json()["runs"][0]["seen"] == r.json()["run"]["seen"]
    # max_seconds=0: hello, then exactly one poll from `cur` (which predates the seen change), then
    # the stream ends. Deterministic under any load; no wall-clock window to miss (MTD-xbtjar).
    ev = api.get(f"/api/events?since={cur}&max_seconds=0").text
    runs = [d for e, d, _ in sse_events(ev) if e == "run"]
    assert runs and runs[-1]["key"] == key and runs[-1]["seen"]
    r = api.post(f"/api/tasks/{task['id']}/unseen")
    assert r.status_code == 200 and r.json()["run"]["seen"] is None
    assert api.get("/api/runs").json()["runs"][0]["seen"] is None


def test_seen_needs_a_finished_run(env, api):
    t = api.post("/api/tasks", json={"title": "ZZ never ran"}).json()
    assert api.post(f"/api/tasks/{t['id']}/seen").status_code == 409
    store, task, key, _ = claude_run(env[2], status="running")
    assert api.post(f"/api/tasks/{task['id']}/seen").status_code == 409


def test_dispatch_rewrites_keep_seen(env):
    store, task, key, _ = claude_run(env[2], status="done")
    store.set_seen(task["id"], True)
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][key]["attempts"] = 2
    assert store.runs()[key]["seen"]


def test_old_runs_are_seen_after_the_migration(tmp_path):
    s = Store(tmp_path)
    s.runs()
    con = sqlite3.connect(tmp_path / "todo.db")
    con.execute("INSERT INTO runs (key, task, status, finished, body) VALUES ('abcd@new', 'abcd', 'done', '2026-11-01T10:00:00', '{\"task\":\"abcd\"}')")
    con.execute("INSERT INTO runs (key, task, status, body) VALUES ('efgh@new', 'efgh', 'running', '{\"task\":\"efgh\"}')")
    con.execute("ALTER TABLE runs DROP COLUMN seen")
    con.execute("ALTER TABLE tasks DROP COLUMN priority")   # 10
    con.execute("ALTER TABLE tasks DROP COLUMN blocked_by")   # 12
    con.execute("ALTER TABLE tasks DROP COLUMN estimate")   # 13
    con.execute("ALTER TABLE tasks DROP COLUMN started")   # 13
    con.execute("DROP TABLE saved_views")   # 14
    con.execute("ALTER TABLE artifacts DROP COLUMN attached")   # 11
    con.execute("PRAGMA user_version = 8")
    con.commit()
    con.close()
    runs = Store(tmp_path).runs()
    assert runs["abcd@new"]["seen"] == "2026-11-01T10:00:00" and runs["efgh@new"]["seen"] is None


def test_glance_lists_unread_top_level_jobs_only(env, api):
    store, task, key, _ = claude_run(env[2], status="done")
    sub = next(t for t in store.read().values() if t["parent"] == task["id"])
    with dispatch.state_lock(store) as box:
        box["state"]["runs"]["zzzz@new"] = {"task": sub["id"], "title": "sub", "status": "done", "attempts": 1,
                                            "starts": ["2026-11-09T10:01:00"], "finished": "2026-11-09T10:02:00"}
    g = api.get("/api/glance").json()
    assert [u["id"] for u in g["finished_unread"]] == [task["id"]]
    api.post(f"/api/tasks/{task['id']}/seen")
    assert api.get("/api/glance").json()["finished_unread"] == []


def test_a_run_that_finishes_again_is_unread(env):
    store, task, key, _ = claude_run(env[2], status="done")
    store.set_seen(task["id"], True)
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][key]["status"] = "running"
    assert store.runs()[key]["seen"]            # running does not unsee
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][key]["status"] = "done"
    assert store.runs()[key]["seen"] is None
