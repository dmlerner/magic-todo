"""Chat names (magictodo/chatname.py, todo pne2): after a chat's first turn a stand-in claude writes a short
description that becomes its title; renamed, incognito and unanswered chats are left alone. Temp data only."""

import pytest

from magictodo import chatname, cli, route
from magictodo.store import Store
from tests.test_server import api, env  # noqa: F401  (fixtures)

DONE = {"status": "done", "outcome": "chat"}


@pytest.fixture
def store(env):
    return Store(env[2] / "data")


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def ask(prompt, model, **kw):
        calls.append((prompt, model, kw))
        return {"text": '"Dryer power draw on the LG."\nmore prose', "cost": 0}
    monkeypatch.setattr(route, "ask", ask)
    return calls


def answered(api, store, text):
    tid = api.post("/api/chats", json={"text": text}).json()["id"]
    store.add_step(tid, "k1", "text", "", {"text": "The LG dryer draws about 5 kW while heating."})
    return tid


def test_first_turn_over_names_the_chat(api, store, asked):
    a = answered(api, store, "ZZ test how much power does it pull? it's the thing in the garage\nmore")
    waiting = api.post("/api/chats", json={"text": "ZZ test not answered yet"}).json()["id"]
    going = answered(api, store, "ZZ test still running")
    runs = {f"{a}@new": DONE, f"{waiting}@new": DONE, f"{going}@new": {"status": "running"}}
    assert chatname.due(store, store.read(), runs) == [a]
    assert chatname.name_new(store, runs) == [(a, "Dryer power draw on the LG")]
    t = store.read()[a]
    assert t["title"] == "Dryer power draw on the LG" and t["chat"]["named"] == t["title"]
    assert t["notes"].startswith("ZZ test how much power")     # his words stay the first message
    prompt, model, kw = asked[0]
    assert model == "haiku" and kw["kind"] == "chat-name" and "5 kW" in prompt and "garage" in prompt
    assert chatname.name_new(store, runs) == []                  # named once
    assert len(asked) == 1


def test_renamed_and_incognito_chats_are_left_alone(api, store, asked):
    a = answered(api, store, "ZZ test rename me")
    assert api.patch(f"/api/tasks/{a}", json={"title": "My own name"}).status_code == 200
    c = api.post("/api/chats", json={"text": "ZZ test secret", "incognito": True}).json()["id"]
    store.add_step(c, "k1", "text", "", {"text": "secret answer"})
    runs = {f"{a}@new": DONE, f"{c}@new": DONE}
    assert chatname.due(store, store.read(), runs) == []
    assert chatname.name(store, c, force=True) is None and not asked


def test_failures_are_counted_and_stop(api, store, monkeypatch):
    def boom(prompt, model, **kw):
        raise RuntimeError("claude down")
    monkeypatch.setattr(route, "ask", boom)
    a = answered(api, store, "ZZ test flaky")
    runs = {f"{a}@new": DONE}
    for _ in range(chatname.MAX_TRIES):
        assert chatname.name_new(store, runs) == []
    assert store.read()[a]["chat"]["name_tries"] == chatname.MAX_TRIES
    assert chatname.due(store, store.read(), runs) == []


def test_clean():
    assert chatname.clean("Title: **Fix the dryer.**") == "Fix the dryer"
    assert chatname.clean("\n\n# “Quoted”\n") == "Quoted"
    long = chatname.clean("word " * 40)
    assert len(long) <= 80 and long.endswith("…")


def test_cli_names_one_or_all(api, store, asked, capsys):
    a = answered(api, store, "ZZ test first")
    b = answered(api, store, "ZZ test second")
    assert cli.main(["chat", "--name", "all"]) == 0
    out = capsys.readouterr().out
    assert a in out and b in out and store.read()[b]["title"] == "Dryer power draw on the LG"
    assert cli.main(["chat", "--name", "all"]) == 0
    assert "nothing to name" in capsys.readouterr().out
    assert cli.main(["chat", "--name", a]) == 0                  # one chat by id: named again
    assert len(asked) == 3
