"""Chats filed by topic and refiled out of scratch (todo pq1p): route.py's chat answers, topics.py's
topic folders and memory up the tree, chatmove.py's move, and the dispatcher's part (the poll race,
a chat about a scratch task, the sweep). docs/chat.md "Topic folders"."""

import json
import os
from pathlib import Path

import pytest

from magictodo import chat, chatmove, dispatch, route, runs as runs_mod, topics
from tests.test_dispatch import add, env, make_chat, runs  # noqa: F401  (fixtures)


@pytest.fixture
def life(tmp_path):
    """life/ with a project (magic-todo), a plain area with subfolders (house/recipes, house/lawn) and
    a plain area folder with memory of its own (devtools/wear)."""
    root = tmp_path / "life"
    (root / "personal/magic-todo/.pebble").mkdir(parents=True)
    (root / "personal/magic-todo/CLAUDE.md").write_text("# Magic to-do\n\nA personal to-do system.\n")
    for p in ("house/recipes", "house/lawn", "devtools/wear/dense-face", "pets"):
        (root / p).mkdir(parents=True)
    (root / "devtools/wear/dense-face/README.md").write_text("a watch face\n")
    return root


def chat_answer(monkeypatch, *texts):
    """route.ask answering a chat's routing call with `texts` in turn (kind route-chat)."""
    seen = []
    left = list(texts)

    def ask(prompt, model, **kw):
        if kw.get("kind") == "chat-name":
            raise RuntimeError("no naming")
        seen.append((prompt, kw))
        return {"text": left.pop(0) if len(left) > 1 else left[0], "cost": 0.001}
    monkeypatch.setattr(route, "ask", ask)
    return seen


CHAT = {"title": "how long do I sous vide pork tenderloin?", "tags": [], "notes": "", "chat": {"about": None}}


# --- the router's chat answers -------------------------------------------------------------------

@pytest.mark.parametrize("text,want", [
    ('{"decision": "existing", "folder": "house/recipes", "reason": "cooking"}',
     {"decision": "existing", "rel": "house/recipes"}),
    ('{"decision": "topic", "folder": "personal/cooking", "about": "Cooking questions.", "reason": "none fits"}',
     {"decision": "topic", "rel": "personal/cooking", "about": "Cooking questions"}),
    ('{"decision": "topic", "folder": "travel", "about": "Trips", "reason": "a new area"}',
     {"decision": "topic", "rel": "travel"}),
    ('{"decision": "topic", "folder": "house/recipes", "reason": "is there"}',   # offered after all
     {"decision": "existing", "rel": "house/recipes"}),
    ('{"decision": "topic", "folder": "devtools/wear/dense-face", "reason": "deep"}',   # there, not offered
     {"decision": "existing", "rel": "devtools/wear/dense-face"}),
])
def test_chat_parse(life, text, want):
    c = route.candidates()
    got = route.parse(text, c["allowed"], c, chat=True)
    assert {k: got[k] for k in want} == want
    assert got["folder"] == str(life / want["rel"])


@pytest.mark.parametrize("text", [
    '{"decision": "none", "reason": "an errand"}',                     # not for a chat
    '{"decision": "new", "reason": "a tool"}',
    '{"decision": "topic", "folder": "personal/magic-todo/cooking"}',  # inside a project
    '{"decision": "topic", "folder": "personal/Cooking Stuff"}',       # not a folder name
    '{"decision": "topic", "folder": "a/b/c/d"}',                      # too deep
    '{"decision": "topic", "folder": "x/y/z"}',                        # three new levels
    '{"decision": "topic", "folder": ""}',
])
def test_chat_parse_refuses(life, text):
    c = route.candidates()
    with pytest.raises(ValueError):
        route.parse(text, c["allowed"], c, chat=True)


def test_chat_route_uses_the_chat_prompt_and_retries_once(life, monkeypatch):
    seen = chat_answer(monkeypatch, '{"decision": "none"}',
                       '{"decision": "topic", "folder": "personal/cooking", "about": "Cooking", "reason": "r"}')
    rec = route.route(CHAT, "haiku")
    assert rec["decision"] == "topic" and rec["chat"] is True and rec["folder"] == str(life / "personal/cooking")
    assert len(seen) == 2 and seen[0][1]["kind"] == "route-chat" and seen[0][1]["system"] == route.CHAT_SYSTEM
    assert "## The conversation (his first message)" in seen[0][0] and "pork tenderloin" in seen[0][0]
    assert rec["cost"] == pytest.approx(0.002)


