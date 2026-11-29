"""`todo runs / activity / reply / seen / stop / again / model / chat / job activity` (magictodo/cli_runs.py):
temp data only, no real claude (the dispatcher is mocked or only the database is written)."""

import json

from magictodo import cli, dispatch, runs
from magictodo.model import resolve
from tests.test_server import api, claude_run, env  # noqa: F401  (fixtures)


def run(capsys, *argv):
    code = cli.main(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def text(capsys, *argv):
    code = cli.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_runs_and_activity_match_the_api(capsys, env, api):
    store, t, key, _ = claude_run(env[2], status="done")
    code, out = run(capsys, "runs")
    assert code == 0 and out == api.get("/api/runs?limit=20").json()
    code, out = run(capsys, "runs", "--task", "ZZ job", "-n", "5")
    assert out == api.get(f"/api/runs?limit=5&task={t['id']}").json()
    code, out = run(capsys, "activity", t["id"])
    assert out == api.get(f"/api/tasks/{t['id']}/activity").json()
    code, out, _ = text(capsys, "runs")
    assert t["id"] in out and "done" in out
    code, out, _ = text(capsys, "activity", "ZZ job")
    assert "run " + key in out and "out.md" in out and "Write ~/x" in out


def test_activity_follow_prints_new_steps(capsys, env, monkeypatch):
    store, t, key, _ = claude_run(env[2], status="done")
    real = runs.follow

    def follow(store_, cursor, task=None, **kw):
        store_.add_step(t["id"], key, "text", "Hello from Claude")
        return real(store_, cursor, task=task, max_seconds=0, sleep=lambda s: None)

    monkeypatch.setattr(runs, "follow", follow)
    code, out, _ = text(capsys, "activity", t["id"], "--follow")
    assert code == 0 and "Hello from Claude" in out


def test_seen_and_all(capsys, env):
    store, t, key, _ = claude_run(env[2], status="done")
    code, out = run(capsys, "seen", t["id"])
    assert out["run"]["key"] == key and out["run"]["seen"]
    code, out = run(capsys, "seen", t["id"], "--unread")
    assert out["run"]["seen"] is None
    code, out = run(capsys, "seen", "--all")
    assert [r["key"] for r in out["runs"]] == [key] and store.runs()[key]["seen"]
    code, out = run(capsys, "seen", "--all")
    assert out["runs"] == []
    code, out = run(capsys, "seen")
    assert code == 1


def test_stop_nothing_running_is_an_error(capsys, env):
    store, t, key, _ = claude_run(env[2], status="done")
    code, out = run(capsys, "stop", t["id"])
    assert code == 1 and out["error"]


def test_reply_queues_on_the_session(capsys, env, monkeypatch):
    store, t, key, _ = claude_run(env[2], status="done")
    monkeypatch.setattr(dispatch, "queue_reply", lambda s, tid, txt, files=None, op=None, early=None, quote=None: (key, {"id": 1, "text": txt, "status": "queued", **({"quote": quote} if quote else {})}, None))
    code, out = run(capsys, "reply", t["id"], "go", "ahead")
    assert code == 0 and out["reply"]["text"] == "go ahead" and out["run"]["key"] == key
    code, out = run(capsys, "reply", t["id"], "  ")
    assert code == 1
    code, out = run(capsys, "reply", t["id"], "why?", "--quote", "it failed")
    assert code == 0 and out["reply"]["quote"] == "it failed"


def test_reply_without_a_session_hands_the_task_back(capsys, env):
    from magictodo import ops
    from magictodo.store import Store
    store = Store(env[2] / "data")
    with store.transaction("test") as txn:
        t = ops.add(txn, "ZZ asked", tags=["needs-alex"])
    code, out = run(capsys, "reply", t["id"], "yes please")
    assert code == 0 and out["assignee"] == "claude" and "needs-alex" not in out["tags"]
    assert "Alex] yes please" in out["notes"]
    with store.transaction("test") as txn:
        u = ops.add(txn, "ZZ asked again", tags=["needs-alex"])
    code, out = run(capsys, "reply", u["id"], "this one", "--quote", "option B")
    assert code == 0 and "> option B" in out["notes"] and "this one" in out["notes"]


def test_again_and_model(capsys, env):
    store, t, key, _ = claude_run(env[2], status="done")
    code, out = run(capsys, "model", t["id"], "opus")
    assert code == 0 and "model:opus" in out["tags"]
    code, out = run(capsys, "model", t["id"], "none")
    assert not [g for g in out["tags"] if g.startswith("model:")]
    code, out = run(capsys, "again", t["id"])
    assert code == 0 and out["assignee"] == "claude"


def test_chat_and_erase(capsys, env):
    store, t, key, _ = claude_run(env[2], status="done")
    code, out = run(capsys, "chat", "what", "is", "this", "--about", t["id"])
    assert code == 0 and resolve(store.read(), out["id"])["title"].startswith("what is this")
    code, out = run(capsys, "chat", "  ")
    assert code == 1
    code, out = run(capsys, "chat", "x", "--about", "no such zzzz")
    assert code == 1
    code, out = run(capsys, "chat", "--erase", "nonesuch")
    assert code == 1
    code, out = run(capsys, "chat", "secret", "--incognito", "--keep", "60")
    assert code == 0 and resolve(store.read(), out["id"])["chat"]["keep_min"] == 60
    code, out2 = run(capsys, "chat", "--set-keep", out["id"], "leave")
    assert code == 0 and out2["keep_min"] is None
    code, _ = run(capsys, "chat", "--set-keep", t["id"], "60")
    assert code == 1


def test_chat_about_a_view(capsys, env):
    """UI 15b: `todo chat --view` is the app's Chat about this on a list: the view's name, filter and ids."""
    from magictodo.store import Store
    store = Store()
    code, a = run(capsys, "add", "ZZ test view chat one", "--tag", "zzv")
    code, v = run(capsys, "view", "save", "ZZ Vw", "#zzv")
    assert code == 0, v
    code, out = run(capsys, "chat", "what", "next?", "--view", "ZZ Vw", "--quote", "view chat one")
    assert code == 0, out
    meta = store.read()[out["id"]]["chat"]
    assert meta["view"] == {"name": "ZZ Vw", "query": "#zzv", "ids": [a["id"]]} and meta["quote"] == "view chat one"
    code, out = run(capsys, "chat", "x", "--view", "no such view zzzz")
    assert code == 1


def test_job_activity_errors_like_the_route(capsys, env):
    code, out = run(capsys, "job", "activity", "nojob")
    assert code == 1 and out["error"]


def test_show_lists_the_chats_about_a_task(capsys, env, api):
    """Panes F14: `todo show` (and GET /api/tasks/{id}) lists the chats the task's page shows: newest said
    first, without incognito or archived ones."""
    code, t = run(capsys, "add", "ZZ test chats about me")
    code, a = run(capsys, "chat", "first", "question", "--about", t["id"])
    code, b = run(capsys, "chat", "second", "question", "--about", t["id"])
    code, _ = run(capsys, "chat", "secret", "one", "--about", t["id"], "--incognito")
    code, c = run(capsys, "chat", "gone", "one", "--about", t["id"])
    assert code == 0
    code, _ = run(capsys, "archive", c["id"])
    assert code == 0
    code, out = run(capsys, "show", t["id"])
    assert [x["id"] for x in out["chats"]] == [b["id"], a["id"]] and out["chats"][0]["title"].startswith("second")
    assert api.get(f"/api/tasks/{t['id']}").json()["chats"] == out["chats"]
    code, out, _ = text(capsys, "show", t["id"])
    assert f"chat: {b['id']}  second question" in out and "secret" not in out and "gone" not in out
    code, out = run(capsys, "show", a["id"])
    assert out["chats"] == []
