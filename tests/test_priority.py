"""Priority: high (Important), none, low (Someday). Always against a temp data dir."""

import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from magictodo import cli, ops, snapshot
from magictodo.model import TodoError, sibling_group, sort_key
from magictodo.server import create_app
from magictodo.store import Store

D = dt.date.fromisoformat


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("MAGICTODO_DATA", str(d))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    monkeypatch.delenv("MAGICTODO_SOURCE", raising=False)
    return d


def run(capsys, *argv):
    assert cli.main(["--json", *argv]) == 0
    return json.loads(capsys.readouterr().out)


def test_cli_round_trip_export_and_snapshot_restore(data_dir, tmp_path, capsys):
    t = run(capsys, "add", "ZZ test house insurance quotes", "--priority", "high")
    assert t["priority"] == "high"
    s = run(capsys, "add", "ZZ test tidy cables", "--priority", "low")
    assert s["priority"] == "low"
    assert run(capsys, "add", "ZZ test plain")["priority"] is None
    assert run(capsys, "edit", t["id"], "--priority", "low")["priority"] == "low"
    assert run(capsys, "edit", t["id"], "--priority", "high")["priority"] == "high"
    ev = [e for e in Store(data_dir).events() if e["op"] == "edit" and e["task"] == t["id"]]
    assert ev[-1]["changes"][t["id"]]["priority"] == ["low", "high"]
    exported = json.loads((data_dir / "tasks.json").read_text())["tasks"]
    assert {x["title"]: x["priority"] for x in exported}["ZZ test house insurance quotes"] == "high"
    snapshot.snapshot(data_dir, D("2026-11-09"))
    out = tmp_path / "restored"
    assert cli.main(["restore", "--from", "2026-11-09", "--to", str(out)]) == 0
    capsys.readouterr()
    back = {x["title"]: x["priority"] for x in Store(out).read().values()}
    assert back == {"ZZ test house insurance quotes": "high", "ZZ test tidy cables": "low", "ZZ test plain": None}
    assert run(capsys, "edit", t["id"], "--priority", "none")["priority"] is None


def test_bad_priority_is_refused(data_dir):
    s = Store(data_dir)
    with pytest.raises(TodoError):
        with s.transaction("test") as txn:
            ops.add(txn, "ZZ test x", priority="urgent")


def test_api_round_trip(data_dir, tmp_path):
    app = create_app(data_dir, cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    c = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    a = c.post("/api/tasks", json={"title": "ZZ test a", "priority": "high"}).json()
    assert a["priority"] == "high"
    cap = c.post("/api/capture", json={"text": "ZZ test captured", "priority": "high"})
    assert cap.status_code == 201 and cap.json()["priority"] == "high"
    r = c.patch(f"/api/tasks/{a['id']}", json={"priority": "low"})
    assert r.json()["priority"] == "low"
    assert c.patch(f"/api/tasks/{a['id']}", json={"priority": None}).json()["priority"] is None
    assert c.patch(f"/api/tasks/{a['id']}", json={"priority": "urgent"}).status_code in (400, 404, 409)
    assert any(t["id"] == cap.json()["id"] and t["priority"] == "high" for t in c.get("/api/tasks").json()["tasks"])


def test_sort_order(data_dir):
    s = Store(data_dir)
    with s.transaction("test") as txn:
        old = ops.add(txn, "old plain", due="2026-11-20")
        low = ops.add(txn, "someday soon", due="2026-11-01", priority="low")
        hi_late = ops.add(txn, "important later", due="2026-12-01", priority="high")
        hi_soon = ops.add(txn, "important sooner", due="2026-11-02", priority="high")
        plain_soon = ops.add(txn, "plain sooner", due="2026-11-03")
    order = [t["id"] for t in sibling_group(s.read(), None, None)]
    assert order == [hi_soon["id"], hi_late["id"], plain_soon["id"], old["id"], low["id"]]
    # hand order still wins where a group has one
    with s.transaction("test") as txn:
        ops.place(txn, low["id"], before=hi_soon["id"])
    assert sibling_group(s.read(), None, None)[0]["id"] == low["id"]
    assert sort_key({"due": None, "created": "x", "priority": "high"}) < sort_key({"due": None, "created": "x"})


def test_glance_lists_important_first_within_a_due_date(data_dir):
    from magictodo.views import glance
    s = Store(data_dir)
    with s.transaction("test") as txn:
        ops.add(txn, "a plain", due="2026-11-09")
        ops.add(txn, "b someday", due="2026-11-09", priority="low")
        ops.add(txn, "c important", due="2026-11-09", priority="high")
        ops.add(txn, "d overdue", due="2026-11-05")
    titles = [r["title"] for r in glance(s.read(), {}, D("2026-11-09"))["due"]]
    assert titles == ["d overdue", "c important", "a plain", "b someday"]
