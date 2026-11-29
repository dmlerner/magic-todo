"""bin/todo-job (cron shim) and ~/bin/todo-jobs-alive. Bare cron environment, temp files only."""

import json
import os
import subprocess
import time

from magictodo.store import PROJECT_ROOT

SHIM = str(PROJECT_ROOT / "bin" / "todo-job")
ALIVE = str(PROJECT_ROOT / "bin" / "todo-jobs-alive")   # ~/bin/todo-jobs-alive links to the main copy


def env(tmp_path, **extra):
    """cron's bare environment, with the database unreadable (a directory where the file should be)."""
    data = tmp_path / "data"
    (data / "todo.db").mkdir(parents=True, exist_ok=True)
    return {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "MAGICTODO_DATA": str(data),
            "MAGICTODO_STATE": str(tmp_path / "state"), "MAGICTODO_JOBS_DIR": str(tmp_path / "jobs"),
            "MAGICTODO_JOBS_PAUSED": str(tmp_path / "jobs.paused"), "MAGICTODO_JOB_RETRY_SLEEP": "0 0", **extra}


def sh(tmp_path, *args, **extra):
    return subprocess.run([SHIM, *args], capture_output=True, text=True, env=env(tmp_path, **extra))


def log_lines(tmp_path):
    return [line.split("\t") for line in (tmp_path / "jobs" / "registry-error.log").read_text().splitlines()]


def test_wrap_true_with_broken_database(tmp_path):
    assert sh(tmp_path, "wrap", "x", "--", "true").returncode == 0


def test_wrap_false_keeps_exit_code_and_touches_registry_error(tmp_path):
    r = sh(tmp_path, "wrap", "x", "--", "false")
    assert r.returncode == 1
    assert (tmp_path / "jobs" / "registry-error").exists()


def test_wrap_exports_job_and_passes_args(tmp_path):
    r = sh(tmp_path, "wrap", "x", "--", "sh", "-c", 'echo "$MAGICTODO_JOB $1"; exit 3', "sh", "a b")
    assert r.returncode == 3 and r.stdout == "x a b\n"


def test_paused_wrap_and_run_exit_75_without_running(tmp_path):
    (tmp_path / "jobs.paused").write_text("")
    mark = tmp_path / "ran"
    assert sh(tmp_path, "wrap", "x", "--", "touch", str(mark)).returncode == 75
    assert not mark.exists()
    assert sh(tmp_path, "run", "x").returncode == 75
    assert sh(tmp_path, "paused").returncode == 0


def test_run_with_broken_database_exits_75_and_marks_registry_error(tmp_path):
    r = sh(tmp_path, "run", "x", "--reason", "test")
    assert r.returncode == 75 and "todo job run exited" in r.stderr
    assert (tmp_path / "jobs" / "registry-error").exists()
    assert sh(tmp_path, "paused").returncode == 1


def test_report_and_check_never_fail_the_caller(tmp_path):
    assert sh(tmp_path, "report", "x", "--outcome", "done").returncode == 0
    assert sh(tmp_path, "check", "x").returncode == 0
    assert sh(tmp_path, "trip", "x", "--reason", "r").returncode == 0
    assert (tmp_path / "jobs" / "registry-error").exists()


def test_failed_report_is_logged_with_job_exit_code_and_stderr(tmp_path):
    sh(tmp_path, "report", "dash", "--outcome", "done")
    (row,) = log_lines(tmp_path)
    assert row[2:5] == ["dash", "report", "1"]
    assert abs(float(row[0]) - time.time()) < 60
    assert "after 3 tries" in row[5] and "unable to open database file" in row[5]


