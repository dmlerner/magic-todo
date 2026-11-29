"""views.py: the route and `todo --json` print the same body for list, show and summary
(docs/cli-parity.md)."""

import json

import pytest
from fastapi.testclient import TestClient

from magictodo import cli, views
from magictodo.model import Conflict, NotFound
from magictodo.server import create_app
from magictodo.store import Store


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return TestClient(app, headers={"Authorization": f"Bearer {token}"}), Store(tmp_path / "data")


def todo(capsys, *argv):
    assert cli.main(["--json", *argv]) == 0
    return json.loads(capsys.readouterr().out)


def seed(api):
    a = api.post("/api/tasks", json={"title": "Clean toilets", "list": "house", "due": "2026-11-01", "every": "3w"}).json()
    b = api.post("/api/tasks", json={"title": "Scrub bowl", "parent": a["id"]}).json()
    c = api.post("/api/tasks", json={"title": "Buy brush", "blocked_by": [b["id"]], "tags": ["fun"]}).json()
    return a, b, c


def test_list_route_and_cli_agree(env, capsys):
    api, _ = env
    seed(api)
    for flags, q in (([], ""), (["--all"], "?all=true"), (["--tag", "fun"], "?tag=fun"),
                     (["--not-tag", "fun"], "?not_tag=fun"), (["--due"], "?due=true")):
        web = api.get("/api/tasks" + q).json()
        assert todo(capsys, "list", *flags) == web, flags
    assert {"context", "artifacts", "modified", "cost_usd", "depth"} <= set(todo(capsys, "list")["tasks"][0])


def test_show_route_and_cli_agree(env, capsys):
    api, _ = env
    a, b, c = seed(api)
    for t in (a, b, c):
        web = api.get(f"/api/tasks/{t['id']}").json()
        assert todo(capsys, "show", t["id"]) == web
    sub = api.get(f"/api/tasks/{b['id']}").json()
    assert sub["ancestors"] == [a["id"]] and sub["root"] == a["id"] and sub["blocks"] == [c["id"]]
    assert api.get(f"/api/tasks/{c['id']}").json()["waits_on"] == [b["id"]]
    top = api.get(f"/api/tasks/{a['id']}").json()
    assert [s["title"] for s in top["subtasks"]] == ["Scrub bowl"] and top["root"] is None


def test_show_errors_are_typed(env):
    api, store = env
    api.post("/api/tasks", json={"title": "Same one"})
    api.post("/api/tasks", json={"title": "Same two"})
    with pytest.raises(NotFound):
        views.task_detail(store, "nothing like it")
    with pytest.raises(Conflict):
        views.task_detail(store, "same")
    assert api.get("/api/tasks/nothing-like-it").status_code == 404
    assert api.get("/api/tasks/same").status_code == 409


def test_summary(env):
    api, store = env
    seed(api)
    s = api.get("/api/summary").json()
    assert s == views.summary(store, views.today())
    assert s["due"] == 1 and s["overdue"] == 1 and s["titles"] == ["Clean toilets"]
    assert s["text"] == "1 due: Clean toilets"


def test_ask_count_without_pebble():
    assert views.ask_count(None) == 0
