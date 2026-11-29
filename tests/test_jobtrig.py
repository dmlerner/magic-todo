"""Managed job triggers (magictodo/jobtrig.py) and generated schedule timers (jobtimer.py), MTD-yd4wua.
Gmail is a stub (`search_mail`), firing runs the runner in-process with the fake claude from
test_jobrun, and units go to a temp dir with a no-op systemctl (conftest)."""

import datetime as dt
import json
import subprocess

import pytest

from magictodo import jobcli, jobrun, jobs, jobtimer, jobtrig
from magictodo.model import TodoError
from magictodo.store import Store

from test_jobrun import add_job as _add_job, closed_port, deps, env, job_runs  # noqa: F401  (env is a fixture)


def add_job(e, name="zz-test", mail=None, every=None, triggers=None, **kw):
    trig = {**(triggers or {}), **({"mail": mail} if mail else {}), **({"every": every} if every else {})}
    return _add_job(e, name, triggers=trig, **kw)


def msg(i, internal, subject="Hello"):
    return {"id": i, "thread": "t" + i, "from": "Zed <zed@example.com>", "subject": subject,
            "date": "Tue, 10 Nov 2026 10:00:00 -0800", "internal": internal}


@pytest.fixture
def mail(env, monkeypatch):
    """A mailbox stub: tests put messages in `box`; queries see those not skipped."""
    box, queries = [], []

    def search(query, skip):
        queries.append(query)
        if box == ["DOWN"]:
            raise TodoError("Gmail query failed: offline")
        start = int(query.rsplit("after:", 1)[1])
        return [m for m in box if m["id"] not in skip and m["internal"] >= start]
    monkeypatch.setattr(jobtrig, "search_mail", search)
    fired = []

    def launch(store, job, reason):   # the fire unit's body, in-process
        fired.append(reason)
        jobrun.run_job(store, job["name"], reason, out=open("/dev/null", "w"), err=open("/dev/null", "w"))
    monkeypatch.setattr(jobtrig, "launch", launch)
    env.box, env.queries, env.fired = box, queries, fired
    return env


def now_plus(minutes=0):
    return dt.datetime.now().astimezone() + dt.timedelta(minutes=minutes)


def poll(e, minutes=0):
    return jobtrig.poll(e.store, now_plus(minutes), units=set())["zz-test"]


def epoch(minutes=0):
    return int(now_plus(minutes).timestamp())


# --- mail --------------------------------------------------------------------------------------

def test_mail_fires_once_and_is_seen_after_done(mail):
    add_job(mail, mail="from:zed@example.com")
    mail.box.append(msg("m1", epoch(1), "Invoice question"))
    assert poll(mail)["action"] == "fire"
    assert mail.fired == ["mail: 1 new message(s): Invoice question"]
    (key, r), = job_runs(mail)
    assert r["status"] == "done" and [m["id"] for m in r["input"]["mail"]] == ["m1"] and r["acked"]
    assert [s["key"] for s in jobs.seen(mail.store, "zz-test")] == ["m1"]
    prompt = (mail.tmp / "fake.args").read_text().split("\0")
    assert "id m1 (thread tm1)" in prompt[prompt.index("-p") + 1]
    assert poll(mail) == {"action": "none", "why": "nothing new"}
    assert len(mail.fired) == 1
    assert mail.queries[0].startswith("(from:zed@example.com) after:")


def test_baseline_old_mail_never_replayed(mail):
    add_job(mail, mail="from:zed@example.com")
    mail.box.append(msg("old", epoch(-30)))      # inside the skew hour, before the baseline
    assert poll(mail)["action"] == "none" and not mail.fired
    assert [s["key"] for s in jobs.seen(mail.store, "zz-test", "mail-before")] == ["old"]
    assert jobs.seen(mail.store, "zz-test", "mail") == []


