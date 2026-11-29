"""Generated schedule timers (magictodo/jobtimer.py): several `--at` entries, labelled entries with
their own unit pair, the per-job lock and KillMode of external services (MTD-2hcd56, moving the
cron jobs onto timers). Units go to a temp dir with a no-op systemctl (conftest)."""

import datetime as dt
import shutil
import subprocess

import pytest

from magictodo import jobs, jobtimer
from magictodo.model import TodoError

from test_jobrun import env  # noqa: F401  (a fixture)

BEAN_AT = "statements=*-*-* 05:10; daily=*-*-* 06:15; retry=*-*-* 12:10"


def ext(e, name="zz-ext", at=BEAN_AT, command='run.sh --"$MAGICTODO_SCHEDULE" >> log 2>&1', **kw):
    return jobs.add(e.store, name, cwd=str(e.folder), purpose="ZZ test external", kind="external",
                    triggers={"at": at}, command=command, **kw)


def test_at_entries():
    assert jobtimer.at_entries("Mon..Fri 08,11:40; Sat,Sun 10:40") == [("", "Mon..Fri 08,11:40"), ("", "Sat,Sun 10:40")]
    assert jobtimer.at_entries("random=Fri 18:00 ;nudge = Sun 18:00") == [("random", "Fri 18:00"), ("nudge", "Sun 18:00")]
    assert jobtimer.at_entries("Mon,Thu 09:00") == [("", "Mon,Thu 09:00")]
    assert jobtimer.at_entries("") == []


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="no systemd-analyze")
def test_check_calendar_checks_every_entry():
    assert jobtimer.check_calendar("a=Fri 18:00; Sun 18:00") == "a=Fri *-*-* 18:00:00; Sun *-*-* 18:00:00"
    with pytest.raises(TodoError, match="calendar"):
        jobtimer.check_calendar("a=Fri 18:00; every blue moon")
    with pytest.raises(TodoError, match="calendar"):
        jobtimer.check_calendar("Bad=Fri 18:00")      # labels are lower-case
    with pytest.raises(TodoError, match="no calendar"):
        jobtimer.check_calendar(" ; ")


def test_unlabelled_entries_share_one_timer(env, tmp_path):
    ext(env, at="Mon..Fri 08,11,14,17:40; Sat,Sun 10:40", command="watch.sh")
    jobtimer.sync(env.store)
    d = tmp_path / "units"
    assert sorted(p.name for p in d.glob("todo-job*-zz-ext*")) == ["todo-job-zz-ext.timer", "todo-jobtimer-zz-ext.service"]
    timer = (d / "todo-job-zz-ext.timer").read_text()
    assert "OnCalendar=Mon..Fri 08,11,14,17:40\nOnCalendar=Sat,Sun 10:40\nPersistent=true" in timer
    assert "MAGICTODO_SCHEDULE" not in (d / "todo-jobtimer-zz-ext.service").read_text()


def test_labels_get_their_own_units(env, tmp_path):
    ext(env)
    changes = jobtimer.sync(env.store)
    d = tmp_path / "units"
    names = sorted(p.name for p in d.glob("todo-job*-zz-ext*"))
    assert names == ["todo-job-zz-ext--daily.timer", "todo-job-zz-ext--retry.timer", "todo-job-zz-ext--statements.timer",
                     "todo-jobtimer-zz-ext--daily.service", "todo-jobtimer-zz-ext--retry.service",
                     "todo-jobtimer-zz-ext--statements.service"]
    assert any("generated" in c and "todo-job-zz-ext--daily.timer" in c for c in changes)
    timer = (d / "todo-job-zz-ext--daily.timer").read_text()
    assert "OnCalendar=*-*-* 06:15\nPersistent=true" in timer and "Unit=todo-jobtimer-zz-ext--daily.service" in timer
    svc = (d / "todo-jobtimer-zz-ext--daily.service").read_text()
    assert 'Environment="MAGICTODO_SCHEDULE=daily"' in svc
    assert "KillMode=process" in svc
    assert '"flock" ' in svc.split("ExecStart=")[1].split("\n")[0] or '/flock" ' in svc
    assert 'todo-jobtimer-zz-ext.lock" ' in svc                    # one lock for all the job's units
    assert '"wrap" "zz-ext" "--" "/bin/sh" "-c" "run.sh --\\"$$MAGICTODO_SCHEDULE\\" >> log 2>&1"' in svc
    assert jobtimer.generated_timers()["todo-job-zz-ext--daily.timer"] == "zz-ext"
    assert jobtimer.job_timers("zz-ext") == ["todo-job-zz-ext--daily.timer", "todo-job-zz-ext--retry.timer",
                                             "todo-job-zz-ext--statements.timer"]
    assert jobtimer.sync(env.store) == []
    # drop a label: its pair goes, the others stay
    jobs.set_fields(env.store, "zz-ext", {}, {"at": "statements=*-*-* 05:10; daily=*-*-* 06:15"})
    changes = jobtimer.sync(env.store)
    assert any("removed todo-job-zz-ext--retry.timer" in c for c in changes), changes
    assert not (d / "todo-job-zz-ext--retry.timer").exists() and not (d / "todo-jobtimer-zz-ext--retry.service").exists()
    assert (d / "todo-job-zz-ext--daily.timer").exists()
    jobs.retire(env.store, "zz-ext")
    jobtimer.sync(env.store)
    assert not list(d.glob("todo-job*-zz-ext*"))


