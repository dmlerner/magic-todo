"""The quota owner (magictodo/quota.py, docs/quota.md): the 90% reserve, the runaway pause with its one
question to Alex, approve / stop, the exemptions, and spend from metrics.db plus the live estimate."""

import datetime as dt
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from magictodo import actions, cli, metrics, quota, runner
from magictodo.server import create_app
from magictodo.store import Store

NOW = dt.datetime(2026, 11, 18, 20, 0, tzinfo=dt.timezone.utc)


def at(hours_ago: float) -> str:
    return (NOW - dt.timedelta(hours=hours_ago)).astimezone().isoformat(timespec="seconds")


def call(cost, *, task=None, job=None, hours_ago=1.0, sid=None, resumed=False):
    metrics.insert("claude_calls", {"kind": "run", "started": at(hours_ago), "task": task, "job": job,
                                    "session_id": sid, "resumed": int(resumed), "cost_usd": cost})


@pytest.fixture
def store():
    return Store()


def add(store, title, **kw):
    return actions.add(store, "web", {"title": title, **kw})[0]


def test_the_reserve_holds_managed_work_at_90_percent():
    assert quota.reserve_hold({"used_pct": 89.9}) is None
    assert quota.reserve_hold({"used_pct": None}) is None
    why = quota.reserve_hold({"used_pct": 90.0, "resets": "2026-11-25T01:00"})
    assert "90%" in why and "2026-11-25 01:00" in why
    assert quota.reserve_hold({"used_pct": 95.0, "stale": True})          # a stale reading is a floor: still holds
    # exempt launches (Alex asked directly) pass the reserve, not the out-of-usage block
    assert quota.gate(exempt=True, runs={}, us={"used_pct": 95.0}, now=NOW) is None
    assert quota.gate(runs={}, us={"used_pct": 95.0}, now=NOW).startswith("95%")
    out = {"r": {"status": "blocked", "quota_until": "2099-01-01T00:00:00+00:00"}}
    assert runner.quota_block(out, NOW.astimezone())                       # the fixture shape runner uses
    assert quota.gate(exempt=True, runs=out, now=NOW).startswith("plan usage limit")


def test_resumed_calls_count_their_increase_and_subtasks_roll_up(store):
    root = add(store, "Crawl listings", assignee="claude")
    sub = add(store, "batch 1", parent=root["id"], assignee="claude")
    call(10.0, task=root["id"], sid="s1", hours_ago=10)
    call(15.0, task=root["id"], sid="s1", resumed=True, hours_ago=5)       # a resumed call's own cost (MTD-k75sc1)
    call(4.0, task=sub["id"], sid="s2", hours_ago=1)
    call(3.0, job="insurance", hours_ago=30)                               # outside the job's 24 h
    call(2.0, job="insurance", hours_ago=2)
    runs = {"k": {"status": "running", "task": sub["id"], "live_usd": 1.5}}
    sp = quota.spend(store.read(), NOW, runs)
    assert sp["task"][root["id"]]["usd"] == pytest.approx(30.5)
    assert sp["task"][root["id"]]["burn_usd"] == pytest.approx(5.5)       # the last 3 hours
    assert sp["job"]["insurance"]["usd_24h"] == pytest.approx(2.0)


def test_a_runaway_task_is_paused_once_and_alex_approves(store):
    root = add(store, "Crawl photos", assignee="claude")
    sub = add(store, "next batch", parent=root["id"], assignee="claude")
    call(95.0, task=root["id"], sid="s1", hours_ago=20)
    sent = []
    new = quota.sweep(store, runs={}, now=NOW, send=lambda m, t: sent.append((t, m)))
    k = f"task:{root['id']}"
    assert [n["key"] for n in new] == [k] and len(sent) == 1
    assert "Crawl photos" in sent[0][1] and "$95" in sent[0][1]
    tasks = store.read()
    assert tasks[root["id"]]["assignee"] is None and tasks[sub["id"]]["assignee"] is None   # taken back
    assert quota.held_by_trip(task=sub["id"], tasks=tasks).startswith("paused for your approval")
    assert quota.sweep(store, runs={}, now=NOW, send=lambda m, t: sent.append(m)) == [] and len(sent) == 1   # asked once
    t = quota.answer(k, "approve", store, now=NOW)
    assert t["status"] == "approved"
    tasks = store.read()
    assert tasks[root["id"]]["assignee"] == "claude" and tasks[sub["id"]]["assignee"] == "claude"
    assert quota.held_by_trip(task=sub["id"], tasks=tasks) is None
    call(50.0, task=sub["id"], sid="s3", hours_ago=0.5)                     # $145, under the new $185; burn quiet
    assert quota.sweep(store, runs={}, now=NOW, send=lambda m, t: sent.append(m)) == []
    call(45.0, task=sub["id"], sid="s4", hours_ago=0.2)                     # $190: over again, asked again
    assert len(quota.sweep(store, runs={}, now=NOW, send=lambda m, t: sent.append(m))) == 1 and len(sent) == 2


