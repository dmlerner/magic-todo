"""Phase 4 (MTD-ehf7n6): per-job sandbox settings (magictodo/sandbox.py) and the runner using them.
The real sandbox was proven by hand with claude -p (docs/sandbox.md); these check what we build."""

import json
import os
import shutil
from pathlib import Path

import pytest

from magictodo import jobrun, jobs, sandbox
from magictodo.model import TodoError

from tests.test_jobrun import add_job, env, job_runs, run  # noqa: F401  (fixture)

HOME = str(Path.home())


def job(tmp_path, **kw):
    cwd = tmp_path / "proj"
    cwd.mkdir(exist_ok=True)
    j = {"name": "zz-sbx", "cwd": str(cwd), "tickets": None, "writes": [], "uses": [],
         "prompt_file": str(cwd / "prompt.md"), "extra": {"sandbox": "on"}}
    j.update(kw)
    return j


def test_settings_shape(tmp_path):
    other = tmp_path / "other"
    j = job(tmp_path, writes=[str(other)], tickets=str(tmp_path / "tix"))
    s = sandbox.settings(j, "/tmp/todo-job-x")
    sb = s["sandbox"]
    assert sb["enabled"] and sb["failIfUnavailable"] and sb["allowUnsandboxedCommands"] is False
    fs = sb["filesystem"]
    for d in (j["cwd"], str(other), str(tmp_path / "tix"), "/tmp/todo-job-x"):
        assert d in fs["allowWrite"]
    assert j["prompt_file"] in fs["denyWrite"] and os.path.join(j["cwd"], "CLAUDE.md") in fs["denyWrite"]
    for p in (".ssh", ".config", ".local/share/magic-todo", "homeassistant", ".claude/.credentials.json"):
        assert f"{HOME}/{p}" in fs["denyRead"]
    assert f"{HOME}/.config/sapling" in fs["allowRead"]
    net = sb["network"]
    assert net["allowedDomains"] == ["*"] and not net["allowAllUnixSockets"]
    for h in ("localhost", "192.168.1.40", "desktop.example.ts.net", "100.64.0.10"):
        assert h in net["deniedDomains"]
    perm = s["permissions"]
    assert "Bash" in perm["allow"] and f"Edit(/{j['cwd']}/**)" in perm["allow"]
    assert f"Read(/{HOME}/.ssh/**)" in perm["deny"] and f"Edit(/{j['prompt_file']})" in perm["deny"]
    assert "WebFetch(domain:192.168.1.40)" in perm["deny"]
    assert s["env"] == {"TMPDIR": "/tmp/todo-job-x"}


def test_gmail_token_private_unless_uses_gmail(tmp_path):
    token = str(Path(sandbox.expand(sandbox.GMAIL_TOKEN)).resolve())
    plain = sandbox.settings(job(tmp_path), None)["sandbox"]["filesystem"]
    assert token in plain["denyRead"]
    g = sandbox.settings(job(tmp_path, uses=["gmail"]), None)["sandbox"]["filesystem"]
    assert token not in g["denyRead"]
    guard = sandbox.expand(sandbox.GMAIL_GUARD[0])
    assert guard in g["allowWrite"] and not any(guard.startswith(d + "/") for d in g["denyRead"])
    assert sandbox.expand("~/.config/gmail-skill") in g["allowRead"]


def test_fax_jobs_are_sandboxed_browser_jobs_with_gmail(tmp_path, monkeypatch):
    """MTD-oqe1wc: fax.py goes through webdrive now, so a fax job runs sandboxed: a browser job (socket
    mask, webdrive kept up), with gmail's access (the confirm email) and the fax log writable."""
    monkeypatch.setenv("MAGICTODO_SANDBOX_DIR", str(tmp_path / "sbx"))
    monkeypatch.setattr(sandbox, "start_webdrive", lambda: (True, "up"))
    monkeypatch.setattr(sandbox, "FAX_LOG", str(tmp_path / "state" / "faxes.jsonl"))
    j = job(tmp_path, uses=["fax"])
    assert sandbox.why_not(j) is None and sandbox.uses(j) == {"fax", "gmail"}
    p = sandbox.prepare(j, "job:zz-sbx@1")
    assert p["permission_mode"] == "dontAsk" and p["browser"] and p["note"].startswith("sandboxed (browser")
    fs = json.loads(Path(p["settings"]).read_text())["sandbox"]["filesystem"]
    assert str(tmp_path / "state" / "faxes.jsonl") in fs["allowWrite"]
    assert (tmp_path / "state" / "faxes.jsonl").exists()          # bind-mounted files must exist first
    assert sandbox.expand(sandbox.GMAIL_GUARD[0]) in fs["allowWrite"]
    assert str(Path(sandbox.expand(sandbox.GMAIL_TOKEN)).resolve()) not in fs["denyRead"]
    shutil.rmtree(p["tmp"])