def test_report_is_retried_and_a_late_success_logs_nothing(tmp_path):
    """A fake todo that fails twice (sqlite busy, say) and then works: no error, and the job is marked ok."""
    root = tmp_path / "root"
    (root / "bin").mkdir(parents=True)
    count = tmp_path / "count"
    fake = root / "bin" / "todo"
    fake.write_text(f"""#!/bin/sh
echo x >> {count}
[ $(wc -l < {count}) -ge 3 ] && exit 0
echo "database is locked" >&2; exit 1
""")
    fake.chmod(0o755)
    shim = root / "bin" / "todo-job"
    shim.write_text(open(SHIM).read())   # a copy: the shim runs the bin/todo beside it
    shim.chmod(0o755)
    (tmp_path / "jobs").mkdir()
    (tmp_path / "jobs" / "registry-error.log").write_text("")   # an older failure is on record
    r = subprocess.run([str(shim), "report", "dash", "--outcome", "done"], capture_output=True, text=True,
                       env=env(tmp_path))
    assert r.returncode == 0
    assert count.read_text().count("x") == 3
    assert (tmp_path / "jobs" / "registry-error.log").read_text() == ""
    assert not (tmp_path / "jobs" / "registry-error").exists()
    assert (tmp_path / "jobs" / "ok" / "dash").exists()


def test_usage_errors_are_not_retried(tmp_path):
    sh(tmp_path, "report", "dash", "--no-such-flag")
    (row,) = log_lines(tmp_path)
    assert row[4] == "2" and "after 1 tries" in row[5]


def test_run_failure_points_at_the_units_journal(tmp_path):
    sh(tmp_path, "run", "dash", INVOCATION_ID="abc123")
    (row,) = log_lines(tmp_path)
    assert row[2:4] == ["dash", "run"] and "_SYSTEMD_INVOCATION_ID=abc123" in row[5]


def alive(tmp_path, *args):
    return subprocess.run([ALIVE, "--no-mail", "--no-push", "--state", str(tmp_path / "st.json"),
                           "--heartbeat", str(tmp_path / "hb"), "--error", str(tmp_path / "err"), *args],
                          capture_output=True, text=True)


def log_failure(tmp_path, job, ago_s, sub="report", rc=1, detail="sqlite3.OperationalError: database is locked"):
    t = time.time() - ago_s
    with open(tmp_path / "registry-error.log", "a") as f:
        f.write(f"{t:.0f}\t2026-11-18T15:32:14-08:00\t{job}\t{sub}\t{rc}\tafter 3 tries: {detail}\n")
    (tmp_path / "err").write_text("")


def mark_ok(tmp_path, job, ago_s):
    (tmp_path / "ok").mkdir(exist_ok=True)
    p = tmp_path / "ok" / job
    p.write_text("")
    t = time.time() - ago_s
    os.utime(p, (t, t))


def test_alive_quiet_when_fresh_and_alerts_once_a_day(tmp_path):
    (tmp_path / "hb").write_text("")
    assert alive(tmp_path).stdout == ""
    old = time.time() - 3600
    os.utime(tmp_path / "hb", (old, old))
    assert "heartbeat is 60 min old" in alive(tmp_path).stdout
    # nothing was sent (both channels off), so no state is kept and it keeps telling
    assert "heartbeat" in alive(tmp_path).stdout


def test_alive_error_file_and_missing_heartbeat(tmp_path):
    (tmp_path / "hb").write_text("")
    (tmp_path / "err").write_text("")
    assert "registry-error" in alive(tmp_path).stdout
    (tmp_path / "hb").unlink()
    assert "No poller heartbeat" in alive(tmp_path).stdout


def test_alive_unhealed_failure_alerts_with_details_and_what_it_stops(tmp_path):
    (tmp_path / "hb").write_text("")
    log_failure(tmp_path, "dash", 180)
    out = alive(tmp_path).stdout
    assert "Not healed" in out and "todo-job report dash failed 3 min ago (exit 1)" in out
    assert "database is locked" in out


def test_alive_one_off_failure_heals_when_the_job_next_reports(tmp_path):
    (tmp_path / "hb").write_text("")
    log_failure(tmp_path, "dash", 1800)
    mark_ok(tmp_path, "dash", 60)
    assert alive(tmp_path).stdout == ""
    assert not (tmp_path / "err").exists()     # the flag clears itself