def test_messages_placeholder_and_needs_alex_acknowledges(mail):
    mail.prompt.write_text("New mail:\n{messages}\nHandle it.\n")
    add_job(mail, mail="from:zed@example.com")
    mail.mp.setenv("FAKE_MODE", "needs")
    mail.box.append(msg("m1", epoch(1)))
    (mail.folder / ".pebble").mkdir()
    poll(mail)
    prompt = (mail.tmp / "fake.args").read_text().split("\0")
    assert "New mail:\n- id m1 (thread tm1)" in prompt[prompt.index("-p") + 1]
    assert job_runs(mail)[-1][1]["status"] == "needs-alex"
    assert [s["key"] for s in jobs.seen(mail.store, "zz-test")] == ["m1"]


def test_blocked_dependency_keeps_mail_unseen_then_fires_when_back(mail):
    flag = mail.tmp / "dep-up"
    deps(mail, zzstub={"check": ["test", "-e", str(flag)], "wait_s": 0})
    add_job(mail, mail="from:zed@example.com", uses="zzstub")
    mail.box.append(msg("m1", epoch(1)))
    assert poll(mail)["action"] == "fire"
    r = job_runs(mail)[-1][1]
    assert r["status"] == "blocked" and r["attempts"] == 0
    assert jobs.seen(mail.store, "zz-test") == []
    d = poll(mail, 2)
    assert d["action"] == "wait" and "still blocked" in d["why"] and len(mail.fired) == 1   # rechecked, not refired
    flag.touch()
    d = poll(mail, 4)
    assert d["action"] == "fire" and d["why"].startswith("fired: retry:")
    assert job_runs(mail)[-1][1]["status"] == "done"
    assert [s["key"] for s in jobs.seen(mail.store, "zz-test")] == ["m1"]


def test_blocked_over_an_hour_flags_failing(mail):
    deps(mail, zzdead={"port": closed_port(), "wait_s": 0})
    add_job(mail, mail="from:zed@example.com", uses="zzdead")
    mail.box.append(msg("m1", epoch(1)))
    poll(mail)
    assert "flag" not in jobtrig.decide(mail.store, jobs.get(mail.store, "zz-test"), now_plus(30), runs=mail.store.runs(),
                                        cfg={"max_parallel": 3}, units=set())
    poll(mail, 61)
    assert jobs.get(mail.store, "zz-test")["extra"]["failing"]["why"].startswith("blocked over an hour")


def test_failed_runs_back_off_then_failing(mail):
    add_job(mail, mail="from:zed@example.com", max_per_day=20)
    mail.mp.setenv("FAKE_MODE", "crash")
    mail.box.append(msg("m1", epoch(1)))
    poll(mail)
    assert job_runs(mail)[-1][1]["status"] == "failed"
    for n, delay in ((1, 15), (2, 60), (3, 240)):   # each counted from the last run's end (now: runs are instant)
        d = poll(mail, delay - 1)
        assert d["action"] == "wait" and d["why"].startswith(f"retry {n} of 3"), d
        d = poll(mail, delay + 1)
        assert d["action"] == "fire" and f"retry {n} of 3" in d["why"], d
        assert d["why"].endswith("first run was for: mail: 1 new message(s): Hello"), d
    assert len(mail.fired) == 4 and jobs.seen(mail.store, "zz-test") == []
    d = poll(mail, 600)
    assert d["action"] == "none" and "out of retries" in d["why"]
    assert jobs.get(mail.store, "zz-test")["extra"]["failing"]
    mail.mp.setenv("FAKE_MODE", "done")   # Retry (or 3b's daily retry) runs it: then it is seen
    jobrun.run_job(mail.store, "zz-test", "Retry", out=open("/dev/null", "w"), err=open("/dev/null", "w"))
    assert [s["key"] for s in jobs.seen(mail.store, "zz-test")] == ["m1"]
    assert "failing" not in jobs.get(mail.store, "zz-test")["extra"]


def test_no_status_run_is_never_rerun(mail):
    add_job(mail, mail="from:zed@example.com")
    mail.box.append(msg("m1", epoch(1)))
    with jobrun.state_lock(mail.store) as box:
        box["state"]["runs"]["job:zz-test@x"] = {"task": "job:zz-test", "job": "zz-test", "title": "zz-test",
                                                 "status": "failed", "no_status": True, "attempts": 1, "starts": ["x"],
                                                 "at": jobs.now_stamp(), "finished": jobs.now_stamp(), "cwd": str(mail.folder)}
    d = poll(mail, 500)
    assert d["action"] == "none" and "STATUS" in d["why"] and not mail.fired