def test_socket_mask():
    uid = os.getuid()
    m = sandbox.socket_mask([f"/run/user/{uid}/bus", "/tmp/go2rtc-abc/go2rtc.sock", "/tmp/insync1000.sock",
                             "/usr/lib/unifi/run/mongodb.sock", sandbox.expand(sandbox.WEBDRIVE_SOCK),
                             "/tmp/go2rtc-abc/other.sock"])
    for d in ("/run", "/var/run", "/var/snap", "/var/spool/postfix", "/tmp/.X11-unix", f"/tmp/tmux-{uid}",
              "/tmp/go2rtc-abc", "/tmp/insync1000.sock", "/usr/lib/unifi/run/mongodb.sock"):
        assert d in m
    assert "/tmp" not in m and len(m) == len(set(m))
    assert not any(sandbox.expand(sandbox.WEBDRIVE_RUNDIR).startswith(x) for x in m)   # webdrive's stays visible


def test_browser_job_gets_sockets_with_the_mask(tmp_path):
    s = sandbox.settings(job(tmp_path, uses=["chrome9333"]), "/tmp/todo-job-x", mask=["/run", "/tmp/x.sock"])
    sb = s["sandbox"]
    assert sb["network"]["allowAllUnixSockets"] is True
    assert {"/run", "/tmp/x.sock"} <= set(sb["filesystem"]["denyRead"])
    assert f"{HOME}/.ssh" in sb["filesystem"]["denyRead"]   # the private list still applies
    assert s["env"] == {"TMPDIR": "/tmp/todo-job-x", "WEBDRIVE_NO_SPAWN": "1"}
    plain = sandbox.settings(job(tmp_path), None)
    assert plain["sandbox"]["network"]["allowAllUnixSockets"] is False and "env" not in plain
    assert "/run" not in plain["sandbox"]["filesystem"]["denyRead"]


