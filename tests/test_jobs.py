"""The jobs registry and `todo job ...`: table, CLI commands, runs, export, busy. Temp data dirs only."""

import json
import os
import sqlite3
import subprocess
import sys

import pytest

from magictodo import jobs
from magictodo.model import TodoError
from magictodo.store import PROJECT_ROOT, Store


def cli(tmp_path, *args, check=True):
    env = {**os.environ, "MAGICTODO_DATA": str(tmp_path / "data"), "MAGICTODO_STATE": str(tmp_path / "state"),
           "MAGICTODO_JOBS_PAUSED": str(tmp_path / "jobs.paused")}
    r = subprocess.run([str(PROJECT_ROOT / "bin" / "todo"), *args], capture_output=True, text=True, env=env)
    if check:
        assert r.returncode == 0, r.stderr
    return r


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return d


def test_migration_adds_tables_and_columns(tmp_path):
    s = Store(tmp_path / "data")
    s.read()
    db = sqlite3.connect(s.db_path)
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"jobs", "job_due", "job_seen"} <= tables
    assert "job" in [r[1] for r in db.execute("PRAGMA table_info(runs)")]
    assert "job" in [r[1] for r in db.execute("PRAGMA table_info(steps)")]


def test_add_show_list_set(tmp_path, folder):
    out = cli(tmp_path, "--json", "job", "add", "zz-test", "--cwd", str(folder), "--purpose", "test job",
              "--uses", "chrome9333, gmail", "--mail", "from:x", "--every", "1d", "--expect-every", "2d",
              "--ends", "2027-01-01", "--site", "bank.example", "--max-per-day", "3").stdout
    j = json.loads(out)
    assert j["uses"] == ["chrome9333", "gmail"] and j["triggers"] == {"mail": "from:x", "every": "1d"}
    assert j["kind"] == "managed" and j["max_runtime"] == "2h" and j["max_per_day"] == 3
    assert j["tickets"] is None and j["cwd"] == str(folder)
    assert "zz-test" in cli(tmp_path, "job", "list").stdout
    shown = cli(tmp_path, "job", "show", "zz-test").stdout
    assert "chrome9333, gmail" in shown and "trigger mail" in shown
    cli(tmp_path, "job", "set", "zz-test", "--external", "--every", "", "--model", "haiku", "--uses", "gmail")
    j = json.loads(cli(tmp_path, "--json", "job", "show", "zz-test").stdout)
    assert j["kind"] == "external" and j["triggers"] == {"mail": "from:x"}
    assert j["model"] == "haiku" and j["uses"] == ["gmail"]


def test_add_validates(tmp_path, folder):
    for bad in (["BAD NAME", "--cwd", str(folder), "--purpose", "x"],
                ["ok", "--cwd", str(tmp_path / "nope"), "--purpose", "x"],
                ["ok", "--cwd", str(folder)],
                ["ok", "--cwd", str(folder), "--purpose", "x", "--every", "soon"],
                ["ok", "--cwd", str(folder), "--purpose", "x", "--prompt-file", str(folder / "missing.md")]):
        assert cli(tmp_path, "job", "add", *bad, check=False).returncode == 1
    cli(tmp_path, "job", "add", "dup", "--cwd", str(folder), "--purpose", "x")
    r = cli(tmp_path, "job", "add", "dup", "--cwd", str(folder), "--purpose", "x", check=False)
    assert r.returncode == 1 and "already exists" in r.stderr
    r = cli(tmp_path, "job", "show", "ghost", check=False)
    assert r.returncode == 1 and "no job named" in r.stderr


def test_report_and_check(tmp_path, folder):
    cli(tmp_path, "job", "add", "zz-test", "--cwd", str(folder), "--purpose", "p", "--external")
    cli(tmp_path, "job", "report", "zz-test", "--outcome", "failed", "--summary", "scraper down")
    j = json.loads(cli(tmp_path, "--json", "job", "show", "zz-test").stdout)
    assert j["last_outcome"] == "failed" and j["last_good"] is None and j["last_summary"] == "scraper down"
    cli(tmp_path, "job", "report", "zz-test", "--outcome", "nothing", "--summary", "no change")
    j = json.loads(cli(tmp_path, "--json", "job", "show", "zz-test").stdout)
    assert j["last_good"] and [r["status"] for r in j["runs"]] == ["nothing", "failed"]
    cli(tmp_path, "job", "check", "zz-test")
    j = json.loads(cli(tmp_path, "--json", "job", "show", "zz-test").stdout)
    assert j["last_check"] and j["last_outcome"] == "nothing"   # a check does not replace the last run
    assert cli(tmp_path, "job", "report", "zz-test", "--outcome", "bogus", check=False).returncode == 2
    assert cli(tmp_path, "job", "check", "ghost", check=False).returncode == 1