def test_running_or_paused_does_not_fire_and_mid_run_mail_waits(mail):
    add_job(mail, mail="from:zed@example.com")
    mail.box.append(msg("m1", epoch(1)))
    d = jobtrig.poll(mail.store, now_plus(), units={"todo-job-zz-test"})["zz-test"]
    assert d["action"] == "none" and d["why"].startswith("running")
    jobs.pause(mail.store, "zz-test")
    assert poll(mail)["why"].startswith("paused")
    jobs.resume(mail.store, "zz-test")
    # only the run's own input is acknowledged: m2 arrived after it started
    real = jobtrig.unseen_mail
    mail.mp.setattr(jobtrig, "unseen_mail", lambda store, job, **kw: [m for m in real(store, job, **kw) if m["id"] == "m1"])
    mail.box.append(msg("m2", epoch(2)))
    poll(mail)
    mail.mp.setattr(jobtrig, "unseen_mail", real)
    assert [s["key"] for s in jobs.seen(mail.store, "zz-test")] == ["m1"]
    assert poll(mail, 1)["action"] == "fire"
    assert {s["key"] for s in jobs.seen(mail.store, "zz-test")} == {"m1", "m2"}


def test_stopped_run_mail_waits_for_retry_new_mail_fires(mail):
    add_job(mail, mail="from:zed@example.com")
    mail.box.append(msg("m1", epoch(1)))
    with jobrun.state_lock(mail.store) as box:
        box["state"]["runs"]["job:zz-test@x"] = {"task": "job:zz-test", "job": "zz-test", "title": "zz-test",
                                                 "status": "stopped", "attempts": 1, "starts": ["x"], "at": jobs.now_stamp(),
                                                 "finished": jobs.now_stamp(), "cwd": str(mail.folder),
                                                 "input": {"mail": [msg("m1", epoch(1))]}}
    assert poll(mail)["action"] == "none"
    mail.box.append(msg("m2", epoch(2)))
    assert poll(mail)["action"] == "fire"


def test_gmail_down_waits_and_external_jobs_are_left_alone(mail):
    add_job(mail, mail="from:zed@example.com")
    mail.box.append("DOWN")
    d = poll(mail)
    assert d["action"] == "wait" and "offline" in d["why"]
    jobs.add(mail.store, "zz-ext", cwd=str(mail.folder), purpose="ZZ test external", kind="external")
    assert jobtrig.poll(mail.store, units=set())["zz-test"]["action"] == "wait"
    assert "zz-ext" not in jobtrig.poll(mail.store, units=set())


def test_clean_mail_pass_checks_in_but_not_while_down_or_failed(mail):
    add_job(mail, mail="from:zed@example.com")
    assert poll(mail) == {"action": "none", "why": "nothing new"}
    first = jobs.get(mail.store, "zz-test")["last_check"]
    assert first and jobs.get(mail.store, "zz-test")["last_good"] == first
    mail.box.append("DOWN")
    with mail.store.write() as conn:
        conn.execute("UPDATE jobs SET last_check = NULL WHERE name = 'zz-test'")
    assert poll(mail)["action"] == "wait"
    assert jobs.get(mail.store, "zz-test")["last_check"] is None
    mail.box.clear()
    mail.mp.setenv("FAKE_MODE", "crash")
    mail.box.append(msg("m1", epoch(1)))
    poll(mail)
    assert job_runs(mail)[-1][1]["status"] == "failed"
    assert poll(mail)["action"] == "wait"          # retry pending: no check-in to hide the failure
    assert jobs.get(mail.store, "zz-test")["last_check"] is None
    add_job(mail, name="zz-sched", every="1d")
    jobtrig.poll(mail.store, now_plus(), units=set())
    assert jobs.get(mail.store, "zz-sched")["last_check"] is None   # no mail trigger: nothing looked at