def test_browser_job_starts_webdrive_outside(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_SANDBOX_DIR", str(tmp_path / "sbx"))
    monkeypatch.setattr(sandbox, "socket_mask", lambda sockets=None: ["/run"])
    started = []
    monkeypatch.setattr(sandbox, "start_webdrive", lambda: started.append(1) or (True, "up"))
    p = sandbox.prepare(job(tmp_path, uses=["chrome9333"]), "job:zz-sbx@3")
    assert started and p["browser"] and p["permission_mode"] == "dontAsk"
    assert p["note"] == "sandboxed (browser: socket mask, webdrive up)"
    monkeypatch.setattr(sandbox, "start_webdrive", lambda: (False, "no venv"))
    p2 = sandbox.prepare(job(tmp_path, uses=["chrome9333"]), "job:zz-sbx@4")
    assert p2["permission_mode"] == "dontAsk" and "would not start: no venv" in p2["note"]
    for x in (p, p2):
        os.rmdir(x["tmp"])


def test_webdrive_keeper_restarts_a_gone_daemon():
    alive = iter([True, False, True, True, True, True, True, True])
    starts = []
    with sandbox.WebdriveKeeper(0.01, alive=lambda: next(alive, True), start=lambda: starts.append(1)):
        import time
        time.sleep(0.2)
    assert starts == [1]


def test_webdrive_alive_on_a_closed_socket(tmp_path):
    assert sandbox.webdrive_alive(str(tmp_path / "none.sock")) is False


def test_off_by_default(tmp_path):
    p = sandbox.prepare(job(tmp_path, extra={}), "job:zz-sbx@1")
    assert p == {"permission_mode": "bypassPermissions", "args": [], "note": None, "tmp": None, "settings": None,
                 "browser": False}


def test_prepare_writes_private_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_SANDBOX_DIR", str(tmp_path / "sbx"))
    p = sandbox.prepare(job(tmp_path), "job:zz-sbx@2026")
    assert p["permission_mode"] == "dontAsk" and p["note"] == "sandboxed"
    f = Path(p["args"][p["args"].index("--settings") + 1])
    assert f.parent == tmp_path / "sbx" and "--strict-mcp-config" in p["args"]
    assert json.loads(f.read_text())["env"]["TMPDIR"] == p["tmp"] and Path(p["tmp"]).is_dir()
    os.rmdir(p["tmp"])


def test_job_sandbox_flag(env):  # noqa: F811
    add_job(env)
    assert "sandbox" not in jobs.get(env.store, "zz-test")["extra"]
    assert jobs.set_fields(env.store, "zz-test", {}, sandbox="on")["extra"]["sandbox"] == "on"
    assert "sandbox" not in jobs.set_fields(env.store, "zz-test", {}, sandbox="off")["extra"]
    with pytest.raises(TodoError):
        jobs.set_fields(env.store, "zz-test", {}, sandbox="maybe")


def test_sandboxed_run_launches_with_settings(env):  # noqa: F811
    env.mp.setenv("MAGICTODO_SANDBOX_DIR", str(env.tmp / "sbx"))
    built = []
    real = sandbox.settings
    env.mp.setattr(sandbox, "settings", lambda job, tmp=None: built.append(real(job, tmp)) or built[-1])
    add_job(env, sandbox="on")
    rc, out, err = run(env)
    assert rc == 0, err
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--permission-mode") + 1] == "dontAsk" and "--strict-mcp-config" in args
    assert not Path(args[args.index("--settings") + 1]).exists()   # removed after the run
    [settings] = built
    assert str(env.folder) in settings["sandbox"]["filesystem"]["allowWrite"]
    [(_, r)] = job_runs(env)
    assert r["sandbox"] == "sandboxed"
    assert not Path(settings["env"]["TMPDIR"]).exists()   # the run's temp dir is removed after


def test_unsandboxed_run_is_unchanged(env):  # noqa: F811
    add_job(env)
    assert run(env)[0] == 0
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--permission-mode") + 1] == "bypassPermissions" and "--settings" not in args
    [(_, r)] = job_runs(env)
    assert "sandbox" not in r


def test_sandboxed_prompt_says_where_it_may_write():
    """MTD-qzt8at: the replay found jobs writing scratch files to /tmp (read-only in the sandbox)."""
    from magictodo import jobrun
    job = {"name": "zz", "cwd": "/x/proj", "tickets": "/x/proj", "writes": ["/x/out"], "uses": ["gmail"],
           "extra": {"sandbox": "on"}}
    note = jobrun.sandbox_note(job)
    assert "$TMPDIR" in note and "/x/proj, /x/out" in note and "never `/tmp/...`" in note
    assert jobrun.sandbox_note({**job, "extra": {}}) == ""


def test_sandbox_exception_is_recorded_and_shown(tmp_path):
    """MTD-df5b9v: a job that stays unsandboxed by design carries its reason, shown in `todo job show` and
    the app's "may" line; '' clears it."""
    from magictodo import jobcli, jobs_api
    from magictodo.store import Store
    store = Store(tmp_path / "data")
    j = jobs.add(store, "zz-exc", cwd=str(tmp_path), purpose="p", sandbox_exception="  changes magic-todo's state ")
    assert j["extra"]["sandbox_exception"] == "changes magic-todo's state"
    assert "not sandboxed, by design (changes magic-todo's state)" in jobs_api.may_do(j)
    assert "off by design: changes magic-todo's state" in jobcli.detail(j, [])
    j = jobs.set_fields(store, "zz-exc", {}, sandbox_exception="")
    assert "sandbox_exception" not in j["extra"] and "not sandboxed;" in jobs_api.may_do(j)
    j = jobs.set_fields(store, "zz-exc", {}, sandbox_exception="admin")
    assert sandbox.mode(j) == "off" and sandbox.prepare(j, "job:zz-exc@1")["note"] is None