def test_chat_route_gives_up_after_two_bad_answers(life, monkeypatch):
    chat_answer(monkeypatch, "garbage")
    rec = route.route(CHAT)
    assert rec["decision"] == "none" and rec["error"]


# --- topic folders and memory ------------------------------------------------------------------

def test_make_a_topic_folder(life):
    f = topics.make("personal/cooking", "Cooking questions and recipes", "c1")
    md = (f / "CLAUDE.md").read_text()
    assert md.startswith("# Cooking\n") and topics.MARK in md and "Cooking questions and recipes." in md
    assert "chat c1" in md and "chats/<chat id>/" in md
    assert json.loads((f / ".pebble/config.json").read_text())["prefix"] == "COOKIN"
    assert (f / ".pebble/issues.jsonl").read_text() == ""
    assert topics.is_topic(f) and not topics.is_project(f)
    (f / "CLAUDE.md").write_text("mine")
    topics.make("personal/cooking", "other")                          # idempotent: leaves it alone
    assert (f / "CLAUDE.md").read_text() == "mine"
    c = route.candidates()                                             # the router lists it next time
    assert ("personal/cooking", "mine") in c["projects"] or "personal/cooking" in c["allowed"]


def test_memory_is_shared_up_the_tree(life):
    life_mem = topics.memory_dir(life)
    life_mem.mkdir(parents=True)
    (life_mem / "MEMORY.md").write_text("- life fact\n")
    # a topic folder shares life/'s memory
    f = topics.make("personal/cooking")
    assert topics.link_memory(f) == life
    assert topics.memory_dir(f).resolve() == life_mem.resolve()
    assert topics.link_memory(f) is None                               # already linked
    # under a folder with memory of its own: that one's
    wear = life / "devtools/wear"
    (topics.memory_dir(wear)).mkdir(parents=True)
    (topics.memory_dir(wear) / "MEMORY.md").write_text("- wear fact\n")
    alarms = topics.make("devtools/wear/alarms")
    assert topics.link_memory(alarms) == wear
    # a real project keeps its own; one with files of its own is left alone
    assert topics.link_memory(life / "personal/magic-todo") is None
    lawn = life / "house/lawn"
    topics.memory_dir(lawn).mkdir(parents=True)
    (topics.memory_dir(lawn) / "x.md").write_text("x")
    assert topics.link_memory(lawn) is None and not topics.memory_dir(lawn).is_symlink()
    # outside life/: nothing
    assert topics.link_memory("/tmp") is None


def test_runs_are_told_of_the_memory_above_them(life):
    life_mem = topics.memory_dir(life)
    life_mem.mkdir(parents=True)
    (life_mem / "MEMORY.md").write_text("- life fact\n")
    proj = life / "personal/magic-todo"
    lines = topics.memory_lines(proj)
    assert "## Memory up the tree" in lines and str(life_mem / "MEMORY.md") in lines and "life/ `" in lines
    f = topics.make("personal/cooking")
    topics.link_memory(f)                                              # it IS life/'s memory: not listed again
    assert topics.memory_lines(f) == ""
    assert topics.memory_lines("/elsewhere") == ""


# --- the dispatcher: chats are filed before their first turn ----------------------------------

def test_a_new_chat_runs_in_its_topic_folder(env, life):
    env.mp.setenv("FAKE_MODE", "chat")
    chat_answer(env.mp, '{"decision": "topic", "folder": "personal/cooking", "about": "Cooking", "reason": "food"}')
    t = make_chat(env, "how long do I sous vide pork?")
    assert t["assignee_cwd"] is None
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["assignee_cwd"] == str(life / "personal/cooking") and topics.is_topic(got["assignee_cwd"])
    assert "a new topic folder" in got["notes"]
    assert (env.tmp / "fake.cwd").read_text().strip() == str(life / "personal/cooking")


def test_a_chat_made_while_a_poll_routes_waits_for_the_next(env, life, monkeypatch):
    """The race (todo pq1p): a chat made after route_new read the tasks ran in scratch in that poll."""
    env.mp.setenv("FAKE_MODE", "chat")
    chat_answer(env.mp, '{"decision": "existing", "folder": "house/recipes", "reason": "food"}')
    made = {}
    real = dispatch.route_new

    def late(store, cfg, td, dry_run=False):
        real(store, cfg, td, dry_run)
        made["t"] = make_chat(env, "pork tenderloin temperature?")    # after routing read the tasks
    monkeypatch.setattr(dispatch, "route_new", late)
    dispatch.poll()
    tid = made["t"]["id"]
    assert f"{tid}@new" not in runs(env)                             # not started in scratch
    monkeypatch.setattr(dispatch, "route_new", real)
    dispatch.poll()
    assert runs(env)[f"{tid}@new"]["cwd"] == str(life / "house/recipes")