def test_ack_finished_sweeps_a_run_the_unit_left_unacknowledged(mail):
    add_job(mail, mail="from:zed@example.com")
    with jobrun.state_lock(mail.store) as box:
        box["state"]["runs"]["job:zz-test@x"] = {"task": "job:zz-test", "job": "zz-test", "title": "zz-test",
                                                 "status": "done", "attempts": 1, "starts": ["x"], "at": jobs.now_stamp(),
                                                 "cwd": str(mail.folder), "input": {"mail": [msg("m9", epoch())]}}
    assert jobtrig.ack_finished(mail.store) == ["job:zz-test@x"]
    assert [s["key"] for s in jobs.seen(mail.store, "zz-test")] == ["m9"]
    assert jobtrig.ack_finished(mail.store) == []


def test_dry_run_since_prints_what_would_fire_and_changes_nothing(mail):
    add_job(mail, mail="from:zed@example.com", every="1d")
    mail.box += [msg("a", epoch(-60 * 24 * 10), "Ten days ago"), msg("b", epoch(1), "Just now")]
    jobs.acknowledge(mail.store, "zz-test", "mail", ["b"])
    out = jobtrig.dry_run(mail.store, ["zz-test"], since=now_plus(-60 * 24 * 30))
    assert "mail: 1 unacknowledged" in out and "id a (thread ta)" in out and "Just now" not in out
    assert "schedule: every 1d" in out
    out = jobtrig.dry_run(mail.store, ["zz-test"])   # from the baseline: nothing
    assert "mail: 0 unacknowledged" in out
    assert not mail.fired and job_runs(mail) == [] and jobs.seen(mail.store, "zz-test", "mail-before") == []


def test_seen_cli_adds_and_lists(env, capsys):
    import argparse
    add_job(env)
    p = argparse.ArgumentParser()
    jobcli.add_parser(p.add_subparsers(dest="cmd"))
    a = p.parse_args(["job", "seen", "zz-test", "--add", "x1,x2"])
    a.json = False
    jobcli.run(a, env.store)
    out = capsys.readouterr().out
    assert "added 2" in out and "x1" in out and "x2" in out


# --- timers ------------------------------------------------------------------------------------

@pytest.mark.parametrize("every,cal", [("2m", "*-*-* *:00/2:00"), ("60m", "*-*-* *:00:00"), ("1h", "*-*-* 00/1:00:00"),
                                       ("6h", "*-*-* 00/6:00:00"), ("24h", "*-*-* 06:00:00"), ("1d", "*-*-* 06:00:00"),
                                       ("3d", "*-*-01/3 06:00:00"), ("1w", "Mon *-*-* 06:00:00")])
def test_every_calendar(every, cal):
    assert jobtimer.every_calendar(every) == cal


@pytest.mark.parametrize("every", ["7m", "5h", "2w"])
def test_every_without_a_calendar_is_refused(every):
    with pytest.raises(TodoError, match="--at"):
        jobtimer.every_calendar(every)


def test_at_is_checked(env):
    with pytest.raises(TodoError, match="calendar"):
        add_job(env, triggers={"at": "every other blue moon"})
    j = add_job(env, triggers={"at": "Mon,Thu 09:00"})
    assert j["triggers"] == {"at": "Mon,Thu 09:00"}


