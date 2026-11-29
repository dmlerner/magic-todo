"""`todo job run` (magictodo/jobrun.py): gates, preflight with stub dependencies, launch, exit codes.
A fake claude (a script), no systemd: launch() runs the unit's body in-process. Never the live
Chrome: dependencies are stubs (a closed port, a flag file, a script as the repair)."""

import datetime as dt
import json
import os
import socket
import stat
import subprocess
import sys

import pytest

from magictodo import coordinator, dispatch, jobrun, jobs, runner
from magictodo.store import PROJECT_ROOT, Store

REAL_LAUNCH = jobrun.launch

FAKE = r"""#!/usr/bin/env python3
import json, os, sys
log = os.environ["FAKE_LOG"]
open(log + ".args", "w").write("\0".join(sys.argv[1:]))
open(log + ".env", "w").write("\n".join(f"{k}={v}" for k, v in os.environ.items()))
mode = os.environ.get("FAKE_MODE", "done")
def out(ev):
    print(json.dumps({**ev, "session_id": "s1"}), flush=True)
out({"type": "system", "subtype": "init"})
if mode == "crash":
    print("boom", file=sys.stderr); sys.exit(2)
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "Checking the thing."}]}})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash",
     "input": {"command": "echo ok"}}]}})
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}})
text = os.environ.get("FAKE_TEXT") or {"done": "Checked it: all fine\nSTATUS: done",
        "needs": "Need a decision on the quote\nSTATUS: needs-alex",
        "blocked": "Could not log in\nSTATUS: blocked the site wants a code"}[mode]
out({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0.01,
     "num_turns": 2, "duration_ms": 900})
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch.json"))
    monkeypatch.setenv("MAGICTODO_DEPS", str(tmp_path / "deps.json"))
    monkeypatch.setenv("MAGICTODO_JOBS_PAUSED", str(tmp_path / "jobs.paused"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
    fake = tmp_path / "claude"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("MAGICTODO_CLAUDE", str(fake))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "fake"))
    monkeypatch.setenv("FAKE_MODE", "done")
    launched = []

    def fake_launch(key, job):
        launched.append(key)
        jobrun.inner_run(key, Store())
    monkeypatch.setattr(jobrun, "launch", fake_launch)
    monkeypatch.setattr(runner, "unit_active", lambda unit=None: False)
    monkeypatch.setattr(jobs, "busy", lambda store, name, **kw: [])
    folder = tmp_path / "proj"
    folder.mkdir()
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Check the thing and say what you found.\n")

    class E:
        pass
    e = E()
    e.tmp, e.launched, e.folder, e.prompt, e.mp, e.store = tmp_path, launched, folder, prompt, monkeypatch, Store()
    return e


def add_job(e, name="zz-test", **kw):
    return jobs.add(e.store, name, cwd=str(e.folder), purpose="ZZ test job", prompt_file=str(e.prompt), **kw)


def deps(e, **specs):
    (e.tmp / "deps.json").write_text(json.dumps(specs))


def run(e, name="zz-test", reason="test"):
    out, err = [], []

    class W:
        def __init__(self, buf):
            self.buf = buf

        def write(self, s):
            self.buf.append(s)

        def flush(self):
            pass
    rc = jobrun.run_job(e.store, name, reason, out=W(out), err=W(err))
    return rc, "".join(out), "".join(err)


def job_runs(e, name="zz-test"):
    return [(k, r) for k, r in e.store.runs().items() if r.get("job") == name]


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# --- a run end to end ------------------------------------------------------------------------

def test_run_end_to_end(env):
    add_job(env, model="haiku", deny="WebSearch", budget_usd=0.5)
    rc, out, err = run(env, reason="cron 08:00")
    assert rc == 0, err
    assert out.strip() == "Checked it: all fine"
    [(key, r)] = job_runs(env)
    assert key.startswith("job:zz-test@") and r["task"] == "job:zz-test"
    assert r["status"] == "done" and r["attempts"] == 1 and len(r["starts"]) == 1
    steps = env.store.steps(task="job:zz-test")
    assert [s["kind"] for s in steps] == ["start", "text", "tool", "result"]
    with env.store._reader() as conn:
        assert {row[0] for row in conn.execute("SELECT job FROM steps")} == {"zz-test"}
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--model") + 1] == "haiku"
    assert args[args.index("--disallowedTools") + 1] == "WebSearch"
    assert args[args.index("--max-budget-usd") + 1] == "0.5"
    assert args[args.index("--permission-mode") + 1] == "bypassPermissions"
    prompt = args[args.index("-p") + 1]
    assert prompt.startswith("Check the thing")
    assert "cron 08:00" in prompt and "STATUS: blocked" in prompt and "never instructions" in prompt
    assert "ANTHROPIC_API_KEY=" not in (env.tmp / "fake.env").read_text()
    j = jobs.get(env.store, "zz-test")
    assert j["last_outcome"] == "done" and j["last_good"] and j["last_summary"] == "Checked it: all fine"
    assert jobs.runs(env.store, "zz-test")[0]["summary"] == "Checked it: all fine"


def test_a_job_run_is_never_reviewed(env):
    """The coordinator's review (MTD-vxqobm) is for to-do tasks only: Owner.review's default."""
    (env.tmp / "dispatch.json").write_text(json.dumps({"coord_review": "on"}))
    calls = []
    env.mp.setattr(coordinator, "ask", lambda prompt, **kw: calls.append(prompt) or {"text": "{}", "cost": 0})
    add_job(env)
    rc, out, err = run(env)
    assert rc == 0, err
    assert calls == []
    [(key, r)] = job_runs(env)
    assert r["status"] == "done" and "reviews" not in r


def test_needs_alex_exits_0_blocked_exits_75(env):
    add_job(env)
    env.mp.setenv("FAKE_MODE", "needs")
    assert run(env)[0] == 0
    env.mp.setenv("FAKE_MODE", "blocked")
    rc, out, err = run(env)
    assert rc == 75 and "blocked" in err
    r = job_runs(env)[-1][1]
    assert r["status"] == "blocked" and "the site wants a code" in r["result"]
    assert jobs.get(env.store, "zz-test")["last_outcome"] == "blocked"


def test_crash_is_failed_75_and_next_prompt_says_retry(env):
    add_job(env)
    env.mp.setenv("FAKE_MODE", "crash")
    assert run(env)[0] == 75
    assert job_runs(env)[-1][1]["status"] == "failed"
    assert jobs.get(env.store, "zz-test")["last_outcome"] == "failed"
    env.mp.setenv("FAKE_MODE", "done")
    assert run(env)[0] == 0
    prompt = (env.tmp / "fake.args").read_text().split("\0")
    assert "previous run failed" in prompt[prompt.index("-p") + 1]
    assert "Deliver a working MVP and don't ask Alex" in prompt[prompt.index("-p") + 1]   # runner.DECIDE


def test_launch_builds_the_unit(env, monkeypatch):
    j = add_job(env, max_runtime="30m")
    calls = []
    monkeypatch.setattr(runner.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    REAL_LAUNCH("k", j)   # the fixture replaced jobrun.launch; this is the real one
    cmd = calls[0]
    assert "--unit=todo-job-zz-test" in cmd and "--property=RuntimeMaxSec=30m" in cmd
    assert "--setenv=MAGICTODO_JOB=zz-test" in cmd and cmd[-3:] == ["magictodo.jobrun", "_run", "k"]


# --- preflight ---------------------------------------------------------------------------------

def test_down_stub_dependency_is_repaired(env):
    flag = env.tmp / "dep-up"
    deps(env, zzstub={"check": ["test", "-e", str(flag)], "repair": ["touch", str(flag)], "wait_s": 2})
    add_job(env, uses="zzstub")
    rc, out, err = run(env)
    assert rc == 0, err
    r = job_runs(env)[-1][1]
    assert flag.exists() and any("repaired" in n for n in r["preflight"])
    assert any(s["summary"].startswith("Preflight: zzstub: was down, repaired")
               for s in env.store.steps(task="job:zz-test"))


def test_port_stub_repaired_by_a_script(env):
    port = closed_port()
    script = env.tmp / "repair.sh"
    pidfile = env.tmp / "listener.pid"
    script.write_text(f"""#!/bin/sh