def test_a_chat_about_a_scratch_task_is_filed_and_keeps_the_fork(env, life):
    env.mp.setenv("FAKE_MODE", "done")
    a = add(env.store, "price a laptop", assignee="claude")
    dispatch.poll()                                                    # runs in scratch (route says none)
    assert runs(env)[f"{a['id']}@new"]["cwd"] == str(dispatch.work_root() / a["id"])
    c = make_chat(env, "what did you find?", about=a["id"])
    assert c["assignee_cwd"] is None                                  # not the about task's scratch folder
    assert c["chat"]["fork"] == "s1"                                  # still continues the job's session


# --- moving a chat out of scratch ---------------------------------------------------------------

def scratch_chat(env, text="what is a good pork rub?"):
    """A chat that ran its first turn in its scratch folder (routing said none), with a transcript
    where Claude Code keeps it and a file it wrote."""
    env.mp.setenv("FAKE_MODE", "chat")
    c = make_chat(env, text)
    dispatch.poll()
    r = runs(env)[f"{c['id']}@new"]
    old = Path(r["cwd"])
    assert chat.is_scratch(old) and r["session_id"] == "s1"
    (old / "rub.md").write_text("paprika\n")
    (old / "node_modules").mkdir()
    (old / "node_modules/big.js").write_text("x")
    slug = topics.projects_dir() / topics.slug(old)
    slug.mkdir(parents=True)
    (slug / "s1.jsonl").write_text('{"cwd": "%s"}\n' % old)
    (slug / "s1").mkdir()
    (slug / "s1/agent.jsonl").write_text("{}\n")
    return c, old


def test_refile_moves_transcripts_files_runs_and_folder(env, life):
    c, old = scratch_chat(env)
    chat_answer(env.mp, '{"decision": "existing", "folder": "house/recipes", "reason": "cooking"}')
    [res] = chatmove.refile_cmd(env.store, c["id"])
    dest = life / "house/recipes"
    assert res["status"] == "moved" and res["verified"] and res["sessions"]["moved"] == ["s1"]
    to = topics.projects_dir() / topics.slug(dest)
    assert (to / "s1.jsonl").is_file() and (to / "s1/agent.jsonl").is_file()
    assert not (topics.projects_dir() / topics.slug(old) / "s1.jsonl").exists()
    assert (dest / f"chats/{c['id']}/rub.md").read_text() == "paprika\n"
    assert not (dest / f"chats/{c['id']}/node_modules").exists()
    assert (old / "rub.md").exists()                                  # the scratch folder is kept
    got = env.store.read()[c["id"]]
    assert got["assignee_cwd"] == str(dest) and "Moved from its scratch folder" in got["notes"]
    assert runs(env)[f"{c['id']}@new"]["cwd"] == str(dest)
    from tests.test_dispatch import routes
    assert routes(env)[c["id"]]["refiled"] and routes(env)[c["id"]]["from"] == str(old)
    # a reply now resumes the same session in the new folder
    runs_mod.reply(env.store, "web", c["id"], "and for chicken?")
    dispatch.poll()
    assert (env.tmp / "fake.cwd.reply").read_text().strip() == str(dest)
    args = (env.tmp / "fake.args.reply").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1"


def test_refile_makes_a_topic_folder(env, life):
    c, old = scratch_chat(env)
    chat_answer(env.mp, '{"decision": "topic", "folder": "personal/cooking", "about": "Cooking", "reason": "food"}')
    [res] = chatmove.refile_cmd(env.store, c["id"])
    assert res["status"] == "moved" and topics.is_topic(life / "personal/cooking")
    assert "a new topic folder" in env.store.read()[c["id"]]["notes"]


def test_refile_dry_run_moves_nothing(env, life):
    c, old = scratch_chat(env)
    chat_answer(env.mp, '{"decision": "topic", "folder": "personal/cooking", "about": "Cooking", "reason": "food"}')
    [res] = chatmove.refile_cmd(env.store, "all", dry_run=True)
    assert res["status"] == "would-move" and not (life / "personal/cooking").exists()
    assert env.store.read()[c["id"]]["assignee_cwd"] is None


