"""Per-project State docs (magictodo/projstate.py, MTD-eo2dia, docs/project-state.md): stored in the
database, exported to data/states.json, refreshed by a stand-in claude after a job, one refresh per
project at a time, held by quota. `todo state` and /api/projects/{name}/state. Temp data only."""

import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

from magictodo import cli, projects, projstate, share
from magictodo.store import Store
from tests.test_server import api, env  # noqa: F401  (fixtures)

BODY = "## Works now\n- Ticking chores\n## Changed lately\n- 2026-11-19 State docs\n## In flight\n- Nothing running.\n## Waits on Alex\n- Nothing."


def sl(cwd, *args):
    return subprocess.run(["sl", *args], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


@pytest.fixture
def store(env):  # noqa: F811
    return Store(env[2] / "data")


@pytest.fixture
def proj(env, monkeypatch):  # noqa: F811
    """A project repo (CLAUDE.md, one commit) under a fake life/; no Pebble index."""
    share.repo_root.cache_clear()
    monkeypatch.setattr(share, "LIFE", env[2])
    monkeypatch.setattr(projects, "LIFE", str(env[2]) + "/")
    monkeypatch.setattr(projstate, "tickets", lambda root: {"counts": {"open": 3, "asks": 1}})
    root = env[2] / "personal" / "proj"
    root.mkdir(parents=True)
    sl(root, "init", "-q")
    (root / "CLAUDE.md").write_text("# Proj\nA test project.\n")
    sl(root, "add", "-q", ".")
    sl(root, "commit", "-qm", "base: the start")
    return root


@pytest.fixture
def asked():
    calls = []

    def ask(text, **kw):
        calls.append((text, kw))
        return {"text": "Here it is:\n```markdown\n" + BODY + "\n```", "cost": 0.01}
    ask.calls = calls
    return ask


def facts_of(prompt_text):
    return json.loads(prompt_text.split("Facts (JSON):\n", 1)[1])


def test_queue_refresh_store_and_export(store, proj, asked):
    projstate.queue(store, proj, run="k1", task="t1", title="Do it", result="Built X.", commits=["abc job"])
    assert len(store.states()[str(proj)]["pending"]) == 1
    res = projstate.refresh(store, proj, ask=asked, hold=lambda: None)
    assert res["status"] == "refreshed" and res["jobs"] == 1
    r = store.states()[str(proj)]
    assert r["body"] == BODY and r["pending"] == [] and r["run"] == "k1" and r["task"] == "t1"
    assert r["node"] == share.whereami(proj) and r["cost"] == 0.01 and r["error"] is None
    f = facts_of(asked.calls[0][0])
    assert "old_state" not in f   # the first State: no old one
    assert f["jobs_ended_since"][0]["result"] == "Built X." and f["jobs_ended_since"][0]["commits"] == ["abc job"]
    assert any("base: the start" in c for c in f["new_commits"])   # first State: the latest commits
    assert f["tickets"]["counts"]["asks"] == 1 and "A test project" in f["project_claude_md_start"]
    assert asked.calls[0][1]["cwd"] == str(proj) and asked.calls[0][1]["key"] == "k1"
    out = json.loads((store.dir / "states.json").read_text())
    assert out["states"][0]["body"] == BODY and out["states"][0]["pending"] == 0
    # nothing pending: nothing to do
    assert projstate.refresh(store, proj, ask=asked, hold=lambda: None)["status"] == "nothing"
    assert len(asked.calls) == 1


def test_second_refresh_sees_the_old_state_and_only_new_commits(store, proj, asked):
    projstate.queue(store, proj, run="k1")
    projstate.refresh(store, proj, ask=asked, hold=lambda: None)
    (proj / "x.txt").write_text("x\n")
    sl(proj, "add", "-q", "x.txt")
    sl(proj, "commit", "-qm", "second: more")
    projstate.queue(store, proj, run="k2")
    projstate.refresh(store, proj, ask=asked, hold=lambda: None)
    f = facts_of(asked.calls[1][0])
    assert f["old_state"] == BODY
    assert len(f["new_commits"]) == 1 and "second: more" in f["new_commits"][0]


def test_held_and_failed_refreshes_keep_the_jobs(store, proj, asked, monkeypatch):
    projstate.queue(store, proj, run="k1")
    res = projstate.refresh(store, proj, ask=asked, hold=lambda: "the 90% weekly reserve")
    assert res["status"] == "held" and not asked.calls
    r = store.states()[str(proj)]
    assert len(r["pending"]) == 1 and r["error"].startswith("held:") and r["error_at"]

    def bad(text, **kw):
        raise RuntimeError("timed out")
    assert projstate.refresh(store, proj, ask=bad, hold=lambda: None)["status"] == "error"
    assert len(store.states()[str(proj)]["pending"]) == 1
    # the poll waits RETRY_MIN after a failed try, then starts a worker
    monkeypatch.setattr(projstate, "spawn", lambda st, root: True)
    assert projstate.due(store) == []
    later = dt.datetime.now().astimezone() + dt.timedelta(minutes=projstate.RETRY_MIN + 1)
    assert projstate.due(store, now=later) == [str(proj)]


def test_one_refresh_at_a_time_and_jobs_queued_meanwhile_are_taken(store, proj, asked):
    projstate.queue(store, proj, run="k1")
    with projstate._locked(proj) as got:
        assert got and projstate.refreshing(proj)
        assert projstate.refresh(store, proj, ask=asked, hold=lambda: None)["status"] == "busy"
    assert not projstate.refreshing(proj)

    def ask(text, **kw):
        if not ask.n:   # a job lands while the first refresh runs
            projstate.queue(store, proj, run="k2", start=False)
        ask.n += 1
        return asked(text, **kw)
    ask.n = 0
    res = projstate.refresh(store, proj, ask=ask, hold=lambda: None)
    assert res["status"] == "refreshed" and ask.n == 2
    r = store.states()[str(proj)]
    assert r["pending"] == [] and r["run"] == "k2"


def test_after_run_queues_only_on_new_commits(store, proj, asked):
    r = {"task": "t1", "cwd": str(proj / "sub"), "result": "done it", "title": "T"}
    (proj / "sub").mkdir()
    assert projstate.after_run(store, r, "done", "k1")["run"] == "k1"   # no State yet: write the first
    projstate.refresh(store, proj, ask=asked, hold=lambda: None)
    assert projstate.after_run(store, r, "done", "k2") is None          # no new commits since
    (proj / "y.txt").write_text("y\n")
    sl(proj, "add", "-q", "y.txt")
    sl(proj, "commit", "-qm", "job: y")
    assert projstate.after_run(store, r, "done", "k3")["result"] == "done it"
    # share runs are queued by the landing; chats and folders outside a project never
    assert projstate.after_run(store, {**r, "share": "/x"}, "done", "k4") is None
    assert projstate.after_run(store, r, "chat", "k5") is None
    assert projstate.after_run(store, {**r, "cwd": str(proj.parent)}, "done", "k6") is None


def test_resolve(store, proj):
    projstate.queue(store, proj, start=False)
    assert projstate.resolve(store, "proj") == proj
    assert projstate.resolve(store, "personal/proj") == proj
    (proj / "sub").mkdir()
    assert projstate.resolve(store, str(proj / "sub")) == proj   # a folder inside it
    with pytest.raises(projstate.NotFound):
        projstate.resolve(store, "nope")


def test_api_and_cli(api, store, proj, asked, monkeypatch, capsys):  # noqa: F811
    projstate.queue(store, proj, run="k1", start=False)
    monkeypatch.setattr(projstate, "_ask", asked)
    monkeypatch.setattr(projstate, "_hold", lambda: None)
    v = api.get("/api/projects/proj/state").json()
    assert v["body"] == "" and v["pending"] == 1 and v["rel"] == "personal/proj"
    assert api.get("/api/projects/nope/state").status_code == 404
    r = api.post("/api/projects/proj/state")
    assert r.status_code == 202 and r.json()["state"]["pending"] == 2   # queued; no worker for a temp store
    assert cli.main(["state", "proj", "--refresh"]) == 0
    out = capsys.readouterr().out
    assert "## Works now" in out and "personal/proj: State" in out
    assert api.get("/api/projects/proj/state").json()["body"] == BODY
    assert cli.main(["state"]) == 0
    assert "personal/proj: written" in capsys.readouterr().out
    assert cli.main(["state", "proj", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["body"] == BODY


def test_clean():
    assert projstate.clean("Sure!\n\n" + BODY) == BODY
    assert projstate.clean("```\n" + BODY + "\n```") == BODY
    assert len(projstate.clean(BODY + "\n- x" * 200).splitlines()) == projstate.CUT_LINES