def test_sync_generates_refreshes_and_removes(env, tmp_path):
    add_job(env, triggers={"every": "1d", "at": "Fri 18:00"}, max_runtime="30m")
    changes = jobtimer.sync(env.store)
    d = tmp_path / "units"
    timer, service = (d / "todo-job-zz-test.timer").read_text(), (d / "todo-jobtimer-zz-test.service").read_text()
    assert any("generated todo-job-zz-test.timer" in c for c in changes)
    assert "OnCalendar=*-*-* 06:00:00\nOnCalendar=Fri 18:00\nPersistent=true" in timer
    assert "Unit=todo-jobtimer-zz-test.service" in timer and "WantedBy=timers.target" in timer
    assert "SuccessExitStatus=75" in service and "TimeoutStartSec=2700" in service
    assert 'run" "zz-test" "--reason" "schedule (every 1d, at Fri 18:00)"' in service
    assert f'"MAGICTODO_DATA={env.store.dir.resolve()}"' in service
    assert "OnFailure=todo-job-unit-failed@%n.service" in service and (d / jobtimer.FAILED_TEMPLATE).is_file()
    assert jobtimer.sync(env.store) == []          # unchanged: nothing written
    jobs.set_fields(env.store, "zz-test", {}, {"at": ""})
    assert any("updated" in c for c in jobtimer.sync(env.store))
    assert "Fri 18:00" not in (d / "todo-job-zz-test.timer").read_text()
    jobs.retire(env.store, "zz-test")
    assert any("removed" in c and "retired" in c for c in jobtimer.sync(env.store))
    assert not (d / "todo-job-zz-test.timer").exists() and not (d / "todo-jobtimer-zz-test.service").exists()


def test_sync_never_touches_another_registrys_units(env, tmp_path):
    d = tmp_path / "units"
    d.mkdir()
    other = d / "todo-job-live.timer"
    other.write_text(f"{jobtimer.MARK} for job live; data /somewhere/else. Do not edit\n")
    hand = d / "todo-job-hand.timer"
    hand.write_text("[Timer]\nOnCalendar=daily\n")
    assert jobtimer.sync(env.store) == []
    assert other.exists() and hand.exists()
    assert jobtimer.generated_timers() == {"todo-job-live.timer": "live"}


def test_external_job_timer_runs_its_command_through_wrap(env, tmp_path):
    jobs.add(env.store, "zz-ext", cwd=str(env.folder), purpose="ZZ test external", kind="external",
             triggers={"every": "1h"}, command='cd /tmp && echo "$HOME" 50%')
    jobtimer.sync(env.store)
    service = (tmp_path / "units" / "todo-jobtimer-zz-ext.service").read_text()
    assert 'ExecStart=-"' in service and '"wrap" "zz-ext" "--" "/bin/sh" "-c" "cd /tmp && echo \\"$$HOME\\" 50%%"' in service
    assert f'WorkingDirectory={env.folder}\n' in service and "SuccessExitStatus" not in service
    # without a command an external job gets no timer
    jobs.set_fields(env.store, "zz-ext", {}, command="")
    assert any("without --command" in c for c in jobtimer.sync(env.store))


def test_generated_units_pass_systemd_analyze_verify(env, tmp_path):
    import shutil
    if not shutil.which("systemd-analyze"):
        pytest.skip("no systemd-analyze")
    add_job(env, triggers={"every": "2m"})
    jobtimer.sync(env.store)
    d = tmp_path / "units"
    r = subprocess.run(["systemd-analyze", "--user", "verify", str(d / "todo-job-zz-test.timer"),
                        str(d / "todo-jobtimer-zz-test.service")], capture_output=True, text=True)
    bad = [line for line in r.stderr.splitlines() if "zz-test" in line and "not found" not in line.lower()]
    assert not bad, r.stderr


def test_poller_syncs_timers_and_reports_triggers(mail):
    from magictodo import jobhealth
    add_job(mail, mail="from:zed@example.com", every="2m")
    mail.mp.setenv("MAGICTODO_JOBS_DIR", str(mail.tmp / "jobsdir"))
    mail.mp.setattr(jobhealth, "notify", lambda *a: None)
    mail.mp.setattr(jobhealth, "ping_healthchecks", lambda: None)
    h = jobhealth.poll(mail.store, checks={"chrome9333": lambda: (True, "x"), "claude": lambda: (True, "x"),
                                           "gmail": lambda: (True, "x")}, units=set(), procs=[])
    assert h["triggers"]["zz-test"]["action"] == "none"
    assert any("generated todo-job-zz-test.timer" in t for t in h["timers"])
    assert "trig zz-test" in jobhealth.format_health(h)


# --- 3b: follow-ups, answers, daily retry (MTD-nfuduz) ---------------------------------------------

def stamp(minutes=0):
    return now_plus(minutes).strftime("%Y-%m-%dT%H:%M")


