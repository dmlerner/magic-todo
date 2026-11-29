"""Pause all (magictodo/jobpause.py), its API routes and Retry. Temp dirs and fakes only: never the
live flag file, units or processes."""

import os

import pytest
from fastapi.testclient import TestClient

from magictodo import jobhealth, jobpause, jobs, runner, server
from magictodo.store import Store


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_JOBS_PAUSED", str(tmp_path / "jobs.paused"))
    monkeypatch.setenv("MAGICTODO_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch.json"))
    store = Store(tmp_path / "data")
    proj = tmp_path / "proj"
    proj.mkdir()
    jobs.add(store, "zz-a", cwd=str(proj), purpose="ZZ test")
    stopped_units, killed = [], []
    monkeypatch.setattr(runner, "stop_unit", lambda u: stopped_units.append(u))
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(jobs, "active_units", lambda: set())
    monkeypatch.setattr(jobs, "claude_processes", lambda: [])

    class E:
        pass
    e = E()
    e.tmp, e.store, e.proj, e.units, e.killed = tmp_path, store, proj, stopped_units, killed
    return e


def test_pause_all_flag_stops_units_and_stray_processes(env):
    r = jobpause.pause_all(env.store)
    assert r == {"paused": True, "stopped": []} and jobpause.is_paused()
    procs = [{"pid": 11, "cwd": str(env.proj), "job": None},          # bare claude -p in the job's folder
             {"pid": 12, "cwd": "/elsewhere", "job": "zz-a"},         # MAGICTODO_JOB names the job
             {"pid": 13, "cwd": "/elsewhere", "job": None}]           # not ours: left alone
    stopped = jobpause.stop_running(env.store, {"todo-job-zz-a", "todo-dispatch-1", "other.service"}, procs)
    assert sorted(env.units) == ["todo-dispatch-1", "todo-job-zz-a"]
    assert env.killed == [11, 12] and len(stopped) == 4
    assert jobpause.resume_all() == {"paused": False, "stopped": []} and not jobpause.is_paused()


def test_a_running_job_run_is_recorded_stopped(env):
    with runner.state_lock(env.store) as box:
        box["state"]["runs"]["job:zz-a@x"] = {"task": "job:zz-a", "job": "zz-a", "title": "zz-a", "status": "running",
                                              "attempts": 1, "starts": [], "cwd": str(env.proj), "unit": "todo-job-zz-a"}
    assert jobpause.stop_running(env.store, set(), []) == ["run job:zz-a@x"]
    r = env.store.runs()["job:zz-a@x"]
    assert r["status"] == "stopped" and env.units == ["todo-job-zz-a"]


def test_poll_stops_what_slipped_in_while_paused(env):
    jobpause.pause_all(env.store)
    jobhealth.poll(env.store, push=False, persist=True, checks={n: (lambda: (True, "ok")) for n in ("chrome9333", "claude", "gmail")},
                   units={"todo-job-zz-a"}, procs=[])
    assert env.units == ["todo-job-zz-a"]


def test_api_pause_all_per_job_and_retry(env):
    app = server.create_app(env.tmp / "data", cfg=env.tmp / "cfg", state=env.tmp / "state", web=env.tmp)
    token = (env.tmp / "cfg" / "token").read_text().strip()
    c = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert c.get("/api/jobs").json()["paused_all"] is False
    assert c.post("/api/jobs/pause-all").json()["paused"] is True
    assert c.get("/api/jobs").json()["paused_all"] is True
    assert c.post("/api/jobs/resume-all").json()["paused"] is False
    assert c.get("/api/jobs").json()["paused_all"] is False
    assert c.post("/api/jobs/zz-a/pause").json() == {"jobs": ["zz-a"]}
    assert [j["state"] for j in c.get("/api/jobs").json()["jobs"]] == ["paused"]
    assert c.post("/api/jobs/zz-a/resume").status_code == 200
    assert c.post("/api/jobs/nope/pause").status_code == 404
    # Retry goes through `todo job run`: paused -> the gate says skipped (exit 75), not started
    jobpause.pause_all(env.store)
    r = c.post("/api/jobs/zz-a/retry").json()
    assert r["started"] is False
