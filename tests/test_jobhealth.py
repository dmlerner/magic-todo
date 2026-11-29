"""The jobs health poller: states, dependencies, push, heartbeat. Temp dirs, stubbed pushes and checks."""

import datetime as dt
import json
import socket

import pytest

from magictodo import jobhealth, jobs
from magictodo.store import Store

UP = {"chrome9333": lambda: (True, "up"), "claude": lambda: (True, "ok"), "gmail": lambda: (True, "ok")}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("MAGICTODO_HC_URL_FILE", str(tmp_path / "no-url"))
    sent = []
    monkeypatch.setattr(jobhealth, "notify", lambda msg, title: sent.append((title, msg)))
    folder = tmp_path / "proj"
    folder.mkdir()
    return Store(tmp_path / "data"), folder, sent, tmp_path / "jobs"


def poll(store, now=None, **kw):
    kw.setdefault("checks", UP)
    return jobhealth.poll(store, units=set(), procs=[], now=now, **kw)


def states(h):
    return {s["name"]: s["state"] for s in h["jobs"]}


def test_heartbeat_and_ok(env):
    store, folder, sent, jd = env
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external")
    h = poll(store)
    assert states(h) == {"zz-a": "ok"} and (jd / "heartbeat").exists() and (jd / "health.json").exists()
    assert sent == []


def test_dry_run_leaves_no_heartbeat(env):
    store, folder, sent, jd = env
    poll(store, push=False, persist=False)
    assert not (jd / "heartbeat").exists()


def test_failed_then_failing_pushes_once(env):
    store, folder, sent, jd = env
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external")
    jobs.report(store, "zz-a", "failed", "boom")
    assert states(poll(store)) == {"zz-a": "failed"} and sent == []   # a single failure: a retry is coming
    jobs.report(store, "zz-a", "failed", "boom")
    jobs.report(store, "zz-a", "blocked", "no chrome")
    assert states(poll(store)) == {"zz-a": "failing"}
    assert [t for t, _ in sent] == ["Job zz-a: failing"]
    poll(store)
    assert len(sent) == 1                                           # no repeats
    jobs.report(store, "zz-a", "done", "fine")
    assert states(poll(store)) == {"zz-a": "ok"}
    jobs.report(store, "zz-a", "failed")
    jobs.report(store, "zz-a", "failed")
    jobs.report(store, "zz-a", "failed")
    poll(store)
    assert len(sent) == 2                                           # healthy in between: pushed again


def test_check_clears_failure(env):
    store, folder, sent, jd = env
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external")
    jobs.report(store, "zz-a", "failed")
    jobs.check(store, "zz-a")
    assert states(poll(store)) == {"zz-a": "ok"}


def test_broken_when_folder_or_prompt_missing(env):
    store, folder, sent, jd = env
    prompt = folder / "p.md"
    prompt.write_text("x")
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", prompt_file=str(prompt))
    jobs.add(store, "zz-b", cwd=str(folder), purpose="x", kind="external")
    assert states(poll(store))["zz-a"] == "ok"
    prompt.unlink()
    h = poll(store)
    assert states(h) == {"zz-a": "broken", "zz-b": "ok"} and sent[-1][0] == "Job zz-a: broken"
    assert "prompt file" in h["jobs"][0]["why"]


def test_broken_folder(env):
    store, folder, sent, jd = env
    sub = folder / "sub"
    sub.mkdir()
    jobs.add(store, "zz-a", cwd=str(sub), purpose="x", kind="external")
    sub.rmdir()
    assert states(poll(store)) == {"zz-a": "broken"}


def test_stale_counts_from_registration(env):
    store, folder, sent, jd = env
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external", expect_every="2d")
    now = dt.datetime.now().astimezone()
    assert states(poll(store, now=now + dt.timedelta(days=1)))["zz-a"] == "ok"
    assert states(poll(store, now=now + dt.timedelta(days=3)))["zz-a"] == "stale"
    assert [t for t, _ in sent] == ["Job zz-a: stale"]
    jobs.check(store, "zz-a")   # stamped now, so 3 days later is stale again but 1 day later is not
    assert states(poll(store, now=now + dt.timedelta(days=1)))["zz-a"] == "ok"


def test_paused_tripped_ended_running(env):
    store, folder, sent, jd = env
    for n in ("zz-p", "zz-t", "zz-e", "zz-r"):
        jobs.add(store, n, cwd=str(folder), purpose="x", kind="external", **({"ends": "2020-01-01"} if n == "zz-e" else {}))
    jobs.pause(store, "zz-p")
    jobs.pause(store, "zz-t", by="tripwire")
    h = jobhealth.poll(store, checks=UP, units={"todo-job-zz-r"}, procs=[])
    assert states(h) == {"zz-e": "ended", "zz-p": "paused", "zz-r": "running", "zz-t": "tripped"}
    assert [t for t, _ in sent] == ["Job zz-t: tripped"]