def prompt_text(e):
    args = (e.tmp / "fake.args").read_text().split("\0")
    return args[args.index("-p") + 1]


def test_follow_up_fires_at_its_time_and_not_within_2h_of_the_last_run(mail):
    add_job(mail, max_per_day=20)
    jobs.add_due(mail.store, "zz-test", stamp(30), "call Bob back")
    assert poll(mail, 29)["why"] == "nothing new"
    d = jobtrig.decide(mail.store, jobs.get(mail.store, "zz-test"), now_plus(31), runs=mail.store.runs(),
                       cfg={"max_parallel": 3}, units=set())
    assert d["action"] == "fire" and d["why"] == f"follow-up due: {stamp(30)} call Bob back"
    jobs.add_due(mail.store, "zz-test", stamp(-1), "call Bob back")   # same text: rescheduled (to now)
    assert poll(mail)["action"] == "fire"
    (key, r), = job_runs(mail)
    assert r["status"] == "done" and r["input"]["due"] == [[stamp(-1), "call Bob back"]]
    assert f"{stamp(-1)} call Bob back (due now)" in prompt_text(mail)
    assert jobs.pending_due(mail.store, "zz-test") == []   # done without DUE lines: none left
    # a follow-up due right after a run waits until 2 h after it
    jobs.add_due(mail.store, "zz-test", stamp(-5), "recheck the portal")
    d = poll(mail, 60)
    assert d["action"] == "wait" and "2 h after the last run" in d["why"]
    assert poll(mail, 125)["action"] == "fire"


def test_bare_date_follow_up_is_due_at_nine(mail):
    add_job(mail)
    today = dt.date.today().isoformat()
    jobs.add_due(mail.store, "zz-test", today, "morning check")
    nine = dt.datetime.fromisoformat(f"{today}T09:00").astimezone()
    assert jobtrig.due_followups(mail.store, "zz-test", nine - dt.timedelta(minutes=1)) == []
    assert jobtrig.due_followups(mail.store, "zz-test", nine) == [(today, "morning check")]


def test_due_follow_up_repeated_unchanged_is_dropped_new_ones_kept(mail):
    add_job(mail)
    jobs.add_due(mail.store, "zz-test", stamp(-10), "call Bob")
    mail.mp.setenv("FAKE_TEXT", f"Called\nDUE: {stamp(-10)} call Bob\nDUE: 2099-01-02 annual check\nSTATUS: done")
    assert poll(mail)["action"] == "fire"
    assert jobs.pending_due(mail.store, "zz-test") == [("2099-01-02", "annual check")]


def test_todo_job_due_cli(env, capsys):
    add_job(env)
    jobcli.run(jobcli_args("due", "zz-test", "2099-01-01", "call", "Bob"), env.store)
    jobcli.run(jobcli_args("due", "zz-test", "2099-02-01T10:30", "renew"), env.store)
    jobcli.run(jobcli_args("due", "zz-test", "2099-01-05", "call", "Bob"), env.store)   # same text: rescheduled
    assert jobs.pending_due(env.store, "zz-test") == [("2099-01-05", "call Bob"), ("2099-02-01T10:30", "renew")]
    with pytest.raises(TodoError):
        jobcli.run(jobcli_args("due", "zz-test", "next week", "x"), env.store)
    with pytest.raises(TodoError):
        jobcli.run(jobcli_args("due", "zz-test", "--replace"), env.store)
    assert len(jobs.pending_due(env.store, "zz-test")) == 2   # a refused command changed nothing
    jobcli.run(jobcli_args("due", "zz-test", "2099-03-01", "only", "--replace"), env.store)
    assert jobs.pending_due(env.store, "zz-test") == [("2099-03-01", "only")]
    jobcli.run(jobcli_args("due", "zz-test", "--clear"), env.store)
    capsys.readouterr()
    jobcli.run(jobcli_args("due", "zz-test"), env.store)
    assert "no follow-ups" in capsys.readouterr().out


