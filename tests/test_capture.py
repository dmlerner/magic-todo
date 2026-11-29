"""Capture (magictodo/capture.py, /api/capture): saved at once, exactly as typed. Claude never
tidies it (that pass was removed 2026-11-12, todo task njqt)."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from magictodo import capture, ops
from magictodo.server import create_app
from magictodo.store import MIGRATIONS, Store


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    api = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    return api, Store(tmp_path / "data"), tmp_path


def add(store, title, **kw):
    with store.transaction("test") as txn:
        return ops.add(txn, title, **kw)


def test_capture_is_saved_as_typed_and_nothing_is_queued_for_claude(env):
    api, store, tmp = env
    r = api.post("/api/capture", json={"text": "remind me to  water the ferns friday"})
    assert r.status_code == 201
    t = r.json()
    assert t["title"] == "remind me to water the ferns friday" and t["notes"] == "" and t["due"] is None
    cap = t["capture"]
    assert cap == {"id": cap["id"], "text": "remind me to  water the ferns friday", "source": "web",
                   "time": cap["time"]}
    assert not (tmp / "state" / "inbox.jsonl").exists()
    assert store.read()[t["id"]] == t
    assert [e["op"] for e in store.events(t["id"])] == ["add"]
    # the tidy-era routes are gone
    assert api.post(f"/api/capture/{cap['id']}/undo").status_code in (404, 405)


def test_capture_keeps_its_source(env):
    api, store, _ = env
    t = api.post("/api/capture", json={"text": "buy milk"}, headers={"X-Todo-Source": "ha"}).json()
    assert t["capture"]["source"] == "ha" and t["title"] == "buy milk"


def test_capture_for_claude(env):
    api, _, _ = env
    t = api.post("/api/capture", json={"text": "look into the garage sensor", "assignee": "claude"}).json()
    assert t["assignee"] == "claude" and t["title"] == "look into the garage sensor"
    assert api.post("/api/capture", json={"text": "x", "assignee": "bob"}).status_code == 400


def test_capture_for_claude_in_a_project_folder(env):
    """A job given on a project's page in the app runs in that project's folder (todo task c382)."""
    api, _, _ = env
    t = api.post("/api/capture", json={"text": "add a dark mode", "assignee": "claude",
                                       "assignee_cwd": "/home/x/life/proj"}).json()
    assert t["assignee"] == "claude" and t["assignee_cwd"] == "/home/x/life/proj"
    assert api.post("/api/capture", json={"text": "x", "assignee_cwd": 3}).status_code == 400


def test_capture_with_a_due_date(env):
    _, store, _ = env
    t = capture.capture(store, "buy milk", "keep", due="2026-11-09")
    assert t["due"] == "2026-11-09" and t["capture"]["source"] == "keep"


def test_long_and_multiline_text_keeps_every_word(env):
    api, store, _ = env
    long = "Design and get exact links to buy things for all the components " * 3
    t = api.post("/api/capture", json={"text": long}).json()
    assert len(t["title"]) <= capture.TITLE_MAX + 1 and t["title"].endswith("…")
    assert t["notes"] == long.strip()
    t = api.post("/api/capture", json={"text": "Shopping\n- milk\n- eggs"}).json()
    assert t["title"] == "Shopping" and t["notes"] == "Shopping\n- milk\n- eggs"
    assert api.post("/api/capture", json={"text": "  "}).status_code == 400
    p = add(store, "Things to polish")
    t = api.post("/api/capture", json={"text": "the widgets", "parent": p["id"]}).json()
    assert t["parent"] == p["id"]


def test_a_version_1_database_gets_the_capture_column(tmp_path):
    db = tmp_path / "todo.db"
    con = sqlite3.connect(db)
    for stmt in MIGRATIONS[0]:
        con.execute(stmt)
    con.execute("PRAGMA user_version = 1")
    con.execute("INSERT INTO meta (key, value) VALUES ('created', '{}')")
    con.execute("INSERT INTO tasks (id, title) VALUES ('ab12', 'Old task')")
    con.commit()
    con.close()
    s = Store(tmp_path)
    assert s.read()["ab12"]["capture"] is None
    t = add(s, "x", capture={"id": "00ff00ff", "text": "x"})
    assert Store(tmp_path).read()[t["id"]]["capture"] == {"id": "00ff00ff", "text": "x"}
    assert sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) >= 2


def test_capture_from_a_view_carries_its_tags_and_the_line_as_typed(env):
    """UI 16: Add inherits the view's chips (tags) and typed terms; the record keeps the raw line."""
    api, store, _ = env
    r = api.post("/api/capture", json={"text": "Book the plumber", "typed": "Book the plumber #house due:fri",
                                        "tags": ["house", "fix"], "list": "house", "priority": "high",
                                        "due": "2026-11-13", "every": "3w"})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["title"] == "Book the plumber" and t["tags"] == ["fix", "house"] and t["list"] == "house"
    assert t["priority"] == "high" and t["due"] == "2026-11-13" and t["repeat"]["every"]
    assert t["capture"]["text"] == "Book the plumber #house due:fri"


def test_capture_without_typed_keeps_the_text(env):
    api, _, _ = env
    t = api.post("/api/capture", json={"text": "plain line", "tags": []}).json()
    assert t["capture"]["text"] == "plain line" and t["tags"] == []
    assert api.post("/api/capture", json={"text": "x", "tags": "house"}).status_code == 400
