"""magictodo/runs.py: the shared layer under the runs routes (docs/cli-parity.md)."""

import pytest

from tests.test_server import api, claude_run, env  # noqa: F401  (fixtures)
from magictodo import runs
from magictodo.model import Conflict, NotFound, TodoError


def test_list_runs_and_activity_return_the_route_bodies(env, api):
    store, task, key, _ = claude_run(env[2], status="done")
    data, events = runs.list_runs(store)
    assert events == [] and data == api.get("/api/runs").json()
    data, _ = runs.activity(store, task["id"])
    assert data["task"] == task["id"] and data == api.get(f"/api/tasks/{task['id']}/activity").json()


def test_typed_errors(env):
    store, task, key, _ = claude_run(env[2], status="done")
    with pytest.raises(NotFound):
        runs.activity(store, "no such task zzzz")
    with pytest.raises(NotFound):
        runs.job_activity(store, "nojob")
    with pytest.raises(TodoError):
        runs.reply(store, "cli", task["id"], "  ")
    with pytest.raises(Conflict):
        runs.stop(store, task["id"])


def test_mark_seen_and_follow(env):
    store, task, key, _ = claude_run(env[2], status="done")
    start = store.cursor()
    data, _ = runs.mark_seen(store, task["id"])
    assert data["run"]["key"] == key and data["run"]["seen"]
    got = [i for i in runs.follow(store, start, max_seconds=0, sleep=lambda s: None) if i]
    assert got[0][0] == "hello"
    assert any(e == "run" and d["key"] == key for e, d, _ in got)


def test_current_adds_the_latest_run_of_open_tasks_outside_the_window(env, api):
    """MTD-dwi8um: an old handed-back run must still reach the app, or its Needs-you row reads the last edit."""
    from magictodo import dispatch, ops
    store, old, key, _ = claude_run(env[2])
    with store.transaction("test") as txn:
        new = ops.add(txn, "ZZ newer")
        gone = ops.add(txn, "ZZ done one")
    with dispatch.state_lock(store) as box:
        rs = box["state"]["runs"]
        rs[f"{old['id']}@older"] = {**rs[key], "starts": ["2026-11-08T10:00:00"], "finished": "2026-11-08T10:05:00"}
        rs[f"{gone['id']}@x"] = {**rs[key], "task": gone["id"], "starts": ["2026-11-01T10:00:00"]}
        rs[f"{new['id']}@y"] = {**rs[key], "task": new["id"], "starts": ["2026-11-20T10:00:00"]}
    with store.transaction("test") as txn:
        ops.complete(txn, gone["id"])
    assert [r["key"] for r in runs.list_runs(store, 1)[0]["runs"]] == [f"{new['id']}@y"]
    keys = [r["key"] for r in runs.list_runs(store, 1, current=True)[0]["runs"]]
    assert keys == [f"{new['id']}@y", key]   # the open task's latest run only; the done task's is left out
    assert [r["key"] for r in api.get("/api/runs?limit=1&current=1").json()["runs"]] == keys