def test_refile_never_moves_a_talking_chat(env, life):
    c, old = scratch_chat(env)
    with dispatch.state_lock(env.store) as box:
        box["state"]["runs"][f"{c['id']}@new"]["status"] = "running"
    [res] = chatmove.refile_cmd(env.store, c["id"], to="house/recipes")
    assert res["status"] == "skipped" and "running" in res["why"]
    assert env.store.read()[c["id"]]["assignee_cwd"] is None


def test_refile_by_hand_and_again(env, life):
    c, old = scratch_chat(env)
    [res] = chatmove.refile_cmd(env.store, c["id"], to="house/lawn")
    assert res["status"] == "moved" and (life / f"house/lawn/chats/{c['id']}/rub.md").exists()
    [res] = chatmove.refile_cmd(env.store, c["id"], to="house/recipes")   # put right by hand
    assert res["status"] == "moved"
    assert (life / f"house/recipes/chats/{c['id']}/rub.md").exists() and not (life / f"house/lawn/chats/{c['id']}").exists()
    assert (topics.projects_dir() / topics.slug(life / "house/recipes") / "s1.jsonl").is_file()
    assert runs(env)[f"{c['id']}@new"]["cwd"] == str(life / "house/recipes")
    from tests.test_dispatch import routes
    assert routes(env)[c["id"]]["from"] == str(old)                  # still names the scratch folder
    chat_answer(env.mp, '{"decision": "existing", "folder": "house/lawn", "reason": "x"}')
    [res] = chatmove.refile_cmd(env.store, c["id"])                   # routing only moves chats in scratch
    assert res["status"] == "skipped"


def test_the_poll_sweeps_an_idle_scratch_chat_once(env, life):
    c, old = scratch_chat(env)
    chat_answer(env.mp, "garbage")                                    # the router fails: tried, not retried
    dispatch.poll()
    from tests.test_dispatch import routes
    assert routes(env)[c["id"]].get("refile_tried")
    chat_answer(env.mp, '{"decision": "existing", "folder": "house/recipes", "reason": "cooking"}')
    dispatch.poll()
    assert env.store.read()[c["id"]]["assignee_cwd"] is None         # not asked again
    with dispatch.state_lock(env.store) as box:
        box["state"]["routes"][c["id"]].pop("refile_tried")
    dispatch.poll()
    assert env.store.read()[c["id"]]["assignee_cwd"] == str(life / "house/recipes")


def test_a_chat_that_starts_talking_mid_sweep_is_tried_again(env, life, monkeypatch):
    c, old = scratch_chat(env)
    chat_answer(env.mp, '{"decision": "existing", "folder": "house/recipes", "reason": "cooking"}')
    real = chatmove.busy
    monkeypatch.setattr(chatmove, "busy", lambda st, tid, n=iter([None]): next(n, "a message waits for an answer"))
    chatmove.sweep(env.store, {})                                     # free when picked, busy when moved
    from tests.test_dispatch import routes
    assert not routes(env).get(c["id"], {}).get("refile_tried")       # not given up on (ngvz, 2026-11-27)
    monkeypatch.setattr(chatmove, "busy", real)
    chatmove.sweep(env.store, {})
    assert env.store.read()[c["id"]]["assignee_cwd"] == str(life / "house/recipes")


def test_the_sweep_can_be_switched_off(env, life):
    c, old = scratch_chat(env)
    chat_answer(env.mp, '{"decision": "existing", "folder": "house/recipes", "reason": "cooking"}')
    (env.tmp / "dispatch.json").write_text(json.dumps({"chat_refile": False}))
    dispatch.poll()
    assert env.store.read()[c["id"]]["assignee_cwd"] is None


def test_a_chat_follows_a_folder_changed_by_hand(env, life):
    """The chat header's folder pick (or `todo edit --cwd`): the next turn resumes in the new folder."""
    c, old = scratch_chat(env)
    [res] = chatmove.refile_cmd(env.store, c["id"], to="house/lawn")
    from magictodo import ops
    with env.store.transaction("web") as txn:
        ops.edit(txn, c["id"], assignee_cwd=str(life / "house/recipes"))
    runs_mod.reply(env.store, "web", c["id"], "and for chicken?")
    dispatch.poll()
    dest = life / "house/recipes"
    assert (env.tmp / "fake.cwd.reply").read_text().strip() == str(dest)
    assert runs(env)[f"{c['id']}@new"]["cwd"] == str(dest)
    assert (topics.projects_dir() / topics.slug(dest) / "s1.jsonl").is_file()
    assert (dest / f"chats/{c['id']}/rub.md").exists()