def jobcli_args(*argv):
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    jobcli.add_parser(sub)
    a = ap.parse_args(["job", *argv])
    if not hasattr(a, "json"):
        a.json = False
    return a


def pb_event(folder, kind, tid, minutes=0, **data):
    t = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    with open(folder / ".pebble/issues.jsonl", "a") as f:
        f.write(json.dumps({"type": kind, "issueId": tid, "timestamp": t, "data": data}) + "\n")


def ask_ticket(folder, tid="ZZ-1", title="ZZ test Ask Alex: which quote?", answer="take the $900 one", minutes=1):
    (folder / ".pebble").mkdir(exist_ok=True)
    pb_event(folder, "create", tid, minutes - 1, title=title, description="Recommended default: the $900 one.")
    pb_event(folder, "update", tid, minutes - 1, status="blocked")
    if answer:
        pb_event(folder, "comment", tid, minutes, text="Alex (in the to-do app): " + answer)
        pb_event(folder, "update", tid, minutes, status="open")


def test_answer_starts_the_job_with_the_answer_and_is_acknowledged(mail):
    add_job(mail, "zz-test")
    ask_ticket(mail.folder)
    d = poll(mail, 2)
    assert d["action"] == "fire"
    assert mail.fired == ["answer: Alex answered ZZ-1 (ZZ test Ask Alex: which quote?): take the $900 one"]
    (key, r), = job_runs(mail)
    assert r["status"] == "done" and r["input"]["answers"][0]["id"] == "ZZ-1" and r["acked"]
    assert "ZZ-1 \"ZZ test Ask Alex: which quote?\": Alex answered" in prompt_text(mail)
    assert [s["key"].split("@")[0] for s in jobs.seen(mail.store, "zz-test", "answer")] == ["ZZ-1"]
    assert poll(mail, 3)["why"] == "nothing new"   # still open with his comment last, but handled
    # he answers again (after taking it back): new input
    pb_event(mail.folder, "comment", "ZZ-1", 4, text="Alex withdrew his answer in the to-do app; waiting on Alex again.")
    pb_event(mail.folder, "update", "ZZ-1", 4, status="blocked")
    assert poll(mail, 5)["why"] == "nothing new"
    pb_event(mail.folder, "comment", "ZZ-1", 6, text="Alex (in the to-do app): the cheaper one")
    pb_event(mail.folder, "update", "ZZ-1", 6, status="open")
    assert poll(mail, 7)["action"] == "fire" and "the cheaper one" in mail.fired[-1]


def test_answers_before_the_job_closed_and_picked_up_ones_do_not_fire(mail):
    ask_ticket(mail.folder, "ZZ-old", minutes=-10)   # answered before the job existed
    add_job(mail)
    ask_ticket(mail.folder, "ZZ-closed")
    pb_event(mail.folder, "close", "ZZ-closed", 2)
    ask_ticket(mail.folder, "ZZ-picked")
    pb_event(mail.folder, "comment", "ZZ-picked", 2, text="Done: took the quote.")
    ask_ticket(mail.folder, "ZZ-open", answer=None)  # still waiting on Alex
    assert poll(mail, 3)["why"] == "nothing new" and not mail.fired


def test_test_tickets_only_reach_zz_jobs_and_shared_projects_pick_one_owner(mail):
    add_job(mail, "zz-a")
    jobs.add(mail.store, "real-job", cwd=str(mail.folder), purpose="a live job", prompt_file=str(mail.prompt))
    ask_ticket(mail.folder, "P-1", title="Ask Alex: renew the policy?")
    ask_ticket(mail.folder, "ZZ-2")
    store, runs = mail.store, mail.store.runs()
    assert [a["id"] for a in jobtrig.unseen_answers(store, jobs.get(store, "real-job"), runs)] == ["P-1"]
    assert [a["id"] for a in jobtrig.unseen_answers(store, jobs.get(store, "zz-a"), runs)] == ["ZZ-2"]
    add_job(mail, "zz-b")   # two zz jobs share the project: the one whose run filed the ticket gets it
    with jobrun.state_lock(store) as box:
        box["state"]["runs"]["job:zz-b@x"] = {"job": "zz-b", "status": "needs-alex", "ask": "ZZ-2", "attempts": 1,
                                              "at": jobs.now_stamp(), "finished": jobs.now_stamp(), "task": "job:zz-b"}
    runs = store.runs()
    assert jobtrig.unseen_answers(store, jobs.get(store, "zz-a"), runs) == []
    assert [a["id"] for a in jobtrig.unseen_answers(store, jobs.get(store, "zz-b"), runs)] == ["ZZ-2"]


