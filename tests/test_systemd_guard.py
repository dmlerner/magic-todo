"""The suite cannot touch live systemd units (tests/conftest.py _no_live_systemd, tests/fakebin).
MTD-82uegb: test_jobs.py's `todo job pause --all` ran the real systemctl and stopped every live
todo-job-* timer (16:46:32) and a running ZZ job (16:24:34) on 2026-11-10."""

import os
import shutil
import subprocess

from magictodo import jobpause, jobrun, jobs, runner
from magictodo.store import PROJECT_ROOT, Store

FAKEBIN = PROJECT_ROOT / "tests" / "fakebin"


def test_systemctl_and_systemd_run_are_the_fakes():
    assert shutil.which("systemctl") == str(FAKEBIN / "systemctl")
    assert shutil.which("systemd-run") == str(FAKEBIN / "systemd-run")


def test_a_changing_call_fails_and_is_recorded_for_teardown(tmp_path):
    log = tmp_path / "systemd-calls.log"
    assert os.environ["MAGICTODO_TEST_SYSTEMD_LOG"] == str(log)
    r = subprocess.run(["systemctl", "--user", "stop", "todo-job-zz.timer"], capture_output=True, text=True)
    assert r.returncode == 1 and "stub it" in r.stderr
    runner.stop_unit("todo-job-zz")   # the real code path: no exception, but recorded
    assert log.read_text().splitlines() == ["systemctl --user stop todo-job-zz.timer",
                                            "systemctl --user stop todo-job-zz"]
    log.unlink()   # or the guard fails this test at teardown, as it would any other


def test_queries_see_nothing_running():
    assert jobs.active_units() == set()
    assert not runner.unit_active("todo-job-zz")


def test_pause_all_cli_stops_nothing_live_and_flags_a_temp_file(tmp_path):
    # The command that stopped the live timers, run as test_jobs.py runs it (a subprocess).
    assert jobrun.paused_path() == tmp_path / "jobs.paused"
    r = subprocess.run([str(PROJECT_ROOT / "bin" / "todo"), "job", "pause", "--all"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "Pause all is on", r.stderr
    assert (tmp_path / "jobs.paused").exists()
    assert jobpause.stop_running(Store(tmp_path / "data"), procs=[]) == []