def test_alive_older_success_does_not_heal(tmp_path):
    (tmp_path / "hb").write_text("")
    log_failure(tmp_path, "dash", 600)
    mark_ok(tmp_path, "dash", 1200)
    assert "Not healed" in alive(tmp_path).stdout


def test_alive_repeated_failures_alert_even_when_healed(tmp_path):
    (tmp_path / "hb").write_text("")
    for ago_s in (7200, 3600, 1800):
        log_failure(tmp_path, "dash", ago_s)
    mark_ok(tmp_path, "dash", 60)
    assert "failed 3 times in 24 h" in alive(tmp_path).stdout


def test_alive_ignores_failures_older_than_a_day_and_trims_old_lines(tmp_path):
    (tmp_path / "hb").write_text("")
    log_failure(tmp_path, "dash", 2 * 86400)
    log_failure(tmp_path, "dash", 40 * 86400)
    os.utime(tmp_path / "err", (time.time() - 2 * 86400,) * 2)
    assert alive(tmp_path).stdout == ""
    assert len((tmp_path / "registry-error.log").read_text().splitlines()) == 1


def test_alive_unit_failure_names_the_job_and_its_journal(tmp_path):
    (tmp_path / "hb").write_text("")
    (tmp_path / "unit-failed.log").write_text(
        time.strftime("%Y-%m-%dT%H:%M:%S-08:00", time.localtime(time.time() - 300)) + " todo-jobtimer-dash.service failed\n")
    out = alive(tmp_path).stdout
    assert "unit todo-jobtimer-dash.service dash failed" in out and "journalctl --user -u todo-jobtimer-dash" in out
    mark_ok(tmp_path, "dash", 0)
    assert alive(tmp_path).stdout == ""


def load_alive():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("todo_jobs_alive", ALIVE)
    spec = importlib.util.spec_from_loader("todo_jobs_alive", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_alive_alerts_each_problem_once_a_day(tmp_path, monkeypatch):
    """Sent once; the same problem stays quiet that day; a new problem the same day still alerts."""
    mod = load_alive()
    sent = []
    monkeypatch.setattr(mod, "mail", lambda subject, body: sent.append(body))
    monkeypatch.setattr(mod, "push", lambda subject, body: None)
    argv = ["todo-jobs-alive", "--state", str(tmp_path / "st.json"), "--heartbeat", str(tmp_path / "hb"),
            "--error", str(tmp_path / "err")]
    monkeypatch.setattr("sys.argv", argv)
    (tmp_path / "hb").write_text("")
    log_failure(tmp_path, "dash", 180)
    mod.main()
    mod.main()
    assert len(sent) == 1
    body = sent[0]
    assert "todo-job report dash failed" in body and "database is locked" in body
    assert "Nothing is blocked" in body and "Claude jobs do not" not in body
    assert f"{tmp_path}/registry-error.log" in body and "*.log" not in body
    log_failure(tmp_path, "other", 60)
    mod.main()
    assert len(sent) == 2 and "other" in sent[1]


def test_alive_reads_state_from_before_fj7m(tmp_path, monkeypatch):
    mod = load_alive()
    sent = []
    monkeypatch.setattr(mod, "mail", lambda subject, body: sent.append(body))
    monkeypatch.setattr(mod, "push", lambda subject, body: None)
    (tmp_path / "st.json").write_text(json.dumps({"last_alert": time.strftime("%Y-%m-%d")}))
    monkeypatch.setattr("sys.argv", ["todo-jobs-alive", "--state", str(tmp_path / "st.json"),
                                     "--heartbeat", str(tmp_path / "hb"), "--error", str(tmp_path / "err")])
    (tmp_path / "err").write_text("")
    (tmp_path / "hb").write_text("")
    mod.main()
    assert sent == []