def test_shared_project_answers_go_to_the_project_own_job(mail):
    """3g: clinic-bill (folder elsewhere, tickets in health/billing) is older than health-billing (folder =
    health/billing): an answer no run claims goes to the project's own job, not the oldest."""
    elsewhere = mail.tmp / "elsewhere"
    elsewhere.mkdir()
    jobs.add(mail.store, "real-old", cwd=str(elsewhere), tickets=str(mail.folder), purpose="files tickets there",
             prompt_file=str(mail.prompt))
    jobs.add(mail.store, "real-home", cwd=str(mail.folder), purpose="the project's job", prompt_file=str(mail.prompt))
    ask_ticket(mail.folder, "P-1", title="Ask Alex: pay the LPFSA claim?")
    store = mail.store

    def owner():
        return [n for n in ("real-old", "real-home")
                if [a["id"] for a in jobtrig.unseen_answers(store, jobs.get(store, n), store.runs())] == ["P-1"]]
    assert owner() == ["real-home"]

    def run_of(job, **kw):
        with jobrun.state_lock(store) as box:
            box["state"]["runs"][f"job:{job}@{len(box['state']['runs'])}"] = {
                "job": job, "status": "needs-alex", "attempts": 1, "at": jobs.now_stamp(),
                "finished": jobs.now_stamp(), "task": f"job:{job}", **kw}
    run_of("real-old", tickets=[{"id": "P-1"}])     # created while only real-old ran: real-old's
    assert owner() == ["real-old"]
    run_of("real-home", tickets=[{"id": "P-1"}])    # both ran at once: neither claim counts
    assert owner() == ["real-home"]
    run_of("real-old", ask="P-1")                    # the runner filed it for real-old
    assert owner() == ["real-old"]


def test_dry_run_lists_answers_and_due_follow_ups(mail):
    add_job(mail)
    ask_ticket(mail.folder)
    due = stamp(-1)   # once: a second stamp(-1) can fall in the next minute
    jobs.add_due(mail.store, "zz-test", due, "call Bob")
    out = jobtrig.dry_run(mail.store, ["zz-test"], now=now_plus(2))
    assert "answers: 1 not picked up" in out and "take the $900 one" in out
    assert f"follow-up: {due} call Bob (due now)" in out
    assert "would fire" in out and not mail.fired


def test_failing_job_is_retried_daily(mail):
    add_job(mail, mail="from:zed@example.com", max_per_day=50)
    mail.mp.setenv("FAKE_MODE", "crash")
    mail.box.append(msg("m1", epoch(1)))
    poll(mail)
    t = 0
    for delay in (16, 61, 241):
        t += delay
        assert poll(mail, t)["action"] == "fire"
    d = poll(mail, t + 60)
    assert d["action"] == "none" and "daily retry at" in d["why"]
    assert jobs.get(mail.store, "zz-test")["extra"]["failing"]
    mail.box.append(msg("m2", epoch(t + 70)))
    assert poll(mail, t + 80)["action"] == "none"   # new mail waits for the daily retry
    d = poll(mail, t + 24 * 60 + 5)
    assert d["action"] == "fire" and d["why"].startswith("fired: daily retry (4 bad runs in a row)"), d
    mail.mp.setenv("FAKE_MODE", "done")
    d = poll(mail, t + 2 * 24 * 60 + 10)
    assert d["action"] == "fire" and "daily retry (5 bad runs in a row)" in d["why"]
    assert {s["key"] for s in jobs.seen(mail.store, "zz-test")} == {"m1", "m2"}
    assert "failing" not in jobs.get(mail.store, "zz-test")["extra"]
