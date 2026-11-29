"""Safety net: every test starts with its own temp data and state dirs, so nothing can reach
the live store (data/ and ~/.local/share/magic-todo/todo.db) by accident. Tests that need
other dirs set the variables again themselves."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from magictodo import nl
from magictodo.store import MAIN_ROOT

def xdist_workers(cores: int, load: float, niceness: int) -> int:
    """How many pytest-xdist workers `-n auto` (pytest.ini) starts: up to 8, but no more than the cores
    the machine has free, and at most 4 inside a background run (Nice 10: Claude runs, job runs), where
    up to three parallel jobs may be testing at once inside todoruns.slice's 8 cores (todo hjhf: load
    28-38 on 12 cores with several `-n 8` suites going). Never below 2. PYTEST_XDIST_AUTO_NUM_WORKERS
    overrides it."""
    cap = 4 if niceness >= 10 else 8
    return max(2, min(cap, int(cores - load)))


def pytest_xdist_auto_num_workers(config):
    return xdist_workers(len(os.sched_getaffinity(0)), os.getloadavg()[0], os.nice(0))


# The real pb (node) takes about a second a call, so tests use the shared stand-in at
# life/devtools/pebble-fake/pb (pebble.pb_bin() honours MAGICTODO_PB). Set at import so module-level
# skipif checks see it too. MAGICTODO_TEST_REAL_PB=1 runs everything on the real pb;
# tests/test_pebble_real.py always does.
#
# In a Sapling share (parallel jobs, magictodo/share.py) the repo is outside Drive, and the job's PATH
# starts with the share's `pb` shim, which cds into the main copy: every test's pb call wrote the real
# .pebble (1,300 junk tickets on 2026-11-19, MTD-z0tqz9). So drop the shim and the share's variables
# here, and find life/ through the main copy (store.MAIN_ROOT) when this repo is a share.
def _is_share_shim(d: str) -> bool:
    try:
        return "magic-todo share shim" in (Path(d) / "pb").read_text(errors="ignore")[:200]
    except OSError:
        return False


os.environ["PATH"] = os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not _is_share_shim(d))
for _k in ("MTD_SHARE", "MTD_SHARE_BIN"):
    os.environ.pop(_k, None)
_MAIN = MAIN_ROOT   # store.MAIN_ROOT: the main copy, from .sl/sharedpath in a share (todo reh8)
PB_FAKE = _MAIN.parents[1] / "devtools" / "pebble-fake" / "pb"
if PB_FAKE.exists() and not os.environ.get("MAGICTODO_TEST_REAL_PB"):
    os.environ["MAGICTODO_PB"] = str(PB_FAKE)


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    # Set when the suite runs inside a dispatched Claude session; they change what the code under test does.
    monkeypatch.delenv("MAGICTODO_SOURCE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_AUTO_COMPACT_WINDOW", raising=False)
    # The Pebble view scans this for projects; never the real Drive life/ tree in a test.
    monkeypatch.setenv("MAGICTODO_LIFE", str(tmp_path / "life"))
    monkeypatch.setenv("MAGICTODO_CLAUDE_PROJECTS", str(tmp_path / "claude-projects"))   # topics.py, chatmove.py
    # Nor the real ~/.config/magic-todo: its pebble.json `extra` (folders added by hand: the real life/
    # root) leaked into route.candidates (MTD-2xtvm8). Tests that need a config set their own.
    monkeypatch.setenv("MAGICTODO_CONFIG", str(tmp_path / "cfg"))
    # A scratch run's billing project (billing.py) is never asked of claude in a test.
    monkeypatch.setenv("MAGICTODO_BILLING_CLAUDE", "0")
    # The Claude plan (usage.plan) is never fetched from the live OAuth profile in a test.
    monkeypatch.setenv("MAGICTODO_PLAN_LIVE", "0")
    # Nor does the backlog judge (backlog_judge.py) call claude; tests that exercise it stub it.
    monkeypatch.setenv("MAGICTODO_JUDGE_CLAUDE", "0")
    # A runaway pause (quota.py) never notifies the real phone; tests pass their own `send`.
    monkeypatch.setenv("MAGICTODO_QUOTA_NOTIFY", "0")
    # The Outbox reads real Gmail Sent through a subprocess; never in a test.
    monkeypatch.setenv("MAGICTODO_OUTBOX_NO_GMAIL", "1")
    # Settings (dispatch.json) are never the real ~/.config file in a test.
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch-cfg.json"))
    # Job schedules become systemd units (jobtimer.py): a temp unit dir and a no-op systemctl.
    monkeypatch.setenv("MAGICTODO_UNIT_DIR", str(tmp_path / "units"))
    monkeypatch.setenv("MAGICTODO_SYSTEMCTL", "true")
    # The trigger poll (jobtrig.py) never searches real Gmail or starts a unit in a test; tests that
    # exercise it replace these again.
    from magictodo import jobtrig
    from magictodo.model import TodoError

    def no_gmail(query, skip):
        raise TodoError("no Gmail in tests")

    def no_launch(store, job, reason):
        raise OSError("tests do not start units")
    monkeypatch.setattr(jobtrig, "search_mail", no_gmail)
    monkeypatch.setattr(jobtrig, "launch", no_launch)
    monkeypatch.setattr(jobtrig, "active_units", lambda: set())


@pytest.fixture(autouse=True)
def _no_routing_claude(monkeypatch):
    """Routing (magictodo/route.py) asks a real claude where a new Claude task runs. In tests it
    answers "none" (scratch folder, as before routing existed); tests/test_route.py replaces it.
    Chat naming (magictodo/chatname.py) also goes through route.ask; here it fails, so a chat keeps the
    title its first message gave it (else every chat was named after the routing JSON: MTD-eopsi6);
    tests/test_chatname.py replaces it."""
    from magictodo import route

    def ask(prompt, model, **kw):
        if kw.get("kind") == "chat-name":
            raise RuntimeError("no chat naming in tests")
        return {"text": '{"decision": "none", "reason": "test"}', "cost": 0}
    monkeypatch.setattr(route, "ask", ask)


@pytest.fixture(autouse=True)
def _no_coordinator_claude(monkeypatch):
    """The coordinator (magictodo/coordinator.py) asks a real claude to review a done run. In tests
    the review is off by default (dispatch.DEFAULTS), and the call raises if anything reaches it;
    tests that review set coord_review and replace coordinator.ask themselves."""
    from magictodo import coordinator, dispatch

    def no_claude(prompt, **kw):
        if kw.get("kind") == "coord-intake":   # sizing (MTD-oex446) answers run/normal, which changes nothing
            return {"text": '{"action": "run", "size": "normal", "reason": "test"}', "cost": 0}
        raise AssertionError("coordinator.ask reached in a test that did not replace it")
    monkeypatch.setattr(coordinator, "ask", no_claude)
    monkeypatch.setitem(dispatch.DEFAULTS, "coord_review", "off")
    # Nor does the follow-through (MTD-zp8btv) read the real Pebble index; its tests switch it on.
    monkeypatch.setitem(dispatch.DEFAULTS, "coord_followup", False)
    # Nor the read-only lane's judge (todo mt9v); the `lane` fixture in tests/test_dispatch.py switches it on.
    monkeypatch.setitem(dispatch.DEFAULTS, "readonly_lane", "off")


FAKEBIN = Path(__file__).parent / "fakebin"


@pytest.fixture(autouse=True)
def _no_live_systemd(tmp_path, monkeypatch):
    """No test reaches the live user units or Pause all flag (MTD-82uegb: `todo job pause --all`
    in a test stopped every live todo-job-* timer). tests/fakebin's systemctl and systemd-run come
    first on PATH, in process and in every subprocess: queries see nothing running, and a call that
    would change a unit fails here unless the test stubbed it."""
    monkeypatch.setenv("MAGICTODO_JOBS_PAUSED", str(tmp_path / "jobs.paused"))
    # The quota-pace brake (pace.py) reads the usage monitor's file: none here, so it fails open.
    monkeypatch.setenv("MAGICTODO_USAGE_ANCHOR", str(tmp_path / "no-usage-anchor.json"))
    monkeypatch.setenv("PATH", f"{FAKEBIN}{os.pathsep}{os.environ.get('PATH', '')}")
    log = tmp_path / "systemd-calls.log"
    monkeypatch.setenv("MAGICTODO_TEST_SYSTEMD_LOG", str(log))
    yield
    if log.exists() and log.read_text().strip():
        pytest.fail(f"test ran systemctl/systemd-run without a stub:\n{log.read_text()}")


# --- claude, faked (no quota spent): used by test_nl.py ---------

@pytest.fixture
def fake_claude(monkeypatch):
    """Replace run_claude: 'add <title>' adds through the real CLI; 'fail' fails."""
    calls = []

    def run(prompt, model, data_dir, workdir):
        phrase = json.loads(prompt.rsplit("## The phrase", 1)[1].strip())
        calls.append(phrase)
        if phrase == "fail":
            return {"ok": False, "text": "", "trace": [], "error": "boom"}
        if phrase.startswith("add "):
            title = phrase[4:]
            subprocess.run([str(nl.TODO), "add", title], check=True, capture_output=True,
                           env={**nl.os.environ, "MAGICTODO_DATA": str(data_dir), "MAGICTODO_SOURCE": "nl"})
            return {"ok": True, "text": f"Added \"{title}\"", "error": None,
                    "trace": [{"command": f"todo add \"{title}\"", "allowed": True, "reason": "ok"}]}
        return {"ok": True, "text": "Done the thing", "trace": [], "error": None}

    sent = []
    monkeypatch.setattr(nl, "run_claude", run)
    monkeypatch.setattr(nl, "notify", lambda msg, title="To-do": sent.append(msg))
    return calls, sent