def test_reports_do_not_disturb_dispatch(tmp_path, folder):
    """A report is a runs row, which dispatch also reads: it must not count as a dispatch launch."""
    from magictodo import dispatch
    s = Store(tmp_path / "data")
    jobs.add(s, "zz-test", cwd=str(folder), purpose="p", kind="external")
    jobs.report(s, "zz-test", "done", "ok")
    jobs.report(s, "zz-test", "done", "again")
    import datetime as dt
    assert len(s.runs()) == 2
    assert dispatch.launches_on(s.runs(), dt.date.today()) == 0


def test_pause_resume_retire(tmp_path, folder):
    for n in ("a", "b"):
        cli(tmp_path, "job", "add", n, "--cwd", str(folder), "--purpose", "p")
    cli(tmp_path, "job", "pause", "a")
    assert "paused" in cli(tmp_path, "job", "list").stdout.splitlines()[0]
    assert "Pause all is on" in cli(tmp_path, "job", "pause", "--all").stdout   # the flag file, not each job
    assert (tmp_path / "jobs.paused").exists()
    assert cli(tmp_path, "job", "pause", check=False).returncode == 1
    cli(tmp_path, "job", "resume", "--all")
    assert not (tmp_path / "jobs.paused").exists()
    lines = cli(tmp_path, "job", "list").stdout.splitlines()
    assert "paused" in lines[0] and "active" in lines[1]   # a's own pause survives Resume all
    cli(tmp_path, "job", "resume", "a")
    cli(tmp_path, "job", "retire", "b")
    assert "b " not in cli(tmp_path, "job", "list").stdout.replace("\n", " ")[:3] + " "
    assert [j["name"] for j in json.loads(cli(tmp_path, "--json", "job", "list").stdout)["jobs"]] == ["a"]
    assert [j["name"] for j in (lambda d: d["jobs"] + d["retired"])(json.loads(cli(tmp_path, "--json", "job", "list", "--all").stdout))] == ["a", "b"]
    cli(tmp_path, "job", "resume", "b")   # resume brings a retired job back
    assert len(json.loads(cli(tmp_path, "--json", "job", "list").stdout)["jobs"]) == 2


def test_trip_pauses_and_shows_tripped(tmp_path, folder):
    cli(tmp_path, "job", "add", "zz-test", "--cwd", str(folder), "--purpose", "p")
    cli(tmp_path, "job", "trip", "zz-test", "--reason", "4th mail to x@y.com")
    assert "tripped" in cli(tmp_path, "job", "list").stdout
    j = json.loads(cli(tmp_path, "--json", "job", "show", "zz-test").stdout)
    assert j["paused"]["by"] == "tripwire" and "4th mail" in j["paused"]["reason"]
    cli(tmp_path, "job", "resume", "zz-test")
    assert "active" in cli(tmp_path, "job", "list").stdout


def test_exported_with_the_rest(tmp_path, folder):
    cli(tmp_path, "job", "add", "zz-test", "--cwd", str(folder), "--purpose", "p")
    data = tmp_path / "data"
    exported = json.loads((data / "jobs.json").read_text())
    assert [j["name"] for j in exported["jobs"]] == ["zz-test"]
    Store(data).export(backup=True)   # the hourly copy (todo-backup.timer); a change alone doesn't remake it
    backup = sqlite3.connect(data / "todo-backup.db")
    assert backup.execute("SELECT name FROM jobs").fetchall() == [("zz-test",)]
    cli(tmp_path, "job", "retire", "zz-test")
    assert json.loads((data / "jobs.json").read_text())["jobs"][0]["retired"]