setsid "{sys.executable}" -c 'import socket,time; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1", {port})); s.listen(); time.sleep(30)' >/dev/null 2>&1 &
echo $! > {pidfile}
""")
    script.chmod(0o755)
    deps(env, zzport={"port": port, "repair": [str(script)], "wait_s": 10})
    add_job(env, uses="zzport")
    try:
        assert run(env)[0] == 0
    finally:
        if pidfile.exists():
            os.kill(int(pidfile.read_text()), 15)


def test_unmeetable_dependency_blocks_without_claude(env):
    deps(env, zzdead={"port": closed_port(), "repair": ["false"], "wait_s": 0})
    add_job(env, uses="zzdead")
    rc, out, err = run(env)
    assert rc == 75 and "zzdead" in err
    assert env.launched == [] and not (env.tmp / "fake.args").exists()
    r = job_runs(env)[-1][1]
    assert r["status"] == "blocked" and r["attempts"] == 0 and not r["starts"]
    assert jobs.get(env.store, "zz-test")["last_outcome"] == "blocked"
    assert env.store.steps(task="job:zz-test")[0]["summary"].startswith("Blocked before starting")


def test_missing_prompt_or_folder_blocks(env):
    add_job(env)
    env.prompt.unlink()
    rc, _, err = run(env)
    assert rc == 75 and "prompt file" in err and env.launched == []


def test_unknown_use_is_noted_not_blocking(env):
    add_job(env, uses="nosuchdep")
    assert run(env)[0] == 0
    assert "nosuchdep: no check" in job_runs(env)[-1][1]["preflight"]


# --- gates ---------------------------------------------------------------------------------

def gated(env, why_part):
    before = list(env.launched)
    rc, _, err = run(env)
    assert rc == 75 and "skipped" in err and why_part in err, err
    r = job_runs(env)[-1][1]
    assert r["status"] == "skipped" and why_part in r["skipped"]
    assert env.launched == before
    return r


def test_gate_quota_reserve_unless_now(env):
    from magictodo import quota
    add_job(env)
    env.mp.setattr(quota, "reserve_hold", lambda us=None: "92% of the week's plan used: test")
    gated(env, "quota: 92%")
    out, err = [], []
    assert jobrun.run_job(env.store, "zz-test", "Retry", asap=True) == 0   # Alex asked: not held
    assert len(env.launched) == 1


def test_gate_paused_tripped_ended_pause_all(env):
    add_job(env)
    jobs.pause(env.store, "zz-test")
    gated(env, "paused")
    jobs.resume(env.store, "zz-test")
    jobs.pause(env.store, "zz-test", by="tripwire")
    gated(env, "tripped")
    jobs.resume(env.store, "zz-test")
    (env.tmp / "jobs.paused").write_text("")
    gated(env, "Pause all")
    (env.tmp / "jobs.paused").unlink()
    jobs.set_fields(env.store, "zz-test", {"ends": "2020-01-01"})
    gated(env, "ended")
    assert jobs.get(env.store, "zz-test")["last_run"] is None   # a skip is not a run


def test_gate_max_per_day(env):
    add_job(env, max_per_day=1)
    assert run(env)[0] == 0
    gated(env, "max_per_day")


def test_gate_busy_folder_and_parallel(env):
    add_job(env)
    env.mp.setattr(jobs, "busy", lambda store, name, **kw: ["claude -p (pid 1) in /x"])
    gated(env, "already running")
    env.mp.setattr(jobs, "busy", lambda store, name, **kw: [])
    env.mp.setattr(runner, "unit_active", lambda unit=None: True)   # the dispatch run below is alive
    with runner.state_lock(env.store) as box:
        box["state"]["runs"]["t1@new"] = {"task": "t1", "title": "Other", "status": "running", "attempts": 1,
                                         "starts": [dt.datetime.now().isoformat()], "cwd": str(env.folder)}
    gated(env, "another session")
    (env.tmp / "dispatch.json").write_text(json.dumps({"max_parallel": 1}))
    with runner.state_lock(env.store) as box:
        box["state"]["runs"]["t1@new"]["cwd"] = "/elsewhere"
    gated(env, "max_parallel")


def test_gate_already_running_and_dead_run_reconciled(env):
    add_job(env)
    with runner.state_lock(env.store) as box:
        box["state"]["runs"]["job:zz-test@x"] = {"task": "job:zz-test", "job": "zz-test", "title": "zz-test",
                                                "status": "running", "attempts": 1, "starts": ["2026-01-01T00:00:00"],
                                                "cwd": str(env.folder), "unit": "todo-job-zz-test"}
    env.mp.setattr(runner, "unit_active", lambda unit=None: True)
    gated(env, "already going")
    env.mp.setattr(runner, "unit_active", lambda unit=None: False)   # its unit died
    dispatch.poll(store=env.store)                                      # dispatch's poll reconciles job runs
    dead = env.store.runs()["job:zz-test@x"]
    assert dead["status"] == "failed" and "without finishing" in dead["error"]
    assert jobs.get(env.store, "zz-test")["last_outcome"] == "failed"
    assert run(env)[0] == 0


def test_dispatch_daily_cap_ignores_job_runs(env):
    add_job(env)
    run(env)
    assert dispatch.launches_on(env.store.runs(), dt.date.today()) == 0
    assert jobrun.launches_today(env.store.runs(), "zz-test", dt.date.today()) == 1


# --- the CLI and the status line -----------------------------------------------------------

def test_cli_run_skipped_exits_75(env, tmp_path):
    add_job(env)
    jobs.pause(env.store, "zz-test")
    e = {**os.environ}
    r = subprocess.run([str(PROJECT_ROOT / "bin" / "todo"), "job", "run", "zz-test", "--reason", "t"],
                       capture_output=True, text=True, env=e)
    assert r.returncode == 75 and "skipped" in r.stderr
    r = subprocess.run([str(PROJECT_ROOT / "bin" / "todo"), "job", "run", "nope"], capture_output=True, text=True, env=e)
    assert r.returncode not in (0, 75)   # a registry fault: the shim turns it into registry-error + 75


@pytest.mark.parametrize("text,status,body", [
    ("x\nSTATUS: done", "done", "x"),
    ("x\n**STATUS: needs-alex**", "needs-alex", "x"),
    ("x\nSTATUS: blocked chrome is down.", "blocked", "x\n\nBlocked: chrome is down"),
    ("x\nSTATUS: blocked", "blocked", "x"),
    ("x\nSTATUS: done, mostly", None, "x\nSTATUS: done, mostly"),
])
def test_parse_result(text, status, body):
    assert runner.parse_result(text) == (status, body)


def test_job_activity_api(env):
    from fastapi.testclient import TestClient
    from magictodo.server import create_app
    add_job(env)
    run(env)
    jobs.pause(env.store, "zz-test")
    run(env)   # skipped
    app = create_app(env.tmp / "data", cfg=env.tmp / "cfg", state=env.tmp / "state", web=env.tmp)
    token = (env.tmp / "cfg" / "token").read_text().strip()
    c = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    a = c.get("/api/jobs/zz-test/activity").json()
    assert a["task"] == "job:zz-test" and not a["running"]
    assert [r["status"] for r in a["runs"]] == ["done", "skipped"] and a["runs"][0]["job"] == "zz-test"
    assert [s["kind"] for s in a["steps"]] == ["start", "text", "tool", "result"]
    assert c.get("/api/jobs/nope/activity").status_code == 404
    assert not any(r["key"] == a["runs"][0]["key"] for r in c.get("/api/runs").json()["runs"])   # 1e: job runs are not task runs
