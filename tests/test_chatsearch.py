"""Chat search (magictodo/chatsearch.py, todo 3g78): text search over whole conversations, the AI
search with a stand-in claude, the route and `todo chat --search`. Temp data only."""

import json

import pytest

from magictodo import chatsearch, cli, route, warmclaude
from magictodo.store import Store
from tests.test_server import api, env  # noqa: F401  (fixtures)


@pytest.fixture
def chats(api, env):
    """Three chats: one about the dryer (the word only in Claude's answer), one archived about
    toilets, one incognito about secrets."""
    store = Store(env[2] / "data")
    a = api.post("/api/chats", json={"text": "ZZ test how much power does it pull?"}).json()["id"]
    store.add_step(a, "k1", "text", "", {"text": "The LG dryer draws about 5 kW while heating."})
    store.add_step(a, "k1", "result", "", {"text": "The LG dryer draws about 5 kW while heating."})
    store.add_step(a, "k1", "message", "", {"from": "alex", "text": "and the washer?"})
    store.add_step(a, "k1", "text", "", {"text": "subagent musing about kettles", "sub": True})
    b = api.post("/api/chats", json={"text": "ZZ test toilet cleaning schedule"}).json()["id"]
    assert api.post(f"/api/tasks/{b}/archive").status_code == 200
    c = api.post("/api/chats", json={"text": "ZZ test secret dryer plan", "incognito": True}).json()["id"]
    return store, a, b, c


def test_text_search_reads_the_whole_conversation(api, chats):
    store, a, b, c = chats
    r = api.get("/api/chats/search", params={"q": "LG dryer"}).json()
    ids = [x["id"] for x in r["results"]]
    assert ids == [a]                                     # all words in Claude's answer, none in the title
    assert r["results"][0]["who"] == "claude" and "LG dryer" in r["results"][0]["snippet"]
    assert [x["id"] for x in api.get("/api/chats/search?q=washer").json()["results"]] == [a]   # a later message
    assert api.get("/api/chats/search?q=kettles").json()["results"] == []   # subagents' words are not the chat
    hit = api.get("/api/chats/search?q=toilet").json()["results"]
    assert [x["id"] for x in hit] == [b] and hit[0]["archived"] and "snippet" not in hit[0]   # archived too
    # Title matches rank first, then newest.
    assert [x["id"] for x in api.get("/api/chats/search?q=dryer").json()["results"]] == [c, a]
    assert api.get("/api/chats/search?q=%20").status_code == 400


def test_regex_search(api, chats):
    """A query starting with "/" is one regex (todo z83k, magictodo/textmatch.py)."""
    store, a, b, c = chats
    q = lambda s: api.get("/api/chats/search", params={"q": s})
    r = q("/draws about \\d+ kW/").json()["results"]
    assert [x["id"] for x in r] == [a] and r[0]["who"] == "claude" and "5 kW" in r[0]["snippet"]
    assert sorted(x["id"] for x in q("/^zz test (toilet|secret)").json()["results"]) == sorted([c, b])   # titles, no closing slash
    assert q("/KETTLES/").json()["results"] == []
    bad = q("/(unclosed/")
    assert bad.status_code == 400 and "regex" in bad.text


def test_ai_search_asks_claude_and_keeps_known_ids(api, chats, monkeypatch):
    store, a, b, c = chats
    seen = {}

    def ask(prompt, model, **kw):
        seen.update(prompt=prompt, model=model, **kw)
        return {"text": json.dumps({"results": [{"id": b, "why": "toilets"}, {"id": "zzzz"}, {"id": f"[{a}]", "why": "power"},
                                                {"id": b}]}), "cost": 0.001}

    monkeypatch.setattr(route, "ask", ask)
    r = api.get("/api/chats/search", params={"q": "the chat about appliance power", "ai": 1}).json()
    assert [(x["id"], x["why"]) for x in r["results"]] == [(b, "toilets"), (a, "power")]
    assert seen["model"] == chatsearch.MODEL and seen["kind"] == "chat-search"
    assert "appliance power" in seen["prompt"] and "5 kW" in seen["prompt"]
    assert c not in seen["prompt"] and "secret" not in seen["prompt"]   # incognito chats are not read

    monkeypatch.setattr(route, "ask", lambda prompt, model, **kw: {"text": "no idea", "cost": 0})
    bad = api.get("/api/chats/search", params={"q": "x", "ai": 1})
    assert bad.status_code == 400 and "AI search failed" in bad.json()["error"]


