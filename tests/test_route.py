"""Routing a new Claude task to a folder (magictodo/route.py). No real claude: route.ask is
replaced (conftest makes it answer "none"; these tests answer what they need). The dispatcher
side (the poll routing, the note, the prompt) is in tests/test_dispatch.py."""

import os

import pytest

from magictodo import route

REAL_ASK = route.ask   # taken at import, before conftest's stand-in replaces it per test


@pytest.fixture
def life(tmp_path):
    """A small life/ tree: two projects (one with a CLAUDE.md), an area with plain subfolders,
    the life/ root's own .pebble (never a candidate), and an archived project (skipped)."""
    root = tmp_path / "life"   # conftest points MAGICTODO_LIFE here
    for p in ("", "personal/magic-todo", "finance/ledger/beancount", "_archive/old"):
        (root / p / ".pebble").mkdir(parents=True, exist_ok=True)
    (root / "personal/magic-todo/CLAUDE.md").write_text(
        "# Magic to-do\n\nA personal to-do system with its own web front end.\nMore.\n")
    (root / "finance/ledger/beancount/README.md").write_text("> Beancount ledger and importers\n")
    for p in ("pets/rosie", "pets/docs", "pets/.hidden"):
        (root / p).mkdir(parents=True)
    return root


def answer(text):
    return lambda prompt, model: {"text": text, "cost": 0.001}


def test_candidates(life):
    c = route.candidates()
    assert c["projects"] == [("finance/ledger/beancount", "Beancount ledger and importers"),
                             ("personal/magic-todo", "A personal to-do system with its own web front end.")]
    assert ("pets", ["rosie"]) in c["areas"]                      # docs/ and hidden folders left out
    assert c["allowed"]["personal/magic-todo"] == str(life / "personal/magic-todo")
    assert c["allowed"]["pets/rosie"] == str(life / "pets/rosie")
    assert "" not in c["allowed"] and "." not in c["allowed"]      # never the life/ root itself
    assert not any(k.startswith("_archive") for k in c["allowed"])


def test_prompt_has_the_task_and_the_folders(life):
    p = route.build_prompt({"title": "add a dark mode toggle", "tags": ["ui"], "notes": "the app"},
                           route.candidates())
    assert "Title: add a dark mode toggle" in p and "Tags: ui" in p and "the app" in p
    assert "- personal/magic-todo: A personal to-do system" in p
    assert "- pets: rosie" in p


@pytest.mark.parametrize("text,want", [
    ('{"decision": "existing", "folder": "personal/magic-todo", "reason": "the app"}',
     {"decision": "existing", "rel": "personal/magic-todo", "reason": "the app"}),
    ('Sure: {"decision": "existing", "folder": "life/pets/rosie/", "reason": "Rosie"}',
     {"decision": "existing", "rel": "pets/rosie", "reason": "Rosie"}),
    ('{"decision": "NEW", "reason": "a new tool."}', {"decision": "new", "reason": "a new tool"}),
    ('{"decision": "none", "reason": "errand"}', {"decision": "none", "reason": "errand"}),
])
def test_parse(life, text, want):
    got = route.parse(text, route.candidates()["allowed"])
    assert {k: got[k] for k in want} == want
    if want["decision"] == "existing":
        assert got["folder"] == str(life / want["rel"])
    else:
        assert "folder" not in got


@pytest.mark.parametrize("text", [
    "no idea",
    '{"decision": "maybe"}',
    '{"decision": "existing", "folder": "personal/not-a-project"}',
    '{"decision": "existing", "folder": "/etc"}',
])
def test_parse_refuses_nonsense(life, text):
    with pytest.raises(ValueError):
        route.parse(text, route.candidates()["allowed"])


def test_route_decides(life, monkeypatch):
    seen = []
    monkeypatch.setattr(route, "ask", lambda prompt, model: seen.append(model) or {
        "text": '{"decision": "existing", "folder": "personal/magic-todo", "reason": "the app"}', "cost": 0.001})
    rec = route.route({"title": "add a dark mode toggle", "tags": [], "notes": ""}, "haiku")
    assert rec["decision"] == "existing" and rec["folder"] == str(life / "personal/magic-todo")
    assert rec["model"] == "haiku" and rec["cost"] == 0.001 and rec["at"] and "error" not in rec
    assert seen == ["haiku"]


@pytest.mark.parametrize("ask", [
    answer('{"decision": "existing", "folder": "nowhere"}'),
    answer("garbage"),
])
def test_route_falls_back_to_none(life, monkeypatch, ask):
    monkeypatch.setattr(route, "ask", ask)
    rec = route.route({"title": "x", "tags": [], "notes": ""})
    assert rec["decision"] == "none" and rec["error"]


def test_route_survives_a_failed_call(life, monkeypatch):
    def boom(prompt, model):
        raise RuntimeError("usage limit")
    monkeypatch.setattr(route, "ask", boom)
    rec = route.route({"title": "x", "tags": [], "notes": ""})
    assert rec["decision"] == "none" and "usage limit" in rec["error"]


def test_ask_runs_claude_with_no_tools(life, tmp_path, monkeypatch):
    """The real ask() (not the conftest stand-in) against a fake claude that prints its args."""
    fake = tmp_path / "claude"
    fake.write_text("#!/usr/bin/env python3\nimport json, os, sys\n"
                    "print(json.dumps({'result': json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}),"
                    " 'total_cost_usd': 0.002}))\n")
    fake.chmod(0o755)
    monkeypatch.setenv("MAGICTODO_CLAUDE", str(fake))
    import json
    out = REAL_ASK("PROMPT", "haiku")
    got = json.loads(out["text"])
    args = got["args"]
    assert args[:2] == ["-p", "PROMPT"] and args[args.index("--model") + 1] == "haiku"
    assert args[args.index("--tools") + 1] == "" and "--strict-mcp-config" in args
    assert args[args.index("--setting-sources") + 1] == ""
    assert not os.path.exists(got["cwd"])   # an empty temp folder, removed after the call
    assert out["cost"] == 0.002


def test_a_task_in_a_project_list_runs_in_that_project(life, monkeypatch):
    """UI 20: a list with a folder is a project; a task in list magic-todo goes there without a call."""
    monkeypatch.setattr(route, "ask", lambda prompt, model: pytest.fail("no routing call for a project's list"))
    rec = route.route({"title": "widget polish", "tags": [], "notes": "", "list": "Magic-Todo"})
    assert rec["decision"] == "existing" and rec["folder"] == str(life / "personal/magic-todo")
    assert rec["rel"] == "personal/magic-todo" and "list" in rec["reason"]
    assert route.list_folder({"list": "house"}, route.candidates()) is None
    assert route.list_folder({"list": None}, route.candidates()) is None
