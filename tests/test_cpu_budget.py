"""Todo hjhf: every Claude run and job run shares one capped slice, and test suites size their worker
pool to the machine's free cores (docs/cpu-budget.md)."""

import configparser
import subprocess

from magictodo import jobtrig, runner
from magictodo.store import PROJECT_ROOT
from conftest import xdist_workers

SYSTEMD = PROJECT_ROOT / "systemd"
REAL_LAUNCH = jobtrig.launch   # conftest swaps it for a stub per test; taken at import, before that


def test_slice_file_caps_cpu_and_memory():
    name = runner.RUN_SLICE
    # A dash nests the slice under its prefix (todo-runs.slice -> todo.slice), where CPUWeight
    # would only be weighed against itself, not against app.slice.
    assert "-" not in name.removesuffix(".slice")
    cfg = configparser.ConfigParser(strict=False, interpolation=None)
    cfg.optionxform = str
    cfg.read(SYSTEMD / name)
    s = cfg["Slice"]
    assert s["CPUQuota"].endswith("%") and int(s["CPUQuota"][:-1]) < 1200
    assert int(s["CPUWeight"]) < 100
    assert "MemoryMax" in s and "MemorySwapMax" in s
    assert name in (SYSTEMD / "install.sh").read_text()


def test_start_unit_goes_in_the_slice(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: seen.append(cmd))
    runner.start_unit("todo-dispatch-run-zz", tmp_path, "1h", ["magictodo.dispatch", "_run", "zz"])
    assert f"--slice={runner.RUN_SLICE}" in seen[0]
    assert "--property=Nice=10" in seen[0]


def test_job_launch_goes_in_the_slice(monkeypatch, tmp_path):
    from magictodo.store import Store
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: seen.append(cmd))
    REAL_LAUNCH(Store(tmp_path / "data"), {"name": "zz-test", "max_runtime": "1h"}, "test")
    assert f"--slice={runner.RUN_SLICE}" in seen[0]


def test_xdist_workers():
    assert xdist_workers(12, 0.5, 0) == 8        # idle desktop: the full 8
    assert xdist_workers(12, 7.0, 0) == 5        # busy: only the free cores
    assert xdist_workers(12, 30.0, 0) == 2       # overloaded: never below 2
    assert xdist_workers(12, 0.5, 10) == 4       # inside a Claude / job run
    assert xdist_workers(4, 0.0, 0) == 4