def test_quick_search_asks_a_warm_claude_for_ids(api, chats, monkeypatch, capsys):
    """Quick Claude mode (todo 3wrp): one line per chat, ids only, through warmclaude."""
    store, a, b, c = chats
    seen, warmed = {}, []

    def ask(prompt, model, kind, **kw):
        seen.update(prompt=prompt, model=model, kind=kind, **kw)
        return {"text": json.dumps({"ids": [a, "zzzz", f"[{b}]", a]}), "cost": 0.0005}

    monkeypatch.setattr(warmclaude, "ask", ask)
    monkeypatch.setattr(warmclaude, "warm", lambda *k, **kw: warmed.append(k))
    r = api.get("/api/chats/search", params={"q": "appliance power", "ai": "quick"})
    assert r.status_code == 200 and [x["id"] for x in r.json()["results"]] == [a, b]
    assert seen["model"] == chatsearch.MODEL and seen["kind"] == "chat-search-quick" and seen["effort"] == "low"
    assert "appliance power" in seen["prompt"] and "and the washer?" in seen["prompt"]   # his later words
    assert "5 kW" not in seen["prompt"]                                   # not Claude's answers
    assert c not in seen["prompt"] and "secret" not in seen["prompt"]     # incognito chats are not read
    # An empty query only warms the process up.
    assert api.get("/api/chats/search", params={"q": "", "ai": "quick"}).json() == {"query": "", "results": [], "cost": 0}
    assert len(warmed) == 1
    assert cli.main(["--json", "chat", "--search", "appliance power", "--quick"]) == 0
    assert [x["id"] for x in json.loads(capsys.readouterr().out)["results"]] == [a, b]

    monkeypatch.setattr(warmclaude, "ask", lambda *k, **kw: {"text": "no idea", "cost": 0})
    bad = api.get("/api/chats/search", params={"q": "x", "ai": "quick"})
    assert bad.status_code == 400 and "Claude search failed" in bad.json()["error"]


def test_warmclaude_hands_the_prompt_to_a_spare(tmp_path, monkeypatch):
    """warmclaude with a stand-in claude: the prompt goes in on stdin as a stream-json user message,
    the result event comes back, and a spare is left ready for the next call."""
    fake = tmp_path / "claude"
    fake.write_text("#!/usr/bin/env python3\nimport json, sys\nm = json.loads(sys.stdin.readline())\n"
                    "print(json.dumps({'type': 'system', 'subtype': 'init'}))\n"
                    "print(json.dumps({'type': 'result', 'result': 'got ' + m['message']['content'], "
                    "'total_cost_usd': 0.0001, 'argv': sys.argv[1:]}))\n")
    fake.chmod(0o755)
    monkeypatch.setenv("MAGICTODO_CLAUDE", str(fake))
    monkeypatch.setattr(warmclaude.metrics, "record_call", lambda *k, **kw: True)
    monkeypatch.setattr(warmclaude.metrics, "used7d", lambda: None)
    try:
        r = warmclaude.ask("hello", "haiku", "test", system="S", effort="low", timeout=20)
        assert r == {"text": "got hello", "cost": 0.0001}
        for _ in range(100):
            if ("haiku", "S", "low") in warmclaude._spares:
                break
            import time; time.sleep(0.05)
        assert warmclaude._spares[("haiku", "S", "low")].fresh()
        assert warmclaude.ask("again", "haiku", "test", system="S", effort="low", timeout=20)["text"] == "got again"
    finally:
        for s in list(warmclaude._spares.values()):
            s.stop()
        warmclaude._spares.clear()


def test_cli_matches_the_route(api, chats, capsys):
    store, a, b, c = chats
    assert cli.main(["--json", "chat", "--search", "washer"]) == 0
    assert json.loads(capsys.readouterr().out) == api.get("/api/chats/search?q=washer").json()
    assert cli.main(["chat", "--search", "toilet"]) == 0
    out = capsys.readouterr().out
    assert b in out and "(archived)" in out
    assert cli.main(["chat", "--search", "nothing-like-this"]) == 0
    assert "no chats match" in capsys.readouterr().out
