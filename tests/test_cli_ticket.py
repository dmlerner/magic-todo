"""`todo ticket ...` (magictodo/cli_ticket.py), on a temp life/ tree and temp config/state dirs."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from magictodo import cli, pebble
from magictodo.server import create_app

pytestmark = pytest.mark.skipif(not Path(pebble.pb_bin()).exists(), reason="pb is not installed")


def run(capsys, *argv):
    code = cli.main(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


@pytest.fixture
def life(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_CONFIG", str(tmp_path / "cfg"))
    root = Path(os.environ["MAGICTODO_LIFE"])
    a = root / "area/alpha"
    a.mkdir(parents=True)
    ask = pebble.run_pb(a, "create", "Ask Alex: tea or coffee?",
                        "--description", "Recommended default: tea. Options: tea, coffee.")["id"]
    pebble.run_pb(a, "update", ask, "--status", "blocked")
    work = pebble.run_pb(a, "create", "Build the thing")["id"]
    b = root / "area/beta"
    (b / ".pebble").mkdir(parents=True)
    return {"alpha": a, "beta": b, "ask": ask, "work": work}


def test_list_show_answer_unanswer(capsys, life):
    code, out = run(capsys, "ticket", "list")
    assert code == 0
    assert [(q["project"], q["id"], q["recommended"]) for q in out["questions"]] == [("alpha", life["ask"], "tea.")]
    alpha = next(p for p in out["projects"] if p["key"] == "alpha")
    assert {t["id"] for t in alpha["tickets"]} == {life["ask"], life["work"]}

    code, out = run(capsys, "ticket", "show", life["ask"].lower())
    assert code == 0 and out["project"] == "alpha" and out["ask"]

    code, out = run(capsys, "ticket", "answer", life["work"], "yes")
    assert code == 1 and "not waiting on you" in out["error"]

    code, out = run(capsys, "ticket", "answer", life["ask"], "--default")
    assert code == 0 and out["ticket"]["status"] == "open"
    raw = pebble.run_pb(life["alpha"], "show", life["ask"])
    assert raw["comments"][-1]["text"] == pebble.ANSWER_PREFIX + "Go with your recommended default: tea."

    code, out = run(capsys, "ticket", "list", "--asks")
    assert out["questions"] == [] and [a["id"] for a in out["answered"]] == [life["ask"]]

    code, out = run(capsys, "ticket", "unanswer", life["ask"])
    assert code == 0 and out["ticket"]["status"] == "blocked"
    assert pebble.answered(life["alpha"]) == []


def test_errors(capsys, life):
    assert run(capsys, "ticket", "show", "ZZ-nope")[0] == 1
    assert run(capsys, "ticket", "list", "nosuch")[0] == 1
    code, out = run(capsys, "ticket", "answer", life["ask"])
    assert code == 1 and "--default" in out["error"]
    code, out = run(capsys, "ticket", "unanswer", life["ask"])
    assert code == 1 and "no answer" in out["error"]


def test_text_output(capsys, life):
    assert cli.main(["ticket", "list"]) == 0
    text = capsys.readouterr().out
    assert "Questions (1)" in text and "recommended: tea." in text and "alpha  (area/alpha): 1 open" in text


def test_answer_matches_route(capsys, life, tmp_path):
    """The CLI and POST /api/pebble/{p}/{t}/answer write the same comment and status."""
    code, cli_out = run(capsys, "ticket", "answer", life["ask"], "coffee")
    assert code == 0
    cli_comment = pebble.run_pb(life["alpha"], "show", life["ask"])["comments"][-1]["text"]
    run(capsys, "ticket", "unanswer", life["ask"])
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    app.state.pebble.wait()
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as c:
        r = c.post(f"/api/pebble/alpha/{life['ask']}/answer", json={"text": "coffee"})
    assert r.status_code == 200
    assert pebble.run_pb(life["alpha"], "show", life["ask"])["comments"][-1]["text"] == cli_comment
    assert r.json()["ticket"]["status"] == cli_out["ticket"]["status"]


def test_refresh_and_folders(capsys, life):
    code, out = run(capsys, "ticket", "refresh")
    assert code == 0 and {p["key"] for p in out["projects"]} >= {"alpha", "beta"}

    code, out = run(capsys, "ticket", "folders")
    assert code == 0 and out == {"extra": [], "hidden": []}

    code, out = run(capsys, "ticket", "folders", "--hide", "area/beta")
    assert out["hidden"] == [str(life["beta"])]
    code, out = run(capsys, "ticket", "list")
    assert "beta" not in {p["key"] for p in out["projects"]}
    code, out = run(capsys, "ticket", "folders", "--unhide", "area/beta")
    assert out["hidden"] == []

    code, out = run(capsys, "ticket", "folders", "--extra", "nowhere/at/all")
    assert code == 1 and "no .pebble" in out["error"]


def test_file(capsys, life, monkeypatch):
    """`todo ticket file` (todo yhtg): in the project of the current folder, or --project."""
    monkeypatch.chdir(life["alpha"])
    code, out = run(capsys, "ticket", "file", "the", "list", "jumps", "--page", "Today")
    assert code == 0, out
    t = out["ticket"]
    assert t["project"] == "alpha" and t["type"] == "bug" and t["title"] == "the list jumps"
    raw = pebble.run_pb(life["alpha"], "show", t["id"])
    assert "- Page: Today" in raw["description"] and "- Filed from: todo ticket file" in raw["description"]
    code, out = run(capsys, "ticket", "file", "--project", "alpha", "--idea", "--priority", "3", "dark mode")
    assert code == 0 and out["ticket"]["type"] == "task" and out["ticket"]["priority"] == 3
    assert run(capsys, "ticket", "file", "--project", "nosuch", "x")[0] == 1


def test_hidden_tickets_and_projects_left_out(capsys, life):
    """Panes F3 (MTD-l459m3): `todo ticket list` drops what Hide hid, as the app does; --hidden lists it marked."""
    from magictodo import refs
    from magictodo.store import Store
    refs.set_state(Store(), f"ticket:alpha:{life['work']}", hidden=True)
    refs.set_state(Store(), "project:beta", hidden=True)
    code, out = run(capsys, "ticket", "list")
    alpha = next(p for p in out["projects"] if p["key"] == "alpha")
    assert [t["id"] for t in alpha["tickets"]] == [life["ask"]] and alpha["counts"]["open"] == 0
    assert "beta" not in {p["key"] for p in out["projects"]}
    assert out["left_out"] == {"projects": 1, "tickets": 1}
    assert cli.main(["ticket", "list", "alpha"]) == 0
    text = capsys.readouterr().out
    assert life["work"] not in text and "1 project and 1 ticket hidden" in text
    code, out = run(capsys, "ticket", "list", "--hidden")
    alpha = next(p for p in out["projects"] if p["key"] == "alpha")
    assert {t["id"]: bool(t.get("hidden")) for t in alpha["tickets"]} == {life["ask"]: False, life["work"]: True}
    assert next(p for p in out["projects"] if p["key"] == "beta")["hidden"]
    assert cli.main(["ticket", "list", "alpha", "--hidden"]) == 0
    assert f"{life['work']}  [hidden] " in capsys.readouterr().out
    # the old folders setting reads the same rows
    assert run(capsys, "ticket", "folders")[1]["hidden"] == [str(life["beta"])]
