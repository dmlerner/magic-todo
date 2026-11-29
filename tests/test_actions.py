"""actions.py: the route and the CLI run the same action and get the same result (docs/cli-parity.md).

Each test makes two identical tasks, changes one through the API and the other through `todo`,
and compares them field by field (all but id, title and timestamps)."""

import json

import pytest
from fastapi.testclient import TestClient

from magictodo import actions, cli
from magictodo.model import Conflict, NotFound, TodoError
from magictodo.server import create_app
from magictodo.store import Store

SKIP = {"id", "title", "created", "completed", "archived", "parent", "blocked_by"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    monkeypatch.delenv("MAGICTODO_SOURCE", raising=False)
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return TestClient(app, headers={"Authorization": f"Bearer {token}"}), Store(tmp_path / "data")


def todo(capsys, *argv):
    code = cli.main(["--json", *argv])
    out = capsys.readouterr().out
    return code, (json.loads(out) if out.strip() else None)


def same(a: dict, b: dict) -> None:
    keys = (set(a) | set(b)) - SKIP
    assert {k: a.get(k) for k in keys} == {k: b.get(k) for k in keys}


def pair(api, **body):
    """Two identical tasks, "web one" and "cli one"."""
    return (api.post("/api/tasks", json={"title": "web one", **body}).json(),
            api.post("/api/tasks", json={"title": "cli one", **body}).json())


def test_add(env, capsys):
    api, _ = env
    w = api.post("/api/tasks", json={"title": "web one", "list": "house", "due": "friday", "every": "3w",
                                     "from": "due", "tags": ["a", "b"], "notes": "n", "priority": "high"}).json()
    code, c = todo(capsys, "add", "cli one", "--list", "house", "--due", "friday", "--every", "3w",
                   "--from-due", "--tag", "a", "--tag", "b", "--notes", "n", "--priority", "high")
    assert code == 0
    same(w, c)
    assert w["due"] == "2026-11-13" and w["repeat"] == {"every": "3w", "from": "due"}


def test_edit(env, capsys):
    api, _ = env
    w, c = pair(api, tags=["old", "keep"], notes="first")
    w = api.patch(f"/api/tasks/{w['id']}", json={
        "due": "+3d", "hide_until": "2026-11-10", "every": "2w", "add_tags": ["new"], "remove_tags": ["old"],
        "add_note": "second", "list": "house", "assignee": "claude", "assignee_cwd": "/tmp", "priority": "low"}).json()
    code, c = todo(capsys, "edit", c["id"], "--due", "+3d", "--hide-until", "2026-11-10", "--every", "2w",
                   "--tag", "new", "--untag", "old", "--add-note", "second", "--list", "house",
                   "--assign", "claude", "--cwd", "/tmp", "--priority", "low")
    assert code == 0
    same(w, c)
    assert w["tags"] == ["keep", "new"] and w["notes"] == "first\nsecond" and w["due"] == "2026-11-12"

    # clearing: null in the API, the word none on the CLI
    w = api.patch(f"/api/tasks/{w['id']}", json={"due": None, "every": None, "list": None,
                                                 "assignee": None, "priority": None}).json()
    code, c = todo(capsys, "edit", c["id"], "--due", "none", "--every", "none", "--list", "none",
                   "--assign", "none", "--priority", "none")
    same(w, c)
    assert (w["due"], w["repeat"], w["list"], w["assignee"], w["priority"]) == (None, None, None, None, None)


def test_edit_parent_and_blockers(env, capsys):
    api, store = env
    w, c = pair(api)
    home = api.post("/api/tasks", json={"title": "home"}).json()
    first = api.post("/api/tasks", json={"title": "first thing"}).json()
    w = api.patch(f"/api/tasks/{w['id']}", json={"parent": "home", "add_blocked_by": ["first thing"]}).json()
    assert todo(capsys, "edit", c["id"], "--parent", "home")[0] == 0
    code, c = todo(capsys, "block", c["id"], "--on", "first thing")
    assert code == 0
    same(w, c)
    assert w["parent"] == c["parent"] == home["id"] and w["blocked_by"] == c["blocked_by"] == [first["id"]]


def test_done_snooze_archive(env, capsys):
    api, _ = env
    w, c = pair(api, every="1w", due="2026-11-01")
    w = api.post(f"/api/tasks/{w['id']}/done", json={"at": "2026-11-08"}).json()
    code, c = todo(capsys, "done", c["id"], "--at", "2026-11-08")
    same(w, c)
    assert w["due"] == "2026-11-15"
    w = api.post(f"/api/tasks/{w['id']}/undo").json()
    c = todo(capsys, "undo", c["id"])[1]
    same(w, c)
    w = api.post(f"/api/tasks/{w['id']}/snooze", json={"until": "sat"}).json()
    c = todo(capsys, "snooze", c["id"], "sat")[1]
    same(w, c)
    assert w["hide_until"] == "2026-11-14"
    w = api.post(f"/api/tasks/{w['id']}/unsnooze").json()
    c = todo(capsys, "unsnooze", c["id"])[1]
    same(w, c)
    w = api.post(f"/api/tasks/{w['id']}/archive").json()
    c = todo(capsys, "archive", c["id"])[1]
    same(w, c)
    assert w["archived"] and c["archived"]


def test_move_and_unorder(env, capsys):
    api, store = env
    ids = [api.post("/api/tasks", json={"title": n, "list": "house"}).json()["id"] for n in ("one", "two", "three")]
    r = api.post(f"/api/tasks/{ids[2]}/move", json={"before": ids[0]})
    assert r.status_code == 200 and r.json()["position"] == 1
    code, t = todo(capsys, "move", ids[1], "--before", ids[0])
    assert code == 0 and t["position"] == 1.5   # between three (1) and one (2)
    # --top --list: re-parent and change list in one transaction (two events)
    code, t = todo(capsys, "move", ids[0], "--top", "--list", "garden")
    assert code == 0 and t["list"] == "garden"
    data, evs = actions.move(store, "test", ids[1], {"parent": None, "list": "garden"})
    assert data["list"] == "garden" and [e["op"] for e in evs] == ["move", "edit"]
    group = api.post("/api/unorder", json={"list": "house"}).json()["tasks"]
    code, again = todo(capsys, "unorder", "--list", "house")
    assert [g["id"] for g in group] == [g["id"] for g in again] and all(g["position"] is None for g in again)


def test_revert_same_body(env, capsys):
    api, store = env
    t = api.post("/api/tasks", json={"title": "x"}).json()
    r = api.patch(f"/api/tasks/{t['id']}", json={"list": "house"})
    eid = r.headers["X-Todo-Event"]
    code, data = todo(capsys, "revert", eid)
    assert code == 0 and data["reverts"] == [eid] and data["task"]["list"] is None
    assert api.post(f"/api/events/{eid}/revert").status_code == 409   # already undone
    assert todo(capsys, "revert", eid)[0] == 1


def test_capture(env, capsys):
    api, store = env
    r = api.post("/api/capture", json={"text": "buy milk", "list": "shop", "due": "tomorrow"})
    assert r.status_code == 201 and r.headers["X-Todo-Event"]
    t, evs = actions.capture(store, "cli", {"text": "buy eggs", "list": "shop", "due": "tomorrow"})
    assert t["capture"]["source"] == "cli" and [e["op"] for e in evs] == ["add"]
    same({**r.json(), "capture": None}, {**t, "capture": None})
    with pytest.raises(TodoError):
        actions.capture(store, "cli", {"text": "  "})


def test_typed_errors(env, capsys):
    api, store = env
    pair(api)
    with pytest.raises(NotFound):
        actions.archive(store, "test", "nothing like it")
    with pytest.raises(Conflict) as e:
        actions.archive(store, "test", "one")   # "web one" and "cli one"
    assert len(e.value.candidates) == 2
    with pytest.raises(NotFound):
        actions.revert(store, "test", "deadbeef")
    assert api.post("/api/tasks/nothing%20like%20it/archive").status_code == 404
    r = api.post("/api/tasks/one/archive")
    assert r.status_code == 409 and len(r.json()["candidates"]) == 2
    assert api.patch("/api/tasks/web%20one", json={"bogus": 1}).status_code == 400
    code, err = todo(capsys, "archive", "one")
    assert code == 1 and len(err["candidates"]) == 2


def test_assigning_a_done_task_to_claude_refuses(env, capsys):
    """MTD-vql7id: Claude never starts a done task, so the assignment is refused (409, exit 1), not
    silently stored; `todo again` is the way to run it once more."""
    api, store = env
    w = api.post("/api/tasks", json={"title": "ZZ test call"}).json()
    assert api.post(f"/api/tasks/{w['id']}/done").status_code == 200
    r = api.patch(f"/api/tasks/{w['id']}", json={"assignee": "claude"})
    assert r.status_code == 409 and "todo again" in r.json()["error"]
    code, _ = todo(capsys, "edit", w["id"], "--assign", "claude")
    assert code != 0
    assert store.read()[w["id"]]["assignee"] is None
    assert api.patch(f"/api/tasks/{w['id']}", json={"notes": "fine"}).status_code == 200
