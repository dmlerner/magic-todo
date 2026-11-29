"""Attachments (todo task fmpa): photos, recordings and files Alex adds to a task."""

import json

import pytest
from fastapi.testclient import TestClient

from magictodo import attachments, cli, dispatch
from magictodo.server import create_app
from magictodo.store import Store


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_LIFE_ROOT", str(tmp_path / "life"))   # the data dir is outside it
    (tmp_path / "life").mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def test_upload_lists_serves_and_removes(api, tmp_path):
    t = api.post("/api/tasks", json={"title": "ZZ test fix the sink"}).json()
    r = api.post(f"/api/tasks/{t['id']}/attachments?filename=../../etc/sink.jpg",
                 content=b"\xff\xd8jpeg", headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["attached"] is True and a["label"] == "sink.jpg" and a["mime"] == "image/jpeg" and a["size"] == 6
    assert a["path"] == f"attachments/{t['id']}/sink.jpg"
    stored = tmp_path / "data" / "attachments" / t["id"] / "sink.jpg"
    assert stored.read_bytes() == b"\xff\xd8jpeg"

    # same name again: kept apart; a recording with no extension gets one from its type
    b = api.post(f"/api/tasks/{t['id']}/attachments?filename=sink.jpg", content=b"2").json()
    rec = api.post(f"/api/tasks/{t['id']}/attachments", content=b"ogg",
                   headers={"Content-Type": "audio/webm;codecs=opus", "X-Filename": "Recording 2026-11-13 19.40.webm"}).json()
    assert b["path"].endswith("sink (2).jpg")
    assert rec["mime"] == "audio/webm" and rec["label"] == "Recording 2026-11-13 19.40.webm"

    shown = api.get(f"/api/tasks/{t['id']}").json()["artifacts"]
    assert [x["id"] for x in shown] == [a["id"], b["id"], rec["id"]] and all(x["attached"] for x in shown)
    assert api.get("/api/tasks").json()["tasks"][0]["artifacts"] == 3
    got = api.get(a["url"])
    assert got.status_code == 200 and got.content == b"\xff\xd8jpeg"

    assert api.delete(f"/api/attachments/{a['id']}").status_code == 200
    assert not stored.exists()
    assert (tmp_path / "data" / "attachments" / "_removed" / t["id"] / "sink.jpg").read_bytes() == b"\xff\xd8jpeg"
    assert [x["id"] for x in api.get(f"/api/tasks/{t['id']}").json()["artifacts"]] == [b["id"], rec["id"]]
    assert api.delete(f"/api/attachments/{a['id']}").status_code == 404


def test_upload_refusals(api, tmp_path, monkeypatch):
    t = api.post("/api/tasks", json={"title": "ZZ test refusals"}).json()
    assert api.post("/api/tasks/nope/attachments?filename=x.txt", content=b"x").status_code == 404
    assert api.post(f"/api/tasks/{t['id']}/attachments?filename=x.txt", content=b"").status_code == 400
    monkeypatch.setattr(attachments, "MAX_BYTES", 4)
    r = api.post(f"/api/tasks/{t['id']}/attachments?filename=big.bin", content=b"12345")
    assert r.status_code == 400 and "too big" in r.json()["error"]
    folder = tmp_path / "data" / "attachments" / t["id"]
    assert not [p for p in folder.iterdir()]   # no half-written file left behind
    assert api.get(f"/api/tasks/{t['id']}").json()["artifacts"] == []


def test_safe_name():
    assert attachments.safe_name("a/b/../c<d>.png") == "c_d_.png"
    assert attachments.safe_name("..hidden") == "hidden"
    assert attachments.safe_name("", "image/png") == "file.png"
    assert attachments.safe_name("blob", "audio/mpeg") == "blob.mp3"


def test_cli_attach_show_and_rm(tmp_path, capsys):
    data = tmp_path / "data"
    store = Store(data)
    src = tmp_path / "receipt.pdf"
    src.write_bytes(b"%PDF")
    cli.main(["add", "ZZ test return the lamp"])
    tid = next(iter(store.read()))
    capsys.readouterr()
    cli.main(["attach", tid, str(src), "--label", "the receipt", "--json"])
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["label"] == "the receipt" and src.exists()
    cli.main(["show", tid])
    assert "attachment: the receipt" in capsys.readouterr().out
    cli.main(["artifact", "rm", str(rows[0]["id"])])
    assert "_removed" in capsys.readouterr().out
    assert store.artifacts(tid) == []


def test_claude_is_told_about_attachments(tmp_path):
    store = Store(tmp_path / "data")
    cli.main(["add", "ZZ test identify this plant"])
    tid = next(iter(store.read()))
    src = tmp_path / "plant.jpg"
    src.write_bytes(b"jpg")
    a = attachments.add_file(store, tid, src)
    tasks = store.read()
    p = dispatch.render_prompt(tasks, tid, tmp_path, 1, attached=attachments.prompt_lines(store, tasks, tid))
    assert "## Attachments" in p and a["target"] in p and p.index("## Attachments") < p.index("## How to work")
    assert "## Attachments" not in dispatch.render_prompt(tasks, tid, tmp_path, 1)


def test_artifacts_remove_and_drive_url(tmp_path, monkeypatch):
    from magictodo import artifacts
    from magictodo.model import NotFound
    monkeypatch.setenv("MAGICTODO_LIFE_ROOT", str(tmp_path / "life"))
    (tmp_path / "life").mkdir()
    store = Store(tmp_path / "data")
    cli.main(["add", "ZZ test x"])
    tid = next(iter(store.read()))
    store.add_artifact(tid, "", "url", "https://example.com/a", "a link")
    aid = store.artifacts(tid)[0]["id"]
    assert artifacts.remove(store, aid) == {"removed": aid, "moved_to": None}
    assert store.artifacts(tid) == []
    with pytest.raises(NotFound):
        artifacts.remove(store, aid)
    store.add_artifact(tid, "", "url", "https://example.com/b", "b")
    with pytest.raises(NotFound):   # drive_url: only file artifacts
        artifacts.drive_url(store, store.artifacts(tid)[0])


def test_settings_view_shared(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_CONFIG_DIR", str(tmp_path / "cfg"))
    v = dispatch.settings_view(Store(tmp_path / "data"))
    assert set(v["settings"]) == set(dispatch.SETTINGS) and {"pace", "usage", "running", "waiting"} <= set(v)


def test_chat_files_api(api, tmp_path):
    """todo ge9a: a chat takes files exactly as a task does (same upload route); a new chat is made
    held, its files uploaded, then started with their ids; a reply carries its own; incognito takes none."""
    c = api.post("/api/chats", json={"text": "ZZ test what is this?", "hold": True}).json()["id"]
    t = api.get(f"/api/tasks/{c}").json()
    assert t["chat"] == {"about": None, "hold": True}
    a = api.post(f"/api/tasks/{c}/attachments?filename=leak.jpg", content=b"jpeg",
                 headers={"Content-Type": "image/jpeg"}).json()
    other = api.post("/api/tasks", json={"title": "ZZ test other"}).json()
    b = api.post(f"/api/tasks/{other['id']}/attachments?filename=x.txt", content=b"x").json()
    assert api.post(f"/api/chats/{c}/start", json={"files": [b["id"]]}).status_code == 400
    assert api.post(f"/api/chats/{c}/start", json={"files": "1"}).status_code == 400
    assert api.post(f"/api/chats/{other['id']}/start", json={}).status_code == 404
    assert api.post(f"/api/chats/{c}/start", json={"files": [a["id"]]}).json() == {"id": c}
    assert api.get(f"/api/tasks/{c}").json()["chat"] == {"about": None, "files": [a["id"]]}
    assert api.post(f"/api/tasks/{c}/reply", json={"text": "and?", "files": [b["id"]]}).status_code == 400
    inc = api.post("/api/chats", json={"text": "ZZ test secret", "incognito": True}).json()["id"]
    r = api.post(f"/api/tasks/{inc}/attachments?filename=x.txt", content=b"x")
    assert r.status_code == 400 and "incognito" in r.json()["error"]


def test_cli_chat_attach(tmp_path, capsys):
    f = tmp_path / "note.txt"
    f.write_text("hello")
    cli.main(["chat", "ZZ test read this", "--attach", str(f), "--json"])
    cid = json.loads(capsys.readouterr().out)["id"]
    store = Store(tmp_path / "data")
    t = store.read()[cid]
    (aid,) = t["chat"]["files"]
    assert "hold" not in t["chat"] and store.artifact(aid)["task"] == cid
    assert store.artifact(aid)["target"].endswith(f"attachments/{cid}/note.txt")