def test_a_job_named_like_anothers_prefix_is_not_confused(env, tmp_path):
    ext(env, name="zz-ext")
    ext(env, name="zz-ext-tickets", at="*-*-* 07:00", command="x.sh")
    jobtimer.sync(env.store)
    assert jobtimer.job_timers("zz-ext-tickets") == ["todo-job-zz-ext-tickets.timer"]
    assert "todo-job-zz-ext-tickets.timer" not in jobtimer.job_timers("zz-ext")


def test_ended_job_loses_its_timers(env, tmp_path):
    ext(env, ends="2026-12-03")
    d = tmp_path / "units"
    jobtimer.sync(env.store, today=dt.date(2026, 12, 3))
    assert (d / "todo-job-zz-ext--daily.timer").exists()          # the last day still runs
    changes = jobtimer.sync(env.store, today=dt.date(2026, 12, 4))
    assert any("ended" in c for c in changes)
    assert not list(d.glob("todo-job*-zz-ext*"))


def test_removed_timer_loses_its_persistent_stamp(env, tmp_path, monkeypatch):
    """A timer re-added under the same name must not catch up at once on an old stamp (3j)."""
    ext(env)
    jobtimer.sync(env.store)
    calls = []
    real = jobtimer.systemctl
    monkeypatch.setattr(jobtimer, "systemctl", lambda *a, **kw: (calls.append(a), real(*a, **kw))[1])
    jobs.set_fields(env.store, "zz-ext", {}, triggers={"at": ""})
    jobtimer.sync(env.store)
    for label in ("statements", "daily", "retry"):
        t = f"todo-job-zz-ext--{label}.timer"
        assert calls.index(("disable", "--now", t)) < calls.index(("clean", "--what=state", t))


def test_status_merges_labelled_timers(env, tmp_path, monkeypatch):
    ext(env)
    jobtimer.sync(env.store)
    shown = {"todo-job-zz-ext--statements.timer": ("active", "Wed 2026-11-11 05:10:00 PST", "n/a"),
             "todo-job-zz-ext--daily.timer": ("active", "Wed 2026-11-11 06:15:00 PST", "Tue 2026-11-10 06:15:00 PST"),
             "todo-job-zz-ext--retry.timer": ("active", "Wed 2026-11-11 12:10:00 PST", "Tue 2026-11-10 12:10:03 PST")}

    def fake(*args, check=False):
        a, n, last = shown[args[1]]
        out = f"ActiveState={a}\nNextElapseUSecRealtime={n}\nLastTriggerUSec={last}\nLoadState=loaded\n"
        return subprocess.CompletedProcess(args, 0, out, "")
    monkeypatch.setattr(jobtimer, "systemctl", fake)
    assert jobtimer.status("zz-ext") == {"active": "active", "next": "Wed 2026-11-11 05:10:00 PST",
                                         "last": "Tue 2026-11-10 12:10:03 PST"}
    shown["todo-job-zz-ext--retry.timer"] = ("inactive", "", "")
    assert jobtimer.status("zz-ext")["active"] == "inactive"


def test_labelled_units_pass_systemd_analyze_verify(env, tmp_path):
    if not shutil.which("systemd-analyze"):
        pytest.skip("no systemd-analyze")
    ext(env)
    jobtimer.sync(env.store)
    d = tmp_path / "units"
    r = subprocess.run(["systemd-analyze", "--user", "verify", str(d / "todo-job-zz-ext--daily.timer"),
                        str(d / "todo-jobtimer-zz-ext--daily.service")], capture_output=True, text=True)
    bad = [line for line in r.stderr.splitlines() if "zz-ext" in line and "not found" not in line.lower()]
    assert not bad, r.stderr
