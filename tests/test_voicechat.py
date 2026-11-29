"""The watch walkie-talkie's server half (voicechat.py, docs/watch-chat.md 3, MTD-nrvijn): a recording is
transcribed and sent as Alex's message, a new chat or a reply, and Claude is told to answer for the ear."""

import json

import pytest
from fastapi.testclient import TestClient

from magictodo import chat, cli, dispatch, voicechat
from magictodo.server import create_app
from magictodo.store import Store

HEARD = {"text": "ZZ test what is on my list today", "seconds": 0.8, "duration": 2.1, "via": "worker"}


@pytest.fixture
def heard(monkeypatch):
    said = dict(HEARD)
    monkeypatch.setattr(voicechat, "transcribe", lambda path: dict(said))
    return said


@pytest.fixture
def api(tmp_path, monkeypatch, heard):
    monkeypatch.setenv("MAGICTODO_LIFE_ROOT", str(tmp_path / "life"))
    (tmp_path / "life").mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return TestClient(app, headers={"Authorization": f"Bearer {token}", "X-Todo-Source": "watch"})


def give_session(store, tid, tmp_path):
    """A finished first turn with a session, so the chat can take a reply."""
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][f"{tid}@1"] = {"task": tid, "title": "x", "status": "done", "attempts": 1,
                                            "starts": ["2026-11-19T10:00:00"], "cwd": str(tmp_path), "unit": "u",
                                            "session_id": "s1", "outcome": "chat", "finished": "2026-11-19T10:00:09"}


def test_new_chat_then_reply(api, tmp_path, heard):
    r = api.post("/api/chats/abcd/voice?filename=rec.ogg", content=b"OggS fake opus")
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["id"] == "abcd" and d["new"] is True and d["text"] == HEARD["text"] and d["seconds"]["transcribe"] == 0.8
    store = Store(tmp_path / "data")
    t = store.read()["abcd"]
    assert t["title"] == HEARD["text"] and t["chat"]["wrist"] is True and "hold" not in t["chat"]
    (aid,) = t["chat"]["files"]
    a = store.artifact(aid)
    assert a["label"] == chat.VOICE_LABEL and a["target"].endswith(".ogg") and "/attachments/abcd/voice-" in a["target"]
    lines = chat.file_lines(store, [aid])
    assert "Whisper transcript" in lines and "spoken by the watch" in lines and "attached these files" not in lines

    give_session(store, "abcd", tmp_path)
    heard["text"] = "and tomorrow?"
    d = api.post("/api/chats/abcd/voice", content=b"OggS 2", headers={"X-Filename": "r.ogg"}).json()
    assert d["new"] is False and d["text"] == "and tomorrow?" and d["run"] == "abcd@1"


def test_server_picks_the_id_and_refusals(api, tmp_path, heard):
    d = api.post("/api/chats/new/voice", content=b"x").json()
    assert len(d["id"]) == 4 and d["new"]
    task = api.post("/api/tasks", json={"title": "ZZ test a task"}).json()
    r = api.post(f"/api/chats/{task['id']}/voice", content=b"x")
    assert r.status_code == 400 and "not a chat" in r.json()["error"]
    assert api.post("/api/chats/NOT-AN-ID/voice", content=b"x").status_code == 400
    assert api.post("/api/chats/new/voice", content=b"").status_code == 400
    heard["text"] = "  "
    r = api.post("/api/chats/new/voice", content=b"x")
    assert r.status_code == 400 and "heard nothing" in r.json()["error"]
    inc = api.post("/api/chats", json={"text": "ZZ test secret", "incognito": True}).json()["id"]
    assert api.post(f"/api/chats/{inc}/voice", content=b"x").status_code == 400


def test_mixed_files_keep_both_lines(tmp_path):
    store = Store(tmp_path / "data")
    c = chat.create(store, "ZZ test hi")
    from magictodo import attachments
    rec, img = tmp_path / "v.ogg", tmp_path / "p.jpg"
    rec.write_bytes(b"o")
    img.write_bytes(b"j")
    a = attachments.add_file(store, c["id"], rec, chat.VOICE_LABEL)
    b = attachments.add_file(store, c["id"], img)
    lines = chat.file_lines(store, [a["id"], b["id"]])
    assert "Whisper transcript" in lines and "attached these files" in lines and b["target"] in lines
    assert a["target"] not in lines.split("attached these files")[1]


def test_cli_voice_keeps_the_callers_file(tmp_path, capsys, heard):
    f = tmp_path / "memo.m4a"
    f.write_bytes(b"aac")
    cli.main(["chat", "--voice", str(f), "--json"])
    d = json.loads(capsys.readouterr().out)
    assert d["new"] and f.exists()
    store = Store(tmp_path / "data")
    assert store.read()[d["id"]]["chat"]["files"]


def test_worker_down_falls_back_to_cold(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path))   # no socket there
    monkeypatch.setattr(voicechat, "_cold", lambda p: {"text": "hi", "seconds": 30, "via": "cold"})
    assert voicechat.transcribe(tmp_path / "x.ogg")["via"] == "cold"


def test_voice_chat_is_not_routed(tmp_path, heard):
    """The router's claude call (~7 s, measured 2026-11-19) would come before every new walkie chat's
    first word; a voice chat runs where an unrouted chat does (scratch) instead."""
    import datetime as dt
    store = Store(tmp_path / "data")
    f = tmp_path / "v.ogg"
    f.write_bytes(b"o")
    v = voicechat.post(store, "watch", "new", f)
    typed = chat.create(store, "ZZ test typed")
    tasks = store.read()
    assert tasks[v["id"]]["chat"]["voice"] is True and "model:sonnet" in tasks[v["id"]]["tags"]   # voice_model
    ids = [t["id"] for t in dispatch.needs_route(tasks, {}, {}, dt.date.today())]
    assert typed["id"] in ids and v["id"] not in ids