def test_nothing_scheduled_flag(env):
    store, folder, sent, jd = env
    jobs.add(store, "zz-m", cwd=str(folder), purpose="x")
    jobs.add(store, "zz-n", cwd=str(folder), purpose="x", triggers={"every": "1d"})
    h = {s["name"]: s["nothing_scheduled"] for s in poll(store)["jobs"]}
    assert h == {"zz-m": True, "zz-n": False}


def test_dependency_down_pushes_after_ten_minutes_once(env):
    store, folder, sent, jd = env
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external", uses="chrome9333")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()   # a closed port: the stub for a dead Chrome
    t0 = dt.datetime.now().astimezone()
    checks = {k: v for k, v in UP.items() if k != "chrome9333"}
    h = poll(store, now=t0, chrome_port=port, checks=checks)
    assert not h["deps"]["chrome9333"]["ok"] and sent == []
    poll(store, now=t0 + dt.timedelta(minutes=5), chrome_port=port, checks=checks)
    assert sent == []
    h = poll(store, now=t0 + dt.timedelta(minutes=11), chrome_port=port, checks=checks)
    assert [t for t, _ in sent] == ["Dependency down: chrome9333"]
    poll(store, now=t0 + dt.timedelta(minutes=20), chrome_port=port, checks=checks)
    assert len(sent) == 1
    poll(store, now=t0 + dt.timedelta(minutes=21))   # back up
    poll(store, now=t0 + dt.timedelta(minutes=22), chrome_port=port, checks=checks)
    assert len(sent) == 1                             # down again: the 10 minutes start over


def test_unused_dependency_down_is_shown_not_pushed(env):
    store, folder, sent, jd = env
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external")
    t0 = dt.datetime.now().astimezone()
    checks = {**UP, "chrome9333": lambda: (False, "down")}
    poll(store, now=t0, checks=checks)
    poll(store, now=t0 + dt.timedelta(minutes=30), checks=checks)
    assert sent == []


def test_gmail_checked_every_ten_minutes(env):
    store, folder, sent, jd = env
    calls = []
    checks = {**UP, "gmail": lambda: calls.append(1) or (True, "ok")}
    t0 = dt.datetime.now().astimezone()
    jobhealth.poll(store, now=t0, units=set(), procs=[], checks={**UP, "gmail": checks["gmail"]})
    real = dict(jobhealth.dependencies(store, {}, t0, checks=UP))
    # carried over inside 10 minutes when no stub is given
    out = jobhealth.dependencies(store, {"gmail": {**real["gmail"], "checked": t0.isoformat()}}, t0 + dt.timedelta(minutes=5),
                                 checks={k: UP[k] for k in ("chrome9333", "claude")})
    assert out["gmail"]["checked"] == t0.isoformat()


def test_failed_push_is_retried(env, monkeypatch):
    store, folder, sent, jd = env
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external")
    jobs.pause(store, "zz-a", by="tripwire")
    monkeypatch.setattr(jobhealth, "notify", lambda m, t: "HA down")
    assert poll(store)["errors"]
    monkeypatch.setattr(jobhealth, "notify", lambda m, t: sent.append(t))
    poll(store)
    assert sent == ["Job zz-a: tripped"]


def test_claude_signin_judged_from_last_run(env, tmp_path, monkeypatch):
    store, folder, sent, jd = env
    tok = tmp_path / "tok"
    tok.write_text("sk-ant-oat01-" + "x" * 20)
    monkeypatch.setattr(jobhealth, "OAUTH_TOKEN", tok)
    jobs.add(store, "zz-a", cwd=str(folder), purpose="x", kind="external")
    now = dt.datetime.now().astimezone()
    assert jobhealth.check_claude(store, now)[0]
    jobs.report(store, "zz-a", "failed", "Invalid bearer token 401")
    assert not jobhealth.check_claude(store, now)[0]


def test_ping_after_heartbeat_and_never_fails_poll(env, monkeypatch, tmp_path):
    store, folder, sent, jd = env
    f = tmp_path / "url"
    f.write_text("https://hc-ping.example/abc\n")
    monkeypatch.setenv("MAGICTODO_HC_URL_FILE", str(f))
    seen = []

    def fake(req, timeout):
        seen.append((req.full_url, timeout, (jd / "heartbeat").exists()))
        raise OSError("offline")   # a failing ping is swallowed
    monkeypatch.setattr(jobhealth.urllib.request, "urlopen", fake)
    poll(store)
    assert seen == [("https://hc-ping.example/abc", jobhealth.PING_TIMEOUT_S, True)]
    seen.clear()
    poll(store, push=False, persist=False)   # dry run does not ping
    assert seen == []
    f.unlink()
    assert jobhealth.ping_healthchecks() is None   # no file: off