def test_burn_trips_a_task_and_stop_keeps_it_taken_back(store):
    root = add(store, "Loop", assignee="claude")
    call(30.0, task=root["id"], sid="a", hours_ago=2)
    call(30.0, task=root["id"], sid="b", hours_ago=1)
    new = quota.sweep(store, runs={}, now=NOW, send=lambda m, t: None)
    assert "last 3 hours" in new[0]["why"]
    quota.answer(f"task:{root['id']}", "stop", store, now=NOW)
    assert store.read()[root["id"]]["assignee"] is None
    assert quota.load()["trips"][f"task:{root['id']}"]["status"] == "stopped"
    with pytest.raises(Exception):
        quota.answer("task:nope", "approve", store, now=NOW)


def test_a_runaway_job_is_paused_by_quota_and_resumed_on_approval(store):
    from magictodo import jobs
    jobs.add(store, "zz-test", cwd="/tmp", purpose="ZZ test job")
    call(40.0, job="zz-test", sid="j1", hours_ago=3)
    new = quota.sweep(store, runs={}, now=NOW, send=lambda m, t: None)
    assert new[0]["key"] == "job:zz-test"
    j = jobs.get(store, "zz-test")
    assert j["paused"]["by"] == "quota"
    assert quota.gate(job="zz-test", runs={}, us={"used_pct": 10.0}, now=NOW).startswith("paused for your approval")
    quota.answer("job:zz-test", "approve", store, now=NOW)
    assert not jobs.get(store, "zz-test")["paused"]


def test_live_estimate_counts_before_the_call_ends(store):
    u = metrics.Usage()
    msg = {"type": "assistant", "message": {"id": "m1", "model": "claude-opus-5-5",
                                             "usage": {"input_tokens": 1000, "output_tokens": 1000,
                                                       "cache_read_input_tokens": 1_000_000}}}
    u.feed(msg)
    u.feed(msg)                                                             # the same message again: counted once
    assert u.est_usd == pytest.approx(5 * (1000 + 5000 + 100_000) / 1e6)


def test_status_cli_and_api(store, capsys, tmp_path):
    root = add(store, "Crawl photos", assignee="claude")
    call(95.0, task=root["id"], sid="s1", hours_ago=2)
    quota.sweep(store, runs={}, now=dt.datetime.now(dt.timezone.utc), send=lambda m, t: None)
    s = quota.status(store, us={"used_pct": 12.0, "plan": {"name": "Max 5x", "tier": "default_claude_max_5x"}})
    assert s["rules"]["task_pct"] == pytest.approx(90 * 0.055 * 4, abs=0.1)   # a Max 5x week is a quarter as big
    assert s["trips"][0]["status"] == "pending" and s["hold"] is None
    assert cli.main(["quota"]) == 0
    out = capsys.readouterr().out
    assert "reserve: managed work pauses at 90%" in out and f"task:{root['id']}" in out
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(Path(os.environ["MAGICTODO_DATA"]), cfg=tmp_path / "cfg", state=Path(os.environ["MAGICTODO_STATE"]),
                     web=web)
    c = TestClient(app, headers={"Authorization": f"Bearer {(tmp_path / 'cfg' / 'token').read_text().strip()}"})
    assert c.get("/api/quota").json()["trips"][0]["key"] == f"task:{root['id']}"
    assert c.post("/api/quota/answer", json={"key": "nope", "verdict": "maybe"}).status_code == 400
    r = c.post("/api/quota/answer", json={"key": f"task:{root['id']}", "verdict": "approve"}).json()
    assert r["trip"]["status"] == "approved" and store.read()[root["id"]]["assignee"] == "claude"
    assert cli.main(["quota", "stop", f"task:{root['id']}"]) == 0
    assert "stopped" in capsys.readouterr().out