def test_busy_by_unit_and_by_process(tmp_path, folder):
    s = Store(tmp_path / "data")
    jobs.add(s, "zz-test", cwd=str(folder), purpose="p")
    assert jobs.busy(s, "zz-test", units=set(), procs=[]) == []
    assert jobs.busy(s, "zz-test", units={"todo-job-zz-test"}, procs=[])
    assert jobs.busy(s, "zz-test", units={"todo-jobtimer-zz-test"}, procs=[])
    assert jobs.busy(s, "zz-test", units={"todo-jobtimer-zz-test--retry"}, procs=[])
    assert jobs.busy(s, "zz-test", units={"todo-jobtimer-other", "todo-jobtimer-zz-testx"}, procs=[]) == []
    assert jobs.busy(s, "zz-test", units={"todo-job-other", "mailwatch-zz-test"}, procs=[]) == []   # mailwatch is retired
    deep = str(folder / "a" / "b")
    assert jobs.busy(s, "zz-test", units=set(), procs=[{"pid": 1, "cwd": deep, "job": None}])
    assert jobs.busy(s, "zz-test", units=set(), procs=[{"pid": 1, "cwd": "/elsewhere", "job": "zz-test"}])
    assert jobs.busy(s, "zz-test", units=set(), procs=[{"pid": 1, "cwd": str(folder) + "x", "job": None}]) == []
    with pytest.raises(TodoError):
        jobs.busy(s, "ghost", units=set(), procs=[])


def test_busy_ignores_its_own_unit(tmp_path, folder):
    """kp5h: a scheduled run executes inside todo-jobtimer-NAME.service; its own gate must not see
    that unit as another run (every scheduled run used to skip as 'already running')."""
    s = Store(tmp_path / "data")
    jobs.add(s, "zz-test", cwd=str(folder), purpose="p")
    assert jobs.busy(s, "zz-test", units={"todo-jobtimer-zz-test"}, procs=[], me="todo-jobtimer-zz-test") == []
    assert jobs.busy(s, "zz-test", units={"todo-jobtimer-zz-test--am"}, procs=[], me="todo-jobtimer-zz-test--am") == []
    assert jobs.busy(s, "zz-test", units={"todo-jobtimer-zz-test", "todo-job-zz-test"}, procs=[],
                     me="todo-jobtimer-zz-test") == ["unit todo-job-zz-test is active"]
    cg = tmp_path / "cgroup"
    cg.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/todo-jobtimer-zz-test.service\n")
    assert jobs.own_unit(cg) == "todo-jobtimer-zz-test"
    cg.write_text("0::/user.slice/user-1000.slice/session-3.scope\n")
    assert jobs.own_unit(cg) == "session-3"
    assert jobs.own_unit(tmp_path / "missing") is None


def test_claude_processes_sees_a_real_process(tmp_path, folder):
    """A fake `claude -p` (a script named claude) running in the job's folder makes `busy` true."""
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\nsleep 30\n")
    fake.chmod(0o755)
    p = subprocess.Popen([str(fake), "-p", "hi"], cwd=folder, env={**os.environ, "MAGICTODO_JOB": "zz-test"})
    try:
        import time
        time.sleep(0.3)
        found = [c for c in jobs.claude_processes() if c["pid"] == p.pid]
        assert found and found[0]["cwd"] == str(folder.resolve()) and found[0]["job"] == "zz-test"
        s = Store(tmp_path / "data")
        jobs.add(s, "zz-test", cwd=str(folder), purpose="p")
        assert jobs.busy(s, "zz-test", units=set())
        r = cli(tmp_path, "job", "busy", "zz-test", check=False)
        assert r.returncode == 0 and "claude -p" in r.stdout
    finally:
        p.kill()
        p.wait()
    r = cli(tmp_path, "job", "busy", "zz-test", check=False)
    assert r.returncode == 1
    assert cli(tmp_path, "job", "busy", "ghost", check=False).returncode == 2


def test_unit_names_leave_out_timers():
    # A generated todo-job-NAME.timer waiting for its next run is not a running job (MTD-tezxy6):
    # counting it made managed jobs with a schedule look busy forever, and Pause all stopped it.
    out = ("todo-job-insurance.timer  loaded active waiting magic to-do job insurance: schedule\n"
           "todo-job-zz.service       loaded active running zz session\n"
           "todo-jobtimer-permit-watch.service loaded activating start permit\n"
           "todo-jobfire-x.service    loaded active running fire\n"
           "\n")
    assert jobs.unit_names(out) == {"todo-job-zz", "todo-jobtimer-permit-watch", "todo-jobfire-x"}
