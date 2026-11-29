"""Task dependencies (todo task v9sa, docs/dependencies.md): blocked_by, the Ready and Blocked lists."""

import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from magictodo import cli, dispatch, ops, views
from magictodo.model import TodoError, is_blocked, is_runnable
from magictodo.server import create_app
from magictodo.store import Store

D = dt.date.fromisoformat
TODAY = D("2026-11-15")


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def add(store, title, **kw):
    with store.transaction("test") as txn:
        return ops.add(txn, title, today=TODAY, **kw)


def block(store, tid, *on):
    with store.transaction("test") as txn:
        return ops.edit(txn, tid, blocked_by=list(on))


def test_blocked_until_the_blocker_is_done_then_ready(store):
    paint = add(store, "paint the wall")
    spackle = add(store, "spackle the wall")
    block(store, paint["id"], spackle["id"])
    tasks = store.read()
    assert is_blocked(tasks, paint["id"])
    assert views.ready(tasks, TODAY) == {spackle["id"]}
    assert views.waiting_on_tasks(tasks, TODAY) == {paint["id"]}
    with store.transaction("test") as txn:
        ops.complete(txn, spackle["id"], today=TODAY)
    tasks = store.read()
    assert tasks[paint["id"]]["blocked_by"] == []          # completing drops the dependency
    assert views.ready(tasks, TODAY) == {paint["id"]}
    # Undo puts it back.
    with store.transaction("test") as txn:
        ops.undo(txn, spackle["id"], store.events())
    assert store.read()[paint["id"]]["blocked_by"] == [spackle["id"]]


def test_repeating_blocker_releases_on_completion(store):
    clean = add(store, "clean filter", due="2026-11-15", repeat=ops.make_repeat("3w"))
    reinstall = add(store, "put the filter back")
    block(store, reinstall["id"], clean["id"])
    with store.transaction("test") as txn:
        ops.complete(txn, clean["id"], today=TODAY)
    tasks = store.read()
    assert tasks[clean["id"]]["status"] == "open"           # it reopened...
    assert not is_blocked(tasks, reinstall["id"])           # ...but no longer blocks


def test_subtasks_of_a_blocked_task_are_blocked_and_leaves_only_in_ready(store):
    a = add(store, "a")
    parent = add(store, "move house")
    sub = add(store, "pack books", parent=parent["id"])
    block(store, parent["id"], a["id"])
    tasks = store.read()
    assert is_blocked(tasks, sub["id"])
    assert views.ready(tasks, TODAY) == {a["id"]}
    assert views.waiting_on_tasks(tasks, TODAY) == {parent["id"]}   # not the subtask too


def test_archived_or_missing_blockers_do_not_block(store):
    a, b = add(store, "a"), add(store, "b")
    block(store, b["id"], a["id"])
    with store.transaction("test") as txn:
        ops.archive(txn, a["id"])
    assert not is_blocked(store.read(), b["id"])


def test_self_cycles_and_unknown_ids_refused(store):
    a, b, c = add(store, "a"), add(store, "b"), add(store, "c")
    block(store, b["id"], a["id"])
    block(store, c["id"], b["id"])
    with pytest.raises(TodoError, match="itself"):
        block(store, a["id"], a["id"])
    with pytest.raises(TodoError, match="already waits"):
        block(store, a["id"], c["id"])
    with pytest.raises(TodoError, match="no task"):
        block(store, a["id"], "zzzz")
    block(store, c["id"], b["id"], b["id"])                # duplicates collapse
    assert store.read()[c["id"]]["blocked_by"] == [b["id"]]


def test_waiting_for_date_is_snoozed_top_of_chain(store):
    t = add(store, "renew passport")
    sub = add(store, "photo", parent=t["id"])
    with store.transaction("test") as txn:
        ops.snooze(txn, t["id"], D("2026-12-01"), today=TODAY)
    tasks = store.read()
    assert views.waiting_for_date(tasks, TODAY) == {t["id"]}
    assert sub["id"] not in views.ready(tasks, TODAY)


def test_blocked_claude_task_waits_and_says_why(store):
    first = add(store, "ZZ test do first")
    job = add(store, "ZZ test then Claude", assignee="claude")
    block(store, job["id"], first["id"])
    tasks = store.read()
    assert not is_runnable(tasks, job["id"], TODAY)
    assert job["id"] not in {t["id"] for t in dispatch.candidates(tasks, {}, TODAY, 3, 10)}
    assert job["id"] not in views.ready(tasks, TODAY)       # Claude's, never Alex's Ready


def test_blocked_due_task_is_off_alexs_due(store):
    a = add(store, "a")
    b = add(store, "b", due="2026-11-10")
    block(store, b["id"], a["id"])
    assert b["id"] not in views.alexs_due(store.read(), TODAY)


def run(capsys, *argv):
    code = cli.main(["--json", *argv])
    out = capsys.readouterr().out
    return code, (json.loads(out) if out.strip() else None)


def test_cli_block_unblock_ready_blocked(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    _, a = run(capsys, "add", "ZZ test buy paint")
    _, b = run(capsys, "add", "ZZ test paint", "--blocked-by", a["id"])
    assert b["blocked_by"] == [a["id"]]
    _, rd = run(capsys, "ready")
    assert [t["id"] for t in rd] == [a["id"]]
    _, bl = run(capsys, "blocked")
    assert [t["id"] for t in bl["on_tasks"]] == [b["id"]] and bl["on_tasks"][0]["waits_on"] == [a["id"]]
    _, shown = run(capsys, "show", a["id"])
    assert shown["blocks"] == [b["id"]]
    _, b2 = run(capsys, "unblock", b["id"])
    assert b2["blocked_by"] == []
    _, b3 = run(capsys, "block", b["id"], "--on", a["id"])
    assert b3["blocked_by"] == [a["id"]]
    assert run(capsys, "block", a["id"], "--on", b["id"])[0] == 1     # a loop


def test_api_edit_blocked_by(tmp_path):
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    api = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    a = api.post("/api/tasks", json={"title": "ZZ test a"}).json()["id"]
    b = api.post("/api/tasks", json={"title": "ZZ test b"}).json()["id"]
    c = api.post("/api/tasks", json={"title": "ZZ test c"}).json()["id"]
    r = api.patch(f"/api/tasks/{b}", json={"add_blocked_by": [a]})
    assert r.status_code == 200 and r.json()["blocked_by"] == [a]
    r = api.patch(f"/api/tasks/{b}", json={"add_blocked_by": [c], "remove_blocked_by": [a]})
    assert r.json()["blocked_by"] == [c]
    assert api.patch(f"/api/tasks/{c}", json={"blocked_by": [b]}).status_code == 400   # a loop
    r = api.patch(f"/api/tasks/{b}", json={"blocked_by": None})
    assert r.json()["blocked_by"] == []
    tasks = {t["id"]: t for t in api.get("/api/tasks").json()["tasks"]}
    assert tasks[b]["blocked_by"] == []


def test_resting_chore_is_not_waiting_for_a_date(store):
    chore = add(store, "clean toilets", due="2026-11-15", repeat=ops.make_repeat("3w"))
    with store.transaction("test") as txn:
        ops.complete(txn, chore["id"], today=TODAY)       # hidden until next due: resting
    assert views.waiting_for_date(store.read(), TODAY) == set()
